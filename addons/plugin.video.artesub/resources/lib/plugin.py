# -*- coding: utf-8 -*-
import json
import os
import traceback
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from . import subtitles as subs
from .arteapi import CATEGORIES, LANGS, Arte, ArteError, fetch_hls_vtt, hls_subtitle_tracks, log

ADDON = xbmcaddon.Addon()
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
TEMP = xbmcvfs.translatePath('special://temp/artesub')
for d in (PROFILE, TEMP):
    if not xbmcvfs.exists(d):
        xbmcvfs.mkdirs(d)
FAV_FILE = os.path.join(PROFILE, 'favorites.json')
HIST_FILE = os.path.join(PROFILE, 'search_history.json')

BASE, HANDLE, api = None, -1, None


def url_for(**kw):
    return BASE + '?' + urlencode(kw)


def setting_bool(k):
    return ADDON.getSetting(k) == 'true'


def load_json(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- list helpers
def add_dir(label, query, plot='', image=None, context=None):
    li = xbmcgui.ListItem(label)
    li.setInfo('video', {'title': label, 'plot': plot})
    if image:
        li.setArt({'thumb': image, 'poster': image, 'fanart': image})
    if context:
        li.addContextMenuItems(context)
    xbmcplugin.addDirectoryItem(HANDLE, url_for(**query), li, True)


def fav_context(cid, title, image):
    return [('Hozzáadás a kedvencekhez', 'RunPlugin(%s)' % url_for(mode='fav_add', id=cid, title=title,
                                                                      image=image or ''))]


def add_video_item(it, series='', season=None):
    title = it['title']
    if it.get('subtitle') and it['subtitle'] not in title:
        title = '%s – %s' % (title, it['subtitle']) if not series else it['subtitle']
    label = title
    if series and it.get('episode') is not None:
        label = ('S%02dE%02d – ' % (season or 1, it['episode'])) + title
    li = xbmcgui.ListItem(label)
    info = {'title': title, 'plot': it.get('plot') or '', 'mediatype': 'episode' if series else 'movie'}
    if series:
        info.update({'tvshowtitle': series, 'season': season or 1})
        if it.get('episode') is not None:
            info['episode'] = it['episode']
    if isinstance(it.get('duration'), int):
        info['duration'] = it['duration']
    li.setInfo('video', info)
    if it.get('image'):
        li.setArt({'thumb': it['image'], 'fanart': it['image']})
    li.setProperty('IsPlayable', 'true')
    q = {'mode': 'play', 'id': it['id']}
    if series:
        q.update({'series': series, 's': season or 1, 'e': it.get('episode') or ''})
    xbmcplugin.addDirectoryItem(HANDLE, url_for(**q), li, False)


def list_items(items):
    for it in items:
        if it['kind'] == 'video':
            add_video_item(it)
        elif it['kind'] == 'collection':
            add_dir(it['title'], {'mode': 'collection', 'id': it['id']}, it.get('plot') or '', it.get('image'),
                    fav_context(it['id'], it['title'], it.get('image')))
        else:
            add_dir('» ' + it['title'], {'mode': 'page', 'code': it['id']}, it.get('plot') or '', it.get('image'))


def next_page(query):
    add_dir('[I]Következő oldal >>[/I]', query)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE)


# ---------------------------------------------------------------- views
def root():
    add_dir('[B]Keresés[/B]', {'mode': 'search'})
    li = xbmcgui.ListItem('ARTE élő adás')
    li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url_for(mode='play', id='LIVE'), li, False)
    add_dir('ARTE kezdőlap', {'mode': 'page', 'code': 'HOME'})
    for name, code in CATEGORIES:
        add_dir(name, {'mode': 'page', 'code': code})
    add_dir('Kedvenc sorozataim / gyűjteményeim', {'mode': 'favorites'})
    add_dir('Korábbi keresések', {'mode': 'history'})
    add_dir('ARTE link megnyitása (arte.tv címről)', {'mode': 'open_url'})
    add_dir('Beállítások', {'mode': 'settings'})
    end('files')


def render_zones(zones):
    if len(zones) == 1:
        z = zones[0]
        list_items(z['items'])
        if z['next']:
            next_page({'mode': 'zone', 'zid': z['id'], 'p': z['next']})
        return end('tvshows')
    for z in zones:
        img = next((i.get('image') for i in z['items'] if i.get('image')), None)
        add_dir(z['title'] or 'Továbbiak', {'mode': 'zone', 'zid': z['id'], 'p': 1}, image=img)
    end('files')


def page(code):
    p = api.page(code)
    if not p['zones']:
        xbmcgui.Dialog().notification('ARTE', 'Ezen az oldalon nincs tartalom', xbmcgui.NOTIFICATION_INFO)
    render_zones(p['zones'])


def zone(zid, p):
    items, nxt = api.zone(zid, int(p))
    list_items(items)
    if nxt:
        next_page({'mode': 'zone', 'zid': zid, 'p': nxt})
    end('tvshows')


def collection(cid):
    seasons, meta = api.seasons(cid)
    if len(seasons) > 1:
        ctx = fav_context(cid, meta.get('title') or cid, None)
        for i, (sid, title) in enumerate(seasons, 1):
            add_dir(title, {'mode': 'season', 'id': sid, 'series': meta.get('title') or '', 's': i},
                    meta.get('plot') or '', context=ctx)
        return end('seasons')
    target = seasons[0][0] if seasons else cid
    pl = api.playlist(target)
    series = meta.get('title') or pl['title'] if seasons or pl['items'] else ''
    if pl['items']:
        for it in pl['items']:
            add_video_item(it, series=series or pl['title'], season=1)
        return end('episodes')
    zones = api.program_zones(cid)
    if zones:
        return render_zones(zones)
    xbmcgui.Dialog().notification('ARTE', 'Ebben a gyűjteményben most nincs elérhető videó', xbmcgui.NOTIFICATION_INFO)
    end()


def season(sid, series, s):
    pl = api.playlist(sid)
    for it in pl['items']:
        add_video_item(it, series=series or pl['title'], season=int(s))
    end('episodes')


def do_search(q=None, p=1, zid=None):
    if not q:
        kb = xbmc.Keyboard('', 'Keresés az ARTE-n')
        kb.doModal()
        if not kb.isConfirmed() or not kb.getText().strip():
            return end()
        q = kb.getText().strip()
        hist = [h for h in load_json(HIST_FILE, []) if h != q]
        save_json(HIST_FILE, [q] + hist[:19])
    p = int(p)
    items, nxt, zid = api.search(q, p, zid)
    if not items:
        xbmcgui.Dialog().notification('ARTE', 'Nincs találat: %s' % q, xbmcgui.NOTIFICATION_INFO)
    list_items([i for i in items if i['kind'] != 'video'] + [i for i in items if i['kind'] == 'video'])
    if nxt and zid:
        next_page({'mode': 'search', 'q': q, 'p': nxt, 'zid': zid})
    end()


def history():
    for q in load_json(HIST_FILE, []):
        add_dir(q, {'mode': 'search', 'q': q})
    end('files')


def favorites():
    for f in load_json(FAV_FILE, []):
        ctx = [('Törlés a kedvencekből', 'RunPlugin(%s)' % url_for(mode='fav_del', id=f['id']))]
        add_dir(f['title'], {'mode': 'collection', 'id': f['id']}, image=f.get('image') or None, context=ctx)
    end('tvshows')


def fav_add(cid, title, image):
    favs = [f for f in load_json(FAV_FILE, []) if f['id'] != cid]
    favs.insert(0, {'id': cid, 'title': title, 'image': image})
    save_json(FAV_FILE, favs)
    xbmcgui.Dialog().notification('ARTE', 'Kedvencekhez adva: %s' % title, xbmcgui.NOTIFICATION_INFO, 3000)


def fav_del(cid):
    save_json(FAV_FILE, [f for f in load_json(FAV_FILE, []) if f['id'] != cid])
    xbmc.executebuiltin('Container.Refresh')


def open_url():
    import re
    kb = xbmc.Keyboard('https://www.arte.tv/de/videos/', 'ARTE link')
    kb.doModal()
    if not kb.isConfirmed():
        return end()
    m = re.search(r'/((?:RC|PL)-\d+|\d{6}-\d{3}-[A-Z])', kb.getText())
    if not m:
        xbmcgui.Dialog().ok('ARTE', 'Ebben a linkben nem találok ARTE videó- vagy gyűjteményazonosítót.')
        return end()
    ident = m.group(1)
    if ident.startswith(('RC-', 'PL-')):
        return collection(ident)
    add_video_item({'kind': 'video', 'id': ident, 'title': 'Lejátszás: %s' % ident})
    end()


# ---------------------------------------------------------------- playback
def play(pid, series='', s='', e=''):
    v = api.video(pid)
    if series:
        v['series'] = series
    if s:
        v['season'] = int(s)
    if e:
        v['episode'] = int(e)
    has_ia = xbmc.getCondVisibility('System.HasAddon(inputstream.adaptive)')
    li = xbmcgui.ListItem(v['title'], path=v['url'])
    li.setInfo('video', {'title': v['title'], 'plot': v['plot'], 'tvshowtitle': v.get('series') or '',
                         'season': v.get('season') or 0, 'episode': v.get('episode') or 0})
    if v.get('image'):
        li.setArt({'thumb': v['image'], 'fanart': v['image']})
    li.setMimeType('application/vnd.apple.mpegurl')
    li.setContentLookup(False)
    if has_ia:
        li.setProperty('inputstream', 'inputstream.adaptive')
        if int(xbmc.getInfoLabel('System.BuildVersion')[:2] or 0) < 21:
            li.setProperty('inputstream.adaptive.manifest_type', 'hls')

    want_external = setting_bool('subs_external') or not has_ia
    save_dir = ADDON.getSetting('subs_folder') if setting_bool('subs_save') else ''
    srt_files = []
    if (want_external or save_dir) and not v['live']:
        srt_files = fetch_subtitles(v, save_dir)
        if want_external and srt_files:
            li.setSubtitles(srt_files)

    xbmcplugin.setResolvedUrl(HANDLE, True, li)

    if setting_bool('subs_autoshow'):
        player = xbmc.Player()
        for _ in range(60):
            if player.isPlayingVideo():
                break
            xbmc.sleep(500)
        xbmc.sleep(2000)
        try:
            pref = (ADDON.getSetting('subs_lang') or 'de')[:2].lower()
            streams = player.getAvailableSubtitleStreams() or []
            idx = next((i for i, s_ in enumerate(streams) if s_.lower().startswith(pref)), None)
            if idx is not None:
                player.setSubtitleStream(idx)
            if streams:
                player.showSubtitles(True)
        except Exception as ex:
            log('subtitle switch failed: %s' % ex)


def fetch_subtitles(v, save_dir):
    pref = (ADDON.getSetting('subs_lang') or 'de')[:2].lower()
    want_sdh = setting_bool('subs_sdh')
    try:
        tracks = [t for t in hls_subtitle_tracks(v['url']) if not t['forced']]
    except Exception as e:
        log('HLS subtitle parse failed: %s' % e)
        return []
    if not tracks:
        log('No subtitle tracks for %s' % v['id'])
        return []
    tracks.sort(key=lambda t: (not t['language'].startswith(pref), t['sdh'] != want_sdh))
    base = subs.nice_filename(v)
    files = []
    for i, t in enumerate(tracks[:3]):
        try:
            vtt = fetch_hls_vtt(t['uri'])
            srt = subs.vtt_to_srt(vtt)
            if not srt.strip():
                continue
            suffix = '.%s' % subs.lang2(t['language']) + ('.sdh' if t['sdh'] else '')
            path = os.path.join(TEMP, '%s%s.srt' % (base, suffix))
            with open(path, 'w', encoding='utf-8') as f:
                f.write(srt)
            files.append(path)
            if save_dir and i == 0:
                target = save_dir.rstrip('/\\') + '/' + base + '.srt'
                if xbmcvfs.copy(path, target):
                    xbmcgui.Dialog().notification('ARTE', 'Felirat mentve: %s.srt' % base,
                                                  xbmcgui.NOTIFICATION_INFO, 3000)
                else:
                    log('Could not copy subtitle to %s' % target)
        except Exception as e:
            log('Subtitle %s failed: %s' % (t['uri'], e))
    return files


# ---------------------------------------------------------------- router
def run(argv):
    global BASE, HANDLE, api
    BASE, HANDLE = argv[0], int(argv[1])
    p = dict(parse_qsl(argv[2][1:]))
    try:
        lang = LANGS[int(ADDON.getSetting('lang') or 0)]
    except (ValueError, IndexError):
        lang = 'de'
    api = Arte(lang)
    mode = p.get('mode')
    try:
        if not mode:
            root()
        elif mode == 'search':
            do_search(p.get('q'), p.get('p', 1), p.get('zid'))
        elif mode == 'history':
            history()
        elif mode == 'favorites':
            favorites()
        elif mode == 'fav_add':
            fav_add(p['id'], p.get('title', p['id']), p.get('image') or '')
        elif mode == 'fav_del':
            fav_del(p['id'])
        elif mode == 'open_url':
            open_url()
        elif mode == 'page':
            page(p['code'])
        elif mode == 'zone':
            zone(p['zid'], p.get('p', 1))
        elif mode == 'collection':
            collection(p['id'])
        elif mode == 'season':
            season(p['id'], p.get('series', ''), p.get('s', 1))
        elif mode == 'play':
            play(p['id'], p.get('series', ''), p.get('s', ''), p.get('e', ''))
        elif mode == 'settings':
            ADDON.openSettings()
    except ArteError as e:
        xbmcgui.Dialog().ok('ARTE', str(e))
        if mode == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
    except Exception as e:
        log(traceback.format_exc())
        msg = str(e)
        if '403' in msg or '451' in msg:
            msg = 'Az ARTE elutasította a kérést (%s). Lehet, hogy a műsor innen nem érhető el.' % msg
        xbmcgui.Dialog().notification('ARTE hiba', msg[:120], xbmcgui.NOTIFICATION_ERROR, 6000)
        if mode == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
