"""Scoring phase for S3 (primary validation) and S1 (previously observed), plan v4 A1-A6, B1-B3, C1-C2.

Requires: strengths_frozen.json (S2) and pins_detector.json (validated detector) to exist first.
  python phase_score.py SEED [TARGET ...]   -> scores_<SEED>_<target>.json (per-tile/per-star raw stats + verdicts)

Every candidate image is scored as an actual image. Bootstraps: paired 64 px tiles (image metrics, detector counts)
and paired cohort stars (star metrics); 2,000 resamples, seed 1236. References: R (primary) plus R1 and R2
(affine refitted on the same frozen calibration support), for the reference-limited check.
"""
import hashlib, json, math, sys
import numpy as np
import es_lib as L
sys.path.insert(0, "~/SeeStar-Database")
from scripts.denoise_study.calibration import fit_shared_affine

ES = L.ES; OUT = ES / "outputs"; PINS = L.PINS
FROZEN = json.loads((ES / "strengths_frozen.json").read_text())
PD = json.loads((ES / "pins_detector.json").read_text())
import os
NRES, BSEED = PINS["bootstrap"]["resamples"], PINS["bootstrap"]["seed"]
SMOKE = os.environ.get("ES_SMOKE") == "1"  # smoke test only: 50 resamples, output smoke_*.json (never the result)
if SMOKE:
    NRES = 50
DEFAULT = {"nxt": "dn0.70", "mldenoise": "a0.90", "graxpert": "s0.50", "cosmicclarity": "default", "deepsnr": "default",
           "prism-essential": "default", "prism-advanced": "default", "prism-ultra": "default", "prism-max": "default",
           "tgvdenoise": "default"}
CANDIDATES = [a for a in DEFAULT if a != "nxt"]


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def image_for(t, seed, arm, kind, setting, inp, cache):
    """kind native: the arm's own output at `setting`; kind blend: a*default + (1-a)*input, built as an image."""
    st = setting if kind == "native" else DEFAULT[arm]
    key = (arm, st)
    if key not in cache:
        p = OUT / t / seed / arm / f"{st}.fits"
        if not p.exists():
            return None, {"missing": str(p)}
        img, fl, c = L.orient(L.load(p), inp)
        cache[key] = (img, {"file": str(p), "sha256": sha(p), "flipped_rows": fl, "input_corr": round(c, 6)})
    img, prov = cache[key]
    if kind == "blend":
        a = float(setting[1:])
        return L.blend(img, inp, a), dict(prov, blend_a=a)
    return img, prov


def measure(T, img, inp, maps, refs, P, cohort, ph_in, none_stats):
    """All per-tile and per-star raw quantities for one image (oriented, pre-affine)."""
    out = {}
    mapped = L.affine(img, maps["R"])
    out["noise"] = L.band_noise(T, mapped)
    out["faint"] = {}
    out["det"] = {}
    for rk in ("R", "R1", "R2"):
        mk = L.affine(img, maps[rk])
        out["faint"][rk] = L.faint_sums(T, mk, refs[rk])
        D = L.dog(L.lum(mk), 2.0, 8.0) - P["bref"][rk]
        comp = L.components_v5(T, D, P, PD["k_sigma"], PD["min_component_px"]) if PD.get("gate") == "component-extremum" else \
            L.components(T, D, P, PD["k_sigma"], PD["min_component_px"])
        out["det"][rk] = {s: v["tile_counts"] for s, v in comp.items()}
    pt, used, prof = L.radial_power(T, mapped)
    out["blotch"] = pt; out["blotch_used"] = used; out["power_profile"] = prof
    out["clip"] = L.clip_counts(T, img, inp)
    ph = L.photometry(img, cohort["x"], cohort["y"], cohort["r_ap"])
    out["stars"] = L.star_changes(ph, ph_in)
    phb = L.photometry(img, cohort["bx"], cohort["by"], cohort["r_ap"])
    out["bright"] = L.star_changes(phb, none_stats["ph_bright_in"])
    return out


def boot_stats(T, M, none, idx_tiles, tiles, star_idx):
    """Per-resample statistics for one image (returns dict of arrays over resamples, index 0 = point estimate)."""
    sel = lambda a: a[tiles][idx_tiles]  # (nres+1, ntiles)
    r = {}
    for rk in ("R", "R1", "R2"):
        for b in L.BANDS:
            num = sel(M["faint"][rk][b]).sum(1); den = sel(none["faint"][rk][b]).sum(1)
            r[f"E{b}_{rk}"] = 100 * np.sqrt(num / den)
        A = sel(T._det_area).sum(1) / 1e6
        for s in ("pos", "neg"):
            r[f"det_{s}_{rk}"] = sel(M["det"][rk][s]).sum(1) / A
    bu = none["blotch_used"]
    r["blotch_log"] = np.log(sel(np.where(bu, M["blotch"], 0)).sum(1) / sel(np.where(bu, none["blotch"], 0)).sum(1))
    r["clip_pct"] = 100 * sel(M["clip"]).sum(1) / sel(T._int_px).sum(1)
    ch = M["stars"]
    full_idx, bright_idx = star_idx
    st = [L.star_stats(ch, ix) for ix in full_idx]
    for k in ("attrition", "flux_gt10", "col_gt5", "col_median", "hlr_median", "hlr_spread"):
        r[k] = np.array([s[k] for s in st])  # full cohort (col_median here = diagnostic only)
    sb = [L.star_stats(ch, ix) for ix in bright_idx]
    r["col_median_bright"] = np.array([s["col_median"] for s in sb])
    gr = np.abs(ch["gr"]); bg = np.abs(ch["bg"]); ok = ~ch["lost"]
    r["gr_median_bright"] = np.array([np.nanmedian(gr[ix][ok[ix]]) for ix in bright_idx])
    r["bg_median_bright"] = np.array([np.nanmedian(bg[ix][ok[ix]]) for ix in bright_idx])
    return r


def verdicts(c, n):
    """B1/C1 gates for candidate stats c vs NXT stats n (index 0 = point estimate, 1: = resamples)."""
    g = {}
    def d(k): return c[k] - n[k]
    for rk in ("R", "R1", "R2"):
        x = d(f"E1-2_{rk}"); Lo, U = L.one_sided(x[1:])
        g[f"faint1-2_superiority_{rk}"] = {"point": float(x[0]), "L": Lo, "U": U, "verdict": L.gate_superiority(Lo, U, 2.0)}
        for b in ("2-4", "4-8"):
            x = d(f"E{b}_{rk}"); Lo, U = L.one_sided(x[1:])
            g[f"faint{b}_noninf_{rk}"] = {"point": float(x[0]), "L": Lo, "U": U, "verdict": L.gate_noninf(Lo, U, 1.0)}
        for s in ("pos", "neg"):  # C1: T = c_cand - 1.5 c_NXT - 2 per MP
            x = c[f"det_{s}_{rk}"] - 1.5 * n[f"det_{s}_{rk}"] - 2.0; Lo, U = L.one_sided(x[1:])
            v = "PASS" if U < 0 else ("FAIL" if Lo >= 0 else "UNRESOLVED")
            g[f"detector_{s}_{rk}"] = {"point": float(x[0]), "L": Lo, "U": U, "verdict": v}
    for k, h, scale in (("flux_gt10", 2.0, 100), ("attrition", 1.0, 100), ("col_gt5", 2.0, 100), ("hlr_spread", 0.02, 1),
                        ("clip_pct", 0.1, 1), ("blotch_log", math.log(1.10), 1)):
        x = d(k) * scale; Lo, U = L.one_sided(x[1:])
        g[k + "_noninf"] = {"point": float(x[0]), "L": Lo, "U": U, "verdict": L.gate_noninf(Lo, U, h)}
    # v5 D3: absolute colour range gate on the frozen bright quartile only (claim restricted to that subset)
    lo2, hi2 = L.two_sided(c["col_median_bright"][1:] * 100)
    g["col_median_bright_range"] = {"point": float(c["col_median_bright"][0] * 100), "lo": lo2, "hi": hi2,
                                    "gr_point": float(c["gr_median_bright"][0] * 100), "bg_point": float(c["bg_median_bright"][0] * 100),
                                    "full_cohort_diagnostic_point": float(c["col_median"][0] * 100), "verdict": L.gate_range(lo2, hi2, -1e9, 2.0)}
    lo2, hi2 = L.two_sided(c["hlr_median"][1:])
    g["hlr_median_range"] = {"point": float(c["hlr_median"][0]), "lo": lo2, "hi": hi2, "verdict": L.gate_range(lo2, hi2, 0.97, 1.03)}
    return g


def summarize(g):
    """Per reference: PASS if all gates PASS, FAIL if any FAIL, else UNRESOLVED. Reference-limited if R1/R2 differ."""
    out = {}
    for rk in ("R", "R1", "R2"):
        vs = [v["verdict"] for k, v in g.items() if k.endswith("_" + rk) or not any(k.endswith("_" + x) for x in ("R", "R1", "R2"))]
        out[rk] = "FAIL" if "FAIL" in vs else ("PASS" if all(v == "PASS" for v in vs) else "UNRESOLVED")
    # B1: a verdict that differs between R, R1 and R2 is "reference-limited" and never counts as PASS
    out["overall"] = out["R"] if out["R1"] == out["R2"] == out["R"] else "reference-limited"
    return out


def score(seed, targets):
    rng = np.random.default_rng(BSEED)
    for t in targets:
        T = L.Target(t)
        k = L.TKEY[t]
        inp = L.load(PINS["inputs"][k][seed]["file"])
        maps = {"R": PINS["affines"][k][seed]}
        for rk in ("R1", "R2"):
            ref = getattr(T, rk)
            maps[rk] = fit_shared_affine(inp, ref, T.m["calibration"], T.m["evaluation"])
        refs = {"R": T.R, "R1": T.R1, "R2": T.R2}
        none_m = L.affine(inp, maps["R"])
        T._Rhat = T.R
        P = L.det_prep(T, none_m)
        P["bref"] = {rk: L.dog(L.lum(refs[rk]), 2.0, 8.0) for rk in refs}
        T._det_area = L.det_area(T); T._int_px = T.tsum(None, T.interior)
        cohort = L.star_cohort(T)
        ph_in = L.photometry(inp, cohort["x"], cohort["y"], cohort["r_ap"])
        ph_bin = L.photometry(inp, cohort["bx"], cohort["by"], cohort["r_ap"])
        hlr_S = float(np.nanmedian(ph_in["hlr"])); hlr_R = float(np.nanmedian(L.photometry(T.R, cohort["x"], cohort["y"], cohort["r_ap"])["hlr"]))
        none_stats = {"ph_bright_in": ph_bin}
        none = measure(T, inp, inp, maps, refs, P, cohort, ph_in, none_stats)
        tiles = T.tiles_used
        idx = np.vstack([np.arange(len(tiles))[None, :], L.boot_tiles(tiles, NRES, BSEED)])
        nst = len(cohort["x"])
        srng = np.random.default_rng(BSEED)
        star_idx = [np.arange(nst)] + [srng.integers(0, nst, nst) for _ in range(NRES)]
        # v5 D3 (Codex AMEND 5814): absolute colour gate on the top quartile of VALID input stars by input green flux,
        # frozen per seed from the input before any arm is measured; ties broken by cohort index; never reselected per arm.
        valid_in = np.where(np.isfinite(ph_in["f_g"]) & np.isfinite(ph_in["hlr"]) & (ph_in["f_r"] > 0) & (ph_in["f_b"] > 0))[0]
        order = valid_in[np.lexsort((valid_in, -ph_in["f_g"][valid_in]))]
        bright_q = np.sort(order[: int(math.ceil(len(order) / 4))])
        brng = np.random.default_rng(BSEED + 1)
        bright_idx = [bright_q] + [bright_q[brng.integers(0, len(bright_q), len(bright_q))] for _ in range(NRES)]
        star_idx = (star_idx, bright_idx)
        F = FROZEN["targets"][t]["levels"]
        cache = {}
        results = {"seed": seed, "target": t, "maps_R1_R2": {rk: {"scale": maps[rk]["scale"], "offset": maps[rk]["offset"], "sha256": maps[rk]["sha256"]} for rk in ("R1", "R2")},
                   "cohort": {kk: v for kk, v in cohort.items() if kk not in ("x", "y", "bx", "by")}, "hlr_S_median": hlr_S, "hlr_R_median": hlr_R,
                   "psf_mismatched": bool(abs(hlr_S - hlr_R) > 0.10), "sigma_S": P["sigS"], "sigma_ref": P["sigref"],
                   "none_noise": none["noise"], "arms": {}, "gates": {},
                   "bright_quartile": {"n": int(len(bright_q)), "of_valid_input": int(len(valid_in)), "rule": "top ceil(n/4) by input green flux, ties by index",
                                       "members_sha256": hashlib.sha256(bright_q.astype(np.int64).tobytes()).hexdigest(),
                                       "note": "shallow-green selection: biased toward stars bright in the noisy input; colour claims restricted to this subset"}}
        nxt_img, nxt_prov = image_for(t, seed, "nxt", "native", "dn0.70", inp, cache)
        NX = measure(T, nxt_img, inp, maps, refs, P, cohort, ph_in, none_stats)
        nb = boot_stats(T, NX, none, idx, tiles, star_idx)
        results["arms"]["nxt|native|dn0.70"] = {"prov": nxt_prov, "r": L.residual(NX["noise"], none["noise"]),
                                                 "point": {kk: float(v[0]) for kk, v in nb.items()}, "stars": L.star_report(NX["stars"]),
                                                 "bright_core": L.star_report(NX["bright"]), "power_profile": NX["power_profile"]}
        jobs = []  # (arm, kind, level, role, setting)
        for lev in ("L0", "L-", "L+"):
            for kind in ("native", "blend"):
                for arm, ent in F[lev][kind].items():
                    if ent.get("status") != "matched":
                        continue
                    if arm == "nxt" and lev == "L0" and kind == "native":
                        continue
                    roles = [("main", ent["setting"])]
                    if lev == "L0" and arm != "nxt":
                        roles += [("sens_low", ent["sens_low"]), ("sens_high", ent["sens_high"])]
                    for role, stg in roles:
                        jobs.append((arm, kind, lev, role, stg))
        done = {}
        for arm, kind, lev, role, stg in jobs:
            key = f"{arm}|{kind}|{stg}"
            if key not in done:
                img, prov = image_for(t, seed, arm, kind, stg, inp, cache)
                if img is None:
                    results["arms"][key] = {"prov": prov, "status": "missing"}; done[key] = None; continue
                M = measure(T, img, inp, maps, refs, P, cohort, ph_in, none_stats)
                cb = boot_stats(T, M, none, idx, tiles, star_idx)
                r = L.residual(M["noise"], none["noise"])
                tgt = F[lev]["target_r"]
                results["arms"][key] = {"prov": prov, "r": r, "match_failure_vs_S2_target": bool(abs(r["2-4"] - tgt) > PINS["metrics"]["match_tolerance_pp"]),
                                        "point": {kk: float(v[0]) for kk, v in cb.items()}, "stars": L.star_report(M["stars"]),
                                        "bright_core": L.star_report(M["bright"]), "power_profile": M["power_profile"]}
                done[key] = cb
            if done[key] is None:
                continue
            results["arms"][key].setdefault("roles", []).append(f"{lev}:{role}")
            if lev == "L0" and arm in CANDIDATES:
                g = verdicts(done[key], nb)
                results["gates"][f"{arm}|{kind}|{role}"] = {"setting": stg, "gates": g, "summary": summarize(g)}
        # Per arm/workflow decision at L0 on this seed: must hold at main AND both sensitivity ends
        dec = {}
        for arm in CANDIDATES:
            for kind in ("native", "blend"):
                rs = [results["gates"].get(f"{arm}|{kind}|{r}") for r in ("main", "sens_low", "sens_high")]
                if rs[0] is None:
                    ent = F["L0"][kind].get(arm, {})
                    st = ent.get("status", "not applicable") if ent else "not applicable"
                    dec[f"{arm}|{kind}"] = "missing outputs on this seed" if st == "matched" else st; continue
                ov = [x["summary"]["overall"] if x else "missing" for x in rs]
                if any(o == "FAIL" for o in ov): v = "FAIL"
                elif all(o == "PASS" for o in ov): v = "BEATS NXT"
                elif ov[0] == "PASS": v = "sensitive to the strength match"
                elif "reference-limited" in ov: v = "reference-limited"
                else: v = "unresolved under this test"
                dec[f"{arm}|{kind}"] = {"verdict": v, "main_sens_low_sens_high": ov}
        results["decisions"] = dec
        results["es_lib_sha256"] = L.LIB_SHA; results["phase_score_sha256"] = sha(__file__)
        results["strengths_frozen_sha256"] = sha(ES / "strengths_frozen.json"); results["pins_detector_sha256"] = sha(ES / "pins_detector.json")
        p = ES / (f"smoke_scores_{seed}_{t}.json" if SMOKE else f"scores_{seed}_{t}.json")
        p.write_text(json.dumps(results, indent=1, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o)))
        print("wrote", p.name, json.dumps(dec), flush=True)


if __name__ == "__main__":
    seed = sys.argv[1]
    score(seed, sys.argv[2:] or list(L.TKEY))
