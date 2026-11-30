# Equal-strength denoise test: 8 AI denoise models vs NoiseXTerminator 0.70

This folder holds the evidence for the NOVA Experiments video **"Three AI Denoisers Beat Mine on Detail. Then I Checked the Stars."** Every setting, score and line of scoring code behind the video is here.

**Result: no candidate beat NoiseXTerminator (NXT) 0.70**, the linear denoise NOVA uses in production, on any of the three targets. NXT 0.70 stays.

## The two rounds

**Round 1 (user-style, `round1/`).**
- Every tool ran at its own default on the supporting stacks (S1) and was scored against the deep reference.
- DeepSNR and MLDenoise had lower fine-detail error than NXT on all three targets. They were also removing far more noise, so "better" and "stronger" were mixed together.
- Round 1 uses a simpler scorer (`score_all_arms.py`) and is **context only**. Never compare its numbers directly with Round 2's.

**Round 2 (this study).**
- Every tool was set to leave about as much fine sky noise (2–4 px) as NXT 0.70, then scored on a separate set of subs. The rules were written down first.

## What was run

| Item | Value |
|---|---|
| Data | Seestar S50 stacks of **M 16** (Eagle), **M 51** (Whirlpool) and **NGC 6888** (Crescent). Each target's subs are split into disjoint sets: **S2** chooses the strengths, **S3** decides, **S1** is a supporting check. A deep reference **R** is about 5× a test stack, and its halves **R1**/**R2** are also used. S3 / R subs: 349 / 1,757 (M 16), 581 / 2,915 (M 51), 268 / 1,343 (NGC 6888) |
| Stage | Linear denoise, before stretching |
| Control | NXT 0.70 (RC-Astro CLI 2.6.6, NXT model 3.1) |
| Candidates | GraXpert AI 3.0.2 · MLDenoise v42 (PixInsight 1.9.5) · Cosmic Clarity (SASpro 1.21.0 headless) · DeepSNR 1.3.2 (model 2, linear) · SyQon Prism Essential / Advanced / Ultra / Max (linear, f32) · TGVDenoise at PixInsight defaults, as a classic baseline |
| Hardware | CPU only |

Tools with a strength control were swept natively. Tools without one were run at their default and blended back with the input (`a·output + (1−a)·input`). Those are labelled **blend**, never as the tool's own setting.

## Rules, frozen before scoring (`PLAN_v4.md`, amended in `PLAN_v5_amended.md` and `AMENDMENT_v5_detector.md`)

To beat NXT on a target, a candidate needed all of the following:
- at least **2 points closer** to the deep reference on the finest faint detail (1–2 px);
- **not worse** on 2–4 / 4–8 px faint detail, star brightness, star colour, star size, clipping and blotches;
- all of that against R, R1 and R2, at the matched setting **and** at slightly weaker and slightly stronger settings.

Statistics are a paired bootstrap over 64 px tiles (2,000 resamples, seed 1236).

## Results (S3 decides; full matrix in `REPORT.md`)

- **No candidate passed on any target.** S1 agrees on every arm and target except one (DeepSNR on NGC 6888: unresolved on S3, FAIL on S1).
- **NGC 6888 only:** three candidates cleared the detail bar against the full reference at the matched setting: GraXpert −7.50, DeepSNR blend −3.83 and MLDenoise blend −3.12 (candidate − NXT, in points). **Only GraXpert held it against both reference halves.**
  - GraXpert failed on star brightness and star colour (bright-star median colour change 2.93 %, limit 2 %).
  - The MLDenoise blend failed on star colour (3.07 %).
  - DeepSNR stayed **unresolved** on star brightness, star colour and blotches. Its blotches couldn't be measured on this frame.
- **M 16 and M 51:** no candidate cleared the detail bar.
- **Unmatched, so not scored at matched strength:** GraXpert blend (all three targets), GraXpert native (M 51), Cosmic Clarity native (M 51, NGC 6888). Three Prism settings drifted stronger than their target on S3; they are flagged `match_failure_vs_S2_target`.
- **Cosmic Clarity**, as our pipeline calls it, was far outside the range on every target. Whether that comes from the tool or from our integration is **not established**, so no conclusion is drawn about the tool.

"FAIL" means **didn't meet every rule needed to replace NXT**. It is not a verdict on the tool.

## Limits
- Three targets, one Seestar data set each.
- Linear stage only, these versions only.
- No per-target tuning, and a blend isn't the tool's own best setting.
- No blind visual test.

## Independent check
A second AI agent (Codex) reproduced one candidate arm and NXT from the archived outputs, to rounding of the recorded gate points. It also checked the report's claims against the score JSON. Two of its findings were wording errors in our tabulation, and both were fixed before the report was merged.

## Layout

| Path | Contents |
|---|---|
| `REPORT.md` | The full report: S3 matrix, why each arm failed, strength matching, limitations |
| `PLAN_v4.md`, `PLAN_v5_amended.md`, `AMENDMENT_v5_detector.md` | The frozen plan and its amendments, written before scoring |
| `results/` | `scores_S3_*.json` (decides), `scores_S1_*.json` (supporting), `s2_residuals.json`, `strengths_frozen.json`, `detector_validation.json` |
| `settings/` | `pins.json` (inputs, engines, grids, affines, bootstrap), `pins_detector.json`, `runs.tsv` (every engine run with input/output sha256) |
| `code/` | `es_lib.py` (scoring library), `phase_s2.py`, `phase_score.py`, `make_pins.py`, `run_engines.py`, `pi_run_last.js` |
| `round1/` | Round 1 user-style results (`results_all.json`) and scorer |

**Paths.**
- Local paths were replaced before publishing: `<archive>` is the study archive, `<nas>` the image library, `~` the home directory, `<scratch>` a temporary folder.
- `SHA256SUMS` lists the published files. `ORIGINAL_SHA256` lists the same files before path replacement, so they can be matched against the hashes recorded inside the report and the score JSON.
- The image outputs (FITS) and engine binaries are not included. DeepSNR's binary and models are never redistributed.
