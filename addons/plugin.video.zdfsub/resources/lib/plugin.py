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
from .zdfapi import CHANNELS, GENRES, SECTIONS, ZDF, ZDFError, http, log, pick_stream

ADDON = xbmcaddon.Addon()
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
TEMP = xbmcvfs.translatePath('special://temp/zdfsub')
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


def flags(it):
    f = []
    if it.get('ut'):
        f.append('UT')
    if it.get('geo') and it['geo'] not in ('NONE', 'none'):
        f.append(it['geo'])
    if it.get('fsk_blocked'):
        f.append('22h+')
    return (' [COLOR grey][%s][/COLOR]' % ', '.join(f)) if f else ''


def video_label(it, with_series=False):
    s, e = it.get('season'), it.get('episode')
    se = ''
    if e is not None:
        se = ('S%02dE%02d' % (s, e)) if isinstance(s, int) and s < 100 else ('%s/%02d' % (s, e) if s else '%02d.' % e)
    parts = []
    if with_series and it.get('series'):
        parts.append(it['series'])
    if se:
        parts.append(se)
    parts.append(it['title'])
    return ' – '.join(parts) + flags(it)


def add_video_item(it, with_series=False):
    label = video_label(it, with_series)
    li = xbmcgui.ListItem(label)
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
    xbmcplugin.addDirectoryItem(HANDLE, url_for(mode='play', id=it['canonical']), li, False)


def add_collection_item(it):
    extra = ''
    if it.get('seasons') and it['seasons'] > 1:
        extra = ' [COLOR grey](%s évad)[/COLOR]' % it['seasons']
    elif it.get('episodes'):
        extra = ' [COLOR grey](%s rész)[/COLOR]' % it['episodes']
    add_dir(it['title'] + extra, {'mode': 'collection', 'id': it['canonical']}, it.get('plot') or '',
            it.get('image'), fav_context(it['canonical'], it['title'], it.get('image')))


def list_items(items, with_series=False):
    for it in items:
        if it['kind'] == 'video':
            add_video_item(it, with_series)
        else:
            add_collection_item(it)


def fav_context(canonical, title, image):
    return [('Hozzáadás a kedvencekhez', 'RunPlugin(%s)' % url_for(
        mode='fav_add', id=canonical, title=title, image=image or ''))]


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
        add_dir(name, {'mode': 'cat', 'slug': slug})
    add_dir('Műfajok', {'mode': 'catlist', 'which': 'genres'})
    add_dir('Csatornák (ZDFneo, 3sat, ARTE …)', {'mode': 'catlist', 'which': 'channels'})
    add_dir('Kedvenc sorozataim / filmjeim', {'mode': 'favorites'})
    add_dir('Korábbi keresések', {'mode': 'history'})
    add_dir('ZDF link megnyitása (zdf.de címről)', {'mode': 'open_url'})
    add_dir('Beállítások', {'mode': 'settings'})
    end('files')


def catlist(which):
    for name, slug in (GENRES if which == 'genres' else CHANNELS):
        add_dir(name, {'mode': 'cat', 'slug': slug})
    end('files')


def category(slug, cursor=None):
    items, nxt = api.category_items(slug, cursor)
    list_items(items)
    if nxt:
        next_page({'mode': 'cat', 'slug': slug, 'cursor': nxt})
    end('tvshows')


def az():
    for title, idx in api.az_letters():
        add_dir(title, {'mode': 'az_letter', 'idx': idx})
    end('files')


def az_letter(idx, cursor=None):
    items, nxt = api.az_items(idx, cursor)
    list_items(items)
    if nxt:
        next_page({'mode': 'az_letter', 'idx': idx, 'cursor': nxt})
    end('tvshows')


def do_search(q=None, cursor=None):
    if not q:
        kb = xbmc.Keyboard('', 'Keresés a ZDF Mediathekben')
        kb.doModal()
        if not kb.isConfirmed() or not kb.getText().strip():
            return end()
        q = kb.getText().strip()
        hist = [h for h in load_json(HIST_FILE, []) if h != q]
        save_json(HIST_FILE, [q] + hist[:19])
    items, nxt = api.search(q, cursor)
    if not items:
        xbmcgui.Dialog().notification('ZDF', 'Nincs találat: %s' % q, xbmcgui.NOTIFICATION_INFO)
    # series/films first, single episodes after
    list_items([i for i in items if i['kind'] == 'collection'] + [i for i in items if i['kind'] == 'video'],
               with_series=True)
    if nxt:
        next_page({'mode': 'search', 'q': q, 'cursor': nxt})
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
    xbmcgui.Dialog().notification('ZDF', 'Kedvencekhez adva: %s' % title, xbmcgui.NOTIFICATION_INFO, 3000)


def fav_del(cid):
    save_json(FAV_FILE, [f for f in load_json(FAV_FILE, []) if f['id'] != cid])
    xbmc.executebuiltin('Container.Refresh')


def open_url():
    kb = xbmc.Keyboard('https://www.zdf.de/', 'ZDF sorozat- vagy videólink')
    kb.doModal()
    if not kb.isConfirmed():
        return end()
    canonical, final = api.resolve_url(kb.getText().strip())
    if '/video/' in final or '/play/' in final:
        add_video_item({'kind': 'video', 'canonical': canonical, 'title': 'Lejátszás: %s' % canonical})
        return end()
    collection(canonical)


def _episode_listing(cid, c, page):
    direction = 'ASC'
    eps = c['episodes']
    nums = [e['episode'] for e in eps if isinstance(e.get('episode'), int)]
    if len(nums) > 1 and nums[0] > nums[-1]:
        direction = 'DESC'
    for e in eps:
        add_video_item(e)
    if page and page.get('cursor') and page.get('season_id'):
        next_page({'mode': 'more', 'id': cid, 'sid': page['season_id'], 'cursor': page['cursor'],
                   'dir': direction, 'series': c['title']})


def collection(cid):
    c = api.collection_page(cid)
    seasons = c['seasons']
    if len(seasons) > 1:
        ctx = fav_context(cid, c['title'], c['image'])
        for s in seasons:
            label = s.get('title') or ('Staffel %s' % s.get('number'))
            if s.get('count'):
                label += ' [COLOR grey](%s rész)[/COLOR]' % s['count']
            add_dir(label, {'mode': 'season', 'id': cid, 'num': s.get('number')}, c['plot'], c['image'], ctx)
        return end('seasons')
    if c['episodes']:
        _episode_listing(cid, c, c['page'])
        return end('episodes')
    # films / collections without seasons: everything playable on the page
    for v in c['videos']:
        v['series'] = v.get('series') or ''
        add_video_item(v)
    if not c['videos']:
        xbmcgui.Dialog().notification('ZDF', 'Ezen az oldalon nincs lejátszható videó', xbmcgui.NOTIFICATION_INFO)
    end('movies')


def season(cid, num):
    c = api.collection_page(cid, num)
    if not c['episodes']:
        xbmcgui.Dialog().notification('ZDF', 'Ebben az évadban most nincs elérhető rész', xbmcgui.NOTIFICATION_INFO)
    _episode_listing(cid, c, c['page'])
    end('episodes')


def more(cid, sid, cursor, direction, series):
    eps, nxt = api.more_episodes(cid, sid, cursor, direction)
    for e in eps:
        e['series'] = e.get('series') or series
        add_video_item(e)
    if nxt:
        next_page({'mode': 'more', 'id': cid, 'sid': sid, 'cursor': nxt, 'dir': direction, 'series': series})
    end('episodes')


# ---------------------------------------------------------------- playback
def play(canonical):
    v = api.video(canonical)
    ptmds = []
    for p in v['ptmd']:
        try:
            p = dict(p)
            p['data'] = api.ptmd(p['url'], p.get('template'))
            ptmds.append(p)
        except Exception as e:
            log('PTMD failed %s: %s' % (p['url'], e))
    has_ia = xbmc.getCondVisibility('System.HasAddon(inputstream.adaptive)')
    setting = int(ADDON.getSetting('stream_mode') or 0)
    # 0 = automatic: HLS through inputstream.adaptive when installed (its CDN works where the MP4 CDN
    #     fails with "SSL connect error" on some Android Kodi builds), otherwise direct MP4
    mode = 'mp4' if setting == 1 or (setting == 0 and not has_ia) else 'hls'
    url, kind, captions = pick_stream(ptmds, mode, ADDON.getSetting('audio_lang') or 'deu',
                                      setting_bool('audio_desc'))
    log('Playing %s stream: %s' % (kind, url[:160]))
    captions = (v.get('captions') or []) + captions
    duration = None
    for p in ptmds:
        dur = (((p['data'].get('attributes') or {}).get('duration') or {}).get('value'))
        if dur:
            duration = float(dur) / 1000.0
            break

    li = xbmcgui.ListItem(v['title'], path=url)
    li.setInfo('video', {'title': v['title'], 'plot': v['plot'], 'tvshowtitle': v.get('series') or '',
                         'season': v.get('season') or 0, 'episode': v.get('episode') or 0})
    if v.get('image'):
        li.setArt({'thumb': v['image'], 'fanart': v['image']})
    if kind == 'hls':
        li.setMimeType('application/vnd.apple.mpegurl')
        li.setContentLookup(False)
        if has_ia:
            li.setProperty('inputstream', 'inputstream.adaptive')
            if int(xbmc.getInfoLabel('System.BuildVersion')[:2] or 0) < 21:
                li.setProperty('inputstream.adaptive.manifest_type', 'hls')
    else:
        li.setMimeType('video/mp4')
        li.setContentLookup(False)

    srt_files = []
    if setting_bool('subs_enabled') and captions:
        srt_files = fetch_subtitles(v, captions, duration)
        if srt_files:
            li.setSubtitles(srt_files)
    elif setting_bool('subs_enabled'):
        log('No captions for %s' % canonical)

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
    pref = ADDON.getSetting('subs_lang') or 'deu'
    base = subs.nice_filename(video)
    files = []
    save_dir = ADDON.getSetting('subs_folder') if setting_bool('subs_save') else ''
    for i, c in enumerate(subs.rank_captions(captions, pref)):
        try:
            raw, _ = http(c['uri'], raw=True)
            srt = subs.to_srt(raw, c['format'], c['uri'], duration)
            if not srt.strip():
                continue
            l2 = subs.lang2(c['language'])
            suffix = '.%s' % l2 + ('.hoh' if c['class'] == 'hoh' else '')
            path = os.path.join(TEMP, '%s%s.srt' % (base, suffix))
            with open(path, 'w', encoding='utf-8') as f:
                f.write(srt)
            files.append(path)
            if save_dir and i == 0:
                target = save_dir.rstrip('/\\') + '/' + base + '.srt'
                if not xbmcvfs.copy(path, target):
                    log('Could not copy subtitle to %s' % target)
                else:
                    xbmcgui.Dialog().notification('ZDF', 'Felirat mentve: %s.srt' % base,
                                                  xbmcgui.NOTIFICATION_INFO, 3000)
        except Exception as e:
            log('Subtitle %s failed: %s' % (c.get('uri'), e))
    return files


# ---------------------------------------------------------------- router
def run(argv):
    global BASE, HANDLE, api
    BASE, HANDLE = argv[0], int(argv[1])
    p = dict(parse_qsl(argv[2][1:]))
    api = ZDF(PROFILE)
    mode = p.get('mode')
    try:
        if not mode:
            root()
        elif mode == 'search':
            do_search(p.get('q'), p.get('cursor'))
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
        elif mode == 'az':
            az()
        elif mode == 'az_letter':
            az_letter(p['idx'], p.get('cursor'))
        elif mode == 'cat':
            category(p['slug'], p.get('cursor'))
        elif mode == 'catlist':
            catlist(p['which'])
        elif mode == 'collection':
            collection(p['id'])
        elif mode == 'season':
            season(p['id'], p.get('num'))
        elif mode == 'more':
            more(p['id'], p['sid'], p['cursor'], p.get('dir', 'ASC'), p.get('series', ''))
        elif mode == 'play':
            play(p['id'])
        elif mode == 'settings':
            ADDON.openSettings()
    except ZDFError as e:
        xbmcgui.Dialog().ok('ZDF', str(e))
        if mode == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
    except Exception as e:
        log(traceback.format_exc())
        msg = str(e)
        if '403' in msg or '451' in msg:
            msg = 'A ZDF elutasította a kérést (%s). Lehet, hogy a műsor csak Németországból érhető el.' % msg
        xbmcgui.Dialog().notification('ZDF hiba', msg[:120], xbmcgui.NOTIFICATION_ERROR, 6000)
        if mode == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
