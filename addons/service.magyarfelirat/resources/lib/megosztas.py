# -*- coding: utf-8 -*-
"""A pendrive-on már meglévő magyar feliratok a közös tárban (privát GitHub-tároló):
  magyar/sajat/<sorozat>/sSSeRR.srt   kézzel odatett (pl. ChatGPT-vel készült) feliratok
  magyar/regi/<sorozat>/sSSeRR.srt    korábbi gépi fordítások
  magyar/sajat|regi/filmek/<cím>.srt  filmek
  eredeti/<sorozat>/sSSeRR.<nyelv>.srt, eredeti/filmek/<cím>.<nyelv>.srt
                                      a PC-n saját videóból leírt, még le nem fordított feliratok
A csatorna a fájlnévből nem derül ki, ezért ezeket a sorozat neve alapján keressük, és ha van forrásfelirat,
csak akkor használjuk, ha az időzítésük illik hozzá."""
import re
import time

import felirat
import forditas
import forras
import posta
from naplo import write as log

DIRS = ('magyar/sajat', 'magyar/regi')
ORIGINALS = 'eredeti'
_LISTS = {}


def film_slug(title):
    return posta._slug(forras.safe_folder(title)[:80])


def _read(path):
    h = felirat.xbmcvfs.File(path)
    try:
        raw = bytes(h.readBytes())
    finally:
        h.close()
    for enc in ('utf-8-sig', 'cp1250'):                # a régi magyar feliratok gyakran cp1250-esek
        try:
            return raw.decode(enc).replace('\r\n', '\n').replace('\r', '\n')
        except UnicodeDecodeError:
            pass
    return raw.decode('latin-1')


def _mixed_root(path, roots):
    """Maga a Felirat mappa (vagy más gyűjtőmappa) nem sorozat. Egyetlen, sorozatmappán kívül hagyott felirat miatt
    az összes sorozat feliratai egy közös „felirat” sorozatként is felkerülnének."""
    if path.rstrip('/\\') not in {r.rstrip('/\\') for r in roots}:
        return False
    return felirat.norm(felirat.basename(path)) in ('felirat', 'feliratok') or \
        any(not felirat.RE_FILE_SEASON.search(d) for d in felirat.listdir(path)[0])


def collect(roots, step=lambda name: None, loose=None):
    """{tárolóbeli útvonal: szöveg} – részenként a legjobb (a saját megelőzi a gépit), csak magyar nyelvűek.
    A loose listába kerülnek a sorozatmappán kívül talált, ezért kihagyott feliratfájlok."""
    internal = felirat.fallback_root().rstrip('/\\').lower()
    out, skipped = {}, 0

    def add(full, tail):
        nonlocal skipped
        try:
            text = _read(full)
            cues = forditas.parse_subs(text)
        except Exception as e:
            log('nem olvasható: %s (%r)' % (full, e))
            cues = []
        if len(cues) < 10 or not forditas.looks_hungarian(cues):
            skipped += 1                               # idegen nyelvű forrás, üres vagy más formátum
            return
        own = not forras.is_auto(full) and not full.lower().startswith(internal)
        out['%s/%s.srt' % (DIRS[0] if own else DIRS[1], tail)] = text

    for name, paths in sorted(felirat.all_series_dirs(roots).items()):
        slug = posta._slug(name)
        if not slug or slug == 'filmek':
            continue
        for p in [p for p in paths if _mixed_root(p, roots)]:
            if loose is not None:
                loose += [felirat.join(p, f) for f in felirat.listdir(p)[1] if f.lower().endswith(felirat.SUB_EXT)]
        paths = [p for p in paths if not _mixed_root(p, roots)]
        if not paths:
            continue
        step(name)
        idx, _ = felirat.index_episodes(paths)
        for (season, episode), full in sorted(idx.items()):
            add(full, '%s/s%02de%02d' % (slug[:80], season or 1, episode))
    films = {}
    for r in roots:
        d = felirat.join(r, felirat.FILM_DIR, True)
        for f in felirat.listdir(d)[1]:
            if f.lower().endswith('.srt'):
                stem = re.sub(r'(?i)(\.gepi|[._ -](?:hu|hun|magyar))+$', '', f[:-4])
                slug, full = film_slug(stem), felirat.join(d, f)
                if len(slug) >= 3 and (slug not in films or felirat.hu_pref(full) < felirat.hu_pref(films[slug])):
                    films[slug] = full
    step('Filmek')
    for slug, full in sorted(films.items()):
        add(full, 'filmek/' + slug)
    return out, skipped


def _series_dirs(client, base):
    ts, names = _LISTS.get(base, (0, []))
    if time.time() - ts > 600:
        names = client.names(base)
        _LISTS[base] = (time.time(), names)
    return names


def _fits(text, cues):
    """A kézi fordításban lehet pár összevont sor, ezért megengedőbb, mint a közös tár saját fordításainál."""
    start = lambda c: {t.split(' ')[0] for t, _ in c}
    got, own = start(forditas.parse_subs(text)), start(cues)
    return bool(own) and bool(got) and len(got & own) >= 0.8 * min(len(got), len(own)) and \
        min(len(got), len(own)) >= 0.6 * max(len(got), len(own))


def find(client, base, names, season, episode, title='', cues=None):
    """Felirat szövege a kézi (sajat) vagy a régi gépi (regi) feliratok közül, vagy None."""
    paths = []
    if episode:
        dirs = {d: [d] for d in _series_dirs(client, base) if d != 'filmek'}
        names = [n for n in names if n]
        for d in felirat.match_series(dirs, names, names)[:2]:
            paths.append('%s/%s/s%02de%02d.srt' % (base, d, int(season or 1), int(episode)))
    elif title and cues and len(film_slug(title)) >= 3 and _series_dirs(client, base):
        paths.append('%s/filmek/%s.srt' % (base, film_slug(title)))
    for p in paths:
        text = client.read(p)
        if text and (cues is None or _fits(text, cues)):
            log('a közös tárból: %s' % p)
            return text
        if text:
            log('a közös tárban lévő felirat időzítése más, nem használom: %s' % p)
    return None


def _year_off(slug):
    return re.sub(r'-(?:19|20)\d\d$', '', slug)


def find_original(client, names, season, episode, titles=()):
    """A PC-n leírt, eredeti nyelvű felirat helye: (útvonal, nyelv, a magyar párjának a helye) vagy None.
    Sorozatnál cím és rész, filmnél a teljes cím alapján (az évszám eltérhet)."""
    base = client.names(ORIGINALS)                     # nem gyorsítótárazzuk: a frissen feltöltött is kell
    if not base:
        return None
    if episode:
        dirs = {d: [d] for d in base if d != 'filmek'}
        names = [n for n in names if n]
        for d in felirat.match_series(dirs, names, names)[:2]:
            idx = {}
            for f in sorted(client.names('%s/%s' % (ORIGINALS, d))):
                m = re.match(r's(\d+)e(\d+)\.([a-z]{2})\.srt$', f)
                if m:
                    idx.setdefault((int(m.group(1)), int(m.group(2))), (f, m.group(3)))
            hit = felirat.pick(idx, int(season) if season is not None else None, int(episode))
            if hit:
                return '%s/%s/%s' % (ORIGINALS, d, hit[0]), hit[1], '%s/%s/%s.srt' % (DIRS[1], d, hit[0][:-7])
        return None
    want = [film_slug(t) for t in titles if t]
    want = [w for w in want if len(w) >= 3]
    if 'filmek' not in base or not want:
        return None
    files = {}
    for f in sorted(client.names(ORIGINALS + '/filmek')):
        m = re.match(r'(.+)\.([a-z]{2})\.srt$', f)
        if m:
            files.setdefault(m.group(1), (f, m.group(2)))
    for same in (lambda a, b: a == b, lambda a, b: _year_off(a) == _year_off(b) and (a == _year_off(a) or b == _year_off(b))):
        for w in want:
            for stem in sorted(files):
                if same(w, stem):
                    f, lang = files[stem]
                    return '%s/filmek/%s' % (ORIGINALS, f), lang, '%s/filmek/%s.srt' % (DIRS[1], stem)
    return None
