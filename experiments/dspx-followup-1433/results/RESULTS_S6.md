# #1433 follow-up: §6 rejection analysis (descriptive; `rejection_s6.py`; data in `rejection_s6.json`)

## Units, per engine
| Engine | When it rejects | Map grid | Low/high semantics | Denominator used |
|---|---|---|---|---|
| DSPX | before drizzle | none (report counts only; no pixel maps, none inferred) | ESD low/high outliers; range and "no data" reported separately | N × P − no data − range |
| WBPP | before drizzle | registered (non-drizzle master) | `rejection_low` includes range (≤ 0, off-frame) samples; `rejection_high` outliers only | N × P − range_low (v1.1 B) |
| Siril | **after** drizzle | drizzle-1× output | GESDT low/high rejmaps, fraction of N | nominal N × P |

N = each engine's own integration count (frame ledger v1.7.3); P = 1080 × 1920.

## Cross-engine totals, % of each engine's own denominator (R / G / B)

| Set | DSPX low | DSPX high | WBPP outlier low | WBPP high | Siril low | Siril high |
|---|---|---|---|---|---|---|
| M 51 full | 0.010 / 0.010 / 0.010 | 0.023 / 0.032 / 0.024 | 0.010 / 0.010 / 0.010 | 0.022 / 0.030 / 0.023 | 0.027 / 0.039 / 0.025 | 0.154 / 0.141 / 0.155 |
| M 51 H1 | 0.011 / 0.012 / 0.012 | 0.031 / 0.044 / 0.033 | 0.011 / 0.012 / 0.012 | 0.029 / 0.041 / 0.031 | 0.063 / 0.092 / 0.059 | 0.296 / 0.268 / 0.300 |
| M 51 H2 | 0.016 / 0.016 / 0.017 | 0.038 / 0.050 / 0.040 | 0.011 / 0.012 / 0.012 | 0.029 / 0.041 / 0.031 | 0.063 / 0.092 / 0.059 | 0.297 / 0.268 / 0.300 |
| NGC 281 full | 0.013 / 0.019 / 0.015 | 0.059 / 0.088 / 0.063 | **combined only (fallback)** | 0.053 / 0.074 / 0.058 | 0.011 / 0.015 / 0.011 | 0.107 / 0.108 / 0.107 |
| NGC 281 H1 | 0.019 / 0.028 / 0.025 | 0.082 / 0.119 / 0.089 | combined only | 0.071 / 0.100 / 0.078 | 0.031 / 0.043 / 0.031 | 0.202 / 0.202 / 0.202 |
| NGC 281 H2 | 0.017 / 0.030 / 0.024 | 0.078 / 0.121 / 0.089 | combined only | 0.075 / 0.101 / 0.080 | 0.030 / 0.043 / 0.031 | 0.202 / 0.202 / 0.201 |

- **M 51 H1/H2 near-equal rates are not a copy.** The raw counts differ between halves. For example WBPP high R is 305,674 against 304,813, and Siril low R is 675,310 against 677,838 (`rejection_s6.json`).
- **WBPP NGC 281 low → v1.1 B fallback, applied as frozen.**
  - outlier_low < 0 at 2.2–2.5 M samples per set, so WBPP NGC 281 low is reported only as combined (outlier + range): 32.8 % of N × P. The combined figure is dominated by off-frame range samples (common coverage 0.625).
  - Like-for-like outlier-low comparisons with it are prohibited.
  - Likely mechanism, not verified: the range counts come from all *registered* frames (1,012 / 507 / 505), while the maps' N is the *integrated* count (1,008 / 504 / 504; 4 / 3 / 1 frames weight-excluded at integration). The M 51 sets have registered = integrated, and the split worked there with 0 negative samples.
- **Siril (post-drizzle) rejects at a higher rate than the pre-drizzle engines**, about 4–10× DSPX/WBPP for high on M 51 (per channel, against both engines: full 4.4–7.1×, halves 5.4–10.2×), in rates over different denominators and grids.
  - The halves (≈ ½ N) roughly double Siril's rates; the pre-drizzle engines change much less.
  - This is reported as **description only**. Any link to the §5 noise results is an association, not a cause (§6, §8).

## DSPX per-frame rejection (full stacks; DSPX only)
- **M 51:**
  - median per frame: low 398, high 1,070;
  - 95th percentile: low 907, high 3,167;
  - Spearman correlation between frame weight and total rejected: −0.41.
- **NGC 281:**
  - median per frame: low 220, high 1,957;
  - 95th percentile: low 837, high 4,636;
  - Spearman: −0.64. Lower-weight frames lose more samples.
- The top five frames by total rejection are listed in the JSON.

## Regional rates (WBPP and Siril SEPARATELY, full stacks; frozen v1.2 masks carried by WCS; % low / high, G channel)

| Region | Siril M 51 | WBPP M 51 (outlier low) | Siril NGC 281 | WBPP NGC 281 (combined low) |
|---|---|---|---|---|
| star core | 0.035 / 0.173 | 0.009 / 0.050 | 0.015 / 0.137 | 13.85 / 0.080 |
| star annulus | 0.042 / 0.151 | 0.010 / 0.030 | 0.018 / 0.123 | 14.15 / 0.069 |
| subject | 0.041 / 0.151 | 0.008 / 0.030 | 0.025 / 0.174 | 0.009 / 0.061 |
| sky | 0.042 / 0.150 | 0.010 / 0.029 | 0.017 / 0.116 | 16.13 / 0.071 |
| edge | 0.026 / 0.098 | 0.010 / 0.035 | 0.008 / 0.053 | 45.81 / 0.085 |

- All channels are in the JSON, with explicit `low_count`/`low_denominator`/`high_count`/`high_denominator` per region and channel.
- **Denominators (corrected 2026-11-27, Codex 5780):** WBPP NGC 281 low is the v1.1 B fallback *combined* low, which includes range-rejected samples, so its denominator is the nominal N × region pixels (not N − range_low). An earlier version divided by N − range_low and overstated it (edge 84.73, sky 19.24). WBPP high, WBPP M 51 outlier low and Siril use their own stated denominators (Siril nominal N; WBPP N − range_low for high and outlier low).
- **High-rate eligibility caveat:** WBPP range counts (registered frames ≤ 0) include frames that integration excluded, so N − range_low is an approximate eligible count and WBPP high percentages are approximate, not exact eligible-sample rates.
- **Mask carriage:** mask WCS comes from a fresh ASTAP solve of a scratch copy of the #1413 Siril master, with its hash checked against the mask receipt.
- **Engine pixels outside the mask footprint:** Siril 0; WBPP 52,273 (M 51) and 615,252 (NGC 281).
- **Within-engine patterns:**
  - Siril rejects high most in star cores (M 51) and in the subject (NGC 281's bright nebula).
  - WBPP rejects high most in star cores on M 51 (0.050). On NGC 281 its edge (0.085) and star cores (0.080) are similar.
- **Prohibited:** no pooled pixel correlation, no cross-engine pixel-overlap claim, and no DSPX spatial claim.
