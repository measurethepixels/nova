# #1433 follow-up: §5 primary metrics (scored 2026-11-27, wrapper v3, every receipt `post_run_problems == []`)

Reference arm: this follow-up's Siril drizzle-1× GESDT master. N = flux-normalised 2–4 px band noise, gap = 100 × (σ_arm/σ_Siril − 1). Rules as frozen in §5, applied by `apply_rules.py`. Nothing was retuned or rerun.

| Target | Arm | N gap full / H1 / H2 (%) | N verdict | ΔFWHM full / H1 / H2 (px) | F verdict |
|---|---|---|---|---|---|
| M 51 | DSPX | −0.02 / −0.37 / −0.46 | unresolved | +0.001 / −0.032 / −0.014 | unresolved |
| M 51 | WBPP | +3.98 / +3.44 / +3.56 | **resolved: higher noise than Siril** | +0.016 / −0.045 / −0.015 | unresolved |
| NGC 281 | DSPX | +8.10 / +9.46 / +7.00 | **resolved: higher noise than Siril** | −0.027 / −0.017 / −0.024 | unresolved |
| NGC 281 | WBPP | +7.40 / +7.69 / +6.37 | **resolved: higher noise than Siril** | −0.037 / −0.046 / −0.052 | unresolved |

**M 51 best-quality non-drizzle control** (full only, descriptive; no halves exist under §3 amendment 4):
- DSPX N −2.17 %, ΔFWHM −0.021 px;
- WBPP N +1.48 %, ΔFWHM −0.027 px.

**Allowed claim (§8) wording:** "On these two targets, with these frozen configurations:
- WBPP's flux-normalised 2–4 px band noise was ~4.0 % (M 51) and ~7.4 % (NGC 281) higher than Siril's;
- DSPX's was ~8.1 % higher on NGC 281, and unresolved on M 51;
- FWHM differences were unresolved everywhere (all |ΔFWHM| ≤ 0.06 px)."

No "best engine", depth or causal claims.

**Descriptive context (no threshold):**
- **Neighbour correlation, full stacks:**
  - M 51: DSPX 0.268, Siril 0.272, WBPP 0.267.
  - NGC 281: DSPX 0.353, Siril 0.394, WBPP 0.352.
- **NGC 281, Siril lower in every band:** Siril's noise is lower in every band from 0–1 px to 8–16 px. This is descriptive only: the scorer's band MADs and single high-pass neighbour correlation do not isolate covariance effects, so the contributions of neighbour correlation and resampling remain unquantified. Cause is not claimed (see §6 for the post- versus pre-drizzle rejection units).
- **NGC 281 frame counts:**
  - Siril integrated 1,015 frames, DSPX 1,012 and WBPP 1,008 (frame ledger, v1.7.3).
  - The expected noise effect of 3–7 frames is about 0.15–0.35 %, far below the observed gaps. This is stated as arithmetic, not as a test.
- **Common coverage:** 0.875 (M 51) and 0.625 (NGC 281).
- **NGC 281 limitation:** the scorer's sky mask can contain faint outer nebula (§7 limitation).


**Block-paired bootstrap of the 2–4 px noise gap** (§5 "also reported", descriptive; it never overrides the rule).
- Method: 64 px blocks over common sky, 2,000 resamples, seed 1433, paired draws. The script is `bootstrap_gap.py`.
- Guard: the rebuilt σ must equal `scores.json`. It passed on all 7 sets, and a deliberately tampered `scores.json` was refused with exit 3.

Values are the gap % and its 2.5–97.5 % interval:

| Set | DSPX | WBPP |
|---|---|---|
| M 51 full | −0.02 [−0.17, +0.15] | +3.98 [+3.70, +4.23] |
| M 51 H1 | −0.37 [−0.54, −0.18] | +3.44 [+3.16, +3.73] |
| M 51 H2 | −0.46 [−0.63, −0.29] | +3.56 [+3.28, +3.84] |
| NGC 281 full | +8.10 [+7.65, +8.51] | +7.40 [+6.84, +7.94] |
| NGC 281 H1 | +9.46 [+8.95, +9.96] | +7.69 [+7.10, +8.26] |
| NGC 281 H2 | +7.00 [+6.53, +7.42] | +6.37 [+5.91, +6.87] |
| M 51 non-drizzle control | −2.17 [−2.38, −1.98] | +1.49 [+1.20, +1.76] |

- **M 51 DSPX** stays **unresolved** under the frozen rule:
  - the full gap is below 1.5 %, and its interval spans 0;
  - the halves' small negative gaps (about −0.4 %) have intervals that exclude 0, but they are far below the 1.5 % engineering threshold.
- **Limitation of the interval:** these intervals reflect only spatial sampling of sky pixels within one stack. They do not capture frame-sampling or run-to-run variation.

**Prereg items:** all done. The block bootstrap is above; the §6 rejection analysis is in `RESULTS_S6.md`.

**Checker:** Codex reproduces these from the receipts.
