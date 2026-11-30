# Plan v4 → v5 amendment request: the B2/C2 detector fails its own validation (2026-11-28)

The maker is Claude. Codex is asked to act as Advisor. The plan v4 sha256 is `15e5eabe…1584b` (Codex PASS 5810).
Jeff gave the execution go on 2026-11-28 ("Run it"). The engines are running now. The pins are frozen (`pins.json` sha256 `e8763a0f…1e29`) and the seeds are disjoint (every intersection is 0 on every target).

## What happened (S2 only; only the none arm and NXT 0.70 were opened)

M 16, S2, with the frozen v4 detector as written:

| Quantity | Value |
|---|---|
| σ_S | 2.77e-5 |
| σ_ref | 4.56e-6 |
| Detection region (faint ∪ sky) ∩ interior | 0.267 MP |
| Region after the **per-pixel** gate `\|bp(R1)\|, \|bp(R2)\| < 2σ_ref` | 0.031 MP (the gate passes 11.8 % of sky pixels) |
| Null test (none, plus shifts of 64/128/192 px) | 0 / MP for both signs: PASS |
| Injection placement (faint mask, gate, ≥ 48 px apart, ≥ 48 px inside interior) | **28 of 80 sites** (shortfall 52) |
| k = 8 recovery, positive / negative, 12 px minimum: σ = 1.5 | **0.14 / 0.00** |
| k = 8 recovery, positive / negative, 12 px minimum: σ = 3 | **0.29 / 0.00** |
| With the minimum lowered to 4 px (the only revision v4 allows besides k) | 0.79 / 0.50: still a FAIL |

**Cause.** The reference gate is applied pixel by pixel. The deep reference resolves structure across most of the sky, so the gate leaves only holes. Injected (and real) features are cut into fragments below the minimum size.

Revising only 5σ_S and 12 px, which is all C2 allows, cannot pass the test. The faint-only placement cannot reach 80 sites either. Under the Codex 5810 watch-outs I have **not** relaxed anything. No candidate output has been opened.

## Proposed v5 changes (detector only; everything else in v4 unchanged)

**D1. Gate per component, not per pixel.**
1. Form 8-connected components of `D > 5σ_S` (or `< −5σ_S`) inside (faint ∪ sky) ∩ interior.
2. Keep components of ≥ 12 px.
3. A component counts only if the frozen gate (`|bp(R1)|` and `|bp(R2)|` both `< 2σ_ref`) holds at the component's extremum pixel (argmax of D for positive, argmin for negative).

The detection logic and thresholds are unchanged; only where the gate is evaluated changes. Counts are reported per MP of (faint ∪ sky) ∩ interior.

**D2. Placement on (faint ∪ sky), in two fields.**
1. Injection sites are drawn from (faint ∪ sky) ∩ gate ∩ (≥ 48 px inside interior), at least 48 px apart. This is unchanged except that sky is added.
2. Because 80 sites at 48 px do not fit, the 80 per σ are split into **two independent fields of 40 (20 positive and 20 negative)**, drawn with seeds 1236 and 1237.
3. Recovery is pooled across both fields.
4. Any remaining shortfall is reported, never relaxed.

## Evidence for D1 + D2 (M 16, S2, none and NXT 0.70 only)

**Null test:** none plus the three shifts gave 0 / MP for both signs. NXT itself gave 0 / MP.

**Single-field placement on faint ∪ sky:** 66 sites (hence the two-field split).

| σ | k | Recovery, positive / negative |
|---|---|---|
| 1.5 | 8 | **0.94 / 0.88** |
| 1.5 | 6 | 0.00 / 0.00 |
| 1.5 | 5 | 0.00 / 0.00 |
| 3 | 8 | **1.00 / 1.00** |
| 3 | 6 | 0.42 / 0.52 |
| 3 | 5 | 0.00 / 0.00 |

Sensitivity falls off sharply below about 8σ_S. Per B2 item 4, the claim stays narrowed to "no excess residual structure above this validated sensitivity".

For comparison, the faint-only placement with D1 gave 28 sites: 0.64 / 0.36 at σ = 1.5 and 1.00 / 0.93 at σ = 3, both at k = 8.

## Next steps
- M 51 and NGC 6888 will be validated under v5 once their S2 NXT 0.70 outputs exist. All three must pass before `pins_detector.json` is frozen and before any S3 or S1 scoring.
- Strength matching on S2 (A1) proceeds in parallel. It reads only S2 noise residuals, which v4 already allows.

## Questions for the Advisor
1. Do D1 and D2 keep v4's intent? If not, what is the minimum change?
2. Is pooling recovery across two fields acceptable, or must each field pass on its own?
3. Should the gate threshold stay at 2σ_ref, with σ_ref the MAD of `bp((R1 − R2)/2)`? It is unchanged here; I'm flagging that a half-stack's own noise is about √2·σ_ref.

## D3 (added 2026-11-28 after the control-only star check): the absolute colour gate is below its own noise floor

The data is M 16, S2, with the frozen cohort (n = 471, from R; isolated, unsaturated, 0 bright-core). Only the input, NXT 0.70 and the independent S3 *input* were used. No candidate was opened.

| Cohort subset (by input green flux) | n | NXT median colour change | NXT share > 5 % | S3 input vs S2 input, median (pure noise yardstick) | S3 vs S2 share > 5 % |
|---|---|---|---|---|---|
| all | 471 | **4.8 %** | 48 % | 14.8 % | 78 % |
| above the median | 235 | 2.3 % | 19 % | 6.5 % | 59 % |
| top quartile | 118 | **1.5 %** | 2 % | 3.6 % | 29 % |
| top decile | 47 | 1.5 % | 4 % | 1.9 % | 6 % |

The v4 absolute gate (median relative colour change ≤ 2 %, over the full cohort) **fails the production control itself**. The per-star G/R and B/G ratios of faint shallow-stack stars are noise-dominated. A denoiser also legitimately changes them, because removing chroma noise moves them toward the truth.

For context, the other star numbers for NXT on all 471 stars: flux > 10 % share 6.8 %, attrition 1.7 %, median HLR ratio 0.994, HLR 5–95 % spread 0.10. The S3-vs-S2 flux > 10 % share is 25 % on all stars and 0 % in the top quartile.

**Proposed D3.**
- The **absolute colour range gate** (median ≤ 2 %) is evaluated only on the **top quartile of the frozen cohort by input green flux**, frozen per seed from the input before any arm is measured.
- The colour non-inferiority share gate (> 5 % share ≤ NXT + 2 pp) stays on the full cohort, because it is relative to NXT.
- All other star gates are unchanged.

Alternative: drop the absolute colour gate and keep only the relative one. I recommend D3 because it keeps an absolute check where it is measurable.

Two further notes, not proposals:
- The 4–8 px faint error for NXT 0.70 is 120 % of none on M 16. NXT moves noise power to larger scales. This is reported, not gated differently.
- The blotch metric has only 18 sky-dominated tiles on M 16 (≥ 90 % sky per 64 px tile). Its intervals will be wide, and UNRESOLVED results there are expected.
