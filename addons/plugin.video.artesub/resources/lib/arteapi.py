# -*- coding: utf-8 -*-
"""Client for the ARTE APIs (as used by arte.tv / the official TV apps, Nov 2026).

Pages/zones/search : https://api.arte.tv/api/emac/v4/{lang}/tv/...
Collections        : https://api.arte.tv/api/player/v2/playlist/{lang}/{RC-id}
Seasons            : https://api.arte.tv/api/opa/v3/programs/{lang}/{RC-id}  (children of type SEASON)
Playback           : https://api.arte.tv/api/player/v2/config/{lang}/{program-id}
                     -> one multi-language HLS master with WebVTT subtitle renditions
"""
import json
import re
from urllib.parse import quote, urlencode, urljoin
from urllib.request import Request, urlopen

API = 'https://api.arte.tv/api'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
EMAC_HEADERS = {'authorization': 'I6k2z58YGO08P1X0E8A7VBOjDxr8Lecg', 'client': 'tv', 'accept': 'application/json'}
OPA_TOKEN = 'Nzc1Yjc1ZjJkYjk1NWFhN2I2MWEwMmRlMzAzNjI5NmU3NWU3ODg4ODJjOWMxNTMxYzEzZGRjYjg2ZGE4MmIwOA'

LANGS = ['de', 'fr', 'en', 'es', 'it', 'pl']
# arte.tv category pages
CATEGORIES = [('Filme (Kino)', 'CIN'), ('Serien & Fiktion', 'SER'), ('Dokus & Reportagen', 'DOR'),
              ('Geschichte', 'HIS'), ('Entdeckung der Welt', 'DEC'), ('Wissenschaft', 'SCI'),
              ('Politik & Gesellschaft', 'ACT'), ('Kultur & Pop', 'CPO'), ('Musik & Bühne', 'ARS'),
              ('Sendungen', 'EMI')]
COLLECTION_KINDS = ('TV_SERIES', 'MAGAZINE', 'COLLECTION', 'TOPIC', 'PLAYLIST', 'TV_SEASON', 'SEASON')


class ArteError(Exception):
    pass


def log(msg):
    try:
        import xbmc
        xbmc.log('[plugin.video.artesub] %s' % msg, xbmc.LOGINFO)
    except ImportError:
        print(msg)


def http(url, headers=None, raw=False, timeout=25):
    h = {'User-Agent': UA}
    h.update(headers or {})
    log('GET %s' % url[:220])
    with urlopen(Request(url, headers=h), timeout=timeout) as r:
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


def img(url, size='1280x720'):
    if not isinstance(url, str):
        return None
    return url.replace('__SIZE__', size).replace('/940x530', '/' + size).replace('?type=TEXT', '')


def kind_of(item):
    k = item.get('kind')
    if isinstance(k, dict):
        return k.get('code') or '', bool(k.get('isCollection'))
    return k or '', False


_EP_RE = [re.compile(r'\((\d+)\s*/\s*\d+\)'), re.compile(r'(?:Folge|Episode|Épisode|Teil|Part|Partie)\s*(\d+)', re.I)]


def guess_episode(*texts):
    for t in texts:
        for rx in _EP_RE:
            m = rx.search(t or '')
            if m:
                return int(m.group(1))
    return None


def item_from_emac(d):
    pid = d.get('programId') or d.get('id')
    code, is_col = kind_of(d)
    title = d.get('title') or ''
    sub = d.get('subtitle') or ''
    image = img(dig(d, 'mainImage', 'url') or dig(d, 'images', 0, 'url'))
    base = {'id': pid, 'title': title, 'subtitle': sub, 'image': image,
            'plot': d.get('shortDescription') or d.get('teaserText') or d.get('fullDescription') or '',
            'duration': dig(d, 'duration', 'seconds') if isinstance(d.get('duration'), dict) else d.get('duration'),
            'age': d.get('ageRating')}
    if code == 'EXTERNAL':
        link = (d.get('deeplink') or d.get('url') or '').rstrip('/')
        cat = link.rsplit('/', 1)[-1] if link else ''
        if not cat:
            return None
        base.update({'kind': 'page', 'id': cat})
        return base
    if not pid:
        return None
    if is_col or str(pid).startswith(('RC-', 'PL-')) or code in COLLECTION_KINDS:
        base['kind'] = 'collection'
    else:
        base['kind'] = 'video'
    return base


def dedupe(items):
    seen, out = set(), []
    for it in items:
        if it and it['id'] not in seen:
            seen.add(it['id'])
            out.append(it)
    return out


class Arte(object):
    def __init__(self, lang='de'):
        self.lang = lang if lang in LANGS else 'de'

    def emac(self, path, params=None):
        url = '%s/emac/v4/%s/tv/%s' % (API, self.lang, path)
        if params:
            url += ('&' if '?' in url else '?') + urlencode(params)
        return http(url, EMAC_HEADERS)

    # ---- pages & zones
    def page(self, code, params=None):
        d = self.emac('pages/%s/' % code, params)
        zones = []
        for z in d.get('zones') or []:
            data = dig(z, 'content', 'data', default=[]) or []
            items = dedupe(item_from_emac(x) for x in data)
            if not items:
                continue
            pg = dig(z, 'content', 'pagination', default={}) or {}
            zones.append({'id': z.get('id'), 'title': z.get('title') or '', 'items': items,
                          'next': (pg.get('page') or 1) + 1 if pg.get('pages') and (pg.get('page') or 1) < pg['pages'] else None})
        return {'title': d.get('title') or code, 'zones': zones}

    def zone(self, zone_id, page_no=1, extra=None):
        parts = zone_id.split('_')
        if len(parts) == 2 and parts[0] == parts[1]:
            zone_id = parts[0]
        params = {'authorizedCountry': self.lang.upper(), 'page': page_no}
        params.update(extra or {})
        d = self.emac('zones/%s/content' % zone_id, params)
        items = dedupe(item_from_emac(x) for x in d.get('data') or [])
        pg = d.get('pagination') or {}
        nxt = (pg.get('page') or page_no) + 1 if pg.get('pages') and (pg.get('page') or page_no) < pg['pages'] else None
        return items, nxt

    def search(self, query, page_no=1, zone_id=None):
        if page_no > 1 and zone_id:
            return self.zone(zone_id, page_no, {'pageId': 'SEARCH', 'query': query, 'abv': 'A',
                                                'zoneIndexInPage': 0}) + (zone_id,)
        d = self.emac('pages/SEARCH/', {'page': 1, 'query': query})
        z = (d.get('zones') or [{}])[0] or {}
        items = dedupe(item_from_emac(x) for x in dig(z, 'content', 'data', default=[]) or [])
        pg = dig(z, 'content', 'pagination', default={}) or {}
        nxt = 2 if pg.get('pages') and pg['pages'] > 1 else None
        return items, nxt, z.get('id')

    # ---- collections / series
    def seasons(self, rc_id):
        """[(season_program_id, title)] via OPA; empty if the collection has no seasons."""
        try:
            d = http('%s/opa/v3/programs/%s/%s' % (API, self.lang, quote(rc_id)),
                     {'Authorization': 'Bearer ' + OPA_TOKEN})
        except Exception as e:
            log('OPA lookup failed: %s' % e)
            return [], {}
        prog = (d.get('programs') or [{}])[0] or {}
        out = []
        for c in prog.get('children') or []:
            if c.get('catalogType') == 'SEASON' and c.get('programId'):
                out.append((c['programId'], c.get('title') or c.get('subtitle') or c['programId']))
        return out, {'title': prog.get('title') or '', 'plot': prog.get('shortDescription') or ''}

    def playlist(self, rc_id):
        d = http('%s/player/v2/playlist/%s/%s' % (API, self.lang, quote(rc_id)), {'x-validated-age': '18'})
        attrs = dig(d, 'data', 'attributes', default={}) or {}
        meta = attrs.get('metadata') or {}
        items = []
        for i, it in enumerate(attrs.get('items') or []):
            pid = it.get('providerId')
            if not pid:
                continue
            title, sub = it.get('title') or '', it.get('subtitle') or ''
            items.append({'kind': 'video', 'id': pid, 'title': title, 'subtitle': sub,
                          'image': img(dig(it, 'images', 0, 'url')),
                          'plot': it.get('description') or '',
                          'duration': dig(it, 'duration', 'seconds'),
                          'age': it.get('ageRating'),
                          'episode': guess_episode(sub, title) or i + 1})
        return {'title': meta.get('title') or '', 'plot': meta.get('description') or '',
                'image': img(dig(meta, 'images', 0, 'url')), 'items': items}

    def program_zones(self, program_id):
        """Fallback for collections: the emac program page, rendered as zones."""
        d = self.emac('programs/%s' % program_id)
        zones = []
        for z in d.get('zones') or []:
            items = dedupe(item_from_emac(x) for x in dig(z, 'content', 'data', default=[]) or [])
            items = [i for i in items if i['id'] != program_id]
            if items:
                zones.append({'id': z.get('id'), 'title': z.get('title') or '', 'items': items, 'next': None})
        return zones

    # ---- playback
    def video(self, program_id):
        d = http('%s/player/v2/config/%s/%s' % (API, self.lang, quote(program_id)), {'x-validated-age': '18'})
        attrs = dig(d, 'data', 'attributes', default={}) or {}
        geo = dig(attrs, 'restriction', 'geoblocking', default={}) or {}
        if geo.get('restrictedArea'):
            raise ArteError('Ez a műsor földrajzilag korlátozott (%s), innen nem nézhető.' % geo.get('code'))
        if not attrs.get('rights') and program_id != 'LIVE':
            raise ArteError('Ez a videó ezen a nyelvi változaton nem érhető el, vagy lejárt a sugárzási jog. '
                            'Próbáld meg másik Arte-nyelvvel a beállításokban.')
        streams = attrs.get('streams') or []
        if not streams:
            raise ArteError('Ehhez a videóhoz nincs stream.')
        meta = attrs.get('metadata') or {}
        return {
            'id': program_id,
            'title': meta.get('subtitle') or meta.get('title') or program_id,
            'series': meta.get('title') if meta.get('subtitle') else '',
            'plot': meta.get('description') or '',
            'image': img(dig(meta, 'images', 0, 'url')),
            'duration': dig(meta, 'duration', 'seconds'),
            'live': bool(attrs.get('live')),
            'url': streams[0].get('url'),
            'versions': [dig(s, 'versions', 0, 'label') for s in streams],
        }


# ---- HLS subtitle renditions -------------------------------------------------
_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


def hls_subtitle_tracks(master_url):
    """Parse EXT-X-MEDIA TYPE=SUBTITLES entries of a HLS master playlist."""
    body, final = http(master_url, raw=True)
    tracks = []
    for line in body.decode('utf-8', 'replace').splitlines():
        if not line.startswith('#EXT-X-MEDIA:') or 'TYPE=SUBTITLES' not in line:
            continue
        a = {k: v.strip('"') for k, v in _ATTR_RE.findall(line.split(':', 1)[1])}
        if not a.get('URI'):
            continue
        name = a.get('NAME') or ''
        low = (name + ' ' + a.get('CHARACTERISTICS', '')).lower()
        tracks.append({
            'uri': urljoin(final, a['URI']),
            'language': (a.get('LANGUAGE') or 'de').lower(),
            'name': name,
            'forced': a.get('FORCED') == 'YES' or 'forced' in low or 'forcé' in low,
            'sdh': 'describes-music-and-sound' in low or 'mal' in low.split() or 'hörgeschädigte' in low
                   or 'sourds' in low or 'sdh' in low or a['URI'].endswith('-MAL.m3u8'),
        })
    return tracks


def fetch_hls_vtt(playlist_url):
    """Download all WebVTT segments of a subtitle media playlist and merge them into one WebVTT text."""
    body, final = http(playlist_url, raw=True)
    text = body.decode('utf-8-sig', 'replace')
    if text.lstrip().startswith('WEBVTT'):
        return text
    seg_urls = [urljoin(final, l.strip()) for l in text.splitlines() if l.strip() and not l.startswith('#')]
    parts = ['WEBVTT', '']
    for u in seg_urls:
        seg, _ = http(u, raw=True)
        s = seg.decode('utf-8-sig', 'replace')
        # drop the header block of each segment, keep cues
        blocks = re.split(r'\n\s*\n', s.replace('\r\n', '\n'), maxsplit=1)
        parts.append(blocks[1] if len(blocks) > 1 and blocks[0].lstrip().startswith('WEBVTT') else s)
        parts.append('')
    return '\n'.join(parts)
