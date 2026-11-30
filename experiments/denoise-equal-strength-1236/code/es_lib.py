"""Scoring library for the #1236 equal-strength study (plan v4, pins.json). Pure numpy/scipy/sep; no engine calls.

Conventions (all frozen in pins.json / this file's sha256 recorded in every result):
  images are (3, H, W) float64 on the slice-C grid; arm outputs are oriented to their own input by green correlation;
  blends are built as float32 images  a*arm + (1-a)*input  after orientation and before the frozen affine;
  the frozen photometric affine (scale*x+offset, S->R) is then applied identically to every arm and to 'none'.
"""
import hashlib, json, math
from pathlib import Path
import numpy as np
from astropy.io import fits
from scipy import ndimage as ndi
from scipy.ndimage import gaussian_filter

ES = Path("<archive>/B2/equal-strength-20261128")
PINS = json.loads((ES / "pins.json").read_text())
TKEY = {"M-16": "M16", "M-51": "M51", "NGC-6888": "NGC6888"}
BANDS = {"1-2": (1.0, 2.0), "2-4": (2.0, 4.0), "4-8": (4.0, 8.0)}
TILE = 64
LIB_SHA = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def load(p):
    a = np.asarray(fits.getdata(p), dtype=np.float64)
    if a.ndim == 3 and a.shape[-1] == 3 and a.shape[0] != 3:
        a = np.moveaxis(a, -1, 0)
    if a.ndim == 2:
        a = np.stack([a, a, a])
    return a


def orient(out, inp):
    g0 = inp[1].ravel()[::37]
    cd = np.corrcoef(g0, out[1].ravel()[::37])[0, 1]
    cf = np.corrcoef(g0, out[1][::-1].ravel()[::37])[0, 1]
    if cf > cd:
        return np.ascontiguousarray(out[:, ::-1, :]), True, float(cf)
    return out, False, float(cd)


def blend(arm, inp, a):
    return (np.float32(a) * arm.astype(np.float32) + np.float32(1 - a) * inp.astype(np.float32)).astype(np.float64)


def affine(img, m):
    return img * m["scale"] + m["offset"]


def lum(img):
    return img.mean(axis=0)


def dog(x, s1, s2):
    return gaussian_filter(x, s1, mode="reflect", truncate=4.0) - gaussian_filter(x, s2, mode="reflect", truncate=4.0)


def mad_sigma(v):
    return float(1.4826 * np.median(np.abs(v - np.median(v))))


class Target:
    """Frozen masks/geometry/reference for one target."""

    def __init__(self, t):
        self.t, self.k = t, TKEY[t]
        g = PINS["geometry"]["targets"][self.k]
        self.interior = np.load(g["interior_file"])
        m = {k: np.load(v["file"]) for k, v in g["masks_R"].items()}
        self.m = m
        self.sky_cal = m["sky"] & m["calibration"]
        self.faint_eval = m["faint"] & m["evaluation"]
        self.det_region = (m["faint"] | m["sky"]) & self.interior
        H, W = self.interior.shape
        self.H, self.W = H, W
        ty, tx = np.mgrid[0:H, 0:W]
        self.tile_id = (ty // TILE) * ((W + TILE - 1) // TILE) + (tx // TILE)
        self.ntiles = int(self.tile_id.max()) + 1
        self.tiles_used = np.unique(self.tile_id[self.interior])
        self.R = load(PINS["inputs"][self.k]["R"]["file"])
        self.R1 = load(PINS["inputs"][self.k]["R1"]["file"])
        self.R2 = load(PINS["inputs"][self.k]["R2"]["file"])
        self.Rmax = float(self.R[1][self.interior].max())

    def tsum(self, values, mask):
        """Per-tile sum of values over mask -> array (ntiles,)."""
        return np.bincount(self.tile_id[mask], weights=values[mask] if values is not None else None, minlength=self.ntiles)


# ---------------- noise / strength ----------------

def band_noise(T, img_mapped):
    Y = lum(img_mapped)
    return {b: mad_sigma(dog(Y, *s)[T.sky_cal]) for b, s in BANDS.items()}


def residual(noise_arm, noise_none):
    return {b: 100.0 * noise_arm[b] / noise_none[b] for b in BANDS}


def radial_power(T, img_mapped, nbins=24):
    """Radially averaged sky power spectrum of Y over sky-dominated tiles (diagnostic + blotch metric source)."""
    Y = lum(img_mapped)
    win = np.outer(np.hanning(TILE), np.hanning(TILE))
    fy = np.fft.fftfreq(TILE)[:, None]; fx = np.fft.fftfreq(TILE)[None, :]
    fr = np.sqrt(fy ** 2 + fx ** 2)
    ann = (fr >= 1 / 16) & (fr <= 1 / 4)  # spatial periods 4-16 px
    nx = (T.W + TILE - 1) // TILE
    per_tile = np.zeros(T.ntiles); used = np.zeros(T.ntiles, bool)
    prof = np.zeros(nbins); edges = np.linspace(0, 0.5, nbins + 1); cnt = 0
    for tid in T.tiles_used:
        y0, x0 = (tid // nx) * TILE, (tid % nx) * TILE
        if y0 + TILE > T.H or x0 + TILE > T.W:
            continue
        sky = T.m["sky"][y0:y0 + TILE, x0:x0 + TILE]
        if sky.mean() < 0.9:
            continue
        c = Y[y0:y0 + TILE, x0:x0 + TILE]
        P = np.abs(np.fft.fft2((c - c.mean()) * win)) ** 2
        per_tile[tid] = P[ann].sum(); used[tid] = True
        prof += np.histogram(fr, edges, weights=P)[0] / np.maximum(np.histogram(fr, edges)[0], 1); cnt += 1
    return per_tile, used, (prof / max(cnt, 1)).tolist()


# ---------------- detail ----------------

def faint_sums(T, img_mapped, ref_mapped):
    """Per-tile sums of squared band-pass error (all channels) on faint&evaluation, per band."""
    out = {}
    for b, s in BANDS.items():
        sq = np.zeros((T.H, T.W))
        for c in range(3):
            d = dog(img_mapped[c], *s) - dog(ref_mapped[c], *s)
            sq += d * d
        out[b] = T.tsum(sq, T.faint_eval)
    return out


def clip_counts(T, img_raw, inp_raw):
    """New near-saturated (>=0.98*input channel max) or non-positive pixels vs the input, per tile (interior)."""
    new = np.zeros((T.H, T.W), bool)
    for c in range(3):
        hi = 0.98 * inp_raw[c][T.interior].max()
        new |= ((img_raw[c] >= hi) & ~(inp_raw[c] >= hi)) | ((img_raw[c] <= 0) & ~(inp_raw[c] <= 0))
    return T.tsum(new.astype(float), T.interior)


# ---------------- detectors (B2 / C1 / C2) ----------------

def det_prep(T, none_mapped):
    bpY = lambda im: dog(lum(im), 2.0, 8.0)
    bR = bpY(T._Rhat)
    sigS = mad_sigma(bpY(none_mapped)[T.m["sky"]])
    b1, b2 = bpY(T.R1), bpY(T.R2)
    sigref = mad_sigma(dog(lum((T.R1 - T.R2) / 2), 2.0, 8.0)[T.m["sky"]])
    gate = (np.abs(b1) < 2 * sigref) & (np.abs(b2) < 2 * sigref)
    return {"bR": bR, "sigS": sigS, "sigref": sigref, "gate": gate}


def components(T, D, P, k=5.0, minpx=12):
    region = T.det_region & P["gate"]
    res = {}
    for sign in ("pos", "neg"):
        hit = region & ((D > k * P["sigS"]) if sign == "pos" else (D < -k * P["sigS"]))
        lab, n = ndi.label(hit, structure=np.ones((3, 3)))
        if n == 0:
            res[sign] = {"centroids": np.zeros((0, 2)), "tile_counts": np.zeros(T.ntiles)}; continue
        sizes = ndi.sum(np.ones_like(lab), lab, index=np.arange(1, n + 1))
        keep = np.where(sizes >= minpx)[0] + 1
        cen = np.array(ndi.center_of_mass(hit, lab, keep)) if len(keep) else np.zeros((0, 2))
        tc = np.zeros(T.ntiles)
        if len(cen):
            yi = np.clip(cen[:, 0].round().astype(int), 0, T.H - 1); xi = np.clip(cen[:, 1].round().astype(int), 0, T.W - 1)
            np.add.at(tc, T.tile_id[yi, xi], 1)
        res[sign] = {"centroids": cen, "tile_counts": tc}
    return res


def det_area(T):
    return T.tsum(None, T.det_region)  # pixels per tile of the faint+sky detection mask


# ---------------- stars ----------------

def star_cohort(T):
    import sep
    g = np.ascontiguousarray(T.R[1], dtype=np.float64)
    bkg = sep.Background(g, mask=~T.interior)
    data = g - bkg.back()
    obj = sep.extract(data, 5.0, err=bkg.globalrms, mask=~T.interior, deblend_cont=0.005)
    x, y = obj["x"], obj["y"]
    hlr, fl = sep.flux_radius(data, x, y, 6.0 * obj["a"].clip(1, None), 0.5, normflux=obj["flux"], subpix=5)
    ok = (obj["flag"] == 0) & (fl == 0) & np.isfinite(hlr) & (hlr > 0)
    # inside interior and >= 32 px from the frame edge
    yi, xi = np.clip(y.round().astype(int), 0, T.H - 1), np.clip(x.round().astype(int), 0, T.W - 1)
    edge = (x >= 32) & (x < T.W - 32) & (y >= 32) & (y < T.H - 32)
    dist_int = ndi.distance_transform_edt(T.interior)
    inside = dist_int[yi, xi] >= 16
    # isolation: no other detection within max(8, 3*HLR)
    from scipy.spatial import cKDTree
    tree = cKDTree(np.c_[x, y]); iso = np.ones(len(x), bool)
    for i in range(len(x)):
        r = max(8.0, 3.0 * hlr[i]) if np.isfinite(hlr[i]) else 8.0
        iso[i] = len(tree.query_ball_point([x[i], y[i]], r)) == 1
    peak = obj["peak"]
    base = ok & edge & inside & iso
    normal = base & (peak < 0.5 * T.Rmax)
    bright = base & (peak >= 0.5 * T.Rmax)
    med_hlr = float(np.median(hlr[normal]))
    return {"x": x[normal], "y": y[normal], "bx": x[bright], "by": y[bright], "hlr_R_median": med_hlr,
            "r_ap": 2.5 * med_hlr, "n_detected": int(len(x)), "n_cohort": int(normal.sum()), "n_bright": int(bright.sum())}


def photometry(img_raw, xs, ys, r_ap):
    """Per star: green flux, R/G/B fluxes, HLR (green), EE fractions at 1/2/4 px; NaN = failed (attrition)."""
    from astropy.stats import sigma_clipped_stats
    import sep
    ri, ro = 4.0 * r_ap, 6.0 * r_ap
    h = int(math.ceil(ro)) + 2
    H, W = img_raw.shape[1:]
    n = len(xs); res = {k: np.full(n, np.nan) for k in ("f_r", "f_g", "f_b", "hlr", "ee1", "ee2", "ee4", "peak")}
    for i, (x, y) in enumerate(zip(xs, ys)):
        x0, y0 = int(round(x)), int(round(y))
        if x0 - h < 0 or y0 - h < 0 or x0 + h >= W or y0 + h >= H:
            continue
        cut = img_raw[:, y0 - h:y0 + h + 1, x0 - h:x0 + h + 1]
        cx, cy = x - (x0 - h), y - (y0 - h)
        yy, xx = np.mgrid[0:cut.shape[1], 0:cut.shape[2]]
        rr = np.hypot(xx - cx, yy - cy)
        annm = (rr >= ri) & (rr <= ro)
        fl = []
        sub = []
        for c in range(3):
            med = sigma_clipped_stats(cut[c][annm], sigma=3.0, maxiters=5)[1]
            s = np.ascontiguousarray(cut[c] - med)
            sub.append(s)
            f, _, flg = sep.sum_circle(s, np.array([cx]), np.array([cy]), r_ap, subpix=5)
            fl.append(float(f[0]))
        if not (np.isfinite(fl[1]) and fl[1] > 0):
            continue
        res["f_r"][i], res["f_g"][i], res["f_b"][i] = fl
        g = sub[1]
        hr, flg = sep.flux_radius(g, np.array([cx]), np.array([cy]), np.array([r_ap]), 0.5, normflux=np.array([fl[1]]), subpix=5)
        if flg[0] == 0 and np.isfinite(hr[0]) and hr[0] > 0:
            res["hlr"][i] = float(hr[0])
        for rk, rad in (("ee1", 1.0), ("ee2", 2.0), ("ee4", 4.0)):
            f, _, _ = sep.sum_circle(g, np.array([cx]), np.array([cy]), rad, subpix=5)
            res[rk][i] = float(f[0]) / fl[1]
        res["peak"][i] = float(g[rr <= 1.5].max())
    return res


def star_changes(ph_arm, ph_in):
    """Relative changes per star vs the shallow input; lost = NaN in arm while valid in input (attrition)."""
    valid_in = np.isfinite(ph_in["f_g"]) & np.isfinite(ph_in["hlr"])
    lost = valid_in & ~(np.isfinite(ph_arm["f_g"]) & np.isfinite(ph_arm["hlr"]) & (ph_arm["f_r"] > 0) & (ph_arm["f_b"] > 0))
    with np.errstate(divide="ignore", invalid="ignore"):
        flux = ph_arm["f_g"] / ph_in["f_g"] - 1
        hlr = ph_arm["hlr"] / ph_in["hlr"]
        gr = (ph_arm["f_g"] / ph_arm["f_r"]) / (ph_in["f_g"] / ph_in["f_r"]) - 1
        bg = (ph_arm["f_b"] / ph_arm["f_g"]) / (ph_in["f_b"] / ph_in["f_g"]) - 1
        col = np.maximum(np.abs(gr), np.abs(bg))
    return {"valid_in": valid_in, "lost": lost, "flux": flux, "hlr": hlr, "col": col, "gr": gr, "bg": bg,
            "ee": {k: ph_arm[k] / ph_in[k] for k in ("ee1", "ee2", "ee4")}}


def star_stats(ch, idx=None):
    v = ch["valid_in"] if idx is None else ch["valid_in"][idx]
    sel = (lambda a: a[idx]) if idx is not None else (lambda a: a)
    lost = sel(ch["lost"])[v]; n = int(v.sum())
    ok = ~lost
    flux = np.abs(sel(ch["flux"])[v]); hlr = sel(ch["hlr"])[v]; col = sel(ch["col"])[v]
    out = {"n": n, "attrition": float(lost.mean()) if n else math.nan,
           # lost stars count as changed (conservative) in the change shares
           "flux_gt10": float(np.mean(lost | (flux > 0.10))) if n else math.nan,
           "flux_gt5": float(np.mean(lost | (flux > 0.05))) if n else math.nan,
           "col_gt5": float(np.mean(lost | (col > 0.05))) if n else math.nan,
           "col_median": float(np.median(col[ok])) if ok.any() else math.nan,
           "hlr_median": float(np.median(hlr[ok])) if ok.any() else math.nan,
           "hlr_spread": float(np.percentile(hlr[ok], 95) - np.percentile(hlr[ok], 5)) if ok.any() else math.nan}
    return out


def star_report(ch):
    v = ch["valid_in"] & ~ch["lost"]
    r = {}
    for k in ("flux", "hlr", "col"):
        a = ch[k][v]
        r[k] = {"p5": float(np.percentile(a, 5)), "p50": float(np.percentile(a, 50)), "p95": float(np.percentile(a, 95))} if len(a) else None
    for k, a in ch["ee"].items():
        a = a[v]; r[k] = float(np.median(a)) if len(a) else None
    return r


# ---------------- bootstrap + gates (B1, C1) ----------------

def boot_tiles(tiles, nres, seed):
    rng = np.random.default_rng(seed)
    return rng.integers(0, len(tiles), size=(nres, len(tiles)))


def one_sided(samples, alpha=0.05):
    s = np.asarray(samples, float); s = s[np.isfinite(s)]
    if len(s) == 0:
        return math.nan, math.nan
    return float(np.quantile(s, alpha)), float(np.quantile(s, 1 - alpha))


def two_sided(samples):
    s = np.asarray(samples, float); s = s[np.isfinite(s)]
    if len(s) == 0:
        return math.nan, math.nan
    return float(np.quantile(s, 0.025)), float(np.quantile(s, 0.975))


def gate_superiority(L, U, m):
    if U <= -m: return "PASS"
    if L > -m: return "FAIL"
    return "UNRESOLVED"


def gate_noninf(L, U, h):
    if not (np.isfinite(L) and np.isfinite(U)): return "UNRESOLVED"
    if U < h: return "PASS"
    if L >= h: return "FAIL"
    return "UNRESOLVED"


def gate_range(lo2, hi2, a, b):
    if not (np.isfinite(lo2) and np.isfinite(hi2)): return "UNRESOLVED"
    if lo2 >= a and hi2 <= b: return "PASS"
    if hi2 < a or lo2 > b: return "FAIL"
    return "UNRESOLVED"


def components_v5(T, D, P, k=5.0, minpx=12):
    """Proposed v5 D1 (relay 5811, pending Codex): components on (faint|sky)&interior without a per-pixel gate;
    a component counts only if the frozen R1/R2 gate holds at its extremum pixel."""
    res = {}
    for sign in ("pos", "neg"):
        hit = T.det_region & ((D > k * P["sigS"]) if sign == "pos" else (D < -k * P["sigS"]))
        lab, n = ndi.label(hit, structure=np.ones((3, 3)))
        tc = np.zeros(T.ntiles)
        if n == 0:
            res[sign] = {"centroids": np.zeros((0, 2)), "tile_counts": tc}; continue
        ids = np.arange(1, n + 1)
        sizes = ndi.sum(np.ones_like(lab), lab, ids)
        ext = (ndi.maximum_position if sign == "pos" else ndi.minimum_position)(D, lab, ids)
        cen = np.array(ndi.center_of_mass(hit, lab, ids))
        keep = np.array([sizes[i] >= minpx and bool(P["gate"][ext[i]]) for i in range(n)])
        cen = cen[keep] if keep.any() else np.zeros((0, 2))
        if len(cen):
            yi = np.clip(cen[:, 0].round().astype(int), 0, T.H - 1); xi = np.clip(cen[:, 1].round().astype(int), 0, T.W - 1)
            np.add.at(tc, T.tile_id[yi, xi], 1)
        res[sign] = {"centroids": cen, "tile_counts": tc}
    return res
