"""Native GraXpert evidence and commit-marker publication, independent of services.

A corrected output path is the acceptance marker: it is linked LAST, only after
its full-resolution model and receipt are present. Existing destinations are never
overwritten. The immutable native outputs remain in a private evidence bundle.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

import numpy as np
from astropy.io import fits

ATOL = 1e-6
RTOL = 1e-6
STORAGE_ATOL = 0.0  # float32 FITS round-trip must preserve native words exactly


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    with fits.open(path, memmap=False) as hdus:
        header = hdus[0].header.copy()
        data = hdus[0].data
        if data is None or data.dtype.kind != 'f' or data.dtype.itemsize != 4:
            raise ValueError('evidence requires native float32 FITS')
        if data.ndim not in (2, 3) or (data.ndim == 3 and data.shape[0] != 3):
            raise ValueError('unsupported evidence geometry (expected mono or CHW RGB)')
        if not np.isfinite(data).all():
            raise ValueError('nonfinite evidence pixels')
        return data.copy(), header


def geometry(reference, header):
    # GraXpert may omit WCS. Missing WCS is recorded, not invented. Contradictory
    # WCS/units, when supplied, must never be silently patched into agreement.
    keys = [k for k in reference if k.startswith(('CTYPE', 'CRPIX', 'CRVAL', 'CDELT', 'CD1_', 'CD2_', 'PC1_', 'PC2_', 'CUNIT'))]
    for k in keys + ['BUNIT']:
        if k in header and k in reference and header[k] != reference[k]:
            raise ValueError(f'evidence WCS/units mismatch: {k}')


def subtraction_identity(input_path, corrected_path, background_path):
    inp, ih = read(input_path)
    out, oh = read(corrected_path)
    bg, bh = read(background_path)
    if inp.shape != out.shape or inp.shape != bg.shape:
        raise ValueError('evidence shape mismatch')
    geometry(ih, oh)
    geometry(ih, bh)
    channels = []
    # Chunked float64 residuals avoid three additional full-size float64 RGBs.
    for c in range(1 if inp.ndim == 2 else inp.shape[0]):
        a, b, y = (v if v.ndim == 2 else v[c] for v in (inp, bg, out))
        count = a.size
        total = 0.0
        for row in range(0, a.shape[0], 128):
            sl = slice(row, row + 128)
            d = a[sl].astype('float64') - b[sl].astype('float64') - y[sl].astype('float64')
            total += float(d.sum())
        offset = total / count
        maximum = square = 0.0
        for row in range(0, a.shape[0], 128):
            sl = slice(row, row + 128)
            x = a[sl].astype('float64') - b[sl].astype('float64')
            yy = y[sl].astype('float64')
            residual = np.abs(x - yy - offset)
            limit = ATOL + RTOL * np.maximum(np.abs(x), np.abs(yy))
            if np.any(residual > limit):
                raise ValueError('Subtraction identity failed (possible rescale)')
            maximum = max(maximum, float(residual.max()))
            square += float(np.square(residual).sum())
        channels.append({'channel': c, 'offset': offset, 'max_residual': maximum,
                         'rms_residual': (square / count) ** .5, 'pixels': count})
    return {'status': 'verified', 'equation': 'input-background-corrected=per_channel_constant',
            'atol': ATOL, 'rtol': RTOL, 'channels': channels}


def file_record(path):
    a, h = read(path)
    return {'path': str(path), 'sha256': digest(path), 'shape': list(a.shape),
            'dtype': 'float32', 'min': float(a.min()), 'max': float(a.max()),
            'units': h.get('BUNIT', 'unspecified'),
            'wcs': {k: h[k] for k in h if k.startswith(('CTYPE', 'CRPIX', 'CRVAL', 'CDELT', 'CD1_', 'CD2_', 'PC1_', 'PC2_', 'CUNIT'))}}


def receipt_path(output):
    return Path(str(output) + '.graxpert.json')


def _post_publish_read(operation, *args, deadline=None):
    """Retry only transient CIFS EINVAL reads, within one publication budget."""
    delay = 0.1
    while True:
        try:
            return operation(*args)
        except OSError as exc:
            if deadline is None or exc.errno != errno.EINVAL:
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 0.5)


def validate_retained(output, *, _read_deadline=None):
    """Recheck after consumer load/save; never accept a missing/stale evidence set."""
    def load(operation, *args):
        return _post_publish_read(operation, *args, deadline=_read_deadline)

    output = Path(output)
    rp = receipt_path(output)
    receipt = json.loads(load(rp.read_text))
    native = Path(receipt['native_corrected']['path'])
    background = Path(receipt['background']['path'])
    if load(digest, native) != receipt['native_corrected']['sha256'] or load(digest, background) != receipt['background']['sha256']:
        raise ValueError('native evidence hash drift')
    companion = output.with_name(output.stem + '_background.fit')
    if load(digest, companion) != receipt['background']['sha256']:
        raise ValueError('retained background evidence hash drift')
    if load(digest, receipt['input']['path']) != receipt['input']['sha256']:
        raise ValueError('input evidence hash drift')
    a, ah = load(read, native)
    b, bh = load(read, output)
    geometry(ah, bh)
    source_geometry = dict(receipt['input']['wcs'])
    if receipt['input']['units'] != 'unspecified':
        source_geometry['BUNIT'] = receipt['input']['units']
    geometry(source_geometry, bh)
    if a.shape != b.shape or not np.array_equal(a.view('u4'), b.view('u4')):
        raise ValueError('retained artifact differs from native corrected pixels')
    receipt['retained'] = load(file_record, output)
    receipt['retained_identity'] = {'status': 'verified', 'storage_atol': STORAGE_ATOL,
                                    'comparison': 'exact_float32_words'}
    tmp = rp.with_name(rp.name + '.tmp')
    try:
        tmp.write_text(json.dumps(receipt, indent=2) + '\n')
        os.replace(tmp, rp)
    finally:
        tmp.unlink(missing_ok=True)
    return summary(output, _read_deadline=_read_deadline)


def summary(output, *, _read_deadline=None):
    rp = receipt_path(output)
    receipt = json.loads(_post_publish_read(rp.read_text, deadline=_read_deadline))
    return {'receipt_path': str(rp), 'receipt_sha256': _post_publish_read(
                digest, rp, deadline=_read_deadline),
            'background_path': receipt['background']['path'],
            'background_sha256': receipt['background']['sha256'],
            'validation': receipt['native_identity']['status'],
            'retained_validation': receipt['retained_identity']['status']}


def run(input_path, output_path, *, correction, smoothing, gpu, binary, runner):
    """Capture, validate and publish one new set; tool failures retain caller input."""
    inp, out = Path(input_path), Path(output_path)
    if correction not in ('Subtraction', 'Division'):
        raise ValueError('unsupported GraXpert correction mode')
    if not 0 <= float(smoothing) <= 1:
        raise ValueError('invalid GraXpert smoothing')
    out.parent.mkdir(parents=True, exist_ok=True)
    bg_out = out.with_name(out.stem + '_background.fit')
    rp = receipt_path(out)
    destinations = (out, bg_out, rp)
    lock = out.with_name(out.name + '.graxpert.lock')
    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    published = []
    bundle = None
    try:
        if any(p.exists() or p.is_symlink() for p in destinations):
            raise ValueError('refusing stale/pre-existing evidence destination')
        bundle = Path(tempfile.mkdtemp(prefix='.graxpert-', dir=out.parent))
        copied = bundle / 'input.fit'
        shutil.copyfile(inp, copied)
        input_hash = digest(copied)
        read(copied)  # validate units/shape before launching the expensive process
        args = [binary, str(copied), '-cli', '-cmd', 'background-extraction',
                '-correction', correction, '-smoothing', str(smoothing),
                '-gpu', 'true' if gpu else 'false', '-bg']
        rc, stdout, stderr, elapsed = runner(args, timeout=1800)
        if rc:
            raise ValueError(f'GraXpert failed (rc={rc}): {stderr[-300:]}')
        native = bundle / 'input_GraXpert.fits'
        background = bundle / 'input_GraXpert_background.fits'
        if not native.is_file() or not background.is_file():
            raise ValueError('GraXpert produced no corrected/background evidence pair')
        if digest(copied) != input_hash or digest(inp) != input_hash:
            raise ValueError('input changed during GraXpert execution')
        # Division evidence is retained separately; do not use subtraction algebra.
        if correction == 'Subtraction':
            identity = subtraction_identity(copied, native, background)
        else:
            a, ah = read(copied)
            for p in (native, background):
                b, bh = read(p)
                if a.shape != b.shape:
                    raise ValueError('evidence shape mismatch')
                geometry(ah, bh)
            identity = {'status': 'not_covered_division', 'reason': 'subtraction equation does not apply'}
        logs = stdout + '\n' + stderr
        version_lines = [s.strip() for s in logs.splitlines()
                         if any(k in s for k in ('version:', 'Using AI version', 'AI model path'))]
        executable = shutil.which(binary)
        model_match = re.search(r'AI model path\s*[-:]\s*(.+)', logs)
        model = Path(model_match.group(1).strip()) if model_match else None
        if (not executable or not any('version:' in s for s in version_lines)
                or not any('Using AI version' in s for s in version_lines)
                or not model or not model.is_file()):
            raise ValueError('GraXpert binary/model version evidence missing')
        receipt = {'schema': 'nova-graxpert-evidence-v1', 'mode': correction,
                   'run_directory': str(out.parent), 'variant_output': out.name,
                   'input': {**file_record(copied), 'original_path': str(inp)},
                   'native_corrected': file_record(native), 'background': file_record(background),
                   'native_identity': identity, 'command': args,
                   'settings': {'smoothing': smoothing, 'gpu': bool(gpu)},
                   'binary': {'path': executable or binary,
                              'sha256': digest(executable) if executable else None},
                   'version_evidence': version_lines,
                   'model': {'path': str(model) if model else None,
                             'sha256': digest(model) if model and model.is_file() else None},
                   'retained_identity': {'status': 'pending'}}
        staged = bundle / 'retained.fit'
        shutil.copyfile(native, staged)
        # Verify the retained physical words before publishing its acceptance marker.
        na, _ = read(native)
        ra, _ = read(staged)
        if not np.array_equal(na.view('u4'), ra.view('u4')):
            raise ValueError('staged retained artifact differs from native')
        receipt['retained'] = {**file_record(staged), 'path': str(out)}
        receipt['retained_identity'] = {'status': 'verified', 'storage_atol': 0.0,
                                        'comparison': 'exact_float32_words'}
        staged_rp = bundle / 'receipt.json' 
        staged_rp.write_text(json.dumps(receipt, indent=2) + '\n')
        # Each link is exclusive. Output LAST is the commit marker: before it,
        # crashes can leave evidence-only files, never an accepted corrected file.
        for source, dest in ((background, bg_out), (staged_rp, rp), (staged, out)):
            os.link(source, dest)
            published.append(dest)
        # CIFS can stat a fresh link before its contents are readable. Only
        # post-publication reads share this bounded EINVAL retry allowance;
        # publication, receipt writes and later consumer validation never retry.
        evidence = validate_retained(out, _read_deadline=time.monotonic() + 5.0)
        return {'ok': True, 'output_path': str(out), 'elapsed_s': elapsed,
                'graxpert_evidence': evidence}
    except BaseException:
        for p in reversed(published):
            p.unlink(missing_ok=True)
        if bundle is not None:
            shutil.rmtree(bundle)
        raise
    finally:
        lock.unlink(missing_ok=True)


def prepare_projection(staged, final):
    """Publish evidence before an experiment promotes its immutable candidate file.

    Native bundles are retained in the run's .staging tree; that tree is evidence,
    not disposable temporary data. No destination output is created here.
    """
    staged, final = Path(staged), Path(final)
    source = receipt_path(staged)
    if not source.exists():
        return None  # legacy/non-GraXpert artifact; no retroactive requirement
    validate_retained(staged)
    receipt = json.loads(source.read_text())
    receipt['retained']['path'] = str(final)
    target = receipt_path(final)
    background = final.with_name(final.stem + '_background.fit')
    native_bg = Path(receipt['background']['path'])
    final.parent.mkdir(parents=True, exist_ok=True)
    # Idempotence for recovery is allowed only for the same immutable evidence.
    if background.exists():
        if digest(background) != receipt['background']['sha256']:
            raise ValueError('projected background evidence conflicts')
    else:
        os.link(native_bg, background)
    if target.exists():
        previous = json.loads(target.read_text())
        if previous != receipt:
            raise ValueError('projected receipt conflicts')
    else:
        with target.open('x') as stream:
            stream.write(json.dumps(receipt, indent=2) + '\n')
    return str(target)


def manual_output(input_path):
    """Give each manual API request its own evidence set; never overwrite prior work."""
    inp = Path(input_path)
    root = inp.parent / 'graxpert_runs'
    root.mkdir(exist_ok=True)
    request = Path(tempfile.mkdtemp(prefix='request-', dir=root))
    return request / (inp.stem + '_bgextracted' + inp.suffix)
