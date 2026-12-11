# -*- coding: utf-8 -*-
"""RTS – a szerb közmédia (Radio-televizija Srbije).

Források:
- rts.rs: a Dnevnik 2 teljes adásai MP4-ként („Emitovano” archívum, lapozható);
- az RTS hivatalos YouTube-csatornái: lejátszási listák (műsorok, sorozatévadok), friss videók,
  élő és meghirdetett közvetítések. A lejátszás a YouTube-kiegészítővel megy.
Az RTS Planeta (élő adás, teljes archívum) regisztrációhoz és DRM-hez kötött, ezért nincs benne.
"""
import html
import json
import re
import threading
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

ADDON = xbmcaddon.Addon()
ADDON_ID = 'plugin.video.rts'
ICON = ADDON.getAddonInfo('icon')
YT = 'plugin.video.youtube'
RTS = 'https://www.rts.rs'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
YT_HEADERS = {'Cookie': 'SOCS=CAI; CONSENT=YES+cb', 'Accept-Language': 'sr-Latn,sr;q=0.9,en;q=0.5'}

# (azonosító, név, leírás)
CHANNELS = [
    ('UCF6U1KDm7BLHWBBUwsZzKtQ', 'RTS Sajt', 'Közélet, politika, hírek: Oko, Četvrtkom u 9 és 10, Takovska 10, '
                                             'Svet. Uživo, Reč na reč, Info, dokumentumfilmek'),
    ('UCwWn9-z3Wtse3SxCGnoXp3g', 'RTS TV serije', 'Az RTS saját sorozatai évadonként (Bela lađa, Ulica lipa, '
                                                  'Srećni ljudi, Radio Mileva…)'),
    ('UC7AVHSW03R-VipxbLnVXobQ', 'RTS Trezor', 'Archív műsorok a régi RTS-ből'),
    ('UCcvmTFgGMvs1BPCE5XzQ2Cw', 'RTS Zabava', 'Szórakoztató műsorok'),
    ('UCTUeQjECfpGVyX5Kr4HQAuQ', 'RTS Muzika', 'Zenei műsorok, koncertek'),
]
# rts.rs-en MP4-ként elérhető műsorok: (csatorna-útvonal, emisija-azonosító, név, leírás)
RTS_SHOWS = [('rts1', '34', 'Dnevnik 2', 'Az RTS 1 esti főhíradója, 19:30 – teljes adások az rts.rs archívumából')]

CYR = dict(zip('абвгдђежзијклљмнњопрстћуфхцчџшАБВГДЂЕЖЗИЈКЛЉМНЊОПРСТЋУФХЦЧЏШ',
               ['a', 'b', 'v', 'g', 'd', 'đ', 'e', 'ž', 'z', 'i', 'j', 'k', 'l', 'lj', 'm', 'n', 'nj', 'o', 'p',
                'r', 's', 't', 'ć', 'u', 'f', 'h', 'c', 'č', 'dž', 'š',
                'A', 'B', 'V', 'G', 'D', 'Đ', 'E', 'Ž', 'Z', 'I', 'J', 'K', 'L', 'Lj', 'M', 'N', 'Nj', 'O', 'P',
                'R', 'S', 'T', 'Ć', 'U', 'F', 'H', 'C', 'Č', 'Dž', 'Š']))
MONTHS = {'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'maj': 5, 'jun': 6, 'jul': 7, 'avg': 8, 'sep': 9,
          'okt': 10, 'nov': 11, 'dec': 12}


def latin(s):
    return ''.join(CYR.get(c, c) for c in s or '')


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('RTS', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def http(url, headers=None, timeout=20):
    h = {'User-Agent': UA}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def add_item(label, url, plot='', icon=None, folder=True, playable=False, date=None, duration=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON})
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot or '')
    if date:
        try:
            tag.setFirstAired(date)
        except Exception:
            pass
    if duration:
        try:
            tag.setDuration(int(duration))
        except Exception:
            pass
    if playable:
        li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def dur(text):
    s = 0
    for p in re.findall(r'\d+', text or ''):
        s = s * 60 + int(p)
    return s or None


# ---------------------------------------------------------------- YouTube
def yt_data(path):
    page = http('https://www.youtube.com' + path, YT_HEADERS)
    m = re.search(r'var ytInitialData = (\{.*?\});</script>', page, re.S)
    return json.loads(m.group(1)) if m else {}


def _lockups(data):
    out = []

    def walk(o):
        if isinstance(o, dict):
            lv = o.get('lockupViewModel')
            if isinstance(lv, dict) and lv.get('contentId'):
                out.append(lv)
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data)
    return out


def _title(lv):
    return (((lv.get('metadata') or {}).get('lockupMetadataViewModel') or {}).get('title') or {}).get('content', '')


UPCOMING_RX = re.compile(r'upcoming|scheduled|premiere|premijer|zakazan|ütemez|planifi|geplant', re.I)


def _video_state(lv):
    """live / upcoming / past. Ha a jelvényen időtartam van (pl. 1:05:00), biztosan visszanézhető."""
    raw = json.dumps(lv, ensure_ascii=False)
    style = re.search(r'"badgeStyle": "([A-Z_]+)"', raw)
    text = re.search(r'"thumbnailBadgeViewModel": \{[^{}]*?"text": "([^"]+)"', raw)
    text = text.group(1) if text else ''
    if re.search(r'\d+:\d\d', text):
        return 'past', re.search(r'\d+(?::\d\d)+', text).group(0)
    if style and style.group(1).endswith('_LIVE'):
        return 'live', ''
    if text and UPCOMING_RX.search(raw):
        return 'upcoming', ''
    return 'past', ''


def channel_playlists(cid):
    seen, out = set(), []
    for lv in _lockups(yt_data('/channel/%s/playlists' % cid)):
        pid = lv['contentId']
        if not pid.startswith(('PL', 'OL', 'UU')):
            continue
        title = _title(lv)
        key = re.sub(r'\W+', '', title.lower())
        if not title or key in seen:
            continue
        seen.add(key)
        raw = json.dumps(lv, ensure_ascii=False)
        count = re.search(r'"text": "(\d+) ', raw)
        out.append((pid, title, count.group(1) if count else ''))
    return out


def video_list(path):
    out, seen = [], set()
    for lv in _lockups(yt_data(path)):
        vid = lv['contentId']
        if vid in seen or len(vid) != 11:
            continue
        seen.add(vid)
        state, length = _video_state(lv)
        out.append({'vid': vid, 'title': _title(lv), 'state': state, 'length': length})
    return out


def add_video(v, who=''):
    pre = ''
    if v['state'] == 'live':
        pre = '[COLOR red]● ÉLŐ[/COLOR]  '
    elif v['state'] == 'upcoming':
        pre = '[COLOR orange]Közelgő[/COLOR]  '
    label = pre + ('[COLOR lightblue]%s[/COLOR]  ' % who if who else '') + html.unescape(v['title'])
    thumb = 'https://i.ytimg.com/vi/%s/hqdefault.jpg' % v['vid']
    add_item(label, 'plugin://%s/play/?video_id=%s' % (YT, v['vid']), v['title'], thumb,
             folder=False, playable=True, duration=dur(v['length']))


def need_yt():
    if has_addon(YT):
        return True
    add_item(grey('A lejátszáshoz telepítsd a YouTube-kiegészítőt'), url_for(m='noop'), folder=False)
    end()
    return False


def channel_menu(cid, name):
    add_item('[B]Friss videók[/B]', url_for(m='videos', c=cid, n=name), 'A csatorna legújabb feltöltései')
    add_item('[B]Élő és meghirdetett adások[/B]', url_for(m='streams', c=cid, n=name),
             'Ami most élőben megy, ami meg van hirdetve, és a korábbi közvetítések')
    try:
        pls = channel_playlists(cid)
    except Exception as e:
        log('listák %s: %r' % (cid, e), xbmc.LOGWARNING)
        pls = []
    for pid, title, count in pls:
        add_item(title + ('  ' + grey('(%s)' % count) if count else ''), url_for(m='playlist', p=pid, n=title),
                 '%s – lejátszási lista' % name)
    end('files')


def videos(cid):
    if not need_yt():
        return
    for v in video_list('/channel/%s/videos' % cid):
        add_video(v)
    end('episodes')


def streams(cid):
    if not need_yt():
        return
    rows = video_list('/channel/%s/streams' % cid)
    order = {'live': 0, 'upcoming': 1, 'past': 2}
    for v in sorted(rows, key=lambda r: order[r['state']]):
        add_video(v)
    if not rows:
        add_item(grey('Ennek a csatornának nincsenek közvetítései'), url_for(m='noop'), folder=False)
    end('episodes')


def playlist(pid):
    if not need_yt():
        return
    rows = video_list('/playlist?list=%s' % pid)
    for v in rows:
        add_video(v)
    if not rows:
        add_item(grey('A lista üres vagy nem elérhető'), url_for(m='noop'), folder=False)
    end('episodes')


def live_now():
    """Az összes RTS-csatorna élő és meghirdetett adása egy listában."""
    if not need_yt():
        return
    found = {}

    def work(cid):
        try:
            found[cid] = video_list('/channel/%s/streams' % cid)
        except Exception as e:
            log('élő %s: %r' % (cid, e), xbmc.LOGWARNING)
    threads = [threading.Thread(target=work, args=(c[0],)) for c in CHANNELS]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(20)
    n = 0
    for state in ('live', 'upcoming'):
        for cid, name, _ in CHANNELS:
            for v in found.get(cid, []):
                if v['state'] == state:
                    add_video(v, name)
                    n += 1
    if not n:
        add_item(grey('Most nincs élő vagy meghirdetett YouTube-közvetítés'), url_for(m='noop'), folder=False)
    end('episodes')


# ---------------------------------------------------------------- rts.rs (MP4)
def rts_episodes(ch, sid):
    """Az rts.rs műsoroldalán felsorolt adások letöltési (MP4) linkkel. Az RTS kb. két hétig tartja
    meg a teljes adásokat, ezért csak azok jelennek meg, amelyekhez még van videó."""
    page = http('%s/lat/tv/%s/emisija/%s/x.html?s=%s' % (RTS, ch, sid, sid))
    out, seen = [], set()
    for block in page.split('<div class="storyImage regularView">')[1:]:
        mp4 = re.search(r'href="([^"]+\.mp4)"', block)
        link = re.search(r'<h3>\s*<a href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not mp4 or not link or mp4.group(1) in seen:
            continue
        seen.add(mp4.group(1))
        title = latin(html.unescape(re.sub(r'<[^>]+>', ' ', link.group(2))).replace('\xa0', ' '))
        title = re.sub(r'\s+', ' ', title).strip()
        date = re.search(r'<span class="date">\s*([^<]+)', block)
        time_ = re.search(r'</span>\s*,(?:&nbsp;|\s)*(\d{1,2}:\d{2})', block)
        img = re.search(r'<img src="([^"]+)"', block)
        size = re.search(r'(\d+(?:\.\d+)?)\s*MB', block)
        iso = ''
        if date:
            d = re.match(r'(\d{1,2})\.\s*(\S+)\s+(\d{4})', latin(date.group(1)).strip().lower())
            if d and d.group(2)[:3] in MONTHS:
                iso = '%s-%02d-%02d' % (d.group(3), MONTHS[d.group(2)[:3]], int(d.group(1)))
        out.append({'mp4': urllib.parse.urljoin(RTS, mp4.group(1).replace('/lat/upload/', '/upload/')),
                    'title': title, 'date': iso, 'time': time_.group(1) if time_ else '',
                    'size': size.group(1) if size else '',
                    'img': urllib.parse.urljoin(RTS, img.group(1)) if img else None})
    return out


def rts_show(ch, sid, name):
    eps = rts_episodes(ch, sid)
    for e in eps:
        day = e['date'].replace('-', '.') + '.' if e['date'] else ''
        label = '%s  %s' % (grey(day + (' ' + e['time'] if e['time'] else '')), e['title'])
        plot = '%s – %s %s%s' % (name, day, e['time'], ('\n%s MB' % e['size']) if e['size'] else '')
        add_item(label, url_for(m='rts_play', v=e['mp4'], t='%s %s' % (name, day)), plot, e['img'],
                 folder=False, playable=True, date=e['date'])
    if not eps:
        add_item(grey('Most nem találok megnézhető adást'), url_for(m='noop'), folder=False)
    else:
        add_item(grey('Az RTS kb. két hétig tartja meg a teljes adásokat'), url_for(m='noop'), folder=False)
    end('episodes')


def rts_play_mp4(src, title):
    li = xbmcgui.ListItem(title, path=src + '|User-Agent=%s&Referer=%s' % (urllib.parse.quote(UA),
                                                                           urllib.parse.quote(RTS + '/')))
    li.setMimeType('video/mp4')
    li.setContentLookup(False)
    li.getVideoInfoTag().setTitle(title)
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def rts_play(path, title):
    page = http(urllib.parse.urljoin(RTS, path))
    m = re.search(r'<source src="([^"]+\.mp4)"', page) or re.search(r'href="([^"]+\.mp4)"', page)
    if not m:
        yt = re.search(r'youtube(?:-nocookie)?\.com/embed/([\w-]{11})', page)
        if yt and has_addon(YT):
            li = xbmcgui.ListItem(title, path='plugin://%s/play/?video_id=%s' % (YT, yt.group(1)))
            xbmcplugin.setResolvedUrl(HANDLE, True, li)
            return
        raise RuntimeError('ehhez az adáshoz nincs videó az rts.rs-en')
    src = urllib.parse.urljoin(RTS, m.group(1).replace('/lat/upload/', '/upload/'))
    li = xbmcgui.ListItem(title, path=src + '|User-Agent=%s&Referer=%s' % (urllib.parse.quote(UA),
                                                                           urllib.parse.quote(RTS + '/')))
    li.setMimeType('video/mp4')
    li.setContentLookup(False)
    li.getVideoInfoTag().setTitle(title)
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


# ---------------------------------------------------------------- menük
def root():
    for ch, sid, name, plot in RTS_SHOWS:
        add_item('[B]%s[/B]' % name, url_for(m='rts_show', ch=ch, s=sid, n=name), plot)
    add_item('[B]Most élő és hamarosan[/B]', url_for(m='live'),
             'Az RTS YouTube-csatornáinak élő és meghirdetett közvetítései egy listában')
    for cid, name, plot in CHANNELS:
        add_item(name, url_for(m='channel', c=cid, n=name), plot)
    end('files')


def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'channel':
            channel_menu(p['c'], p.get('n', ''))
        elif m == 'videos':
            videos(p['c'])
        elif m == 'streams':
            streams(p['c'])
        elif m == 'playlist':
            playlist(p['p'])
        elif m == 'live':
            live_now()
        elif m == 'rts_show':
            rts_show(p['ch'], p['s'], p.get('n', ''))
        elif m == 'rts_play':
            if p.get('v'):
                rts_play_mp4(p['v'], p.get('t', 'RTS'))
            else:
                rts_play(p['u'], p.get('t', 'RTS'))
        elif m == 'upcoming':
            notify('Ez az adás még nem kezdődött el')
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:90], 7000, err=True)
        if m == 'rts_play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('upcoming', 'noop'):
            end()


sys_argv, HANDLE = ['plugin://plugin.video.rts/'], -1
