"""Isolated read-only Today page; existing web pages and actions are unchanged."""
import json
import sqlite3
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from nas_server.target_status import snapshot

router = APIRouter()


def load_folios(directory):
    result = {}
    for path in Path(directory).glob('*.json'):
        try:
            data = json.loads(path.read_text())
            if isinstance(data, dict) and isinstance(data.get('target'), str):
                result[data['target']] = data
        except (OSError, ValueError):
            continue  # absent/invalid folio remains an unknown goal
    return result


def current_snapshot():
    from nas_server.config import settings
    from nas_server.stacker import get_all_stack_statuses
    from nas_server.auto_process import get_all_autoprocess_statuses
    warnings = []
    jobs = []
    for label, getter in [('Stack', get_all_stack_statuses), ('Processing', get_all_autoprocess_statuses)]:
        try:
            jobs.extend(getter())
        except Exception:
            warnings.append(label + ' live status unavailable; inspect the queue')
    data = snapshot(settings['db_path'], load_folios(Path(__file__).parent / 'target_folios'), live_jobs=jobs)
    data['warnings'] = warnings
    return data


def current_tonight():
    from nas_server.config import settings
    from nas_server.observatory_tonight import read_archive, tonight
    return tonight(current_snapshot(), read_archive(settings['db_path']), settings)


def render(data):
    # Legacy snapshot callers remain supported without reading global settings.
    from nas_server.observatory_tonight import tonight
    from nas_server.observatory_page import render_page
    if 'tonight' not in data:
        data = tonight(data, {}, {})
    return render_page(data)


@router.get('/observatory', response_class=HTMLResponse)
def today():
    try:
        return render(current_tonight())
    except (OSError, ValueError, sqlite3.Error):
        return HTMLResponse('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Observatory unavailable</title><h1>Observatory data unavailable</h1><p>Try again or <a href="/home">open the library home page</a>.</p></html>', status_code=503)


@router.get('/observatory/status')
def status():
    return current_snapshot()


@router.get('/observatory/tonight')
def tonight_status():
    return current_tonight()
