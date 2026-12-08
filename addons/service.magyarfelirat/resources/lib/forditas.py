# -*- coding: utf-8 -*-
"""Feliratfordítás magyarra: Gemini (ingyenes API-kulcs), tartaléknak Google Fordító.

Kodi nélkül is futtatható (tesztekhez): csak a szabványos könyvtárat használja.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

UA = 'Mozilla/5.0 (Linux; Android 12) Kodi service.magyarfelirat'
GEMINI = 'https://generativelanguage.googleapis.com/v1beta/'
FIRST_CHUNK = 70          # az első darab kicsi, hogy hamar legyen magyar szöveg
CHUNK = 220               # a többi darab: ~4-5 kérés egy epizódhoz


class QuotaError(Exception):
    """Elfogyott a napi/percenkénti Gemini-keret."""


class KeyError_(Exception):
    """Hibás vagy hiányzó Gemini-kulcs."""


# ---------------------------------------------------------------- SRT / VTT
RE_TIME = re.compile(r'(\d{1,2}:)?(\d{1,2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}:)?(\d{1,2}):(\d{2})[,.](\d{1,3})')


def _ts(h, m, s, ms):
    h = int((h or '0:').rstrip(':'))
    ms = (ms + '00')[:3]
    return '%02d:%02d:%02d,%s' % (h, int(m), int(s), ms)


def parse_subs(text):
    """SRT vagy WebVTT szöveg -> [(időzítés 'hh:mm:ss,mmm --> ...', szöveg), ...]."""
    text = text.replace('\r\n', '\n').replace('\r', '\n').lstrip('﻿')
    cues = []
    for block in re.split(r'\n\s*\n', text):
        lines = [l for l in block.split('\n')]
        for i, l in enumerate(lines):
            m = RE_TIME.search(l)
            if m:
                g = m.groups()
                timing = '%s --> %s' % (_ts(*g[0:4]), _ts(*g[4:8]))
                body = '\n'.join(x.rstrip() for x in lines[i + 1:] if x.strip())
                body = re.sub(r'</?(?:c|v|lang|ruby|rt)[^>]*>', '', body)   # VTT címkék
                body = re.sub(r'\{\\[^}]*\}', '', body)                    # ASS címkék
                if body.strip():
                    cues.append((timing, body))
                break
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


# ---------------------------------------------------------------- Gemini
_MODEL_CACHE = {}
_BAD_MODELS = set()


def _model_rank(name):
    """Nagyobb = jobb. A gyors, olcsó 'flash' modelleket szeretjük."""
    n = name.lower()
    if any(x in n for x in ('image', 'tts', 'audio', 'live', 'embedding', 'vision', 'learnlm', 'robotics')):
        return -1
    if 'flash' not in n:
        return -1
    ver = re.findall(r'gemini-(\d+(?:\.\d+)?)', n)
    v = float(ver[0]) if ver else 0
    score = v * 10
    if 'lite' in n:
        score -= 3
    if 'preview' in n or 'exp' in n:
        score -= 10                  # az előzetes modellek kerete kisebb, és eltűnhetnek
    if n.endswith('-latest'):
        score += 0.5
    return score


def pick_model(key, wanted=''):
    if wanted:
        return wanted
    if key in _MODEL_CACHE:
        return _MODEL_CACHE[key]
    try:
        data = json.loads(http(GEMINI + 'models?pageSize=200', headers={'x-goog-api-key': key}, timeout=20))
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            raise KeyError_('A Gemini-kulcs nem működik (HTTP %d).' % e.code)
        raise
    best, best_s = 'gemini-2.5-flash', -1
    for m in data.get('models', []):
        if 'generateContent' not in m.get('supportedGenerationMethods', []):
            continue
        name = m.get('name', '').split('/')[-1]
        if name in _BAD_MODELS:
            continue
        s = _model_rank(name)
        if s > best_s:
            best, best_s = name, s
    _MODEL_CACHE[key] = best
    return best


PROMPT = (
    'Te egy profi magyar filmfelirat-fordító vagy. Fordítsd le magyarra a következő {src} '
    'nyelvű feliratsorokat{show}.\n'
    'Szabályok:\n'
    '- Természetes, gördülékeny, beszélt magyar nyelv; rövid, jól olvasható feliratok.\n'
    '- A tegezést/magázást a helyzethez igazítsd; a neveket ne fordítsd le.\n'
    '- A sortöréseket (\\n) és a párbeszédjelet ("- ") tartsd meg.\n'
    '- Pontosan {n} elemű JSON-tömböt adj vissza (csak a tömböt, magyarázat nélkül), '
    'az i-edik elem az i-edik sor fordítása.\n\n'
    'Sorok (JSON):\n{lines}'
)


def gemini_translate(lines, key, model='', src='olasz', show=''):
    model_name = pick_model(key, model)
    prompt = PROMPT.format(src=src, n=len(lines), lines=json.dumps(lines, ensure_ascii=False),
                           show=(' (a(z) „%s” című sorozatból)' % show) if show else '')
    body = {'contents': [{'role': 'user', 'parts': [{'text': prompt}]}],
            'generationConfig': {'temperature': 0.3, 'responseMimeType': 'application/json',
                                 'thinkingConfig': {'thinkingBudget': 0}}}
    url = GEMINI + 'models/%s:generateContent' % model_name
    hdr = {'x-goog-api-key': key}
    for attempt in range(3):
        try:
            data = json.loads(http(url, body, hdr, timeout=120))
            break
        except urllib.error.HTTPError as e:
            msg = e.read()[:400].decode('utf-8', 'replace')
            if e.code == 400 and 'thinking' in msg.lower() and 'thinkingConfig' in body['generationConfig']:
                del body['generationConfig']['thinkingConfig']      # régebbi/újabb modell nem ismeri
                continue
            if e.code == 429:
                if 'perday' in msg.lower().replace('_', '').replace(' ', '') or attempt == 2:
                    raise QuotaError(msg)
                time.sleep(20 * (attempt + 1))                       # percenkénti keret: várunk
                continue
            if e.code in (401, 403) or (e.code == 400 and 'api key' in msg.lower()):
                raise KeyError_('A Gemini-kulcs nem működik.')
            if e.code == 404 and not model and attempt < 2:
                _BAD_MODELS.add(model_name)              # a modell megszűnt: másikat választunk
                _MODEL_CACHE.pop(key, None)
                model_name = pick_model(key)
                url = GEMINI + 'models/%s:generateContent' % model_name
                continue
            if e.code >= 500 and attempt < 2:
                time.sleep(5)
                continue
            raise RuntimeError('Gemini HTTP %d: %s' % (e.code, msg))
    else:
        raise RuntimeError('Gemini: nem sikerült')
    parts = data['candidates'][0]['content']['parts']
    text = ''.join(p.get('text', '') for p in parts if not p.get('thought'))
    text = re.sub(r'^```(?:json)?|```$', '', text.strip()).strip()
    out = json.loads(text)
    if not isinstance(out, list) or len(out) != len(lines):
        raise ValueError('Gemini: %s sor jött vissza %d helyett' % (len(out) if isinstance(out, list) else '?', len(lines)))
    return [str(x).replace('\\n', '\n').strip() or lines[i] for i, x in enumerate(out)]


# ---------------------------------------------------------------- Google Fordító (kulcs nélkül)
def _gtx(text, src):
    data = urllib.parse.urlencode({'q': text})
    url = ('https://translate.googleapis.com/translate_a/single?client=gtx&sl=%s&tl=hu&dt=t'
           % src)
    res = json.loads(http(url, data, {'Content-Type': 'application/x-www-form-urlencoded;charset=utf-8'},
                          timeout=40))
    return ''.join(seg[0] for seg in res[0] if seg and seg[0])


def google_translate(lines, src='it'):
    out = []
    batch, size = [], 0
    def flush():
        if not batch:
            return
        joined = '\n'.join(l.replace('\n', ' ¦ ') for l in batch)
        res = [r for r in _gtx(joined, src).strip('\n').split('\n')]
        if len(res) == len(batch):
            out.extend(r.replace(' ¦ ', '\n').replace('¦', '\n').strip() for r in res)
        else:                                   # ha összecsúsztak a sorok: egyenként
            for l in batch:
                out.append(_gtx(l.replace('\n', ' ¦ '), src).replace(' ¦ ', '\n').replace('¦', '\n').strip())
                time.sleep(0.2)
        del batch[:]
        time.sleep(0.5)
    for l in lines:
        if size + len(l) > 3500:
            flush()
            size = 0
        batch.append(l)
        size += len(l) + 1
    flush()
    return out


# ---------------------------------------------------------------- az egész
SRC_NAMES = {'it': 'olasz', 'de': 'német', 'fr': 'francia', 'en': 'angol', 'es': 'spanyol'}


def chunks(n):
    i, first = 0, True
    while i < n:
        size = FIRST_CHUNK if first else CHUNK
        yield i, min(n, i + size)
        i += size
        first = False


def translate_cues(cues, key='', model='', src='it', show='', use_google=True,
                   progress=None, log=lambda m: None):
    """Darabonként fordít. progress(kész_darab_szám, összes, eddigi_cues) minden darab után.
    Visszaad: (magyar cues, használt motor(ok) halmaza)."""
    texts = [b for _, b in cues]
    out = list(texts)
    engines = set()
    gemini_ok = bool(key)
    parts = list(chunks(len(texts)))
    for k, (a, b) in enumerate(parts):
        piece = texts[a:b]
        done = None
        if gemini_ok:
            try:
                done = gemini_translate(piece, key, model, SRC_NAMES.get(src, src), show)
                engines.add('Gemini')
            except QuotaError:
                log('Gemini-keret elfogyott, Google Fordítóra váltok')
                gemini_ok = False
            except KeyError_ as e:
                log(str(e))
                gemini_ok = False
            except Exception as e:                      # rossz válasz: kisebb darabokban újra
                log('Gemini hiba (%r), két részben próbálom' % e)
                try:
                    h = len(piece) // 2
                    done = (gemini_translate(piece[:h], key, model, SRC_NAMES.get(src, src), show) +
                            gemini_translate(piece[h:], key, model, SRC_NAMES.get(src, src), show))
                    engines.add('Gemini')
                except Exception as e2:
                    log('Gemini megint hibázott: %r' % e2)
                    done = None
        if done is None and use_google:
            done = google_translate(piece, src)
            engines.add('Google Fordító')
        if done is None:
            raise RuntimeError('Nincs működő fordító')
        out[a:b] = done
        if progress:
            progress(k + 1, len(parts), [(cues[i][0], out[i]) for i in range(len(cues))])
    return [(cues[i][0], out[i]) for i in range(len(cues))], engines
