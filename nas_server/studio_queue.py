"""Durable refusal handoff using the existing suggestions worklist.

One open target/reason-class item survives workflow changes; immutable attempts
retain each workflow version and evidence receipt. No image processing runs here.
"""
import html
import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)
CALIBRATION = 'lp_color_calibration_unavailable'


def calibration_outcome(methods):
    """Evaluate all permitted methods, without confusing engine errors with refusal."""
    if any(m.get('ok') and m.get('publication_eligible') is True for m in methods):
        return 'accepted'
    if methods and all(m.get('outcome') == 'refused' for m in methods):
        return 'refused'
    return 'failed'


def focus(reason):
    if reason == CALIBRATION:
        return 'hand calibration, e.g. SPCC with a manual star-count review, or PixInsight interactive'
    return 'custom stretch / finishing' if any(s in reason for s in ('display', 'stretch', 'offset')) else 'inspect refusal evidence and choose custom Studio tools'


def detail(evidence):
    stars = evidence.get('n_stars')
    if isinstance(stars, int) and stars < 100:
        return f'SPCC {stars} stars < 100'
    return str(evidence.get('fallback_reason') or evidence.get('error') or evidence.get('reason') or 'see run.log')


def telegram_line(target, reason, evidence):
    label = 'colour calibration refused' if reason == CALIBRATION else f'processing refused: {reason}'
    return f'⛔ {html.escape(target)}: {html.escape(label)} ({html.escape(detail(evidence))}) → Studio queue'


def record_refusal(target, reason, attempt):
    from nas_server.database import get_conn
    key = 'studio:' + json.dumps([target, reason], separators=(',', ':'))
    with get_conn() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT id,code_snippet FROM agent_suggestions WHERE dedup_key=? AND resolved=0', (key,)).fetchone()
        packet = json.loads(row['code_snippet']) if row else {'target': target, 'reason': reason, 'attempts': [], 'notified': False}
        if not any(a['run_dir'] == attempt['run_dir'] for a in packet['attempts']):
            packet['attempts'].append(attempt)
        else:
            packet['attempts'] = [attempt if a['run_dir'] == attempt['run_dir'] else a for a in packet['attempts']]
        packet['latest'] = attempt
        description = f'studio: {target} — {reason}: {detail(attempt.get("evidence", {}))}. Focus: {focus(reason)}'
        values = (description, attempt['run_dir'], json.dumps(packet, default=str))
        if row:
            conn.execute('UPDATE agent_suggestions SET description=?,file_hint=?,code_snippet=? WHERE id=?', (*values, row['id']))
            return row['id'], False
        cur = conn.execute('INSERT INTO agent_suggestions(description,file_hint,code_snippet,source,dedup_key) VALUES(?,?,?,\'studio\',?)', (*values, key))
        return cur.lastrowid, True


def resolve_for_final(target, accepted_at, final_ref):
    """Only a final newer than the latest refusal resolves an open handoff."""
    from nas_server.database import get_conn
    with get_conn() as conn:
        for row in conn.execute("SELECT id,code_snippet FROM agent_suggestions WHERE source='studio' AND resolved=0").fetchall():
            packet = json.loads(row['code_snippet'])
            if packet['target'] != target or accepted_at <= packet['latest']['started_at']:
                continue
            packet['resolution'] = {'accepted_at': accepted_at, 'final': final_ref}
            conn.execute('UPDATE agent_suggestions SET resolved=1,code_snippet=? WHERE id=?', (json.dumps(packet), row['id']))


def send_daily_summary(send):
    """Retry unsent new-item lines daily. Notification failure never loses the queue."""
    from nas_server.database import get_conn
    with get_conn() as conn:
        rows = conn.execute("SELECT id,code_snippet FROM agent_suggestions WHERE source='studio' AND resolved=0").fetchall()
    for row in rows:
        packet = json.loads(row['code_snippet'])
        if packet.get('notified'):
            continue
        try:
            sent = send(telegram_line(packet['target'], packet['reason'], packet['latest'].get('evidence', {})))
            if sent is False:
                raise RuntimeError('Telegram send returned false')
        except Exception:
            log.exception('Studio summary notification failed for item %s', row['id'])
            continue
        # Re-read under a write lock so a concurrent attempt update is retained.
        with get_conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            current = conn.execute('SELECT code_snippet FROM agent_suggestions WHERE id=?', (row['id'],)).fetchone()
            latest = json.loads(current[0]); latest['notified'] = True
            conn.execute('UPDATE agent_suggestions SET code_snippet=? WHERE id=?', (json.dumps(latest), row['id']))


def finish_refusal(*, target, reason, run_dir, workflow, started_at, elapsed_s,
                   steps, initial_scores, eligibility, evidence=None, input_path=None,
                   dry_run=False, experiment_run_id=None):
    """Persist the run and evidence before any best-effort notification."""
    from nas_server.database import save_processing_run
    from nas_server.publication_eligibility import KEY
    from nas_server.workflow_version import workflow_version
    root = Path(run_dir)
    status_code = 'COLOR_CALIBRATION_REFUSED' if reason == CALIBRATION else 'PROCESSING_REFUSED'
    scores = {KEY: eligibility, 'processing_refusal': {'status': 'refused', 'reason_code': reason, 'code': status_code}}
    packet = dict(target=target, workflow=workflow, started_at=started_at,
                  elapsed_s=elapsed_s, workflow_version=workflow_version(),
                  status='refused', reason_code=reason, terminal_code=status_code,
                  step_records=steps, initial_scores=initial_scores, final_scores=scores,
                  publication_eligibility=eligibility, run_dir=str(root),
                  studio_input=str(input_path) if input_path else None, evidence=evidence or {})
    result = dict(ok=False, target=target, status='refused', reason_code=reason,
                  terminal_code=status_code, error=reason, run_dir=str(root),
                  publication_eligibility=eligibility, final_scores=scores)
    if dry_run:
        return result
    root.mkdir(parents=True, exist_ok=True)
    (root/'run.log').write_text(json.dumps(packet, indent=2, default=str), encoding='utf-8')
    run_id = save_processing_run(target=target, workflow=workflow, started_at=started_at,
        elapsed_s=elapsed_s, steps=steps, initial_scores=initial_scores, final_scores=scores,
        critical_eval=None, output_path=None, workflow_version=workflow_version(),
        run_dir=str(root), experiment_run_id=experiment_run_id)
    packet['run_id'] = run_id
    (root/'run.log').write_text(json.dumps(packet, indent=2, default=str), encoding='utf-8')
    record_refusal(target, reason, {**packet, 'evidence_path': str(root/'run.log')})
    result['run_id'] = run_id
    return result
