# -*- coding: utf-8 -*-
"""A felirat rendbetétele a doboz saját erejéből, fordítókeret nélkül:
  clean()   – a hallássérülteknek szánt zajleírások kivétele a forrásból, még fordítás előtt
  speakers()/colorize() – a beszélők színe: a fordító színek nélkül kapja a szöveget, a végén tesszük vissza
  polish()  – magyar írásjelek, értelmes sortörés és elég olvasási idő a kész fordításban
Kodi nélkül is futtatható."""
import re

from forditas import edge

WIDTH = 42                # ennyi karakter fér ki kényelmesen egy sorban
CPS = 16.0                # ennyi karaktert lehet kényelmesen elolvasni egy másodperc alatt
MAX_TIME = 7.0            # ennél tovább nem marad kint egy kiírás a mi hosszabbításunktól
GAP = 0.08                # ennyi szünet marad a következő kiírás előtt

DASH = re.compile(r'^\s*((?:<[^>]+>)*)\s*[-–—]\s*(?=\S)')
TAG = re.compile(r'<[^>]+>')


# ---------------------------------------------------------------- zajleírások
def _clean_body(body):
    dashes = sum(bool(DASH.match(l)) for l in body.split('\n'))
    t = re.sub(r'\[[^\[\]]*\]', ' ', body)                                 # [musica], [porta che sbatte]
    plain = TAG.sub('', t).strip()
    m = re.match(r'^\(([^()]*)\)$', plain)
    if m and len(m.group(1).split()) <= 8 and '?' not in plain:             # az egész kiírás zárójeles leírás
        return ''
    out = []
    for l in t.split('\n'):
        p = TAG.sub('', l).strip()
        # sor elején álló rövid zárójeles leírás: (ride) Ciao, - (sospira) Va bene
        l = re.sub(r'^(\s*(?:<[^>]+>)*\s*(?:[-–—]\s*)?)\((?:[^()\s]+\s?){1,4}\)\s*', r'\1', l) if '?' not in p else l
        p = TAG.sub('', l).strip()
        if not re.sub(r'[\s♪♫#*\-–—.:]+', '', p) and not re.search(r'\.\.|…', p):  # csak hangjegy, kötőjel vagy semmi
            continue
        if re.match(r'^\*[^*]{2,60}\*$', p):                                # * Musik *
            continue
        out.append(re.sub(r'[ \t]{2,}', ' ', l).strip())
    if dashes >= 2 and len(out) == 1:                                       # egy beszélő maradt: nem kell a kötőjel
        out[0] = DASH.sub(r'\1', out[0])
    t = '\n'.join(out)
    for tag in ('i', 'b', 'u'):                                            # a kivett résszel elveszett címkepár
        if t.lower().count('<%s>' % tag) != t.lower().count('</%s>' % tag):
            t = re.sub(r'(?i)</?%s>' % tag, '', t)
    return t if TAG.sub('', t).strip() else ''


def clean(cues):
    """[(időzítés, szöveg)] zajleírások nélkül. Ha gyanúsan sok minden esne ki, inkább nem nyúl hozzá."""
    out = [(t, b2) for t, b2 in ((t, _clean_body(b)) for t, b in cues) if b2]
    return out if len(out) >= 0.6 * len(cues) else list(cues)


# ---------------------------------------------------------------- írásjelek
def typography(t):
    tags = []

    def keep(m):
        tags.append(m.group(0))
        return '\x00%d\x00' % (len(tags) - 1)
    t = TAG.sub(keep, t)
    t = re.sub(r'\.{3,}', '…', t)
    t = re.sub(r'[ \t\u00a0\u202f]+', ' ', t)
    t = re.sub(r'(?<=\w) (?=[,.!?;:](?:\s|$))', '', t)                      # franciás szóköz az írásjel előtt
    t = re.sub(r'["“”«»„‟]', '"', t)

    def quote(m):
        before = t[:m.start()]
        while True:                                                        # a címkéken át az előző valódi karakter
            g = re.search(r'\x00(\d+)\x00$', before)
            if not g or tags[int(g.group(1))].startswith('</'):
                break
            before = before[:g.start()]
        opens = not before or before[-1] in ' \n([–—-'
        return '„' if opens and m.end() < len(t) and t[m.end()] not in ' \n' else '”'
    t = re.sub(r'"', quote, t)
    t = re.sub(r'(?<=\w) - (?=\w)', ' – ', t)
    t = '\n'.join(re.sub(r'^((?:\x00\d+\x00)*)\s*[-–—]\s*(?=[^\s\d-])', r'\1– ', l.strip()) for l in t.split('\n'))
    return re.sub(r'\x00(\d+)\x00', lambda m: tags[int(m.group(1))], t).strip()


# ---------------------------------------------------------------- sortörés
CLING = set('a az egy és s hogy ha de mert vagy ne nem se sem is aki ami amely mint csak már még meg el be ki fel le '
            'the'.split()) - {'is', 'meg', 'el', 'be', 'ki', 'fel', 'le', 'the', 'már', 'még'}
STARTERS = set('és hogy de mert ha vagy aki akit akik ami amit amik amely mint amikor ahol ahogy mielőtt miután '
               'pedig hanem ezért tehát'.split())


def _len(s):
    return len(TAG.sub('', s))


def _word(w):
    return re.sub(r'[^\w-]', '', TAG.sub('', w)).lower()


def wrap(text):
    """Egy sor, ha elfér; különben két, értelmes helyen tört sor. A párbeszédet és a dalszöveget békén hagyja."""
    lines = text.split('\n')
    if any(DASH.match(l) for l in lines) or '♪' in text or '♫' in text:
        return text
    one = re.sub(r'\s+', ' ', text).strip()
    if _len(one) <= WIDTH:
        return one
    words = re.split(r' (?![^<]*>)', one)                                   # címkén belül nem törünk
    best = None
    for i in range(1, len(words)):
        a, b = ' '.join(words[:i]), ' '.join(words[i:])
        la, lb = _len(a), _len(b)
        cost = abs(la - lb) * 0.6 + 6 * max(0, la - WIDTH) + 6 * max(0, lb - WIDTH) + (1 if la > lb else 0)
        end = TAG.sub('', a)[-1:]
        if end in '.!?…':
            cost -= 14
        elif end in ',;:–':
            cost -= 10
        elif _word(words[i]) in STARTERS:
            cost -= 7
        if _word(words[i - 1]) in CLING and end not in ',.!?…;:':
            cost += 25
        if best is None or cost < best[0]:
            best = (cost, a, b)
    if best is None:
        return text
    _, a, b = best
    if max(_len(a), _len(b)) > 55 and len(lines) > 2:                       # két sorban nem fér ki: marad, ahogy volt
        return text
    return a + '\n' + b


# ---------------------------------------------------------------- olvasási idő
def _fmt(sec):
    ms = int(round(sec * 1000))
    return '%02d:%02d:%02d,%03d' % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def stretch(cues):
    """A túl rövid ideig látszó kiírás végét kitolja, legfeljebb a következő kezdetéig. A kezdés nem változik."""
    out = []
    for i, (t, b) in enumerate(cues):
        s, e = edge(t, 0), edge(t, 1)
        if s is not None and e is not None and e > s:
            need = min(MAX_TIME, max(1.2, len(TAG.sub('', b).replace('\n', ' ')) / CPS))
            stop = s + need
            nxt = edge(cues[i + 1][0], 0) if i + 1 < len(cues) else None
            if nxt is not None:
                stop = min(stop, nxt - GAP)
            if stop > e + 0.05:
                t = '%s --> %s' % (t.split(' --> ')[0], _fmt(stop))
        out.append((t, b))
    return out


def polish(cues):
    return stretch([(t, wrap(typography(b)) or b) for t, b in cues])


# ---------------------------------------------------------------- beszélők színe
def speakers(cues, colors):
    """Ahol egy kiíráson belül a szín jelzi, hogy ketten beszélnek, ott párbeszédjelet tesz: ezt a fordító is érti,
    és színek nélkül is látszik, hol vált a beszélő."""
    out = []
    for t, b in cues:
        runs = colors.get(t.split(' ')[0]) or []
        if 2 <= len(runs) <= 3 and not any(DASH.match(l) for l in b.split('\n')) and \
                all(re.search(r'\w', TAG.sub('', x)) for _, x in runs) and '\n' in b:
            b = '\n'.join('- ' + re.sub(r'\s+', ' ', x).strip() for _, x in runs)
        out.append((t, b))
    return out


def plain(text):
    return re.sub(r'(?i)</?font[^>]*>', '', text)


def colorize(cues, colors):
    """A forrás színei a magyar szövegen. Ha a beszélők nem azonosíthatók egyértelműen, a kiírás fehér marad."""
    def paint(c, line):
        return '<font color="%s">%s</font>' % (c, line) if c else line
    out = []
    for t, b in cues:
        runs = colors.get(t.split(' ')[0]) or []
        kinds = {c for c, _ in runs}
        lines = b.split('\n')
        if len(kinds) == 1 and None not in kinds:
            c = kinds.pop()
            b = '\n'.join(paint(c, l) for l in lines)
        elif len(kinds) > 1:
            part, ids = -1, []
            for l in lines:
                part += bool(DASH.match(l))
                ids.append(part)
            if ids and ids[0] == 0 and part + 1 == len(runs):
                b = '\n'.join(paint(runs[k][0], DASH.sub(r'\1', l)) for k, l in zip(ids, lines))
        out.append((t, b))
    return out
