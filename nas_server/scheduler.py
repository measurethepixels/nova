"""
Periodic background jobs that run on the NAS.

Current jobs:
  - hourly_scan: Re-scans the library to catch any manually added files
  - nightly_plan: Placeholder for AI target planning (Phase 6)
"""

import logging
import sqlite3
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from nas_server.config import settings
from nas_server import database
from nas_server.library_discovery import walk_library_inputs
from nas_server.db_error_reporting import report_sqlite_error

log = logging.getLogger(__name__)

# Files that failed to open — logged once, silenced on subsequent scans.
_scan_skip: set[str] = set()


def hourly_scan():
    """Register a scan and check durable inhibition under one shared file lock."""
    from pathlib import Path
    from nas_server.library_scan_guard import guard, ScanInhibited
    library = settings['seestar_library_path']
    if not Path(library).is_dir():
        log.warning('Library path not found: %s', library)
        return
    try:
        with guard(library):
            return _hourly_scan()
    except ScanInhibited:
        log.info('Hourly library scan inhibited by recovery')


def _hourly_scan():
    """Re-scan the library directory for any FITS files not yet in the DB."""
    import os
    from astropy.io import fits as afits

    library = settings["seestar_library_path"]
    if not os.path.isdir(library):
        log.warning(f"Library path not found: {library}")
        return

    try:
        known_lights, known_stacked = database.get_library_scan_snapshot()
    except Exception:
        log.exception("Hourly scan aborted: known-path snapshot lookup failed")
        return

    log.info("Running hourly library scan")
    for target_name in os.listdir(library):
        target_path = os.path.join(library, target_name)
        if not os.path.isdir(target_path):
            continue
        for root, _, files in walk_library_inputs(target_path, library, include_capture_sidecars=True):
            filenames = set(files)
            for fname in files:
                if not (fname.lower().endswith(".fit") or fname.lower().endswith(".fits")):
                    continue
                fpath = os.path.join(root, fname)
                try:
                    if fpath in known_lights:
                        if not known_lights[fpath] and fname + ".capture.json" in filenames:
                            if database.attach_light_capture_proof(fpath):
                                known_lights[fpath] = True
                        continue
                    if fpath in known_stacked:
                        continue
                    with afits.open(fpath) as hdul:
                        h = hdul[0].header
                        obj = h.get("OBJECT", target_name)
                        date = h.get("DATE-OBS", "")
                        exptime = float(h.get("EXPTIME", 0))
                        ra = h.get("RA")
                        dec = h.get("DEC")
                        filt = h.get("FILTER", "")
                    if fname.lower().startswith("stacked"):
                        database.upsert_stacked_file(
                            target=obj, file_name=fname, file_path=fpath,
                            exposure_time=exptime, date=date,
                            number_of_subs=int(h.get("STACKCNT", 0)),
                            latitude=h.get("SITELAT"), longitude=h.get("SITELONG"),
                            ra=ra, dec=dec, filter_type=filt,
                        )
                    elif fname.lower().startswith("light"):
                        database.upsert_light_file(
                            target=obj, date=date, exposure_time=exptime,
                            file_name=fname, file_path=fpath,
                            ra=ra, dec=dec, filter_type=filt,
                        )
                except Exception as e:
                    if fpath not in _scan_skip:
                        log.error(f"Scan error on {fpath}: {e} (will be silenced on future scans)")
                        _scan_skip.add(fpath)

    log.info("Hourly scan complete")

    # Keep _processed/ index fresh so the manual-processing folder-review queue
    # surfaces new candidate folders. Henry flags the final file himself — we do
    # NOT auto-capture/grade every file (most are intermediates).
    try:
        from nas_server.processed_scanner import scan_processed_folders
        scan_processed_folders(library, settings["db_path"])
    except Exception as e:
        log.error(f"Processed-folder scan failed during hourly scan: {e}")


def _get_weather(lat: float, lon: float) -> tuple[bool, str]:
    """Compatibility wrapper for the shared observing-night forecast."""
    from nas_server.weather_forecast import get_tonight_weather
    return get_tonight_weather(lat, lon)


def _generate_plan_chart(results: list, schedule: list, date_str: str) -> bytes | None:
    """Return PNG bytes of an altitude chart with schedule slots highlighted."""
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import matplotlib.patches as mpatches
        import io

        # Use scheduled targets if available, else top 5 results
        if schedule:
            sched_targets = {s["target"] for s in schedule}
            top = [r for r in results if r["target"] in sched_targets and r.get("alt_curve")]
        else:
            top = [r for r in results[:5] if r.get("alt_curve")]
        if not top:
            return None

        times = [p[0] for p in top[0]["alt_curve"]]
        n = len(times)
        xtick_idx = [i for i, t in enumerate(times) if t.endswith(":00")]

        colors = ["#58a6ff", "#3fb950", "#e3b341", "#d2a8ff", "#ff7b72",
                  "#ffa657", "#79c0ff", "#56d364"]
        target_color = {r["target"]: colors[i % len(colors)] for i, r in enumerate(top)}

        # Build schedule slot lookup
        sched_by_target = {s["target"]: s for s in (schedule or [])}

        fig, ax = plt.subplots(figsize=(9, 4))
        fig.patch.set_facecolor("#0d1117")
        ax.set_facecolor("#161b22")

        has_custom_horizon = any(r.get("horizon_curve") for r in top)

        for r in top:
            alts = [p[1] for p in r["alt_curve"]]
            col = target_color[r["target"]]
            slot = sched_by_target.get(r["target"])
            hcurve = r.get("horizon_curve")

            # Ghost dim curve
            ax.plot(range(n), alts, color=col, linewidth=1, alpha=0.25)

            # Custom horizon line for this target (thin dashed, same color)
            if hcurve:
                ax.plot(range(n), hcurve, color=col, linewidth=0.8,
                        linestyle=":", alpha=0.55)
                # Shade blocked zone between horizon and 0 for this target
                ax.fill_between(range(n), 0, hcurve, color=col, alpha=0.04)

            # Bright thick segment for scheduled slot
            if slot:
                si, ei = slot["start_idx"], min(slot["end_idx"], n - 1)
                ax.plot(range(si, ei + 1), alts[si:ei + 1],
                        color=col, linewidth=3, alpha=0.9,
                        label=f"{r['target']} {slot['start_hhmm']}–{slot['end_hhmm']}")
                # Slot shading
                ax.axvspan(si, ei, alpha=0.08, color=col)
            else:
                ax.plot(range(n), alts, color=col, linewidth=1.5, alpha=0.6, label=r["target"])

        # 30° reference only if no custom horizon (custom horizon makes it redundant)
        if not has_custom_horizon:
            ax.axhline(30, color="#8b949e", linestyle="--", linewidth=0.8, alpha=0.5)
        else:
            # Subtle horizon label in bottom-right corner
            ax.text(0.99, 0.02, "custom horizon (dotted)", color="#8b949e",
                    fontsize=6.5, alpha=0.7, transform=ax.transAxes,
                    ha="right", va="bottom")
        ax.set_xlim(0, n - 1)
        ax.set_ylim(0, 90)
        ax.set_xticks(xtick_idx)
        ax.set_xticklabels([times[i] for i in xtick_idx], color="#8b949e", fontsize=8)
        ax.set_yticks([0, 30, 60, 90])
        ax.set_yticklabels(["0°", "30°", "60°", "90°"], color="#8b949e", fontsize=8)
        ax.tick_params(colors="#8b949e")
        for spine in ax.spines.values():
            spine.set_edgecolor("#30363d")
        ax.set_title(f"Tonight's schedule — {date_str}", color="#c9d1d9", fontsize=10)
        ax.legend(loc="upper right", facecolor="#161b22", edgecolor="#30363d",
                  labelcolor="#c9d1d9", fontsize=7.5)

        buf = io.BytesIO()
        plt.savefig(buf, format="png", bbox_inches="tight", dpi=130,
                    facecolor=fig.get_facecolor())
        plt.close(fig)
        buf.seek(0)
        return buf.read()
    except Exception as e:
        log.warning(f"[scheduler] chart generation failed: {e}")
        return None


def _slot_hhmm_to_utc(plan_date: str, hhmm: str) -> str:
    """Convert a plan slot's local HH:MM to a UTC ISO string.

    plan_date is the local evening date the plan covers -- planner_runs.date,
    the same value _morning_plan() saves it under (e.g. "2026-09-01" for a
    plan created the morning of Sep 1, describing that night). Evening slots
    (hour >= 14) belong to plan_date itself; morning slots (hour < 14) belong
    to plan_date + 1 (after local midnight). UTC = local + 7h (AZ = UTC-7).

    Previously subtracted a day from plan_date on the assumption it was "the
    date nightly_plan() ran" rather than the plan's own date -- harmless
    while _evaluate_last_night() was loading the wrong planner_runs row
    anyway (see get_unevaluated_planner_run()'s fix), but load-bearing wrong
    once row selection was corrected: every slot boundary came out 24 hours
    early, which could misclassify real skips as "no signal" (real
    ChatGPT-checker finding, PR #562, 2026-09-02).
    """
    from datetime import datetime, timedelta
    h, m = int(hhmm[:2]), int(hhmm[3:5])
    local_base = datetime.strptime(plan_date, "%Y-%m-%d")
    local_dt = local_base.replace(hour=h, minute=m)
    if h < 14:                                   # early-morning slot → next local day
        local_dt += timedelta(days=1)
    utc_dt = local_dt + timedelta(hours=7)
    return utc_dt.strftime("%Y-%m-%dT%H:%M")


def _evaluate_last_night(date_str: str) -> str | None:
    """Evaluate the plan for the night that just ended (yesterday relative
    to date_str) vs actual captures; update learning. Returns a Telegram
    summary or None.

    `date_str` is "today" (when this runs, 6pm) -- the plan being
    evaluated is dated yesterday, since `_morning_plan()` creates each
    day's plan that same morning for THAT night, which hasn't happened yet
    by the time this runs at 6pm."""
    from nas_server.database import (
        get_unevaluated_planner_run, get_captures_for_date,
        get_capture_timestamps_for_night,
        update_target_learn, mark_planner_run_evaluated,
    )
    from nas_server.folio_generator import canonicalize_target_names
    from datetime import datetime, timedelta

    yesterday = (datetime.strptime(date_str, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    run = get_unevaluated_planner_run(yesterday)
    if not run:
        return None
    plan_date, plan_slots = run
    if not plan_slots:
        mark_planner_run_evaluated(plan_date)
        return None

    next_date = (datetime.strptime(plan_date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    captured_set_raw = set(get_captures_for_date(plan_date)) | set(get_captures_for_date(next_date))

    # Per-target timestamp ranges for the night: {target: (first_utc, last_utc)}
    ts_raw = get_capture_timestamps_for_night(plan_date)
    for t, (f, l) in get_capture_timestamps_for_night(next_date).items():
        if t in ts_raw:
            ts_raw[t] = (min(ts_raw[t][0], f), max(ts_raw[t][1], l))
        else:
            ts_raw[t] = (f, l)

    plan_set_raw = {s["target"] for s in plan_slots}

    # Canonicalize jointly across plan + captured names, not separately --
    # a planned "C 19" only links up with a captured "IC 5146" (same real
    # object, Caldwell vs NGC/IC designation) if both are in the same
    # canonicalize_target_names() call. Without this, a plan/capture
    # spelling or catalog-alias mismatch spuriously shows up as BOTH
    # off-plan (the capture) AND skipped (the plan slot) for one real
    # target, and skip-learning would even penalize a target the user
    # actually imaged that same night under a different name.
    name_map = canonicalize_target_names(
        plan_set_raw | captured_set_raw | set(ts_raw.keys())
    )
    plan_set = {name_map.get(n, n) for n in plan_set_raw}
    captured_set = {name_map.get(n, n) for n in captured_set_raw}
    ts: dict[str, tuple[str, str]] = {}
    for raw_name, (f, l) in ts_raw.items():
        canon = name_map.get(raw_name, raw_name)
        if canon in ts:
            ts[canon] = (min(ts[canon][0], f), max(ts[canon][1], l))
        else:
            ts[canon] = (f, l)

    matched  = plan_set & captured_set
    off_plan = captured_set - plan_set
    skipped  = plan_set - captured_set

    mark_planner_run_evaluated(plan_date)

    if not captured_set:
        return None  # Nothing observed at all — no learning signal

    # Evaluate each skipped slot with window-aware logic
    penalised = set()
    for i, slot in enumerate(plan_slots):
        # Canonicalize -- plan_slots stores the raw name the planner used at
        # schedule time, which may not match name_map's canonical winner.
        target = name_map.get(slot["target"], slot["target"])
        if target in captured_set:
            continue

        start_hhmm = slot.get("start_hhmm")
        if not start_hhmm:
            # Old format — fall back: skip only if something else was captured
            update_target_learn(target, skip_delta=1)
            penalised.add(target)
            continue

        slot_start_utc = _slot_hhmm_to_utc(plan_date, start_hhmm)

        # Rule 1: Was anything captured *at or after* this slot's start?
        # If not, the user stopped before this slot began — no preference signal.
        any_capture_after = any(
            last_utc >= slot_start_utc for (_, last_utc) in ts.values()
        )
        if not any_capture_after:
            log.info(f"[learn] {target}: skipped but nothing captured after {start_hhmm} — no signal")
            continue

        # Rule 3: Did the slot end before the user's first capture of the night?
        # Late-start scenario: planned 7–9pm, user started at 10pm — not a skip.
        end_hhmm = slot.get("end_hhmm")
        if end_hhmm and ts:
            slot_end_utc = _slot_hhmm_to_utc(plan_date, end_hhmm)
            first_capture_utc = min(first_utc for (first_utc, _) in ts.values())
            if slot_end_utc <= first_capture_utc:
                log.info(f"[learn] {target}: slot ended {end_hhmm} before first capture — late start, no signal")
                continue

        # Rule 2: Did the immediately preceding planned target overrun into this slot?
        # If so, the skip was forced by time, not preference.
        if i > 0:
            prev_target = name_map.get(plan_slots[i - 1]["target"], plan_slots[i - 1]["target"])
            if prev_target in ts:
                _, prev_last_utc = ts[prev_target]
                if prev_last_utc >= slot_start_utc:
                    log.info(f"[learn] {target}: skipped due to {prev_target} overrun — no signal")
                    continue

        # True skip: user was observing but chose not to capture this target
        update_target_learn(target, skip_delta=1)
        penalised.add(target)
        log.info(f"[learn] {target}: true skip recorded")

    parts = []
    if matched:
        parts.append(f"✓ {', '.join(sorted(matched))}")
    if off_plan:
        parts.append(f"off-plan: {', '.join(sorted(off_plan))}")
    unpenalised_skips = skipped - penalised
    if penalised:
        parts.append(f"skipped: {', '.join(sorted(penalised))}")
    if unpenalised_skips:
        parts.append(f"no signal: {', '.join(sorted(unpenalised_skips))}")
    return f"Last night ({plan_date}) — " + " · ".join(parts) if parts else None


def _load_horizon() -> list[tuple[float, float]] | None:
    """Return custom horizon as list of (az, alt) tuples, or None."""
    raw = settings.get("observer_horizon")
    if not raw:
        return None
    try:
        return [(float(p[0]), float(p[1])) for p in raw]
    except Exception:
        return None


def _stack_calibration_masters(since_date: str) -> None:
    """Median-stack unmastered calibration sub-frames into masters. Runs in morning_plan."""
    import os
    import numpy as np
    from astropy.io import fits as afits
    from nas_server.database import (
        get_unmastered_calibration_groups, get_calibration_frames_for_master, get_conn,
    )
    from nas_server.config import settings
    from nas_server import telegram

    cal_lib = settings.get("calibration_library_path", "")
    if not cal_lib:
        log.warning("[cal_master] calibration_library_path not set — skipping master stacking")
        return

    groups = get_unmastered_calibration_groups(since_date)
    if not groups:
        log.info("[cal_master] no new calibration groups to stack")
        return

    report_lines = []

    for g in groups:
        ftype   = g["frame_type"]
        gain    = g["gain"]
        temp_c  = g["temp_c"]
        exptime = g["exposure_time"]
        filt    = g["filter"]
        count   = g["frame_count"]

        frames = get_calibration_frames_for_master(
            frame_type=ftype, gain=gain, temp_c=temp_c,
            exposure_time=exptime, filter=filt,
        )
        if len(frames) < 5:
            continue

        parts = []
        if gain is not None:
            parts.append(f"{gain}g")
        if exptime is not None:
            parts.append(f"{exptime:.0f}s")
        if temp_c is not None:
            parts.append(f"{temp_c:.0f}C")
        if filt and filt != "none":
            parts.append(filt)
        subdir = "_".join(parts) if parts else "default"
        out_dir = os.path.join(cal_lib, ftype, subdir)
        os.makedirs(out_dir, exist_ok=True)
        master_path = os.path.join(out_dir, f"master_{ftype}.fit")

        try:
            stack = []
            ref_header = None
            for fp in frames:
                try:
                    with afits.open(fp) as hdul:
                        if ref_header is None:
                            ref_header = hdul[0].header.copy()
                        stack.append(hdul[0].data.astype(np.float32))
                except Exception as e:
                    log.debug(f"[cal_master] skipping {fp}: {e}")

            if len(stack) < 3:
                report_lines.append(f"❌ {count} {ftype}s ({subdir}) — too few readable frames")
                continue

            cube = np.array(stack)
            # sigma-clip then median
            med = np.median(cube, axis=0)
            std = np.std(cube, axis=0)
            mask = np.abs(cube - med) <= 3 * std
            masked = np.where(mask, cube, np.nan)
            master_data = np.nanmedian(masked, axis=0).astype(np.float32)

            hdr = ref_header or afits.Header()
            hdr["NFRAMES"] = len(stack)
            hdr["CALTYPE"] = ftype
            hdr["HISTORY"] = f"Median master from {len(stack)} frames (sigma-clip 3.0)"
            afits.writeto(master_path, master_data, hdr, overwrite=True)

            # Register master row + link sub-frames
            from datetime import datetime as _dt
            now = _dt.utcnow().strftime("%Y-%m-%d")
            with get_conn() as conn:
                conn.execute(
                    """INSERT OR IGNORE INTO calibration_frames
                       (frame_type, camera, filter, gain, temp_c, exposure_time,
                        date, file_path, is_master, valid)
                       VALUES (?,?,?,?,?,?,?,?,1,1)""",
                    (ftype, "seestar_s50", filt or "none", gain, temp_c, exptime, now, master_path),
                )
                master_id = conn.execute(
                    "SELECT id FROM calibration_frames WHERE file_path=?", (master_path,)
                ).fetchone()[0]
                conn.execute(
                    "UPDATE calibration_frames SET master_of=? WHERE file_path IN ({})".format(
                        ",".join("?" * len(frames))
                    ),
                    [master_id] + list(frames),
                )

            report_lines.append(f"✅ {len(stack)} {ftype}s → {subdir}")
            log.info(f"[cal_master] created: {master_path} from {len(stack)} frames")

        except Exception as e:
            report_lines.append(f"❌ {ftype} {subdir} — {e}")
            log.error(f"[cal_master] exception stacking {ftype}: {e}")

    if report_lines:
        telegram.send(
            "🔧 <b>Calibration masters built</b>\n" + "\n".join(report_lines)
        )


def _morning_plan():
    """7:30am AZ: compute & save tonight's plan; send plan table + weather forecast to Telegram."""
    from datetime import datetime, timedelta
    from nas_server.planner import compute_plan, compute_schedule
    from nas_server.database import save_planner_run, update_target_learn
    from nas_server import telegram

    date_str = datetime.now().strftime("%Y-%m-%d")

    # Reset NINA polar alignment flag for the new night
    try:
        import urllib.request
        urllib.request.urlopen(
            urllib.request.Request("http://127.0.0.1:8000/nina/reset_ready", data=b"", method="POST"),
            timeout=3,
        )
        log.info("[morning_plan] NINA ready flag reset")
    except Exception as e:
        log.debug(f"[morning_plan] NINA reset skipped: {e}")

    # Stack any calibration frames from last night
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        _stack_calibration_masters(since_date=yesterday)
    except sqlite3.Error as e:
        report_sqlite_error(
            log,
            context="morning calibration-master job",
            error=e,
            consequence=(
                "Calibration-master registration did not complete; the morning "
                "job will try again on its next run."
            ),
            notify=True,
        )
    except Exception as e:
        log.warning(f"[morning_plan] calibration master stacking failed: {e}")
    try:
        lat  = float(settings.get("observer_lat", 0.0))
        lon  = float(settings.get("observer_lon", 0.0))
        elev = float(settings.get("observer_elevation_m", 350))
        horizon = _load_horizon()

        is_clear, wx_summary = _get_weather(lat, lon)

        results  = compute_plan(date_from=date_str, date_to=date_str,
                                lat=lat, lon=lon, elevation=elev, horizon=horizon)
        schedule = compute_schedule(results, horizon)

        # Store an empty plan too: the page must show today's decision rather
        # than yesterday's schedule when nothing is observable.
        plan_slots = schedule
        save_planner_run(date_str, plan_slots)

        if not schedule:
            clear_icon = "✅ Clear" if is_clear else "🌧 Cloudy"
            telegram.send(f"<b>🌙 Tonight's Plan — {date_str}</b>\n"
                          f"{clear_icon} — {wx_summary}\n\nNo schedulable targets found.")
            return

        # Persist tonight's plan for tomorrow's learning evaluation
        for s in plan_slots:
            update_target_learn(s["target"], plan_delta=1)

        # Build plain-text plan table (no Claude)
        clear_icon = "✅ Clear" if is_clear else "🌧 Cloudy"
        lines = [f"<b>🌙 Tonight's Plan — {date_str}</b>",
                 f"{clear_icon} — {wx_summary}\n"]
        from nas_server.planner_display import stored_plan_slot
        for slot in schedule:
            display = stored_plan_slot(slot)
            need_str = display["need_text"]
            if not display["done"] and need_str != "—":
                need_str += " needed"
            have_str = display["have_text"]
            lines.append(
                f"• <b>{slot['target']}</b>  {slot['start_hhmm']}–{slot['end_hhmm']}"
                f"  ({slot['planned_h']:.1f}h planned · {have_str} · {need_str})"
            )
        msg = "\n".join(lines)

        chart_bytes = _generate_plan_chart(results, schedule, date_str)
        # send_photo_bytes() returns False (never raises) on a Telegram-side
        # rejection (e.g. HTTP 400 on an oversized/malformed chart) -- that
        # return value went unchecked here, so a failed photo silently
        # dropped the whole message with no fallback (real incident,
        # 2026-09-02: this exact path lost an entire evening's plan). Fall
        # back to the plain-text message so Henry always gets the plan even
        # when the chart image can't be delivered.
        if not chart_bytes or not telegram.send_photo_bytes(chart_bytes, caption=msg):
            telegram.send(msg)
        log.info(f"[morning_plan] sent {len(schedule)} slots, clear={is_clear}")
    except Exception as e:
        log.warning(f"[morning_plan] failed: {e}")


def nightly_plan():
    """6pm AZ: evaluate last night + check weather; if clear call Claude and send narrative."""
    from datetime import datetime
    from nas_server.planner import compute_plan, compute_schedule, get_narrative
    from nas_server import telegram
    from nas_server.studio_queue import send_daily_summary
    try:
        send_daily_summary(telegram.send)
    except Exception:
        log.exception("Studio daily summary failed; continuing nightly plan")
    from nas_server.database import record_nightly_observing_decision, save_planner_run

    def record_decision(decision, reason, summary, scheduled_targets=None):
        try:
            record_nightly_observing_decision(
                date_str, decision, reason, summary, scheduled_targets
            )
        except Exception as exc:
            # Recording is additive evidence; a database problem must not change
            # the established go/no-go behavior or suppress its Telegram notice.
            log.warning("[nightly_plan] could not record decision: %s", exc)

    def store_schedule(schedule):
        try:
            save_planner_run(date_str, schedule)
        except Exception as exc:
            log.warning("[nightly_plan] could not store plan: %s", exc)

    date_str = datetime.now().strftime("%Y-%m-%d")
    try:
        # Always evaluate last night's plan first
        learn_digest = _evaluate_last_night(date_str)
        if learn_digest:
            telegram.send(f"📊 {learn_digest}")

        lat  = float(settings.get("observer_lat", 0.0))
        lon  = float(settings.get("observer_lon", 0.0))
        elev = float(settings.get("observer_elevation_m", 350))
        horizon = _load_horizon()

        is_clear, wx_summary = _get_weather(lat, lon)
        if not is_clear:
            store_schedule([])
            log.info("[nightly_plan] cloudy — skipping Claude narrative")
            record_decision("not_imaging", "weather", wx_summary)
            telegram.send(f"🌧 <b>Not imaging tonight ({date_str})</b>\n{wx_summary}")
            return

        # Good weather — re-compute plan and call Claude for narrative
        results  = compute_plan(date_from=date_str, date_to=date_str,
                                lat=lat, lon=lon, elevation=elev, horizon=horizon)
        schedule = compute_schedule(results, horizon)
        store_schedule(schedule)
        if not schedule:
            log.info("[nightly_plan] no schedule — skipping narrative")
            record_decision("not_imaging", "no_schedule", wx_summary)
            return

        record_decision(
            "imaging", "weather", wx_summary, [slot["target"] for slot in schedule]
        )

        scheduled_set = {s["target"] for s in schedule}
        for r in results:
            r["scheduled"] = r["target"] in scheduled_set

        narrative = get_narrative(results, date_str, date_str)
        chart_bytes = _generate_plan_chart(results, schedule, date_str)

        caption = f"🌙 <b>Tonight — {date_str}</b>\n✅ {wx_summary}"
        if narrative:
            caption += f"\n\n{narrative}"

        # See the matching comment in _morning_plan(): send_photo_bytes()
        # returns False (never raises) on a Telegram-side rejection, and
        # that return value went unchecked here -- a failed photo silently
        # dropped the whole evening plan with no fallback (real incident,
        # 2026-09-02, Henry got no plan message at all that night). Fall
        # back to plain text (sendMessage's 4096-char limit vs. sendPhoto's
        # 1024-char caption limit also makes the fallback more likely to
        # succeed on its own if the narrative is what pushed the caption
        # over Telegram's photo-caption limit).
        if chart_bytes and telegram.send_photo_bytes(chart_bytes, caption=caption):
            pass
        elif caption:
            telegram.send(caption)
        log.info(f"[nightly_plan] sent narrative for {len(schedule)} slots")
    except Exception as e:
        log.warning(f"[nightly_plan] failed: {e}")


def _queue_missed_morning_plan(scheduler, now=None) -> bool:
    """Queue one catch-up after 07:30 when no plan for this local date exists."""
    from datetime import datetime, time
    from nas_server.database import get_latest_planner_run

    now = now or datetime.now()
    if now.time() <= time(7, 30):
        return False
    latest = get_latest_planner_run()
    if latest is not None and latest[0] == now.strftime("%Y-%m-%d"):
        return False
    scheduler.add_job(_morning_plan, id="morning_plan_catchup")
    log.info("[morning_plan] queued missed plan for %s", now.date())
    return True


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler()
    scheduler.add_job(hourly_scan, "interval", hours=1, id="hourly_scan")
    scheduler.add_job(_morning_plan, CronTrigger(hour=7, minute=30), id="morning_plan")
    scheduler.add_job(nightly_plan, CronTrigger(hour=18, minute=0), id="nightly_plan")
    scheduler.start()
    _queue_missed_morning_plan(scheduler)
    log.info("Scheduler started (hourly scan, 7:30am morning plan, 6pm weather check / Claude narrative)")
    return scheduler
