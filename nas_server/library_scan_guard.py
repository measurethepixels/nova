"""Cross-process scan/registration exclusion with durable recovery inhibition.

Lock files live in the library. Reads outside that library are never redirected
there. A held exclusive guard may nest central registration in the same thread.
"""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import threading

_local = threading.local()


class ScanInhibited(RuntimeError):
    pass


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def inhibit_owner(library):
    flag = Path(library) / '.library_scan.inhibit'
    if not os.path.lexists(flag):
        return None
    if flag.is_symlink():
        raise ScanInhibited('Invalid scanner inhibit marker')
    try:
        value = json.loads(flag.read_text())
        if not isinstance(value.get('run_id'), str) or not value['run_id']:
            raise ValueError('missing run id')
        return value['run_id']
    except (ValueError, OSError, AttributeError) as exc:
        raise ScanInhibited('Unreadable scanner inhibit marker') from exc


@contextmanager
def guard(library, *, exclusive=False, allowed_run=None):
    root = Path(library).resolve(strict=True)
    held = getattr(_local, 'held', {})
    key = str(root)
    if key in held:
        outer_exclusive, outer_run = held[key]
        if exclusive and not outer_exclusive:
            raise ScanInhibited('Cannot upgrade a live shared scan lock')
        permitted = outer_run if allowed_run is None else allowed_run
        if outer_run is not None and permitted != outer_run:
            raise ScanInhibited('Cannot change the run owning a nested scan guard')
        owner = inhibit_owner(root)
        if owner is not None and owner != permitted:
            raise ScanInhibited('Library scan inhibited for recovery')
        yield
        return
    path = root / '.library_scan.lock'
    if path.is_symlink():
        raise ScanInhibited('Symlink scan lock refused')
    with path.open('a+b') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        held[key] = (exclusive, allowed_run)
        _local.held = held
        try:
            owner = inhibit_owner(root)
            if owner is not None and owner != allowed_run:
                raise ScanInhibited('Library scan inhibited for recovery')
            yield
        finally:
            held.pop(key, None)
            fcntl.flock(stream, fcntl.LOCK_UN)


@contextmanager
def registration(file_path, library):
    # Service registration paths are rooted in the configured library. Check
    # lexical containment before any I/O: unrelated scratch/external ingest must
    # not even stat the production mount. Symlinks *within* the root still guard.
    root = Path(os.path.abspath(library))
    lexical = Path(os.path.abspath(file_path))
    if lexical.is_relative_to(root) and root.is_dir():
        with guard(root):
            yield
    else:
        yield


def inhibit(library, run_id):
    with guard(library, exclusive=True, allowed_run=run_id):
        flag = Path(library) / '.library_scan.inhibit'
        if inhibit_owner(library) is None:
            with flag.open('x') as stream:
                json.dump({'run_id': run_id}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            fsync_dir(flag.parent)


def uninhibit(library, run_id):
    with guard(library, exclusive=True, allowed_run=run_id):
        flag = Path(library) / '.library_scan.inhibit'
        if inhibit_owner(library) == run_id:
            flag.unlink()
            fsync_dir(flag.parent)
