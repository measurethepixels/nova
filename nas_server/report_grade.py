"""Delivered-artifact reporting only. Never feed this packet to control policy."""
from __future__ import annotations

import hashlib
import html
import json
import math
from pathlib import Path

WEIGHTS = {'stretch_quality': .35, 'color_balance': .20, 'noise': .15, 'star_roundness': .15}
AXES = (*WEIGHTS, 'gradient', 'dynamic_range', 'detail_level')


def artifact_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def build(artifact_sha256, *, stretch=None, analysis=None, visual=None, reason='not measured on final'):
    """Use fresh raw measurements only; no legacy score dictionary is accepted."""
    identity_ok = isinstance(artifact_sha256, str) and len(artifact_sha256) == 64 and all(c in "0123456789abcdef" for c in artifact_sha256)
    st, ia = (stretch or {}, analysis or {}) if identity_ok else ({}, {})
    if not identity_ok: visual = None
    def item(value=None, source='physics_nl', why=reason):
        return {'value': value, 'status': 'available' if value is not None else 'unavailable',
                'source': source, 'stage': 'delivered_final', 'artifact_sha256': artifact_sha256,
                'reason': '' if value is not None else why}
    dims = {k: item() for k in AXES}
    def clip(v): return round(max(1., min(10., v)), 1)
    sky_keys = ('bg_level', 'bg_low_val', 'bg_high_val')
    sky_ok = all(finite(st.get(k)) for k in sky_keys) and st['bg_low_val'] <= st['bg_high_val']
    distance = max(st['bg_low_val']-st['bg_level'], st['bg_level']-st['bg_high_val'], 0.) if sky_ok else None
    required = ('p99', 'p99_lo_threshold', 'bg_noise')
    if sky_ok and all(finite(st.get(k)) for k in required) and st['bg_noise'] >= 0:
        dims['stretch_quality'] = item(clip(10-distance*60-max(0., st['p99_lo_threshold']-st['p99'])*25
                                                 -max(0., st['p99']-.99)*40-st['bg_noise']*22))
    snr = (ia.get('noise') or {}).get('snr')
    green = (ia.get('color') or {}).get('green_excess')
    fwhm = (ia.get('psf') or {}).get('fwhm_median')
    if finite(snr) and snr >= 0: dims['noise'] = item(clip(snr*1.2+3.))
    if finite(green): dims['color_balance'] = item(clip(10.-abs(green)*600))
    if finite(fwhm) and fwhm > 0: dims['star_roundness'] = item(clip(12.-fwhm*1.3))
    for key in ('dynamic_range', 'detail_level'):
        dims[key] = item(source='step-physics', why='not measured on final; inherited step scores are not final evidence')
    dims['gradient'] = item(why='not measured on final; sky placement is not a fitted spatial gradient')
    available = {k: w for k, w in WEIGHTS.items() if dims[k]['value'] is not None}
    mass = sum(available.values()); coverage = mass/sum(WEIGHTS.values())
    normalized = {k: w/mass for k, w in available.items()} if mass else {}
    enough = all(k in available for k in ('stretch_quality', 'noise')) and coverage >= .70
    overall = round(sum(dims[k]['value']*w for k, w in normalized.items()), 1) if enough else None
    visual_block = {'status': 'unavailable', 'dimensions': {}, 'reason': 'no hash-bound visual assessment of delivered artifact'}
    if visual and visual.get('artifact_sha256') == artifact_sha256:
        values = {k: item(v, 'visual_eval') for k, v in (visual.get('scores') or {}).items()
                  if k in (*AXES, 'overall') and finite(v) and 1 <= v <= 10}
        if values:
            visual_block = {'status': 'available', 'dimensions': values, 'reason': '',
                            'artifact_sha256': artifact_sha256, 'source': 'visual_eval'}
    return {'schema_version': 1, 'artifact_sha256': artifact_sha256, 'stage': 'delivered_final',
            'status': 'available' if enough else 'insufficient_evidence', 'overall': overall,
            'dimensions': dims, 'nominal_weights': dict(WEIGHTS), 'overall_contributors': normalized,
            'coverage': coverage, 'minimum_coverage': .70, 'required_contributors': ['stretch_quality', 'noise'],
            'diagnostics': {'sky_placement': item(clip(8.5-distance*30) if sky_ok else None)},
            'visual': visual_block, 'scale': 'report-physics-nl/1; separate from legacy control and visual scales'}


def observe(path, *, stretch_reader, analyzer, visual=None):
    """Read delivered pixels; a changing/unreadable artifact never gets a grade."""
    before = artifact_hash(path)
    try: st = stretch_reader(path)
    except Exception: st = None
    try: ia = analyzer(str(path))
    except Exception: ia = None
    after = artifact_hash(path)
    if before != after:
        return build(after, reason='artifact changed during measurement')
    return build(after, stretch=st, analysis=ia, visual=visual)


def packet(record):
    value = record.get('report_grade')
    if value is None or value == '':
        return None
    if isinstance(value, str):
        try: value = json.loads(value)
        except (ValueError, TypeError): value = None
    try:
        valid = (isinstance(value, dict) and value.get('schema_version') == 1
            and value['status'] in ('available', 'insufficient_evidence')
            and (value['overall'] is None or finite(value['overall']))
            and finite(value['coverage']) and 0 <= value['coverage'] <= 1.00000001
            and set(value['dimensions']) == set(AXES)
            and all(isinstance(d, dict) and (d['value'] is None or finite(d['value']))
                    and isinstance(d['reason'], str) for d in value['dimensions'].values())
            and value['visual']['status'] in ('available', 'unavailable'))
    except (KeyError, TypeError, AttributeError):
        valid = False
    return value if valid else build(None, reason='report packet invalid; not measured on final')


def display_scores(record):
    if (record.get('final_scores') or {}).get('processing_refusal'):
        return {}
    grade = packet(record)
    if grade:
        return {'overall': grade.get('overall'), **{k: v.get('value') for k, v in grade['dimensions'].items()}}
    return record.get('final_scores') or {}


def text(record):
    refusal = (record.get('final_scores') or {}).get('processing_refusal')
    if refusal:
        return 'Automatic pipeline refused: ' + refusal['reason_code'] + '; upstream acquisition/stack metrics remain valid; Studio review required'
    grade = packet(record)
    if not grade:
        return 'Legacy grade: ' + str((record.get('final_scores') or {}).get('overall', 'unavailable'))
    overall = grade.get('overall')
    lines = ['Final report grade: ' + (f'{overall:.1f}/10' if finite(overall) else 'insufficient evidence'),
             f"Evidence coverage: {grade['coverage']:.0%}"]
    for key, value in grade['dimensions'].items():
        label = key.replace('_', ' ')
        lines.append(f"{label}: {value['value']}/10" if value['value'] is not None else f"{label}: {value['reason']}")
    if grade['visual']['status'] == 'available':
        lines.append('Separate visual assessment (not averaged with physics): ' + ', '.join(
            f"{k.replace('_', ' ')}={v['value']}/10" for k, v in grade['visual']['dimensions'].items()))
    return '\n'.join(lines)


def render(record):
    return '<div class="report-grade" style="white-space:pre-line">'+html.escape(text(record))+'</div>'
