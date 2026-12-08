# -*- coding: utf-8 -*-
"""Magyar felirat automatikusan – a keresés és betöltés logikája."""
import json
import os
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


def find_subtitle_roots(folder_name, auto_scan, custom):
    """A 'Felirat' mappák listája: saját mappák + a meghajtókon talált példányok."""
    # a beállított név mellett a Felirat/Feliratok alakot is mindig elfogadjuk
    targets = {norm(folder_name or 'Felirat'), 'felirat', 'feliratok'}
    found = [c for c in custom if c]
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


def match_series(series, titles):
    """A lejátszott műsor címei alapján a legjobban illő sorozatmappá(k)."""
    ntitles = [norm(t) for t in titles if norm(t)]
    best, best_score = [], 0
    for name, paths in series.items():
        n = norm(name)
        if len(n) < 2:
            continue
        score = 0
        for t in ntitles:
            if t == n:
                score = max(score, 300)
            elif len(n) >= 3 and n in t:
                score = max(score, 200 + len(n))      # hosszabb egyezés erősebb
            elif len(t) >= 4 and t in n:
                score = max(score, 100 + len(t))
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
    LAST_ITEM.update(time=time.time(), label=label, title=lab('ListItem.Title'),
                     show=lab('ListItem.TVShowTitle'), season=lab('ListItem.Season'),
                     episode=lab('ListItem.Episode'), folder=lab('Container.FolderName'),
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


def episode_from_filename(fname):
    stem = os.path.splitext(fname)[0]
    m = re.findall(r's(\d{1,2})\s*[ ._-]?\s*e(\d{1,3})', stem, re.I)
    if not m:
        m = re.findall(r'(?<!\d)(\d{1,2})x(\d{1,3})(?!\d)', stem, re.I)
    if m:
        return int(m[-1][0]), int(m[-1][1])
    return None


def index_episodes(series_paths):
    """{(évad, rész): útvonal} és az összes feliratfájl listája."""
    idx, allfiles = {}, []
    for p in series_paths:
        dirs, files = listdir(p)
        cand = [(p, f) for f in files]
        for d in dirs:                                 # pl. Estranei/S1/...
            cand += [(join(p, d, True), f) for f in listdir(join(p, d, True))[1]]
        for base, f in cand:
            if not f.lower().endswith(SUB_EXT):
                continue
            full = join(base, f)
            allfiles.append(full)
            se = episode_from_filename(f)
            if se and (se not in idx or hu_pref(full) < hu_pref(idx[se])):
                idx[se] = full
    return idx, allfiles


def hu_pref(path):
    """Kisebb = jobb: a HUN / magyar / .hu jelű fájl előnyt kap."""
    n = basename(path).lower()
    hu = re.search(r'hun|magyar|(?<![a-z])hu(?![a-z])', os.path.splitext(n)[0])
    return (0 if hu else 1, len(n))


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
    return {'show': show, 'title': title, 'titles': titles,
            'season': season, 'episode': episode}


def pick(idx, season, episode):
    if episode is None:
        return None
    if season is not None and (season, episode) in idx:
        return idx[(season, episode)]
    seasons = {s for (s, _) in idx}
    if season is None:
        if len(seasons) == 1:
            return idx.get((seasons.pop(), episode))
        return idx.get((1, episode))
    return None


def sort_key(path):
    se = episode_from_filename(basename(path))
    return (0, se[0], se[1], '') if se else (1, 0, 0, basename(path).lower())


# ---------------------------------------------------------------- betöltés
def apply_subtitle(player, src, token, state):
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
        idx = len(player.getAvailableSubtitleStreams()) - 1
    except Exception:
        idx = -1
    player.showSubtitles(True)
    # ha a kiegészítő utólag visszaváltana az olaszra, még egyszer ráállunk a magyarra
    for wait in (2500, 5000):
        xbmc.sleep(wait)
        if state['token'] != token or not player.isPlayingVideo():
            return
        if idx >= 0:
            player.setSubtitleStream(idx)
        player.showSubtitles(True)


def handle(player, token, state):
    a = addon()
    try:
        delay = int(float(a.getSetting('delay') or 2))
    except ValueError:
        delay = 2
    xbmc.sleep(delay * 1000)
    if state['token'] != token or not player.isPlayingVideo():
        return
    debug = sbool(a, 'debug')
    info = get_play_info(player)
    log('lejátszás: %r' % info)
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
        return
    series = all_series_dirs(roots)
    paths = match_series(series, info['titles'])
    se_txt = 'S%sE%s' % (info['season'] if info['season'] is not None else '?',
                         info['episode'] if info['episode'] is not None else '?')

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


# ---------------------------------------------------------------- szolgáltatás
class Player(xbmc.Player):
    def __init__(self):
        super().__init__()
        self.state = {'token': 0}

    def onAVStarted(self):
        self.state['token'] += 1
        tok = self.state['token']
        if not self.isPlayingVideo():
            return
        t = threading.Thread(target=self._run, args=(tok,))
        t.daemon = True
        t.start()

    def _run(self, tok):
        try:
            handle(self, tok, self.state)
        except Exception as e:                         # soha ne álljon le a szolgáltatás
            log('hiba: %r' % e)

    def onPlayBackStopped(self):
        self.state['token'] += 1

    def onPlayBackEnded(self):
        self.state['token'] += 1


def run():
    log('elindult')
    monitor = xbmc.Monitor()
    player = Player()
    while not monitor.abortRequested():
        try:
            if not player.isPlayingVideo() and \
                    xbmc.getCondVisibility('Window.IsActive(videos)'):
                remember_focused_item()
        except Exception:
            pass
        if monitor.waitForAbort(0.5):
            break
    del player
