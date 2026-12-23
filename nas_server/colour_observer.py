"""Passive broadband colour diagnostic; never a decision or pixel correction.

Masks and valid support freeze once on the calibration grid. No registration is
inferred from WCS, shape or a visually plausible orientation. An unqualified
artifact is unavailable. Consumers may supply a verified identity-grid receipt;
this observer does not manufacture such receipts for third-party engines.
"""
from __future__ import annotations

import numpy as np

SCHEMA = 'colour-observer/1'
MAX_SAMPLES = 262144


def unavailable(reason):
    return {'status': 'unavailable', 'reason': reason, 'g_r': None,
            'b_r': None, 'delta_vs_cc': None}


def _measure(image, obj, sky, support, min_pixels=64):
    # Reuse the #1161 estimator, with frozen reference support rather than an
    # online intersection that would silently change the measured population.
    from scripts.research.colour_drift_probe import measure
    return measure(image, obj, sky, support, min_pixels=min_pixels)


class FrozenColourObserver:
    """Bounded sampled CC-grid masks and paired spatial-block diagnostics.

    Coordinates and angular scale must come from a qualified celestial solution
    and catalogue centre. Sampling is fixed, deterministic and recorded. A FITS
    reader must slice before copying, rather than load an unbounded image here.
    """
    def __init__(self, image, radius_arcmin, *, saturation=1., block_grid=4, frozen_masks=None):
        image = np.asarray(image, dtype=float)
        if image.ndim != 3 or image.shape[-1] != 3 or image.shape[0]*image.shape[1] > MAX_SAMPLES:
            raise ValueError('bounded H,W,RGB reference required')
        if radius_arcmin.shape != image.shape[:2] or not np.isfinite(saturation):
            raise ValueError('aligned radius and finite saturation required')
        self.shape = image.shape
        self.saturation = saturation
        self.reference = image.copy()
        finite = np.isfinite(image).all(2)
        unsaturated = (image < saturation).all(2)
        self.reference_exclusions = {
            'nonfinite_samples': int((~finite).sum()),
            'upper_clipped_samples': int((~unsaturated & finite).sum())}
        self.support = finite & unsaturated
        lum = image.mean(2)
        def freeze(region):
            region = region & self.support
            if not region.any():
                raise ValueError('empty reference region')
            return region & (lum < np.percentile(lum[region], 99))
        if frozen_masks is None:
            self.obj = freeze((radius_arcmin > .3) & (radius_arcmin < 2))
            self.sky = freeze(radius_arcmin > 6)
            self.support &= self.obj | self.sky
        else:
            self.obj, self.sky, self.support = (np.array(m, dtype=bool, copy=True) for m in frozen_masks)
            if any(m.shape != image.shape[:2] for m in (self.obj, self.sky, self.support)):
                raise ValueError('frozen masks must match reference grid')
        yy, xx = np.indices(image.shape[:2])
        # At most 16 blocks, independent of source image size.
        self.blocks = (yy * block_grid // image.shape[0])*block_grid + xx*block_grid//image.shape[1]
        self.ids = np.unique(self.blocks[(self.obj | self.sky) & self.support])
        self.baseline = _measure(image, self.obj, self.sky, self.support)

    def observe(self, image, *, verified_identity=False):
        if not verified_identity:
            return unavailable('unverified artifact lineage/orientation')
        image = np.asarray(image, dtype=float)
        if image.shape != self.shape:
            return unavailable('reference grid shape mismatch')
        occupied = (self.obj | self.sky) & self.support
        invalid = ~np.isfinite(image).all(2)
        clipped = (image >= self.saturation).any(2)
        diagnostic = {'support_policy': 'frozen-reference; any invalid support makes row unavailable',
                      'reference_counts': self.baseline['counts'],
                      'reference_exclusions': self.reference_exclusions,
                      'new_nonfinite_pixels': int((invalid & occupied).sum()),
                      'new_clipped_pixels': int((clipped & occupied).sum()),
                      'sample_shape': list(self.shape[:2])}
        if ((invalid | clipped) & occupied).any():
            return dict(unavailable('invalid or newly clipped frozen support'), **diagnostic)
        result = _measure(image, self.obj, self.sky, self.support)
        if result['status'] != 'available' or self.baseline['status'] != 'available':
            return dict(unavailable(result.get('reason', 'calibration baseline unavailable')), **diagnostic)
        ratios = np.array(result['gr_br_gb'][:2])
        base = np.array(self.baseline['gr_br_gb'][:2])
        paired, sky_samples, red_samples, ratio_samples = [], [], [], []
        for b in self.ids:
            support = self.support & (self.blocks != b)
            now = _measure(image, self.obj, self.sky, support)
            cc = _measure(self.reference, self.obj, self.sky, support)
            if now['status'] != 'available' or cc['status'] != 'available':
                break
            paired.append(np.array(now['gr_br_gb'][:2])-cc['gr_br_gb'][:2])
            ratio_samples.append(now['gr_br_gb'][:2])
            sky_samples.append(now['sky_rgb'])
            red_samples.append(now['net_rgb'][0])
        uncertainty = {'status': 'unavailable', 'reason': 'unsupported spatial blocks'}
        if len(paired) == len(self.ids) and len(paired) >= 4:
            def se(values):
                values = np.asarray(values)
                return np.sqrt((len(values)-1)/len(values)*((values-values.mean(0))**2).sum(0)).tolist()
            uncertainty = {'status': 'available', 'method': 'paired-delete-spatial-block-jackknife',
                           'blocks': len(paired), 'delta_se': se(paired), 'ratio_se': se(ratio_samples),
                           'sky_rgb_se': se(sky_samples), 'net_red_se': se(red_samples)}
        return dict(diagnostic, status='available', g_r=float(ratios[0]), b_r=float(ratios[1]),
                    delta_vs_cc={'g_r': float(ratios[0]-base[0]), 'b_r': float(ratios[1]-base[1])},
                    net_rgb=result['net_rgb'], sky_rgb=result['sky_rgb'], uncertainty=uncertainty)


def sampled_fits(path, *, centre=None):
    """Read <=512x512 RGB samples using FITS memmap; no full-frame float copy."""
    from astropy.io import fits
    from astropy.wcs import WCS
    with fits.open(path, memmap=True, do_not_scale_image_data=True) as hd:
        header = hd[0].header
        if header.get('BSCALE', 1) != 1 or header.get('BZERO', 0) != 0:
            raise ValueError('scaled FITS not qualified')
        d = hd[0].data
        if d.ndim != 3:
            raise ValueError('RGB required')
        if d.shape[0] == 3:
            d = np.moveaxis(d, 0, -1)
        if d.shape[-1] != 3:
            raise ValueError('RGB required')
        stride = max(1, int(np.ceil(max(d.shape[:2])/512)))
        image = np.array(d[::stride, ::stride], dtype=float)
        radius = None
        if centre is not None:
            w = WCS(header, naxis=2)
            if not w.has_celestial:
                raise ValueError('celestial solution unavailable')
            x0, y0 = w.world_to_pixel_values(*centre)
            scale = np.sqrt(abs(np.linalg.det(w.pixel_scale_matrix)))*60
            if not np.isfinite([x0, y0, scale]).all() or scale <= 0:
                raise ValueError('invalid catalogue geometry')
            y, x = np.indices(image.shape[:2])
            radius = np.hypot(x*stride-x0, y*stride-y0)*scale
        return image, radius, {'stride': stride, 'source_shape': list(d.shape)}
