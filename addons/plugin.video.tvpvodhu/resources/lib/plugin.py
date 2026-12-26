# -*- coding: utf-8 -*-
"""TVP VOD – a lengyel közmédia (Telewizja Polska) archívuma és élő csatornái.

A vod.tvp.pl nyilvános API-ját használja (platform=BROWSER). Az ingyenes tartalmak belépés nélkül
nézhetők; a fizetős részek (payable) jelölve vannak. Ha a műsorhoz van lengyel felirat (TTML),
SRT-be alakítja, betölti, és jelzi a „Magyar felirat automatikusan” szolgáltatásnak fordításra.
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

# ---- Magyar felirat előfordítás: „mfprefetch=1” esetén nincs lejátszás, a rész feliratát csak
# bejelentjük (magyarfelirat.prefetch), így a fordító a következő részt előre lefordíthatja.
import sys as _mf_sys
if len(_mf_sys.argv) > 2 and 'mfprefetch=1' in str(_mf_sys.argv[2]):
    _MF_Window = xbmcgui.Window

    class _MFWindow(object):
        def __init__(self, *a):
            self._w = _MF_Window(*a)

        def __getattr__(self, n):
            return getattr(self._w, n)

        @staticmethod
        def _k(k):
            return 'magyarfelirat.prefetch' if k == 'magyarfelirat.source' else k

        def setProperty(self, k, v):
            return self._w.setProperty(self._k(k), v)

        def clearProperty(self, k):
            return self._w.clearProperty(self._k(k))

        def getProperty(self, k):
            return self._w.getProperty(self._k(k))

    xbmcgui.Window = _MFWindow
    def _mf_resolved(*a, **k):
        raise SystemExit(0)            # lejátszás nélkül kilépünk, a most futó műsorhoz nem nyúlunk
    xbmcplugin.setResolvedUrl = _mf_resolved
# ----


ADDON = xbmcaddon.Addon()
ADDON_ID = 'plugin.video.tvpvodhu'
ICON = ADDON.getAddonInfo('icon')
BASE = 'https://vod.tvp.pl'
API = BASE + '/api'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/tvpvodhu/'
PAGE = 50

# (fő kategória azonosítója, magyar név, leírás)
MAIN = [(18, 'Sorozatok (Seriale)', 'Lengyel és külföldi sorozatok'),
        (136, 'Játékfilmek (Filmy fabularne)', 'Lengyel filmek, sok feliratos'),
        (163, 'Dokumentumfilmek', 'Dokumentumfilmek és -sorozatok'),
        (88, 'Műsorok (Programy)', 'Szórakoztató, kulturális és sportműsorok'),
        (205, 'Hírek és közélet', 'Informacje i publicystyka'),
        (202, 'Tévéjáték (Teatr Telewizji)', 'A TVP színházi felvételei'),
        (158, 'Felújított klasszikusok', 'Rekonstrukcja filmowa – digitálisan felújított régi filmek'),
        (24, 'Gyerekeknek (Dla dzieci)', 'Mesék, gyereksorozatok')]


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('TVP VOD', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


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
    params.setdefault('lang', 'PL')
    params.setdefault('platform', 'BROWSER')
    q = urllib.parse.urlencode(params, doseq=True)
    code, data = http('%s%s%s%s' % (API, path, '&' if '?' in path else '?', q))
    if code != 200:
        raise RuntimeError((data or {}).get('code') or 'HTTP %d' % code)
    return data


def img(item, aspect='16x9'):
    try:
        u = (item.get('images') or {}).get(aspect)[0]['url']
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
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'TVP 1, TVP 2, TVP INFO, TVP KULTURA, TVP HISTORIA…')
    for cid, name, plot in MAIN:
        add_item(name, url_for(m='main', c=cid, n=name), plot)
    add_item('[B]Keresés[/B]', url_for(m='search'), 'Sorozatok és filmek keresése, korábbi keresésekkel')
    end('files')


def live():
    data = api('/products/lives', maxResults=60)
    for it in data.get('items') if isinstance(data, dict) else data:
        add_item(it.get('title', '') + paid_mark(it), url_for(m='play', v=it['id'], t='LIVE', n=it.get('title', '')),
                 it.get('lead') or '', img(it), folder=False, playable=True)
    end('files')


def main_menu(cid, name):
    add_item('[B]Mind (A–Z)[/B]', url_for(m='list', c=cid, sort='title', o=0, n=name), name)
    add_item('[B]Legújabbak[/B]', url_for(m='list', c=cid, sort='createdAt', o=0, n=name), name)
    try:
        subs = api('/items/categories', mainCategoryId=cid, type='VOD')
    except Exception:
        subs = []
    for s in subs or []:
        add_item(s.get('name', ''), url_for(m='list', c=cid, sub=s['id'], sort='title', o=0, n=s.get('name', '')),
                 name)
    end('files')


def add_product(it):
    t = it.get('type')
    title = (it.get('title') or '').strip()
    plot = it.get('lead') or it.get('description') or ''
    pic, poster = img(it), img(it, '3x4')
    if t == 'SERIAL':
        add_item(title + paid_mark(it), url_for(m='serial', s=it['id'], n=title), plot, pic, pic, poster=poster)
    else:
        add_item(title + paid_mark(it), url_for(m='play', v=it['id'], t='MOVIE', n=title, tt=title), plot, pic, pic,
                 folder=False, playable=True, duration=it.get('duration'), date=it.get('year'), poster=poster)


def list_items(cid, sub, sort, offset, name):
    params = {'mainCategoryId[]': cid, 'firstResult': offset, 'maxResults': PAGE, 'sort': sort,
              'order': 'asc' if sort == 'title' else 'desc'}
    if sub:
        params['categoryId[]'] = sub
    data = api('/products/vods', **params)
    items = data.get('items') or []
    for it in items:
        add_product(it)
    total = (data.get('meta') or {}).get('totalCount') or 0
    if offset + PAGE < total:
        add_item('[B]Továbbiak » (%d / %d)[/B]' % (offset + PAGE, total),
                 url_for(m='list', c=cid, sub=sub or '', sort=sort, o=offset + PAGE, n=name))
    if not items:
        add_item(grey('Itt nincs műsor'), url_for(m='noop'), folder=False)
    end('tvshows' if cid in (18, 88, 24) else 'movies')


def serial(sid, name):
    seasons = api('/products/vods/serials/%s/seasons' % sid)
    if len(seasons) == 1:
        return episodes(sid, seasons[0]['id'], name, seasons[0].get('number'))
    for s in seasons:
        add_item(s.get('title') or 'Évad %s' % s.get('number'), url_for(m='season', s=sid, se=s['id'], n=name,
                                                                         sn=s.get('number') or ''), name)
    end('seasons')


def episodes(sid, season_id, name, season_no):
    eps = api('/products/vods/serials/%s/seasons/%s/episodes' % (sid, season_id))
    for e in eps:
        sn = (e.get('season') or {}).get('number') or season_no or ''
        title = (e.get('title') or '').strip()
        label = title + paid_mark(e)
        add_item(label, url_for(m='play', v=e['id'], t='MOVIE', n=name, tt=title, sn=sn, en=e.get('number') or ''),
                 e.get('lead') or '', img(e), folder=False, playable=True, duration=e.get('duration'))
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
        q = (xbmcgui.Dialog().input('TVP VOD keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    data = api('/products/vods/search/VOD_SERIAL', keyword=q, maxResults=100)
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


def fetch_subtitles(pl, vid):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    subs = list(pl.get('subtitles') or [])
    subs.sort(key=lambda s: (str(s.get('isoCode', '')).upper() != 'POL',
                             'NIESLYSZ' in str(s.get('language', '')).upper()))
    out = []
    for i, s in enumerate(subs[:4]):
        url = s.get('url') or s.get('src') or ''
        if url.startswith('//'):
            url = 'https:' + url
        if not url:
            continue
        try:
            text = http(url, raw=True).decode('utf-8', 'replace')
            srt = ttml_to_srt(text) if '<tt' in text[:3000] else vtt_to_srt(text)
            if not srt.strip():
                continue
            lang = LANG.get(str(s.get('isoCode', 'POL')).upper(), 'pl')
            path = os.path.join(folder, '%s.%d.%s.srt' % (vid, i, lang))
            with open(path, 'w', encoding='utf-8') as f:
                f.write(srt)
            out.append((path, lang))
        except Exception as e:
            log('felirat %s: %r' % (url, e), xbmc.LOGWARNING)
    return out


def announce(path, lang, show, title, season, episode, stream):
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'tvp', 'path': path, 'lang': lang, 'series': show or title,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}))


# ---------------------------------------------------------------- lejátszás
def play(vid, vtype, show, title, season, episode):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')     # az előző műsor jelzése ne maradjon
    code, pl = http('%s/products/%s/videos/playlist?videoType=%s&lang=PL&platform=BROWSER' % (API, vid, vtype))
    if code != 200:
        err = (pl or {}).get('code', '')
        if err == 'ITEM_NOT_PAID':
            raise RuntimeError('ez fizetős tartalom a TVP VOD-on')
        if 'GEO' in err.upper() or code == 451:
            raise RuntimeError('ez csak Lengyelországból nézhető (lengyel VPN kell)')
        raise RuntimeError('a TVP nem adja ki a videót (%s %s)' % (code, err))
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(pl, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    src = pl.get('sources') or {}
    hls = (src.get('HLS') or [{}])[0].get('src')
    dash = (src.get('DASH') or [{}])[0].get('src')
    drm = pl.get('drm') or {}
    url, kind = (dash, 'mpd') if (drm and dash) or not hls else (hls, 'hls')
    if not url:
        raise RuntimeError('ehhez a műsorhoz nincs lejátszható videó')
    subs = fetch_subtitles(pl, vid) if vtype != 'LIVE' else []
    if subs:
        announce(subs[0][0], subs[0][1], show, title, int(season) if season else None,
                 int(episode) if episode else None, url)
    li = xbmcgui.ListItem(title or show, path=url)
    li.setContentLookup(False)
    if has_addon('inputstream.adaptive'):
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.manifest_type', kind)
        hdr = urllib.parse.urlencode({'User-Agent': UA, 'Referer': BASE + '/'})
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
        wv = drm.get('WIDEVINE') or drm.get('widevine') if isinstance(drm, dict) else None
        if wv:
            lic = wv.get('src') if isinstance(wv, dict) else wv
            li.setProperty('inputstream.adaptive.license_type', 'com.widevine.alpha')
            li.setProperty('inputstream.adaptive.license_key', '%s|%s|R{SSM}|' % (lic, hdr))
    elif kind == 'hls':
        li.setMimeType('application/vnd.apple.mpegurl')
    tag = li.getVideoInfoTag()
    tag.setTitle(title or show)
    if show and str(episode).isdigit():            # a feliratkereső így ismeri fel a sorozatot és a részt
        tag.setTvShowTitle(show)
        tag.setMediaType('episode')
        tag.setEpisode(int(episode))
        if str(season).isdigit():
            tag.setSeason(int(season))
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
            main_menu(int(p['c']), p.get('n', ''))
        elif m == 'list':
            list_items(int(p['c']), p.get('sub') or None, p.get('sort', 'title'), int(p.get('o', '0')), p.get('n', ''))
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


sys_argv, HANDLE = ['plugin://plugin.video.tvpvodhu/'], -1
