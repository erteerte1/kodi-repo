# -*- coding: utf-8 -*-
"""Hol nézhetem? – melyik saját csatornán érhető el egy film vagy sorozat (TMDb / JustWatch adatok alapján).

Nem streameket gyűjt: a TMDb országonkénti „watch providers” adataiból kiválogatja azokat a szolgáltatókat,
amelyekhez van bővítmény a tárolóban, és mindegyik címnél kiírja, hol nézhető."""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon()
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 else -1
BASE = sys.argv[0] if sys.argv else 'plugin://plugin.video.holnezhetem/'
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
API = 'https://api.themoviedb.org/3'
IMG = 'https://image.tmdb.org/t/p/w342'

# kulcs, ország(ok), a TMDb-szolgáltató nevére illeszkedő minta, megjelenő név, a bővítmény azonosítója
CHANNELS = [
    ('raiplay', ['IT'], r'^rai ?play', 'RaiPlay', 'plugin.video.raitvhu'),
    ('mediaset', ['IT'], r'mediaset', 'Mediaset Infinity', 'plugin.video.videomediasethu'),
    ('francetv', ['FR'], r'^france ?tv|^france\.tv', 'france.tv', 'plugin.video.francetvhu'),
    ('tf1', ['FR'], r'^tf1', 'TF1+', 'plugin.video.tf1plus'),
    ('arte', ['FR', 'DE'], r'^arte\b', 'ARTE', 'plugin.video.artesub'),
    ('ard', ['DE'], r'^ard\b', 'ARD', 'plugin.video.ardsub'),
    ('zdf', ['DE'], r'^zdf', 'ZDF', 'plugin.video.zdfsub'),
    ('svt', ['SE'], r'^svt', 'SVT Play', 'plugin.video.svtplayhu'),
    ('nrk', ['NO'], r'^nrk', 'NRK', 'plugin.video.nrkhu'),
    ('dr', ['DK'], r'^dr\b|^dr ?tv', 'DR TV', 'plugin.video.drnuhu'),
    ('yle', ['FI'], r'^yle', 'Yle Areena', 'plugin.video.yleareenahu'),
    ('ruv', ['IS'], r'^r[uú]v', 'RÚV', 'plugin.video.ruvhu'),
    ('tvp', ['PL'], r'^tvp', 'TVP VOD', 'plugin.video.tvpvodhu'),
    ('ct', ['CZ'], r'vys[ií]l[aá]n|česk[aá] televize|ceska televize|^čt|^ct\b', 'iVysílání', 'plugin.video.ivysilanihu'),
    ('swiss', ['CH'], r'play suisse|^rts|^rsi|^srf', 'Svájci adók', 'plugin.video.rtsplaytvhu'),
    ('bbc', ['GB'], r'^bbc', 'BBC iPlayer', 'plugin.video.iplayerwwwhu'),
    ('rte', ['IE'], r'^rt[eé]', 'RTÉ Player', 'plugin.video.rteplayerhu'),
    ('orf', ['AT'], r'^orf', 'ORF ON', 'plugin.video.orfonhu'),
    ('hrt', ['HR'], r'^hrti\b', 'HRTi', 'plugin.video.hrtihu'),
]
BY_KEY = {c[0]: c for c in CHANNELS}


def log(m):
    xbmc.log('[plugin.video.holnezhetem] %s' % m, xbmc.LOGINFO)


def url_for(**kw):
    return BASE + '?' + urllib.parse.urlencode(kw)


def active_channels():
    return [c for c in CHANNELS if ADDON.getSetting('ch_' + c[0]) != 'false']


# ---------------------------------------------------------------- TMDb, gyorsítótárral
def api_key():
    k = (ADDON.getSetting('tmdb_key') or '').strip()
    if not k:
        try:
            k = (xbmcaddon.Addon('plugin.video.magyarstream').getSetting('tmdb_key') or '').strip()
        except Exception:
            k = ''
    return k


def _cache_path():
    os.makedirs(PROFILE, exist_ok=True)
    return os.path.join(PROFILE, 'tarolo.json')


_CACHE = {}


def _cache():
    if not _CACHE:
        try:
            with open(_cache_path(), encoding='utf-8') as f:
                _CACHE.update(json.load(f))
        except Exception:
            _CACHE['_'] = 1
    return _CACHE


def _save_cache():
    now = time.time()
    c = {k: v for k, v in _cache().items() if k == '_' or (isinstance(v, list) and now - v[0] < 3 * 86400)}
    try:
        with open(_cache_path(), 'w', encoding='utf-8') as f:
            json.dump(c, f)
    except Exception as e:
        log('gyorsítótár mentése: %r' % e)


def tmdb(path, ttl=12 * 3600, **params):
    key = api_key()
    if not key:
        raise RuntimeError('nincs TMDb-kulcs')
    q = dict(params, api_key=key)
    url = API + path + '?' + urllib.parse.urlencode(q)
    ck = path + '?' + urllib.parse.urlencode(sorted(params.items()))
    c = _cache()
    if ck in c and time.time() - c[ck][0] < ttl:
        return c[ck][1]
    req = urllib.request.Request(url, headers={'User-Agent': 'Kodi holnezhetem', 'Accept': 'application/json'})
    data = json.loads(urllib.request.urlopen(req, timeout=20).read().decode('utf-8'))
    c[ck] = [time.time(), data]
    return data


def provider_ids(kind):
    """Országonként a TMDb-szolgáltatók azonosítói a csatornáinkhoz (név alapján, nem beégetve)."""
    out = {}                                 # (csatorna, ország) -> [azonosítók]
    for ch in active_channels():
        for country in ch[1]:
            try:
                res = tmdb('/watch/providers/%s' % kind, ttl=7 * 86400, watch_region=country).get('results', [])
            except Exception as e:
                log('szolgáltatók %s: %r' % (country, e))
                continue
            ids = [p['provider_id'] for p in res if re.search(ch[2], (p.get('provider_name') or '').lower(), re.I)]
            if ids:
                out[(ch[0], country)] = ids
    return out


LANGS = ['hu', 'en', 'de']
LANG_NAMES = {'hu': 'magyar', 'en': 'angol', 'de': 'német'}


def lang_order():
    """A beállított nyelv elöl, utána a másik kettő tartaléknak."""
    try:
        first = LANGS[int(ADDON.getSetting('nyelv') or 0)]
    except (ValueError, IndexError):
        first = 'hu'
    return [first] + [x for x in LANGS if x != first]


def details(kind, tmdb_id):
    """Lelőhelyek és leírások egyetlen TMDb-hívással; a gyorsítótárba csak a szükséges rész kerül."""
    ck = 'reszletek2/%s/%s' % (kind, tmdb_id)     # 2: a horvát lelőhelyek és címek is benne vannak
    c = _cache()
    if ck in c and time.time() - c[ck][0] < 24 * 3600:
        return c[ck][1]
    raw = tmdb('/%s/%s' % (kind, tmdb_id), append_to_response='watch/providers,translations')
    for k in [k for k in c if k.startswith('/%s/%s?' % (kind, tmdb_id))]:
        del c[k]                             # a nyers válasz nagy, nem tároljuk
    prov = {}
    for country, x in ((raw.get('watch/providers') or {}).get('results') or {}).items():
        prov[country] = [p.get('provider_name') or '' for k in ('flatrate', 'free', 'ads') for p in (x.get(k) or [])]
    orig = raw.get('original_language') or ''
    texts = {}
    for t in (raw.get('translations') or {}).get('translations') or []:
        lang, d = t.get('iso_639_1'), t.get('data') or {}
        if lang in LANGS or lang in (orig, 'hr'):
            e = texts.setdefault(lang, {'cim': '', 'leiras': ''})
            e['cim'] = e['cim'] or (d.get('name') or d.get('title') or '').strip()
            e['leiras'] = e['leiras'] or (d.get('overview') or '').strip()
    wanted = {country for ch in CHANNELS for country in ch[1]}
    data = {'hol': {k: v for k, v in prov.items() if k in wanted}, 'szoveg': texts, 'eredeti': orig,
            'eredeti_cim': raw.get('original_name') or raw.get('original_title') or ''}
    c[ck] = [time.time(), data]
    return data


def safe_details(kind, tmdb_id):
    try:
        return details(kind, tmdb_id)
    except Exception as e:
        log('részletek %s: %r' % (tmdb_id, e))
        return {}


def pick_title(det):
    for lang in lang_order():
        t = ((det.get('szoveg') or {}).get(lang) or {}).get('cim')
        if t:
            return t
        if lang == det.get('eredeti') and det.get('eredeti_cim'):
            return det['eredeti_cim']
    return det.get('eredeti_cim') or ''


def channel_url(key, det):
    """A csatorna bővítménye; a HRTi-nél rögtön a cím keresése, horvát címmel (a katalógusa csak azt ismeri)."""
    base = 'plugin://%s/' % BY_KEY[key][4]
    q = ((det.get('szoveg') or {}).get('hr') or {}).get('cim') or det.get('eredeti_cim')
    return base + '?' + urllib.parse.urlencode({'m': 'search_q', 'q': q}) if key == 'hrt' and q else base


def pick_plot(det):
    """(leírás, nyelv) – a választott nyelven, különben a tartaléknyelveken, végül az eredetin."""
    for lang in lang_order() + [det.get('eredeti') or '']:
        t = ((det.get('szoveg') or {}).get(lang) or {}).get('leiras')
        if t:
            return t, lang
    return '', ''


def plot_text(det, fallback=''):
    text, lang = pick_plot(det)
    text = text or (fallback or '').strip()
    if not text:
        return 'Ehhez a címhez még nincs leírás a TMDb-n.'
    if lang and lang != lang_order()[0]:
        text += '\n[COLOR grey](Leírás nyelve: %s)[/COLOR]' % LANG_NAMES.get(lang, 'eredeti nyelv')
    return text


def where(kind, tmdb_id):
    """A cím lelőhelyei a saját csatornáink közül: [(csatorna-kulcs, ország)]."""
    res = safe_details(kind, tmdb_id).get('hol') or {}
    found = []
    for ch in active_channels():
        for country in ch[1]:
            if any(re.search(ch[2], n.lower(), re.I) for n in res.get(country) or []):
                found.append((ch[0], country))
                break
    return found


def where_label(places):
    seen, out = set(), []
    for key, country in places:
        if key not in seen:
            seen.add(key)
            out.append('%s (%s)' % (BY_KEY[key][3], country))
    return ', '.join(out)


# ---------------------------------------------------------------- listák
def add_title(kind, item, places):
    det = safe_details(kind, item['id'])
    title = pick_title(det) or item.get('title') or item.get('name') or item.get('original_title') or item.get('original_name') or '?'
    date = item.get('release_date') or item.get('first_air_date') or ''
    label = '%s%s  [COLOR grey]%s[/COLOR]' % (title, ' (%s)' % date[:4] if date else '', where_label(places))
    li = xbmcgui.ListItem(label)
    if item.get('poster_path'):
        li.setArt({'thumb': IMG + item['poster_path'], 'poster': IMG + item['poster_path']})
    if item.get('backdrop_path'):
        li.setArt({'fanart': 'https://image.tmdb.org/t/p/w780' + item['backdrop_path']})
    tag = li.getVideoInfoTag()
    tag.setTitle(title)
    tag.setPlot('%s\n\nHol nézhető: %s' % (plot_text(det, item.get('overview')), where_label(places) or '—'))
    tag.setMediaType('tvshow' if kind == 'tv' else 'movie')
    xbmcplugin.addDirectoryItem(HANDLE, url_for(m='title', k=kind, id=item['id']), li, True)


def root():
    if not api_key():
        xbmcgui.Dialog().ok('Hol nézhetem?', 'Nincs TMDb-kulcs. Add meg a bővítmény beállításaiban, vagy a Magyar Stream '
                                             'Gyűjtőben – innen automatikusan átveszem.')
    for label, m, kind in (('Új sorozatok a csatornáimon', 'new', 'tv'), ('Új filmek a csatornáimon', 'new', 'movie'),
                           ('Csatornánként – sorozatok', 'channels', 'tv'), ('Csatornánként – filmek', 'channels', 'movie')):
        xbmcplugin.addDirectoryItem(HANDLE, url_for(m=m, k=kind), xbmcgui.ListItem(label), True)
    xbmcplugin.addDirectoryItem(HANDLE, url_for(m='search'), xbmcgui.ListItem('Keresés cím szerint'), True)
    xbmcplugin.endOfDirectory(HANDLE)


def discover(kind, country, ids, page=1):
    today = time.strftime('%Y-%m-%d')
    p = {'watch_region': country, 'with_watch_providers': '|'.join(str(i) for i in ids),
         'with_watch_monetization_types': 'flatrate|free|ads', 'language': 'hu-HU', 'page': page}
    if kind == 'tv':
        p.update(sort_by='first_air_date.desc', **{'first_air_date.lte': today})
    else:
        p.update(sort_by='primary_release_date.desc', **{'primary_release_date.lte': today})
    return tmdb('/discover/%s' % kind, **p).get('results', [])


def new_titles(kind, only=None):
    n = int(ADDON.getSetting('db') or 20)
    pmap = provider_ids(kind)
    if not pmap:
        xbmcgui.Dialog().notification('Hol nézhetem?', 'A TMDb nem adott szolgáltatólistát', xbmcgui.NOTIFICATION_WARNING)
        return xbmcplugin.endOfDirectory(HANDLE)
    items, places = {}, {}
    for (key, country), ids in pmap.items():
        if only and key != only:
            continue
        got = []
        for page in (1, 2, 3):
            try:
                got += discover(kind, country, ids, page)
            except Exception as e:
                log('discover %s %s: %r' % (key, country, e))
                break
            if len(got) >= n:
                break
        for it in got[:n]:
            items[it['id']] = it
            places.setdefault(it['id'], []).append((key, country))
    # a többi lelőhely is (pl. a RaiPlay mellett a france.tv-n is fut)
    for tid in list(items):
        extra = where(kind, tid)
        for p in extra:
            if p[0] not in [x[0] for x in places[tid]]:
                places[tid].append(p)
    datekey = 'first_air_date' if kind == 'tv' else 'release_date'
    for it in sorted(items.values(), key=lambda x: x.get(datekey) or '', reverse=True):
        add_title(kind, it, places[it['id']])
    _save_cache()
    xbmcplugin.setContent(HANDLE, 'tvshows' if kind == 'tv' else 'movies')
    xbmcplugin.endOfDirectory(HANDLE)


def channels(kind):
    pmap = provider_ids(kind)
    have = {k for k, _ in pmap}
    for ch in active_channels():
        label = ch[3] + ('' if ch[0] in have else '  [COLOR grey](a TMDb nem ismeri)[/COLOR]')
        xbmcplugin.addDirectoryItem(HANDLE, url_for(m='new', k=kind, only=ch[0]), xbmcgui.ListItem(label), True)
    _save_cache()
    xbmcplugin.endOfDirectory(HANDLE)


def search():
    q = xbmcgui.Dialog().input('Film vagy sorozat címe').strip()
    if not q:
        return xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
    try:
        res = tmdb('/search/multi', ttl=3600, query=q, language='hu-HU').get('results', [])
    except Exception as e:
        xbmcgui.Dialog().notification('Hol nézhetem?', 'A TMDb most nem válaszol', xbmcgui.NOTIFICATION_WARNING)
        log('keresés: %r' % e)
        return xbmcplugin.endOfDirectory(HANDLE)
    shown = 0
    for it in res[:20]:
        kind = it.get('media_type')
        if kind not in ('tv', 'movie'):
            continue
        add_title(kind, it, where(kind, it['id']))
        shown += 1
    xbmcplugin.setContent(HANDLE, 'movies')     # ettől látszik a leírás a listanézetben
    if not shown:
        xbmcplugin.addDirectoryItem(HANDLE, url_for(m='noop'), xbmcgui.ListItem('[COLOR grey]Nincs találat[/COLOR]'), False)
    _save_cache()
    xbmcplugin.endOfDirectory(HANDLE)


def title(kind, tid):
    """Egy cím lelőhelyei – mindegyikre kattintva megnyílik a csatorna bővítménye."""
    places = where(kind, tid)
    det = safe_details(kind, tid)
    name = pick_title(det)
    if not places:
        xbmcplugin.addDirectoryItem(HANDLE, url_for(m='noop'),
                                    xbmcgui.ListItem('[COLOR grey]A csatornáid közül egyiken sem érhető el most[/COLOR]'), False)
    for key, country in places:
        ch = BY_KEY[key]
        installed = xbmc.getCondVisibility('System.HasAddon(%s)' % ch[4])
        label = '%s (%s)%s' % (ch[3], country, '' if installed else '  [COLOR grey]– a bővítmény nincs telepítve[/COLOR]')
        li = xbmcgui.ListItem(label)
        tag = li.getVideoInfoTag()
        tag.setTitle(label)
        url = channel_url(key, det)
        how = 'rögtön a találatokat nyitja meg' if '?' in url else 'nyisd meg a %s bővítményt, és keress rá a címre' % ch[3]
        tag.setPlot('%s\n\n„%s” – %s.' % (plot_text(det), name, how))
        xbmcplugin.addDirectoryItem(HANDLE, url, li, True)
    _save_cache()
    xbmcplugin.setContent(HANDLE, 'movies')
    xbmcplugin.endOfDirectory(HANDLE)


def run():
    p = dict(urllib.parse.parse_qsl(sys.argv[2][1:] if len(sys.argv) > 2 else ''))
    m = p.get('m', '')
    try:
        if not m:
            root()
        elif m == 'new':
            new_titles(p.get('k', 'tv'), p.get('only'))
        elif m == 'channels':
            channels(p.get('k', 'tv'))
        elif m == 'search':
            search()
        elif m == 'title':
            title(p.get('k', 'tv'), p['id'])
        else:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
    except Exception as e:
        log('hiba: %r' % e)
        xbmcgui.Dialog().notification('Hol nézhetem?', str(e)[:80], xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


if __name__ == '__main__':
    run()
