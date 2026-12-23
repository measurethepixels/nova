"""Revision-5, run-owned intake publication. Importing performs no I/O.

CLI defaults to read-only planning; mutation requires explicit apply/resume/recover.
Fault hooks deliberately run on both sides of durable effects for crash testing.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from . import alpaca_calibration as cal
from . import library_scan_guard as scans


class Refused(ValueError):
    pass


def migrate(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS ingest_runs (
        run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
        manifest_json TEXT NOT NULL, state TEXT NOT NULL, intents_ready INTEGER NOT NULL DEFAULT 0, quarantine_root TEXT NOT NULL)''')
    if 'intents_ready' not in {r[1] for r in conn.execute('PRAGMA table_info(ingest_runs)')}:
        conn.execute('ALTER TABLE ingest_runs ADD COLUMN intents_ready INTEGER NOT NULL DEFAULT 0')
    if 'quarantine_root' not in {r[1] for r in conn.execute('PRAGMA table_info(ingest_runs)')}:
        conn.execute("ALTER TABLE ingest_runs ADD COLUMN quarantine_root TEXT NOT NULL DEFAULT ''")
    conn.execute('''CREATE TABLE IF NOT EXISTS ingest_intents (
        run_id TEXT NOT NULL, file_path TEXT NOT NULL, ownership TEXT NOT NULL,
        state TEXT NOT NULL, baseline_json TEXT NOT NULL, entry_json TEXT NOT NULL,
        audit_ids TEXT NOT NULL DEFAULT '[]', recovery_json TEXT,
        PRIMARY KEY(run_id,file_path))''')


def sha_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def checked(path):
    p = Path(path)
    if p.is_symlink():
        raise Refused('Symlink refused: ' + str(p))
    return p


def file_sha(path):
    return cal.digest(checked(path))


def exists(path):
    return os.path.lexists(path)


def durable_mkdir(path):
    path=Path(path)
    if path.is_dir():return
    durable_mkdir(path.parent)
    path.mkdir()
    scans.fsync_dir(path.parent)


def rows(conn, query, values=()):
    cur = conn.execute(query, values)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


@contextmanager
def transaction(conn):
    if conn.in_transaction:
        raise Refused('Ingest requires an idle caller connection')
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def masters(conn):
    result = []
    for r in conn.execute('''SELECT m.proof_json FROM alpaca_dark_masters m
            JOIN calibration_frames c ON c.file_path=m.file_path
            WHERE c.valid=1 AND c.is_master=1 AND c.frame_type='dark'
              AND c.camera='nova_alpaca_strict' '''):
        m = json.loads(r[0])
        if m.get('method') != cal.METHOD or m.get('validation') != 'finite-shape-cfa-adu' or not m.get('constituents'):
            raise Refused('Unvalidated master construction')
        result.append(m)
    return result


def coverage(conn, proof):
    m = cal.select_master(proof['settings'], masters(conn))
    if file_sha(m['file_path']) != m['sha256']:
        raise Refused('Master hash changed')
    return {'file_path': m['file_path'], 'sha256': m['sha256']}


def plan(conn, intake, library, nights):
    """Enumerate only explicitly named nights. No mkdir/lock/DDL/report writes."""
    from astropy.io import fits
    intake, library = Path(intake).resolve(strict=True), Path(library).resolve(strict=True)
    entries, refused, skipped, seen = [], [], [], set()
    night_paths = sorted({str(Path(n).resolve(strict=True)) for n in nights})
    inventory = {}
    for night_name in night_paths:
        night = checked(night_name)
        if not night.is_relative_to(intake) or night == intake:
            raise Refused('Night outside intake root')
        for p in sorted(night.iterdir()):
            if p.suffix.lower() not in ('.fit', '.fits'):
                continue
            if not p.name.startswith('Light_') or 'cloudy' in p.name.lower():
                skipped.append({'source': str(p), 'reason': 'not an in-scope light'})
                continue
            try:
                checked(p)
                match = re.fullmatch(r'Light_(.+)_\d+(?:\.\d+)?s_(IRCUT|LP|IR)_.+\.(?:fit|fits)', p.name, re.I)
                if not match:
                    raise Refused('Unrecognised light name')
                target = match[1]
                folder = library / target / (target + '_sub')
                if not folder.resolve().is_relative_to(library) or not folder.is_dir() or folder.is_symlink():
                    raise Refused('No unambiguous existing target subfolder')
                side = checked(str(p) + '.capture.json')
                raw = side.read_bytes()
                proof = json.loads(raw)
                cal.validate_proof(proof, p)
                if proof['source'] != 'nova_alpaca' or proof['state'] != 'raw' or proof.get('kind', 'light') != 'light':
                    raise Refused('Not raw Alpaca light proof')
                snapshot = p.read_bytes()
                if sha_bytes(snapshot) != proof['sha256']:
                    raise Refused('Planning FITS snapshot changed')
                header = fits.getheader(io.BytesIO(snapshot))
                if header.get('OBJECT') != target or header.get('IMAGETYP', 'Light') != 'Light':
                    raise Refused('OBJECT/name or light kind conflict')
                if header.get('EXPTIME') != proof['settings']['exposure']:
                    raise Refused('Header/proof exposure conflict')
                metadata = {'date': header.get('DATE-OBS', proof['settings']['observed_at']),
                            'exposure': header['EXPTIME'], 'ra': header.get('RA'), 'dec': header.get('DEC'),
                            'filter': header.get('FILTER', match[2])}
                dest = str(folder / p.name)
                if proof['sha256'] in seen:
                    raise Refused('Duplicate intake content')
                seen.add(proof['sha256'])
                if target not in inventory:
                    paths = [r[0] for r in conn.execute('SELECT file_path FROM light_files WHERE target=?', (target,))]
                    inventory[target] = {str(q): file_sha(q) for q in map(Path, paths)
                        if q.resolve().is_relative_to(folder.resolve())}
                if any(h == proof['sha256'] and q != dest for q, h in inventory[target].items()):
                    raise Refused('Duplicate registered library content')
                side_dest = dest + '.capture.json'
                light_rows = rows(conn,'SELECT source,target FROM light_files WHERE file_path=?',(dest,))
                proof_rows = rows(conn,'SELECT proof_json FROM capture_proofs WHERE file_path=?',(dest,))
                audits = conn.execute('SELECT COUNT(*) FROM capture_proof_audit WHERE file_path=? AND rolled_back=0',(dest,)).fetchone()[0]
                decision = 'copy'
                if exists(dest) or exists(side_dest) or light_rows or proof_rows or audits:
                    if (not exists(dest) or not exists(side_dest) or file_sha(dest) != proof['sha256']
                            or file_sha(side_dest) != sha_bytes(raw) or len(light_rows) != 1
                            or light_rows[0] != {'source':'nova_alpaca','target':target}
                            or len(proof_rows) != 1 or not audits
                            or cal.canonical(json.loads(proof_rows[0]['proof_json'])) != cal.canonical(proof)):
                        raise Refused('Existing destination is not identical proven borrowed content')
                    decision = 'borrowed'
                entries.append({'source': str(p), 'source_sha256': proof['sha256'],
                    'sidecar_sha256': sha_bytes(raw), 'proof_sha256': sha_bytes(cal.canonical(proof).encode()),
                    'proof': proof, 'dest': dest, 'target': target, 'night': str(night),
                    'metadata': metadata, 'master': coverage(conn, proof), 'decision': decision})
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                refused.append({'source': str(p), 'reason': str(exc)})
    return {'version': 5, 'intake': str(intake), 'library': str(library), 'nights': night_paths,
            'entries': entries, 'refused': refused, 'skipped': skipped,
            'counts': {'matched': len(entries), 'refused': len(refused), 'skipped': len(skipped)},
            'per_night': {n:{'matched':sum(e['night']==n for e in entries),
                             'refused':sum(str(Path(e['source']).parent)==n for e in refused),
                             'skipped':sum(str(Path(e['source']).parent)==n for e in skipped)} for n in night_paths}}


class Ingest:
    def __init__(self, conn, intake, library, quarantine, register, delete_rows, hook=None):
        self.conn = conn
        self.intake, self.library = Path(intake).resolve(strict=True), Path(library).resolve(strict=True)
        self.quarantine = Path(quarantine).resolve()
        if self.quarantine.is_relative_to(self.library):
            raise Refused('Quarantine must be outside the library')
        self.register, self.delete_rows = register, delete_rows
        self.last_entry = None
        self.hook = hook or (lambda event, entry: None)

    @contextmanager
    def writer(self):
        path = self.intake / '.ingest.lock'
        checked(path)
        with path.open('a+b') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield stream
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def name_lock(self, stream, rid, mode):
        stream.seek(0); stream.truncate()
        stream.write(cal.canonical({'run_id':rid,'mode':mode}).encode())
        stream.flush();os.fsync(stream.fileno())

    def load(self, rid):
        if str(uuid.UUID(rid)) != rid:
            raise Refused('Invalid run ID')
        run = rows(self.conn, 'SELECT * FROM ingest_runs WHERE run_id=?', (rid,))
        if len(run) != 1:
            raise Refused('Unknown run ownership')
        m = json.loads(run[0]['manifest_json'])
        if (sha_bytes(cal.canonical(m).encode()) != run[0]['manifest_sha256']
                or m['intake'] != str(self.intake) or m['library'] != str(self.library)
                or run[0]['quarantine_root'] != str(self.quarantine)):
            raise Refused('Run manifest/root mismatch')
        return run[0], m

    def intents(self, rid):
        return rows(self.conn, 'SELECT * FROM ingest_intents WHERE run_id=? ORDER BY file_path', (rid,))

    def db_state(self, path):
        return {'lights': rows(self.conn, 'SELECT * FROM light_files WHERE file_path=?', (path,)),
                'proofs': rows(self.conn, 'SELECT * FROM capture_proofs WHERE file_path=?', (path,)),
                'audits': rows(self.conn, 'SELECT * FROM capture_proof_audit WHERE file_path=? AND rolled_back=0 ORDER BY id', (path,))}

    def history(self, path):
        return rows(self.conn,'SELECT * FROM capture_proof_audit WHERE file_path=? ORDER BY id',(path,))

    def pending_history(self, intent):
        base=json.loads(intent['baseline_json'])
        if self.history(intent['file_path']) != base['audit_history']:
            raise Refused('Pending audit history changed or already rolled back')

    def source(self, e):
        if e['proof'].get('source') != 'nova_alpaca' or e['proof'].get('state') != 'raw' or e['proof'].get('kind', 'light') != 'light':
            raise Refused('Not a frozen raw light')
        p = checked(e['source'])
        if not p.resolve().is_relative_to(self.intake) or file_sha(p) != e['source_sha256']:
            raise Refused('Intake source changed')
        raw = checked(str(p) + '.capture.json').read_bytes()
        if sha_bytes(raw) != e['sidecar_sha256'] or cal.canonical(json.loads(raw)) != cal.canonical(e['proof']):
            raise Refused('Intake proof changed')
        dest = checked(e['dest'])
        if not dest.resolve().is_relative_to(self.library) or dest.parent.resolve() != (self.library / e['target'] / (e['target'] + '_sub')).resolve():
            raise Refused('Destination root mismatch')
        if sha_bytes(cal.canonical(e['proof']).encode()) != e['proof_sha256']:
            raise Refused('Frozen proof identity mismatch')
        return p

    def validate(self, e, path):
        self.source(e)
        cal.validate_proof(e['proof'], path)
        if coverage(self.conn, e['proof']) != e['master']:
            raise Refused('Live selected master changed')

    def set_state(self, rid, path, state, **fields):
        assignments = ['state=?'] + [k+'=?' for k in fields]
        self.conn.execute('UPDATE ingest_intents SET '+','.join(assignments)+' WHERE run_id=? AND file_path=?',
                          (state, *fields.values(), rid, path))

    def save_state(self, rid, e, state):
        with transaction(self.conn):
            self.set_state(rid, e['dest'], state)
        self.hook('after_'+state+'_commit', e)

    def borrowed(self, intent):
        e = json.loads(intent['entry_json']); baseline = json.loads(intent['baseline_json'])
        self.validate(e, e['dest'])
        if (file_sha(str(e['dest'])+'.capture.json') != e['sidecar_sha256']
                or self.db_state(e['dest']) != baseline['db'] or self.history(e['dest']) != baseline['audit_history']):
            raise Refused('Borrowed baseline changed')
        db = baseline['db']
        if (len(db['lights']) != 1 or db['lights'][0]['source'] != 'nova_alpaca'
                or db['lights'][0]['target'] != e['target'] or len(db['proofs']) != 1 or not db['audits']
                or cal.canonical(json.loads(db['proofs'][0]['proof_json'])) != cal.canonical(e['proof'])):
            raise Refused('Borrowed entry is not a proven registered light')

    def init_intents(self, rid, m):
        prior = self.intents(rid)
        expected = {e['dest']: e for e in m['entries']}
        existing = {i['file_path'] for i in prior}
        prepared = self.conn.execute('SELECT intents_ready FROM ingest_runs WHERE run_id=?',(rid,)).fetchone()[0]
        if not prepared and prior:
            raise Refused('Unexpected uncommitted ownership ledger')
        if prepared and existing != set(expected):
            raise Refused('Committed ownership intents missing')
        if any(cal.canonical(json.loads(i['entry_json'])) != cal.canonical(expected.get(i['file_path'])) for i in prior):
            raise Refused('Intent differs from frozen run manifest')
        if existing - {e['dest'] for e in m['entries']}:
            raise Refused('Foreign intent in run')
        with transaction(self.conn):
            for e in m['entries']:
                self.last_entry = e['dest']
                if e['dest'] in existing:
                    continue
                self.validate(e, e['source'])
                p, s = Path(e['dest']), Path(e['dest']+'.capture.json')
                db = self.db_state(e['dest'])
                base = {'fits': exists(p), 'sidecar': exists(s), 'db': db, 'audit_history': self.history(e['dest'])}
                owned = not base['fits'] and not base['sidecar'] and not any(db.values())
                ownership = 'owned' if owned else 'borrowed'
                self.conn.execute('INSERT INTO ingest_intents(run_id,file_path,ownership,state,baseline_json,entry_json) VALUES(?,?,?,?,?,?)',
                    (rid, e['dest'], ownership, 'intended' if owned else 'verified_borrowed', cal.canonical(base), cal.canonical(e)))
                if not owned:
                    intent = {'entry_json': cal.canonical(e), 'baseline_json': cal.canonical(base)}
                    self.borrowed(intent)  # partial/preexisting unregistered baseline refuses
            self.conn.execute('UPDATE ingest_runs SET intents_ready=1 WHERE run_id=?',(rid,))
        self.hook('after_intents_commit', m)

    def publish(self, rid, e, sidecar):
        final = Path(e['dest'] + ('.capture.json' if sidecar else ''))
        source = Path(str(e['source']) + ('.capture.json' if sidecar else ''))
        expected = e['sidecar_sha256'] if sidecar else e['source_sha256']
        partial = Path(str(final)+'.'+rid+'.partial')
        label = 'sidecar' if sidecar else 'fits'
        checked(final); checked(partial)
        if exists(final):
            if file_sha(final) != expected:
                raise Refused('Published file hash mismatch')
        else:
            if exists(partial) and file_sha(partial) != expected:
                partial.unlink(); scans.fsync_dir(partial.parent)
            if not exists(partial):
                with checked(source).open('rb') as src, partial.open('xb') as dst:
                    first = src.read(65536)
                    dst.write(first[:max(1,len(first)//2)])
                    dst.flush(); os.fsync(dst.fileno())
                    self.hook('inside_'+label+'_partial', e)
                    dst.write(first[max(1,len(first)//2):])
                    for chunk in iter(lambda: src.read(1024*1024), b''):
                        dst.write(chunk)
                    dst.flush(); os.fsync(dst.fileno())
            if file_sha(partial) != expected or exists(final):
                raise Refused('Partial mismatch or final clobber attempt')
            os.rename(partial, final)
            scans.fsync_dir(final.parent)
            self.hook('after_'+label+'_rename', e)
        if exists(partial):
            if file_sha(partial) != expected:
                raise Refused('Unexpected partial alongside final')
            partial.unlink(); scans.fsync_dir(partial.parent)
        if file_sha(final) != expected:
            raise Refused('Publication verification failed')

    def reconcile(self, rid, intent):
        e = json.loads(intent['entry_json']); db = self.db_state(e['dest'])
        self.validate(e, e['dest'])
        if file_sha(e['dest']+'.capture.json') != e['sidecar_sha256']:
            raise Refused('Library sidecar changed')
        ids = json.loads(intent['audit_ids'])
        if (len(db['lights']) != 1 or db['lights'][0]['source'] != 'nova_alpaca'
                or db['lights'][0]['target'] != e['target'] or len(db['proofs']) != 1
                or cal.canonical(json.loads(db['proofs'][0]['proof_json'])) != cal.canonical(e['proof'])
                or not ids or {a['id'] for a in db['audits']} != set(ids)
                or any(a['new_proof'] != cal.canonical(e['proof']) for a in db['audits'])):
            raise Refused('Registration/audit reconciliation failed')

    def apply(self, manifest=None, *, resume=None):
        with self.writer() as owner:
            with transaction(self.conn):
                migrate(self.conn)
                if resume:
                    run, m = self.load(resume); rid = resume
                    if run['state'] not in ('running','complete'):
                        raise Refused('Run is in recovery; use recover')
                else:
                    if scans.inhibit_owner(self.library) is not None:
                        raise Refused('Unfinished scan inhibition; resume/recover its owner')
                    if not manifest or manifest['refused'] or not manifest['entries']:
                        raise Refused('No clean nonempty manifest')
                    if manifest['intake'] != str(self.intake) or manifest['library'] != str(self.library):
                        raise Refused('Manifest root mismatch')
                    if self.conn.execute("SELECT 1 FROM ingest_runs WHERE state IN ('running','recovering')").fetchone():
                        raise Refused('Unfinished run; use resume/recover')
                    m = manifest; rid = str(uuid.uuid4())
                    if len({e['dest'] for e in m['entries']}) != len(m['entries']):
                        raise Refused('Duplicate manifest destination')
                    text = cal.canonical(m)
                    self.conn.execute('INSERT INTO ingest_runs(run_id,started_at,manifest_sha256,manifest_json,state,quarantine_root) VALUES(?,?,?,?,?,?)',
                        (rid, datetime.now(timezone.utc).isoformat(), sha_bytes(text.encode()), text, 'running', str(self.quarantine)))
            self.name_lock(owner,rid,'apply')
            self.hook('after_run_commit', {'run_id':rid})
            scans.inhibit(self.library,rid)
            with scans.guard(self.library, exclusive=True, allowed_run=rid):
                # Exclusive publication prevents scanner attachment before our transaction.
                self.init_intents(rid,m)
                for intent in self.intents(rid):
                    e = json.loads(intent['entry_json']); state = intent['state']
                    self.last_entry = e['dest']
                    if intent['ownership'] == 'borrowed':
                        self.borrowed(intent); continue
                    if intent['ownership'] != 'owned':
                        raise Refused('Unknown ownership')
                    self.validate(e,e['source'])
                    if state in ('intended','sidecar_pending','fits_pending'):
                        self.pending_history(intent)
                    if state == 'intended':
                        if exists(e['dest']) or exists(e['dest']+'.capture.json') or any(self.db_state(e['dest']).values()):
                            raise Refused('Effect without write-ahead intent')
                        self.save_state(rid,e,'sidecar_pending'); state='sidecar_pending'
                    if state == 'sidecar_pending':
                        if exists(e['dest']) or any(self.db_state(e['dest']).values()):
                            raise Refused('Unexpected FITS/registration before fits_pending')
                        self.publish(rid,e,True)
                        self.save_state(rid,e,'fits_pending'); state='fits_pending'
                    if state == 'fits_pending':
                        if file_sha(e['dest']+'.capture.json') != e['sidecar_sha256'] or any(self.db_state(e['dest']).values()):
                            raise Refused('Unrecorded registration or changed sidecar')
                        self.publish(rid,e,False); self.validate(e,e['dest'])
                        with transaction(self.conn):
                            md=e['metadata']
                            ids=self.register(e['target'],md['date'],md['exposure'],Path(e['dest']).name,e['dest'],md['ra'],md['dec'],md['filter'],conn=self.conn)
                            if not ids:
                                raise Refused('Owned registration produced no audit')
                            self.set_state(rid,e['dest'],'registered',audit_ids=cal.canonical(ids))
                            self.hook('before_registration_commit',e)
                        self.hook('after_registration_commit',e); state='registered'
                    current=rows(self.conn,'SELECT * FROM ingest_intents WHERE run_id=? AND file_path=?',(rid,e['dest']))[0]
                    if state not in ('registered','reconciled'):
                        raise Refused('Unsupported resume state')
                    self.reconcile(rid,current)
                    if state != 'reconciled':
                        self.save_state(rid,e,'reconciled')
                for verified in self.intents(rid):
                    if verified['ownership']=='borrowed':self.borrowed(verified)
                    else:self.reconcile(rid,verified)
                with transaction(self.conn):
                    self.conn.execute("UPDATE ingest_runs SET state='complete' WHERE run_id=?",(rid,))
                self.hook('after_complete_commit',{'run_id':rid})
                scans.uninhibit(self.library,rid)
            return self.report(rid)

    def report(self,rid, failure=None):
        run,manifest=self.load(rid)
        paths=[]
        for i in self.intents(rid):
            e=json.loads(i['entry_json'])
            observed={}
            for kind,suffix,expected_sha in [('fits','',e['source_sha256']),('sidecar','.capture.json',e['sidecar_sha256'])]:
                observed[kind+'_present']=exists(e['dest']+suffix)
                try:observed[kind+'_hash_match']=file_sha(e['dest']+suffix)==expected_sha if observed[kind+'_present'] else None
                except OSError as exc:
                    observed[kind+'_hash_match']=None;observed[kind+'_read_error']=str(exc)
            paths.append({**observed,**{k:i[k] for k in ('file_path','ownership','state','audit_ids')},
                          'source':e['source'],'night':e['night'],'source_sha256':e['source_sha256'],
                          'sidecar_sha256':e['sidecar_sha256'],'proof_sha256':e['proof_sha256'],
                          'master':e['master']})
        recorded={p['file_path'] for p in paths}
        paths.extend({'file_path':e['dest'],'source':e['source'],'night':e['night'],
                      'ownership':'unassigned','state':'unattempted','audit_ids':'[]'}
                     for e in manifest['entries'] if e['dest'] not in recorded)
        per_night={}
        for night in manifest['nights']:
            group=[p for p in paths if p['night']==night]
            per_night[night]={'published':sum(p['ownership']=='owned' and p.get('fits_present') is True for p in group),
                'already_present':sum(p['ownership']=='borrowed' for p in group),
                'reconciled':sum(p['state'] in ('reconciled','verified_borrowed') for p in group),
                'pending':sum(p['state'] not in ('reconciled','verified_borrowed','quarantined','recovered') for p in group),
                'failed':sum(failure is not None and p['file_path']==self.last_entry for p in group)}
        return {'run_id':rid,'state':run['state'],'manifest_sha256':run['manifest_sha256'],
                'failure':str(failure) if failure else None,'failed_path':self.last_entry if failure else None,'per_night':per_night,
                'quarantine_root':run['quarantine_root'],
                'paths':paths,'counts':{state:sum(p['state']==state for p in paths)
                    for state in sorted({p['state'] for p in paths})}}

    def move(self,rid,e,sidecar):
        src=Path(e['dest']+('.capture.json' if sidecar else ''))
        dest=self.quarantine/rid/src.relative_to(self.library)
        expected=e['sidecar_sha256'] if sidecar else e['source_sha256']
        checked(src);checked(dest)
        if not dest.resolve().is_relative_to(self.quarantine):
            raise Refused('Quarantine ancestor escaped its root')
        if exists(src) and not exists(dest):
            if file_sha(src)!=expected:
                raise Refused('Quarantine source hash changed')
            durable_mkdir(dest.parent)
            if dest.parent.stat().st_dev != src.parent.stat().st_dev:
                raise Refused('Quarantine must be on same share')
            os.rename(src,dest);scans.fsync_dir(src.parent);scans.fsync_dir(dest.parent)
            self.hook('after_quarantine_'+('sidecar' if sidecar else 'fits')+'_move',e)
        elif exists(src) or not exists(dest):
            raise Refused('Quarantine move has ambiguous/missing source and destination')
        if file_sha(dest)!=expected:
            raise Refused('Quarantine destination changed')

    def recover(self,rid):
        self.load(rid)  # unknown run cannot even inhibit the scanner
        if self.conn.execute("SELECT 1 FROM ingest_runs WHERE state IN ('running','recovering') AND run_id<>?",(rid,)).fetchone():
            raise Refused('Another run is unfinished')
        scans.inhibit(self.library,rid)  # EX check+flag; released before waiting for writer
        with self.writer() as owner, scans.guard(self.library,exclusive=True,allowed_run=rid):
            self.name_lock(owner,rid,'recover')
            run,m=self.load(rid)
            if self.conn.execute("SELECT 1 FROM ingest_runs WHERE state IN ('running','recovering') AND run_id<>?",(rid,)).fetchone():
                scans.uninhibit(self.library,rid)
                raise Refused('Another run is unfinished')
            with transaction(self.conn):
                self.conn.execute("UPDATE ingest_runs SET state='recovering' WHERE run_id=?",(rid,))
            self.init_intents(rid,m)  # safe only for paths not yet touched
            for intent in self.intents(rid):
                if intent['ownership']=='borrowed':
                    self.borrowed(intent);continue
                if intent['ownership']!='owned':
                    raise Refused('Unknown ownership')
                e=json.loads(intent['entry_json']);self.last_entry=e['dest'];self.source(e);state=intent['state']
                if state not in ('intended','sidecar_pending','fits_pending','registered','reconciled','db_reverted','quarantined','recovered'):
                    raise Refused('Unknown recovery state')
                if state not in ('db_reverted','quarantined','recovered'):
                    if state in ('intended','sidecar_pending','fits_pending'):
                        self.pending_history(intent)
                    db=self.db_state(e['dest'])
                    present=[exists(e['dest']+'.capture.json'),exists(e['dest'])]
                    if state=='intended' and any(present):
                        raise Refused('Effect outside intended state')
                    if state=='sidecar_pending' and present[1]:
                        raise Refused('FITS before fits_pending')
                    for side,has in zip((True,False),present):
                        if has and file_sha(e['dest']+('.capture.json' if side else '')) != (e['sidecar_sha256'] if side else e['source_sha256']):
                            raise Refused('Recovery hash changed')
                    ids=json.loads(intent['audit_ids'])
                    if state in ('registered','reconciled'):
                        self.reconcile(rid,intent)
                    elif any(db.values()):
                        # Defensive legacy proof-less row only, never unrecorded proof/audit.
                        if len(db['lights'])!=1 or db['proofs'] or db['audits'] or not present[1]:
                            raise Refused('Unrecorded database provenance')
                    with transaction(self.conn):
                        if ids:
                            cal.rollback_manifest(self.conn,ids)
                        if db['lights']:
                            self.delete_rows(self.conn,[e['dest']])
                        self.set_state(rid,e['dest'],'db_reverted',recovery_json=cal.canonical(present))
                    self.hook('after_recovery_commit',e)
                else:
                    present=json.loads(intent['recovery_json'] or '[false,false]')
                    if any(self.db_state(e['dest']).values()):
                        raise Refused('Recovered path re-registered or rollback already inconsistent')
                for side,has in zip((True,False),present):
                    if has:self.move(rid,e,side)
                    elif exists(e['dest']+('.capture.json' if side else '')):
                        raise Refused('Unexpected file after recovery decision')
                    partial=Path(e['dest']+('.capture.json' if side else '')+'.'+rid+'.partial')
                    if exists(partial):
                        file_sha(partial)  # attributable partial, including interrupted/truncated writes
                        partial.unlink();scans.fsync_dir(partial.parent)
                if any(self.db_state(e['dest']).values()):
                    raise Refused('Recovered database state is not empty')
                with transaction(self.conn):
                    self.set_state(rid,e['dest'],'quarantined' if any(present) else 'recovered')
                self.hook('after_quarantined_commit',e)
                self.source(e)
            with transaction(self.conn):
                self.conn.execute("UPDATE ingest_runs SET state='recovered' WHERE run_id=?",(rid,))
            # Human mirror is non-authoritative; a failed write leaves inhibition set.
            mirror=self.quarantine/rid/'journal.json';durable_mkdir(mirror.parent)
            tmp=mirror.with_suffix('.partial')
            checked(tmp);checked(mirror)
            with tmp.open('w') as stream:
                json.dump(self.report(rid),stream,indent=2);stream.flush();os.fsync(stream.fileno())
            os.replace(tmp,mirror);scans.fsync_dir(mirror.parent)
            scans.uninhibit(self.library,rid)
            return self.report(rid)
