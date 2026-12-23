"""Public image views: an allowlisted publication manifest, never internal wall state.

Coordinates require explicit degree/ICRS-or-J2000 metadata and an image-bound
fresh ASTAP identity receipt for published points. Legacy bare targets.ra/dec
are not sufficient evidence of a frame; absent metadata stays unpositioned.
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path
import re
import shutil

ASSETS = Path(__file__).resolve().parents[1] / 'scripts/site_assets/public-images'


def identity(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError('target identity required')
    name = ' '.join(name.split())
    match = re.fullmatch(r'M\s*0*(\d+)', name, re.I)
    return f'm {int(match[1])}' if match else name.casefold()


def position(record, target):
    """Validate a named coordinate record; no range-based guesses about units."""
    if not isinstance(record, dict) or identity(record.get('target', '')) != identity(target):
        return None
    if record.get('units') != 'deg' or record.get('frame') not in {'ICRS', 'J2000'}:
        return None
    ra, dec = record.get('ra'), record.get('dec')
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in (ra, dec)):
        return None
    if not 0 <= ra < 360 or not -90 <= dec <= 90:
        return None
    return {'ra': ra, 'dec': dec, 'frame': record['frame'], 'units': 'deg'}


def confirmed_image_position(record, target, image_sha256):
    """Operator-qualified fresh ASTAP receipt, bound to this exact public image.

    The 1.5-degree identity guard is a chart-scale acceptance rule (Relay4504),
    not proof of astrometric accuracy. Never substitute captured frame headers.
    """
    coord = position(record, target)
    evidence = record.get('final_wcs') if isinstance(record, dict) else None
    if (coord is None or not isinstance(evidence, dict) or evidence.get('method') != 'ASTAP'
            or evidence.get('fresh') is not True or not isinstance(image_sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', image_sha256)
            or evidence.get('image_sha256') != image_sha256):
        return None
    centre = position({'target': target, 'ra': evidence.get('ra'), 'dec': evidence.get('dec'),
                       'units': evidence.get('units'), 'frame': evidence.get('frame')}, target)
    if centre is None:
        return None
    ra, dec, cra, cdec = map(math.radians, (coord['ra'], coord['dec'], centre['ra'], centre['dec']))
    cosine = math.sin(dec)*math.sin(cdec) + math.cos(dec)*math.cos(cdec)*math.cos(ra-cra)
    separation = math.degrees(math.acos(max(-1., min(1., cosine))))
    return coord if separation <= 1.5 else None


def publication_manifest(items, coordinates=(), *, image_hashes=None):
    """Join only already-exported images; ignore every unrelated/private DB field."""
    coords = {}
    for record in coordinates:
        key = identity(record.get('target', ''))
        if key in coords:
            raise ValueError('ambiguous coordinate identity')
        coords[key] = record
    rows = []
    seen, files = set(), set()
    for item in items:
        key = identity(item['target'])
        image = item['img']
        if key in seen or image in files:
            raise ValueError('duplicate public identity or image slug')
        if not re.fullmatch(r'img/[a-z0-9_-]+\.jpg', image):
            raise ValueError('unsafe public image path')
        seen.add(key)
        files.add(image)
        row = {'id': image[4:-4], 'target': item['target'], 'img': image,
               'type': item.get('type') or '', 'status': 'published'}
        score = item.get('score')
        if type(score) in (int, float) and math.isfinite(score) and 0 <= score <= 10:
            row['score'] = score
            provenance = item.get('provenance') or {}
            row['provenance'] = {k: str(provenance[k]) for k in ('workflow', 'grader')
                                 if provenance.get(k)}
        coord = confirmed_image_position(coords[key], item['target'], (image_hashes or {}).get(image)) if key in coords else None
        if coord:
            row.update(coord)
        rows.append(row)
    return rows


def image_navigation(active):
    links = [('gallery', 'Gallery', 'gallery.html'), ('sky', 'Sky Atlas', 'images/sky.html'),
             ('messier', 'Messier Plate', 'images/messier.html')]
    return '<nav class="image-views" aria-label="Image views">' + ''.join(
        f'<a href="{url}"' + (' aria-current="page"' if key == active else '') + f'>{label}</a>'
        for key, label, url in links) + '</nav>'


def _details(row):
    e = html.escape
    content = f'<img src="{e(row["img"], quote=True)}" alt="{e(row["target"], quote=True)}" loading="lazy">'
    if 'score' in row:
        provenance = row.get('provenance', {})
        content += (f'<p>NOVA recorded assessment: {row["score"]:.1f}/10. '
                    f'Workflow: {e(provenance.get("workflow", "unavailable"))}; '
                    f'grader: {e(provenance.get("grader", "unavailable"))}. '
                    'Recorded assessments are not scientific ground truth or necessarily comparable across versions.</p>')
    return content


def _sky(rows, catalogue_positions):
    e = html.escape
    marks = []
    for ra in range(0, 360, 30):
        x = 40 + (360 - ra) / 360 * 1120
        marks.append(f'<path d="M{x} 30V590"/><text x="{x}" y="615">{ra//15}h</text>')
    for dec in range(-90, 91, 30):
        y = 30 + (90 - dec) / 180 * 560
        marks.append(f'<path d="M40 {y}H1160"/><text x="5" y="{y}">{dec}°</text>')
    rings = []
    published = {identity(r['target']) for r in rows}
    for target, coord in catalogue_positions.items():
        if identity(target) not in published:
            x, y = 40 + (360-coord['ra']) / 360 * 1120, 30+(90-coord['dec']) / 180*560
            rings.append(f'<circle data-status="not yet published" data-type="Catalogue reference" class="reference-ring" cx="{x}" cy="{y}" r="5"><title>{e(target)}: not yet published</title></circle>')
    images = []
    for row in rows:
        if 'ra' not in row:
            continue
        x, y = 40+(360-row['ra'])/360*1120, 30+(90-row['dec'])/180*560
        images.append(f'<a data-status="published" data-type="{e(row.get("type") or "Other", quote=True)}" href="#image-{row["id"]}" data-open="{row["id"]}" aria-label="{e(row["target"], quote=True)}: published">'
                      f'<image class="sky-image" href="{e(row["img"], quote=True)}" x="{x-12}" y="{y-12}" width="24" height="24" preserveAspectRatio="xMidYMid slice"/>'
                      f'<circle cx="{x}" cy="{y}" r="14" fill="none"/><title>{e(row["target"])}: published</title></a>')
    return ('<figure class="sky-chart"><svg viewBox="0 0 1200 640" role="group" aria-labelledby="sky-title sky-desc">'
            '<title id="sky-title">Published targets across the full sky</title>'
            '<desc id="sky-desc">ICRS/J2000 chart coordinates in degrees. Right ascension runs right to left, 0 to 24 hours; declination spans minus90 to plus90 degrees. '
            'Image symbols are published targets; empty rings are unpublished Messier references. Full details follow in the target list.</desc>'
            '<g class="graticule">'+''.join(marks)+'</g>'+''.join(rings)+''.join(images)+'</svg>'
            '<figcaption>Full-sky coordinate chart, not an equal-area map. Image symbols locate targets; they do not show field coverage. '
            'Positions unavailable in the validated source are listed below. Empty rings are catalogue references, not published images.</figcaption></figure>')


def export_image_views(dest, items, *, coordinates=(), page_shell):
    """Render from one public manifest; static HTML is the primary content."""
    from nas_server.messier import _CATALOG, _SHOWPIECES, _TYPE_LABEL
    coordinates = tuple(coordinates)
    items = list(items)
    rows = publication_manifest(items, coordinates)
    image_hashes = {}
    for row in rows:
        image = dest / row['img']
        if (not image.is_file() or image.is_symlink()
                or not image.resolve().is_relative_to(dest.resolve())):
            raise ValueError('published image missing from export')
        import hashlib
        image_hashes[row['img']] = hashlib.sha256(image.read_bytes()).hexdigest()
    rows = publication_manifest(items, coordinates, image_hashes=image_hashes)
    by_name = {identity(r['target']): r for r in rows}
    catalogue_positions = {}
    for record in coordinates:
        key = identity(record['target'])
        if re.fullmatch(r'm (?:[1-9]|[1-9][0-9]|10[0-9]|110)', key):
            coord = position(record, record['target'])
            if coord:
                catalogue_positions[record['target']] = coord
    plate = []
    catalogue_details = []
    catalogue_facts = {}
    for n, name, kind, size, mag in _CATALOG:
        target = f'M {n}'
        row = by_name.get(identity(target))
        status = 'published' if row else 'not yet published'
        key = row['id'] if row else f'catalogue-m{n}'
        label = _TYPE_LABEL.get(kind, kind)
        framing = ('Larger than one 76′ S50 frame: plan a mosaic.' if size > 76 else
                   'Major size is within76′; rotation or a mosaic may be needed across the43′ short side.' if size > 43 else
                   'Listed size is within the76′×43′ frame; leave space around the object.')
        facts = (f'<p>{html.escape(target)} · {html.escape(name or label)} · {size:g}′ · approximate magnitude {mag:g}.</p>'
                 f'<p>{framing} Apparent catalogue size is a framing guide, not an exact field boundary.</p>')
        media = (f'<img src="{html.escape(row["img"], quote=True)}" alt="" loading="lazy">' if row else
                 '<span class="empty-cell" aria-hidden="true">✦</span>')
        plate.append(f'<li data-catalogue="{n}" data-status="{status}" data-type="{html.escape(label, quote=True)}" '
                     f'data-span="{2 if n in _SHOWPIECES else 1}"><a href="#image-{key}" data-open="{key}">'
                     +media+f'<strong>{target}</strong></a><span>{html.escape(name or label)}</span><small>{status}</small>'
                     f'<span class="size-bar" style="--size:{min(size/76,1):.3f}" title="{size:g} arcminutes against one 76 arcminute S50 frame"></span>'
                     f'<small>{size:g}′ · {html.escape(label)}</small></li>')
        if row:
            catalogue_facts[key] = facts
        else:
            catalogue_details.append(f'<details id="image-{key}" data-detail="{key}"><summary>{target} · not yet published</summary>'
                                     +facts+'</details>')
    details = []
    for row in rows:
        coord = f'RA {row["ra"]:g}° · Dec {row["dec"]:g}° · {row["frame"]}' if 'ra' in row else 'Position unavailable'
        details.append(f'<details id="image-{row["id"]}" data-detail="{row["id"]}"><summary>{html.escape(row["target"])} · published</summary>'
                       f'<p>{coord}</p>'+catalogue_facts.get(row['id'],'')+_details(row)+'</details>')
    positioned = sum('ra' in r for r in rows)
    count = f'<p class="publication-count">{len(rows)} published targets · {positioned} positioned · {len(rows)-positioned} position unavailable.</p>'
    controls = ('<fieldset class="atlas-filters" hidden><legend>Highlight</legend>'
                '<label>Status <select data-filter-status><option value="all">All</option><option value="published">Published</option>'
                '<option value="not yet published">Not yet published</option></select></label>'
                '<label>Type <select data-filter-type><option value="all">All</option>'+''.join(
                    f'<option value="{html.escape(v, quote=True)}">{html.escape(v)}</option>' for v in sorted(set(_TYPE_LABEL.values()) | {r.get('type') or 'Other' for r in rows} | {'Catalogue reference'}))+'</select></label></fieldset>')
    (dest/'images').mkdir(exist_ok=True)
    shutil.copy2(ASSETS/'public-images.css', dest/'images/public-images.css')
    shutil.copy2(ASSETS/'public-images.js', dest/'images/public-images.js')
    for view, title, content in (
        ('sky', 'Sky Atlas', controls+("<p class=\"position-notice\">Positions are unavailable for this collection. Published images remain available in the list below.</p>" if rows and not positioned else '')+_sky(rows, catalogue_positions)),
        ('messier', 'The Messier Plate', controls+'<p>M 1–M 110 remain in catalogue order. Double squares mark classic showpieces. '
         'The size bar compares apparent size with one 76′ S50 frame; objects wider than 76′ need a mosaic, and a 76′×43′ frame may not fit round objects wider than 43′.</p>'
         '<ol class="public-plate">'+''.join(plate)+'</ol>'),
    ):
        body = ('<article class="public-images">'+image_navigation(view)+f'<h1>{title}</h1>'+count+content+
                '<section class="public-target-list"><h2>Image and catalogue details</h2><details class="image-index"><summary>Browse all image and catalogue details</summary>'+''.join(details)+(''.join(catalogue_details) if view=='messier' else '')+'</details></section>'
                '<dialog class="image-panel"><button type="button" data-close>Close</button><div data-panel-body></div></dialog></article>'
                '<script src="images/public-images.js" defer></script>')
        (dest/f'images/{view}.html').write_text(page_shell(f'{title} — Measure the Pixels',body,active='images',
             extra_css=(ASSETS/'public-images.css').read_text(),base_href='/'),encoding='utf-8')
    return rows
