"""Optional public-only sky hero. No database, FITS, solving or network access."""
from pathlib import Path
import hashlib
import html
import json
import shutil

from nas_server.public_images import publication_manifest, identity

PUBLIC_NAMES = {'NGC 2244 Satellite Cluster': 'NGC 2244 · Rosette Nebula'}

ASSETS=Path(__file__).resolve().parents[1]/'scripts/site_assets/sky'


def enabled(value):
    return value=='1'


def export_sky(dest,items,coordinates,*,enable,page_shell):
    """Return optional home markup; remove only this feature's owned outputs."""
    dest=Path(dest);folder=dest/'nova-sky'
    for path in (folder,dest/'sky-mode.html',dest/'sky-credits.html'):
        if path.is_symlink():raise ValueError('unsafe public sky output')
        if path.exists():
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    if not enable:return None
    from nas_server.public_sky_footprints import confirmed_footprint
    folder.mkdir()
    for name in ('sky.js','sky.css','catalogue.json','THIRD_PARTY_NOTICES.txt','poster.webp'):
        shutil.copy2(ASSETS/name,folder/name)
    coordinates=tuple(coordinates)
    by_name={identity(r['target']):r for r in coordinates}
    rows=publication_manifest(items,coordinates)
    hashes={}
    for row in rows:
        image=dest/row['img']
        if image.is_symlink() or not image.is_file() or not image.resolve().is_relative_to(dest.resolve()):
            raise ValueError('unsafe public sky image')
        hashes[row['img']]=hashlib.sha256(image.read_bytes()).hexdigest()
    qualified=publication_manifest(items,coordinates,image_hashes=hashes)
    images=[]
    from PIL import Image
    for row in qualified:
        if 'ra' not in row:continue
        item={'name':row['target'],'ra':row['ra'],'dec':row['dec']}
        if row['target'] in PUBLIC_NAMES:item['display_name']=PUBLIC_NAMES[row['target']]
        with Image.open(dest/row['img']) as image:
            geometry=confirmed_footprint(by_name[identity(row['target'])],row['target'],hashes[row['img']],image.size)
            if geometry:
                target=folder/(row['id']+'.jpg')
                image=image.convert('RGB');image.thumbnail((1600,1600))
                image.save(target,quality=80,optimize=True)
                item.update(src='nova-sky/'+target.name,href=row['img'],footprint=geometry)
        images.append(item)
    (folder/'images.json').write_text(json.dumps(images,ensure_ascii=True,separators=(',',':')))
    controls=pause_control()+'<button type="button" data-prev aria-label="Previous target">Previous</button><button type="button" data-next aria-label="Next target">Next</button><button type="button" data-fullscreen>Fullscreen</button><button type="button" data-help>Help</button><a href="index.html#sky-content">Enter site</a>'
    mode='<section class="sky-mode" data-sky="mode" aria-label="Public sky tour"><img class="sky-poster" src="nova-sky/poster.webp" alt=""><canvas aria-hidden="true"></canvas><div class="sky-hud"><span>Measure the Pixels</span><p data-caption>Public sky</p><div class="sky-controls">'+controls+'</div><p data-help-text hidden>Left / Right: target. Space: pause. F: fullscreen. H: help. Escape: leave fullscreen or return home.</p></div></section>'
    (dest/'sky-mode.html').write_text(page_shell('NOVA Sky — Measure the Pixels',mode+resources(),extra_css=FULL_SCREEN_CSS,sky_entrance=True))
    notice=(ASSETS/'THIRD_PARTY_NOTICES.txt').read_text()
    (dest/'sky-credits.html').write_text(page_shell('Sky credits — Measure the Pixels','<h1>Sky credits</h1><p>Catalogue data are bundled locally. No runtime catalogue request or tracking is used. Photographs are the already-published Measure the Pixels images by Jeff.</p><pre style="white-space:pre-wrap">'+html.escape(notice)+'</pre><a href="index.html">Return home</a>'))
    return ('<section class="sky-hero" data-sky="home" aria-label="Public sky tour"><img class="sky-poster" src="nova-sky/poster.webp" alt="" width="1440" height="800"><canvas aria-hidden="true"></canvas>'
        '<div class="sky-hud"><p class="sky-purpose">Measure the pixels. Make the call.</p><p class="sky-subline">Astrophotography, automation, and measurable results.</p><p data-caption aria-live="off"></p>'
        '<div class="sky-controls"><a class="sky-enter" data-sky-skip href="#sky-content">Explore the site '+icon('arrow')+'</a>'+pause_control()+'<a class="sky-credits" href="sky-credits.html">Credits</a></div></div></section>'
        '<section id="sky-content" tabindex="-1" class="sky-intro"><h1>Measure the Pixels</h1><p class="section-intro">NOVA measures an image, makes bounded processing decisions, records why, and leaves the evidence open for human review.</p></section>'+resources())


def icon(name):
    paths = {'pause':'<path d="M8 5v14M16 5v14"/>', 'play':'<path d="m8 5 11 7-11 7Z"/>', 'arrow':'<path d="M4 12h16m-6-6 6 6-6 6"/>'}
    return '<svg class="sky-icon" data-icon="'+name+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+paths[name]+'</svg>'


def pause_control():
    return '<button class="sky-pause" type="button" data-pause aria-pressed="false">'+icon('pause')+icon('play')+'<span data-pause-label>Pause</span></button>'



FULL_SCREEN_CSS = """
html:has([data-sky]),body:has([data-sky]){background:#040d19}
[data-sky]{position:relative;isolation:isolate;height:100svh;background:#040d19;overflow:hidden}
[data-sky] .sky-poster,[data-sky] canvas{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
body:has([data-sky]) footer{background:var(--paper,#f4f0e6);color:var(--ink,#222)}
body:has([data-sky]) main{background:var(--paper,#f4f0e6)}
body:has([data-sky]) .site-nav{position:absolute;inset:0 0 auto;z-index:5;background:transparent;border:0;color:#e8edf3;box-shadow:none;backdrop-filter:none}
body:has([data-sky]) .site-nav a,body:has([data-sky]) .site-nav .brand{color:inherit}
body:has([data-sky]) main{max-width:none;padding:0}
body:has([data-sky]) main> :not([data-sky]):not(link):not(script){max-width:1280px;margin-left:auto;margin-right:auto;padding-left:clamp(1rem,3vw,2.2rem);padding-right:clamp(1rem,3vw,2.2rem)}
"""



def resources():
    return '<link rel="stylesheet" href="nova-sky/sky.css"><script defer src="nova-sky/sky.js"></script>'
