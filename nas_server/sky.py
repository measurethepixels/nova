"""NOVA Sky screensaver at /sky/ — serves the folder tools/sky_screensaver/build.py writes, so a TV browser
(LG webOS) can open http://<vm>:8000/sky/ with nothing installed. The page is static; rebuilding the folder
updates it without a service restart.
"""
from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from nas_server.safe_path import UnsafePathError, safe_resolve

SKY_DIR = Path("/mnt/nas_data/SeeStar/_screensaver/nova_sky")


def install_routes(app, sky_dir: Path | None = None) -> None:
    base = sky_dir or SKY_DIR

    @app.get("/sky", include_in_schema=False)
    def sky_redirect():
        # the page loads sky_data.js and img/ relative to itself, so it must live under a trailing slash
        return RedirectResponse("/sky/")

    @app.get("/sky/{path:path}", include_in_schema=False)
    def sky_file(path: str = ""):
        try:
            p = safe_resolve(base, path or "index.html")
        except UnsafePathError:
            raise HTTPException(status_code=404, detail="not found")
        if p.is_dir():
            try:
                # re-validate: a nested index.html symlink must not escape SKY_DIR
                p = safe_resolve(base, path or "index.html", "index.html")
            except UnsafePathError:
                raise HTTPException(status_code=404, detail="not found")
        if not p.is_file():
            raise HTTPException(status_code=404, detail="sky screensaver not built: run tools/sky_screensaver/build.py")
        media = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        # images never change under one name within a build; the page and data are re-read each visit
        cache = "public, max-age=86400" if p.suffix == ".jpg" else "no-cache"
        return FileResponse(str(p), media_type=media, headers={"Cache-Control": cache})
