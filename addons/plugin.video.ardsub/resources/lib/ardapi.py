# -*- coding: utf-8 -*-
"""Client for the ARD Mediathek page-gateway API (public JSON, no login), as observed 2026-11-21."""
import json
import re
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse
from urllib.request import Request, urlopen

GW = 'https://api.ardmediathek.de/page-gateway'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'

# Top-level sections ("Alle Rubriken" on ardmediathek.de)
SECTIONS = [('Filme', 'filme'), ('Serien', 'serien'), ('Dokus', 'dokus'), ('Shows & Comedy', 'shows_comedy'),
            ('Kultur', 'kultur'), ('tagesschau & Information', 'tagesschau'), ('Sportschau', 'sport'),
            ('Kinder & Familie', 'kinderfamilie'), ('Barrierefrei', 'barrierefrei'), ('Regionen', 'regionen')]
# Channels: page-gateway/pages/<client>/home
CHANNELS = [('Das Erste', 'daserste'), ('ONE', 'one'), ('ARD alpha', 'alpha'), ('tagesschau24', 'tagesschau24'),
            ('BR', 'br'), ('HR', 'hr'), ('MDR', 'mdr'), ('NDR', 'ndr'), ('Radio Bremen', 'radiobremen'),
            ('rbb', 'rbb'), ('SR', 'sr'), ('SWR', 'swr'), ('WDR', 'wdr'), ('phoenix', 'phoenix'),
            ('ARTE', 'arte'), ('3sat', '3sat'), ('funk', 'funk'), ('KiKA', 'kika')]
SKIP_WIDGETS = ('player_ondemand', 'player_live', 'player_trailer', 'perso_recos', 'login', 'stage_login')


class ARDError(Exception):
    pass


def log(msg):
    try:
        import xbmc
        xbmc.log('[plugin.video.ardsub] %s' % msg, xbmc.LOGINFO)
    except ImportError:
        print(msg)


def http(url, raw=False, timeout=25):
    log('GET %s' % url[:220])
    req = Request(url, headers={'User-Agent': UA, 'Accept': 'application/json', 'Origin': 'https://www.ardmediathek.de',
                                'Referer': 'https://www.ardmediathek.de/'})
    with urlopen(req, timeout=timeout) as r:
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


def set_query(url, **params):
    u = urlparse(url)
    q = dict(parse_qsl(u.query, keep_blank_values=True))
    for k, v in params.items():
        if v is None:
            q.pop(k, None)
        else:
            q[k] = str(v)
    return urlunparse(u._replace(query=urlencode(q)))


def image(images, width=1280):
    if not isinstance(images, dict):
        return None
    if isinstance(images.get('src'), str):
        return images['src'].replace('{width}', str(width))
    for key in ('aspect16x9', 'aspect16x7', 'aspect1x1', 'aspect3x4'):
        src = dig(images, key, 'src')
        if src:
            return src.replace('{width}', str(width))
    for v in images.values():
        if isinstance(v, dict) and v.get('src'):
            return v['src'].replace('{width}', str(width))
    return None


_SE_RE = re.compile(r'\s*\(S(\d+)/E(\d+)\)\s*$')


def split_episode(title):
    """'Folge 3 · Staffel 1 | Babylon Berlin (S01/E03)' -> ('Folge 3 · Staffel 1 | Babylon Berlin', 1, 3)"""
    m = _SE_RE.search(title or '')
    if not m:
        return title, None, None
    return title[:m.start()].strip(), int(m.group(1)), int(m.group(2))


def teaser_to_item(t):
    ttype = (t.get('type') or '').lower()
    target = dig(t, 'links', 'target', default={}) or {}
    href = target.get('href')
    tid = target.get('urlId') or target.get('id') or t.get('id')
    raw_title = t.get('longTitle') or t.get('mediumTitle') or t.get('shortTitle') or ''
    title, s, e = split_episode(raw_title)
    feats = t.get('binaryFeatures') or []
    base = {
        'id': tid, 'href': href, 'title': title or raw_title, 'image': image(t.get('images')),
        'plot': t.get('synopsis') or '', 'ut': bool(t.get('subtitled')) or 'UT' in feats,
    }
    if ttype in ('ondemand', 'broadcastmainclip', 'live', 'event', 'poster') or (href and '/item/' in href):
        base.update({
            'kind': 'video', 'series': dig(t, 'show', 'title') or '', 'season': s, 'episode': e,
            'duration': t.get('duration'), 'date': (t.get('broadcastedOn') or '')[:10],
            'fsk': t.get('maturityContentRating'),
        })
        return base
    if not href:
        return None
    if ttype == 'show' or '/grouping/' in href:
        base.update({'kind': 'show', 'seasons': t.get('availableSeasons') or []})
    else:  # editorialPage, compilation, region, ...
        base['kind'] = 'page'
    return base


def dedupe(items):
    seen, out = set(), []
    for it in items:
        if it and (it.get('href') or it['id']) not in seen:
            seen.add(it.get('href') or it['id'])
            out.append(it)
    return out


def next_page_of(data, page_no):
    pg = data.get('pagination') or {}
    size, total = pg.get('pageSize') or 0, pg.get('totalElements') or 0
    if size and (int(page_no) + 1) * size < total:
        return int(page_no) + 1
    return None


class ARD(object):
    # ---- generic pages / widgets
    def page(self, url):
        """Return (title, widgets[]) where each widget has title, href, items (first page), next."""
        d = http(url)
        widgets = []
        for w in d.get('widgets') or []:
            if (w.get('type') or '') in SKIP_WIDGETS:
                continue
            items = dedupe(teaser_to_item(t) for t in w.get('teasers') or [])
            href = dig(w, 'links', 'self', 'href')
            if not items and not href:
                continue
            widgets.append({'title': w.get('title') or '', 'href': href, 'items': items, 'type': w.get('type'),
                            'next': next_page_of(w, dig(w, 'pagination', 'pageNumber', default=0)),
                            'total': dig(w, 'pagination', 'totalElements')})
        return {'title': d.get('title') or '', 'plot': d.get('synopsis') or '', 'image': image(d.get('images')),
                'widgets': widgets}

    def widget(self, href, page_no=0, page_size=48):
        url = set_query(href, pageNumber=page_no, pageSize=page_size)
        d = http(url)
        items = dedupe(teaser_to_item(t) for t in d.get('teasers') or [])
        return {'title': d.get('title') or '', 'items': items, 'next': next_page_of(d, page_no)}

    def section(self, slug):
        return self.page('%s/pages/ard/editorial/%s?embedded=true' % (GW, slug))

    def channel(self, client):
        return self.page('%s/pages/%s/home?embedded=true' % (GW, client))

    def az(self):
        return self.page('%s/pages/ard/editorial/experiment-a-z?embedded=true' % GW)

    def show(self, href):
        """Series page with one widget per season (AD variants marked)."""
        p = self.page(set_query(href, seasoned='true'))
        for w in p['widgets']:
            q = dict(parse_qsl(urlparse(w['href'] or '').query))
            w['ad'] = q.get('withAudiodescription') == 'true' or 'Audiodeskription' in w['title']
            w['ov'] = q.get('withOriginalversion') == 'true' or q.get('withOriginalWithSubtitle') == 'true'
            w['season'] = q.get('seasonNumber') or None
        return p

    # ---- search
    def search(self, query, kind='vod', page_no=0):
        url = '%s/widgets/ard/search/%s?searchString=%s&pageNumber=%s&pageSize=24' % (
            GW, kind, quote(query), page_no)
        d = http(url)
        return dedupe(teaser_to_item(t) for t in d.get('teasers') or []), next_page_of(d, page_no)

    def resolve_url(self, url):
        """www.ardmediathek.de link -> ('video'|'show'|'page', api href)."""
        path = urlparse(url).path.strip('/')
        parts = [p for p in path.split('/') if p]
        if not parts:
            raise ARDError('Ez nem ARD Mediathek link.')
        if 'video' in parts or 'player' in parts or 'live' in parts:
            return 'video', parts[-1]
        if 'sendung' in parts or 'serie' in parts:
            ident = next((p for p in reversed(parts) if len(p) > 15), parts[-1])
            return 'show', '%s/pages/ard/grouping/%s?embedded=true' % (GW, ident)
        if 'sammlung' in parts:
            return 'page', '%s/widgets/ard/compilation/%s?embedded=true' % (GW, parts[-1])
        return 'page', '%s/pages/ard/editorial/%s?embedded=true' % (GW, parts[-1])

    # ---- playback
    def video(self, item_id):
        d = http('%s/pages/ard/item/%s?embedded=false&mcV6=true' % (GW, quote(item_id)))
        pl = next((w for w in d.get('widgets') or [] if w.get('type') in ('player_ondemand', 'player_live')), None)
        if not pl:
            raise ARDError('Ehhez a tételhez nincs lejátszó.')
        if pl.get('blockedByFsk'):
            raise ARDError('Korhatáros (FSK) film: az ARD csak este 22 és reggel 6 között engedi lejátszani.')
        md = dig(pl, 'mediaCollection', 'embedded', default={}) or {}
        meta = md.get('meta') or {}
        title, s, e = split_episode(meta.get('title') or d.get('title') or pl.get('title') or '')
        if s is None:
            _, s, e = split_episode(d.get('title') or '')
        return {
            'id': item_id,
            'title': title,
            'plot': meta.get('synopsis') or pl.get('synopsis') or '',
            'image': image(dig(pl, 'image')) or dig(meta, 'images', 0, 'url'),
            'series': meta.get('seriesTitle') or dig(pl, 'show', 'title') or '',
            'season': s, 'episode': e,
            'duration': meta.get('durationSeconds'),
            'geoblocked': pl.get('geoblocked'),
            'live': pl.get('type') == 'player_live',
            'streams': md.get('streams') or [],
            'captions': [
                {'uri': src.get('url'), 'format': src.get('kind') or '', 'language': sub.get('languageCode') or 'deu',
                 'class': '' if (sub.get('kind') or 'normal') == 'normal' else sub.get('kind')}
                for sub in md.get('subtitles') or [] for src in sub.get('sources') or [] if src.get('url')],
        }


def pick_stream(video, mode=0, audio_desc=False, easy_speech=False, lang='deu'):
    """Return (url, kind). mode 0 = best MP4, 1 = HLS."""
    want_audio = 'audio-description' if audio_desc else ('speech-optimized' if easy_speech else 'standard')
    cands = []
    for st in video['streams']:
        main = (st.get('kind') or 'main') == 'main'
        for m in st.get('media') or []:
            url = m.get('url')
            if not url:
                continue
            mime = (m.get('mimeType') or '').lower()
            kind = 'hls' if ('mpegurl' in mime or '.m3u8' in url) else 'mp4'
            aud = dig(m, 'audios', 0, default={}) or {}
            akind = aud.get('kind') or 'standard'
            score = (100 if main else 0) + (50 if akind == want_audio else (25 if akind == 'standard' else 0)) \
                + (10 if (aud.get('languageCode') or 'deu').startswith(lang[:2]) else 0)
            cands.append((score, int(m.get('maxVResolutionPx') or 0), kind, url))
    if not cands:
        raise ARDError('Nincs lejátszható stream. Lehet, hogy a műsor csak Németországból érhető el.')
    want = 'hls' if (mode == 1 or video.get('live')) else 'mp4'
    pool = [c for c in cands if c[2] == want] or cands
    pool.sort(key=lambda c: (c[0], c[1]), reverse=True)
    return pool[0][3], pool[0][2]
