# -*- coding: utf-8 -*-
"""Cath – katolikus portálok, a pápa, élő közvetítések és szentmisék egy helyen.

Csak hivatalos források:
  - a Vatican News / Vatican Media, az EWTN, a K-TV, a DOMRADIO, a TV2000 és a templomok saját YouTube-csatornái
    (a lejátszást a YouTube-kiegészítő végzi),
  - az EWTN Magyarország saját élő adása (katolikus.tv),
  - a rádiók saját élő hangfolyamai és a Vatikáni Rádió magyar műsorának podcastja.
Az „élő most” / „hamarosan” állapotot a csatorna /live oldala adja meg.
"""
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

ADDON = xbmcaddon.Addon()
ADDON_ID = 'plugin.video.cath'
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
YT = 'plugin.video.youtube'
# az EU-s YouTube-hozzájárulási oldal átugrása (sütik nélkül különben az jönne a /live helyett)
YT_HEADERS = {'Cookie': 'SOCS=CAI; CONSENT=YES+cb', 'Accept-Language': 'hu-HU,hu;q=0.9,en;q=0.8'}

# ---------------------------------------------------------------- csatornák
# kulcs: (név, YouTube-csatorna, leírás)
CH = {
    'vn_de': ('Vatican News – Deutsch', 'UC4ndSG692MXx_zZlIKMYsdg', 'A Vatikán hivatalos német csatornája'),
    'vn_en': ('Vatican News – English', 'UC7E-LYc1wivk33iyt5bR5zQ', 'A Vatikán hivatalos angol csatornája'),
    'vn_it': ('Vatican News – Italiano', 'UCkwbN2a1L1H6P9rcA7FhAqg', 'A Vatikán hivatalos olasz csatornája'),
    'ewtn_hu': ('EWTN Magyarország', 'UCRn003-qzC5GOQVPyJSkgnA',
                'Szentmisék, audienciák és vatikáni közvetítések magyar kommentárral'),
    'kurir': ('Magyar Kurír', 'UCTrh915M02ZriMYc9tLEwkQ', 'A Magyar Katolikus Egyház hírügynöksége'),
    'mkr': ('Magyar Katolikus Rádió – videók', 'UCgJyAWToXM6aHVic0CtIt4w', 'Beszélgetések, elmélkedések'),
    'maria': ('Mária Rádió – videók', 'UCzbWGCvDyz48Os5spvYL9sA', 'Elmélkedések, beszélgetések'),
    'ktv': ('K-TV Katholisches Fernsehen', 'UC_4Wb1n0NBwLjfLIKZzzlKQ', 'Német katolikus televízió, sok pápai közvetítéssel'),
    'ewtn_de': ('EWTN Deutschland', 'UCHPobAdzTGe7JL62kwp00mg', 'Német EWTN: szentmisék, Generalaudienz'),
    'domradio': ('DOMRADIO (Köln)', 'UCgX-WrCB5ALQOILWx-b6gUg', 'A kölni érsekség médiája, szentmisék a dómból'),
    'tv2000': ('TV2000', 'UCBlms9YpWedqqtXRoi-0WUA', 'Az olasz püspöki kar televíziója'),
    'ewtn_it': ('EWTN Italia', 'UCMVBCmXUFsMWD3XZ7B3dmkQ', 'Olasz EWTN: a pápa miséi és audienciái élőben'),
    # templomok
    'matyas': ('Mátyás-templom (Budavár)', 'UCyS60fx8wNuqRQB_pag0VoA', 'Szentmisék és roráték a Mátyás-templomból'),
    'zugliget': ('Zugligeti Szent Család', 'UCN3pbTXXC5BhKBKOjSNPzqg', 'Vasárnapi szentmisék'),
    'orszagut': ('Országúti Ferences Plébánia', 'UCppURIjOISwP9SnKDXGegIw', 'A ferencesek élő közvetítései'),
    'tihany': ('Tihanyi Bencés Apátság', 'UCiKFS02Fo96lEJvUBOcYAzw', 'Vasárnapi szentmisék Tihanyból'),
    'pannonhalma': ('Pannonhalmi Főapátság', 'UCy_PI1erbAloqeLtempKPTg', 'Szentmisék és ünnepek Pannonhalmáról'),
    'szentkut': ('Mátraverebély-Szentkút, Nemzeti Kegyhely', 'UCdzQ9yEt8D9dVK833kSzS9w', 'A kegyhely élő közvetítései'),
    'varosmajor': ('Városmajori Jézus Szíve plébánia', 'UCnf8Ve4k5PmLhjN7dZz81Og', 'Hétköznapi reggeli szentmisék'),
    'pecs': ('Pécsi székesegyház', 'UCbnGoeQ-CZ3jDe1K9K1wpGw', 'A Pécsi Egyházmegye: szentmisék a székesegyházból'),
    'kalocsa': ('Kalocsai főszékesegyház', 'UCs2u1USrDFU2cpxGR3YLQJg', 'Ünnepi érseki szentmisék'),
    'csiksomlyo': ('Csíksomlyói kegytemplom', 'UChrkbh0y4ut-mELoCTRPR_Q', 'Napi élő közvetítések Csíksomlyóról'),
    'kolozsvar': ('Kolozsvári ferencesek', 'UC4T35PmK5ZPK6p00K5J4ioQ', 'Szentmisék a kolozsvári ferences templomból'),
    # Budapest
    'ujlak': ('Újlaki Sarlós Boldogasszony plébánia (Óbuda)', 'UCNI6_xiWns_mgMGmmV-CCqQ', 'Szinte minden nap szentmise-közvetítés'),
    'felsokrisztina': ('Felső-krisztinavárosi plébánia', 'UCTI-ZM-mMPW6Otz6EhxyOJg', 'Vasárnapi szentmisék'),
    'szentimre': ('Budai Szent Imre plébánia (ciszterci)', 'UC875fZvRf9SsQPihFtqGy6w', 'Vasárnapi olvasmányok és prédikáció'),
    'pasaret': ('Pasaréti ferencesek', 'UCAKMdaKRBLKWA702_QO6ORQ', 'Ünnepi közvetítések a pasaréti templomból'),
    'jezsuita': ('Jézus Szíve jezsuita templom', 'UCxJ8LOFy9o9DjKFqhNhInDA', 'Ünnepi szentmisék, koncertek'),
    'bazilika_en': ('Szent István-bazilika – angol nyelvű mise', 'UCSrh3vZHWhc5h3GopgFuYyA', 'Hetente angol nyelvű szentmise a Bazilikából'),
    # vidék
    'szeged': ('Szegedi Dóm', 'UCu4O0jWQfgCR5XDd19nR4eA', 'Napi szentmisék és roráték a Szegedi Dómból (Szeged-Belvárosi plébánia)'),
    'miskolc': ('Miskolci görögkatolikus székesegyház', 'UC8YfPZKx5uOwY9DfNCsGNgA', 'Szent Liturgiák a miskolci székesegyházból'),
    'eger': ('Egri Főegyházmegye – Szent István Televízió', 'UC1chrQZyNM6-LTKa8MOqgtQ', 'Érseki és ünnepi szentmisék'),
    'szombathely': ('Szombathelyi székesegyház', 'UCqNDrODB-7O6cLkxrFCb_Mg', 'Vasárnapi szentmisék és roráték a székesegyházból'),
    'veszprem': ('Veszprémi Érsekség', 'UCJOEimGNd0YJ24N783lD-MQ', 'Roráték és ünnepi szentmisék Veszprémből és az egyházmegyéből'),
    'gyor': ('Győri Egyházmegye', 'UCuG68j4WUh3-kmjWM3pnRzQ', 'Ünnepi szentmisék a győri székesegyházból'),
    'mariapocs': ('Máriapócsi kegyhely', 'UCB3HyyL5gKn804viCJIX9xQ', 'A görögkatolikus nemzeti kegyhely közvetítései'),
    'mariabesnyo': ('Máriabesnyői kegyhely', 'UCbSeE53REO3pYRaIDmJ60ew', 'Búcsúk és ünnepi szentmisék'),
    'nagymaros': ('Nagymarosi plébánia', 'UC7b56OIzP9yVgMJUSxSPDVw', 'Hétköznapi és vasárnapi szentmisék'),
    'tahitotfalu': ('Szigeti plébániák (Tahitótfalu, Szigetmonostor)', 'UCHZL_r7chvHgSUwm0weRtNA', 'Vasárnapi szentmisék és roráték'),
    'kecskemet': ('Kecskeméti piarista templom', 'UC8CBi9S7XYPjpaFfoeOGSKA', 'Ünnepi közvetítések'),
    # határon túl
    'nagyvarad': ('Nagyváradi székesegyház', 'UCqWmInrLOIPzzhh1CwGgJKg', 'Élő közvetítések a nagyváradi római katolikus székesegyházból'),
    'marosvasarhely': ('Marosvásárhelyi Szent Család templom', 'UCkHSi049E-3Lc4tDJkFQOqg', 'Vasárnapi szentmisék'),
    'gyulafehervar': ('Gyulafehérvári Érsekség', 'UCibwzHnM-7XJSnAPH-T0QnQ', 'Ünnepi szentmisék a gyulafehérvári székesegyházból'),
}

POPE_CH = ['vn_it', 'vn_de', 'vn_en', 'ewtn_hu', 'ktv', 'ewtn_it', 'ewtn_de']
VATICAN_CH = ['vn_de', 'vn_en', 'vn_it']
HU_CH = ['ewtn_hu', 'kurir', 'mkr', 'maria']
FOREIGN_CH = ['ktv', 'ewtn_de', 'domradio', 'tv2000', 'ewtn_it']
CHURCH_GROUPS = [
    ('Budapest', 'bp', ['matyas', 'ujlak', 'varosmajor', 'zugliget', 'orszagut', 'pasaret', 'felsokrisztina',
                        'szentimre', 'jezsuita', 'bazilika_en']),
    ('Vidéki templomok és kegyhelyek', 'videk', ['szeged', 'pecs', 'szombathely', 'veszprem', 'eger', 'gyor', 'kalocsa',
                                                 'miskolc', 'pannonhalma', 'tihany', 'szentkut', 'mariapocs',
                                                 'mariabesnyo', 'nagymaros', 'tahitotfalu', 'kecskemet']),
    ('Határon túl', 'hatar', ['csiksomlyo', 'kolozsvar', 'nagyvarad', 'marosvasarhely', 'gyulafehervar']),
]
CHURCHES = [k for _, _, ks in CHURCH_GROUPS for k in ks]
LIVE_CH = ['vn_it', 'vn_de', 'vn_en', 'ewtn_hu', 'ewtn_it', 'ewtn_de', 'ktv', 'domradio', 'tv2000'] + CHURCHES

# templomi csatornákon csak a liturgiát mutatjuk (a Pécsi Egyházmegye pl. híradót is tesz fel)
_LIT = r'(?i)szentmise|rorát|mise\b|liturgi|vesperás|vigília|szentségimádás|búcsú|szentelés|ünnepi'
MASS_FILTER = {'pecs': r'(?i)szentmise|rorát|mise\b|liturgi|vesperás|vigília',
               'pannonhalma': r'(?i)szentmise|mise\b|vesperás|zsolozsma|liturgi|gyertyagyújtás|vigília',
               'eger': _LIT, 'veszprem': _LIT, 'gyor': _LIT, 'jezsuita': _LIT + r'|taizé'}

PAPAL = (r'(?i)\b(pope|papa|papst|pápa|leo|leone|leó)\b|papaleone|#papa|angelus|audienc|udienza|generalaudienz|'
         r'general audience|regina c(a)?eli|urbi et orbi')
POPE_SECTIONS = [
    ('Minden pápai videó', None),
    ('Angelus és Regina Caeli', r'(?i)angelus|regina c(a)?eli|úrangyala'),
    ('Általános kihallgatás', r'(?i)general audience|udienza generale|generalaudienz|audiencia|általános kihallgatás'),
    ('Szentmisék és homíliák', r'(?i)holy mass|santa messa|messa\b|heilige messe|papstmesse|szentmise|homil|omelia|predigt|vesper'),
    ('Apostoli utak', r'(?i)apostolic journey|viaggio apostolico|apostolische reise|apostoli út|journey|viaggio|reise nach'),
]
NOT_PAPAL = r'(?i)\bLIS\b|webcam|#shorts|weltnachrichten'

AUDIO = [
    ('Magyar Katolikus Rádió – élő', 'https://katolikusradio.hu:8001/live_hi.mp3', 'A Magyar Katolikus Rádió saját adása'),
    ('Mária Rádió – élő', 'https://stream.mariaradio.hu:8000/mr', 'A Mária Rádió Magyarország saját adása'),
    ('EWTN Magyarország rádió – élő', 'https://hls.iptvservice.eu/ewtn.mp3', 'A katolikus.tv élő hangja'),
    ('Vatikáni Rádió – magyar csatorna', 'https://radio.vaticannews.va/stream-hu',
     'Esténként élő magyar műsor, máskor a Vatikáni Rádió közös adása'),
    ('Vatikáni Rádió – deutsch', 'https://radio.vaticannews.va/stream-de', 'Radio Vatikan, élő'),
    ('Vatikáni Rádió – English', 'https://radio.vaticannews.va/stream-en', 'Vatican Radio, live'),
    ('Vatikáni Rádió – italiano', 'https://radio.vaticannews.va/stream-it', 'Radio Vaticana Italia, élő'),
]
VR_HU_PODCAST = 'https://www.vaticannews.va/hu/podcast/a-vatican-news-magyar-musora.podcast.xml'
EWTN_HU_LIVE = 'https://hls.iptvservice.eu/hls/ewtn-hd.m3u8'


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def add_item(label, url, plot='', icon=None, folder=True, playable=False, date=None, fanart=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON, 'fanart': fanart or icon or ''})
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot)
    if date:
        try:
            tag.setFirstAired(date)
            tag.setPremiered(date)
        except Exception:
            pass
    if playable:
        li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('Cath', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def log(msg):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), xbmc.LOGINFO)


def http(url, headers=None, timeout=15):
    h = {'User-Agent': UA}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def parallel(func, keys):
    """func(kulcs) minden kulcsra párhuzamosan; {kulcs: eredmény} (hiba esetén kimarad)."""
    out = {}
    gate = threading.Semaphore(8)                 # egyszerre legfeljebb 8 kérés (a YouTube ne fogja vissza)

    def work(k):
        with gate:
            try:
                out[k] = func(k)
            except Exception as e:
                log('%s: %r' % (k, e))
    threads = [threading.Thread(target=work, args=(k,)) for k in keys]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(40)
    return out


def yt_play_url(vid):
    return 'plugin://%s/play/?video_id=%s' % (YT, vid)


# ---------------------------------------------------------------- YouTube
NS = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015',
      'media': 'http://search.yahoo.com/mrss/'}


def channel_videos(key):
    """A csatorna legutóbbi (legfeljebb 15) videója a hivatalos RSS-ből."""
    name, cid, _ = CH[key]
    try:
        root_el = ET.fromstring(http('https://www.youtube.com/feeds/videos.xml?channel_id=' + cid).encode('utf-8'))
    except Exception as e:
        import ytpage                                  # a YouTube RSS időnként nem válaszol (503)
        xbmc.log('[plugin.video.cath] RSS nem elérhető (%r), a weboldalból olvasom' % e, xbmc.LOGWARNING)
        return [{'id': v['vid'], 'title': v['title'], 'channel': name, 'key': key, 'date': v['date'], 'ts': v['ts'],
                 'thumb': v['thumb'], 'plot': ''} for v in ytpage.videos(http, channel_id=cid)]
    out, seen = [], set()
    for e in root_el.findall('a:entry', NS):
        vid = e.findtext('yt:videoId', '', NS)
        thumb = e.find('media:group/media:thumbnail', NS)
        desc = e.findtext('media:group/media:description', '', NS) or ''
        stats = e.find('media:group/media:community/media:statistics', NS)
        if stats is not None and stats.get('views') == '0':
            continue                    # meghirdetett, még el nem kezdődött közvetítés: a „Most élő” mappába való
        title = e.findtext('a:title', '', NS)
        norm_t = re.sub(r'\W+', '', title.lower())
        if norm_t in seen:
            continue                    # ugyanaz a cím kétszer (élő adás + feltöltés)
        seen.add(norm_t)
        out.append({'id': vid, 'title': title, 'channel': name, 'key': key,
                    'date': (e.findtext('a:published', '', NS) or '')[:10],
                    'ts': e.findtext('a:published', '', NS) or '',
                    'thumb': thumb.get('url') if thumb is not None else None, 'plot': desc[:600]})
    return out


def live_status(key):
    """{'state': 'live'|'upcoming'|None, 'id', 'title', 'start'} a csatorna /live oldalából."""
    cid = CH[key][1]
    page = http('https://www.youtube.com/channel/%s/live' % cid, YT_HEADERS, timeout=12)
    m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([\w-]{11})"', page)
    if not m:
        return {'state': None}
    title = re.search(r'<meta name="title" content="([^"]*)"', page)
    title = title.group(1) if title else ''
    try:
        import html
        title = html.unescape(title)
    except Exception:
        pass
    start = re.search(r'"scheduledStartTime":"(\d+)"', page)
    start = int(start.group(1)) if start else 0
    upcoming = '"isUpcoming":true' in page and start > time.time()
    if upcoming:
        return {'state': 'upcoming', 'id': m.group(1), 'title': title, 'start': start}
    if '"isLive":true' in page or '"isLiveNow":true' in page:
        return {'state': 'live', 'id': m.group(1), 'title': title, 'start': start}
    return {'state': None}


def fmt_time(ts):
    t = time.localtime(ts)
    days = ['hétfő', 'kedd', 'szerda', 'csütörtök', 'péntek', 'szombat', 'vasárnap']
    today = time.localtime()
    if t.tm_yday == today.tm_yday and t.tm_year == today.tm_year:
        d = 'ma'
    elif (t.tm_yday - today.tm_yday) % 366 == 1:
        d = 'holnap'
    else:
        d = '%s, %d.%02d.' % (days[t.tm_wday], t.tm_mon, t.tm_mday)
    return '%s %02d:%02d' % (d, t.tm_hour, t.tm_min)


def add_video(v, prefix=''):
    label = '%s%s' % (prefix, v['title'])
    plot = '%s\n%s\n\n%s' % (v['channel'], v.get('date', ''), v.get('plot', ''))
    add_item(label, yt_play_url(v['id']), plot.strip(), v.get('thumb'), folder=False, playable=True,
             date=v.get('date'))


def add_live_entry(key, st, show_channel=True):
    name = CH[key][0]
    thumb = 'https://i.ytimg.com/vi/%s/hqdefault.jpg' % st['id']
    if st['state'] == 'live':
        label = '[COLOR red]● ÉLŐ[/COLOR]  %s%s' % (('%s: ' % name) if show_channel else '', st['title'])
        add_item(label, yt_play_url(st['id']), '%s – élő közvetítés most' % name, thumb, folder=False, playable=True)
    elif st['state'] == 'upcoming':
        label = '[COLOR orange]Hamarosan, %s[/COLOR]  %s%s' % (fmt_time(st['start']),
                                                             ('%s: ' % name) if show_channel else '', st['title'])
        add_item(label, url_for(m='upcoming', t=st['title'], s=st['start'], c=name),
                 '%s – a közvetítés %s kezdődik.' % (name, fmt_time(st['start'])), thumb, folder=False)


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Most élő és hamarosan[/B]', url_for(m='live'),
             'Ahol éppen közvetítés megy: Vatikán, EWTN, K-TV, templomok – és a következő meghirdetett adások')
    add_item('[B]A pápa[/B]', url_for(m='pope'), 'XIV. Leó pápa: Angelus, általános kihallgatás, szentmisék, utak')
    add_item('[B]Vatikán[/B]', url_for(m='list', g='vatican'), 'Vatican News és Vatican Media (német, angol, olasz)')
    add_item('[B]Magyar katolikus média[/B]', url_for(m='list', g='hu'),
             'EWTN Magyarország (élő adás is), Magyar Kurír, katolikus rádiók videói')
    add_item('[B]Német és olasz katolikus tévék[/B]', url_for(m='list', g='foreign'),
             'K-TV, EWTN Deutschland, DOMRADIO, TV2000, EWTN Italia')
    add_item('[B]Szentmisék[/B]', url_for(m='list', g='mass'), 'Magyar templomok és kegyhelyek közvetítései')
    add_item('[B]Napi evangélium és ige[/B]', url_for(m='gospel'),
             'EWTN Magyarország: Napi Ige és evangéliumi gondolatok; Vatican News: Riflessione sul Vangelo di oggi')
    add_item('[B]Rádiók[/B]', url_for(m='radio'), 'Magyar Katolikus Rádió, Mária Rádió, EWTN, Vatikáni Rádió')
    end('files')


def check_youtube():
    if has_addon(YT):
        return True
    add_item('[COLOR grey]A videókhoz a YouTube-kiegészítő kell[/COLOR]', url_for(m='need_yt'), folder=False)
    return False


def live_menu():
    check_youtube()
    prog = xbmcgui.DialogProgressBG()
    prog.create('Cath', 'Élő közvetítések keresése…')
    try:
        res = parallel(live_status, LIVE_CH)
    finally:
        prog.close()
    live = [(k, s) for k, s in res.items() if s.get('state') == 'live']
    up = sorted([(k, s) for k, s in res.items() if s.get('state') == 'upcoming'], key=lambda x: x[1]['start'])
    order = {k: i for i, k in enumerate(LIVE_CH)}
    live.sort(key=lambda x: order[x[0]])
    for k, s in live:
        add_live_entry(k, s)
    for k, s in up:
        add_live_entry(k, s)
    if not live and not up:
        add_item('[COLOR grey]Most nincs élő közvetítés és meghirdetett adás[/COLOR]', url_for(m='noop'), folder=False)
    add_item('[COLOR grey]EWTN Magyarország – a tévé élő adása (mindig megy)[/COLOR]', url_for(m='ewtn_live'),
             'A katolikus.tv hivatalos élő adása', folder=False, playable=True)
    end('videos')


def pope_menu():
    for i, (title, _) in enumerate(POPE_SECTIONS):
        add_item(title, url_for(m='pope_list', s=title))
    add_item('Vatican Media – élő adások', url_for(m='vatican_live'),
             'A Vatican Media folyamatos élő adása németül, angolul és olaszul (ha éppen megy)')
    end('files')


def pope_videos(section):
    pattern = dict(POPE_SECTIONS).get(section)
    res = parallel(channel_videos, POPE_CH)
    videos, seen = [], set()
    for k in POPE_CH:
        for v in res.get(k, []):
            t = v['title']
            if v['id'] in seen or re.search(NOT_PAPAL, t) or not re.search(PAPAL, t + ' ' + v.get('plot', '')[:200]):
                continue
            if pattern and not re.search(pattern, t):
                continue
            seen.add(v['id'])
            videos.append(v)
    videos.sort(key=lambda v: v['ts'], reverse=True)
    if not check_youtube():
        return end()
    for v in videos:
        add_video(v, '[COLOR grey]%s · %s[/COLOR]  ' % (v['date'][5:].replace('-', '.'), short(v['channel'])))
    if not videos:
        add_item('[COLOR grey]Nincs friss videó ebben a csoportban[/COLOR]', url_for(m='noop'), folder=False)
    end('videos')


def short(name):
    return {'Vatican News – Deutsch': 'VN DE', 'Vatican News – English': 'VN EN', 'Vatican News – Italiano': 'VN IT',
            'EWTN Magyarország': 'EWTN HU', 'K-TV Katholisches Fernsehen': 'K-TV', 'EWTN Italia': 'EWTN IT',
            'EWTN Deutschland': 'EWTN DE'}.get(name, name)


def vatican_live():
    check_youtube()
    res = parallel(live_status, VATICAN_CH)
    n = 0
    for k in VATICAN_CH:
        s = res.get(k) or {}
        if s.get('state'):
            add_live_entry(k, s)
            n += 1
    if not n:
        add_item('[COLOR grey]A Vatican Media most nem ad élő adást[/COLOR]', url_for(m='noop'), folder=False)
    end('videos')


GROUPS = {'vatican': VATICAN_CH, 'hu': HU_CH, 'foreign': FOREIGN_CH, 'mass': []}
GROUPS.update({g: ks for _, g, ks in CHURCH_GROUPS})


def group_list(g):
    if g == 'vatican':
        add_item('[B]Vatican Media – élő adások[/B]', url_for(m='vatican_live'), 'Német, angol, olasz élő adás')
        add_item('[B]A Vatikáni Rádió magyar műsora[/B]', url_for(m='vr_hu'),
                 'Napi magyar adás hangfelvételként (Vatican News podcast)')
    if g == 'hu':
        add_item('[B]EWTN Magyarország – élő tévéadás[/B]', url_for(m='ewtn_live'),
                 'A katolikus.tv hivatalos élő adása', folder=False, playable=True)
    if g == 'mass':
        add_item('[B]Most élő szentmisék[/B]', url_for(m='mass_live'), 'Melyik templomból megy éppen közvetítés')
        add_item('Szentmisék az EWTN Magyarországon', url_for(m='channel', k='ewtn_hu', f='mass'),
                 'Szentmise-közvetítések az EWTN Magyarország csatornáján')
        for name, gid, ks in CHURCH_GROUPS:
            add_item('%s [COLOR grey](%d)[/COLOR]' % (name, len(ks)), url_for(m='list', g=gid),
                     ', '.join(CH[k][0] for k in ks))
    for k in GROUPS[g]:
        name, _, plot = CH[k]
        add_item(name, url_for(m='channel', k=k), plot)
    end('files')


def channel_list(key, flt=''):
    if not check_youtube():
        return end()
    st = {}
    try:
        st = live_status(key)
    except Exception as e:
        log('live %s: %r' % (key, e))
    if st.get('state'):
        add_live_entry(key, st, show_channel=False)
    try:
        videos = channel_videos(key)
    except Exception as e:
        notify('%s: nem sikerült betölteni' % CH[key][0], err=True)
        log('%s: %r' % (key, e))
        return end()
    pattern = MASS_FILTER.get(key)
    if flt == 'mass':
        pattern = r'(?i)szentmise|mise\b|rorát|liturgi'
    for v in videos:
        if pattern and not re.search(pattern, v['title']):
            continue
        if st.get('id') == v['id']:
            continue
        add_video(v, '[COLOR grey]%s[/COLOR]  ' % v['date'][5:].replace('-', '.'))
    end('videos')


def mass_live():
    check_youtube()
    res = parallel(live_status, CHURCHES + ['ewtn_hu'])
    items = [(k, s) for k, s in res.items() if s.get('state')]
    items.sort(key=lambda x: (x[1]['state'] != 'live', x[1].get('start') or 0))
    for k, s in items:
        add_live_entry(k, s)
    if not items:
        add_item('[COLOR grey]Most egyik templomból sincs közvetítés[/COLOR]', url_for(m='noop'), folder=False)
    end('videos')


GOSPEL = [('ewtn_hu', r'(?i)napi ige|evangélium'), ('vn_it', r'(?i)vangelo di oggi')]


def gospel():
    if not check_youtube():
        return end()
    res = parallel(channel_videos, [k for k, _ in GOSPEL])
    for k, pat in GOSPEL:
        for v in res.get(k, []):
            if re.search(pat, v['title']):
                add_video(v, '[COLOR grey]%s · %s[/COLOR]  ' % (v['date'][5:].replace('-', '.'), short(v['channel'])))
    end('videos')


def radio_menu():
    for title, url, plot in AUDIO:
        add_item(title, url_for(m='play_audio', u=url, t=title), plot, folder=False, playable=True)
    add_item('[B]A Vatikáni Rádió magyar műsora – felvételek[/B]', url_for(m='vr_hu'), 'Napi magyar adás')
    end('files')


def vr_hu():
    root_el = ET.fromstring(http(VR_HU_PODCAST).encode('utf-8'))
    for it in root_el.iter('item'):
        enc = it.find('enclosure')
        if enc is None or not enc.get('url'):
            continue
        date = ''
        try:
            date = parsedate_to_datetime(it.findtext('pubDate') or '').strftime('%Y-%m-%d')
        except Exception:
            pass
        title = (it.findtext('title') or '').strip()
        plot = re.sub(r'<[^>]+>', '', it.findtext('description') or '').strip()
        add_item(title, url_for(m='play_audio', u=enc.get('url'), t=title), plot, folder=False, playable=True,
                 date=date)
    end('songs')


# ---------------------------------------------------------------- lejátszás
def play_audio(url, title):
    li = xbmcgui.ListItem(title, path=url + '|User-Agent=' + urllib.parse.quote(UA))
    li.setContentLookup(False)
    li.setMimeType('audio/mpeg')
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def ewtn_live():
    ia = has_addon('inputstream.adaptive')
    li = xbmcgui.ListItem('EWTN Magyarország', path=EWTN_HU_LIVE if ia else EWTN_HU_LIVE + '|User-Agent=' +
                          urllib.parse.quote(UA))
    li.setMimeType('application/vnd.apple.mpegurl')
    li.setContentLookup(False)
    if ia:
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.stream_headers', 'User-Agent=' + urllib.parse.quote(UA) +
                       '&Referer=' + urllib.parse.quote('https://katolikus.tv/'))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


# ---------------------------------------------------------------- router
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'live':
            live_menu()
        elif m == 'pope':
            pope_menu()
        elif m == 'pope_list':
            pope_videos(p.get('s', ''))
        elif m == 'vatican_live':
            vatican_live()
        elif m == 'list':
            group_list(p.get('g', 'hu'))
        elif m == 'channel':
            channel_list(p['k'], p.get('f', ''))
        elif m == 'mass_live':
            mass_live()
        elif m == 'gospel':
            gospel()
        elif m == 'radio':
            radio_menu()
        elif m == 'vr_hu':
            vr_hu()
        elif m == 'play_audio':
            play_audio(p['u'], p.get('t', ''))
        elif m == 'ewtn_live':
            ewtn_live()
        elif m == 'upcoming':
            xbmcgui.Dialog().ok('Cath', '%s\n\n%s\n\nA közvetítés %s kezdődik. Akkor a „Most élő” mappában '
                                        'már elindítható.' % (p.get('c', ''), p.get('t', ''),
                                                               fmt_time(int(p.get('s', '0') or 0))))
        elif m == 'need_yt':
            xbmcgui.Dialog().ok('Cath', 'A videók lejátszásához a YouTube-kiegészítő kell '
                                        '(Bővítmények → Telepítés tárolóból → Videó-bővítmények → YouTube).')
    except Exception as e:
        log('hiba (%s): %r' % (m, e))
        notify('Hiba: %s' % str(e)[:80], 6000, err=True)
        if m in ('play_audio', 'ewtn_live'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        else:
            end()


sys_argv, HANDLE = ['plugin://plugin.video.cath/'], -1
