# -*- coding: utf-8 -*-
"""Feliratszinkron – közös logika (forrás/cél bejárása, összevetés, másolás)."""
import re
from urllib.parse import quote

import xbmc
import xbmcaddon
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')

MISSING, PRESENT, CHANGED = 'missing', 'present', 'changed'


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def setting(key):
    return ADDON.getSetting(key)


def setting_bool(key):
    return ADDON.getSetting(key).lower() == 'true'


# ---------------------------------------------------------------- útvonalak
def _sep(base):
    return '\\' if ('\\' in base and '/' not in base) else '/'


def join(base, rel):
    """Relatív ('/'-rel tagolt) útvonal hozzáfűzése egy alap mappához."""
    if not rel:
        return base
    sep = _sep(base)
    if not base.endswith(sep):
        base += sep
    return base + rel.replace('/', sep)


def as_dir(path):
    sep = _sep(path)
    return path if path.endswith(sep) else path + sep


def rel_join(rel, name):
    return name if not rel else rel + '/' + name


def source_root():
    src = setting('source').strip()
    if not src:
        return ''
    user = setting('smb_user').strip()
    if src.startswith('smb://') and user:
        host_part = src[6:].split('/', 1)[0]
        if '@' not in host_part:
            pwd = setting('smb_pass')
            cred = quote(user, safe='') + (':' + quote(pwd, safe='') if pwd else '')
            src = 'smb://' + cred + '@' + src[6:]
    return as_dir(src)


def target_root():
    return as_dir(setting('target').strip() or '/storage/emulated/0/Feliratok/')


def safe_for_log(path):
    return re.sub(r'//[^/@]+@', '//***@', path)


# ---------------------------------------------------------------- szűrés, rendezés
def extensions():
    if not setting_bool('only_subs'):
        return None
    raw = setting('extensions') or 'srt,ass,ssa,sub,idx,vtt,smi,sup,txt'
    return {('.' + e.strip().lower().lstrip('.')) for e in raw.split(',') if e.strip()}


def wanted(name, exts):
    if name.startswith('.') or name.lower() in ('thumbs.db', 'desktop.ini'):
        return False
    if exts is None:
        return True
    dot = name.rfind('.')
    return dot > 0 and name[dot:].lower() in exts


def natural_key(text):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', text)]


# ---------------------------------------------------------------- listázás
def listdir(path):
    """(mappák, fájlok) – hibánál üres listák."""
    try:
        dirs, files = xbmcvfs.listdir(as_dir(path))
    except Exception as exc:  # noqa
        log('listdir hiba: %s (%s)' % (safe_for_log(path), exc), xbmc.LOGDEBUG)
        return [], []
    dirs = sorted((d for d in dirs if not d.startswith('.')), key=natural_key)
    return dirs, sorted(files, key=natural_key)


def walk(root, rel='', exts=None, abort=None):
    """Rekurzív bejárás: a root-hoz képest relatív fájlútvonalak listája."""
    out = []
    stack = [rel]
    while stack:
        if abort and abort():
            break
        cur = stack.pop()
        dirs, files = listdir(join(root, cur))
        out.extend(rel_join(cur, f) for f in files if wanted(f, exts))
        stack.extend(rel_join(cur, d) for d in reversed(dirs))
    return out


def size_of(path):
    try:
        return xbmcvfs.Stat(path).st_size()
    except Exception:  # noqa
        return -1


def status_of(rel, local_set=None, compare=None):
    """Egy fájl állapota: MISSING / PRESENT / CHANGED."""
    dst = join(target_root(), rel)
    exists = (rel in local_set) if local_set is not None else xbmcvfs.exists(dst)
    if not exists:
        return MISSING
    if compare is None:
        compare = setting_bool('compare_size')
    if compare:
        s_src = size_of(join(source_root(), rel))
        s_dst = size_of(dst)
        if s_src >= 0 and s_dst >= 0 and s_src != s_dst:
            return CHANGED
    return PRESENT


def plan(rel='', progress=None):
    """A rel mappa alatt letöltendő fájlok: [(rel, állapot)], és az összes fájl száma."""
    exts = extensions()
    abort = (lambda: progress.iscanceled()) if progress else None
    remote = walk(source_root(), rel, exts, abort)
    local = set(walk(target_root(), rel, None, abort))
    compare = setting_bool('compare_size')
    todo = []
    for i, r in enumerate(remote):
        if abort and abort():
            break
        if progress and i % 10 == 0:
            progress.update(int(i * 100 / max(len(remote), 1)), 'Összevetés…', r)
        st = status_of(r, local, compare)
        if st != PRESENT:
            todo.append((r, st))
    return todo, len(remote)


def counts(rel):
    """(boxon lévő, összes) – csak létezés alapján, gyors."""
    exts = extensions()
    remote = walk(source_root(), rel, exts)
    if not remote:
        return 0, 0
    local = set(walk(target_root(), rel, None))
    return sum(1 for r in remote if r in local), len(remote)


# ---------------------------------------------------------------- másolás
def ensure_parent(dst_file):
    sep = _sep(dst_file)
    parent = dst_file.rsplit(sep, 1)[0] + sep
    if not xbmcvfs.exists(parent):
        if not xbmcvfs.mkdirs(parent):
            raise IOError('Nem sikerült létrehozni a mappát: %s' % parent)


def download(rel):
    src = join(source_root(), rel)
    dst = join(target_root(), rel)
    ensure_parent(dst)
    if xbmcvfs.exists(dst):
        xbmcvfs.delete(dst)
    ok = xbmcvfs.copy(src, dst)
    if not ok:
        log('Másolási hiba: %s' % rel, xbmc.LOGERROR)
    return bool(ok)


def sync(rel='', progress=None):
    """Hiányzó (és megváltozott) fájlok letöltése. Visszaad: (új, frissített, hibás, összes)."""
    todo, total = plan(rel, progress)
    new = upd = err = 0
    for i, (r, st) in enumerate(todo):
        if progress:
            if progress.iscanceled():
                break
            progress.update(int(i * 100 / max(len(todo), 1)),
                            'Letöltés: %d / %d' % (i + 1, len(todo)), r)
        try:
            if download(r):
                if st == CHANGED:
                    upd += 1
                else:
                    new += 1
            else:
                err += 1
        except Exception as exc:  # noqa
            log('Hiba (%s): %s' % (r, exc), xbmc.LOGERROR)
            err += 1
    return new, upd, err, total


def source_ok():
    src = source_root()
    if not src:
        return False
    dirs, files = listdir(src)
    return bool(dirs or files) or xbmcvfs.exists(src)
