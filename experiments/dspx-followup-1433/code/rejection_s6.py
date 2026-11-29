#!/usr/bin/env python3
"""#1433 follow-up PREREG §6 rejection analysis (as narrowed by smoke 2 + Codex 5738, v1.1 B). Descriptive only.

1. Cross-engine per-channel totals, low and high separately, each with its own denominator (all six drizzle sets):
   DSPX  : run report "rejected (low/high per channel)", "range rejection", "no data"; eligible = N*P - no_data - range.
   WBPP  : non-drizzle master's rejection_low/high images (fraction of N; N = WBPP's integration count) -> round(map*N).
           v1.1 B frozen rule: range_low = registered frames <= 0 (wbpp_range_low_counts.npz);
           outlier_low = round(low*N) - range_low; outlier_high = round(high*N); eligible = N*P - range_low.
           If ANY outlier_low < 0 (or the npz is missing) -> WBPP low is reported ONLY as combined (outlier + range)
           and like-for-like outlier-low comparisons with it are prohibited (v1.1 B).
   Siril : low/high rejmaps (fraction of N, post-drizzle grid) -> round(map*N); denominator nominal N*P (labelled).
2. Per-frame (DSPX only, full stacks): per-frame rejected low/high from the run report table, summarised.
3. Regional rates (WBPP and Siril only, full stacks, each engine SEPARATELY, no pooling): the frozen v1.2 masks
   are carried to each engine's map grid by WCS (nearest neighbour). Mask WCS = a fresh ASTAP solve of a scratch
   copy of the #1413 Siril master the masks were built from (original never solved); engine-grid WCS = the solved
   scratch copy of that engine's master on the same grid (scorer copies, or a fresh scratch solve).
Usage: rejection_s6.py COHORT_DIR SCORING_DIR MASK_DIR OUT_DIR"""
import glob, hashlib, json, os, re, sys
from pathlib import Path

import numpy as np
from astropy.io import fits
from astropy.wcs import WCS

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "scorer"))
import score  # noqa: E402  pinned: linear_rgb
sys.path.insert(0, "/home/USER/SeeStar-Database")
from nas_server.seti_astro import astap_solve  # noqa: E402
sys.path.insert(0, str(HERE))
from build_arms import RUNS  # noqa: E402

P = 1080 * 1920
MASK_SRC = {"m51": "/mnt/nas_data/SeeStar/_analysis/dspx-exp-20261120/cohort/m51/m51_siril_B_20261121-005025/result.fit",
            "ngc281": None}   # filled from the mask receipt
REGIONS = ("star_core", "star_annulus", "subject", "sky", "edge")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def solve_scratch(src_arr, out_fits):
    """score.py's solve method on a scratch copy: per-channel 0.5 pct pedestal removed, clipped to [0,1]."""
    if os.path.exists(out_fits) and fits.getheader(out_fits).get("CTYPE1"):
        return WCS(fits.getheader(out_fits), naxis=2)
    c = np.clip(src_arr - np.percentile(src_arr, 0.5, axis=(1, 2), keepdims=True), 0, 1)
    fits.writeto(out_fits, c.astype(np.float32), overwrite=True)
    r = astap_solve(Path(out_fits), require_fresh=True)
    if not r.get("ok", r.get("success")):
        raise SystemExit(f"solve failed for {out_fits}: {r}")
    return WCS(fits.getheader(out_fits), naxis=2)


def dspx_totals(run):
    rep = open(glob.glob(f"{run}/DSPX/run-report_*.txt")[0]).read()
    N = int(re.search(r"(\d+) frames, (\d+) integrated", rep).group(2))
    rej = [tuple(map(int, x.split("/"))) for x in re.search(r"rejected \(low/high per channel\): (.*)$", rep, re.M).group(1).split()]
    rng = [tuple(map(int, x.split("/"))) for x in re.search(r"range rejection \(low/high per channel\): ([^;]*);", rep, re.M).group(1).split()]
    nod = [int(x) for x in re.search(r"no data \(outside the registered frames, per channel\): (.*)$", rep, re.M).group(1).split()]
    out = []
    for c in range(3):
        elig = N * P - nod[c] - rng[c][0] - rng[c][1]
        out.append({"low": rej[c][0], "high": rej[c][1], "range_low": rng[c][0], "range_high": rng[c][1], "no_data": nod[c],
                    "eligible": elig, "low_pct": 100 * rej[c][0] / elig, "high_pct": 100 * rej[c][1] / elig})
    frames = re.findall(r"^\s+(Light_.*?\.fits?)\s+([\d.]+)\s+(\d+)\s+(\d+)\s+(\d+)\s+registered", rep, re.M)
    return N, out, [(f, float(w), int(lo), int(hi), int(nd)) for f, w, lo, hi, nd in frames]


def wbpp_maps(run, N):
    from xisf import XISF
    m = [p for p in glob.glob(f"{run}/masterLight_*.xisf") if "drizzle" not in p and "autocrop" not in p][0]
    x = XISF(m); ids = [md.get("id") for md in x.get_images_metadata()]
    lo = x.read_image(ids.index("rejection_low")).astype(np.float64)
    hi = x.read_image(ids.index("rejection_high")).astype(np.float64)
    z = np.load(f"{run}/wbpp_range_low_counts.npz")
    cl, ch = np.rint(lo * N).astype(np.int64), np.rint(hi * N).astype(np.int64)
    rl = z["range_low"].astype(np.int64)
    return m, cl, ch, rl, int(z["n_registered"])


def wbpp_totals(run, N):
    m, cl, ch, rl, nreg = wbpp_maps(run, N)
    ol = cl - rl
    neg = int((ol < 0).sum())
    out = []
    for c in range(3):
        elig = N * P - int(rl[..., c].sum())
        d = {"combined_low": int(cl[..., c].sum()), "range_low": int(rl[..., c].sum()), "high": int(ch[..., c].sum()),
             "eligible": elig, "high_pct": 100 * int(ch[..., c].sum()) / elig,
             "combined_low_pct_of_N_P": 100 * int(cl[..., c].sum()) / (N * P)}
        if neg == 0:
            d["outlier_low"] = int(ol[..., c].sum()); d["outlier_low_pct"] = 100 * d["outlier_low"] / elig
        out.append(d)
    return {"N": N, "n_registered_for_range": nreg, "negative_outlier_low_samples": neg,
            "rule": "v1.1 B outlier/range split" if neg == 0 else "FALLBACK v1.1 B: combined low only (outlier_low < 0 somewhere)",
            "channels": out}


def siril_maps(run, N):
    base = glob.glob(f"{run}/master_siril_*_gesdt.fit")[0][:-4]
    lo = fits.getdata(base + "_low_rejmap.fit").astype(np.float64)
    hi = fits.getdata(base + "_high_rejmap.fit").astype(np.float64)
    return np.rint(lo * N).astype(np.int64), np.rint(hi * N).astype(np.int64)


def siril_totals(run, N):
    lo, hi = siril_maps(run, N)
    return {"N": N, "denominator": "nominal N*P (post-drizzle grid)",
            "channels": [{"low": int(lo[c].sum()), "high": int(hi[c].sum()), "nominal": N * P,
                          "low_pct": 100 * int(lo[c].sum()) / (N * P), "high_pct": 100 * int(hi[c].sum()) / (N * P)} for c in range(3)]}


def carry_masks(masks, mask_wcs, eng_wcs):
    """Nearest-neighbour: for each engine pixel, the mask pixel at the same sky position (outside -> none)."""
    H, W = 1920, 1080
    yy, xx = np.mgrid[0:H, 0:W]
    sky = eng_wcs.pixel_to_world(xx.ravel(), yy.ravel())
    mx, my = mask_wcs.world_to_pixel(sky)
    mx, my = np.rint(mx).astype(int), np.rint(my).astype(int)
    ok = (mx >= 0) & (mx < W) & (my >= 0) & (my < H)
    out = {}
    for k in REGIONS:
        a = np.zeros(H * W, bool); a[ok] = masks[k][my[ok], mx[ok]]
        out[k] = a.reshape(H, W)
    out["outside_mask_coverage"] = ~ok.reshape(H, W)
    return out


def main(cohort, scoring, maskdir, outdir):
    os.makedirs(outdir, exist_ok=True); scratch = Path(outdir) / "solve_scratch"; scratch.mkdir(exist_ok=True)
    rec = json.load(open(Path(maskdir) / "region_masks_receipt.json"))
    res = {"totals": {}, "dspx_per_frame": {}, "regional": {}}
    ledger = json.load(open(HERE / "scoring_arms" / "frame_ledger.json"))
    for t in ("m51", "ngc281"):
        for p in ("full", "H1", "H2"):
            name = f"{t}_{p}"
            R = lambda e: os.path.join(cohort, t, RUNS[(t, e, p)])
            Nd, dt, frames = dspx_totals(R("dspx"))
            Nw = ledger[name]["wbpp"]["integrated"]; Ns = ledger[name]["siril"]["integrated"]
            res["totals"][name] = {"dspx": {"N": Nd, "units": "pre-drizzle, registered grid; eligible = N*P - no data - range",
                                            "channels": dt},
                                   "wbpp": dict(wbpp_totals(R("wbpp"), Nw), units="pre-drizzle, registered grid"),
                                   "siril": dict(siril_totals(R("siril"), Ns), units="post-drizzle grid")}
            print(name, "totals done", res["totals"][name]["wbpp"]["rule"], flush=True)
            if p == "full":
                lo = np.array([f[2] for f in frames]); hi = np.array([f[3] for f in frames])
                top = sorted(frames, key=lambda f: -(f[2] + f[3]))[:5]
                res["dspx_per_frame"][t] = {"n_frames": len(frames), "low_median": float(np.median(lo)), "high_median": float(np.median(hi)),
                                            "low_p95": float(np.percentile(lo, 95)), "high_p95": float(np.percentile(hi, 95)),
                                            "top5_by_total": [{"frame": f[0], "weight": f[1], "low": f[2], "high": f[3]} for f in top],
                                            "spearman_weight_vs_total": float(np.corrcoef(np.argsort(np.argsort([f[1] for f in frames])),
                                                                                          np.argsort(np.argsort(lo + hi)))[0, 1])}
                # regional (WBPP and Siril separately)
                src = rec["targets"][t]["input"]
                if sha(src) != rec["targets"][t]["input_sha256"]:
                    raise SystemExit(f"mask source hash mismatch {src}")
                masks = dict(np.load(Path(maskdir) / f"{t}_regions.npz"))
                mw = solve_scratch(fits.getdata(src).astype(np.float32), str(scratch / f"{t}_mask_src.fits"))
                # Siril maps live on the Siril drizzle-1x master grid = scorer's solved siril.fits in <t>_full
                sw = WCS(fits.getheader(Path(scoring) / f"{t}_full" / "siril.fits"), naxis=2)
                # WBPP maps live on the WBPP non-drizzle master grid
                wm = [q for q in glob.glob(f"{R('wbpp')}/masterLight_*.xisf") if "drizzle" not in q and "autocrop" not in q][0]
                nz = Path(scoring) / "m51_full_nodrz" / "wbpp.fits"
                ww = (WCS(fits.getheader(nz), naxis=2) if t == "m51" else
                      solve_scratch(score.linear_rgb(wm), str(scratch / f"{t}_wbpp_nodrz.fits")))
                reg = {}
                for eng, wcs_e in (("siril", sw), ("wbpp", ww)):
                    cm = carry_masks(masks, mw, wcs_e)
                    if eng == "siril":
                        lo_m, hi_m = siril_maps(R("siril"), Ns); lo_m, hi_m = np.moveaxis(lo_m, 0, -1), np.moveaxis(hi_m, 0, -1)
                        elig_lo = elig_hi = np.full(lo_m.shape, Ns, np.int64); low_kind = "low"
                    else:
                        _, cl, hi_m, rl, _ = wbpp_maps(R("wbpp"), Nw)
                        fallback = res["totals"][name]["wbpp"]["negative_outlier_low_samples"] > 0
                        lo_m = cl if fallback else cl - rl
                        # separate denominators: fallback combined-low includes range-rejected samples, so its
                        # denominator is nominal N (per pixel), NOT N - range_low (Codex 5780). High keeps N - range_low
                        # (an upper-bound-on-eligibility caveat: range counts include integration-excluded frames).
                        elig_lo = np.full(rl.shape, Nw, np.int64) if fallback else Nw - rl
                        elig_hi = Nw - rl
                        low_kind = "combined_low" if fallback else "outlier_low"
                    reg[eng] = {"low_kind": low_kind, "pixels": {k: int(v.sum()) for k, v in cm.items()}, "regions": {}}
                    for k in REGIONS:
                        mk = cm[k]
                        if not mk.any():
                            continue
                        reg[eng]["regions"][k] = []
                        for c in range(3):
                            ln, hn = float(lo_m[..., c][mk].sum()), float(hi_m[..., c][mk].sum())
                            ld, hd = float(elig_lo[..., c][mk].sum()), float(elig_hi[..., c][mk].sum())
                            reg[eng]["regions"][k].append({"low_count": ln, "low_denominator": ld, "low_pct": 100 * ln / ld,
                                                           "high_count": hn, "high_denominator": hd, "high_pct": 100 * hn / hd})
                res["regional"][t] = reg
                print(t, "regional done", flush=True)
    json.dump(res, open(Path(outdir) / "rejection_s6.json", "w"), indent=1, default=float)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:5]))
