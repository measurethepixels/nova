"""Messier Plate — all 110 Messier objects in catalogue order, with a sky chart (redesign 2026-11-02).

The original weighted bento grid (notes below) used CSS `dense` packing, which back-filled holes with later
tiles and broke the sequence (suggestion #110). The plate keeps sizes for the showpieces but places in order.

Original notes: all 110 Messier objects on a weighted bento grid.

Tile area is proportional to the object's apparent size (log-scaled major axis)
with a boost for the classic showpieces, in the spirit of the y-kim
relative-apparent-size Messier poster — but live: each tile shows Henry's own
best processed image where one exists (linking to the target folio), and
renders as a dim "not captured" placeholder otherwise, so the wall doubles as
a visual acquisition checklist that fills in over time.

Data: static catalog below (approximate major-axis arcmin + magnitude — only
used for tile weighting and the hover line, not for science). Imagery/scores:
the same worklist query + preview-thumb resolution the Worklist page uses.
"""
from __future__ import annotations


# num, common name ('' if none), type code, major axis arcmin, visual mag
# type codes: GX galaxy, GC globular, OC open cluster, PN planetary nebula,
# EN emission nebula, RN reflection nebula, SN supernova remnant,
# DS double star, AS asterism, SC star cloud
_CATALOG = [
    (1,  "Crab Nebula",          "SN", 6.0,  8.4),
    (2,  "",                     "GC", 16.0, 6.6),
    (3,  "",                     "GC", 18.0, 6.2),
    (4,  "",                     "GC", 26.0, 5.9),
    (5,  "",                     "GC", 20.0, 6.7),
    (6,  "Butterfly Cluster",    "OC", 25.0, 4.2),
    (7,  "Ptolemy's Cluster",    "OC", 80.0, 3.3),
    (8,  "Lagoon Nebula",        "EN", 90.0, 6.0),
    (9,  "",                     "GC", 12.0, 8.4),
    (10, "",                     "GC", 20.0, 6.4),
    (11, "Wild Duck Cluster",    "OC", 14.0, 6.3),
    (12, "",                     "GC", 16.0, 7.7),
    (13, "Hercules Cluster",     "GC", 20.0, 5.8),
    (14, "",                     "GC", 11.0, 8.3),
    (15, "",                     "GC", 18.0, 6.2),
    (16, "Eagle Nebula",         "EN", 35.0, 6.4),
    (17, "Omega Nebula",         "EN", 11.0, 6.0),
    (18, "",                     "OC", 9.0,  7.5),
    (19, "",                     "GC", 17.0, 7.5),
    (20, "Trifid Nebula",        "EN", 28.0, 6.3),
    (21, "",                     "OC", 13.0, 6.5),
    (22, "Sagittarius Cluster",  "GC", 32.0, 5.1),
    (23, "",                     "OC", 27.0, 6.9),
    (24, "Sagittarius Star Cloud", "SC", 90.0, 4.6),
    (25, "",                     "OC", 32.0, 4.6),
    (26, "",                     "OC", 15.0, 8.0),
    (27, "Dumbbell Nebula",      "PN", 8.0,  7.4),
    (28, "",                     "GC", 11.0, 7.7),
    (29, "",                     "OC", 7.0,  7.1),
    (30, "",                     "GC", 12.0, 7.7),
    (31, "Andromeda Galaxy",     "GX", 190.0, 3.4),
    (32, "",                     "GX", 8.0,  8.1),
    (33, "Triangulum Galaxy",    "GX", 71.0, 5.7),
    (34, "",                     "OC", 35.0, 5.5),
    (35, "",                     "OC", 28.0, 5.3),
    (36, "",                     "OC", 12.0, 6.3),
    (37, "",                     "OC", 24.0, 6.2),
    (38, "",                     "OC", 21.0, 7.4),
    (39, "",                     "OC", 32.0, 4.6),
    (40, "Winnecke 4",           "DS", 0.8,  9.7),
    (41, "",                     "OC", 38.0, 4.5),
    (42, "Orion Nebula",         "EN", 85.0, 4.0),
    (43, "De Mairan's Nebula",   "EN", 20.0, 9.0),
    (44, "Beehive Cluster",      "OC", 95.0, 3.7),
    (45, "Pleiades",             "OC", 110.0, 1.6),
    (46, "",                     "OC", 27.0, 6.1),
    (47, "",                     "OC", 30.0, 4.2),
    (48, "",                     "OC", 54.0, 5.5),
    (49, "",                     "GX", 10.0, 8.4),
    (50, "",                     "OC", 16.0, 5.9),
    (51, "Whirlpool Galaxy",     "GX", 11.0, 8.4),
    (52, "",                     "OC", 13.0, 5.0),
    (53, "",                     "GC", 13.0, 8.3),
    (54, "",                     "GC", 12.0, 8.4),
    (55, "",                     "GC", 19.0, 7.4),
    (56, "",                     "GC", 8.8,  8.3),
    (57, "Ring Nebula",          "PN", 1.4,  8.8),
    (58, "",                     "GX", 6.0,  9.7),
    (59, "",                     "GX", 5.4,  9.6),
    (60, "",                     "GX", 7.4,  8.8),
    (61, "",                     "GX", 6.5,  9.7),
    (62, "",                     "GC", 15.0, 6.5),
    (63, "Sunflower Galaxy",     "GX", 12.6, 8.6),
    (64, "Black Eye Galaxy",     "GX", 10.0, 8.5),
    (65, "",                     "GX", 8.7,  9.3),
    (66, "",                     "GX", 9.1,  8.9),
    (67, "",                     "OC", 30.0, 6.1),
    (68, "",                     "GC", 11.0, 9.7),
    (69, "",                     "GC", 7.1,  8.3),
    (70, "",                     "GC", 8.0,  9.1),
    (71, "",                     "GC", 7.2,  6.1),
    (72, "",                     "GC", 6.6,  9.4),
    (73, "",                     "AS", 2.8,  9.0),
    (74, "Phantom Galaxy",       "GX", 10.5, 10.0),
    (75, "",                     "GC", 6.8,  9.2),
    (76, "Little Dumbbell",      "PN", 2.7,  10.1),
    (77, "Cetus A",              "GX", 7.1,  8.9),
    (78, "",                     "RN", 8.0,  8.3),
    (79, "",                     "GC", 9.6,  8.6),
    (80, "",                     "GC", 10.0, 7.9),
    (81, "Bode's Galaxy",        "GX", 27.0, 6.9),
    (82, "Cigar Galaxy",         "GX", 11.2, 8.4),
    (83, "Southern Pinwheel",    "GX", 12.9, 7.5),
    (84, "",                     "GX", 6.5,  9.1),
    (85, "",                     "GX", 7.1,  9.1),
    (86, "",                     "GX", 8.9,  8.9),
    (87, "Virgo A",              "GX", 8.3,  8.6),
    (88, "",                     "GX", 6.9,  9.6),
    (89, "",                     "GX", 5.1,  9.8),
    (90, "",                     "GX", 9.5,  9.5),
    (91, "",                     "GX", 5.4,  10.2),
    (92, "",                     "GC", 14.0, 6.3),
    (93, "",                     "OC", 22.0, 6.0),
    (94, "Croc's Eye",           "GX", 11.2, 8.2),
    (95, "",                     "GX", 7.4,  9.7),
    (96, "",                     "GX", 7.6,  9.2),
    (97, "Owl Nebula",           "PN", 3.4,  9.9),
    (98, "",                     "GX", 9.8,  10.1),
    (99, "",                     "GX", 5.4,  9.9),
    (100, "",                    "GX", 7.4,  9.3),
    (101, "Pinwheel Galaxy",     "GX", 28.8, 7.9),
    (102, "Spindle Galaxy",      "GX", 5.2,  9.9),
    (103, "",                    "OC", 6.0,  7.4),
    (104, "Sombrero Galaxy",     "GX", 8.7,  8.0),
    (105, "",                    "GX", 5.4,  9.3),
    (106, "",                    "GX", 18.6, 8.4),
    (107, "",                    "GC", 13.0, 8.9),
    (108, "",                    "GX", 8.7,  10.0),
    (109, "",                    "GX", 7.6,  9.8),
    (110, "",                    "GX", 21.9, 8.9),
]

# Classic showpieces get one extra span step — "popularity" in the tile weight.
_SHOWPIECES = {1, 8, 13, 16, 17, 20, 27, 31, 33, 42, 45, 51, 57, 64,
               81, 82, 97, 101, 104}

_TYPE_LABEL = {
    "GX": "Galaxy", "GC": "Globular cluster", "OC": "Open cluster",
    "PN": "Planetary nebula", "EN": "Emission nebula", "RN": "Reflection nebula",
    "SN": "Supernova remnant", "DS": "Double star", "AS": "Asterism",
    "SC": "Star cloud",
}




_ASSETS = __import__("pathlib").Path(__file__).with_name("messier_plate")
_FONTS = ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600'
          '&family=IBM+Plex+Sans+Condensed:wght@500;700&family=IBM+Plex+Sans:wght@400;500&display=swap">')


def _coords() -> dict[int, tuple[float, float]]:
    """Planner-cached SIMBAD positions (targets table); a missing row just leaves the object off the sky chart."""
    from nas_server.database import get_conn
    out = {}
    with get_conn() as conn:
        for row in conn.execute("SELECT target, ra, dec FROM targets WHERE target LIKE 'M %' AND ra IS NOT NULL"):
            try:
                num = int(row["target"].split()[1])
            except (IndexError, ValueError):
                continue
            out[num] = (float(row["ra"]), float(row["dec"]))
    return out


def plate_objects() -> list[dict]:
    """One record per Messier object: catalogue facts, sky position, processing status and image URL.

    Status follows the old wall exactly: a WCS-centred wall tile (own image or harvested from a host field),
    else the best run's final preview; a worklist row without a preview is "stacked"; otherwise "none".
    """
    from nas_server.database import get_worklist
    from nas_server.web import _worklist_thumb_url

    rows = {r["target"]: r for r in get_worklist()}
    try:
        from nas_server.messier_tiles import get_tiles
        wall_tiles = get_tiles()
    except Exception:
        wall_tiles = {}
    coords = _coords()
    objs = []
    for num, name, tcode, size, mag in _CATALOG:
        target = f"M {num}"
        row = rows.get(target)
        o = {"n": num, "name": name, "type": tcode, "typeLabel": _TYPE_LABEL.get(tcode, tcode), "size": size,
             "mag": mag, "show": num in _SHOWPIECES, "status": "none"}
        if num in coords:
            o["ra"], o["dec"] = coords[num]
        wt = wall_tiles.get(str(num))
        thumb = _worklist_thumb_url(target, row.get("best_output_path") or "") if row else None
        if wt:
            o["status"], o["img"] = "processed", f"/messier-tile/m{num}.jpg"
            if wt.get("guest"):
                o["via"] = wt.get("host_target", "")
            elif isinstance(wt.get("score"), (int, float)):
                o["score"] = round(float(wt["score"]), 1)
        elif thumb:
            o["status"], o["img"] = "processed", thumb
            if isinstance(row.get("best_overall"), (int, float)):
                o["score"] = round(float(row["best_overall"]), 1)
        elif row:
            o["status"], o["folio"] = "stacked", True
        objs.append(o)
    return objs


def messier_page() -> str:
    """The Messier Plate: M 1-M 110 in strict catalogue order (suggestion #110), showpieces doubled by an
    in-order packer, plus a true-position sky chart and one detail panel."""
    import json
    from nas_server.story import _page_shell

    data = json.dumps(plate_objects(), separators=(",", ":")).replace("</", "<\\/")
    body = (f'{_FONTS}<div class="mp">{(_ASSETS / "plate.html").read_text()}</div>'
            f'<script id="data" type="application/json">{data}</script>'
            f'<script>{(_ASSETS / "plate.js").read_text()}</script>')
    return _page_shell("Messier Plate", body, (_ASSETS / "plate.css").read_text())
