"""Stack-configuration identity: canonical defaults, config-unique filename
tokens, and mosaic-aware framing resolution.

Deliberately free of numpy/astropy/etc — stacker.py needs them for actual
image processing, but queue_manager.add_stack_job() only needs THIS module
for enqueue-time dedup fingerprinting, and must stay importable in CI's
pure-logic test suite (no heavy deps installed there). Moved out of
stacker.py specifically because stacker.py imports numpy unconditionally at
module level, which broke that (see PR #39 CI failure, 2026-07-26).
"""
import hashlib
import json
import logging
import shutil
from pathlib import Path
from types import MappingProxyType

logger = logging.getLogger(__name__)

# New-request policy is separate from the immutable historical filename baseline.
# Never use the live defaults to reinterpret persisted work or old output names.
LEGACY_STACK_CONFIG_DEFAULTS = MappingProxyType({
    "cull": True,
    "bottom_pct": 0.10,
    "min_stars": 20,
    "fast": False,
    "framing": "min",
    "hero": False,
    "drizzle": False,
    "exptime": None,
    "eq_only": True,
    "filter_name": "auto",
    "ecc_threshold": 0.66,
    "sky_level_factor": 3.0,
    "gradient_threshold": 0.5,
})


STACK_CONFIG_DEFAULTS = {**LEGACY_STACK_CONFIG_DEFAULTS, "bottom_pct": 0.0}


def validate_bottom_pct(value):
    """A concrete executed fraction; None is unknown, never a default or zero."""
    import math
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("bottom_pct must be a finite fraction between 0 and 1")
    return value


def persisted_bottom_pct(item):
    """Pre-policy omitted queue fields mean legacy 10%; explicit NULL refuses."""
    return validate_bottom_pct(item.get("bottom_pct", LEGACY_STACK_CONFIG_DEFAULTS["bottom_pct"]))


def _round_field(value):
    """Round floats to 3 decimals — shared precision rule between the
    filename hash token and queue_manager._stack_fingerprint's dedup
    comparison (see both docstrings)."""
    return round(value, 3) if isinstance(value, float) else value


def _target_forces_max_framing(target_name: str, *, strict: bool = False) -> bool:
    """True if target_name has mosaic panels (separate panel targets listing
    this as their mosaic_association) or its own mosaic=1 flag — the two
    conditions stack_target() checks to force framing="max" regardless of
    what was requested (see the mosaic-detection block early in
    stack_target()). Exposed standalone, read-only (no frame-gathering side
    effects), so queue-time dedup can resolve the EFFECTIVE framing before a
    job ever reaches stack_target() — see resolve_effective_framing().

    NOTE: intentionally re-implements the same two lookups stack_target()
    itself does inline, rather than sharing code, to avoid touching that
    already-working, RED-risk stacking path for this fix. If the mosaic-
    detection conditions in stack_target() ever change, update both.
    """
    try:
        from nas_server.database import get_mosaic_panel_targets
        if get_mosaic_panel_targets(target_name):
            return True
    except Exception as e:
        if strict:
            raise ValueError("Cannot freeze auto mosaic policy: panel lookup failed") from e
        logger.warning(f"[stack] {target_name}: mosaic panel lookup failed: {e}")
    try:
        from nas_server.database import get_conn
        with get_conn() as c:
            row = c.execute(
                "SELECT mosaic FROM targets WHERE target=?", (target_name,)
            ).fetchone()
        if row and row[0]:
            return True
    except Exception as e:
        if strict:
            raise ValueError("Cannot freeze auto mosaic policy: mosaic lookup failed") from e
        logger.warning(f"[stack] {target_name}: mosaic flag lookup failed: {e}")
    return False


def resolve_effective_framing(target_name: str, framing: str, *, strict: bool = False) -> str:
    """Resolve the framing stack_target() will actually run with once its own
    mosaic detection runs. Two stack requests that differ only in requested
    framing but resolve to the same effective value must be treated as
    duplicates (and will land on the same output filename) — so this must be
    called before computing a dedup fingerprint or a filename config token,
    not just the raw requested framing (see PR #39 review, finding 3)."""
    if framing == "max":
        return "max"
    return "max" if _target_forces_max_framing(target_name, strict=strict) else framing


def _stack_config_tokens(cfg: dict) -> str:
    """Build filename tokens against the frozen pre-2.18 legacy baseline.

    Returns "" for an all-legacy-default config (byte-identical filenames to the
    pre-existing scheme, preserving lookup/backward-compat for ~thousands of
    existing stack files). Headline shape flags become short readable tokens;
    the remaining numeric/selection gates collapse into one short hash token
    so the filename stays bounded and phone-readable.
    """
    tokens = []
    if cfg.get("mosaic_cap", 0):
        tokens.append(f"cap{cfg['mosaic_cap']}")
    if cfg.get("drizzle", False):
        tokens.append("drz")
    if cfg.get("hero", False):
        tokens.append("hero")
    if cfg.get("framing", "min") == "max":
        tokens.append("mf")
    if cfg.get("feather_px") == 0 and cfg.get("framing") == "max":
        tokens.append("nofeather")
    elif cfg.get("feather_px") not in (None, 0, 100) and cfg.get("framing") == "max":
        tokens.append(f"feather{cfg['feather_px']}")
    if cfg.get("overlap_norm") is False and cfg.get("framing") == "max":
        tokens.append("nooverlap")
    if cfg.get("fast", False):
        tokens.append("fast")
    if not cfg.get("eq_only", True):
        tokens.append("azeq")

    hash_fields = ("bottom_pct", "ecc_threshold", "min_stars", "sky_level_factor",
                   "gradient_threshold", "exptime", "filter_name", "cull")
    # Round floats before comparing/hashing: (a) two requests differing only
    # by float noise (0.660103 vs 0.6601) collapse to the same token instead
    # of spuriously diverging, and (b) this keeps the token in sync with
    # queue_manager._stack_fingerprint's dedup rounding (same fields, same
    # precision) — two jobs the dedup layer treats as identical must always
    # land on the same filename token, never a different one.
    normalized = {f: _round_field(cfg.get(f, LEGACY_STACK_CONFIG_DEFAULTS[f])) for f in hash_fields}
    default_normalized = {f: _round_field(LEGACY_STACK_CONFIG_DEFAULTS[f]) for f in hash_fields}
    if normalized != default_normalized:
        # 8 hex chars (32 bits) — a 4-char/16-bit token was demonstrated to
        # collide organically (ecc_threshold 0.660103 vs 0.660529 both hashed
        # to "3d52"), which would make _move_with_overwrite_warning silently
        # clobber a genuinely different config's output. 32 bits makes an
        # accidental collision practically impossible for the realistic
        # number of distinct configs one target ever accumulates.
        digest = hashlib.sha1(
            json.dumps(normalized, sort_keys=True, default=str).encode()
        ).hexdigest()
        tokens.append(f"c{digest[:8]}")

    return "_".join(tokens)


def make_processed_filename(target: str, obs_date: str | None, total_secs: float | None,
                             temp_c: float | None, tool: str, step: str, ext: str,
                             config_tokens: str = "") -> str:
    """Generate a standardized processed filename.
    Example: C_77_20260419_6510s_0C_siril_stack.fit
    With config_tokens (non-default stack config): ..._0C_drz_siril_stack.fit
    """
    safe = target.replace(" ", "_").replace("/", "_")
    date = obs_date[:8] if obs_date and len(obs_date) >= 8 else "unknown"
    integ = f"{int(round(total_secs))}s" if total_secs else "0s"
    temp = f"{int(round(temp_c))}C" if temp_c is not None else "nC"
    cfg_part = f"{config_tokens}_" if config_tokens else ""
    return f"{safe}_{date}_{integ}_{temp}_{cfg_part}{tool}_{step}.{ext}"


def _move_with_overwrite_warning(src: Path, dst: Path, target_name: str, kind: str) -> None:
    """shutil.move src to dst, logging a WARNING instead of silently clobbering
    an existing file at dst. Config-unique filenames (see _stack_config_tokens)
    make same-name collisions rare; when one does happen it's an intentional
    re-stack of the same config, which duplicate-job prevention already ensures
    can't race — so overwrite is correct, it just must not be silent."""
    if dst.exists():
        logger.warning(f"[stack] {target_name}: overwriting existing {kind} {dst}")
    shutil.move(str(src), str(dst))


def parse_feather_override(value):
    """Parse an HTTP/form override without lossy float/bool coercion."""
    import re
    if value is None or value == "":
        return None
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]*", value):
        return int(value)
    raise ValueError("feather_max_subs must be a non-negative integer (0 always feathers)")


def resolve_feather_policy(override, settings, *, overlap_norm=None, feather=None):
    """New jobs always feather by default; explicit legacy thresholds still work.

    Existing persisted stack_feather snapshots remain authoritative. The retired
    mosaic_feather_max_subs setting is never reinterpreted as a selection cap.
    """
    validate_stack_option(overlap_norm)
    validate_stack_option(feather)
    threshold = 0 if override is None else override
    if type(threshold) is not int or threshold < 0:
        raise ValueError("feather_max_subs must be a non-negative integer")
    width = settings.get("max_framing_feather_px", 25)
    if type(width) is not int or not 1 <= width <= 10000:
        raise ValueError("max-framing feather must be 1..10000 pixels")
    # Siril 1.4.3 itself clamps larger widths. Persist both values honestly.
    return dict(threshold=threshold, override=override, configured_px=width,
                feather_px=min(width, 2000), overlap_norm_requested=overlap_norm,
                feather_requested=feather)


def feather_decision(policy, count, framing, engine, fast=False):
    """Eligible per-filter count controls feathering, never frame selection."""
    # Follow the actual SSF selection in stacker, including max-framing fallbacks.
    # The legacy fast argument does not change that selection.
    applicable = engine == "siril" and framing == "max"
    requested_off = policy.get("feather_requested") is False
    off = applicable and (requested_off or (policy["threshold"] != 0 and count > policy["threshold"]))
    reason = ("user_disabled" if applicable and requested_off else "threshold_exceeded" if off else
              "always_feather" if applicable and policy["threshold"] == 0 else
              "within_threshold" if applicable else "not_applicable")
    overlap_request = policy.get("overlap_norm_requested")
    feather_request = policy.get("feather_requested")
    validate_stack_option(overlap_request)
    validate_stack_option(feather_request)
    overlap = applicable and overlap_request is not False
    options = {
        "overlap_norm": option_record(overlap_request, applicable, overlap, "enabled" if overlap else "user_disabled"),
        "feather": option_record(feather_request, applicable, applicable and not off, reason),
    }
    return {**policy, "selected_frames": count, "applicable": applicable,
            "overlap_norm": overlap if applicable else None, "options": options,
            "feather_px": (0 if off else policy["feather_px"]) if applicable else 0,
            "reason": reason}


def feather_description(decision):
    if not decision["applicable"]:
        return "Feather threshold not applicable to this engine/framing"
    source = "frozen default" if decision["override"] is None else "override: feather_max_subs"
    n, threshold = decision["selected_frames"], decision["threshold"]
    if decision["reason"] == "user_disabled":
        return "Feathering off (user override); all selected frames retained"
    if decision["reason"] == "threshold_exceeded":
        return f"{n} subs > {threshold}: feathering off ({source}); all selected frames retained"
    rule = "always feather" if threshold == 0 else f"{n} subs <= {threshold}"
    width = decision["feather_px"]
    capped = f" (configured {decision['configured_px']}, Siril cap 2000)" if decision["configured_px"] > 2000 else ""
    return f"{rule}: feathering {width}px{capped} ({source})"


def validate_stack_option(value):
    if value is not None and type(value) is not bool:
        raise ValueError("stack overlap_norm/feather must be booleans or omitted")


def option_record(requested, applicable, effective, reason):
    return {'requested': requested, 'applicable': applicable,
            'effective': bool(effective) if applicable else None,
            'source': 'default' if requested is None else 'user',
            'reason': reason if applicable else 'not_applicable'}


def stack_options_description(decision):
    if not decision['applicable']:
        return 'Overlap normalization / feathering: not applicable'
    overlap = decision['options']['overlap_norm']
    feather = decision['options']['feather']
    return (f"Overlap normalization {'on' if overlap['effective'] else 'off'} ({overlap['source']}); "
            f"feathering {str(decision['feather_px'])+'px' if feather['effective'] else 'off'} "
            f"({feather['source']}, {feather['reason']})")
