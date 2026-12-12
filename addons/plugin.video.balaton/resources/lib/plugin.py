# -*- coding: utf-8 -*-
"""Balaton – webkamerák, balatoni csatornák, a tó adatai és Balatonszárszó hírei; élő webkamerák országszerte.

Források (mind nyilvános, hivatalos):
  - Időkép webkamerák (idokep.hu): élő HLS-adás, ahol van, minden kamerához 24 órás gyorsított felvétel
  - a kamerák és a balatoni intézmények, helyi tévék saját YouTube-csatornái (a YouTube-kiegészítő játssza le)
  - vízállás: vizugy.hu; vízhőmérséklet és tavi viharjelzés: HungaroMet (met.hu)
  - Balatonszárszó község honlapja
"""
import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = 'plugin.video.balaton'
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
YT = 'plugin.video.youtube'
YT_HEADERS = {'Cookie': 'SOCS=CAI; CONSENT=YES+cb', 'Accept-Language': 'hu-HU,hu;q=0.9'}
IDOKEP = 'https://www.idokep.hu'
CAM = 'https://cam.idokep.hu'
SZARSZO = 'https://www.balatonszarszo.hu'

# Szárszótól kifelé haladva; ami nincs a listán, a végére kerül ábécérendben
NEAR = ['balatonszárszó', 'balatonszemes', 'balatonföldvár', 'kőröshegy', 'szántód', 'balatonlelle', 'balatonboglár',
        'zamárdi', 'tihany', 'siófok', 'fonyód', 'balatonfenyves', 'balatonmáriafürdő', 'balatonkeresztúr',
        'balatonberény', 'keszthely', 'balatonakali', 'balatonfüred', 'balatonalmádi', 'balatonfűzfő',
        'balatonkenese', 'balatonakarattya', 'balatonfőkajár']

# Időkép-címkék az országos élő listához
TAGS = [('Budapest', None), ('Balaton', 'balaton'), ('Velencei-tó', 'velencei-tó'), ('Duna', 'duna'),
        ('Dunakanyar', 'dunakanyar'), ('Tisza', 'tisza'), ('Hegytetők', 'hegytető'), ('Hegyvidék', 'hegyvidék'),
        ('Sípályák', 'sípálya'), ('Strandok', 'strand'), ('Horgásztavak', 'horgásztó'), ('Állatkertek', 'állatkert'),
        ('Vadles', 'vadles'), ('Repülőterek', 'repülőtér'), ('Éjjellátó kamerák', 'éjjellátó')]

# (név, YouTube-csatorna, leírás)
BALATON_CH = [
    ('Szárszó TV', 'UCecJ1aZw-pZUK8IWMNNMlNQ', 'Balatonszárszó helyi televíziója'),
    ('Földvárinfó', 'UChI2Q75HipqCcDceWuc__vg', 'Balatonföldvár város tájékoztató csatornája'),
    ('Balatonföldvár – testületi ülések', 'UCM9PuAupo_c0I3YdMXPomUw',
     'Balatonföldvár Város Önkormányzata: a képviselő-testület üléseinek felvételei'),
    ('Füred TV', 'UC1V3CsdsELl3uZtqmNzMvnA', 'Balatonfüred televíziója, napi híradó'),
    ('Keszthelyi Televízió', 'UCXXG_vJRlnTqbyUlJ0_Fwog', 'Keszthely és a nyugati medence hírei'),
    ('Hévízi Televízió', 'UCsRChL2NAD-LhB2cjsgVjwg', 'Hévíz és környéke'),
    ('Média Fonyód', 'UC87ZZbcH0B5_xlDdiyWLt3g', 'Fonyód: hírek, testületi ülések'),
    ('Lelle Média', 'UCgmL1JeV3RYowMZ5GXOsbTw', 'Balatonlelle hírei'),
    ('Balaton Televízió', 'UCjDXUOySIafxwdWpNvIZDUA', 'Balatoni műsorok'),
    ('Balatonszárszói Református Egyházközség', 'UCRidWBkALpsR6FyYlXDZDrg', 'Istentiszteletek Szárszóról'),
    ('Hunsail TV – vitorlázás', 'UCKojXiR-Dy-XkUYOQCm57-w', 'Balatoni vitorlásversenyek'),
    ('BAHART – balatoni hajózás', 'UCtNyxPYriuB5p6CLQEMwNyA', 'A Balatoni Hajózási Zrt. csatornája'),
    ('Balatoni Limnológiai Kutatóintézet', 'UCAdPm2Wd_w5056Pm3muawWQ', 'A tó kutatói'),
    ('Művészetek Völgye', 'UCoV3rqeXIZh58ST5BtWv5VA', 'A kapolcsi fesztivál'),
]
# YouTube-os élő kamerák
YT_CAMS_BALATON = [('M BIT – balatoni panoráma 4K', 'UCNa__aBRYMUqNVTIAaBQtsw'),
                   ('InfoCAM – Alsóörs, Veszprém', 'UC4ACOvyYXbGmK6_-D6nzqNQ')]
YT_CAMS_COUNTRY = YT_CAMS_BALATON + [
    ('Eger – Dobó tér (önkormányzat)', 'UCMvAap1Jacyg-4bqYKDlmtw'),
    ('Kékestető (bwstream)', 'UCpR6LW_G9rY5tfW32YkvuEg'),
    ('Baja – Sugovica (Bajai TV)', 'UCLLn-7eRm5fzN4X85zuAhkQ'),
    ('BitKamera – Makó, Budapest', 'UCfuMWEKA3T9mv4cJhtlsrGQ'),
    ('Salgótarján (völgyváros)', 'UCCzJy22-RnJ4mvldsnz9VeQ'),
    ('Budapesti Állatkert', 'UCzE4PjV4gHoDAsN6BXwsLQw'),
    ('Madárles – madáretetők, erdő', 'UCU31-9qcY1RDuMad67dbuhw'),
    ('BirdMania madárpark', 'UCRnIRngQHwC6z8Jc-a0P55g'),
]


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('Balaton', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def http(url, headers=None, timeout=15):
    h = {'User-Agent': UA}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def add_item(label, url, plot='', icon=None, folder=True, playable=False, date=None, watched=None, cm=None,
             fanart=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON, 'fanart': fanart or icon or ''})
    if cm:
        li.addContextMenuItems(cm)
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot)
    if date:
        try:
            tag.setFirstAired(date)
        except Exception:
            pass
    if watched is not None:
        try:
            tag.setPlaycount(1 if watched else 0)
        except Exception:
            pass
    if playable:
        li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def parallel(func, keys, timeout=20):
    out = {}

    def work(k):
        try:
            out[k] = func(k)
        except Exception as e:
            log('%s: %r' % (k, e), xbmc.LOGWARNING)
    threads = [threading.Thread(target=work, args=(k,)) for k in keys]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(timeout)
    return out


def strip_html(s):
    s = re.sub(r'(?is)<(script|style)[^>]*>.*?</\1>', ' ', s)
    s = re.sub(r'(?i)<br\s*/?>|</p>|</div>|</li>|</tr>|</h\d>', '\n', s)
    s = html.unescape(re.sub(r'<[^>]+>', ' ', s))
    lines = [re.sub(r'[ \t\xa0]+', ' ', x).strip() for x in s.split('\n')]
    return '\n'.join(x for x in lines if x)


# ---------------------------------------------------------------- állapot (megnézett, új részek)
STATE_FILE = 'special://profile/addon_data/plugin.video.balaton/state.json'
_STATE = None


def state():
    global _STATE
    if _STATE is None:
        try:
            with open(xbmcvfs.translatePath(STATE_FILE), encoding='utf-8') as f:
                _STATE = json.load(f)
        except Exception:
            _STATE = {}
        _STATE.setdefault('watched', {})
        _STATE.setdefault('seen', {})
    return _STATE


def save_state():
    st = state()
    if len(st['watched']) > 4000:
        st['watched'] = dict(sorted(st['watched'].items(), key=lambda kv: kv[1])[-3000:])
    path = xbmcvfs.translatePath(STATE_FILE)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(st, f)
    except Exception as e:
        log('state: %r' % e, xbmc.LOGWARNING)


# ---------------------------------------------------------------- Időkép
_CAM_RX = re.compile(r'<a href="/webkamera/([A-Za-z0-9_]+)" user="[^"]*">.*?<span>([^<]+)</span>', re.S)


def idokep_tag(tag):
    """[(azonosító, név)] egy Időkép-címke oldaláról."""
    page = http(IDOKEP + '/webkamera/tag/' + urllib.parse.quote(tag), timeout=15)
    out, seen = [], set()
    for cid, name in _CAM_RX.findall(page):
        if cid not in seen:
            seen.add(cid)
            out.append((cid, html.unescape(name).strip()))
    return out


def idokep_all():
    """A teljes kameralista a főoldalról (név szerinti kereséshez, pl. Budapest)."""
    page = http(IDOKEP + '/webkamera', timeout=15)
    out, seen = [], set()
    for cid, name in _CAM_RX.findall(page):
        if cid not in seen:
            seen.add(cid)
            out.append((cid, html.unescape(name).strip()))
    return out


def live_ids():
    return {cid for cid, _ in idokep_tag('élő')}


def near_key(name):
    n = name.lower()
    for i, place in enumerate(NEAR):
        if n.startswith(place):
            return (i, n)
    return (len(NEAR), n)


def add_cam(cid, name, live):
    thumb = '%s/%s/t885x502.jpg?t=%d' % (CAM, cid, int(time.time() // 300))
    cm = [('Legfrissebb kép', 'RunPlugin(%s)' % url_for(m='still', c=cid)),
          ('24 órás gyorsított felvétel', 'PlayMedia(%s)' % url_for(m='timelapse', c=cid, n=name))]
    if live:
        add_item('[COLOR red]● ÉLŐ[/COLOR]  %s' % name, url_for(m='cam_live', c=cid, n=name),
                 'Időkép webkamera – élő adás\n(Menü gomb: legfrissebb kép, 24 órás gyorsított felvétel)',
                 thumb, folder=False, playable=True, cm=cm)
    else:
        add_item('%s  %s' % (name, grey('· 24 órás gyorsított')), url_for(m='timelapse', c=cid, n=name),
                 'Időkép webkamera – az elmúlt 24 óra gyorsítva\n(Menü gomb: legfrissebb kép)',
                 thumb, folder=False, playable=True, cm=cm[:1])


def play_hls(url, title, referer=IDOKEP + '/', adaptive=False):
    # Az Időkép-adásokat (élő és gyorsított) a Kodi saját lejátszója (ffmpeg) indítja:
    # az inputstream.adaptive megakad rajtuk.
    ia = adaptive and has_addon('inputstream.adaptive')
    hdr = 'User-Agent=%s&Referer=%s' % (urllib.parse.quote(UA), urllib.parse.quote(referer))
    li = xbmcgui.ListItem(title, path=url if ia else url + '|' + hdr)
    li.setMimeType('application/vnd.apple.mpegurl')
    li.setContentLookup(False)
    if ia:
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def cam_live(cid, name):
    page = http(IDOKEP + '/webkamera/' + cid, timeout=12)
    m = re.search(r'(//cam\.idokep\.hu/live/[^\'"\s]+\.m3u8)', page)
    if not m:
        notify('%s: most nincs élő adás, a 24 órás felvételt indítom' % name)
        return play_hls('%s/timelapse/%s/24h.m3u8' % (CAM, cid), name, adaptive=False)
    play_hls('https:' + m.group(1), name, adaptive=False)


def show_still(cid):
    xbmc.executebuiltin('ShowPicture(%s/%s/t885x502.jpg?t=%d)' % (CAM, cid, int(time.time())))


# ---------------------------------------------------------------- YouTube
NS = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015',
      'media': 'http://search.yahoo.com/mrss/'}


def yt_feed(cid):
    try:
        root_el = ET.fromstring(http('https://www.youtube.com/feeds/videos.xml?channel_id=' + cid).encode('utf-8'))
    except Exception as e:
        import ytpage                                  # a YouTube RSS időnként nem válaszol (503)
        xbmc.log('[plugin.video.balaton] RSS nem elérhető (%r), a weboldalból olvasom' % e, xbmc.LOGWARNING)
        return [dict(v, plot='') for v in ytpage.videos(http, channel_id=cid)]
    out = []
    for e in root_el.findall('a:entry', NS):
        link = e.find('a:link', NS)
        if link is not None and '/shorts/' in (link.get('href') or ''):
            continue
        stats = e.find('media:group/media:community/media:statistics', NS)
        if stats is not None and stats.get('views') == '0':
            continue
        thumb = e.find('media:group/media:thumbnail', NS)
        out.append({'vid': e.findtext('yt:videoId', '', NS), 'title': e.findtext('a:title', '', NS),
                    'ts': e.findtext('a:published', '', NS) or '',
                    'thumb': thumb.get('url') if thumb is not None else None,
                    'plot': (e.findtext('media:group/media:description', '', NS) or '')[:500]})
    return out


def yt_streams(cid):
    """A csatorna „Élő” lapja: [(videó, cím, live/upcoming/past)]."""
    page = http('https://www.youtube.com/channel/%s/streams' % cid, YT_HEADERS)
    m = re.search(r'var ytInitialData = (\{.*?\});</script>', page, re.S)
    if not m:
        return []
    out, seen = [], set()

    def walk(o):
        if isinstance(o, dict):
            lv = o.get('lockupViewModel')
            if isinstance(lv, dict) and lv.get('contentId'):
                vid = lv['contentId']
                if vid not in seen:
                    seen.add(vid)
                    raw = json.dumps(lv, ensure_ascii=False)
                    title = (((lv.get('metadata') or {}).get('lockupMetadataViewModel') or {})
                             .get('title') or {}).get('content', '')
                    style = re.search(r'"badgeStyle": "([A-Z_]+)"', raw)
                    text = re.search(r'"thumbnailBadgeViewModel": \{"text": "([^"]+)"', raw)
                    text = text.group(1) if text else ''
                    if style and style.group(1).endswith('_LIVE'):
                        st = 'live'
                    elif text and not re.match(r'^\d+(:\d+)+$', text):
                        st = 'upcoming'
                    else:
                        st = 'past'
                    out.append((vid, title, st))
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(json.loads(m.group(1)))
    return out


def yt_live_list(channels):
    res = parallel(lambda c: yt_streams(c[1]), channels)
    n = 0
    for ch in channels:
        for vid, title, st in res.get(ch, []):
            if st == 'live':
                add_item('[COLOR red]● ÉLŐ[/COLOR]  %s' % title, url_for(m='play_yt', v=vid), ch[0],
                         'https://i.ytimg.com/vi/%s/hqdefault.jpg' % vid, folder=False, playable=True)
                n += 1
    return n


def play_yt(vid):
    st = state()
    st['watched'][vid] = int(time.time())
    save_state()
    xbmcplugin.setResolvedUrl(HANDLE, True, xbmcgui.ListItem(path='plugin://%s/play/?video_id=%s' % (YT, vid)))


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Balaton most[/B]', url_for(m='now'), 'Vízállás, vízhőmérséklet, viharjelzés', folder=False)
    add_item('[B]Balatoni webkamerák[/B]', url_for(m='bcams'),
             'Időkép-kamerák Szárszótól kifelé haladva: élő adás vagy 24 órás gyorsított felvétel')
    add_item('[B]Balatoni csatornák[/B]', url_for(m='channels'),
             'Helyi tévék, hajózás, vitorlázás, kutatóintézet, fesztiválok')
    add_item('[B]Balatonszárszó – hírek és programok[/B]', url_for(m='szarszo'), 'A község honlapjáról')
    add_item('[B]Élő webkamerák országszerte[/B]', url_for(m='country'),
             'Az Időkép élő kamerái tájegységenként, és a YouTube-os élő kamerák')
    end('files')


# a Balaton-címke mellé: közeli, nem parti kamerák
EXTRA_CAMS = [('koroshegy', 'Kőröshegy, Völgyhíd')]


def balaton_cams():
    try:
        cams = idokep_tag('balaton')
        have = {c for c, _ in cams}
        cams += [c for c in EXTRA_CAMS if c[0] not in have]
        live = live_ids()
    except Exception as e:
        notify('Időkép: %s' % str(e)[:60], err=True)
        return end()
    for cid, name in sorted(cams, key=lambda c: near_key(c[1])):
        add_cam(cid, name, cid in live)
    if has_addon(YT):
        yt_live_list(YT_CAMS_BALATON)
    end('videos')


def country_menu():
    add_item('[B]Minden élő Időkép-kamera[/B]', url_for(m='ctag', t='*'), 'Az Időkép összes élő webkamerája')
    for label, _ in TAGS:
        add_item(label, url_for(m='ctag', t=label))
    add_item('[B]YouTube-os élő kamerák[/B]', url_for(m='ytcams'),
             'Eger, Kékestető, Baja, Makó, Salgótarján, Budapesti Állatkert, madáretetők, Balaton')
    end('files')


def country_tag(label):
    try:
        live = idokep_tag('élő')
    except Exception as e:
        notify('Időkép: %s' % str(e)[:60], err=True)
        return end()
    live_set = {c for c, _ in live}
    if label == '*':
        cams = live
    elif label == 'Budapest':
        cams = [c for c in live if re.match(r'(?i)(budapest|bp\b|bp[ -])', c[1])]
    else:
        tag = dict(TAGS).get(label)
        try:
            cams = [c for c in idokep_tag(tag) if c[0] in live_set]
        except Exception as e:
            notify('Időkép: %s' % str(e)[:60], err=True)
            return end()
    for cid, name in sorted(cams, key=lambda c: c[1].lower()):
        add_cam(cid, name, True)
    if not cams:
        add_item(grey('Ebben a csoportban most nincs élő kamera'), url_for(m='noop'), folder=False)
    end('videos')


def yt_cams():
    if not has_addon(YT):
        add_item(grey('Ehhez a YouTube-kiegészítő kell'), url_for(m='noop'), folder=False)
        return end()
    if not yt_live_list(YT_CAMS_COUNTRY):
        add_item(grey('Most egyik YouTube-kamera sem ad élő képet'), url_for(m='noop'), folder=False)
    end('videos')


def channels_menu():
    st = state()
    counts = {}
    if has_addon(YT):
        def cnt(ch):
            since = st['seen'].get(ch[1])
            if not since:
                return 0
            return sum(1 for v in yt_feed(ch[1]) if v['ts'] > since and v['vid'] not in st['watched'])
        counts = parallel(cnt, BALATON_CH, 12)
    for ch in BALATON_CH:
        label = ch[0]
        if counts.get(ch):
            label += '  [COLOR yellow](%d új)[/COLOR]' % counts[ch]
        add_item(label, url_for(m='channel', c=ch[1], n=ch[0]), ch[2])
    end('files')


def channel(cid, name):
    if not has_addon(YT):
        add_item(grey('Ehhez a YouTube-kiegészítő kell'), url_for(m='noop'), folder=False)
        return end()
    st = state()
    since = st['seen'].get(cid)
    try:
        for vid, title, s in yt_streams(cid):
            if s == 'live':
                add_item('[COLOR red]● ÉLŐ[/COLOR]  %s' % title, url_for(m='play_yt', v=vid), name,
                         'https://i.ytimg.com/vi/%s/hqdefault.jpg' % vid, folder=False, playable=True)
    except Exception as e:
        log('streams %s: %r' % (cid, e), xbmc.LOGWARNING)
    try:
        videos = yt_feed(cid)
    except Exception as e:
        notify('%s: nem sikerült betölteni' % name, err=True)
        log('%s: %r' % (cid, e), xbmc.LOGERROR)
        return end()
    for v in videos:
        watched = v['vid'] in st['watched']
        label = '%s  %s' % (grey(v['ts'][5:10].replace('-', '.')), v['title'])
        if watched:
            label = grey(v['title'])
            cm = [('Megjelölés nem nézettként', 'RunPlugin(%s)' % url_for(m='watched', v=v['vid'], on='0'))]
        else:
            cm = [('Megjelölés megnézettként', 'RunPlugin(%s)' % url_for(m='watched', v=v['vid'], on='1'))]
            if since and v['ts'] > since:
                label = '[COLOR yellow]ÚJ[/COLOR]  ' + label
        add_item(label, url_for(m='play_yt', v=v['vid']), '%s\n\n%s' % (name, v['plot']), v['thumb'],
                 folder=False, playable=True, date=v['ts'][:10], watched=watched, cm=cm)
    st['seen'][cid] = time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime())
    save_state()
    end('episodes')


def set_watched(vid, on):
    st = state()
    if on:
        st['watched'][vid] = int(time.time())
    else:
        st['watched'].pop(vid, None)
    save_state()
    xbmc.executebuiltin('Container.Refresh')


# ---------------------------------------------------------------- Balaton most
def water_levels():
    page = http('https://www.vizugy.hu/', timeout=20)
    rows = []
    for tr in re.split(r'(?i)<tr\b', page):
        cells = [strip_html(c).replace('\n', ' ') for c in re.findall(r'(?is)<td[^>]*>(.*?)</td>', tr)]
        if len(cells) >= 5 and cells[1] == 'Balaton':
            rows.append('%s: %s cm  (%s)' % (cells[0], cells[4], cells[3]))
    return rows


def met_text(url, keep):
    text = strip_html(http(url, timeout=15))
    lines = [x for x in text.split('\n') if re.search(keep, x)]
    return lines


def balaton_now():
    parts = []
    res = parallel(lambda k: {
        'level': water_levels,
        'temp': lambda: met_text('https://www.met.hu/idojaras/aktualis_idojaras/vizhomerseklet/main.php',
                                 r'(?i)balaton|siófok|keszthely|füred|tihany|szemes|fonyód|°C|április'),
        'storm': lambda: met_text('https://www.met.hu/idojaras/tavaink/balaton/viharjelzes/main.php?frm=1',
                                  r'(?i)fok|viharjelz|medenc|április'),
    }[k](), ['level', 'temp', 'storm'])
    parts.append('[B]Vízállás[/B] (vizugy.hu)')
    parts += res.get('level') or ['nem sikerült lekérni']
    parts.append('')
    parts.append('[B]Vízhőmérséklet[/B] (HungaroMet)')
    parts += (res.get('temp') or ['nem sikerült lekérni'])[:12]
    parts.append('')
    parts.append('[B]Tavi viharjelzés[/B] (HungaroMet)')
    parts += (res.get('storm') or ['nem sikerült lekérni'])[:12]
    parts.append('')
    parts.append('A viharjelzés április 1. és október 31., a vízhőmérséklet-közlés április 1. és november 30. '
                 'között működik.')
    xbmcgui.Dialog().textviewer('Balaton most – %s' % time.strftime('%Y.%m.%d. %H:%M'), '\n'.join(parts))


# ---------------------------------------------------------------- Balatonszárszó
def article_content(url):
    """(szöveg, [kép-URL]) egy szárszói bejegyzésből."""
    page = http(url, timeout=15)
    i = page.find('itemprop="articleBody"')
    chunk = page[i:] if i >= 0 else page
    chunk = re.split(r'(?i)<footer|<ul class="pager|class="pagenav', chunk)[0]
    chunk = chunk.split('>', 1)[-1]
    text = strip_html(chunk)
    text = '\n'.join(x for x in text.split('\n') if len(x) > 2)[:4000]
    imgs = []
    for src in re.findall(r'<img[^>]+src="([^"]+)"', chunk):
        if re.search(r'(?i)\.(jpe?g|png)$', src.split('?')[0]) and not re.search(r'(?i)logo|icon|banner|kozadat', src):
            full = urllib.parse.urljoin(SZARSZO + '/', html.unescape(src)).replace(' ', '%20')
            if full not in imgs:
                imgs.append(full)
    return text, imgs


def szarszo_articles():
    page = http(SZARSZO + '/', timeout=15)
    out, seen = [], set()
    for href, title in re.findall(r'<a[^>]+href="([^"]*component/content/article/[^"]+)"[^>]*>(.*?)</a>', page, re.S):
        title = strip_html(title).replace('\n', ' ').strip()
        if len(title) < 4 or href in seen:
            continue
        seen.add(href)
        out.append((urllib.parse.urljoin(SZARSZO + '/', html.unescape(href)), title))
    return out


SLIDES = 'special://temp/balaton_plakatok/'


def fetch_slides(urls):
    """A képeket egy ideiglenes mappába tölti (sorszámozva), hogy a Kodi képnézője lapozni tudjon köztük."""
    folder = xbmcvfs.translatePath(SLIDES)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            os.remove(os.path.join(folder, f))
        except Exception:
            pass
    prog = xbmcgui.DialogProgress()
    prog.create('Balaton', 'Plakátok letöltése…')
    files = []
    try:
        for n, u in enumerate(urls, 1):
            if prog.iscanceled():
                break
            prog.update(int(100 * n / max(1, len(urls))), 'Plakátok letöltése: %d / %d' % (n, len(urls)))
            ext = os.path.splitext(u.split('?')[0])[1].lower() or '.jpg'
            path = os.path.join(folder, '%03d%s' % (n, ext))
            try:
                req = urllib.request.Request(u, headers={'User-Agent': UA})
                with urllib.request.urlopen(req, timeout=20) as r, open(path, 'wb') as f:
                    f.write(r.read())
                files.append(path)
            except Exception as e:
                log('kép %s: %r' % (u, e), xbmc.LOGWARNING)
    finally:
        prog.close()
    return folder, files


def show_slides(urls, auto):
    if not urls:
        notify('Nincs plakát')
        return
    folder, files = fetch_slides(urls)
    if not files:
        notify('A plakátokat nem sikerült letölteni', err=True)
        return
    if auto:
        xbmc.executebuiltin('SlideShow(%s)' % folder)          # magától lapoz; OK/szóköz: megállítás
    else:
        xbmc.executebuiltin('ShowPicture(%s)' % files[0])     # jobb–bal nyíllal lapozható


def all_poster_urls():
    arts = szarszo_articles()
    res = parallel(lambda a: article_content(a[0])[1], arts, 25)
    urls = []
    for a in arts:
        for u in res.get(a, []):
            if u not in urls:
                urls.append(u)
    return urls


def szarszo():
    add_item('[B]Összes plakát – diavetítés[/B]', url_for(m='slides', a='1'),
             'Minden bejegyzés plakátja egymás után, magától lapozva', folder=False)
    add_item('[B]Összes plakát – lapozás jobb–bal nyíllal[/B]', url_for(m='slides', a='0'),
             'Minden bejegyzés plakátja, a nyilakkal lapozható', folder=False)
    for url, title in szarszo_articles():
        add_item(title, url_for(m='article', u=url, t=title))
    end('files')


def article(url, title):
    text, imgs = article_content(url)
    if imgs:
        add_item('[B]Plakátok – diavetítés[/B] (%d)' % len(imgs), url_for(m='slides', u=url, a='1'),
                 'Egymás után, magától lapozva', folder=False)
        add_item('[B]Plakátok – lapozás jobb–bal nyíllal[/B]', url_for(m='slides', u=url, a='0'),
                 'A nyilakkal lapozható', folder=False)
    if text.strip():
        add_item('Szöveg', url_for(m='text', t=title, x=text[:3500]), text[:300], folder=False)
    for i, src in enumerate(imgs[:20], 1):
        add_item('Kép %d' % i, url_for(m='pic', u=src), '', src, folder=False)
    if not text.strip() and not imgs:
        add_item(grey('Ehhez a bejegyzéshez nincs szöveg vagy kép'), url_for(m='noop'), folder=False)
    end('files')


# ---------------------------------------------------------------- router
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'now':
            balaton_now()
        elif m == 'bcams':
            balaton_cams()
        elif m == 'country':
            country_menu()
        elif m == 'ctag':
            country_tag(p.get('t', '*'))
        elif m == 'ytcams':
            yt_cams()
        elif m == 'channels':
            channels_menu()
        elif m == 'channel':
            channel(p['c'], p.get('n', ''))
        elif m == 'szarszo':
            szarszo()
        elif m == 'article':
            article(p['u'], p.get('t', ''))
        elif m == 'slides':
            urls = article_content(p['u'])[1] if p.get('u') else all_poster_urls()
            show_slides(urls, p.get('a') == '1')
        elif m == 'text':
            xbmcgui.Dialog().textviewer(p.get('t', ''), p.get('x', ''))
        elif m == 'pic':
            xbmc.executebuiltin('ShowPicture(%s)' % p['u'])
        elif m == 'cam_live':
            cam_live(p['c'], p.get('n', ''))
        elif m == 'timelapse':
            play_hls('%s/timelapse/%s/24h.m3u8' % (CAM, p['c']), p.get('n', ''), adaptive=False)
        elif m == 'still':
            show_still(p['c'])
        elif m == 'play_yt':
            play_yt(p['v'])
        elif m == 'watched':
            set_watched(p['v'], p.get('on') == '1')
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:80], 6000, err=True)
        if m in ('cam_live', 'timelapse', 'play_yt'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('now', 'text', 'pic', 'still', 'watched', 'slides'):
            end()


sys_argv, HANDLE = ['plugin://plugin.video.balaton/'], -1
