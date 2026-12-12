# -*- coding: utf-8 -*-
"""Pótlás a YouTube RSS helyett (amikor az HTTP 503/404 hibát ad): a csatorna „Videók” lapjának vagy egy
lejátszási lista oldalának ytInitialData-jából olvassa ki a videókat."""
import json
import re
import time

YT_HEADERS = {'Cookie': 'SOCS=CAI; CONSENT=YES+cb', 'Accept-Language': 'hu-HU,hu;q=0.9,en;q=0.8'}
REL_RX = [(re.compile(r'(\d+)\s*(?:second|másodperc)', re.I), 1),
          (re.compile(r'(\d+)\s*(?:minute|perc)', re.I), 60),
          (re.compile(r'(\d+)\s*(?:hour|órá|óra)', re.I), 3600),
          (re.compile(r'(\d+)\s*(?:day|nap)', re.I), 86400),
          (re.compile(r'(\d+)\s*(?:week|hét|het)', re.I), 7 * 86400),
          (re.compile(r'(\d+)\s*(?:month|hónap)', re.I), 30 * 86400),
          (re.compile(r'(\d+)\s*(?:year|év)', re.I), 365 * 86400)]


def rel_ts(text):
    for rx, mult in REL_RX:
        m = rx.search(text or '')
        if m:
            return time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(time.time() - int(m.group(1)) * mult))
    return ''


def _dur(text):
    s = 0
    for p in re.findall(r'\d+', text or ''):
        s = s * 60 + int(p)
    return s or None


def videos(http, channel_id=None, playlist_id=None):
    """[{'vid', 'title', 'ts', 'date', 'duration', 'thumb'}] – csak a visszanézhető videók (élő/meghirdetett nélkül)."""
    path = '/channel/%s/videos' % channel_id if channel_id else '/playlist?list=%s' % playlist_id
    page = http('https://www.youtube.com' + path, YT_HEADERS)
    m = re.search(r'var ytInitialData = (\{.*?\});</script>', page, re.S)
    if not m:
        raise RuntimeError('a YouTube most nem elérhető')
    lockups = []

    def walk(o):
        if isinstance(o, dict):
            lv = o.get('lockupViewModel')
            if isinstance(lv, dict) and lv.get('contentId'):
                lockups.append(lv)
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(json.loads(m.group(1)))
    out, seen = [], set()
    for lv in lockups:
        vid = lv['contentId']
        if len(vid) != 11 or vid in seen:
            continue
        seen.add(vid)
        raw = json.dumps(lv, ensure_ascii=False)
        if '/shorts/' in raw:
            continue
        title = (((lv.get('metadata') or {}).get('lockupMetadataViewModel') or {}).get('title') or {}).get('content', '')
        meta = ' | '.join(' | '.join(re.findall(r'"content": "([^"]+)"', p))
                          for p in re.findall(r'"metadataParts": \[(.*?)\]', raw))
        badge = re.search(r'"thumbnailBadgeViewModel": \{[^{}]*?"text": "([^"]+)"', raw)
        badge = badge.group(1) if badge else ''
        if not re.search(r'\d+:\d\d', badge):
            continue
        ts = rel_ts(meta)
        out.append({'vid': vid, 'title': title, 'ts': ts, 'date': ts[:10], 'duration': _dur(badge),
                    'thumb': 'https://i.ytimg.com/vi/%s/hqdefault.jpg' % vid})
    return out
