"""#1236 user-style results, ALL arms (Claude 2026-11-27: v1 score_user_arms.py + Cosmic Clarity, DeepSNR, MLDenoise, TGVDenoise; scoring unchanged)
 (Jeff 2026-11-26: "run the models ... the way someone would use them and show the results").

Every arm denoised the SAME frozen shallow input (S1) per target/domain. This compares each output with the
deep-stack reference R (the "known answer"), using the study's own frozen pieces:
  * linear: output mapped with the frozen shared S1->R affine (apply_shared_affine), compared with R;
  * nonlinear: inputs were already mapped+stretched before the arm; compared with R stretched by the frozen T.
Metrics (lower is better for all):
  * sky_noise: study noise_statistic (DoG sigma, 1.4826*MAD) on calibration sky;
  * err_<region>: RMS error vs the deep reference inside the frozen R region masks (faint/mid/bright/stars),
    also given as % of the no-denoise error (100% = no better than not denoising).
Diagnostic/descriptive only: no strength matching, no statistics, no D. Not the frozen #1236 evaluation.
"""
import json, sys
from pathlib import Path
import numpy as np
from astropy.io import fits
from scipy.ndimage import gaussian_filter

sys.path.insert(0, "~/SeeStar-Database")
from scripts.denoise_study.calibration import apply_shared_affine
from scripts.denoise_study.transform_noise import apply_transform, noise_statistic

B2 = Path("<archive>/B2")
REF = B2 / "reference-diagnostic-support-rebound-v2"
MASTERS = Path("<archive>/sliceC/run_20261109_151158")
USER = B2 / "prism-user-20261126"
ARMS2 = B2 / "user-arms2-20261127"
ref = json.loads((REF / "reference_packet.json").read_text())


def arr(p):
    a = np.asarray(fits.getdata(p), dtype=np.float64)
    if a.ndim == 3 and a.shape[-1] == 3 and a.shape[0] != 3:
        a = np.moveaxis(a, -1, 0)
    return a


def sources(tkey, dom):
    t = tkey.replace(" ", "-")
    r = "r2" if dom == "linear" else "r3"
    nxt = B2 / (f"nxt-20261119a-{t}-linear" if dom == "linear" else f"nxt-20261119a4-{t}-nonlinear") / "setting-00/output.fits"
    s = {"none (no denoise)": B2 / f"b2a-20261120{r}-none-{t}-{dom}/work/samples/input.fits",
         "NXT (production %s)" % ("0.70" if dom == "linear" else "0.65"): nxt,
         "GraXpert 3.0.2 (strength 0.5)": B2 / f"b2a-20261120{r}-graxpert-{t}-{dom}/work/samples/setting-04/output.fits"}
    tiers = ["prism-essential", "prism-advanced", "prism-ultra", "prism-max"] if dom == "linear" else ["prism-ultra", "prism-max"]
    for m in tiers:
        s[m + " (SyQon defaults)"] = USER / f"{t}-{dom}" / f"{m}.fits"
    for fn, lab in (("cosmicclarity", "Cosmic Clarity (SASpro defaults)"), ("deepsnr", "DeepSNR 1.3.2 (model 2)"),
                    ("mldenoise", "MLDenoise v42 (amount 0.9)"), ("tgvdenoise", "TGVDenoise (PI defaults)")):
        s[lab] = ARMS2 / f"{t}-{dom}" / f"{fn}.fits"
    return s


rows = []
for tkey, rec in ref["targets"].items():
    m = {k: np.load(REF / v["file"]) for k, v in rec["masks"]["R"]["arrays"].items()}
    R = arr(MASTERS / rec["masters"]["R"]["file"])
    for dom in ("linear", "nonlinear"):
        truth = R if dom == "linear" else apply_transform(R, rec["T"], support=m["sky"] & m["calibration"])["image"]
        base = None
        for name, p in sources(tkey, dom).items():
            if not p.exists():
                rows.append({"target": tkey, "domain": dom, "arm": name, "status": "missing"}); continue
            out = arr(p)
            # NXT and SyQon write FITS rows top-down (vertically flipped vs the input); GraXpert does not.
            # Orient each output to its own input by correlation on the green channel, and record it.
            if base is None:
                inp = out.copy()
            g0, g1 = inp[1].ravel()[::37], out[1].ravel()[::37]
            c_direct = np.corrcoef(g0, g1)[0, 1]; c_flip = np.corrcoef(g0, out[1][::-1].ravel()[::37])[0, 1]
            flipped = bool(c_flip > c_direct)
            if flipped:
                out = out[:, ::-1, :].copy()
            if dom == "linear":
                out = apply_shared_affine(out, rec["photometric_maps"]["S1"])
            row = {"target": tkey, "domain": dom, "arm": name, "status": "ok", "flipped_rows": flipped,
                   "input_corr": round(float(max(c_direct, c_flip)), 5),
                   "sky_noise": noise_statistic(out, m["sky"], m["calibration"], stage="calibration")["sigma_B"]}
            diff = out - truth
            # fine-scale (band-pass) error: same DoG sigma1-minus-sigma2 operator family as the noise metric,
            # so large-scale shallow-vs-deep differences (gradients, photometry) don't swamp it
            band = np.stack([gaussian_filter(c, 1.0, mode="reflect", truncate=4) - gaussian_filter(c, 2.0, mode="reflect", truncate=4) for c in diff])
            for reg in ("faint", "mid", "bright", "stars"):
                sel = m[reg] & m["evaluation"] if reg != "stars" else m[reg]
                d = diff[:, sel]; f = band[:, sel]
                row[f"err_{reg}"] = float(np.sqrt(np.mean(d * d)))
                row[f"detail_err_{reg}"] = float(np.sqrt(np.mean(f * f)))
            if base is None:
                base = row
            for k in ("sky_noise", "err_faint", "err_mid", "err_bright", "err_stars",
                      "detail_err_faint", "detail_err_mid", "detail_err_bright", "detail_err_stars"):
                row[k + "_pct"] = round(100 * row[k] / base[k], 1)
            rows.append(row)
            print(tkey, dom, name, "flip" if flipped else "", {k.replace("_pct", ""): row[k] for k in row if k.endswith("_pct") and (k.startswith("sky") or k.startswith("detail"))}, flush=True)

(ARMS2 / "results_all.json").write_text(json.dumps(rows, indent=1))
print("wrote", ARMS2 / "results_all.json")
