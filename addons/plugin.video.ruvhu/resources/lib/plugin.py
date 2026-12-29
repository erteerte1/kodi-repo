# -*- coding: utf-8 -*-
"""RÚV – az izlandi közmédia (RÚV, RÚV 2) archívuma és élő adása.

Katalógus: spilari.nyr.ruv.is/gql (a ruv.is lejátszójának GraphQL-felülete).
Lejátszás: az epizód HLS-címe az InputStream Adaptive-vel.
Az izlandi műsorok nagy részéhez külön izlandi felirat (WebVTT) tartozik: ezt SRT-be alakítja,
betölti, és jelzi a „Magyar felirat automatikusan” szolgáltatásnak. A külföldi műsorok izlandi
felirata és az „English subtitles” változatok felirata a képbe van égetve, azt nem lehet fordítani.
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
ADDON_ID = 'plugin.video.ruvhu'
ICON = ADDON.getAddonInfo('icon')
GQL = 'https://spilari.nyr.ruv.is/gql/'
GEO = 'https://geo.spilari.ruv.is/channel/%s'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/ruvhu/'

CHANNELS = [('ruv', 'RÚV'), ('ruv2', 'RÚV 2')]
MENU = [
    ('islenskar-thattaradir', 'Izlandi sorozatok', 'Ráðherrann, Verbúðin, Pabbahelgar, Vitjanir, Brot… – többnyire izlandi felirattal'),
    ('islenskt-bio', 'Izlandi filmek', ''),
    ('islenskt-heimildarefni', 'Izlandi dokumentumműsorok', ''),
    ('english-subtitles', 'Angol felirattal', 'Izlandi műsorok beégetett angol felirattal (ezeket nem kell fordítani)'),
    ('leiknar-thattaradir', 'Sorozatok (külföldi is)', 'A külföldi sorozatok izlandi felirata a képbe van égetve'),
    ('vinsaelast', 'Legnézettebb', ''),
    ('sidast-a-dagskra', 'Legutóbb adásban', ''),
    ('frettaefni', 'Hírek', 'Fréttir, Kastljós, Kveikur…'),
    ('kvikmyndir', 'Filmek', ''),
]
CAT_HU = {'annad': 'Egyéb', 'frettatengt-efni': 'Hírek, közélet', 'heimildarefni': 'Dokumentumműsorok',
          'ithrottir': 'Sport', 'krakkaruv': 'Gyerekeknek (KrakkaRÚV)', 'kvikmyndir': 'Filmek',
          'leikid-efni': 'Sorozatok, színház', 'listir': 'Művészetek', 'menning': 'Kultúra',
          'menntaruv': 'Ismeretterjesztés (MenntaRÚV)', 'samfelag-og-mannlif': 'Társadalom, emberek',
          'skemmtiefni': 'Szórakoztató', 'spjallthaettir': 'Beszélgetős műsorok', 'ungt-folk': 'Fiataloknak'}
ROMAN = {'I': 1, 'II': 2, 'III': 3, 'IV': 4, 'V': 5, 'VI': 6, 'VII': 7, 'VIII': 8, 'IX': 9, 'X': 10}


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('RÚV', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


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
    {'User-Agent': UA, 'Accept': 'application/json, */*', 'Origin': 'https://www.ruv.is',
     'Referer': 'https://www.ruv.is/'},
    {'User-Agent': 'python-requests/2.31.0', 'Accept': '*/*'},
]
_good = [0]


def _open(url, data, headers, timeout):
    if headers is None:
        import requests
        h = {'Content-Type': 'application/json'} if data is not None else {}
        r = requests.post(url, data=data, headers=h, timeout=timeout) if data is not None \
            else requests.get(url, timeout=timeout)
        if r.status_code >= 400:
            raise urllib.error.HTTPError(url, r.status_code, r.reason, r.headers, None)
        return r.content
    h = dict(headers)
    h['Accept-Encoding'] = 'gzip'
    if data is not None:
        h['Content-Type'] = 'application/json'
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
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
    for attempt, i in enumerate(order + [order[0]]):
        if attempt == len(order):
            xbmc.sleep(1500)
        try:
            body = _open(url, data, HEADER_SETS[i], timeout)
            _good[0] = i
            break
        except urllib.error.HTTPError as e:
            if raw or e.code in (403, 404, 451):
                raise RuntimeError('a RÚV elutasította a kérést (HTTP %s)' % e.code)
            last = RuntimeError('a RÚV hibát adott (HTTP %s)' % e.code)
        except ImportError:
            continue
        except Exception as e:
            log('kérés %s (mód %d): %r' % (url[:80], i, e), xbmc.LOGWARNING)
            last = e
    else:
        raise RuntimeError('nem sikerült elérni a RÚV-ot (%s)' % str(last)[:80])
    if raw:
        return body
    return json.loads(body.decode('utf-8', 'replace'))


def gql(query, variables=None):
    d = request(GQL, {'query': query, 'variables': variables or {}})
    if not isinstance(d, dict) or not d.get('data'):
        err = (d.get('errors') or [{}])[0].get('message', '') if isinstance(d, dict) else ''
        raise RuntimeError('a RÚV katalógusa nem válaszolt (%s)' % err[:80])
    return d['data']


Q_PANELS = '''query($t: Station!) { Featured(station: $t) { panels { title slug type programs { id } } } }'''
Q_PANEL = '''query($t: Station!, $s: [String!]) { Featured(station: $t) { panels(slug: {value: $s}) {
  title slug programs { title foreign_title programID description short_description image portrait_image
  episodes { id title rating image } } } } }'''
Q_CATS = '''query($t: StationSearch!) { Category(station: $t) { categories { title slug } } }'''
Q_CAT = '''query($t: StationSearch!, $c: String!) { Category(station: $t, category: $c) { categories { title slug
  programs { title programID short_description image } } } }'''
Q_SEARCH = '''query($t: SearchQueryType!, $x: String!) { Search(type: $t, text: $x) { id episodeId title image description } }'''
Q_PROGRAM = '''query($p: Int!) { Program(id: $p) { title foreign_title description short_description image
  reverse_episode_order episodes { id title number firstrun duration image description scope
  open_subtitles subtitles { name value } } } }'''
Q_EPISODE = '''query($p: Int!, $e: [String!]) { Program(id: $p) { title foreign_title episodes(limit: 1, id: {value: $e}) {
  id title number duration file scope image description open_subtitles closed_subtitles subtitles { name value } } } }'''
Q_ONAIR = '''query { a: OnAir(channel: ruv) { now { title description } } b: OnAir(channel: ruv2) { now { title description } } }'''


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
    hu = fordit([p[len(p.elotag):] for _, p in rows], 'is', profile_path('leirasok.json'), log)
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


def split_season(title):
    """'Ráðherrann II' -> ('Ráðherrann', 2); 'Kanarí' -> ('Kanarí', None)."""
    t = (title or '').strip()
    m = re.match(r'^(.*?)\s+([IVX]{1,4})(?:\s*[-:–].*)?$', t)
    if m and m.group(2) in ROMAN:
        return m.group(1).strip(), ROMAN[m.group(2)]
    return t, None


def add_program(p):
    pid = p.get('programID') or p.get('id')
    if not pid:
        return False
    title = p.get('title') or ''
    plot = idegen(p.get('description') or p.get('short_description'))
    if p.get('foreign_title') and p['foreign_title'] != title:
        plot = idegen(plot, '[B]%s[/B]\n' % p['foreign_title'])
    eps = p.get('episodes') or []
    if len(eps) == 1 and 'episodes' in p:
        add_item(title, url_for(m='play', p=pid, e=eps[0]['id'], t=title), plot, p.get('image', ''),
                 folder=False, playable=True)
    else:
        add_item(title, url_for(m='program', p=pid), plot, p.get('image', ''))
    return True


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'RÚV és RÚV 2 – izlandi VPN kell')
    for slug, name, plot in MENU:
        add_item(name, url_for(m='panel', s=slug), plot)
    add_item('Minden válogatás', url_for(m='panels'), 'A RÚV kezdőlapjának összes sora (karácsony, skandináv, brit sorozatok…)')
    add_item('Kategóriák', url_for(m='cats'))
    add_item('Keresés', url_for(m='search'), 'Izlandi cím vagy egy szava, előzményekkel')
    end('files')


def live():
    try:
        oa = gql(Q_ONAIR)
    except Exception:
        oa = {}
    for (cid, name), key in zip(CHANNELS, ('a', 'b')):
        now = ((oa.get(key) or {}).get('now') or {})
        label = '[B]%s[/B]' % name + (' – ' + now['title'] if now.get('title') else '')
        add_item(label, url_for(m='live_play', c=cid, n=name, t=now.get('title') or name),
                 idegen(now.get('description')), folder=False, playable=True)
    end('videos')


def panels():
    for p in gql(Q_PANELS, {'t': 'tv'})['Featured']['panels']:
        if p.get('programs') and p.get('slug'):
            add_item('%s %s' % (p['title'], grey('(%d)' % len(p['programs']))), url_for(m='panel', s=p['slug']))
    end('files')


def panel(slug):
    ps = gql(Q_PANEL, {'t': 'tv', 's': [slug]})['Featured']['panels']
    progs = ps[0].get('programs') if ps else []
    seen, n = set(), 0
    for p in progs or []:
        if p.get('programID') in seen:
            continue
        seen.add(p.get('programID'))
        n += add_program(p)
    if not n:
        add_item(grey('Itt most nincs semmi.'), url_for(m='noop'), folder=False)
    end('tvshows')


def cats():
    for c in gql(Q_CATS, {'t': 'tv'})['Category']['categories']:
        if c.get('slug'):
            add_item(CAT_HU.get(c['slug'], c['title']), url_for(m='cat', c=c['slug']), c['title'])
    end('files')


def cat(slug):
    cs = gql(Q_CAT, {'t': 'tv', 'c': slug})['Category']['categories']
    for c in cs:
        for p in c.get('programs') or []:
            add_program(p)
    end('tvshows')


def program(pid):
    P = gql(Q_PROGRAM, {'p': int(pid)})['Program']
    if not P:
        raise RuntimeError('a műsor nem található')
    show, season = split_season(P.get('title'))
    eps = P.get('episodes') or []
    if P.get('reverse_episode_order'):                     # sorozat: az első résszel kezdjük
        eps = sorted(eps, key=lambda e: (e.get('number') or 0, e.get('firstrun') or ''))
    fan = P.get('image', '')
    for e in eps:
        title = e.get('title') or P.get('title')
        label = title
        m = re.match(r'Þáttur\s+(\d+)\s+af\s+(\d+)', title or '')
        if m:
            label = '%s. rész (%s)' % (m.group(1), m.group(2))
        elif e.get('firstrun') and not P.get('reverse_episode_order'):
            label = '%s – %s' % (e['firstrun'][:10], title)
        marks = []
        if e.get('subtitles') and not e.get('open_subtitles'):
            marks.append('[COLOR lightgreen]izlandi felirat[/COLOR]')
        elif e.get('subtitles'):
            marks.append('[COLOR khaki]izlandi felirat + beégetett[/COLOR]')
        elif e.get('open_subtitles'):
            marks.append(grey('beégetett felirat'))
        if e.get('scope') == 'Global':
            marks.append(grey('VPN nélkül is'))
        if marks:
            label += '  ' + ' · '.join(marks)
        add_item(label, url_for(m='play', p=pid, e=e['id'], t=title), idegen(e.get('description') or P.get('description')),
                 (e.get('image') or fan or '').replace('$$IMAGESIZE$$', '960'), fan, folder=False, playable=True,
                 info={'show': show, 'season': season or (1 if P.get('reverse_episode_order') else None),
                       'episode': e.get('number'), 'duration': e.get('duration')})
    if not eps:
        add_item(grey('Ehhez a műsorhoz most nincs nézhető adás.'), url_for(m='noop'), folder=False)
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
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Izlandi cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('RÚV keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    hits = gql(Q_SEARCH, {'t': 'tv', 'x': q}).get('Search') or []
    seen = set()
    for h in hits:
        if h.get('id') in seen:
            continue
        seen.add(h.get('id'))
        name = (h.get('title') or '').split(':')[0].strip()      # 'Kastljós: aznapi téma' -> 'Kastljós'
        add_item(name or h.get('title', ''), url_for(m='program', p=h['id']), idegen(h.get('description')), h.get('image') or '')
    if not hits:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('tvshows')


# ---------------------------------------------------------------- lejátszás
def save_srt(eid, i, lang, srt):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    path = os.path.join(folder, '%s.%d.%s.srt' % (re.sub(r'\W', '', eid)[:40], i, lang))
    import mpdsub
    mpdsub.write(path, srt)
    return path


def announce(path, lang, show, title, season, episode, stream):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'ruv', 'path': mpdsub.coloured(path), 'lang': lang, 'series': show or title,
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


def play(pid, eid, title):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    P = gql(Q_EPISODE, {'p': int(pid), 'e': [eid]})['Program']
    eps = (P or {}).get('episodes') or []
    if not eps or not eps[0].get('file'):
        raise RuntimeError('ehhez a részhez nincs lejátszható videó')
    e = eps[0]
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(P, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    url = e['file']
    show, season = split_season(P.get('title'))
    ep_no = e.get('number')
    if e.get('scope') == 'Domestic':
        log('csak Izlandon nézhető (izlandi VPN kell): %s' % url)
    li = stream_item(url, e.get('title') or title or show)
    tag = li.getVideoInfoTag()
    tag.setTitle(e.get('title') or title or show)
    if ep_no:
        tag.setTvShowTitle(show)
        tag.setEpisode(int(ep_no))
        tag.setSeason(int(season or 1))
    subs = []
    if ADDON.getSetting('subs') != 'false':
        for i, s in enumerate((e.get('subtitles') or [])[:2]):
            try:
                text = request(s['value'], raw=True).decode('utf-8', 'replace')
                import mpdsub
                cues = mpdsub.vtt_cues(text)
                lang = (s.get('name') or 'is')[:2].lower()
                if cues:
                    subs.append((save_srt(eid, i, lang, mpdsub.to_srt(cues)), lang))
            except Exception as ex:
                log('felirat %s: %r' % (s.get('value'), ex), xbmc.LOGWARNING)
    if subs:
        announce(subs[0][0], subs[0][1], show, e.get('title') or title, season or (1 if ep_no else None), ep_no, url)
        li.setSubtitles([p for p, _ in subs])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def live_play(cid, name, title):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    d = request(GEO % cid)
    url = d.get('url') or d.get('switcher')
    if not url:
        raise RuntimeError('a RÚV nem adott élő címet')
    if d.get('geoblock') and d.get('country_code') not in ('IS', None):
        log('élő adás %s országból (%s) – izlandi VPN kell' % (d.get('country_code'), url))
    xbmcplugin.setResolvedUrl(HANDLE, True, stream_item(url, '%s – %s' % (name, title), live=True))


def show_debug():
    txt = ''
    for fname, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(fname), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('RÚV – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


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
        elif m == 'panels':
            panels()
        elif m == 'panel':
            panel(p['s'])
        elif m == 'cats':
            cats()
        elif m == 'cat':
            cat(p['c'])
        elif m == 'program':
            program(p['p'])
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
            play(p['p'], p['e'], p.get('t', ''))
        elif m == 'live_play':
            live_play(p['c'], p.get('n', ''), p.get('t', ''))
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


sys_argv, HANDLE = ['plugin://plugin.video.ruvhu/'], -1
