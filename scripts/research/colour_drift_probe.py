#!/usr/bin/env python3
"""Read-only #1159 artifact inventory and frozen-mask estimator.

Inventory only explicitly supplied run directories (no library/acceptance-set scan).
JSON goes to stdout. Missing qualification is unavailable, never a neutral colour.
The estimator accepts H,W,RGB arrays already transported to one proven reference
grid; callers must establish registration, filter, geometry and domain provenance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def fits_metadata(path):
    """Header-only metadata; presence of WCS is not registration proof."""
    try:
        from astropy.io import fits
        header = fits.getheader(path)
        keys = ('NAXIS', 'NAXIS1', 'NAXIS2', 'NAXIS3', 'BITPIX', 'FILTER',
                'CTYPE1', 'CTYPE2', 'CRPIX1', 'CRPIX2', 'CRVAL1', 'CRVAL2',
                'CD1_1', 'CD1_2', 'CD2_1', 'CD2_2', 'CDELT1', 'CDELT2',
                'COLORSPC', 'BUNIT')
        return {'status': 'header-only', 'cards': {k: header[k] for k in keys if k in header}}
    except (ImportError, OSError, ValueError) as exc:
        return {'status': 'unavailable', 'reason': type(exc).__name__}


def inventory(run):
    """Freeze saved files and recorded chronology without inferring accepted outputs."""
    run = Path(run).resolve()
    log = json.loads((run / 'run.log').read_text())
    records = log.get('step_records', [])
    stretch = next((s for s in records if s.get('step') == 'stretch'), {})
    files = []
    for path in sorted(run.iterdir()):
        if path.is_file() and path.suffix.lower() in {'.fit', '.fits'}:
            files.append({'name': path.name, 'bytes': path.stat().st_size,
                          'sha256': sha256(path), 'metadata': fits_metadata(path)})
    # No preview-to-FITS mapping: numbering/renaming is not lineage evidence.
    steps = [{k: s[k] for k in ('step', 'type', 'skipped', 'fn_name', 'params',
              'input_path', 'winner', 'delivered_winner', 'delivered_path',
              'overrides', 'stat_linked', 'spcc_failed', 'color_cal') if k in s}
             for s in records]
    report = log.get('report_grade', {})
    grade = report.get('dimensions', {}).get('color_balance')
    final = run / 'final.fit'
    actual_hash = sha256(final) if final.exists() else None
    grade_hash = report.get('artifact_sha256')
    source = {}
    if len(run.parents) >= 5:
        lane = run.parents[4]
        manifest = lane / 'manifest.json'
        if manifest.exists():
            original = json.loads(manifest.read_text())
            source = {'manifest_sha256': sha256(manifest), 'revision': original.get('revision'),
                      'inputs': {k: v for k, v in original.get('artifacts', {}).items()
                                 if k.endswith(('.fits', '.fit'))}}
    candidates = []
    for variant in stretch.get('variants', []):
        name = variant.get('id')
        matches = [f['name'] for f in files if f['name'].endswith(f'auto_stretch_{name}.fit')]
        candidates.append({'method': name, 'saved_matches': matches,
                           'measurement': 'unavailable: cohort/masks/alignment not qualified'})
    return {'run': str(run), 'target': log.get('target'),
            'workflow': log.get('workflow'), 'workflow_version': log.get('workflow_version'),
            'run_log_sha256': sha256(run / 'run.log'), 'source': source,
            'steps_applied': log.get('steps_applied'), 'recorded_chronology': steps,
            'final_delivery_override': log.get('final_delivery_override'),
            'final_sha256': actual_hash, 'report_grade_schema': report.get('schema_version'),
            'report_grade_scale': report.get('scale'), 'report_grade_coverage': report.get('coverage'),
            'color_balance': grade, 'grade_hash_matches_final': bool(actual_hash and actual_hash == grade_hash),
            'saved_science_artifacts': files, 'stretch_candidates': candidates,
            'qualification': {'status': 'unavailable', 'reasons': [
                'capture-filter and palette provenance not frozen',
                'reference geometry, fixed stars and defensible sky not frozen',
                'cross-artifact registration and common coverage not proven',
                'per-artifact linearity, signal component and working colour space not frozen']}}


def measure(image, object_mask, sky_mask, valid, *, min_signal=1e-6, min_pixels=64):
    """Ratio of regional medians; complementary paired-pixel log chromaticity.

    valid is a *common across all compared artifacts*, channel-common boolean mask
    (finite and unsaturated in all channels). No clipping/normalizing here.
    min_signal is a declared units-dependent floor, not a fitted cast tolerance.
    """
    import numpy as np
    image = np.asarray(image, dtype=float)
    masks = [np.asarray(m, dtype=bool) for m in (object_mask, sky_mask, valid)]
    if image.ndim != 3 or image.shape[2] != 3 or any(m.shape != image.shape[:2] for m in masks):
        raise ValueError('expected H,W,RGB and aligned H,W masks')
    obj, sky, valid = masks
    if (obj & sky).any() or min_signal <= 0 or min_pixels < 1:
        raise ValueError('disjoint regions and positive support policy required')
    if not np.isfinite(image[valid]).all():
        raise ValueError('common valid mask includes nonfinite data')
    counts = {'object': int((obj & valid).sum()), 'sky': int((sky & valid).sum())}
    out = {'counts': counts, 'excluded_fraction': {
        key: float(1 - (mask & valid).sum() / max(1, mask.sum()))
        for key, mask in [('object', obj), ('sky', sky)]}}
    if min(counts.values()) < min_pixels:
        return dict(out, status='unavailable', reason='insufficient common support')
    om = np.median(image[obj & valid], axis=0)
    sm = np.median(image[sky & valid], axis=0)
    net = om - sm
    out.update(object_rgb=om.tolist(), sky_rgb=sm.tolist(), net_rgb=net.tolist())
    if (sm > min_signal).all():
        out['sky_gr_br'] = [float(sm[1]/sm[0]), float(sm[2]/sm[0])]
    if not (net > min_signal).all():
        return dict(out, status='unavailable', reason='weak or negative net signal')
    ratios = np.array([net[1]/net[0], net[2]/net[0], net[1]/net[2]])
    pixels = image[obj & valid] - sm
    supported = (pixels > min_signal).all(axis=1)
    out['paired_positive_pixels'] = int(supported.sum())
    if supported.any():
        p = pixels[supported]
        out['paired_log_gr_br_gb'] = np.median(np.log(np.stack(
            (p[:, 1]/p[:, 0], p[:, 2]/p[:, 0], p[:, 1]/p[:, 2]), axis=1)), axis=0).tolist()
    return dict(out, status='available', gr_br_gb=ratios.tolist(), log_gr_br_gb=np.log(ratios).tolist())


def common_valid(images, *, saturation):
    """Freeze finite, channel-common, upper-unsaturated coverage across a sequence."""
    import numpy as np
    if not images or not np.isfinite(saturation):
        raise ValueError('images and finite declared saturation required')
    shape = images[0].shape
    if len(shape) != 3 or shape[2] != 3 or any(im.shape != shape for im in images):
        raise ValueError('transport images to a proven common RGB grid first')
    return np.logical_and.reduce([np.isfinite(im).all(axis=2) & (im < saturation).all(axis=2)
                                  for im in images])


def block_diagnostic(image, obj, sky, valid, *, block_size=32, **policy):
    """Delete-one spatial-block jackknife diagnostic, not independent-pixel errors.

    Recompute both medians after dropping each occupied block; report log-ratio
    standard errors only when >=4 blocks and every replicate is supported.
    Block size is in reference pixels and must be fixed before comparing methods.
    """
    import numpy as np
    if block_size < 1:
        raise ValueError('positive block size required')
    yy, xx = np.indices(valid.shape)
    ids = (yy // block_size) * ((valid.shape[1] + block_size - 1)//block_size) + xx//block_size
    blocks = np.unique(ids[(obj | sky) & valid])
    if len(blocks) < 4:
        return {'status': 'unavailable', 'reason': 'fewer than four spatial blocks'}
    replicates = [measure(image, obj, sky, valid & (ids != b), **policy) for b in blocks]
    if any(r['status'] != 'available' for r in replicates):
        return {'status': 'unavailable', 'reason': 'unsupported delete-block replicate'}
    logs = np.array([r['log_gr_br_gb'] for r in replicates])
    se = np.sqrt((len(blocks)-1)/len(blocks) * ((logs-logs.mean(axis=0))**2).sum(axis=0))
    return {'status': 'available', 'method': 'delete-one-spatial-block-jackknife',
            'blocks': len(blocks), 'block_size': block_size, 'log_ratio_se': se.tolist()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', type=Path, nargs='+', help='explicit run directories only')
    args = parser.parse_args()
    print(json.dumps({'schema': 'colour-drift-inventory/1', 'status': 'inventory-only',
                      'runs': [inventory(p) for p in args.runs]}, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
