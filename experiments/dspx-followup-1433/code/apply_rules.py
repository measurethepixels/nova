#!/usr/bin/env python3
"""#1433 follow-up PREREG §5 resolution rules applied to the scored sets (no new metric, no threshold change).
N: signed gap = 100*(sigma_arm/sigma_siril - 1) on the 2-4 px band (flux-normalised by score.py); resolved iff
   |gap_full| >= 1.5 and sign(gap_H1) == sign(gap_H2) == sign(gap_full). Otherwise "unresolved under this test".
F: dFWHM = fwhm_arm - fwhm_siril (px); |dF_full| <= 0.06 -> unresolved; above that also needs same sign on both halves.
The M 51 non-drizzle control has no halves (§3 amendment 4: full only), so its rows are reported descriptively.
Usage: apply_rules.py SCORING_DIR OUT_JSON"""
import json, sys

S, OUT = sys.argv[1], sys.argv[2]
ld = lambda n: json.load(open(f"{S}/{n}/scores.json"))
sgn = lambda x: (x > 0) - (x < 0)
res = {}
for t in ("m51", "ngc281"):
    sc = {p: ld(f"{t}_{p}") for p in ("full", "H1", "H2")}
    for arm in ("dspx", "wbpp"):
        row = {}
        g = {p: 100 * (sc[p]["engines"][arm]["band_noise"]["2-4px"] / sc[p]["engines"]["siril"]["band_noise"]["2-4px"] - 1) for p in sc}
        f = {p: sc[p]["engines"][arm]["fwhm"] - sc[p]["engines"]["siril"]["fwhm"] for p in sc}
        okN = abs(g["full"]) >= 1.5 and sgn(g["H1"]) == sgn(g["H2"]) == sgn(g["full"])
        okF = abs(f["full"]) > 0.06 and sgn(f["H1"]) == sgn(f["H2"]) == sgn(f["full"])
        row["N_gap_pct"] = {p: round(v, 2) for p, v in g.items()}
        row["N_verdict"] = (f"resolved: {'lower' if g['full'] < 0 else 'higher'} noise than Siril" if okN else "unresolved under this test")
        row["F_dfwhm_px"] = {p: round(v, 3) for p, v in f.items()}
        row["F_verdict"] = (f"resolved: {'smaller' if f['full'] < 0 else 'larger'} FWHM than Siril" if okF else "unresolved under this test")
        row["descriptive"] = {p: {k: sc[p]["engines"][arm][k] for k in ("ecc", "stars", "neighbour_corr", "flux_scale", "subs")} for p in sc}
        row["siril_descriptive"] = {p: {k: sc[p]["engines"]["siril"][k] for k in ("fwhm", "ecc", "stars", "neighbour_corr", "subs")} for p in sc}
        row["common_frac"] = {p: sc[p]["common_frac"] for p in sc}
        res[f"{t}_{arm}_vs_siril"] = row
c = ld("m51_full_nodrz")
res["m51_nodrz_control_descriptive"] = {arm: {"N_gap_pct_full": round(100 * (c["engines"][arm]["band_noise"]["2-4px"] / c["engines"]["siril"]["band_noise"]["2-4px"] - 1), 2),
                                              "dFWHM_full": round(c["engines"][arm]["fwhm"] - c["engines"]["siril"]["fwhm"], 3)} for arm in ("dspx", "wbpp")}
json.dump(res, open(OUT, "w"), indent=1)
for k, v in res.items():
    if "N_verdict" in v:
        print(f"{k:22s} N {v['N_gap_pct']} -> {v['N_verdict']}\n{'':22s} F {v['F_dfwhm_px']} -> {v['F_verdict']}")
    else:
        print(k, v)
