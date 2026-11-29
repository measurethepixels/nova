"""#1433 prereg §7: region masks from the PRE-EXISTING #1413 Siril Round-B masters only.

No #1433 cohort output is read. Each input is hash-checked against its #1413 run receipt. Masks are on the
master's own pixel grid; carrying them to each engine's grid is a later, separate WCS step (§7).

Regions (disjoint, in this priority order): edge > star_core > star_annulus > subject > sky.
  coverage     : all three channels finite and > 0
  edge         : coverage minus coverage eroded by EDGE_PX
  star_core    : SEP detections at > STAR_SIGMA on the background-subtracted green channel, inside eroded
                 coverage, excluding extended detections (FWHM > EXTENDED_K x median FWHM); radius CORE_K x
                 FWHM, with FWHM = 2.3548 x sqrt((a^2 + b^2) / 2)
  star_annulus : CORE_K..ANNULUS_K x FWHM around the same detections
  bright catch : pixels above BRIGHT_PCT (eroded coverage) in small components are added to star_core /
                 star_annulus by distance (CORE_K / ANNULUS_K x median FWHM); bright subject cores stay subject
                 only if their component is at least SUBJECT_MIN_PX
  subject      : green smoothed with gaussian(SUBJECT_SMOOTH) above sky_median + SUBJECT_K x sky_sigma of that
                 smoothed image, where sky median and sigma (1.4826 MAD) come from eroded coverage minus star
                 regions; connected components of at least SUBJECT_MIN_PX kept
  sky          : the rest of eroded coverage
Usage: make_region_masks.py <out_dir>
"""
import hashlib, json, re, sys
from pathlib import Path
import numpy as np
from astropy.io import fits
from scipy import ndimage as ndi
import sep

COHORT = Path('/mnt/nas_data/SeeStar/_analysis/dspx-exp-20261120/cohort')
INPUTS = {'m51': COHORT/'m51/m51_siril_B_20261121-005025', 'ngc281': COHORT/'ngc281/ngc281_siril_B_20261121-020825'}
EDGE_PX, STAR_SIGMA, CORE_K, ANNULUS_K = 64, 10.0, 1.5, 4.0
SUBJECT_SMOOTH, SUBJECT_K, SUBJECT_MIN_PX = 8.0, 5.0, 8000
EXTENDED_K = 4.0
BRIGHT_PCT = 99.95   # bright-star catch: SEP can miss/deblend saturated stars
PARAMS = dict(EDGE_PX=EDGE_PX, STAR_SIGMA=STAR_SIGMA, CORE_K=CORE_K, ANNULUS_K=ANNULUS_K,
              SUBJECT_SMOOTH=SUBJECT_SMOOTH, SUBJECT_K=SUBJECT_K, SUBJECT_MIN_PX=SUBJECT_MIN_PX, EXTENDED_K=EXTENDED_K, BRIGHT_PCT=BRIGHT_PCT)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


RESULTS = Path(__file__).resolve().parents[1]/'results'


def receipt_hash(run):
    """Hash check against the #1413 run receipt committed on this branch (results/<target>/receipt_<run>.json)."""
    target = run.name.split('_')[0]
    text = (RESULTS/target/f'receipt_{run.name}.json').read_text()
    return re.findall(r'[0-9a-f]{64}', text)


def masks_for(run):
    f = run/'result.fit'
    h = sha(f)
    recorded = receipt_hash(run)
    if h not in recorded:
        raise SystemExit(f'STOP: {f} sha {h} not in its #1413 receipt {recorded}')
    a = np.asarray(fits.getdata(f), dtype=np.float64)
    if a.ndim == 3 and a.shape[0] != 3: a = np.moveaxis(a, -1, 0)
    g = np.ascontiguousarray(a[1])
    cov = np.all(np.isfinite(a) & (a > 0), axis=0)
    inner = ndi.binary_erosion(cov, iterations=EDGE_PX)
    edge = cov & ~inner
    gg = np.where(cov, g, 0.0).astype(np.float32)
    bkg = sep.Background(gg, mask=~cov, bw=64, bh=64)
    sub = gg - bkg.back()
    objs = sep.extract(sub, STAR_SIGMA, err=bkg.globalrms, mask=~inner)
    yy, xx = np.mgrid[0:g.shape[0], 0:g.shape[1]]
    core = np.zeros(g.shape, bool); ann = np.zeros(g.shape, bool)
    fw = 2.3548*np.sqrt((objs['a']**2 + objs['b']**2)/2)
    n_extended = int((fw > EXTENDED_K*np.median(fw)).sum())
    keep = fw <= EXTENDED_K*np.median(fw)   # extended detections (galaxies, nebula knots) are not stars
    objs, fw = objs[keep], fw[keep]
    for o, w in zip(objs, fw):
        r_out = ANNULUS_K*w
        y0, y1 = int(max(0, o['y']-r_out-1)), int(min(g.shape[0], o['y']+r_out+2))
        x0, x1 = int(max(0, o['x']-r_out-1)), int(min(g.shape[1], o['x']+r_out+2))
        d = np.hypot(yy[y0:y1, x0:x1]-o['y'], xx[y0:y1, x0:x1]-o['x'])
        core[y0:y1, x0:x1] |= d <= CORE_K*w
        ann[y0:y1, x0:x1] |= d <= r_out
    # bright-star catch (not subject): pixels above BRIGHT_PCT of eroded coverage, in components smaller than
    # SUBJECT_MIN_PX, grown by CORE_K and ANNULUS_K x median FWHM
    wmed = float(np.median(fw)) if len(fw) else 3.0
    br = inner & (g > np.percentile(g[inner], BRIGHT_PCT))
    lab_b, nb = ndi.label(br)
    if nb:
        sz = ndi.sum(br, lab_b, range(1, nb+1))
        br = np.isin(lab_b, 1 + np.flatnonzero(sz < SUBJECT_MIN_PX))
    dist = ndi.distance_transform_edt(~br)
    n_bright_components = int(nb)
    core |= dist <= CORE_K*wmed
    ann |= dist <= ANNULUS_K*wmed
    ann &= ~core
    sm = ndi.gaussian_filter(np.where(cov, g, np.median(g[cov])), SUBJECT_SMOOTH)
    ref = inner & ~core & ~ann
    med = np.median(sm[ref]); sig = 1.4826*np.median(np.abs(sm[ref]-med))
    subj = (sm > med + SUBJECT_K*sig) & inner
    lab, n = ndi.label(subj)
    if n:
        sizes = ndi.sum(subj, lab, range(1, n+1))
        subj = np.isin(lab, 1 + np.flatnonzero(sizes >= SUBJECT_MIN_PX))
    out = {'edge': edge}
    out['star_core'] = core & inner
    out['star_annulus'] = ann & inner & ~out['star_core']
    out['subject'] = subj & ~out['star_core'] & ~out['star_annulus']
    out['sky'] = inner & ~out['star_core'] & ~out['star_annulus'] & ~out['subject']
    out['coverage'] = cov
    stack = sum(out[k].astype(int) for k in ('edge', 'star_core', 'star_annulus', 'subject', 'sky'))
    assert (stack[cov] == 1).all() and (stack[~cov] == 0).all(), 'regions must partition coverage'
    info = dict(input=str(f), input_sha256=h, shape=list(g.shape), n_stars=int(len(objs)), n_extended_excluded=n_extended, n_bright_components=n_bright_components,
                median_fwhm_px=float(np.median(fw)) if len(fw) else None,
                subject_threshold=dict(sky_median=float(med), sky_sigma=float(sig)),
                pixels={k: int(v.sum()) for k, v in out.items()})
    return out, info


def main():
    od = Path(sys.argv[1]); od.mkdir(parents=True, exist_ok=False)
    rec = {'script_sha256': sha(__file__), 'params': PARAMS, 'sep_version': sep.__version__, 'targets': {}}
    for t, run in INPUTS.items():
        m, info = masks_for(run)
        p = od/f'{t}_regions.npz'
        np.savez_compressed(p, **{k: v for k, v in m.items()})
        info['npz_sha256'] = sha(p)
        info['array_sha256'] = {k: hashlib.sha256(np.packbits(v).tobytes()).hexdigest() for k, v in m.items()}
        rec['targets'][t] = info
        print(t, json.dumps(info['pixels']), 'stars', info['n_stars'])
    (od/'region_masks_receipt.json').write_text(json.dumps(rec, indent=1))


if __name__ == '__main__':
    main()
