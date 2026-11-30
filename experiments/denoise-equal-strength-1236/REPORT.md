# #1236: equal-strength linear denoise study

**Result: no winner.** At matched noise reduction, no candidate passed every gate against NXT 0.70 (the production linear denoise) on any of the three targets on the primary seed S3. Three candidates did pass the 1–2 px faint-detail gain gate, all on NGC 6888 (GraXpert native, DeepSNR blend, MLDenoise blend); each failed or left unresolved a harm gate (see Reading). #1452's held-out evaluation therefore has **no eligible candidate** from this study. Production is unchanged.

This is the plan's predeclared "acceptable closing result" for #1236 (plan §Overall outcome).

## What was tested

| Item | Value |
|---|---|
| Stage | The **linear** pre-stretch denoise (`denoise_linear`, NXT 0.70 in production). The nonlinear `noise_reduction` pass is out of scope |
| Targets | M 16, M 51, NGC 6888. Frozen slice C stacks (`sliceC/run_20261109_151158`); no new stacking |
| Seeds | **S2** calibration (strengths chosen here only); **S3** primary validation (decides); **S1** previously observed (supporting only, see §S1). Frame sets are disjoint from each other and from the deep reference R (all intersections 0) |
| Plan | v4 (`plan.md`, sha256 `15e5eabe…`), Codex PASS 5810, plus v5 amendments D1–D3 adopted during execution (Codex AMEND 5812 and 5814, AGREE 5816). All are in `.agent-relay/artifacts/denoise-1236/equal-strength-plan-20261128/` |
| Archive | `<archive>/B2/equal-strength-20261128/`, holding outputs, `runs.tsv` with input/output hashes, scripts and score JSON |
| Cost | CPU only, on the VM. No GPU, no new licence activation or sign-in. DeepSNR was run from its local binary and never copied or bundled |

### Frozen artefacts

| File | sha256 |
|---|---|
| `pins.json` (inputs, engines, grids, affines, bootstrap) | `e8763a0f0052d9b64c5b9574c9f0fec3b7afb81c65afa147891d1e44802b1e29` |
| `pins_detector.json` (v5 detector, frozen before any candidate scoring) | `d8313a38bad60b1eb0eeb672f4573800947c8c43a96b57d48cccca9f66310a78` |
| `strengths_frozen.json` (S2 strength matches) | `3f8ce6984639c04751191a568f7bb2cc30e6c70995e2227d62cd12c577b3ffe9` |
| `scripts/es_lib.py` (scoring library; same hash as recorded in the strength freeze) | `40e80ffa7839934371e834336f9cf09dd2f7086002e2aede55ffe454b059f821` |
| `scripts/phase_score.py` | `1eee9e804db85d3a3804dc89ec4190b54147a44f339ff46f9d2bc53b613b69e6` |
| `scores_S3_M-16.json` | `deb477ee414a3f1dfefc5af9ec064054a411d56c4f68a59087f22af81a6ef425` |
| `scores_S3_M-51.json` | `fc5c7303b07567bf33e3209c3945776c998c610fb11802b102fa7d5e827b07f7` |
| `scores_S3_NGC-6888.json` | `cf198f63b791008973d0778dd90d7494645ed72dff75766fbee88f3535ca8aad` |

## Method, in brief

1. **Equal strength.** "Strength" is the residual sky noise `r` in the 2–4 px band, as a percentage of the undenoised input. The target L0 is NXT 0.70's own `r` on S2: M 16 **67.3 %**, M 51 **31.8 %**, NGC 6888 **64.4 %**. Each candidate's setting was the grid point closest to L0 within ±3 pp, chosen on S2 and then frozen. Each candidate was also scored at the qualifying points nearest L0 − 3 and L0 + 3 (the sensitivity ends).
2. **Two workflows, reported separately.**
   - *Native*: the tool's own strength control, where it has one (NXT, MLDenoise, GraXpert, Cosmic Clarity).
   - *Blend*: `a·output + (1 − a)·input` from one default run, built as a float32 image. A blend is labelled "blend workflow" and is never presented as the tool's native sweep.
3. **Scoring on S3** against the deep reference R, and again against its two halves R1 and R2, after the frozen photometric affine. Paired bootstrap over 64 px tiles, 2,000 resamples, seed 1236.
4. **Gates vs NXT 0.70**, each returning PASS, FAIL or UNRESOLVED (plan B1):

   | Gate | Rule |
   |---|---|
   | Faint detail 1–2 px, superiority | at least 2.0 pp lower error than NXT |
   | Faint detail 2–4 and 4–8 px, non-inferiority | not worse than NXT by 1.0 pp |
   | Star flux | share of stars with > 10 % flux change ≤ NXT + 2 pp; attrition ≤ NXT + 1 % |
   | Star colour | share with > 5 % colour change ≤ NXT + 2 pp; median colour change ≤ 2 % on the bright quartile (D3) |
   | Star size | median half-light-radius ratio in [0.97, 1.03]; 5–95 % spread ≤ NXT + 0.02 |
   | Clipping | new bright-core clipping ≤ NXT + 0.1 % of frame |
   | Artefacts | blotch power ≤ NXT × 1.10; false-feature detector counts (C1, v5) |

   **Beating NXT on a target** needs every gate to PASS, against R, R1 and R2, at L0 and at both sensitivity ends. **Recommended** needs that on ≥ 2 of 3 targets, with no star, clipping or artefact FAIL. "Recommended" means only *eligible for #1452's held-out evaluation*; any production change stays Jeff-gated.

## S3 result (decides)

| Arm | Workflow | M 16 | M 51 | NGC 6888 |
|---|---|---|---|---|
| MLDenoise | native | FAIL | FAIL | FAIL |
| MLDenoise | blend | FAIL | FAIL | FAIL |
| GraXpert | native | FAIL | unmatched | FAIL |
| GraXpert | blend | unmatched | unmatched | unmatched |
| Cosmic Clarity | native | FAIL | unmatched | unmatched |
| Cosmic Clarity | blend | FAIL | FAIL | FAIL |
| DeepSNR | blend | FAIL | FAIL | unresolved |
| Prism Essential | blend | FAIL | FAIL | FAIL |
| Prism Advanced | blend | FAIL | FAIL | FAIL |
| Prism Ultra | blend | FAIL | FAIL | FAIL |
| Prism Max | blend | FAIL | FAIL | FAIL\* |
| TGVDenoise (baseline, not a candidate) | blend | FAIL | FAIL | FAIL |

Every verdict is the same at L0 and at both sensitivity ends, except \*Prism Max on NGC 6888: reference-limited at L0, UNRESOLVED at L0 − 3, FAIL at L0 + 3. That is not a PASS either way.

### Why each arm failed (S3, L0, against R)

A FAIL can mean two different things:
- *no gain*: the candidate was not 2 pp better than NXT on 1–2 px faint detail;
- *harm*: a non-inferiority or range gate showed it confidently worse than NXT.

| Arm (workflow) | M 16 | M 51 | NGC 6888 |
|---|---|---|---|
| MLDenoise (native) | no gain (+1.2 pp); harm: faint 2–4 px (+3.2 pp), colour share (+7.9 pp) | no gain (−1.3 pp, short of −2); harm: faint 4–8 px, colour share (+14.9 pp) | gain UNRESOLVED (−2.6 pp); harm: colour share (+18.2 pp), bright colour median |
| GraXpert (native) | harm: colour share (+14.4 pp) | unmatched | **gain PASS (−7.5 pp)**; harm: flux share (+13.3 pp), colour share, bright colour median |
| Cosmic Clarity (blend) | no gain; harm: faint 2–4 and 4–8 px, colour | no gain; large harm on every family (see note) | no gain; large harm on every family |
| DeepSNR (blend) | **no gain only** (+0.4 pp); no harm FAIL (flux share UNRESOLVED) | no gain (−1.2 pp); harm: colour share (+22.1 pp), bright colour median | **gain PASS (−3.8 pp)**; no FAIL; UNRESOLVED on flux share, colour share and blotch |
| Prism Essential | no gain (+9.7 pp); harm: faint 2–4 px | no gain; harm: faint 4–8 px, flux share | no gain; harm: faint 2–4 px |
| Prism Advanced | no gain; harm: faint 2–4 px | no gain; harm: faint 4–8 px, flux share | no gain only |
| Prism Ultra | no gain; harm: faint 2–4 px, colour | no gain (−1.0 pp); harm on faint, flux, colour, size spread | no gain; harm: faint 2–4 px |
| Prism Max | **no gain only** (+1.6 pp; faint 2–4 px UNRESOLVED) | no gain; harm: faint 2–4 and 4–8 px | no FAIL at L0 (see table note) |
| TGVDenoise | harm on every family | harm on every family | harm on every family |

Signs: faint-detail values are candidate − NXT error in pp; negative is better. Full gate values with bounds, against R, R1 and R2, are in the score JSON (`gates`).

**Reading.**
- **Three candidates showed the 2 pp fine-detail gain, all on NGC 6888** (1–2 px candidate − NXT error, S3 L0, against R; 95 % bounds in brackets): GraXpert native −7.50 pp (−9.33 to −6.27), DeepSNR blend −3.83 pp (−5.32 to −2.80), MLDenoise blend −3.12 pp (−4.18 to −2.36). GraXpert also passed against R1 and R2. None is a winner: GraXpert native FAILs on flux share, colour share and bright colour median; DeepSNR is UNRESOLVED on flux share, colour share and blotch (blotch is 0 / 0 on this target, see Limitations); the MLDenoise blend is FAIL overall.
- **On M 16 and M 51 no candidate showed the gain.** The best 1–2 px point on M 51 was the MLDenoise blend workflow at −1.887 pp (95 % bound −2.448 to −1.434), UNRESOLVED against the −2 margin: the interval spans it, so it is not confidently short, but it did not show the gain either, and its other harm gates FAIL. The next best on M 51 were MLDenoise native (−1.3 pp), DeepSNR (−1.2 pp) and Prism Ultra (−1.0 pp), each confidently short of −2. The M 51 ranking says nothing about NGC 6888.
- **Closest to NXT on harm:** DeepSNR (no harm FAIL on M 16 or NGC 6888) and Prism Max (no harm FAIL on M 16). On M 16 both were "no gain", not "worse". On NGC 6888 DeepSNR did show the gain but stays unresolved on three harm gates, so it is not eligible.
- **Star colour was the most common harm** among the AI tools: MLDenoise, GraXpert, DeepSNR (M 51) and Prism Ultra changed more star colours than NXT did.

### Cosmic Clarity and TGV are far outside the range

- **Cosmic Clarity's** faint error reaches +2,100 pp (2–4 px) on M 51.
  - Its output changes the per-channel gain. On M 51 S3 default, fitting each output channel against the input gives slopes of about red ×1.43, green ×0.72 and blue ×1.03. DeepSNR and MLDenoise give 1.000 on all channels with the same check.
  - Every M 51 cohort star changes colour by more than 5 %.
  - Our wrapper (`seti_astro.cc_denoise_inprocess`) passes the array straight to SASpro's `run_cosmicclarity_on_array` and only clips to [0, 1]. So the gain change happens inside that headless engine, as invoked.
  - This is also the production wrapper. **Whether this is Cosmic Clarity's intended behaviour on linear data or an integration issue is not established here.** It is worth a separate look before Cosmic Clarity is used on linear data anywhere.
- **TGVDenoise at PixInsight defaults** smooths faint structure heavily: on every target, faint error at 2–8 px is several times NXT's. It was a classical baseline, not a candidate. PI defaults are not tuned for linear data at these signal levels.

## Strength matching and unmatched arms

S3 strengths achieved by NXT 0.70 (r, 2–4 px): M 16 66.8 %, M 51 31.8 %, NGC 6888 64.3 %. Each was within 0.5 pp of its S2 target.

| Arm | Workflow | Status | Reason (nearest grid point on S2) |
|---|---|---|---|
| GraXpert | native | unmatched on M 51 | strongest qualifying point too weak: s0.75 gives 35.0 % vs 31.8 ± 3 |
| GraXpert | blend | unmatched on all three | its default run (s0.50) is weaker than L0, so blending can only weaken further (a1.00: 79.7 / 56.7 / 80.5 %) |
| Cosmic Clarity | native | unmatched on M 51 and NGC 6888 | nearest s0.75 gives 28.4 % (M 51) and 60.0 % (NGC 6888), outside ±3 pp |
| DeepSNR, Prism ×4, TGV | native | not applicable | no native strength control; blend workflow only |

**Match failures on S3.** Twelve L0 points landed more than 3 pp from their S2 target on S3. They are flagged per arm as `match_failure_vs_S2_target` in the score JSON.
- Three of them are **main** points, and all three came out *stronger* than the target:

  | Arm | Target | r on S3 | S2 target |
  |---|---|---|---|
  | Prism Essential | M 16 | 63.5 % | 67.3 % |
  | Prism Advanced | NGC 6888 | 60.8 % | 64.4 % |
  | Prism Ultra | NGC 6888 | 59.6 % | 64.4 % |

- Their FAILs come mainly from faint detail (no gain at 1–2 px, plus harm at 2–4 px for Essential and Ultra). A stronger-than-matched setting can raise faint error, so **those three FAILs are less clean than the rest**. They are not reversed: the plan freezes strengths on S2, and the same arms also fail on the other two targets.

**Pareto levels L− and L+** (0.5× and 1.5× L0's residual) are descriptive only, without gates.
- On M 16 and NGC 6888, L+ is about 97–100 % residual, which means essentially no denoising.
- L− and L+ are mostly unmatched on the native grids. NXT itself is unmatched at both levels on all three targets: its 0.30–0.95 grid doesn't reach them.
- Only M 51 gives a meaningful three-level curve.

## Limitations

1. **NXT's 4–8 px faint error is above the no-denoise level** on M 16 (122) and NGC 6888 (174), where 100 = undenoised. The MLDenoise, DeepSNR, GraXpert and Prism arms are at about 75–100; the exceptions are Cosmic Clarity (L0 main 247.1 native / 268.8 blend on M 16, and 517.3 blend on NGC 6888) and Prism Ultra on NGC 6888 (102.4). So on those two targets, "not worse than NXT at 4–8 px" is a weak test, and intervals there are wide: for example MLDenoise on M 16 was −38.6 pp with a 95 % bound of −80.7 to +5.7, which is UNRESOLVED. No candidate passed overall because of this gate.
2. **Detector coverage** (Codex 5816).
   - The v5 false-feature detector sees only part of each field: gate coverage (faint / sky) was 0.095 / 0.118 on M 16, 0.46 / 0.58 on M 51 and 0.049 / 0.082 on NGC 6888. Detector claims are restricted to that area.
   - The null fields are `roll(D_none × sky)`, which zero-fills non-sky pixels. Their zero counts validate that masked construction only.
   - Faint-only recovery was weaker on M 16 for small negative features (6 / 8).
   - The detector's freeze before scoring is asserted by receipts, not independently established.
   - No arm reached the detector gate as its deciding FAIL.
3. **Blotch test coverage.** Blotch power uses only 64 px tiles that are ≥ 90 % sky. There are 18 on M 16, 49 on M 51 and **0 on NGC 6888**. On NGC 6888 the blotch ratio is 0 / 0, recorded as NaN, and the gate is UNRESOLVED. That fails closed and changes no verdict, because every NGC 6888 arm also has another FAIL or UNRESOLVED gate.
4. **Colour range claims are bright-star only (D3).** The absolute median colour gate uses the top quartile of valid input stars by green flux, frozen per seed before any arm was measured. The colour-*share* gate uses the full cohort. The full-cohort median is reported as a diagnostic only.
5. **Reference.**
   - R1 and R2 affines were refitted on R's calibration masks.
   - On M 51 the half-reference scales are 0.86 and 0.79, so the halves differ in transparency.
   - A verdict that differed between R, R1 and R2 is labelled reference-limited; only Prism Max on NGC 6888 had one, at L0.
   - No PSF mismatch was flagged (S3 vs R median half-light radius within 0.10 px on all targets).
6. **Scope.**
   - Three targets, one stack per seed, one Seestar S50 data set each.
   - Every arm was run at its defaults or matched strength, with no per-target tuning beyond the strength match.
   - The blend workflow tests the tool at its default plus dilution, which is not necessarily the tool's best native setting.

## Excluded, with reasons

- **Nonlinear inputs:** the stage under test is linear. Earlier nonlinear user-style results stay descriptive only.
- **GPU runs:** no spend was authorized.
- **Prism via the SASpro plugin packages:** out of scope (Jeff, 2026-10-31). Prism was run in the `syqon` container with its existing keyring.

## S1 (previously observed, supporting only)

All 84 S1 outputs were produced, including Cosmic Clarity's S1 outputs, which ran in a second unit after S3. They were scored with the same frozen code and the same resampling. S1 cannot change the S3 decision (plan A4); it is reported as previously observed.

**S1 agrees with S3 on every arm and target but one.** DeepSNR on NGC 6888 is FAIL on S1 (UNRESOLVED / FAIL / UNRESOLVED across L0, L0 − 3 and L0 + 3), where S3 was unresolved. The FAIL comes from the flux-change share at the stronger end (+4.4 pp, harm limit 2 pp). Prism Max on NGC 6888 repeats S3's pattern exactly (reference-limited / UNRESOLVED / FAIL).

The two closest arms, at S1 L0 against R:

| Arm | M 16 | M 51 | NGC 6888 |
|---|---|---|---|
| DeepSNR | no gain only (+0.3 pp) | no gain (−1.0 pp); harm: faint 2–4 px (+4.2 pp), colour share (+22.7 pp) | gain PASS (−3.9 pp); no FAIL at L0; FAIL at L0 − 3 (flux share) |
| Prism Max | no gain only (+1.3 pp) | no gain (+0.2 pp); harm: flux share (+6.6 pp) | no FAIL at L0; FAIL at L0 + 3 (no gain) |

| File | sha256 |
|---|---|
| `scores_S1_M-16.json` | `a63478a9719ba83e1f5a0c03e94581f0ed4ac46cd17b1d54ab3fada613882a95` |
| `scores_S1_M-51.json` | `24be95e04c7b2a101a54111fada172e8730a9d59123ea543568abd036adc5712` |
| `scores_S1_NGC-6888.json` | `bc4c9609d9293e5d87db9c96508e5b16097814b212b1ec20eee286bebc4bd5c6` |

## Independent check

Codex (review of head a0b8871a, Relay 5822) completed the independent reproduction: M 16, seed S3, NXT dn 0.70 and DeepSNR blend a0.65, rerun from the archived images with 2,000 paired resamples (seed 1236). Noise residuals and bootstrap point estimates match within 1e-12, and every DeepSNR gate, bound and summary matches exactly (faint point +0.399446, FAIL; flux share UNRESOLVED). Codex also confirmed the three main match failures, the blotch tile counts (18 / 49 / 0), the NXT 4–8 px values (122.0 / 174.0), the Cosmic Clarity channel slopes (1.43124 / 0.714708 / 1.029881; controls about 1.000), the S3 and S1 overall verdict matrices, and all eleven report hashes. That review blocked two claims (the best-1–2 px list and the 4–8 px limitation), and a second review of head 52862121 (Relay 5824) blocked the global "no gain on any target" claim, which the NGC 6888 gain gates contradict; all are corrected above. The detector freeze order remains receipt-asserted.

## What this means

- **#1236** can close with "no winner": the equal-strength report, the excluded and unmatched arms with reasons, and the recommendation (keep NXT 0.70).
- **#1452** Phase 2 has no eligible candidate from this study. Whether to run it anyway, for example with DeepSNR or Prism Max as a "no-harm alternative", is Jeff's call. This study does not support it as a superiority test.
- **Follow-up worth considering (not started):** check whether Cosmic Clarity's per-channel gain change on linear data is intended or an integration issue, since `cc_denoise_inprocess` is the production wrapper.
