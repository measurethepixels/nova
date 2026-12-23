"""Mask policy and durable evidence; no production I/O at import time."""
from pathlib import Path
import hashlib
import numpy as np

REQUIRED_MASKS = frozenset({'clahe', 'curves', 'color_boost', 'hdr_compression',
                          'dark_enhance', 'lhe', 'color_sat', 'curves_pi', 'hdrmt', 'usm'})


def mask_policy(name, params):
    name = 'curves_pi' if name == 'pi_curves' else name
    if name == 'color_boost' and params.get('preset') == 'nbn':
        return 'nbn'
    return 'required' if name in REQUIRED_MASKS else 'none'


def evidence(source, weights, params, engine='python-blend'):
    source = Path(source)
    w = np.asarray(weights)
    if w.ndim == 3 and w.shape[0] == 1:
        w = w[0]
    if w.ndim != 2 or not np.isfinite(w).all() or np.any((w < 0) | (w > 1)):
        raise ValueError('invalid applied mask weights')
    from astropy.io import fits
    header = fits.getheader(source)
    if w.shape != (header['NAXIS2'], header['NAXIS1']):
        raise ValueError('mask/source grid mismatch')
    digest = hashlib.sha256()
    with source.open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            digest.update(block)
    return {'implementation': 'python-smoothstep-v1' if engine == 'python-blend' else 'pi-range-v1',
            'ignored_parameters': ['blur'] if engine == 'python-blend' else [],
            'status': 'applied' , 'kind': 'luminance', 'engine': engine,
            'parameters': dict(params), 'source_sha256': digest.hexdigest(),
            'source_path': str(source), 'shape': list(w.shape),
            'mean_weight': float(w.mean()), 'fraction_above_half': float((w > .5).mean()),
            'weights_sha256': hashlib.sha256(w.astype('<f4').tobytes()).hexdigest()}


def preview(weights, path):
    from PIL import Image
    try:
        image = Image.fromarray((np.asarray(weights).squeeze()*255).round().astype('uint8'))
        image.thumbnail((320, 320))
        image.save(path)
        return {'status': 'written', 'path': str(path)}
    except Exception as exc:
        return {'status': 'failed', 'error': str(exc)}


def apply_required(source, candidate, name, params, masks):
    """Return evidence or raise; caller must retain source on any failure."""
    policy = mask_policy(name, params)
    if policy == 'nbn':
        return {'status': 'none', 'policy': 'nbn'}
    key = 'curves_pi' if name == 'pi_curves' else name
    if policy == 'none' and not masks.get(key):
        return {'status': 'not_required'}
    if not masks.get(key):
        raise ValueError(f'required mask unavailable: {key}')
    from nas_server.experiments import _lum_mask_blend
    record = _lum_mask_blend(Path(source), Path(candidate), masks[key])
    if not isinstance(record, dict) or record.get('status') != 'applied':
        raise ValueError('mask application evidence unavailable')
    return record
