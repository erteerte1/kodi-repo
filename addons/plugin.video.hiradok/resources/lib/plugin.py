# -*- coding: utf-8 -*-
"""Híradók – európai híradók egy helyen.

A legutóbbi adásokat a már telepített kiegészítők (ARD, ZDF, ARTE, Rai Play, Mediaset) adják,
így azok lejátszása, felirata és a magyar fordítás ugyanúgy működik, mint ott.
Az élő hírcsatornák kizárólag a műsorszolgáltatók hivatalos adásai.
"""
import json
import re
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

ADDON = xbmcaddon.Addon()
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
ARD_GW = 'https://api.ardmediathek.de/page-gateway/pages/ard/grouping/%s?embedded=true'

ARD = 'plugin.video.ardsub'
ZDF = 'plugin.video.zdfsub'
ARTE = 'plugin.video.artesub'
RAI = 'plugin.video.raitv'
MEDIASET = 'plugin.video.videomediaset'

ADDON_NAMES = {ARD: 'ARD Mediathek + feliratok', ZDF: 'ZDF Mediathek + feliratok', ARTE: 'ARTE Mediathek + feliratok',
               RAI: 'Rai Play', MEDIASET: 'Mediaset Infinity – Piers'}

# ---------------------------------------------------------------- legutóbbi adások
# (cím, leírás, kiegészítő, paraméterek)
COUNTRIES = [
    ('Németország', [
        ('Tagesschau', 'ARD, 20:00 – a legutóbbi adások', ARD,
         {'mode': 'show', 'href': ARD_GW % 'Y3JpZDovL2Rhc2Vyc3RlLmRlL3RhZ2Vzc2NoYXU'}),
        ('tagesthemen', 'ARD, késő esti hírmagazin', ARD,
         {'mode': 'show', 'href': ARD_GW % 'Y3JpZDovL2Rhc2Vyc3RlLmRlL3RhZ2VzdGhlbWVu'}),
        ('heute journal', 'ZDF, esti hírmagazin', ZDF, {'mode': 'search', 'q': 'heute journal'}),
        ('heute 19 Uhr', 'ZDF, főműsoridős híradó', ZDF, {'mode': 'search', 'q': 'heute 19 Uhr'}),
        ('ARTE Journal', 'ARTE, német–francia európai híradó', ARTE, {'mode': 'search', 'q': 'ARTE Journal'}),
    ]),
    ('Olaszország', [
        ('Tg1, Tg2, Tg3', 'Rai – a legutóbbi kiadások', RAI, {'mode': 'tg'}),
        ('Tg5', 'Mediaset – a legutóbbi kiadások', MEDIASET, {'action': 'search_results', 'q': 'Tg5', 'mode': 'episodes'}),
        ('Rai élő csatornák (Rainews24 is)', 'Rai Play élő adások', RAI, {'mode': 'live_tv'}),
    ]),
]

# A hivatalos ORF-, cseh és horvát kiegészítőt név alapján keressük meg (azonosítójuk eltérhet):
# (ország, cím, leírás, keresett minta az azonosítóban/névben)
OFFICIAL = [
    ('Ausztria', 'ORF ON – ZIB és a többi ORF-híradó', 'A hivatalos ORF-kiegészítő (osztrák VPN kell)',
     r'orf'),
    ('Csehország', 'ČT – Události, ČT24', 'A hivatalos Česká televize-kiegészítő',
     r'ivysilani|ivysílání|ceskatelevize|česká televize|ceska televize|\bct24\b|\bčt\b'),
    ('Horvátország', 'HRT – Dnevnik', 'A hivatalos HRT-kiegészítő',
     r'hrti|\bhrt\b'),
]


def installed_video_addons():
    q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Addons.GetAddons',
         'params': {'type': 'xbmc.addon.video', 'enabled': True, 'properties': ['name']}}
    try:
        r = json.loads(xbmc.executeJSONRPC(json.dumps(q)))
        return [(a['addonid'], a.get('name', '')) for a in r.get('result', {}).get('addons', [])]
    except Exception:
        return []


def find_official(pattern):
    rx = re.compile(pattern, re.I)
    for aid, name in installed_video_addons():
        if aid == 'plugin.video.hiradok':
            continue
        if rx.search(aid) or rx.search(name):
            return aid, name
    return None, None


# ---------------------------------------------------------------- élő hírcsatornák (hivatalos adások)
LIVE = [
    ('tagesschau24', 'ARD – német hírcsatorna',
     'https://tagesschau.akamaized.net/hls/live/2020115/tagesschau/tagesschau_1/master.m3u8'),
    ('ORF 2 (ZIB 19:30-kor)', 'Csak osztrák IP-címről (VPN: Ausztria)',
     'https://orf2-247.mdn.ors.at/orf/orf2/qxa-247/manifest.m3u8'),
    ('DW English', 'Deutsche Welle – angol nyelvű',
     'https://dwamdstream102.akamaized.net/hls/live/2015525/dwstream102/master.m3u8'),
    ('France 24 English', 'angol nyelvű',
     'https://live.france24.com/hls/live/2037218/F24_EN_HI_HLS/master_5000.m3u8'),
    ('France 24 Français', 'francia nyelvű',
     'https://live.france24.com/hls/live/2037179/F24_FR_HI_HLS/master_5000.m3u8'),
    ('Euronews magyar', '', 'https://cdn-euronews.akamaized.net/live/eds/euronews-hu/25075/index.m3u8'),
    ('Euronews English', '', 'https://cdn-euronews.akamaized.net/live/eds/euronews-en/25002/index.m3u8'),
    ('Euronews Deutsch', '', 'https://cdn-euronews.akamaized.net/live/eds/euronews-de/25027/index.m3u8'),
    ('Euronews Italiano', '', 'https://cdn-euronews.akamaized.net/live/eds/euronews-it/25085/index.m3u8'),
    ('M1 (kísérleti)', 'MTVA élő adás a mediaklikk.hu lejátszójából', 'm1'),
]


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def add_dir(label, url, plot='', icon=None, folder=True, playable=False):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON})
    tag = li.getVideoInfoTag()
    tag.setPlot(plot)
    if playable:
        li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE)


def http(url, headers=None, timeout=20):
    h = {'User-Agent': UA}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


# ---------------------------------------------------------------- menük
def root():
    for i, (country, _) in enumerate(COUNTRIES):
        add_dir('[B]%s[/B] – legutóbbi híradók' % country, url_for(m='country', i=i))
    for i, (country, title, plot, pattern) in enumerate(OFFICIAL):
        aid, name = find_official(pattern)
        if aid:
            add_dir('[B]%s[/B] – %s' % (country, title), 'plugin://%s/' % aid, '%s (%s)' % (plot, name))
        else:
            add_dir('[COLOR grey]%s – %s (a hivatalos kiegészítő nincs telepítve)[/COLOR]' % (country, title),
                    url_for(m='missing_official', i=i), plot, folder=False)
    add_dir('[B]Élő hírcsatornák[/B]', url_for(m='live'), 'Hivatalos élő adások')
    end('files')


def country(i):
    _, items = COUNTRIES[int(i)]
    for title, plot, aid, params in items:
        if has_addon(aid):
            target = 'plugin://%s/?%s' % (aid, urllib.parse.urlencode(params))
            add_dir(title, target, plot)
        else:
            add_dir('[COLOR grey]%s (nincs telepítve: %s)[/COLOR]' % (title, ADDON_NAMES.get(aid, aid)),
                    url_for(m='missing', a=aid), plot, folder=False)
    end('files')


def live():
    for i, (title, plot, _) in enumerate(LIVE):
        add_dir(title, url_for(m='play_live', i=i), plot, folder=False, playable=True)
    end('videos')


def missing(aid):
    xbmcgui.Dialog().ok('Híradók', 'Ehhez a „%s” kiegészítő kell. Telepítsd a Tamás Kodi-tárolójából vagy a Kodi '
                                   'hivatalos tárolójából.' % ADDON_NAMES.get(aid, aid))


def m1_stream():
    page = http('https://player.mediaklikk.hu/playernew/player.php?video=mtv1live&noflash=yes',
                {'Referer': 'https://mediaklikk.hu/'})
    m = re.search(r'"file"\s*:\s*"([^"]+\.m3u8[^"]*)"', page)
    if not m:
        raise RuntimeError('az M1 lejátszója nem adott stream-címet')
    url = m.group(1).replace('\\/', '/')
    return 'https:' + url if url.startswith('//') else url


def play_live(i):
    title, plot, url = LIVE[int(i)]
    try:
        if url == 'm1':
            url = m1_stream()
        ia = has_addon('inputstream.adaptive')
        li = xbmcgui.ListItem(title, path=url if ia else url + '|User-Agent=' + urllib.parse.quote(UA))
        li.setMimeType('application/vnd.apple.mpegurl')
        li.setContentLookup(False)
        if ia:
            li.setProperty('inputstream', 'inputstream.adaptive')
            li.setProperty('inputstream.adaptive.stream_headers', 'User-Agent=' + urllib.parse.quote(UA))
        xbmcplugin.setResolvedUrl(HANDLE, True, li)
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] %s: %r' % (title, e), xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Híradók', '%s: %s' % (title, str(e)[:80]), xbmcgui.NOTIFICATION_ERROR, 6000)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())


# ---------------------------------------------------------------- router
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    if not m:
        root()
    elif m == 'country':
        country(p['i'])
    elif m == 'live':
        live()
    elif m == 'play_live':
        play_live(p['i'])
    elif m == 'missing':
        missing(p['a'])
    elif m == 'missing_official':
        xbmcgui.Dialog().ok('Híradók', 'Ehhez a hivatalos kiegészítőt kell telepíteni a Kodi tárolójából '
                                       '(Bővítmények → Telepítés tárolóból → Videó-bővítmények).')


sys_argv, HANDLE = ['plugin://plugin.video.hiradok/'], -1
