"""Phase S2 (calibration seed only), plan v4 A1/A2/B2/C2.

  python phase_s2.py match      -> s2_residuals.json + strengths_frozen.json (+ sha256)
  python phase_s2.py detector   -> detector_validation.json + pins_detector.json (uses ONLY S2 none and NXT 0.70)

Run `detector` before any candidate output is scored on S3/S1. `match` reads only noise residuals on S2
(the plan's calibration statistic); it never computes a detail, star or artefact metric for a candidate.
"""
import hashlib, json, math, sys
import numpy as np
from scipy import ndimage as ndi
import es_lib as L

ES = L.ES; OUT = ES / "outputs"; PINS = L.PINS
SEED = "S2"
NATIVE = {"nxt": ("dn", PINS["grids"]["nxt"]), "mldenoise": ("a", PINS["grids"]["mldenoise"]),
          "graxpert": ("s", PINS["grids"]["graxpert"]), "cosmicclarity": ("s", PINS["grids"]["cosmicclarity"]["strength"])}
DEFAULT = {"nxt": "dn0.70", "mldenoise": "a0.90", "graxpert": "s0.50", "cosmicclarity": "default", "deepsnr": "default",
           "prism-essential": "default", "prism-advanced": "default", "prism-ultra": "default", "prism-max": "default",
           "tgvdenoise": "default"}
BLEND_ONLY = ["deepsnr", "prism-essential", "prism-advanced", "prism-ultra", "prism-max", "tgvdenoise"]


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def inputs(t, seed):
    k = L.TKEY[t]
    inp = L.load(PINS["inputs"][k][seed]["file"])
    m = PINS["affines"][k][seed]
    return inp, m


def arm_img(t, seed, arm, st, inp):
    p = OUT / t / seed / arm / f"{st}.fits"
    if not p.exists():
        return None, None
    out, flipped, c = L.orient(L.load(p), inp)
    return out, {"file": str(p), "sha256": sha(p), "flipped_rows": flipped, "input_corr": round(c, 6)}


def choose(points, target, tol):
    """points: list of (setting_label, strength_value, r). A1 tie-break: |r-target|, weaker, lexical."""
    q = [p for p in points if abs(p[2] - target) <= tol]
    if not q:
        return None, []
    q.sort(key=lambda p: (round(abs(p[2] - target), 9), p[1], p[0]))
    return q[0], q


def match():
    tol = PINS["metrics"]["match_tolerance_pp"]; levels = PINS["metrics"]["levels"]
    res, frozen = {}, {}
    for t in L.TKEY:
        T = L.Target(t)
        inp, m = inputs(t, SEED)
        nn = L.band_noise(T, L.affine(inp, m))
        R = {"none_noise": nn, "native": {}, "blend": {}, "provenance": {}}
        for arm, (pre, grid) in NATIVE.items():
            for v in grid:
                st = f"{pre}{v:.2f}"
                img, prov = arm_img(t, SEED, arm, st, inp)
                if img is None:
                    R["native"].setdefault(arm, {})[st] = None; continue
                R["native"].setdefault(arm, {})[st] = {"value": v, "r": L.residual(L.band_noise(T, L.affine(img, m)), nn)}
                R["provenance"][f"{arm}/{st}"] = prov
        for arm, st in DEFAULT.items():
            img, prov = arm_img(t, SEED, arm, st, inp)
            if img is None:
                R["blend"][arm] = None; continue
            R["provenance"][f"{arm}/{st}"] = prov
            R["blend"][arm] = {}
            for a in PINS["grids"]["blend_a"]:
                b = L.blend(img, inp, a)  # actual blended image, scored directly
                R["blend"][arm][f"a{a:.2f}"] = {"value": a, "r": L.residual(L.band_noise(T, L.affine(b, m)), nn)}
        nxt070 = R["native"]["nxt"].get("dn0.70")
        if nxt070 is None:
            raise SystemExit(f"{t}: NXT 0.70 missing on S2; cannot define L0")
        L0 = nxt070["r"]["2-4"]
        F = {"L0_r_2_4": L0, "levels": {}}
        for lev, fac in levels.items():
            tgt = L0 * fac
            F["levels"][lev] = {"target_r": tgt, "native": {}, "blend": {}}
            for kind in ("native", "blend"):
                for arm, pts in R[kind].items():
                    if not pts or any(v is None for v in pts.values()):
                        F["levels"][lev][kind][arm] = {"status": "missing outputs", "missing": [k for k, v in (pts or {}).items() if v is None]}
                        continue
                    P = [(s, v["value"], v["r"]["2-4"]) for s, v in pts.items()]
                    best, qual = choose(P, tgt, tol)
                    if best is None:
                        near = min(P, key=lambda p: abs(p[2] - tgt))
                        F["levels"][lev][kind][arm] = {"status": "unmatched", "nearest": near[0], "nearest_r": near[2]}
                        continue
                    ent = {"status": "matched", "setting": best[0], "r": best[2], "qualifying": [q[0] for q in qual]}
                    if lev == "L0":  # A1 sensitivity ends: qualifying points nearest L0-3 and L0+3
                        ent["sens_low"] = min(qual, key=lambda p: (abs(p[2] - (tgt - tol)), p[1], p[0]))[0]
                        ent["sens_high"] = min(qual, key=lambda p: (abs(p[2] - (tgt + tol)), p[1], p[0]))[0]
                    F["levels"][lev][kind][arm] = ent
        res[t] = R; frozen[t] = F
        print(t, "L0", round(L0, 2), {k: (v.get("setting"), round(v.get("r", math.nan), 2)) if v.get("status") == "matched" else v["status"]
                                     for kind in ("native", "blend") for k, v in F["levels"]["L0"][kind].items()}, flush=True)
    (ES / "s2_residuals.json").write_text(json.dumps(res, indent=1))
    doc = {"plan_sha256": PINS["plan_sha256"], "pins_sha256": sha(ES / "pins.json"), "es_lib_sha256": L.LIB_SHA,
           "phase_s2_sha256": sha(__file__), "seed": SEED, "rule": "A1 (plan v4): |r_S2 - target| <= 3 pp; tie-break smallest gap, weaker, lexical",
           "targets": frozen}
    p = ES / "strengths_frozen.json"
    if p.exists():
        raise SystemExit("strengths_frozen.json exists; frozen")
    p.write_text(json.dumps(doc, indent=1))
    (ES / "strengths_frozen.json.sha256").write_text(sha(p) + "  strengths_frozen.json\n")
    print("frozen", sha(p))


# ---------------- detector validation ----------------

def place(T, P, n, seed, mind=48):
    dist = ndi.distance_transform_edt(T.interior)
    cand = np.argwhere(T.m["faint"] & P["gate"] & (dist >= mind))
    rng = np.random.default_rng(seed); rng.shuffle(cand)
    acc = []
    for y, x in cand:
        if all((y - a) ** 2 + (x - b) ** 2 >= mind * mind for a, b in acc):
            acc.append((int(y), int(x)))
            if len(acc) == n:
                break
    return acc


def feature_field(T, pos, signs, sigma, amp):
    f = np.zeros((T.H, T.W))
    for (y, x), s in zip(pos, signs):
        f[y, x] = s
    return amp * L.dog(ndi.gaussian_filter(f, sigma, mode="constant", truncate=4.0) * (2 * np.pi * sigma ** 2), 2.0, 8.0)


def unit_bp_peak(sigma):
    n = 129; f = np.zeros((n, n)); f[64, 64] = 1
    g = ndi.gaussian_filter(f, sigma, mode="constant", truncate=4.0) * (2 * np.pi * sigma ** 2)  # raw peak 1
    return float(L.dog(g, 2.0, 8.0)[64, 64])


def recover(cen, pos, radius):
    used = set(); hit = 0
    for y, x in pos:
        if len(cen) == 0:
            break
        d = np.hypot(cen[:, 0] - y, cen[:, 1] - x)
        for j in np.argsort(d):
            if d[j] > radius:
                break
            if j not in used:
                used.add(j); hit += 1; break
    return hit


def place_v5(T, P, n, seed, mind=48):
    """v5 D2 (Codex AMEND 5812): sites on (faint|sky) & gate & >=48 px inside interior, >=48 px apart."""
    dist = ndi.distance_transform_edt(T.interior)
    cand = np.argwhere((T.m["faint"] | T.m["sky"]) & P["gate"] & (dist >= mind))
    rng = np.random.default_rng(seed); rng.shuffle(cand)
    acc = []
    for y, x in cand:
        if all((y - a) ** 2 + (x - b) ** 2 >= mind * mind for a, b in acc):
            acc.append((int(y), int(x)))
            if len(acc) == n:
                break
    return acc


def detector():
    """Plan v5 detector validation (D1 component-extremum gate, D2 two 40-site fields; Codex AMEND 5812).
    Frozen before validation: signs alternate by placement order (even index +, odd -), 20+20 per field;
    matching = same-sign component centroid within 3 px (sigma 1.5) / 5 px (sigma 3), one detection per injection.
    Null rates and C1 denominators use the full (faint|sky)&interior detection area. Only S2 none and NXT 0.70 are opened."""
    if (ES / "pins_detector.json").exists():
        raise SystemExit("pins_detector.json exists; frozen")
    k0, minpx = PINS["detector_provisional"]["k_sigma"], PINS["detector_provisional"]["min_component_px"]
    import os  # C2: k_sigma and min_component_px may be revised during validation; every attempt is archived
    k0 = float(os.environ.get("ES_K", k0)); minpx = int(os.environ.get("ES_MINPX", minpx))
    out = {"plan": "v4 + v5 D1/D2 as amended by Codex 5812", "seed": SEED, "arms_opened": ["none", "nxt dn0.70"],
           "k_sigma": k0, "min_component_px": minpx, "ref_gate": "2*sigma_ref at component extremum (explicit engineering threshold)",
           "fields": {"seeds": [1236, 1237], "sites_per_field": 40, "signs": "alternate by placement order"}, "targets": {}}
    allpass = True
    for t in L.TKEY:
        T = L.Target(t); T._Rhat = T.R
        inp, m = inputs(t, SEED)
        none_m = L.affine(inp, m)
        nxt, prov = arm_img(t, SEED, "nxt", "dn0.70", inp)
        if nxt is None:
            raise SystemExit(f"{t}: S2 NXT 0.70 not produced yet")
        nxt_m = L.affine(nxt, m)
        P = L.det_prep(T, none_m)
        area_mp = T.det_region.sum() / 1e6
        bp = lambda im: L.dog(L.lum(im), 2.0, 8.0)
        D_none = bp(none_m) - P["bR"]; D_nxt = bp(nxt_m) - P["bR"]
        rec = {"sigma_S": P["sigS"], "sigma_ref": P["sigref"], "detection_area_MP": area_mp,
               "gate_coverage": {"faint": float(P["gate"][T.m["faint"] & T.interior].mean()), "sky": float(P["gate"][T.m["sky"] & T.interior].mean())},
               "nxt_provenance": prov}
        cnt = lambda D: {s: len(v["centroids"]) / area_mp for s, v in L.components_v5(T, D, P, k0, minpx).items()}
        null = {"none": cnt(D_none)}
        # B2 null: "noise-only fields made by circularly shifting bp(none) SKY-MASK residuals" (attempt 1 shifted the
        # whole residual map, carrying star/galaxy residuals into clean sky; corrected to the frozen text, attempt 2+)
        D_sky = np.where(T.m["sky"], D_none, 0.0)
        for off in (64, 128, 192):
            null[f"shift{off}"] = cnt(np.roll(D_sky, (off, off), axis=(0, 1)))
        null_pass = all(v <= 0.5 for f in null.values() for v in f.values())
        rec["null"] = {"per_MP": null, "pass": null_pass, "field": "roll(D_none * sky_mask)"}
        rec["nxt_counts_per_MP"] = cnt(D_nxt)
        fields = []
        for fs in (1236, 1237):
            pos = place_v5(T, P, 40, fs)
            signs = [1 if i % 2 == 0 else -1 for i in range(len(pos))]
            fields.append({"seed": fs, "pos": pos, "signs": signs, "shortfall": 40 - len(pos),
                           "in_faint": [bool(T.m["faint"][y, x]) for y, x in pos]})
        rec["placement"] = [{"seed": f["seed"], "placed": len(f["pos"]), "shortfall": f["shortfall"], "n_faint": int(sum(f["in_faint"]))} for f in fields]
        inj = {}; inj_pass = True
        for sigma, rad in ((1.5, 3.0), (3.0, 5.0)):
            pk = unit_bp_peak(sigma)
            for kk in (8, 6, 5):
                amp = kk * P["sigS"] / pk
                tally = {f"{sg}_{reg}": [0, 0] for sg in ("pos", "neg") for reg in ("faint", "sky")}
                per_field = []
                for f in fields:
                    Dj = D_nxt + feature_field(T, f["pos"], f["signs"], sigma, amp)
                    comp = L.components_v5(T, Dj, P, k0, minpx)
                    pf = {}
                    for sg, sv in (("pos", 1), ("neg", -1)):
                        for reg, want in (("faint", True), ("sky", False)):
                            sites = [p for p, s, fa in zip(f["pos"], f["signs"], f["in_faint"]) if s == sv and fa == want]
                            hit = recover(comp[sg]["centroids"], sites, rad)
                            tally[f"{sg}_{reg}"][0] += hit; tally[f"{sg}_{reg}"][1] += len(sites)
                            pf[f"{sg}_{reg}"] = [hit, len(sites)]
                    per_field.append(pf)
                rp = (tally["pos_faint"][0] + tally["pos_sky"][0]) / max(tally["pos_faint"][1] + tally["pos_sky"][1], 1)
                rn = (tally["neg_faint"][0] + tally["neg_sky"][0]) / max(tally["neg_faint"][1] + tally["neg_sky"][1], 1)
                inj[f"sigma{sigma}_k{kk}"] = {"pooled_recovery_pos": rp, "pooled_recovery_neg": rn, "tally_hit_of_n": tally, "per_field": per_field}
                if kk == 8:
                    inj_pass &= (rp >= 0.8 and rn >= 0.8 and all(f["shortfall"] == 0 for f in fields))
        rec["injection"] = inj; rec["injection_pass"] = bool(inj_pass)
        rec["pass"] = bool(null_pass and inj_pass); allpass &= rec["pass"]
        out["targets"][t] = rec
        print(t, json.dumps({"null": null, "gate": rec["gate_coverage"], "placement": rec["placement"],
                             "k8": {k: (round(v["pooled_recovery_pos"], 2), round(v["pooled_recovery_neg"], 2)) for k, v in inj.items()}}), flush=True)
    out["all_pass"] = bool(allpass)
    out["es_lib_sha256"] = L.LIB_SHA; out["phase_s2_sha256"] = sha(__file__)
    out["sensitivity_claim"] = ("no excess residual structure above the validated sensitivity, for gate-eligible extrema only, "
                                "at the tested sizes (sigma 1.5, 3 px) and amplitudes (k=8 pass; 6, 5 recorded); faint and sky recovery reported separately")
    vp = ES / "detector_validation.json"; n = 1
    while vp.exists():
        vp = ES / f"detector_validation_attempt{n}.json"; n += 1
    vp.write_text(json.dumps(out, indent=1))
    print("validation", vp.name, "all_pass", allpass)
    if allpass:
        pd = {"plan": "v5 D1/D2 (Codex AMEND 5812)", "gate": "component-extremum", "k_sigma": k0, "min_component_px": minpx,
              "ref_gate_sigma": 2.0, "band": "G(2)-G(8) on Y", "connectivity": 8, "area": "(faint|sky)&interior",
              "validation_file": vp.name, "validation_sha256": sha(vp), "es_lib_sha256": L.LIB_SHA, "phase_s2_sha256": sha(__file__),
              "frozen_before_candidate_scoring": True}
        (ES / "pins_detector.json").write_text(json.dumps(pd, indent=1))
        print("pins_detector frozen", sha(ES / "pins_detector.json"))


if __name__ == "__main__":
    {"match": match, "detector": detector}[sys.argv[1]]()
