# -*- coding: utf-8 -*-
"""SVT Play – a svéd közmédia archívuma és élő adásai.

Katalógus: api.svt.se/contento/graphql (a svtplay.se saját lekérdezései).
Lejátszás: api.svt.se/video/<videoSvtId>; az adást az InputStream Adaptive játssza le
(DASH, AVC vagy HEVC), így a külön hangsávos adások is elindulnak.
Ha van svéd felirat, SRT-be alakítja, betölti, és jelzi a „Magyar felirat automatikusan” szolgáltatásnak.

A lekérdezések azonosítói a régi SVT Play kiegészítőből (nilzen, GPL-3.0) származnak.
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
ADDON_ID = 'plugin.video.svtplayhu'
ICON = ADDON.getAddonInfo('icon')
GQL = 'https://api.svt.se/contento/graphql'
VIDEO = 'https://api.svt.se/video/%s'
IMG = 'https://www.svtstatic.se/image/%s/%d/%s/%s'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/svtplayhu/'

Q_DETAILS = ('DetailsPageQuery', 'e240d515657bbb54f33cf158cea581f6303b8f01f3022ea3f9419fbe3a5614b0')
Q_VIDEO = ('DetailsPageQuery', '5be42eb4028ed8f2680ce2302f6887df3fed2dcb6f61ac091ff5a37a3d0bf477')
Q_GENRES = ('MainGenres', '65b3d9bccd1adf175d2ad6b1aaa482bb36f382f7bad6c555750f33322bc2b489')
Q_CATEGORY = ('CategoryPageQuery', '00be06320342614f4b186e9c7710c29a7fc235a1936bde08a6ab0f427131bfaf')
Q_GRID = ('GridPage', '1e2d15ff7ffa578d33ebf1287d3f7af7fd47125552b564e96fd277a744345a69')
Q_SEARCH = ('SearchPage', 'f097c31299aa9b4ecdc4aaaf98a14444efda5dfbbc8cdaaeb7c3be37ae2b036a')
Q_CHANNELS = ('ChannelsQuery', '210be4b72f03223b990f031d9a2e3501ff9284f8d2c66b01b255a807775f0b19')
Q_AO = ('ProgramsListing', '17252e11da632f5c0d1b924b32be9191f6854723a0f50fb2adb35f72bb670efa')

GRIDS = [('popular_start', 'Népszerű', 'A most legnézettebb műsorok'),
         ('latest_start', 'Legújabb', 'A legfrissebben felkerült adások'),
         ('lastchance_start', 'Utolsó esély', 'Hamarosan lekerülnek az oldalról'),
         ('live_start', 'Élő és közelgő közvetítések', 'Sport, események')]
NEWS = [('/aktuellt', 'Aktuellt', 'SVT, esti főhíradó (21:00)'),
        ('/rapport', 'Rapport', 'SVT, híradó (19:30 és napközben)'),
        ('/agenda', 'Agenda', 'Politikai magazin'),
        ('/sverige-idag', 'Sverige idag', 'Országos és regionális hírmagazin')]
CHANNEL_NAMES = {'ch-svt1': 'SVT1', 'ch-svt2': 'SVT2', 'ch-barnkanalen': 'Barnkanalen',
                 'ch-kunskapskanalen': 'Kunskapskanalen', 'ch-svt24': 'SVT24'}
SHOW_TYPES = ('TvShow', 'KidsTvShow', 'TvSeries')
VIDEO_TYPES = ('Episode', 'Clip', 'Single', 'Trailer')
SEL_HU = {'Kommande': 'Hamarosan', 'Program': 'Műsorok', 'Klipp': 'Klippek', 'Program A-Ö': 'Műsorok A–Ö',
          'Huvudsändningar -  25 min': 'Fő adások (25 perc)', 'Sändningar - 15 min': 'Rövid adások (15 perc)',
          'Nyhetsuppdateringar': 'Hírfrissítések', 'Säsong': 'Évad'}
LETTERS = list('ABCDEFGHIJKLMNOPQRSTUVWXYZÅÄÖ') + ['0-9']


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('SVT Play', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def profile_path(name):
    folder = xbmcvfs.translatePath(PROFILE)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


def clean(text):
    return re.sub(r'<[^>]+>', '', text or '').replace('&nbsp;', ' ').strip()


# ---------------------------------------------------------------- hálózat
# Az SVT egyes szerverei (a katalógus) bontják a kapcsolatot, ha a fejléc böngészőnek mondja magát,
# de a kapcsolat nem böngészőé (SSL: UNEXPECTED_EOF). Ezért több fejléc-változatot is kipróbálunk,
# és az elsőként beváltat megjegyezzük.
HEADER_SETS = [
    None,                                                    # requests modul (mint a régi kiegészítő)
    {'User-Agent': 'python-requests/2.31.0', 'Accept': '*/*'},
    {'User-Agent': 'Kodi/21 SVT Play', 'Accept': 'application/json'},
    {'User-Agent': UA, 'Accept': 'application/json, */*', 'Origin': 'https://www.svtplay.se',
     'Referer': 'https://www.svtplay.se/'},
]
_good = [0]


def _open_requests(url, data, timeout):
    """Pontosan úgy kér, mint a régi SVT Play kiegészítő (requests modul, alapfejlécekkel) –
    a dobozon ez bizonyítottan eléri a katalógust."""
    import requests
    if data is not None:
        r = requests.post(url, data=data, headers={'Content-Type': 'application/json'}, timeout=timeout)
    else:
        r = requests.get(url, timeout=timeout)
    if r.status_code >= 400:
        raise urllib.error.HTTPError(url, r.status_code, r.reason, r.headers, None)
    return r.content


def _open(url, data, headers, timeout):
    if headers is None:
        return _open_requests(url, data, timeout)
    h = dict(headers)
    h['Accept-Encoding'] = 'gzip'                            # a nagy katalógusoldalak így tizedakkorák
    if data is not None:
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        if r.headers.get('Content-Encoding', '').lower() == 'gzip':
            import gzip
            body = gzip.decompress(body)
        return body


def request(url, data=None, timeout=30, raw=False):
    if data is not None:
        data = json.dumps(data).encode('utf-8')
    order = [_good[0]] + [i for i in range(len(HEADER_SETS)) if i != _good[0]]
    last = None
    for attempt, i in enumerate(order + [order[0]]):        # a végén még egyszer az elsővel, kis szünet után
        if attempt == len(order):
            xbmc.sleep(1500)
        try:
            body = _open(url, data, HEADER_SETS[i], timeout)
            _good[0] = i
            break
        except urllib.error.HTTPError as e:
            if raw:
                raise
            if e.code in (403, 451):
                raise RuntimeError('az SVT elutasította a kérést (HTTP %s) – svéd VPN kell?' % e.code)
            last = RuntimeError('az SVT hibát adott (HTTP %s)' % e.code)
        except Exception as e:                               # SSL-hiba, kapcsolatbontás, időtúllépés
            log('kérés %s (fejléc %d): %r' % (url[:80], i, e), xbmc.LOGWARNING)
            last = e
    else:
        raise RuntimeError('nem sikerült elérni az SVT-t (%s)' % str(last)[:80])
    if raw:
        return body
    return json.loads(body.decode('utf-8', 'replace'))


def gql(q, variables=None, post=False):
    op, h = q
    ext = {'persistedQuery': {'version': 1, 'sha256Hash': h}}
    variables = variables or {}
    if post:
        d = request(GQL, {'operationName': op, 'variables': variables, 'extensions': ext})
    else:
        qs = urllib.parse.urlencode({'operationName': op,
                                     'variables': json.dumps(variables, separators=(',', ':')),
                                     'extensions': json.dumps(ext, separators=(',', ':')),
                                     'ua': 'svtplaywebb-play-render-produnction-client'})
        d = request(GQL + '?' + qs)
    if not isinstance(d, dict) or not d.get('data'):
        err = (d.get('errors') or [{}])[0].get('message', '') if isinstance(d, dict) else ''
        raise RuntimeError('az SVT katalógusa nem válaszolt (%s)' % (err or op))
    return d['data']


def cached(name, hours, fn):
    path = profile_path(name)
    try:
        if time.time() - os.path.getmtime(path) < hours * 3600:
            with open(path, encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    d = fn()
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass
    return d


# ---------------------------------------------------------------- listaelemek
def img(im, kind='medium', size=800):
    if isinstance(im, dict) and im.get('id'):
        return IMG % (kind, size, im['id'], im.get('changed', ''))
    return ''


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
        try:
            tag.setDuration(int(info['duration']))
        except Exception:
            pass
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
    hu = fordit([p[len(p.elotag):] for _, p in rows], 'sv', profile_path('leirasok.json'), log)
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


def season_no(name):
    m = re.search(r'(?:Säsong|Season)\s*(\d+)', name or '', re.I)
    return int(m.group(1)) if m else None


def video_id_of(item):
    """A lejátszáshoz kell videoSvtId; az alapváltozatot (nem jelnyelvi / hangalámondásos) választjuk."""
    for v in item.get('variants') or []:
        if v.get('accessibility') in (None, 'Default') and v.get('videoSvtId'):
            return v['videoSvtId']
    return item.get('videoSvtId') or ''


def add_teaser(t, season_title='', show_fanart=''):
    """Egy SVT „Teaser” (műsor vagy videó) a listába; True, ha felkerült."""
    it = t.get('item') or {}
    typ = it.get('__typename', '')
    path = (it.get('urls') or {}).get('svtplay', '')
    if not path:
        return False
    heading = clean(t.get('heading') or it.get('name'))
    plot = idegen(clean(t.get('description')))
    sub = clean(t.get('subHeading'))
    if sub:
        plot = idegen(plot, '[B]%s[/B]\n' % sub)
    images = t.get('images') or {}
    thumb = img(images.get('wide') or images.get('cleanWide') or (it.get('images') or {}).get('cleanWide'))
    geo = (it.get('restrictions') or {}).get('onlyAvailableInSweden')
    mark = ' ' + grey('(csak Svédországban)') if geo else ''
    if typ in SHOW_TYPES:
        add_item(heading + mark, url_for(m='show', p=path), plot, thumb, show_fanart or thumb)
        return True
    if typ not in VIDEO_TYPES:
        return False
    parent = (it.get('parent') or {}).get('name', '') if typ != 'Single' else ''
    season = season_no(season_title)
    if not season:
        m = re.search(r'Säsong\s*(\d+)', it.get('positionInSeason') or '')
        season = int(m.group(1)) if m else None
    ep = it.get('number') or None
    label = heading
    if parent and parent.lower() not in heading.lower() and not season_title:
        label = '%s – %s' % (parent, heading)
    if typ == 'Clip':
        label += ' ' + grey('(klipp)')
    add_item(label + mark, url_for(m='play', v=video_id_of(it), p=path, n=parent or heading, t=heading,
                                   sn=season or '', en=ep or ''),
             plot, thumb, show_fanart or thumb, folder=False, playable=True,
             info={'show': parent, 'season': season, 'episode': ep, 'duration': it.get('duration')})
    return True


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'SVT1, SVT2, SVT24, Barnkanalen, Kunskapskanalen – svéd VPN kell')
    add_item('Hírek', url_for(m='news'), 'Aktuellt, Rapport, Agenda, Sverige idag')
    for sid, name, plot in GRIDS:
        add_item(name, url_for(m='grid', s=sid), plot)
    add_item('Kategóriák', url_for(m='genres'), 'Sorozatok, filmek, dokumentumfilmek, kultúra, történelem…')
    add_item('Műsorok A–Ö', url_for(m='letters'), 'Az összes műsor betűrendben')
    add_item('Keresés', url_for(m='search'), 'Svéd cím vagy egy szava, előzményekkel')
    end('files')


def live():
    try:
        chans = gql(Q_CHANNELS)['channels']['channels']
    except Exception as e:
        log('csatornalista: %r' % e, xbmc.LOGWARNING)
        chans = [{'id': k} for k in CHANNEL_NAMES]
    for c in chans:
        cid = c.get('id', '')
        name = c.get('name') or CHANNEL_NAMES.get(cid, cid)
        run_ = c.get('running') or {}
        label = '[B]%s[/B]' % name
        if run_.get('name'):
            label += ' – ' + run_['name']
        add_item(label, url_for(m='play', v=cid, n=name, t=run_.get('name') or name, live=1),
                 idegen(clean(run_.get('description'))), img(run_.get('image')), folder=False, playable=True)
    end('videos')


def news():
    for path, name, plot in NEWS:
        add_item(name, url_for(m='show', p=path), plot)
    end('files')


def grid(sid):
    items = gql(Q_GRID, {'selectionId': sid})['selectionById']['items']
    n = sum(add_teaser(t) for t in items)
    if not n:
        add_item(grey('Itt most nincs semmi.'), url_for(m='noop'), folder=False)
    end('videos')


def genres():
    for g in gql(Q_GENRES)['genresInMain']['genres']:
        add_item(g['name'], url_for(m='genre', g=g['id']), '', img(g.get('image')))
    end('files')


def genre(gid, sel=None):
    page = gql(Q_CATEGORY, {'id': gid, 'tab': 'all'})['categoryPage']
    sels = []
    for tab in page.get('lazyLoadedTabs') or []:
        sels += [s for s in tab.get('selections') or [] if s.get('items')]
    if sel is None and len(sels) > 1:
        for i, s in enumerate(sels):
            name = SEL_HU.get(s.get('name'), s.get('name') or s.get('id', ''))
            add_item('%s %s' % (name, grey('(%d)' % len(s['items']))), url_for(m='genre', g=gid, s=i))
        end('files')
        return
    chosen = sels[int(sel)] if sel is not None and int(sel) < len(sels) else (sels[0] if sels else {'items': []})
    n = sum(add_teaser(t) for t in chosen['items'])
    if not n:
        add_item(grey('Ebben a kategóriában most nincs műsor.'), url_for(m='noop'), folder=False)
    end('videos')


def all_programs():
    def load():
        out = []
        for s in gql(Q_AO)['programAtillO']['selections']:
            for t in s.get('items') or []:
                it = t.get('item') or {}
                out.append({'h': clean(t.get('heading')), 'p': (it.get('urls') or {}).get('svtplay', ''),
                            't': it.get('__typename', ''), 'v': video_id_of(it),
                            'g': bool((it.get('restrictions') or {}).get('onlyAvailableInSweden'))})
        return out
    return cached('a-o.json', 6, load)


def letters():
    for l in LETTERS:
        add_item(l, url_for(m='letter', l=l))
    end('files')


def letter(l):
    for p in sorted(all_programs(), key=lambda x: x['h'].lower()):
        first = (p['h'][:1] or '').upper()
        if (l == '0-9' and not first.isalpha()) or first == l:
            mark = ' ' + grey('(csak Svédországban)') if p['g'] else ''
            if p['t'] in SHOW_TYPES:
                add_item(p['h'] + mark, url_for(m='show', p=p['p']))
            elif p['p']:
                add_item(p['h'] + mark, url_for(m='play', v=p['v'], p=p['p'], n=p['h'], t=p['h']),
                         folder=False, playable=True)
    end('videos')


def show(path, sel=None):
    d = gql(Q_DETAILS, {'path': path}, post=True)['detailsPageByPath']
    if not d:
        raise RuntimeError('a műsor nem található')
    fan = img((d.get('images') or {}).get('wide'), 'wide', 1920)
    sels = [s for s in d.get('associatedContent') or []
            if s.get('id') not in ('related', 'upcoming') and s.get('selectionType') != 'related' and s.get('items')]
    if sel is None and len(sels) > 1:
        for i, s in enumerate(sels):
            name = re.sub(r'^Säsong', 'Évad', SEL_HU.get(s.get('name'), s.get('name') or s.get('id')))
            add_item('%s %s' % (name, grey('(%d)' % len(s['items']))), url_for(m='show', p=path, s=i),
                     idegen(clean(d.get('description'))), fan, fan)
        end('files')
        return
    chosen = sels[int(sel)] if sel is not None and int(sel) < len(sels) else (sels[0] if sels else None)
    if not chosen:
        add_item(grey('Ehhez a műsorhoz most nincs nézhető adás.'), url_for(m='noop'), folder=False)
        end()
        return
    st = chosen.get('name', '') if chosen.get('selectionType') == 'season' else ''
    for t in chosen['items']:
        add_teaser(t, st, fan)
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
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Svéd cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('SVT Play keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    flat = gql(Q_SEARCH, {'query': q})['searchPage'].get('flat') or {}
    n = sum(add_teaser(h.get('teaser') or {}) for h in flat.get('hits') or [])
    if not n:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('videos')


# ---------------------------------------------------------------- lejátszás
FORMATS = {
    0: ['dash-avc', 'dash', 'dash-hbbtv-avc', 'hls-cmaf-avc', 'hls', 'dash-full', 'hls-cmaf-full'],      # AVC (biztos)
    1: ['dash-full', 'dash-hbbtv-hevc', 'hls-cmaf-full', 'dash-avc', 'dash', 'hls'],                     # HEVC is
}
NO_ISA = ['hls-ts-avc', 'hls-ts-full', 'hls']


def pick_stream(refs, isa=True, pref=0):
    by = {r.get('format'): r.get('url') for r in refs if r.get('url')}
    for f in (FORMATS.get(pref, FORMATS[0]) if isa else NO_ISA):
        if by.get(f):
            return f, by[f]
    if by:
        f = next(iter(by))
        return f, by[f]
    return None, None


def sub_rank(s):
    """Teljes svéd felirat („allt tal”, caption-sdh) előre, utána a többi svéd, végül a más nyelvűek."""
    lang = (s.get('language') or '').lower()
    typ = (s.get('type') or '').lower()
    label = (s.get('label') or '').lower()
    score = 0 if lang.startswith('sv') else 10
    if 'allt tal' in label or 'sdh' in typ or 'closed' in (s.get('url') or ''):
        score -= 2
    if 'auto' in (s.get('url') or ''):
        score += 1
    return score


def save_srt(vid, i, lang, srt):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    path = os.path.join(folder, '%s.%d.%s.srt' % (re.sub(r'\W', '', vid)[:40], i, lang))
    import mpdsub
    mpdsub.write(path, srt)
    return path


def announce(path, lang, show, title, season, episode, stream):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'svt', 'path': mpdsub.coloured(path), 'lang': lang, 'series': show or title,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}))


def resolve_id(path):
    d = gql(Q_VIDEO, {'path': path})['detailsPageByPath']
    return ((d or {}).get('video') or {}).get('svtId', '')


def play(vid, path, show, title, season, episode, is_live=False):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')     # az előző műsor jelzése ne maradjon
    if not vid and path:
        vid = resolve_id(path)
    if not vid:
        raise RuntimeError('ehhez a műsorhoz nincs lejátszható videó')
    d = request(VIDEO % vid)
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    rights = d.get('rights') or {}
    if rights.get('drmCopyProtection'):
        log('DRM-jelzés az adáson', xbmc.LOGWARNING)
    isa = has_addon('inputstream.adaptive')
    try:
        pref = int(ADDON.getSetting('quality') or 0)
    except ValueError:
        pref = 0
    fmt, url = pick_stream(d.get('videoReferences') or [], isa, pref)
    if not url:
        if rights.get('geoBlockedSweden') or d.get('rights') is None:
            raise RuntimeError('ez csak Svédországból nézhető – kapcsold be a svéd VPN-t')
        raise RuntimeError('az SVT nem adott lejátszási címet')
    log('adás: %s %s' % (fmt, url))
    li = xbmcgui.ListItem(title or show, path=url)
    li.setContentLookup(False)
    li.setMimeType('application/dash+xml' if fmt.startswith('dash') else 'application/vnd.apple.mpegurl')
    if isa:
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.manifest_type', 'mpd' if fmt.startswith('dash') else 'hls')
        hdr = urllib.parse.urlencode({'User-Agent': UA})
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    if is_live:
        li.setProperty('IsLive', 'true')
    tag = li.getVideoInfoTag()
    tag.setTitle(title or show)
    se = (int(season) if str(season).isdigit() else None, int(episode) if str(episode).isdigit() else None)
    if show and se[1]:
        tag.setTvShowTitle(show)
        tag.setEpisode(se[1])
        if se[0]:
            tag.setSeason(se[0])
    subs = []
    if not is_live and ADDON.getSetting('subs') != 'false':
        refs = sorted([s for s in d.get('subtitleReferences') or [] if s.get('url')], key=sub_rank)
        for i, s in enumerate(refs[:2]):
            try:
                text = request(s['url'], raw=True).decode('utf-8', 'replace')
                import mpdsub
                cues = mpdsub.ttml_cues(text) if '<tt' in text[:3000] else mpdsub.vtt_cues(text)
                lang = (s.get('language') or 'sv')[:2].lower()
                if cues:
                    subs.append((save_srt(vid, i, lang, mpdsub.to_srt(cues)), lang))
            except Exception as e:
                log('felirat %s: %r' % (s.get('url'), e), xbmc.LOGWARNING)
    if subs:
        announce(subs[0][0], subs[0][1], show, title, se[0], se[1], url)
        li.setSubtitles([p for p, _ in subs])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def show_debug():
    txt = ''
    for name, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(name), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('SVT Play – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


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
        elif m == 'grid':
            grid(p['s'])
        elif m == 'genres':
            genres()
        elif m == 'genre':
            genre(p['g'], p.get('s'))
        elif m == 'letters':
            letters()
        elif m == 'letter':
            letter(p['l'])
        elif m == 'show':
            show(p['p'], p.get('s'))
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
            play(p.get('v', ''), p.get('p', ''), p.get('n', ''), p.get('t', ''), p.get('sn', ''), p.get('en', ''),
                 bool(p.get('live')))
        elif m == 'debug':
            show_debug()
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:100], 8000, err=True)
        if m == 'play':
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


sys_argv, HANDLE = ['plugin://plugin.video.svtplayhu/'], -1
