# -*- coding: utf-8 -*-
"""Szószedet sorozatonként: <Felirat>/<sorozat>/szoszedet.txt
Soronként egy szabály vagy szó (pl. „commissario = felügyelő”); a # kezdetű sor megjegyzés. Ha egy sorozathoz még
nincs, az első lefordított rész után a gép készít egyet, egyetlen kéréssel. Meglévő fájlt a gép soha nem ír át a saját
ötleteivel. A dobozok a közös táron (magyar/szoszedet/<sorozat>.txt) keresztül ugyanazt használják."""
import hashlib
import json
import os
import re
import threading

import xbmcvfs

import felirat
import forditas
import forras
import posta
from naplo import write as log

FILE = 'szoszedet.txt'
STATE = 'special://profile/addon_data/service.magyarfelirat/szoszedet.json'
MACHINE = '# Ezt a szószedetet a gép készítette'
HEAD = (MACHINE + ' (%s). Nyugodtan írd át vagy egészítsd ki: a te változatodat a gép már nem módosítja.\n'
        '# Soronként egy szabály vagy szó, például:  commissario = felügyelő\n')
_lock = threading.Lock()

ASK = (
    'Egy {src} nyelvű sorozat ({show}) magyar feliratához kell rövid szószedet, hogy a többi rész fordítása egységes '
    'legyen. Az alábbi részletben "e" az eredeti, "m" a magyar fordítás.\n'
    'Adj legfeljebb {n} rövid, magyar nyelvű sort, csak ezekről, és csak azt, ami a szövegből biztosan kiderül:\n'
    '- visszatérő szereplő neve helyesen írva, és ha egyértelmű, hogy férfi vagy nő, illetve mi a szerepe;\n'
    '- kik tegezik és kik magázzák egymást;\n'
    '- visszatérő megszólítás, cím, intézmény vagy szakszó így: eredeti = magyar.\n'
    'Ne írj általános fordítási tanácsot és hétköznapi szavakat. Ami bizonytalan, azt hagyd ki; kevesebb sor is jó.\n'
    'Csak JSON-tömböt adj vissza: [{{"i": 1, "t": "egy sor"}}, ...]\n\nRészlet:\n{items}'
)
MAX_LINES = 15


def _norm(text):
    return '\n'.join(l.rstrip() for l in (text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')).strip()


def _hash(text):
    return hashlib.sha1(_norm(text).encode('utf-8')).hexdigest()


def decode(raw):
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16', 'replace')
    for enc in ('utf-8-sig', 'cp1250'):                   # a Jegyzettömb régebben cp1250-ben mentett
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode('latin-1')


def rules(text):
    """A fordítónak átadott szöveg: megjegyzések nélkül, ésszerű hosszra vágva."""
    out, size = [], 0
    for l in _norm(text).split('\n'):
        l = l.strip().lstrip('-•').strip()
        if not l or l.startswith('#'):
            continue
        l = l[:200]
        if len(out) >= 60 or size + len(l) > 2500:
            break
        out.append(l)
        size += len(l)
    return '\n'.join(out)


def untouched(text):
    """A gép készítette, és azóta senki nem írt bele?"""
    m = re.match(re.escape(MACHINE) + r' \(([0-9a-f]{10})\)', _norm(text))
    return bool(m) and m.group(1) == _hash(rules(text))[:10]


def _state():
    try:
        with open(xbmcvfs.translatePath(STATE), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _remember(slug, text):
    with _lock:
        d = _state()
        d[slug] = _hash(text)
        p = xbmcvfs.translatePath(STATE)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(d, f)


def _places(series_dirs, roots, name):
    folder = forras.safe_folder(name)
    out = list(series_dirs)
    for r in list(roots) + [felirat.fallback_root()]:
        d = felirat.join(r, folder, True)
        if d not in out:
            out.append(d)
    return out


def _local(places):
    for d in places:
        for f in felirat.listdir(d)[1]:
            n = re.sub(r'[^a-z.]', '', posta._slug(f.rsplit('.', 1)[0]).replace('-', ''))
            if n.startswith('szoszedet') and f.lower().endswith('.txt'):
                p = felirat.join(d, f)
                h = xbmcvfs.File(p)
                try:
                    return p, decode(bytes(h.readBytes()))
                finally:
                    h.close()
    return None, None


def remote_path(name):
    s = posta._slug(name)
    return 'magyar/szoszedet/%s.txt' % s[:80] if s else ''


def load(a, src, series_dirs, roots, name):
    """A sorozat szószedetének szövege (None, ha nincs), összehangolva a közös tárral."""
    slug = posta._slug(name)
    path, mine = _local(_places(series_dirs, roots, name))
    rp = remote_path(src.get('series') or name)
    try:
        client = felirat.posta_client(a, roots, 'share') if rp else None
        if not client:
            return mine
        client.timeout = 8
        client.check()
        theirs = client.read(rp)
    except Exception as e:
        log('szószedet, közös tár: %s' % e)
        return mine
    try:
        if theirs is None:
            if mine is not None and rules(mine):
                client.write(rp, _norm(mine) + '\n', 'Szószedet: %s' % name[:60], overwrite=False)
                _remember(slug, mine)
            return mine
        if mine is None:
            return theirs                                  # a fájl a kész felirat mellé kerül, lásd: keep()
        if _hash(mine) == _hash(theirs):
            _remember(slug, mine)
            return mine
        base = _state().get(slug)
        if base == _hash(mine) or (untouched(mine) and not untouched(theirs)):
            take = True                                    # nálunk nem változott: a másik doboz frissebbje kell
        elif base == _hash(theirs) or untouched(theirs):
            take = False                                   # itt írtak bele: ez megy fel
        else:
            log('szószedet: itt is, a közös tárban is átírták; az itteni marad: %s' % path)
            return mine
        if take:
            if forras.write_text(path, _norm(theirs) + '\n'):
                _remember(slug, theirs)
            log('szószedet frissítve a közös tárból: %s' % name)
            return theirs
        client.write(rp, _norm(mine) + '\n', 'Szószedet: %s' % name[:60])
        _remember(slug, mine)
        log('átírt szószedet feltéve a közös tárba: %s' % name)
        return mine
    except Exception as e:
        log('szószedet, közös tár: %s' % e)
        return mine


def keep(text, folder, name):
    """A közös tárból jött szószedet mentése a sorozat mappájába, hogy kézzel is bővíthető legyen."""
    if _local([folder])[1] is None and forras.write_text(felirat.join(folder, FILE), _norm(text) + '\n'):
        _remember(posta._slug(name), text)


def sample(texts, hu, limit=140):
    """Jellemző részlet: az eleje és a neveket tartalmazó kiírások, időrendben."""
    names = [i for i, t in enumerate(texts) if re.search(r'(?<![.!?…\n"-])[ ][A-ZÀ-ÞŠŽČĆŁŚ][a-zà-ÿ]{2,}', t)]
    step = max(1, len(names) // (limit - 40))
    ids = sorted(set(range(min(40, len(texts)))) | set(names[::step][:limit - 40]))
    return [{'e': texts[i], 'm': hu[i]} for i in ids]


def build(lines):
    body = '\n'.join(lines)
    return HEAD % _hash(rules(body))[:10] + '\n' + body + '\n'


def create(a, src, cues, hu, roots, saved, name, ask):
    """Az első lefordított rész után, háttérben. ask(kérés, sorok száma) -> sorok listája."""
    def work():
        try:
            folder = re.sub(r'[^\\/]+$', '', saved)
            with _lock:
                if posta._slug(name) in _BUSY:
                    return
                _BUSY.add(posta._slug(name))
            try:
                prompt = ASK.format(src=forditas.SRC_NAMES.get(src.get('lang'), src.get('lang') or 'idegen'), show=name, n=MAX_LINES,
                                    items=json.dumps(sample([b for _, b in cues], hu), ensure_ascii=False))
                lines = [re.sub(r'\s+', ' ', l).strip(' -•#') for l in ask(prompt, MAX_LINES)]
                lines = [l for l in lines if 3 <= len(l) <= 200]
                if not lines or _local([folder])[1] is not None:
                    return
                text = build(lines)
                if not forras.write_text(felirat.join(folder, FILE), text):
                    return
                log('szószedet készült (%d sor): %s' % (len(lines), name))
                rp = remote_path(src.get('series') or name)
                client = felirat.posta_client(a, roots, 'share') if rp else None
                if client:
                    client.check()
                    if client.write(rp, text, 'Szószedet: %s' % name[:60], overwrite=False):
                        _remember(posta._slug(name), text)
            finally:
                with _lock:
                    _BUSY.discard(posta._slug(name))
        except Exception as e:                             # csak kényelem: a felirat e nélkül is kész
            log('a szószedet nem készült el: %s' % str(e)[:150])
    t = threading.Thread(target=work)
    t.daemon = True
    t.start()
    return t


_BUSY = set()
