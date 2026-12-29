# -*- coding: utf-8 -*-
"""NRK TV – a norvég közmédia archívuma és élő adásai.

Katalógus és lejátszás: psapi.nrk.no (a tv.nrk.no saját felülete).
A műsorokhoz külön norvég felirat (WebVTT) tartozik – „på all tale” (teljes) vagy csak az idegen
nyelvű részek fordítása. SRT-be alakítja, betölti, és jelzi a „Magyar felirat automatikusan”
szolgáltatásnak. A legtöbb műsor és az élő adás csak Norvégiából (norvég VPN) nézhető.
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
ADDON_ID = 'plugin.video.nrkhu'
ICON = ADDON.getAddonInfo('icon')
API = 'https://psapi.nrk.no'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/nrkhu/'

CHANNELS = [('nrk1', 'NRK1'), ('nrk2', 'NRK2'), ('nrk3', 'NRK3'), ('nrksuper', 'NRK Super')]
NEWS = [('dagsrevyen', 'Dagsrevyen', 'Esti főhíradó (19:00)'),
        ('dagsrevyen-21', 'Dagsrevyen 21', 'Késő esti híradó'),
        ('urix', 'Urix', 'Külpolitikai magazin'),
        ('debatten', 'Debatten', 'Közéleti vita'),
        ('politisk-kvarter-tv', 'Politisk kvarter', 'Reggeli politikai interjúk'),
        ('distriktsnyheter-oestlandssendingen', 'Østlandssendingen', 'Regionális hírek')]
PAGE_HU = {'drama-serier': 'Sorozatok', 'dokumentar': 'Dokumentumfilmek', 'barn': 'Gyerekeknek', 'dyr': 'Állatok',
           'familie': 'Családi', 'film': 'Filmek', 'hjem-interior-og-design': 'Otthon, design', 'humor': 'Humor',
           'klima-og-miljo': 'Klíma, környezet', 'kropp-og-helse': 'Test és egészség', 'kunst-og-scene': 'Művészet, színpad',
           'litteratur': 'Irodalom', 'mat': 'Gasztronómia', 'musikk': 'Zene', 'natur': 'Természet',
           'nrk-arkivet': 'NRK-archívum', 'nyheter': 'Hírek', 'konkurranser-og-reality-tv': 'Vetélkedő, reality',
           'reise': 'Utazás', 'samisk': 'Számi', 'show-og-underholdning': 'Show, szórakoztató', 'sport': 'Sport',
           'teknologi-og-vitenskap': 'Technika, tudomány'}


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('NRK', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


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
    {'User-Agent': UA, 'Accept': 'application/json, */*', 'Origin': 'https://tv.nrk.no',
     'Referer': 'https://tv.nrk.no/'},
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
                raise RuntimeError('az NRK elutasította a kérést (HTTP %s)' % e.code)
            last = RuntimeError('az NRK hibát adott (HTTP %s)' % e.code)
        except ImportError:
            continue
        except Exception as e:
            log('kérés %s (mód %d): %r' % (url[:80], i, e), xbmc.LOGWARNING)
            last = e
    else:
        raise RuntimeError('nem sikerült elérni az NRK-t (%s)' % str(last)[:80])
    if raw:
        return body
    return json.loads(body.decode('utf-8', 'replace'))


# ---------------------------------------------------------------- segédek
def pick_img(images, want=960):
    """NRK képlista: [{'url'|'uri'|'imageUrl', 'width'|'pixelWidth'}] -> a kívánt mérethez legközelebbi."""
    best = ''
    for im in images or []:
        u = im.get('url') or im.get('uri') or im.get('imageUrl') or ''
        w = im.get('width') or im.get('pixelWidth') or 0
        if u and (not best or w <= want):
            best = u
    return best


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
        if '?m=play&' in url:
            cm = (cm or []) + [('Letöltés', 'RunPlugin(%s)' % url.replace('?m=play&', '?m=dl&', 1))]
    if cm:
        li.addContextMenuItems(cm)
    _sorok.append((url, li, folder, plot))


_sorok = []


def leirasok():
    """Az összegyűlt sorok idegen nyelvű leírásait egyben fordítja le."""
    rows = [(li, p) for _, li, _, p in _sorok if isinstance(p, Idegen)]
    if not rows or xbmcaddon.Addon().getSetting('leiras_hu') == 'false':
        return
    hu = fordit([p[len(p.elotag):] for _, p in rows], 'no', profile_path('leirasok.json'), log)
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


def geo_mark(blocked):
    return '' if blocked else '  ' + grey('VPN nélkül is')


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'NRK1, NRK2, NRK3, NRK Super – norvég VPN kell')
    add_item('Hírek', url_for(m='news'), 'Dagsrevyen, Urix, Debatten, Politisk kvarter…')
    add_item('Sorozatok', url_for(m='page', p='drama-serier'), 'Krimi, dráma, norvég sorozatok, Skam…')
    add_item('Filmek', url_for(m='page', p='film'))
    add_item('Dokumentumfilmek', url_for(m='page', p='dokumentar'))
    add_item('Kezdőlap', url_for(m='page', p='frontpage'), 'Az NRK TV kezdőlapjának ajánlatai')
    add_item('Minden kategória', url_for(m='pages'))
    add_item('Keresés', url_for(m='search'), 'Norvég cím vagy egy szava, előzményekkel')
    add_item('Letöltött részek', url_for(m='downloads'),
             'Egy részt a helyi menüjéből (hosszan nyomva) „Letöltés” paranccsal tölthetsz le; itt akadás nélkül, '
             'a norvég felirattal és a magyar fordítással játszható le.')
    end('files')


def live():
    for cid, name in CHANNELS:
        add_item('[B]%s[/B]' % name, url_for(m='live_play', c=cid, n=name), 'Élő adás – norvég VPN kell',
                 folder=False, playable=True)
    end('videos')


def news():
    for sid, name, plot in NEWS:
        add_item(name, url_for(m='series', s=sid), plot)
    end('files')


def pages():
    for p in request('/tv/pages').get('pageListItems') or []:
        add_item(PAGE_HU.get(p['id'], p.get('title', p['id'])), url_for(m='page', p=p['id']), p.get('title', ''),
                 pick_img((p.get('image') or {}).get('webImages')))
    end('files')


def page(pid, sec=None):
    d = request('/tv/pages/%s' % pid)
    secs = []
    hero = []
    for s in d.get('sections') or []:
        inc = s.get('included') or {}
        plugs = inc.get('plugs') or []
        if not plugs:
            continue
        if not inc.get('title') or len(plugs) == 1:
            hero += plugs
        else:
            secs.append((inc['title'], plugs))
    if hero:
        secs.insert(0, ('Kiemelt', hero))
    if sec is None:
        for i, (title, plugs) in enumerate(secs):
            add_item('%s %s' % (title, grey('(%d)' % len(plugs))), url_for(m='page', p=pid, s=i))
        end('files')
        return
    _, plugs = secs[int(sec)]
    for pl in plugs:
        add_plug(pl)
    end('tvshows')


def add_plug(pl):
    t = pl.get('targetType')
    c = pl.get('displayContractContent') or {}
    title = c.get('contentTitle') or ''
    plot = idegen(c.get('description'))
    thumb = pick_img((c.get('displayContractImage') or {}).get('webImages'))
    tgt = pl.get(t) or {}
    blocked = (tgt.get('usageRights') or {}).get('isGeoBlocked', True)
    if t == 'series' and tgt.get('seriesId'):
        add_item(title + geo_mark(blocked), url_for(m='series', s=tgt['seriesId']), plot, thumb)
    elif t in ('episode', 'standaloneProgram') and tgt.get('programId'):
        add_item(title + geo_mark(blocked), url_for(m='play', i=tgt['programId'], t=title), plot, thumb,
                 folder=False, playable=True)


def series_meta(sid):
    d = request('/tv/catalog/series/%s' % sid)
    typ = d.get('seriesType') or 'standard'
    head = d.get(typ) or {}
    title = (head.get('titles') or {}).get('title') or sid
    seasons = [(x.get('name'), x.get('title')) for x in (d.get('_links') or {}).get('seasons') or [] if x.get('name')]
    return d, typ, title, head, seasons


def series(sid):
    d, typ, title, head, seasons = series_meta(sid)
    fan = pick_img(head.get('backdropImage') or head.get('image'), 1920)
    plot = idegen((head.get('titles') or {}).get('subtitle'))
    if typ == 'news' or (seasons and not seasons[0][0].isdigit()):
        # hírműsor: havi „évadok”, a legfrissebb elöl
        add_item('[B]Legújabb adások[/B]', url_for(m='season', s=sid, n=seasons[0][0] if seasons else ''), plot, fan, fan)
        for name, stitle in seasons[1:]:
            add_item(stitle or name, url_for(m='season', s=sid, n=name), plot, fan, fan)
        end('files')
        return
    if len(seasons) == 1:
        return season(sid, seasons[0][0])
    for name, stitle in seasons:
        label = stitle or name
        label = re.sub(r'^Sesong', 'Évad', label)
        add_item(label, url_for(m='season', s=sid, n=name), plot, fan, fan)
    extra = [s for s in ((d.get('navigation') or {}).get('sections') or []) if s.get('id') == 'extramaterial']
    if extra:
        add_item(grey('Extrák'), url_for(m='season', s=sid, n='extramaterial'), plot, fan, fan)
    if not seasons:
        add_item(grey('Ehhez a műsorhoz most nincs nézhető adás.'), url_for(m='noop'), folder=False)
    end('files')


def season(sid, name):
    _, typ, show, head, _ = series_meta(sid)
    d = request('/tv/catalog/series/%s/seasons/%s' % (sid, name))
    emb = d.get('_embedded') or {}
    eps = emb.get('episodes') or emb.get('instalments') or []
    if isinstance(eps, dict):
        eps = (eps.get('_embedded') or {}).get('episodes') or (eps.get('_embedded') or {}).get('instalments') or []
    snum = int(name) if str(name).isdigit() and len(str(name)) <= 3 else None
    fan = pick_img(head.get('backdropImage') or head.get('image'), 1920)
    n = 0
    for e in eps:
        pid = e.get('prfId')
        if not pid:
            continue
        t = (e.get('titles') or {}).get('title') or ''
        plot = idegen((e.get('titles') or {}).get('subtitle'))
        blocked = ((e.get('usageRights') or {}).get('geoBlock') or {}).get('isGeoBlocked', True)
        avail = (e.get('availability') or {}).get('status')
        label = t + geo_mark(blocked)
        if avail and avail != 'available':
            label += '  ' + grey('(%s)' % ((e.get('availability') or {}).get('label') or 'nem elérhető'))
        epno = e.get('sequenceNumber') if snum else None
        add_item(label, url_for(m='play', i=pid, n=show, t=t, sn=snum or '', en=epno or ''), plot,
                 pick_img(e.get('image')), fan, folder=False, playable=True,
                 info={'show': show if snum else '', 'season': snum, 'episode': epno,
                       'duration': e.get('durationInSeconds')})
        n += 1
    if not n:
        add_item(grey('Itt most nincs nézhető adás.'), url_for(m='noop'), folder=False)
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
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Norvég cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('NRK TV keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    d = request('/search?' + urllib.parse.urlencode({'q': q, 'pageSize': 40}))
    n = 0
    for h in d.get('hits') or []:
        hit = h.get('hit') or {}
        if hit.get('sourceMedium') not in (None, 'tv') or hit.get('hasRights') is False:
            continue
        url = hit.get('url') or ''
        title = hit.get('title') or ''
        thumb = pick_img((hit.get('image') or {}).get('webImages'))
        parts = url.split('/')
        if h.get('type') == 'serie' and len(parts) >= 2:
            add_item(title, url_for(m='series', s=parts[1]), idegen(hit.get('description')), thumb)
        elif len(parts) >= 2:
            add_item(title, url_for(m='play', i=parts[-1], t=title), idegen(hit.get('description')), thumb,
                     folder=False, playable=True)
        else:
            continue
        n += 1
    if not n:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('videos')


# ---------------------------------------------------------------- lejátszás
def save_srt(pid, i, lang, srt):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    path = os.path.join(folder, '%s.%d.%s.srt' % (re.sub(r'\W', '', pid)[:40], i, lang))
    import mpdsub
    mpdsub.write(path, srt)
    return path


def announce(path, lang, show, title, season, episode, stream):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'nrk', 'path': mpdsub.coloured(path), 'lang': lang, 'series': show or title,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}))


def stream_item(url, title, live=False):
    li = xbmcgui.ListItem(title, path=url)
    li.setContentLookup(False)
    li.setMimeType('application/vnd.apple.mpegurl')
    # Alapból a Kodi saját lejátszója: az NRK egyben (kép+hang) küldött TS-darabjait az InputStream Adaptive
    # néhány dobozon pár másodpercenként megakasztja. A beállításokban visszaváltható.
    if ADDON.getSetting('player') == '1' and has_addon('inputstream.adaptive'):
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.manifest_type', 'hls')
        hdr = urllib.parse.urlencode({'User-Agent': UA})
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    if live:
        li.setProperty('IsLive', 'true')
    return li


def manifest(kind, pid):
    # alapból Telenor: az Akamai és az NRK saját választása Magyarországon akadozott
    cdn = {'0': 'telenor', '1': 'akamai', '2': '', '3': 'globalconnect'}.get(ADDON.getSetting('cdn') or '0', 'telenor')
    m = request('/playback/manifest/%s/%s%s' % (kind, pid, '?preferredCdn=' + cdn if cdn else ''))
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(m, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    if m.get('playability') != 'playable':
        np = m.get('nonPlayable') or {}
        msg = np.get('endUserMessage') or 'nem játszható le'
        if np.get('messageType', '').lower().find('geo') >= 0 or 'utenfor Norge' in msg:
            msg = 'csak Norvégiából nézhető – kapcsold be a norvég VPN-t'
        raise RuntimeError(msg)
    pl = m.get('playable') or {}
    assets = [a for a in pl.get('assets') or [] if a.get('url') and not a.get('encrypted')]
    if not assets:
        raise RuntimeError('az NRK nem adott lejátszható címet')
    url = assets[0]['url']
    return url, pl


MAXH = {'0': 0, '1': 1080, '2': 720, '3': 540, '4': 360}


def pick_variant(url):
    """A mesterlistából a beállított felbontásnál nem nagyobb, legjobb változat címe.
    Kisebb adatfolyam = kevesebb akadás lassabb kapcsolatnál. Hiba esetén marad az eredeti cím."""
    maxh = MAXH.get(ADDON.getSetting('quality') or '2', 720)
    if not maxh or ADDON.getSetting('player') == '1':
        return url
    try:
        text = request(url, raw=True).decode('utf-8', 'replace')
    except Exception as e:
        log('mesterlista: %r' % e)
        return url
    best = None
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not line.startswith('#EXT-X-STREAM-INF'):
            continue
        bw = int((re.search(r'BANDWIDTH=(\d+)', line) or [0, 0])[1])
        h = int((re.search(r'RESOLUTION=\d+x(\d+)', line) or [0, 0])[1])
        nxt = next((l for l in lines[i + 1:] if l and not l.startswith('#')), '')
        if not nxt or (h and h > maxh):
            continue
        if best is None or bw > best[0]:
            best = (bw, urllib.parse.urljoin(url, nxt.strip()), h)
    if best:
        log('változat: %sp, %d kbit/s' % (best[2], best[0] // 1000))
        return best[1]
    return url


def sub_rank(s):
    """Teljes norvég felirat („på all tale”, ttv) elöl, utána az idegen nyelvű részek fordítása (nor)."""
    typ = (s.get('type') or '').lower()
    return {'ttv': 0, 'nor': 1}.get(typ, 2)


def fill_meta(pid, show, title, season, episode):
    if not show:
        try:
            md = request('/playback/metadata/program/%s' % pid)
            pt = (md.get('preplay') or {}).get('titles') or {}
            show, title = pt.get('title') or show, title or pt.get('subtitle') or ''
            ser = md.get('series') or {}
            if ser.get('id') and not season and str(ser.get('seasonId', '')).isdigit():
                season = str(ser['seasonId'])
                mm = re.match(r'\s*(\d+)\.', pt.get('subtitle') or '')          # '14. Brødre' -> 14. rész
                if mm and not episode:
                    episode = mm.group(1)
        except Exception as e:
            log('metadata: %r' % e)
    return show, title, season, episode


def fetch_subs(pid, pl, limit=2):
    subs = []
    if ADDON.getSetting('subs') == 'false':
        return subs
    for i, s in enumerate(sorted([s for s in pl.get('subtitles') or [] if s.get('webVtt')], key=sub_rank)[:limit]):
        try:
            text = request(s['webVtt'], raw=True).decode('utf-8', 'replace')
            import mpdsub
            cues = mpdsub.vtt_cues(text)
            lang = (s.get('language') or 'nb')[:2].lower()
            if cues:
                subs.append((mpdsub.to_srt(cues), lang))
        except Exception as ex:
            log('felirat %s: %r' % (s.get('webVtt'), ex), xbmc.LOGWARNING)
    return subs


def play(pid, show, title, season, episode):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    url, pl = manifest('program', pid)
    show, title, season, episode = fill_meta(pid, show, title, season, episode)
    media = pick_variant(url)
    mode = ADDON.getSetting('javitas') or '0'
    if ADDON.getSetting('player') != '1' and mode == '0':
        import folyam                       # javított HLS: összefésült darabok a háttérszolgáltatáson át
        url = folyam.hls_url(media)
        li = stream_item(url, title or show)
    elif ADDON.getSetting('player') != '1' and mode == '1':
        import folyam                       # egyetlen folyamatos adás (tartalék mód, tekerés nélkül)
        url = folyam.proxy_url(media)
        li = stream_item(url, title or show)
        li.setMimeType('video/mp2t')
    else:
        url = media                         # a fordító a ténylegesen lejátszott címet várja
        li = stream_item(media, title or show)
    tag = li.getVideoInfoTag()
    tag.setTitle(title or show)
    sn = int(season) if str(season).isdigit() else None
    en = int(episode) if str(episode).isdigit() else None
    if show and en:
        tag.setTvShowTitle(show)
        tag.setMediaType('episode')
        tag.setEpisode(en)
        if sn:
            tag.setSeason(sn)
    subs = [(save_srt(pid, i, lang, srt), lang) for i, (srt, lang) in enumerate(fetch_subs(pid, pl))]
    if subs:
        announce(subs[0][0], subs[0][1], show if en else '', title or show, sn, en, url)
        li.setSubtitles([p for p, _ in subs])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


# ---------------------------------------------------------------- letöltés
# A részt egyetlen videófájlba (MPEG-TS) tölti le, mellé a norvég feliratot és egy kis adatlapot.
# A „Letöltött részek” mappából lejátszva a magyar fordító is ugyanúgy működik, mint élőben.
def dl_dir(ask=True):
    d = ADDON.getSetting('dl_dir')
    if not d and ask:
        start = '/storage/emulated/0/' if os.path.isdir('/storage/emulated/0/') else ''
        d = xbmcgui.Dialog().browse(3, 'Hová töltsem le az NRK-részeket?', 'files', '', False, False, start)
        if d:
            ADDON.setSetting('dl_dir', d)
    return xbmcvfs.translatePath(d) if d else ''


def safe_name(t):
    t = re.sub(r'[\\/:*?"<>|]+', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()[:120] or 'NRK'


def pick_variant_dl(url):
    maxh = MAXH.get(ADDON.getSetting('quality') or '2', 720) or 100000
    text = request(url, raw=True).decode('utf-8', 'replace')
    lines = text.splitlines()
    best = None
    for i, line in enumerate(lines):
        if not line.startswith('#EXT-X-STREAM-INF'):
            continue
        bw = int((re.search(r'BANDWIDTH=(\d+)', line) or [0, 0])[1])
        h = int((re.search(r'RESOLUTION=\d+x(\d+)', line) or [0, 0])[1])
        nxt = next((l for l in lines[i + 1:] if l and not l.startswith('#')), '')
        if nxt and (not h or h <= maxh) and (best is None or bw > best[0]):
            best = (bw, urllib.parse.urljoin(url, nxt.strip()))
    return best[1] if best else url


def download(pid, show, title, season, episode):
    folder = dl_dir()
    if not folder:
        return
    url, pl = manifest('program', pid)
    show, title, season, episode = fill_meta(pid, show, title, season, episode)
    sn = int(season) if str(season).isdigit() else None
    en = int(episode) if str(episode).isdigit() else None
    name = show or title
    if en:
        name += (' S%02dE%02d' % (sn, en)) if sn else (' %d. rész' % en)
    if title and title != show:
        name += ' - ' + title
    base = os.path.join(folder, safe_name(name))
    if os.path.exists(base + '.ts'):
        notify('Már le van töltve: %s' % name)
        return
    try:
        os.makedirs(folder, exist_ok=True)
        open(base + '.part', 'wb').close()
    except Exception as e:
        log('letöltési mappa: %r' % e, xbmc.LOGERROR)
        notify('Ebbe a mappába nem tudok írni – válassz másikat a beállításokban', 8000, err=True)
        return
    import requests
    import folyam
    sess = requests.Session()
    sess.headers['User-Agent'] = UA
    segs = folyam._segments(sess, pick_variant_dl(url))
    if not segs:
        os.remove(base + '.part')
        raise RuntimeError('az NRK nem adott letölthető darabokat')
    subs = fetch_subs(pid, pl, 1)
    sub_path = ''
    if subs:
        import mpdsub
        sub_path = base + '.%s.srt' % subs[0][1]
        with open(sub_path, 'w', encoding='utf-8') as f:
            f.write(mpdsub.plain(subs[0][0]))
    with open(base + '.nrk.json', 'w', encoding='utf-8') as f:
        json.dump({'pid': pid, 'show': show if en else '', 'title': title or show, 'season': sn, 'episode': en,
                   'sub': os.path.basename(sub_path), 'lang': subs[0][1] if subs else ''}, f, ensure_ascii=False)
    win = xbmcgui.Window(10000)
    win.clearProperty('nrkhu.dl.stop')
    mon = xbmc.Monitor()
    bar = xbmcgui.DialogProgressBG()
    bar.create('NRK letöltés', name)
    st, size, ok = {}, 0, True
    try:
        with open(base + '.part', 'wb') as out:
            for k, u in enumerate(segs):
                if mon.abortRequested() or win.getProperty('nrkhu.dl.stop') == base:
                    ok = False
                    break
                data = None
                for attempt in range(5):
                    try:
                        r = sess.get(u, timeout=30)
                        if r.status_code == 200:
                            data = r.content
                            break
                    except Exception as e:
                        log('letöltés, darab %d (%d. próba): %r' % (k, attempt + 1, e), xbmc.LOGWARNING)
                    if mon.waitForAbort(2):
                        break
                if data is None:
                    log('darab kimaradt: %s' % u, xbmc.LOGWARNING)
                    continue
                data = folyam.fix_cc(folyam.interleave(data), st)
                out.write(data)
                size += len(data)
                pct = int((k + 1) * 100 / len(segs))
                bar.update(pct, 'NRK letöltés – %d%%' % pct, '%s  (%d MB)' % (name, size // 1048576))
                win.setProperty('nrkhu.dl.pct.' + os.path.basename(base), str(pct))
    finally:
        bar.close()
        win.clearProperty('nrkhu.dl.pct.' + os.path.basename(base))
        sess.close()
    if ok:
        os.replace(base + '.part', base + '.ts')
        notify('Letöltve: %s (%d MB)' % (name, size // 1048576), 8000)
    else:
        for ext in ('.part', '.nrk.json', '.%s.srt' % (subs[0][1] if subs else 'x')):
            try:
                os.remove(base + ext)
            except Exception:
                pass
        notify('A letöltés megszakítva: %s' % name)


def downloads():
    folder = dl_dir(ask=False)
    if not folder or not os.path.isdir(folder):
        add_item(grey('Még nincs letöltött rész.'), url_for(m='noop'), folder=False)
        return end('files')
    files = sorted([f for f in os.listdir(folder) if f.endswith(('.ts', '.part'))],
                   key=lambda f: -os.path.getmtime(os.path.join(folder, f)))
    win = xbmcgui.Window(10000)
    for f in files:
        path = os.path.join(folder, f)
        stem = f.rsplit('.', 1)[0]
        mb = os.path.getsize(path) // 1048576
        if f.endswith('.part'):
            pct = win.getProperty('nrkhu.dl.pct.' + stem)
            if not pct:
                continue                       # félbehagyott, régi letöltés
            add_item(grey('%s – letöltés folyamatban (%s%%)' % (stem, pct)), url_for(m='noop'), folder=False,
                     cm=[('Letöltés megszakítása', 'RunPlugin(%s)' % url_for(m='dl_stop', f=path[:-5]))])
            continue
        add_item('%s  %s' % (stem, grey('%d MB' % mb)), url_for(m='playfile', f=path), folder=False, playable=True,
                 cm=[('Törlés', 'RunPlugin(%s)' % url_for(m='dl_del', f=path))])
    if not files:
        add_item(grey('Még nincs letöltött rész.'), url_for(m='noop'), folder=False)
    end('videos')


def play_file(path):
    base = path[:-3]
    meta = {}
    try:
        with open(base + '.nrk.json', encoding='utf-8') as f:
            meta = json.load(f)
    except Exception:
        pass
    li = xbmcgui.ListItem(meta.get('title') or os.path.basename(base), path=path)
    li.setMimeType('video/mp2t')
    li.setContentLookup(False)
    tag = li.getVideoInfoTag()
    tag.setTitle(meta.get('title') or os.path.basename(base))
    if meta.get('show') and meta.get('episode'):
        tag.setTvShowTitle(meta['show'])
        tag.setMediaType('episode')
        tag.setEpisode(int(meta['episode']))
        if meta.get('season'):
            tag.setSeason(int(meta['season']))
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    sub = os.path.join(os.path.dirname(path), meta['sub']) if meta.get('sub') else ''
    if sub and os.path.exists(sub):
        li.setSubtitles([sub])
        announce(sub, meta.get('lang') or 'nb', meta.get('show') or '', meta.get('title') or '',
                 meta.get('season'), meta.get('episode'), path)
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def delete_file(path):
    base = path[:-3]
    if not xbmcgui.Dialog().yesno('NRK', 'Törlöd?\n%s' % os.path.basename(base)):
        return
    for f in os.listdir(os.path.dirname(path)):
        full = os.path.join(os.path.dirname(path), f)
        if full == path or full.startswith(base + '.'):
            try:
                os.remove(full)
            except Exception as e:
                log('törlés %s: %r' % (full, e), xbmc.LOGWARNING)
    xbmc.executebuiltin('Container.Refresh')


def live_play(cid, name):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    url, _ = manifest('channel', cid)
    xbmcplugin.setResolvedUrl(HANDLE, True, stream_item(url, name, live=True))


def show_debug():
    txt = ''
    for fname, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(fname), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('NRK – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


def show_kodi_log():
    """A Kodi naplójának lejátszással kapcsolatos sorai (a dobozról lefényképezhető)."""
    path = xbmcvfs.translatePath('special://logpath/kodi.log')
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = f.readlines()[-20000:]
    except Exception as e:
        xbmcgui.Dialog().ok('NRK', 'A Kodi naplóját nem tudom megnyitni: %s' % e)
        return
    start = 0
    for i, l in enumerate(lines):                  # az utolsó lejátszás kezdetétől
        if 'VideoPlayer::OpenFile' in l or 'Opening: ' in l and 'nrk' in l.lower() or 'CVideoPlayer::OpenFile' in l:
            start = i
    keys = ('stall', 'Stall', 'drop', 'Drop', 'resync', 'Resync', 'discontinu', 'Discontinu', 'ERROR', 'error',
            'underrun', 'Underrun', 'caching', 'Caching', 'CACHING', 'buffering', 'Buffering', 'late', 'Late',
            'skip', 'Skip', 'flush', 'Flush', 'sync', 'Sync', 'reset', 'Reset', 'timeout', 'wait', 'Wait',
            'Clock', 'speed', 'Speed', 'FATAL', 'WARNING', 'warning')
    tl = [l.rstrip() for l in lines[start:] if any(k in l for k in keys) and 'magyarfelirat' not in l
          and 'nrkhu' not in l and 'python' not in l.lower() and 'JSONRPC' not in l]
    # összesítés: azonos üzenetek (számok nélkül) darabszámmal
    groups = {}
    for l in tl:
        msg = re.sub(r'^\S+ \S+ T:\d+\s+', '', l)
        key = re.sub(r'[-+]?\d+(\.\d+)?', '#', msg)[:110]
        g = groups.setdefault(key, [0, l[11:23]])
        g[0] += 1
    summ = sorted(groups.items(), key=lambda x: -x[1][0])[:25]
    out = ['== ÖSSZESÍTÉS (darab | első | üzenet) ==']
    out += ['%4d | %s | %s' % (c, t, k) for k, (c, t) in summ]
    out += ['', '== AZ UTOLSÓ 40 SOR ==']
    out += [re.sub(r'^\d{4}-\d\d-\d\d ', '', l)[:150] for l in tl[-40:]]
    sel = out
    debug = any(' debug <' in l.lower() for l in lines[start:start + 2000])
    head = '' if debug else ('[COLOR yellow]A hibakereső naplózás nincs bekapcsolva: Beállítások → Rendszer → '
                             'Naplózás → „Hibakeresési naplózás engedélyezése”, utána indíts egy részt.[/COLOR]\n\n')
    xbmcgui.Dialog().textviewer('Kodi lejátszási napló – %d gyanús sor' % len(tl), head + ('\n'.join(sel) or 'üres'))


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
        elif m == 'pages':
            pages()
        elif m == 'page':
            page(p['p'], p.get('s'))
        elif m == 'series':
            series(p['s'])
        elif m == 'season':
            season(p['s'], p['n'])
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
            live_play(p['c'], p.get('n', ''))
        elif m == 'dl':
            download(p['i'], p.get('n', ''), p.get('t', ''), p.get('sn', ''), p.get('en', ''))
        elif m == 'downloads':
            downloads()
        elif m == 'playfile':
            play_file(p['f'])
        elif m == 'dl_del':
            delete_file(p['f'])
        elif m == 'dl_stop':
            xbmcgui.Window(10000).setProperty('nrkhu.dl.stop', p['f'])
            notify('A letöltés leáll…')
        elif m == 'debug':
            show_debug()
        elif m == 'kodilog':
            show_kodi_log()
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:100], 8000, err=True)
        if m in ('play', 'live_play', 'playfile'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('hist_del', 'hist_clear', 'noop', 'debug', 'kodilog', 'dl', 'dl_del', 'dl_stop'):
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


sys_argv, HANDLE = ['plugin://plugin.video.nrkhu/'], -1
