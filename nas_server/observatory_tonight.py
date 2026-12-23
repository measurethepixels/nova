"""Read-only Planetarium facts. No planner execution or archive writes.

Proposal order: conflict, review, then reprocess by target name. Ties in run
history use finished_at then id. All projected hours use live usable baseline.
"""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import math
from pathlib import Path
import re

from nas_server.target_status import (SITE_TZ, observing_night, positive, readonly,
                                      timestamp, usable)


def proven_new(frames, final_stack):
    """Additional capture proof approved in #1501; does not alter new_data()."""
    finished = timestamp((final_stack or {}).get('finished_at'))
    if finished is None or frames is None:
        return {'frames': None, 'hours': None, 'newest_capture': None}
    count, seconds, newest = 0, 0., None
    for frame in frames:
        date = timestamp(frame.get('date'))
        match = re.search(r'_(\d{8}-\d{6})\.fits?$', str(frame.get('file_name', '')), re.I)
        try:
            embedded = timestamp(datetime.strptime(match[1], '%Y%m%d-%H%M%S')) if match else None
        except ValueError:
            embedded = None
        exposure = positive(frame.get('exposure_time'))
        if (date and embedded and abs((date-embedded).total_seconds()) <= 2
                and date > finished + timedelta(hours=24) and usable(frame) and exposure):
            count += 1
            seconds += exposure
            newest = max(newest, date) if newest else date
    return {'frames': count, 'hours': seconds/3600, 'newest_capture': newest.isoformat() if newest else None}


def slot_time(night, hhmm):
    try:
        h, m = map(int, hhmm.split(':'))
        if not 0 <= h <= 23 or not 0 <= m <= 59:
            return None
        dt = datetime.fromisoformat(night).replace(hour=h, minute=m, tzinfo=SITE_TZ)
        return dt + timedelta(days=h < 12)
    except (ValueError, TypeError, AttributeError):
        return None


def flat_reminder(rows, filter_name, now, days=7):
    dates = [timestamp(r.get('date')) for r in rows
             if r.get('frame_type') == 'flat' and r.get('valid') == 1 and r.get('filter') == filter_name]
    newest = max((d for d in dates if d and d <= now), default=None)
    return {'filter': filter_name, 'newest': newest.isoformat() if newest else None,
            'age_days': (now-newest).total_seconds()/86400 if newest else None,
            'threshold_days': days, 'suggest': bool(newest and now-newest >= timedelta(days=days))}


def project(alt, az, radius=220):
    r = (90-alt)/90*radius
    return [round(250-r*math.sin(math.radians(az)), 2),
            round(250-r*math.cos(math.radians(az)), 2)]


def horizon_polygon(horizon):
    """Closed annulus: outer horizon then reverse custom obstruction boundary."""
    import numpy as np
    pairs = sorted((float(a)%360, max(0., min(90., float(h)))) for a, h in horizon)
    if not pairs:
        return []
    azs, alts = zip(*pairs)
    grid = list(range(0, 361, 2))
    heights = np.interp(grid, azs, alts, period=360)
    return [project(0, a) for a in grid] + [project(float(h), a) for a, h in reversed(list(zip(grid, heights)))]


@lru_cache(maxsize=8)
def night_sky(night, lat, lon, elevation, horizon_json, targets_json):
    """Offline astropy, built-in ephemeris; one-minute event interpolation.

    Cache key includes night, site, horizon and target/window revisions. Cached
    facts contain samples, never a mutable 'now' marker. Refraction is disabled.
    """
    import numpy as np
    import astropy.units as u
    from astropy.coordinates import AltAz, EarthLocation, SkyCoord, get_body, get_sun, solar_system_ephemeris
    from astropy.time import Time
    from astropy.utils import iers
    with iers.conf.set_temp('auto_download', False), iers.conf.set_temp('auto_max_age', None), iers.conf.set_temp('iers_degraded_accuracy', 'warn'):
        start = datetime.fromisoformat(night).replace(hour=12, tzinfo=SITE_TZ)
        moments = [start+timedelta(minutes=i) for i in range(1441)]
        times = Time(moments)
        location = EarthLocation(lat=lat*u.deg, lon=lon*u.deg, height=elevation*u.m)
        frame = AltAz(obstime=times, location=location, pressure=0*u.hPa)
        with solar_system_ephemeris.set('builtin'):
            sun = get_sun(times)
            moon = get_body('moon', times, location)
        sa = sun.transform_to(frame).alt.deg
        ma = moon.transform_to(frame)
        def event(values, level, rising):
            for i in range(len(values)-1):
                a, b = float(values[i]), float(values[i+1])
                if (a < level <= b) if rising else (a > level >= b):
                    return (moments[i]+timedelta(seconds=60*(level-a)/(b-a))).isoformat()
            return None
        events = {'sunset': event(sa, -.833, False), 'civil_dusk': event(sa, -6, False),
                  'dark_start': event(sa, -18, False), 'dark_end': event(sa, -18, True),
                  'sunrise': event(sa, -.833, True), 'moonset': event(ma.alt.deg, 0, False),
                  'moonrise': event(ma.alt.deg, 0, True)}
        # Geocentric elongation gives the illuminated fraction to useful precision.
        elongation = sun[720].separation(get_body('moon', times[720]))
        illumination = (1-np.cos(elongation.radian))/2
        tracks = []
        sample = list(range(0, 1441, 10))
        for t in json.loads(targets_json):
            coord = SkyCoord(ra=t['ra']*u.deg, dec=t['dec']*u.deg)
            aa = coord.transform_to(frame[sample])
            points = []
            for idx, alt, az in zip(sample, aa.alt.deg, aa.az.deg):
                if alt >= 0:
                    points.append({'at': moments[idx].isoformat(), 'xy': project(float(alt), float(az)),
                                   'planned': bool(t['start'] and t['end'] and t['start'] <= moments[idx].isoformat() <= t['end'])})
                else:
                    points.append(None)
            tracks.append({'target': t['target'], 'points': points, 'color_index': t.get('color_index', len(tracks))})
        moon_points = [{'at': moments[i].isoformat(), 'xy': project(float(ma.alt.deg[i]), float(ma.az.deg[i]))}
                       for i in sample if ma.alt.deg[i] >= 0]
        return {'state': 'known', 'events': events, 'moon_illumination': float(illumination),
                'moon_points': moon_points, 'tracks': tracks,
                'horizon': horizon_polygon(json.loads(horizon_json)),
                'site': {'lat': lat, 'lon': lon, 'elevation_m': elevation},
                'source': 'astropy builtin ephemeris; offline IERS; settings observer_*; geometric horizon'}


def read_archive(path):
    with readonly(path) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        def rows(table):
            if table not in tables:
                return None
            fields = '*'
            if table == 'light_files':
                available = {r[1] for r in conn.execute('PRAGMA table_info(light_files)')}
                fields = ','.join(k for k in ('target','date','file_name','exposure_time','exclude','eccentricity','star_count','gradient_severity') if k in available)
            return [dict(r) for r in conn.execute('SELECT '+fields+' FROM '+table)]
        result = {t: rows(t) for t in ('targets', 'processing_runs', 'stacking_runs',
                                     'manual_reviews', 'calibration_frames')}
        result['light_files'] = None
        if 'light_files' in tables:
            columns = {r[1] for r in conn.execute('PRAGMA table_info(light_files)')}
            fields = ','.join('l.'+k for k in ('target','date','file_name','exposure_time','exclude','eccentricity','star_count','gradient_severity') if k in columns)
            # Read only potential proof candidates, not the entire frame archive.
            # The Python proof still validates date/name agreement and usable().
            finals = {}
            for r in result['processing_runs'] or []:
                if r.get('output_path') and r.get('dry_run') == 0 and r.get('success', 1) == 1 and timestamp(r.get('finished_at')):
                    old = finals.get(r['target'])
                    if old is None or (timestamp(r['finished_at']), r['id']) > (timestamp(old['finished_at']), old['id']):
                        finals[r['target']] = r
            bounds = []
            for name, final in finals.items():
                end = timestamp(final.get('started_at')) or timestamp(final['finished_at'])
                candidates = [r for r in result['stacking_runs'] or [] if r.get('target') == name
                              and r.get('success') == 1 and timestamp(r.get('finished_at'))
                              and timestamp(r['finished_at']) <= end]
                stack = max(candidates, key=lambda r: (timestamp(r['finished_at']), r['id']), default=None)
                if stack:
                    bounds.append((name, stack['finished_at'], final['finished_at']))
            result['light_files'] = []
            if bounds and {'target', 'date'} <= columns:
                values = ','.join('(?,?,?)' for _ in bounds)
                query = ('WITH bounds(target,stack_at,final_at) AS (VALUES '+values+') '
                         'SELECT '+fields+' FROM light_files l JOIN bounds b ON l.target=b.target '
                         'WHERE julianday(l.date)>julianday(b.stack_at)+1 AND julianday(l.date)>julianday(b.final_at)')
                result['light_files'] = [dict(r) for r in conn.execute(query, [v for bound in bounds for v in bound])]
        return result


def preview(run, library):
    if not run or not library or not run.get('output_path'):
        return None
    root = (Path(library)/run['target']/'_processed').resolve()
    directory = Path(run['output_path']).parent
    for name in ('final_preview.jpg', '22_final_preview.jpg', Path(run['output_path']).stem+'_preview.jpg'):
        path = directory/name
        try:
            relative = path.resolve().relative_to(root)
        except ValueError:
            continue
        if path.is_file():
            from urllib.parse import quote
            return '/image/'+quote(run['target'], safe='')+'/'+quote(str(relative), safe='/')
    return None


def tonight(data, archive, settings, now=None):
    """Single JSON model used by HTML and /observatory/tonight."""
    now = now or timestamp(data['as_of'])
    night = observing_night(now)
    targets = {t['target']: t for t in data['targets']}
    try:
        slots = json.loads(data['plan']['content'] or '[]') if data['plan']['date'] == night else []
    except (ValueError, TypeError):
        slots = []
    if not isinstance(slots, list):
        slots = []
    planned = []
    for slot in slots:
        if not isinstance(slot, dict) or not isinstance(slot.get('target'), str):
            continue
        t = targets.get(slot['target'], {})
        start, end = slot_time(night, slot.get('start_hhmm')), slot_time(night, slot.get('end_hhmm'))
        h = positive(slot.get('planned_h'))
        if h is None and start and end and end > start:
            h = (end-start).total_seconds()/3600
        live = t.get('usable_hours')
        goal = t.get('goal', {}).get('hours')
        stored = slot.get('usable_hours')
        if type(stored) not in (float, int) or not math.isfinite(stored) or stored < 0:
            stored = None
        planned.append({'target': slot['target'], 'start': start.isoformat() if start else None,
                        'end': end.isoformat() if end else None, 'usable_hours': live, 'planned_hours': h,
                        'baseline': 'live usable', 'stored_hours': stored,
                        'disagreement': stored is not None and live is not None and abs(stored-live) > .05,
                        'registered_hours': t.get('integrated_hours'), 'goal_hours': goal})
    # Keep the whole-night plan for reference, but only add unelapsed hours
    # to the live baseline. Prorate planned_h over an in-progress window.
    # Missing/invalid timing cannot prove how much remains.
    for s in planned:
        s['window_hours'] = s['planned_hours']
        start, end = timestamp(s['start']), timestamp(s['end'])
        if start and end and end > start:
            fraction = max(0., min(1., (end-now).total_seconds()/(end-start).total_seconds()))
            s['window_remaining_hours'] = (s['window_hours']*fraction if s['window_hours'] is not None
                                           else 0. if fraction == 0 else None)
        else:
            s['window_remaining_hours'] = None
    for s in planned:
        windows = [w for w in planned if w['target'] == s['target']]
        total = sum(w['window_hours'] for w in windows) if all(w['window_hours'] is not None for w in windows) else None
        s['planned_hours'] = total
        remaining = sum(w['window_remaining_hours'] for w in windows) if all(w['window_remaining_hours'] is not None for w in windows) else None
        s['remaining_hours'] = remaining
        s['projected_hours'] = s['usable_hours']+remaining if s['usable_hours'] is not None and remaining is not None else None
        s['projected_finish'] = s['projected_hours'] is not None and s['goal_hours'] is not None and s['projected_hours'] >= s['goal_hours']
    planned.sort(key=lambda s: (s['start'] or '9999', s['target']))
    next_slot = next((s for s in planned if s['end'] and timestamp(s['end']) > now), None)
    coords = {t['target']: t for t in archive.get('targets') or []}
    sky_targets = []
    target_order = list(dict.fromkeys(s['target'] for s in planned))
    for s in planned:
        color_index = target_order.index(s['target'])
        t = coords.get(s['target'], {})
        if isinstance(t.get('ra'), (int, float)) and isinstance(t.get('dec'), (int, float)):
            sky_targets.append({k: s[k] for k in ('target', 'start', 'end')} | {'ra': t['ra'], 'dec': t['dec'], 'color_index': color_index})
    site = [settings.get(k) for k in ('observer_lat', 'observer_lon', 'observer_elevation_m')]
    sky = {'state': 'unknown', 'events': {}, 'source': 'observer site settings unavailable'}
    if all(isinstance(v, (float, int)) and math.isfinite(v) for v in site):
        try:
            sky = night_sky(night, *site, json.dumps(settings.get('observer_horizon', [])), json.dumps(sky_targets))
        except ImportError:
            sky = {'state': 'unknown', 'events': {}, 'source': 'astropy unavailable'}
    events = sky['events']
    steps = []
    def step(at, title, why, source):
        steps.append({'at': at, 'title': title, 'why': why, 'source': source})
    for key, title in [('sunset', 'Sunset'), ('dark_start', 'Astronomical darkness')]:
        if events.get(key):
            step(events[key], title, 'Computed from the Sun; check the sky yourself.', sky['source'])
    if planned:
        at = (timestamp(planned[0]['start'])-timedelta(minutes=10)).isoformat() if planned[0]['start'] else None
        step(at, 'Dew heater, then focus', 'Heater on before focusing and before the first target. Live temperature and dew point unavailable.', 'reminder rule; no live environment source')
    for s in planned:
        step(s['start'], s['target'], 'Observe until '+(timestamp(s['end']).astimezone(SITE_TZ).strftime('%H:%M') if s['end'] else 'unknown')+'. Verify actual hours after capture.', 'planner_runs.plan_json')
    filter_name = settings.get('observatory_filter') or None
    days = positive(settings.get('observatory_flats_max_age_days')) or 7
    flats = flat_reminder(archive.get('calibration_frames') or [], filter_name, now, days)
    if flats['suggest']:
        step(events.get('sunrise'), 'Dawn sky flats suggested', f"Newest {filter_name} flats: {flats['newest']}. Check before capture.", 'calibration_frames.date/filter/valid')
    steps.sort(key=lambda s: (timestamp(s['at']) or datetime.max.replace(tzinfo=timezone.utc), s['title']))
    suggested_stacks = set()
    for s in planned:
        if s['projected_finish'] and s['target'] not in suggested_stacks:
            suggested_stacks.add(s['target'])
            step(None, 'Tomorrow: consider stacking '+s['target'], 'Projected goal reached if this plan runs. Verify actual hours first.', 'live usable + remaining planned hours vs folio goal')
    finals = [r for r in archive.get('processing_runs') or [] if r.get('output_path') and r.get('dry_run') == 0
              and r.get('success', 1) == 1 and timestamp(r.get('finished_at'))]
    finals.sort(key=lambda r: (timestamp(r['finished_at']), r['id']), reverse=True)
    from nas_server.report_grade import packet as report_packet
    from nas_server.target_status import object_json
    recent = []
    for run in finals:
        if now-timedelta(hours=24) <= timestamp(run['finished_at']) <= now:
            previous = next((r for r in finals if r['target'] == run['target'] and
                             (timestamp(r['finished_at']), r['id']) < (timestamp(run['finished_at']), run['id'])), None)
            packet = report_packet(run)
            score = packet.get('overall') if packet else object_json(run.get('final_scores')).get('overall')
            if type(score) not in (float, int) or not math.isfinite(score):
                score = None
            recent.append({'target': run['target'], 'id': run['id'], 'at': run['finished_at'],
                           'score': score, 'score_source': 'processing_runs.report_grade.overall' if packet else 'processing_runs.final_scores.overall (legacy)', 'preview': preview(run, settings.get('seestar_library_path')),
                           'previous': {'id': previous['id'], 'at': previous['finished_at'], 'preview': preview(previous, settings.get('seestar_library_path'))} if previous else None})
    recent_stacks = [r for r in archive.get('stacking_runs') or [] if timestamp(r.get('finished_at')) and
                     now-timedelta(hours=24) <= timestamp(r['finished_at']) <= now]
    pending = None if archive.get('manual_reviews') is None else sum(r.get('status') == 'pending' for r in archive['manual_reviews'])
    proposals = []
    conflict = settings.get('observatory_scope_note') or None
    if conflict:
        proposals.append({'kind': 'Scope conflict', 'target': '', 'text': str(conflict), 'href': '/worklist', 'label': 'Inspect worklist'})
    if recent or pending:
        proposals.append({'kind': 'Review', 'target': '', 'text': f"{len(recent)} new finals in the last 24 h; pending manual reviews: {pending if pending is not None else 'unknown'}. Compare with the previous final below.", 'href': '/review', 'label': 'Open review'})
    by_target = {}
    for f in archive.get('light_files') or []:
        by_target.setdefault(f.get('target'), []).append(f)
    proofs = {}
    for name, t in sorted(targets.items()):
        # The final is processing output; its producing stack must be established,
        # not the most recent unrelated stack. The final's start bounds that stack.
        final = t.get('final')
        final_row = next((r for r in archive.get('processing_runs') or [] if final and r.get('id') == final['id']), final or {})
        boundary = timestamp(final_row.get('started_at'))
        if boundary is None:
            # Legacy processing rows lack start; finished_at is the approved bound.
            boundary = timestamp((final or {}).get('finished_at'))
        stacks = [r for r in archive.get('stacking_runs') or [] if r.get('target') == name and r.get('success') == 1
                  and timestamp(r.get('finished_at')) and boundary and timestamp(r['finished_at']) <= boundary]
        stack = max(stacks, key=lambda r: (timestamp(r['finished_at']), r['id']), default=None)
        eligible_frames = [f for f in by_target.get(name, []) if timestamp(f.get('date')) and final and timestamp(f['date']) > timestamp(final['finished_at'])]
        proof = proven_new(eligible_frames if archive.get('light_files') is not None else None, stack) if final else {'frames': None, 'hours': None, 'newest_capture': None}
        proofs[name] = proof
        if (proof['frames'] and t.get('usable_hours') is not None and t['goal']['hours'] is not None
                and t['usable_hours'] >= t['goal']['hours'] and not t.get('is_mosaic')):
            from urllib.parse import quote
            proposals.append({'kind': 'Reprocess', 'target': name,
                              'text': f"{proof['frames']} frames ({proof['hours']:.1f} h) captured after the {final['finished_at'][:10]} final. Confirm before queueing.",
                              'href': '/target/'+quote(name, safe=''), 'label': 'Open target · confirm before queueing'})
    groups = []
    planned_names = {s['target'] for s in planned}
    for s in steps:
        local_at = timestamp(s['at'])
        phase = ('Tomorrow' if s['title'].startswith('Tomorrow:') else
                 ('Evening targets' if local_at and local_at.astimezone(SITE_TZ).hour >= 12 else 'After midnight') if s['title'] in planned_names else
                 'Dawn' if 'flats' in s['title'] else 'Prepare and watch the sky')
        if not groups or groups[-1]['title'] != phase:
            groups.append({'title': phase, 'steps': []})
        groups[-1]['steps'].append(s)
    captured = [t.get('captured_hours') for t in targets.values()]
    total = sum(captured) if captured and all(v is not None for v in captured) else None
    messier = len({r['target'] for r in finals if re.fullmatch(r'M\s*(?:[1-9]|[1-9]\d|10\d|110)', r['target'])})
    local = now.astimezone(SITE_TZ)
    greeting = 'Good morning' if local.hour < 12 else 'Good afternoon' if local.hour < 18 else 'Good evening'
    return {**data, 'greeting': greeting+', Jeff', 'tonight': planned, 'next': next_slot,
            'sky': sky, 'steps': steps, 'step_groups': groups, 'flats': flats, 'proposals': proposals[:3], 'conflict': conflict,
            'recent': recent, 'recent_stacks': [{k:r.get(k) for k in ('id','target','finished_at','success')} for r in recent_stacks], 'pending_reviews': pending,
            'proven_new': proofs, 'captured_total_hours': total, 'messier_finals': messier if archive.get('processing_runs') is not None else None,
            'page_sources': {'hours': 'slice 1 snapshot: light_files usable estimate; integrated() registration proof',
                             'plan': 'planner_runs.plan_json; site-local noon-to-noon observing night',
                             'proven_new': 'light_files.date + filename ±2 s; >24 h after final stack; usable()',
                             'recent': 'processing_runs.finished_at/output_path/report_grade; stacking_runs.finished_at'}}
