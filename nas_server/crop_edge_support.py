"""Bounded symmetric trimming of unsupported crop-edge slivers (#1285).

No synthesis/inpainting: every delivered science pixel must have real support.
Saved crop choices are never rewritten. The processing copy reports its trim.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

MAX_UNSUPPORTED_FRACTION = .002  # 0.2%, above the reported 0.14% sliver
MAX_TRIM_AREA_FRACTION = .02
MAX_ASPECT_RELATIVE_ERROR = .002  # integer-pixel approximation, <=0.2%


def supported_edge_bounds(valid):
    valid = np.asarray(valid, dtype=bool)
    if valid.ndim != 2 or not valid.size:
        raise ValueError('invalid crop support')
    h, w = valid.shape
    fraction = float(np.mean(~valid))
    if fraction == 0:
        return (0, h, 0, w)
    if fraction > MAX_UNSUPPORTED_FRACTION + 1e-12:
        raise ValueError('unsupported fraction exceeds edge-sliver limit')
    # Symmetric integer trims retain the exact centre. Search from largest
    # retained frame down; aspect may differ only by the declared pixel bound.
    best = None
    for y in range(math.ceil(h * MAX_TRIM_AREA_FRACTION / 2) + 1):
        nh = h - 2*y
        if nh <= 0:
            break
        ideal_x = w * y / h
        for x in {max(0, math.floor(ideal_x)), math.ceil(ideal_x)}:
            nw = w - 2*x
            if nw <= 0:
                continue
            loss = 1 - nh*nw/(h*w)
            if loss > MAX_TRIM_AREA_FRACTION + 1e-12:
                continue
            if abs((nw/nh)/(w/h)-1) > MAX_ASPECT_RELATIVE_ERROR:
                continue
            if valid[y:h-y, x:w-x].all():
                candidate = (nh*nw, y, x)
                if best is None or candidate[0] > best[0]:
                    best = candidate
    if best is None:
        raise ValueError('unsupported pixels cannot be removed within symmetric trim bounds')
    _, y, x = best
    return (y, h-y, x, w-x)


def trim_processing_crop(path):
    """Trim only the run's processing copy, preserving WCS and spatial HDUs."""
    from astropy.io import fits
    from astropy.wcs import WCS
    import os
    import tempfile

    path = Path(path)
    with fits.open(path, memmap=False) as hdul:
        data = hdul[0].data
        if data is None or data.ndim not in (2, 3):
            raise ValueError('unsupported science dimensions')
        shape = data.shape[-2:]
        valid = np.isfinite(data)
        if data.ndim == 3:
            valid = valid.all(axis=0)
        if 'VALIDITY' in hdul:
            if hdul['VALIDITY'].data.shape != shape:
                raise ValueError('validity grid mismatch')
            valid &= hdul['VALIDITY'].data.astype(bool)
        bounds = supported_edge_bounds(valid)
        top, bottom, left, right = bounds
        record = {'policy': 'symmetric-edge-trim-v1',
                  'original_shape': list(shape), 'bounds': list(bounds),
                  'unsupported_fraction_before': float(np.mean(~valid)),
                  'trimmed_area_fraction': 1-(bottom-top)*(right-left)/valid.size,
                  'centre_shift_pixels': [0, 0],
                  'aspect_relative_error': abs(((right-left)/(bottom-top))/(shape[1]/shape[0])-1),
                  'saved_choice_modified': False}
        if bounds == (0, shape[0], 0, shape[1]):
            return record
        copied = fits.HDUList([h.copy() for h in hdul])
    sl = (slice(top, bottom), slice(left, right))
    for hdu in copied:
        if (hdu.name != 'REPROJ_VALID' and hdu.data is not None
                and hdu.data.ndim >= 2 and hdu.data.shape[-2:] == shape):
            hdu.data = np.ascontiguousarray(hdu.data[..., sl[0], sl[1]])
            wcs = WCS(hdu.header, naxis=2)
            if wcs.has_celestial:
                new = wcs.slice(sl).to_header(relax=True)
                # Update all original WCS cards, leaving science/provenance intact.
                old_cards = set(wcs.to_header(relax=True))
                for key in list(hdu.header):
                    if key in old_cards or re.fullmatch(r'(?:CD|PC)\d+_\d+|CROTA\d+', key):
                        hdu.header.remove(key, ignore_missing=True, remove_all=True)
                hdu.header.update(new)
    copied[0].header['EDGEPOL'] = 'symmetric-edge-trim-v1'
    copied[0].header['EDGETOP'] = top
    copied[0].header['EDGELEFT'] = left
    copied[0].header['COVPATH'] = 'supported_edge_trim'
    copied[0].header['COVKEEP'] = 1-record['trimmed_area_fraction']
    if not np.isfinite(copied[0].data).all():
        raise ValueError('unsupported science survived trim')
    fd, temp = tempfile.mkstemp(prefix=path.name+'.edge-', suffix='.fit', dir=path.parent)
    os.close(fd)
    try:
        copied.writeto(temp, overwrite=True, output_verify='exception')
        os.chmod(temp, path.stat().st_mode & 0o777)
        os.replace(temp, path)
    finally:
        copied.close()
        Path(temp).unlink(missing_ok=True)
    return record
