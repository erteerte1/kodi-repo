# -*- coding: utf-8 -*-
"""Feliratfordítás magyarra: Gemini (ingyenes API-kulcs), tartaléknak DeepSeek (fizetős kulcs), majd Google Fordító.

Kodi nélkül is futtatható (tesztekhez): csak a szabványos könyvtárat használja.
"""
import http.client as httpclient
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UA = 'Mozilla/5.0 (Linux; Android 12) Kodi service.magyarfelirat'
GEMINI = 'https://generativelanguage.googleapis.com/v1beta/'
FIRST_CHUNK = 60          # az első darab kicsi, hogy hamar legyen magyar szöveg
CHUNK = 200               # a többi darab: 3-4 kérés egy epizódhoz; mindegyik után frissül a felirat


class QuotaError(Exception):
    """Elfogyott a napi/percenkénti Gemini-keret."""


class KeyError_(Exception):
    """Hibás vagy hiányzó Gemini-kulcs."""


class Tired(Exception):
    """A Gemini túl sokszor hibázott ebben a fordításban: a DeepSeek folytatja."""


# ---------------------------------------------------------------- SRT / VTT
RE_TIME = re.compile(r'(\d{1,2}:)?(\d{1,2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}:)?(\d{1,2}):(\d{2})[,.](\d{1,3})')


def _ts(h, m, s, ms):
    h = int((h or '0:').rstrip(':'))
    ms = (ms + '00')[:3]
    return '%02d:%02d:%02d,%s' % (h, int(m), int(s), ms)


COLOURS = {'yellow': '#ffff00', 'cyan': '#00ffff', 'aqua': '#00ffff', 'lime': '#00ff00', 'green': '#00ff00',
           'magenta': '#ff00ff', 'fuchsia': '#ff00ff', 'red': '#ff5555', 'blue': '#6699ff'}


class Cues(list):
    """Kiíráslista, amely a beszélők színét is megőrzi: colors = {kezdés: [(szín vagy None, szöveg), ...]}."""
    def __init__(self, items=(), colors=None):
        list.__init__(self, items)
        self.colors = colors or {}


def _colour(value):
    """Színnév, #rrggbb vagy rgb() -> '#rrggbb'; a fehér és a fekete None (az az alapszín, illetve olvashatatlan)."""
    v = (value or '').strip().strip('"\'').lower()
    m = re.match(r'rgba?\((\d+)[,\s]+(\d+)[,\s]+(\d+)', v)
    if m:
        v = '#%02x%02x%02x' % tuple(min(255, int(x)) for x in m.groups())
    if re.match(r'^#[0-9a-f]{3}$', v):
        v = '#' + ''.join(c * 2 for c in v[1:])
    m = re.match(r'^#([0-9a-f]{6})(?:[0-9a-f]{2})?$', v)
    if not m:
        return COLOURS.get(v)
    r, g, b = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    if max(r, g, b) < 96 or min(r, g, b) > 215:
        return None
    if (r, g, b) in ((255, 0, 0), (0, 0, 255)):             # tiszta piros és kék: sötét háttéren alig olvasható
        return COLOURS['red' if r else 'blue']
    return '#' + m.group(1)


def _class_colour(classes, styles):
    for c in classes.lower().split('.'):
        if not c or c.startswith(('bg', 'back')):
            continue
        if c in styles:
            return styles[c]
        n = re.sub(r'^(?:text|colou?r|fg)[_-]?', '', c)
        got = COLOURS.get(n) or (_colour('#' + n) if re.match(r'^[0-9a-f]{6}$', n) else None)
        if got:
            return got
    return None


def _runs(body, styles):
    """[(szín, szöveg), ...] – az egymás utáni azonos színű részek összevonva."""
    out, stack = [], [None]
    for part in re.split(r'(<[^>]+>)', body):
        m = re.match(r'<(/?)(font|c)((?:[\s.][^>]*)?)>$', part, re.I)
        if m:
            if m.group(1):
                if len(stack) > 1:
                    stack.pop()
            elif m.group(2).lower() == 'font':
                c = re.search(r'color\s*=\s*["\']?([^"\'\s>]+)', m.group(3), re.I)
                stack.append(_colour(c.group(1)) if c else stack[-1])
            else:
                stack.append(_class_colour(m.group(3).split(' ')[0], styles) or stack[-1])
            continue
        if re.match(r'<[^>]+>$', part):
            part = part if re.match(r'</?[ibu]>$', part, re.I) else ''
        if not part:
            continue
        if out and (out[-1][0] == stack[-1] or not re.sub(r'<[^>]+>', '', part).strip()):
            out[-1] = (out[-1][0], out[-1][1] + part)
        else:
            out.append((stack[-1], part))
    if len(out) > 1 and not re.sub(r'<[^>]+>', '', out[0][1]).strip():
        out[1] = (out[1][0], out[0][1] + out[1][1])
        out.pop(0)
    return [(c, t.strip()) for c, t in out if t.strip()]


def parse_subs(text):
    """SRT vagy WebVTT szöveg -> [(időzítés 'hh:mm:ss,mmm --> ...', szöveg), ...]."""
    text = text.replace('\r\n', '\n').replace('\r', '\n').lstrip('﻿')
    cues, colors = Cues(), {}
    styles = {}
    for m in re.finditer(r'::cue\(\s*(?:c)?\.([\w-]+)\s*\)\s*\{([^}]*)\}', text):   # WebVTT-stíluslap
        c = re.search(r'(?<![\w-])color\s*:\s*([^;}]+)', m.group(2))
        if c:
            styles[m.group(1).lower()] = _colour(c.group(1))
    for block in re.split(r'\n\s*\n', text):
        lines = [l for l in block.split('\n')]
        for i, l in enumerate(lines):
            m = RE_TIME.search(l)
            if m:
                g = m.groups()
                timing = '%s --> %s' % (_ts(*g[0:4]), _ts(*g[4:8]))
                body = '\n'.join(x.rstrip() for x in lines[i + 1:] if x.strip())
                if re.search(r'<(?:font|c[.])', body, re.I):
                    runs = _runs(re.sub(r'\{\\[^}]*\}', '', body), styles)
                    if any(c for c, _ in runs):
                        colors[timing.split(' ')[0]] = runs
                body = re.sub(r'</?(?:c|v|lang|ruby|rt|font|span)(?:[\s.][^>]*)?>', '', body)   # VTT/TTML címkék, színek
                body = re.sub(r'\{\\[^}]*\}', '', body)                    # ASS címkék
                if body.strip():
                    cues.append((timing, body))
                break
    cues.colors = colors
    return cues


def build_srt(cues):
    return '\n'.join('%d\n%s\n%s\n' % (i + 1, t, b) for i, (t, b) in enumerate(cues))


def decode(raw):
    if isinstance(raw, str):
        return raw
    for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'replace')


def looks_hungarian(cues):
    sample = ' '.join(b for _, b in cues[:80]).lower()
    hu = len(re.findall(r'[őű]|\b(?:nem|hogy|és|igen|mit|van|ez|az)\b', sample))
    it = len(re.findall(r'\b(?:che|non|sono|della|perché|questo|cosa)\b', sample))
    return hu > it * 2 and hu > 5


# ---------------------------------------------------------------- HTTP
def http(url, data=None, headers=None, timeout=60):
    h = {'User-Agent': UA}
    h.update(headers or {})
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode('utf-8')
        h.setdefault('Content-Type', 'application/json')
    elif isinstance(data, str):
        data = data.encode('utf-8')
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def gemini_stream(url, body, headers, timeout=90):
    """streamGenerateContent (SSE): folyamatosan érkeznek a bájtok, így a VPN/útválasztó nem
    bontja a kapcsolatot hosszú várakozás miatt. Visszaad: a nem-stream válaszhoz hasonló dict."""
    h = {'User-Agent': UA, 'Content-Type': 'application/json'}
    h.update(headers)
    req = urllib.request.Request(url.replace(':generateContent', ':streamGenerateContent') + '?alt=sse',
                                 data=json.dumps(body).encode('utf-8'), headers=h)
    texts, finish, feedback = [], '', {}
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode('utf-8', 'replace').strip()
            if not line.startswith('data:'):
                continue
            try:
                chunk = json.loads(line[5:].strip())
            except ValueError:
                continue
            feedback = chunk.get('promptFeedback') or feedback
            for c in chunk.get('candidates') or []:
                finish = c.get('finishReason') or finish
                for part in (c.get('content') or {}).get('parts') or []:
                    if not part.get('thought') and part.get('text'):
                        texts.append(part['text'])
    if not texts:
        return {'candidates': [{'finishReason': finish}] if finish else [], 'promptFeedback': feedback}
    return {'candidates': [{'content': {'parts': [{'text': ''.join(texts)}]}, 'finishReason': finish}]}


NET_ERRORS = (urllib.error.URLError, httpclient.HTTPException, ConnectionError, socket.timeout, OSError)


# ---------------------------------------------------------------- Gemini
_MODEL_CACHE = {}
_BAD_MODELS = {}                 # (kulcs, modell) -> eddig ne próbáljuk (a napi keret reggel 9-kor újraindul)
ALLOW_LITE = True                # a szolgáltatás beállítja
THINK = True                     # kevés gondolkodás a Gemininek (a szolgáltatás beállítja)
GEMINI_FAILS = 4                 # egy fordításon belül ennyi Gemini-hiba után a DeepSeek folytatja (ha van kulcsa)
GEMINI_TIMEOUTS = 2              # időtúllépésből ennyi is elég: egy-egy 1,5-3 perc várakozás
SPELL = True                     # nem létező magyar szavak keresése a kész fordításban (a szolgáltatás beállítja)
LOG = lambda m: None          # a szolgáltatás beállítja


def _model_rank(name):
    """Nagyobb = jobb. A gyors, olcsó 'flash' modelleket szeretjük."""
    n = name.lower()
    if any(x in n for x in ('image', 'tts', 'audio', 'live', 'embedding', 'vision', 'learnlm', 'robotics')):
        return None
    if 'flash' not in n:
        return None
    ver = re.findall(r'gemini-(\d+(?:\.\d+)?)', n)
    v = float(ver[0]) if ver else 0
    score = v * 10
    if 'lite' in n:
        score -= 1000                # a Lite csak akkor jön, ha minden sima Flash elfogyott
    if 'preview' in n or 'exp' in n:
        score -= 10                  # az előzetes modellek kerete kisebb, és eltűnhetnek
    if n.endswith('-latest'):
        score += 0.5
    return score


def ranked_models(key):
    """A használható 'flash' modellek, a legjobbtól (a kimerült/megszűnt modellek nélkül)."""
    if key not in _MODEL_CACHE:
        try:
            data = json.loads(http(GEMINI + 'models?pageSize=200', headers={'x-goog-api-key': key}, timeout=20))
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403):
                raise KeyError_('A Gemini-kulcs nem működik (HTTP %d).' % e.code)
            data = {}
        names = []
        for m in data.get('models', []):
            if 'generateContent' in m.get('supportedGenerationMethods', []):
                n = m.get('name', '').split('/')[-1]
                if _model_rank(n) is not None:
                    names.append(n)
        names.sort(key=_model_rank, reverse=True)
        _MODEL_CACHE[key] = names or ['gemini-2.5-flash', 'gemini-2.5-flash-lite']
    now = time.time()
    for n in [m for m, until in _BAD_MODELS.items() if until < now]:
        del _BAD_MODELS[n]
    return [n for n in _MODEL_CACHE[key]
            if (key, n) not in _BAD_MODELS and (ALLOW_LITE or 'lite' not in n.lower())]


def pick_model(key, wanted=''):
    if wanted:
        return wanted
    models = ranked_models(key)
    if not models:
        raise QuotaError('Mára minden Gemini-modell kerete elfogyott.')
    return models[0]


PROMPT = (
    'Te egy profi magyar filmfelirat-fordító vagy. Fordítsd le magyarra a következő {src} '
    'nyelvű feliratsorokat{show}.\n'
    'Szabályok:\n'
    '- Természetes, gördülékeny, beszélt magyar nyelv; rövid, jól olvasható feliratok.\n'
    '- A tegezést/magázást a helyzethez igazítsd; a neveket ne fordítsd le.\n'
    '- Kerüld a csúnya szavakat: a durva kifejezést enyhébb, de a jelenethez illő szóval add vissza.\n'
    '- Jellegzetesen {src} kifejezésnek természetes magyar megfelelőt keress, ne szó szerint fordítsd.\n'
    '- Szólásnál, imánál, bibliai vagy versidézetnél az ismert magyar változatot idézd (pl. „Mi Atyánk, aki a '
    'mennyekben vagy”). Ha nem vagy biztos az ismert szövegben, fordítsd le magad.\n'
    '- A sortöréseket (\\n) és a párbeszédjelet ("- ") tartsd meg.\n'
    '- Minden bemeneti elemhez pontosan egy kimeneti elem tartozzon, ugyanazzal az "i" '
    'sorszámmal; sorokat ne vonj össze és ne hagyj ki. Összesen {n} elem.\n'
    '- Csak létező, helyesen írt magyar szót használj; ne alkoss új szót, és ne magyaríts betű szerint idegen szót. '
    'Ha egy rész értelmetlen vagy nem ismered a szót, a helyzetből következő egyszerű, természetes mondatot írj.\n'
    '{heard}{joined}{glossary}'
    '- Csak a JSON-tömböt add vissza: [{{"i": 1, "t": "magyar szöveg"}}, ...]\n\n'
    '{before}Sorok:\n{lines}'
)
HEARD = (
    '- A szöveget beszédfelismerő program (Whisper) írta le hang után, ezért félrehallott szavak lehetnek benne '
    '(hasonló hangzású, de oda nem illő szó, hibás név). If the text contains Whisper ASR errors, reconstruct the '
    'most plausible meaning from context. A magyar mondat legyen értelmes, de olyan nevet, tényt vagy részletet '
    'ne tegyél hozzá, amelyre sem a szöveg, sem a környezete nem utal.\n'
)
JOINED = (
    '- Ahol egy elemnél "k": 1 áll, ott a mondat a következő elemben folytatódik. Az így összetartozó, egymás '
    'utáni elemeket egyetlen mondatként értsd és fordítsd le, aztán a kész magyar mondatot oszd vissza ugyanannyi '
    'elemre, természetes magyar szórenddel, nagyjából az eredeti arányban, értelmes helyen tagolva. A folytatás '
    'ne kezdődjön nagybetűvel (csak ha név), és a félbehagyott elem végére ne tegyél pontot. Egyik elem se maradjon '
    'üres. A válaszban csak "i" és "t" szerepeljen.\n'
)
ABOUT = ('- A műsor ismertetője (csak háttér a megértéshez; olyat ne írj a feliratba, ami nem hangzik el): {text}\n')
GLOSSARY = '- A sorozat szószedete és szabályai; ezeket mindig tartsd be:\n{lines}\n'
_CTX = threading.local()          # az épp futó fordítás szószedete (szálanként, mert egyszerre több is futhat)


def glossary_rule():
    g = getattr(_CTX, 'glossary', '')
    about = getattr(_CTX, 'about', '')
    return (ABOUT.format(text=about) if about else '') + \
        (GLOSSARY.format(lines='\n'.join('  * ' + l for l in g.split('\n'))) if g else '')


def about_text(text):
    """A csatorna műsorleírása egy sorban, formázás nélkül, rövidre vágva."""
    t = re.sub(r'\[/?(?:COLOR|B|I|CR|LIGHT|UPPERCASE|LOWERCASE)[^\]]*\]|<[^>]+>', ' ', text or '')
    t = re.sub(r'\s+', ' ', re.sub(r'https?://\S+', ' ', t)).strip()
    if len(t) > 500:
        t = t[:500].rsplit(' ', 1)[0] + '…'
    return t if len(t) >= 20 else ''


BEFORE = (
    'Részlet ugyanebből a műsorból ("e": eredeti, "m": a már elkészült magyar). Csak a megértéshez és az egységes '
    'hangnemhez kell: ugyanúgy tegezz vagy magázz, a neveket és a visszatérő szavakat ugyanígy írd. Ezt NE fordítsd '
    'újra, és ne add vissza:\n{items}\n\n'
)
CONTEXT = 12              # ennyi korábbi kiírást kap előzménynek a fordító
FIXER = (
    'Te egy profi magyar filmfelirat-lektor vagy. Egy {src} nyelvű műsor{show} magyar feliratában az alábbi kiírások '
    'gyanúsak. Mindegyiknél: "e" az eredeti, "m" a mostani magyar, "hiba" a gyanú oka, "elotte" és "utana" a '
    'szomszédos magyar kiírás.\n'
    'Szabályok:\n'
    '- Adj mindegyikre javított, természetes magyar feliratot. Ha a mostani jó, add vissza változatlanul.\n'
    '- Ha hosszú, tömörítsd a lényeg megtartásával; legfeljebb két sor, soronként kb. 42 karakter (sortörés: \\n).\n'
    '- A tegezés/magázás egyezzen a szomszédos kiírásokéval; neveket ne fordíts. Ne találj ki semmit.\n'
    '- Kerüld a csúnya szavakat; szólásnál, imánál, idézetnél az ismert magyar változat a jó.\n'
    '- Ha a hiba nem létező szó, írj helyette az eredeti értelmének megfelelő, létező magyar szót; ha az eredeti is '
    'értelmetlen, a helyzethez illő egyszerű mondatot. Ha a szó név, hagyd meg.\n'
    '- Ahol "k": 1 áll, ott a mondat a következő kiírásban folytatódik: a kettő együtt adjon ki egy mondatot.\n'
    '{heard}{glossary}'
    '- Csak a JSON-tömböt add vissza, minden elemhez egyet: [{{"i": 1, "t": "magyar szöveg"}}, ...]\n\n'
    'Kiírások:\n{items}'
)
SCHEMA = {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
    'i': {'type': 'INTEGER'}, 't': {'type': 'STRING'}}, 'required': ['i', 't']}}


RE_OBJ = re.compile(r'\{\s*"i"\s*:\s*(\d+)\s*,\s*"t"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}')


def edge(timing, side):
    """A kiírás kezdete (0) vagy vége (1) másodpercben; None, ha nem olvasható."""
    g = re.findall(r'(\d+):(\d+):(\d+)[,.](\d+)', timing or '')
    if len(g) < 2:
        return None
    h, m, sec, ms = g[side]
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000.0


def continuations(cues):
    """Kiírásonként igaz/hamis: a mondat átnyúlik-e a következő kiírásra."""
    n = len(cues)

    def tail(b):
        return re.sub(r'(?:</?[a-z][^>]*>|["»”\'’\s])+$', '', b)

    def head(b):
        return re.sub(r'^(?:</?[a-z][^>]*>|["«„“\s])+', '', b)

    unended = [not re.search(r'[.!?…:;♪\])]$', tail(b)) for _, b in cues]
    # ha a felirat egyáltalán nem használ mondatvégi írásjeleket, csak a kisbetűs folytatásnak hiszünk
    unsure = n > 0 and sum(unended) > 0.5 * n
    out, run = [False] * n, 0
    for i in range(n - 1):
        cur, nxt = tail(cues[i][1]), head(cues[i + 1][1])
        if not cur or not nxt or re.match(r'[-–—♪\[(]', nxt):
            run = 0
            continue
        small = nxt[0].islower() or bool(re.match(r"['’][a-zà-ÿ]", nxt))
        dots = bool(re.search(r'(?:\.\.\.|…)$', cur))
        go = (unended[i] and (small or not unsure)) or \
            (dots and (small or bool(re.match(r'(?:\.\.\.|…)\s*[a-zà-ÿ]', nxt))))
        a, b = edge(cues[i][0], 1), edge(cues[i + 1][0], 0)
        if go and a is not None and b is not None and b - a > 3:
            go = False                                       # hosszú szünet: külön mondat
        if go and run >= 5:
            go = False                                       # legfeljebb 6 kiírás tartozhat össze
        out[i] = go
        run = run + 1 if go else 0
    return out


def _whole(pos, cont, n):
    """A vágási hely, előretolva a mondat végéig."""
    while 0 < pos < n and cont and cont[pos - 1]:
        pos += 1
    return pos


def _sub(cont, idx):
    """A folytatásjelek egy kiválasztott sorhalmazra (csak a tényleg szomszédosak között)."""
    if not cont:
        return None
    return [bool(cont[i]) and k + 1 < len(idx) and idx[k + 1] == i + 1 for k, i in enumerate(idx)]


def build_prompt(lines, src, show, heard, cont, before=None):
    items = []
    for k, l in enumerate(lines):
        it = {'i': k + 1, 't': l}
        if cont and cont[k] and k + 1 < len(lines):
            it['k'] = 1
        items.append(it)
    return PROMPT.format(glossary=glossary_rule(), heard=HEARD if heard else '', joined=JOINED if any('k' in x for x in items) else '',
                         src=src, n=len(lines), lines=json.dumps(items, ensure_ascii=False),
                         before=BEFORE.format(items=json.dumps(before, ensure_ascii=False)) if before else '',
                         show=(' (a(z) „%s” című sorozatból)' % show) if show else '')


def _salvage(text):
    """Félbeszakadt (pl. túl hosszú) JSON-válaszból a hiánytalan {"i":..,"t":".."} elemek."""
    out = []
    for i, t in RE_OBJ.findall(text):
        try:
            out.append({'i': int(i), 't': json.loads('"%s"' % t)})
        except ValueError:
            pass
    return out


def _parse_reply(text, lines, strict=True):
    """Visszaad: (fordított sorok, hiányzó sorok indexei)."""
    text = re.sub(r'^```(?:json)?|```$', '', text.strip()).strip()
    try:
        out = json.loads(text)
    except ValueError:
        m = re.search(r'\[.*\]', text, re.S)               # ha szöveg is van körülötte
        try:
            out = json.loads(m.group(0)) if m else None
        except ValueError:
            out = None
        if out is None:
            out = _salvage(text)                          # félbeszakadt válasz: ami használható
            if not out:
                raise ValueError('a válasz nem értelmezhető')
    if isinstance(out, dict):                              # pl. {"translations": [...]}
        lists = [v for v in out.values() if isinstance(v, list)]
        out = lists[0] if lists else []
    res = list(lines)
    got = 0
    done_idx = set()
    if out and all(isinstance(x, dict) for x in out):
        for x in out:
            i = x.get('i')
            t = x.get('t') if 't' in x else (x.get('text') or x.get('translation'))
            try:
                i = int(i) - 1
            except (TypeError, ValueError):
                continue
            if 0 <= i < len(lines) and isinstance(t, str) and t.strip() and i not in done_idx:
                res[i] = t.replace('\\n', '\n').strip()
                done_idx.add(i)
                got += 1
    elif out and len(out) == len(lines):
        for i, t in enumerate(out):
            if str(t).strip():
                res[i] = str(t).replace('\\n', '\n').strip()
                done_idx.add(i)
                got += 1
    missing = [i for i in range(len(lines)) if i not in done_idx]
    if strict and len(missing) > max(2, len(lines) // 20):
        raise ValueError('Gemini: %d sorból %d hiányzik a válaszból' % (len(lines), len(missing)))
    return res, missing


_MODEL_CFG = {}                  # (modell, gondolkodás) -> az a beállításkészlet, amelyet elfogad


def thinking_steps(model_name):
    """A gondolkodás beállításai, a legjobbtól: ha a modell az egyiket nem ismeri, a következő jön."""
    if not THINK:
        return [{'thinkingBudget': 0}, {'thinkingLevel': 'minimal'}, {'thinkingLevel': 'low'}]
    # az includeThoughts miatt gondolkodás közben is jönnek bájtok, így a VPN nem bontja a kapcsolatot
    level = [{'thinkingLevel': 'low', 'includeThoughts': True}, {'thinkingLevel': 'low'}]
    budget = [{'thinkingBudget': 1024, 'includeThoughts': True}]
    ver = re.search(r'gemini-(\d+)', model_name.lower())
    return budget + level if ver and int(ver.group(1)) < 3 else level + budget


def next_thinking(model_name, now):
    steps = thinking_steps(model_name)
    k = steps.index(now) + 1 if now in steps else len(steps)
    return steps[k] if k < len(steps) else None


def base_config(model_name):
    if (model_name, THINK) in _MODEL_CFG:
        return dict(_MODEL_CFG[(model_name, THINK)])
    return {'temperature': 0.3, 'responseMimeType': 'application/json', 'responseSchema': SCHEMA,
            'maxOutputTokens': 32768, 'thinkingConfig': thinking_steps(model_name)[0]}


def gemini_translate(lines, key, model='', src='olasz', show='', _depth=0, heard=False, cont=None,
                     before=None, prompt='', guard=None):
    """guard(ok): minden sikertelen próbálkozásnál meghívjuk; Tired kivétellel leállíthatja az újrapróbálást."""
    guard = guard or (lambda why, slow=False: None)
    model_name = pick_model(key, model)
    fixed = bool(prompt)                                # kész kérés (lektorálás): a hiányzó sor marad, ami volt
    prompt = prompt or build_prompt(lines, src, show, heard, cont, before)
    body = {'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
            'generationConfig': base_config(model_name)}
    hdr = {'x-goog-api-key': key}
    waits = 0
    net_fail = 0
    while True:
        url = GEMINI + 'models/%s:generateContent' % model_name
        try:
            if net_fail < 2:
                data = gemini_stream(url, body, hdr)
            else:                                            # végső próba: hagyományos kérés
                data = json.loads(http(url, body, hdr, timeout=180))
            break
        except urllib.error.HTTPError as e:
            msg = e.read()[:6000].decode('utf-8', 'replace')
            low = msg.lower().replace('_', '').replace(' ', '')
            gc = body['generationConfig']
            if e.code == 400 and 'thinking' in msg.lower() and 'thinkingConfig' in gc:
                tc = next_thinking(model_name, gc['thinkingConfig'])
                if tc:
                    gc['thinkingConfig'] = tc
                else:
                    del gc['thinkingConfig']                         # a modell nem ismeri
                _MODEL_CFG[(model_name, THINK)] = dict(gc)
                continue
            if e.code == 400 and 'schema' in msg.lower() and 'responseSchema' in gc:
                del gc['responseSchema']
                continue
            if e.code == 400 and 'maxoutputtokens' in low and 'maxOutputTokens' in gc:
                del gc['maxOutputTokens']
                continue
            if e.code == 400 and 'location' in msg.lower():
                guard('nem elérhető ebből az országból')
                raise RuntimeError('a Gemini a mostani (VPN-) országból nem érhető el')
            if e.code == 400 and 'api key' not in msg.lower():
                # „Request contains an invalid argument”: egy opcionális beállítást nem ismer a modell
                tc = next_thinking(model_name, gc['thinkingConfig']) if 'thinkingConfig' in gc else None
                if tc:
                    gc['thinkingConfig'] = tc
                    _MODEL_CFG[(model_name, THINK)] = dict(gc)
                    continue
                for opt in ('thinkingConfig', 'responseSchema', 'maxOutputTokens', 'responseMimeType'):
                    if opt in gc:
                        LOG('Gemini 400 (%s): %s nélkül próbálom' % (model_name, opt))
                        del gc[opt]
                        _MODEL_CFG[(model_name, THINK)] = dict(gc)
                        break
                else:
                    if not model:                                    # másik modellt próbálunk
                        _BAD_MODELS[(key, model_name)] = time.time() + 3 * 3600
                        model_name = pick_model(key)
                        body['generationConfig'] = base_config(model_name)
                    else:
                        guard('HTTP 400')
                        raise RuntimeError('Gemini 400: %s' % msg[:150])
                continue
            if e.code in (429, 404) and not model:
                per_minute = e.code == 429 and 'perminute' in low and 'perday' not in low \
                    and '"limit":0' not in low
                if per_minute and waits < 3:
                    m = re.search(r'retryDelay"\s*:\s*"(\d+)', msg)
                    time.sleep(min(int(m.group(1)) + 2 if m else 30, 70))
                    waits += 1
                    continue
                # napi keret elfogyott / a modellnek nincs ingyenes kerete / megszűnt: következő modell
                _BAD_MODELS[(key, model_name)] = time.time() + 3 * 3600
                LOG('Gemini: %s nem használható most (HTTP %d), másik modellt próbálok' % (model_name, e.code))
                model_name = pick_model(key)                         # QuotaError, ha nincs több
                waits = 0
                continue
            if e.code == 429:
                raise QuotaError(msg[:300])
            if e.code in (401, 403) or (e.code == 400 and 'api key' in msg.lower()):
                raise KeyError_('A Gemini-kulcs nem működik.')
            guard('HTTP %d' % e.code)
            if e.code >= 500 and waits < 2:
                waits += 1
                time.sleep(5)
                continue
            raise RuntimeError('Gemini HTTP %d: %s' % (e.code, msg[:200]))
        except NET_ERRORS as e:
            net_fail += 1
            LOG('Gemini hálózati hiba (%d.): %r' % (net_fail, e))
            slow = isinstance(e, socket.timeout) or 'timed out' in str(e)
            guard('időtúllépés' if slow else 'megszakadt kapcsolat', slow)
            if net_fail > 3:
                raise RuntimeError('a Gemini-kapcsolat megszakadt (%s)' % (str(e)[:50] or type(e).__name__))
            time.sleep(4 * net_fail)
            continue
    tc = body['generationConfig'].get('thinkingConfig') or {}
    LOG('Gemini: %s, gondolkodás: %s' % (model_name, tc.get('thinkingLevel') or
                                         (tc['thinkingBudget'] or 'nincs' if 'thinkingBudget' in tc else 'alapértelmezett')))
    cands = data.get('candidates') or []
    if not cands or not (cands[0].get('content') or {}).get('parts'):
        why = (cands[0].get('finishReason') if cands else '') or \
            (data.get('promptFeedback') or {}).get('blockReason') or 'üres válasz'
        raise ValueError('Gemini: nincs szöveg a válaszban (%s)' % why)
    parts = cands[0]['content']['parts']
    text = ''.join(p.get('text', '') for p in parts if not p.get('thought'))
    res, missing = _parse_reply(text, lines, strict=False)
    if fixed:
        return res
    if missing and len(missing) <= max(2, len(lines) // 20):
        return res
    if missing and _depth < 4 and len(missing) < len(lines):
        LOG('Gemini: %d/%d sor hiányzott (félbeszakadt válasz), pótolom' % (len(missing), len(lines)))
        todo = [lines[i] for i in missing]
        h = (len(todo) + 1) // 2 if len(todo) > 40 else len(todo)   # nagy hiánynál két részben
        fill = []
        for part, idx in ((todo[:h], missing[:h]), (todo[h:], missing[h:])):
            if part:
                fill += gemini_translate(part, key, model, src, show, _depth=_depth + 1, heard=heard,
                                         cont=_sub(cont, idx), before=before, guard=guard)
        for i, t in zip(missing, fill):
            res[i] = t
        return res
    if missing:
        raise ValueError('Gemini: %d sorból %d hiányzik a válaszból' % (len(lines), len(missing)))
    return res


# ---------------------------------------------------------------- DeepSeek (tartalék, saját kulccsal, fizetős)
DEEPSEEK = 'https://api.deepseek.com/chat/completions'
DEEPSEEK_MODEL = 'deepseek-flash'
DS_PRICE = (0.003, 0.15, 0.6)    # USD / 1M token csúcsidőn kívül: gyorstárazott bemenet, bemenet, kimenet (2026. dec.)
DS_USED = {'in': 0, 'hit': 0, 'out': 0, 'usd': 0.0}      # az épp futó fordítás fogyasztása (naplóhoz)


def _ds_count(u):
    hit = int(u.get('prompt_cache_hit_tokens') or 0)
    inp = int(u.get('prompt_tokens') or 0)
    out = int(u.get('completion_tokens') or 0)
    t = time.gmtime()
    peak = t.tm_wday < 5 and (1 <= t.tm_hour < 4 or 6 <= t.tm_hour < 10)      # ilyenkor dupla ár
    usd = (hit * DS_PRICE[0] + max(0, inp - hit) * DS_PRICE[1] + out * DS_PRICE[2]) / 1e6 * (2 if peak else 1)
    DS_USED['in'] += inp
    DS_USED['hit'] += hit
    DS_USED['out'] += out
    DS_USED['usd'] += usd


def _deepseek_ask(prompt, key, timeout=90):
    """Egy kérés, folyamatosan érkező válasszal (hogy a VPN ne bontsa a várakozó kapcsolatot)."""
    body = {'model': DEEPSEEK_MODEL, 'messages': [{'role': 'user', 'content': prompt}],
            'thinking': {'type': 'disabled'},            # alapból gondolkodna: többszörös ár
            'temperature': 0.3, 'max_tokens': 16000, 'stream': True, 'stream_options': {'include_usage': True}}
    req = urllib.request.Request(DEEPSEEK, data=json.dumps(body).encode('utf-8'), headers={
        'User-Agent': UA, 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
    texts, usage = [], {}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                line = raw.decode('utf-8', 'replace').strip()
                if not line.startswith('data:'):
                    continue
                try:
                    chunk = json.loads(line[5:].strip())
                except ValueError:
                    continue
                usage = chunk.get('usage') or usage
                for c in chunk.get('choices') or []:
                    t = (c.get('delta') or {}).get('content')
                    if t:
                        texts.append(t)
    finally:
        _ds_count(usage)
    return ''.join(texts)


def deepseek_translate(lines, key, src='olasz', show='', heard=False, _depth=0, cont=None, before=None, prompt=''):
    fixed = bool(prompt)                                # kész kérés (lektorálás): a hiányzó sor marad, ami volt
    prompt = prompt or build_prompt(lines, src, show, heard, cont, before)
    fails = 0
    while True:
        try:
            text = _deepseek_ask(prompt, key)
            break
        except urllib.error.HTTPError as e:
            msg = e.read()[:300].decode('utf-8', 'replace')
            if e.code == 402:
                raise QuotaError('elfogyott a DeepSeek-egyenleg')
            if e.code in (401, 403):
                raise KeyError_('a DeepSeek-kulcs nem működik')
            fails += 1
            if (e.code == 429 or e.code >= 500) and fails < 3:
                time.sleep(8 * fails)
                continue
            raise RuntimeError('DeepSeek HTTP %d: %s' % (e.code, msg[:200]))
        except NET_ERRORS as e:
            fails += 1
            LOG('DeepSeek hálózati hiba (%d.): %r' % (fails, e))
            if fails >= 3:
                raise RuntimeError('a DeepSeek-kapcsolat megszakadt')
            time.sleep(4 * fails)
    if not text.strip():
        raise ValueError('DeepSeek: üres válasz')
    res, missing = _parse_reply(text, lines, strict=False)
    if fixed:
        return res
    if missing and len(missing) > max(2, len(lines) // 20):
        if _depth >= 2 or len(missing) == len(lines):
            raise ValueError('DeepSeek: %d sorból %d hiányzik a válaszból' % (len(lines), len(missing)))
        LOG('DeepSeek: %d/%d sor hiányzott, pótolom' % (len(missing), len(lines)))
        fill = deepseek_translate([lines[i] for i in missing], key, src, show, heard, _depth + 1,
                                  cont=_sub(cont, missing), before=before)
        for i, t in zip(missing, fill):
            res[i] = t
    return res


# ---------------------------------------------------------------- Google Fordító (kulcs nélkül)
class GoogleTooBig(Exception):
    """HTTP 400: a Google Fordító túl nagynak/hibásnak találta a kérést."""


class GoogleBusy(Exception):
    """A Google Fordító ideiglenesen letiltott (HTTP 429)."""


def _gtx(text, src, tries=4):
    data = urllib.parse.urlencode({'q': text})
    url = 'https://translate.googleapis.com/translate_a/single?client=gtx&sl=%s&tl=hu&dt=t' % src
    for attempt in range(tries):
        try:
            res = json.loads(http(url, data, {'Content-Type': 'application/x-www-form-urlencoded;charset=utf-8'},
                                  timeout=40))
            return ''.join(seg[0] for seg in res[0] if seg and seg[0])
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < tries - 1:
                time.sleep(15 * (attempt + 1))
                continue
            if e.code == 429:
                raise GoogleBusy('A Google Fordító túl sok kérést kapott, később újra próbálom.')
            if e.code in (400, 413, 414):
                raise GoogleTooBig('HTTP %d' % e.code)
            raise


def _gtx_lines(batch, src, tries=4):
    joined = '\n'.join(l.replace('\n', ' ¦ ') for l in batch)
    try:
        res = _gtx(joined, src, tries).strip('\n').split('\n')
    except GoogleTooBig:
        if len(batch) == 1:
            raise
        h = len(batch) // 2                      # 400-as hiba: túl nagy darab, két felében újra
        return _gtx_lines(batch[:h], src, tries) + _gtx_lines(batch[h:], src, tries)
    if len(res) == len(batch):
        return [r.replace(' ¦ ', '\n').replace('¦', '\n').strip() for r in res]
    if len(batch) == 1:
        return [' '.join(res).replace(' ¦ ', '\n').replace('¦', '\n').strip()]
    h = len(batch) // 2                          # összecsúszott sorok: két felében újra
    time.sleep(1)
    return _gtx_lines(batch[:h], src, tries) + _gtx_lines(batch[h:], src, tries)


def _wrap(text, width=42):
    """Két sorba tördel, ha egy sorban túl hosszú lenne."""
    if len(text) <= width or ' ' not in text:
        return text
    cut = min((i for i, c in enumerate(text) if c == ' '), key=lambda i: abs(i - len(text) / 2.0))
    return text[:cut] + '\n' + text[cut + 1:]


def _share_out(text, sizes):
    """Egy lefordított mondat szétosztása a kiírások között, az eredeti hosszak arányában, szóhatáron,
    lehetőleg írásjel után. None, ha nincs elég szó."""
    words = text.split()
    n = len(sizes)
    if len(words) < n:
        return None
    ends, pos = [], 0
    for w in words:
        pos += len(w) + 1
        ends.append(pos)
    total, acc, last, out = float(sum(sizes)) or 1.0, 0, 0, []
    for k in range(n - 1):
        acc += sizes[k]
        want = pos * acc / total
        cand = range(last + 1, len(words) - (n - 1 - k) + 1)
        cut = min(cand, key=lambda c: abs(ends[c - 1] - want) - (8 if words[c - 1][-1] in ',;:–' else 0))
        out.append(' '.join(words[last:cut]))
        last = cut
    out.append(' '.join(words[last:]))
    return [_wrap(x) for x in out]


def google_translate(lines, src='it', tries=4, cont=None):
    """Kiírásonként fordít, de a több kiírásra átnyúló mondatot egyben, és utána osztja szét."""
    if not cont or not any(cont[:-1]):
        return _google_plain(lines, src, tries)
    groups, i = [], 0
    while i < len(lines):
        j = i
        while cont[j] and j + 1 < len(lines):
            j += 1
        groups.append((i, j + 1))
        i = j + 1
    units = []
    for a, b in groups:
        if b - a == 1:
            units.append(lines[a])
            continue
        t = ''
        for l in lines[a:b]:
            l = l.replace('\n', ' ').strip()
            t += l if not t or re.match(r"['’]\w", l) else ' ' + l      # „perché c” + „'è stata”
        units.append(t)
    out = []
    for (a, b), hu in zip(groups, _google_plain(units, src, tries)):
        if b - a == 1:
            out.append(hu)
        else:
            out.extend(_share_out(hu.replace('\n', ' '), [len(l) for l in lines[a:b]])
                       or _google_plain(lines[a:b], src, tries))
    return out


def _google_plain(lines, src='it', tries=4):
    out, batch, size = [], [], 0
    for l in lines + [None]:
        if l is None or (batch and size + len(l) > 1800):
            if batch:
                out.extend(_gtx_lines(batch, src, tries))
                time.sleep(1.5)
            batch, size = [], 0
        if l is not None:
            batch.append(l)
            size += len(l) + 1
    return out


# ---------------------------------------------------------------- az egész
SRC_NAMES = {'it': 'olasz', 'de': 'német', 'fr': 'francia', 'en': 'angol', 'es': 'spanyol',
             'auto': 'idegen', 'cs': 'cseh', 'sk': 'szlovák', 'pl': 'lengyel', 'hr': 'horvát', 'sr': 'szerb', 'da': 'dán', 'sv': 'svéd', 'no': 'norvég', 'nb': 'norvég', 'nn': 'norvég (nynorsk)', 'is': 'izlandi', 'sl': 'szlovén', 'fi': 'finn', 'ro': 'román',
             'el': 'görög', 'pt': 'portugál', 'nl': 'holland', 'tr': 'török', 'ru': 'orosz', 'uk': 'ukrán', 'ko': 'koreai',
             'ja': 'japán', 'zh': 'kínai', 'he': 'héber', 'fa': 'perzsa'}


def cue_seconds(timing):
    m = re.match(r'(\d+):(\d+):(\d+)', timing or '')
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else 0


def start_index(cues, seconds):
    """Az a felirat, amelyik a lejátszás jelenlegi pontján (vagy utána) jön."""
    for i, (t, _) in enumerate(cues):
        if cue_seconds(t) >= seconds - 5:
            return i
    return 0


def chunks(n, start=0, cont=None):
    """Darabok a lejátszás helyétől előre, aztán az elejétől a lejátszás helyéig; mondat közben nem vág."""
    start = max(0, min(start, n - 1)) if n else 0
    while cont and start > 0 and cont[start - 1]:
        start -= 1
    i, first = start, True
    while i < n:
        size = FIRST_CHUNK if first else CHUNK
        end = n if n - (i + size) < 60 and not first else _whole(min(n, i + size), cont, n)   # ne maradjon apró vége
        yield i, end
        i = end
        first = False
    i = 0
    while i < start:
        end = start if start - (i + CHUNK) < 60 else _whole(i + CHUNK, cont, start)
        yield i, end
        i = end


FOREIGN = {'it': 'che non sono della perché questo questa anche più cosa sei', 'de': 'nicht und ist ich sie wir aber für auch',
           'fr': 'est pas vous nous dans pour avec mais cette', 'en': 'the and you that with this what have are',
           'es': 'que los las para pero como está esto'}


def _plain(t):
    return re.sub(r'[\W_]+', ' ', re.sub(r'<[^>]+>', '', t).lower()).strip()


def problems(timings, src_texts, hu_texts, cont, src=''):
    """Gyanús kiírások: {sorszám: ok}. Az átnyúló mondat kiírásait együtt méri, mert a szavak átkerülhetnek."""
    bad = {}
    stop = set(FOREIGN.get(src, '').split())
    i, n = 0, len(hu_texts)
    while i < n:
        j = i
        while cont[j] and j + 1 < n:
            j += 1
        grp = range(i, j + 1)
        s, h = ' '.join(src_texts[i:j + 1]), ' '.join(hu_texts[i:j + 1])
        ps, ph = _plain(s), _plain(h)
        why = ''
        if stop and len([w for w in ph.split() if w in stop]) >= 2:
            why = 'idegen szavak maradtak benne'
        elif len(ps) > 40 and len(ph) < 0.3 * len(ps):
            why = 'hiányos: sokkal rövidebb az eredetinél'
        elif len(ph) > 2.2 * len(ps) + 15:
            why = 'sokkal hosszabb az eredetinél'
        else:
            a, b = edge(timings[i], 0), edge(timings[j], 1)
            if a is not None and b is not None and b > a and len(h) / (b - a) > 24 and len(h) > 1.25 * len(s) + 5:
                why = 'túl hosszú ahhoz, hogy el lehessen olvasni'
        if why:
            for k in grp:
                bad[k] = why
        for k in grp:
            words = re.sub(r'[^\w\s]', ' ', src_texts[k]).split()
            if len(words) >= 3 and _plain(src_texts[k]) == _plain(hu_texts[k]) and \
                    sum(w[0].isupper() for w in words) <= 0.6 * len(words):      # a puszta névsor maradhat
                bad[k] = 'lefordítatlan maradt'
            if k in bad:
                continue
            ls, lh = src_texts[k].split('\n'), hu_texts[k].split('\n')
            if len(lh) > max(2, len(ls)) or max(len(x) for x in lh) > max(55, 1.2 * max(len(x) for x in ls)):
                bad[k] = 'túl hosszú sor vagy túl sok sor'
            elif sum(bool(re.match(r'\s*[-–—]', x)) for x in ls) >= 2 and \
                    sum(bool(re.match(r'\s*[-–—]', x)) for x in lh) < 2:
                bad[k] = 'elveszett a két beszélő párbeszédjele („- ”)'
        i = j + 1
    return bad


def review(cues, out, cont, src, show, ask, log, only=None, limit=40, heard=False, spell=None):
    """A gyanús kiírásokat egyetlen kéréssel újrafordíttatja. Csak azt fogadja el, ami után a gyanú megszűnik.
    ask(kérés, mostani_szövegek) -> javított szövegek. Visszaadja, hány kiírás javult."""
    tim, texts = [t for t, _ in cues], [b for _, b in cues]
    bad = problems(tim, texts, out, cont, src)
    if spell:
        words = spell.scan(out, only)
        for i, ws in words.items():
            why = 'nem létező szó: ' + ', '.join('„%s”' % w for w in ws)
            bad[i] = bad[i] + '; ' + why if i in bad else why
        if words:
            log('ismeretlen szavak: %s' % ', '.join(sorted(set(w for ws in words.values() for w in ws)))[:400])
    idx = [i for i in sorted(bad) if only is None or i in only]
    if not idx:
        return 0
    if len(idx) > limit:
        log('ellenőrzés: %d gyanús kiírás, az első %d-at javíttatom' % (len(idx), limit))
        end = limit
        while end < len(idx) and cont[idx[end - 1]]:       # átnyúló mondatot nem vágunk ketté
            end += 1
        idx = idx[:end]
    items = []
    for k, i in enumerate(idx):
        it = {'i': k + 1, 'e': texts[i], 'm': out[i], 'hiba': bad[i]}
        if i:
            it['elotte'] = out[i - 1]
        if i + 1 < len(out):
            it['utana'] = out[i + 1]
        if cont[i]:
            it['k'] = 1
        items.append(it)
    prompt = FIXER.format(src=SRC_NAMES.get(src, src), show=(' („%s”)' % show) if show else '',
                          glossary=glossary_rule(), heard=HEARD if heard else '', items=json.dumps(items, ensure_ascii=False))
    new = ask(prompt, [out[i] for i in idx])
    trial = list(out)
    for i, t in zip(idx, new):
        trial[i] = t
    still = problems(tim, texts, trial, cont, src)
    if spell:
        for i in idx:                                      # a javításban se legyen nem létező szó
            if trial[i] != out[i] and spell.line(trial[i]):
                still[i] = 'nem létező szó'
    fixed, k = 0, 0
    while k < len(idx):                                    # összetartozó kiírásokat együtt fogadunk el
        m = k
        while m + 1 < len(idx) and cont[idx[m]] and idx[m + 1] == idx[m] + 1:
            m += 1
        grp = idx[k:m + 1]
        if not any(i in still for i in grp) and any(trial[i] != out[i] for i in grp):
            for i in grp:
                fixed += out[i] != trial[i]
                out[i] = trial[i]
        k = m + 1
    log('ellenőrzés: %d gyanús kiírás, %d javítva' % (len(idx), fixed))
    return fixed


class Incomplete(Exception):
    """Csak részben sikerült: .cues a részben magyar felirat, .engines a használt motorok."""
    def __init__(self, msg, cues, engines):
        Exception.__init__(self, msg)
        self.cues, self.engines = cues, engines


def translate_cues(cues, key='', model='', src='it', show='', use_google=True,
                   progress=None, log=lambda m: None, start_at=0, google_first=False, heard=False, deepseek='',
                   deepseek_first=False, glossary='', about=''):
    """Darabonként fordít. progress(kész_darab_szám, összes, eddigi_cues) minden darab után.
    Visszaad: (magyar cues, használt motor(ok) halmaza). Ha félúton minden fordító megtagadja
    a további munkát, Incomplete kivételt dob a részeredménnyel."""
    global LOG
    LOG = log
    _CTX.glossary = glossary
    _CTX.about = about_text(about)
    DS_USED.update({'in': 0, 'hit': 0, 'out': 0, 'usd': 0.0})
    texts = [b for _, b in cues]
    out = list(texts)
    engines = set()
    keys = [k for k in (key if isinstance(key, (list, tuple)) else [key]) if k]
    ki = 0                                            # az épp használt kulcs (0 = fő, 1.. = tartalék)
    gemini_ok = bool(keys)
    ds_ok, ds_fails, ds_tried = bool(deepseek), 0, False
    slow_bad = 0                                      # ebből időtúllépés
    bad = 0                                           # a Gemini sikertelen próbálkozásai ebben a fordításban
    google_ok = use_google
    cont = continuations(cues)
    parts = list(chunks(len(texts), start_at, cont))
    sname = SRC_NAMES.get(src, src)
    reason = ''
    smart = set()                                     # a Gemini vagy a DeepSeek által fordított kiírások

    def context(a):
        """Előzmény: a közvetlenül megelőző kiírások; ha nincs előttük semmi, egy már kész részlet."""
        ids = list(range(max(0, a - CONTEXT), a)) or sorted(smart)[:CONTEXT]
        return [dict({'e': texts[i]}, **({'m': out[i]} if i in smart else {})) for i in ids]

    def next_key(why):
        """A mostani kulcs kerete elfogyott / nem működik: a következőre váltunk, ha van."""
        nonlocal ki
        if ki + 1 < len(keys):
            ki += 1
            log('%s – a(z) %d. (tartalék) Gemini-kulcsra váltok (…%s)' % (why, ki + 1, keys[ki][-4:]))
            return True
        return False

    def tired():
        return (bad >= GEMINI_FAILS or slow_bad >= GEMINI_TIMEOUTS) and ds_ok

    def guard(why, slow=False):
        """Minden Gemini-hibát számol. A korlátnál leállítja, de csak ha a DeepSeek át tudja venni."""
        nonlocal bad, slow_bad
        bad += 1
        slow_bad += bool(slow)
        log('Gemini-hiba ebben a fordításban: %d. (%s)' % (bad, why))
        if tired() and not ds_tried:
            raise Tired('%d Gemini-hiba' % bad)

    def engine_name():
        return 'Gemini' if ki == 0 else 'Gemini (tartalékkulcs)'

    def by_deepseek(piece, pc, before):
        nonlocal ds_ok, ds_fails, reason
        try:
            done = deepseek_translate(piece, deepseek, sname, show, heard=heard, cont=pc, before=before)
            engines.add('DeepSeek')
            return done
        except (QuotaError, KeyError_) as e:
            log('DeepSeek: %s' % e)
            reason = (reason + '; ' if reason else '') + str(e)
            ds_ok = False
        except Exception as e:
            log('DeepSeek hiba: %r' % e)
            reason = (reason + '; ' if reason else '') + 'DeepSeek-hiba'
            ds_fails += 1
            ds_ok = ds_fails < 2                        # másodszorra már nem várunk rá
        return None

    for k, (a, b) in enumerate(parts):
        piece, pc, before = texts[a:b], cont[a:b], context(a)
        done, by_ai = None, False
        if google_first and google_ok:                # pl. letöltött feliratnál: a Gemini-keret kímélése
            try:
                done = google_translate(piece, src, tries=1, cont=pc)     # ha tilt, rögtön Geminire váltunk
                engines.add('Google Fordító')
            except Exception as e:
                log('Google Fordító (első választás) nem megy: %r – Geminire váltok' % e)
                google_ok = False
        ds_tried = done is None and ds_ok and (deepseek_first or tired())
        if ds_tried:                                  # szolgáltatónként kérhető, vagy a Gemini túl sokat hibázott
            done = by_deepseek(piece, pc, before)
            by_ai = done is not None
        while done is None and gemini_ok:
            cur = keys[ki]
            try:
                done = gemini_translate(piece, cur, model, sname, show, heard=heard, cont=pc, before=before,
                                        guard=guard)
                by_ai = True
                engines.add(engine_name())
                break
            except QuotaError as e:
                log('Gemini-keret (%d. kulcs): %s' % (ki + 1, e))
                if next_key('elfogyott a Gemini-keret'):
                    continue
                reason = 'elfogyott a Gemini mai kerete'
                gemini_ok = False
            except KeyError_ as e:
                log('%s (%d. kulcs)' % (e, ki + 1))
                if next_key('nem működő Gemini-kulcs'):
                    continue
                reason = str(e)
                gemini_ok = False
            except Tired as e:
                log('%s: a hátralévő részt a DeepSeek fordítja' % e)
                reason = 'a Gemini túl sokszor hibázott'
                break
            except Exception as e:                      # rossz válasz: kisebb darabokban újra
                try:
                    if isinstance(e, ValueError):       # használhatatlan válasz (a többi hibát már megszámoltuk)
                        guard('használhatatlan válasz')
                    log('Gemini hiba (%r), két részben próbálom' % e)
                    h = _whole(len(piece) // 2, pc, len(piece))
                    halves = []                         # csak akkor lesz belőle „done”, ha mindkét fele sikerült
                    for x, y in ((0, h), (h, len(piece))):
                        if y > x:
                            near = before if not halves else \
                                [{'e': e, 'm': m} for e, m in list(zip(piece[:x], halves))[-CONTEXT:]]
                            halves += gemini_translate(piece[x:y], cur, model, sname, show, heard=heard,
                                                       cont=pc[x:y], before=near, guard=guard)
                    done, by_ai = halves, True
                    engines.add(engine_name())
                    break
                except (QuotaError, KeyError_) as e2:
                    if next_key('Gemini: %s' % str(e2)[:60]):
                        continue
                    reason = 'elfogyott a Gemini mai kerete'
                    gemini_ok = False
                except Tired as e2:
                    log('%s: a hátralévő részt a DeepSeek fordítja' % e2)
                    reason = 'a Gemini túl sokszor hibázott'
                    break
                except Exception as e2:
                    if isinstance(e2, ValueError):
                        bad += 1
                    log('Gemini megint hibázott: %r' % e2)
                    reason = 'Gemini-hiba: %s' % str(e2)[:70]
                    break
        if done is None and ds_ok and not ds_tried:
            done = by_deepseek(piece, pc, before)
            by_ai = done is not None
        if done is None and google_ok:
            try:
                done = google_translate(piece, src, cont=pc)
                engines.add('Google Fordító')
            except Exception as e:
                log('Google Fordító: %r' % e)
                reason = (reason + '; ' if reason else '') + 'a Google Fordító most nem fogad kérést'
                google_ok = False
        if done is None:
            partial = [(cues[i][0], out[i]) for i in range(len(cues))]
            if k == 0:
                raise RuntimeError(reason or 'Nincs működő fordító')
            raise Incomplete(reason or 'Nincs működő fordító', partial, engines)
        out[a:b] = done
        if by_ai:
            smart.update(range(a, b))
        if progress:
            progress(k + 1, len(parts), [(cues[i][0], out[i]) for i in range(len(cues))])
        if k + 1 < len(parts) and any(e.startswith('Gemini') for e in engines) and gemini_ok and not tired():
            time.sleep(4)                               # ne fussunk bele a percenkénti keretbe
    if smart and (gemini_ok or ds_ok):
        def ask(prompt, now):
            nonlocal ds_tried
            ds_tried = False
            if gemini_ok and not (deepseek_first and ds_ok) and not tired():
                time.sleep(4)
                try:
                    return gemini_translate(now, keys[ki], model, sname, prompt=prompt, guard=guard)
                except Tired as e:
                    log('%s: az ellenőrzést a DeepSeek folytatja' % e)
            return deepseek_translate(now, deepseek, sname, prompt=prompt)
        spell = None
        if SPELL:
            try:
                import helyesiras
                spell = helyesiras.Checker(texts, '%s %s %s' % (glossary or '', _CTX.about, show))
            except Exception as e:
                log('a szótáras ellenőrzés kimarad: %r' % e)
        try:
            review(cues, out, cont, src, show, ask, log, only=smart, heard=heard, spell=spell)
        except Exception as e:                          # az ellenőrzés sosem ronthatja el a kész fordítást
            log('az ellenőrzés kimaradt: %s' % str(e)[:120])
    if DS_USED['out']:
        log('DeepSeek-fogyasztás: %d be + %d ki token, becsült ár %.3f USD' % (DS_USED['in'], DS_USED['out'], DS_USED['usd']))
    return [(cues[i][0], out[i]) for i in range(len(cues))], engines


PROOF = (
    'Te egy profi magyar filmfelirat-lektor vagy. Egy {src} nyelvű műsor{show} magyar feliratát olvasod át az '
    'eredetivel összevetve. "e" az eredeti, "m" a mostani magyar.\n'
    'Csak azokat az elemeket javítsd, amelyekben valódi hiba van:\n'
    '- félreértett vagy félrefordított mondat, kimaradt fontos információ;\n'
    '- magyartalan, szó szerint fordított vagy értelmetlen fordulat;\n'
    '- a tegezés és a magázás indokolatlan váltakozása ugyanazok között a beszélők között;\n'
    '- következetlenül írt név, nyelvtani vagy helyesírási hiba.\n'
    'Ami jó, azt hagyd békén: ízlésbeli átfogalmazást ne végezz.\n'
    'Szabályok:\n'
    '- A javított szöveg nagyjából ugyanolyan hosszú legyen; a sortörést (\\n) és a párbeszédjelet tartsd meg.\n'
    '- A szöveg maradjon a saját sorszámánál, ne csússzon át másik elembe. Ahol "k": 1 áll, ott a mondat a '
    'következő elemben folytatódik.\n'
    '- Kerüld a csúnya szavakat; szólásnál, imánál, idézetnél az ismert magyar változat a jó.\n'
    '{heard}{glossary}'
    '- Csak JSON-tömböt adj vissza, és csak a javított elemekkel: [{{"i": 12, "t": "javított szöveg"}}, ...] '
    'Ha semmit sem kell javítani: []\n\n'
    '{before}Kiírások:\n{items}'
)
PROOF_CHUNK = 150


def _accept(tim, texts, old, new, cont, src):
    """A lektor javításaiból az elfogadhatók: {sorszám: szöveg}. Az összetartozó kiírásokat együtt bírálja el."""
    before, after = problems(tim, texts, old, cont, src), problems(tim, texts, new, cont, src)
    good, i, n = {}, 0, len(old)
    while i < n:
        j = i
        while cont[j] and j + 1 < n:
            j += 1
        ch = [k for k in range(i, j + 1) if new[k] != old[k]]
        ok = bool(ch) and not any(k in after and k not in before for k in range(i, j + 1))
        for k in ch:
            p = _plain(new[k])
            if not p or (p == _plain(texts[k]) and p != _plain(old[k])):
                ok = False                                 # kiürült, vagy visszakerült az eredeti nyelvű szöveg
            for m in (k - 1, k + 1):                       # elcsúszott: a szomszéd szövegét kapta
                if 0 <= m < n and len(p) > 8 and p == _plain(old[m]) and p != _plain(old[k]):
                    ok = False
        if ok:
            good.update((k, new[k]) for k in ch)
        i = j + 1
    return good


def proofread(cues, hu, src, show, deepseek, heard=False, glossary='', about='', log=lambda m: None):
    """Lektori kör a DeepSeekkel a kész fordításon. Visszaad: (magyar szövegek, javított kiírások száma).
    Hiba esetén az addig javított szöveget adja; a kész fordítást nem ronthatja el."""
    _CTX.glossary, _CTX.about = glossary, about_text(about)
    DS_USED.update({'in': 0, 'hit': 0, 'out': 0, 'usd': 0.0})
    tim, texts, out = [t for t, _ in cues], [b for _, b in cues], list(hu)
    cont = continuations(cues)
    fixed, a, n = 0, 0, len(out)
    while a < n:
        b = n if n - (a + PROOF_CHUNK) < 40 else _whole(a + PROOF_CHUNK, cont, n)
        items = []
        for k in range(a, b):
            it = {'i': k - a + 1, 'e': texts[k], 'm': out[k]}
            if cont[k] and k + 1 < b:
                it['k'] = 1
            items.append(it)
        near = [{'e': texts[k], 'm': out[k]} for k in range(max(0, a - CONTEXT), a)]
        prompt = PROOF.format(
            src=SRC_NAMES.get(src, src), show=(' („%s”)' % show) if show else '', heard=HEARD if heard else '',
            glossary=glossary_rule(), items=json.dumps(items, ensure_ascii=False),
            before=BEFORE.format(items=json.dumps(near, ensure_ascii=False)) if near else '')
        try:
            new = deepseek_translate(out[a:b], deepseek, prompt=prompt)
        except (QuotaError, KeyError_) as e:
            log('a lektorálás megállt: %s' % e)
            break
        except Exception as e:
            log('lektorálás, kihagyott részlet (%d–%d): %s' % (a + 1, b, str(e)[:100]))
            a = b
            continue
        changed = sum(x != y for x, y in zip(new, out[a:b]))
        if changed > 0.5 * (b - a):                        # ennyi valódi hiba nem lehet: nem bízunk benne
            log('lektorálás: %d/%d kiírást írna át, ezt a részletet kihagyom' % (changed, b - a))
        elif changed:
            good = _accept(tim[a:b], texts[a:b], out[a:b], new, cont[a:b - 1] + [False], src)
            for k, t in good.items():
                out[a + k] = t
            fixed += len(good)
        a = b
    log('lektorálás kész: %d javított kiírás; %d be + %d ki token, becsült ár %.3f USD'
        % (fixed, DS_USED['in'], DS_USED['out'], DS_USED['usd']))
    return out, fixed


def ask_lines(prompt, n, keys, model='', deepseek='', deepseek_first=False, log=lambda m: None):
    """Egyetlen kérés, amelyre legfeljebb n rövid sor a válasz (szószedethez). Üres lista, ha nem megy."""
    ways = [('Gemini', k) for k in keys] + ([('DeepSeek', deepseek)] if deepseek else [])
    if deepseek_first:
        ways.reverse()
    for name, key in ways:
        try:
            if name == 'Gemini':
                return [x for x in gemini_translate([''] * n, key, model, prompt=prompt) if x]
            return [x for x in deepseek_translate([''] * n, key, prompt=prompt) if x]
        except Exception as e:
            log('%s, szószedet: %s' % (name, str(e)[:100]))
    return []
