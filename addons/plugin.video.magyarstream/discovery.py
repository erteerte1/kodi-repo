# -*- coding: utf-8 -*-
"""Automatic discovery of an add-on's menus, without teaching.

Walks the add-on's own menu a few levels deep and recognises entries by name:
latest films / series, genre submenus, year menus (template from two year
entries) and saved-search history (template from two previous searches).

Safety: search, settings, login, download and similar entries are never
opened, because they may open a keyboard or change something in the add-on.
Only folders of the same add-on are visited; nothing is played.
"""
import re
from catalog import normalized, strip_tags, safe_route, GENRES, read_json, write_json, routes, TEMPLATE_KINDS
from search_profiles import sample_template

AUTO_FILE = 'auto_routes.json'
MAX_DIRS = 30          # directory listings per add-on
MAX_DEPTH = 2          # root = 0

# Never opened: may ask for input, change state or leave the add-on.
SKIP = re.compile(r'(keres|search|such|recherch|cerca|busca|beallit|setting|einstellung|option|tool|eszkoz|'
                  r'login|bejelentkez|kijelentkez|logout|sign ?in|sign ?out|account|fiok|profil|regisztr|'
                  r'letolt|download|cache|torles|torol|clear|delete|update|frissit|upgrade|install|telepit|'
                  r'sugo|help|about|nevjegy|info$|log$|naplo|debug|kedvenc|favorit|watchlist|lejatszasi lista|'
                  r'playlist|queue|elozmeny|history|megnezett|watched|folytat|continue|resume|'
                  r'trakt|real.?debrid|premiumize|alldebrid|pair|parosit|qr)', re.I)
HISTORY = re.compile(r'(keresesi elozmeny|korabbi keres|elozo keres|legutobbi keres|mentett keres|'
                     r'search history|recent search|previous search|saved search|letzte suche|suchverlauf)', re.I)
NEWWORD = r'(uj|ujdonsag|legujabb|friss|legfrissebb|frissen|nemreg|latest|new|newest|recent|recently|neu|neue|neuen|neuer|neueste|aktuell|nouveaux|nouvelles|nuove|nouveau|nuovi|ultimi|novedad)'
MOVIEWORD = r'(film|filmek|filme|films|mozi|mozifilm\w*|movie|movies|kino|spielfilm\w*|peliculas?)'
SHOWWORD = r'(sorozat|sorozatok|epizod|epizodok|resz|reszek|evad|series|serie|serien|show|shows|tv ?show|episode|episodes|folge|folgen)'
GENREMENU = re.compile(r'\b(mufaj\w*|kategori\w*|genre\w*|kategorie\w*|categor\w*|generi|generos?)\b', re.I)
YEARMENU = re.compile(r'(^ev$|^evek$|\bevszam\w*|\bev szerint|\bmegjelenes eve|\byears?\b|\bjahr\w*|\bannee|\banno\b)', re.I)
YEARITEM = re.compile(r'^\s*((?:19|20)\d\d)\s*$')


def norm(label):
    t = normalized(strip_tags(label))
    return ' '.join(re.sub(r'[^0-9a-z ]+', ' ', t).split())


def classify(label):
    t = norm(label)
    if not t:
        return None
    if HISTORY.search(t):
        return 'history'
    if SKIP.search(t):
        return 'skip'
    has_new = re.search(r'\b' + NEWWORD + r'\b', t)
    if GENREMENU.search(t):
        return 'genremenu'
    if YEARMENU.search(t):
        return 'yearmenu'
    if re.search(r'\b' + MOVIEWORD + r'\b', t):
        return 'movies_new' if has_new else 'movies'
    if re.search(r'\b' + SHOWWORD + r'\b', t):
        return 'shows_new' if has_new else 'shows'
    if has_new:
        return 'new'
    return 'other'


def genre_of(label):
    t = norm(label)
    for g, names in GENRES.items():
        for n in names:
            n2 = norm(n)
            if t == n2 or t.startswith(n2 + ' ') or t == n2 + 'ek' or t == n2 + 'ok':
                return g
    return None


class Walker:
    def __init__(self, aid, rpc, progress=None):
        self.aid = aid; self.rpc = rpc; self.progress = progress
        self.count = 0; self.cache = {}

    def list(self, path):
        if path in self.cache:
            return self.cache[path]
        if self.count >= MAX_DIRS or (self.progress and self.progress.iscanceled()):
            return None
        self.count += 1
        try:
            files = self.rpc('Files.GetDirectory', {'directory': path, 'media': 'video', 'properties': ['title'], 'limits': {'start': 0, 'end': 200}}).get('files')
        except Exception:
            files = None
        self.cache[path] = files if isinstance(files, list) else None
        return self.cache[path]

    def folders(self, files):
        out = []
        for v in files or []:
            if not isinstance(v, dict) or v.get('filetype') != 'directory':
                continue
            p = v.get('file', '')
            lab = strip_tags(v.get('label') or v.get('title') or '')
            if lab and p and safe_route(self.aid, p) and p.startswith('plugin://' + self.aid + '/'):
                out.append((lab, p))
        return out


def playable_share(files):
    files = [v for v in files or [] if isinstance(v, dict)]
    if not files:
        return 0.0
    return sum(1 for v in files if v.get('filetype') == 'file') / float(len(files))


def looks_like_list(files):
    """A content list (titles), not another menu of genres, years or sections."""
    files = [v for v in files or [] if isinstance(v, dict)]
    if playable_share(files) >= 0.5:
        return True
    labels = [strip_tags(v.get('label') or v.get('title') or '') for v in files if v.get('filetype') == 'directory']
    menuish = sum(1 for l in labels if genre_of(l) or YEARITEM.match(l) or classify(l) not in ('other', None))
    return len(files) >= 15 and menuish < len(labels) * 0.3


def discover(aid, rpc, progress=None):
    """Returns {kind: (path, breadcrumb)} for what could be recognised."""
    w = Walker(aid, rpc, progress)
    root = 'plugin://%s/' % aid
    found = {}
    tree = []                       # (depth, label, path, class, breadcrumb)
    frontier = [(0, '', root, 'Főmenü')]
    while frontier:
        depth, lab, path, crumb = frontier.pop(0)
        files = w.list(path)
        if files is None:
            continue
        for clab, cpath in w.folders(files):
            cls = classify(clab)
            bc = crumb + ' › ' + clab
            tree.append((depth + 1, clab, cpath, cls, bc))
            if cls in ('skip', 'history'):
                continue
            # Go deeper only into menus that can contain what we look for.
            if depth + 1 < MAX_DEPTH and cls in ('movies', 'shows', 'new', 'movies_new', 'shows_new'):
                frontier.append((depth + 1, clab, cpath, bc))

    def first(classes, under=None):
        for d, lab, p, cls, bc in tree:
            if cls in classes and (under is None or under(bc)):
                return p, bc
        return None

    def content_or_child(hit):
        """A 'Filmek' entry may be a submenu; prefer its 'latest' child or itself if it lists titles."""
        if not hit:
            return None
        p, bc = hit
        files = w.list(p)
        if files is None:
            return None
        if looks_like_list(files):
            return p, bc
        for clab, cpath in w.folders(files):
            c = classify(clab)
            if c in ('new', 'movies_new', 'shows_new'):
                sub = w.list(cpath)
                if sub is not None and looks_like_list(sub):
                    return cpath, bc + ' › ' + clab
        for clab, cpath in w.folders(files):   # e.g. "Összes film"
            if re.search(r'\b(osszes|all|alle|tout|tutti|minden)\b', norm(clab)):
                sub = w.list(cpath)
                if sub is not None and looks_like_list(sub):
                    return cpath, bc + ' › ' + clab
        return None

    movies = content_or_child(first(('movies_new',))) or content_or_child(first(('movies',)))
    shows = content_or_child(first(('shows_new',))) or content_or_child(first(('shows',)))
    if not movies and not shows:
        nw = content_or_child(first(('new',)))
        if nw: movies = nw
    if movies: found['movies'] = movies
    if shows and (not movies or shows[0] != movies[0]): found['shows'] = shows

    # Genre submenu: prefer the one in the films branch, then any.
    for pref in (lambda bc: re.search(MOVIEWORD, norm(bc)), None):
        hit = first(('genremenu',), pref)
        if not hit:
            continue
        files = w.list(hit[0]) or []
        for clab, cpath in w.folders(files):
            g = genre_of(clab)
            if g and 'genre:' + g not in found:
                found['genre:' + g] = (cpath, hit[1] + ' › ' + clab)
        if any(k.startswith('genre:') for k in found):
            break

    # Year menu: two year entries must give the same template.
    hit = first(('yearmenu',))
    if hit:
        years = [(YEARITEM.match(lab).group(1), p) for lab, p in w.folders(w.list(hit[0]) or []) if YEARITEM.match(lab)]
        tpl = template_from(aid, years)
        if tpl:
            found['year'] = (tpl, hit[1] + ' › (évszám)')

    # Saved searches: previous search entries show where the add-on puts the word.
    hit = first(('history',))
    if hit:
        entries = [(lab, p) for lab, p in w.folders(w.list(hit[0]) or []) if classify(lab) not in ('skip',)]
        cands = []
        for lab, p in entries:
            term = strip_tags(lab).strip()
            if 2 <= len(term) <= 60:
                cands.append((term, p))
        tpl = template_from(aid, cands)
        if tpl:
            found['search'] = (tpl, hit[1] + ' › (korábbi keresések)')
    return found, w.count


def template_from(aid, samples):
    """Two different samples giving the same template -> that template."""
    seen = {}
    for term, p in samples[:12]:
        t = sample_template(p, aid, term)
        if t and safe_route(aid, t, True):
            seen.setdefault(t, set()).add(term)
            if len(seen[t]) >= 2:
                return t
    return None


# ---- remembering which routes came from discovery --------------------------

def auto_kinds(profile):
    a = read_json(profile, AUTO_FILE, {})
    return {k: set(v) for k, v in a.items() if isinstance(v, list)} if isinstance(a, dict) else {}


def proposals(profile, aid, found):
    """Only kinds not taught by hand (or set by an earlier discovery) are offered."""
    cfg = routes(profile).get(aid, {}); auto = auto_kinds(profile).get(aid, set())
    out = []
    for kind, (path, crumb) in found.items():
        if cfg.get(kind) and kind not in auto:
            continue                                   # manual teaching wins
        if cfg.get(kind) == [path]:
            continue                                   # nothing new
        out.append((kind, path, crumb))
    order = {'movies': 0, 'shows': 1, 'search': 2, 'year': 3}
    return sorted(out, key=lambda x: (order.get(x[0], 9), x[0]))


def save(profile, aid, chosen):
    cfg = read_json(profile, 'catalog_routes_v4.json', {})
    entry = cfg.setdefault(aid, {})
    auto = read_json(profile, AUTO_FILE, {})
    mine = set(auto.get(aid, []))
    for kind, path, _ in chosen:
        if not safe_route(aid, path, kind in TEMPLATE_KINDS):
            continue
        entry[kind] = [path]; mine.add(kind)
    auto[aid] = sorted(mine)
    write_json(profile, 'catalog_routes_v4.json', cfg)
    write_json(profile, AUTO_FILE, auto)


def mark_manual(profile, aid, kind):
    """Called after hand teaching: discovery must not overwrite it later."""
    auto = read_json(profile, AUTO_FILE, {})
    if kind is None:
        auto.pop(aid, None)
    elif kind in auto.get(aid, []):
        auto[aid] = [k for k in auto[aid] if k != kind]
    write_json(profile, AUTO_FILE, auto)
