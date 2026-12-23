"""Fail-contained process boundary for the passive colour observer (#1180)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def unavailable(reason):
    return {'status': 'unavailable', 'reason': reason, 'g_r': None,
            'b_r': None, 'delta_vs_cc': None}


class ColourRecorder:
    """At most 20 seconds child time per run, 4 seconds per observation.

    No production decisions read these records. The worker caps address space
    at 768 MiB and source FITS files at 256 MiB. No image writes are permitted;
    only the observer's sampled calibration state is saved under the run dir.
    """
    def __init__(self, run_dir, target, *, eligible):
        self.run_dir = str(run_dir)
        self.target = target
        self.eligible = eligible
        self.remaining = 20.
        self.frozen = False
        self.rows = []

    def observe(self, step, path, *, calibration=False, outcome='observed'):
        row = {'step': step, 'artifact': str(path), 'outcome': outcome}
        result = unavailable('before accepted colour calibration')
        if not self.eligible:
            result = unavailable('exempt: filter/workflow not qualified broadband RGB')
        elif calibration or self.frozen:
            if self.remaining <= 0:
                result = unavailable('observer time budget exhausted')
            else:
                start = time.monotonic()
                try:
                    request = {'path': str(path), 'state': str(Path(self.run_dir)/'colour_reference.npz'),
                               'target': self.target, 'freeze': calibration and not self.frozen}
                    proc = subprocess.run([sys.executable, '-m', 'nas_server.colour_observer_runtime'],
                                          input=json.dumps(request), text=True, capture_output=True,
                                          cwd=ROOT, timeout=min(4., self.remaining), check=True)
                    result = json.loads(proc.stdout)
                    if request['freeze'] and result.get('status') == 'available':
                        self.frozen = True
                except Exception as exc:
                    result = unavailable('observer failure: '+type(exc).__name__)
                finally:
                    self.remaining -= time.monotonic()-start
        row['colour_ratio'] = result
        self.rows.append(row)
        return result


def worker(request):
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (768*1024**2, 768*1024**2))
    # Avoid BLAS reserving large thread pools under a bounded address space.
    import os
    os.environ['OPENBLAS_NUM_THREADS'] = '1'
    os.environ['OMP_NUM_THREADS'] = '1'
    import numpy as np
    from nas_server.colour_observer import FrozenColourObserver, sampled_fits
    from scripts.research.colour_drift_probe import sha256
    path = Path(request['path'])
    if path.stat().st_size > 256*1024**2:
        return unavailable('source exceeds 256 MiB observer budget')
    digest = sha256(path)
    if request['freeze']:
        # Cached catalogue only; never resolve over the network for an observer.
        import sqlite3
        from nas_server.config import settings
        database_uri = Path(settings['db_path']).resolve().as_uri() + '?mode=ro'
        with sqlite3.connect(database_uri, uri=True, timeout=.5) as conn:
            row = conn.execute('SELECT ra, dec FROM targets WHERE target=?', (request['target'],)).fetchone()
        if not row or row[0] is None or row[1] is None:
            return unavailable('catalogue centre unavailable')
        image, radius, sample = sampled_fits(path, centre=(float(row[0]), float(row[1])))
        observer = FrozenColourObserver(image, radius)
        result = observer.observe(image, verified_identity=True)
        if result['status'] == 'available':
            np.savez(request['state'], image=image, radius=radius, digest=digest,
                     object_mask=observer.obj, sky_mask=observer.sky, support=observer.support)
        return dict(result, sampling=sample, geometry='CC reference grid; cached catalogue centre and celestial WCS')
    with np.load(request['state'], allow_pickle=False) as state:
        # Exact byte identity is a narrow valid lineage proof. Changed engine
        # outputs need a separately verified transform receipt, not a WCS guess.
        if str(state['digest']) != digest:
            return unavailable('unverified artifact lineage/orientation; byte identity not established')
        image = state['image']
        observer = FrozenColourObserver(image, state['radius'], frozen_masks=(
            state['object_mask'], state['sky_mask'], state['support']))
        return observer.observe(image, verified_identity=True)


if __name__ == '__main__':
    try:
        result = worker(json.loads(sys.stdin.read()))
    except Exception as exc:
        result = unavailable('observer failure: '+type(exc).__name__)
    print(json.dumps(result, allow_nan=False))
