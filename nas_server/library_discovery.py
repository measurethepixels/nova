"""Production FITS discovery within the SeeStar library.

Directory components starting with '_' or '.' are reserved, relative to the
configured library root only. Symlink entries are not capture inputs: skipping
both directory and file aliases prevents escapes and duplicate registrations.
The configured root itself may be a mount/symlink or have underscored ancestors.
This policy does not apply to the separate processed-product index.
"""

import os
from pathlib import Path


def is_library_location(path: str, library: str) -> bool:
    """Whether either the lexical or resolved location is in this library."""
    root = Path(library).absolute()
    candidate = Path(path).absolute()
    return (candidate.is_relative_to(root)
            or candidate.resolve().is_relative_to(root.resolve()))


def walk_library_inputs(folder: str, library: str, *, include_capture_sidecars: bool = False):
    """Yield os.walk tuples with reserved trees and symlink entries pruned.

    When requested, retain sidecar filenames from the listing even if their
    targets are invalid. They are evidence candidates, never FITS inputs; the
    existing ingest validator must distinguish invalid evidence from absence.

    Check the starting folder too (os.walk otherwise follows a symlink passed
    directly as its root). File basenames are deliberately not restricted.
    """
    root = Path(library).absolute()

    def eligible(path: Path, *, directory: bool) -> bool:
        try:
            relative = path.absolute().relative_to(root)
            resolved = path.resolve(strict=True).relative_to(root.resolve(strict=True))
        except (OSError, ValueError, RuntimeError):
            return False
        directory_parts = relative.parts if directory else relative.parts[:-1]
        resolved_dirs = resolved.parts if directory else resolved.parts[:-1]
        if any(p.startswith(('_', '.')) for p in (*directory_parts, *resolved_dirs)):
            return False
        # Reject aliases at any depth, including a symlink starting folder.
        return not any(root.joinpath(*relative.parts[:i]).is_symlink()
                       for i in range(1, len(relative.parts) + 1))

    if not eligible(Path(folder), directory=True):
        return
    for base, dirs, files in os.walk(folder, topdown=True, followlinks=False):
        # A sidecar name can be an unreadable directory or directory symlink.
        # Preserve its presence before pruning; validation will refuse it.
        sidecar_dirs = [d for d in dirs if d.endswith(".capture.json")] if include_capture_sidecars else []
        dirs[:] = [d for d in dirs if eligible(Path(base) / d, directory=True)]
        yield base, dirs, [f for f in files
                           if (include_capture_sidecars and f.endswith(".capture.json"))
                           or eligible(Path(base) / f, directory=False)] + sidecar_dirs
