# -*- coding: utf-8 -*-
"""Yle Areena – a finn közmédia archívuma és élő adásai.

Katalógus: az areena.yle.fi oldalak (__NEXT_DATA__) és az areena.api.yle.fi listái.
Lejátszás: player.api.yle.fi előnézet -> HLS-cím az InputStream Adaptive-vel.
A finn felirat a HLS-adás része (darabolt WebVTT): a címet átadjuk a „Magyar felirat automatikusan”
szolgáltatásnak, amely kiolvassa és magyarra fordítja. A műsorok nagy része csak Finnországból
(finn VPN) nézhető; ami világszerte elérhető, azt a lista jelzi.
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from leiras import Idegen, fordit, idegen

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
ADDON_ID = 'plugin.video.yleareenahu'
ICON = ADDON.getAddonInfo('icon')
API = 'https://areena.api.yle.fi'
WEB = 'https://areena.yle.fi'
KEYS = {'app_id': 'areena-web-items', 'app_key': 'wlTs5D9OjIdeS9krPzRQR4I1PYVzoazN'}       # a web nyilvános kulcsai
PREVIEW = ('https://player.api.yle.fi/v1/preview/%s.json?language=fin&ssl=true&countryCode=FI&host=areenaylefi'
           '&app_id=player_static_prod&app_key=8930d72170e48303cf5f3867780d549b&isPortabilityRegion=true')
IMG = 'https://images.cdn.yle.fi/image/upload/w_%d,dpr_1.0,fl_lossy,f_auto,q_auto,d_yle-elava-arkisto.jpg/v%s/%s.jpg'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
PAGE = 40
LIVE = [('Yle TV1', 'https://yletv.akamaized.net/hls/live/622365/yletv1fin/index.m3u8'),
        ('Yle TV2', 'https://yletv.akamaized.net/hls/live/622366/yletv2fin/index.m3u8'),
        ('Yle Teema & Fem', 'https://yletv.akamaized.net/hls/live/622367/yletvteemafemfin/index.m3u8')]
LIST_HU = {'Suosittelemme': 'Ajánlott', 'Kulttuuri': 'Kultúra', 'Sarjat, jotka täytyy nähdä': 'Kötelező sorozatok',
           'Kovat dokkarit': 'Erős dokumentumfilmek', 'Koko perheen elokuvat': 'Családi filmek',
           'Kotimaiset komediasarjat': 'Finn vígjátéksorozatok', 'Hyvän mielen sarjoja': 'Jókedvű sorozatok',
           'Suosituin reality': 'Legnépszerűbb reality',
           'Dokumentteja politiikasta ja yhteiskunnasta': 'Politikai, társadalmi dokumentumfilmek',
           'Ulkomaiset elokuvat': 'Külföldi filmek', 'Nuorten sarjat': 'Ifjúsági sorozatok',
           'Etsitkö vielä?': 'Még keresel?', 'Videopodcasteja': 'Videós podcastok',
           'Tulossa katseltavaksi': 'Hamarosan', 'Parasta kuunneltavaa': 'Hallgatnivaló'}
NEWS = [('1-3235352', 'Yle Uutiset', 'A finn közmédia híradója'),
        ('1-4371930', 'Yle Uutiset suora', 'Élő híradások, sajtótájékoztatók'),
        ('1-3233686', 'Yle Uutiset selkosuomeksi', 'Hírek egyszerű finn nyelven – nyelvtanulóknak is jó'),
        ('1-3229465', 'A-studio', 'Közéleti vitaműsor')]


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('Yle Areena', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def profile_path(name):
    folder = xbmcvfs.translatePath(PROFILE)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


# ---------------------------------------------------------------- hálózat
# Először a Kodi requests moduljával kér (az SVT-nél csak ez ment át a dobozon), utána urllibbel.
HEADER_SETS = [
    None,
    {'User-Agent': UA, 'Accept': 'application/json, */*', 'Origin': 'https://areena.yle.fi',
     'Referer': 'https://areena.yle.fi/'},
    {'User-Agent': 'python-requests/2.31.0', 'Accept': '*/*'},
]
_good = [0]


def _open(url, headers, timeout):
    if headers is None:
        import requests
        r = requests.get(url, timeout=timeout, headers={'User-Agent': UA, 'Origin': 'https://areena.yle.fi',
                                                         'Referer': 'https://areena.yle.fi/tv'})
        if r.status_code >= 400:
            raise urllib.error.HTTPError(url, r.status_code, r.reason, r.headers, None)
        return r.content
    h = dict(headers)
    h['Accept-Encoding'] = 'gzip'
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        body = r.read()
        if r.headers.get('Content-Encoding', '').lower() == 'gzip':
            import gzip
            body = gzip.decompress(body)
        return body


def request(url, timeout=30, raw=False):
    if url.startswith('/'):
        url = API + url
    order = [_good[0]] + [i for i in range(len(HEADER_SETS)) if i != _good[0]]
    last = None
    for attempt, i in enumerate(order + [order[0]]):
        if attempt == len(order):
            xbmc.sleep(1500)
        try:
            body = _open(url, HEADER_SETS[i], timeout)
            _good[0] = i
            break
        except urllib.error.HTTPError as e:
            if raw or e.code in (403, 404, 451):
                raise RuntimeError('a Yle elutasította a kérést (HTTP %s)' % e.code)
            last = RuntimeError('a Yle hibát adott (HTTP %s)' % e.code)
        except ImportError:
            continue
        except Exception as e:
            log('kérés %s (mód %d): %r' % (url[:80], i, e), xbmc.LOGWARNING)
            last = e
    else:
        raise RuntimeError('nem sikerült elérni a Yle-t (%s)' % str(last)[:80])
    if raw:
        return body
    return json.loads(body.decode('utf-8', 'replace'))


def with_keys(url, **extra):
    p = urllib.parse.urlparse(url)
    q = dict(urllib.parse.parse_qsl(p.query))
    q.update(KEYS)
    q.update({k: str(v) for k, v in extra.items()})
    return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(q)))


def next_data(path):
    """Az areena.yle.fi oldal szerveroldali adatai (view: fülek, listák, évadok)."""
    html = request(WEB + '/' + path.lstrip('/'), raw=True).decode('utf-8', 'replace')
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError('a Yle oldala nem a várt formátumú')
    return ((json.loads(m.group(1)).get('props') or {}).get('pageProps') or {}).get('view') or {}


def img(image, w=480):
    if isinstance(image, dict) and image.get('id'):
        return IMG % (w, image.get('version') or '1', image['id'])
    return ''


def item_id(card):
    return ((card.get('pointer') or {}).get('uri') or '').rsplit('/', 1)[-1]


def label_vals(card, typ):
    return [l.get('formatted') or l.get('raw') or '' for l in card.get('labels') or [] if l.get('type') == typ]


def duration(card):
    for l in card.get('labels') or []:
        if l.get('rawType') == 'duration' and l.get('raw'):
            m = re.match(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)(?:\.\d+)?S)?$', l['raw'])
            if m:
                h, mi, s = (int(x or 0) for x in m.groups())
                return h * 3600 + mi * 60 + s
    return None


# ---------------------------------------------------------------- listaelemek
def add_item(label, url, plot='', thumb='', fanart='', folder=True, playable=False, info=None, cm=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': thumb or ICON, 'thumb': thumb or ICON, 'fanart': fanart or thumb, 'poster': thumb or ICON})
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot or '')
    info = info or {}
    if info.get('show'):
        tag.setTvShowTitle(info['show'])
        tag.setMediaType('episode')
    if info.get('season'):
        tag.setSeason(int(info['season']))
    if info.get('episode'):
        tag.setEpisode(int(info['episode']))
    if info.get('duration'):
        tag.setDuration(int(info['duration']))
    if playable:
        li.setProperty('IsPlayable', 'true')
    if cm:
        li.addContextMenuItems(cm)
    _sorok.append((url, li, folder, plot))


_sorok = []


def leirasok():
    """Az összegyűlt sorok idegen nyelvű leírásait egyben fordítja le."""
    rows = [(li, p) for _, li, _, p in _sorok if isinstance(p, Idegen)]
    if not rows or xbmcaddon.Addon().getSetting('leiras_hu') == 'false':
        return
    hu = fordit([p[len(p.elotag):] for _, p in rows], 'fi', profile_path('leirasok.json'), log)
    for li, p in rows:
        t = hu.get(p[len(p.elotag):])
        if t:
            li.getVideoInfoTag().setPlot(p.elotag + t)


def end(content='videos'):
    try:
        leirasok()
    except Exception as e:
        log('leírások: %r' % e, xbmc.LOGWARNING)
    for url, li, folder, _ in _sorok:
        xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)
    del _sorok[:]
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def add_card(card, show='', season=None):
    """Egy Areena-kártya: sorozat/csomag -> mappa, műsor -> lejátszható."""
    typ = (card.get('pointer') or {}).get('type')
    iid = item_id(card)
    if not iid:
        return False
    title = card.get('title') or ''
    plot = idegen(card.get('description'))
    extra = [x for x in label_vals(card, 'generic') if x]
    if extra:
        plot = idegen(plot, '[B]%s[/B]\n' % ' · '.join(extra))
    hl = label_vals(card, 'highlight')
    label = title + ('  ' + grey(hl[0]) if hl else '')
    thumb = img(card.get('image'))
    if typ == 'series':
        add_item(label, url_for(m='series', s=iid, n=title), plot, thumb)
    elif typ == 'package':
        add_item(label, url_for(m='package', p=iid), plot, thumb)
    elif typ in ('program', 'clip'):
        ep = None
        mm = re.match(r'\s*(\d+)\.\s', title)                 # '1. Leski' -> 1. rész
        if show and mm:
            ep = int(mm.group(1))
        add_item(label, url_for(m='play', i=iid, n=show, t=title, sn=season or '', en=ep or ''), plot, thumb,
                 folder=False, playable=True,
                 info={'show': show if ep else '', 'season': season if ep else None, 'episode': ep,
                       'duration': duration(card)})
    else:
        return False
    return True


def content_list(src, offset=0, show='', season=None, more=None):
    d = request(with_keys(src, offset=offset, limit=PAGE, country='FI', isPortabilityRegion='true'))
    n = 0
    for card in d.get('data') or []:
        n += add_card(card, show, season)
    meta = d.get('meta') or {}
    count = int(meta.get('count') or 0)
    if offset + PAGE < count and more:
        add_item('[B]Továbbiak »[/B] %s' % grey('(%d / %d)' % (offset // PAGE + 2, (count + PAGE - 1) // PAGE)),
                 more(offset + PAGE))
    return n


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'Yle TV1, TV2, Teema & Fem – finn VPN kell')
    add_item('Hírek', url_for(m='news'), 'Yle Uutiset, A-studio…')
    add_item('Válogatások', url_for(m='lists'), 'Az Areena kezdőlapjának sorai: sorozatok, filmek, dokumentumfilmek…')
    add_item('Keresés', url_for(m='search'), 'Finn cím vagy egy szava, előzményekkel')
    end('files')


def live():
    for name, url in LIVE:
        add_item('[B]%s[/B]' % name, url_for(m='live_play', u=url, n=name), 'Élő adás – finn VPN kell',
                 folder=False, playable=True)
    end('videos')


def news():
    for sid, name, plot in NEWS:
        add_item(name, url_for(m='series', s=sid, n=name), plot)
    end('files')


def page_lists(path):
    view = next_data(path)
    out = []
    for tab in view.get('tabs') or [{'content': view.get('content') or []}]:
        for c in tab.get('content') or []:
            src = (c.get('source') or {}).get('uri') or ''
            if c.get('type') == 'list' and c.get('title') and '/content/list' in src:
                out.append((c['title'], src))
    return view, out


def lists(path='tv'):
    _, ls = page_lists(path)
    for title, src in ls:
        add_item(LIST_HU.get(title, title), url_for(m='list', u=src, t=title), title)
    end('files')


def package(pid):
    view, ls = page_lists(pid)
    if len(ls) == 1:
        return list_view(ls[0][1], 0)
    for title, src in ls:
        add_item(LIST_HU.get(title, title), url_for(m='list', u=src, t=title), title)
    end('files')


def list_view(src, offset=0):
    offset = int(offset)
    n = content_list(src, offset, more=lambda o: url_for(m='list', u=src, o=o))
    if not n and not offset:
        add_item(grey('Itt most nincs semmi.'), url_for(m='noop'), folder=False)
    end('videos')


def series_seasons(sid):
    view = next_data(sid)
    title = view.get('title') or ((view.get('header') or {}).get('title')) or ''
    if isinstance(title, dict):
        title = title.get('fin') or ''
    tab = next((t for t in view.get('tabs') or [] if t.get('title') == 'Jaksot'), None) or \
        next((t for t in view.get('tabs') or [] if t.get('content')), None)
    if not tab or not tab.get('content'):
        return title, []
    c = tab['content'][0]
    src = (c.get('source') or {}).get('uri') or ''
    opts = ((c.get('filters') or [{}])[0] or {}).get('options') or []
    seasons = []
    for i, o in enumerate(opts, 1):
        mm = re.match(r'^Kausi (\d+)$', o.get('title') or '')
        num = int(mm.group(1)) if mm else i
        p = urllib.parse.urlparse(src)
        q = dict(urllib.parse.parse_qsl(p.query))
        q.update(o.get('parameters') or {})
        seasons.append((num, o.get('title') or 'Kausi %d' % num, urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(q)))))
    if not seasons and src:
        seasons = [(1, '', src)]
    return title, seasons


def series(sid, name=''):
    title, seasons = series_seasons(sid)
    name = name or title
    if len(seasons) == 1:
        return season_view(seasons[0][2], name, seasons[0][0], 0)
    for num, stitle, src in seasons:
        add_item(re.sub(r'^Kausi', 'Évad', stitle), url_for(m='season', u=src, n=name, sn=num))
    if not seasons:
        add_item(grey('Ehhez a sorozathoz most nincs nézhető rész.'), url_for(m='noop'), folder=False)
    end('files')


def season_view(src, name, num, offset=0):
    offset = int(offset)
    n = content_list(src, offset, name, int(num) if str(num).isdigit() else None,
                     more=lambda o: url_for(m='season', u=src, n=name, sn=num, o=o))
    if not n and not offset:
        add_item(grey('Itt most nincs nézhető rész.'), url_for(m='noop'), folder=False)
    end('episodes')


# ---------------------------------------------------------------- keresés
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
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Finn cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('Yle Areena keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    url = API + '/v1/ui/search?' + urllib.parse.urlencode(dict(KEYS, client='yle-areena-web', language='fi', v=10,
                                                               episodes='true', packages='true', query=q, service='tv',
                                                               offset=0, limit=40, country='FI',
                                                               isPortabilityRegion='true'))
    n = 0
    for card in request(url).get('data') or []:
        n += add_card(card)
    if not n:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('videos')


# ---------------------------------------------------------------- lejátszás
def announce(hls, lang, show, title, season, episode, stream, path=''):
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'yle', 'path': path, 'hls': hls, 'lang': lang, 'series': show or title,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}))


def stream_item(url, title, live=False):
    li = xbmcgui.ListItem(title, path=url)
    li.setContentLookup(False)
    li.setMimeType('application/vnd.apple.mpegurl')
    if has_addon('inputstream.adaptive'):
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.manifest_type', 'hls')
        hdr = urllib.parse.urlencode({'User-Agent': UA})
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    if live:
        li.setProperty('IsLive', 'true')
    return li


def play(pid, show, title, season, episode):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    pv = request(PREVIEW % pid)
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(pv, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    data = pv.get('data') or {}
    if data.get('gone'):
        raise RuntimeError('ez a műsor már lekerült az Areenáról')
    if data.get('pending_ondemand') or data.get('pending_event'):
        raise RuntimeError('ez a műsor még nem nézhető')
    od = data.get('ongoing_ondemand') or data.get('ongoing_event') or data.get('ongoing_channel') or {}
    url = od.get('manifest_url') or od.get('media_url')
    if not url:
        info = [k for k in data.keys()]
        np_ = data.get('not_allowed') or data.get('blocked') or {}
        why = (np_.get('description') or {}).get('fin') if isinstance(np_, dict) else ''
        log('nincs lejátszási cím; az előnézet részei: %s' % info, xbmc.LOGWARNING)
        if od.get('region') == 'Finland' or 'not_allowed' in data or 'blocked' in data:
            raise RuntimeError('csak Finnországból nézhető – kapcsold be a finn VPN-t%s' % (' (%s)' % why if why else ''))
        raise RuntimeError('a Yle nem adott lejátszási címet (%s)' % (', '.join(info) or 'üres válasz'))
    region = od.get('region')
    if region and region != 'World':
        log('csak Finnországból nézhető (%s) – finn VPN kell' % region)
    ser = od.get('series') or {}
    show = show or ((ser.get('title') or {}).get('fin') or '')
    title = title or ((od.get('title') or {}).get('fin') or show)
    en = int(episode) if str(episode).isdigit() else od.get('episode_number')
    sn = int(season) if str(season).isdigit() else None
    li = stream_item(url, title)
    tag = li.getVideoInfoTag()
    tag.setTitle(title)
    if show and en:
        tag.setTvShowTitle(show)
        tag.setMediaType('episode')
        tag.setEpisode(int(en))
        tag.setSeason(int(sn or 1))
    if ADDON.getSetting('subs') != 'false':
        # a felirat a HLS része; ha az előnézet külön fájlt ad, azt is átadjuk
        subs = [s for s in od.get('subtitles') or [] if s.get('uri')]
        lang = 'fi'
        if subs:
            subs.sort(key=lambda s: (s.get('language') or '') not in ('fin', 'fi'))
            lang = 'sv' if (subs[0].get('language') or '').startswith('sw') else 'fi'
            li.setSubtitles([s['uri'] for s in subs[:2]])
        announce(url, lang, show if en else '', title, (sn or 1) if en else None, en, url,
                 path=subs[0]['uri'] if subs else '')
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def live_play(url, name):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    xbmcplugin.setResolvedUrl(HANDLE, True, stream_item(url, name, live=True))


def show_debug():
    txt = ''
    for fname, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(fname), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('Yle Areena – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


# ---------------------------------------------------------------- belépési pont
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    del _sorok[:]
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'live':
            live()
        elif m == 'news':
            news()
        elif m == 'lists':
            lists()
        elif m == 'list':
            list_view(p['u'], p.get('o', 0))
        elif m == 'package':
            package(p['p'])
        elif m == 'series':
            series(p['s'], p.get('n', ''))
        elif m == 'season':
            season_view(p['u'], p.get('n', ''), p.get('sn', ''), p.get('o', 0))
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
            play(p['i'], p.get('n', ''), p.get('t', ''), p.get('sn', ''), p.get('en', ''))
        elif m == 'live_play':
            live_play(p['u'], p.get('n', ''))
        elif m == 'debug':
            show_debug()
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:100], 8000, err=True)
        if m in ('play', 'live_play'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('hist_del', 'hist_clear', 'noop', 'debug'):
            import traceback
            tb = traceback.format_exc()
            log(tb, xbmc.LOGERROR)
            try:
                with open(profile_path('utolso_hiba.txt'), 'w', encoding='utf-8') as f:
                    f.write(tb)
            except Exception:
                pass
            add_item('[COLOR red]Hiba: %s[/COLOR]' % str(e)[:120], url_for(m='debug'), tb[-1500:], folder=False)
            end()


sys_argv, HANDLE = ['plugin://plugin.video.yleareenahu/'], -1
