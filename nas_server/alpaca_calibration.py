"""Evidence-bound, dark-only Alpaca calibration. No inference from legacy source.

All entry points take an explicit connection; importing this module never opens
production settings or a database. See docs/ALPACA_CALIBRATION.md for manifests.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

METHOD = 'nova-dark-median-v1'
DARK_TEMP_SPAN_C = 1.0
PROFILE = ('camera', 'readout', 'gain', 'offset', 'binning', 'shape', 'cfa')


class CalibrationRefused(ValueError):
    """A required proof or correction is absent; callers must terminate."""


class NoCompatibleDark(CalibrationRefused):
    """Known absent compatible master; never used for corrupt evidence."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def migrate(conn):
    # execute, not executescript: backfill and audit must share one transaction.
    conn.execute('''CREATE TABLE IF NOT EXISTS capture_proofs (
        file_path TEXT PRIMARY KEY, proof_json TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS capture_proof_audit (
        id INTEGER PRIMARY KEY, file_path TEXT NOT NULL, old_source TEXT,
        old_proof TEXT, new_source TEXT NOT NULL, new_proof TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL, rolled_back INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS alpaca_dark_masters (
        file_path TEXT PRIMARY KEY, proof_json TEXT NOT NULL)''')


def night(capture):
    try:
        stamp = datetime.fromisoformat(capture['observed_at'].replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('DATE-OBS needs an explicit UTC offset')
        local = stamp.astimezone(ZoneInfo(capture['timezone']))
        return (local - timedelta(hours=12)).date()
    except (KeyError, ValueError, TypeError) as exc:
        raise CalibrationRefused(f'Unknown observing night: {exc}') from exc


def validate_settings(capture):
    for key in PROFILE:
        if key not in capture or capture[key] is None or capture[key] == '':
            raise CalibrationRefused(f'Unknown compatibility setting: {key}')
    for key in ('exposure', 'gain', 'offset'):
        value = capture.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise CalibrationRefused(f'Invalid {key}')
    if capture['exposure'] <= 0:
        raise CalibrationRefused('Exposure must be positive')
    if capture['cfa'] not in ('RGGB', 'BGGR', 'GRBG', 'GBRG'):
        raise CalibrationRefused('Unknown CFA phase/orientation')
    for key in ('shape', 'binning'):
        value = capture[key]
        if not isinstance(value, list) or len(value) != 2 or any(type(v) is not int or v <= 0 for v in value):
            raise CalibrationRefused(f'Invalid {key}')
    if any(not isinstance(capture[k], str) or not capture[k].strip() for k in ('camera', 'readout')):
        raise CalibrationRefused('Camera/readout must name qualified profiles')
    temp = capture.get('temperature')
    if temp is not None and (isinstance(temp, bool) or not isinstance(temp, (int, float)) or not math.isfinite(temp)):
        raise CalibrationRefused('Invalid temperature')
    night(capture)


def compatible(light, dark):
    validate_settings(light)
    validate_settings(dark)
    if any(light[k] != dark[k] for k in PROFILE):
        return False
    if abs(light['exposure'] - dark['exposure']) > max(.05, .01 * light['exposure']):
        return False
    age = abs((night(light) - night(dark)).days)
    if age > 7:
        return False
    a, b = light.get('temperature'), dark.get('temperature')
    return age == 0 if a is None or b is None else abs(a - b) <= 3


def select_master(capture, masters):
    eligible = [m for m in masters if compatible(capture, m['settings'])]
    if not eligible:
        raise NoCompatibleDark('No compatible dark (exposure/profile/night/temperature)')
    def rank(master):
        dark = master['settings']
        a, b = capture.get('temperature'), dark.get('temperature')
        # Unknown temperatures retain same-night eligibility but rank after known deltas.
        delta = math.inf if a is None or b is None else abs(a - b)
        return delta, abs((night(capture) - night(dark)).days), master['sha256']

    return min(eligible, key=rank)


def validate_proof(proof, path):
    if proof.get('version') not in (1, 2) or proof.get('sha256') != digest(path):
        raise CalibrationRefused(f'Capture hash/version mismatch: {path}')
    if (not isinstance(proof.get('evidence'), list) or not proof['evidence']
            or any(not isinstance(e, str) or not e.strip() for e in proof['evidence'])
            or not isinstance(proof.get('capture_config'), dict) or not proof['capture_config']):
        raise CalibrationRefused('Explicit producer evidence and capture/driver configuration required')
    source, state = proof.get('source'), proof.get('state')
    if (source, state) not in (('nova_alpaca', 'raw'), ('seestar_app', 'firmware')):
        raise CalibrationRefused('Unsupported origin/state; already corrected D/DF is not raw')
    validate_settings(proof['settings'])
    if proof['version'] == 2:
        if proof.get('kind') not in ('light', 'dark', 'flat', 'flat_dark'):
            raise CalibrationRefused('Unknown v2 frame kind')
        # Optical validation is performed by the explicit flat entry points;
        # v2 raw light proofs also must agree with their hash-bound headers.
        validate_optical_proof(proof, path)


def apply_manifest(conn, entries):
    """Atomic evidence-only backfill/ingest. Caller commits; no folder/date inference.

    Entries require compare-and-swap previous source/proof, preventing stale
    manifests from overwriting newer provenance. Originals are read only.
    """
    migrate(conn)
    manifest_sha = hashlib.sha256(canonical(entries).encode()).hexdigest()
    prepared = []
    seen = set()
    for entry in entries:
        path = str(Path(entry['file_path']).resolve())
        if path in seen:
            raise CalibrationRefused('Duplicate manifest frame')
        seen.add(path)
        proof = entry['proof']
        validate_proof(proof, path)
        row = conn.execute('SELECT source FROM light_files WHERE file_path=?', (path,)).fetchone()
        previous = conn.execute('SELECT proof_json FROM capture_proofs WHERE file_path=?', (path,)).fetchone()
        old = previous[0] if previous else None
        if row is None or row[0] != entry['previous_source'] or old != entry['previous_proof']:
            raise CalibrationRefused(f'Stale manifest or unregistered frame: {path}')
        prepared.append((path, row[0], old, proof['source'], canonical(proof)))
    ids = []
    for path, old_source, old, source, proof in prepared:
        conn.execute('UPDATE light_files SET source=? WHERE file_path=?', (source, path))
        conn.execute('INSERT OR REPLACE INTO capture_proofs VALUES (?, ?)', (path, proof))
        cur = conn.execute('''INSERT INTO capture_proof_audit
            (file_path, old_source, old_proof, new_source, new_proof, manifest_sha256)
            VALUES (?, ?, ?, ?, ?, ?)''', (path, old_source, old, source, proof, manifest_sha))
        ids.append(cur.lastrowid)
    return ids


def rollback_manifest(conn, audit_ids):
    migrate(conn)
    # Validate the whole rollback before changing any row.
    prepared = []
    if len(audit_ids) != len(set(audit_ids)):
        raise CalibrationRefused('Duplicate rollback audit ID')
    for ident in audit_ids:
        row = conn.execute('''SELECT file_path, old_source, old_proof, new_source,
            new_proof, rolled_back FROM capture_proof_audit WHERE id=?''', (ident,)).fetchone()
        if row is None or row[5]:
            raise CalibrationRefused('Unknown/already rolled back audit')
        path, old_source, old, source, proof, _ = row
        current = conn.execute('SELECT source FROM light_files WHERE file_path=?', (path,)).fetchone()
        current_proof = conn.execute('SELECT proof_json FROM capture_proofs WHERE file_path=?', (path,)).fetchone()
        if current is None or current[0] != source or current_proof is None or current_proof[0] != proof:
            raise CalibrationRefused('Provenance changed since audit')
        if digest(path) != json.loads(proof)['sha256']:
            raise CalibrationRefused('Original bytes changed since audit')
        prepared.append((ident, path, old_source, old))
    for ident, path, old_source, old in prepared:
        conn.execute('UPDATE light_files SET source=? WHERE file_path=?', (old_source, path))
        conn.execute('DELETE FROM capture_proofs WHERE file_path=?', (path,))
        if old is not None:
            conn.execute('INSERT INTO capture_proofs VALUES (?, ?)', (path, old))
        conn.execute('UPDATE capture_proof_audit SET rolled_back=1 WHERE id=?', (ident,))


def raw_settings_match(proof, capture):
    """Bind acquisition settings plus only explicitly proven v2 optical extras."""
    settings = proof['settings']
    if not isinstance(settings, dict) or not isinstance(capture, dict):
        return False
    if canonical({key: capture[key] for key in settings}) != canonical(settings):
        return False
    extras = capture.keys() - settings.keys()
    if not extras:
        return True
    if proof.get('version') != 2 or extras - {'filter', 'focus_position'}:
        return False
    for key in extras:
        actual, expected = capture[key], proof[key]
        # The optical reader already treats IR and IRCUT as the same filter.
        if key == 'filter':
            actual = 'IR' if actual == 'IRCUT' else actual
            expected = 'IR' if expected == 'IRCUT' else expected
        if canonical(actual) != canonical(expected):
            return False
    return True


def read_cfa(path, capture, *, raw=True, expected_sha=None, proof=None):
    import numpy as np
    from astropy.io import fits
    snapshot = Path(path).read_bytes()
    snapshot_sha = hashlib.sha256(snapshot).hexdigest()
    if expected_sha is not None and snapshot_sha != expected_sha:
        raise CalibrationRefused(f'FITS snapshot hash changed: {path}')
    with fits.open(io.BytesIO(snapshot), memmap=False) as hdul:
        header = hdul[0].header.copy()
        data = np.asarray(hdul[0].data, dtype=np.float64)
    if header.get('CALSTAT', '').strip():
        raise CalibrationRefused(f'Already calibrated: {path}')
    if raw and proof is not None:
        try:
            if not isinstance(proof, dict):
                raise CalibrationRefused('Malformed raw capture proof')
            if expected_sha is None:
                expected_sha = proof.get('sha256')  # staged read derives the expected hash
            if (proof.get('sha256') != snapshot_sha or expected_sha != proof.get('sha256')
                    or proof.get('source') != 'nova_alpaca' or proof.get('state') != 'raw'
                    or not raw_settings_match(proof, capture)):
                raise CalibrationRefused('Raw capture proof/snapshot/settings mismatch')
            validate_proof(proof, path)
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise CalibrationRefused(f'Invalid raw capture proof: {path}') from exc
    if list(data.shape) != capture['shape'] or data.ndim != 2 or not np.isfinite(data).all():
        raise CalibrationRefused(f'Invalid/nonfinite CFA shape: {path}')
    backfill = proof.get('backfill') if raw and isinstance(proof, dict) else None
    waived = (isinstance(backfill, dict)
              and backfill.get('runner_emitted') is False
              and backfill.get('live_equivalent') is False
              and isinstance(backfill.get('waived_guarantees'), list)
              and 'ROWORDER header' in backfill['waived_guarantees'])
    orientation = header.get('ROWORDER') == 'TOP-DOWN' or ('ROWORDER' not in header and waived)
    if header.get('BAYERPAT') != capture['cfa'] or not orientation:
        raise CalibrationRefused(f'CFA phase/orientation not proven: {path}')
    for key, index in (('XBINNING', 0), ('YBINNING', 1)):
        if key in header and header[key] != capture['binning'][index]:
            raise CalibrationRefused(f'Header/profile conflict for {key}')
    if not raw and (header.get('BITPIX') != -32 or header.get('BUNIT') != 'ADU'):
        raise CalibrationRefused('Master must declare signed float32 ADU')
    if any(header.get(k, 0) != 0 for k in ('XBAYROFF', 'YBAYROFF')):
        raise CalibrationRefused('Unsupported CFA offset')
    if raw and (header.get('BITPIX') != 16 or header.get('BSCALE', 1) != 1 or header.get('BZERO') != 32768):
        raise CalibrationRefused('Slice one requires declared unsigned16 ADU acquisition')
    # Header evidence must agree when present; manifest supplies explicitly qualified
    # invariant device settings which the camera may omit from FITS.
    for key, name in (('EXPTIME', 'exposure'), ('GAIN', 'gain'), ('OFFSET', 'offset'), ('CCD-TEMP', 'temperature')):
        if key in header and header[key] != capture.get(name):
            raise CalibrationRefused(f'Header/profile conflict for {key}')
    if 'DATE-OBS' in header:
        stamp = dict(capture, observed_at=header['DATE-OBS'])
        # FITS DATE-OBS convention is UTC when no suffix is written.
        value = stamp['observed_at']
        if datetime.fromisoformat(value.replace('Z', '+00:00')).tzinfo is None:
            stamp['observed_at'] += '+00:00'
        if datetime.fromisoformat(stamp['observed_at'].replace('Z', '+00:00')) != datetime.fromisoformat(capture['observed_at'].replace('Z', '+00:00')):
            raise CalibrationRefused('DATE-OBS/profile conflict')
    return data, header


def build_master(conn, constituents, output):
    """Build a new immutable median dark, including bias exactly once.

    All constituents require explicit settings/hash/evidence; no flat, bias or
    flat-dark is accepted in slice one. The output path must not exist.
    """
    import numpy as np
    from astropy.io import fits
    if not constituents:
        raise CalibrationRefused('No dark constituents')
    capture = dict(constituents[0]['settings'])
    validate_settings(capture)
    arrays = []
    roworders = []
    for frame in constituents:
        if frame.get('kind') != 'dark' or not frame.get('evidence') or digest(frame['file_path']) != frame['sha256']:
            raise CalibrationRefused('Unproven dark constituent')
        validate_settings(frame['settings'])
        # Temperature alone may vary within the bounded construction span.
        if (any(frame['settings'].get(k) != capture.get(k) for k in (*PROFILE, 'exposure', 'timezone'))
                or night(frame['settings']) != night(capture)):
            raise CalibrationRefused('Mixed dark acquisition settings')
        constituent_proof = frame.get('proof')
        if constituent_proof is not None:
            try:
                validate_proof(constituent_proof, frame['file_path'])
                if (constituent_proof['sha256'] != frame['sha256']
                        or canonical(constituent_proof['settings']) != canonical(frame['settings'])
                        or constituent_proof['source'] != 'nova_alpaca' or constituent_proof['state'] != 'raw'):
                    raise CalibrationRefused('Dark constituent proof/manifest mismatch')
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise CalibrationRefused('Invalid dark constituent capture proof') from exc
        data, header = read_cfa(frame['file_path'], frame['settings'], expected_sha=frame['sha256'], proof=constituent_proof)
        arrays.append(data)
        roworders.append('header' if 'ROWORDER' in header else 'waived-backfill')
    temperatures = [f['settings'].get('temperature') for f in constituents]
    known = [t for t in temperatures if t is not None]
    if known and len(known) != len(temperatures):
        raise CalibrationRefused('Mixed known/unknown dark temperatures')
    temp_min, temp_max = (min(known), max(known)) if known else (None, None)
    if known and temp_max - temp_min > DARK_TEMP_SPAN_C:
        raise CalibrationRefused(f'Dark temperature span exceeds {DARK_TEMP_SPAN_C} C')
    capture['temperature'] = round(median(known), 3) if known else None
    data = np.median(np.stack(arrays), axis=0).astype(np.float32)
    if not np.isfinite(data).all():
        raise CalibrationRefused('Nonfinite master')
    header = fits.Header({'BAYERPAT': capture['cfa'], 'ROWORDER': 'TOP-DOWN', 'BUNIT': 'ADU', 'EXPTIME': capture['exposure']})
    fits.writeto(output, data, header, overwrite=False)
    proof = {'version': 1, 'method': METHOD, 'sha256': digest(output), 'file_path': str(Path(output).resolve()),
             'settings': capture, 'constituents': constituents, 'count': len(arrays),
             'roworder': 'waived-backfill' if 'waived-backfill' in roworders else 'header',
             'temperature_min': temp_min, 'temperature_max': temp_max, 'temperature_n': len(known),
             'temperature_aggregation': 'median', 'temperature_decimals': 3,
             'temperature_span_limit_c': DARK_TEMP_SPAN_C, 'validation': 'finite-shape-cfa-adu'}
    migrate(conn)
    conn.execute('INSERT INTO alpaca_dark_masters VALUES (?, ?)', (proof['file_path'], canonical(proof)))
    # Keep the existing calibration inventory usable without changing NINA's lookup.
    conn.execute('''INSERT INTO calibration_frames
        (file_path, frame_type, camera, exposure_time, gain, temp_c, is_master, valid)
        VALUES (?, 'dark', 'nova_alpaca_strict', ?, ?, ?, 1, 1)''', (proof['file_path'], capture['exposure'], capture['gain'], capture.get('temperature')))
    return proof


ALPACA_CREATOR_PREFIX = 'NOVA'   # NOVA Alpaca runners write CREATOR='NOVA via Seestar S50 ASCOM Alpaca'


def _fits_creator(path):
    """CREATOR from the primary header, or None. Unreadable headers raise (fail closed)."""
    from astropy.io import fits
    try:
        return fits.getheader(str(path)).get('CREATOR')
    except Exception as exc:
        raise CalibrationRefused(f'Unreadable contributor header: {path}') from exc


def prepare_population(conn, paths):
    """Preflight all selected targets/panels; legacy default is not evidence."""
    if len(paths) != len({str(p) for p in paths}):
        raise CalibrationRefused('Duplicate contributor paths')
    proofs, masters = {}, []
    populations = {}
    for path in paths:
        path = str(path)
        row = conn.execute('SELECT source, exposure_time FROM light_files WHERE file_path=?', (path,)).fetchone()
        if row is None:
            raise CalibrationRefused(f'Unregistered contributor: {path}')
        source, exposure = row
        # Do not change an exclusively NINA population's existing behaviour.
        populations.setdefault(source, []).append((path, exposure))
    if set(populations) == {'nina'}:
        return {'state': 'legacy_nina', 'required': 0, 'calibrated': 0, 'frames': {}}
    # Option A (Henry 2026-11-12): frames written by the Seestar app are calibrated on-device, as
    # they always were before #1344, so a proof-less app/NINA population keeps legacy behaviour.
    # Frames written by a NOVA Alpaca runner are raw and stay strict even when ingest mislabelled
    # them 'seestar_app': any such frame without a capture proof refuses (#1345 qualification).
    if set(populations) <= {'nina', 'seestar_app'} and not any(
            conn.execute('SELECT 1 FROM capture_proofs WHERE file_path=?', (str(p),)).fetchone()
            for p in paths):
        alpaca = [str(p) for p, _ in populations.get('seestar_app', [])
                  if str(_fits_creator(p) or '').startswith(ALPACA_CREATOR_PREFIX)]
        if alpaca:
            raise CalibrationRefused(
                f'Alpaca-written frame without capture proof ({len(alpaca)} of {len(paths)}): {alpaca[0]}')
        return {'state': 'legacy_app', 'required': 0, 'calibrated': 0, 'frames': {}}
    try:
        for path in paths:
            row = conn.execute('SELECT proof_json FROM capture_proofs WHERE file_path=?', (str(path),)).fetchone()
            if row is None:
                raise CalibrationRefused(f'Unknown contributor provenance: {path}')
            proof = json.loads(row[0])
            validate_proof(proof, path)
            if str(path) not in {p for p, _ in populations.get(proof['source'], [])}:
                raise CalibrationRefused('Source/proof mismatch')
            reported = next(e for p, e in populations[proof['source']] if p == str(path))
            if reported != proof['settings']['exposure']:
                raise CalibrationRefused('DB/proof exposure mismatch')
            proofs[str(path)] = proof
        states = {p['state'] for p in proofs.values()}
        if len(states) != 1:
            raise CalibrationRefused('Incompatible calibration populations')
        state = next(iter(states))
        if state == 'raw':
            masters = [json.loads(r[0]) for r in conn.execute('''SELECT m.proof_json
                FROM alpaca_dark_masters m JOIN calibration_frames c ON c.file_path=m.file_path
                WHERE c.valid=1 AND c.is_master=1 AND c.frame_type='dark'
                  AND c.camera='nova_alpaca_strict' ''')]
            for path, proof in proofs.items():
                _, header = read_cfa(path, proof['settings'], expected_sha=proof['sha256'], proof=proof)
                if header.get('IMAGETYP', 'Light') != 'Light' or proof.get('kind', 'light') != 'light':
                    raise CalibrationRefused('Non-light contributor')
                master = select_master(proof['settings'], masters)
                if master.get('method') != METHOD or master.get('validation') != 'finite-shape-cfa-adu' or not master.get('constituents'):
                    raise CalibrationRefused('Unvalidated master construction')
                if digest(master['file_path']) != master['sha256']:
                    raise CalibrationRefused('Master hash changed')
                read_cfa(master['file_path'], master['settings'], raw=False, expected_sha=master['sha256'])
                proof['master'] = master
        return {'state': 'D' if state == 'raw' else 'firmware', 'required': len(proofs) if state == 'raw' else 0,
                'calibrated': 0, 'frames': proofs}
    except NoCompatibleDark:
        raise
    except Exception as exc:
        counts = {s: {'count': len(items), 'integration_seconds': sum(e or 0 for _, e in items)} for s, items in populations.items()}
        raise CalibrationRefused(f'Calibration refused: {exc}; populations={canonical(counts)}') from exc


def calibrate_copies(indexed, plan, *, _offline_df=False):
    """Preflighted, signed float32 unit-ADU subtraction; originals stay immutable.

    Write all temporary outputs before replacing any copies. On any failure,
    remove all staged destinations so no retry can double-apply a partial run.
    """
    import numpy as np
    from astropy.io import fits
    if plan['state'] != 'D' and not (_offline_df and plan['state'] == 'DF'):
        return plan
    outputs, receipts = [], []
    try:
        if {str(src) for src, _ in indexed} != set(plan['frames']):
            raise CalibrationRefused('Staged population changed')
        originals = {Path(src).resolve() for src, _ in indexed}
        destinations = [Path(dest).resolve() for _, dest in indexed]
        if originals.intersection(destinations) or len(destinations) != len(set(destinations)):
            raise CalibrationRefused('Cannot calibrate an original or duplicate a destination')
        for src, dest in indexed:
            src, dest = Path(src), Path(dest)
            proof = plan['frames'][str(src)]
            validate_proof(proof, src)
            master = proof['master']
            if digest(master['file_path']) != master['sha256']:
                raise CalibrationRefused('Master changed after preflight')
            light, _ = read_cfa(src, proof['settings'], expected_sha=proof['sha256'], proof=proof)
            staged, header = read_cfa(dest, proof['settings'], proof=proof)
            if not np.array_equal(light, staged):
                raise CalibrationRefused('Staged pixels differ from original')
            dark, _ = read_cfa(master['file_path'], master['settings'], raw=False, expected_sha=master['sha256'])
            flat_receipt = {}
            if plan['state'] == 'DF':
                from . import alpaca_flats
                flat = proof['flat_master']
                entries, registry_sha = alpaca_flats.registry(flat['optical_registry'])
                if registry_sha != flat['optical_registry_sha256']:
                    raise CalibrationRefused('Optical registry changed after preflight')
                alpaca_flats.qualify_epoch(proof['settings'], flat['optical_epoch'], entries)
                result = alpaca_flats.correct(light, dark, alpaca_flats.load_master(flat, 'flat'))
                flat_receipt = {'flat_master': flat['file_path'], 'flat_sha256': flat['sha256'],
                                'optical_registry_sha256': registry_sha, 'optical_epoch': flat['optical_epoch']}
            else:
                result = ((light - dark) / 65535.0).astype(np.float32)
            if not np.isfinite(result).all():
                raise CalibrationRefused('Nonfinite corrected pixels')
            for key in ('BSCALE', 'BZERO'):
                header.pop(key, None)
            header['CALSTAT'] = plan['state']
            if flat_receipt:
                header['FLATSHA'] = flat_receipt['flat_sha256']
            header['BUNIT'] = 'adu/65535'
            header['CALMETH'] = METHOD
            header['ORIGSHA'] = proof['sha256']
            header['DARKSHA'] = master['sha256']
            tmp = dest.with_suffix('.calibrating')
            outputs.append((tmp, dest))
            fits.writeto(tmp, result, header, overwrite=False)
            receipts.append({'original': str(src), 'original_sha256': proof['sha256'], 'master': master['file_path'],
                             'master_sha256': master['sha256'], 'output_sha256': digest(tmp), 'method': METHOD,
                             **flat_receipt, 'roworder': 'header' if 'ROWORDER' in header else 'waived-backfill',
                             'settings': proof['settings'], 'state': plan['state'], 'negative_samples': int((result < 0).sum())})
        for tmp, dest in outputs:
            tmp.replace(dest)
    except Exception:
        for tmp, dest in outputs:
            tmp.unlink(missing_ok=True)
            dest.unlink(missing_ok=True)
        raise
    return {**plan, 'calibrated': len(receipts), 'receipts': receipts}


def signed_siril_script(template, work_dir):
    """Pin Siril intermediate storage independently of operator preferences."""
    template = Path(template)
    lines = template.read_text().splitlines()
    if any(line.strip().startswith('set16bits') for line in lines):
        raise CalibrationRefused('Unsigned Siril script cannot process signed calibration')
    position = next((i + 1 for i, line in enumerate(lines) if line.startswith('requires ')), 0)
    lines.insert(position, 'set32bits')
    output = Path(work_dir) / (template.stem + '_signed.ssf')
    output.write_text('\n'.join(lines) + '\n')
    return output


def validate_optical_proof(proof, path):
    from astropy.io import fits
    from .alpaca_flats import KINDS, filter_name, focus
    snapshot = Path(path).read_bytes()
    if hashlib.sha256(snapshot).hexdigest() != proof['sha256']:
        raise CalibrationRefused('Capture changed during optical validation')
    with fits.open(io.BytesIO(snapshot), memmap=False) as h:
        hdr = h[0].header
        if (KINDS.get(hdr.get('IMAGETYP')) != proof['kind']
                or filter_name(hdr.get('FILTER'), proof['kind']) != filter_name(proof.get('filter'), proof['kind'])
                or focus(hdr.get('FOCPOS')) != focus(proof.get('focus_position'))):
            raise CalibrationRefused('v2 proof/header conflict')
        if proof.get('filter') == 'NONE' and proof.get('wheel_position') != 'Dark':
            raise CalibrationRefused('NONE flat-dark requires measured Dark wheel position')
