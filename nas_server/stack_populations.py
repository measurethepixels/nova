"""Read-only, evidence-bound selection of one calibration population per filter.

The legacy app/NINA combination remains one legacy population. An exclusively
NINA legacy group retains legacy_nina. Proven firmware is never merged with
proof-less legacy; different valid dark masters do not split the raw group.
"""
import copy
import hashlib
import json
import math

from . import alpaca_calibration as cal

POPULATIONS = {'legacy_app', 'legacy_nina', 'raw', 'firmware'}


def validate_population(value):
    if value is not None and value not in POPULATIONS:
        raise cal.CalibrationRefused(f'Unknown or empty calibration population: {value!r}')
    return value


def _hash(value):
    return hashlib.sha256(cal.canonical(value).encode()).hexdigest()


def select_population(conn, paths, requested=None):
    """Validate every candidate before ranking; known absences alone are exclusions.

    Caller supplies one eligible filter population with finite-positive exposure.
    No database, library, proof, or calibration-master writes are performed.
    """
    validate_population(requested)
    paths = sorted(str(p) for p in paths)
    if not paths or len(paths) != len(set(paths)):
        raise cal.CalibrationRefused('Empty or duplicate contributor paths')
    groups, excluded, snapshots = {}, [], {}
    all_raw = True
    for path in paths:
        row = conn.execute('SELECT source, exposure_time FROM light_files WHERE file_path=?', (path,)).fetchone()
        if row is None:
            raise cal.CalibrationRefused(f'Unregistered contributor: {path}')
        source, exposure = row
        if isinstance(exposure, bool) or not isinstance(exposure, (int, float)) or not math.isfinite(exposure) or exposure <= 0:
            raise cal.CalibrationRefused(f'Invalid integration exposure: {path}')
        proof_row = conn.execute('SELECT proof_json FROM capture_proofs WHERE file_path=?', (path,)).fetchone()
        creator = str(cal._fits_creator(path) or '')  # unreadable is always fatal
        snapshot = {'source': source, 'exposure': exposure, 'proof_json': proof_row[0] if proof_row else None,
                    'sha256': cal.digest(path)}
        snapshots[path] = snapshot
        if not proof_row:
            all_raw = False
            if source == 'nova_alpaca' or creator.startswith(cal.ALPACA_CREATOR_PREFIX):
                excluded.append({'path': path, 'reason': 'Alpaca-written frame without capture proof'})
                continue
            if source not in ('seestar_app', 'nina'):
                raise cal.CalibrationRefused(f'Unknown contributor provenance: {path}')
            name = 'legacy'
            plan = None
        else:
            # Validate proof/hash/source/header before allowing a missing master to
            # be an exclusion. No broad exception handler may convert corruption.
            proof = json.loads(proof_row[0])
            cal.validate_proof(proof, path)
            all_raw = all_raw and proof['state'] == 'raw'
            if source != proof['source'] or exposure != proof['settings']['exposure']:
                raise cal.CalibrationRefused(f'Source/proof or exposure mismatch: {path}')
            try:
                plan = cal.prepare_population(conn, [path])
            except cal.NoCompatibleDark as exc:
                excluded.append({'path': path, 'reason': str(exc)})
                continue
            name = 'raw' if plan['state'] == 'D' else 'firmware'
        group = groups.setdefault(name, {'paths': [], 'integration_seconds': 0.0, 'plans': []})
        group['paths'].append(path)
        group['integration_seconds'] += exposure
        if not math.isfinite(group['integration_seconds']):
            raise cal.CalibrationRefused('Nonfinite total integration')
        group['plans'].append(plan)
    if all_raw and excluded:
        # An already single raw population must retain its existing refusal,
        # rather than silently becoming a smaller raw-only request (#1510).
        cal.prepare_population(conn, paths)
        raise cal.CalibrationRefused('Raw population eligibility changed during preflight')
    if 'legacy' in groups:
        group = groups.pop('legacy')
        name = 'legacy_nina' if all(snapshots[p]['source'] == 'nina' for p in group['paths']) else 'legacy_app'
        # Preserve the old combined app/NINA preparation and all its refusals.
        group['plans'] = [cal.prepare_population(conn, group['paths'])]
        groups[name] = group
    if not groups:
        raise cal.CalibrationRefused(f'No admissible calibration population; excluded={cal.canonical(excluded)}')
    if requested is not None and requested not in groups:
        raise cal.CalibrationRefused(f'Empty requested calibration population {requested!r}; no fallback')
    name = requested if requested is not None else min(groups, key=lambda k: (-groups[k]['integration_seconds'], k))
    selected = groups[name]
    plans = selected['plans']
    prepared = {'state': plans[0]['state'], 'required': sum(p['required'] for p in plans),
                'calibrated': 0, 'frames': {path: proof for p in plans for path, proof in p['frames'].items()}}
    report = {'population': name, 'requested': requested,
              'rule': 'maximum eligible integration; lexical name breaks ties',
              'populations': {n: {'frames': len(g['paths']), 'integration_seconds': g['integration_seconds'],
                                  'paths': g['paths'], 'selected': n == name,
                                  'reason': 'selected' if n == name else ('not_requested' if requested is not None else 'lower_integration_or_name_tie_break')} for n, g in sorted(groups.items())},
              'excluded_frames': len(excluded), 'exclusions': excluded}
    return {'paths': selected['paths'], 'report': report, 'calibration': prepared,
            'snapshots': {p: snapshots[p] for p in selected['paths']}}


def freeze_selection(selection, choice):
    """Retain only post-cap paths/evidence while keeping the full exclusion report."""
    paths = selection['paths']
    if not set(paths) <= set(choice['paths']):
        raise cal.CalibrationRefused('Cap broadened calibration selection')
    prepared = copy.deepcopy(choice['calibration'])
    prepared['frames'] = {p: v for p, v in prepared['frames'].items() if p in paths}
    prepared['required'] = len(paths) if prepared['state'] == 'D' else 0
    snapshots = {p: choice['snapshots'][p] for p in paths}
    report = copy.deepcopy(choice['report'])
    report.update(selected_frames=len(paths), selected_integration_seconds=selection['integration_seconds'],
                  capped_paths=sorted(set(choice['paths']) - set(paths)))
    frozen = {'calibration': prepared, 'snapshots': snapshots}
    return {**selection, 'population_selection': report, 'calibration_hash': _hash(frozen),
            '_calibration_evidence': frozen}


def verify_selection(conn, selection):
    """Never rerank/fallback during execution or retries: verify the frozen choice."""
    if '_calibration_evidence' not in selection:
        raise cal.CalibrationRefused('Missing frozen calibration evidence; repeat preflight')
    frozen = selection['_calibration_evidence']
    if _hash(frozen) != selection['calibration_hash'] or set(frozen['snapshots']) != set(selection['paths']):
        raise cal.CalibrationRefused('Frozen calibration selection changed')
    for path, expected in frozen['snapshots'].items():
        row = conn.execute('SELECT source, exposure_time FROM light_files WHERE file_path=?', (path,)).fetchone()
        proof = conn.execute('SELECT proof_json FROM capture_proofs WHERE file_path=?', (path,)).fetchone()
        if row is None or {'source': row[0], 'exposure': row[1], 'proof_json': proof[0] if proof else None,
                           'sha256': cal.digest(path)} != expected:
            raise cal.CalibrationRefused(f'Contributor evidence changed after preflight: {path}')
    actual = cal.prepare_population(conn, selection['paths'])
    if actual != frozen['calibration']:
        raise cal.CalibrationRefused('Calibration/master evidence changed after preflight')
    return actual


def public_selection(selection):
    return {k: v for k, v in selection.items() if not k.startswith('_')}
