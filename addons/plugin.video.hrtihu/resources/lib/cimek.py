# -*- coding: utf-8 -*-
"""Horvát cím -> nemzetközi cím a TMDb alapján, hogy az OpenSubtitles is megtalálja a műsort.

A HRTi csak a horvát címet adja meg. Három forrásból gyűjtünk jelölteket: a horvát cím keresése, a TMDb listája a
HRTi műsorairól, és a cím tulajdonneveinek keresése ragozás nélkül („Umorstva u Midsomeru” -> „midsomer”). Csak akkor
fogadunk el találatot, ha a cím és az ország (film esetén az év is) egyértelműen egy műsorra mutat."""
import re
import unicodedata

ORSZAG = {
    'GB': ('en', 'united kingdom|great britain|uk|velika britanija|ujedinjeno kraljevstvo|england'),
    'US': ('en', 'united states|usa|us|sjedinjene drzave|sjedinjene americke drzave|sad'),
    'IE': ('en', 'ireland|irska'), 'AU': ('en', 'australia|australija'), 'CA': ('en', 'canada|kanada'),
    'NZ': ('en', 'new zealand|novi zeland'), 'DE': ('de', 'germany|njemacka'), 'AT': ('de', 'austria|austrija'),
    'CH': ('de', 'switzerland|svicarska'), 'FR': ('fr', 'france|francuska'), 'BE': ('fr', 'belgium|belgija'),
    'IT': ('it', 'italy|italija'), 'ES': ('es', 'spain|spanjolska'), 'PT': ('pt', 'portugal'),
    'BR': ('pt', 'brazil'), 'MX': ('es', 'mexico|meksiko'), 'AR': ('es', 'argentina'),
    'DK': ('da', 'denmark|danska'), 'SE': ('sv', 'sweden|svedska'), 'NO': ('no', 'norway|norveska'),
    'FI': ('fi', 'finland|finska'), 'IS': ('is', 'iceland|island'), 'NL': ('nl', 'netherlands|nizozemska'),
    'PL': ('pl', 'poland|poljska'), 'CZ': ('cs', 'czech republic|czechia|ceska'), 'SK': ('sk', 'slovakia|slovacka'),
    'HU': ('hu', 'hungary|madarska'), 'RO': ('ro', 'romania|rumunjska'), 'GR': ('el', 'greece|grcka'),
    'TR': ('tr', 'turkey|turska'), 'JP': ('ja', 'japan'), 'KR': ('ko', 'south korea|juzna koreja'),
    'IL': ('he', 'israel|izrael'), 'IR': ('fa', 'iran'), 'BA': ('bs', 'bosnia|bosnia and herzegovina|bosna i hercegovina'),
    'RS': ('sr', 'serbia|srbija'), 'SI': ('sl', 'slovenia|slovenija'), 'HR': ('hr', 'croatia|hrvatska'),
}
NEV = {n: iso for iso, (_, names) in ORSZAG.items() for n in names.split('|')}
ALTALANOS = {'inspektor', 'inspector', 'hotel', 'doktor', 'profesor', 'istraga', 'slucaj', 'misterij', 'serija'}


def norm(t):
    t = (t or '').replace('đ', 'd').replace('Đ', 'D').replace('ł', 'l')
    t = ''.join(c for c in unicodedata.normalize('NFKD', t) if not unicodedata.combining(c)).lower()
    return ' '.join(re.findall(r'[a-z0-9]+', t))


def countries(text):
    """'United Kingdom, Italy' -> {'GB', 'IT'}"""
    return {NEV[norm(x)] for x in re.split(r'[,/;]', text or '') if norm(x) in NEV}


def same_word(a, b):
    """Ragozott alakok is: midsomeru/midsomer, sommerdahlova/sommerdahl, anatomija/anatomy."""
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n >= 5 and n >= min(len(a), len(b)) * 0.75 and max(len(a), len(b)) - n <= 4


def proper(title):
    """A cím belsejében nagybetűs (tehát tulajdonnév) szavak; egyszavas címnél maga a szó."""
    words = re.findall(r'\w+', title or '', re.U)
    inner = [w for w in words[1:] if w[:1].isupper() and len(w) >= 5] or ([words[0]] if len(words) == 1 else [])
    return [norm(w) for w in inner if norm(w) not in ALTALANOS]


def stems(word):
    """Keresőszavak a ragok levágásával: 'midsomeru' -> midsomeru, midsomer; 'maigretovi' -> maigret is."""
    out = [word]
    for suf in ('ovoj', 'ovom', 'ovih', 'ove', 'ova', 'ovi', 'evi', 'eva', 'eve', 'om', 'em', 'u', 'a', 'e', 'i'):
        if word.endswith(suf) and len(word) - len(suf) >= 5:
            out.append(word[:-len(suf)])
            break
    return out[::-1]


def score(title, isos, year, cand, in_list, tv):
    names = {norm(cand.get(k)) for k in ('name', 'title', 'original_name', 'original_title')} - {''}
    t = norm(title)
    own = [w for w in t.split() if len(w) >= 5]
    theirs = {w for n in names for w in n.split() if len(w) >= 5}
    pts = 0.0
    if t in names:
        pts = 4.0
    else:
        hit = [w for w in own if any(same_word(w, x) for x in theirs)]
        if any(w in proper(title) for w in hit):
            pts = 3.0
        elif hit:
            pts = 2.0
    if not pts:
        return 0.0
    if in_list:
        pts += 2.0
    if isos:
        if tv and cand.get('origin_country'):
            pts += 1.5 if isos & set(cand['origin_country']) else -2.0
        elif cand.get('original_language'):
            pts += 1.0 if cand['original_language'] in {ORSZAG[i][0] for i in isos} else -0.5
    date = (cand.get('first_air_date') or cand.get('release_date') or '')[:4]
    if year and date.isdigit():
        diff = abs(int(year) - int(date))
        if tv:
            pts += 0.5 if diff <= 1 else (0 if diff <= 10 else -2.0)      # a HRTi-nél ez néha csak az évadé
        else:
            pts += 1.5 if diff <= 1 else (0 if diff <= 2 else -2.0)
    return pts


def hrti_list(get, kind):
    """A TMDb szerint a HRTi-n elérhető műsorok."""
    ids = [p['provider_id'] for p in get('/watch/providers/%s' % kind, watch_region='HR').get('results') or []
           if re.match(r'hrti\b', (p.get('provider_name') or ''), re.I)]
    out, page, pages = [], 1, 1
    while ids and page <= min(pages, 20):
        d = get('/discover/%s' % kind, watch_region='HR', with_watch_providers='|'.join(map(str, ids)), language='en-US',
                sort_by='popularity.desc', page=page)
        pages = d.get('total_pages') or 1
        out += [{k: x.get(k) for k in ('id', 'name', 'title', 'original_name', 'original_title', 'origin_country',
                                       'original_language', 'first_air_date', 'release_date')} for x in d.get('results') or []]
        page += 1
    return out


def find(get, listed, title, country, year, tv):
    """-> {'id', 'cim', 'eredeti', 'ev', 'imdb'} vagy None. get(útvonal, **paraméterek): TMDb-hívás."""
    kind, isos = ('tv' if tv else 'movie'), countries(country)
    cands = {c['id']: c for c in listed}
    inlist = set(cands)

    def best():
        pts = sorted(((score(title, isos, year, c, i in inlist, tv), i) for i, c in cands.items()), reverse=True)
        if not pts or pts[0][0] < 4 or (len(pts) > 1 and pts[0][0] - pts[1][0] < 1):
            return None
        return pts[0][1]

    def add(query, lang):
        for c in (get('/search/%s' % kind, query=query, language=lang).get('results') or [])[:15]:
            # ugyanaz a műsor több nyelven is jöhet: a jobban illő változat marad
            old = cands.get(c['id'])
            if not old or score(title, isos, year, c, False, tv) > score(title, isos, year, old, False, tv):
                cands[c['id']] = c
    add(title, 'hr-HR')
    if best() is None:
        for w in proper(title)[:3]:
            for q in stems(w)[:2]:
                add(q, 'en-US')
    i = best()
    if i is None:
        return None
    d = get('/%s/%s' % (kind, i), language='en-US', append_to_response='external_ids')
    orig = d.get('original_name') or d.get('original_title') or ''
    return {'id': i, 'cim': d.get('name') or d.get('title') or orig, 'eredeti': orig,
            'ev': (d.get('first_air_date') or d.get('release_date') or '')[:4],
            'imdb': d.get('imdb_id') or (d.get('external_ids') or {}).get('imdb_id') or ''}
