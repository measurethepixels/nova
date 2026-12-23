"""Planetarium template and geometric SVG; all content comes from tonight JSON."""
from html import escape
from pathlib import Path
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader, select_autoescape
from nas_server.target_status import SITE_TZ, timestamp

ENV = Environment(loader=FileSystemLoader(Path(__file__).parent/'templates'), autoescape=select_autoescape(['html']))
COLORS = ('#9fb8ff', '#f2c46d', '#c9a7ff', '#7fd6c2', '#ff9f8a', '#e6a3d8', '#f2e2a0')


def clock(value):
    dt = timestamp(value)
    return dt.astimezone(SITE_TZ).strftime('%H:%M') if dt else 'unknown'


def hours(value):
    return 'unknown' if value is None else f'{value:.1f} h'


def target_url(name):
    return '/target/'+quote(name, safe='')


def progress(t):
    text = (f"Projected {hours(t['projected_hours'])} = live usable {hours(t['usable_hours'])} + remaining planned {hours(t['remaining_hours'])}; planned tonight {hours(t['planned_hours'])}; goal {hours(t['goal_hours'])}.")
    result = '<p class="baseline">'+escape(text)+'</p>'
    if t['disagreement']:
        result += '<p>Plan / live disagreement: stored plan '+escape(hours(t['stored_hours']))+'; live usable '+escape(hours(t['usable_hours']))+'. Projection uses live usable.</p>'
    return result


def dome(sky, now):
    if sky['state'] != 'known':
        return '<p>Sky dome unknown: site settings or astropy unavailable.</p>'
    parts = ['<svg viewBox="0 0 500 500" role="img" aria-label="Tonight’s sky dome, north up and east left" data-source="astropy; settings.observer_horizon">',
             '<circle cx="250" cy="250" r="220" fill="#070b16" stroke="#75613c"/>']
    for r in (73.33, 146.67):
        parts.append(f'<circle cx="250" cy="250" r="{r}" fill="none" stroke="#393326" stroke-dasharray="2 5"/>')
    parts.append('<path d="M30 250H470M250 30V470" stroke="#282a32"/>')
    points = lambda ps: ' '.join(f'{p[0]},{p[1]}' for p in ps)
    if sky['horizon']:
        parts.append('<polygon data-horizon="custom" points="'+points(sky['horizon'])+'" fill="#100e09" fill-rule="evenodd" stroke="#75613c" stroke-width=".6"/>')
    for i, track in enumerate(sky['tracks']):
        color = COLORS[track.get('color_index', i)%len(COLORS)]
        for bright in (False, True):
            groups, group = [], []
            for p in track['points']:
                if p and (not bright or p['planned']):
                    group.append(p['xy'])
                else:
                    if group: groups.append(group)
                    group = []
            if group: groups.append(group)
            for g in groups:
                parts.append(f'<polyline class="{"planned-arc" if bright else "track"}" points="{points(g)}" stroke="{color}"/>')
        active = [p for p in track['points'] if p and p['planned']]
        if active:
            p = active[len(active)//2]['xy']
            parts.append(f'<text x="{p[0]}" y="{p[1]-8}" text-anchor="middle" fill="{color}" font-size="10">{escape(track["target"])}</text>')
        valid = [p for p in track['points'] if p]
        if valid and min(abs((timestamp(p['at'])-now).total_seconds()) for p in valid) <= 600:
            p = min(valid, key=lambda p: abs((timestamp(p['at'])-now).total_seconds()))['xy']
            parts.append(f'<circle cx="{p[0]}" cy="{p[1]}" r="4" fill="none" stroke="{color}"/>')
    moon = sky['moon_points']
    if moon and min(abs((timestamp(p['at'])-now).total_seconds()) for p in moon) <= 600:
        p = min(moon, key=lambda p: abs((timestamp(p['at'])-now).total_seconds()))['xy']
        parts.append(f'<circle cx="{p[0]}" cy="{p[1]}" r="6" fill="#ece6d6"/><text x="{p[0]+9}" y="{p[1]}" fill="#ece6d6" font-size="10">Moon</text>')
    for x,y,label in ((250,22,'N'),(18,255,'E'),(482,255,'W'),(250,489,'S')):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="middle" fill="#d8b56a" font-size="16">{label}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def render_page(data):
    events = data['sky']['events']
    headline = 'Darkness '+clock(events.get('dark_start'))+'–'+clock(events.get('dark_end'))+'.'
    moon = data['sky'].get('moon_illumination')
    text = f"Moon illumination: {moon*100:.0f}%. " if moon is not None else 'Moon illumination unknown. '
    text += 'Moon sets '+clock(events.get('moonset'))+'; rises '+clock(events.get('moonrise'))+'. Times are site-local (UTC-7).'
    names = list(dict.fromkeys(t['target'] for t in data['tonight']))
    colors = {name: COLORS[i%len(COLORS)] for i,name in enumerate(names)}
    return ENV.get_template('observatory.html').render(d=data, hours=hours, clock=clock, target_url=target_url,
           progress=progress, colors=colors, dome=dome(data['sky'], timestamp(data['as_of'])), headline=headline, sky_text=text)
