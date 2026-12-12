# -*- coding: utf-8 -*-
"""RTV – Vajdasági Rádió és Televízió (Újvidék).

Videótár és hangtár a media.rtv.rs API-jából (magyar, szerb, szlovák, román, ruszin, roma, horvát nyelven),
élő adás: RTV 1, RTV 2 (tévé), Rádió 1, Rádió 2 (Újvidéki Rádió, magyar), Rádió 3 (nemzetiségi).
A felvételek egyszerű MP4/MP3 fájlok, VPN nem kell.
"""
import html
import json
import re
import time
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

ADDON = xbmcaddon.Addon()
ADDON_ID = 'plugin.video.rtvvojvodina'
ICON = ADDON.getAddonInfo('icon')
BASE = 'https://media.rtv.rs'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PAGE = 20

LIVE = [('RTV 1', 'tévé, szerb nyelvű', 'http://212.200.230.50:1935/RTV/rtv1/playlist.m3u8'),
        ('RTV 2', 'tévé, nemzetiségi nyelvű – a magyar műsorokkal', 'http://212.200.230.50:1935/RTV/rtv2/playlist.m3u8'),
        ('Rádió 2 – Újvidéki Rádió', 'magyar nyelvű rádió',
         'http://212.200.230.50:1935/rns2/drugiprogram/livestream/playlist.m3u8'),
        ('Rádió 1', 'szerb nyelvű rádió', 'http://212.200.230.50:1935/rns1/prviprogram/livestream/playlist.m3u8'),
        ('Rádió 3', 'nemzetiségi nyelvű rádió', 'http://212.200.230.50:1935/rns3/treciprogram/livestream/playlist.m3u8')]
LANGS = [('sr_lat', 'Szerb nyelvű műsorok'), ('sk', 'Szlovák nyelvű műsorok'), ('ro', 'Román nyelvű műsorok'),
         ('rsn', 'Ruszin nyelvű műsorok'), ('rom', 'Roma nyelvű műsorok'), ('hr', 'Horvát nyelvű műsorok')]


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def api(path):
    req = urllib.request.Request(BASE + '/api' + path, headers={'User-Agent': UA, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))


def clean(text):
    text = re.sub(r'<br\s*/?>|</p>', '\n', text or '')
    return html.unescape(re.sub(r'<[^>]+>', '', text)).strip()


def name_of(text):
    return clean(text).strip()


def img(path):
    if not path:
        return ICON
    return path if path.startswith('http') else BASE + path


def add_item(label, url, plot='', icon=None, fanart=None, folder=True, playable=False, duration=None, date=None,
             audio=False):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON, 'fanart': fanart or icon or ''})
    tag = li.getMusicInfoTag() if audio else li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    if not audio:
        tag.setPlot(plot or '')
    if duration:
        try:
            tag.setDuration(int(duration))
        except Exception:
            pass
    if date and not audio:
        try:
            tag.setFirstAired(date)
        except Exception:
            pass
    if playable:
        li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'RTV 1, RTV 2, Újvidéki Rádió, Rádió 1, Rádió 3')
    add_item('[B]Legfrissebb magyar felvételek[/B]', url_for(m='latest', l='hu'), 'A magyar szerkesztőség legújabb adásai')
    add_item('[B]Magyar tévéműsorok (Videótár)[/B]', url_for(m='channels', l='hu', k='tv'),
             'Híradó, Napjaink, Glóbusz, Jó estét, Vajdaság, Visszapillantó…')
    add_item('[B]Újvidéki Rádió műsorai (Hangtár)[/B]', url_for(m='channels', l='hu', k='radio'),
             'PoliTér, Objektív, Közös nevezőn, Délelőtti mozaik…')
    for code, name in LANGS:
        add_item(name, url_for(m='lang', l=code, n=name), name)
    end('files')


def live():
    for name, plot, url in LIVE:
        add_item(name, url_for(m='play_live', u=url, n=name), plot, folder=False, playable=True)
    end('files')


def lang_menu(lang, name):
    add_item('Legfrissebb felvételek', url_for(m='latest', l=lang), name)
    add_item('Tévéműsorok (Videótár)', url_for(m='channels', l=lang, k='tv'), name)
    add_item('Rádióműsorok (Hangtár)', url_for(m='channels', l=lang, k='radio'), name)
    end('files')


def channels(lang, kind):
    rows = api('/%s/%s_channels' % (lang, kind)) or []
    for row in rows:
        ch = row.get('channel') or {}
        if not row.get('lastMediaId') or not ch.get('published', True):
            continue
        name = name_of(ch.get('name'))
        add_item(name, url_for(m='episodes', l=lang, id=row['lastMediaId'], n=name, a=1 if kind == 'radio' else 0),
                 clean(ch.get('description')), img(ch.get('image')), img(ch.get('poster')))
    if not rows:
        add_item(grey('Itt most nincs műsor'), url_for(m='noop'), folder=False)
    end('tvshows')


def add_media(md, show=''):
    title = name_of(md.get('title'))
    ch = md.get('channel') or {}
    audio = ((md.get('type') or {}).get('handle') == 'audio')
    date = ''
    ts = md.get('broadcastedDate') or md.get('publishDate')
    if ts:
        date = time.strftime('%Y-%m-%d', time.localtime(int(ts) / 1000))
    url = md.get('url') or ''
    if not url:
        return
    if show and title.startswith(show):
        pass
    add_item(title, url_for(m='play', u=url, n=title, a=1 if audio else 0), clean(md.get('description')),
             img(md.get('imgUrl') or ch.get('image')), img(ch.get('poster')), folder=False, playable=True,
             duration=md.get('duration'), date=date, audio=audio)


def episodes(lang, mid, show, pg):
    d = api('/%s/media/%s?page=%d&size=%d' % (lang, mid, pg, PAGE))
    if pg == 0 and d.get('media'):
        add_media(d['media'], show)
    prev = d.get('previousEpisodes') or {}
    for md in prev.get('content') or []:
        add_media(md, show)
    if prev and not prev.get('last', True):
        add_item('[B]Régebbi adások » (%d / %d)[/B]' % (pg + 2, prev.get('totalPages') or 0),
                 url_for(m='episodes', l=lang, id=mid, n=show, p=pg + 1))
    end('episodes')


def latest(lang, pg):
    d = api('/%s/all_media?page=%d&size=%d' % (lang, pg, PAGE))
    for md in d.get('content') or []:
        add_media(md)
    if not d.get('last', True):
        add_item('[B]Továbbiak »[/B]', url_for(m='latest', l=lang, p=pg + 1))
    end('episodes')


def play(url, title, audio):
    parts = urllib.parse.urlsplit(url)
    url = urllib.parse.urlunsplit(parts._replace(path=urllib.parse.quote(urllib.parse.unquote(parts.path))))
    li = xbmcgui.ListItem(title, path=url + '|User-Agent=' + urllib.parse.quote(UA))
    li.setContentLookup(False)
    li.setMimeType('audio/mpeg' if audio else 'video/mp4')
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def play_live(url, title):
    li = xbmcgui.ListItem(title, path=url)
    li.setContentLookup(False)
    li.setMimeType('application/vnd.apple.mpegurl')
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'live':
            live()
        elif m == 'lang':
            lang_menu(p['l'], p.get('n', ''))
        elif m == 'channels':
            channels(p['l'], p.get('k', 'tv'))
        elif m == 'episodes':
            episodes(p['l'], p['id'], p.get('n', ''), int(p.get('p', '0')))
        elif m == 'latest':
            latest(p['l'], int(p.get('p', '0')))
        elif m == 'play':
            play(p['u'], p.get('n', ''), p.get('a') == '1')
        elif m == 'play_live':
            play_live(p['u'], p.get('n', ''))
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        xbmcgui.Dialog().notification('RTV', 'Hiba: %s' % str(e)[:100], xbmcgui.NOTIFICATION_ERROR, 7000)
        if m in ('play', 'play_live'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m != 'noop':
            add_item('[COLOR red]Hiba: %s[/COLOR]' % str(e)[:120], url_for(m='noop'), folder=False)
            end()


sys_argv, HANDLE = ['plugin://plugin.video.rtvvojvodina/'], -1
