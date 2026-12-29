# -*- coding: utf-8 -*-
"""RTV Slovenija (RTV 365) – a szlovén közmédia archívuma és élő adásai.

Katalógus és lejátszás: api.rtvslo.si/ava (a 365.rtvslo.si saját felülete).
Külön csoportban a lendvai magyar szerkesztőség műsorai (Hidak, Határtalan, Kanapé…) és az MMC TV.
Ha egy felvételhez szlovén felirat (VTT) tartozik, SRT-be alakítja, betölti, és jelzi a
„Magyar felirat automatikusan” szolgáltatásnak. Egyes műsorok (főleg a vásárolt filmek, sorozatok)
csak Szlovéniából nézhetők.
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
ADDON_ID = 'plugin.video.rtvslohu'
ICON = ADDON.getAddonInfo('icon')
API = 'https://api.rtvslo.si/ava'
CID = '82013fb3a531d5414f478747c1aca622'          # a 365.rtvslo.si nyilvános kliensazonosítója
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/rtvslohu/'

CHANNELS = [('tv.slo1', 'TV Slovenija 1'), ('tv.slo2', 'TV Slovenija 2'), ('tv.slo3', 'TV Slovenija 3'),
            ('tv.mmctv', 'MMC TV'), ('tv.kp', 'TV Koper-Capodistria'), ('tv.mb', 'TV Maribor')]
GENRE_HU = {'IGRANE VSEBINE': 'Filmek, sorozatok', 'INFORMATIVNE VSEBINE': 'Hírek, közélet',
            'IZOBRAŽEVALNE VSEBINE': 'Ismeretterjesztő, dokumentum', 'RAZVEDRILNE VSEBINE': 'Szórakoztató',
            'GLASBENE VSEBINE': 'Zene', 'ŠPORTNE VSEBINE': 'Sport', 'VERSKE VSEBINE': 'Vallás'}
NEWS = [('Dnevnik', 'dnevnik'), ('Odmevi', 'odmevi'), ('Tednik', 'tednik'), ('Globus', 'globus'),
        ('Utrip', 'utrip'), ('Dnevnik Slovencev v Italiji', 'dnevnik-slovencev')]
PAGE = 40


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('RTV Slovenija', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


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
    {'User-Agent': UA, 'Accept': 'application/json, */*', 'Origin': 'https://365.rtvslo.si',
     'Referer': 'https://365.rtvslo.si/'},
    {'User-Agent': 'python-requests/2.31.0', 'Accept': '*/*'},
]
_good = [0]


def _open(url, headers, timeout):
    if headers is None:
        import requests
        r = requests.get(url, timeout=timeout)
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


def request(url, timeout=30, raw=False, skip=()):
    if url.startswith('/'):
        url = API + url
    order = [_good[0]] + [i for i in range(len(HEADER_SETS)) if i != _good[0]]
    order = [i for i in order if i not in skip] or order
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
                raise RuntimeError('az RTV elutasította a kérést (HTTP %s)' % e.code)
            last = RuntimeError('az RTV hibát adott (HTTP %s)' % e.code)
        except ImportError:
            continue
        except Exception as e:
            log('kérés %s (mód %d): %r' % (url[:80], i, e), xbmc.LOGWARNING)
            last = e
    else:
        raise RuntimeError('nem sikerült elérni az RTV-t (%s)' % str(last)[:80])
    if raw:
        return body
    return json.loads(body.decode('utf-8', 'replace'))


def api(path, **params):
    params['client_id'] = CID
    url = '%s/%s?%s' % (API, path, urllib.parse.urlencode(params))
    tried = []
    d = None
    while len(tried) < len(HEADER_SETS):
        d = request(url, skip=tuple(tried))
        if isinstance(d, dict) and 'response' in d:
            return d['response']
        # válasz jött, de műsoradat nélkül (pl. elutasítás a böngészőadatok hiánya miatt):
        # a következő kérési móddal újra, és ha az bevált, ezután azt használjuk
        log('%s: műsoradat nélküli válasz (mód %d): %s' % (path, _good[0], str(d)[:300]), xbmc.LOGWARNING)
        tried.append(_good[0])
        _good[0] = next((i for i in range(len(HEADER_SETS)) if i not in tried), _good[0])
    msg = ''
    if isinstance(d, dict):
        e = d.get('error') or d.get('message') or d.get('status') or ''
        msg = e.get('message', '') if isinstance(e, dict) else str(e)
    raise RuntimeError('az RTV nem adott műsoradatot' + (': ' + msg[:80] if msg else ''))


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


def all_shows():
    def load():
        out = []
        for p in range(8):
            lst = (api('getShowsSearch', pageSize=500, pageNumber=p, sort='title', order='asc') or {}).get('response') or []
            if not lst:
                break
            for s in lst:
                if s.get('mediaType') not in ('tv', 'mixed') or not s.get('lastRecordingId'):
                    continue
                th = s.get('thumbnail') or {}
                out.append({'id': s.get('id'), 't': s.get('title') or '', 'g': ((s.get('genre') or {}).get('genres') or [''])[0],
                            'hu': 'HUN' in ((s.get('broadcast') or {}).get('language') or []) or
                                  'MAD' in ' '.join(s.get('unit') or []),
                            'img': th.get('fp1') or th.get('orig') or th.get('thumb') or '',
                            'd': ((s.get('broadcast') or {}).get('description') or '')[:500],
                            'last': s.get('lastRecording') or ''})
        return out
    return cached('musorok.json', 12, load)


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
    if info.get('episode'):
        tag.setEpisode(int(info['episode']))
        tag.setSeason(int(info.get('season') or 1))
    if info.get('duration'):
        try:
            tag.setDuration(int(info['duration']))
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


def ep_no(text):
    """'16/20' vagy 'Hildur, 5/6' -> 16 / 5"""
    m = re.search(r'(\d+)\s*/\s*\d+', text or '')
    return int(m.group(1)) if m else None


def secs(length):
    try:
        h, m, s = [int(x) for x in (length or '').split(':')]
        return h * 3600 + m * 60 + s
    except Exception:
        return None


def add_recording(r, show_name=''):
    rid = r.get('id')
    if not rid:
        return
    title = r.get('title') or ''
    show = show_name or r.get('showName') or ''
    date = (r.get('broadcastDate') or r.get('date') or '')[:10]
    label = title
    if date and not ep_no(title):
        label = '%s – %s' % (date, title)
    if show and show_name == '' and show.lower() not in title.lower():
        label = '%s: %s' % (show, label)
    imgs = r.get('images') or {}
    n = ep_no(r.get('episode') or '') or ep_no(title)
    add_item(label, url_for(m='play', i=rid, n=show, t=title, en=n or ''), r.get('description') or r.get('showDescription') or '',
             imgs.get('fp1') or imgs.get('orig') or r.get('showThumbnail') or '', folder=False, playable=True,
             info={'show': show if n else '', 'episode': n, 'duration': secs(r.get('length'))})


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'TV Slovenija 1–3, MMC TV, Koper, Maribor')
    add_item('[B]Magyar műsorok (Lendva)[/B]', url_for(m='hun'),
             'A lendvai magyar szerkesztőség: Hidak, Határtalan, Kanapé, Pitypang, Nagyító alatt, Súlypont…')
    add_item('Legújabb felvételek', url_for(m='latest'), 'Az archívum legfrissebb adásai')
    add_item('Hírek', url_for(m='news'), 'Dnevnik, Odmevi, Tednik, Globus, Utrip')
    add_item('Műfajok', url_for(m='genres'), 'Filmek és sorozatok, dokumentum, szórakoztató, zene, sport…')
    add_item('Műsorok A–Ž', url_for(m='letters'))
    add_item('Keresés', url_for(m='search'), 'Szlovén (vagy magyar) cím vagy egy szava, előzményekkel')
    end('files')


def live():
    for cid, name in CHANNELS:
        add_item('[B]%s[/B]' % name, url_for(m='live_play', c=cid, n=name), 'Élő adás', folder=False, playable=True)
    end('videos')


def show_items(shows):
    for s in shows:
        plot = s['d']
        if s.get('last'):
            plot = '[B]Utolsó adás: %s[/B]\n%s' % (s['last'][:10], plot)
        add_item(s['t'], url_for(m='show', s=s['id'], n=s['t']), plot, s['img'])


def hun():
    shows = sorted([s for s in all_shows() if s['hu']], key=lambda s: s['last'], reverse=True)
    add_item('[B]MMC TV – élő[/B]', url_for(m='live_play', c='tv.mmctv', n='MMC TV'), '', folder=False, playable=True)
    show_items(shows)
    end('tvshows')


def news():
    shows = all_shows()
    for name, key in NEWS:
        hit = next((s for s in shows if s['t'].lower() == name.lower()), None) or \
            next((s for s in shows if s['t'].lower().startswith(name.lower())), None)
        if hit:
            add_item(hit['t'], url_for(m='show', s=hit['id'], n=hit['t']), hit['d'], hit['img'])
    end('tvshows')


def genres():
    counts = {}
    for s in all_shows():
        if s['g'] in GENRE_HU:
            counts[s['g']] = counts.get(s['g'], 0) + 1
    for g, name in GENRE_HU.items():
        if counts.get(g):
            add_item('%s %s' % (name, grey('(%d)' % counts[g])), url_for(m='genre', g=g), g.title())
    end('files')


def genre(g):
    show_items(sorted([s for s in all_shows() if s['g'] == g], key=lambda s: s['last'], reverse=True))
    end('tvshows')


LETTERS = list('ABCČDEFGHIJKLMNOPRSŠTUVZŽ') + ['0-9']


def letters():
    for l in LETTERS:
        add_item(l, url_for(m='letter', l=l))
    end('files')


def letter(l):
    out = []
    for s in all_shows():
        first = (s['t'][:1] or '').upper()
        if (l == '0-9' and not first.isalpha()) or first == l:
            out.append(s)
    show_items(sorted(out, key=lambda s: s['t'].lower()))
    end('tvshows')


def show(sid, name, page=0):
    page = int(page)
    d = api('getSearch2', showId=sid, pageSize=PAGE, pageNumber=page, sort='date', order='desc')
    recs = d.get('recordings') or []
    for r in recs:
        add_recording(r, name)
    hits = int((d.get('meta') or {}).get('hits') or 0)
    if (page + 1) * PAGE < hits:
        add_item('[B]Régebbi adások »[/B] %s' % grey('(%d / %d)' % (page + 2, (hits + PAGE - 1) // PAGE)),
                 url_for(m='show', s=sid, n=name, p=page + 1))
    if not recs:
        add_item(grey('Ehhez a műsorhoz most nincs nézhető adás.'), url_for(m='noop'), folder=False)
    end('episodes')


def latest(page=0):
    page = int(page)
    d = api('getSearch2', pageSize=PAGE, pageNumber=page, sort='date', order='desc', clip='show')
    for r in d.get('recordings') or []:
        if r.get('mediaType') == 'video' and 'napovednik' not in (r.get('showName') or '').lower():
            add_recording(r)
    add_item('[B]Régebbiek »[/B]', url_for(m='latest', p=page + 1))
    end('videos')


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
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Szlovén vagy magyar cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('RTV Slovenija keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    ql = q.lower()
    shows = [s for s in all_shows() if ql in s['t'].lower()]
    show_items(shows[:30])
    d = api('getSearch2', q=q, pageSize=40, pageNumber=0, sort='date', order='desc')
    n = len(shows)
    for r in d.get('recordings') or []:
        if r.get('mediaType') == 'video':
            add_recording(r)
            n += 1
    if not n:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('videos')


# ---------------------------------------------------------------- lejátszás
def save_srt(rid, i, lang, srt):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    path = os.path.join(folder, '%s.%d.%s.srt' % (re.sub(r'\W', '', str(rid))[:40], i, lang))
    import mpdsub
    mpdsub.write(path, srt)
    return path


def announce(path, lang, show, title, season, episode, stream):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'rtvslo', 'path': mpdsub.coloured(path), 'lang': lang, 'series': show or title,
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


LANGS = {'slovenski': 'sl', 'slovenščina': 'sl', 'madžarski': 'hu', 'angleški': 'en', 'italijanski': 'it'}


def play(rid, show, title, episode):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    r = api('getRecordingDrm/%s' % rid)
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    if r.get('geoblocked') in (1, '1', True):
        raise RuntimeError('csak Szlovéniából nézhető – kapcsold be a szlovén VPN-t')
    m = api('getMedia/%s' % rid, jwt=r.get('jwt', ''))
    url = (m.get('addaptiveMedia') or {}).get('hls_sec') or (m.get('addaptiveMedia') or {}).get('hls')
    if not url:
        files = sorted(m.get('mediaFiles') or [], key=lambda x: -(x.get('bitrate') or 0))
        if files:
            st = files[0].get('streams') or {}
            url = st.get('hls_sec') or st.get('hls') or files[0].get('streamer', '') + files[0].get('file', '')
    if not url or 'intermission' in url:
        raise RuntimeError('az RTV nem adott lejátszható címet (lehet, hogy csak Szlovéniából nézhető)')
    show = show or r.get('showName') or ''
    title = title or r.get('title') or show
    en = int(episode) if str(episode).isdigit() else ep_no(r.get('episode') or '') or ep_no(title)
    li = stream_item(url, title)
    tag = li.getVideoInfoTag()
    tag.setTitle(title)
    if show and en:
        tag.setTvShowTitle(show)
        tag.setMediaType('episode')
        tag.setEpisode(en)
        tag.setSeason(1)
    subs = []
    if ADDON.getSetting('subs') != 'false':
        for i, s in enumerate((r.get('subtitles') or [])[:2]):
            try:
                if not s.get('file'):
                    continue
                text = request(s['file'], raw=True).decode('utf-8', 'replace')
                import mpdsub
                cues = mpdsub.vtt_cues(text) if 'WEBVTT' in text[:200] else []
                if not cues and '-->' in text:
                    cues = mpdsub.vtt_cues('WEBVTT\n\n' + text.replace(',', '.'))
                lang = LANGS.get((s.get('language') or '').strip().lower(), 'sl')
                if cues:
                    subs.append((save_srt(rid, i, lang, mpdsub.to_srt(cues)), lang))
            except Exception as ex:
                log('felirat %s: %r' % (s.get('file'), ex), xbmc.LOGWARNING)
    if subs:
        announce(subs[0][0], subs[0][1], show if en else '', title, 1 if en else None, en, url)
        li.setSubtitles([p for p, _ in subs])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def live_play(cid, name):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    d = api('getLiveStream/%s' % cid)
    files = [f for f in d.get('mediaFiles') or [] if f.get('type') == 'hls' or 'm3u8' in (f.get('file') or '')]
    if not files:
        raise RuntimeError('ez a csatorna most nem ad élő adást (vagy csak Szlovéniából nézhető)')
    f = files[0]
    url = (f.get('streamer') or '') + (f.get('file') or '')
    xbmcplugin.setResolvedUrl(HANDLE, True, stream_item(url, d.get('title') or name, live=True))


def show_debug():
    txt = ''
    for fname, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(fname), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('RTV Slovenija – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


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
        elif m == 'hun':
            hun()
        elif m == 'news':
            news()
        elif m == 'latest':
            latest(p.get('p', 0))
        elif m == 'genres':
            genres()
        elif m == 'genre':
            genre(p['g'])
        elif m == 'letters':
            letters()
        elif m == 'letter':
            letter(p['l'])
        elif m == 'show':
            show(p['s'], p.get('n', ''), p.get('p', 0))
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
            play(p['i'], p.get('n', ''), p.get('t', ''), p.get('en', ''))
        elif m == 'live_play':
            live_play(p['c'], p.get('n', ''))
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


sys_argv, HANDLE = ['plugin://plugin.video.rtvslohu/'], -1
