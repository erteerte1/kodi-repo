# -*- coding: utf-8 -*-
"""Collecting lists from the local library and trained add-on menus.

Shared by the plugin (with a progress dialog) and the background service
(silently). No UI decisions are made here.
"""
import json, re, time, threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlencode
import xbmc, xbmcaddon, xbmcgui, xbmcvfs
from catalog import *
import tmdb

ID = 'plugin.video.magyarstream'
TITLE = 'Magyar Stream Gyűjtő'
PLUGIN = 'plugin://%s/' % ID
PROFILE = xbmcvfs.translatePath(xbmcaddon.Addon(ID).getAddonInfo('profile'))
WIN = xbmcgui.Window(10000)
RESULTS = 'magyarstream.v5.results'
BUSY = 'magyarstream.v5.busy'
BG = 'magyarstream.v5.bgrunning'
LABELS = {'movies': 'Legfrissebb filmek', 'shows': 'Legfrissebb sorozatok / epizódok', 'search': 'Keresés', 'search_shows': 'Keresés – sorozatok (külön kereső)', 'year': 'Év szerinti lista'}
PROPS = ['title', 'year', 'thumbnail', 'plot', 'showtitle', 'season', 'episode', 'genre']


# ---- settings ---------------------------------------------------------------

def setting(key, default=''):
    try:
        v = xbmcaddon.Addon(ID).getSetting(key)
    except Exception:
        v = ''
    return default if v in ('', None) else v


def setting_int(key, default):
    try:
        return int(float(setting(key, default)))
    except (TypeError, ValueError):
        return default


def setting_bool(key, default):
    v = str(setting(key, '')).lower()
    return default if v == '' else v == 'true'


def limits():
    return {'search': setting_int('pages_search', 10), 'search_first': setting_int('pages_search_first', 2),
            'list': setting_int('pages_list', 3), 'genre': setting_int('pages_genre', 5), 'year': setting_int('pages_year', 5),
            'partial': setting_int('pages_list', 3), 'items': 500}


def tmdb_settings():
    key = setting('tmdb_key', '').strip()
    on = setting_bool('tmdb_enabled', True) and bool(key)
    return on, key, setting('tmdb_lang', 'hu-HU'), setting_int('tmdb_limit', 150)


def label(k):
    return LABELS.get(k) or ('Műfaj: ' + k[6:] if genre_kind(k) else k)


# ---- Kodi helpers -----------------------------------------------------------

def plugin_url(action, **kw):
    return PLUGIN + '?' + urlencode(dict(kw, action=action))


def rpc(method, params=None):
    ans = json.loads(xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}, ensure_ascii=False)))
    if 'error' in ans:
        raise RuntimeError(method + ' – ' + ans['error'].get('message', 'hiba'))
    return ans.get('result', {})


def plugin_rows(video_only=True):
    params = {'type': 'xbmc.python.pluginsource', 'enabled': True, 'properties': ['name', 'version', 'thumbnail']}
    if video_only:
        params['content'] = 'video'
    rows = rpc('Addons.GetAddons', params).get('addons', [])
    return [r for r in rows if isinstance(r, dict) and r.get('addonid') != ID and re.fullmatch(r'[A-Za-z0-9._-]+', r.get('addonid', ''))]


def name(r):
    return r.get('name') or r['addonid']


def sources():
    rows = {r['addonid']: r for r in plugin_rows()}
    selected = set(x for x in read_json(PROFILE, 'manual_sources.json', []) if isinstance(x, str))
    if selected:
        try:
            for r in plugin_rows(False):
                if r['addonid'] in selected:
                    rows.setdefault(r['addonid'], r)
        except Exception:
            pass
    return sorted(rows.values(), key=lambda r: normalized(r.get('name') or r['addonid']))


class Progress:
    """Progress dialog in the UI, silent in the service and in widgets."""
    def __init__(self, heading=None):
        self.dlg = None
        if heading:
            self.dlg = xbmcgui.DialogProgress(); self.dlg.create(TITLE, heading)
        self._lock = threading.Lock()

    def update(self, pct, msg=''):
        if self.dlg:
            with self._lock:
                try: self.dlg.update(max(0, min(100, int(pct))), msg)
                except Exception: pass

    def iscanceled(self):
        try: return bool(self.dlg and self.dlg.iscanceled())
        except Exception: return False

    def close(self):
        if self.dlg:
            try: self.dlg.close()
            except Exception: pass


# ---- local library ----------------------------------------------------------

def _local(typ, v, resume=False):
    id0 = v.get(typ + 'id'); title = v.get('title') or v.get('label')
    if not isinstance(id0, int) or not title:
        return None
    path = 'videodb://tvshows/titles/%d/' % id0 if typ == 'tvshow' else plugin_url('local_play', kind=typ, id=id0, resume='1' if resume else '0')
    return {'source': 'local', 'source_name': 'Saját Kodi-médiatár', 'path': path, 'folder': typ == 'tvshow', 'kind': typ,
            'title': title, 'year': v.get('year', 0) or 0, 'plot': v.get('plot', ''), 'thumb': v.get('thumbnail', ''),
            'showtitle': v.get('showtitle', ''), 'season': v.get('season', -1), 'episode': v.get('episode', -1),
            'genre': v.get('genre') or [], 'local_id': id0}


def local_rows(kind, term=None, resume=False):
    out = []; specs = []
    if kind in ('movies', 'both', 'search'): specs.append(('movie', 'movies'))
    if kind in ('shows', 'both', 'search') and not term: specs.append(('episode', 'episodes'))
    if term and kind in ('shows', 'both', 'search'): specs.append(('tvshow', 'tvshows'))
    for typ, plural in specs:
        props = ['title', 'thumbnail', 'plot', 'genre']
        if typ in ('movie', 'tvshow'): props += ['year']
        if typ == 'episode': props += ['showtitle', 'season', 'episode']
        if resume: props += ['resume']
        if term or resume:
            method = 'VideoLibrary.GetTVShows' if typ == 'tvshow' else 'VideoLibrary.Get' + plural[0].upper() + plural[1:]
        else:
            method = 'VideoLibrary.GetRecentlyAdded' + plural[0].upper() + plural[1:]
        if typ == 'episode': props = [p for p in props if p != 'genre']
        par = {'properties': props, 'limits': {'start': 0, 'end': 100}}
        if term: par['filter'] = {'field': 'title', 'operator': 'contains', 'value': term}
        if resume: par['filter'] = {'field': 'inprogress', 'operator': 'true', 'value': ''}
        try:
            rows = rpc(method, par).get(plural, [])
        except Exception:
            if not resume: raise
            try:
                par.pop('filter', None); rows = rpc(method, par).get(plural, [])
            except Exception:
                continue
        for v in rows:
            if resume and not (v.get('resume') or {}).get('position', 0) > 0:
                continue
            r = _local(typ, v, resume)
            if r: out.append(r)
    return out


def local_filtered(media, flt):
    typ, plural, method = ('movie', 'movies', 'VideoLibrary.GetMovies') if media == 'movies' else ('tvshow', 'tvshows', 'VideoLibrary.GetTVShows')
    res = rpc(method, {'properties': ['title', 'thumbnail', 'plot', 'year', 'genre'], 'filter': flt, 'limits': {'start': 0, 'end': 500}})
    return [r for r in (_local(typ, v) for v in res.get(plural, [])) if r]


# ---- add-on directories -----------------------------------------------------

def fetch_route(r, path, row_kind, limit, progress=None, caption='', stop=None):
    """Follow the add-on's own paging. stop(page_rows) -> True ends paging early."""
    rs = []; page = path; seen = set(); pages = 0
    lang = source_lang(PROFILE, r['addonid'], name(r)); misses = 0
    while page and pages < limit and len(rs) < limits()['items']:
        if progress and progress.iscanceled(): break
        seen.add(page); pages += 1
        if progress: progress.update(-1, '%s – %s – %d. oldal' % (name(r), caption, pages))
        files = rpc('Files.GetDirectory', {'directory': page, 'media': 'video', 'properties': PROPS, 'limits': {'start': 0, 'end': 200}}).get('files')
        if not isinstance(files, list):
            if pages == 1: raise RuntimeError('nincs lista')
            break
        got = [v for v in (remote_row(r['addonid'], name(r), x, row_kind) for x in files) if v]
        if lang != 'hu':
            for v in got: v['src_lang'] = lang       # TMDb matches its titles in this language
        rs.extend(got)
        page = next_page(r['addonid'], files, page, seen)
        # stop only after two pages in a row without a matching title: some add-ons
        # list original (e.g. English) titles first, then the Hungarian ones
        misses = (misses + 1) if (stop and stop(got)) else 0
        if page and misses >= 2:
            return rs, pages, ' (leállt: két oldalon át nem volt egyező cím)'
    return rs, pages, ' (további oldalak is lennének)' if page else ''


def run_jobs(jobs, progress):
    """jobs: list of (caption, callable -> (rows, report line)). Optional parallelism."""
    out = []; report = []
    if not jobs: return out, report
    parallel = setting_bool('parallel', True) and len(jobs) > 1
    total = len(jobs)

    class Step:   # per-job progress that keeps the overall percentage
        def __init__(self, i): self.i = i
        def update(self, _pct, msg): progress.update(int(self.i * 100 / total), msg)
        def iscanceled(self): return progress.iscanceled()

    if parallel:
        # Different add-ons at the same time; a slow one does not hold up the rest.
        workers = min(3, total)
        budget = max(10, setting_int('timeout', 30)) * ((total + workers - 1) // workers)
        results = [None] * total
        ex = ThreadPoolExecutor(max_workers=workers)
        futs = {ex.submit(fn, Step(i)): i for i, (cap, fn) in enumerate(jobs)}
        done = 0
        try:
            for f in as_completed(futs, timeout=budget):
                i = futs[f]; done += 1
                progress.update(int(done * 100 / total), jobs[i][0])
                try: results[i] = f.result()
                except Exception: results[i] = ([], jobs[i][0] + ': lekérési hiba vagy nem kompatibilis menüpont')
                if progress.iscanceled(): break
        except Exception:      # time budget used up
            pass
        try: ex.shutdown(wait=False, cancel_futures=True)
        except TypeError: ex.shutdown(wait=False)        # Python 3.8 (Kodi 19)
        for i, res in enumerate(results):
            if res is None:
                res = ([], jobs[i][0] + ': túl lassan válaszolt, kimaradt (időkorlát: Beállítások → Listák)')
            out.extend(res[0]); report.append(res[1])
    else:
        for i, (cap, fn) in enumerate(jobs):
            if progress.iscanceled(): report.append('Megszakítva – részleges lista'); break
            progress.update(int(i * 100 / total), cap)
            try:
                rows, line = fn(Step(i))
            except Exception:
                rows, line = [], cap + ': lekérési hiba vagy nem kompatibilis menüpont'
            out.extend(rows); report.append(line)
    return out, report


def _local_part(fn, out, report):
    try:
        rows = fn(); out.extend(rows); report.append('Saját Kodi-médiatár: %d elem' % len(rows))
    except Exception:
        report.append('Saját Kodi-médiatár: lekérési hiba')


TRANS = 'magyarstream.v5.titles'


def translated_titles(term):
    """The typed title in other languages (TMDb), remembered for this Kodi session."""
    on, key, lang, _ = tmdb_settings()
    if not on or not setting_bool('translate_search', True):
        return {}
    try: store = json.loads(WIN.getProperty(TRANS) or '{}')
    except ValueError: store = {}
    k = normalized(term)
    if k in store:
        return store[k]
    try:
        titles = tmdb.titles_for(tmdb.Client(key, lang), term)
    except Exception as e:
        xbmc.log('%s: fordított címek: %s' % (ID, e), xbmc.LOGWARNING)
        return {}
    store[k] = titles
    WIN.setProperty(TRANS, json.dumps(dict(list(store.items())[-50:]), ensure_ascii=False))
    return titles


def collect_main(kind, term=None, only=None, progress=None, deep=False):
    out = []; report = []; L = limits()
    if only is None:
        _local_part(lambda: local_rows(kind, term), out, report)
    cfg = routes(PROFILE); jobs = []; missing = []; off = []
    flags = source_flags(PROFILE)
    srcs = [r for r in sources() if only is None or r['addonid'] == only]
    langs = {r['addonid']: source_lang(PROFILE, r['addonid'], name(r), flags) for r in srcs}
    titles = translated_titles(term) if kind == 'search' and term and any(l != 'hu' for l in langs.values()) else {}
    for r in srcs:
        if only is None and not source_on(PROFILE, r['addonid'], 'search' if kind == 'search' else 'lists', flags):
            off.append(name(r)); continue
        t_src = titles.get(langs[r['addonid']]) if kind == 'search' and langs[r['addonid']] != 'hu' else None
        t_src = t_src or term
        plan = directory_jobs(cfg.get(r['addonid'], {}), kind, t_src)
        if not plan: missing.append(name(r))
        note = ' (keresve: „%s”)' % t_src if t_src != term else ''
        # Search: stop paging an add-on once a page has no title containing the word.
        stop = (lambda page_rows, t=t_src: not any(relevance([v], t) > 0 for v in page_rows)) if kind == 'search' else None
        for k, p, partial in plan:
            def fn(step, r=r, k=k, p=p, partial=partial, t_src=t_src, note=note, stop=stop):
                srch = k in ('search', 'search_shows')
                lim = L['partial'] if partial else ((L['search'] if deep else L['search_first']) if srch else L['list'])
                rs, pages, more = fetch_route(r, p, 'search' if srch else k, lim, step, LABELS[k], stop=stop)
                if partial:
                    total = len(rs); rs = [v for v in rs if matches_title(v, t_src)]
                    return rs, '%s: %d találat / %d átnézett elem, %d oldal – részleges keresés a betanított %s listában%s%s' % (name(r), len(rs), total, pages, LABELS[k].lower(), more, note)
                return rs, '%s: %d átadható elem, %d oldal%s%s' % (name(r), len(rs), pages, more, note)
            jobs.append((name(r) + ' – ' + LABELS[k], fn))
    rows, lines = run_jobs(jobs, progress)
    out.extend(rows); report.extend(lines)
    if missing: report.append('Nincs beállítva ehhez a listához: ' + ', '.join(missing))
    if off: report.append('Kikapcsolva ehhez (Szolgáltatások → addon): ' + ', '.join(off))
    return out, report


def collect_genre(media, genre, progress):
    out = []; report = []; L = limits()
    _local_part(lambda: local_filtered(media, {'or': [{'field': 'genre', 'operator': 'contains', 'value': n} for n in GENRES[genre]]}), out, report)
    cfg = routes(PROFILE); jobs = []; missing = []
    flags = source_flags(PROFILE)
    for r in sources():
        if not source_on(PROFILE, r['addonid'], 'lists', flags): continue
        c = cfg.get(r['addonid'], {})
        if not c.get('genre:' + genre) and not c.get(media): missing.append(name(r))
        for p in c.get('genre:' + genre, []):
            def fn(step, r=r, p=p):
                rs, pages, more = fetch_route(r, p, media, L['genre'], step, genre)
                return rs, '%s: %d elem a betanított „%s” menüpontból, %d oldal%s' % (name(r), len(rs), genre, pages, more)
            jobs.append((name(r) + ' – ' + genre, fn))
        for p in c.get(media, []):
            def fn(step, r=r, p=p):
                rs, pages, more = fetch_route(r, p, media, L['list'], step, LABELS[media])
                for v in rs: v['_filter'] = 1
                return rs, '%s: %d elem a %s listában, műfaj szerint szűrve, %d oldal%s' % (name(r), len(rs), LABELS[media].lower(), pages, more)
            jobs.append((name(r) + ' – ' + LABELS[media], fn))
    rows, lines = run_jobs(jobs, progress)
    enrich(rows, media, progress)   # TMDb genres let untagged list items be sorted in
    matched = 0
    for v in rows:
        if v.pop('_filter', None):
            if not genre_matches(v, genre): continue
            matched += 1
        out.append(v)
    report.extend(lines)
    if any('szűrve' in l for l in lines): report.append('Műfaji egyezés a friss listákban összesen: %d' % matched)
    if missing: report.append('Nincs műfaji vagy friss lista beállítva: ' + ', '.join(missing))
    return out, report, True


def year_span(term):
    a, _, b = str(term).partition('-'); a = int(a); b = int(b or a)
    return a, b


def collect_year(media, term, progress):
    y0, y1 = year_span(term); out = []; report = []; L = limits()
    flt = {'and': [{'field': 'year', 'operator': 'greaterthan', 'value': str(y0 - 1)}, {'field': 'year', 'operator': 'lessthan', 'value': str(y1 + 1)}]}
    _local_part(lambda: local_filtered(media, flt), out, report)
    cfg = routes(PROFILE); jobs = []; missing = []
    years = list(range(y1, y0 - 1, -1))
    flags = source_flags(PROFILE)
    for r in sources():
        if not source_on(PROFILE, r['addonid'], 'lists', flags): continue
        c = cfg.get(r['addonid'], {})
        if not c.get('year') and not c.get(media): missing.append(name(r))
        for t in c.get('year', []):
            for y in years:
                def fn(step, r=r, t=t, y=y):
                    rs, pages, more = fetch_route(r, render(t, str(y)), media, L['year'] if y0 == y1 else 1, step, str(y))
                    rs = [v for v in rs if not v.get('year') or y0 <= v['year'] <= y1]
                    return rs, '%s – %d: %d elem a betanított év szerinti listából, %d oldal%s' % (name(r), y, len(rs), pages, more)
                jobs.append(('%s – %d' % (name(r), y), fn))
        for p in c.get(media, []):
            def fn(step, r=r, p=p):
                rs, pages, more = fetch_route(r, p, media, L['list'], step, LABELS[media])
                for v in rs: v['_filter'] = 1
                return rs, '%s: %d elem a %s listában, évszám szerint szűrve, %d oldal%s' % (name(r), len(rs), LABELS[media].lower(), pages, more)
            jobs.append((name(r) + ' – ' + LABELS[media], fn))
    rows, lines = run_jobs(jobs, progress)
    enrich(rows, media, progress)
    for v in rows:
        if v.pop('_filter', None):
            if not (y0 <= row_year(v) <= y1): continue
        out.append(v)
    report.extend(lines)
    if missing: report.append('Nincs év szerinti vagy friss lista beállítva: ' + ', '.join(missing))
    return out, report, True


def enrich(rows, hint, progress=None, rank=None):
    on, key, lang, lim = tmdb_settings()
    if not on or not rows: return ''
    order = rows
    if rank:   # spend the lookup budget on the most relevant titles first
        order = sorted(rows, key=lambda r: -relevance([r], rank))
    try:
        n, found = tmdb.enrich_rows(order, PROFILE, key, lang, hint=hint, limit=lim, progress=progress)
        return 'TMDb: %d cím azonosítva / %d lekérdezett' % (found, n)
    except Exception as e:
        xbmc.log('%s: TMDb hiba – %s' % (ID, e), xbmc.LOGWARNING)
        return 'TMDb: nem érhető el (%s)' % type(e).__name__


def collect(kind, term=None, only=None, progress=None):
    progress = progress or Progress()
    if kind in ('year_movies', 'year_shows'):
        out, report, _ = collect_year(kind[5:], term, progress); return out, report
    if kind in ('genre_movies', 'genre_shows'):
        out, report, _ = collect_genre(kind[6:], term, progress); return out, report
    deep = kind == 'search_deep'
    if deep: kind = 'search'
    out, report = collect_main(kind, term, only, progress, deep)
    if kind == 'search':
        report.insert(0, ('Mélyebb keresés: legfeljebb %d oldal' if deep else 'Gyors keresés: legfeljebb %d oldal addononként; mélyebb keresés a lista alján') % (limits()['search'] if deep else limits()['search_first']))
    hint = {'movies': 'movies', 'shows': 'shows'}.get(kind)
    line = enrich(out, hint, progress, rank=term if kind == 'search' else None)
    if line: report.append(line)
    return out, report


# ---- session cache of finished lists ---------------------------------------

def results_key(kind, term=None, only=None):
    return json.dumps([kind, history_key(term) if term else '', only or ''], ensure_ascii=False)


DISK_KINDS = ('movies', 'shows', 'both')      # kept on disk, so they are there right after a restart
DISK_FILE = 'list_cache.json'


def _store():
    raw = WIN.getProperty(RESULTS)
    if not raw:
        disk = read_json(PROFILE, DISK_FILE, {})
        if isinstance(disk, dict) and disk:
            WIN.setProperty(RESULTS, json.dumps(disk, ensure_ascii=False))
            return disk
    try: s = json.loads(raw or '{}')
    except ValueError: s = {}
    return s if isinstance(s, dict) else {}


def _save_disk(store):
    keep = {}
    for k, v in store.items():
        try:
            if json.loads(k)[0] not in DISK_KINDS: continue
        except (ValueError, IndexError):
            continue
        rows = []
        for r in v.get('rows', []):
            m = r.get('tmdb')
            if m and m.get('cast'):
                r = dict(r, tmdb=dict(m, cast=m['cast'][:4]))
            rows.append(r)
        keep[k] = dict(v, rows=rows)
    try: write_json(PROFILE, DISK_FILE, keep)
    except OSError: pass


def cached_collect(kind, term=None, only=None, progress_heading=None, force=False):
    key = results_key(kind, term, only)
    store = _store(); hit = store.get(key)
    ttl = setting_int('cache_hours', 12) * 3600
    if not force and isinstance(hit, dict) and time.time() - hit.get('t', 0) < ttl:
        return hit['rows'], hit['report'], key, True
    prog = Progress(progress_heading)
    started = time.time()
    WIN.setProperty(BUSY, '%d' % started)       # the background refresh waits meanwhile
    xbmc.log('%s: lekérés indul – %s %s%s' % (ID, kind, term or '', ' (háttér)' if not progress_heading else ''), xbmc.LOGINFO)
    try:
        rows, report = collect(kind, term, only, prog)
    except Exception as e:
        xbmc.log('%s: lekérés hiba – %s %s: %s: %s' % (ID, kind, term or '', type(e).__name__, e), xbmc.LOGERROR)
        raise
    finally:
        prog.close()
        if WIN.getProperty(BUSY) == '%d' % started: WIN.clearProperty(BUSY)
    xbmc.log('%s: lekérés kész – %s %s: %d elem, %.1f mp' % (ID, kind, term or '', len(rows), time.time() - started), xbmc.LOGINFO)
    store = _store(); store.pop(key, None)
    store[key] = {'t': time.time(), 'rows': rows, 'report': report}
    store = dict(list(store.items())[-10:])
    WIN.setProperty(RESULTS, json.dumps(store, ensure_ascii=False))
    if kind in DISK_KINDS: _save_disk(store)
    return rows, report, key, False


def drop_results(key):
    store = _store(); store.pop(key, None); WIN.setProperty(RESULTS, json.dumps(store, ensure_ascii=False))
    _save_disk(store)


def drop_all():
    WIN.clearProperty(RESULTS)
    try: write_json(PROFILE, DISK_FILE, {})
    except OSError: pass
