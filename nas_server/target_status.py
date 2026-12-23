"""Read-only Observatory projection. No database/config imports or migrations.

The existing archive has no complete stack-input manifests or trustworthy ingest
watermarks. Consequently runtime new-data status is unknown. ``new_data`` accepts
explicit provenance for future read adapters and pure contract fixtures only.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

UTC = timezone.utc
SITE_TZ = ZoneInfo('Etc/GMT+7')


def timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, UTC)
        except (ValueError, OverflowError, OSError):
            return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except (ValueError, TypeError):
            return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def observing_night(now):
    local = now.astimezone(SITE_TZ)
    return (local - timedelta(hours=12)).date().isoformat()


def positive(value):
    try:
        number = float(value)
        return number if not isinstance(value, bool) and math.isfinite(number) and number > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def object_json(value):
    try:
        result = json.loads(value) if isinstance(value, str) else value
        return result if isinstance(result, dict) else {}
    except (ValueError, TypeError):
        return {}


@contextmanager
def readonly(path):
    conn = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    try:
        conn.execute('BEGIN')  # consistent snapshot across projection queries
        yield conn
    finally:
        conn.rollback()
        conn.close()


def integrated(stack):
    """Restricted registered-hours contract; selected counts never imply survivors."""
    if not stack:
        return None, 'No successful stack'
    count, registered = stack.get('frame_count'), stack.get('registered_frames')
    if (not isinstance(count, int) or isinstance(count, bool) or count <= 0
            or not isinstance(registered, int) or isinstance(registered, bool) or registered != count):
        return None, 'Missing or unequal registration counts'
    mix = object_json(stack.get('exptime_mix_json'))
    if len(mix) != 1:
        return None, 'Missing or mixed exposure provenance'
    exposure, mix_count = next(iter(mix.items()))
    seconds = positive(exposure)
    if seconds is None or isinstance(mix_count, bool) or mix_count != count:
        return None, 'Invalid exposure or exposure-count provenance'
    return registered * seconds / 3600, None


def usable(frame):
    """The existing planner usable estimate (database.usable_exposure_seconds_sql)."""
    return (frame.get('exclude') == 0
            and (frame.get('eccentricity') is None or frame['eccentricity'] <= .66)
            and (frame.get('star_count') is None or frame['star_count'] >= 20)
            and (frame.get('gradient_severity') is None or frame['gradient_severity'] <= .5))


def new_data(frames, stack, *, manifest=None, watermark=None):
    """Tri-state: partial lists and scored_at are never ingestion evidence.

    Manifest callers must establish complete identity scope for this target and
    exact stack, including rejected inputs, not only registered/selected frames.
    A watermark caller must provide per-frame ingested_at from a trusted source.
    Neither adapter is inferred from current archive columns.
    """
    if not stack or not timestamp(stack.get('finished_at')):
        return None
    eligible = [f for f in frames if usable(f)]
    if (manifest and manifest.get('complete') is True
            and manifest.get('target') == stack.get('target')
            and manifest.get('stack_id') == stack.get('id')
            and isinstance(manifest.get('all_seen_ids'), list)):
        ids = set(manifest['all_seen_ids'])
        return any(f['id'] not in ids for f in eligible)
    mark = timestamp(watermark)
    if mark and mark == timestamp(stack['finished_at']):
        arrivals = [timestamp(f.get('ingested_at')) for f in eligible]
        if any(d and d > mark for d in arrivals):
            return True
        if all(arrivals):
            return False
    return None


def latest(rows):
    valid = [r for r in rows if timestamp(r.get('finished_at'))]
    return max(valid, key=lambda r: (timestamp(r['finished_at']), r['id']), default=None)


def goal(folio):
    ach = (folio or {}).get('s50_achievability') or {}
    if not isinstance(ach, dict):
        ach = {}
    total = positive(ach.get('recommended_total_hours'))
    per = positive(ach.get('recommended_integration_hours'))
    return {'hours': total if total is not None else per,
            'kind': 'whole target' if total is not None else 'per panel' if per is not None else 'unknown',
            'source': 'folio.s50_achievability.' + ('recommended_total_hours' if total is not None else 'recommended_integration_hours')}


def derive(target, exposure, stacks, runs, jobs, folio, now, planned=False,
           new_inputs=None, panels=None):
    """Pure, deterministic precedence; unknown evidence does not become false."""
    name = target['target']
    good_stacks = [r for r in stacks if r.get('success') == 1]
    good_runs = [r for r in runs if r.get('output_path') and r.get('dry_run') == 0
                 and r.get('success', 1) == 1]
    stack, final = latest(good_stacks), latest(good_runs)
    ih, why = integrated(stack)
    g = goal(folio)
    attention = ['Inactive target; archive evidence retained'] if target.get('inactive') else []
    failures = [r for r in stacks if r.get('success') == 0]
    failures += [r for r in runs if not r.get('output_path') or r.get('success', 1) == 0]
    failure = latest(failures)
    if failure:
        attention.append('Failed run at ' + str(failure['finished_at']))
    live = []
    for j in jobs:
        if j.get('phase') in ('error', 'aborted'):
            attention.append('Job ' + j['phase'])
        if j.get('dry_run') or j.get('phase') in ('done', 'error', 'aborted', 'idle') or j.get('running') is False:
            continue
        when = timestamp(j.get('heartbeat_at') or j.get('last_log_at') or j.get('created_at') or j.get('started_at'))
        if when is None and isinstance(j.get('elapsed_s'), (float, int)):
            when = now - timedelta(seconds=j['elapsed_s'])
        if when is None or when > now:
            attention.append('Job freshness unknown')
        elif now - when > timedelta(hours=2):
            attention.append('Stalled job: last evidence ' + when.isoformat())
        else:
            live.append(when)
    panel_rows = panels or []
    framing = (folio or {}).get('framing') or {}
    if not isinstance(framing, dict):
        framing = {}
    is_mosaic = bool(target.get('mosaic')) or (positive(framing.get('panels_w')) or 1) * (positive(framing.get('panels_h')) or 1) > 1
    goal_met = None
    if is_mosaic:
        if not target.get('panel_geometry_verified') or not panel_rows or any(p.get('goal_hours') is None or p.get('usable_hours') is None for p in panel_rows):
            attention.append('Panel goal unknown; panels unknown' if not panel_rows else 'Panel goal unknown')
        else:
            goal_met = all(p['usable_hours'] >= p['goal_hours'] for p in panel_rows)
    elif g['hours'] is not None and exposure.get('usable_hours') is not None:
        goal_met = exposure['usable_hours'] >= g['hours']
    inconsistent = (any(not timestamp(r.get('finished_at')) for r in good_stacks + good_runs)
                    or exposure.get('count') is None)
    if live:
        stage, evidence = 'Processing', max(live).isoformat()
    elif inconsistent:
        stage, evidence = 'Unclassified', None
        attention.append('Inconsistent or unavailable records')
    elif final and stack and timestamp(final['finished_at']) > timestamp(stack['finished_at']) and new_inputs is False:
        stage, evidence = 'Review', final['finished_at']
    elif goal_met is True or new_inputs is True:
        stage, evidence = 'Ready', exposure.get('latest_at')
    elif exposure.get('count', 0) > 0:
        stage, evidence = 'Collecting', exposure.get('latest_at')
    elif planned:
        stage, evidence = 'Planned', None
    else:
        stage, evidence = 'Unclassified', None
        attention.append('No matching lifecycle evidence')
    if final and new_inputs is None:
        attention.append('Review eligibility unknown: new-data provenance unavailable')
    return {'target': name, 'stage': stage, 'evidence_at': evidence,
            'captured_hours': exposure.get('captured_hours'), 'usable_hours': exposure.get('usable_hours'),
            'unmeasured_count': exposure.get('unmeasured_count'), 'frame_count': exposure.get('count'),
            'integrated_hours': ih, 'integrated_reason': why, 'goal': g, 'goal_met': goal_met,
            'new_data': new_inputs, 'panels': panel_rows, 'is_mosaic': is_mosaic,
            'stack': {k: stack.get(k) for k in ('id', 'finished_at')} if stack else None,
            'final': {k: final.get(k) for k in ('id', 'finished_at')} if final else None,
            'attention': attention, 'next_action': {'Processing': 'View queue', 'Review': 'Review final',
            'Ready': 'Inspect processing options', 'Collecting': 'Inspect capture progress',
            'Planned': 'View observing plan', 'Unclassified': 'Inspect target evidence'}[stage]}


def snapshot(path, folios, *, now=None, live_jobs=()):
    """Bounded aggregate reads, no per-frame Python materialization or N+1 SQL."""
    now = now or datetime.now(UTC)
    with readonly(path) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        def rows(table, fields=None):
            if table not in tables:
                return []
            columns = {r[1] for r in conn.execute('PRAGMA table_info(' + table + ')')}
            selected = ','.join(f for f in fields if f in columns) if fields else '*'
            return [dict(r) for r in conn.execute('SELECT ' + selected + ' FROM ' + table)]
        targets = rows('targets')
        grouped = {}
        exposure_available = False
        if 'light_files' in tables:
            columns = {r[1] for r in conn.execute('PRAGMA table_info(light_files)')}
            needed = {'target', 'exclude', 'exposure_time', 'eccentricity', 'star_count', 'gradient_severity', 'fwhm', 'date'}
            if needed <= columns:
                exposure_available = True
                query = '''SELECT target, COUNT(*) AS count,
                SUM(CASE WHEN exposure_time>0 THEN exposure_time ELSE 0 END)/3600.0 AS captured_hours,
                SUM(CASE WHEN exclude=0 AND (eccentricity IS NULL OR eccentricity<=0.66)
                    AND (star_count IS NULL OR star_count>=20)
                    AND (gradient_severity IS NULL OR gradient_severity<=0.5)
                    AND exposure_time>0 THEN exposure_time ELSE 0 END)/3600.0 AS usable_hours,
                SUM(CASE WHEN exclude=0 AND (eccentricity IS NULL OR eccentricity<=0.66)
                    AND (star_count IS NULL OR star_count>=20)
                    AND (gradient_severity IS NULL OR gradient_severity<=0.5)
                    AND exposure_time>0
                    AND (eccentricity IS NULL OR star_count IS NULL OR gradient_severity IS NULL)
                    THEN 1 ELSE 0 END) AS unmeasured_count,
                MAX(date) AS latest_at FROM light_files GROUP BY target'''
                grouped = {r['target']: dict(r) for r in conn.execute(query)}
        stacks = rows('stacking_runs', ('id','target','success','finished_at','registered_frames','frame_count','exptime_mix_json'))
        runs = rows('processing_runs', ('id','target','success','finished_at','output_path','dry_run'))
        queued = rows('queue_jobs', ('id','target','dry_run','created_at'))
        memberships = {r['target_id'] for r in rows('list_targets')}
        plans = rows('planner_runs')
    plan = max(plans, key=lambda p: (str(p.get('date', '')), p.get('id', 0)), default=None)
    plan_targets = set()
    if plan:
        try:
            slots = json.loads(plan.get('plan_json') or '[]')
            if isinstance(slots, list):
                plan_targets = {r['target'] for r in slots if isinstance(r, dict) and isinstance(r.get('target'), str)}
        except (ValueError, TypeError):
            pass
    plan_state = 'missing' if not plan else 'current' if plan['date'] == observing_night(now) else 'stale'
    # Keep the stored plan intact. Render it as escaped text, never recompute it.
    by_stack, by_run, by_job = {}, {}, {}
    for data, grouping in ((stacks, by_stack), (runs, by_run), (queued + list(live_jobs), by_job)):
        for row in data:
            grouping.setdefault(row['target'], []).append(row)
    result = []
    for t in sorted(targets, key=lambda t: t['target']):
        exp = grouped.get(t['target'])
        if exp is None:
            exp = ({'count': 0, 'captured_hours': 0, 'usable_hours': 0, 'unmeasured_count': 0}
                   if exposure_available else {'count': None})
        # Association records provide panel-like rows, not validated geometry.
        # Display each member's evidence but never infer full mosaic completion.
        members = [m for m in targets if m.get('mosaic_association') == t['target']]
        panels = [{'target': m['target'], 'usable_hours': grouped.get(m['target'], {}).get('usable_hours'),
                   'goal_hours': goal(folios.get(m['target']))['hours']} for m in members]
        result.append(derive(t, exp, by_stack.get(t['target'], []), by_run.get(t['target'], []),
                             by_job.get(t['target'], []), folios.get(t['target']), now,
                             planned=t['id'] in memberships or (plan_state == 'current' and t['target'] in plan_targets), panels=panels))
    ranks = {'Processing': 0, 'Review': 2, 'Ready': 3, 'Collecting': 4, 'Planned': 5, 'Unclassified': 6}
    result.sort(key=lambda t: (0 if t['stage'] == 'Processing' else 1 if t['attention'] else ranks[t['stage']], t['target']))
    return {'as_of': now.isoformat(), 'observing_night': observing_night(now),
            'targets': result, 'plan': {'state': plan_state, 'date': plan.get('date') if plan else None,
                                      'content': plan.get('plan_json') if plan else None},
            'sources': {'captured': 'light_files.exposure_time',
                        'usable': 'light_files: planner usable-quality gates; unmeasured frames admitted',
                        'unmeasured': 'light_files: usable-eligible frames missing eccentricity, star_count or gradient_severity',
                        'integrated': 'stacking_runs.registered_frames × validated single exptime_mix_json',
                        'new_data': 'unknown: archive has no trusted complete input-set/ingestion adapter'}}
