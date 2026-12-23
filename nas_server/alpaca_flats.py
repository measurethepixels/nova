"""Offline slice-two calibration. No engine or production entry point calls this.

Manifests and the optical registry are explicit evidence, never inferred from paths.
"""
from __future__ import annotations

import ast
import copy
import hashlib
import io
import json
import math
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from . import alpaca_calibration as darks

Refused = darks.CalibrationRefused
METHOD = 'nova-flat-median-v1'
KINDS = {'Light': 'light', 'Dark': 'dark', 'Flat': 'flat', 'FlatDark': 'flat_dark'}


def filter_name(value, kind=None):
    if value == 'NONE' and kind == 'flat_dark':
        return value
    if value not in ('IR', 'IRCUT', 'LP'):
        raise Refused('Unknown filter')
    return 'IR' if value == 'IRCUT' else value


def focus(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise Refused('Unknown/nonfinite focus')
    return value


def utc(value):
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.utcoffset() is None or stamp.utcoffset().total_seconds() != 0:
            raise ValueError('explicit UTC required')
        return stamp
    except (ValueError, TypeError, AttributeError) as exc:
        raise Refused('Invalid UTC epoch time') from exc


def registry(path):
    try:
        snapshot = Path(path).read_bytes()
        entries = json.loads(snapshot)
        if not isinstance(entries, list):
            raise Refused('Epoch registry must be a list')
        seen = set()
        for e in entries:
            if not isinstance(e, dict) or not all(e.get(k) for k in ('id', 'camera', 'start', 'declared_by', 'evidence')):
                raise Refused('Incomplete optical epoch')
            if e['id'] in seen:
                raise Refused('Duplicate optical epoch')
            seen.add(e['id'])
            start = utc(e['start'])
            if e.get('end') and utc(e['end']) <= start:
                raise Refused('Invalid optical epoch interval')
        # Overlapping declarations could hide a known optical change.
        for i, a in enumerate(entries):
            for b in entries[i+1:]:
                if a['camera'] == b['camera'] and (not a.get('end') or utc(b['start']) < utc(a['end'])) and (not b.get('end') or utc(a['start']) < utc(b['end'])):
                    raise Refused('Overlapping optical epochs')
        return entries, hashlib.sha256(snapshot).hexdigest()
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise Refused(f'Invalid/missing optical registry: {exc}') from exc


def qualify_epoch(capture, epoch_id, entries):
    selected = [e for e in entries if e['id'] == epoch_id and e['camera'] == capture['camera']]
    if len(selected) != 1:
        raise Refused('Unknown optical epoch/device')
    e = selected[0]
    stamp = utc(capture['observed_at'])
    if stamp < utc(e['start']) or (e.get('end') and stamp >= utc(e['end'])):
        raise Refused('Frame outside optical epoch')


def optical_frame(frame, kind, *, legacy_runner_bound=False):
    """Validate exact capture bytes and hash-bound header against manifest metadata."""
    proof = frame['proof']
    path = frame['file_path']
    darks.validate_proof(proof, path)
    if proof['source'] != 'nova_alpaca' or proof['state'] != 'raw':
        raise Refused('Flat path requires raw Alpaca acquisition')
    s = frame['settings']
    if any(s.get(k) != proof['settings'].get(k) for k in (*darks.PROFILE, 'exposure', 'temperature', 'observed_at', 'timezone')):
        raise Refused('Manifest/capture settings conflict')
    read_settings = s
    if proof['version'] == 1 and legacy_runner_bound:
        # The original v1 proof stays intact. Optical extras are checked below
        # against the hash-bound header and independently bound runner records.
        if s.keys() - proof['settings'].keys() - {'filter', 'focus_position'}:
            raise Refused('Unproven legacy settings')
        read_settings = {k: v for k, v in s.items() if k in proof['settings']}
    data, header = darks.read_cfa(path, read_settings, expected_sha=proof['sha256'], proof=proof)
    if 'DATE-OBS' not in header:
        raise Refused('DATE-OBS header required')
    if frame.get('kind') != kind or KINDS.get(header.get('IMAGETYP')) != kind:
        raise Refused('Explicit frame kind mismatch')
    if header.get('CCD-TEMP') != s.get('temperature') or 'CCD-TEMP' not in header:
        raise Refused('Temperature header required')
    if filter_name(header.get('FILTER'), kind) != filter_name(s.get('filter'), kind) or focus(header.get('FOCPOS')) != focus(s.get('focus_position')):
        raise Refused('Optical header/manifest conflict')
    if proof['version'] == 2:
        if (proof.get('kind') != kind or filter_name(proof.get('filter'), kind) != filter_name(s['filter'], kind)
                or focus(proof.get('focus_position')) != s['focus_position']):
            raise Refused('v2 proof/header conflict')
    if s['filter'] == 'NONE' and proof['version'] == 1 and not legacy_runner_bound:
        raise Refused('NONE flat-dark requires independently bound wheel evidence')
    # read_cfa qualifies TOP-DOWN and Bayer offsets; reject unqualified flip keys.
    if any(header.get(k, False) not in (False, 0) for k in ('FLIPX', 'FLIPY', 'XFLIP', 'YFLIP')):
        raise Refused('Unsupported CFA flip')
    return data


def normalise(data):
    import numpy as np
    out = np.array(data, dtype=np.float64, copy=True)
    if not np.isfinite(out).all() or (out <= 0).any():
        raise Refused('Nonfinite/nonpositive flat support')
    for y in range(2):
        for x in range(2):
            phase = out[y::2, x::2]
            if not phase.size:
                raise Refused('Empty CFA phase')
            phase /= np.median(phase)
    validate_support(out)
    return out


def validate_support(data):
    import numpy as np
    bad = ~np.isfinite(data) | (data < .5)
    if bad.any():
        raise Refused(f'Invalid flat support: count={int(bad.sum())}, minimum={float(np.min(data))}')


def load_master(master, kind):
    import numpy as np
    from astropy.io import fits
    if master.get('kind') != kind or master.get('method') != METHOD or not master.get('constituents'):
        raise Refused('Unvalidated flat master')
    snapshot = Path(master['file_path']).read_bytes()
    if hashlib.sha256(snapshot).hexdigest() != master['sha256']:
        raise Refused('Flat master hash changed')
    with fits.open(io.BytesIO(snapshot), memmap=False) as h:
        data = np.asarray(h[0].data, dtype=np.float64)
        hdr = h[0].header
        if (hdr.get('BITPIX') != -32 or hdr.get('BAYERPAT') != master['settings']['cfa']
                or hdr.get('ROWORDER') != 'TOP-DOWN' or hdr.get('BUNIT') != ('relative' if kind == 'flat' else 'ADU')
                or list(data.shape) != master['settings']['shape'] or not np.isfinite(data).all()):
            raise Refused('Invalid flat master FITS')
    if kind == 'flat':
        validate_support(data)
    return data


def independent_flat_dark(master):
    # Construction records are checked against the DB before build uses a master.
    # A bare NONE setting is never evidence of a blocked wheel.
    constituents = master.get('constituents', [])
    linked = {link['frame_sha256'] for link in master.get('runner_frame_links', [])}
    return bool(constituents) and all(
        c.get('kind') == 'flat_dark' and c['settings'].get('filter') == 'NONE'
        and ((c['proof']['version'] == 2 and c['proof'].get('kind') == 'flat_dark'
              and c['proof'].get('filter') == 'NONE' and c['proof'].get('wheel_position') == 'Dark')
             or (c['proof']['version'] == 1 and c['proof']['sha256'] in linked))
        for c in constituents)


def select_flat_dark(capture, masters):
    filter_name(capture['filter'])
    focus(capture['focus_position'])
    eligible = [m for m in masters if m.get('kind') == 'flat_dark' and darks.compatible(capture, m['settings'])
                and ((filter_name(m['settings']['filter'], 'flat_dark') == 'NONE'
                      and independent_flat_dark(m))
                     or (m['settings']['filter'] != 'NONE'
                         and filter_name(capture['filter']) == filter_name(m['settings']['filter'])
                         and focus(capture['focus_position']) == focus(m['settings']['focus_position'])))]
    if not eligible:
        raise Refused('No exact-tolerance flat-dark; no scaling or dropping frames')
    return min(eligible, key=lambda m: (abs((darks.night(capture)-darks.night(m['settings'])).days), m['sha256']))


def construction_master(conn, supplied, kind):
    """Do not trust caller-edited acquisition metadata, even with a valid hash."""
    try:
        path = str(Path(supplied['file_path']).resolve())
        row = conn.execute('SELECT proof_json FROM alpaca_flat_masters WHERE file_path=?', (path,)).fetchone()
        if row is None:
            raise Refused('Flat-dark has no construction record')
        stored = json.loads(row[0])
        if (stored.get('kind') != kind or stored.get('sha256') != supplied.get('sha256')
                or darks.canonical(stored) != darks.canonical(supplied)):
            raise Refused('Flat-dark construction proof mismatch')
        return stored
    except (sqlite3.Error, OSError, KeyError, TypeError, ValueError) as exc:
        raise Refused('Invalid/missing flat-dark construction record') from exc


def runner_time(value):
    # The sky-flat runner records FITS DATE-OBS (UTC without a suffix).
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return utc(value + '+00:00' if stamp.tzinfo is None else value)


def legacy_optics(frame):
    return frame['proof']['version'] == 1 and (
        bool({'filter', 'focus_position'} - frame['proof']['settings'].keys())
        or frame['settings'].get('filter') == 'NONE')


def runner_evidence(manifest, frames, kind='flat'):
    """Bind each frame once to an identity-bearing summary row and kept log event.

    Legacy completion-time/exposure-only rows cannot identify a FITS capture.
    They refuse rather than borrowing another frame's kept status.
    """
    try:
        log_bytes = Path(manifest['runner_log']).read_bytes()
        summary_bytes = Path(manifest['runner_summary']).read_bytes()
        summary = json.loads(summary_bytes)
        events = []
        for line_number, line in enumerate(log_bytes.decode('utf-8').splitlines()):
            match = re.search(r"\b(IRCUT|IR|LP|NONE)\s+(\{.*\})\s+kept\s+\d+\s*$", line)
            if match:
                # numpy scalar repr in historical logs is allowed only for the
                # diagnostic sun altitude; no arbitrary expression is evaluated.
                literal = re.sub(r"('sun': )np\.float64\((-?\d+(?:\.\d+)?)\)", r"\1\2", match.group(2))
                event = ast.literal_eval(literal)
                if not isinstance(event, dict):
                    raise Refused('Malformed runner kept event')
                events.append((line_number, filter_name(match.group(1), 'flat_dark'), event))
        used_rows, used_events, used_hashes, links = set(), set(), set(), []
        for frame in frames:
            capture = frame['settings']
            if focus(summary['focus']) != focus(capture['focus_position']):
                raise Refused('Runner/header focus conflict')
            identity = frame['proof']['sha256']
            if identity in used_hashes:
                raise Refused('Runner kept identity reused by constituents')
            filt = filter_name(capture['filter'], kind)
            matches = [(alias, index, record)
                       for alias, group in summary['filters'].items() if filter_name(alias, 'flat_dark') == filt
                       for index, record in enumerate(group.get('frames', []))
                       if record.get('sha256') == identity]
            if len(matches) != 1:
                raise Refused('Flat requires a unique identity-bearing runner record')
            alias, index, record = matches[0]
            row_id = (alias, index)
            if (row_id in used_rows or record['exp'] != capture['exposure']
                    or runner_time(record['observed_at']) != utc(capture['observed_at'])):
                raise Refused('Runner identity/settings conflict or reused record')
            kept = [(line_number, event) for line_number, event_filter, event in events
                    if event_filter == filt and event.get('t') == record['t']
                    and event.get('exp') == record['exp']
                    and ('sha256' not in event or event['sha256'] == identity)
                    and ('observed_at' not in event or runner_time(event['observed_at']) == utc(capture['observed_at']))]
            if len(kept) != 1 or kept[0][0] in used_events:
                raise Refused('Missing, ambiguous or reused runner kept event')
            if legacy_optics(frame):
                # Require independently recorded settled optics and explicit kind.
                # A kept row inferred from a FITS header cannot supply these.
                for evidence in (record, kept[0][1]):
                    if (evidence.get('kind') != kind or evidence.get('settled') is not True
                            or filter_name(evidence.get('filter'), kind) != filt
                            or (filt == 'NONE' and evidence.get('wheel_position') != 'Dark')
                            or focus(evidence.get('focus_position')) != focus(capture['focus_position'])
                            or evidence.get('sha256') != identity
                            or runner_time(evidence.get('observed_at')) != utc(capture['observed_at'])):
                        raise Refused('Unproven legacy settled optical state')
            used_rows.add(row_id); used_events.add(kept[0][0]); used_hashes.add(identity)
            links.append({'frame_sha256': identity, 'observed_at': capture['observed_at'],
                          'summary_filter': alias, 'summary_index': index,
                          'log_line': kept[0][0], 'record_time': record['t']})
        return {'runner_log_sha256': hashlib.sha256(log_bytes).hexdigest(),
                'runner_summary_sha256': hashlib.sha256(summary_bytes).hexdigest(),
                'runner_frame_links': links}
    except (OSError, KeyError, TypeError, ValueError, SyntaxError, AttributeError) as exc:
        raise Refused(f'Invalid/missing runner evidence: {exc}') from exc


def build(conn, manifest, output, kind):
    import numpy as np
    from astropy.io import fits
    if kind not in ('flat', 'flat_dark'):
        raise Refused('Unknown master kind')
    frames = manifest['constituents']
    if not frames or len({f['file_path'] for f in frames}) != len(frames):
        raise Refused('Empty/duplicate constituents')
    entries, registry_sha = registry(manifest['optical_registry'])
    epoch_id = manifest['optical_epoch']
    runner = runner_evidence(manifest, frames, kind) if kind == 'flat' or any(legacy_optics(f) for f in frames) else {}
    # Bind every supplied proof before its metadata can influence selection.
    masters = [construction_master(conn, m, 'flat_dark') for m in manifest['flat_darks']] if kind == 'flat' else []
    arrays, links = [], []
    capture = copy.deepcopy(frames[0]['settings'])
    temps = []
    for f in frames:
        s = f['settings']
        darks.validate_settings(s)
        qualify_epoch(s, epoch_id, entries)
        if (any(s.get(k) != capture.get(k) for k in (*darks.PROFILE, 'timezone'))
                or filter_name(s.get('filter'), kind) != filter_name(capture.get('filter'), kind)
                or focus(s.get('focus_position')) != focus(capture.get('focus_position'))
                or darks.night(s) != darks.night(capture)):
            raise Refused('Mixed flat acquisition settings')
        legacy = legacy_optics(f)
        if legacy and (epoch_id != 's50-epoch-1' or utc(s['observed_at']) < utc('2026-11-26T00:00:00Z')):
            raise Refused('Legacy optical qualification outside approved epoch')
        data = optical_frame(f, kind, legacy_runner_bound=legacy)
        temps.append(s['temperature'])
        if kind == 'flat_dark':
            if s['exposure'] != capture['exposure']:
                raise Refused('Mixed flat-dark exposure')
        else:
            m = select_flat_dark(s, masters)
            if m.get('optical_epoch') != epoch_id or m.get('optical_registry_sha256') != registry_sha:
                raise Refused('Flat-dark optical epoch/registry conflict')
            data = normalise(data - load_master(m, 'flat_dark'))
            links.append({'flat_sha256': f['proof']['sha256'], 'flat_dark': m})
        arrays.append(data)
    known = [t for t in temps if t is not None]
    if known and (len(known) != len(temps) or max(known)-min(known) > darks.DARK_TEMP_SPAN_C):
        raise Refused('Mixed/excessive flat temperature span')
    capture['temperature'] = round(float(np.median(known)), 3) if known else None
    data = np.median(np.stack(arrays), axis=0)
    if kind == 'flat':
        data = normalise(data)
    data = data.astype(np.float32)
    if kind == 'flat':
        validate_support(data)
    proof = dict(**runner, version=1, method=METHOD, kind=kind, settings=capture, constituents=frames,
                 flat_dark_links=links, optical_epoch=epoch_id, optical_registry_sha256=registry_sha,
                 optical_registry=str(Path(manifest['optical_registry']).resolve()), count=len(frames))
    header = fits.Header({'BAYERPAT': capture['cfa'], 'ROWORDER': 'TOP-DOWN',
                          'BUNIT': 'relative' if kind == 'flat' else 'ADU'})
    fits.writeto(output, data, header, overwrite=False)
    proof.update(file_path=str(Path(output).resolve()), sha256=darks.digest(output))
    conn.execute('CREATE TABLE IF NOT EXISTS alpaca_flat_masters (file_path TEXT PRIMARY KEY, proof_json TEXT NOT NULL)')
    conn.execute('INSERT INTO alpaca_flat_masters VALUES (?, ?)', (proof['file_path'], darks.canonical(proof)))
    return proof


# Fixed before any historical-session scores were computed (#1541).
STABILITY_RMS_LIMIT = .01
STABILITY_DUST_LIMIT = .02
STABILITY_WINDOW = 16


def compare_session_masters(first, second):
    """Offline pairwise stability evidence; both masters must be qualified."""
    import numpy as np

    a, b = first['settings'], second['settings']
    if (first['optical_epoch'] != second['optical_epoch']
            or first['optical_registry_sha256'] != second['optical_registry_sha256']
            or any(a[k] != b[k] for k in darks.PROFILE)
            or filter_name(a['filter']) != filter_name(b['filter'])
            or darks.night(a) == darks.night(b)):
        raise Refused('Stability comparison requires distinct compatible sessions of one filter')
    ratio = load_master(first, 'flat') / load_master(second, 'flat')
    dust = 0.
    for y in range(2):
        for x in range(2):
            phase = ratio[y::2, x::2]
            if min(phase.shape) < STABILITY_WINDOW:
                raise Refused('Insufficient support for dust residual window')
            phase /= np.median(phase)
            residual = phase - 1.
            # Integral image gives every overlapping window without materializing
            # the full array of 16x16 windows.
            integral = np.pad(residual, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
            w = STABILITY_WINDOW
            means = (integral[w:, w:] - integral[:-w, w:]
                     - integral[w:, :-w] + integral[:-w, :-w]) / (w * w)
            dust = max(dust, float(np.max(np.abs(means))))
    rms = float(np.sqrt(np.mean((ratio - 1.) ** 2)))
    return dict(filter=filter_name(a['filter']), first_sha256=first['sha256'],
                second_sha256=second['sha256'], rms=rms, dust_residual=dust,
                rms_limit=STABILITY_RMS_LIMIT, dust_limit=STABILITY_DUST_LIMIT,
                dust_window=STABILITY_WINDOW,
                passed=rms <= STABILITY_RMS_LIMIT and dust <= STABILITY_DUST_LIMIT)


def select_flat(frame, masters, registry_path, epoch_id):
    s = frame['settings']
    optical_frame(frame, 'light')
    entries, sha = registry(registry_path)
    qualify_epoch(s, epoch_id, entries)
    eligible = []
    for m in masters:
        t = m['settings']
        if (m.get('kind') != 'flat' or m.get('optical_epoch') != epoch_id
                or m.get('optical_registry_sha256') != sha):
            continue
        qualify_epoch(t, epoch_id, entries)
        if (all(s[k] == t[k] for k in darks.PROFILE)
                and filter_name(s['filter']) == filter_name(t['filter'])
                and abs(focus(s['focus_position'])-focus(t['focus_position'])) <= 20
                and abs((darks.night(s)-darks.night(t)).days) <= 7):
            load_master(m, 'flat')
            eligible.append(m)
    if not eligible:
        raise Refused('No compatible flat')
    return min(eligible, key=lambda m: (abs((darks.night(s)-darks.night(m['settings'])).days), m['sha256']))


def prepare(plan, frames, masters, registry_path, epoch_id):
    """Explicit offline DF preflight; D fallback is population-wide with reasons."""
    result = copy.deepcopy(plan)
    if plan['state'] != 'D' or set(frames) != set(plan['frames']):
        raise Refused('DF requires the complete preflighted D population')
    selected, reasons = {}, {}
    for path, frame in frames.items():
        original_proof = {k: v for k, v in plan['frames'][path].items() if k != 'master'}
        if frame['proof'] != original_proof or str(frame['file_path']) != path:
            raise Refused('DF population/proof changed')
        try:
            selected[path] = select_flat(frame, masters, registry_path, epoch_id)
        except (Refused, OSError, KeyError, TypeError, ValueError) as exc:
            reasons[path] = str(exc)
    if reasons:
        result['flat_refusals'] = reasons
        return result
    result['state'] = 'DF'
    for path, master in selected.items():
        result['frames'][path]['flat_master'] = master
    return result


def correct(light, dark, flat):
    """Same signed float32 scaling as D; no clipping, interpolation or substitution."""
    import numpy as np
    validate_support(flat)
    result = ((light - dark) / flat / 65535.0).astype(np.float32)
    if not np.isfinite(result).all():
        raise Refused('Nonfinite corrected pixels')
    return result


def calibrate_copies(indexed, plan):
    """Explicit offline staging only; production stacker does not select DF."""
    return darks.calibrate_copies(indexed, plan, _offline_df=True)
