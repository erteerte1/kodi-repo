# -*- coding: utf-8 -*-
"""Starting playback through the source add-on, with fallback to the next source.

The plugin calls launch() with one or more prepared entries. The service
notices when a start fails (error or nothing playing after FALLBACK_WAIT
seconds) and calls launch() with the remaining entries.
"""
import json, time
import xbmc, xbmcgui

NOWPLAYING = 'magyarstream.v5.nowplaying'
FALLBACK_WAIT = 40          # seconds a source may take to resolve and start
WIN = xbmcgui.Window(10000)


def launch(infos):
    if not infos:
        return False
    info = dict(infos[0])
    info['t'] = time.time()
    info['fallback'] = list(infos[1:])
    WIN.setProperty(NOWPLAYING, json.dumps(info, ensure_ascii=False))
    if info.get('source') == 'local' and info.get('local_id') and info.get('kind') in ('movie', 'episode'):
        from core import rpc
        rpc('Player.Open', {'item': {info['kind'] + 'id': int(info['local_id'])}, 'options': {'resume': bool(info.get('resume'))}})
    else:
        xbmc.executebuiltin('PlayMedia(%s)' % info['path'])
    return True


def pending():
    try:
        return json.loads(WIN.getProperty(NOWPLAYING) or 'null')
    except ValueError:
        return None


def try_next(reason=''):
    """Start the next source of the pending playback, if there is one."""
    info = pending()
    if not info or not info.get('fallback'):
        WIN.clearProperty(NOWPLAYING)
        return False
    nxt = info['fallback'][0]
    head = {'nem indult el': 'A lejátszás nem indult el', 'lejátszási hiba': 'Lejátszási hiba'}.get(reason, 'Nem sikerült')
    xbmcgui.Dialog().notification('Magyar Stream', '%s (%s). Következő forrás: %s' % (head, info.get('source_name', ''), nxt.get('source_name', '')), time=5000)
    return launch(info['fallback'])
