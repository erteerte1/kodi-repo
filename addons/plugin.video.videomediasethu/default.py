# -*- coding: utf-8 -*-
import sys
import json
import ssl
import uuid
import re
import traceback
import xml.etree.ElementTree as ET
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.parse import urlencode, parse_qsl, quote, urlparse
from urllib.request import Request, urlopen, build_opener, HTTPCookieProcessor

import os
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


try:
    import subconv
except Exception:  # pragma: no cover
    subconv = None

HANDLE = int(sys.argv[1])
BASE_URL = sys.argv[0]
PARAMS = dict(parse_qsl(sys.argv[2][1:])) if len(sys.argv) > 2 and sys.argv[2] else {}

UA = ('Mozilla/5.0 (Linux; Android 9; Ugoos AM6B Plus) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36')
BASE_HEADERS = {
    'User-Agent': UA,
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'it-IT,it;q=0.9,en;q=0.7',
    'Origin': 'https://mediasetinfinity.mediaset.it',
    'Referer': 'https://mediasetinfinity.mediaset.it/'
}

ANON_V2 = 'https://api-ott-prod-fe.mediaset.net/PROD/play/idm/anonymous/login/v2.0'
PLAYBACK_V2 = 'https://api-ott-prod-fe.mediaset.net/PROD/play/playback/check/v2.0'
RECO_V2 = 'https://api-ott-prod-fe.mediaset.net/PROD/play/reco/anonymous/v2.0'
# Public catalogue endpoints used by the long-standing Mediaset add-on.
# These are catalogue/navigation calls only; playback keeps using the v2 flow.
ANON_V1_CATALOG = 'https://api-ott-prod-fe.mediaset.net/PROD/play/idm/anonymous/login/v1.0'
AZLIST_V1 = 'https://api-ott-prod-fe.mediaset.net/PROD/play/rec/azlisting/v1.0'
PROGRAMS_V2 = ('https://feed.entertainment.tv.theplatform.eu/f/PR1GhC/'
               'mediaset-prod-all-programs-v2')
SEASONS_FEED = ('https://feed.entertainment.tv.theplatform.eu/f/PR1GhC/'
                'mediaset-prod-tv-seasons/feed')
BRANDS_FEED = ('https://feed.entertainment.tv.theplatform.eu/f/PR1GhC/'
               'mediaset-prod-all-brands')

# The current Mediaset web client still uses these recommendation references.
VOD_SECTIONS = [
    ('Filmek – legújabb', 'filmUltimiArrivi'),
    ('Filmek – legnézettebb', 'filmPiuVisti24H'),
    ('TV-műsorok', 'stagioniProgrammiTv'),
    ('Dokumentumfilmek', 'mostRecentDocumentariFep'),
    ('Hírek és magazinok', 'mostRecentTg'),
]

FICTION_SECTIONS = [
    ('Sorozatok – kiemelt kínálat', 'stagioniFictionSerieTvSezione'),
    ('Dráma', 'stagioniFictionDrammatico'),
    ('Krimi / rendőrségi', 'stagioniFictionPoliziesco'),
    ('Vígjáték', 'stagioniFictionCommedia'),
    ('Romantikus', 'stagioniFictionSentimentale'),
    ('Kaland', 'stagioniFictionAvventura'),
    ('Életrajzi', 'stagioniFictionBiografico'),
    ('Sitcom', 'stagioniFictionSitCom'),
    ('Soap opera', 'mostRecentSoapOpera'),
]

FICTION_CODES = [code for _, code in FICTION_SECTIONS]
SEARCH_CODES = {
    'all': ['searchStagioni', 'searchEpisodi', 'searchMovie', 'searchClip'],
    'series': ['searchStagioni'],
    'movies': ['searchMovie'],
    'episodes': ['searchEpisodi', 'searchClip'],
}

# Fallback value used by the current upstream Kodi add-on if the v2 response
# does not provide a dedicated client id. It is not a credential and does not
# bypass login/geo checks; all playback still uses the fresh v2 bearer token.
FALLBACK_RECO_CLIENT_ID = ('G00ACCwObNtI1hELC00Y%2F1lLGLO9DiMr61MsOinSApNJaWtOOU0CpThpZXaiw8YYOJa0mtUNXCoONJ7UmP4IHgM%3D')
USER_CONTEXT = 'iwiAeyJwbGF0Zm9ybSI6IndlYiJ9Aw%3D%3D'
EMBED_APP = 'embed//mediasetplay-embed/2.24.0-c873f5a'


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[Mediaset Piers VOD] ' + str(msg), level)


def notify(msg, ms=6500):
    xbmcgui.Dialog().notification('Mediaset Infinity', str(msg), xbmcgui.NOTIFICATION_INFO, ms)


def build_url(**kwargs):
    return BASE_URL + '?' + urlencode(kwargs)


def _open(req, timeout=15):
    try:
        return urlopen(req, timeout=timeout)
    except ssl.SSLCertVerificationError:
        return urlopen(req, timeout=timeout, context=ssl._create_unverified_context())


CACHE_HOSTS = ('feed.entertainment.tv.theplatform.eu', 'mediasetinfinity.mediaset.it',
               'api-ott-prod-fe.mediaset.net/PROD/play/reco', 'api-ott-prod-fe.mediaset.net/PROD/play/rec/')
_CACHE_DIR = None


def _cache_dir():
    global _CACHE_DIR
    if _CACHE_DIR is None:
        try:
            _CACHE_DIR = xbmcvfs.translatePath('special://temp/mediaset_cache')
            if not os.path.isdir(_CACHE_DIR):
                os.makedirs(_CACHE_DIR)
        except Exception:
            _CACHE_DIR = ''
    return _CACHE_DIR


def _cache_minutes():
    try:
        return int(xbmcaddon.Addon().getSetting('cache_minutes') or 30)
    except Exception:
        return 30


def _cache_path(url):
    import hashlib
    d = _cache_dir()
    return os.path.join(d, hashlib.sha1(url.encode('utf-8')).hexdigest() + '.bin') if d else ''


def _cacheable(url, method, data):
    return (method == 'GET' and data is None and 'auth=' not in url and 'token' not in url.lower()
            and any(h in url for h in CACHE_HOSTS))


def request_bytes(url, method='GET', data=None, headers=None, timeout=15):
    cache_file = ''
    if _cacheable(url, method, data) and _cache_minutes() > 0:
        cache_file = _cache_path(url)
        try:
            import time as _t
            if cache_file and os.path.isfile(cache_file) and \
                    _t.time() - os.path.getmtime(cache_file) < _cache_minutes() * 60:
                with open(cache_file, 'rb') as f:
                    return f.read(), {}, 200
        except Exception:
            pass
    raw, rh, status = _request_bytes_net(url, method, data, headers, timeout)
    if cache_file and status == 200 and raw:
        try:
            with open(cache_file, 'wb') as f:
                f.write(raw)
        except Exception:
            pass
    return raw, rh, status


def _request_bytes_net(url, method='GET', data=None, headers=None, timeout=15):
    h = dict(BASE_HEADERS)
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        if isinstance(data, (dict, list)):
            body = json.dumps(data).encode('utf-8')
            h.setdefault('Content-Type', 'application/json')
        elif isinstance(data, str):
            body = data.encode('utf-8')
        else:
            body = data
    req = Request(url, data=body, headers=h, method=method)
    with _open(req, timeout=timeout) as r:
        return r.read(), dict(r.headers.items()), getattr(r, 'status', 200)


def request_json(url, method='GET', data=None, headers=None, timeout=15):
    raw, rh, status = request_bytes(url, method, data, headers, timeout)
    return json.loads(raw.decode('utf-8', 'replace')), rh, status


def request_text(url, method='GET', data=None, headers=None, timeout=15):
    raw, rh, status = request_bytes(url, method, data, headers, timeout)
    return raw.decode('utf-8', 'replace'), rh, status


def add_folder(label, action, params=None, art=''):
    p = {'action': action}
    if params:
        p.update(params)
    li = xbmcgui.ListItem(label=label)
    if art:
        li.setArt({'thumb': art, 'icon': art, 'poster': art, 'fanart': art})
    xbmcplugin.addDirectoryItem(HANDLE, build_url(**p), li, True)


def _entry_episode_meta(entry):
    """Sorozatcím, évad, rész a feed-elemből (a magyar felirat szolgáltatásnak is)."""
    if not isinstance(entry, dict):
        return {}
    out = {}
    show = _text(_first_value(entry, ('mediasetprogram$brandTitle', 'brandTitle')))
    if show:
        out['tvshowtitle'] = show
    for key, names in (('season', ('tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber')),
                       ('episode', ('tvSeasonEpisodeNumber', 'mediasetprogram$episodeNumber', 'episodeNumber'))):
        v = _text(_first_value(entry, names))
        if v.isdigit() and int(v) > 0:
            out[key] = int(v)
    if out.get('episode'):
        out['mediatype'] = 'episode'
    return out


def add_playable(label, action, params=None, art='', plot='', duration=None, meta=None):
    p = {'action': action}
    if params:
        p.update(params)
    meta = meta or {}
    for key, short in (('tvshowtitle', 'show'), ('season', 'sn'), ('episode', 'ep')):
        if meta.get(key):
            p[short] = str(meta[key])
    li = xbmcgui.ListItem(label=label)
    li.setProperty('IsPlayable', 'true')
    if art:
        li.setArt({'thumb': art, 'icon': art, 'poster': art, 'fanart': art})
    info = {'title': label}
    info.update(meta)
    if plot:
        info['plot'] = plot
    if duration:
        try:
            info['duration'] = int(duration)
        except Exception:
            pass
    try:
        li.setInfo('video', info)
    except Exception:
        pass
    xbmcplugin.addDirectoryItem(HANDLE, build_url(**p), li, False)


def end_dir(content=None, ok=True):
    if content:
        xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, succeeded=ok, cacheToDisc=False)


def root():
    add_folder('Legfrissebb videók', 'latest_v2')
    for label, code in VOD_SECTIONS[:2]:
        add_folder(label, 'reco_v2', {'code': code, 'page': '1'})
    add_folder('Sorozatok / fiction', 'fiction_menu')
    add_folder('Olasz sorozatok', 'fiction_italian')
    add_folder('Keresés', 'search_menu')
    for label, code in VOD_SECTIONS[2:]:
        add_folder(label, 'reco_v2', {'code': code, 'page': '1'})
    add_folder('VOD diagnosztika', 'vod_diagnostic')
    add_folder('Élő csatornák – később javítjuk', 'live_deferred')
    end_dir()


def anonymous_v2(force=False):
    import time as _t
    path = os.path.join(_cache_dir(), 'anon_v2.json') if _cache_dir() else ''
    if path and not force:
        try:
            with open(path, encoding='utf-8') as f:
                c = json.load(f)
            if c.get('beToken') and _t.time() - c.get('ts', 0) < 2 * 3600:
                return c
        except Exception:
            pass
    auth = _anonymous_v2_login()
    if path:
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({'beToken': auth['beToken'], 'sid': auth['sid'], 'client_id': auth['client_id'],
                           'ts': _t.time()}, f)
        except Exception:
            pass
    return auth


def _anonymous_v2_login():
    client_id = str(uuid.uuid4())
    payload = {'client_id': client_id, 'appName': EMBED_APP}
    data, headers, status = request_json(ANON_V2, method='POST', data=payload, timeout=12)
    if status != 200:
        raise RuntimeError('Anonim API v2 HTTP {}'.format(status))
    response = data.get('response') or {}
    token = response.get('beToken')
    sid = response.get('sid')
    if not token or not sid:
        raise RuntimeError('A v2 login válaszából hiányzik a beToken vagy sid.')
    return {
        'beToken': token,
        'sid': sid,
        'client_id': response.get('clientId') or response.get('client_id') or client_id,
        'raw': response
    }


def _walk_strings(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k), v
            for x in _walk_strings(v):
                yield x
    elif isinstance(obj, list):
        for v in obj:
            for x in _walk_strings(v):
                yield x


def _first_value(entry, keys):
    for key in keys:
        val = entry.get(key)
        if val not in (None, '', [], {}):
            return val
    # Search nested dictionaries as a compatibility fallback.
    wanted = set(k.lower() for k in keys)
    for k, v in _walk_strings(entry):
        if k.lower() in wanted and v not in (None, '', [], {}):
            return v
    return None


def _text(v):
    if v is None:
        return ''
    if isinstance(v, (str, int, float)):
        return str(v)
    return ''


def extract_content_id(entry):
    candidates = []
    for key in ('contentId', 'contentID', 'guid', 'shortId', 'id', '_id', 'programGuid',
                'mediasetprogram$contentId', 'mediasetprogram$guid'):
        val = _first_value(entry, (key,))
        if val:
            candidates.append(_text(val))
    # Also inspect URLs / paths where Mediaset content ids are often embedded.
    for _, v in _walk_strings(entry):
        if isinstance(v, str) and ('mediaset' in v.lower() or '/video/' in v.lower()):
            candidates.append(v)
    for c in candidates:
        # Common Mediaset IDs: F314587101000201, I... etc.
        m = re.search(r'\b([A-Z][A-Z0-9]{10,24})\b', c)
        if m:
            return m.group(1)
        # Sometimes a pure numeric/global id is accepted by playback.
        if c.isdigit() and 8 <= len(c) <= 24:
            return c
    return ''


def best_art(entry):
    # ThePlatform feeds
    thumbs = entry.get('thumbnails') if isinstance(entry, dict) else None
    if isinstance(thumbs, dict):
        ranked = []
        for key, val in thumbs.items():
            if isinstance(val, dict) and val.get('url'):
                score = 0
                m = re.search(r'(\d{2,4})x(\d{2,4})', key)
                if m:
                    score = int(m.group(1)) * int(m.group(2))
                ranked.append((score, val['url']))
        if ranked:
            ranked.sort(reverse=True)
            return ranked[0][1]
    # v2 reco entries use several image field names depending on block type.
    for key in ('image', 'imageUrl', 'img', 'poster', 'posterUrl', 'thumbnail', 'thumbnailUrl', 'cover'):
        val = _first_value(entry, (key,))
        if isinstance(val, str) and val.startswith('http'):
            return val
        if isinstance(val, dict):
            for sub in ('url', 'src', 'uri'):
                if isinstance(val.get(sub), str) and val.get(sub).startswith('http'):
                    return val[sub]
    # Last-resort search for an image URL.
    for _, v in _walk_strings(entry):
        if isinstance(v, str) and v.startswith('http') and re.search(r'\.(jpg|jpeg|png|webp)(\?|$)', v, re.I):
            return v
    return ''


def item_title(entry):
    title = _text(_first_value(entry, ('title', 'name', 'label', 'contentTitle', 'programTitle',
                                      'mediasetprogram$brandTitle')))
    subtitle = _text(_first_value(entry, ('subtitle', 'episodeTitle', 'secondaryTitle', 'descriptionTitle')))
    if not title:
        title = 'Mediaset videó'
    if subtitle and subtitle.lower() not in title.lower():
        return '{} – {}'.format(title, subtitle)
    return title


def item_plot(entry):
    return _text(_first_value(entry, ('description', 'plot', 'synopsis', 'longDescription', 'shortDescription')))


def add_entry(entry):
    cid = extract_content_id(entry)
    if not cid:
        return False
    meta = _entry_episode_meta(entry)
    label = item_title(entry)
    if meta.get('season') and meta.get('episode') and not re.match(r'\d+x\d+', label):
        label = '{}x{:02d} - {}'.format(meta['season'], meta['episode'], label)
    add_playable(label, 'play_v2', {'content_id': cid}, best_art(entry), item_plot(entry), meta=meta)
    return True


def latest_v2():
    # Current website uses the v2 ThePlatform programs feed for episode/video lists.
    url = PROGRAMS_V2 + '?' + urlencode({
        'sort': ':publishInfo_lastPublished|desc',
        'range': '1-100'
    })
    try:
        data, _, status = request_json(url, timeout=15)
        entries = data.get('entries') or []
        count = 0
        for entry in entries:
            if isinstance(entry, dict) and add_entry(entry):
                count += 1
        if not count:
            raise RuntimeError('HTTP {} – a v2 feedből nem sikerült contentId-t kiolvasni.'.format(status))
        end_dir('videos')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Legfrissebb videók: ' + str(e))
        end_dir(ok=False)


def reco_request(code='', query='', page=1, hits=40, auth=None):
    auth = auth or anonymous_v2()
    params = {
        'uxReference': code,
        'shortId': '',
        'query': query,
        'params': '',
        'contentId': '',
        'sid': auth['sid'],
        'property': 'play',
        'tenant': 'play-prod-v2',
        'userContext': USER_CONTEXT,
        'aresContext': '',
        # Keep upstream web-compatible fallback for recommendation service.
        'clientId': FALLBACK_RECO_CLIENT_ID,
        'page': str(page),
        'hitsPerPage': str(hits)
    }
    headers = {'Authorization': 'Bearer ' + auth['beToken']}
    url = RECO_V2 + '?' + urlencode(params, safe='%')
    # OPTIONS is used by the website before this endpoint. It is not strictly
    # required by urllib, but sending it once improves compatibility with the API edge.
    try:
        request_bytes(url, method='OPTIONS', headers=headers, timeout=8)
    except Exception:
        pass
    data, _, status = request_json(url, headers=headers, timeout=15)
    return data, status


def _header_ci(headers, name):
    wanted = (name or '').lower()
    for key, value in (headers or {}).items():
        if str(key).lower() == wanted:
            return value
    return ''


def _catalog_request_json(opener, url, method='GET', data=None, headers=None, timeout=15):
    """JSON request using one cookie-preserving v1 catalogue session."""
    h = {
        'User-Agent': UA,
        'Accept': 'application/json',
        'Accept-Language': 'it-IT,it;q=0.9,en;q=0.7'
    }
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode('utf-8') if isinstance(data, (dict, list)) else data
        h.setdefault('Content-Type', 'application/json')
    req = Request(url, data=body, headers=h, method=method)
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read()
            rh = dict(r.headers.items())
            status = getattr(r, 'status', 200)
    except HTTPError as exc:
        raw = exc.read()
        rh = dict(exc.headers.items()) if exc.headers else {}
        status = exc.code
    try:
        parsed = json.loads(raw.decode('utf-8', 'replace'))
    except Exception:
        parsed = {}
    return parsed, rh, status


def _catalog_auth_v1():
    """Create the anonymous v1 catalogue session used by the classic A-Z endpoint."""
    jar = CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))
    # Use a fresh client id like the original Mediaset Kodi implementation.
    payload = {
        'cid': str(uuid.uuid4()),
        'platform': 'pc',
        'appName': 'web/mediasetplay-web/576ea90'
    }
    data, headers, status = _catalog_request_json(
        opener, ANON_V1_CATALOG, method='POST', data=payload, timeout=12)
    log('MEDDIAG V1 login status={} isOk={} keys={} apigw={} cts={}'.format(
        status, data.get('isOk') if isinstance(data, dict) else None,
        sorted(list(data.keys()))[:20] if isinstance(data, dict) else [],
        bool(_header_ci(headers, 't-apigw')), bool(_header_ci(headers, 't-cts'))), xbmc.LOGWARNING)
    if status != 200 or not isinstance(data, dict) or data.get('isOk') is False:
        raise RuntimeError('Katalógus login HTTP {}'.format(status))
    return {
        'opener': opener,
        't-apigw': _header_ci(headers, 't-apigw'),
        't-cts': _header_ci(headers, 't-cts')
    }


def _catalog_entry_is_fiction(entry):
    """Best-effort client-side filter used only when the Fiction-filtered API call fails."""
    if not isinstance(entry, dict):
        return False
    page = entry_page_url(entry).lower()
    if '/fiction/' in page:
        return True
    meta = extract_series_meta(entry)
    if meta.get('series_id') or meta.get('season_id'):
        return True
    category_text = _deep_text(_first_value(entry, (
        'categories', 'category', 'genre', 'genres', 'contentType',
        'mediasetprogram$category', 'mediasetprogram$categories'
    ))).lower()
    return ('fiction' in category_text or 'serie' in category_text)


def _az_title_matches(title, letter):
    if letter == '*':                      # „Összes sorozat együtt”: nincs betűszűrés
        return bool(title)
    norm = _search_norm(title or '')
    first = norm[:1]
    if letter == '#':
        return not first or not first.isalpha()
    wanted = _search_norm(letter or '')[:1]
    return bool(wanted and first == wanted)


def az_series_request(page=1, hits=80, letter='A'):
    """Build the A-Z catalogue from working v2 fiction/search services.

    The former anonymous-login/v1.0 + azlisting/v1.0 route now returns HTTP 500
    on the current Mediaset backend.  Do not touch it here.  Instead merge the
    current fiction recommendation blocks and the v2 series search, then apply
    the alphabetic filter locally.  `page` is local display pagination.
    """
    auth = anonymous_v2()
    found = {}

    def keep(entry, source=''):
        if not isinstance(entry, dict):
            return
        title = item_title(entry)
        if not _az_title_matches(title, letter):
            return
        meta = extract_series_meta(entry)
        # Keep distinct Mediaset season cards distinct when the service itself
        # publishes them that way; only collapse truly identical cards.
        key = '|'.join([
            _text(meta.get('series_id')).lower(),
            _text(meta.get('season_id')).lower(),
            _text(meta.get('subbrand_id')).lower(),
            _search_norm(title),
            (entry_page_url(entry) or '').lower(),
        ])
        if not key.strip('|'):
            key = entry_key(entry)
        found.setdefault(key, entry)

    # Genre/fiction blocks are already used successfully elsewhere in this
    # add-on.  One or two 100-item pages per block are normally sufficient and
    # avoid the dead legacy A-Z service completely.
    for code in FICTION_CODES:
        pno = 1
        while pno <= 1:
            try:
                data, status = reco_request(code=code, page=pno, hits=100, auth=auth)
                items, has_more = flatten_reco(data)
                log('A-Z v2 block={} page={} status={} items={} more={}'.format(
                    code, pno, status, len(items), has_more), xbmc.LOGWARNING)
                for entry in items:
                    keep(entry, code)
                if not has_more:
                    break
                pno += 1
            except Exception as exc:
                log('A-Z v2 block {} failed: {}'.format(code, exc), xbmc.LOGWARNING)
                break

    # Supplement with the current series-search index.  It can contain older
    # titles that are not featured in any current genre block.  For the
    # combined list ('*') every initial letter is queried, a few at a time.
    def search_letter(q):
        try:
            data, status = reco_request(code='searchStagioni', query=q, page=1, hits=100, auth=auth)
            items, has_more = flatten_reco(data)
            log('A-Z v2 search letter={} status={} items={} more={}'.format(
                q, status, len(items), has_more), xbmc.LOGWARNING)
            return items
        except Exception as exc:
            log('A-Z v2 search failed [{}]: {}'.format(q, exc), xbmc.LOGWARNING)
            return []

    if letter == '*':
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=6) as pool:
            for items in pool.map(search_letter, list('ABCDEFGHIJKLMNOPQRSTUVWXYZ')):
                for entry in items:
                    keep(entry, 'searchStagioni')
    else:
        for entry in search_letter(letter if letter != '#' else ''):
            keep(entry, 'searchStagioni')

    # Last public-web fallback: useful for catalogue titles absent from reco.
    # The combined list always merges the public pages too.
    if not found or letter == '*':
        seen_urls = set()
        sources = list(WEB_SEARCH_PAGES)
        for _, url in WEB_SERIES_PAGES:
            if url not in sources:
                sources.append(url)
        for url in sources:
            try:
                for title, surl, art in _extract_series_links(_web_html(url, timeout=10)):
                    if not _az_title_matches(title, letter) or surl in seen_urls:
                        continue
                    seen_urls.add(surl)
                    fake = {
                        'title': title,
                        'url': surl,
                        'pageUrl': surl,
                        '_fallback_art': art,
                    }
                    keep(fake, 'web')
            except Exception as exc:
                log('A-Z public fallback failed {}: {}'.format(url, exc), xbmc.LOGWARNING)

    entries = sorted(found.values(), key=lambda e: _search_norm(item_title(e)))
    if not entries:
        raise RuntimeError('A(z) {} betűhöz a v2 katalógus sem adott sorozatot.'.format(letter))

    page = max(1, int(page or 1))
    hits = max(1, int(hits or 80))
    start = (page - 1) * hits
    chunk = entries[start:start + hits]
    return chunk, (start + hits < len(entries))

def az_series_list(page=1, letter=''):
    # First level: no network call at all. This also avoids one huge *:* request
    # that the current Mediaset backend may reject with HTTP 500.
    if not letter:
        add_folder('Összes sorozat együtt', 'az_series_list', {'letter': '*', 'page': '1'})
        add_folder('#', 'az_series_list', {'letter': '#', 'page': '1'})
        for ch in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
            add_folder(ch, 'az_series_list', {'letter': ch, 'page': '1'})
        end_dir('tvshows')
        return
    try:
        entries, has_more = az_series_request(page=page, hits=5000 if letter == '*' else 80, letter=letter)
        seen = set()
        count = 0
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            meta = extract_series_meta(entry)
            key = (meta.get('series_id') or meta.get('brand_id') or entry_page_url(entry)
                   or entry_key(entry))
            key = (key or '').lower()
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            if entry.get('_fallback_art') and entry.get('url'):
                add_folder(item_title(entry), 'web_series_open',
                           {'web_url': entry.get('url'), 'title': item_title(entry)},
                           entry.get('_fallback_art'))
            else:
                add_series_card(entry)
            count += 1
        if not count:
            raise RuntimeError('A(z) {} betűnél nem érkezett sorozat.'.format(letter))
        if has_more:
            add_folder('Következő oldal', 'az_series_list',
                       {'letter': letter, 'page': str(page + 1)})
        end_dir('tvshows')
    except Exception as exc:
        log('A-Z series catalogue failed [{} p{}]: {}'.format(letter, page, exc), xbmc.LOGWARNING)
        notify('A–Z katalógus ({}) hiba: {}'.format(letter, exc), 9000)
        end_dir(ok=False)


def flatten_reco(data):
    if not isinstance(data, dict):
        return [], False
    if data.get('isOk') is False:
        raise RuntimeError(data.get('errorMessage') or data.get('message') or 'A reco v2 API visszautasította a kérést.')
    response = data.get('response') or {}
    items = []
    blocks = response.get('blocks') or []
    for block in blocks:
        if isinstance(block, dict):
            for item in block.get('items') or []:
                if isinstance(item, dict):
                    items.append(item)
    # Some deployments return entries directly instead of blocks.
    if not items:
        for item in response.get('entries') or data.get('entries') or []:
            if isinstance(item, dict):
                items.append(item)
    pagination = response.get('pagination') or {}
    has_more = bool(pagination.get('hasNextPage') or response.get('hasMore'))
    return items, has_more


def reco_v2(code, page=1, query=''):
    try:
        data, status = reco_request(code=code, query=query, page=page)
        items, has_more = flatten_reco(data)
        count = 0
        for entry in items:
            if add_entry(entry):
                count += 1
            else:
                # If the result is a programme/season card rather than an episode,
                # keep it visible as a diagnostic folder only when a short id exists.
                sid = _text(_first_value(entry, ('shortId', '_viewAll', 'id')))
                if sid:
                    add_folder(item_title(entry), 'reco_shortid', {'shortid': sid, 'page': '1'}, best_art(entry))
                    count += 1
        if not count:
            raise RuntimeError('HTTP {} – a v2 API válaszolt, de nem találtam megjeleníthető videót.'.format(status))
        if has_more:
            add_folder('Következő oldal', 'reco_v2', {'code': code, 'page': str(page + 1), 'query': query})
        end_dir('videos')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('VOD lista hiba: ' + str(e), 8000)
        end_dir(ok=False)


def reco_shortid(shortid, page=1):
    # Query the same v2 recommendation service by card/brand short id.
    try:
        auth = anonymous_v2()
        params = {
            'uxReference': '', 'shortId': shortid, 'query': '', 'params': '',
            'contentId': '', 'sid': auth['sid'], 'property': 'play', 'tenant': 'play-prod-v2',
            'userContext': USER_CONTEXT, 'aresContext': '', 'clientId': FALLBACK_RECO_CLIENT_ID,
            'page': str(page), 'hitsPerPage': '50'
        }
        headers = {'Authorization': 'Bearer ' + auth['beToken']}
        data, _, status = request_json(RECO_V2 + '?' + urlencode(params, safe='%'), headers=headers, timeout=15)
        items, has_more = flatten_reco(data)
        count = 0
        for entry in items:
            if add_entry(entry):
                count += 1
        if not count:
            raise RuntimeError('HTTP {} – nincs közvetlen videó ebben a blokkban.'.format(status))
        if has_more:
            add_folder('Következő oldal', 'reco_shortid', {'shortid': shortid, 'page': str(page + 1)})
        end_dir('videos')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('VOD részletek: ' + str(e), 8000)
        end_dir(ok=False)


def _deep_text(value):
    if value is None:
        return ''
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, list):
        return ' '.join(_deep_text(v) for v in value)
    if isinstance(value, dict):
        return ' '.join(_deep_text(v) for v in value.values())
    return ''


def entry_page_url(entry):
    val = _first_value(entry, (
        'mediasetprogram$videoPageUrl', 'mediasetprogram$pageUrl', 'videoPageUrl',
        'pageUrl', 'url', 'webUrl'))
    return _text(val)


def entry_shortid(entry):
    for key in ('_viewAll', 'shortId', 'viewAll'):
        val = _first_value(entry, (key,))
        if val:
            return _text(val)
    return ''


def entry_key(entry):
    for val in (extract_content_id(entry), entry_shortid(entry), entry_page_url(entry),
                _text(_first_value(entry, ('id', '_id', 'guid'))), item_title(entry)):
        if val:
            return val.lower()
    return repr(sorted(entry.keys()))


def is_italian_entry(entry):
    country = _first_value(entry, (
        'mediasetprogram$countryProduction', 'countryProduction', 'country',
        'productionCountry', 'countries'))
    text = _deep_text(country).lower()
    return bool(re.search(r'\b(italia|italy|italian|italiano|italiana|ita)\b', text))


def extract_series_meta(entry):
    """Return the Mediaset identifiers used by the classic series -> season -> episode feeds."""
    def pick(*keys):
        return _text(_first_value(entry, keys))
    return {
        'series_id': pick('id_series_se', 'seriesId', 'mediasetprogram$seriesId'),
        'brand_id': pick('id_brand', 'brandId', 'mediasetprogram$brandId'),
        'season_id': pick('id_season_st', 'seasonId', 'mediasetprogram$seasonId'),
        'subbrand_id': pick('id_subbrand', 'subBrandId', 'mediasetprogram$subBrandId'),
    }


def _feed_entries(base, params):
    url = base + ('&' if '?' in base else '?') + urlencode(params, safe='{}|,$')
    data, _, status = request_json(url, timeout=15)
    if status != 200:
        raise RuntimeError('Feed HTTP {}'.format(status))
    return data.get('entries') or []


def _add_episode_entries(entries):
    seen = set()
    count = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key = entry_key(entry)
        if key in seen:
            continue
        seen.add(key)
        if add_entry(entry):
            count += 1
    return count


def _season_label(entry, idx):
    for key in ('title', 'description', 'mediasetprogram$seasonTitle', 'mediasetprogram$brandTitle'):
        v = _text(_first_value(entry, (key,)))
        if v:
            return v
    n = _text(_first_value(entry, ('tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber')))
    return 'Évad {}'.format(n or idx)


def _open_brand_sections(brand_id, title=''):
    entries = _feed_entries(BRANDS_FEED, {
        'byCustomValue': '{brandId}{' + brand_id + '}',
        'sort': 'mediasetprogram$order',
        'range': '1-200'
    })
    count = 0
    for entry in entries:
        sb = _text(_first_value(entry, ('mediasetprogram$subBrandId', 'subBrandId', 'id_subbrand')))
        if not sb:
            continue
        label = _text(_first_value(entry, ('description', 'title', 'mediasetprogram$brandTitle'))) or 'Epizódok'
        add_folder(label, 'episodes_subbrand', {'brand_id': brand_id, 'subbrand_id': sb, 'title': title})
        count += 1
    return count


def _series_id_candidates(value):
    value = _text(value).strip()
    if not value:
        return []
    out = []
    def add(v):
        v = _text(v).strip()
        if v and v not in out:
            out.append(v)
    add(value)
    m = re.search(r'(SE\d{8,})', value, re.I)
    if m:
        add(m.group(1).upper())
        add(m.group(1)[2:])
    elif re.fullmatch(r'\d{8,}', value):
        add('SE' + value)
    return out


def _season_entries_for_series(series_id):
    """Read real season rows from the official seasons feed, without title guessing."""
    last_error = None
    for candidate in _series_id_candidates(series_id):
        try:
            entries = _feed_entries(SEASONS_FEED, {
                'bySeriesId': candidate,
                'sort': 'tvSeasonNumber|asc,startYear|asc',
                'range': '1-100'
            })
            log('MEDDIAG seasons feed candidate={} count={}'.format(
                candidate, len(entries) if isinstance(entries, list) else -1), xbmc.LOGWARNING)
            if isinstance(entries, list):
                for de in entries[:10]:
                    log('MEDDIAG season row title={} season={} series={} seasonId={} subBrand={} brand={}'.format(
                        item_title(de),
                        _text(_first_value(de, ('tvSeasonNumber','mediasetprogram$seasonNumber','seasonNumber'))),
                        _text(_first_value(de, ('id_series_se','seriesId','mediasetprogram$seriesId'))),
                        _text(_first_value(de, ('id','guid','seasonId','mediasetprogram$seasonId'))),
                        _text(_first_value(de, ('mediasetprogram$subBrandId','subBrandId','id_subbrand'))),
                        _text(_first_value(de, ('mediasettvseason$brandId','mediasetprogram$brandId','brandId','id_brand')))), xbmc.LOGWARNING)
            if not entries:
                continue
            out = []
            seen = set()
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                sb = _text(_first_value(entry, ('mediasetprogram$subBrandId', 'subBrandId', 'id_subbrand')))
                bid = _text(_first_value(entry, ('mediasettvseason$brandId', 'mediasetprogram$brandId', 'brandId', 'id_brand')))
                sid = _text(_first_value(entry, ('id', 'guid', 'seasonId', 'mediasetprogram$seasonId')))
                sn = _text(_first_value(entry, ('tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber')))
                key = sb or sid or '{}|{}'.format(bid, sn) or entry_key(entry)
                if key in seen:
                    continue
                seen.add(key)
                out.append(entry)
            if out:
                return out
        except Exception as exc:
            last_error = exc
    if last_error:
        log('season feed lookup failed for {}: {}'.format(series_id, last_error), xbmc.LOGWARNING)
    return []


def _season_display_label(entry, idx):
    num = _text(_first_value(entry, ('tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber')))
    if num:
        return 'Évad {}'.format(num)
    display = _text(_first_value(entry, ('mediasettvseason$displaySeason', 'displaySeason',
                                         'mediasetprogram$seasonTitle', 'seasonTitle')))
    if display:
        return display
    return _season_label(entry, idx)


def _add_season_folders(entries, title='', brand_id='', series_id=''):
    count = 0
    for idx, entry in enumerate(entries, 1):
        b = _text(_first_value(entry, ('mediasettvseason$brandId', 'mediasetprogram$brandId', 'brandId', 'id_brand'))) or brand_id
        sb = _text(_first_value(entry, ('mediasetprogram$subBrandId', 'subBrandId', 'id_subbrand')))
        sid = _text(_first_value(entry, ('id', 'guid', 'seasonId', 'mediasetprogram$seasonId')))
        label = _season_display_label(entry, idx)
        art = best_art(entry)
        if sb:
            add_folder(label, 'episodes_subbrand', {'brand_id': b, 'subbrand_id': sb, 'title': title}, art)
            count += 1
        elif b:
            add_folder(label, 'brand_sections', {'brand_id': b, 'title': title}, art)
            count += 1
        elif sid:
            add_folder(label, 'series_season_fallback', {'series_id': series_id, 'season_id': sid, 'title': title}, art)
            count += 1
    return count


def _open_seasons(series_id, brand_id='', title=''):
    entries = _season_entries_for_series(series_id)
    return _add_season_folders(entries, title, brand_id, series_id)

def add_series_card(entry):
    title = item_title(entry)
    page_url = entry_page_url(entry)
    shortid = entry_shortid(entry)
    meta = extract_series_meta(entry)
    params = {'title': title}
    if shortid:
        params['shortid'] = shortid
    if page_url:
        params['page_url'] = page_url
    for key, val in meta.items():
        if val:
            params[key] = val
    cid = extract_content_id(entry)
    if cid:
        params['content_id'] = cid
    add_folder(title, 'series_open', params, best_art(entry))
    return True

def fiction_menu():
    add_folder('Olasz sorozatok', 'fiction_italian')
    add_folder('Sorozatok – népszerű', 'fiction_list', {'code': 'stagioniFictionSerieTvHomepage', 'page': '1'})
    add_folder('Sorozat keresése', 'search_prompt', {'mode': 'series'})
    for label, code in FICTION_SECTIONS:
        add_folder(label, 'fiction_list', {'code': code, 'page': '1'})
    end_dir('tvshows')


def fiction_list(code, page=1):
    try:
        data, status = reco_request(code=code, page=page, hits=50)
        items, has_more = flatten_reco(data)
        seen = set()
        count = 0
        for entry in items:
            key = entry_key(entry)
            if key in seen:
                continue
            seen.add(key)
            add_series_card(entry)
            count += 1
        if not count:
            raise RuntimeError('HTTP {} – ehhez a fiction blokkhoz most nem érkezett sorozat.'.format(status))
        if has_more:
            add_folder('Következő oldal', 'fiction_list', {'code': code, 'page': str(page + 1)})
        end_dir('tvshows')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Sorozatlista hiba: ' + str(e), 8000)
        end_dir(ok=False)


def fiction_italian():
    try:
        auth = anonymous_v2()
        found = []
        seen = set()
        # Use several current fiction recommendation blocks. Entries expose
        # mediasetprogram$countryProduction, so the filter is source-derived.
        for code in FICTION_CODES:
            try:
                data, _ = reco_request(code=code, page=1, hits=60, auth=auth)
                items, _ = flatten_reco(data)
            except Exception as exc:
                log('Italian fiction block {} failed: {}'.format(code, exc), xbmc.LOGWARNING)
                continue
            for entry in items:
                if not is_italian_entry(entry):
                    continue
                key = entry_key(entry)
                if key in seen:
                    continue
                seen.add(key)
                found.append(entry)
        found.sort(key=lambda x: item_title(x).lower())
        for entry in found:
            add_series_card(entry)
        if not found:
            raise RuntimeError('A jelenlegi fiction blokkokban nem találtam Italia/Italy jelölésű sorozatot.')
        end_dir('tvshows')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Olasz sorozatok: ' + str(e), 9000)
        end_dir(ok=False)


def episodes_by_subbrand(subbrand, label='Epizódok'):
    try:
        url = PROGRAMS_V2 + '?' + urlencode({
            'byCustomValue': '{subBrandId}{' + subbrand + '}',
            'sort': ':publishInfo_lastPublished|desc,tvSeasonEpisodeNumber|desc',
            'range': '1-1000'
        })
        data, _, status = request_json(url, timeout=15)
        entries = data.get('entries') or []
        count = 0
        for entry in entries:
            if isinstance(entry, dict) and add_entry(entry):
                count += 1
        if not count:
            raise RuntimeError('{}: HTTP {}, nincs lejátszható epizód.'.format(label, status))
        end_dir('episodes')
        return True
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGWARNING)
        return False


def episodes_subbrand(brand_id='', subbrand_id='', title=''):
    try:
        if not subbrand_id:
            raise RuntimeError('Hiányzik a subBrandId.')
        # Current website uses the v2 programs feed; include brandId when available.
        filters = ['{subBrandId}{' + subbrand_id + '}']
        if brand_id:
            filters.insert(0, '{brandId}{' + brand_id + '}')
        entries = _feed_entries(PROGRAMS_V2, {
            'byCustomValue': ','.join(filters),
            'sort': ':publishInfo_lastPublished|desc,tvSeasonEpisodeNumber|desc',
            'range': '1-1000'
        })
        count = _add_episode_entries(entries)
        if not count:
            # Older content sometimes only exists in the non-v2 feed.
            old = PROGRAMS_V2.replace('-v2', '')
            entries = _feed_entries(old, {
                'byCustomValue': ','.join(filters),
                'sort': 'mediasetprogram$publishInfo_lastPublished|desc',
                'range': '1-1000'
            })
            count = _add_episode_entries(entries)
        if not count:
            raise RuntimeError('Ehhez a részhez nem érkezett lejátszható epizód.')
        end_dir('episodes')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Epizódlista: ' + str(e), 9000)
        end_dir(ok=False)


def brand_sections(brand_id='', title=''):
    try:
        if not brand_id:
            raise RuntimeError('Hiányzik a brandId.')
        count = _open_brand_sections(brand_id, title)
        if not count:
            raise RuntimeError('A brand feed nem adott subBrand szekciót.')
        end_dir('seasons')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Évadok/részek: ' + str(e), 9000)
        end_dir(ok=False)


def series_season_fallback(series_id='', season_id='', title=''):
    # Last-resort current-v2 search; this path keeps older/odd cards useful.
    if title:
        return search_results(title, 'episodes', as_series_fallback=True)
    notify('Ehhez az évadhoz nem találtam közvetlen Mediaset feedet.')
    end_dir(ok=False)


def series_open(title='', shortid='', page_url='', content_id='', series_id='', brand_id='', season_id='', subbrand_id=''):
    try:
        # 0) Best route: identifiers carried directly by the current v2 reco/search cards.
        if subbrand_id:
            return episodes_subbrand(brand_id, subbrand_id, title)
        if series_id:
            count = _open_seasons(series_id, brand_id, title)
            if count:
                end_dir('seasons')
                return
        if brand_id:
            count = _open_brand_sections(brand_id, title)
            if count:
                end_dir('seasons')
                return

        # 1) Current Mediaset URLs expose sbXXXXXXXXX subbrand ids.
        sbs = []
        if page_url:
            sbs.extend(re.findall(r'\bsb(\d{9})\b', page_url, re.I))
        if not sbs and page_url:
            url = page_url
            if url.startswith('/'):
                url = 'https://mediasetinfinity.mediaset.it' + url
            if url.startswith('http'):
                try:
                    html, _, _ = request_text(url, timeout=12)
                    sbs.extend(re.findall(r'\bsb(\d{9})\b', html, re.I))
                except Exception as exc:
                    log('Series page parse failed: {}'.format(exc), xbmc.LOGWARNING)
        sbs = list(dict.fromkeys(sbs))
        if sbs:
            all_entries = []
            seen = set()
            for sb in sbs[:12]:
                try:
                    entries = _feed_entries(PROGRAMS_V2, {
                        'byCustomValue': '{subBrandId}{' + sb + '}',
                        'sort': ':publishInfo_lastPublished|desc,tvSeasonEpisodeNumber|desc',
                        'range': '1-1000'
                    })
                    for entry in entries:
                        key = entry_key(entry)
                        if key not in seen:
                            seen.add(key)
                            all_entries.append(entry)
                except Exception:
                    continue
            count = _add_episode_entries(all_entries)
            if count:
                end_dir('episodes')
                return

        # 2) Reco shortId is still useful for some blocks/seasons.
        if shortid:
            auth = anonymous_v2()
            params = {
                'uxReference': '', 'shortId': shortid, 'query': '', 'params': '',
                'contentId': '', 'sid': auth['sid'], 'property': 'play', 'tenant': 'play-prod-v2',
                'userContext': USER_CONTEXT, 'aresContext': '', 'clientId': FALLBACK_RECO_CLIENT_ID,
                'page': '1', 'hitsPerPage': '100'
            }
            headers = {'Authorization': 'Bearer ' + auth['beToken']}
            data, _, _ = request_json(RECO_V2 + '?' + urlencode(params, safe='%'), headers=headers, timeout=15)
            items, _ = flatten_reco(data)
            # A shortId can return season/series cards, not only episodes. Preserve hierarchy.
            episode_count = 0
            series_count = 0
            for entry in items:
                meta = extract_series_meta(entry)
                if meta['series_id'] or meta['brand_id'] or meta['subbrand_id']:
                    add_series_card(entry)
                    series_count += 1
                elif add_entry(entry):
                    episode_count += 1
            if episode_count or series_count:
                end_dir('episodes' if episode_count and not series_count else 'seasons')
                return

        # 3) Last resort: search episodes by exact series title.
        if title:
            return search_results(title, 'episodes', as_series_fallback=True)
        raise RuntimeError('Ehhez a sorozathoz nem találtam évad- vagy epizódlistát.')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Sorozat megnyitása: ' + str(e), 9000)
        end_dir(ok=False)

def search_menu():
    add_folder('Keresés minden tartalomban', 'search_prompt', {'mode': 'all'})
    add_folder('Sorozat keresése', 'search_prompt', {'mode': 'series'})
    add_folder('Film keresése', 'search_prompt', {'mode': 'movies'})
    add_folder('Epizód / videó keresése', 'search_prompt', {'mode': 'episodes'})
    end_dir()


def search_prompt(mode='all'):
    titles = {
        'all': 'Keresés a Mediaset Infinityben',
        'series': 'Sorozat keresése',
        'movies': 'Film keresése',
        'episodes': 'Epizód / videó keresése',
    }
    kb = xbmc.Keyboard('', titles.get(mode, titles['all']))
    kb.doModal()
    if not kb.isConfirmed():
        end_dir()
        return
    query = kb.getText().strip()
    if not query:
        end_dir()
        return
    return search_results(query, mode)


def search_results(query, mode='all', as_series_fallback=False):
    try:
        codes = SEARCH_CODES.get(mode, SEARCH_CODES['all'])
        auth = anonymous_v2()
        results = []
        seen = set()
        for code in codes:
            try:
                data, _ = reco_request(code=code, query=query, page=1, hits=80, auth=auth)
                items, _ = flatten_reco(data)
            except Exception as exc:
                log('Search block {} failed: {}'.format(code, exc), xbmc.LOGWARNING)
                continue
            for entry in items:
                key = entry_key(entry)
                if key in seen:
                    continue
                seen.add(key)
                results.append((code, entry))
        count = 0
        for code, entry in results:
            if code == 'searchStagioni' and not as_series_fallback:
                add_series_card(entry)
                count += 1
            else:
                if add_entry(entry):
                    count += 1
        if not count:
            raise RuntimeError('Nincs találat erre: {}'.format(query))
        end_dir('tvshows' if mode == 'series' else 'videos')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Keresés: ' + str(e), 8000)
        end_dir(ok=False)


def playback_v2(content_id):
    try:
        return _playback_v2(content_id, anonymous_v2())
    except Exception as e:
        log('Playback with cached token failed ({}), logging in again'.format(e))
        return _playback_v2(content_id, anonymous_v2(force=True))


def _playback_v2(content_id, auth):
    payload = {
        'contentId': content_id,
        'streamType': 'VOD',
        'delivery': 'Streaming',
        'createDevice': False,
        'overrideAppName': EMBED_APP
    }
    headers = {'Authorization': 'Bearer ' + auth['beToken']}
    url = PLAYBACK_V2 + '?' + urlencode({'sid': auth['sid']})
    data, _, status = request_json(url, method='POST', data=payload, headers=headers, timeout=15)
    if status != 200 or data.get('isOk') is False:
        raise RuntimeError((data.get('errorMessage') or data.get('message') or
                            'Playback API HTTP {}'.format(status)))
    response = data.get('response') or {}
    selector = response.get('mediaSelector') or {}
    selector_url = selector.get('url')
    if not selector_url:
        raise RuntimeError('A playback API nem adott mediaSelector URL-t.')
    params = {}
    for k, v in selector.items():
        if k == 'url' or v is None or isinstance(v, (dict, list)):
            continue
        params[k] = str(v)
    params['auth'] = auth['beToken']
    sep = '&' if '?' in selector_url else '?'
    selector_request = selector_url + sep + urlencode(params)

    # The selector is occasionally inconsistent, so retry briefly until it returns
    # a manifest-bearing response. This mirrors the web client's behaviour without
    # altering DRM or entitlement checks.
    selector_text = ''
    selector_status = None
    for _ in range(4):
        selector_text, _, selector_status = request_text(selector_request, headers=BASE_HEADERS, timeout=12)
        if '.mpd' in selector_text.lower() or '.m3u8' in selector_text.lower() or '.mp4' in selector_text.lower():
            break
        xbmc.sleep(150)
    if not selector_text:
        raise RuntimeError('A mediaSelector üres választ adott.')

    urls = []
    # XML/SMIL parsing first.
    try:
        root = ET.fromstring(selector_text)
        for el in root.iter():
            src = el.attrib.get('src') or el.attrib.get('href')
            if src and src.startswith('http'):
                urls.append((src, el.attrib))
    except Exception:
        pass
    # Regex fallback for malformed/HTML-ish selector responses.
    for src in re.findall(r'(?:src|href)=["\']([^"\']+)["\']', selector_text, re.I):
        if src.startswith('http') and not any(u == src for u, _ in urls):
            urls.append((src, {}))
    if not urls:
        # Some selectors return a direct URL as text/JSON.
        for src in re.findall(r'https?://[^\s"\'<>]+', selector_text):
            if any(x in src.lower() for x in ('.mpd', '.m3u8', '.mp4')):
                urls.append((src, {}))
    if not urls:
        raise RuntimeError('A mediaSelector válaszban nincs lejátszható manifest.')

    # Prefer clean HLS/MP4, then clean DASH, then encrypted DASH.
    def score(row):
        u, attrs = row
        low = (u + ' ' + json.dumps(attrs)).lower()
        encrypted = any(x in low for x in ('commonencryption', 'dashrcenc', '_wv_', 'widevine'))
        if '.m3u8' in low and not encrypted:
            return 0
        if '.mp4' in low and not encrypted:
            return 1
        if '.mpd' in low and not encrypted:
            return 2
        if '.mpd' in low:
            return 3
        return 9
    urls.sort(key=score)
    manifest, attrs = urls[0]
    combined = (manifest + ' ' + selector_text[:20000]).lower()
    encrypted = ('.mpd' in manifest.lower() and any(x in combined for x in ('commonencryption', 'dashrcenc', '_wv_', 'widevine', 'cenc:pssh')))

    # Official Widevine license parameters are included by the selector tracking data.
    release_pid = ''
    account_id = ''
    m = re.search(r'\|pid=([^|&<]+)', selector_text)
    if m:
        release_pid = m.group(1)
    m = re.search(r'(?:\||\b)aid=([^|&<]+)', selector_text)
    if m:
        account_id = m.group(1)
    if not release_pid:
        release_pid = content_id

    subtitles = _selector_subtitles(selector_text)

    return {
        'manifest': manifest.replace('&amp;', '&'),
        'subtitles': subtitles,
        'selectorUrl': selector_url,
        'selectorParams': params,
        'encrypted': encrypted,
        'releasePid': release_pid,
        'accountId': account_id,
        'beToken': auth['beToken'],
        'selectorStatus': selector_status
    }


# ------------------------------------------------------------------ subtitles
SUB_TYPES = ('text/vtt', 'text/srt', 'application/x-subrip', 'application/ttml+xml', 'text/xml',
             'application/xml', 'text/plain')


def _setting(key, default=''):
    try:
        v = xbmcaddon.Addon().getSetting(key)
        return v if v != '' else default
    except Exception:
        return default


def _selector_subtitles(selector_text):
    """<textstream src=... type="text/vtt" lang="it"/> elements of the theplatform SMIL answer."""
    subs, seen = [], set()
    try:
        root = ET.fromstring(selector_text)
        for el in root.iter():
            tag = el.tag.split('}', 1)[-1].lower()
            src = (el.attrib.get('src') or '').replace('&amp;', '&')
            typ = (el.attrib.get('type') or '').lower()
            if not src.startswith('http') or src in seen:
                continue
            if tag == 'textstream' or typ in SUB_TYPES or re.search(r'\.(vtt|srt|ttml|dfxp)(\?|$)', src, re.I):
                seen.add(src)
                lang = (el.attrib.get('lang') or el.attrib.get('systemLanguage')
                        or el.attrib.get('{http://www.w3.org/XML/1998/namespace}lang') or 'it')
                subs.append({'url': src, 'type': typ, 'lang': lang.lower()})
    except Exception:
        pass
    if not subs:  # malformed SMIL: regex fallback
        for src in re.findall(r'<textstream[^>]+src=["\']([^"\']+)["\']', selector_text, re.I):
            src = src.replace('&amp;', '&')
            if src not in seen:
                seen.add(src)
                subs.append({'url': src, 'type': '', 'lang': 'it'})
    return subs


def _selector_subtitles_fallback(selector_url, params):
    """Some format variants of the selector omit the textstream; ask the other variants (subtitles only)."""
    for fmt in ('M3U', 'MPEG4', 'MPEG-DASH'):
        if (params.get('formats') or '').upper() == fmt:
            continue
        try:
            p = dict(params)
            p['formats'] = fmt
            p['format'] = 'SMIL'
            sep = '&' if '?' in selector_url else '?'
            text, _, status = request_text(selector_url + sep + urlencode(p), headers=BASE_HEADERS, timeout=10)
            found = _selector_subtitles(text)
            if found:
                log('Subtitles found via formats={}'.format(fmt))
                return found
        except Exception as e:
            log('Subtitle fallback {} failed: {}'.format(fmt, e))
    return []


def _episode_meta(content_id):
    """Series title / season / episode for nice SRT file names."""
    meta = {'series': '', 'season': None, 'episode': None, 'title': ''}
    try:
        entries = _feed_entries(PROGRAMS_V2, {'byGuid': content_id})
        e = entries[0] if entries else {}
        meta['series'] = _text(_first_value(e, ('mediasetprogram$brandTitle', 'brandTitle', 'seriesTitle')))
        meta['title'] = _text(_first_value(e, ('title',)))
        for key, names in (('season', ('tvSeasonNumber', 'mediasetprogram$seasonNumber')),
                           ('episode', ('tvSeasonEpisodeNumber', 'mediasetprogram$episodeNumber'))):
            v = _text(_first_value(e, names))
            if v and str(v).isdigit():
                meta[key] = int(v)
    except Exception as ex:
        log('Episode metadata lookup failed: {}'.format(ex))
    if not meta['title']:
        meta['title'] = xbmc.getInfoLabel('ListItem.Label') or content_id
    return meta


def _fetch_subtitles(content_id, tracks):
    if not subconv or not tracks:
        return []
    temp = xbmcvfs.translatePath('special://temp/mediaset_subs')
    if not xbmcvfs.exists(temp):
        xbmcvfs.mkdirs(temp)
    import threading
    meta_box = {}
    t_meta = threading.Thread(target=lambda: meta_box.update(_episode_meta(content_id)))
    t_meta.daemon = True
    t_meta.start()
    # download all tracks in parallel
    raw_box = {}

    def dl(t):
        try:
            raw_box[t['url']] = request_bytes(t['url'], headers=BASE_HEADERS, timeout=15)[0]
        except Exception as e:
            log('Subtitle download failed {}: {}'.format(t['url'], e))
    threads = [threading.Thread(target=dl, args=(t,)) for t in tracks[:4]]
    for th in threads:
        th.daemon = True
        th.start()
    for th in threads:
        th.join(20)
    t_meta.join(8)
    meta = meta_box or {'title': content_id}
    base = subconv.nice_filename(meta)
    pref = _setting('subs_lang', 'it')[:2].lower()
    tracks = sorted(tracks, key=lambda t: (not t['lang'].startswith(pref), 'vtt' not in (t['type'] + t['url'])))
    save = _setting('subs_save', 'false') == 'true'
    folder = _setting('subs_folder', '')
    files, done = [], set()
    for t in tracks:
        lang = subconv.lang2(t['lang'])
        if lang in done:
            continue
        raw = raw_box.get(t['url'])
        if not raw:
            continue
        try:
            srt = subconv.to_srt(raw, t['type'], t['url'])
        except Exception as e:
            log('Subtitle conversion failed {}: {}'.format(t['url'], e))
            continue
        if not srt.strip():
            continue
        path = os.path.join(temp, '{}.{}.srt'.format(base, lang))
        with open(path, 'w', encoding='utf-8') as f:
            f.write(srt)
        files.append(path)
        if save and folder and not done:
            target = folder.rstrip('/\\') + '/' + base + '.srt'
            if xbmcvfs.copy(path, target):
                notify('Felirat mentve: {}.srt'.format(base), 3000)
            else:
                log('Could not copy subtitle to {}'.format(target))
        done.add(lang)
    _announce_subtitle(files, meta)
    return files


def _announce_subtitle(files, meta):
    """Jelzés a 'Magyar felirat automatikusan' szolgáltatásnak: ebből fordíthat magyarra."""
    try:
        import json as _json
        import time as _time
        src = [f for f in files if not f.endswith('.hu.srt')]
        if not src:
            return
        lang = os.path.basename(src[0]).rsplit('.', 2)[-2] if src[0].count('.') >= 2 else 'it'
        xbmcgui.Window(10000).setProperty('magyarfelirat.source', _json.dumps({
            'addon': 'plugin.video.videomediasethu', 'path': src[0], 'lang': lang,
            'series': meta.get('series') or '', 'season': meta.get('season'),
            'episode': meta.get('episode'), 'title': meta.get('title') or '', 'ts': _time.time()}))
    except Exception as e:
        log('announce failed: {}'.format(e))


def _attach_subtitles_when_playing(files, show=True):
    player = xbmc.Player()
    for _ in range(80):
        if player.isPlayingVideo():
            break
        xbmc.sleep(250)
    else:
        log('Player did not start, subtitles not attached')
        return
    xbmc.sleep(500)
    try:
        for f in files:
            player.setSubtitles(f)
        if show:
            player.setSubtitleStream(max(0, len(player.getAvailableSubtitleStreams() or []) - len(files)))
            player.showSubtitles(True)
    except Exception as e:
        log('Attaching subtitles failed: {}'.format(e))


def play_v2(content_id, show='', season='', episode=''):
    try:
        if not content_id:
            raise RuntimeError('Hiányzik a contentId.')
        p = playback_v2(content_id)
        stream = p['manifest']
        li = xbmcgui.ListItem(path=stream)
        li.setProperty('IsPlayable', 'true')
        info = {}
        if show:
            info['tvshowtitle'] = show
        if season.isdigit():
            info['season'] = int(season)
        if episode.isdigit():
            info['episode'] = int(episode)
            info['mediatype'] = 'episode'
        if info:
            try:
                li.setInfo('video', info)
            except Exception:
                pass
        low = stream.lower()
        if '.mpd' in low:
            li.setMimeType('application/dash+xml')
            li.setContentLookup(False)
            li.setProperty('inputstream', 'inputstream.adaptive')
            li.setProperty('inputstream.adaptive.stream_headers', urlencode({
                'User-Agent': UA,
                'Referer': BASE_HEADERS['Referer'],
                'Origin': BASE_HEADERS['Origin']
            }))
            if p['encrypted']:
                if not p['accountId']:
                    raise RuntimeError('Widevine stream, de a mediaSelectorből hiányzik az account/aid adat.')
                license_url = (
                    'https://widevine.entitlement.theplatform.eu/wv/web/ModularDrm/getRawWidevineLicense?'
                    + urlencode({
                        'releasePid': p['releasePid'],
                        'account': 'http://access.auth.theplatform.com/data/Account/' + p['accountId'],
                        'schema': '1.0',
                        'token': p['beToken']
                    })
                )
                license_headers = urlencode({
                    'Content-Type': 'application/octet-stream',
                    'User-Agent': UA,
                    'Origin': BASE_HEADERS['Origin'],
                    'Referer': BASE_HEADERS['Referer']
                })
                # drm_legacy remains supported on Kodi 22 and is compatible with
                # the InputStream Adaptive version shipped in early Piers builds.
                li.setProperty('inputstream.adaptive.drm_legacy',
                               'com.widevine.alpha|{}|{}'.format(license_url, license_headers))
        elif '.m3u8' in low:
            li.setMimeType('application/vnd.apple.mpegurl')
            li.setContentLookup(False)
            li.setProperty('inputstream', 'inputstream.adaptive')
            li.setProperty('inputstream.adaptive.stream_headers', urlencode({
                'User-Agent': UA,
                'Referer': BASE_HEADERS['Referer'],
                'Origin': BASE_HEADERS['Origin']
            }))
        # Start playback immediately; subtitles are fetched meanwhile and attached once ready.
        xbmcplugin.setResolvedUrl(HANDLE, True, li)
        if _setting('subs_enabled', 'true') == 'true':
            tracks = p.get('subtitles') or _selector_subtitles_fallback(p['selectorUrl'], p['selectorParams'])
            if not tracks:
                log('Mediaset gives no external subtitle for {}'.format(content_id))
                return
            srt_files = _fetch_subtitles(content_id, tracks)
            if srt_files:
                _attach_subtitles_when_playing(srt_files, _setting('subs_autoshow', 'true') == 'true')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Videó nem indítható: ' + str(e), 9000)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())


def vod_diagnostic():
    lines = []
    auth = None
    try:
        auth = anonymous_v2()
        lines.append('Anonim API v2: SIKER')
        lines.append('sid: {}…'.format(auth['sid'][:12]))
        lines.append('beToken: {}…'.format(auth['beToken'][:12]))
    except Exception as e:
        lines.append('Anonim API v2: HIBA – {}'.format(e))

    try:
        url = PROGRAMS_V2 + '?' + urlencode({'sort': ':publishInfo_lastPublished|desc', 'range': '1-5'})
        data, _, status = request_json(url, timeout=12)
        entries = data.get('entries') or []
        lines.append('V2 programfeed: {} – HTTP {}, {} elem'.format('SIKER' if entries else 'ÜRES', status, len(entries)))
        if entries:
            cid = extract_content_id(entries[0])
            lines.append('Első feed contentId: {}'.format(cid or 'NEM TALÁLHATÓ'))
            lines.append('Első feed mezők: {}'.format(', '.join(sorted(entries[0].keys())[:20])))
    except Exception as e:
        lines.append('V2 programfeed: HIBA – {}'.format(e))

    try:
        data, status = reco_request(code='filmUltimiArrivi', page=1, hits=8)
        items, _ = flatten_reco(data)
        lines.append('Reco v2 filmUltimiArrivi: {} – HTTP {}, {} elem'.format('SIKER' if items else 'ÜRES', status, len(items)))
        if items:
            cid = extract_content_id(items[0])
            lines.append('Első reco contentId: {}'.format(cid or 'NEM TALÁLHATÓ'))
            lines.append('Első reco mezők: {}'.format(', '.join(sorted(items[0].keys())[:25])))
    except Exception as e:
        lines.append('Reco v2: HIBA – {}'.format(e))

    lines.append('')
    lines.append('Kodi: {}'.format(xbmc.getInfoLabel('System.BuildVersion')))
    lines.append('Python: {}'.format(sys.version.split()[0]))
    lines.append('A lejátszás a Mediaset saját v2 entitlement és Widevine licencfolyamatát használja.')
    xbmcgui.Dialog().textviewer('Mediaset Infinity – VOD diagnosztika', '\n'.join(lines))
    end_dir()


def live_deferred():
    xbmcgui.Dialog().ok('Mediaset Infinity',
                        'Az élő csatornák javítását most szándékosan félretettük. '
                        'Előbb a VOD/listázás/lejátszás stabilizálása következik.')
    end_dir()



# ---------------------------------------------------------------------------
# Kodi 22 / 2026 web-catalog fallback
# The current Mediaset public site exposes stable series pages even when older
# reco category codes return empty blocks. These helpers use the public pages
# only as catalogue/navigation data; playback still uses the official v2 API.
# ---------------------------------------------------------------------------
_legacy_series_open = series_open
_legacy_search_results = search_results
WEB_BASE = 'https://mediasetinfinity.mediaset.it'
WEB_SERIES_PAGES = [
    ('Fiction és sorozatok – most', WEB_BASE + '/browse/fiction-e-serie-tv-del-momento_e5db806011de1c4001ce243ee'),
    ('Kezdd el most – ajánlott sorozatok', WEB_BASE + '/browse/fiction-e-serie-tv-da-iniziare-ora_e65378db5a6f5470016eee9e4'),
    ('Legnézettebb sorozatok', WEB_BASE + '/browse/serie-piu-viste_e606c72b21de1c4001a0c937c'),
    ('Mediaset Infinity sorozatai', WEB_BASE + '/browse/le-serie-di-mediaset-infinity_e5NmDawBx6a6s7kkmT9UDWj'),
    ('Összes fiction', WEB_BASE + '/browse/tutte-le-fiction_e61bcd4db23eec6001865a269'),
    ('Minden sorozat', WEB_BASE + '/browse/tutte-le-serie_e60dc958ba0e8450017067ac7'),
    ('Canale 5 fiction', WEB_BASE + '/browse/le-fiction-e-le-serie-tv-del-momento_e5e67643023eec6001d6314b6'),
    ('Italia 1 – programok és sorozatok', WEB_BASE + '/browse/i-programmi-e-le-serie-tv-del-momento_e5bd980f11de1c4001911d7d4'),
    ('Crime és akció', WEB_BASE + '/browse/crime-e-action_e6065ed1b1de1c400180d0185'),
    ('Kaland és mystery', WEB_BASE + '/browse/avventura-e-mystery_e6065ed4b23eec60019a0a0e0'),
    ('Vígjáték / comedy', WEB_BASE + '/browse/comedy_e6065ed5d23eec6001c89c1bc'),
    ('Dráma', WEB_BASE + '/browse/drama_e6065eda5a0e845001c971f72'),
    ('Női főszereplős sorozatok', WEB_BASE + '/browse/serie-tv-con-donne-protagoniste_e5fbe8d16a0e845001bf98d7c'),
    ('Török sorozatok – Canale 5', WEB_BASE + '/browse/le-serie-turche-di-canale-5_e73ANpGlkHkLPQgfCu88t1g'),
]

# Broad current pages used only when the user explicitly searches. Keeping this
# separate prevents normal category browsing from making unnecessary requests.
WEB_SEARCH_PAGES = [
    WEB_BASE + '/fiction',
    WEB_BASE + '/browse/tutte-le-fiction_e61bcd4db23eec6001865a269',
    WEB_BASE + '/browse/tutte-le-serie_e60dc958ba0e8450017067ac7',
    WEB_BASE + '/browse/fiction-e-serie-tv-del-momento_e5db806011de1c4001ce243ee',
    WEB_BASE + '/browse/le-fiction-e-le-serie-tv-del-momento_e5e67643023eec6001d6314b6',
]


def _web_html(url, timeout=18):
    return request_text(url, headers={
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Cache-Control': 'no-cache',
        'Pragma': 'no-cache',
    }, timeout=timeout)[0]


def _html_norm(text):
    import html as _html
    if not text:
        return ''
    text = text.replace('\\u002F', '/').replace('\\/', '/').replace('\\u0026', '&')
    return _html.unescape(text)


def _clean_label(value):
    import html as _html
    if not value:
        return ''
    value = _html.unescape(value)
    value = re.sub(r'<[^>]+>', ' ', value)
    value = re.sub(r'\\[nrt]', ' ', value)
    value = re.sub(r'\s+', ' ', value).strip(' -|:;,.')
    value = re.sub(r'\b(La tua lista|Guarda|VALUTA|Condividi)\b', '', value, flags=re.I)
    return re.sub(r'\s+', ' ', value).strip(' -|:;,.')


def _slug_label(url):
    try:
        slug = urlparse(url).path.rstrip('/').split('/')[-1]
    except Exception:
        slug = url.rsplit('/', 1)[-1]
    slug = re.sub(r'_(SE|ST)\d+.*$', '', slug, flags=re.I)
    slug = re.sub(r'[-_]+', ' ', slug)
    return slug.strip().title() or 'Sorozat'


def _context_label(text, pos, fallback_url):
    # The server-rendered Mediaset pages contain several useful title fields.
    ctx = text[max(0, pos-1400):pos+1800]
    # Az idézőjelen belüli aposztróf a cím része ("Il silenzio dell'acqua").
    patterns = [
        r'mediasetprogram\$brandTitle\\?"\s*:\s*\\?"([^"\\]{2,100})',
        r'brandTitle\\?"\s*:\s*\\?"([^"\\]{2,100})',
        r'"title"\s*:\s*"([^"\\]{2,100})"',
        r'aria-label\s*=\s*"([^"]{2,100})"',
        r"aria-label\s*=\s*'([^']{2,100})'",
        r'title\s*=\s*"([^"]{2,100})"',
        r"title\s*=\s*'([^']{2,100})'",
        r'alt\s*=\s*"([^"]{2,100})"',
        r"alt\s*=\s*'([^']{2,100})'",
    ]
    for pat in patterns:
        vals = re.findall(pat, ctx, re.I)
        for v in reversed(vals):
            v = _clean_label(v)
            if 2 < len(v) < 100 and not v.lower().startswith(('image', 'mediaset infinity')):
                return v
    return _slug_label(fallback_url)



def _context_art(text, pos):
    ctx = text[max(0, pos-2200):pos+2200]
    # Prefer Mediaset image CDN URLs close to the card.
    patterns = [
        r'https://img-prod-api2\.mediasetplay\.mediaset\.it/[^"\'<>\s]+',
        r'https://[^"\'<>\s]+(?:\.jpg|\.jpeg|\.png|\.webp)(?:\?[^"\'<>\s]*)?',
        r'["\'](?:image|imageUrl|poster|posterUrl|thumbnail|thumbnailUrl)["\']\s*[:=]\s*["\']([^"\']+)["\']',
    ]
    for pat in patterns:
        vals = re.findall(pat, ctx, re.I)
        if vals:
            v = vals[-1] if isinstance(vals[-1], str) else vals[-1][0]
            v = _html_norm(v).replace('\\u002F','/').replace('\\/','/')
            if v.startswith('//'):
                v='https:'+v
            if v.startswith('http'):
                return v
    return ''

def _series_family_title(title):
    t = _clean_label(title or '')
    # Mediaset often exposes each season as a separate series card, e.g.
    # "NCIS - Unità anticrimine 11". Strip only a final season marker/number.
    t = re.sub(r'\s*[\-–:]?\s*(?:stagione|season|s\.)\s*\d{1,2}\s*$', '', t, flags=re.I)
    t = re.sub(r'\s+\d{1,2}\s*$', '', t)
    return t.strip(' -–:') or _clean_label(title or '')

def _season_number(title):
    m = re.search(r'(?:stagione|season|s\.)\s*(\d{1,2})\s*$', title or '', re.I)
    if not m:
        m = re.search(r'\s(\d{1,2})\s*$', title or '')
    return int(m.group(1)) if m else 0

def _video_slug_from_url(url):
    try:
        path = urlparse(url or '').path
    except Exception:
        path = url or ''
    m = re.search(r'/video/([^/]+)/', path, re.I)
    return (m.group(1).strip().lower() if m else '')


def _season_num_from_slug(slug):
    """Infer a season number only from explicit Italian season wording in a video slug."""
    low = re.sub(r'[^a-z0-9]+', '', (slug or '').lower())
    words = {
        'primastagione': 1,
        'secondastagione': 2,
        'terzastagione': 3,
        'quartastagione': 4,
        'quintastagione': 5,
        'sestastagione': 6,
        'settimastagione': 7,
        'ottavastagione': 8,
        'nonastagione': 9,
        'decimastagione': 10,
    }
    for token, num in words.items():
        if token in low:
            return num
    m = re.search(r'stagione(\d{1,2})', low)
    if m:
        return int(m.group(1))
    m = re.search(r'(\d{1,2})stagione', low)
    if m:
        return int(m.group(1))
    return 0


def _parent_series_from_video_page(video_url):
    """Resolve the public 'Vai alla serie' parent of one Mediaset video page.

    This is catalogue metadata only. It matters because Mediaset can publish two
    seasons under different /video/<slug>/ paths while both point back to the
    same SE series page (Viola come il mare is one such case).
    """
    if not video_url:
        return '', ''
    try:
        text = _html_norm(_web_html(video_url, timeout=10))
    except Exception as exc:
        log('parent-series page failed {}: {}'.format(video_url, exc), xbmc.LOGWARNING)
        return '', ''

    # Prefer a link close to the visible "Vai alla serie" control.
    regions = []
    low = text.lower()
    pos = low.find('vai alla serie')
    if pos >= 0:
        regions.append(text[max(0, pos - 7000):pos + 2500])
    # Structured/SSR fields are usually near the beginning of the document.
    regions.append(text[:120000])
    patterns = [
        r'href\s*=\s*["\'](?P<u>/(?:fiction|serie-tv)/[^"\'<>\s]+_(?P<se>SE\d{8,})[^"\'<>\s]*)["\']',
        r'["\'](?:seriesPageUrl|brandPageUrl|pageUrl|url)["\']\s*:\s*["\'](?P<u>/(?:fiction|serie-tv)/[^"\'<>\s]+_(?P<se>SE\d{8,})[^"\'<>\s]*)["\']',
    ]
    for region in regions:
        candidates = []
        for pat in patterns:
            for m in re.finditer(pat, region, re.I):
                candidates.append((m.start(), m.group('se').upper(), m.group('u')))
        if candidates:
            # For the control context the closest/latest match is normally the parent link.
            candidates.sort(key=lambda x: x[0])
            _, se, u = candidates[-1]
            if u.startswith('/'):
                u = WEB_BASE + u
            return se, u
    return '', ''


def _episode_search_items(query, max_pages=4, hits=100):
    """Return matching searchEpisodi rows across a few v2 pages."""
    out = []
    seen = set()
    auth = anonymous_v2()
    for page in range(1, max_pages + 1):
        data, _ = reco_request(code='searchEpisodi', query=query, page=page, hits=hits, auth=auth)
        items, has_more = flatten_reco(data)
        for entry in items:
            if not isinstance(entry, dict):
                continue
            key = entry_key(entry)
            if key in seen:
                continue
            seen.add(key)
            out.append(entry)
        if not has_more:
            break
    return out


def episodes_search_slug(query, video_slug, title=''):
    """List episodes belonging to one Mediaset /video/<slug>/ group."""
    try:
        count = 0
        seen = set()
        for entry in _episode_search_items(query, max_pages=5, hits=100):
            u = entry_page_url(entry)
            if u.startswith('/'):
                u = WEB_BASE + u
            if _video_slug_from_url(u) != (video_slug or '').lower():
                continue
            key = entry_key(entry)
            if key in seen:
                continue
            seen.add(key)
            if add_entry(entry):
                count += 1
        if not count:
            raise RuntimeError('Ehhez az évad-útvonalhoz nem találtam epizódot: {}'.format(video_slug))
        end_dir('episodes')
    except Exception as exc:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Évad megnyitása: ' + str(exc), 9000)
        end_dir(ok=False)



def _episode_num_from_entry(entry):
    """Best-effort episode number for sorting/labels."""
    raw = _text(_first_value(entry, (
        'tvSeasonEpisodeNumber', 'mediasetprogram$episodeNumber',
        'episodeNumber', 'episode', 'number'
    )))
    m = re.search(r'\d{1,3}', raw or '')
    if m:
        try:
            return int(m.group(0))
        except Exception:
            pass
    title = item_title(entry)
    # Italian full-episode titles are often "Prima/Seconda/... puntata".
    words = {
        'prima': 1, 'seconda': 2, 'terza': 3, 'quarta': 4, 'quinta': 5,
        'sesta': 6, 'settima': 7, 'ottava': 8, 'nona': 9, 'decima': 10,
        'undicesima': 11, 'dodicesima': 12,
    }
    low = (title or '').lower()
    for word, num in words.items():
        if re.search(r'\b{}\s+puntata\b'.format(word), low):
            return num
    m = re.search(r'\b(?:ep(?:isodio)?\.?|puntata)\s*(\d{1,3})\b', low, re.I)
    return int(m.group(1)) if m else 0


def _flatten_same_parent_series_episodes(title, current_url=''):
    """Collect episodes from all public video branches of one SE parent.

    Mediaset sometimes publishes later seasons under a different /video/<slug>/
    but sends the "Vai alla serie" link back to the same SE series page.  In
    that case season folders are unreliable, so expose one combined episode
    list while preserving season/episode prefixes where they can be inferred.

    Returns (count, branch_count).  Nothing is rendered unless at least two
    independently verified video branches point to the current SE parent.
    """
    family = _series_family_title(title)
    current = re.search(r'(SE\d{8,})', current_url or '', re.I)
    current_se = current.group(1).upper() if current else ''
    if not family or not current_se:
        return 0, 0

    # A plain title query is often biased toward the first season.  Add a few
    # common season forms so separately indexed later-season video branches can
    # also be discovered.  These are catalogue searches only.
    queries = [family]
    ordinal = {
        2: 'seconda stagione', 3: 'terza stagione', 4: 'quarta stagione',
        5: 'quinta stagione', 6: 'sesta stagione'
    }
    for n in range(2, 7):
        queries.append('{} {}'.format(family, n))
        queries.append('{} {}'.format(family, ordinal[n]))

    entries = []
    seen_entry = set()
    for q in queries:
        try:
            for entry in _episode_search_items(q, max_pages=2, hits=100):
                if not isinstance(entry, dict):
                    continue
                # Keep family matching deliberately broad because later-season
                # results may have a generic episode title but the same brand.
                brand_title = _text(_first_value(entry, (
                    'mediasetprogram$brandTitle', 'brandTitle', 'seriesTitle',
                    'programTitle', 'showTitle'
                ))) or ''
                if brand_title:
                    bn = _search_norm(_series_family_title(brand_title))
                    fn = _search_norm(family)
                    if bn and fn and not (bn == fn or bn.startswith(fn) or fn.startswith(bn)):
                        continue
                key = entry_key(entry) or extract_content_id(entry)
                if key and key in seen_entry:
                    continue
                if key:
                    seen_entry.add(key)
                entries.append(entry)
        except Exception as exc:
            log('flat-series search failed [{}]: {}'.format(q, exc), xbmc.LOGWARNING)

    groups = {}
    for entry in entries:
        u = entry_page_url(entry)
        if u.startswith('/'):
            u = WEB_BASE + u
        slug = _video_slug_from_url(u)
        if slug:
            groups.setdefault(slug, []).append((entry, u))

    verified = []
    for slug, rows in groups.items():
        rep, rep_url = rows[0]
        meta = extract_series_meta(rep)
        parent_se = _text(meta.get('series_id')).upper()
        if not re.fullmatch(r'SE\d{8,}', parent_se or '', re.I):
            parent_se, _ = _parent_series_from_video_page(rep_url)
        if parent_se != current_se:
            continue

        raw_sn = _text(_first_value(rep, (
            'tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber'
        )))
        try:
            sn = int(raw_sn) if raw_sn else 0
        except Exception:
            sn = 0
        if not sn:
            sn = _season_num_from_slug(slug)
        verified.append({'slug': slug, 'season': sn, 'rows': rows})

    # If only one branch is verified, preserve the add-on's normal season logic.
    if len(verified) < 2:
        return 0, len(verified)

    # Assign stable season numbers to branches that do not expose one.  The
    # generic/original branch becomes season 1; remaining unknown branches are
    # numbered after known seasons.
    used = {g['season'] for g in verified if g['season']}
    for g in verified:
        if not g['season']:
            if 1 not in used:
                g['season'] = 1
                used.add(1)
            else:
                n = 1
                while n in used:
                    n += 1
                g['season'] = n
                used.add(n)

    flat = []
    flat_seen = set()
    for g in verified:
        sn = g['season'] or 0
        for entry, _ in g['rows']:
            cid = extract_content_id(entry)
            key = cid or entry_key(entry)
            if not key or key in flat_seen:
                continue
            flat_seen.add(key)
            epn = _episode_num_from_entry(entry)
            flat.append((sn, epn, item_title(entry), entry, cid))

    flat.sort(key=lambda x: (x[0] or 999, x[1] or 999, _search_norm(x[2] or '')))
    count = 0
    for sn, epn, base_title, entry, cid in flat:
        if not cid:
            continue
        prefix = ''
        if sn and epn:
            prefix = '{}x{:02d} - '.format(sn, epn)
        elif sn:
            prefix = 'Évad {} - '.format(sn)
        add_playable(prefix + base_title, 'play_v2', {'content_id': cid},
                     best_art(entry), item_plot(entry), meta=_entry_episode_meta(entry))
        count += 1

    if count:
        log('MEDDIAG flattened-series title={} parent={} branches={} episodes={}'.format(
            title, current_se, len(verified), count), xbmc.LOGWARNING)
    return count, len(verified)

def _discover_seasons(title, current_url=''):
    """Discover real season branches for one series.

    First prefer structured season metadata. If Mediaset does not expose that,
    group episode search hits by their public /video/<slug>/ branch and verify
    that each branch points back to the same SE parent series. This handles the
    current Viola layout without merging separately-published shows merely by title.
    """
    family = _series_family_title(title)
    fam_norm = _search_norm(family)
    found = {}
    current_se_match = re.search(r'(SE\d{8,})', current_url or '', re.I)
    current_se = current_se_match.group(1).upper() if current_se_match else ''
    log('MEDDIAG discover title={} family={} current_url={} current_se={}'.format(
        title, family, current_url, current_se), xbmc.LOGWARNING)

    def season_row(entry, et, u, art=''):
        meta = extract_series_meta(entry) if isinstance(entry, dict) else {
            'series_id': '', 'brand_id': '', 'season_id': '', 'subbrand_id': ''
        }
        season_num = 0
        if isinstance(entry, dict):
            raw_num = _text(_first_value(entry, (
                'tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber'
            )))
            try:
                season_num = int(raw_num) if raw_num else 0
            except Exception:
                season_num = 0
        if not season_num:
            season_num = _season_number(et)
        slug = _video_slug_from_url(u)
        if not season_num:
            season_num = _season_num_from_slug(slug)
        st_url = re.search(r'(ST\d{8,})', u or '', re.I)
        se_url = re.search(r'(SE\d{8,})', u or '', re.I)
        key = (meta.get('subbrand_id') or meta.get('season_id') or
               (st_url.group(1).upper() if st_url else '') or
               ('slug:' + slug if slug else '') or
               ('{}|{}'.format((meta.get('series_id') or (se_url.group(1).upper() if se_url else '')), season_num)
                if season_num else '') or (u or et))
        return {
            'key': key,
            'title': et,
            'url': u,
            'art': art,
            'season_num': season_num,
            'series_id': meta.get('series_id', ''),
            'brand_id': meta.get('brand_id', ''),
            'season_id': meta.get('season_id', ''),
            'subbrand_id': meta.get('subbrand_id', ''),
            'video_slug': slug,
        }

    # Structured season cards first.
    try:
        auth = anonymous_v2()
        data, _ = reco_request(code='searchStagioni', query=family, page=1, hits=100, auth=auth)
        items, _ = flatten_reco(data)
        for entry in items:
            et = item_title(entry)
            en = _search_norm(_series_family_title(et))
            if not en or not fam_norm or not (en == fam_norm or en.startswith(fam_norm) or fam_norm.startswith(en)):
                continue
            u = entry_page_url(entry)
            if u.startswith('/'):
                u = WEB_BASE + u
            if not u:
                continue
            row = season_row(entry, et, u, best_art(entry))
            found[row['key']] = row
    except Exception as exc:
        log('season discovery v2 failed: {}'.format(exc), xbmc.LOGWARNING)

    # Crucial fallback: group actual episode hits by /video/<slug>/ and then
    # verify their "Vai alla serie" parent.  Two slugs are one show's seasons
    # only when their parent SE equals the series currently being opened.
    slug_groups = {}
    try:
        items = _episode_search_items(family, max_pages=4, hits=100)
        for entry in items:
            if not _entry_matches_query(entry, family):
                continue
            brand_title = _text(_first_value(entry, (
                'mediasetprogram$brandTitle', 'brandTitle', 'seriesTitle',
                'programTitle', 'showTitle'
            ))) or family
            bn = _search_norm(_series_family_title(brand_title))
            if bn and fam_norm and not (bn == fam_norm or bn.startswith(fam_norm) or fam_norm.startswith(bn)):
                continue
            u = entry_page_url(entry)
            if u.startswith('/'):
                u = WEB_BASE + u
            slug = _video_slug_from_url(u)
            if not slug:
                continue
            slug_groups.setdefault(slug, []).append(entry)

        verified = []
        for slug, group in slug_groups.items():
            rep = group[0]
            rep_url = entry_page_url(rep)
            if rep_url.startswith('/'):
                rep_url = WEB_BASE + rep_url
            meta = extract_series_meta(rep)
            parent_se = _text(meta.get('series_id')).upper()
            parent_url = ''
            if not re.fullmatch(r'SE\d{8,}', parent_se or '', re.I):
                parent_se, parent_url = _parent_series_from_video_page(rep_url)
            if current_se and parent_se and parent_se != current_se:
                log('MEDDIAG reject slug={} parent_se={} current_se={}'.format(slug, parent_se, current_se), xbmc.LOGWARNING)
                continue
            if current_se and not parent_se:
                # Unknown parent: do not merge a title-only hit into a known SE.
                continue

            raw_num = _text(_first_value(rep, (
                'tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber'
            )))
            try:
                sn = int(raw_num) if raw_num else 0
            except Exception:
                sn = 0
            if not sn:
                sn = _season_num_from_slug(slug)
            # A generic slug under the current parent is the original/first season.
            if not sn and current_se:
                sn = 1
            verified.append((sn, slug, rep, rep_url, parent_se, parent_url))
            log('MEDDIAG slug-season slug={} season={} parent_se={} hits={}'.format(
                slug, sn, parent_se, len(group)), xbmc.LOGWARNING)

        # If multiple verified branches point to the same SE, they are the real seasons.
        if len(verified) > 1:
            rows = []
            used_nums = set()
            # Stable ordering: known season numbers, then slug.
            verified.sort(key=lambda x: ((x[0] or 999), x[1]))
            next_num = 1
            for sn, slug, rep, rep_url, parent_se, parent_url in verified:
                if not sn or sn in used_nums:
                    while next_num in used_nums:
                        next_num += 1
                    sn = next_num
                used_nums.add(sn)
                rows.append({
                    'key': 'slug:' + slug,
                    'title': '{} {}'.format(family, sn),
                    'url': rep_url,
                    'art': best_art(rep),
                    'season_num': sn,
                    'series_id': parent_se or current_se,
                    'brand_id': '',
                    'season_id': '',
                    'subbrand_id': '',
                    'video_slug': slug,
                    'query': family,
                })
            return rows
    except Exception as exc:
        log('season discovery slug grouping failed: {}'.format(exc), xbmc.LOGWARNING)

    # Keep the older metadata-based episode discovery as a secondary fallback.
    try:
        for entry in _episode_search_items(family, max_pages=2, hits=100):
            if not _entry_matches_query(entry, family):
                continue
            brand_title = _text(_first_value(entry, (
                'mediasetprogram$brandTitle', 'brandTitle', 'seriesTitle',
                'programTitle', 'showTitle'
            ))) or family
            bn = _search_norm(_series_family_title(brand_title))
            if bn and fam_norm and not (bn == fam_norm or bn.startswith(fam_norm) or fam_norm.startswith(bn)):
                continue
            u = entry_page_url(entry)
            if u.startswith('/'):
                u = WEB_BASE + u
            row = season_row(entry, brand_title, u, best_art(entry))
            if not (row.get('season_num') or row.get('season_id') or row.get('subbrand_id')):
                continue
            found[row['key']] = row
    except Exception as exc:
        log('season discovery episode-search failed: {}'.format(exc), xbmc.LOGWARNING)

    for url in WEB_SEARCH_PAGES:
        try:
            for et, u, art in _extract_series_links(_web_html(url, timeout=10)):
                en = _search_norm(_series_family_title(et))
                if not en or not fam_norm or not (en == fam_norm or en.startswith(fam_norm) or fam_norm.startswith(en)):
                    continue
                row = season_row({}, et, u, art)
                found.setdefault(row['key'], row)
        except Exception:
            pass

    if current_url:
        same_series = False
        for row in found.values():
            row_se = _text(row.get('series_id')).upper()
            if not row_se:
                m = re.search(r'(SE\d{8,})', row.get('url') or '', re.I)
                row_se = m.group(1).upper() if m else ''
            if current_se and row_se == current_se:
                same_series = True
                break
        if not same_series:
            row = season_row({}, title, current_url, '')
            if not row.get('season_num'):
                row['season_num'] = 1
            found.setdefault(row['key'], row)

    rows = list(found.values())
    rows.sort(key=lambda r: ((r.get('season_num') or 999), _search_norm(r.get('title') or '')))
    return rows


def _add_discovered_season_folders(rows, parent_title=''):
    """Render discovered seasons using the most specific identifier available."""
    count = 0
    for idx, row in enumerate(rows, 1):
        sn = row.get('season_num') or 0
        label = 'Évad {}'.format(sn) if sn else ''
        if not label:
            raw = _clean_label(row.get('title') or '')
            label = raw if raw and len(rows) == 1 else 'Évad {}'.format(idx)
        art = row.get('art') or ''
        sb = row.get('subbrand_id') or ''
        bid = row.get('brand_id') or ''
        sid = row.get('season_id') or ''
        surl = row.get('url') or ''
        series_id = row.get('series_id') or ''
        video_slug = row.get('video_slug') or ''
        query = row.get('query') or _series_family_title(parent_title)
        if video_slug:
            add_folder(label, 'episodes_search_slug', {
                'query': query,
                'video_slug': video_slug,
                'title': parent_title,
            }, art)
            count += 1
        elif sb:
            add_folder(label, 'episodes_subbrand', {'brand_id': bid, 'subbrand_id': sb, 'title': parent_title}, art)
            count += 1
        elif surl:
            add_folder(label, 'web_series_open', {'web_url': surl, 'title': parent_title or row.get('title', ''), 'direct': '1'}, art)
            count += 1
        elif sid:
            add_folder(label, 'series_season_fallback', {'series_id': series_id, 'season_id': sid, 'title': parent_title}, art)
            count += 1
    return count


def _extract_series_links(html_text):
    text = _html_norm(html_text)
    patterns = [
        r'href\s*=\s*["\'](?P<u>/(?:serie-tv|fiction|programmi-tv)/[^"\'<>\s]+_SE\d{8,}[^"\'<>\s]*)["\']',
        r'["\'](?:url|pageUrl|videoPageUrl)["\']\s*:\s*["\'](?P<u>/(?:serie-tv|fiction|programmi-tv)/[^"\'<>\s]+_SE\d{8,}[^"\'<>\s]*)["\']',
        r'(?P<u>https://mediasetinfinity\.mediaset\.it/(?:serie-tv|fiction|programmi-tv)/[^"\'<>\s]+_SE\d{8,}[^"\'<>\s]*)',
    ]
    out = []
    seen = set()
    for pat in patterns:
        for m in re.finditer(pat, text, re.I):
            u = m.group('u').replace('&amp;', '&')
            if u.startswith('/'):
                u = WEB_BASE + u
            u = u.rstrip('\\,;)]}')
            sid = re.search(r'_SE(\d{8,})', u, re.I)
            key = sid.group(1) if sid else u
            if key in seen:
                continue
            seen.add(key)
            out.append((_context_label(text, m.start(), u), u, _context_art(text, m.start())))
    return out

def _extract_video_links(html_text):
    text = _html_norm(html_text)
    out = []
    seen = set()
    pats = [
        r'href\s*=\s*["\'](?P<u>/video/[^"\'<>\s]+_(?P<cid>F[A-Z0-9]{10,30})[^"\'<>\s]*)["\']',
        r'(?P<u>https://mediasetinfinity\.mediaset\.it/video/[^"\'<>\s]+_(?P<cid>F[A-Z0-9]{10,30})[^"\'<>\s]*)',
        r'["\'](?:url|videoPageUrl)["\']\s*:\s*["\'](?P<u>/video/[^"\'<>\s]+_(?P<cid>F[A-Z0-9]{10,30})[^"\'<>\s]*)["\']',
    ]
    for pat in pats:
        for m in re.finditer(pat, text, re.I):
            cid = m.group('cid')
            if cid in seen:
                continue
            seen.add(cid)
            u = m.group('u')
            if u.startswith('/'):
                u = WEB_BASE + u
            out.append((_context_label(text, m.start(), u), cid, u))
    return out


def web_series_list(url, query=''):
    try:
        html_text = _web_html(url)
        rows = _extract_series_links(html_text)
        if query:
            q = query.casefold()
            rows = [(t,u,a) for t,u,a in rows if q in t.casefold() or q in u.casefold()]
        if not rows:
            raise RuntimeError('A Mediaset weboldalán nem találtam sorozatlinket ezen az oldalon.')
        if 'tutte-le-fiction' in url and not query:
            # a weboldal csak az első 24 címet adja; a teljes lista a katalógusból jön
            add_folder('[B]Összes sorozat együtt (teljes lista)[/B]', 'az_series_list', {'letter': '*', 'page': '1'})
        for title, surl, art in rows:
            add_folder(title, 'web_series_open', {'web_url': surl, 'title': title}, art)
        end_dir('tvshows')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Sorozatlista: ' + str(e), 9000)
        end_dir(ok=False)




# ---------------------------------------------------------------------------
# Dynamic series-family episode discovery (Piers.18)
#
# Mediaset does not expose seasons consistently.  Some later seasons live under
# separate /video/<slug>/ branches although their public pages still point back
# to the same SE parent.  The helpers below build a *combined* episode manifest
# from several current catalogue signals.  searchClip is used only to discover
# season branches/IDs; clips themselves are never inserted into the episode
# list.  A small verified static manifest may seed known problematic titles,
# while dynamic discovery can append future seasons without an add-on update.
# ---------------------------------------------------------------------------

_SEASON_ORDINALS = {
    2: 'seconda stagione', 3: 'terza stagione', 4: 'quarta stagione',
    5: 'quinta stagione', 6: 'sesta stagione', 7: 'settima stagione',
    8: 'ottava stagione', 9: 'nona stagione', 10: 'decima stagione',
}


def _current_se_id(value):
    m = re.search(r'(SE\d{8,})', value or '', re.I)
    return m.group(1).upper() if m else ''


def _season_num_from_entry(entry, page_url=''):
    raw = _text(_first_value(entry, (
        'tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber',
        'season', 'seasonNum', 'mediasettvseason$displaySeason'
    ))) if isinstance(entry, dict) else ''
    m = re.search(r'\d{1,2}', raw or '')
    if m:
        try:
            return int(m.group(0))
        except Exception:
            pass
    title = item_title(entry) if isinstance(entry, dict) else ''
    n = _season_number(title)
    if n:
        return n
    return _season_num_from_slug(_video_slug_from_url(page_url))


def _entry_duration_seconds(entry):
    if not isinstance(entry, dict):
        return 0
    val = _first_value(entry, (
        'duration', 'mediasetprogram$duration', 'media$duration',
        'plprogram$duration', 'length', 'runtime'
    ))
    if val in (None, ''):
        return 0
    text = _text(val).strip()
    # HH:MM:SS / MM:SS
    if ':' in text:
        try:
            parts = [float(x) for x in text.split(':')]
            total = 0.0
            for x in parts:
                total = total * 60 + x
            return int(total)
        except Exception:
            return 0
    try:
        num = float(text)
        # Some feeds expose milliseconds.
        if num > 100000:
            num /= 1000.0
        return int(num)
    except Exception:
        return 0


def _episode_like(entry=None, label='', source=''):
    """Conservative full-episode filter; never promote obvious clips/news."""
    title = _clean_label(label or (item_title(entry) if isinstance(entry, dict) else ''))
    low = _search_norm(title)
    bad = (
        'clip', 'promo', 'trailer', 'backstage', 'intervista', 'anticipazion',
        'riassunto', 'reazion', 'scena', 'momento', 'quando va in onda',
        'calendario', 'curiosita', 'cast', 'news'
    )
    if any(x in low for x in bad):
        return False
    if source == 'searchEpisodi':
        return True
    if isinstance(entry, dict):
        if _episode_num_from_entry(entry):
            return True
        typ = _deep_text(_first_value(entry, (
            'contentType', 'type', 'mediasetprogram$contentType',
            'mediasetprogram$programType', 'programType'
        ))).lower()
        if 'episode' in typ or 'episod' in typ or 'puntata' in typ:
            return True
        if _entry_duration_seconds(entry) >= 20 * 60:
            return True
    return bool(re.search(r'\b(puntata|episodio)\b', title, re.I))


def _family_matches_entry(entry, family):
    if not isinstance(entry, dict):
        return False
    fn = _search_norm(_series_family_title(family))
    if not fn:
        return False
    fields = (
        'mediasetprogram$brandTitle', 'brandTitle', 'seriesTitle',
        'programTitle', 'showTitle', 'title', 'description'
    )
    vals = []
    for key in fields:
        v = _text(_first_value(entry, (key,)))
        if v:
            vals.append(v)
    if not vals:
        return False
    for value in vals:
        vn = _search_norm(_series_family_title(value))
        if vn and (vn == fn or vn.startswith(fn) or fn.startswith(vn) or fn in vn):
            return True
    return False


def _same_series_article_links(html_text, current_se, limit=24):
    """Find public news/article pages attached to the exact SE parent."""
    text = _html_norm(html_text)
    if not current_se:
        return []
    out, seen = [], set()
    pats = [
        r'href\s*=\s*["\'](?P<u>/news/[^"\'<>\s]+_' + re.escape(current_se) + r'_[^"\'<>\s]+)["\']',
        r'(?P<u>https://mediasetinfinity\.mediaset\.it/news/[^"\'<>\s]+_' + re.escape(current_se) + r'_[^"\'<>\s]+)',
        r'["\'](?:url|pageUrl)["\']\s*:\s*["\'](?P<u>/news/[^"\']+_' + re.escape(current_se) + r'_[^"\']+)["\']',
    ]
    for pat in pats:
        for m in re.finditer(pat, text, re.I):
            u = m.group('u').replace('&amp;', '&').rstrip('\\,;)]}')
            if u.startswith('/'):
                u = WEB_BASE + u
            if u in seen:
                continue
            seen.add(u)
            out.append(u)
            if len(out) >= limit:
                return out
    return out


def _dynamic_series_manifest(title, current_url='', page_html=''):
    """Discover full episodes belonging to one exact SE parent.

    Returns (episodes, evidence), where episodes is a list of dicts and evidence
    records verified branches/subbrands.  This deliberately uses several
    independent signals because Mediaset season metadata is inconsistent.
    """
    family = _series_family_title(title)
    current_se = _current_se_id(current_url)
    if not family or not current_se:
        return [], {'branches': set(), 'subbrands': set(), 'sources': set()}

    episodes = {}
    accepted_entries = []
    pending_by_slug = {}
    branch_seasons = {}
    subbrands = set()
    brands = set()
    sources = set()

    def add_episode(cid, ep_title='', season=0, episode=0, art='', plot='', url='', source=''):
        cid = _text(cid).strip()
        if not cid:
            return
        low = cid.lower()
        row = episodes.get(low) or {
            'content_id': cid, 'title': _clean_label(ep_title) or 'Epizód',
            'season': int(season or 0), 'episode': int(episode or 0),
            'art': art or '', 'plot': plot or '', 'url': url or '', 'source': source or ''
        }
        # Enrich a previously weaker observation instead of replacing it.
        if not row.get('season') and season:
            row['season'] = int(season)
        if not row.get('episode') and episode:
            row['episode'] = int(episode)
        if (not row.get('title') or row.get('title') == 'Epizód') and ep_title:
            row['title'] = _clean_label(ep_title)
        if not row.get('art') and art:
            row['art'] = art
        if not row.get('plot') and plot:
            row['plot'] = plot
        if not row.get('url') and url:
            row['url'] = url
        episodes[low] = row
        if source:
            sources.add(source)

    def accept_entry(entry, source):
        if not isinstance(entry, dict) or not _family_matches_entry(entry, family):
            return False
        meta = extract_series_meta(entry)
        sid = _current_se_id(meta.get('series_id') or '')
        u = entry_page_url(entry)
        if u.startswith('/'):
            u = WEB_BASE + u
        direct = bool(sid == current_se or _current_se_id(u) == current_se)
        slug = _video_slug_from_url(u)
        if not direct and slug:
            pending_by_slug.setdefault(slug, []).append((entry, source, u))
            return False
        if not direct:
            return False
        accepted_entries.append((entry, source, u))
        return True

    # 1) Current series page: keep only obvious full-episode video links.  This
    # is cheap and normally captures the original/first season.
    if page_html:
        for label, cid, u in _extract_video_links(page_html):
            if not _episode_like(label=label, source='page'):
                continue
            slug = _video_slug_from_url(u)
            sn = _season_num_from_slug(slug) or 1
            if slug:
                branch_seasons.setdefault(slug, sn)
            add_episode(cid, label, sn, 0, url=u, source='series-page')

    # 2) Search all three current v2 indexes. searchClip contributes identifiers
    # and branch discovery only; it never contributes playable clip rows.
    auth = None
    try:
        auth = anonymous_v2()
    except Exception as exc:
        log('dynamic manifest v2 login failed: {}'.format(exc), xbmc.LOGWARNING)

    # Keep network work bounded. For a seeded problem title (such as Viola)
    # probe only the next two possible seasons beyond the verified seed. For
    # ordinary titles probe seasons 2-4; the unqualified family query often
    # returns additional indexed seasons by itself.
    seed_rows = (globals().get('SPECIAL_SERIES_EPISODE_MANIFESTS', {}) or {}).get(current_se) or []
    if seed_rows:
        known_max = max([int(r[0]) for r in seed_rows if r and r[0]] or [1])
        probe_nums = [known_max + 1, known_max + 2]
    else:
        probe_nums = [2, 3, 4]
    queries = [family]
    for n in probe_nums:
        queries.append('{} {}'.format(family, _SEASON_ORDINALS.get(n, 'stagione {}'.format(n))))

    if auth:
        seen_search = set()
        for q in queries:
            for code in ('searchStagioni', 'searchEpisodi', 'searchClip'):
                try:
                    data, _ = reco_request(code=code, query=q, page=1, hits=100, auth=auth)
                    items, _ = flatten_reco(data)
                except Exception as exc:
                    log('dynamic manifest {} [{}] failed: {}'.format(code, q, exc), xbmc.LOGWARNING)
                    continue
                for entry in items:
                    k = '{}|{}'.format(code, entry_key(entry))
                    if k in seen_search:
                        continue
                    seen_search.add(k)
                    accept_entry(entry, code)

    # 3) Verify title-matched /video/<slug>/ groups against their public parent
    # series. One request per slug is enough, so generic search results cannot be
    # merged merely because their titles happen to look similar.
    for slug, rows in list(pending_by_slug.items())[:24]:
        rep_entry, _, rep_url = rows[0]
        try:
            parent_se, _ = _parent_series_from_video_page(rep_url)
        except Exception:
            parent_se = ''
        if parent_se != current_se:
            continue
        for entry, source, u in rows:
            accepted_entries.append((entry, source, u))

    # Extract identifiers and direct episode results from verified search rows.
    for entry, source, u in accepted_entries:
        meta = extract_series_meta(entry)
        sb = _text(meta.get('subbrand_id')).strip()
        bid = _text(meta.get('brand_id')).strip()
        if sb:
            subbrands.add(sb)
        if bid:
            brands.add(bid)
        slug = _video_slug_from_url(u)
        sn = _season_num_from_entry(entry, u)
        if slug:
            branch_seasons.setdefault(slug, sn or _season_num_from_slug(slug) or 0)
        if source == 'searchEpisodi' and _episode_like(entry=entry, source=source):
            add_episode(extract_content_id(entry), item_title(entry), sn,
                        _episode_num_from_entry(entry), best_art(entry), item_plot(entry), u, source)

    # 4) Brand -> subBrand discovery.  This is particularly useful when a clip
    # search sees a later season but searchEpisodi does not expose its episodes.
    for bid in list(brands)[:12]:
        try:
            rows = _feed_entries(BRANDS_FEED, {
                'byCustomValue': '{brandId}{' + bid + '}',
                'sort': 'mediasetprogram$order', 'range': '1-200'
            })
            for row in rows:
                sb = _text(_first_value(row, (
                    'mediasetprogram$subBrandId', 'subBrandId', 'id_subbrand'
                ))).strip()
                if sb:
                    subbrands.add(sb)
        except Exception as exc:
            log('dynamic brand {} failed: {}'.format(bid, exc), xbmc.LOGWARNING)

    # Public series HTML can also expose section IDs. Do not trust them by
    # themselves: the feed rows still have to match the current series family.
    if page_html:
        subbrands.update(re.findall(r'\bsb(\d{6,12})\b', _html_norm(page_html), re.I))

    # 5) Fetch official programme rows for every discovered subBrand.  Keep only
    # episode-like entries whose brand/program metadata still matches the family.
    for sb in list(subbrands)[:30]:
        try:
            rows = _feed_entries(PROGRAMS_V2, {
                'byCustomValue': '{subBrandId}{' + sb + '}',
                'sort': ':publishInfo_lastPublished|desc,tvSeasonEpisodeNumber|asc',
                'range': '1-1000'
            })
        except Exception as exc:
            log('dynamic subBrand {} failed: {}'.format(sb, exc), xbmc.LOGWARNING)
            continue
        for entry in rows:
            if not isinstance(entry, dict) or not _family_matches_entry(entry, family):
                continue
            u = entry_page_url(entry)
            if u.startswith('/'):
                u = WEB_BASE + u
            if not _episode_like(entry=entry, source='feed'):
                continue
            sn = _season_num_from_entry(entry, u)
            slug = _video_slug_from_url(u)
            if not sn and slug:
                sn = branch_seasons.get(slug) or _season_num_from_slug(slug)
            if slug:
                branch_seasons.setdefault(slug, sn or 0)
            add_episode(extract_content_id(entry), item_title(entry), sn,
                        _episode_num_from_entry(entry), best_art(entry), item_plot(entry), u,
                        'subbrand-feed')

    # 6) Same-SE public articles are a final catalogue fallback. Mediaset often
    # publishes "... puntata in streaming" pages for a later season even when
    # the main series page still lists only season 1.  Only obvious full-episode
    # video links are considered; news clips/recaps are excluded by _episode_like.
    if page_html:
        for article_url in _same_series_article_links(page_html, current_se, limit=20):
            try:
                article_html = _web_html(article_url, timeout=10)
            except Exception:
                continue
            for label, cid, u in _extract_video_links(article_html):
                if not _episode_like(label=label, source='article'):
                    continue
                slug = _video_slug_from_url(u)
                sn = _season_num_from_slug(slug)
                # If a video URL does not expose an explicit season slug, verify
                # its parent before accepting it into the exact-SE family.
                if not sn:
                    try:
                        parent_se, _ = _parent_series_from_video_page(u)
                    except Exception:
                        parent_se = ''
                    if parent_se != current_se:
                        continue
                    sn = 1
                if slug:
                    branch_seasons.setdefault(slug, sn)
                add_episode(cid, label, sn, 0, url=u, source='same-se-article')

    evidence = {
        'branches': set(k for k in branch_seasons if k),
        'subbrands': set(subbrands),
        'sources': set(sources),
    }
    rows = list(episodes.values())
    log('DYNAMIC_MANIFEST series={} family={} episodes={} branches={} subbrands={} sources={}'.format(
        current_se, family, len(rows), len(evidence['branches']), len(evidence['subbrands']),
        ','.join(sorted(evidence['sources']))), xbmc.LOGWARNING)
    return rows, evidence

# Known Mediaset catalogue exceptions whose public season metadata is incomplete.
# Playback still uses the add-on's normal official v2 entitlement path; this table
# only supplies stable, public Mediaset content IDs for navigation.
SPECIAL_SERIES_EPISODE_MANIFESTS = {
    'SE000000001800': [
        (1, 1, 'Prima puntata',   'F311391401000101'),
        (1, 2, 'Seconda puntata', 'F311391401000201'),
        (1, 3, 'Terza puntata',   'F311391401000301'),
        (1, 4, 'Quarta puntata',  'F311391401000401'),
        (1, 5, 'Quinta puntata',  'F311391401000501'),
        (1, 6, 'Sesta puntata',   'F311391401000601'),
        (2, 1, 'Prima puntata',   'F312839901000101'),
        (2, 2, 'Seconda puntata', 'F312839901000201'),
        (2, 3, 'Terza puntata',   'F312839901000301'),
        (2, 4, 'Quarta puntata',  'F312839901000401'),
        (2, 5, 'Quinta puntata',  'F312839901000501'),
        (2, 6, 'Sesta puntata',   'F312839901000601'),
    ],
}


def _series_family_episode_list(web_url, title='', page_html=''):
    """Render a flattened multi-season list when there is reliable evidence.

    Known static manifests are *seeds*, not closed lists: dynamic discovery is
    merged on top, so a future season can appear without changing the add-on.
    For titles without a static seed, flattening is used only when at least two
    verified season/branch signals are present; ordinary single-season shows
    keep the normal Mediaset hierarchy.
    """
    current_se = _current_se_id(web_url)
    static_rows = SPECIAL_SERIES_EPISODE_MANIFESTS.get(current_se) or []

    try:
        dynamic_rows, evidence = _dynamic_series_manifest(title, web_url, page_html)
    except Exception as exc:
        log('dynamic series manifest failed {}: {}'.format(current_se, exc), xbmc.LOGWARNING)
        dynamic_rows, evidence = [], {'branches': set(), 'subbrands': set(), 'sources': set()}

    merged = {}
    # Static seed first: this preserves the exact working Piers.17 Viola list.
    for season, episode, ep_title, cid in static_rows:
        merged[cid.lower()] = {
            'content_id': cid, 'title': ep_title, 'season': season, 'episode': episode,
            'art': '', 'plot': '', 'source': 'static-seed'
        }

    # Dynamic rows enrich existing IDs and append genuinely new episodes/seasons.
    for row in dynamic_rows:
        cid = _text(row.get('content_id')).strip()
        if not cid:
            continue
        key = cid.lower()
        if key in merged:
            old = merged[key]
            for field in ('art', 'plot'):
                if not old.get(field) and row.get(field):
                    old[field] = row.get(field)
            if not old.get('season') and row.get('season'):
                old['season'] = row.get('season')
            if not old.get('episode') and row.get('episode'):
                old['episode'] = row.get('episode')
            continue
        merged[key] = row

    # Without a known seed, only take over the UI when discovery clearly found
    # more than one season/branch. This prevents regressions for normal shows.
    if not static_rows:
        seasons = {int(r.get('season') or 0) for r in merged.values() if int(r.get('season') or 0) > 0}
        branch_count = len(evidence.get('branches') or [])
        if len(seasons) < 2 and branch_count < 2:
            return 0

    if not merged:
        return 0

    rows = list(merged.values())
    rows.sort(key=lambda r: (
        int(r.get('season') or 999), int(r.get('episode') or 999),
        _search_norm(r.get('title') or ''), _text(r.get('content_id'))
    ))

    count = 0
    for row in rows:
        sn = int(row.get('season') or 0)
        epn = int(row.get('episode') or 0)
        base = _clean_label(row.get('title') or '') or 'Epizód'
        if sn and epn:
            label = '{}x{:02d} - {}'.format(sn, epn, base)
        elif sn:
            label = 'Évad {} - {}'.format(sn, base)
        else:
            label = base
        rmeta = {}
        if title:
            rmeta['tvshowtitle'] = _series_family_title(title) or title
        if sn:
            rmeta['season'] = sn
        if epn:
            rmeta['episode'] = epn
            rmeta['mediatype'] = 'episode'
        add_playable(label, 'play_v2', {'content_id': row['content_id']},
                     row.get('art') or '', row.get('plot') or '', meta=rmeta)
        count += 1

    log('SERIES_FAMILY_MANIFEST series={} title={} static={} dynamic={} total={}'.format(
        current_se, title, len(static_rows), len(dynamic_rows), count), xbmc.LOGWARNING)
    return count

ALL_SERIES_V2 = ('https://feed.entertainment.tv.theplatform.eu/f/PR1GhC/'
                 'mediaset-prod-all-series-v2')
FULL_EPISODE_MARKS = ('puntate intere', 'episodi interi', 'puntate', 'episodi')


def _official_seasons(series_candidates):
    for cand in series_candidates[:4]:
        if not re.match(r'SE\d{8,}$', cand or '', re.I):
            continue
        try:
            entries = _feed_entries(ALL_SERIES_V2, {'byGuid': cand.upper(), 'range': '1-2'})
        except Exception as exc:
            log('series v2 lookup failed {}: {}'.format(cand, exc), xbmc.LOGWARNING)
            continue
        for e in entries:
            rows = []
            for ss in e.get('seriesTvSeasons') or []:
                sid = _text(ss.get('id'))
                if sid:
                    rows.append((int(ss.get('tvSeasonNumber') or 0), sid, _text(ss.get('title'))))
            if rows:
                rows.sort(key=lambda r: (r[0] or 999, r[2]))
                return rows, _text(e.get('title'))
    return [], ''


def _official_season_folders(series_candidates, title=''):
    rows, show = _official_seasons(series_candidates)
    if not rows:
        return 0
    show = show or title
    if len(rows) == 1:
        return 0          # egy évad: marad a megszokott lista
    for sn, sid, stitle in rows:
        add_folder('Évad {}'.format(sn) if sn else (stitle or 'Évad'), 'season_v2',
                   {'season_id': sid, 'title': show})
    return len(rows)


def _is_full_episode(entry):
    desc = _text(_first_value(entry, ('mediasetprogram$subBrandDescription', 'subBrandDescription'))).lower()
    if desc:
        return any(m == desc or desc.startswith(m) for m in FULL_EPISODE_MARKS)
    return _text(entry.get('programType')).lower() == 'episode' and \
        _text(_first_value(entry, ('tvSeasonEpisodeNumber',))).isdigit()


def season_v2(season_id, title='', extras=False):
    try:
        entries = _feed_entries(PROGRAMS_V2, {'byTvSeasonId': season_id, 'range': '1-500'})
        full = [e for e in entries if isinstance(e, dict) and _is_full_episode(e)]
        rest = [e for e in entries if isinstance(e, dict) and not _is_full_episode(e)]
        if extras:
            pick = rest
        else:
            pick = full or rest
        def epkey(e):
            n = _text(_first_value(e, ('tvSeasonEpisodeNumber',)))
            return (int(n) if n.isdigit() else 999, item_title(e).lower())
        count = _add_episode_entries(sorted(pick, key=epkey))
        if not extras and full and rest:
            add_folder('Klipek és extrák', 'season_v2', {'season_id': season_id, 'title': title, 'extras': '1'})
            count += 1
        if not count:
            raise RuntimeError('Ehhez az évadhoz nem érkezett lejátszható rész.')
        end_dir('episodes')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Évad megnyitása: ' + str(e), 9000)
        end_dir(ok=False)


def web_series_open(web_url, title='', direct=False):
    try:
        if web_url.startswith('/'):
            web_url = WEB_BASE + web_url
        html_text = _web_html(web_url)
        normalized = _html_norm(html_text)
        log('MEDDIAG open title={} url={} html_len={}'.format(title, web_url, len(html_text)), xbmc.LOGWARNING)

        # Piers.18: build a flattened multi-season family list first when we have
        # reliable evidence. Known static rows are only seeds; dynamic discovery
        # may append later seasons (e.g. a future Viola season 3) automatically.
        if not direct:
            family_count = _series_family_episode_list(web_url, title, normalized)
            if family_count:
                end_dir('episodes')
                return

        # Prefer the official series -> seasons feed. This is the crucial
        # distinction between an actual season relationship and two similarly
        # named but separately published series. A shared SE/seriesId therefore
        # becomes one folder with several seasons (e.g. Viola come il mare),
        # while a separately published title remains separate.
        if not direct:
            series_candidates = []
            m = re.search(r'_(SE\d{8,})', web_url, re.I)
            if m:
                series_candidates.extend(_series_id_candidates(m.group(1)))
            for pat in (
                r'["\'](?:seriesId|id_series_se|mediasetprogram\$seriesId)["\']\s*[:=]\s*["\']([^"\']+)',
                r'\\?"(?:seriesId|id_series_se|mediasetprogram\$seriesId)\\?"\s*:\s*\\?"([^"\\]+)'
            ):
                for sid in re.findall(pat, normalized, re.I):
                    for candidate in _series_id_candidates(sid):
                        if candidate not in series_candidates:
                            series_candidates.append(candidate)
            log('MEDDIAG series_candidates={}'.format(series_candidates[:8]), xbmc.LOGWARNING)

            # Piers.23: the official series record lists its real seasons
            # (seriesTvSeasons). One folder per season with the full episodes,
            # clips/extras in a separate folder inside the season.
            if _official_season_folders(series_candidates, title):
                end_dir('seasons')
                return

            # Mediaset can hide later seasons behind separate /video/<slug>/
            # branches while keeping one SE parent.  When that happens, show
            # all verified episodes in one list instead of unreliable season
            # folders.  This is intentionally attempted before the broken
            # classic seasons feed.
            flat_count, flat_branches = _flatten_same_parent_series_episodes(title, web_url)
            if flat_count and flat_branches > 1:
                end_dir('episodes')
                return

            feed_rows = []
            feed_seen = set()
            for series_id in series_candidates[:8]:
                season_entries = _season_entries_for_series(series_id)
                log('MEDDIAG series_id={} feed_count={}'.format(series_id, len(season_entries)), xbmc.LOGWARNING)
                for entry in season_entries:
                    meta = extract_series_meta(entry)
                    key = (meta.get('subbrand_id') or meta.get('season_id') or
                           entry_key(entry))
                    if key and key not in feed_seen:
                        feed_seen.add(key)
                        feed_rows.append(entry)

            if len(feed_rows) > 1:
                if _add_season_folders(feed_rows, title, series_id=(series_candidates[0] if series_candidates else '')):
                    end_dir('seasons')
                    return

            # Crucial: run discovery also when the classic seasons feed returned
            # ZERO rows (the current backend returns HTTP 400 for Viola).  The
            # previous code ran this only for exactly one row and therefore never
            # reached the v2 search that can reveal separately-published seasons.
            discovered = _discover_seasons(title, web_url)
            log('MEDDIAG discovered_seasons={}'.format([
                (r.get('title'), r.get('season_num'), r.get('season_id'), r.get('subbrand_id'), r.get('url'))
                for r in discovered
            ]), xbmc.LOGWARNING)
            if len(discovered) > 1:
                if _add_discovered_season_folders(discovered, title):
                    end_dir('seasons')
                    return

            if len(feed_rows) == 1:
                entry = feed_rows[0]
                sb = _text(_first_value(entry, ('mediasetprogram$subBrandId', 'subBrandId', 'id_subbrand')))
                b = _text(_first_value(entry, ('mediasettvseason$brandId', 'mediasetprogram$brandId', 'brandId', 'id_brand')))
                if sb:
                    return episodes_subbrand(b, sb, title)

        # Current public pages expose one or more subBrand ids. The v2
        # ThePlatform feed gives the cleanest episode list and metadata.
        sb_ids = list(dict.fromkeys(re.findall(r'\bsb(\d{6,12})\b', normalized, re.I)))
        log('MEDDIAG page subbrand_ids={}'.format(sb_ids[:20]), xbmc.LOGWARNING)
        successful = []
        for sb in sb_ids[:20]:
            try:
                entries = _feed_entries(PROGRAMS_V2, {
                    'byCustomValue': '{subBrandId}{' + sb + '}',
                    'sort': ':publishInfo_lastPublished|desc,tvSeasonEpisodeNumber|asc',
                    'range': '1-1000'
                })
                if entries:
                    successful.append((sb, entries))
            except Exception as exc:
                log('subBrand {} failed: {}'.format(sb, exc), xbmc.LOGWARNING)

        if successful:
            if len(successful) == 1:
                count = _add_episode_entries(successful[0][1])
                if count:
                    end_dir('episodes')
                    return
            successful.sort(key=lambda x: 0 if (x[1] and _is_full_episode(x[1][0])) else 1)
            for idx, (sb, entries) in enumerate(successful, 1):
                label = 'Évad / rész {}'.format(idx)
                if entries:
                    btitle = _text(_first_value(entries[0], ('mediasetprogram$brandTitle', 'brandTitle')))
                    season = _text(_first_value(entries[0], ('tvSeasonNumber', 'mediasetprogram$seasonNumber', 'seasonNumber')))
                    desc = _text(_first_value(entries[0], ('mediasetprogram$subBrandDescription', 'subBrandDescription')))
                    if season:
                        label = 'Évad {}'.format(season)
                    elif btitle:
                        label = btitle
                    if desc:
                        label = '{} – {}'.format(label, desc)
                add_folder(label, 'episodes_subbrand', {'subbrand_id': sb, 'title': title})
            end_dir('seasons')
            return

        vids = _extract_video_links(html_text)
        if vids:
            for vtitle, cid, vurl in vids:
                add_playable(vtitle, 'play_v2', {'content_id': cid}, plot='Mediaset Infinity')
            end_dir('episodes')
            return

        raise RuntimeError('A sorozat oldala betöltődött, de sem évadfeedet, sem subBrandId-t, sem videólinket nem találtam.')
    except Exception as e:
        log(traceback.format_exc(), xbmc.LOGERROR)
        notify('Sorozat megnyitása: ' + str(e), 10000)
        end_dir(ok=False)

def _search_norm(value):
    import unicodedata
    value = (value or '').casefold()
    value = unicodedata.normalize('NFKD', value)
    value = ''.join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r'[^a-z0-9]+', ' ', value)
    return re.sub(r'\s+', ' ', value).strip()


def _search_match(query, *values):
    q = _search_norm(query)
    if not q:
        return True
    hay = _search_norm(' '.join(v or '' for v in values))
    if q in hay:
        return True
    tokens = [x for x in q.split() if len(x) > 1]
    return bool(tokens) and all(tok in hay for tok in tokens)


def _entry_matches_query(entry, query):
    return _search_match(query, item_title(entry), entry_page_url(entry), _deep_text(entry))


def web_catalog_search(query):
    # Search the broad current catalogue pages rather than only the few folders
    # visible in the menu. This also covers titles that are not currently featured.
    found = []
    seen = set()
    sources = list(WEB_SEARCH_PAGES)
    for _, url in WEB_SERIES_PAGES:
        if url not in sources:
            sources.append(url)
    for url in sources:
        try:
            rows = _extract_series_links(_web_html(url, timeout=12))
        except Exception as exc:
            log('Web search source failed {}: {}'.format(url, exc), xbmc.LOGWARNING)
            continue
        for title, surl, art in rows:
            if not _search_match(query, title, surl):
                continue
            m = re.search(r'_SE(\d{8,})', surl, re.I)
            key = m.group(1) if m else surl
            if key in seen:
                continue
            seen.add(key)
            # Exact/prefix matches first, then looser token matches.
            nt = _search_norm(title)
            nq = _search_norm(query)
            rank = 0 if nt == nq else (1 if nt.startswith(nq) else (2 if nq in nt else 3))
            found.append((rank, title, surl, art))
    for _, title, surl, art in sorted(found, key=lambda x: (x[0], _search_norm(x[1]))):
        add_folder(title, 'web_series_open', {'web_url': surl, 'title': title}, art)
    return len(found)


def root():
    add_folder('Legfrissebb videók', 'latest_v2')
    for label, code in VOD_SECTIONS[:2]:
        add_folder(label, 'reco_v2', {'code': code, 'page': '1'})
    add_folder('Sorozatok / fiction', 'fiction_menu')
    add_folder('Sorozat keresése', 'search_prompt', {'mode': 'series'})
    add_folder('Fiction – teljes katalógus (A–Z)', 'az_series_list', {'page': '1'})
    add_folder('Keresés', 'search_menu')
    for label, code in VOD_SECTIONS[2:]:
        add_folder(label, 'reco_v2', {'code': code, 'page': '1'})
    add_folder('VOD diagnosztika', 'vod_diagnostic')
    add_folder('Élő csatornák – később javítjuk', 'live_deferred')
    end_dir()


def fiction_menu():
    # Use current public Mediaset catalogue pages as the primary series index.
    # This avoids stale reco category codes while keeping official v2 playback.
    for label, url in WEB_SERIES_PAGES:
        if label == 'Minden sorozat':
            add_folder(label + ' (A–Z)', 'az_series_list', {'page': '1'})
        elif label == 'Összes fiction':
            add_folder(label, 'web_series_list', {'web_url': url})
            add_folder('Összes sorozat együtt (teljes lista)', 'az_series_list', {'letter': '*', 'page': '1'})
        else:
            add_folder(label, 'web_series_list', {'web_url': url})
    add_folder('Sorozat keresése', 'search_prompt', {'mode': 'series'})
    end_dir('tvshows')


def series_open(title='', shortid='', page_url='', content_id='', series_id='', brand_id='', season_id='', subbrand_id=''):
    # Current reco cards often already contain the canonical public series URL.
    if page_url:
        try:
            return web_series_open(page_url, title)
        except Exception:
            pass
    # Important fix: a failing seasons feed must not prevent the older, reliable
    # brandId -> subBrandId route from being tried.
    if subbrand_id:
        try:
            return episodes_subbrand(brand_id, subbrand_id, title)
        except Exception:
            pass
    if brand_id:
        try:
            count = _open_brand_sections(brand_id, title)
            if count:
                end_dir('seasons')
                return
        except Exception as exc:
            log('brand fallback failed: {}'.format(exc), xbmc.LOGWARNING)
    if series_id:
        try:
            count = _open_seasons(series_id, brand_id, title)
            if count:
                end_dir('seasons')
                return
        except Exception as exc:
            log('season fallback failed: {}'.format(exc), xbmc.LOGWARNING)
    return _legacy_series_open(title, shortid, page_url, content_id, series_id, brand_id, season_id, subbrand_id)


def search_results(query, mode='all', as_series_fallback=False):
    if mode == 'series' and not as_series_fallback:
        seen = set()
        count = 0
        # The v2 search endpoint sometimes returns generic recommendations even
        # when the query was ignored. Only accept entries whose actual metadata
        # contains the user's search terms.
        try:
            auth = anonymous_v2()
            data, _ = reco_request(code='searchStagioni', query=query, page=1, hits=100, auth=auth)
            items, _ = flatten_reco(data)
            for entry in items:
                if not _entry_matches_query(entry, query):
                    continue
                title = item_title(entry)
                page = entry_page_url(entry)
                key = entry_key(entry)
                if key in seen:
                    continue
                seen.add(key)
                if page:
                    if page.startswith('/'):
                        page = WEB_BASE + page
                    add_folder(title, 'web_series_open', {'web_url': page, 'title': title}, best_art(entry))
                else:
                    add_series_card(entry)
                count += 1
        except Exception as exc:
            log('v2 series search failed: {}'.format(exc), xbmc.LOGWARNING)

        # Always supplement with the current public catalogue. This is important
        # for older series not present in the recommendation index.
        try:
            found = []
            sources = list(WEB_SEARCH_PAGES)
            for _, url in WEB_SERIES_PAGES:
                if url not in sources:
                    sources.append(url)
            for url in sources:
                try:
                    rows = _extract_series_links(_web_html(url, timeout=12))
                except Exception as exc:
                    log('Web search source failed {}: {}'.format(url, exc), xbmc.LOGWARNING)
                    continue
                for title, surl, art in rows:
                    if not _search_match(query, title, surl):
                        continue
                    m = re.search(r'_SE(\d{8,})', surl, re.I)
                    key = m.group(1) if m else surl
                    if key in seen:
                        continue
                    seen.add(key)
                    nt = _search_norm(title); nq = _search_norm(query)
                    rank = 0 if nt == nq else (1 if nt.startswith(nq) else (2 if nq in nt else 3))
                    found.append((rank, title, surl, art))
            for _, title, surl, art in sorted(found, key=lambda x: (x[0], _search_norm(x[1]))):
                add_folder(title, 'web_series_open', {'web_url': surl, 'title': title}, art)
                count += 1
        except Exception as exc:
            log('web catalog search failed: {}'.format(exc), xbmc.LOGWARNING)

        if count:
            end_dir('tvshows')
            return
        notify('Nincs sorozattalálat erre: ' + query, 7000)
        end_dir(ok=False)
        return
    return _legacy_search_results(query, mode, as_series_fallback)

def dispatch():
    action = PARAMS.get('action', '')
    if not action:
        return root()
    if action == 'latest_v2':
        return latest_v2()
    if action == 'reco_v2':
        return reco_v2(PARAMS.get('code', ''), int(PARAMS.get('page', '1')), PARAMS.get('query', ''))
    if action == 'reco_shortid':
        return reco_shortid(PARAMS.get('shortid', ''), int(PARAMS.get('page', '1')))
    if action == 'fiction_menu':
        return fiction_menu()
    if action == 'az_series_list':
        return az_series_list(int(PARAMS.get('page', '1')), PARAMS.get('letter', ''))
    if action == 'web_series_list':
        return web_series_list(PARAMS.get('web_url', ''), PARAMS.get('query', ''))
    if action == 'web_series_open':
        return web_series_open(PARAMS.get('web_url', ''), PARAMS.get('title', ''), PARAMS.get('direct', '') == '1')
    if action == 'fiction_list':
        return fiction_list(PARAMS.get('code', 'stagioniFictionSerieTvSezione'), int(PARAMS.get('page', '1')))
    if action == 'fiction_italian':
        return fiction_italian()
    if action == 'series_open':
        return series_open(PARAMS.get('title', ''), PARAMS.get('shortid', ''), PARAMS.get('page_url', ''), PARAMS.get('content_id', ''), PARAMS.get('series_id', ''), PARAMS.get('brand_id', ''), PARAMS.get('season_id', ''), PARAMS.get('subbrand_id', ''))
    if action == 'episodes_subbrand':
        return episodes_subbrand(PARAMS.get('brand_id', ''), PARAMS.get('subbrand_id', ''), PARAMS.get('title', ''))
    if action == 'season_v2':
        return season_v2(PARAMS.get('season_id', ''), PARAMS.get('title', ''), PARAMS.get('extras', '') == '1')
    if action == 'episodes_search_slug':
        return episodes_search_slug(PARAMS.get('query', ''), PARAMS.get('video_slug', ''), PARAMS.get('title', ''))
    if action == 'brand_sections':
        return brand_sections(PARAMS.get('brand_id', ''), PARAMS.get('title', ''))
    if action == 'series_season_fallback':
        return series_season_fallback(PARAMS.get('series_id', ''), PARAMS.get('season_id', ''), PARAMS.get('title', ''))
    if action == 'search_menu':
        return search_menu()
    if action == 'search_prompt':
        return search_prompt(PARAMS.get('mode', 'all'))
    if action == 'search_results':            # közvetlen keresés (pl. a Híradók kiegészítőből)
        return search_results(PARAMS.get('q', ''), PARAMS.get('mode', 'all'))
    if action == 'play_v2':
        return play_v2(PARAMS.get('content_id', ''), PARAMS.get('show', ''),
                       PARAMS.get('sn', ''), PARAMS.get('ep', ''))
    if action == 'vod_diagnostic':
        return vod_diagnostic()
    if action == 'clear_cache':
        n = 0
        for name in os.listdir(_cache_dir() or '.') if _cache_dir() else []:
            try:
                os.remove(os.path.join(_cache_dir(), name))
                n += 1
            except Exception:
                pass
        return notify('Gyorsítótár törölve ({} fájl)'.format(n), 3000)
    if action == 'live_deferred':
        return live_deferred()
    return root()


if __name__ == '__main__':
    # Automatikus VPN-váltás (VPN-váltó / OpenVPN); a beállításokban kikapcsolható
    try:
        import vpnvalto
    except ImportError:
        vpnvalto = None
    if vpnvalto is None or vpnvalto.kiegeszito_indul('IT'):
        dispatch()
