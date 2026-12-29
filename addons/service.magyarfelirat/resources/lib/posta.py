# -*- coding: utf-8 -*-
"""Felirat-posta: ha egy részhez nincs felirat, a PC-n futó Feliratgyár írja le a hangból.
A doboz és a PC egy PRIVÁT GitHub-tárolón át üzen egymásnak (videó és hang nem kerül fel, csak szöveg):
  keresek/<id>.json    a doboz kérése
  allapot/<id>.json    a PC jelzése (dolgozik / var / hiba)
  kesz/<id>.srt        a hangból leírt, eredeti nyelvű felirat
  kesz/<id>.hu.srt     a már lefordított magyar felirat, hogy a többi doboznak ne kelljen újra fordítani
  magyar/<csatorna>/<sorozat>/<rész>.srt   a csatorna saját feliratából készült fordítások közös tára"""
import base64
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import xbmcvfs

API = 'https://api.github.com'
REPO = 'erteerte1/felirat-posta'
KEY_FILE = 'github_felirat.txt'
STORE = 'special://profile/addon_data/service.magyarfelirat/posta.json'
KEEP_DAYS = 14
_KEY_RE = re.compile(r'(?:github_pat_|ghp_)[A-Za-z0-9_]{20,}')
_lock = threading.RLock()
_private_ok = set()


class PostaHiba(Exception):
    pass


def item_id(source, path_id):
    """A rész állandó azonosítója; a PC-s program ugyanígy számolja."""
    p = re.sub(r'[?#].*$', '', path_id or '')
    p = re.sub(r'^(?:https?:)?//(?:www\.)?raiplay\.it', '', p)
    p = re.sub(r'^/raiplay/', '/', p)
    p = re.sub(r'\.(?:html|json)$', '', p)
    return hashlib.sha1(('%s:%s' % (source, p)).encode('utf-8')).hexdigest()[:16]


def key_from_text(text):
    m = _KEY_RE.search(text or '')
    return m.group(0) if m else ''


def _slug(s):
    s = unicodedata.normalize('NFKD', s or '')
    return re.sub(r'[^A-Za-z0-9]+', '-', ''.join(c for c in s if not unicodedata.combining(c))).strip('-').lower()


def shared_path(src):
    """A fordítás helye a közös tárban; '' ha nem azonosítható egyértelműen."""
    kind, title = _slug(src.get('kind')), _slug(src.get('title'))
    if not kind or kind == 'other' or src.get('downloaded') or src.get('heard'):
        return ''
    if src.get('film') or not src.get('episode'):
        return 'magyar/%s/filmek/%s.srt' % (kind, title[:100]) if len(title) >= 3 else ''
    series = _slug(src.get('series'))
    if not series:
        return ''
    return 'magyar/%s/%s/s%02de%02d.srt' % (kind, series[:80], int(src.get('season') or 1), int(src['episode']))


class Posta(object):
    timeout = 30

    def __init__(self, key, repo=''):
        self.key = key
        self.repo = (repo or '').strip().strip('/') or REPO

    def _call(self, method, path, data=None):
        req = urllib.request.Request('%s/repos/%s%s' % (API, self.repo, urllib.parse.quote(path, safe='/?=')), method=method,
                                     data=json.dumps(data).encode('utf-8') if data is not None else None)
        req.add_header('Authorization', 'Bearer ' + self.key)
        req.add_header('Accept', 'application/vnd.github+json')
        req.add_header('X-GitHub-Api-Version', '2022-11-28')
        req.add_header('User-Agent', 'magyarfelirat')
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw.decode('utf-8')) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 401:
                raise PostaHiba('a GitHub-kulcs lejárt vagy hibás')
            if e.code == 403:
                raise PostaHiba('a GitHub-kulcsnak nincs joga a felirat-tárolóhoz')
            if e.code in (409, 422):
                raise FileExistsError(path)
            raise PostaHiba('GitHub-hiba (HTTP %d)' % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise PostaHiba('nem érem el a GitHubot (%s)' % getattr(e, 'reason', e))

    def check(self):
        """Csak privát tárolóval dolgozunk: a feliratok nem valók nyilvános helyre."""
        if self.repo in _private_ok:
            return
        info = self._call('GET', '')
        if info is None:
            raise PostaHiba('nem találom a(z) %s tárolót (vagy a kulcs nem ehhez való)' % self.repo)
        if not info.get('private'):
            raise PostaHiba('a(z) %s tároló nyilvános, privátnak kell lennie' % self.repo)
        _private_ok.add(self.repo)

    def read(self, path):
        d = self._call('GET', '/contents/' + path)
        if not d:
            return None
        return base64.b64decode(d.get('content') or '').decode('utf-8', 'replace')

    def write(self, path, text, message, overwrite=True):
        """True, ha felkerült; False, ha már ott volt és nem írjuk felül."""
        body = {'message': message, 'content': base64.b64encode(text.encode('utf-8')).decode('ascii')}
        for attempt in range(4):
            try:
                cur = self._call('GET', '/contents/' + path)
                if cur:
                    if not overwrite:
                        return False
                    body['sha'] = cur['sha']
                self._call('PUT', '/contents/' + path, body)
                return True
            except FileExistsError:              # közben más is írt a tárolóba: újra
                time.sleep(1 + attempt)
        raise PostaHiba('nem sikerült írni a tárolóba')

    def delete(self, path, message):
        for attempt in range(4):
            try:
                cur = self._call('GET', '/contents/' + path)
                if cur:
                    self._call('DELETE', '/contents/' + path, {'message': message, 'sha': cur['sha']})
                return
            except FileExistsError:
                time.sleep(1 + attempt)

    def names(self, path):
        """Egy mappa bejegyzéseinek neve (üres lista, ha nincs ilyen mappa)."""
        d = self._call('GET', '/contents/' + path)
        return [x.get('name', '') for x in d] if isinstance(d, list) else []

    def upload_many(self, files, progress=lambda done, total: True, batch=30):
        """Sok fájl feltöltése kevés kéréssel. A „sajat” feliratot frissíti, a többit csak pótolja.
        Visszaadja a feltöltött fájlok számát; progress False értékével megszakítható."""
        self.check()
        branch = (self._call('GET', '') or {}).get('default_branch') or 'main'
        done, todo, total, tries = 0, None, 0, 0
        while todo is None or todo:
            head = self._call('GET', '/git/ref/heads/' + branch)
            if not head:
                raise PostaHiba('a tároló üres: hozz létre benne egy README fájlt')
            parent = head['object']['sha']
            tree = self._call('GET', '/git/commits/' + parent)['tree']['sha']
            if todo is None:
                have = {x['path']: x['sha'] for x in self._call('GET', '/git/trees/%s?recursive=1' % tree)['tree']}
                todo = []
                for p, text in sorted(files.items()):
                    raw = text.encode('utf-8')
                    sha = hashlib.sha1(b'blob %d\0' % len(raw) + raw).hexdigest()
                    if p not in have or (p.startswith('magyar/sajat/') and have[p] != sha):
                        todo.append(p)
                total = len(todo)
                if not todo:
                    break
            if not progress(done, total):
                break
            part = todo[:batch]
            try:
                new = self._call('POST', '/git/trees', {'base_tree': tree, 'tree': [
                    {'path': p, 'mode': '100644', 'type': 'blob', 'content': files[p]} for p in part]})
                if not new:
                    raise PostaHiba('a GitHub-kulccsal nem lehet írni a tárolóba')
                c = self._call('POST', '/git/commits', {'message': 'Meglévő feliratok (%d)' % len(part),
                                                        'tree': new['sha'], 'parents': [parent]})
                self._call('PATCH', '/git/refs/heads/' + branch, {'sha': c['sha'], 'force': False})
            except FileExistsError:                    # közben más is írt a tárolóba: friss állapotról újra
                tries += 1
                if tries > 6:
                    raise PostaHiba('nem sikerült írni a tárolóba')
                time.sleep(tries)
                continue
            tries = 0
            todo = todo[len(part):]
            done += len(part)
        progress(done, total)
        return done

    # ------------------------------------------------------------ üzenetek
    def request(self, iid, meta):
        self.check()
        self.delete('allapot/%s.json' % iid, 'új kérés')            # egy korábbi hibajelzés ne zavarjon
        self.write('keresek/%s.json' % iid, json.dumps(meta, ensure_ascii=False, indent=1),
                   'Kérés: %s' % (meta.get('title') or iid)[:60], overwrite=False)

    def fetch(self, iid, own=False):
        """('hu', szöveg) | ('src', szöveg) | ('status', dict) | (None, None)
        own: a doboz maga akarja lefordítani, ezért a leirat előbbre való a más által készített magyarnál."""
        self.check()
        if own:
            t = self.read('kesz/%s.srt' % iid)
            if t:
                return 'src', t
        t = self.read('kesz/%s.hu.srt' % iid)
        if t:
            return 'hu', t
        t = self.read('kesz/%s.srt' % iid)
        if t:
            return 'src', t
        t = self.read('allapot/%s.json' % iid)
        if t:
            try:
                return 'status', json.loads(t)
            except ValueError:
                pass
        return None, None

    def share_hungarian(self, iid, text, overwrite=False):
        self.write('kesz/%s.hu.srt' % iid, text, 'Magyar felirat', overwrite=overwrite)


# ---------------------------------------------------------------- a doboz függő kérései
def _path():
    return xbmcvfs.translatePath(STORE)


def pending():
    with _lock:
        try:
            with open(_path(), encoding='utf-8') as f:
                d = json.load(f)
        except (OSError, ValueError):
            return {}
        limit = time.time() - KEEP_DAYS * 86400
        return {k: v for k, v in d.items() if v.get('since', 0) > limit}


def _store(d):
    p = _path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(p + '.tmp', p)


def remember(iid, meta):
    with _lock:
        d = pending()
        d.setdefault(iid, {'since': time.time()}).update(meta)
        _store(d)


def forget(iid):
    with _lock:
        d = pending()
        if d.pop(iid, None) is not None:
            _store(d)
