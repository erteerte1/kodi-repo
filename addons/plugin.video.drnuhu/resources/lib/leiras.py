# -*- coding: utf-8 -*-
"""Az idegen nyelvű műsorleírások magyarra fordítása a listákhoz (Google Fordító, kulcs nélkül).

A lefordított szövegek gyorsítótárba kerülnek, így egy leírást csak egyszer fordít le. Ha a fordító nem
válaszol (vagy lassú), az eredeti leírás marad, és a lista akkor is megnyílik."""
import hashlib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

URL = 'https://translate.googleapis.com/translate_a/single?client=gtx&sl=%s&tl=hu&dt=t'
BATCH = 1800            # ennyi karakter megy egy kérésben
WORKERS = 4
DEADLINE = 8            # legfeljebb ennyi másodpercig várhat rá a lista
PAUSE = 120             # hiba után ennyi másodpercig nem próbálja újra
KEEP = 4000             # ennyi leírást őriz meg
SEP = ' ¦ '


class Idegen(str):
    """Lefordítandó leírás; az `elotag` (pl. eredeti cím) változatlanul elé kerül."""
    elotag = ''


def idegen(text, elotag=''):
    s = Idegen(elotag + (text or ''))
    s.elotag = elotag
    return s


def _key(src, text):
    return hashlib.md5((src + '|' + text).encode('utf-8')).hexdigest()


def _load(path):
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(path, d):
    items = list(d.items())[-KEEP:]
    tmp = '%s.%d.tmp' % (path, os.getpid())
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(dict(items), f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass


def _ask(text, src, timeout):
    req = urllib.request.Request(URL % src, urllib.parse.urlencode({'q': text}).encode('utf-8'),
                                 {'User-Agent': 'Mozilla/5.0',
                                  'Content-Type': 'application/x-www-form-urlencoded;charset=utf-8'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        res = json.loads(r.read().decode('utf-8'))
    return ''.join(seg[0] for seg in res[0] if seg and seg[0])


def _one_line(t):
    return re.sub(r'\s*\n\s*', SEP, t.strip())


def _back(t):
    return re.sub(r'\s*¦\s*', '\n', t).strip()


def _batch(texts, src, until):
    """{eredeti: magyar} – ha a sorok összecsúsznak, két felében újra."""
    left = until - time.time()
    if left < 0.5:
        return {}
    res = _ask('\n'.join(_one_line(t) for t in texts), src, min(6, left)).strip('\n').split('\n')
    if len(texts) == 1:
        res = [' '.join(res)]
    if len(res) == len(texts):
        return {t: _back(r) for t, r in zip(texts, res) if r.strip()}
    h = len(texts) // 2
    out = _batch(texts[:h], src, until)
    out.update(_batch(texts[h:], src, until))
    return out


def fordit(texts, src, path, log=lambda m: None):
    """A leírások magyarul: {eredeti: magyar}. Ami nem sikerült, az hiányzik belőle."""
    cache = _load(path)
    out, todo = {}, []
    for t in dict.fromkeys(str(t) for t in texts if t and t.strip()):
        hu = cache.get(_key(src, t))
        if hu:
            out[t] = hu
        else:
            todo.append(t)
    if not todo or time.time() - (cache.get('_hiba') or 0) < PAUSE:
        return out
    batches, size = [[]], 0
    for t in todo:
        if batches[-1] and size + len(t) > BATCH:
            batches.append([])
            size = 0
        batches[-1].append(t)
        size += len(t)
    until = time.time() + DEADLINE
    lock, new, errors = threading.Lock(), {}, []

    def work():
        while True:
            with lock:
                if not batches or errors or time.time() > until:
                    return
                b = batches.pop(0)
            try:
                got = _batch(b, src, until)
                with lock:
                    new.update(got)
            except Exception as e:
                with lock:
                    errors.append(e)

    threads = [threading.Thread(target=work, daemon=True) for _ in range(min(WORKERS, len(batches)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.1, until + 1 - time.time()))
    with lock:
        new = dict(new)
        errors = list(errors)
    cache.pop('_hiba', None)
    for t, hu in new.items():
        cache[_key(src, t)] = hu
    if errors:
        log('leírások fordítása: %r' % errors[0])
        cache['_hiba'] = time.time()
    if new or errors:
        _save(path, cache)
    out.update(new)
    return out
