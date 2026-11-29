"""Score stacking-experiment masters on common reprojected coverage (#1103).

Same method for every engine (the #1065 template):
  1. Linear float RGB master (XISF converted), copied to scratch, plate-solved fresh with ASTAP.
  2. Luminance reprojected nearest-neighbour onto the reference engine's grid; common = all finite.
  3. Each flux-matched to the reference by a robust linear fit on common sky.
  4. Shared star mask from the reference; sky = common & not star.
  5. Band-limited noise (difference-of-Gaussians bands) and 1-px neighbour noise correlation on sky.
  6. Star size/shape/count from NOVA's image_analyzer on each native master.
Usage: score.py SPEC.json   (SPEC: {"round": str, "ref": engine, "n": {engine: subs},
                             "outputs": {engine: path}, "out": dir})
"""
import json, shutil, sys
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS
from scipy import ndimage as ndi

sys.path.insert(0, "/home/USER/SeeStar-Database")
from nas_server.seti_astro import astap_solve           # noqa: E402
from nas_server.image_analyzer import analyze           # noqa: E402

BANDS = [(0, 1), (1, 2), (2, 4), (4, 8), (8, 16)]


def linear_rgb(path: str) -> np.ndarray:
    if path.endswith(".xisf"):
        from xisf import XISF
        d = XISF(path).read_image(0).astype(np.float32)          # H, W, C
        return np.moveaxis(d, -1, 0)
    d = fits.getdata(path).astype(np.float32)
    return d if d.shape[0] == 3 else np.moveaxis(d, -1, 0)


def lum(d):
    return 0.2126 * d[0] + 0.7152 * d[1] + 0.0722 * d[2]


def main(spec_path):
    spec = json.load(open(spec_path))
    out = Path(spec["out"]); out.mkdir(parents=True, exist_ok=True)
    solved, native = {}, {}
    for eng, p in spec["outputs"].items():
        d = linear_rgb(p)
        f = out / f"{eng}.fits"
        # Solve a display-safe copy: remove each channel's pedestal and clip to
        # [0,1] (SyQon writes f64 with a ~0.01 pedestal and values >1, which
        # ASTAP reads as starless). Geometry is unchanged; measurement uses d.
        solve_copy = np.clip(d - np.percentile(d, 0.5, axis=(1, 2), keepdims=True), 0, 1)
        fits.writeto(f, solve_copy.astype(np.float32), overwrite=True)
        r = astap_solve(f, require_fresh=True)
        if not r.get("ok", r.get("success")):
            print(eng, "SOLVE FAILED", r); continue
        solved[eng] = f; native[eng] = d
        print(eng, "solved", d.shape, flush=True)
    ref = spec["ref"]
    rw = WCS(fits.getheader(solved[ref]), naxis=2)
    shape = native[ref].shape[1:]
    from reproject import reproject_interp
    L = {}
    for eng, f in solved.items():
        w = WCS(fits.getheader(f), naxis=2)
        L[eng] = reproject_interp((lum(native[eng]), w), rw, shape_out=shape, order="nearest-neighbor")[0]
    common = np.all([np.isfinite(v) & (v != 0) for v in L.values()], axis=0)
    common = ndi.binary_erosion(common, iterations=20)
    r = L[ref]
    med = np.median(r[common]); mad = 1.4826 * np.median(np.abs(r[common] - med))
    stars = ndi.binary_dilation(r > med + 5 * mad, iterations=4)
    sky = common & ~stars & (ndi.gaussian_filter(r, 8) < med + 3 * mad)
    res = {"round": spec["round"], "ref": ref, "common_frac": float(common.mean()),
           "sky_frac": float(sky.mean()), "engines": {}}
    for eng, v in L.items():
        v = np.where(common, v, np.nan)
        # Flux-match on signal-dominated pixels (galaxy/stars, unsaturated), each
        # relative to its own sky level. A fit over sky pixels is noise-dominated
        # and underestimates the scale (regression dilution).
        vs = np.nanmedian(v[sky])
        sig = common & (r > med + 20 * mad) & (r < np.percentile(r[common], 99.9))
        a = float(np.median((r[sig] - med) / np.clip(v[sig] - vs, 1e-12, None)))
        m = np.where(common, a * (v - vs) + med, med)
        bands = {}
        for lo, hi in BANDS:
            g_lo = m if lo == 0 else ndi.gaussian_filter(m, lo)
            band = g_lo - ndi.gaussian_filter(m, hi)
            x = band[sky]
            bands[f"{lo}-{hi}px"] = float(1.4826 * np.median(np.abs(x - np.median(x))))
        hp = m - ndi.gaussian_filter(m, 4)
        s2 = sky & np.roll(sky, 1, axis=1)
        corr = float(np.corrcoef(hp[s2], np.roll(hp, 1, axis=1)[s2])[0, 1])
        st = analyze(str(solved[eng])).get("psf", {})
        res["engines"][eng] = {"subs": spec["n"][eng], "flux_scale": float(a),
                               "band_noise": bands, "neighbour_corr": corr,
                               "fwhm": st.get("fwhm_median"), "ecc": st.get("eccentricity"),
                               "stars": st.get("star_count")}
        print(eng, json.dumps(res["engines"][eng]), flush=True)
    json.dump(res, open(out / "scores.json", "w"), indent=1)


if __name__ == "__main__":
    main(sys.argv[1])
