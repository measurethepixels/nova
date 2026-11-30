# #1236 / #1452 — Equal-strength denoise study: prespecified plan v2

v2, 2026-11-28: adopts Codex Advisor AMEND 5803 (#1236 c7242280554) in full. The **Amendments v2** section below supersedes any conflicting v1 text, which is kept for history (`plan_v1.md`).

Draft 2026-11-28 by Claude (maker/recommender). Advisor: Codex. Checker: Codex.
Jeff asked for this plan on 2026-11-28 ("Yes" to writing up the equal-strength plan for a Codex review before anything runs).
Nothing runs until Codex returns PASS/AMEND and the plan is frozen by hash.

## Purpose
One study that (a) meets #1236's "Done when" (an equal-strength report in `docs/reports/`, the excluded arms with reasons, a recommendation, and a Codex reproduction of one arm) and (b) supplies the frozen strengths and acceptance rules that #1452's held-out pipeline runs need. The stage under test is the **linear** pre-stretch denoise (`denoise_linear`, NXT 0.70 in production). The nonlinear `noise_reduction` pass is out of scope.

## Frozen inputs (already archived; no new stacking)
`<archive>/sliceC/run_20261109_151158/` (receipt `slice_c_receipt.json`):

| Target | Shallow seeds | Reference | Reference halves |
|---|---|---|---|
| M 16, M 51, NGC 6888 | `*_S1.fit`, `*_S2.fit`, `*_S3.fit` (disjoint shallow draws, 10–15 %) | `*_R.fit` (the complement) | `*_R1.fit`, `*_R2.fit` (disjoint halves of R) |

- Masks: as used in the user-style run (`reference-diagnostic-support-rebound-v2`), derived from R only.
- Mapping: the one frozen affine per S/R pair (`apply_shared_affine`), fitted before arm outputs are examined. The same mapping is applied to every arm, with no per-output refit. **S2 and S3 need their own frozen affines, fitted the same way as S1, before any arm is run on them.**
- Orientation: correlation-determined per engine (NXT and SyQon row-flipped), and recorded.

**Role of each seed**
- **S2 = calibration seed.** Strength settings are chosen here only.
- **S1 and S3 = scoring seeds.** Scoring uses the settings frozen from S2. No retuning.
- **R1 vs R2 = reference noise floor.** A difference between arms counts only if it exceeds the R1-vs-R2 disagreement for the same metric.

## Arms
| Arm | Strength control | Notes |
|---|---|---|
| none | — | Control |
| NXT (production) | native `denoise` amount, sweep 0.3 / 0.5 / 0.7 / 0.85 / 0.95 | 0.70 is the production control and is always reported |
| DeepSNR 1.3.2, model 2, `--linear` | output/input blend a·out + (1−a)·in | No native amount. Local binary only; never copied, bundled or committed |
| MLDenoise v42, Precision_High | native amount, sweep 0.3 / 0.5 / 0.7 / 0.9 / 1.0 | PI 1.9.5 container, licensed home copy |
| Prism Essential / Advanced / Ultra / Max | blend | Four separate arms; `syqon` container, existing keyring only, no new sign-in |
| Cosmic Clarity (in-process) | native denoise strength if exposed, else blend | Per-frame cost about 395 s on CPU |
| GraXpert AI denoise | native strength, sweep | CPU only |
| TGVDenoise (PI defaults) | blend | Classical baseline; reported, not a candidate |

- **Secondary view:** the blend sweep is also computed for every arm, including those with native amounts, so all arms can be compared on one common control.
- **Cost of the blend view:** it is post-hoc arithmetic on one default run per arm, seed and target, so it needs no new engine runs.
- **Spectrum caveat:** a blend keeps a fraction of the input's (white-ish) noise. The noise power spectrum is therefore reported alongside MAD (see Metrics).

## Strength matching (on S2 only)
1. **Primary level L0:** NXT 0.70's achieved sky-noise residual in the 2–4 px DoG band, as a percentage of none, per target.
   - Each arm's setting is the one whose S2 residual falls within ±3 pp of L0. Linear interpolation between sweep points is allowed for blend only.
   - An arm that can't reach L0 is marked **unmatched** and is reported, not dropped.
2. **Pareto view:** two further levels, L−, at 0.5 × L0's residual, and L+, at 1.5 × L0. Results are reported as noise-vs-detail curves across all three levels, so that "stronger wins" isn't confused with "better".
3. **Freeze:** the chosen settings are recorded in `strengths_frozen.json` and hashed before any S1 or S3 output is scored.

## Metrics (scored on S1 and S3 against R, after the frozen affine)
| Family | Metric | Failure it catches |
|---|---|---|
| Effect | Sky noise, 1.4826·MAD of DoG bands at 1–2, 2–4 and 4–8 px; sky noise power spectrum | Not actually denoising, or reshaping noise into blotches |
| Detail | Faint-mask band-pass error vs R at 1–2, 2–4 and 4–8 px; object-mask residual RMS | Smoothing away real faint signal |
| Stars | Fixed cohort photometry (below): aperture-flux ratio distribution, half-light radius ratio, G/R and B/G ratio change, peak/encircled-energy profile at 1, 2 and 4 px | Star erosion, bloating or colour shifts hidden by medians |
| Artefacts | Blotch detector: excess sky power in the 4–16 px band vs none. False-feature detector: S-minus-R residual structure on the faint mask that both R1 and R2 do not support | Mottle, worms, invented structure |
| Clipping | New saturated or near-zero pixels vs input | Core clipping (as seen with Cosmic Clarity) |
| Practical | Runtime, peak memory, backend/version hashes, threads | Production fit |

**Star cohort (fixed from R, before any arm is examined)**
- Selection: sep detections on R's green channel with extraction and measurement flags = 0; peak < 0.5 × R's maximum; at least 32 px from the edge; **isolated**, with no other detection within max(8 px, 3 × half-light radius).
- The same cohort is measured on every arm.
- A star an arm loses, or that fails photometry on it, is counted as an attrition failure for that arm, not removed.
- Saturated cores are evaluated separately in their own cohort (peak ≥ 0.5 × R max).

## Predeclared per-target acceptance (candidate vs NXT, at L0)
A candidate **beats NXT on a target** only if, on **both** S1 and S3, every one of the following holds:

| Check | Rule |
|---|---|
| Faint detail, 1–2 px | Lower than NXT by ≥ 2.0 pp |
| Faint detail, 2–4 and 4–8 px | Not worse than NXT by > 1.0 pp |
| Star flux | Share of cohort stars with >10 % aperture-flux change ≤ NXT's share + 2 pp; attrition ≤ NXT's + 1 % |
| Star size | Median half-light-radius ratio between 0.97 and 1.03 |
| Star colour | Median |Δ(G/R)| and |Δ(B/G)| ≤ 2 % |
| Clipping | New saturated pixels ≤ NXT's + 0.1 % of the frame |
| Artefacts | Blotch power ≤ NXT's × 1.10; no false-feature flag that both R1 and R2 do not support |

- Each margin must also exceed the R1-vs-R2 noise floor for that metric; otherwise the result is a **tie**.

**Overall outcome**
- **Recommended over NXT:** the candidate beats NXT on ≥ 2 of 3 targets and fails a star, clipping or artefact rule on none.
- Otherwise the report states **"no winner"** or a **target/scale tradeoff**. A "no winner" result is an acceptable closing result for #1236.

## Excluded, with reasons (recorded in the report)
- **Nonlinear inputs:** the stage under test is linear. Nonlinear results from the user-style run stay descriptive only.
- **GPU runs:** no spend is authorized.
- **Prism via the Seti Astro / SASpro plugin packages:** out of scope (Jeff, 2026-10-31).

## Deliverables
- Archive: `<archive>/B2/equal-strength-<date>/`, holding inputs, outputs, `runs.tsv` with hashes, `strengths_frozen.json`, metric JSON and the scripts. The `runs.tsv` rows are only appended after each file is closed (avoids the NUL-table repeat).
- Report: `docs/reports/denoise_equal_strength_1236.md`, on a branch, as a PR for Codex check.
- Checker: Codex independently reproduces at least one candidate arm and NXT on one target and seed from the archived files.
- #1452 Phase 2 (the held-out pipeline runs) uses only `strengths_frozen.json` and this plan's acceptance table. It does not start until this report passes.

## Cost and boundaries
- **Cost:** CPU only, about 4–6 h of engine time for S2 and S3 across all arms and sweeps (S1 defaults already exist). Heavy runs go in system-level units.
- **No production mutation:** no settings, defaults or deploys change.
- **No new licence activations or sign-ins.** DeepSNR is never redistributed.
- **Publication:** results go on GitHub issues only. Any episode or public use is Jeff-gated.

## Questions for the Advisor
1. Is ±3 pp at the 2–4 px band the right matching criterion, or should matching use the full sky noise power spectrum?
2. Are blend-based strength controls acceptable as the primary control for arms without a native amount?
3. Are the acceptance margins sensible, especially the 2.0 pp faint-detail and 2 pp star-flux margins?
4. Is S2-only calibration plus S1/S3 scoring sufficient separation, given that all seeds share nights and conditions?


---

## Amendments v2 (Codex AMEND 5803). These supersede v1 where they conflict.

### A1. Strength matching
- **Units.**
  - *Residual:* `r = 100 × noise_band(arm) / noise_band(none)`, using the **same seed's frozen none output**. Each band is a DoG band: 1.4826·MAD on the frozen sky mask, after the frozen affine.
  - *pp:* percentage points of `r`.
  - *L0:* NXT 0.70's `r` in the 2–4 px band on S2.
- **Every candidate setting is an actual image, scored directly.** Blends are computed and measured as images, never interpolated from endpoint scores.
- **Search grid, frozen:**

  | Control | Grid |
  |---|---|
  | Blend `a` | 0.05 to 1.00, step 0.05 |
  | NXT amount | 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 0.95 |
  | MLDenoise amount | 0.30, 0.50, 0.70, 0.90, 1.00 |
  | Cosmic Clarity strength | 0.25, 0.50, 0.75, 1.00 (only if exposed) |
  | GraXpert strength | 0.25, 0.50, 0.75, 1.00 |

- **Qualifying setting:** `|r_S2 − L0| ≤ 3 pp`.
- **Tie-break:**
  1. smallest `|r_S2 − L0|`;
  2. then the weaker setting (lower `a` or amount);
  3. then lexical order of the setting string.
- **No qualifying grid point:** the arm is "unmatched" at that level and is reported.
- **Reported on S1 and S3:** the achieved `r` for the frozen S2 setting, and a match failure if it is beyond ±3 pp.
- **Sensitivity:** each candidate is also scored at its qualifying grid points nearest `L0 − 3` and `L0 + 3`. A "beats NXT" call stands only if it holds at **both** ends. Otherwise it is reported as "sensitive to the strength match".
- **Diagnostics only:** the 1–2 and 4–8 px bands and the radially averaged sky power spectrum. They are reported, never used to choose a setting.

### A2. Blend workflows
- **What gets blended:** each arm's single default native output is the blend endpoint `a = 1`. The default settings are frozen in `pins.json`:

  | Arm | Default native settings |
  |---|---|
  | DeepSNR | model 2, `--linear`, default stride |
  | Prism tiers | the qualified tier defaults |
  | MLDenoise | 0.9, Precision_High |
  | NXT | 0.70 |
  | Cosmic Clarity | defaults |
  | GraXpert | defaults |
  | TGV | PI defaults |

- **Arithmetic and order:**
  - `out = a·arm + (1−a)·input`, in signed float32, per channel.
  - This happens after orientation correction and before the frozen affine.
  - The affine and masks are then applied identically to every arm.
- **Reporting:** a blend curve is labelled **"blend workflow"**. It is never presented as the tool's native-strength sweep. For arms that have both, the two are reported separately.

### A3. Metric and margin definitions (proposed engineering tolerances)

**Faint-detail error**
- Formula: `E_b = 100 × RMS_faint(bp_b(arm) − bp_b(R̂)) / RMS_faint(bp_b(none) − bp_b(R̂))`, where:
  - `R̂` is R after the frozen affine;
  - `bp_b` is the band-pass for band b;
  - the RMS is taken over the frozen faint mask.
- Unit: pp of `E_b`.

**Stars**

| Item | Frozen definition |
|---|---|
| Comparison baseline | Each star in the arm vs the same star in the **shallow input** (a denoiser should not change stars); also shown vs R for context |
| Arm vs NXT | Compared through these per-arm shares |
| Aperture radius | 2.5 × the cohort's median R half-light radius |
| Background | Annulus 4–6 × that radius, sigma-clipped median |
| Photometry | sep, on the green channel |
| Colour | Per-star G/R and B/G from the same apertures. Change is **relative**: `|ratio_arm/ratio_input − 1|` |

- **Reported for flux, half-light radius and colour:**
  - the 5th, 50th and 95th percentiles;
  - the share of stars changing by more than 5 % and by more than 10 %;
  - attrition.
- **Gates:**
  - median relative colour change ≤ 2 %;
  - the share of stars with colour change > 5 % ≤ NXT's share + 2 pp;
  - the half-light-radius median ratio between 0.97 and 1.03, and its 5th–95th percentile spread no wider than NXT's + 0.02.
- **"Saturated" becomes "bright-core":** the peak ≥ 0.5 × R-max cohort is renamed **bright-core**. No sensor-saturation claim is made, since no documented threshold is pinned.

**Uncertainty, frozen**
- *Image metrics:* paired block bootstrap over 64 × 64 px tiles (this respects spatial correlation), 2,000 resamples, seed 1236.
- *Star metrics:* paired bootstrap over cohort stars, with the same settings.
- **"Counts":** a difference counts only if its point estimate meets the margin **and** the 95 % interval of the paired (candidate − NXT) difference excludes 0. Otherwise it is **"unresolved under this test"**. That wording never means "equivalent".

**R1/R2 rule**
- The v1 rule ("must exceed the R1-vs-R2 floor") is **removed**.
- R1-vs-R2 disagreement is reported as a reference-limit diagnostic, per metric.
- Reference uncertainty is propagated by recomputing each arm-to-reference metric against R1 and against R2 (same affine recipe, refitted per half on calibration support only). The spread is reported. A verdict that flips between R1 and R2 is labelled **"reference-limited"**.

### A4. Seeds and the meaning of a recommendation
- **S2** is the calibration seed.
- **S3** is the primary validation seed.
- **S1** is labelled **"previously observed"**: its outputs informed the user-style run. It is reported, but a verdict requires S3. S1 is supporting evidence only.
- **Shared nights:** all seeds come from shared nights, which limits independence. The three targets are **development evidence**.
- **"Recommended over NXT"** now means only **"eligible for #1452's held-out evaluation"** on untouched targets. Production rollout remains Jeff-gated.

### A5. Operational artefact detectors (frozen before any candidate output is examined)

**Noise estimate**
- Reference noise `σ_ref,b` = 1.4826·MAD of `bp_b(R1 − R2)/2` on the sky mask.
- Shallow sky noise `σ_S,b` = 1.4826·MAD of `bp_b(none)` on the sky mask.

**False-feature detector**
1. On the faint plus sky masks, take the 2–8 px band-pass `D = bp(arm) − bp(R̂)`.
2. Flag a pixel when `D > 5·σ_S` **and** `|bp(R1)|` and `|bp(R2)|` are both `< 2·σ_ref`.
3. Keep 8-connected components of ≥ 12 px.
4. Metric: components per megapixel of mask.

- **Fail:** more than 1.5 × NXT's count + 2 per MP.
- **Validation:** the detector is first checked on the none arm and NXT, before any candidate. If either fails, the detector is fixed before any candidate is examined.

**Blotch detector**
- Sky power in the 4–16 px annulus of the radially averaged power spectrum, as a ratio to none.
- **Fail:** more than 1.10 × NXT's ratio.

### A6. Arms, availability and pins
- **Prism tiers:** run only those qualified under #1391 at the pinned build, and within the pending #1236 scope amendment. Every unqualified tier is listed as excluded, with the gate it fails. This plan authorizes no new Prism qualification.
- **Engine runs:** this plan itself authorizes none. Execution needs Jeff's go, after Codex re-checks v2.
- **`pins.json` is frozen and hashed before any run.** It holds:
  - S/R/R1/R2 file hashes, plus seed-disjointness evidence from the slice-C receipt (frame lists, with intersections = ∅);
  - binary and model hashes for every engine;
  - all sweep grids and default settings;
  - mask and cohort identities (hashes);
  - the affine recipes;
  - normalization and blend arithmetic;
  - bootstrap seeds.
- **Existing S1 outputs** are reused only if their input, settings and binary hashes match `pins.json`. Otherwise they are labelled "historical diagnostic" and rerun.

---

## Amendments v3 (Codex AMEND 5806). These supersede v2 A3's "Counts" rule and A5's validation, and extend A6.

### B1. Directional decision rules (replace "CI excludes 0")
For every metric where lower is better, `d = candidate − NXT`, with paired bootstrap one-sided 95 % bounds `U` (upper) and `L` (lower). Each gate returns PASS, FAIL or UNRESOLVED:

| Gate type | Used for | PASS | FAIL | UNRESOLVED |
|---|---|---|---|---|
| **Superiority**, margin m | Faint detail 1–2 px (m = 2.0 pp) | `U ≤ −m` (the whole interval is at least m better) | `L > −m` (confidently short of the margin) | otherwise |
| **Non-inferiority**, harm limit h | Faint detail 2–4 / 4–8 px (h = +1.0 pp); star >10 % flux-change share (h = +2 pp); attrition (h = +1 %); >5 % colour-change share (h = +2 pp); HLR 5–95 % spread (h = +0.02); new bright-core clipping (h = +0.1 % of frame); blotch ratio (h = ×1.10, tested on log ratio) | `U < h` | `L ≥ h` | otherwise. A wide interval crossing h cannot establish safety |
| **Absolute range** | Median relative colour change ≤ 2 %; median HLR ratio in [0.97, 1.03] | the two-sided 95 % interval lies entirely inside the range | the interval lies entirely outside | otherwise |

- **Beats NXT on a target:** every gate PASSes on S3. This must also hold at both sensitivity ends (A1), and against both R1 and R2.
- **Any UNRESOLVED:** the result is "unresolved under this test" for that target.
- **Any FAIL:** the candidate fails on that target.
- **R1/R2:** the same rules are applied to each metric recomputed against R1 and against R2. A verdict that differs between them is "reference-limited", and is never counted as PASS.
- **S1:** the same rules apply, reported as previously observed.

### B2. Detector definitions and executable validation (replaces A5's validation sentence)

**Band and noise definitions**
- `bp = G(σ=2 px) − G(σ=8 px)` (the 2–8 px band), applied per channel to luminance `Y = (R+G+B)/3`.
- `σ_S` = 1.4826·MAD of `bp(none)` over the sky mask, on the same seed.
- `σ_ref` = 1.4826·MAD of `bp((R1 − R2)/2)` over the sky mask.

**Detection**
- Positive residual structure: `D = bp(arm) − bp(R̂)` is greater than `5·σ_S`.
- Negative residual structure (lost or dug-out signal): `D` is less than `−5·σ_S`.
- In both cases `|bp(R1)|` and `|bp(R2)|` must both be `< 2·σ_ref`.
- Keep 8-connected components of ≥ 12 px.
- Positive and negative counts are reported separately, per MP of the faint plus sky mask.
- Each sign is gated as non-inferiority vs NXT, on the log count ratio, with h = log(1.5) and an additive floor of +2 per MP.

**Validation before any candidate output is examined** (on S2; recorded in `detector_validation.json`)
1. **Null test.**
   - Inputs: the none output, plus three noise-only fields made by circularly shifting `bp(none)` sky-mask residuals by fixed offsets (64, 128 and 192 px; seed 1236).
   - Pass if: the false components per MP are ≤ 0.5 for each sign, on every field.
2. **Injection test.**
   - Into the S2 NXT output, inject 40 positive and 40 negative Gaussian features with σ ∈ {1.5, 3} px and amplitude 8·σ_S.
   - Placement: at fixed-seed (1236) random faint-mask positions where `|bp(R1)|` and `|bp(R2)|` < 2·σ_ref.
   - Pass if: recovery is ≥ 80 % per sign and per σ.
   - Also record recovery at 6·σ_S as a sensitivity curve.
3. **If either test fails,** the thresholds are revised and validation is re-run. All of this happens before any candidate (non-NXT, non-none) output is opened.
4. **The claim is narrowed accordingly:** a PASS means "no excess residual structure above this validated sensitivity", not "no invented features".

### B3. Geometry carried into `pins.json` (extends A6)
- **Scoring geometry:** taken from #1236's frozen packet `B2/reference-diagnostic-support-rebound-v2/reference_packet.json` (sha256 `eddca18b…903e`).
  - Context halo: 128 px.
  - Edge exclusion: 64 px.
  - Scoring interior: one per target, pinned by its hash (M 16 `68426628…`, M 51 `89f4b656…`, NGC 6888 `67a79687…`).
  - Boundary policy: no scored padding.
  - Each arm processes the full frame, so its context is identical, and is scored on the interior only.
- **Grid:** the slice-C registration grid (`slice_c_receipt.json` hash pinned).
  - S1–S3, R, R1 and R2 share that grid.
  - No resampling is applied, and the affine is photometric only (`scale·x + offset`).
- **PSF:**
  - No PSF-matching kernel is applied. All arms are scored against the same R, but a PSF mismatch is a **limitation**, not proof that the difference cancels between arms (Codex 5808).
  - The cohort's median half-light radius in S versus R is recorded per seed.
  - If it differs by more than 0.10 px, detail metrics for that seed are flagged "PSF-mismatched" and the flag is shown in the report.
- **Interpolation:** none at the scoring stage. Any arm whose output dimensions differ from its input's is excluded as unsupported, with the reason recorded.


---

## Amendments v4 (Codex AMEND 5808). These supersede B2's count gate and injection wording.

### C1. Exact detector-count statistic
- **Tile assignment:** each detected component is assigned to the 64 × 64 px scoring tile that contains its centroid. Counts are per MP of the faint plus sky mask.
- **Statistic, per sign:** `T = c_candidate − 1.5·c_NXT − 2` (per MP).
- **Bootstrap:** paired, resampling the same tiles for both arms. Same settings as A3: 2,000 resamples, seed 1236. Zero counts need no special handling, because T is linear in the counts.
- **Verdict:**
  - PASS if the one-sided 95 % upper bound of T is < 0.
  - FAIL if the one-sided 95 % lower bound of T is ≥ 0.
  - UNRESOLVED otherwise.
- **R1/R2 and S1:** the same rule is applied to each.

### C2. Injection amplitude, placement and matching
- **Amplitudes are defined after the filter.** Each injected raw Gaussian (σ ∈ {1.5, 3} px) is scaled so its peak in `bp = G2 − G8` equals `k·σ_S`. The scale factor is computed numerically per σ.
  - k = 8 for the pass criterion.
  - k = 6 and k = 5 are also recorded as the sensitivity curve.
- **Placement:** fixed seed 1236.
  - Centres are ≥ 48 px apart, and ≥ 48 px inside the scoring interior.
  - They sit on faint-mask positions where `|bp(R1)|` and `|bp(R2)|` < 2·σ_ref.
  - 40 positive and 40 negative per σ.
- **Recovery match:** a detected component of the **same sign** whose centroid is within 3 px (σ = 1.5) or 5 px (σ = 3) of an injection centre. Each detection can match only one injection.
- **Pass criterion:** recovery ≥ 80 % per sign and per σ at k = 8. Injection-free fields must also pass the B2 null test.
- **Freeze order:**
  1. Calibration and validation use only S2's none and NXT outputs.
  2. The thresholds (5·σ_S, 12 px minimum size) may be revised during validation, but any revision is recorded.
  3. The final thresholds are frozen into `pins.json` before any candidate output is scored.

---

## Amendments v5 (Codex AMEND 5812, adopted 2026-11-28 during execution). These supersede B2's gate and placement.

Trigger: the v4 detector failed its own S2 validation on M 16 (`amendment_v5_detector.md`). Only S2 none and NXT 0.70 had been opened.

**D1. Component-extremum gate.**
- Components are formed on (faint ∪ sky) ∩ interior with no per-pixel gate.
- A component counts only if `|bp(R1)|` and `|bp(R2)|` < 2σ_ref at its extremum pixel.
- 2σ_ref stays an explicit engineering threshold.
- This **changes the detector's selection function**; it is not equivalent to v4.

**D2. Placement.**
- Sites lie on (faint ∪ sky) ∩ gate ∩ (≥ 48 px inside interior), at least 48 px apart.
- There are two fields of 40 sites (seeds 1236 and 1237); signs alternate by placement order, 20 + 20 per field.
- Matching is frozen as in C2.
- Pooled recovery ≥ 80 % per sign and σ at k = 8, with zero shortfall.
- Per-field, per-sign, per-σ numerators, denominators and shortfalls are kept. The fields are not treated as independent replicates.

**D2 reporting.**
- Faint and sky recovery are reported separately, along with gate coverage.
- Null rates and C1 tile denominators use the full (faint ∪ sky) ∩ interior area.
- The sensitivity claim is restricted to gate-eligible extrema and the tested sizes and amplitudes.
- Sky-inclusive pooled recovery does not establish faint-only sensitivity.

**Freeze.**
- Code hashes and validation receipts are archived.
- **All three targets must pass** before any candidate scoring.

**D3 (star-colour absolute gate).** Proposed in relay 5813; pending the Advisor.

**D3 adopted (Codex AMEND 5814).**
- *Where the absolute colour gate applies.* The gate (median ≤ 2 %, B1's two-sided 95 % interval rule) is applied only to the **top quartile of valid input stars by input green flux**:
  - frozen per seed from the input, before any arm is measured;
  - ties broken by cohort index;
  - the membership hash is recorded;
  - never reselected per arm.
- *What stays on the full cohort.* The relative > 5 % share gate stays on the full cohort.
- *Reporting.* Both colour ratios (G/R, B/G) and the full-cohort diagnostics are reported.
- *What the result means.*
  - This is a bright-star engineering tolerance, not demonstrated 2 % colour accuracy; the cross-input noise yardstick is 3.6 % on M 16.
  - Colour claims are restricted to the bright subset.
  - The selection is biased toward stars that are bright in the noisy shallow green channel.
  - This amendment was informed by the control (NXT); quartiles and thresholds are not tuned again on scoring results.

**Detector validation record (2026-11-28; S2 none and NXT 0.70 only).** Every attempt is archived in `B2/equal-strength-20261128/`.
- **Attempt 0** (`detector_validation.json`): **FAIL**.
  - The null fields shifted the *whole* bp(none) residual map. This was an implementation deviation from B2, which says the sky-mask residuals are shifted. It produced 4–28 false components per MP on M 51 and NGC 6888.
- **Attempt 1** (`_attempt1.json`): **FAIL**.
  - The null fields were corrected to `roll(D_none × sky)`, and now give 0 per MP on all targets.
  - NGC 6888, σ = 1.5, k = 8: positive recovery 0.70.
- **Attempt 2** (`_attempt2.json`): **PASS on all three targets.**
  - Uses the C2-permitted revision: **minimum component size 12 → 8 px**, with k = 5σ_S unchanged.
  - Null fields: 0 per MP everywhere.
  - Recovery at k = 8 (positive / negative):

    | Target | σ = 1.5 | σ = 3 |
    |---|---|---|
    | M 51 | 0.97 / 0.97 | 0.97 / 0.95 |
    | NGC 6888 | 0.95 / 0.97 | 0.97 / 1.00 |
    | M 16 | passes | passes |

- **Freeze:** `pins_detector.json` sha256 `d8313a38…8a78` (k = 5, minpx = 8, component-extremum gate). It was frozen before any candidate scoring.
- **Gate coverage** (faint / sky):

  | Target | Faint | Sky |
  |---|---|---|
  | M 16 | 0.095 | 0.118 |
  | M 51 | 0.46 | 0.58 |
  | NGC 6888 | 0.049 | 0.082 |

  On M 16 and NGC 6888 the detector sees only a small, gate-eligible part of the field. The claims are restricted accordingly.
- **Codex 5816: AGREE** on the 12 → 8 px revision and the null correction. Limitations recorded for the report:
  - The null fields are `roll(D_none × sky)`, which zero-fills non-sky pixels. Their zero counts validate that masked construction only, not a full-support noise field.
  - Gate coverage is low on M 16 and NGC 6888.
  - Faint-only recovery is reported separately (M 16 small-feature negative: 6/8).
  - The freeze order is receipt-asserted, not independently established.
