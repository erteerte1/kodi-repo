# -*- coding: utf-8 -*-
"""Viewing state across sources (resume point, watched) and followed series."""
import time
from catalog import clean_title, row_year, read_json, write_json

STATE_FILE = 'watch_state.json'
WATCHLIST_FILE = 'watchlist.json'
SEEN_FILE = 'watchlist_seen.json'
NEW_FILE = 'new_episodes.json'
STATE_MAX = 1500


def group_id(row):
    """Same film from any source -> same id (TMDb id when known)."""
    m = row.get('tmdb') or {}
    if row.get('kind') == 'episode' and row.get('season', -1) >= 0 and row.get('episode', -1) >= 0:
        show = clean_title(m.get('title') or row.get('showtitle') or '')
        return 'ep:%s|%d|%d' % (show, row['season'], row['episode'])
    if m.get('id'):
        return 'tmdb:%s:%s' % (m.get('type'), m['id'])
    return 'title:%s|%s' % (clean_title(row.get('title', '')), row_year(row))


def load_state(profile):
    s = read_json(profile, STATE_FILE, {})
    return s if isinstance(s, dict) else {}


def save_state(profile, state):
    if len(state) > STATE_MAX:
        state = dict(sorted(state.items(), key=lambda kv: kv[1].get('t', 0))[-STATE_MAX:])
    write_json(profile, STATE_FILE, state)


def record(profile, info, position, total, ended=False):
    """Store progress of a playback started through the collector."""
    gid = info.get('gid')
    if not gid:
        return
    state = load_state(profile)
    e = state.get(gid, {})
    e.update({k: info.get(k) for k in ('title', 'year', 'thumb', 'fanart', 'path', 'source', 'source_name', 'kind', 'showtitle', 'season', 'episode', 'row') if info.get(k) is not None})
    e['t'] = time.time()
    if total and total > 0:
        e['total'] = int(total)
    done = ended or (total and position / float(total) >= 0.9)
    if done:
        e['watched'] = True; e['pos'] = 0
    elif position >= 60:
        e['pos'] = int(position)
    state[gid] = e
    save_state(profile, state)


def set_watched(profile, gid, watched, info=None):
    state = load_state(profile)
    e = state.get(gid, dict(info or {}))
    e['watched'] = bool(watched); e['pos'] = 0; e['t'] = time.time()
    state[gid] = e
    save_state(profile, state)


def in_progress(profile):
    rows = [(gid, e) for gid, e in load_state(profile).items() if e.get('pos', 0) > 0 and not e.get('watched') and e.get('path')]
    return sorted(rows, key=lambda kv: -kv[1].get('t', 0))


def watched_ids(profile):
    return {gid for gid, e in load_state(profile).items() if e.get('watched')}


# ---- followed series -------------------------------------------------------

def watchlist(profile):
    w = read_json(profile, WATCHLIST_FILE, {})
    return w if isinstance(w, dict) else {}


def follow(profile, title, tmdb_id=None):
    w = watchlist(profile)
    key = clean_title(title)
    if not key:
        return False
    w[key] = {'title': title, 'tmdb': tmdb_id, 'added': time.time(), 'baseline': False}
    write_json(profile, WATCHLIST_FILE, w)
    return True


def unfollow(profile, key):
    w = watchlist(profile); w.pop(key, None); write_json(profile, WATCHLIST_FILE, w)
    seen = read_json(profile, SEEN_FILE, {}); seen.pop(key, None); write_json(profile, SEEN_FILE, seen)
    new = [n for n in new_episodes(profile) if n.get('watch') != key]; write_json(profile, NEW_FILE, new)


def new_episodes(profile):
    n = read_json(profile, NEW_FILE, [])
    return n if isinstance(n, list) else []


def clear_new(profile):
    write_json(profile, NEW_FILE, [])


def match_watch(row, wl):
    """Which followed series a collected row belongs to (by show title or TMDb id)."""
    m = row.get('tmdb') or {}
    names = {clean_title(row.get('showtitle') or ''), clean_title(m.get('title') or ''), clean_title(m.get('original') or '')}
    if row.get('kind') not in ('episode', 'season'):
        names.add(clean_title(row.get('title') or ''))
    names.discard('')
    for key, e in wl.items():
        if e.get('tmdb') and m.get('type') == 'tv' and m.get('id') == e['tmdb']:
            return key
        if key in names or any(n.startswith(key + ' ') for n in names):
            return key
    return None


def check_new(profile, rows):
    """Compare collected rows with followed series. Returns newly appeared rows.

    The first check after following a series only records what is already
    there, so following an old series does not flood the notifications.
    """
    wl = watchlist(profile)
    if not wl:
        return []
    seen = read_json(profile, SEEN_FILE, {})
    new = new_episodes(profile)
    fresh = []
    touched = set()
    for r in rows:
        key = match_watch(r, wl)
        if not key:
            continue
        rid = r['source'] + '|' + r['path']
        s = seen.setdefault(key, [])
        if rid in s:
            continue
        s.append(rid); touched.add(key)
        if wl[key].get('baseline'):
            item = dict(r); item['watch'] = key; item['found'] = time.time()
            new.insert(0, item); fresh.append(item)
    for key in wl:
        if not wl[key].get('baseline'):
            wl[key]['baseline'] = True
    for key in seen:
        seen[key] = seen[key][-400:]
    write_json(profile, SEEN_FILE, seen)
    write_json(profile, WATCHLIST_FILE, wl)
    write_json(profile, NEW_FILE, new[:150])
    return fresh
