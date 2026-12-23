"""Explicit native Seestar input boundary. No shared DB writes or publication.

Only the frozen S50 unsigned-16 RGB family is supported. Receipts and results
live in _native_runs, which is deliberately outside normal discovery/history.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4

CONVERSION = 'native_seestar_v1'


def quarantined(path) -> bool:
    return '_native_runs' in Path(path).parts or '_native_runs' in Path(path).resolve().parts


def resolve_source(library, storage_target, filename):
    from nas_server.fits_products import find_fits_product, PRODUCT_SEESTAR_STACK, _NATIVE_RE
    library = Path(library).resolve()
    if Path(storage_target).name != storage_target or storage_target in ('.', '..'):
        raise ValueError('Invalid storage target')
    if Path(filename).name != filename or not _NATIVE_RE.match(filename):
        raise ValueError('Select a direct-child native Stacked_ FITS file')
    folder = library / storage_target
    source = folder / filename
    if folder.is_symlink() or not folder.resolve().is_relative_to(library):
        raise ValueError('Storage folder escapes the library')
    if source.is_symlink() or source.resolve().parent != folder.resolve():
        raise ValueError('Native source symlinks are unsupported')
    canonical, product, _ = find_fits_product(storage_target, filename, library=library)
    if not product or product.provenance != PRODUCT_SEESTAR_STACK:
        raise ValueError('Source is not a discovered native Seestar stack')
    destination = library / canonical
    if destination.is_symlink() or not destination.resolve().is_relative_to(library):
        raise ValueError('Canonical folder escapes the library')
    return canonical, source


def decode(raw):
    import numpy as np
    from astropy.io import fits
    from astropy.wcs import WCS
    with fits.open(io.BytesIO(raw), memmap=False) as hdul:
        header = hdul[0].header.copy()
        if (header.get('INSTRUME') != 'Seestar S50' or header.get('BITPIX') != 16
                or header.get('BZERO') != 32768 or header.get('BSCALE', 1) != 1
                or header.get('NAXIS') != 3 or header.get('NAXIS3') != 3):
            raise ValueError('Unsupported native encoding; expected S50 unsigned-16 RGB')
        count = header.get('STACKCNT')
        exposure = header.get('EXPTIME')
        if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
            raise ValueError('STACKCNT must be a positive integer')
        try:
            exposure = float(exposure)
        except (ValueError, TypeError):
            raise ValueError('EXPTIME must be positive and finite') from None
        if not np.isfinite(exposure) or exposure <= 0:
            raise ValueError('EXPTIME must be positive and finite')
        total = count * exposure
        if not np.isfinite(total):
            raise ValueError("Integrated exposure must be finite")
        for key, allowed in [('TOTALEXP', (exposure, total)), ('LIVETIME', (total,))]:
            if key in header:
                v = float(header[key])
                if not np.isfinite(v) or not any(abs(v-a) <= .5 for a in allowed):
                    raise ValueError(f'{key} disagrees with EXPTIME × STACKCNT')
        data = hdul[0].data.astype(np.float32) / np.float32(65535)
    if data.shape[0] != 3 or not np.isfinite(data).all() or data.min() < 0 or data.max() > 1:
        raise ValueError('Invalid native pixels')
    if not np.any(np.all(data > 0, axis=0)):
        raise ValueError('Native stack has no common RGB support')
    wcs = WCS(header, naxis=2)
    if not wcs.has_celestial:
        raise ValueError('Native stack requires celestial WCS')
    h, w = data.shape[-2:]
    points = np.array([[0, 0], [w-1, 0], [0, h-1], [w-1, h-1], [(w-1)/2, (h-1)/2]])
    sky = wcs.all_pix2world(points, 0)
    inverse = wcs.all_world2pix(sky, 0)
    if not np.isfinite(sky).all() or not np.isfinite(inverse).all() or not np.allclose(points, inverse, atol=.01):
        raise ValueError('Native celestial WCS does not round-trip')
    metadata = {'frame_count': count, 'frame_exposure': exposure, 'total_integration': total,
                'raw_header_cards': header.tostring(sep='\n'),
                'raw_exposure': {k: header.get(k) for k in ('EXPTIME', 'STACKCNT', 'TOTALEXP', 'LIVETIME')}}
    for key in ('BZERO', 'BSCALE', 'CHECKSUM', 'DATASUM'):
        header.remove(key, ignore_missing=True, remove_all=True)
    header['NVSOURCE'] = 'seestar_stack'
    header['NVCONV'] = CONVERSION
    header['LIVETIME'] = total
    return data, header, metadata


def _atomic_json(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2, default=str), encoding='utf-8')
    os.replace(temp, path)


def _read_source(library, storage_target, filename):
    """Read one stable source, without allocating a run or holding queue locks."""
    canonical, source = resolve_source(library, storage_target, filename)
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        before = os.fstat(stream.fileno())
        raw = stream.read()
        after = os.fstat(stream.fileno())
    def identity(stat):
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    if source.is_symlink() or identity(before) != identity(after) or identity(after) != identity(source.stat()):
        raise ValueError('Native source changed while being read')
    return canonical, source, raw, identity(before), identity(after)


def validate_source(library, storage_target, filename):
    canonical, source, raw, before, after = _read_source(library, storage_target, filename)
    decode(raw)
    return dict(version=1, canonical_target=canonical, storage_target=storage_target,
                filename=filename, original_sha256=hashlib.sha256(raw).hexdigest(),
                conversion_version=CONVERSION, source_stat_before=before,
                source_stat_after=after)


def validate_payload(item):
    """Validate persisted data before scheduling; never guess legacy native inputs."""
    import re
    payload = (item.get('extra_params') or {}).get('native')
    if not isinstance(payload, dict) or type(payload.get('version')) is not int or payload.get('version') != 1:
        raise ValueError('Missing or unsupported native queue payload')
    if payload.get('conversion_version') != CONVERSION:
        raise ValueError('Unsupported native conversion version')
    for key in ('canonical_target', 'storage_target', 'filename'):
        value = payload.get(key)
        if not isinstance(value, str) or not value or Path(value).name != value or value in ('.', '..'):
            raise ValueError('Invalid native queue identity')
    if item.get('target') != payload['canonical_target'] or item.get('source_file') != payload['filename']:
        raise ValueError('Native queue identity disagrees with job')
    from nas_server.fits_products import _NATIVE_RE
    if not _NATIVE_RE.match(payload['filename']):
        raise ValueError('Invalid native filename')
    if not re.fullmatch('[0-9a-f]{64}', str(payload.get('original_sha256', ''))):
        raise ValueError('Invalid native source digest')
    for key in ('source_stat_before', 'source_stat_after'):
        stat = payload.get(key)
        if not isinstance(stat, (list, tuple)) or len(stat) != 5 or any(type(v) is not int or v < 0 for v in stat):
            raise ValueError('Invalid native source stat evidence')
    if payload['source_stat_before'] != payload['source_stat_after']:
        raise ValueError('Native source stat evidence disagrees')
    return payload


def queue_identity(item):
    p = validate_payload(item)
    return tuple(p[k] for k in ('canonical_target', 'storage_target', 'filename',
                               'original_sha256', 'conversion_version'))


def prepare(library, storage_target, filename):
    """Open once, hash exactly those bytes, validate, and atomically publish input."""
    from astropy.io import fits
    canonical, source, raw, before, after = _read_source(library, storage_target, filename)
    data, header, metadata = decode(raw)
    parent = Path(library).resolve() / canonical / '_native_runs'
    if parent.is_symlink():
        raise ValueError('Native run namespace must not be a symlink')
    parent.mkdir(parents=True, exist_ok=True)
    run = parent / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid4().hex[:8])
    run.mkdir()
    try:
        pending = run / '.input.pending'
        pending.mkdir()
        snapshot = pending / 'source.fit'
        fits.PrimaryHDU(data, header).writeto(snapshot)
        receipt = dict(metadata, input_provenance='seestar_stack', canonical_target=canonical,
                       storage_target=storage_target, source_path=str(source),
                       original_sha256=hashlib.sha256(raw).hexdigest(),
                       snapshot_sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                       conversion_version=CONVERSION,
                       source_stat_before=before, source_stat_after=after)
        _atomic_json(pending / 'receipt.json', receipt)
        os.replace(pending, run / 'input')
    except Exception as exc:
        import shutil
        shutil.rmtree(run / '.input.pending', ignore_errors=True)
        shutil.rmtree(run / 'input', ignore_errors=True)
        _atomic_json(run / 'result.json', {'ok': False, 'error': str(exc)})
        raise
    return run, receipt


def eligible(path):
    """Read-only eligibility; invalid/unknown families never offer processing."""
    try:
        decode(Path(path).read_bytes())
        return True
    except Exception:
        return False


def native_crop(input_path, output_path, **kwargs):
    """Use existing artifact crop, never a canonical target's saved crop/history."""
    import numpy as np
    from astropy.io import fits
    from nas_server.seti_astro import _artifact_trim_bounds, _crop_to_file
    data, header = fits.getdata(input_path, header=True)
    bounds = _artifact_trim_bounds(data)
    t, b, l, r = bounds
    cropped = data[:, t:b, l:r]
    if not cropped.size or not np.isfinite(cropped).all() or np.any(np.all(cropped == 0, axis=0)):
        raise ValueError('Native crop has unsafe remaining support; manual policy required')
    _crop_to_file(data, header, *bounds, output_path)
    return {'ok': True, 'output_path': str(output_path), 'native_crop_bounds': bounds,
            'support_fraction': 1.0, 'method': 'artifact', 'storage_isolated': True}


def run_native(run, receipt):
    from nas_server.auto_process import auto_process
    from nas_server.queue_manager import _resolve_workflow
    result = auto_process(receipt['canonical_target'],
                          workflow=_resolve_workflow(receipt['canonical_target'], 'auto'),
                          _native_run=(run, receipt))
    _atomic_json(run / 'result.json', dict(result, input_provenance=receipt))
    return result


def list_runs(library, canonical):
    if Path(canonical).name != canonical or canonical in ('.', '..'):
        return []
    parent = Path(library) / canonical / '_native_runs'
    if parent.is_symlink() or not parent.resolve().is_relative_to(Path(library).resolve()):
        return []
    results = []
    for path in sorted(parent.glob('*/input/receipt.json'), reverse=True):
        try:
            receipt = json.loads(path.read_text())
            result_path = path.parent.parent / 'result.json'
            result = json.loads(result_path.read_text()) if result_path.exists() else {}
            results.append({'id': path.parent.parent.name, 'receipt': receipt, 'result': result})
        except (OSError, ValueError):
            continue
    return results
