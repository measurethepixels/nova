# #1433 follow-up: best-quality + 1× drizzle + rejection, pre-registration v1 (FROZEN before any cohort output)

**Status:** frozen on branch `claude/dspx-followup-1433`. It is built on `claude/dspx-exp-1413` @ `a24ff9d7` and inherits that branch's frame lists, halves, scorer and dependency pins unchanged.

**Basis:**
- Jeff approved the design ("1433 agree with all amendments", 2026-11-24), with ChatGPT Advisor amendments 1–5.
- Codex Advisor AMEND on smoke 1/2 (relay 5738).
- Smokes 1–4, plus the 2b verification of the pinned settings. All are on non-cohort frames, archived at NAS `dspx-exp-20261120/followup_1433/smokes_20261126/`.

Where this file conflicts with the #1433 issue text, this file wins. Changes after freezing need a versioned amendment, written *before* the affected output is inspected.

## 1. What this is
- A **versioned-workflow comparison** of three engines, each in an operationally defined **"tuned compatible best-quality" configuration with 1× drizzle**.
  - It is not vendor defaults.
  - It is not globally optimal tuning.
  - It is not identical rejection across engines.
- Two targets were chosen in #1413 as stress cases. The results are per target, with **no general "best engine" claim**.
- The #1413 default masters (no drizzle, default modes) are **historical anchors**. They are not a controlled estimate of the effect of drizzle or of the settings separately.

## 2. Inputs (inherited, unchanged)
- **Frames:** Round B only, from `m51_roundB.txt` (1,041 frames) and `ngc281_roundB.txt` (1,015 frames). Hashes are in `PINS.json`.
  - Every engine receives the identical supplied list.
  - Each run re-verifies every hash before starting; any mismatch → STOP.
- **Halves:** `halves/m51_halves.json` and `halves/ngc281_halves.json`, built by `build_halves.py` (sorted by DATE-OBS, then sha256).
  - M 51 splits 521/520; NGC 281 splits 508/507.
  - The same halves are used for every engine.

## 3. Arms

| Arm | Engine / pins | Configuration (frozen) |
|---|---|---|
| **DSPX** | DSPX 1.0.0 **Beta 14**, tarball `bf26f7b4…`, binary `95303a9f…` | Session file from the #1413 Round-B template (Easy, Best quality, the four "Ask" checks = **Keep**, plate solve off, updates never), plus these keys, each `.by=user`: `drizzle.enabled=true`, `drizzle.scale=1`, `drizzle.dropShrink=1`, `ln.enabled=true`, `ln.scale=512`, `integration.rejection=esd`, `integration.esdOutliersFraction=0.3`, `integration.esdAlpha=0.05`. Preference `preproc/keepFiles` is **unset** (masters only). Driven by opening the session file plus the Continue and Run clicks (smoke 1/2b method). |
| **WBPP** | WBPP 3.1.2, PI 1.9.5 image `sha256:d063fff9…`, `WBPP.js` `4773a772…`, `BPP-FrameGroup.js` `6cffb039…` | `automationMode=true, generateRejectionMaps=true, autoIntegrationMode=false, usePipelineBuilderScript=true, pipelineBuilderScriptFile=builder.js` (`builder.js` `97172a88…`: FastIntegration off, drizzle on, scale 1, fast off, every active light group). Rejection and LN are **WBPP's automatic choice, recorded as observed**, including low relaxation. Production `_cleanup_pi_workspace` is not used. |
| **Siril** | Siril 1.4.3, `siril-cli` `db54f91b…` | `set32bits`, `-d <workdir>`. CFA `convert` with no debayer. `register light -drizzle -scale=1 -pixfrac=1.0 -kernel=square`. `stack r_light rej g 0.3 0.05 -rejmaps -norm=addscale -output_norm -32b` (as `smoke_inputs/siril_smoke.ssf`, with paths changed only). This is a **different pipeline from the #1413 production Siril master** and is labelled that way. |

**Labelled rule — the settings must be applied.** Each run's effective settings are read back from the engine's own record, and a mismatch → that run is FAILED (preserved, not re-tuned):
- DSPX: run report `[user]` lines;
- WBPP: `NOVA-BUILDER` log line plus the DrizzleIntegration and ImageIntegration parameters in the log;
- Siril: log lines for drizzle, GESDT and rejection maps.

**Not run (declared):**
- Siril winsorized sensitivity arm. It is optional under amendment 2 and dropped for budget.
- DSPX LN-off fallback. It is only triggered if an LN 512 cohort run fails, and is then labelled separately.

**Best-quality non-drizzle controls (amendment 4), M 51 only:**
- DSPX and WBPP write a non-drizzle master in the same run; it is scored as well.
- Siril runs one extra non-drizzle GESDT stack: same script with `register light` without `-drizzle`.

## 4. Execution
- One engine at a time. Order: **DSPX → WBPP → Siril**, for M 51 then NGC 281 (full, then H1, H2).
- Each run is a system-level `systemd-run` unit with recorded limits and cgroup peak memory. Run receipts record the start/end idle-host check, as in #1413.
- **Idle-host precondition** as in #1413 v1.4.2. If it fails: wait; do not run under load.
- **Failures:** preserved and reported. No automatic retry of a licensed engine failure. A GUI timeout → that run is FAILED, and a rerun needs a written reason before its output is seen.
- **Deadline:** all DSPX runs must finish before the trial ends on **2026-12-20**. If they cannot, the missing DSPX arms are reported as not run.

## 5. Primary metrics (scorer inherited: `score.py` `ca84c049…`, `score_halves_v2.py`, `DEPS.json`)
- **Scored image:** each engine's linear, uncropped **drizzle-1×** master, plus the non-drizzle master for the M 51 controls. Reference arm: **Siril (this follow-up's Siril arm)**.
  - DSPX's `.xisf` masters need no conversion (verified in #1413).
  - The WBPP drizzle master is the `drizzle_integration` image.
- **N:** flux-normalised 2–4 px band-limited background noise. Signed gap = 100 × (σ_arm / σ_Siril − 1); lower is better.
  - **Resolution rule:** |gap| ≥ 1.5% on the full stack **and** the same sign on both halves. Otherwise "unresolved under this test".
  - This is an engineering rule, not statistical significance, and it is not "equivalent".
- **F:** FWHM on the common reference grid. A difference of **≤ 0.06 px** (the #1433 text) is unresolved. Above that it also needs the same sign on both halves.
- **Also reported, no threshold:** eccentricity, coverage, and block-paired uncertainty of the noise gap. The block bootstrap uses 64 px blocks over common coverage, 2,000 resamples, seed 1433, and is reported as an interval. It is descriptive and does not override the resolution rule.

## 6. Rejection analysis (amendment 3, as narrowed by the smoke-2 gate failure and Codex 5738)
- **Units, recorded per engine:**
  - native map units;
  - low/high semantics;
  - denominator;
  - before or during drizzle: DSPX and WBPP reject **before** drizzle on the registered grid; Siril rejects **after** drizzle;
  - coverage and weights.
- **DSPX:** per-frame, per-channel `rejectedLow_i`/`rejectedHigh_i` and totals, from the master XISF and the run report. **No DSPX pixel maps exist; none are inferred.** The PI-on-DSPX-files hybrid maps are **dropped**: smoke 2's gate failed, with high counts 18–22% below DSPX's own.
- **Cross-engine comparison (all three):** **per-channel total rejected samples, low and high separately**, each with its eligible-sample denominator.
  - DSPX: integrated frames × pixels, minus its reported "no data" and range-rejected samples.
  - WBPP: map × N summed, with range rejection separated using the map semantics (`mapRangeRejection`).
  - Siril: map × N summed, over the nominal N.

  Denominator differences are stated next to every number.
- **Per-frame comparisons are DSPX-only.** WBPP (through this harness) and Siril do not export per-frame rejection.
- **Spatial maps (WBPP and Siril only), analysed SEPARATELY:**
  - There is no pooled pixel correlation and no cross-engine pixel-overlap claim, because the two engines differ in pre- vs post-drizzle geometry and semantics.
  - Regional rejection rates are reported per engine, inside region masks frozen **before** any cohort output is inspected (§7).
- **The "lower rejection → higher SNR / larger FWHM" link is reported as an association only.**

## 7. Region masks (frozen before cohort outputs; built only from pre-existing #1413 artifacts)
- **Source:** the published #1413 Round-B **Siril** master of each target. It already exists, is not a #1433 output, and its hash comes from #1413. A scratch copy is plate-solved; the original is never solved.
- **Regions:**
  - **star cores:** SEP detections above 10σ on that master, radius 1.5 × FWHM;
  - **star annuli:** 1.5–4 × FWHM;
  - **subject:** the smoothed master above the 90th percentile of the sky, minus stars;
  - **sky:** the remainder within coverage;
  - **edges:** within 64 px of the coverage boundary.
- Masks are carried to each engine's grid by WCS reprojection of the solved masters (scratch copies), nearest-neighbour.
- **Not available, declared as limitations:**
  - Trails region: there is no output-independent trail source.
  - Hot/cold-pixel region: there are no darks.

  Residual trails and defects are reported visually from the masters, not as a regional rate.
- The mask files and their hashes are committed to this branch **before the first cohort run**. The build script is `make_region_masks.py`, added in v1.1 before any cohort run, hashed, and checked independently.

## 8. Claims allowed
- "On these two targets, with these frozen configurations, engine X's flux-normalised 2–4 px band noise was N% lower or higher than Siril's" — only when the §5 rule resolves. Otherwise "unresolved".
- "Engine X rejected R% of eligible samples (low/high), with these denominators" — descriptive.
- Per-engine regional rejection rates (WBPP and Siril).
- **Not allowed:**
  - "best engine";
  - depth claims;
  - DSPX spatial-rejection claims;
  - causal claims that rejection drives SNR or FWHM;
  - pooled WBPP-vs-Siril pixel correlation.

## 9. Stop rules
- Hash mismatch on any input or pin.
- Effective settings not matching §3.
- An idle-host failure.
- The scorer dependency check fails.
- Masks are not frozen before the first cohort run.

Each → STOP, report, no reinterpretation.

## 10. Roles
- **Builder:** Claude.
- **Advisor:** Codex (5738), since ChatGPT's scheduled review is paused.
- **Checker:** Codex. It reproduces the scores and rejection statistics from the receipts.
- **Jeff:** any episode or publication is separately gated.

---
## v1.1 amendment (Codex Advisor AMEND, relay 5747). Written before any cohort output exists.

**A. Autocrop and the scored files.**
- DSPX keeps `autocrop.enabled=true`, its session default and as in smoke 2b, because DSPX and WBPP both write the uncropped master *and* an `_autocrop` copy.
- The scored files are fixed **by name**, and are always the uncropped ones:
  - DSPX: `masterLight_*_drizzle1x.xisf`, plus `masterLight_*frames.xisf` for the M 51 non-drizzle control. Never `*_autocrop.xisf`.
  - WBPP: `masterLight_*_drizzle_1x.xisf` and `masterLight_*.xisf` (non-autocrop).
  - Siril: its single output.
- Receipt check per run: the scored file is 1080×1920×3, the same geometry as the frames. If not → STOP.
- Coverage handling is the scorer's own common-coverage support (`score.py` ca84c049), unchanged.

**B. WBPP range rejection: extraction rule, validated on non-cohort data.**
- WBPP runs ImageIntegration with `rangeClipLow=true`, `rangeLow=0`, `rangeClipHigh=false` and `mapRangeRejection=true`. Its `rejection_low` map therefore counts range-rejected (≤0, i.e. off-frame) samples together with low outliers.
- **Frozen rule**, per channel and pixel:
  - range_low = the number of WBPP's own **registered** frames (`registered/*_r.xisf`, which WBPP keeps) whose value at that pixel is ≤ 0;
  - outlier_low = round(`rejection_low` × N) − range_low;
  - outlier_high = round(`rejection_high` × N), since there is no high range rejection.
- **Validation** on the WBPP smoke (20 frames, `smokes_20261126/wbpp`):
  - outlier_low ≥ 0 at every one of 6,220,800 samples;
  - range total 656,445 per channel, matching DSPX's independently reported "no data" of 656,477 to within 0.005%;
  - outlier-low totals 71,176 / 79,118 / 71,068.
- **If on a cohort run** any outlier_low < 0, or the registered frames are missing, then WBPP rejection is reported **only as "combined low (outlier + range)"** and like-for-like outlier-rate comparisons with it are prohibited.
- Siril rates remain over its nominal N and are labelled separately.

**C. Unchanged:** `make_region_masks.py` and the frozen mask hashes are still required, and independently checked, before the first cohort run. v1/v1.1 alone is not execution-ready.

---
## v1.2: region masks frozen (before any cohort output exists)
- **Script and outputs:** `make_region_masks.py` (sha `2a65da44eeb8…`, recorded in `region_masks_v1/region_masks_receipt.json`). It reads **only** the #1413 Siril Round-B `result.fit` of each target. Each is hash-checked against its committed #1413 run receipt.
- **Outputs:** `region_masks_v1/{m51,ngc281}_regions.npz` (edge, star_core, star_annulus, subject, sky, coverage; disjoint, partitioning coverage), the receipt, and overlay previews. Also on NAS at `followup_1433/region_masks_v1/`.
- **Exact rules:** in the script docstring. They supersede the §7 wording where more specific. "Subject" = gaussian(8) green above the sky median + 5σ, in components of at least 8,000 px.
- **Design iterations before freezing, disclosed:** two drafts were rejected on visual inspection of these #1413 masters only, with no cohort output involved. Both are kept on NAS as `region_masks_v1_draft*_rejected`.
  - Draft 1: SEP took the M 51 galaxy as a giant "star", and bright-star halos leaked into "subject". Fixed by excluding detections with FWHM above 4× the median, and by raising the minimum subject component from 2,000 to 8,000 px.
  - Draft 2: a few saturated bright stars had no star mask. Fixed by the bright-pixel catch (above the 99.95th percentile, small components, grown by 1.5× and 4× the median FWHM).
- **Pixel counts:**
  - M 51: subject 38,687; star core 16,422; sky 1,560,268.
  - NGC 281: subject 81,780; star core 48,074; sky 1,309,350.
- **Limitation:** "subject" is the bright part only. NGC 281's faint outer nebula falls in "sky".
- The independent Codex check of the script and mask hashes is required before the first cohort run.

---
## v1.3: DSPX cohort automation frozen (before any cohort output exists)
- **`dspx_followup_driver.py` + `session_template.dspxpre`:**
  - The template is the smoke-2b session with the input blocks removed and the output folder set to `@OUT@`.
  - Flow: open the settings-only session → Add Folder <staged lights> → Continue → Expert → Run.
  - Fail-closed verification:
    - Status ok;
    - all eight §3 pins echoed `[user]`;
    - integrated count == staged count;
    - both uncropped masters exist at 1080×1920×3.
  - Pinned app hash check.
- **Method validation on non-cohort frames** (`driver_check/`):
  - Smoke 2c (by hand) and smoke 2d (via the driver): the non-drizzle and drizzle-1× masters are **pixel-identical** to smoke 2b's hand-built session. The rejected counts are identical (82,940/152,539 …), and no-data is 656,477.
  - **Smoke 2e (negative):** a template without the drop-shrink pin → `FAIL: drizzle.dropShrink not echoed as 1 [user]`, rc 2.
  - Why not generate input blocks: DSPX records its own per-input facts (e.g. `cfa=BGGR` vs header `GRBG`, and `fileTime`). Hand-writing 1,000+ of them is fragile, so DSPX plans the inputs itself from the added folder.
- **`run_followup.py`:** the #1413 runner (`4dee7cc0`) retargeted. It uses the follow-up NAS and work dirs, pin hashes plus this folder's SHA256SUMS, `--part full|H1|H2` from the inherited lists, and the DSPX engine only. WBPP and Siril are wired by a later amendment before their runs.
- **Idle-rule change, with reason:**
  - Autoprocess jobs **parked at crop review** (phase `crop`, queue released, waiting for Jeff) do not count as busy. Any other job, scan, load, IO or engine process still blocks, as in #1413.
  - Timing is not an endpoint of this follow-up (§1, §5), and DSPX output is deterministic (smoke 2b vs 2c/2d).
  - The receipt records the parked jobs at start and every job's phase at the end, so any resume during a run is visible.

**v1.3.1 (runner bug fix, after the first DSPX run; it does not touch any output or metric).** v1.3's insertion placed the `wall_seconds` assignment inside the `except` branch, so the M 51 full receipt has `wall_seconds: null`. The fix moves it back. For that run the value is derived from the receipt's own started/ended times in `receipt_note_wall_seconds.json`; the receipt itself is unmodified. Timing is not an endpoint.

---
## v1.3.2 (Codex BLOCK, relay 5752): both items fixed
1. **Frame-list identity.**
   - `run_followup.py` now compares the full and half list files with their frozen #1413 hashes (`LIST_SHA`: `PINS.json` and the dspx-exp `SHA256SUMS`) **before staging**. A mismatch → STOP.
   - Negative test: a list truncated by one line → `STOP: frame list m51_roundB.txt does not match its frozen hash`, with no run folder created.
2. **Parked crop jobs: authoritative evidence only.** A service job counts as parked only if:
   - its latest crop `manual_reviews` row is `pending` (read-only DB), **and**
   - the service logged `[crop_review] #<id> grace elapsed — queue released, waiting for user: <target>` for that review.

   Any other job blocks. Negative tests: a decided review, or a review without the park log line → not parked.

   **During each run** the receipt records every service-job phase transition (sampled every 30 s) and every `[autoprocess]` / `[crop_review]` service-log line inside the run window. The log covers a resume that finishes between samples.

**The two DSPX runs made with v1.3/v1.3.1 meet the corrected rules**, from their own receipts plus the service log:

| Run | List hash (receipt) = frozen | Parked evidence at start | Service-log lines for parked targets in the window |
|---|---|---|---|
| m51_dspx_full_20261126-160314 | b81ae7db… = m51_roundB | reviews #163–#166 pending; park lines logged earlier on 2026-11-26 | 0 (journal checked 16:00 onward) |
| m51_dspx_H1_20261126-161842 | c1606be4… = m51_H1 | same | 0 |

Both are retained under this evidence. The remaining DSPX runs use v1.3.2.

`engine_wbpp.sh` and `engine_siril.sh` are present but **not yet validated**. They are wired by v1.4 after a non-cohort smoke, and no WBPP or Siril cohort run happens before that.

---
## v1.4: WBPP and Siril wrappers validated on non-cohort frames (before any WBPP/Siril cohort run)
The same 20 M 101 frames were used; evidence is in `driver_check/wrappers/`.
- **`engine_siril.sh`, drizzle mode:** the master **and** both rejection maps are pixel-identical to the hand-run smoke 3 (`smokes_20261126/siril`).
- **`engine_siril.sh nodrizzle`** (the M 51 control only; the runner refuses it elsewhere): `convert light -debayer`, then `register light` with no drizzle, then the same GESDT 0.3/0.05 stack with rejection maps.
  - The converted frames are 3-layer RGB.
  - The log has no drizzle lines.
  - 20/20 frames were stacked.
- **`engine_wbpp.sh`:**
  - The builder line reads `drizzleEnabled=true scale=1 fast=false dropShrink=1 kernel=0 FI=false CFA=true`.
  - Both masters exist, and the container was stopped by `post_master_watchdog` and confirmed gone.
  - Every image in both masters is **pixel-identical** to the hand-run WBPP smoke: integration, `rejection_low`, `rejection_high`, `drizzle_integration` and `drizzle_weights`.
  - The stop waits for **both** masters to be size-stable for 120 s. The #1413 harness stopped 300 s after the first master, which could have cut the drizzle step.
- **The runner's WBPP range-count step** (v1.1 rule input, saved as `wbpp_range_low_counts.npz` plus the registered-frame hashes) reproduces the v1.1 validation exactly on the wrapper smoke: range 656,445 per channel, outlier-low 71,176 / 79,118 / 71,068, never negative.

Run order unchanged: the remaining DSPX runs, then WBPP, then Siril (M 51 full/H1/H2 + the M 51 nodrizzle control; NGC 281 full/H1/H2). Nothing is scored before Codex PASSes v1.3.2/v1.4.

---
## v1.3.3 (Codex BLOCK 5755/5756): complete, hash-addressed run-window log; failed capture = unknown
- **`window_activity()`** saves the **complete** filtered service log (`[autoprocess]` / `[crop_review]`) for each run window as `service_log_window.txt` in the run's NAS folder, with no truncation.
- It records its sha256, the line counts, the journalctl return code and `capture: ok|failed`. A failed capture is recorded as `activity: unknown`, never as zero.
- **Negative tests** (`driver_check/v133_log_capture_negative_tests.txt`), run through the real function with a stubbed journal:
  - a resume at matching line 51 of 60 is kept;
  - a journal failure gives `capture: failed, activity: unknown` and writes no artifact.
- **Retroactive evidence** for the two DSPX runs made before this fix:
  - The fixed function was run over each receipt's own `started`/`ended` window: `service_log_window_retro.txt` plus `service_activity_retro.json` in each run's NAS folder, copied to `driver_check/`.
  - Both show capture ok, 0 matching lines, and a list hash equal to the frozen hash.
  - The receipts themselves are unmodified.
- **Pixel-identity evidence is reproducible.** `compare_smokes.py` compares the archived wrapper/driver smoke outputs (`smokes_20261126/wrapper_smokes_v14/`, SHA256SUMS) with the hand-run smokes image by image, exiting 1 on any difference.
  - Output: 10/10 IDENTICAL, covering the Siril master and both maps, all 5 WBPP images, and both DSPX masters (driver 2d vs pinned 2b).

---
## v1.5: DSPX frame accounting (after the NGC 281 full DSPX run; disclosed; no output metric inspected)
**What happened.**
- `ngc281_dspx_full_20261126-173526` was marked FAIL by the driver's rule "integrated == staged": 1,012 of 1,015.
- DSPX's report shows all 1,015 frames registered (0 failed), and **3 frames LEFT OUT (integration): "PSF signal weight below 0.05 of the best frame's"**.
  - That is DSPX's own `integration.minWeight = 0.05 [auto:min-weight-psf-signal]`, part of the frozen configuration.
  - The 3 frames are 20240906-205413, -210036 and -211112.
- The rule was mine (v1.3) and conflicts with the inherited #1413 v1.1 amendment 2: a quality-rejecting workflow is a valid same-supplied-input result, provided accepted, rejected and zero-weight identities are recorded.

**Amended rule:** integrated + left-out-with-a-stated-engine-reason == staged, and every left-out frame with its stage and reason is recorded in the receipt.
- The parser handles paths with spaces. A first attempt (pattern `\S+:`) failed on the `Light_NGC 281_…` paths and was corrected before use.

**Re-verification** of the existing output with the amended `verify()`. The original receipt is unmodified; the result is in `driver_reverify_v15.json` in the run folder and copied to `driver_check/`.
- **ok:** 1,012 integrated + 3 left out = 1,015, with all §3 pins `[user]` and both masters at 1080×1920×3.
- The three M 51 DSPX runs re-verify ok with 0 left out.

**The run is retained, not rerun:** DSPX output is deterministic on identical input (v1.3), so a rerun would only repeat it.

**The same accounting applies to WBPP and Siril.** Their receipts record the frames each engine reports as integrated and excluded, from the engine logs, for the scorer's frame ledger.

---
## v1.6: idle check ignores FINISHED service jobs
- **What happened.** The WBPP M 51 H1 run waited from 19:01 without starting. `idle_check()` counted every listed `/autoprocess` job as busy, including jobs in phase `done`.
  - Jeff's four crop-review jobs (M 35, M 36, M 37, NGC 281) resumed around 19:00 and finished. The service keeps finished jobs listed until it restarts.
  - The runner was stopped by hand at 20:33, still inside its idle wait, so no engine ran. `cohort/m51/m51_wbpp_H1_20261126-190110/ABORTED.json` records this.
- **Fix.** Jobs in a terminal phase (`done`, `error`, `failed`, `cancelled`, `aborted`) do not count as busy, and they are listed in the receipt (`autoprocess_terminal_listed`).
  - Every other rule is unchanged: active jobs block; parked crop jobs need both authoritative signals (v1.3.2); the run-window service log is captured in full (v1.3.3).
- The queue resumes at WBPP M 51 H1. Nothing that has already run is affected.

---
## v1.7 (PROPOSED, awaiting Codex Advisor): scorer dependency re-pin. Written after all cohort runs finished; no cohort output scored or inspected.
- **Stop rule fired (§9, "scorer dependency check fails"):** the inherited `DEPS.json` pins the live checkout at `736b9aa5`. The checkout is now `f9313e06`, after Jeff-authorized deploys. Of the imported modules only `nas_server/seti_astro.py` differs. Its diff (#1280) changes only `score_frames` frame-cull defaults (`bottom_pct` from `stack_config`); it does not touch `astap_solve`. The ASTAP binary, the libraries (numpy 2.4.4, scipy 1.17.1, astropy 7.2.0, reproject 0.19.0, xisf 0.9.6, sep 1.4.1) and Python 3.12.3 are unchanged.
- **Evidence that could have failed:** the pinned `score.py` (`ca84c049`) re-scored the published #1413 M 51 H1 arm set (`results/halves/m51_H1_ARMS.json`; output hashes re-verified) in the current environment. All **37/37 values are identical** to the published `m51_H1_scores.json`. Files: `driver_check/repin_m51H1/`.
- **Proposed re-pin:** `scorer/` holds byte-identical copies of `score.py` (`ca84c049`), `score_halves_v2.py` (`e8d3c98a`) and `PINS.json`, plus a new `DEPS.json` (`7762541e`) emitted at checkout `f9313e06`. All #1433 scoring runs through `scorer/score_halves_v2.py`. The #1413 files are untouched.
- **Deploy during scoring:** if a deploy moves the checkout before scoring finishes, the wrapper refuses (exit 2). Scoring stops there, and resumes only after a further re-pin with the same reproduction check. Nothing is waived silently.

---
## v1.7.1 (PROPOSED, answers Codex Advisor 5770 UNCERTAIN): provenance, wrapper v3, reproduction with receipt
Codex asked for (1) published source/diff with hash provenance, (2) reproduction `env_receipt` and input-hash verification, (3) an unchanged environment enforced through scoring. Corrections to v1.7 first:
- **The v1.7 guarantee was overstated.** v2 checked DEPS only before `score.py`; a deploy during scoring would not have exited 2. v1.7's "a deploy mid-scoring = stop + re-pin" is withdrawn as written.
- **Provenance.** `f9313e06` is a local merge commit and not on GitHub. Its second parent `de47f61d` (PR #1445 merge) is on `origin/main`, and every imported `nas_server` module blob is identical in `f9313e06`, its first parent and `de47f61d`. So the scored source is verifiable from GitHub at `de47f61d`. `scorer/evidence_v1.7.1/` has the `seti_astro.py` diff `736b9aa5`→`f9313e06` (42 lines) and blob/sha256 for both versions.
- **Wrapper v3 (`scorer/score_halves_v3.py`; `score.py`, `PINS.json`, v2 unchanged).** (a) `stack_config` added to the hashed modules, since `seti_astro` now imports it (it was not covered by v2's list); (b) DEPS, dirty-checkout and arm-output hashes are re-checked after `score.py`; any change renames `scores.json` to `scores.INVALID.json`, writes `INVALID.json`, exit 5; (c) `env_receipt.json` records `deps_pre`, `deps_post`, post-run arm hashes. Test: `tests/test_dspx_exp_1413.py::test_v3_post_run_change_invalidates_scores` (unchanged env keeps scores; mid-run change gives exit 5 and no `scores.json`).
- **New `DEPS.json`** (supersedes the v1.7 proposal): adds the `stack_config` hash (`00887a88`); checkout `f9313e06`; otherwise as v1.7. v2 is retained as evidence only and must not be run against it.
- **Reproduction with v3** (`driver_check/repin_m51H1_v3/`): arm outputs hash-verified before and after scoring, post-run problems `[]`, `deps_pre == deps_post`, and `scores.json` is equal to published `results/halves/m51_H1_scores.json` (37/37 values). `env_receipt.json` is committed there; large `.fits` outputs are not.
- **Residual limit.** A deploy that lands and is reverted entirely inside a scoring run is not detectable by hash comparison, and neither is a checkout moved away and back (the pre/post comparison sees only two endpoints). (Corrected in v1.7.2: an earlier draft of this line wrongly said moved-and-back was detectable.) A deploy window exclusion is not added (it would need a service-level control outside this experiment's authority). Scores are therefore valid only with `post_run_problems == []` in the receipt.
- No cohort output has been scored or inspected.

---
## v1.7.2 (PROPOSED, answers Codex Advisor 5772 AMEND): post-run check is itself fail-closed
Codex reproduced that deleting an arm output after `score.py` raised `FileNotFoundError` in the post-run hashing, leaving `scores.json` and no `INVALID.json`; a missing dependency could likewise abort `current_deps()`. The v1.7.1 "fail-closed exit 5" claim was incomplete for those cases. Fixed in `scorer/score_halves_v3.py` (same file name; the v1.7.1 hash is superseded, see `SHA256SUMS`):
- `current_deps()` never raises: unreadable/missing module, ASTAP binary, library or git failure is recorded as `UNAVAILABLE:<error>`, which cannot equal a pinned value, so it is reported as a DEPS problem (exit 2 before scoring, exit 5 after).
- Arm-output hashing uses the same marker; `post_run_problems` catches any exception in the check and returns it as a problem.
- On any post-run problem the scores are invalidated (`scores.json` -> `scores.INVALID.json`, `INVALID.json`) **before** any receipt work; the receipt step is then best-effort, and a receipt failure with no earlier problem also invalidates and exits 5.
- Tests added: arm deleted mid-scoring, dependency check raising mid-scoring, missing modules recorded as UNAVAILABLE (`tests/test_dspx_exp_1413.py`, 11 pass).
- Scoring-path logic on success is unchanged; the `repin_m51H1_v3/` reproduction receipt was produced by the v1.7.1 file and has **not** been re-run with the amended wrapper (the committed receipt is evidence for the success path only). Re-run it before first cohort use.
- Residual limit unchanged: endpoint comparison cannot detect a deploy-and-revert (or move-and-back) within a run.

---
## v1.7.3 (execution record, no rule change): pre-use reproduction with the amended wrapper, then arm sets
- **Pre-use reproduction (required by v1.7.2), run 2026-11-27 04:20 with the amended `scorer/score_halves_v3.py` at `a949b526`:** #1413 `m51_H1_ARMS.json` → rc 0, `post_run_problems == []`, `deps_pre == deps_post`, `scores.json` **equal** to published `results/halves/m51_H1_scores.json`. Receipt: `driver_check/repin_m51H1_v3b/`. Codex PASS on v1.7.2: relay 5774.
- **Arm sets** built by `build_arms.py` from the run receipts (`scoring_arms/*_ARMS.json`). Every scored file was hash-checked against its receipt before scoring.
  - DSPX NGC 281 full uses `driver_reverify_v15.json` (v1.5).
  - The aborted attempt `m51_wbpp_H1_20261126-190110` is not used.
- **Frame ledger, from the engines' own logs (v1.5).** Built by `build_arms.py --ledger-only` into `scoring_arms/frame_ledger.json`. For every WBPP run the ledger balances: staged = pre-registration rejected + StarAlignment succeeded + failed.

  | Run | Staged | Pre-registration weight-rejected | Registration failed | Integration weight-excluded (< 0.05) | Integrated |
  |---|---|---|---|---|---|
  | WBPP M 51 H2 | 520 | — | 1 ("Unable to find an initial linear transformation") | — | 519 |
  | WBPP NGC 281 full | 1,015 | 3 (210036 @0.006, 205725 @0.031, 211132 @0.031; threshold 0.05) | — | 4 | 1,008 |
  | WBPP NGC 281 H1 | 508 | 1 (205725 @0.035) | — | 3 | 504 |
  | WBPP NGC 281 H2 | 507 | 2 (210036 @0.006, 211132 @0.031) | — | 1 | 504 |
  | DSPX NGC 281 full / H1 / H2 | 1,015 / 508 / 507 | — | — | 3 / 1 / 2 (PSF signal weight < 0.05 of the best frame; full: 205413, 210036, 211112; H1: 211112; H2: 205413, 210036) | 1,012 / 507 / 505 |

  - Siril integrated every staged frame in every run.
  - All the low-weight frames are from the start of the 2024-09-06 session.
  - **Correction, disclosed:** the scored `*_ARMS.json` files were generated before this ledger. Their WBPP `ledger.registration_reason` field wrongly calls every missing NGC 281 frame a RANSAC registration failure; they were actually weight-rejected before registration. That field is superseded by `frame_ledger.json`. Scoring reads only `output`, `output_sha256`, `status` and `subs_integrated`, so the scores are unaffected.
- **The scorer is otherwise unchanged:** 7 sets, Siril reference, §5 drizzle-1× masters, plus the M 51 non-drizzle control.
