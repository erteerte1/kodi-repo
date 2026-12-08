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
from .ardapi import ARD, ARDError, CHANNELS, SECTIONS, http, log, pick_stream

ADDON = xbmcaddon.Addon()
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
TEMP = xbmcvfs.translatePath('special://temp/ardsub')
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


def fav_context(href, title, image):
    return [('Hozzáadás a kedvencekhez', 'RunPlugin(%s)' % url_for(
        mode='fav_add', href=href, title=title, image=image or ''))]


def video_label(it, with_series=False):
    s, e = it.get('season'), it.get('episode')
    parts = []
    if with_series and it.get('series') and it['series'] not in it['title']:
        parts.append(it['series'])
    if e is not None:
        parts.append('S%02dE%02d' % (s or 0, e))
    parts.append(it['title'])
    return ' – '.join(parts)


def add_video_item(it, with_series=False):
    li = xbmcgui.ListItem(video_label(it, with_series))
    info = {'title': it['title'], 'plot': it.get('plot') or '',
            'mediatype': 'episode' if it.get('episode') is not None else 'movie'}
    if it.get('series'):
        info['tvshowtitle'] = it['series']
    for k in ('season', 'episode', 'duration'):
        if isinstance(it.get(k), int):
            info[k] = it[k]
    if it.get('date'):
        info['aired'] = info['premiered'] = it['date']
    li.setInfo('video', info)
    if it.get('image'):
        li.setArt({'thumb': it['image'], 'fanart': it['image']})
    li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url_for(mode='play', id=it['id']), li, False)


def list_items(items, with_series=False):
    for it in items:
        if it['kind'] == 'video':
            add_video_item(it, with_series)
        elif it['kind'] == 'show':
            extra = ' [COLOR grey](%s évad)[/COLOR]' % len(it['seasons']) if len(it.get('seasons') or []) > 1 else ''
            add_dir(it['title'] + extra, {'mode': 'show', 'href': it['href']}, it.get('plot') or '', it.get('image'),
                    fav_context(it['href'], it['title'], it.get('image')))
        else:
            add_dir(it['title'], {'mode': 'page', 'href': it['href']}, it.get('plot') or '', it.get('image'))


def next_page(query):
    add_dir('[I]Következő oldal >>[/I]', query)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE)


# ---------------------------------------------------------------- views
def root():
    add_dir('[B]Keresés[/B]', {'mode': 'search'})
    add_dir('Sendungen A–Z', {'mode': 'az'})
    for name, slug in SECTIONS:
        add_dir(name, {'mode': 'section', 'slug': slug})
    add_dir('Adók (Das Erste, BR, WDR, ARTE …)', {'mode': 'channels'})
    add_dir('Kedvenc sorozataim / műsoraim', {'mode': 'favorites'})
    add_dir('Korábbi keresések', {'mode': 'history'})
    add_dir('ARD link megnyitása (ardmediathek.de címről)', {'mode': 'open_url'})
    add_dir('Beállítások', {'mode': 'settings'})
    end('files')


def channels():
    for name, client in CHANNELS:
        add_dir(name, {'mode': 'channel', 'client': client})
    end('files')


def render_page(p):
    widgets = p['widgets']
    if len(widgets) == 1:
        w = widgets[0]
        list_items(w['items'])
        if w['next'] and w['href']:
            next_page({'mode': 'widget', 'href': w['href'], 'p': w['next']})
        return end('tvshows')
    for w in widgets:
        if w['type'] == 'top_navigation':  # sub-sections, show inline
            for it in w['items']:
                if it['kind'] == 'page':
                    add_dir('» ' + it['title'], {'mode': 'page', 'href': it['href']}, image=it.get('image'))
            continue
        if not w['items'] and not w['href']:
            continue
        label = w['title'] or 'Továbbiak'
        if w.get('total'):
            label += ' [COLOR grey](%s)[/COLOR]' % w['total']
        img = next((i.get('image') for i in w['items'] if i.get('image')), None)
        add_dir(label, {'mode': 'widget', 'href': w['href'], 'p': 0}, image=img)
    end('files')


def widget(href, p):
    w = api.widget(href, int(p))
    list_items(w['items'])
    if w['next']:
        next_page({'mode': 'widget', 'href': href, 'p': w['next']})
    end('episodes')


def show(href):
    p = api.show(href)
    ws = p['widgets']
    if not setting_bool('show_ad_seasons'):
        ws = [w for w in ws if not w.get('ad')] or ws
    seasons = [w for w in ws if w.get('season')]
    others = [w for w in ws if not w.get('season')]
    ctx = fav_context(href, p['title'], p['image'])
    if len(seasons) <= 1:
        w = (seasons or others or [None])[0]
        if not w:
            return end()
        list_items(w['items'])
        if w['next'] and w['href']:
            next_page({'mode': 'widget', 'href': w['href'], 'p': w['next']})
        return end('episodes')
    for w in seasons:
        label = w['title'] + (' [COLOR grey](%s rész)[/COLOR]' % w['total'] if w.get('total') else '')
        add_dir(label, {'mode': 'widget', 'href': w['href'], 'p': 0}, p['plot'], p['image'], ctx)
    for w in others:
        label = 'Összes videó' if w['title'] == p['title'] else w['title']
        if w.get('total'):
            label += ' [COLOR grey](%s)[/COLOR]' % w['total']
        add_dir(label, {'mode': 'widget', 'href': w['href'], 'p': 0}, p['plot'], p['image'], ctx)
    end('seasons')


def do_search(q=None, p=0):
    if not q:
        kb = xbmc.Keyboard('', 'Keresés az ARD Mediathekben')
        kb.doModal()
        if not kb.isConfirmed() or not kb.getText().strip():
            return end()
        q = kb.getText().strip()
        hist = [h for h in load_json(HIST_FILE, []) if h != q]
        save_json(HIST_FILE, [q] + hist[:19])
    p = int(p)
    if p == 0:
        try:
            shows, _ = api.search(q, 'grouping', 0)
            list_items(shows)
        except Exception as e:
            log('show search failed: %s' % e)
    vids, nxt = api.search(q, 'vod', p)
    list_items(vids, with_series=True)
    if nxt:
        next_page({'mode': 'search', 'q': q, 'p': nxt})
    end()


def history():
    for q in load_json(HIST_FILE, []):
        add_dir(q, {'mode': 'search', 'q': q})
    end('files')


def favorites():
    for f in load_json(FAV_FILE, []):
        ctx = [('Törlés a kedvencekből', 'RunPlugin(%s)' % url_for(mode='fav_del', href=f['href']))]
        add_dir(f['title'], {'mode': 'show', 'href': f['href']}, image=f.get('image') or None, context=ctx)
    end('tvshows')


def fav_add(href, title, image):
    favs = [f for f in load_json(FAV_FILE, []) if f['href'] != href]
    favs.insert(0, {'href': href, 'title': title, 'image': image})
    save_json(FAV_FILE, favs)
    xbmcgui.Dialog().notification('ARD', 'Kedvencekhez adva: %s' % title, xbmcgui.NOTIFICATION_INFO, 3000)


def fav_del(href):
    save_json(FAV_FILE, [f for f in load_json(FAV_FILE, []) if f['href'] != href])
    xbmc.executebuiltin('Container.Refresh')


def open_url():
    kb = xbmc.Keyboard('https://www.ardmediathek.de/', 'ARD Mediathek link')
    kb.doModal()
    if not kb.isConfirmed():
        return end()
    kind, ref = api.resolve_url(kb.getText().strip())
    if kind == 'video':
        add_video_item({'kind': 'video', 'id': ref, 'title': 'Lejátszás'})
        return end()
    if kind == 'show':
        return show(ref)
    render_page(api.page(ref))


# ---------------------------------------------------------------- playback
def play(item_id):
    v = api.video(item_id)
    mode = int(ADDON.getSetting('stream_mode') or 0)
    url, kind = pick_stream(v, mode, setting_bool('audio_desc'), setting_bool('easy_speech'),
                            ADDON.getSetting('audio_lang') or 'deu')
    li = xbmcgui.ListItem(v['title'], path=url)
    li.setInfo('video', {'title': v['title'], 'plot': v['plot'], 'tvshowtitle': v.get('series') or '',
                         'season': v.get('season') or 0, 'episode': v.get('episode') or 0})
    if v.get('image'):
        li.setArt({'thumb': v['image'], 'fanart': v['image']})
    li.setContentLookup(False)
    if kind == 'hls':
        li.setMimeType('application/vnd.apple.mpegurl')
        if xbmc.getCondVisibility('System.HasAddon(inputstream.adaptive)'):
            li.setProperty('inputstream', 'inputstream.adaptive')
            if int(xbmc.getInfoLabel('System.BuildVersion')[:2] or 0) < 21:
                li.setProperty('inputstream.adaptive.manifest_type', 'hls')
    else:
        li.setMimeType('video/mp4')

    srt_files = []
    if setting_bool('subs_enabled') and not v['captions']:
        log('ARD provides no subtitles for %s' % item_id)
    if setting_bool('subs_enabled') and v['captions']:
        srt_files = fetch_subtitles(v, v['captions'], v.get('duration'))
        if srt_files:
            li.setSubtitles(srt_files)

    xbmcplugin.setResolvedUrl(HANDLE, True, li)

    if srt_files and setting_bool('subs_autoshow'):
        player = xbmc.Player()
        for _ in range(60):
            if player.isPlayingVideo():
                break
            xbmc.sleep(500)
        xbmc.sleep(1500)
        try:
            player.showSubtitles(True)
        except Exception:
            pass


def fetch_subtitles(video, captions, duration):
    """One SRT per language. For each language try WebVTT first, then EBU-TT, so a failing
    source does not lose the subtitle."""
    pref = (ADDON.getSetting('subs_lang') or 'deu').lower()
    groups = {}
    for c in captions:
        if not c.get('uri'):
            continue
        rank = 0 if 'vtt' in (c.get('format') or '') or c['uri'].endswith('.vtt') else 1
        groups.setdefault((c.get('language') or 'deu').lower(), []).append((rank, c))
    langs = sorted(groups, key=lambda l: not l.startswith(pref[:2]))
    base = subs.nice_filename(video)
    save_dir = ADDON.getSetting('subs_folder') if setting_bool('subs_save') else ''
    files = []
    for n, lang in enumerate(langs):
        for _, c in sorted(groups[lang], key=lambda x: x[0]):
            try:
                raw, _ = http(c['uri'], raw=True)
                srt = subs.to_srt(raw, c.get('format') or '', c['uri'], duration)
            except Exception as e:
                log('Subtitle source %s failed: %s' % (c['uri'], e))
                continue
            if not srt.strip():
                log('Subtitle source %s was empty' % c['uri'])
                continue
            path = os.path.join(TEMP, '%s.%s.srt' % (base, subs.lang2(lang)))
            with open(path, 'w', encoding='utf-8') as f:
                f.write(srt)
            files.append(path)
            if save_dir and n == 0:
                target = save_dir.rstrip('/\\') + '/' + base + '.srt'
                if xbmcvfs.copy(path, target):
                    xbmcgui.Dialog().notification('ARD', 'Felirat mentve: %s.srt' % base,
                                                  xbmcgui.NOTIFICATION_INFO, 3000)
                else:
                    log('Could not copy subtitle to %s' % target)
            break
        else:
            log('No usable subtitle source for language %s' % lang)
    if captions and not files:
        xbmcgui.Dialog().notification('ARD', 'A feliratot nem sikerült letölteni', xbmcgui.NOTIFICATION_WARNING, 4000)
    return files


# ---------------------------------------------------------------- router
def run(argv):
    global BASE, HANDLE, api
    BASE, HANDLE = argv[0], int(argv[1])
    p = dict(parse_qsl(argv[2][1:]))
    api = ARD()
    mode = p.get('mode')
    try:
        if not mode:
            root()
        elif mode == 'search':
            do_search(p.get('q'), p.get('p', 0))
        elif mode == 'history':
            history()
        elif mode == 'favorites':
            favorites()
        elif mode == 'fav_add':
            fav_add(p['href'], p.get('title', ''), p.get('image') or '')
        elif mode == 'fav_del':
            fav_del(p['href'])
        elif mode == 'open_url':
            open_url()
        elif mode == 'az':
            render_page(api.az())
        elif mode == 'section':
            render_page(api.section(p['slug']))
        elif mode == 'channels':
            channels()
        elif mode == 'channel':
            render_page(api.channel(p['client']))
        elif mode == 'page':
            render_page(api.page(p['href']))
        elif mode == 'widget':
            widget(p['href'], p.get('p', 0))
        elif mode == 'show':
            show(p['href'])
        elif mode == 'play':
            play(p['id'])
        elif mode == 'settings':
            ADDON.openSettings()
    except ARDError as e:
        xbmcgui.Dialog().ok('ARD', str(e))
        if mode == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
    except Exception as e:
        log(traceback.format_exc())
        msg = str(e)
        if '403' in msg or '451' in msg:
            msg = 'Az ARD elutasította a kérést (%s). Lehet, hogy a műsor csak Németországból érhető el.' % msg
        xbmcgui.Dialog().notification('ARD hiba', msg[:120], xbmcgui.NOTIFICATION_ERROR, 6000)
        if mode == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
