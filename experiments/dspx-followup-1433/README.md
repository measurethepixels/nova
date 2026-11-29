# DSPX follow-up: best quality and 1× drizzle on all three stackers

This folder is the full evidence for the video **"A Viewer Said My DSPX Test Wasn't Fair. So I Ran It Again."** It is a rerun of the [Round 1 DSPX test](https://www.youtube.com/watch?v=nWmbMNWnE7M), on the same Seestar S50 frames, after a viewer pointed out two problems:
- PixInsight's WBPP had run its fast integration mode;
- nothing was drizzled.

Every setting, log and number behind the video is here. If you think a setting was wrong, say which one in the video's comments and I'll test it.

## What was run

| Item | Value |
|---|---|
| Data | Seestar S50, 10 s subs, one night per target: **M 51** (Whirlpool) 1,041 frames, IRCUT; **NGC 281** (Pacman Nebula) 1,015 frames, LP. Each night is also split into two halves (521/520 and 508/507) |
| DSPX | 1.0.0 Beta 14 (Linux), trial licence. Easy, goal *Best quality*. Drizzle 1×; local normalization set to **512 px** (its automatic 1,024 px can't run on a 1,080 × 1,920 frame); ESD rejection (0.3 / 0.05) |
| WBPP | 3.1.2 (PixInsight 1.9.5). Full ImageIntegration (**FastIntegration off**); drizzle 1×; rejection and local normalization were WBPP's own automatic choice, recorded as observed |
| Siril | 1.4.3, 32-bit. Drizzle registration (scale 1, pixfrac 1.0); generalized ESD rejection (0.3 / 0.05). **Not** the production Siril pipeline from Round 1 |

All settings were written down in `PREREG_v1.md` **before any run**. Each program's effective settings were then read back from its own logs (`settings/scoring_arms/*_ARMS.json`).

## Rules, frozen in advance
- **Noise:** fine-scale (2–4 px band) noise relative to Siril. A difference **counts** only if it is over 1.5 % on the full night **and** has the same sign in both halves. Otherwise it is **unresolved**, which is not the same as "equal".
- **Star size:** a FWHM difference of 0.06 px or less is unresolved.

## Results (gap vs Siril: full night / half 1 / half 2)

| Target | DSPX | WBPP |
|---|---|---|
| M 51 noise | −0.02 / −0.37 / −0.46 % → **unresolved** | +3.98 / +3.44 / +3.56 % → **counts** |
| NGC 281 noise | +8.10 / +9.46 / +7.00 % → **counts** | +7.40 / +7.69 / +6.37 % → **counts** |

- **Star size:** unresolved on both targets; every gap is 0.06 px or less.
- **Frames integrated:**
  - M 51: 1,041 for all three.
  - NGC 281: Siril 1,015, DSPX 1,012, WBPP 1,008.
- **DSPX on the Pacman:** it made a stack this time, with the 512 px local normalization that we chose. Beta 14's own default was **not** tested.
- **Rejection (the viewer's hypothesis):**
  - Before drizzle, DSPX and WBPP reported similar, tiny rejected fractions (M 51 green, bright side: 0.032 % and 0.030 %).
  - Siril rejects **after** drizzle, and on M 51 it reported about 4–7× more.
  - These use different denominators and grids, so they **cannot settle the rejection question**, and they are not claimed as the cause of any noise result.

## Limits
- Two targets, one night each.
- The noise measure cannot fully separate pixel-to-pixel correlation.
- This is **not a verdict on the best stacker**, and **not a controlled test** of drizzle or of any single setting. All three configurations changed from Round 1.

## Independent check
Every result number was reproduced by a second AI agent (Codex) from the run receipts.
- That check caught an error in our first regional rejection denominators, which was fixed before the video.
- The bootstrap intervals in `results/*/bootstrap_gap.json` were not rerun by the checker. They are context only and never the basis of a verdict.

## Layout

| Path | Contents |
|---|---|
| `PREREG_v1.md` | The pre-registration (v1–v1.7.3): settings, rules, stop rules and amendments, written before the runs |
| `results/` | `RESULTS_S5.md` (noise and star size), `RESULTS_S6.md` (rejection), `rule_results.json` (verdicts), `rejection_s6.json`, and per set `scores.json`, `bootstrap_gap.json`, `score_spec.json` and `env_receipt.json`; `SCORES.sha256` |
| `settings/` | Settings read back per engine (`scoring_arms/`), the frame ledger, the Siril scripts, the WBPP builder line, the DSPX session template, and the region masks |
| `code/` | Scorer (`score.py`, `score_halves_v3.py`, `PINS.json`, `DEPS.json`), rule application, bootstrap, rejection and mask scripts |
| `logs/<run>/` | Each engine run's own logs and receipts. The large WBPP logs are gzipped. DSPX's own run log and run report are in its folders |

## Notes
- **Sanitizing.** Local paths were sanitized for publication: the home directory reads `/home/USER`, and the working-tree name reads `PROJECT`. No other content was changed. The 33 files in `results/` are byte-identical to the checked originals. In `settings/`, five files had local paths replaced, and nothing else changed: `wbpp_status.json`, `siril_drizzle_status.json`, `siril_drizzle_script.ssf`, `siril_nodrizzle_status.json` and `siril_nodrizzle_script.ssf`. The logs had the same path substitution.
- **Running the scripts.** They are the experiment's own, and they expect the original folder layout and data, which are not included: the raw frames and stacks are several GB.
- **Version-specific.** DSPX is a beta, and a later build may behave differently.
- **Affiliation.** I'm not affiliated with Deep Sky Colors (DSPX) or Pleiades Astrophoto (PixInsight).
