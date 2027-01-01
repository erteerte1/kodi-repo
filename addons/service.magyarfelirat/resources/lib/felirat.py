# -*- coding: utf-8 -*-
"""Magyar felirat automatikusan – a keresés és betöltés logikája."""
import json
import os
import difflib
import re
import threading
import time
import unicodedata

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = 'service.magyarfelirat'
SUB_EXT = ('.srt', '.ass', '.ssa', '.vtt', '.sub', '.smi')
TMP_DIR = 'special://temp/magyarfelirat/'

# Ahol a csatlakoztatott meghajtók megjelenhetnek (Android, CoreELEC/LibreELEC, Linux)
ROOT_BASES = ['/storage/', '/mnt/media_rw/', '/mnt/usb/', '/mnt/', '/media/',
              '/var/media/', '/run/media/']
SKIP_DIRS = {'self', 'android', 'lost.dir', 'system volume information', '$recycle.bin',
             'proc', 'sys', 'dev', 'runtime', 'user', 'obb', 'asec', 'secure', 'vendor'}


# ---------------------------------------------------------------- segédek
def log(msg):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), xbmc.LOGINFO)
    import naplo
    naplo.write(msg)


def addon():
    return xbmcaddon.Addon(ADDON_ID)


def sbool(a, key, default=False):
    v = a.getSetting(key)
    return default if v == '' else v.lower() == 'true'


def norm(s):
    """Kisbetűs, ékezet nélküli, csak betű+szám: 'Mare Fuori!' -> 'marefuori'."""
    s = unicodedata.normalize('NFKD', s or '')
    s = ''.join(c for c in s if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]', '', s.lower())


def words(s):
    """Kisbetűs, ékezet nélküli szavak: 'Viola come il mare' -> ['viola', 'come', 'il', 'mare']."""
    s = unicodedata.normalize('NFKD', s or '')
    s = ''.join(c for c in s if not unicodedata.combining(c))
    return re.findall(r'[a-z0-9]+', s.lower())


def join(base, name, is_dir=False):
    sep = '\\' if ('\\' in base and '/' not in base) else '/'
    p = base.rstrip('/\\') + sep + name
    return p + sep if is_dir else p


def listdir(path):
    try:
        dirs, files = xbmcvfs.listdir(path)
        return list(dirs), list(files)
    except Exception:
        return [], []


def basename(path):
    return re.split(r'[\\/]', path.rstrip('/\\'))[-1]


def notify(msg, ms=4000):
    a = addon()
    xbmcgui.Dialog().notification(a.getAddonInfo('name'), msg, a.getAddonInfo('icon'), ms)


# ---------------------------------------------------------------- meghajtók, mappák
def candidate_roots():
    roots = []
    for base in ROOT_BASES:
        dirs, _ = listdir(base)
        for d in dirs:
            if d.lower() in SKIP_DIRS or d.startswith('.'):
                continue
            if d == 'emulated':
                roots.append(base + 'emulated/0/')
                continue
            p = base + d + '/'
            roots.append(p)
            if base == '/run/media/':          # /run/media/<felhasználó>/<kötet>
                for dd in listdir(p)[0]:
                    roots.append(p + dd + '/')
    if os.name == 'nt':
        for letter in 'CDEFGHIJKLMNOPQRSTUVWXYZ':
            if os.path.isdir(letter + ':\\'):
                roots.append(letter + ':\\')
    seen, out = set(), []
    for r in roots:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def fallback_root():
    """Ha a pendrive nem írható: a belső tárhely Felirat mappája (Androidon), különben addon_data."""
    if xbmcvfs.exists('/storage/emulated/0/'):
        return '/storage/emulated/0/Felirat/'
    return xbmcvfs.translatePath('special://profile/addon_data/%s/Felirat/' % ADDON_ID)


def short_path(path):
    """Az értesítéshez: a mentett fájl helye röviden (pl. Felirat/I bastardi…/….gepi.srt)."""
    p = path.replace('\\', '/')
    if 'addon_data' in p:
        return 'Kodi belső mappa: ' + '/'.join(p.split('/')[-2:])
    i = p.lower().rfind('/felirat/')
    if i >= 0:
        return ('belső tárhely: ' if p.startswith('/storage/emulated/') else '') + p[i + 1:]
    return '/'.join(p.split('/')[-3:])


def find_subtitle_roots(folder_name, auto_scan, custom):
    """A 'Felirat' mappák listája: saját mappák + a meghajtókon talált példányok."""
    # a beállított név mellett a Felirat/Feliratok alakot is mindig elfogadjuk
    targets = {norm(folder_name or 'Felirat'), 'felirat', 'feliratok'}
    found = [c for c in custom if c]
    fb = fallback_root()
    if auto_scan:
        for root in candidate_roots():
            dirs, _ = listdir(root)
            for d in dirs:
                if norm(d) in targets:
                    found.append(join(root, d, True))
                elif d.lower() not in SKIP_DIRS and not d.startswith('.'):
                    # egy szinttel lejjebb is (pl. Pendrive/Filmek/Felirat)
                    sub = join(root, d, True)
                    for dd in listdir(sub)[0]:
                        if norm(dd) in targets:
                            found.append(join(sub, dd, True))
    if xbmcvfs.exists(fb):
        found.append(fb)                              # a gépi mentések helye a lista végén
    seen, out = set(), []
    for f in found:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def all_series_dirs(sub_roots):
    """{mappanév: [útvonal, ...]} minden Felirat mappából."""
    series = {}
    for r in sub_roots:
        for d in listdir(r)[0]:
            series.setdefault(d, []).append(join(r, d, True))
        # ha a saját mappa maga egy sorozatmappa
        if any(f.lower().endswith(SUB_EXT) for f in listdir(r)[1]):
            series.setdefault(basename(r), []).append(r)
    return series


def match_series(series, titles, strong=None):
    """A lejátszott műsor címei alapján a legjobban illő sorozatmappá(k). A gyenge címek
    (mappanév, fájlnév, menüpontok) csak pontos egyezéssel számítanak, részegyezéssel nem."""
    if strong is not None:
        nstrong = {norm(t) for t in strong if norm(t)}
        exact_only = {norm(t) for t in titles if norm(t)} - nstrong
        best, best_score = [], 0
        for name, paths in series.items():
            n = norm(name)
            if len(n) >= 2 and n in exact_only:
                if 300 > best_score:
                    best, best_score = list(paths), 300
                elif best_score == 300:
                    best += paths
        return match_series(series, [t for t in strong if norm(t)]) or best
    ntitles = [norm(t) for t in titles if norm(t)]
    wtitles = [words(t) for t in titles if norm(t)]
    best, best_score = [], 0
    for name, paths in series.items():
        n = norm(name)
        if len(n) < 2:
            continue
        score = 0
        for t in ntitles:
            if t == n:
                score = max(score, 300)
            elif len(n) >= 5 and n in t and len(n) >= 0.4 * len(t):
                score = max(score, 200 + len(n))      # hosszabb egyezés erősebb
            elif len(t) >= 5 and t in n and len(t) >= 0.5 * len(n):
                score = max(score, 100 + len(t))
            elif len(n) >= 8 and len(t) >= 8 and \
                    difflib.SequenceMatcher(None, n, t).ratio() >= 0.9:
                score = max(score, 90)                # elírás: 'dell'aqua' ~ 'dell'acqua'
        wn = words(name)
        if len(n) >= 4 and wn and any(wt[:len(wn)] == wn and len(wt) > len(wn) for wt in wtitles):
            score = max(score, 150 + len(n))          # a mappa a cím eleje: 'Viola' ~ 'Viola come il mare'
        if score > best_score:
            best, best_score = list(paths), score
        elif score and score == best_score:
            best += paths
    return best


# ---------------------------------------------------------------- évad/rész
RE_SE = [
    re.compile(r's(?:t|tagione|eason)?\s*\.?\s*(\d{1,2})\s*[ ._-]?\s*e(?:p|pisodio|pisode)?\s*\.?\s*(\d{1,3})(?!\d)', re.I),
    re.compile(r'(?:stagione|season|staffel|évad)\s*(\d{1,2}).{0,25}?(?:episodio|episode|ep\.?|puntata|folge|rész)\s*(\d{1,3})', re.I),
    re.compile(r'(?<!\d)(\d{1,2})x(\d{1,3})(?!\d)', re.I),
]
RE_EP = re.compile(r'(?:episodio|episode|ep\.|puntata|folge|rész|^ep)\s*(\d{1,3})(?!\d)', re.I)
RE_SEASON = re.compile(r'(?:stagione|season|staffel)\s*(\d{1,2})', re.I)


IT_ORD = {'prim': 1, 'second': 2, 'terz': 3, 'quart': 4, 'quint': 5, 'sest': 6,
          'settim': 7, 'ottav': 8, 'non': 9, 'decim': 10, 'undicesim': 11,
          'dodicesim': 12, 'tredicesim': 13, 'quattordicesim': 14, 'quindicesim': 15,
          'sedicesim': 16, 'diciassettesim': 17, 'diciottesim': 18, 'diciannovesim': 19}
IT_TENS = [('cinquanta', 50), ('quaranta', 40), ('trenta', 30), ('venti', 20),
           ('cinquant', 50), ('quarant', 40), ('trent', 30), ('vent', 20)]
IT_UNITS = {'esim': 0, 'unesim': 1, 'duesim': 2, 'treesim': 3, 'quattresim': 4,
            'cinquesim': 5, 'seiesim': 6, 'settesim': 7, 'ottesim': 8, 'novesim': 9}
RE_IT_ORD = re.compile(r'\b([a-z]+?)[ao]\s+(?:puntata|parte|episodio|serata)\b', re.I)


def it_ordinal(text):
    """'Sesta puntata' -> 6, 'Ventunesima puntata' -> 21."""
    t = unicodedata.normalize('NFKD', text or '')
    t = ''.join(c for c in t if not unicodedata.combining(c)).lower()
    for m in RE_IT_ORD.finditer(t):
        w = m.group(1)
        if w in IT_ORD:
            return IT_ORD[w]
        for pre, val in IT_TENS:
            if w.startswith(pre) and w[len(pre):] in IT_UNITS:
                return val + IT_UNITS[w[len(pre):]]
    return None


# Az utoljára kijelölt listaelem (lejátszás előtt), mert a lejátszó nem mindig kapja meg
# az évad/rész számát, a lista sora viszont igen (pl. '2x06 - Sesta puntata').
LAST_ITEM = {}
NAV = {'path': None, 'label': '', 'parents': {}}


def ancestors(path, depth=3):
    """A mappába vezető kattintások címkéi: pl. ['Una nuova vita', 'Sorozatok']."""
    out = []
    while path in NAV['parents'] and len(out) < depth:
        label, path = NAV['parents'][path]
        out.append(label)
    return out


def remember_focused_item():
    lab = xbmc.getInfoLabel
    path = lab('Container.FolderPath')
    label = lab('ListItem.Label')
    if path != NAV['path']:
        if NAV['path'] is not None and NAV['label'] and path not in NAV['parents']:
            if len(NAV['parents']) > 500:
                NAV['parents'].clear()
            NAV['parents'][path] = (NAV['label'], NAV['path'])
        NAV['path'] = path
    if label and label != '..':
        NAV['label'] = label
    if not label:
        return
    now = time.time()
    if LAST_ITEM.get('label') != label or LAST_ITEM.get('container') != path:
        LAST_ITEM['since'] = now                       # mióta van ez az elem kijelölve (≈ a kattintás előtt)
    LAST_ITEM.update(time=now, label=label, title=lab('ListItem.Title'),
                     path=lab('ListItem.FileNameAndPath'), container=path,
                     show=lab('ListItem.TVShowTitle'), season=lab('ListItem.Season'),
                     episode=lab('ListItem.Episode'), plot=lab('ListItem.Plot'), folder=lab('Container.FolderName'),
                     parents=ancestors(path))


def subtitle_names():
    """A kiegészítő saját (pl. olasz) feliratainak neve: 'Una nuova vita S01E01'."""
    out = []
    try:
        q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Player.GetProperties',
             'params': {'playerid': 1, 'properties': ['subtitles']}}
        r = json.loads(xbmc.executeJSONRPC(json.dumps(q)))
        out += [x.get('name', '') for x in r.get('result', {}).get('subtitles', [])]
    except Exception:
        pass
    out.append(xbmc.getInfoLabel('VideoPlayer.SubtitlesName'))
    return [x for x in out if x and not x.lower().endswith('.hu')]


def last_item_for(play_title):
    """A megjegyzett elem, ha friss és a lejátszott műsorhoz tartozik."""
    it = dict(LAST_ITEM)
    if not it or time.time() - it.get('time', 0) > 90:
        return {}
    pt = norm(play_title)
    if pt and pt not in norm(it['label']) and pt not in norm(it.get('title', '')) \
            and norm(it['label']) not in pt:
        return {}
    return it


def parse_se(text):
    for rx in RE_SE:
        m = rx.findall(text or '')
        if m:
            s, e = m[-1]
            return int(s), int(e)
    return None, None


RE_FILE_SEASON = re.compile(r'(?:stagione|season|staffel|évad|evad|serie|(?<![a-z])s)\s*[ ._-]?\s*(\d{1,2})(?!\d)', re.I)
RE_FILE_EP = re.compile(r'(?:episodio|episode|puntata|parte|folge|rész|resz|ep|(?<![a-z])e)\s*[ ._-]?\s*(\d{1,3})(?!\d)', re.I)
RE_FILE_TAIL = re.compile(r'(?:^|[ ._-])(\d{1,2})$')


def episode_from_filename(fname, folder=''):
    """(évad, rész) a fájlnévből; ismeretlen évad = 0 (pl. 'Prima puntata.srt')."""
    stem = os.path.splitext(fname)[0]
    m = re.findall(r's(\d{1,2})\s*[ ._-]?\s*e(\d{1,3})', stem, re.I)
    if not m:
        m = re.findall(r'(?<!\d)(\d{1,2})x(\d{1,3})(?!\d)', stem, re.I)
    if m:
        return int(m[-1][0]), int(m[-1][1])
    ep = None
    mm = RE_FILE_EP.findall(stem)
    if mm:
        ep = int(mm[-1])
    if ep is None:
        ep = it_ordinal(stem.replace('_', ' ').replace('.', ' '))
    if ep is None:
        t = RE_FILE_TAIL.search(stem.strip())
        if t and not re.search(r'(19|20)\d\d$', stem.strip()):
            ep = int(t.group(1))
    if not ep:
        return None
    season = 0
    for txt in (stem, folder):
        sm = RE_FILE_SEASON.findall(txt or '')
        if sm:
            season = int(sm[-1])
            break
    return season, ep


def index_episodes(series_paths):
    """{(évad, rész): útvonal} és az összes feliratfájl listája."""
    idx, allfiles = {}, []
    for p in series_paths:
        dirs, files = listdir(p)
        cand = [(p, f, '') for f in files]
        for d in dirs:                                 # pl. Estranei/S1/...
            cand += [(join(p, d, True), f, d) for f in listdir(join(p, d, True))[1]]
        for base, f, sub in cand:
            if not f.lower().endswith(SUB_EXT):
                continue
            full = join(base, f)
            allfiles.append(full)
            se = episode_from_filename(f, sub)
            if se and (se not in idx or hu_pref(full) < hu_pref(idx[se])):
                idx[se] = full
    return idx, allfiles


def _mtime(path):
    try:
        return xbmcvfs.Stat(path).st_mtime()
    except Exception:
        return 0


def hu_pref(path):
    """Kisebb = jobb. Előbb a saját (nem gépi) felirat, a belső tárhelyen / Kodi-mappában lévő gépi
    mentés a legvégén; aztán a HUN / magyar jelű; azonos szinten a frissebb fájl."""
    n = basename(path).lower()
    import forras
    fb = fallback_root().rstrip('/\\').lower()
    auto = 1 if forras.is_auto(path) else 0
    if path.lower().startswith(fb):
        auto = 2 if auto else 1
    hu = re.search(r'hun|magyar|(?<![a-z])hu(?![a-z])', os.path.splitext(n)[0])
    return (auto, 0 if hu else 1, -_mtime(path), len(n))


# ---------------------------------------------------------------- lejátszott műsor
def get_play_info(player):
    show = title = orig = ''
    season = episode = None
    try:
        tag = player.getVideoInfoTag()
        show, title, orig = tag.getTVShowTitle(), tag.getTitle(), tag.getOriginalTitle()
        if tag.getSeason() >= 0:
            season = tag.getSeason()
        if tag.getEpisode() > 0:
            episode = tag.getEpisode()
    except Exception:
        pass
    lab = xbmc.getInfoLabel
    show = show or lab('VideoPlayer.TVShowTitle')
    title = title or lab('VideoPlayer.Title')
    if season is None and lab('VideoPlayer.Season').isdigit():
        season = int(lab('VideoPlayer.Season'))
    if episode is None and lab('VideoPlayer.Episode').isdigit():
        episode = int(lab('VideoPlayer.Episode')) or None
    it = last_item_for(title or lab('Player.Title'))
    if it:
        show = show or it.get('show', '')
        if season is None and it.get('season', '').isdigit():
            season = int(it['season'])
        if episode is None and it.get('episode', '').isdigit():
            episode = int(it['episode']) or None
    subs = subtitle_names()
    parents = it.get('parents', [])
    extra = [lab('Player.Title'), lab('Container.FolderName'), lab('VideoPlayer.Album'),
             lab('Player.Filename'), it.get('show', ''), it.get('folder', '')]
    titles = [t for t in [show, title, orig] + subs + parents + extra if t]
    texts = [it.get('label', '')] + subs + [title, orig, lab('Player.Title'),
             lab('VideoPlayer.Plot')[:200], lab('Player.Filenameandpath')]
    if episode is None:
        for t in texts:
            s, e = parse_se(t)
            if e:
                episode = e
                if season is None:
                    season = s
                break
    if episode is None:
        for t in texts:
            m = RE_EP.search(t or '')
            if m:
                episode = int(m.group(1))
                break
    if episode is None:
        for t in texts:
            n = it_ordinal(t)
            if n:
                episode = n
                break
    if season is None:
        for t in [title, orig, lab('Player.Title'), lab('Container.FolderName')] + parents:
            m = RE_SEASON.search(t or '')
            if m:
                season = int(m.group(1))
                break
    strong = [t for t in [show, title, orig, lab('Player.Title'), it.get('show', '')] if t]
    return {'show': show, 'title': title, 'titles': titles, 'strong': strong,
            'season': season, 'episode': episode}


def fill_from_plugin(info, token, state):
    """Ha a lejátszó nem tudja a sorozatot/részt, a Mediaset-kiegészítő jelzéséből pótoljuk."""
    try:
        import forras
        it = fresh_item()
        if forras.source_kind(it.get('path', '') if it else '', {}) != 'mediaset':
            return
        if info['episode'] is not None and info['show']:
            return
        min_ts = (it.get('since', it.get('time', 0)) - 30) if it else (time.time() - 120)
        prop = forras.read_prop(min_ts)
        for _ in range(16):                       # legfeljebb 8 mp-et várunk a jelzésre
            if prop or state['token'] != token:
                break
            xbmc.sleep(500)
            prop = forras.read_prop(min_ts)
        if not prop:
            return
        if prop.get('series'):
            info['show'] = info['show'] or prop['series']
            if prop['series'] not in info['titles']:
                info['titles'].insert(0, prop['series'])
            info.setdefault('strong', []).insert(0, prop['series'])
        if info['episode'] is None and prop.get('episode'):
            info['episode'] = int(prop['episode'])
        if info['season'] is None and prop.get('season') is not None:
            info['season'] = int(prop['season'])
    except Exception as e:
        log('plugin-jelzés hiba: %s' % e)


def pick(idx, season, episode):
    if episode is None:
        return None
    if season is not None and (season, episode) in idx:
        return idx[(season, episode)]
    known = {s for (s, _) in idx if s}
    if season is None:
        if len(known) == 1:
            hit = idx.get((next(iter(known)), episode))
            if hit:
                return hit
        return idx.get((1, episode)) or idx.get((0, episode))
    # évad nélküli fájlnév ('Prima puntata.srt'): csak ha nincs más évad a mappában,
    # vagy az 1. évadot keressük
    if (0, episode) in idx and (season == 1 or not (known - {season})):
        return idx[(0, episode)]
    return None


def sort_key(path):
    se = episode_from_filename(basename(path), basename(os.path.dirname(path)))
    return (0, se[0], se[1], '') if se else (1, 0, 0, basename(path).lower())


# ---------------------------------------------------------------- betöltés
def apply_subtitle(player, src, token, state):
    state['hu_token'] = token                          # ehhez a lejátszáshoz már van magyar
    xbmcvfs.mkdirs(TMP_DIR)
    for f in listdir(TMP_DIR)[1]:
        xbmcvfs.delete(TMP_DIR + f)
    name, ext = os.path.splitext(basename(src))
    safe = re.sub(r'[^A-Za-z0-9_-]', '_', name)[:60]
    dest = TMP_DIR + safe + '.hu' + ext.lower()        # a .hu miatt magyarként látszik
    target = xbmcvfs.translatePath(dest) if xbmcvfs.copy(src, dest) else src
    player.setSubtitles(target)
    xbmc.sleep(700)
    try:
        streams = player.getAvailableSubtitleStreams()
        idx = len(streams) - 1
    except Exception:
        streams, idx = [], -1
    log('felirat betöltve: %s (sávok: %s, választott: %d)' % (basename(target), streams, idx))
    player.showSubtitles(True)
    # ha a kiegészítő utólag visszaváltana az olaszra, még egyszer ráállunk a magyarra
    for wait in (2500, 5000):
        xbmc.sleep(wait)
        if state['token'] != token or not player.isPlayingVideo():
            return
        if idx >= 0:
            player.setSubtitleStream(idx)
        player.showSubtitles(True)


NO_SUB_ADDONS = ('plugin.video.balaton',)


def skip_source():
    it = fresh_item()
    p = ' '.join([xbmc.getInfoLabel('Player.Filenameandpath') or '', it.get('path', '') or '',
                  it.get('container', '') or ''])
    p = p.lower()
    return any(a in p for a in NO_SUB_ADDONS) or 'idokep.hu' in p


PLAY = {}            # az épp futó lejátszás adatai, hogy később is újra lehessen fordítani
REDO_PROP = 'magyarfelirat.ujra'


def handle(player, token, state):
    a = addon()
    it = fresh_item()
    PLAY.clear()
    PLAY.update(token=token, item=it, min_ts=(it.get('since', it.get('time', 0)) - 30) if it else (time.time() - 120))
    try:
        delay = int(float(a.getSetting('delay') or 2))
    except ValueError:
        delay = 2
    xbmc.sleep(delay * 1000)
    if state['token'] != token or not player.isPlayingVideo():
        return
    debug = sbool(a, 'debug')
    if skip_source():
        log('kihagyva (webkamera / felirat nélküli forrás)')
        return
    info = get_play_info(player)
    fill_from_plugin(info, token, state)
    log('lejátszás: %r' % info)
    PLAY['info'] = info
    if debug:
        notify('Kiolvasva: %s | S%sE%s' % (' / '.join(info['titles'][:3]) or '?',
               info['season'] if info['season'] is not None else '?',
               info['episode'] if info['episode'] is not None else '?'), 6000)
        xbmc.sleep(2000)

    custom = [a.getSetting('custom%d' % i) for i in (1, 2, 3)]
    roots = find_subtitle_roots(a.getSetting('folder_name'), sbool(a, 'auto_scan', True), custom)
    if not roots:
        log('nincs Felirat mappa')
        if debug:
            notify('Nem találok „%s” mappát egyik meghajtón sem' % (a.getSetting('folder_name') or 'Felirat'), 6000)
    series = all_series_dirs(roots) if roots else {}
    paths = match_series(series, info['titles'], info.get('strong'))
    se_txt = 'S%sE%s' % (info['season'] if info['season'] is not None else '?',
                         info['episode'] if info['episode'] is not None else '?')

    if info['episode'] is None and roots:
        film = find_film_subtitle(roots, info['titles'], info.get('strong'))
        if film:
            log('film felirat: %s' % film)
            apply_subtitle(player, film, token, state)
            if sbool(a, 'notify', True):
                notify('Magyar felirat betöltve: %s' % basename(film))
            return

    idx = {}
    if paths:
        idx, _ = index_episodes(paths)
    if not pick(idx, info['season'], info['episode']) and \
            translate_if_possible(player, token, state, a, info, roots, paths):
        return

    if not paths:
        log('nincs illő sorozatmappa: %r' % info['titles'])
        if debug:
            notify('Nincs sorozatmappa ehhez: %s %s' % ((info['titles'] or ['?'])[0], se_txt), 7000)
        if sbool(a, 'ask_on_series_miss') and series:
            names = sorted(series, key=lambda s: s.lower())
            i = xbmcgui.Dialog().select('Melyik sorozat?', names)
            if i < 0:
                return
            paths = series[names[i]]
        else:
            return

    idx, allfiles = index_episodes(paths)
    sub = pick(idx, info['season'], info['episode'])
    if not sub:
        log('nincs illő rész (%s) itt: %r' % (se_txt, paths))
        if debug:
            notify('%s: nem találom a(z) %s részt' % (basename(paths[0]), se_txt), 7000)
        if sbool(a, 'ask_on_episode_miss', True) and allfiles:
            files = sorted(allfiles, key=sort_key)
            i = xbmcgui.Dialog().select('Magyar felirat – %s' % basename(paths[0]),
                                        [basename(f) for f in files])
            if i < 0:
                return
            sub = files[i]
        else:
            return
    if state['token'] != token:
        return
    log('felirat: %s' % sub)
    apply_subtitle(player, sub, token, state)
    if sbool(a, 'notify', True):
        notify('Magyar felirat betöltve: %s' % basename(sub))
    prefetch_after(a, token, state, roots, info)


# ---------------------------------------------------------------- fordítás
WORK_DIR = 'special://temp/magyarfelirat_work/'
FILM_DIR = 'Filmek'
IN_PROGRESS = {}     # futó fordítások: rész -> {'token': az aktuális lejátszásé, 'partial': utolsó részleges fájl}
COOLDOWN = {'until': 0}          # kerettúllépés után egy ideig nem fordítunk előre
KEY_FILE = 'gemini_kulcs.txt'


def _key_from_text(t):
    m = re.search(r'AIza[0-9A-Za-z_\-]{20,}', t or '')
    return m.group(0) if m else ''


def key_places(roots):
    """Ahol kulcsfájl lehet: a Felirat mappák, a saját mappa és a meghajtók gyökere."""
    places = list(roots) + [fallback_root()]
    for r in roots:                                     # a meghajtó gyökere is (Felirat mappa szülője)
        parent = re.sub(r'[^\\/]+[\\/]?$', '', r.rstrip('/\\') + '/')
        if parent and parent not in places:
            places.append(parent)
    return places


def deepseek_key(roots):
    """A tartalék DeepSeek-kulcs a Felirat/deepseek_kulcs.txt fájlból ('' ha nincs)."""
    for r in key_places(roots):
        for f in sorted(listdir(r)[1], key=lambda x: x.lower()):
            if 'deepseek' not in re.sub(r'[^a-z]', '', f.lower()):
                continue
            try:
                h = xbmcvfs.File(join(r, f))
                raw = bytes(h.readBytes())
                h.close()
                m = re.search(r'sk-[0-9A-Za-z_\-]{16,}', raw.replace(b'\x00', b'').decode('utf-8', 'ignore'))
                if m:
                    log('DeepSeek-kulcs innen: %s' % join(r, f))
                    return m.group(0)
                log('a DeepSeek-kulcsfájlban nincs sk- kezdetű kulcs: %s' % join(r, f))
            except Exception as e:
                log('kulcsfájl hiba: %r' % e)
    return ''


def gemini_keys(a, roots):
    """Az összes Gemini-kulcs, sorrendben: a beállításbeli, majd a 'gemini' nevű szövegfájlok
    (gemini_kulcs.txt, gemini_kulcs2.txt stb.) kulcsai a Felirat mappában vagy a meghajtó
    gyökerében. Egy fájlban több kulcs is lehet, soronként egy: az első a fő kulcs,
    a többi tartalék, amelyre a fordító vált, ha az előzőnek elfogyott a napi kerete."""
    keys = []

    def add(k):
        if k and k not in keys:
            keys.append(k)

    add(_key_from_text(a.getSetting('gemini_key')))
    for r in key_places(roots):
        for f in sorted(listdir(r)[1], key=lambda x: x.lower()):
            n = norm(f)
            if 'gemini' in n and (n.endswith('txt') or 'kulcs' in n or 'key' in n):
                try:
                    h = xbmcvfs.File(join(r, f))
                    raw = h.readBytes()
                    h.close()
                    found = re.findall(r'AIza[0-9A-Za-z_\-]{20,}', bytes(raw).decode('utf-8', 'ignore'))
                    if found:
                        log('Gemini-kulcs(ok) innen: %s (%d db)' % (join(r, f), len(found)))
                    for k in found:
                        add(k)
                except Exception as e:
                    log('kulcsfájl hiba: %r' % e)
    return keys


def gemini_key(a, roots):
    keys = gemini_keys(a, roots)
    return keys[0] if keys else ''


def fresh_item():
    it = dict(LAST_ITEM)
    if not it or time.time() - it.get('time', 0) > 120:
        return {}
    return it


def translation_enabled(a, kind):
    if not sbool(a, 'translate', True):
        return False
    return {'raiplay': sbool(a, 'tr_raiplay', True),
            'mediaset': sbool(a, 'tr_mediaset', True),
            'other': sbool(a, 'tr_other', False),
            'downloaded': sbool(a, 'tr_downloaded', True),
            'ivysilani': sbool(a, 'tr_ivysilani', True),
            'stvr': sbool(a, 'tr_stvr', True),
            'tf1': sbool(a, 'tr_tf1', True),
            'srgssr': sbool(a, 'tr_srgssr', True) and srg_enabled(a),
            'tvp': sbool(a, 'tr_tvp', True),
            'playerpl': sbool(a, 'tr_playerpl', True),
            'francetv': sbool(a, 'tr_francetv', True),
            'dr': sbool(a, 'tr_dr', True),
            'svt': sbool(a, 'tr_svt', True),
            'ruv': sbool(a, 'tr_ruv', True),
            'nrk': sbool(a, 'tr_nrk', True),
            'rtvslo': sbool(a, 'tr_rtvslo', True),
            'yle': sbool(a, 'tr_yle', True),
            'tvr': sbool(a, 'tr_tvr', True),
            'bbc': sbool(a, 'tr_bbc', True),
            'rte': sbool(a, 'tr_rte', True),
            'orf': sbool(a, 'tr_orf', True),
            'hrt': sbool(a, 'tr_hrt', True),
            'ertflix': sbool(a, 'tr_ertflix', True)}.get(kind, False)


def srg_enabled(a):
    """A svájci csatornák külön kapcsolhatók: RTS (francia), RSI (olasz), SRF (német)."""
    import forras
    it = fresh_item()
    bu = forras.srg_bu((it.get('path', '') if it else '') + ' ' + (xbmc.getInfoLabel('Player.Filenameandpath') or ''))
    default = {'rts': True, 'rsi': True, 'srf': False}.get(bu, False)
    return sbool(a, 'tr_srg_%s' % bu, default) if bu else False


APPLY_LOCK = threading.Lock()


def _apply_locked(player, path, token, state):
    with APPLY_LOCK:                                    # egyszerre csak egy betöltés fusson
        try:
            apply_subtitle(player, path, token, state)
        except Exception as e:
            log('betöltési hiba: %r' % e)


def _apply_async(player, path, token, state):
    t = threading.Thread(target=_apply_locked, args=(player, path, token, state))
    t.daemon = True
    t.start()


ENGINE_SETTING = {'ivysilani': 'iv_engine'}          # a többinél: <csatorna>_engine
STARTS = ('gemini', 'google', 'deepseek', 'deepseek')      # a negyedik: csak DeepSeek


def channel_engine(a, src):
    """A szolgáltatónál (vagy a letöltött feliratoknál) beállított fordító sorszáma, '' ha nincs."""
    kind = src.get('kind') or ''
    if src.get('downloaded'):
        return a.getSetting('dl_engine')
    if kind and kind != 'other':
        value = a.getSetting(ENGINE_SETTING.get(kind, kind + '_engine'))
        if not value and kind in ('ivysilani', 'stvr'):    # ezeknél alapból a Google az első
            value = '1'
        return value
    return ''


def first_engine(a, src):
    """Melyik fordítóval kezdjen: szolgáltatónként (és a letöltött feliratoknál) külön beállítható."""
    value = channel_engine(a, src)
    if value == '1' and src.get('heard'):               # a félrehallásokat a Google Fordító nem tudja helyreállítani
        value = '0'
    return STARTS[int(value)] if value in ('0', '1', '2', '3') else 'gemini'


def engine_mode(a, src):
    """A fő fordítómotor-beállítás; ha a szolgáltatónál „Csak DeepSeek” áll, az az erősebb.
    0: Gemini+DeepSeek+Google, 1: csak Google, 2: csak Gemini, 3: csak DeepSeek"""
    return '3' if channel_engine(a, src) == '3' else a.getSetting('engine')


def google_first(a, src):
    return first_engine(a, src) == 'google'


def run_translation(a, src, roots, series_dirs, player=None, token=None, state=None, quiet=False, again=None):
    """Lefordítja és elmenti; ha player meg van adva, menet közben be is tölti.
    again={'old': a mostani gépi felirat vagy None}: újrafordítás. A régi felirat a végéig a képernyőn marad, és csak
    akkor cseréljük le, ha elkészült az új; hiba esetén semmi sem változik."""
    import forditas
    import forras
    if src.get('film'):
        series_name = FILM_DIR
    else:
        series_name = (basename(series_dirs[0]) if series_dirs else '') or src.get('series') or 'Ismeretlen sorozat'
    job = (forras.compact(series_name).lower(), src.get('season'), src.get('episode'), src.get('title', ''))
    if job in IN_PROGRESS:
        # Ugyanennek a résznek a fordítása már fut (pl. közben újraindítottad): nem kezdjük elölről,
        # hanem az új lejátszáshoz kötjük, és az eddig kész részt azonnal betöltjük.
        holder = IN_PROGRESS[job]
        if player is not None:
            holder['token'] = token
            log('a fordítás már fut ennél a résznél, az új lejátszáshoz kötöm')
            if holder.get('partial') and os.path.exists(holder['partial']):
                _apply_async(player, holder['partial'], token, state)
            if not quiet:
                notify('A fordítás már folyamatban – folytatom, nem kezdem elölről', 6000)
        return None
    holder = {'token': token, 'partial': None}
    IN_PROGRESS[job] = holder
    try:
        cues = src['cues']
        if forditas.looks_hungarian(cues):
            log('a forrásfelirat már magyar, nem fordítom')
            return None
        import csinositas
        raw = cues
        colors = getattr(cues, 'colors', None) or {}
        with_color = bool(colors) and sbool(a, 'colors', False)
        cues = csinositas.speakers(cues, colors)
        if sbool(a, 'clean_sdh', True):
            cues = csinositas.clean(cues)
            if len(cues) != len(raw):
                log('zajleírások kivéve: %d kiírás' % (len(raw) - len(cues)))
        src = dict(src, cues=cues, raw=raw)
        mode = engine_mode(a, src)
        only_ds = mode == '3'             # „Csak DeepSeek”: más gép fordítását nem veszi át
        shared = None if only_ds or again else shared_get(a, src, roots)
        if shared:
            shared = csinositas.plain(shared)           # a színezés dobozonként külön beállítás
            if with_color:
                shared = forditas.build_srt(csinositas.colorize(forditas.parse_subs(shared), colors))
            saved = forras.save(shared, series_dirs, roots, series_name, src.get('season'),
                                src.get('episode'), src.get('title', ''), fallback_root())
            if saved:
                token = holder['token']
                if player is not None and state['token'] == token and player.isPlayingVideo():
                    _apply_async(player, saved, token, state)
                if not quiet:
                    notify('Magyar felirat a közös tárból: %s' % short_path(saved), 6000)
                return saved
        key = gemini_keys(a, roots)
        use_google = mode not in ('2', '3')
        if again and mode != '1':
            use_google = False                              # újrafordításnál a szükségmegoldás nem lenne javulás
        if mode in ('1', '3'):
            key = []
        ds_key = deepseek_key(roots) if mode not in ('1', '2') else ''
        if only_ds and not ds_key:
            log('nincs DeepSeek-kulcs; keresett helyek: %r' % roots)
            notify('Nem találom a DeepSeek-kulcsot (Felirat/deepseek_kulcs.txt)', 8000)
            return None
        if not key and mode not in ('1', '3'):
            log('nincs Gemini-kulcs; keresett helyek: %r' % roots)
            notify('Nem találom a Gemini-kulcsot (Felirat/%s)' % KEY_FILE, 8000)
            if not use_google and not ds_key:
                return None
            xbmc.sleep(3000)
        xbmcvfs.mkdirs(WORK_DIR)
        live = {'n': 0, 'last': 0.0}

        def progress(done, total, partial):
            tok = holder['token']
            if again or player is None or state['token'] != tok or not player.isPlayingVideo():
                return
            # A részleges felirat cseréje a lejátszót egy pillanatra megakaszthatja, ezért az elsőt azonnal,
            # utána legfeljebb percenként egyszer töltjük be (a végleges a fordítás végén úgyis jön).
            if done < total and (live['n'] == 0 or time.time() - live['last'] >= 60):
                live['last'] = time.time()
                live['n'] += 1
                p = xbmcvfs.translatePath(WORK_DIR + 'reszleges_%d.srt' % live['n'])
                with open(p, 'w', encoding='utf-8') as f:
                    f.write(forditas.build_srt(csinositas.colorize(partial, colors) if with_color else partial))
                holder['partial'] = p
                _apply_async(player, p, tok, state)

        if not quiet:
            notify('Újrafordítás folyik, addig a mostani felirat marad…' if again else 'Magyar felirat készül…', 6000)
        t0 = time.time()
        start_at = 0
        if player is not None:
            try:
                start_at = forditas.start_index(cues, player.getTime())   # ahol épp tart a lejátszás
            except Exception:
                start_at = 0
        forditas.ALLOW_LITE = sbool(a, 'allow_lite', True)
        forditas.THINK = sbool(a, 'think', True)
        forditas.SPELL = sbool(a, 'spell', True)
        start = first_engine(a, src)
        if again and start == 'google' and mode != '1':
            start = 'gemini'
        if start == 'deepseek' and not ds_key and mode == '0':
            log('itt a DeepSeek lenne az első, de nincs kulcsa')
            if not quiet:
                notify('Nem találom a DeepSeek-kulcsot, a Geminivel kezdem', 6000)
        glossary = None
        series = not src.get('film') and bool(src.get('series')) and bool(src.get('episode'))
        use_glossary = series and sbool(a, 'glossary', True) and mode != '1'
        if use_glossary:
            import szoszedet
            glossary = szoszedet.load(a, src, series_dirs, roots, series_name)
            if glossary:
                log('szószedet: %d sor' % len(szoszedet.rules(glossary).split('\n')))
        model = (a.getSetting('model') or '').strip()
        hu, engines = forditas.translate_cues(
            cues, key=key, model=model, src=src.get('lang', 'it'),
            show=src.get('series') or series_name, use_google=use_google, progress=progress, log=log,
            start_at=start_at, google_first=start == 'google', deepseek_first=start == 'deepseek',
            glossary=szoszedet.rules(glossary) if glossary else '', about=src.get('about') or '',
            heard=bool(src.get('heard')), deepseek=ds_key)
        if isinstance(src.get('used'), dict):
            src['used']['engines'] = set(engines)          # a hívónak: szükségből Google-lel készült-e

        def finish(lines):
            """A magyar kiírásokból a kész szöveg: (színek nélkül, a közös tárba; a doboz saját változata)."""
            if sbool(a, 'polish', True):
                lines = csinositas.polish(lines)
            plain = forditas.build_srt(lines)
            return plain, forditas.build_srt(csinositas.colorize(lines, colors)) if with_color else plain

        def load(path, own):
            tok = holder['token']                 # ha közben újraindult a rész, az új lejátszás kapja
            if player is None:
                return
            if state['token'] != tok or not player.isPlayingVideo():
                log('a fordítás kész, de közben másik lejátszás indult, ezért nem töltöm be (token %s/%s)'
                    % (tok, state['token']))
                return
            if not path:
                path = xbmcvfs.translatePath(WORK_DIR + 'kesz.srt')
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(own)
            _apply_async(player, path, tok, state)

        text, own = finish(hu)
        old = again.get('old') if again else None
        if old:
            keep_old(old)
        saved = forras.save(own, series_dirs, roots, series_name, src.get('season'),
                            src.get('episode'), src.get('title', ''), fallback_root())
        if old and saved and os.path.normpath(saved) != os.path.normpath(old):
            xbmcvfs.delete(old)
        log('fordítás kész (%s, %.0f mp): %s' % ('+'.join(sorted(engines)), time.time() - t0, saved))
        load(saved, own)
        if not saved:
            notify('A magyar feliratot nem tudtam elmenteni', 6000)
        elif not quiet:
            notify('%s (%s) – %s' % ('Újrafordítva' if again else 'Magyar felirat kész',
                                     ' + '.join(sorted(engines)), short_path(saved)), 7000)
        if saved and ds_key and sbool(a, 'proof', False):
            # lektori kör: a felirat közben már látszik, a javított változat a végén veszi át a helyét
            holder['partial'] = xbmcvfs.translatePath(saved)
            better, fixed = forditas.proofread(
                cues, [b for _, b in hu], src.get('lang', 'it'), src.get('series') or series_name, ds_key,
                heard=bool(src.get('heard')), glossary=szoszedet.rules(glossary) if glossary else '',
                about=src.get('about') or '', log=log)
            if fixed:
                hu2 = [(t, b) for (t, _), b in zip(hu, better)]
                text2, own2 = finish(hu2)
                if forras.write_text(saved, own2):
                    hu, text = hu2, text2
                    load(saved, own2)
                    if not quiet:
                        notify('Lektorálva: %d kiírás javítva' % fixed, 5000)
        # szükségből (elfogyott keret miatt) Google-lel készült fordítást nem osztunk meg: a többi doboz készíthet jobbat
        if start == 'google' or not any(e.startswith('Google') for e in engines):
            shared_put(a, src, roots, text, overwrite=bool(again))
        if use_glossary and saved:
            if glossary is not None:
                szoszedet.keep(glossary, re.sub(r'[^\\/]+$', '', saved), series_name)
            elif not all(e.startswith('Google') for e in engines):
                szoszedet.create(a, src, cues, [b for _, b in hu], roots, saved, series_name,
                                 lambda prompt, n: forditas.ask_lines(prompt, n, key, model, ds_key,
                                                                      start == 'deepseek' or 'DeepSeek' in engines, log))
        return saved
    except forditas.Incomplete as e:
        COOLDOWN['until'] = time.time() + 1800
        log('részleges fordítás: %s' % e)
        token = holder['token']
        if not again and player is not None and state['token'] == token and player.isPlayingVideo():
            p = xbmcvfs.translatePath(WORK_DIR + 'reszleges_vege.srt')
            with open(p, 'w', encoding='utf-8') as f:
                f.write(forditas.build_srt(e.cues))
            _apply_async(player, p, token, state)
        if not quiet:
            notify(('Az újrafordítás félbeszakadt (%s), a régi felirat marad.' if again else
                    'Csak részben lett magyar (%s). Később újra próbálom.') % e, 9000)
        return None
    except Exception as e:
        log('fordítási hiba: %r' % e)
        if '429' in str(e) or 'kerete' in str(e) or 'nem fogad' in str(e):
            COOLDOWN['until'] = time.time() + 1800
        if not quiet:
            notify('Nem sikerült %s: %s' % ('újrafordítani, a régi felirat marad' if again else 'lefordítani', str(e)[:90]), 9000)
        return None
    finally:
        IN_PROGRESS.pop(job, None)


def keep_old(path):
    """A lecserélt gépi felirat félretétele mellé: <név>.srt.regi (ezt a bővítmény nem tölti be)."""
    try:
        f = xbmcvfs.File(path)
        data = bytes(f.readBytes())
        f.close()
        import forditas
        import forras
        forras.write_text(path + '.regi', forditas.decode(data))
    except Exception as e:
        log('a régi felirat félretétele nem sikerült: %r' % e)


def existing_translation(src):
    """Van-e már (saját vagy korábbi gépi) magyar felirat a forrás-kiegészítő által jelzett sorozathoz,
    évadhoz és részhez. A lejátszó adatai (cím, rész) gyakran hiányosak; a jelzés viszont pontos, és a
    gépi fordítást is ezek alapján mentjük, ezért ugyanígy keressük vissza."""
    import forras
    a = addon()
    custom = [a.getSetting('custom%d' % i) for i in (1, 2, 3)]
    roots = find_subtitle_roots(a.getSetting('folder_name'), sbool(a, 'auto_scan', True), custom)
    fb = fallback_root()
    if fb not in roots and xbmcvfs.exists(fb):
        roots.append(fb)
    if not roots:
        return None
    if src.get('film'):
        t = src.get('title') or ''
        return find_film_subtitle(roots, [t], [t]) if t else None
    name = src.get('series') or ''
    if not name:
        return None
    series = all_series_dirs(roots)
    paths = match_series(series, [name], [name]) or series.get(forras.safe_folder(name)) or []
    if not paths:
        return None
    idx, _ = index_episodes(paths)
    return pick(idx, src.get('season'), src.get('episode'))


def redo(player):
    """Az épp nézett rész újrafordítása (gomb a beállításokban / a Programok közül indítva)."""
    state = player.state
    token = state['token']
    if not player.isPlayingVideo() or PLAY.get('token') != token or not PLAY.get('info'):
        notify('Előbb indítsd el azt a részt, amelyet újra akarsz fordíttatni', 7000)
        return
    a = addon()
    roots = sub_roots(a)
    info = PLAY['info']
    paths = match_series(all_series_dirs(roots), info['titles'], info.get('strong')) if roots else []
    log('újrafordítás kérve')
    if not translate_if_possible(player, token, state, a, info, roots, paths, again=True):
        notify('Ehhez a műsorhoz nem találok lefordítható eredeti feliratot', 8000)


def redo_blocked(old):
    """A saját (nem gépi) feliratot soha nem cseréljük le."""
    import forras
    if old and not forras.is_auto(old):
        log('nem fordítom újra, mert saját felirat: %s' % old)
        notify('Ehhez saját felirat van (%s), ahhoz nem nyúlok' % basename(old), 9000)
        return True
    return False


def translate_if_possible(player, token, state, a, info, roots, paths, again=False):
    """True, ha fordítással kezeltük a részt (akkor nem kell a régi felajánló ablak).
    again: újrafordítás kérésre; ilyenkor a lejátszás indulásakor megjegyzett adatokból dolgozik."""
    import forras
    it = PLAY.get('item') or {} if again else fresh_item()
    min_ts = PLAY.get('min_ts', 0) if again else \
        (it.get('since', it.get('time', 0)) - 30) if it else (time.time() - 120)
    prop = forras.read_prop(min_ts, 43200) if again else forras.read_prop(min_ts)
    kind = forras.source_kind(it.get('path', ''), prop)
    log('forrás: %s, jelzés: %s, lejátszott: %s' % (kind or '?', 'van' if prop else 'nincs',
                                                   xbmc.getInfoLabel('Player.Filenameandpath')[:120]))
    if kind in ('mediaset', 'stvr', 'tf1', 'tvp', 'playerpl', 'francetv', 'svt', 'ruv', 'nrk', 'rtvslo', 'yle', 'tvr', 'bbc', 'rte', 'orf', 'hrt', 'ertflix') and not prop and not again:
        # a Mediaset és az STVR a lejátszás indulásakor tölti le a feliratot: várunk a jelzésére
        for _ in range(300 if kind in ('tf1', 'francetv') else 180 if kind == 'ertflix' else 40):   # a TF1+ a manifestből szedi ki: tovább tarthat
            xbmc.sleep(500)
            if state['token'] != token:
                return True
            prop = forras.read_prop(min_ts)
            if prop:
                break
    if not translation_enabled(a, kind):
        # ismeretlen forrásnál (pl. saját videófájl) is megnézzük, írt-e le hozzá feliratot a PC
        return kind in ('', 'other') and sbool(a, 'translate', True) and \
            original_by_name(player, token, state, a, info, prop, roots, it, kind, again)
    if kind == 'yle' and prop:
        prop = dict(prop)
        prop['lang_order'] = ['sv', 'fi'] if sbool(a, 'yle_swedish', True) else ['fi', 'sv']
        notify('Felirat letöltése a Yle-től…', 5000)
    src = forras.get_source(it, prop, min_ts)
    if not src:
        log('nincs fordítható forrásfelirat (%s)' % (kind or '?'))
        if kind == 'yle':
            notify('Ehhez a Yle-műsorhoz nem találtam svéd vagy finn feliratot', 7000)
        # a PC-n leírt részek frissített fordítása megelőzi a közös tár név szerinti, régebbi gépi feliratait
        done = pc_transcribe(player, token, state, a, it, roots, again, kind, prop, info)
        if done is None:
            return (not again and shared_by_name(player, token, state, a, info, prop, roots, kind=kind)) or \
                original_by_name(player, token, state, a, info, prop, roots, it, kind, again)
        return done
    src['kind'] = src.get('kind') or kind
    src['season'] = src.get('season') if src.get('season') is not None else info['season']
    src['episode'] = src.get('episode') or info['episode']
    if not src.get('series'):
        src['series'] = info['show'] or (info['titles'] or [''])[0]
    if not src.get('episode'):                     # nincs részszám: filmként mentjük (Felirat/Filmek)
        src['film'] = True
        src['title'] = src.get('title') or info['title'] or (info['titles'] or ['felirat'])[0]
    if not src.get('about'):
        src['about'] = it.get('plot') or ''
    import torles
    torles.remember_item(it, src)
    done = existing_translation(src)
    if again:
        if not redo_blocked(done):
            run_translation(a, src, roots, paths, player, token, state, again={'old': done})
        return True
    if done:                                       # korábban már lefordítottuk: azt töltjük be
        log('már van magyar felirat ehhez (%s): %s' % (src.get('series'), done))
        apply_subtitle(player, done, token, state)
        if sbool(a, 'notify', True):
            notify('Magyar felirat betöltve: %s' % basename(done))
    else:
        run_translation(a, src, roots, paths, player, token, state)
    start_prefetch(a, kind, it, roots, src)
    return True


def start_prefetch(a, kind, it, roots, cur):
    if kind == 'raiplay' and sbool(a, 'prefetch', True):
        prefetch_next(a, it, roots)
    elif kind != 'raiplay' and sbool(a, 'prefetch_all', False):
        # csatornánként külön kapcsolható; a DR alapból ki van kapcsolva, mert minden rész dán feliratát ugyanabba
        # a fájlba menti, és az előfordítás felülírhatja az épp nézett részét
        if sbool(a, 'pf_%s' % kind, kind != 'dr'):
            prefetch_next_any(a, it, roots, cur)
        else:
            log('előfordítás: ennél a csatornánál ki van kapcsolva (%s)' % kind)


def prefetch_after(a, token, state, roots, info):
    """Ha a mostani résznek már megvolt a magyar felirata (pl. épp az előfordításból), a következőt akkor is
    előkészítjük; különben csak minden második rész készülne el előre."""
    if state['token'] != token or not info.get('episode'):
        return                                         # közben leállították vagy másik rész indult
    import forras
    it = PLAY.get('item') or {}
    prop = forras.read_prop(PLAY.get('min_ts', 0))
    kind = forras.source_kind(it.get('path', ''), prop)
    if not kind or not translation_enabled(a, kind):
        return
    cur = {'series': prop.get('series') or info['show'] or (info['titles'] or [''])[0],
           'season': prop.get('season') if prop.get('season') is not None else info['season'],
           'episode': prop.get('episode') or info['episode'], 'kind': kind}
    import torles
    torles.remember_item(it, cur)
    start_prefetch(a, kind, it, roots, cur)


# ---------------------------------------------------------------- közös tár: amit egy doboz lefordított, a többi megkapja
def shared_fits(text, cues, raw=None):
    """Csak akkor használjuk a közös fordítást, ha ugyanehhez a felirathoz készült. Csak a kezdések számítanak
    (a kiírások végét mi is kitolhatjuk), és a kivett zajleírások hiányozhatnak belőle."""
    import forditas
    start = lambda c: {t.split(' ')[0] for t, _ in c}
    got, own, whole = start(forditas.parse_subs(text)), start(cues), start(raw or cues)
    return bool(own) and bool(got) and len(got & own) >= 0.95 * len(own) and len(got & whole) >= 0.95 * len(got)


def shared_match(text, cues, raw=None):
    """A közös fordítás ehhez a lejátszáshoz igazítva, vagy ''. Akkor is felismeri, ha az itt letöltött eredeti
    felirat hiányos (lassú kapcsolat), vagy az egész állandó idővel el van csúszva (pl. reklám a műsor előtt)."""
    import collections
    import forditas
    if shared_fits(text, cues, raw):
        return text

    def ms(t):
        h, m, s = t.split(' ')[0].replace('.', ',').split(':')
        return (int(h) * 60 + int(m)) * 60000 + int(s.replace(',', ''))
    got = sorted({ms(t) for t, _ in forditas.parse_subs(text)})
    own = sorted({ms(t) for t, _ in cues})
    if len(own) < 100 or len(own) < 0.4 * len(got):       # ennyiből nem dönthető el biztosan
        return ''
    have = set(got)
    if sum(1 for x in own if x in have) >= 0.95 * len(own):
        log('az itteni eredeti felirat hiányos (%d kiírás a %d helyett), a közös fordítás illik hozzá' % (len(own), len(got)))
        return text
    # állandó eltolás: ugyanaz a különbség (ezredmásodpercre) a kiírások szinte mindegyikénél
    votes = collections.Counter(x - y for x in own[::max(1, len(own) // 40)] for y in got if abs(x - y) <= 600000)
    if not votes:
        return ''
    shift = votes.most_common(1)[0][0]
    if sum(1 for x in own if x - shift in have) < 0.95 * len(own):
        return ''
    log('a közös fordítás %.1f mp-cel eltolva illik ide' % (shift / 1000.0))

    def move(m):
        v = max(0, ms(m.group(0)) + shift)
        return '%02d:%02d:%02d,%03d' % (v // 3600000, v // 60000 % 60, v // 1000 % 60, v % 1000)
    return '\n'.join(re.sub(r'\d+:\d\d:\d\d[,.]\d{3}', move, l) if '-->' in l else l for l in text.split('\n'))


def shared_get(a, src, roots):
    try:
        import posta
        path = posta.shared_path(src)
        client = posta_client(a, roots, 'share') if path else None
        if not client:
            return None
        import megosztas
        client.timeout = 8                             # ha a GitHub lassú, inkább fordítunk
        client.check()

        def old(base):
            return megosztas.find(client, base, [src.get('series')], src.get('season'), src.get('episode'),
                                  src.get('title'), src['cues'])
        text = old(megosztas.DIRS[0])                  # a kézzel készített a legjobb
        if text:
            return text
        text = client.read(path)
        fit = shared_match(text, src['cues'], src.get('raw')) if text else ''
        if fit:
            log('a közös tárból: %s' % path)
            return fit
        if text:
            log('a közös tárban lévő fordítás más változathoz készült, nem használom: %s' % path)
        return old(megosztas.DIRS[1])
    except Exception as e:
        log('közös tár (olvasás): %s' % e)
        return None


def shared_by_name(player, token, state, a, info, prop, roots, bases=(0, 1), kind=''):
    """Nincs forrásfelirat (pl. Mediaset, vagy nem érkezett meg időben): magyar felirat a közös tárból, sorozat és
    rész alapján. A kind a csatorna: az ott készült fordítás megelőzi a régi, ismeretlen eredetű gépit."""
    try:
        import forras
        import megosztas
        prop = prop or {}
        names = [prop.get('series')] if prop.get('series') else ([info['show']] if info['show'] else info.get('strong') or [])
        episode = prop.get('episode') or info['episode']
        season = prop.get('season') if prop.get('season') is not None else info['season']
        if not names or not episode:
            return False
        client = posta_client(a, roots, 'share')
        if not client:
            return False
        client.timeout = 8
        client.check()
        text = None
        places = [megosztas.DIRS[i] for i in bases]
        if kind and kind != 'other':
            places.insert(1, 'magyar/%s' % posta_slug(kind))
        for base in places:
            text = text or megosztas.find(client, base, names, season, episode)
        if not text:
            return False
        dirs = match_series(all_series_dirs(roots), [names[0]], [names[0]]) if roots else []
        saved = forras.save(text, dirs, roots, names[0], season, int(episode), '', fallback_root())
        if not saved or state['token'] != token:
            return bool(saved)
        apply_subtitle(player, saved, token, state)
        notify('Magyar felirat a közös tárból: %s' % short_path(saved), 6000)
        return True
    except Exception as e:
        log('közös tár (név szerint): %s' % e)
        return False


def original_by_name(player, token, state, a, info, prop, roots, it=None, kind='', again=False):
    """Nincs sem magyar, sem a csatornától kapott felirat: a PC-n saját videóból leírt eredeti a közös tárból.
    Az első doboz lefordítja, és a magyart is felteszi; a többi már azt kapja. True, ha kezeltük a részt."""
    try:
        import forditas
        import forras
        import megosztas
        prop = prop or {}
        strong = info.get('strong') or []
        names = [prop.get('series')] if prop.get('series') else ([info['show']] if info['show'] else strong)
        episode = prop.get('episode') or info['episode']
        season = prop.get('season') if prop.get('season') is not None else info['season']
        titles = [prop.get('title'), info.get('title')] + list(strong)
        client = posta_client(a, roots, 'share')
        if not client:
            return False
        client.timeout = 8
        client.check()
        hit = megosztas.find_original(client, names, season, episode, titles)
        if not hit:
            return False
        path, lang, hu_path = hit
        film = '/filmek/' in path
        if film:
            stem = path.split('/')[-1][:-7]
            title = next((t for t in titles if t and megosztas.film_slug(t) == stem), None) or \
                next(t for t in titles if t and megosztas._year_off(megosztas.film_slug(t)) == megosztas._year_off(stem))
            meta = {'film': True, 'title': title, 'series': '', 'season': None, 'episode': None}
        else:
            m = re.search(r's(\d+)e(\d+)\.', path)
            meta = {'series': names[0], 'season': int(m.group(1)), 'episode': int(m.group(2)), 'title': info.get('title') or ''}
        done = existing_translation(meta)
        if again and redo_blocked(done):
            return True
        if done and not again:                         # egy korábbi indításkor már elkészült
            apply_subtitle(player, done, token, state)
            if sbool(a, 'notify', True):
                notify('Magyar felirat betöltve: %s' % basename(done))
            return True
        dirs = []
        if not film and roots:
            dirs = match_series(all_series_dirs(roots), [names[0]], [names[0]])
        src = dict(meta, kind=kind, lang=lang, heard=True, about=(it or {}).get('plot') or '')
        hu = None if again or engine_mode(a, src) == '3' else client.read(hu_path)
        if hu:                                         # egy másik doboz már lefordította
            saved = forras.save(hu, dirs, roots, FILM_DIR if film else names[0], meta['season'], meta['episode'],
                                meta['title'], fallback_root())
            if not saved:
                return False
            log('a közös tárból: %s' % hu_path)
            if state['token'] == token:
                apply_subtitle(player, saved, token, state)
                notify('Magyar felirat a közös tárból: %s' % short_path(saved), 6000)
            return True
        cues = forditas.parse_subs(client.read(path) or '')
        if not cues:
            log('üres vagy olvashatatlan eredeti felirat: %s' % path)
            return False
        used = {}
        log('a PC-n leírt eredeti felirat: %s (%d sor), fordítom' % (path, len(cues)))
        saved = run_translation(a, dict(src, cues=cues, used=used), roots, dirs, player, token, state,
                                again={'old': done} if again else None)
        # szükségből Google-lel készült fordítást nem osztunk meg: a többi doboz készíthet jobbat
        if saved and (engine_mode(a, src) == '1' or not any(e.startswith('Google') for e in used.get('engines', ()))):
            share_original_hu(client, saved, hu_path, meta['title'] or names[0], bool(again))
        return True
    except Exception as e:
        log('eredeti felirat a közös tárból: %r' % e)
        return False


def share_original_hu(client, saved, hu_path, title, overwrite):
    try:
        import forditas
        f = xbmcvfs.File(saved)
        text = forditas.decode(bytes(f.readBytes()))
        f.close()
        client.timeout = 30
        if client.write(hu_path, text, 'Fordítás: %s' % title[:60], overwrite=overwrite):
            log('feltéve a közös tárba: %s' % hu_path)
    except Exception as e:                             # csak a többi doboznak kényelem
        log('közös tár (írás): %s' % e)


def posta_slug(s):
    import posta
    return posta._slug(s)


def shared_put(a, src, roots, text, overwrite=False):
    def work():
        try:
            client = posta_client(a, roots, 'share')
            if client:
                client.check()
                name = '%s %s' % (src.get('series') or '', src.get('title') or '')
                if client.write(path, text, 'Fordítás: %s' % name.strip()[:60], overwrite=overwrite):
                    log('feltéve a közös tárba: %s' % path)
        except Exception as e:                         # csak kényelem: hiba esetén a saját példány megvan
            log('közös tár (írás): %s' % e)
    import posta
    path = posta.shared_path(src)
    if path:
        t = threading.Thread(target=work)
        t.daemon = True
        t.start()


# ---------------------------------------------------------------- felirat a PC-ről (hangból leírva)
NOW = {'id': None, 'token': None}      # az éppen lejátszott, felirat nélküli rész
DECLINED = set()                       # amire ebben a munkamenetben nemet mondott
POLL_SECONDS = 120
POSTA_ERR = {'text': '', 'time': 0.0}
READY_LOCK = threading.Lock()


def sub_roots(a):
    custom = [a.getSetting('custom%d' % i) for i in (1, 2, 3)]
    return find_subtitle_roots(a.getSetting('folder_name'), sbool(a, 'auto_scan', True), custom)


def posta_client(a, roots, setting='pc_whisper'):
    """A GitHub-posta, ha a doboznak van kulcsa hozzá (Felirat/github_felirat.txt); különben None."""
    import posta
    if not sbool(a, setting, True):
        return None
    places = list(roots) + [fallback_root()]
    for r in roots:
        parent = re.sub(r'[^\\/]+[\\/]?$', '', r.rstrip('/\\') + '/')
        if parent and parent not in places:
            places.append(parent)
    for r in places:
        for f in listdir(r)[1]:
            n = f.lower()
            if n.startswith('github') and 'felirat' in n:
                try:
                    h = xbmcvfs.File(join(r, f))
                    raw = h.readBytes()
                    h.close()
                    key = posta.key_from_text(bytes(raw).decode('utf-8', 'ignore'))
                except Exception as e:
                    log('GitHub-kulcsfájl hiba: %r' % e)
                    continue
                if key:
                    return posta.Posta(key, a.getSetting('pc_repo'))
    return None


def posta_error(e):
    """A hibát naplózza, de ugyanazt óránként legfeljebb egyszer írja ki a képernyőre."""
    log('felirat-posta: %s' % e)
    if str(e) != POSTA_ERR['text'] or time.time() - POSTA_ERR['time'] > 3600:
        POSTA_ERR.update(text=str(e), time=time.time())
        notify('Felirat-posta: %s' % e, 8000)


PC_SITES = {'raiplay': 'a RaiPlayen', 'stvr': 'az STVR oldalán', 'ertflix': 'az ERTFLIX-en'}        # amit a PC-n futó Feliratgyár ismer


def pc_meta(kind, it, prop):
    """A felirat nélküli műsor adatai a leíráshoz; None, ha ezt a PC nem tudja leírni."""
    import forras
    if kind == 'stvr':
        return forras.stvr_without_subs(prop) if prop else None
    if kind == 'ertflix':
        return forras.ertflix_without_subs(prop)
    path_id = forras.plugin_params(it.get('path', '')).get('path_id') if it else ''
    if not path_id or 'plugin.video.raitv' not in it.get('path', ''):
        return None
    try:
        return forras.rai_without_subs(path_id)
    except Exception as e:
        log('RaiPlay adatok hiba: %r' % e)
        return None


def pc_transcribe(player, token, state, a, it, roots, again=False, kind='raiplay', prop=None, info=None):
    """Felirat nélküli műsor (RaiPlay, STVR, ERTFLIX): a kész leirat letöltése, vagy kérés a PC-nek.
    True: kezeltük; False: nem lesz felirat; None: ez a műsor vagy doboz nem alkalmas rá."""
    import posta
    if kind not in PC_SITES:
        return None
    client = posta_client(a, roots)
    if not client:
        return None
    meta = pc_meta(kind, it, prop)
    if not meta or not (meta['series'] or meta['title']):
        return None
    path_id = meta['path_id']

    def by_name(base):
        return bool(info) and shared_by_name(player, token, state, a, info, prop, roots, (base,))
    done = existing_translation(meta)
    if again:
        if redo_blocked(done):
            return True
        iid = posta.item_id(kind, path_id)
        try:
            what, data = client.fetch(iid, own=True)
        except posta.PostaHiba as e:
            posta_error(e)
            return True
        if what != 'src':
            return bool(info) and original_by_name(player, token, state, a, info, prop, roots, it, kind, True)
        NOW.update(id=iid, token=token)
        posta.remember(iid, meta)
        pc_ready(a, client, iid, meta, what, data, player, state, again={'old': done})
        return True
    if done:
        apply_subtitle(player, done, token, state)
        if sbool(a, 'notify', True):
            notify('Magyar felirat betöltve: %s' % basename(done))
        return True
    if by_name(0):                                        # a kézzel készített a legjobb
        return True
    iid = posta.item_id(kind, path_id)
    NOW.update(id=iid, token=token)
    waiting = iid in posta.pending()
    try:
        own = engine_mode(a, meta) == '3'
        what, data = client.fetch(iid, own=own)
        if what != 'hu' and not own and by_name(1):
            return True
        if what in ('hu', 'src'):                     # egy másik doboz már kérte: rögtön használható
            posta.remember(iid, meta)
            pc_ready(a, client, iid, meta, what, data, player, state)
            return True
        if not waiting and info and original_by_name(player, token, state, a, info, prop, roots, it, kind):
            return True
        if waiting and not (what == 'status' and data.get('allapot') == 'hiba'):
            notify('Ehhez a részhez már készül a felirat a PC-n', 6000)
            return True
        if iid in DECLINED or state['token'] != token:
            return False
        if not sbool(a, 'pc_ask', True):
            log('nincs kész felirat a PC-ről, és a rákérdezés ki van kapcsolva')
            return False
        if not xbmcgui.Dialog().yesno('Magyar felirat', 'Ehhez a műsorhoz nincs felirat %s.[CR]' % PC_SITES[kind] +
                                      'Leírja a PC a hangból?', nolabel='Nem', yeslabel='Igen', autoclose=20000):
            DECLINED.add(iid)
            return False
        ask = dict(meta, v=1, box=xbmc.getInfoLabel('System.FriendlyName') or 'Kodi', time=int(time.time()))
        client.request(iid, ask)
        posta.remember(iid, meta)
        log('kérés elküldve a PC-nek: %s (%s)' % (meta['title'], iid))
        notify('Elküldtem a kérést. Szólok, ha kész a felirat.', 7000)
        return True
    except posta.PostaHiba as e:
        posta_error(e)
        return False


def pc_ready(a, client, iid, meta, what, text, player, state, again=None):
    """Megérkezett a felirat: ha kell, lefordítjuk, elmentjük, és betöltjük, ha épp ezt a részt nézi."""
    import forditas
    import forras
    import posta
    with READY_LOCK:                                  # a figyelő és a lejátszás ne dolgozza fel kétszer
        entry = posta.pending().get(iid)
        if entry is None:
            return
        roots = sub_roots(a)
        token = NOW['token'] if NOW['id'] == iid and NOW['token'] == state['token'] else None
        playing = player if token is not None and player.isPlayingVideo() else None
        dirs = []
        if not meta.get('film') and roots:
            dirs = match_series(all_series_dirs(roots), [meta['series']], [meta['series']])
        if what == 'hu':
            saved = forras.save(text, dirs, roots, FILM_DIR if meta.get('film') else meta['series'],
                                meta.get('season'), meta.get('episode'), meta.get('title', ''), fallback_root())
            if not saved:
                notify('A magyar feliratot nem tudtam elmenteni', 6000)
                return
            posta.forget(iid)
            if playing:
                _apply_async(playing, saved, token, state)
            notify('Megjött a magyar felirat: %s' % (meta['title'] or meta['series']), 7000)
            return
        cues = forditas.parse_subs(text)
        if not cues:
            posta.forget(iid)
            notify('A PC-ről üres felirat jött: %s' % (meta['title'] or meta['series']), 7000)
            return
        log('leirat megérkezett (%d sor), fordítom: %s' % (len(cues), meta['title']))
        src = dict(meta, cues=cues, heard=True)
        saved = run_translation(a, src, roots, dirs, playing, token, state, quiet=playing is None, again=again)
        if not saved and again:
            posta.forget(iid)
            return
        if not saved:                                 # pl. elfogyott a keret: később újra
            entry['retry'] = time.time() + 1800
            posta.remember(iid, {'retry': entry['retry']})
            return
        posta.forget(iid)
        if playing is None:
            notify('Elkészült a magyar felirat: %s' % (meta['title'] or meta['series']), 8000)
    try:
        f = xbmcvfs.File(saved)
        hu = forditas.decode(bytes(f.readBytes()))
        f.close()
        client.share_hungarian(iid, hu, overwrite=bool(again))
    except Exception as e:                            # csak a többi doboznak kényelem, nem baj, ha kimarad
        log('a magyar felirat megosztása nem sikerült: %r' % e)


def pc_poll(player):
    """Megnézi, elkészült-e valamelyik kért felirat. Kérés nélkül semmit nem tölt le."""
    import posta
    waiting = posta.pending()
    if not waiting:
        return
    a = addon()
    client = posta_client(a, sub_roots(a))
    if not client:
        return
    for iid, meta in sorted(waiting.items(), key=lambda kv: kv[0] != NOW['id']):
        if meta.get('retry', 0) > time.time():
            continue
        try:
            what, data = client.fetch(iid, own=engine_mode(a, {'kind': meta.get('kind') or 'raiplay'}) == '3')
        except posta.PostaHiba as e:
            posta_error(e)
            return
        if what in ('hu', 'src'):
            pc_ready(a, client, iid, meta, what, data, player, player.state)
        elif what == 'status':
            text = data.get('uzenet') or ''
            if data.get('allapot') == 'hiba':
                posta.forget(iid)
                notify('Nem készült felirat (%s): %s' % (meta.get('title', ''), text), 9000)
            elif data.get('allapot') == 'var' and text != meta.get('told'):
                posta.remember(iid, {'told': text})
                notify('%s: %s' % (meta.get('title', ''), text), 9000)


def pc_watch(player, monitor):
    while not monitor.waitForAbort(POLL_SECONDS):
        try:
            pc_poll(player)
        except Exception as e:
            log('felirat-posta figyelő hiba: %r' % e)


def prefetch_next(a, it, roots):
    """A következő RaiPlay-részt is lefordítja a háttérben, ha még nincs magyar felirata."""
    import forras
    if time.time() < COOLDOWN['until']:
        return
    nxt = forras.next_rai_item(it.get('container', ''), it.get('path', ''))
    if not nxt:
        return
    pid = forras.plugin_params(nxt).get('path_id')
    if not pid:
        return
    try:
        src = forras.rai_episode(pid)
    except Exception as e:
        log('következő rész: %r' % e)
        return
    if not src:
        return
    series = all_series_dirs(roots) if roots else {}
    paths = match_series(series, [src.get('series', '')])
    if paths:
        idx, _ = index_episodes(paths)
        if pick(idx, src.get('season'), src.get('episode')):
            return                                         # már van magyar
    if run_translation(a, src, roots, paths, quiet=True):
        notify('A következő rész magyar felirata is elkészült', 4000)


# A saját közmédia-kiegészítők (NRK, SVT, RÚV, Yle, RTV SLO, TVP, france.tv, TF1+, STVR, TVR+, Mediaset):
# ezek „mfprefetch=1” paraméterrel lejátszás nélkül csak bejelentik a rész feliratát (magyarfelirat.prefetch).
PREFETCH_ADDONS = ('plugin.video.nrkhu', 'plugin.video.svtplayhu', 'plugin.video.ruvhu', 'plugin.video.yleareenahu',
                   'plugin.video.rtvslohu', 'plugin.video.tvpvodhu', 'plugin.video.francetvhu', 'plugin.video.tf1plus',
                   'plugin.video.stvr', 'plugin.video.tvrplushu', 'plugin.video.videomediaset',
                   'plugin.video.videomediasethu', 'plugin.video.drnuhu', 'plugin.video.ivysilanihu',
                   'plugin.video.rtsplaytvhu', 'plugin.video.rsiplaytvhu', 'plugin.video.iplayerwwwhu',
                   'plugin.video.rteplayerhu', 'plugin.video.orfonhu', 'plugin.video.hrtihu',
                   'plugin.video.ertflixhu')


def _next_episode_file(container, season, episode):
    """A mappában a következő rész (évad/részszám alapján, a lista sorrendjétől függetlenül):
    {'file', 'season', 'episode', 'title'} vagy None."""
    q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Files.GetDirectory',
         'params': {'directory': container, 'media': 'video', 'properties': ['season', 'episode', 'title']}}
    try:
        r = json.loads(xbmc.executeJSONRPC(json.dumps(q)))
        files = r.get('result', {}).get('files', []) or []
    except Exception as e:
        log('következő rész keresése: %r' % e)
        return None
    best = None
    by_label = []

    def hit(f, sn, ep):
        return {'file': f.get('file'), 'season': sn, 'episode': ep, 'title': f.get('title') or f.get('label') or ''}
    rx = re.compile(r'(?:S\d+\s*E|\b(?:[ée]pisode|episodio|episode|puntata|afsnit|d[íi]l|odcinek|odc|epiz[óo]da|del|osa|þáttur|ep)\.?\s*)(\d+)\b|\b(\d+)\.\s*rész',
                    re.I)
    for f in files:
        if f.get('filetype') == 'directory':
            continue
        if not isinstance(f.get('episode'), int) or f.get('episode', 0) <= 0:
            m = rx.search(f.get('label', '') or '')            # nincs részszám-adat: a címből (S01E05, Épisode 5…)
            if m and int(m.group(1) or m.group(2)) == episode + 1:
                by_label.append(hit(f, season, episode + 1))
            continue
        ep = f.get('episode') if isinstance(f.get('episode'), int) else -1
        sn = f.get('season') if isinstance(f.get('season'), int) else -1
        if ep <= 0:
            continue
        same = season is None or sn in (-1, 0, season)
        if same and ep == episode + 1:
            return hit(f, season if season is not None else (sn if sn > 0 else None), ep)
        if season is not None and sn == season + 1 and ep == 1:
            best = hit(f, sn, ep)
    if not best and len(by_label) == 1:
        best = by_label[0]
    return best


def prefetch_next_any(a, it, roots, cur):
    """A következő rész magyar feliratát a háttérben előre elkészíti (a RaiPlay-féle előfordítás a többi csatornán)."""
    if time.time() < COOLDOWN['until'] or not cur.get('episode'):
        return
    container = it.get('container', '')
    if not any(x in container for x in PREFETCH_ADDONS):
        return
    info = _next_episode_file(container, cur.get('season'), int(cur['episode']))
    if not info or not info['file']:
        log('előfordítás: nincs következő rész a mappában')
        return
    nxt = info['file']
    import forras
    import forditas
    if 'plugin.video.rtsplaytvhu' in nxt or 'plugin.video.rsiplaytvhu' in nxt:
        # svájci adók: a feliratot lejátszás nélkül, közvetlenül az SRG-től kérjük le
        p = forras.plugin_params(nxt)
        if not (p.get('name') or p.get('urn')):
            return
        try:
            src = forras.srgssr_source(nxt)
        except Exception as e:
            log('előfordítás (SRG): %r' % e)
            return
        return _prefetch_translate(a, roots, cur, src)
    t0 = time.time() - 1
    win = xbmcgui.Window(10000)
    win.clearProperty('magyarfelirat.prefetch')
    xbmc.executebuiltin('RunPlugin(%s)' % (nxt + ('&' if '?' in nxt else '?') + 'mfprefetch=1'))
    prop = None
    mon = xbmc.Monitor()
    for _ in range(90):                          # legfeljebb kb. 45 mp-et várunk a bejelentésre
        if mon.waitForAbort(0.5):
            return
        raw = win.getProperty('magyarfelirat.prefetch')
        if raw:
            try:
                prop = json.loads(raw)
            except Exception:
                prop = None
            break
    win.clearProperty('magyarfelirat.prefetch')
    if not prop:
        log('előfordítás: a következő rész nem jelentett feliratot')
        return
    src = None
    if prop.get('kind') == 'dr':                   # a DR és az iVysílání a feliratot a saját mappájába menti
        src = forras.dr_source(t0)
    elif prop.get('kind') == 'ivysilani':
        src = forras.ivysilani_source(nxt, t0)
    elif prop.get('path'):
        try:
            f = xbmcvfs.File(prop['path'])
            text = forditas.decode(f.readBytes())
            f.close()
            cues = forditas.parse_subs(text)
            if cues:
                src = {'cues': cues, 'lang': prop.get('lang', 'it'), 'kind': prop.get('kind', '')}
        except Exception as e:
            log('előfordítás: a felirat nem olvasható: %r' % e)
    else:
        src = forras.get_source({'path': '', 'container': container}, prop)
    if not src:
        return
    for k in ('series', 'season', 'episode', 'title'):
        if not src.get(k) and prop.get(k) not in (None, '', -1):
            src[k] = prop.get(k)
    if prop.get('kind') == 'dr' and not src.get('episode'):
        # a DR kiegészítő nem mondja meg, melyik részt jelenti: a lista adataiból tudjuk. A címet ugyanúgy
        # használjuk sorozatnévnek, mint lejátszáskor, hogy a közös tárban is ugyanoda kerüljön.
        src.update(season=info['season'], episode=info['episode'], series=src.get('series') or info['title'])
    import torles
    if src.get('series') and src.get('episode'):
        torles.remember(nxt, src)
    _prefetch_translate(a, roots, cur, src)


def _prefetch_translate(a, roots, cur, src):
    if not src:
        return
    src['kind'] = src.get('kind') or ''
    if src.get('season') is not None:
        try:
            src['season'] = int(src['season'])
        except Exception:
            src['season'] = None
    if src.get('episode'):
        try:
            src['episode'] = int(src['episode'])
        except Exception:
            src['episode'] = None
    if not translation_enabled(a, src['kind']):
        return
    src['series'] = src.get('series') or cur.get('series', '')
    if src.get('season') is None:
        src['season'] = cur.get('season')
    if not src.get('episode'):
        log('előfordítás: a következő rész száma ismeretlen, kihagyom')
        return
    if existing_translation(src):
        log('előfordítás: a következő résznek már van magyar felirata')
        return
    series = all_series_dirs(roots) if roots else {}
    paths = match_series(series, [src.get('series', '')])
    if paths:
        idx, _ = index_episodes(paths)
        if pick(idx, src.get('season'), src.get('episode')):
            return
    log('előfordítás: %s S%sE%s' % (src.get('series'), src.get('season'), src.get('episode')))
    if run_translation(a, src, roots, paths, quiet=True):
        notify('A következő rész magyar felirata is elkészült', 4000)


def _film_stem(f):
    stem = os.path.splitext(f)[0]
    stem = re.sub(r'\.gepi$', '', stem, flags=re.I)
    return norm(stem)


def find_film_subtitle(roots, titles, strong=None):
    """Filmfelirat a Felirat/Filmek mappából: pontos címegyezés, vagy a fő címek (nem mappa- és
    fájlnevek) hosszú, majdnem teljes részegyezése."""
    exact = {norm(t) for t in titles if len(norm(t)) >= 3}
    main = [norm(t) for t in (strong if strong is not None else titles) if len(norm(t)) >= 8]
    for r in roots:
        d = join(r, FILM_DIR, True)
        for f in listdir(d)[1]:
            if not f.lower().endswith(SUB_EXT):
                continue
            stem = _film_stem(f)
            if not stem:
                continue
            if stem in exact:
                return join(d, f)
            for w in main:
                short, long_ = sorted((stem, w), key=len)
                rest = long_.replace(short, '', 1)
                if rest.isdigit() and len(rest) <= 2:          # „Cím” és „Cím 2”: nem ugyanaz a film
                    continue
                if len(short) >= 8 and short in long_ and len(short) >= 0.75 * len(long_):
                    return join(d, f)
    return None


def watch_downloads(player, token, state, started):
    """Lejátszás közben figyeli, tölt-e le a felhasználó (pl. OpenSubtitlesről) idegen nyelvű
    feliratot; ha igen, lefordítja magyarra."""
    import forditas
    import forras
    seen = set()
    while state['token'] == token:
        xbmc.sleep(3000)
        if state['token'] != token or not player.isPlayingVideo():
            return
        a = addon()
        if not translation_enabled(a, 'downloaded') or IN_PROGRESS:
            continue
        if state.get('hu_token') == token:              # már magyar megy: nem fordítunk
            continue
        d = forras.fresh_downloaded(started)
        if not d or d['path'] in seen:
            continue
        seen.add(d['path'])
        try:
            f = xbmcvfs.File(d['path'])
            cues = forditas.parse_subs(forditas.decode(f.readBytes()))
            f.close()
        except Exception as e:
            log('letöltött felirat nem olvasható: %r' % e)
            continue
        if not cues or forditas.looks_hungarian(cues):
            continue
        info = get_play_info(player)
        custom = [a.getSetting('custom%d' % i) for i in (1, 2, 3)]
        roots = find_subtitle_roots(a.getSetting('folder_name'), sbool(a, 'auto_scan', True), custom)
        title = info['title'] or xbmc.getInfoLabel('Player.Title') or os.path.splitext(d['name'])[0]
        if info['episode']:
            series = all_series_dirs(roots) if roots else {}
            paths = match_series(series, info['titles'], info.get('strong'))
            src = {'cues': cues, 'lang': d['lang'], 'series': info['show'] or (info['titles'] or [title])[0],
                   'season': info['season'], 'episode': info['episode'], 'title': title}
        else:
            paths = []
            src = {'cues': cues, 'lang': d['lang'], 'series': '', 'season': None, 'episode': None,
                   'title': title, 'film': True}
        src['downloaded'] = True
        log('letöltött felirat: %s (%s)' % (d['name'], d['lang']))
        notify('Letöltött felirat – fordítom magyarra…', 4000)
        run_translation(a, src, roots, paths, player, token, state, quiet=False)


# ---------------------------------------------------------------- szolgáltatás
class Player(xbmc.Player):
    def __init__(self):
        super().__init__()
        self.state = {'token': 0}

    def onAVStarted(self):
        try:
            playing = self.getPlayingFile()
        except Exception:
            playing = ''
        if playing and playing == self.state.get('file'):
            # ugyanaz a videó jelezte újra az indulást (DASH-időszakváltás, reklámblokk, sávváltás):
            # nem új lejátszás, a futó fordítás és a betöltött felirat maradjon érvényes
            log('ugyanaz a videó indult újra, nem kezdem elölről')
            return
        self.state['file'] = playing
        self.state['token'] += 1
        tok = self.state['token']
        if not self.isPlayingVideo():
            return
        t = threading.Thread(target=self._run, args=(tok,))
        t.daemon = True
        t.start()
        w = threading.Thread(target=self._watch, args=(tok, time.time() + 15))   # a forrás saját feliratai ne számítsanak
        w.daemon = True
        w.start()

    def _watch(self, tok, started):
        try:
            watch_downloads(self, tok, self.state, started)
        except Exception as e:
            log('figyelő hiba: %r' % e)

    def _run(self, tok):
        try:
            handle(self, tok, self.state)
        except Exception as e:                         # soha ne álljon le a szolgáltatás
            log('hiba: %r' % e)

    def onPlayBackStopped(self):
        self.state['token'] += 1
        self.state['file'] = None

    def onPlayBackEnded(self):
        self.state['token'] += 1
        self.state['file'] = None


def _redo_safe(player):
    try:
        redo(player)
    except Exception as e:
        log('újrafordítási hiba: %r' % e)
        notify('Az újrafordítás nem sikerült, a régi felirat marad', 7000)


def run():
    log('elindult')
    monitor = xbmc.Monitor()
    player = Player()
    t = threading.Thread(target=pc_watch, args=(player, monitor))
    t.daemon = True
    t.start()
    home = xbmcgui.Window(10000)
    home.clearProperty(REDO_PROP)
    while not monitor.abortRequested():
        try:
            if home.getProperty(REDO_PROP):
                home.clearProperty(REDO_PROP)
                r = threading.Thread(target=_redo_safe, args=(player,))
                r.daemon = True
                r.start()
            if not player.isPlayingVideo() and \
                    xbmc.getCondVisibility('Window.IsActive(videos)'):
                remember_focused_item()
        except Exception:
            pass
        if monitor.waitForAbort(0.5):
            break
    del player
