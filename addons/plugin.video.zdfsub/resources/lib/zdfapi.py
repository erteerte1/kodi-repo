# -*- coding: utf-8 -*-
"""Client for the current ZDF Mediathek (zdf.de, Next.js + GraphQL), as observed on 2026-11-21.

Browsing / search  -> persisted GraphQL queries the website itself uses (web token from zdf.de HTML)
Series pages       -> server-rendered zdf.de page (Next.js flight data), ?staffel=<season number>
Playback           -> VideoByCanonical + PTMD (same approach as yt-dlp), captions from PTMD
"""
import json
import os
import re
import time
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

WEB = 'https://www.zdf.de'
API = 'https://api.zdf.de'
FUTURA = 'https://zdf-prod-futura.zdf.de/mediathekV2'
PLAYER_ID = 'ngplayer_2_5'          # what the zdf.de web player uses (Nov 2026)
APP_PLAYER_ID = 'android_native_6'  # fallback with the mobile-app token
PTMD_ACCEPT = 'application/vnd.de.zdf.v1.0+json'
WEB_APP_ID = 'ffw-mt-web-a3a2c9ed'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'

# Persisted queries used by www.zdf.de (captured 2026-11-21)
SHA = {
    'getSearchResults': '5f8ae3abb4189c371a3297f8e669c755d08e35b491ebe37bf9e6e34a742518d9',
    'specialPageByCanonical': '84ce16e8cc60004fa7755d1decded796de67a00e6166d9d3b9054cba719217c7',
    'getMetaCollectionContent': 'a206bf4f228635c4fe564b4665d8b22f63e00e5dc056cf1a5ea2dff8cf7d4548',
    'seasonByCanonical': '729eaf9b7dc4d3b4540366dec086729b56b467fd45a4ff900a260d739004ba11',
}

VIDEO_QUERY = '''
query VideoByCanonical($canonical: String!) {
  videoByCanonical(canonical: $canonical) {
    canonical title leadParagraph editorialDate
    teaser { description image { list } }
    episodeInfo { episodeNumber seasonNumber }
    smartCollection { canonical title }
    currentMedia {
      nodes {
        ptmdTemplate
        ... on VodMedia { duration aspectRatio vodMediaType label }
        ... on LiveMedia { liveMediaType label }
        id
      }
    }
  }
}'''

# Categories as listed on https://www.zdf.de/kategorien
SECTIONS = [('Serien', 'serien'), ('Filme', 'filme'), ('Dokus', 'dokus'), ('Reportagen', 'reportagen'),
            ('Magazine', 'magazine'), ('Shows', 'shows'), ('Kultur', 'kultur')]
GENRES = [('Abenteuer', 'abenteuer'), ('Action', 'action'), ('Animation', 'animation'),
          ('Architektur', 'architektur'), ('Bildung', 'bildung'), ('Comedy', 'comedy'),
          ('Coming-of-Age', 'coming-of-age'), ('Drama', 'drama'), ('Ernährung', 'ernaehrung'),
          ('Fantasy', 'fantasy'), ('Geschichte', 'geschichte'), ('Gesellschaft', 'gesellschaft'),
          ('Gesundheit', 'gesundheit'), ('Gottesdienste', 'gottesdienste'), ('Horror', 'horror'),
          ('Kochen', 'kochen'), ('Komödie', 'komoedie'), ('Konzerte', 'konzerte'), ('Krimi', 'krimi'),
          ('Märchen', 'maerchen'), ('Medical Fiction', 'medical-fiction'), ('Musik', 'musik'),
          ('Mystery', 'mystery'), ('Natur', 'natur'), ('Politik', 'politik'), ('Portraits', 'portraits'),
          ('Ratgeber', 'ratgeber'), ('Reise', 'reise'), ('Romance', 'romance'), ('Royals', 'royals'),
          ('Satire', 'satire'), ('Science Fiction', 'sciene-fiction'), ('Stars', 'stars'), ('Talk', 'talk'),
          ('Thriller', 'thriller'), ('True Crime', 'true-crime'), ('Umwelt', 'umwelt'),
          ('Wirtschaft', 'wirtschaft'), ('Wissen', 'wissen')]
CHANNELS = [('ZDFneo', 'zdfneo'), ('ZDFinfo', 'zdfinfo'), ('ZDFtivi', 'zdftivi'), ('3sat', '3sat'),
            ('phoenix', 'phoenix'), ('ARTE', 'arte'), ('KiKA', 'kika'), ('funk', 'funk'), ('ARD', 'ard')]
KNOWN_META_IDS = {'serien': 'pub-form-10010', 'filme': 'pub-form-10004', 'dokus': 'pub-form-10003',
                  'krimi': 'genre-10028', 'zdfneo': 'content-owner-detail-zdfneo', 'arte': 'content-owner-arte'}


class ZDFError(Exception):
    pass


def log(msg):
    try:
        import xbmc
        xbmc.log('[plugin.video.zdfsub] %s' % msg, xbmc.LOGINFO)
    except ImportError:
        print(msg)


def http(url, headers=None, data=None, raw=False, timeout=25):
    h = {'User-Agent': UA, 'Accept-Language': 'de-DE,de;q=0.9'}
    h.update(headers or {})
    log('%s %s' % ('POST' if data else 'GET', url[:220]))
    with urlopen(Request(url, data=data, headers=h), timeout=timeout) as r:
        body = r.read()
        final = r.geturl()
    if raw:
        return body, final
    return json.loads(body.decode('utf-8'))


def dig(obj, *path, default=None):
    for p in path:
        if isinstance(obj, dict):
            obj = obj.get(p)
        elif isinstance(obj, list) and isinstance(p, int) and -len(obj) <= p < len(obj):
            obj = obj[p]
        else:
            return default
        if obj is None:
            return default
    return obj


def walk(o):
    """Yield every dict inside a JSON structure."""
    stack = [o]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            yield x
            stack.extend(reversed(list(x.values())))
        elif isinstance(x, list):
            stack.extend(reversed(x))


def canonical_from_url(url):
    last = urlparse(url).path.rstrip('/').split('/')[-1]
    return re.sub(r'\.html$', '', last)


# ------------------------------------------------------------------ images
_PREF = ('dim1280X720', 'dim768X432', 'dim1920X1080', 'original', 'dim384X216')


def pick_image(*candidates):
    for c in candidates:
        if not isinstance(c, dict):
            continue
        lay = c.get('layouts') or c.get('list') or c
        if not isinstance(lay, dict):
            continue
        for k in _PREF:
            if isinstance(lay.get(k), str):
                return lay[k]
        best, best_w = None, -1
        for k, v in lay.items():
            m = re.search(r'(\d+)[xX]', str(k))
            if isinstance(v, str) and v.startswith('http'):
                w = int(m.group(1)) if m else 0
                if w > best_w:
                    best, best_w = v, w
        if best:
            return best
    return None


def node_image(n):
    t = n.get('teaser') or {}
    return pick_image(t.get('imageWithoutLogo'), t.get('image'), n.get('imageWithoutLogo'), n.get('image'),
                      dig(n, 'video', 'teaser', 'imageWithoutLogo'))


# ------------------------------------------------------------------ Next.js flight data
_SCRIPT_RE = re.compile(r'<script>self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)</script>')


def parse_flight(html):
    parts = []
    for m in _SCRIPT_RE.finditer(html):
        try:
            parts.append(json.loads(m.group(1)))
        except ValueError:
            pass
    fl = ''.join(parts).encode('utf-8')
    out, pos, n = [], 0, len(fl)
    head_re = re.compile(rb'([0-9a-f]*):T([0-9a-f]+),')
    line_re = re.compile(rb'([0-9a-f]*):(.*)$', re.S)
    while pos < n:
        m = head_re.match(fl, pos, min(n, pos + 40))
        if m:
            start = m.end()
            size = int(m.group(2), 16)
            chunk = fl[start:start + size]
            pos = start + size
        else:
            nl = fl.find(b'\n', pos)
            nl = n if nl < 0 else nl
            mm = line_re.match(fl[pos:nl])
            pos = nl + 1
            if not mm:
                continue
            chunk = mm.group(2)
        if chunk[:1] in (b'{', b'['):
            try:
                out.append(json.loads(chunk.decode('utf-8')))
            except ValueError:
                pass
    return out


# ------------------------------------------------------------------ item conversion
def video_item(v, series=None):
    media = dig(v, 'currentMedia', 'nodes', default=[]) or []
    geo = next((m.get('geoLocation') for m in media if isinstance(m, dict) and m.get('geoLocation')), None)
    dur = next((m.get('duration') for m in media if isinstance(m, dict) and m.get('duration')), None)
    ei = v.get('episodeInfo') or {}
    return {
        'kind': 'video',
        'canonical': v.get('canonical'),
        'title': dig(v, 'teaser', 'title') or v.get('title') or v.get('canonical'),
        'plot': dig(v, 'teaser', 'description') or v.get('leadParagraph') or '',
        'image': node_image(v),
        'series': series or dig(v, 'smartCollection', 'title') or '',
        'season': ei.get('seasonNumber'),
        'episode': ei.get('episodeNumber'),
        'date': (v.get('editorialDate') or '')[:10],
        'duration': int(dur) if isinstance(dur, (int, float)) else None,
        'geo': geo,
        'ut': dig(v, 'streamingOptions', 'ut'),
        'fsk_blocked': dig(v, 'availability', 'fskBlocked'),
    }


def node_to_item(n):
    """GraphQL node (Video / *SmartCollection) -> list item dict, or None."""
    tn = n.get('__typename') or ''
    if not n.get('canonical') or 'MetaCollection' in tn:
        return None
    if tn == 'Video' or (n.get('currentMedia') and not n.get('collectionType')):
        return video_item(n)
    ctype = n.get('collectionType') or ''
    title = n.get('title') or dig(n, 'teaser', 'title') or n['canonical']
    if ctype == 'MOVIE' and dig(n, 'video', 'canonical'):
        it = video_item(n['video'])
        it.update({'title': title, 'image': node_image(n) or it['image'],
                   'plot': dig(n, 'teaser', 'description') or n.get('infoText') or it['plot'],
                   'ut': dig(n, 'streamingOptions', 'ut'), 'series': ''})
        return it
    if 'SmartCollection' in tn or ctype:
        return {
            'kind': 'collection',
            'canonical': n['canonical'],
            'title': title,
            'plot': dig(n, 'teaser', 'description') or n.get('infoText') or '',
            'image': node_image(n),
            'ctype': ctype,
            'seasons': n.get('countSeasons'),
            'episodes': n.get('countEpisodes'),
            'ut': dig(n, 'streamingOptions', 'ut'),
        }
    return None


def dedupe(items):
    seen, out = set(), []
    for it in items:
        if it and it['canonical'] not in seen:
            seen.add(it['canonical'])
            out.append(it)
    return out


# ------------------------------------------------------------------ client
class ZDF(object):
    def __init__(self, cache_dir):
        self.cache_dir = cache_dir

    # ---- small file cache
    def _cache(self, name, default=None):
        try:
            with open(os.path.join(self.cache_dir, name), encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return default

    def _store(self, name, data):
        try:
            with open(os.path.join(self.cache_dir, name), 'w', encoding='utf-8') as f:
                json.dump(data, f)
        except Exception as e:
            log('cache write failed: %s' % e)

    # ---- tokens
    def _web_tokens(self, force=False):
        c = self._cache('webtoken.json', {})
        if not force and c.get('token') and c.get('video') and c.get('ts', 0) > time.time() - 3 * 3600:
            return c
        body, _ = http(WEB + '/', raw=True)
        html = body.decode('utf-8', 'replace').replace('\\"', '"')
        def grab(key):
            m = re.search(r'"%s"\s*:\s*\{\s*"apiToken"\s*:\s*"([^"\\]+)"' % key, html)
            return m.group(1) if m else None
        c = {'token': grab('appToken'), 'video': grab('videoToken'), 'ts': time.time()}
        if not c['token'] and not c['video']:
            raise ZDFError('Nem találom a ZDF kulcsait a zdf.de oldalon.')
        self._store('webtoken.json', c)
        return c

    def web_token(self, force=False):
        c = self._web_tokens(force)
        return c.get('token') or c.get('video')

    def video_token(self, force=False):
        c = self._web_tokens(force)
        return c.get('video') or c.get('token')

    def app_token(self):
        c = self._cache('token.json', {})
        if int(c.get('expires') or 0) < time.time() + 60:
            c = http(FUTURA + '/token')
            self._store('token.json', c)
        return '%s %s' % (c.get('type', 'Bearer'), c['token'])

    # ---- GraphQL
    def persisted(self, op, variables, retry=True):
        qs = urlencode({'operationName': op, 'variables': json.dumps(variables, separators=(',', ':')),
                        'extensions': json.dumps({'persistedQuery': {'version': 1, 'sha256Hash': SHA[op]}},
                                                 separators=(',', ':'))})
        headers = {'Api-Auth': 'Bearer ' + self.web_token(), 'zdf-app-id': WEB_APP_ID,
                   'Accept': 'application/graphql-response+json,application/json;q=0.9',
                   'Content-Type': 'application/json', 'Origin': WEB, 'Referer': WEB + '/'}
        try:
            d = http(API + '/graphql?' + qs, headers=headers)
        except Exception as e:
            if retry and ('401' in str(e) or '403' in str(e)):
                self.web_token(force=True)
                return self.persisted(op, variables, retry=False)
            raise
        if d.get('errors') and not d.get('data'):
            msg = '; '.join(str(x.get('message')) for x in d['errors'])
            raise ZDFError('ZDF GraphQL hiba (%s): %s' % (op, msg))
        return d

    # ---- search
    def search(self, query, cursor=None):
        items = []
        if not cursor:
            try:
                d = self.persisted('getSearchResults', {'query': query, 'mode': 'TOP_RESULTS',
                                                        'group': 'gruppe-a', 'first': 6, 'after': None})
                items += [node_to_item(r.get('item') or {}) for r in dig(d, 'data', 'searchDocuments', 'results', default=[])]
            except Exception as e:
                log('top results failed: %s' % e)
        d = self.persisted('getSearchResults', {'query': query, 'mode': 'ALL_RESULTS_EXCLUDING_TOP_RESULTS',
                                                'group': 'gruppe-a', 'first': 24, 'after': cursor})
        sd = dig(d, 'data', 'searchDocuments', default={})
        items += [node_to_item(r.get('item') or {}) for r in sd.get('results') or []]
        pi = sd.get('pageInfo') or {}
        return dedupe(items), (pi.get('endCursor') if pi.get('hasNextPage') else None)

    # ---- A-Z
    AZ_FALLBACK = [(c, i) for i, c in enumerate('ABCDEFGH')] + [
        ('I', 10), ('J', 11), ('K', 12), ('L', 13), ('M', 14), ('N', 15), ('O', 16), ('P', 17), ('Q', 18),
        ('R', 19), ('S', 20), ('T', 21), ('U', 22), ('V', 23), ('W', 24), ('X', 25), ('Y', 28), ('Z', 31),
        ('0 - 9', 32)]

    def _az(self, tab_index, cursor=None):
        return self.persisted('specialPageByCanonical', {
            'staticGridClusterPageSize': 6, 'staticGridClusterOffset': 0, 'skipHorizontalClusterItems': False,
            'canonical': 'sendungen-100', 'endCursor': cursor, 'tabIndex': int(tab_index),
            'itemsFilter': {'teaserUsageNotIn': ['TIVI_HBBTV_ONLY']}})

    def az_letters(self):
        try:
            d = self._az(0)
            tabs = dig(d, 'data', 'specialPageByCanonical', 'tabs', 'nodes', default=[]) or []
            letters = [(t['title'], t['index']) for t in tabs if t.get('title') is not None]
            if letters:
                return letters
        except Exception as e:
            log('A-Z tabs failed: %s' % e)
        return self.AZ_FALLBACK

    def az_items(self, tab_index, cursor=None):
        d = self._az(tab_index, cursor)
        content = dig(d, 'data', 'specialPageByCanonical', 'content', default={}) or {}
        pi = content.get('pageInfo') or {}
        return (dedupe(node_to_item(n) for n in content.get('nodes') or []),
                pi.get('endCursor') if pi.get('hasNextPage') else None)

    # ---- categories / channels (MetaCollections)
    def meta_id(self, slug):
        cache = self._cache('metaids.json', {})
        mid = cache.get(slug) or KNOWN_META_IDS.get(slug)
        if mid:
            return mid
        body, _ = http('%s/%s' % (WEB, slug), raw=True)
        m = re.search(r'metaCollectionId\\*"\s*:\s*\\*"([^"\\]+)', body.decode('utf-8', 'replace'))
        if not m:
            raise ZDFError('Ehhez a kategóriához nem találok listát: %s' % slug)
        cache[slug] = m.group(1)
        self._store('metaids.json', cache)
        return m.group(1)

    def category_items(self, slug, cursor=None):
        d = self.persisted('getMetaCollectionContent', {
            'collectionId': self.meta_id(slug),
            'input': {'appId': 'zdf-web-a3a2c9ed', 'pagination': {'first': 48, 'after': cursor},
                      'user': {'abGroup': 'gruppe-a', 'userSegment': 'segment_v3_0'}, 'tabId': None}})
        mc = dig(d, 'data', 'metaCollectionContent', default={}) or {}
        nodes = mc.get('smartCollections') or mc.get('nodes') or []
        pi = mc.get('pageInfo') or {}
        return (dedupe(node_to_item(n) for n in nodes),
                pi.get('endCursor') if pi.get('hasNextPage') else None)

    # ---- one series / collection page (server-rendered)
    def collection_page(self, canonical, season_number=None):
        url = '%s/x/%s' % (WEB, quote(canonical))
        if season_number is not None:
            url += '?staffel=%s' % season_number
        body, final = http(url, raw=True)
        data = parse_flight(body.decode('utf-8', 'replace'))

        meta, seasons, episodes, page = None, [], [], None
        loose_videos = []
        for o in walk(data):
            tn = o.get('__typename') or ''
            if 'SmartCollection' in tn and o.get('title') and (
                    meta is None or (o.get('canonical') == canonical and meta.get('canonical') != canonical)):
                meta = o
            nodes = dig(o, 'seasons', 'nodes')
            if isinstance(nodes, list) and nodes:
                if any(isinstance(s, dict) and s.get('episodes') for s in nodes):
                    for s in nodes:
                        eps = dig(s, 'episodes', 'nodes', default=[]) or []
                        if len(eps) > len(episodes):
                            episodes = [video_item(e) for e in eps if e.get('canonical')]
                            pi = dig(s, 'episodes', 'pageInfo', default={}) or {}
                            page = {'season_id': s.get('id'), 'number': s.get('number'),
                                    'cursor': pi.get('endCursor') if pi.get('hasNextPage') else None}
                elif not seasons:
                    seasons = [{'id': s.get('id'), 'number': s.get('number'), 'title': s.get('title'),
                                'count': s.get('countEpisodes')} for s in nodes if isinstance(s, dict)]
            if tn == 'Video' and o.get('canonical') and any(
                    isinstance(m, dict) and m.get('ptmdTemplate') for m in dig(o, 'currentMedia', 'nodes', default=[]) or []):
                loose_videos.append(video_item(o))

        title = (meta or {}).get('title') or canonical
        for e in episodes:
            e['series'] = e['series'] or title
        return {
            'canonical': canonical,
            'title': title,
            'plot': (meta or {}).get('infoText') or dig(meta or {}, 'teaser', 'description') or '',
            'image': node_image(meta or {}),
            'ctype': (meta or {}).get('collectionType'),
            'seasons': seasons,
            'episodes': episodes,
            'page': page,
            'videos': dedupe(loose_videos),
            'url': final,
        }

    def more_episodes(self, canonical, season_id, cursor, direction='ASC'):
        d = self.persisted('seasonByCanonical', {
            'seasonIndex': 0, 'episodesPageSize': 24, 'canonical': canonical,
            'seasonFilterBy': {'availableStreamTypesIn': ['VOD'], 'idIn': [season_id]},
            'episodesSortBy': {'field': 'EPISODE_NUMBER', 'direction': direction},
            'episodesFilterBy': {'availableStreamTypeIn': ['VOD']}, 'episodesAfter': cursor})
        eps, nxt = [], None
        for s in dig(d, 'data', 'smartCollectionByCanonical', 'seasons', 'nodes', default=[]) or []:
            eps += [video_item(e) for e in dig(s, 'episodes', 'nodes', default=[]) or [] if e.get('canonical')]
            pi = dig(s, 'episodes', 'pageInfo', default={}) or {}
            nxt = pi.get('endCursor') if pi.get('hasNextPage') else nxt
        return eps, nxt

    def resolve_url(self, url):
        try:
            _, final = http(url, raw=True)
            url = final or url
        except Exception as e:
            log('redirect check failed: %s' % e)
        return canonical_from_url(url), url

    # ---- playback
    def video(self, canonical):
        body = json.dumps({'operationName': 'VideoByCanonical', 'query': VIDEO_QUERY,
                           'variables': {'canonical': canonical}}).encode()
        v = None
        for name, auth in (('video', lambda: 'Bearer ' + self.video_token()),
                           ('video-fresh', lambda: 'Bearer ' + self.video_token(force=True)),
                           ('app', self.app_token)):
            try:
                h = {'Api-Auth': auth(), 'Content-Type': 'application/json'}
                if name == 'app':
                    h['Apollo-Require-Preflight'] = 'true'
                v = dig(http(API + '/graphql', headers=h, data=body), 'data', 'videoByCanonical')
                if v:
                    break
            except Exception as e:
                log('VideoByCanonical (%s token) failed: %s' % (name, e))
        if not v:
            return self._video_fallback(canonical)
        ptmd = []
        for node in dig(v, 'currentMedia', 'nodes', default=[]) or []:
            tpl = node.get('ptmdTemplate')
            if tpl:
                url = tpl.replace('{playerId}', PLAYER_ID)
                ptmd.append({'url': API + url if url.startswith('/') else url,
                             'template': API + tpl if tpl.startswith('/') else tpl,
                             'type': node.get('vodMediaType') or node.get('liveMediaType') or ''})
        return {
            'canonical': canonical,
            'title': v.get('title') or canonical,
            'plot': v.get('leadParagraph') or dig(v, 'teaser', 'description') or '',
            'image': pick_image(dig(v, 'teaser', 'image')),
            'series': dig(v, 'smartCollection', 'title') or '',
            'season': dig(v, 'episodeInfo', 'seasonNumber'),
            'episode': dig(v, 'episodeInfo', 'episodeNumber'),
            'ptmd': ptmd,
            'captions': [],
        }

    def _video_fallback(self, canonical):
        d = http(FUTURA + '/document/' + quote(canonical))
        doc = d.get('document') or {}
        url = doc.get('streamApiUrlAndroid') or dig(doc, 'streams', 0, 'streamApiUrlAndroid')
        if not url:
            raise ZDFError('Nem található lejátszható videó: %s' % canonical)
        return {'canonical': canonical, 'title': doc.get('titel') or canonical,
                'plot': doc.get('beschreibung') or '', 'image': None, 'series': '',
                'season': None, 'episode': None, 'ptmd': [{'url': url, 'type': ''}],
                'captions': doc.get('captions') or []}

    def ptmd(self, url, template=None):
        """Web-player style first (videoToken + ngplayer_2_5), then the mobile-app style."""
        attempts = [(url, lambda: 'Bearer ' + self.video_token()),
                    (url, lambda: 'Bearer ' + self.video_token(force=True))]
        if template:
            attempts.append((template.replace('{playerId}', APP_PLAYER_ID), self.app_token))
        last = None
        for u, auth in attempts:
            try:
                return http(u, headers={'Api-Auth': auth(), 'Accept': PTMD_ACCEPT})
            except Exception as e:
                last = e
                log('PTMD %s failed: %s' % (u, e))
        raise last


def pick_stream(ptmd_list, mode='mp4', audio_lang='deu', audio_desc=False):
    """Return (url, kind, captions). mode: 'mp4' or 'hls' (falls back to the other one)."""
    candidates, captions = [], []
    for p in ptmd_list:
        data = p['data']
        dgs = p.get('type') == 'DGS'
        captions += data.get('captions') or []
        for fm in [f for pl in data.get('priorityList') or [] for f in pl.get('formitaeten') or []]:
            for q in fm.get('qualities') or []:
                height = int(q.get('highestVerticalResolution') or 0)
                for t in dig(q, 'audio', 'tracks', default=[]) or []:
                    uri = t.get('uri')
                    if not uri:
                        continue
                    mime = (fm.get('mimeType') or '').lower()
                    if '.m3u8' in uri or 'mpegurl' in mime:
                        kind = 'hls'
                    elif '.webm' in uri or 'webm' in mime:
                        kind = 'webm'
                    elif '.mp4' in uri or 'mp4' in mime:
                        kind = 'mp4'
                    else:
                        continue
                    cls = (t.get('class') or '').lower()
                    lang = (t.get('language') or '').lower()
                    if 'nrodlzdf' in uri:
                        score_host = -5   # Kodi 22 / Android curl: "SSL connect error(35)" on this CDN
                    else:
                        score_host = 0
                    score = score_host + (100 if not dgs else 0) + (50 if (cls == 'ad') == audio_desc else 0) \
                        + (20 if lang.startswith(audio_lang[:2].lower()) else 0) + (10 if cls in ('main', 'ad') else 0)
                    candidates.append((score, height, kind, uri))
    if not candidates:
        raise ZDFError('A videóhoz nem jött stream. Lehet, hogy csak Németországból nézhető, '
                       'vagy FSK-korlátozás miatt csak este 22 után.')
    want = 'hls' if mode in (1, 'hls') else 'mp4'
    pool = [c for c in candidates if c[2] == want] or [c for c in candidates if c[2] != 'webm'] or candidates
    pool.sort(key=lambda c: (c[0], c[1]), reverse=True)
    kind = 'mp4' if pool[0][2] == 'webm' else pool[0][2]
    return quote(pool[0][3], safe=":/?&=,;%~+#@!$'()*[]"), kind, captions
