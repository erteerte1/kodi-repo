# -*- coding: utf-8 -*-
"""STVR – a szlovák közmédia (Slovenská televízia a rozhlas) archívuma és élő adásai.

Források: www.stvr.sk (archívum-lista, epizódlista JSON, lejátszó JSON, WebVTT-feliratok).
Ha egy adáshoz van szlovák felirat, betölti, és jelzi a „Magyar felirat automatikusan” szolgáltatásnak,
amely magyarra fordítja.
"""
import html
import json
import os
import re
import threading
import time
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
ADDON_ID = 'plugin.video.stvr'
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
BASE = 'https://www.stvr.sk'
PLAYER_Q = 'b=mozilla&p=win&v=97&f=0&d=1'
LETTERS = list('9abcdefghijklmnopqrstuvwxyz')
CATEGORIES = ['Filmy', 'Seriály', 'Zábava', 'Spravodajstvo', 'Publicistika', 'Šport', 'Dokument', 'Hudba',
              'Vzdelávanie', 'Náboženstvo', 'Umenie']
CAT_HU = {'Filmy': 'Filmek', 'Seriály': 'Sorozatok', 'Zábava': 'Szórakozás', 'Spravodajstvo': 'Hírek',
          'Publicistika': 'Közélet, magazinok', 'Šport': 'Sport', 'Dokument': 'Dokumentumfilmek', 'Hudba': 'Zene',
          'Vzdelávanie': 'Ismeretterjesztés', 'Náboženstvo': 'Vallás', 'Umenie': 'Művészet'}
LIVE = [(1, 'Jednotka'), (2, 'Dvojka'), (3, ':24 (hírcsatorna)'), (4, 'Šport'), (15, 'Šport 2'),
        (6, 'Trojka'), (5, 'NR SR (parlament)')]
HUNGARIAN = [('16917', 'Hírek', 'A szlovák közmédia magyar nyelvű hírműsora'),
             ('23170', 'Aby si vedel / Csak hogy tudd', 'Magyar nyelvű magazin')]
SUB_DIR = 'special://temp/stvr/'
PAGE = 40


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('STVR', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def http(url, timeout=15):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': BASE + '/'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def add_item(label, url, plot='', icon=None, folder=True, playable=False, date=None, duration=None, cm=None):
    li = xbmcgui.ListItem(label)
    if cm:
        li.addContextMenuItems(cm)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON, 'fanart': icon or ''})
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot)
    if date:
        try:
            tag.setFirstAired(date)
        except Exception:
            pass
    if duration:
        try:
            tag.setDuration(int(duration))
        except Exception:
            pass
    if playable:
        li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def parallel(func, keys, timeout=25):
    out = {}

    def work(k):
        try:
            out[k] = func(k)
        except Exception as e:
            log('%s: %r' % (k, e), xbmc.LOGWARNING)
    threads = [threading.Thread(target=work, args=(k,)) for k in keys]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(timeout)
    return out


# ---------------------------------------------------------------- katalógus (műsorok kategóriánként és betűnként)
_ITEM_RX = re.compile(r'data-series-id="(\d+)".*?href="/televizia/archiv/\d+(?:/\d+)?"\s+data-item-name="([^"]*)"'
                      r'.*?<img src="([^"]+)"', re.S)
SLUG = {'Filmy': 'filmy', 'Seriály': 'serialy', 'Zábava': 'zabava', 'Spravodajstvo': 'spravodajstvo',
        'Publicistika': 'publicistika', 'Šport': 'sport', 'Dokument': 'dokument', 'Hudba': 'hudba',
        'Vzdelávanie': 'vzdelavanie', 'Náboženstvo': 'nabozenstvo', 'Umenie': 'umenie'}


def cache_path(key):
    return xbmcvfs.translatePath('special://profile/addon_data/plugin.video.stvr/cache/%s.json' % key)


def cached(key, maxage=86400):
    try:
        with open(cache_path(key), encoding='utf-8') as f:
            d = json.load(f)
        if time.time() - d.get('ts', 0) < maxage:
            return d['items']
    except Exception:
        pass
    return None


def store(key, items):
    try:
        path = cache_path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'ts': time.time(), 'items': items}, f)
    except Exception as e:
        log('cache: %r' % e, xbmc.LOGWARNING)


def cat_letter(job):
    """Egy kategória egy betűje: [{id, name, img, cat}]. job = (kategória, betű[, tartalomszűrő]);
    betű None = a szűrt lista első oldala; tartalomszűrő: 'kids' (Pre deti) vagy 'eu' (Európska tvorba)."""
    cat, letter = job[0], job[1]
    content = job[2] if len(job) > 2 else ''
    key = '%s_%s%s' % (SLUG[cat], letter or 'osszes', '_' + content if content else '')
    items = cached(key)
    if items is not None:
        return items
    q = []
    if letter:
        q.append('l=%s' % letter)
    if content:
        q.append('content=%s' % content)
    page = http('%s/televizia/archiv/%s?%s' % (BASE, SLUG[cat], '&'.join(q)))
    items, seen = [], set()
    for sid, name, img in _ITEM_RX.findall(page):
        if sid not in seen:
            seen.add(sid)
            items.append({'id': sid, 'name': html.unescape(name).strip(), 'img': img, 'cat': cat})
    store(key, items)
    return items


def collect(jobs):
    prog = xbmcgui.DialogProgressBG()
    prog.create('STVR', 'Műsorlista betöltése…')
    try:
        res = parallel(cat_letter, jobs)
    finally:
        prog.close()
    out, seen = [], set()
    for j in jobs:
        for it in res.get(j) or []:
            if it['id'] not in seen:
                seen.add(it['id'])
                out.append(it)
    return sorted(out, key=lambda i: norm(i['name']))


def clear_cache():
    folder = os.path.dirname(cache_path('x'))
    n = 0
    if os.path.isdir(folder):
        for f in os.listdir(folder):
            try:
                os.remove(os.path.join(folder, f))
                n += 1
            except Exception:
                pass
    return n


def add_series(it, show_cat=False):
    label = it['name']
    if show_cat:
        label += '  ' + grey(CAT_HU.get(it['cat'], it['cat']))
    add_item(label, url_for(m='series', s=it['id'], n=it['name']), CAT_HU.get(it['cat'], it['cat']), it['img'])


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'Jednotka, Dvojka, :24, Šport, Trojka, NR SR')
    add_item('[B]Magyar nyelvű adások[/B]', url_for(m='hungarian'), 'Hírek, Csak hogy tudd')
    add_item('[B]Gyerekműsorok[/B]', url_for(m='kids'), 'Mesék, gyereksorozatok, gyerekfilmek (Pre deti)')
    add_item('[B]Kategóriák[/B]', url_for(m='cats'), 'Filmek, sorozatok, gyerekműsorok, európai alkotások, sport…')
    add_item('[B]Betűrendben[/B]', url_for(m='letters'), 'Az archívum összes műsora A–Z')
    add_item('[B]Keresés[/B]', url_for(m='search'), 'Műsor keresése név szerint, a korábbi keresésekkel')
    busy = xbmcgui.Window(10000).getProperty('stvr.download.busy')
    if busy:
        add_item('[COLOR orange]Letöltés folyamatban: %s – leállítás[/COLOR]' % busy, url_for(m='download_stop'),
                 'A letöltés a háttérben fut; ide kattintva leállítható', folder=False)
    add_item(grey('Letöltési beállítások (mappa, minőség)'), url_for(m='settings'),
             'Adás letöltése: egy rész helyi menüjében (hosszan nyomott OK / menügomb) „Letöltés”', folder=False)
    add_item(grey('Műsorlista frissítése'), url_for(m='refresh'),
             'A letöltött műsorlistákat naponta magától is frissíti', folder=False)
    end('files')


def live_menu():
    def info(c):
        return json.loads(http('%s/json/live5f.json?c=%d&%s' % (BASE, c, PLAYER_Q))).get('clip') or {}
    res = parallel(info, [c for c, _ in LIVE], 12)
    for c, name in LIVE:
        clip = res.get(c) or {}
        now = clip.get('series') or clip.get('title') or ''
        label = '[B]%s[/B]' % name + ('  ' + grey(now) if now else '')
        plot = now
        if clip.get('dateTimeStart'):
            plot = '%s\n%s – %s' % (now, clip['dateTimeStart'][11:16], (clip.get('dateTimeStop') or '')[11:16])
        add_item(label, url_for(m='play_live', c=c, n=name), plot, clip.get('image'), folder=False, playable=True)
    end('videos')


def hungarian():
    for sid, name, plot in HUNGARIAN:
        add_item(name, url_for(m='series', s=sid, n=name), plot)
    end('files')


CONTENT_HU = {'kids': 'gyerekműsorok', 'eu': 'európai alkotások'}
KIDS_CATS = ['Seriály', 'Filmy', 'Vzdelávanie', 'Dokument', 'Publicistika', 'Zábava', 'Hudba', 'Umenie',
             'Náboženstvo', 'Šport', 'Spravodajstvo']


def cats_menu(content=''):
    if not content:
        add_item('[B]Gyerekműsorok (Pre deti)[/B]', url_for(m='kids'), 'Mesék, gyereksorozatok, gyerekfilmek, ismeretterjesztés')
        add_item('[B]Európai alkotások (Európska tvorba)[/B]', url_for(m='cats', x='eu'),
                 'Az európai gyártású műsorok kategóriánként')
    for cat in CATEGORIES:
        add_item(CAT_HU[cat], url_for(m='cat', c=cat, x=content), cat)
    end('files')


def cat_menu(cat, content=''):
    add_item('[B]Mind (A–Z)[/B]', url_for(m='cat_all', c=cat, x=content),
             'A kategória összes műsora (első alkalommal lassabb)')
    for l in LETTERS:
        add_item('0–9' if l == '9' else l.upper(), url_for(m='cat_letter', c=cat, l=l, x=content))
    end('files')


def kids_list():
    """Az összes gyerekműsor: kategóriánként a szűrt lista, a teli (20-as) oldalaknál betűnként is."""
    first = collect_raw([(c, None, 'kids') for c in KIDS_CATS])
    full = [c for c in KIDS_CATS if len(first.get((c, None, 'kids')) or []) >= 20]
    more = collect_raw([(c, l, 'kids') for c in full for l in LETTERS]) if full else {}
    out, seen = [], set()
    for res in (first, more):
        for its in res.values():
            for it in its or []:
                if it['id'] not in seen:
                    seen.add(it['id'])
                    out.append(it)
    for it in sorted(out, key=lambda i: norm(i['name'])):
        add_series(it, show_cat=True)
    if not out:
        add_item(grey('Most nem találok gyerekműsort'), url_for(m='noop'), folder=False)
    end('tvshows')


def collect_raw(jobs):
    prog = xbmcgui.DialogProgressBG()
    prog.create('STVR', 'Műsorlista betöltése…')
    try:
        return parallel(cat_letter, jobs)
    finally:
        prog.close()


def cat_list(cat, letter=None, content=''):
    jobs = [(cat, letter, content)] if letter else [(cat, l, content) for l in LETTERS]
    items = collect(jobs)
    for it in items:
        add_series(it)
    if not items:
        add_item(grey('Itt most nincs műsor'), url_for(m='noop'), folder=False)
    end('tvshows')


def letters_menu():
    for l in LETTERS:
        add_item('0–9' if l == '9' else l.upper(), url_for(m='letter', l=l))
    end('files')


def letter_list(letter):
    items = collect([(c, letter) for c in CATEGORIES])
    for it in items:
        add_series(it, show_cat=True)
    if not items:
        add_item(grey('Erre a betűre nincs műsor'), url_for(m='noop'), folder=False)
    end('tvshows')


HIST_MAX = 40


def hist_path():
    return xbmcvfs.translatePath('special://profile/addon_data/plugin.video.stvr/keresesek.json')


def hist_load():
    try:
        with open(hist_path(), encoding='utf-8') as f:
            return [h for h in json.load(f) if isinstance(h, str)]
    except Exception:
        return []


def hist_save(items):
    try:
        path = hist_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(items[:HIST_MAX], f, ensure_ascii=False)
    except Exception as e:
        log('előzmények: %r' % e, xbmc.LOGWARNING)


def hist_add(q):
    items = [h for h in hist_load() if norm(h) != norm(q)]
    hist_save([q] + items)


def hist_remove(q):
    hist_save([h for h in hist_load() if h != q])


def search_menu():
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Műsor keresése a szlovák cím elejére vagy egy szavára')
    hist = hist_load()
    for q in hist:
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés – a helyi menüben törölhető', cm=[
            ('Szerkesztés és új keresés', 'Container.Update(%s)' % url_for(m='search_new', q=q)),
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    if hist:
        add_item(grey('Előzmények törlése'), url_for(m='hist_clear'), 'Az összes korábbi keresés törlése',
                 folder=False)
    end('files')


def search(q=None, default=''):
    if q is None:
        q = xbmcgui.Dialog().input('Műsor keresése (a szlovák cím eleje vagy egy szava)', default)
        q = (q or '').strip()
        if not q:
            return end()
    hist_add(q)
    nq = norm(q).strip()
    first = nq[0] if nq[0].isalpha() else '9'
    # a cím első betűje szerinti lista, plusz amit a doboz korábban már letöltött
    items = collect([(c, first) for c in CATEGORIES])
    folder = os.path.dirname(cache_path('x'))
    extra = []
    if os.path.isdir(folder):
        for f in os.listdir(folder):
            try:
                with open(os.path.join(folder, f), encoding='utf-8') as fh:
                    extra += json.load(fh).get('items') or []
            except Exception:
                pass
    seen = set()
    for it in sorted(items + extra, key=lambda i: norm(i['name'])):
        if nq in norm(it['name']) and it['id'] not in seen:
            seen.add(it['id'])
            add_series(it, show_cat=True)
    if not seen:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('tvshows')


def norm(s):
    import unicodedata
    s = unicodedata.normalize('NFKD', s.lower())
    return ''.join(c for c in s if not unicodedata.combining(c))


def series(sid, name, page=1):
    data = json.loads(http('%s/json/tv/archiv?e=1&archive=1&s=%s&p=%d&l=%d&o=desc' % (BASE, sid, page, PAGE)))
    progs = data.get('program') or []
    for p in progs:
        air = p.get('air') or ''
        title = p.get('name') or name
        sub = (p.get('subtitle') or '').strip()
        label = '%s  %s' % (grey(air[:10].replace('-', '.') + '.'), title + (' – ' + sub if sub else ''))
        plot = re.sub(r'<[^>]+>', '', p.get('synopsis') or p.get('description') or '')
        dl = url_for(m='download', s=sid, id=p.get('ID'), n=title, t=sub, d=air[:10])
        add_item(label, url_for(m='play', s=sid, id=p.get('ID'), n=title, t=sub, d=air[:10]),
                 html.unescape(plot), p.get('image'), folder=False, playable=True, date=air[:10],
                 cm=[('Letöltés', 'RunPlugin(%s)' % dl),
                     ('Letöltés leállítása', 'RunPlugin(%s)' % url_for(m='download_stop'))])
    total = int((data.get('paging') or {}).get('results') or 0)
    if page * PAGE < total:
        add_item('[B]Régebbi adások »[/B]  ' + grey('%d / %d' % (page * PAGE, total)),
                 url_for(m='series', s=sid, n=name, p=page + 1))
    if not progs:
        add_item(grey('Ennek a műsornak most nincs megnézhető része'), url_for(m='noop'), folder=False)
    end('episodes')


# ---------------------------------------------------------------- lejátszás
def player_json(series_id, vid):
    embed = http('%s/embed/archive/%s/%s' % (BASE, series_id, vid))
    m = re.search(r'var\s+url\s*=\s*"([^"]+)"\s*\+\s*ruurl', embed)
    if not m:
        raise RuntimeError('nem találom a lejátszó adatait')
    data = json.loads(http('https:%s%s' % (m.group(1), PLAYER_Q)))
    return (data.get('playlist') or [data.get('clip') or {}])[0]


def fetch_subtitles(clip, vid):
    """A műsor WebVTT-feliratai helyi fájlba: [(fájl, nyelv)]."""
    tracks = ((clip.get('subtitles') or {}).get('tracks')) or []
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):                      # a régi feliratokat elengedjük
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    out = []
    for t in tracks:
        src = t.get('src') or ''
        if not src:
            continue
        lang = (t.get('lang') or 'sk').lower()
        path = os.path.join(folder, '%s.%s.vtt' % (vid, lang))
        try:
            text = http(urllib.parse.urljoin(BASE, src))
            if 'WEBVTT' not in text[:20]:
                continue
            with open(path, 'w', encoding='utf-8') as f:
                f.write(text)
            out.append((path, lang))
        except Exception as e:
            log('felirat %s: %r' % (src, e), xbmc.LOGWARNING)
    return out


def announce(path, lang, series_name, title, **extra):
    """Jelzés a „Magyar felirat automatikusan” szolgáltatásnak: ebből fordíthat magyarra."""
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps(dict({
        'addon': ADDON_ID, 'kind': 'stvr', 'path': path, 'lang': lang, 'series': series_name,
        'season': None, 'episode': None, 'title': title, 'stream': STREAM['url'], 'ts': time.time()}, **extra)))


STREAM = {'url': ''}


def resolve(src, title, subs=None, plot=''):
    ia = has_addon('inputstream.adaptive')
    hdr = 'User-Agent=%s&Referer=%s' % (urllib.parse.quote(UA), urllib.parse.quote(BASE + '/'))
    li = xbmcgui.ListItem(title, path=src if ia else src + '|' + hdr)
    li.setMimeType('application/vnd.apple.mpegurl')
    li.setContentLookup(False)
    tag = li.getVideoInfoTag()
    tag.setTitle(title)
    if plot:
        tag.setPlot(plot)
    if ia:
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
    if subs:
        li.setSubtitles([p for p, _ in subs])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def play(sid, vid, name, sub, day):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')     # az előző műsor jelzése ne maradjon
    clip = player_json(sid, vid)
    src = ((clip.get('sources') or [{}])[0]).get('src')
    if not src:
        raise RuntimeError('ehhez a részhez nincs lejátszható forrás (lehet, hogy csak Szlovákiából nézhető)')
    title = name + (' – ' + sub if sub else '')
    STREAM['url'] = src
    subs = fetch_subtitles(clip, vid)
    full = ('%s %s' % (title, day.replace('-', '.'))).strip()
    # dátummal, hogy a magyar fordítás a Felirat mappában külön fájlba kerüljön
    if subs:
        announce(subs[0][0], subs[0][1], name, full)
    elif not ((clip.get('subtitles') or {}).get('tracks')):
        # nincs felirata: a PC-n futó Feliratgyár leírhatja a hangból
        announce('', 'sk', name, full, archive='/archive/%s/%s' % (sid, vid),
                 about=re.sub(r'<[^>]+>', ' ', html.unescape(clip.get('description') or ''))[:600])
    resolve(src, title, subs, clip.get('description') or '')


def play_live(c, name):
    clip = json.loads(http('%s/json/live5f.json?c=%s&%s' % (BASE, c, PLAYER_Q))).get('clip') or {}
    src = ((clip.get('sources') or [{}])[0]).get('src')
    if not src:
        raise RuntimeError('az élő adás most nem érhető el')
    subs = fetch_subtitles(clip, 'live%s' % c)
    resolve(src, '%s – %s' % (name, clip.get('series') or ''), subs)


# ---------------------------------------------------------------- router
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'live':
            live_menu()
        elif m == 'hungarian':
            hungarian()
        elif m == 'cats':
            cats_menu(p.get('x', ''))
        elif m == 'kids':
            kids_list()
        elif m == 'cat':
            cat_menu(p['c'], p.get('x', ''))
        elif m == 'cat_all':
            cat_list(p['c'], None, p.get('x', ''))
        elif m == 'cat_letter':
            cat_list(p['c'], p['l'], p.get('x', ''))
        elif m == 'letters':
            letters_menu()
        elif m == 'letter':
            letter_list(p['l'])
        elif m == 'search':
            search_menu()
        elif m == 'search_new':
            search(default=p.get('q', ''))
        elif m == 'search_q':
            search(p['q'])
        elif m == 'hist_del':
            hist_remove(p['q'])
            xbmc.executebuiltin('Container.Refresh')
        elif m == 'hist_clear':
            if xbmcgui.Dialog().yesno('STVR', 'Törlöd az összes korábbi keresést?'):
                hist_save([])
                xbmc.executebuiltin('Container.Refresh')
        elif m == 'download':
            import letoltes
            letoltes.download(player_json(p['s'], p['id']), p.get('n', ''), p.get('t', ''), p.get('d', ''), p['id'])
        elif m == 'download_stop':
            import letoltes
            letoltes.stop()
        elif m == 'settings':
            ADDON.openSettings()
        elif m == 'refresh':
            clear_cache()
            notify('A műsorlista a következő megnyitáskor frissül')
        elif m == 'series':
            series(p['s'], p.get('n', ''), int(p.get('p', '1')))
        elif m == 'play':
            play(p['s'], p['id'], p.get('n', ''), p.get('t', ''), p.get('d', ''))
        elif m == 'play_live':
            play_live(p['c'], p.get('n', ''))
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:90], 7000, err=True)
        if m in ('play', 'play_live'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('refresh', 'hist_del', 'hist_clear', 'download', 'download_stop', 'settings'):
            end()


sys_argv, HANDLE = ['plugin://plugin.video.stvr/'], -1
