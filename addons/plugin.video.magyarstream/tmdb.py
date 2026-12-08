# -*- coding: utf-8 -*-
"""TMDb metadata: plot, cast, genres, poster for titles found in other add-ons.

Only titles go to TMDb; no provider address, path or account data is sent.
Results are cached in the add-on profile (found: 30 days, not found: 3 days).
"""
import json, re, threading, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from catalog import clean_title, normalized, strip_tags, read_json, write_json, title_year

API = 'https://api.themoviedb.org/3'
IMG = 'https://image.tmdb.org/t/p/'
CACHE_FILE = 'tmdb_cache.json'
TTL_FOUND = 30 * 86400
TTL_MISS = 3 * 86400
CACHE_MAX = 6000
_lock = threading.Lock()


def query_title(t):
    """Readable search text: no Kodi tags, brackets, quality or dubbing notes."""
    t = strip_tags(t)
    t = re.sub(r'\[[^\]]*\]|\([^\)]*\)', ' ', t)
    t = re.sub(r'\s[-–|/]\s*((?:19|20)\d\d)\s*$', ' ', t)
    t = re.sub(r'\b(magyar(ul)?|szinkron(os|nal)?|feliratos|felirattal|online|teljes film|hd|fullhd|uhd|4k|1080p|720p|480p|bluray|web-?dl|webrip|dvdrip)\b', ' ', t, flags=re.I)
    t = re.sub(r'\s+((?:19|20)\d\d)\s*$', ' ', t)
    t = re.sub(r'\s[-–|:]\s*$', '', t.strip())
    return ' '.join(t.split())


class Client:
    def __init__(self, key, lang='hu-HU', timeout=10):
        self.key = (key or '').strip()
        self.lang = lang or 'hu-HU'
        self.timeout = timeout

    def _get(self, path, **params):
        headers = {'Accept': 'application/json', 'User-Agent': 'plugin.video.magyarstream'}
        if len(self.key) > 40:      # v4 read access token
            headers['Authorization'] = 'Bearer ' + self.key
        else:                       # v3 API key
            params['api_key'] = self.key
        req = Request(API + path + '?' + urlencode(params), headers=headers)
        with urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode('utf-8'))

    def check(self):
        self._get('/configuration')
        return True

    def _search(self, media, q, year, lang=None):
        params = {'query': q, 'language': lang or self.lang, 'include_adult': 'false'}
        if year:
            params['year' if media == 'movie' else 'first_air_date_year'] = year
        return self._get('/search/' + media, **params).get('results') or []

    def _pick(self, media, results, ct, year):
        best = None
        for i, r in enumerate(results[:20]):
            names = (r.get('title') or r.get('name') or '', r.get('original_title') or r.get('original_name') or '')
            if ct not in {clean_title(n) for n in names if n}:
                continue
            d = r.get('release_date') or r.get('first_air_date') or ''
            ry = int(d[:4]) if d[:4].isdigit() else 0
            if year and ry and abs(ry - year) > 1:
                continue
            score = (bool(year and ry == year), r.get('vote_count') or 0, -i)
            if best is None or score > best[0]:
                best = (score, r)
        return best[1] if best else None

    def lookup(self, media, title, year=0, search_lang=None):
        """media: 'movie' or 'tv'. Returns metadata only for an exact title match.
        search_lang: the source's language (a German source gives German titles);
        the match is made in that language, the details come in the user's language."""
        q = query_title(title)
        ct = clean_title(q)
        if not ct:
            return None
        hit = self._pick(media, self._search(media, q, year, search_lang), ct, year) if year else None
        if not hit:
            hit = self._pick(media, self._search(media, q, 0, search_lang), ct, year)
        if not hit:
            return None
        return self.details(media, hit['id'])

    def details(self, media, tid):
        d = self._get('/%s/%d' % (media, tid), language=self.lang, append_to_response='credits')
        plot = d.get('overview') or ''
        if not plot and not self.lang.startswith('en'):
            try:
                plot = self._get('/%s/%d' % (media, tid), language='en-US').get('overview') or ''
            except Exception:
                pass
        date = d.get('release_date') or d.get('first_air_date') or ''
        cast = []
        for c in ((d.get('credits') or {}).get('cast') or [])[:10]:
            cast.append({'name': c.get('name') or '', 'role': c.get('character') or '', 'pid': c.get('id'),
                         'thumb': IMG + 'w185' + c['profile_path'] if c.get('profile_path') else ''})
        crew = (d.get('credits') or {}).get('crew') or []
        directors = [c.get('name') for c in crew if c.get('job') == 'Director'][:3]
        makers = [{'name': c.get('name') or '', 'role': {'Director': 'rendező', 'Screenplay': 'forgatókönyvíró', 'Writer': 'író', 'Novel': 'regény', 'Original Music Composer': 'zeneszerző', 'Director of Photography': 'operatőr'}.get(c.get('job'), ''), 'pid': c.get('id'),
                   'thumb': IMG + 'w185' + c['profile_path'] if c.get('profile_path') else ''}
                  for c in crew if c.get('job') in ('Director', 'Screenplay', 'Writer', 'Novel', 'Original Music Composer', 'Director of Photography')][:8]
        merged = {}
        for mk in makers:      # director and writer at once -> one line
            if mk['pid'] in merged:
                if mk['role'] and mk['role'] not in merged[mk['pid']]['role']:
                    merged[mk['pid']]['role'] += ', ' + mk['role']
            else:
                merged[mk['pid']] = dict(mk)
        makers = list(merged.values())
        if media == 'tv':
            makers = [{'name': c.get('name') or '', 'role': 'alkotó', 'pid': c.get('id'),
                       'thumb': IMG + 'w185' + c['profile_path'] if c.get('profile_path') else ''} for c in d.get('created_by') or []] + makers
        if media == 'tv':
            directors = [c.get('name') for c in d.get('created_by') or []][:3] or directors
        runtime = d.get('runtime') or ((d.get('episode_run_time') or [0])[0] if d.get('episode_run_time') else 0)
        return {
            'id': tid, 'type': media,
            'title': d.get('title') or d.get('name') or '',
            'original': d.get('original_title') or d.get('original_name') or '',
            'year': int(date[:4]) if date[:4].isdigit() else 0,
            'plot': plot, 'tagline': d.get('tagline') or '',
            'genres': [g.get('name') for g in d.get('genres') or [] if g.get('name')],
            'cast': cast, 'director': directors, 'makers': makers[:8],
            'rating': float(d.get('vote_average') or 0), 'votes': int(d.get('vote_count') or 0),
            'poster': IMG + 'w500' + d['poster_path'] if d.get('poster_path') else '',
            'fanart': IMG + 'w1280' + d['backdrop_path'] if d.get('backdrop_path') else '',
            'runtime': int(runtime or 0) * 60,
            'seasons': d.get('number_of_seasons') or 0,
            'lang': d.get('original_language') or '',
            'countries': [c.get('iso_3166_1') for c in d.get('production_countries') or [] if c.get('iso_3166_1')] or list(d.get('origin_country') or []),
        }


def lookup_key(row, hint):
    """('movie'|'tv'|'auto', title, year) for a collected row, or None."""
    kind = row.get('kind', '')
    if kind in ('episode', 'season') or (kind == 'tvshow'):
        title = row.get('showtitle') or row.get('title', '')
        media = 'tv'
        year = row.get('year', 0) if kind == 'tvshow' else 0
    else:
        title = row.get('title', '')
        media = 'movie' if kind == 'movie' else ({'movies': 'auto', 'shows': 'auto_tv'}.get(hint) or 'auto')
        year = row.get('year', 0)
    if not isinstance(year, int) or year <= 0:
        year = title_year(title)
    ct = clean_title(query_title(title))
    if not ct or len(ct) < 2:
        return None
    return (media, query_title(title), year, row.get('src_lang') or '')


def enrich_rows(rows, profile, key, lang='hu-HU', hint=None, limit=150, progress=None, workers=6):
    """Attach row['tmdb'] where TMDb has an exact match. Returns (looked up, found)."""
    if not key or not rows:
        return 0, 0
    client = Client(key, lang)
    cache = read_json(profile, CACHE_FILE, {})
    now = time.time()
    order = []; seen = set(); want = {}
    for r in rows:
        if r.get('tmdb'):
            continue
        lk = lookup_key(r, hint)
        if not lk:
            continue
        ck = '%s|%s|%s|%s' % (lk[0], clean_title(lk[1]), lk[2], lang) + ('|src=' + lk[3] if lk[3] and lk[3] != 'hu' else '')
        want.setdefault(ck, []).append(r)
        if ck not in seen:
            seen.add(ck); order.append((ck, lk))
    order = order[:max(0, int(limit))]
    todo = []
    for ck, lk in order:
        hit = cache.get(ck)
        if isinstance(hit, dict) and now - hit.get('t', 0) < (TTL_FOUND if hit.get('m') else TTL_MISS) \
                and (not hit.get('m') or 'lang' in hit['m']):
            continue
        todo.append((ck, lk))

    done = [0]
    def work(item):
        ck, (media, q, year, src) = item
        meta = None
        slang = LANG_TAGS.get(src) if src and src != 'hu' else None
        try:
            for m in {'auto': ['movie', 'tv'], 'auto_tv': ['tv', 'movie']}.get(media, [media]):
                meta = client.lookup(m, q, year, slang)
                if meta:
                    break
            entry = {'t': time.time(), 'm': meta}
        except Exception:
            entry = None          # network error: do not cache, try again next time
        with _lock:
            if entry is not None:
                cache[ck] = entry
            done[0] += 1
            if progress:
                try:
                    progress.update(int(done[0] * 100 / max(1, len(todo))), 'TMDb-adatok: %d / %d' % (done[0], len(todo)))
                except Exception:
                    pass

    if todo:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for item in todo:
                if progress and progress.iscanceled():
                    break
                ex.submit(work, item)
        if len(cache) > CACHE_MAX:
            items = sorted(cache.items(), key=lambda kv: kv[1].get('t', 0))[-CACHE_MAX:]
            cache = dict(items)
        try:
            write_json(profile, CACHE_FILE, cache)
        except OSError:
            pass

    found = 0
    for ck, _ in order:
        m = (cache.get(ck) or {}).get('m')
        if m:
            found += 1
            for r in want.get(ck, []):
                r['tmdb'] = m
    return len(order), found


# ---- browsing (Discover) ----------------------------------------------------

# Our genre names -> TMDb genre ids (stable ids, same in every language).
GENRE_IDS = {
    'movie': {'Akció': 28, 'Kaland': 12, 'Animációs': 16, 'Vígjáték': 35, 'Krimi': 80, 'Dokumentum': 99,
              'Dráma': 18, 'Családi': 10751, 'Fantasy': 14, 'Történelmi': 36, 'Horror': 27, 'Zenés': 10402,
              'Misztikus': 9648, 'Romantikus': 10749, 'Sci-fi': 878, 'Thriller': 53, 'Háborús': 10752, 'Western': 37},
    'tv': {'Akció': 10759, 'Kaland': 10759, 'Animációs': 16, 'Vígjáték': 35, 'Krimi': 80, 'Dokumentum': 99,
           'Dráma': 18, 'Családi': 10751, 'Fantasy': 10765, 'Sci-fi': 10765, 'Misztikus': 9648,
           'Háborús': 10768, 'Western': 37},
}
GENRE_NAMES = {'movie': {28: 'Akció', 12: 'Kaland', 16: 'Animációs', 35: 'Vígjáték', 80: 'Krimi', 99: 'Dokumentum', 18: 'Dráma',
                         10751: 'Családi', 14: 'Fantasy', 36: 'Történelmi', 27: 'Horror', 10402: 'Zenés', 9648: 'Misztikus',
                         10749: 'Romantikus', 878: 'Sci-fi', 10770: 'Tévéfilm', 53: 'Thriller', 10752: 'Háborús', 37: 'Western'},
               'tv': {10759: 'Akció és kaland', 16: 'Animációs', 35: 'Vígjáték', 80: 'Krimi', 99: 'Dokumentum', 18: 'Dráma',
                      10751: 'Családi', 10762: 'Gyerek', 9648: 'Misztikus', 10763: 'Hírek', 10764: 'Valóságshow',
                      10765: 'Sci-fi és fantasy', 10766: 'Szappanopera', 10767: 'Talkshow', 10768: 'Háborús és politikai', 37: 'Western'}}

# list name -> (path, extra params); {m} = movie or tv
LISTS = {
    'popular': ('/{m}/popular', {}),
    'top_rated': ('/{m}/top_rated', {}),
    'trending': ('/trending/{m}/week', {}),
    'now_playing': ('/movie/now_playing', {'region': 'HU'}),
    'upcoming': ('/movie/upcoming', {'region': 'HU'}),
    'on_the_air': ('/tv/on_the_air', {}),
}


def brief(media, r):
    """Metadata from a list entry (no extra request); cast comes later from details."""
    date = r.get('release_date') or r.get('first_air_date') or ''
    names = GENRE_NAMES.get(media, {})
    return {
        'id': r['id'], 'type': media,
        'title': r.get('title') or r.get('name') or '',
        'original': r.get('original_title') or r.get('original_name') or '',
        'year': int(date[:4]) if date[:4].isdigit() else 0,
        'plot': r.get('overview') or '', 'tagline': '',
        'genres': [names[g] for g in r.get('genre_ids') or [] if g in names],
        'cast': [], 'director': [],
        'rating': float(r.get('vote_average') or 0), 'votes': int(r.get('vote_count') or 0),
        'poster': IMG + 'w500' + r['poster_path'] if r.get('poster_path') else '',
        'fanart': IMG + 'w1280' + r['backdrop_path'] if r.get('backdrop_path') else '',
        'runtime': 0, 'seasons': 0, 'release': date,
        'lang': r.get('original_language') or '', 'countries': list(r.get('origin_country') or []),
    }


def browse(client, media, what, page=1, year=0, genre=None):
    """One page (20 titles) of a TMDb list. Returns (items, total_pages)."""
    if what in ('year', 'genre'):
        params = {'language': client.lang, 'page': page, 'include_adult': 'false',
                  'sort_by': 'popularity.desc', 'vote_count.gte': 10}
        if year:
            params['primary_release_year' if media == 'movie' else 'first_air_date_year'] = year
        if genre:
            gid = GENRE_IDS.get(media, {}).get(genre)
            if not gid:
                return [], 0
            params['with_genres'] = gid
        data = client._get('/discover/' + media, **params)
    elif what in ('lang', 'country'):
        params = {'language': client.lang, 'page': page, 'include_adult': 'false',
                  'sort_by': 'popularity.desc', 'vote_count.gte': 5}
        params['with_original_language' if what == 'lang' else 'with_origin_country'] = genre
        if year:
            params['primary_release_year' if media == 'movie' else 'first_air_date_year'] = year
        data = client._get('/discover/' + media, **params)
    elif what == 'similar':
        data = client._get('/%s/%d/recommendations' % (media, int(genre)), language=client.lang, page=page)
    else:
        path, extra = LISTS[what]
        data = client._get(path.format(m=media), language=client.lang, page=page, **extra)
    items = [brief(media, r) for r in data.get('results') or [] if r.get('id') and (r.get('title') or r.get('name'))]
    return items, min(int(data.get('total_pages') or 1), 500)


def providers(client, media, tid, country='HU'):
    """Where the title is officially available in Hungary (JustWatch data via TMDb)."""
    res = (client._get('/%s/%d/watch/providers' % (media, tid)).get('results') or {}).get(country) or {}
    out = {}
    for key, label in (('flatrate', 'Előfizetéssel'), ('free', 'Ingyenes'), ('ads', 'Reklámokkal ingyenes'), ('rent', 'Kölcsönözhető'), ('buy', 'Megvásárolható')):
        names = [p.get('provider_name') for p in res.get(key) or [] if p.get('provider_name')]
        if names:
            out[label] = names
    return out


# Original language (ISO 639-1) and country (ISO 3166-1) names for menus and filters.
LANGS = {'hu': 'magyar', 'en': 'angol', 'de': 'német', 'fr': 'francia', 'it': 'olasz', 'es': 'spanyol', 'pt': 'portugál',
         'pl': 'lengyel', 'cs': 'cseh', 'sk': 'szlovák', 'ro': 'román', 'sr': 'szerb', 'hr': 'horvát', 'sl': 'szlovén',
         'bg': 'bolgár', 'ru': 'orosz', 'uk': 'ukrán', 'el': 'görög', 'tr': 'török', 'nl': 'holland', 'sv': 'svéd',
         'no': 'norvég', 'nb': 'norvég', 'da': 'dán', 'fi': 'finn', 'is': 'izlandi', 'et': 'észt', 'lv': 'lett', 'lt': 'litván',
         'he': 'héber', 'ar': 'arab', 'fa': 'perzsa', 'hi': 'hindi', 'ja': 'japán', 'ko': 'koreai', 'zh': 'kínai',
         'cn': 'kínai (kantoni)', 'th': 'thai', 'id': 'indonéz', 'ga': 'ír', 'ca': 'katalán', 'eu': 'baszk'}
COUNTRIES = {'HU': 'Magyarország', 'US': 'Egyesült Államok', 'GB': 'Egyesült Királyság', 'IE': 'Írország', 'DE': 'Németország',
             'AT': 'Ausztria', 'CH': 'Svájc', 'FR': 'Franciaország', 'BE': 'Belgium', 'NL': 'Hollandia', 'IT': 'Olaszország',
             'ES': 'Spanyolország', 'PT': 'Portugália', 'PL': 'Lengyelország', 'CZ': 'Csehország', 'SK': 'Szlovákia',
             'RO': 'Románia', 'RS': 'Szerbia', 'HR': 'Horvátország', 'SI': 'Szlovénia', 'GR': 'Görögország', 'TR': 'Törökország',
             'SE': 'Svédország', 'NO': 'Norvégia', 'DK': 'Dánia', 'FI': 'Finnország', 'IS': 'Izland', 'EE': 'Észtország',
             'RU': 'Oroszország', 'UA': 'Ukrajna', 'IL': 'Izrael', 'IR': 'Irán', 'IN': 'India', 'JP': 'Japán', 'KR': 'Dél-Korea',
             'CN': 'Kína', 'HK': 'Hongkong', 'TW': 'Tajvan', 'TH': 'Thaiföld', 'AU': 'Ausztrália', 'NZ': 'Új-Zéland',
             'CA': 'Kanada', 'MX': 'Mexikó', 'BR': 'Brazília', 'AR': 'Argentína'}


def person(client, pid):
    """A person's films and series (acting and main crew jobs), newest first."""
    d = client._get('/person/%d' % pid, language=client.lang, append_to_response='combined_credits')
    credits = d.get('combined_credits') or {}
    seen = {}
    for c in (credits.get('cast') or []) + [x for x in credits.get('crew') or [] if x.get('job') in ('Director', 'Screenplay', 'Writer', 'Creator')]:
        media = c.get('media_type')
        if media not in ('movie', 'tv') or not c.get('id'):
            continue
        if media == 'tv' and c.get('character') and re.search(r'\b(self|himself|herself|önmaga)\b', c['character'], re.I) and (c.get('episode_count') or 0) <= 2:
            continue      # one-off talk show appearances
        key = (media, c['id'])
        item = seen.get(key) or brief(media, c)
        role = c.get('character') or {'Director': 'rendező', 'Screenplay': 'forgatókönyv', 'Writer': 'író', 'Creator': 'alkotó'}.get(c.get('job'), '')
        item['credit'] = ', '.join(x for x in [item.get('credit', ''), role] if x)[:80]
        seen[key] = item
    items = sorted(seen.values(), key=lambda m: (m.get('release') or '0000'), reverse=True)
    info = {'name': d.get('name') or '', 'bio': d.get('biography') or '',
            'photo': IMG + 'w500' + d['profile_path'] if d.get('profile_path') else '',
            'born': d.get('birthday') or '', 'place': d.get('place_of_birth') or ''}
    return info, items


# ---- seasons and episodes ---------------------------------------------------

def seasons(client, tid):
    d = client._get('/tv/%d' % tid, language=client.lang)
    out = []
    for s in d.get('seasons') or []:
        n = s.get('season_number')
        if not isinstance(n, int):
            continue
        out.append({'n': n, 'name': s.get('name') or ('%d. évad' % n), 'episodes': s.get('episode_count') or 0,
                    'air': s.get('air_date') or '', 'plot': s.get('overview') or '',
                    'poster': IMG + 'w500' + s['poster_path'] if s.get('poster_path') else ''})
    out.sort(key=lambda s: (s['n'] == 0, s['n']))      # specials last
    return out


def season(client, tid, n):
    d = client._get('/tv/%d/season/%d' % (tid, n), language=client.lang)
    eps = []
    for e in d.get('episodes') or []:
        if not isinstance(e.get('episode_number'), int):
            continue
        eps.append({'e': e['episode_number'], 'name': e.get('name') or '', 'plot': e.get('overview') or '',
                    'still': IMG + 'w300' + e['still_path'] if e.get('still_path') else '',
                    'air': e.get('air_date') or '', 'runtime': (e.get('runtime') or 0) * 60})
    return eps


# ---- recommendations and TMDb account ------------------------------------------

def recommend(client, seeds, exclude=(), limit=40):
    """Titles recommended for several recently watched ones; more seeds agreeing ranks higher."""
    score = {}; items = {}
    for media, tid in seeds[:6]:
        try:
            res = client._get('/%s/%d/recommendations' % (media, tid), language=client.lang).get('results') or []
        except Exception:
            continue
        for rank, r in enumerate(res[:20]):
            if not r.get('id'):
                continue
            key = (media, r['id'])
            if key in exclude:
                continue
            items.setdefault(key, brief(media, r))
            score[key] = score.get(key, 0) + 1.0 + (20 - rank) / 40.0
    best = sorted(score, key=lambda k: -score[k])[:limit]
    return [items[k] for k in best]


def _post(client, path, body, **params):
    headers = {'Accept': 'application/json', 'Content-Type': 'application/json;charset=utf-8', 'User-Agent': 'plugin.video.magyarstream'}
    if len(client.key) > 40:
        headers['Authorization'] = 'Bearer ' + client.key
    else:
        params['api_key'] = client.key
    req = Request(API + path + '?' + urlencode(params), data=json.dumps(body).encode('utf-8'), headers=headers, method='POST')
    with urlopen(req, timeout=client.timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def login(client, username, password):
    """TMDb username + password -> (session_id, account_id, name). The password is not stored."""
    token = client._get('/authentication/token/new')['request_token']
    token = _post(client, '/authentication/token/validate_with_login', {'username': username, 'password': password, 'request_token': token})['request_token']
    session = _post(client, '/authentication/session/new', {'request_token': token})['session_id']
    acc = client._get('/account', session_id=session)
    return session, acc.get('id'), acc.get('username') or username


def watchlist(client, account, session, page=1):
    out = []
    for media, path in (('movie', 'movies'), ('tv', 'tv')):
        d = client._get('/account/%d/watchlist/%s' % (account, path), session_id=session, language=client.lang, sort_by='created_at.desc', page=page)
        out += [brief(media, r) for r in d.get('results') or [] if r.get('id')]
    return out


def set_watchlist(client, account, session, media, tid, on=True):
    return _post(client, '/account/%d/watchlist' % account, {'media_type': media, 'media_id': int(tid), 'watchlist': bool(on)}, session_id=session)


def search_people(client, name):
    d = client._get('/search/person', query=name, language=client.lang, include_adult='false')
    out = []
    for p in d.get('results') or []:
        if not p.get('id'): continue
        known = [k.get('title') or k.get('name') for k in p.get('known_for') or [] if k.get('title') or k.get('name')]
        out.append({'pid': p['id'], 'name': p.get('name') or '', 'dept': p.get('known_for_department') or '',
                    'known': known[:3], 'photo': IMG + 'w185' + p['profile_path'] if p.get('profile_path') else ''})
    return out


# ---- titles in other languages ---------------------------------------------------

LANG_TAGS = {'hu': 'hu-HU', 'de': 'de-DE', 'it': 'it-IT', 'fr': 'fr-FR', 'en': 'en-US', 'es': 'es-ES', 'pl': 'pl-PL',
             'cs': 'cs-CZ', 'sk': 'sk-SK', 'ro': 'ro-RO', 'hr': 'hr-HR', 'sr': 'sr-RS', 'nl': 'nl-NL', 'pt': 'pt-PT'}


def titles_for(client, term):
    """A title typed in Hungarian -> the same title in other languages, e.g.
    'Az élet szép' -> {'it': 'La vita è bella', 'de': 'Das Leben ist schön', ...}.
    Only when TMDb has a title that is exactly the typed one; a plain word gives {}."""
    ct = clean_title(query_title(term))
    if not ct:
        return {}
    res = client._get('/search/multi', query=term, language=client.lang, include_adult='false').get('results') or []
    hit = None
    for r in res[:10]:
        if r.get('media_type') not in ('movie', 'tv'):
            continue
        names = {clean_title(r.get('title') or r.get('name') or ''), clean_title(r.get('original_title') or r.get('original_name') or '')}
        if ct in names:
            hit = r; break
    if not hit:
        return {}
    media = hit['media_type']
    out = {}
    tr = client._get('/%s/%d/translations' % (media, hit['id'])).get('translations') or []
    for t in tr:
        code = t.get('iso_639_1'); data = t.get('data') or {}
        title = data.get('title') or data.get('name')
        if code and title and code not in out:
            out[code] = title
    orig = hit.get('original_title') or hit.get('original_name')
    if orig and hit.get('original_language'):
        out.setdefault(hit['original_language'], orig)
    return out
