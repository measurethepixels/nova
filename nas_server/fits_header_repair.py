"""Bounded repair of PI's malformed MOSPOL long-string continuation (#1272)."""
from __future__ import annotations

import hashlib
import logging
import os
import stat
from pathlib import Path
import tempfile

log = logging.getLogger(__name__)


def repaired_header(header, *, artifact):
    """Copy, verify, and remove only the demonstrated MOSPOL CONTINUE= defect.

    No source-stack association is inferred. The original artifact retains the
    provenance; each removal records its original serialized-card digest.
    """
    result = header.copy()
    remove = []
    for index, card in enumerate(result.cards):
        raw = getattr(card, '_image', None) or ''
        try:
            # Astropy's public verifier skips already-unrecognized cards. Such a
            # card is never a repair candidate, even if its keyword is MOSPOL.
            if getattr(card, '_invalid', False):
                raise ValueError('unrecognized FITS card')
            card.verify('exception')
        except Exception as exc:
            known = (card.keyword == 'MOSPOL' and 'CONTINUE=' in raw
                     and 'CONTINUE cards must have string values' in str(exc))
            if not known:
                raise ValueError(f'Invalid FITS metadata {card.keyword}: {exc}') from exc
            remove.append((index, hashlib.sha256(raw.encode('ascii')).hexdigest()))
    for index, digest in reversed(remove):
        del result[index]
        result.add_history(f'MOSPOL removed: PI CONTINUE= defect; card sha256 {digest}')
        log.warning('FITS header repair %s: removed MOSPOL (PI CONTINUE=); card sha256=%s; original retained at source', artifact, digest)
    return result


def atomic_write(hdul, path):
    """Verify and finish a sibling file before replacing the destination."""
    path = Path(path)
    hdul.verify('exception')
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.fits', dir=path.parent)
    os.close(fd)
    try:
        hdul.writeto(tmp, overwrite=True, output_verify='exception')
        os.chmod(tmp, stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644)
        with open(tmp, 'rb') as handle:
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
