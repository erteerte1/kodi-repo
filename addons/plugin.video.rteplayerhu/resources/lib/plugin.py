# -*- coding: utf-8 -*-
"""RTÉ Player – az ír közmédia archívuma.

Katalógus: a thePlatform (mpx) feedjei a www.rte.ie/mpx/… címen, ugyanazokkal a paraméterekkel,
amelyeket az rte.ie/player weboldal használ. A hozzáférési jelzőt (mpx_token) és az országhoz tartozó
„geo”-címkéket a servicelayer/api/anonymouslogin adja (isocode=IE: ír kínálat).
Lejátszás: a médiacím SMIL-je (link.eu.theplatform.com, auth=jelző) adja a DASH-címet és a WebVTT
feliratot; a videó Widevine-nal védett, a licenc a thePlatform entitlement szerveréről jön.
Az angol feliratot SRT-be alakítja, betölti, és jelzi a „Magyar felirat automatikusan” szolgáltatásnak.
"""
import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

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
ADDON_ID = 'plugin.video.rteplayerhu'
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/rteplayerhu/'

MPX = 'https://www.rte.ie/mpx/1uC-gC/'
FEED = 'https://feed.entertainment.tv.theplatform.eu/f/1uC-gC/'
LOGIN = 'https://www.rte.ie/servicelayer/api/anonymouslogin?isocode=%s'
DISCOVER = 'https://www.rte.ie/wordpress/wp-content/uploads/standard/web/%s?split=1'
ACCOUNT = 'http://access.auth.theplatform.com/data/Account/2700894001'
LICENSE = 'https://widevine.entitlement.eu.theplatform.com/wv/web/ModularDrm'
SMIL_NS = '{http://www.w3.org/2005/SMIL21/Language}'

F_LIST = ('id,guid,title,description,plprogram$longTitle,plprogram$programType,plprogram$seriesId,'
          'plprogram$tvSeasonNumber,plprogram$tvSeasonEpisodeNumber,plprogram$longDescription,'
          'plprogram$shortDescription,rte$defaultThumbnail,rte$thumbnails,plprogram$thumbnails,'
          'plprogramavailability$media.plmedia$publicUrl,rte$relatedProgramGuid,plprogram$runtime,'
          'rte$isSubtitled,rte$broadcastDate')
F_SERIES = ('title,id,guid,description,plprogram$longDescription,plprogram$programType,plprogram$seriesTvSeasons,'
            'plprogramavailability$availableTvSeasonIds,rte$defaultThumbnail,rte$thumbnails,plprogram$thumbnails,'
            'plprogramavailability$media.plmedia$publicUrl')

MENU_HU = {'Trending Now': 'Most felkapott', 'Proper Laughs': 'Vígjátékok', 'Movie Night': 'Filmek',
           'Festive Favourites': 'Ünnepi kedvencek', 'Stream Every Episode': 'Minden rész elérhető',
           'Family Watch Party': 'Családi', 'RTÉ Player Top 10': 'RTÉ Player – Top 10',
           'Soaps and Drama': 'Sorozatok, drámák', 'Eye-Opening Docs': 'Dokumentumfilmek',
           'Lifestyle and Entertainment': 'Életmód, szórakoztató', 'Box Sets': 'Teljes sorozatok'}


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('RTÉ Player', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def profile_path(name):
    folder = xbmcvfs.translatePath(PROFILE)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


# ---------------------------------------------------------------- hálózat
def request(url, data=None, headers=None, timeout=30, raw=False):
    h = {'User-Agent': UA, 'Accept': 'application/json, */*', 'Origin': 'https://www.rte.ie',
         'Referer': 'https://www.rte.ie/player/', 'Accept-Encoding': 'gzip'}
    h.update(headers or {})
    if data is not None and not isinstance(data, bytes):
        data = json.dumps(data).encode('utf-8')
        h['Content-Type'] = 'application/json'
    last = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
                body = r.read()
                if r.headers.get('Content-Encoding', '').lower() == 'gzip':
                    import gzip
                    body = gzip.decompress(body)
            break
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 451):
                raise RuntimeError('az RTÉ elutasította a kérést (HTTP %s) – ír VPN kell?' % e.code)
            last = e
        except Exception as e:
            log('kérés %s: %r' % (url[:90], e), xbmc.LOGWARNING)
            last = e
        xbmc.sleep(1000)
    else:
        raise RuntimeError('nem sikerült elérni az RTÉ-t (%s)' % str(last)[:80])
    if raw:
        return body
    return json.loads(body.decode('utf-8', 'replace'))


def session(force=False):
    """mpx-jelző és a geo-címkék (egy napig tároljuk)."""
    country = 'IE' if ADDON.getSetting('kinalat') != '1' else 'HU'
    path = profile_path('munkamenet_%s.json' % country)
    if not force:
        try:
            with open(path, encoding='utf-8') as f:
                s = json.load(f)
            if time.time() - s.get('t', 0) < 12 * 3600 and s.get('token'):
                return s
        except Exception:
            pass
    d = request(LOGIN % country)
    tags = [t.replace('geo:', '') for t in (d.get('geoTagsZones') or '').split('|') if t]
    if not d.get('mpx_token') or not tags:
        raise RuntimeError('az RTÉ nem adott hozzáférési jelzőt (%s)' % d.get('message', ''))
    s = {'t': time.time(), 'token': d['mpx_token'], 'tags': '|'.join(tags) + ',desktop'}
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(s, f)
    except Exception:
        pass
    return s


def mpx(path, **params):
    params['byMediaAvailabilityTags'] = session()['tags']
    params.setdefault('schema', '2.15')
    base = path if path.startswith('http') else MPX + path
    q = urllib.parse.urlencode(params, safe='$|,{}~', quote_via=urllib.parse.quote)
    return request(base + ('&' if '?' in base else '?') + q)


# ---------------------------------------------------------------- segédek
def field(e, name, default=None):
    """A feedek hol 'plprogram$title', hol 'title' alakban adják a mezőket."""
    for k in (name, 'plprogram$' + name, 'plprogramavailability$' + name, 'rte$' + name):
        if k in e and e[k] not in (None, ''):
            return e[k]
    return default


def num_id(u):
    return str(u or '').rstrip('/').split('/')[-1]


def thumb(e):
    t = field(e, 'defaultThumbnail') or ''
    th = e.get('rte$thumbnails') or {}
    if isinstance(th, dict):
        t = th.get('poster') or th.get('vm_horizon_poster') or t
    if not t:
        pt = e.get('plprogram$thumbnails') or e.get('thumbnails') or {}
        if isinstance(pt, dict):
            d = pt.get('default') or {}
            t = d.get('plprogram$url') or d.get('url') or ''
    return t


def fanart(e):
    th = e.get('rte$thumbnails') or {}
    if isinstance(th, dict):
        return th.get('title card') or th.get('vm_horizon_poster') or ''
    return ''


def public_url(e):
    for m in (e.get('plprogramavailability$media') or e.get('media') or []):
        u = m.get('plmedia$publicUrl') or m.get('publicUrl')
        if u:
            return u
    return ''


def clean_title(t):
    """'Breith Beatha Bás S01 E1' -> 'Breith Beatha Bás'."""
    return re.sub(r'\s+S\d+\s*E\d+\s*$', '', t or '').strip()


# ---------------------------------------------------------------- listaelemek
def add_item(label, url, plot='', thumb_='', fanart_='', folder=True, playable=False, info=None, cm=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': thumb_ or ICON, 'thumb': thumb_ or ICON, 'fanart': fanart_ or thumb_, 'poster': thumb_ or ICON})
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
            tag.setDuration(int(float(info['duration'])))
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


def add_entry(e):
    """Egy feedelem: sorozat → mappa, film/epizód → lejátszható."""
    ptype = field(e, 'programType', '')
    title = field(e, 'title', '')
    plot = field(e, 'longDescription') or field(e, 'shortDescription') or field(e, 'description') or ''
    if ptype == 'series':
        add_item(title, url_for(m='series', g=e.get('guid', '')), plot, thumb(e), fanart(e))
        return
    rel = field(e, 'relatedProgramGuid')
    pu = public_url(e)
    if ptype == 'episode' and rel and not pu:
        add_item(clean_title(title) or title, url_for(m='series', g=rel), plot, thumb(e), fanart(e))
        return
    season, ep = field(e, 'tvSeasonNumber'), field(e, 'tvSeasonEpisodeNumber')
    show = field(e, 'longTitle') or clean_title(title)
    sub = '' if field(e, 'isSubtitled', True) else '  ' + grey('(felirat nélkül)')
    label = title + sub
    if ptype == 'episode' and season and ep:
        label = '%s – %d. évad %d. rész%s' % (show, int(season), int(ep), sub)
        if field(e, 'description') and not re.match(r'^Episode \d+$', field(e, 'description')):
            label += ' – ' + field(e, 'description')
    add_item(label, url_for(m='play', g=e.get('guid', ''), u=pu, t=title), plot, thumb(e), fanart(e),
             folder=False, playable=True,
             info={'show': show if ptype == 'episode' else '', 'season': season, 'episode': ep,
                   'duration': field(e, 'runtime')})


# ---------------------------------------------------------------- menük
def root():
    add_item('Kiemelt sorok', url_for(m='rows'), 'Az RTÉ Player főoldalának sorai (felkapott, drámák, dokumentumfilmek…)')
    add_item('Sorozatok A–Z', url_for(m='az', k='series'), 'Az összes elérhető sorozat ábécérendben')
    add_item('Filmek, egyedi műsorok A–Z', url_for(m='az', k='movie'), '')
    add_item('Legutóbb adásban', url_for(m='latest'), 'Az elmúlt napok adásai')
    add_item('Keresés', url_for(m='search'), 'Cím vagy egy szava (angolul vagy írül)')
    end('files')


def rows():
    country = 'IE' if ADDON.getSetting('kinalat') != '1' else 'HU'
    d = request(DISCOVER % ('discover.json' if country == 'IE' else 'discover_ww.json'))
    for r in d.get('data') or []:
        if r.get('source') != 'mpx' or r.get('feedtype') != 'ProgramAvailability':
            continue
        if 'highlight' in (r.get('look') or '') or 'live' in (r.get('look') or ''):
            continue
        name = r.get('stripname') or r.get('title') or ''
        if not name or not r.get('url'):
            continue
        add_item(MENU_HU.get(name, name), url_for(m='row', u=r['url']), name)
    end('files')


def row(feed_url):
    d = mpx(feed_url, fields=F_LIST, range='1-200')
    for e in d.get('entries') or []:
        add_entry(e)
    if not d.get('entries'):
        add_item(grey('Ez a sor most üres (vagy nem ír a kapcsolat)'), url_for(m='noop'), folder=False)
    end('tvshows')


def all_titles():
    path = profile_path('az_%s.json' % ('IE' if ADDON.getSetting('kinalat') != '1' else 'HU'))
    try:
        if time.time() - os.path.getmtime(path) < 6 * 3600:
            with open(path, encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    d = mpx('rte-prd-prd-all-movies-series', range='0-9997',
            fields='title,guid,id,plprogram$programType,description,plprogram$longDescription,rte$defaultThumbnail,'
                   'rte$thumbnails,plprogramavailability$media.plmedia$publicUrl,rte$alternateTitles',
            sort='title')
    items = d.get('entries') or []
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(items, f)
    except Exception:
        pass
    return items


def az(kind):
    items = [e for e in all_titles() if (field(e, 'programType') == 'series') == (kind == 'series')]
    items.sort(key=lambda e: re.sub(r'^(the|an|a)\s+', '', (field(e, 'title') or '').lower()))
    for e in items:
        add_entry(e)
    end('tvshows' if kind == 'series' else 'movies')


def latest():
    now = int(time.time() * 1000)
    d = mpx('rte-prd-prd-all-programs', fields=F_LIST, range='1-150', sort='rte$broadcastDate|desc',
            byProgramType='episode|movie', byCustomValue='{broadcastDate}{%d~%d}' % (now - 7 * 86400000, now))
    for e in d.get('entries') or []:
        add_entry(e)
    end('episodes')


def hist_load():
    try:
        with open(profile_path('kereses.json'), encoding='utf-8') as f:
            return json.load(f)[:20]
    except Exception:
        return []


def hist_save(items):
    with open(profile_path('kereses.json'), 'w', encoding='utf-8') as f:
        json.dump(items[:20], f, ensure_ascii=False)


def search_menu():
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('RTÉ Player – keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    words = q.lower().split()
    hits = []
    for e in all_titles():
        hay = ' '.join([field(e, 'title') or '', field(e, 'alternateTitles') and json.dumps(field(e, 'alternateTitles')) or '',
                        field(e, 'description') or '']).lower()
        if all(w in hay for w in words):
            hits.append(e)
    for e in hits[:200]:
        add_entry(e)
    if not hits:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('tvshows')


def series(guid, season_id=None):
    d = mpx('rte-prd-prd-all-movies-series', byGuid=guid, fields=F_SERIES)
    ents = d.get('entries') or []
    if not ents:
        raise RuntimeError('a sorozat most nem érhető el')
    s = ents[0]
    sid = num_id(s.get('id'))
    avail = set(num_id(x) for x in (field(s, 'availableTvSeasonIds') or []))
    seasons = [x for x in (field(s, 'seriesTvSeasons') or []) if not avail or num_id(x.get('plprogram$id')) in avail]
    seasons.sort(key=lambda x: x.get('plprogram$tvSeasonNumber') or 0)
    if season_id is None and len(seasons) > 1:
        for x in seasons:
            n = x.get('plprogram$tvSeasonNumber')
            add_item('%d. évad' % n if n else (x.get('plprogram$title') or 'Évad'),
                     url_for(m='series', g=guid, s=num_id(x.get('plprogram$id'))),
                     field(s, 'longDescription') or field(s, 'description') or '', thumb(s), fanart(s))
        return end('seasons')
    params = {'bySeriesId': sid, 'byProgramType': 'episode', 'sort': 'tvSeasonEpisodeNumber', 'range': '1-500',
              'fields': F_LIST}
    sel = season_id or (num_id(seasons[0].get('plprogram$id')) if seasons else None)
    if sel:
        params['bytvSeasonId'] = sel
    else:                                   # évad nélküli (napi) műsor: a legfrissebb elöl
        params['sort'] = 'rte$broadcastDate|desc'
    d = mpx('rte-prd-prd-all-programs', **params)
    eps = d.get('entries') or []
    if not eps and not sel:
        add_item(grey('Ehhez a sorozathoz most nincs elérhető rész'), url_for(m='noop'), folder=False)
    for e in eps:
        add_entry(e)
    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_EPISODE)
    xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_UNSORTED)
    end('episodes')


# ---------------------------------------------------------------- lejátszás
def save_srt(key, i, srt):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    path = os.path.join(folder, '%s.%d.en.srt' % (re.sub(r'\W', '', key)[:40], i))
    import mpdsub
    mpdsub.write(path, srt)
    return path


def announce(path, show, title, season, episode, stream):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'rte', 'path': mpdsub.coloured(path), 'lang': 'en', 'series': show or title,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}))


def smil(pub, token):
    """-> (videó címe, [feliratok], hibaüzenet, kiadási azonosító a követési adatokból)"""
    q = urllib.parse.urlencode({'format': 'SMIL', 'formats': 'mpeg-dash', 'assetTypes': 'default:isl',
                                'tracking': 'true', 'auth': token})
    body = request(pub.replace('http://', 'https://') + ('&' if '?' in pub else '?') + q, raw=True)
    try:
        with open(profile_path('utolso_smil.xml'), 'wb') as f:
            f.write(body)
    except Exception:
        pass
    root_ = ET.fromstring(body)
    video, subs, err, rpid = '', [], '', ''
    for el in root_.iter():
        tag = el.tag.replace(SMIL_NS, '')
        if tag in ('video', 'ref') and not video and 'errorFiles' not in (el.get('src') or ''):
            video = el.get('src') or ''
        if tag == 'ref' and 'errorFiles' in (el.get('src') or ''):
            err = el.get('abstract') or el.get('title') or 'ismeretlen hiba'
        if tag == 'textstream' and el.get('src') and el.get('src') not in subs:
            subs.append(el.get('src'))
        if tag == 'param' and el.get('name') == 'trackingData' and not rpid:
            m = re.search(r'(?:^|\|)pid=([^|]+)', el.get('value') or '')
            if m:
                rpid = m.group(1)
    return video, subs, err, rpid


def lic_request(mode, pid, token, challenge):
    """Egy licenckérés elküldése (a lejátszó is pontosan így kéri) -> (HTTP-kód, válasz eleje)."""
    if mode == 'json':
        auth = 'Basic ' + base64.b64encode(('%s:%s' % (ACCOUNT, token)).encode()).decode()
        url = LICENSE + '?' + urllib.parse.urlencode({'account': ACCOUNT, 'form': 'json', 'schema': '1.0'})
        data = json.dumps({'getWidevineLicense': {'releasePid': pid,
                                                  'widevineChallenge': base64.b64encode(challenge).decode()}}).encode()
        hdr = {'Content-Type': 'application/json', 'Authorization': auth}
    else:
        url = LICENSE + '/getRawWidevineLicense?' + urllib.parse.urlencode(
            {'releasePid': pid, 'account': ACCOUNT, 'schema': '1.0', 'token': token})
        data, hdr = challenge, {'Content-Type': 'application/octet-stream'}
    hdr.update({'User-Agent': UA, 'Origin': 'https://www.rte.ie', 'Referer': 'https://www.rte.ie/'})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=hdr), timeout=20) as r:
            return r.status, r.read()[:400].decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:400].decode('utf-8', 'replace')
    except Exception as e:
        return 0, repr(e)


def lic_test():
    """Licencpróba lejátszás nélkül: hamis kérést küld, a szerver válaszából kiderül, mit kifogásol."""
    pub = ''
    try:
        with open(profile_path('utolso_lejatszas.json'), encoding='utf-8') as f:
            pub = json.load(f).get('pub', '')
    except Exception:
        pass
    if not pub:
        for e in all_titles():
            pub = public_url(e)
            if pub and field(e, 'programType') == 'movie':
                break
    if not pub:
        raise RuntimeError('nincs kipróbálható műsor – indíts el egyet, és utána próbáld újra')
    s = session(force=True)
    video, subs, err, rpid = smil(pub, s['token'])
    mpid = num_id(pub.split('?')[0])
    lines = ['Műsor: %s' % pub, 'Videó: %s' % ('van' if video else 'NINCS – ' + err),
             'Médiaazonosító: %s, kiadási azonosító: %s' % (mpid, rpid or '(nincs a követési adatokban)'), '']
    for pid in [x for x in (rpid, mpid) if x]:
        for mode in ('raw', 'json'):
            code, body = lic_request(mode, pid, s['token'], b'\x08\x04')
            lines.append('[%s, %s] HTTP %s: %s' % (mode, pid, code, body.replace('\n', ' ')[:300]))
    lines += ['', 'HTTP 200 = a szerver kiadja a licencet (jó); 422 „Unable to acquire license” = rossz azonosító '
                  'vagy nincs jogosultság; 401/403 = hozzáférési vagy országhiba.']
    xbmcgui.Dialog().textviewer('RTÉ – licencpróba', '\n'.join(lines))


def play(guid, pub, title):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    e = {}
    if guid:
        try:
            d = mpx('rte-prd-prd-all-programs', byGuid=guid, fields=F_LIST)
            e = (d.get('entries') or [{}])[0]
            pub = public_url(e) or pub
        except Exception as ex:
            log('rész adatai: %r' % ex, xbmc.LOGWARNING)
    if not pub:
        raise RuntimeError('ehhez a részhez nincs lejátszható videó')
    s = session()
    video, subs, err, rpid = smil(pub, s['token'])
    if not video and 'token' in err.lower():
        s = session(force=True)
        video, subs, err, rpid = smil(pub, s['token'])
    if not video:
        raise RuntimeError('az RTÉ nem adott videót: %s' % (err or 'ismeretlen ok'))
    pid = rpid or num_id(pub.split('?')[0])        # a licenchez a kiadási azonosító kell (követési adatok)
    log('licenc: kiadási azonosító %s (média: %s)' % (pid, num_id(pub.split('?')[0])))
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump({'guid': guid, 'pub': pub, 'video': video, 'subs': subs, 'entry': e}, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    title = field(e, 'title') or title
    show = field(e, 'longTitle') or clean_title(title)
    season, ep = field(e, 'tvSeasonNumber'), field(e, 'tvSeasonEpisodeNumber')
    if field(e, 'programType') != 'episode':
        season = ep = None

    li = xbmcgui.ListItem(title, path=video)
    li.setContentLookup(False)
    li.setMimeType('application/dash+xml')
    li.setProperty('inputstream', 'inputstream.adaptive')
    li.setProperty('inputstream.adaptive.manifest_type', 'mpd')
    hdr = urllib.parse.urlencode({'User-Agent': UA}, quote_via=urllib.parse.quote)
    li.setProperty('inputstream.adaptive.stream_headers', hdr)
    li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    li.setProperty('inputstream.adaptive.license_type', 'com.widevine.alpha')
    if ADDON.getSetting('licmod') == '1':
        # JSON-ba csomagolt kérés (a weboldal módszere)
        auth = 'Basic ' + base64.b64encode(('%s:%s' % (ACCOUNT, s['token'])).encode()).decode()
        lic_url = LICENSE + '?' + urllib.parse.urlencode({'account': ACCOUNT, 'form': 'json', 'schema': '1.0'})
        lic_hdr = urllib.parse.urlencode({'Content-Type': 'application/json', 'Authorization': auth, 'User-Agent': UA},
                                         quote_via=urllib.parse.quote)
        body = '{"getWidevineLicense":{"releasePid":"%s","widevineChallenge":"b{SSM}"}}' % pid
        li.setProperty('inputstream.adaptive.license_key',
                       '%s|%s|%s|JBgetWidevineLicenseResponse/license' % (lic_url, lic_hdr, body))
    else:
        # nyers kérés: a jelző a címben, a kérés és a licenc is bináris
        lic_url = LICENSE + '/getRawWidevineLicense?' + urllib.parse.urlencode(
            {'releasePid': pid, 'account': ACCOUNT, 'schema': '1.0', 'token': s['token']})
        lic_hdr = urllib.parse.urlencode({'Content-Type': 'application/octet-stream', 'User-Agent': UA,
                                          'Origin': 'https://www.rte.ie', 'Referer': 'https://www.rte.ie/'},
                                         quote_via=urllib.parse.quote)
        li.setProperty('inputstream.adaptive.license_key', '%s|%s|R{SSM}|' % (lic_url, lic_hdr))
    tag = li.getVideoInfoTag()
    tag.setTitle(title)
    if ep:
        tag.setTvShowTitle(show)
        tag.setSeason(int(season or 1))
        tag.setEpisode(int(ep))
    paths = []
    if ADDON.getSetting('subs') != 'false':
        import mpdsub
        # a „_vantage_” nélküli a rendes felirat; ha nincs, a másik
        subs.sort(key=lambda u: '_vantage_' in u)
        for i, u in enumerate(subs[:1]):
            try:
                cues = mpdsub.vtt_cues(request(u, raw=True).decode('utf-8', 'replace'))
                if cues:
                    paths.append(save_srt(guid or pid, i, mpdsub.to_srt(cues)))
            except Exception as ex:
                log('felirat %s: %r' % (u, ex), xbmc.LOGWARNING)
    if paths:
        li.setSubtitles(paths)
        announce(paths[0], show, title, season or (1 if ep else None), ep, video)
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def show_debug():
    txt = ''
    for fname, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(fname), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('RTÉ – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


# ---------------------------------------------------------------- belépési pont
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'rows':
            rows()
        elif m == 'row':
            row(p['u'])
        elif m == 'az':
            az(p.get('k', 'series'))
        elif m == 'latest':
            latest()
        elif m == 'series':
            series(p['g'], p.get('s'))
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
            play(p.get('g', ''), p.get('u', ''), p.get('t', ''))
        elif m == 'debug':
            show_debug()
        elif m == 'lictest':
            lic_test()
        elif m == 'reset':
            for f in os.listdir(xbmcvfs.translatePath(PROFILE)):
                if f.startswith(('munkamenet', 'az_')):
                    os.remove(os.path.join(xbmcvfs.translatePath(PROFILE), f))
            notify('A tárolt adatokat töröltem')
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:100], 8000, err=True)
        if m == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('hist_del', 'hist_clear', 'noop', 'debug', 'reset', 'lictest'):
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


sys_argv, HANDLE = ['plugin://plugin.video.rteplayerhu/'], -1
