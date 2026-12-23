"""Sticky production-delivery eligibility, separate from numerical scores (#1272).

Legacy rows without this contract retain their historical interpretation; this
module does not retroactively revoke/reset existing heroes or reprocess images.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

KEY = 'publication_eligibility'
SCHEMA = 'publication-eligibility/1'


def scores_allow_publication(scores):
    try:
        if isinstance(scores, str):
            scores = json.loads(scores)
        if not isinstance(scores, dict):
            return False
        if KEY not in scores:
            return True  # explicit compatibility boundary for historical rows
        state = scores[KEY]
        return (isinstance(state, dict) and state.get('schema') == SCHEMA
                and state.get('eligible') is True and state.get('reasons') == [])
    except (TypeError, ValueError):
        return False


def run_allows_publication(run_id, *, target=None, output_path=None):
    from nas_server.database import get_conn
    with get_conn() as conn:
        row = conn.execute('SELECT target,output_path,final_scores FROM processing_runs WHERE id=?', (run_id,)).fetchone()
    return bool(row and (target is None or row['target'] == target)
                and (output_path is None or row['output_path'] == output_path)
                and scores_allow_publication(row['final_scores']))


class Eligibility:
    def __init__(self):
        self.reasons = []
        self.star_split = False
        self.stars_processed = False
        self.stars_combined = False
        self.lineage = []

    def refuse(self, reason):
        if reason not in self.reasons:
            self.reasons.append(reason)

    @property
    def eligible(self):
        return not self.reasons and (not self.star_split or self.stars_combined)

    def snapshot(self):
        reasons = list(self.reasons)
        if self.star_split and not self.stars_combined and 'incomplete_star_chain' not in reasons:
            reasons.append('incomplete_star_chain')
        return {'schema': SCHEMA, 'eligible': not reasons, 'reasons': reasons,
                'star_lineage': list(self.lineage)}

    def required_call(self, stage, fn, source, output, *, _required_aux=None, **params):
        """Never treat a missing/errored/malformed required layer as success."""
        try:
            if not callable(fn):
                raise ValueError('required engine function unavailable')
            from astropy.io import fits
            def shape(path):
                h = fits.getheader(path)
                return tuple(h[f'NAXIS{i}'] for i in range(1, h['NAXIS'] + 1))
            source_shape = shape(source)
            if _required_aux is not None and shape(_required_aux) != source_shape:
                raise ValueError('incompatible auxiliary layer grid')
            before = Path(output).stat() if Path(output).exists() else None
            result = fn(source, output, **params)
            if not isinstance(result, dict) or result.get('ok') is not True:
                raise ValueError(str(result))
            if not Path(output).is_file() or source_shape != shape(output):
                raise ValueError('missing output or incompatible layer grid')
            after = Path(output).stat()
            if before and (before.st_ino, before.st_mtime_ns, before.st_ctime_ns, before.st_size) == (after.st_ino, after.st_mtime_ns, after.st_ctime_ns, after.st_size):
                raise ValueError('required operation left a stale output untouched')
            self.lineage.append({'stage': stage, 'source': str(source), 'output': str(output)})
            if stage == 'star_stretch':
                self.stars_processed = True
            if stage == 'star_combine':
                if not self.stars_processed:
                    raise ValueError('required star stretch not completed')
                self.stars_combined = True
            return result
        except Exception as exc:
            self.refuse(f'{stage}_failed')
            return {'ok': False, 'error': str(exc)}

    def delivered_sky(self, evidence, *, frame_fill=False):
        """Use existing fixed-input support/band; unknown evidence is not a pass."""
        try:
            if frame_fill:
                import re
                if (not isinstance(evidence, dict)
                        or evidence.get('support_kind') != 'frame_fill_dark_reference'
                        or evidence.get('estimator_version') != 'input-dark10-gaussian6-v1'
                        or evidence.get('sky_check_applicable') is not False
                        or any(not re.fullmatch(r'[0-9a-f]{64}', str(evidence.get(k, '')))
                               for k in ('reference_sha256', 'support_sha256'))
                        or evidence.get('band') != [.01, 1.0]):
                    raise ValueError('unqualified frame-filling dark support')
                black = evidence['per_channel_clipped_dark_fraction']
                white = evidence['per_channel_white_dark_fraction']
                if (not isinstance(black, list) or not isinstance(white, list)
                        or len(black) not in (1, 3) or len(white) != len(black)
                        or any(type(v) not in (int, float) or not math.isfinite(v)
                               or not 0 <= v <= 1 for v in black+white)):
                    raise ValueError('unavailable dark-support clipping evidence')
                if max(black) >= .99 or max(white) > .01:
                    self.refuse('clipped_delivered_dark_support')
            if not isinstance(evidence, dict) or evidence.get('error'):
                raise ValueError('sky unavailable')
            level, fraction = evidence['sky_level'], evidence['near_black_sky_fraction']
            low, high = evidence['band']
            values = (level, fraction, low, high)
            if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
                raise ValueError('nonfinite sky evidence')
            count = evidence.get('sky_pixels')
            if (type(count) is not int or count < 500 or not 0 <= level <= 1
                    or not 0 <= fraction <= 1 or not 0 <= low < high <= 1):
                raise ValueError('unqualified sky support')
            if fraction >= .99 and level < low:
                self.refuse('crushed_delivered_sky')
        except (KeyError, TypeError, ValueError):
            self.refuse('delivered_sky_unavailable')
