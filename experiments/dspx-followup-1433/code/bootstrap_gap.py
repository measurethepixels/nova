#!/usr/bin/env python3
"""#1433 follow-up PREREG §5 "also reported": block-paired uncertainty of the 2-4 px noise gap (descriptive only;
it never overrides the resolution rule).

Rebuilds score.py's exact arrays from a finished scoring dir (the solved copies <eng>.fits it left there and the
native masters named in score_spec.json), using score.py's own linear_rgb/lum and the same steps (nearest-neighbour
reprojection onto the reference grid, 20-px eroded common coverage, reference star mask, sky mask, flux match,
2-4 px DoG band). GUARD (can fail): the rebuilt per-engine 2-4 px sigma must equal scores.json to 1e-9 relative,
otherwise the script exits 3 and reports nothing.
Bootstrap: 64 px blocks over common coverage that contain sky pixels; 2,000 resamples of blocks with replacement,
seed 1433, the SAME block draw for arm and reference (paired); per resample gap = 100*(MADsigma_arm/MADsigma_ref - 1).
Reports the 2.5/50/97.5 percentiles.
Usage: bootstrap_gap.py SCORING_SET_DIR OUT_JSON"""
import json, sys
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from scipy import ndimage as ndi

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "scorer"))
import score  # noqa: E402  (pinned score.py: linear_rgb, lum)

BLOCK, NBOOT, SEED = 64, 2000, 1433


def madsig(x):
    m = np.median(x)
    return 1.4826 * np.median(np.abs(x - m))


def main(d, out_json):
    d = Path(d)
    spec = json.load(open(d / "score_spec.json")); sc = json.load(open(d / "scores.json"))
    ref = spec["ref"]
    native = {e: score.linear_rgb(p) for e, p in spec["outputs"].items()}
    rw = WCS(fits.getheader(d / f"{ref}.fits"), naxis=2); shape = native[ref].shape[1:]
    from reproject import reproject_interp
    L = {e: reproject_interp((score.lum(native[e]), WCS(fits.getheader(d / f"{e}.fits"), naxis=2)), rw,
                             shape_out=shape, order="nearest-neighbor")[0] for e in native}
    common = np.all([np.isfinite(v) & (v != 0) for v in L.values()], axis=0)
    common = ndi.binary_erosion(common, iterations=20)
    r = L[ref]
    med = np.median(r[common]); mad = 1.4826 * np.median(np.abs(r[common] - med))
    stars = ndi.binary_dilation(r > med + 5 * mad, iterations=4)
    sky = common & ~stars & (ndi.gaussian_filter(r, 8) < med + 3 * mad)
    band = {}
    for e, v in L.items():
        v = np.where(common, v, np.nan)
        vs = np.nanmedian(v[sky])
        sig = common & (r > med + 20 * mad) & (r < np.percentile(r[common], 99.9))
        a = float(np.median((r[sig] - med) / np.clip(v[sig] - vs, 1e-12, None)))
        m = np.where(common, a * (v - vs) + med, med)
        band[e] = ndi.gaussian_filter(m, 2) - ndi.gaussian_filter(m, 4)
        got, want = madsig(band[e][sky]), sc["engines"][e]["band_noise"]["2-4px"]
        if abs(got - want) > 1e-9 * abs(want):
            print(f"GUARD FAILED: {e} rebuilt 2-4px sigma {got!r} != scores.json {want!r}"); return 3
    H, W = shape
    by, bx = np.indices(shape)
    bid = (by // BLOCK) * ((W + BLOCK - 1) // BLOCK) + (bx // BLOCK)
    ids = bid[sky]; order = np.argsort(ids, kind="stable"); ids_s = ids[order]
    uniq, start = np.unique(ids_s, return_index=True); end = np.r_[start[1:], len(ids_s)]
    vals = {e: band[e][sky][order] for e in band}
    rng = np.random.default_rng(SEED)
    res = {"set": spec["round"], "ref": ref, "blocks": int(len(uniq)), "sky_px": int(sky.sum()),
           "block_px": BLOCK, "n_boot": NBOOT, "seed": SEED, "guard": "rebuilt 2-4px sigma == scores.json", "arms": {}}
    draws = [rng.integers(0, len(uniq), len(uniq)) for _ in range(NBOOT)]
    for e in band:
        if e == ref:
            continue
        gaps = []
        for dr in draws:
            idx = np.concatenate([np.arange(start[k], end[k]) for k in dr])
            gaps.append(100 * (madsig(vals[e][idx]) / madsig(vals[ref][idx]) - 1))
        g = np.array(gaps)
        point = 100 * (sc["engines"][e]["band_noise"]["2-4px"] / sc["engines"][ref]["band_noise"]["2-4px"] - 1)
        res["arms"][e] = {"gap_point_pct": round(point, 3),
                          "boot_pct_2.5_50_97.5": [round(float(x), 3) for x in np.percentile(g, [2.5, 50, 97.5])]}
        print(spec["round"], e, res["arms"][e], flush=True)
    json.dump(res, open(out_json, "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
