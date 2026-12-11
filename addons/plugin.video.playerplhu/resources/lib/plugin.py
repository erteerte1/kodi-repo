# -*- coding: utf-8 -*-
"""Player.pl – a TVN (lengyel kereskedelmi tévé) ingyenes, reklámmal támogatott archívuma és csatornái.

A player.pl nyilvános API-ját használja (platform=BROWSER), belépés nélkül. A fizetős (előfizetéses)
tartalmak jelölve vannak. Ha a részhez van lengyel felirat (WebVTT), SRT-be alakítja, betölti, és jelzi
a „Magyar felirat automatikusan” szolgáltatásnak fordításra.
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = 'plugin.video.playerplhu'
ICON = ADDON.getAddonInfo('icon')
BASE = 'https://player.pl'
API = BASE + '/playerapi'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/playerplhu/'
PAGE = 50

# (kategória-azonosító, slug, magyar név, leírás)
MAIN = [(1, 'seriale-online', 'Sorozatok (Seriale)', 'A TVN sorozatai és külföldi sorozatok'),
        (2, 'programy-online', 'Műsorok (Programy)', 'Szórakoztató és életmódműsorok (Kuchenne rewolucje, Top Model…)'),
        (96, 'news', 'Hírek (News)', 'Fakty, Kropka nad i és a többi hírműsor'),
        (3, 'filmy-online', 'Filmek (Filmy)', 'Filmek – nagy részük előfizetéses'),
        (4, 'bajki-dla-dzieci', 'Gyerekeknek (Dla dzieci)', 'Mesék, gyereksorozatok'),
        (5, 'strefa-sport', 'Sport', 'Sportműsorok'),
        (18, 'player-international', 'Player International', 'A külföldről is elérhető kínálat'),
        (23, 'ostatnio-dodane', 'Legutóbb feltöltött', 'Ostatnio dodane')]


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('Player.pl', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def profile_path(name):
    folder = xbmcvfs.translatePath(PROFILE)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


def http(url, timeout=25, raw=False):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': BASE + '/'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        body = e.read()
        if raw:
            raise
        try:
            return e.code, json.loads(body.decode('utf-8', 'replace'))
        except ValueError:
            return e.code, None
    if raw:
        return body
    return 200, json.loads(body.decode('utf-8', 'replace'))


def api(path, **params):
    params.setdefault('4K', 'true')
    params.setdefault('platform', 'BROWSER')
    q = urllib.parse.urlencode(params, doseq=True)
    code, data = http('%s%s%s%s' % (API, path, '&' if '?' in path else '?', q))
    if code != 200:
        raise RuntimeError((data or {}).get('code') or 'HTTP %d' % code)
    return data


def img(item, kind='pc'):
    try:
        images = item.get('images') or {}
        lst = images.get(kind) or images.get('pc') or images.get('smart_tv') or next(iter(images.values()))
        u = lst[0].get('mainUrl') or lst[0].get('url')
        return 'https:' + u if u.startswith('//') else u
    except Exception:
        return None


def add_item(label, url, plot='', icon=None, fanart=None, folder=True, playable=False, duration=None,
             date=None, cm=None, poster=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON, 'poster': poster or icon or ICON,
               'fanart': fanart or icon or ''})
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot or '')
    if duration:
        try:
            tag.setDuration(int(duration))
        except Exception:
            pass
    if date:
        try:
            tag.setYear(int(date))
        except Exception:
            pass
    if playable:
        li.setProperty('IsPlayable', 'true')
    if cm:
        li.addContextMenuItems(cm)
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def paid_mark(it):
    return ' ' + grey('(fizetős)') if it.get('payable') else ''


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'TVN, TVN 7, TTV és a többi csatorna (a legtöbb előfizetéses)')
    for cid, slug, name, plot in MAIN:
        add_item(name, url_for(m='main', c=cid, sl=slug, n=name), plot)
    add_item('[B]Keresés[/B]', url_for(m='search'), 'Sorozatok, műsorok és filmek keresése, korábbi keresésekkel')
    end('files')


def live():
    for it in api('/product/live/list') or []:
        add_item((it.get('title') or '').strip() + paid_mark(it),
                 url_for(m='play', v=it['id'], t='LIVE', n=it.get('title', '')), it.get('lead') or '', img(it),
                 folder=False, playable=True)
    end('files')


def main_menu(cid, slug, name):
    add_item('[B]Mind (A–Z)[/B]', url_for(m='list', sl=slug, sort='title', o=0, n=name), name)
    add_item('[B]Legújabbak[/B]', url_for(m='list', sl=slug, sort='createdAt', o=0, n=name), name)
    try:
        genres = api('/item/category/%s/genre/list' % cid)
    except Exception:
        genres = []
    for g in genres or []:
        add_item(g.get('name', ''), url_for(m='list', sl=slug, g=g['id'], sort='title', o=0, n=g.get('name', '')),
                 name)
    end('files')


def add_product(it):
    t = it.get('type')
    title = (it.get('title') or '').strip()
    plot = it.get('lead') or it.get('description') or ''
    pic = img(it)
    if t == 'SERIAL':
        add_item(title + paid_mark(it), url_for(m='serial', s=it['id'], n=title), plot, pic, pic)
    else:
        add_item(title + paid_mark(it), url_for(m='play', v=it['id'], t='MOVIE', n=title, tt=title), plot, pic, pic,
                 folder=False, playable=True, duration=it.get('duration'), date=it.get('year'))


def list_items(slug, genre, sort, offset, name):
    params = {'category[]': slug, 'firstResult': offset, 'maxResults': PAGE, 'sort': sort,
              'order': 'asc' if sort == 'title' else 'desc', 'country': 'PL'}
    if genre:
        params['genreId[]'] = genre
    data = api('/product/vod/list', **params)
    items = data.get('items') or []
    for it in items:
        add_product(it)
    total = (data.get('meta') or {}).get('totalCount') or 0
    if offset + PAGE < total:
        add_item('[B]Továbbiak » (%d / %d)[/B]' % (offset + PAGE, total),
                 url_for(m='list', sl=slug, g=genre or '', sort=sort, o=offset + PAGE, n=name))
    if not items:
        add_item(grey('Itt nincs műsor'), url_for(m='noop'), folder=False)
    end('tvshows')


def serial(sid, name):
    seasons = api('/product/vod/serial/%s/season/list' % sid)
    if len(seasons) == 1:
        return episodes(sid, seasons[0]['id'], name, seasons[0].get('number'))
    for s in seasons:
        label = s.get('title') or 'Évad %s' % s.get('number')
        if s.get('display'):
            label += '  ' + grey('(%s)' % s['display'])
        add_item(label, url_for(m='season', s=sid, se=s['id'], n=name, sn=s.get('number') or ''), name)
    if not seasons:
        add_item(grey('Ennek a műsornak most nincs megnézhető része'), url_for(m='noop'), folder=False)
    end('seasons')


def episodes(sid, season_id, name, season_no):
    eps = api('/product/vod/serial/%s/season/%s/episode/list' % (sid, season_id))
    for e in eps:
        sn = (e.get('season') or {}).get('number') or season_no or ''
        en = e.get('episode') or ''
        title = (e.get('title') or '').strip()
        label = ('S%sE%s' % (sn, en) if sn and en else '') + ((' – ' if sn and en else '') + title if title else '')
        label = label or name
        add_item(label + paid_mark(e), url_for(m='play', v=e['id'], t='MOVIE', n=name, tt=title or label, sn=sn,
                                               en=en), e.get('lead') or '', img(e), folder=False, playable=True,
                 duration=e.get('duration'))
    if not eps:
        add_item(grey('Ebben az évadban nincs rész'), url_for(m='noop'), folder=False)
    end('episodes')


# ---------------------------------------------------------------- keresés (előzményekkel)
def hist_load():
    try:
        with open(profile_path('keresesek.json'), encoding='utf-8') as f:
            return [h for h in json.load(f) if isinstance(h, str)]
    except Exception:
        return []


def hist_save(items):
    with open(profile_path('keresesek.json'), 'w', encoding='utf-8') as f:
        json.dump(items[:40], f, ensure_ascii=False)


def search_menu():
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Lengyel cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('Player.pl keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    data = api('/product/vod/search', keyword=q, maxResults=100)
    items = data.get('items') if isinstance(data, dict) else data
    for it in items or []:
        add_product(it)
    if not items:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('videos')


# ---------------------------------------------------------------- felirat
def _t(v):
    v = v.strip()
    p = v.split(':')
    try:
        if len(p) == 4:                                  # hh:mm:ss:ff (25 kép/mp)
            return int(p[0]) * 3600 + int(p[1]) * 60 + int(p[2]) + int(p[3]) / 25.0
        if len(p) == 3:
            return int(p[0]) * 3600 + int(p[1]) * 60 + float(p[2])
        if v.endswith('s'):
            return float(v[:-1])
    except ValueError:
        pass
    return 0.0


def _ts(x):
    ms = int(round(x * 1000))
    return '%02d:%02d:%02d,%03d' % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def ttml_to_srt(text):
    out = []
    for m in re.finditer(r'<(?:\w+:)?p\b([^>]*)>(.*?)</(?:\w+:)?p>', text, re.S):
        b = re.search(r'\bbegin="([^"]+)"', m.group(1))
        e = re.search(r'\bend="([^"]+)"', m.group(1))
        if not b or not e:
            continue
        body = re.sub(r'<(?:\w+:)?br\s*/?>', '\n', m.group(2))
        body = re.sub(r'<[^>]+>', '', body)
        body = body.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"') \
            .replace('&apos;', "'")
        body = '\n'.join(l.strip() for l in body.splitlines() if l.strip())
        if body:
            out.append('%d\n%s --> %s\n%s\n' % (len(out) + 1, _ts(_t(b.group(1))), _ts(_t(e.group(1))), body))
    return '\n'.join(out)


def vtt_to_srt(text):
    out = []
    for block in re.split(r'\r?\n\r?\n', text.replace('\ufeff', '')):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            if '-->' in line:
                t = re.sub(r'(?<![\d:])(\d\d:\d\d\.\d{3})', r'00:\1', line)
                t = re.sub(r'(\d\d:\d\d:\d\d)\.(\d{3})', r'\1,\2', t)
                t = re.sub(r'\s+(position|size|line|align|region):\S+', '', t).strip()
                body = '\n'.join(re.sub(r'<[^>]+>', '', x) for x in lines[i + 1:]).strip()
                if body:
                    out.append('%d\n%s\n%s\n' % (len(out) + 1, t, body))
                break
    return '\n'.join(out)


LANG = {'POL': 'pl', 'ENG': 'en', 'UKR': 'uk', 'DEU': 'de', 'GER': 'de', 'FRA': 'fr', 'RUS': 'ru'}


def fetch_subtitles(video, vid):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    subs = video.get('subtitles') or {}
    if isinstance(subs, dict):
        subs = list(subs.values())
    subs.sort(key=lambda s: str(s.get('lang', '')).upper() != 'POL')
    out = []
    for i, s in enumerate(subs[:4]):
        url = s.get('src') or s.get('url') or ''
        if url.startswith('//'):
            url = 'https:' + url
        if not url:
            continue
        try:
            text = http(url, raw=True).decode('utf-8', 'replace')
            srt = ttml_to_srt(text) if '<tt' in text[:3000] else vtt_to_srt(text)
            if not srt.strip():
                continue
            lang = LANG.get(str(s.get('lang', 'POL')).upper(), 'pl')
            path = os.path.join(folder, '%s.%d.%s.srt' % (vid, i, lang))
            with open(path, 'w', encoding='utf-8') as f:
                f.write(srt)
            out.append((path, lang))
        except Exception as e:
            log('felirat %s: %r' % (url, e), xbmc.LOGWARNING)
    return out


def announce(path, lang, show, title, season, episode, stream):
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'playerpl', 'path': path, 'lang': lang, 'series': show or title,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}))


# ---------------------------------------------------------------- lejátszás
def play(vid, vtype, show, title, season, episode):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')     # az előző műsor jelzése ne maradjon
    code, pl = http('%s/item/%s/playlist?type=%s&version=V3&4K=true&platform=BROWSER' % (API, vid, vtype))
    if code != 200 or not (pl or {}).get('movie'):
        if code in (401, 403):
            raise RuntimeError('ez előfizetéses tartalom (vagy bejelentkezés kell hozzá)')
        if code == 451 or 'geo' in json.dumps(pl or {}).lower():
            raise RuntimeError('ez csak Lengyelországból nézhető (lengyel VPN kell)')
        raise RuntimeError('a Player.pl nem adja ki a videót (%s)' % code)
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(pl, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    video = pl['movie'].get('video') or {}
    srcs = video.get('sources') or {}
    protected = bool(video.get('is_protected'))
    hls = (srcs.get('hls') or {}).get('url')
    dash = (srcs.get('dash') or {}).get('url')
    url, kind = (dash, 'mpd') if (protected and dash) or not hls else (hls, 'hls')
    if not url:
        raise RuntimeError('ehhez a részhez nincs lejátszható videó')
    if protected and not has_addon('inputstream.adaptive'):
        raise RuntimeError('ehhez az InputStream Adaptive kell (Widevine-védett adás)')
    subs = fetch_subtitles(video, vid) if vtype != 'LIVE' else []
    if subs:
        announce(subs[0][0], subs[0][1], show, title, int(season) if season else None,
                 int(episode) if episode else None, url)
    li = xbmcgui.ListItem(title or show, path=url)
    li.setContentLookup(False)
    if has_addon('inputstream.adaptive'):
        hdr = urllib.parse.urlencode({'User-Agent': UA, 'Referer': BASE + '/'})
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.manifest_type', kind)
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
        if protected:
            lic = ((video.get('protections') or {}).get('widevine') or {}).get('src')
            if lic:
                li.setProperty('inputstream.adaptive.license_type', 'com.widevine.alpha')
                li.setProperty('inputstream.adaptive.license_key', '%s|%s&Content-Type=|R{SSM}|' % (lic, hdr))
    elif kind == 'hls':
        li.setMimeType('application/vnd.apple.mpegurl')
    li.getVideoInfoTag().setTitle(title or show)
    if subs:
        li.setSubtitles([p for p, _ in subs])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


# ---------------------------------------------------------------- belépési pont
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'live':
            live()
        elif m == 'main':
            main_menu(p['c'], p['sl'], p.get('n', ''))
        elif m == 'list':
            list_items(p['sl'], p.get('g') or None, p.get('sort', 'title'), int(p.get('o', '0')), p.get('n', ''))
        elif m == 'serial':
            serial(p['s'], p.get('n', ''))
        elif m == 'season':
            episodes(p['s'], p['se'], p.get('n', ''), p.get('sn', ''))
        elif m == 'search':
            search_menu()
        elif m == 'search_new':
            search()
        elif m == 'search_q':
            search(p['q'])
        elif m == 'hist_del':
            hist_save([h for h in hist_load() if h != p['q']])
            xbmc.executebuiltin('Container.Refresh')
        elif m == 'hist_clear':
            hist_save([])
            xbmc.executebuiltin('Container.Refresh')
        elif m == 'play':
            play(p['v'], p.get('t', 'MOVIE'), p.get('n', ''), p.get('tt', ''), p.get('sn', ''), p.get('en', ''))
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:100], 7000, err=True)
        if m == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('hist_del', 'hist_clear', 'noop'):
            end()


sys_argv, HANDLE = ['plugin://plugin.video.playerplhu/'], -1
