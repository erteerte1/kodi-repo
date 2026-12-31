# -*- coding: utf-8 -*-
"""ERTFLIX – a görög közmédia (ERT) műsortára (Nagra „OpenTV” rendszer, 2026).

Belépés: ias/v2/anonymoustoken – vendégként, fiók nélkül, de csak görög IP-címről (külföldről a szerver elutasítja).
Katalógus: contentdelivery/v1 (menük „sávjai” és a keresés) és metadata/delivery (sorozat → évad → rész).
A menükben a sorozatokat egy „<azonosító>_E0” álrész képviseli; a valódi részek az évadhoz tartoznak.
Lejátszás: DASH a Broadpeak CDN-ről. A legtöbb műsor nem védett; ami igen, ahhoz az urlbuilder ad engedélyt,
azt a Nagra Widevine-kiszolgálója az „nv-authorizations” fejlécben várja.
Felirat: külön (görög, angol) sáv csak a görög műsorok egy részénél van; a HLS-változat WebVTT-darabjaiból
rakjuk össze. A külföldi műsorokon a görög felirat a képbe van égetve: ezeknél a szolgáltatás a PC-s leírást ajánlja.
"""
import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

# ---- Magyar felirat előfordítás: „mfprefetch=1” esetén nincs lejátszás, a rész feliratát csak
# bejelentjük (magyarfelirat.prefetch), így a fordító a következő részt előre lefordíthatja.
import sys as _mf_sys
PREFETCH = len(_mf_sys.argv) > 2 and 'mfprefetch=1' in str(_mf_sys.argv[2])
if PREFETCH:
    _MF_Window = xbmcgui.Window

    class _MFWindow(object):
        def __init__(self, *a):
            self._w = _MF_Window(*a)

        def __getattr__(self, n):
            return getattr(self._w, n)

        @staticmethod
        def _k(k):
            return 'magyarfelirat.prefetch' if k == 'magyarfelirat.source' else k

        def setProperty(self, k, v):
            return self._w.setProperty(self._k(k), v)

        def clearProperty(self, k):
            return self._w.clearProperty(self._k(k))

        def getProperty(self, k):
            return self._w.getProperty(self._k(k))

    xbmcgui.Window = _MFWindow

    def _mf_resolved(*a, **k):
        raise SystemExit(0)            # lejátszás nélkül kilépünk, a most futó műsorhoz nem nyúlunk
    xbmcplugin.setResolvedUrl = _mf_resolved
# ----

ADDON = xbmcaddon.Addon()
ADDON_ID = 'plugin.video.ertflixhu'
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = PROFILE + 'felirat/'

SITE = 'https://www.ertflix.gr'
API = 'https://api.ertflix.opentv.com'
IMG = 'https://imageservice.ertflix.opentv.com/images/v1/image/'
LICENSE = 'https://ertp8gz3.anycast.nagra.com/ERTP8GZ3/wvls/contentlicenseservice/v1/licenses'
WIDEVINE = 'edef8ba9-79d6-4ace-a3c8-27dcd51d21ed'
LANG = 'en_GB'                              # a címek és leírások angolul: a feliratkeresők is ezt ismerik
TOKEN_AGE = 12 * 3600
PAGE = 40
EPISODES = 200
LANG_HU = {'en': 'angol', 'el': 'görög'}

SECTIONS = {'home': 'Home Guest', 'series': 'Series Guest', 'movies': 'Movies Guest', 'docs': 'Documentaries Guest',
            'shows': 'ShowsGuest', 'news': 'News Guest', 'sports': 'Sports Guest', 'kids': 'KidsGuest'}
# szakasz -> a teljes, betűrendes lista kategóriája
ALL = {'series': ('Series', 'Az összes sorozat betűrendben'), 'docs': ('Documentaries', 'Az összes dokumentumműsor betűrendben'),
       'shows': ('Shows', 'Az összes műsor betűrendben'), 'kids': ('Kids', 'Az összes gyerekműsor betűrendben')}
ROW_HU = {'Greek Series': 'Görög sorozatok', 'Foreign Series': 'Külföldi sorozatok', 'Movies': 'Filmek', 'All Movies': 'Minden film',
          'Catch-Up Series': 'A tévében most futó sorozatok', 'Favorite Series from Past': 'Régi kedvencek', 'Top of the Week': 'A hét legnézettebbjei',
          'Just Arrived': 'Most érkezett', 'Last Chance': 'Hamarosan lekerül', 'Action': 'Akció', 'Comedies': 'Vígjátékok',
          'Thriller': 'Thrillerek', 'Drama': 'Drámák', 'Romance': 'Romantikus', 'Biographies': 'Életrajzi filmek', 'Arthouse': 'Művészfilmek',
          'Greek Cinema': 'Görög filmek', 'Short Stories': 'Rövidfilmek', 'For Kids': 'Gyerekeknek', 'Travel': 'Utazás',
          'Accessibility': 'Akadálymentes (felirattal)', 'Classic Kids Series': 'Klasszikus gyereksorozatok',
          'Recommended by Ertflix': 'Az ERTFLIX ajánlata', 'Archive Specials': 'Az archívumból', 'ΕRT Music Ensembles': 'Az ERT zenekarai',
          'Greek Documentaries': 'Görög dokumentumfilmek', 'Greek History': 'Görög történelem', 'World History': 'Világtörténelem',
          'Nature-Environment': 'Természet, környezet', 'Welfare': 'Egészség, életmód', 'Human Science': 'Embertudomány',
          'Sport Documentaries': 'Sportfilmek', 'Entertainment': 'Szórakoztató műsorok', 'Interviews': 'Beszélgetések',
          'Investigations': 'Oknyomozó műsorok', 'News Shows': 'Hírműsorok', 'News': 'Híradók', 'Sporting Events': 'Sportközvetítések',
          'Sports Programs': 'Sportműsorok', 'Kids Movies': 'Gyerekfilmek', 'Animated': 'Rajzfilmek', 'Kids Shows': 'Gyerekműsorok',
          'Christmas Together': 'Karácsony', 'Magical Holidays': 'Ünnepi mesék'}
GENRE_HU = {'Crime': 'krimi', 'Drama': 'dráma', 'Comedy': 'vígjáték', 'Thriller': 'thriller', 'Action': 'akció', 'Romance': 'romantikus',
            'Adventure': 'kaland', 'Documentary': 'dokumentum', 'Entertainment': 'szórakoztató', 'Biography': 'életrajzi', 'History': 'történelem',
            'Mystery': 'rejtély', 'Fantasy': 'fantasy', 'Animation': 'animáció', 'War': 'háborús', 'Music': 'zene', 'Sports': 'sport',
            'News': 'hírek', 'Family': 'családi', 'Western': 'western', 'Horror': 'horror'}
# gyártó ország -> a műsor várható nyelve (a PC-s leíráshoz), ha a hangsáv nyelve nincs megadva
SPEECH = {'GB': 'en', 'US': 'en', 'IE': 'en', 'AU': 'en', 'NZ': 'en', 'CA': 'en', 'FR': 'fr', 'BE': 'fr', 'IT': 'it', 'DE': 'de', 'AT': 'de',
          'CH': 'de', 'ES': 'es', 'AR': 'es', 'MX': 'es', 'CL': 'es', 'CO': 'es', 'SE': 'sv', 'NO': 'no', 'DK': 'da', 'FI': 'fi', 'IS': 'is',
          'PT': 'pt', 'BR': 'pt', 'NL': 'nl', 'PL': 'pl', 'CZ': 'cs', 'SK': 'sk', 'HR': 'hr', 'RS': 'sr', 'SI': 'sl', 'RO': 'ro', 'RU': 'ru',
          'UA': 'uk', 'TR': 'tr', 'GR': 'el', 'CY': 'el', 'KR': 'ko', 'JP': 'ja', 'CN': 'zh', 'IL': 'he', 'IR': 'fa', 'HU': 'hu'}


class NoAccess(RuntimeError):
    pass


class HttpError(RuntimeError):
    def __init__(self, code):
        RuntimeError.__init__(self, 'az ERTFLIX elutasította a kérést (HTTP %s)' % code)
        self.code = code


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, '')})


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('ERTFLIX', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def profile_path(name):
    folder = xbmcvfs.translatePath(PROFILE)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


def load_json(name, default=None):
    try:
        with open(profile_path(name), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def save_json(name, data):
    try:
        with open(profile_path(name), 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as e:
        log('mentés (%s): %r' % (name, e), xbmc.LOGWARNING)


def number(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- hálózat
def http_get(url, headers=None, data=None, timeout=30, final=False):
    """final: (törzs, végleges cím) – a műsortár fájljait a CDN egy másik kiszolgálóra irányítja át"""
    h = {'User-Agent': UA, 'Accept': '*/*', 'Origin': SITE, 'Referer': SITE + '/', 'Accept-Encoding': 'gzip'}
    h.update(headers or {})
    last = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
                body = r.read()
                if (r.headers.get('Content-Encoding') or '').lower() == 'gzip':
                    import gzip
                    body = gzip.decompress(body)
                return (body, r.geturl()) if final else body
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                raise HttpError(e.code)
            last = e
        except Exception as e:
            last = e
        log('kérés: %r' % last, xbmc.LOGWARNING)
        if not attempt:
            xbmc.sleep(1000)
    raise RuntimeError('nem sikerült elérni az ERTFLIX-et (%s)' % str(last)[:80])


def token(force=False):
    """Vendégbelépő; a szerver csak görög IP-címnek adja ki."""
    old = load_json('belepo.json', {}) or {}
    if old.get('t') and old.get('tok') and not force and (PREFETCH or 0 <= time.time() - old['t'] < TOKEN_AGE):
        return old['tok']
    try:
        d = json.loads(http_get(API + '/ias/v2/anonymoustoken', {'tenantId': 'nagra', 'Content-Type': 'application/json'}, b'{}').decode('utf-8'))
    except HttpError as e:
        log('vendégbelépő: %s' % e, xbmc.LOGWARNING)
        raise NoAccess('az ERTFLIX csak görög kapcsolatról enged be fiók nélkül – kapcsold be a görög VPN-t (GR profil)')
    if not d.get('access_token'):
        raise RuntimeError('az ERTFLIX nem adott belépőt')
    save_json('belepo.json', {'t': time.time(), 'tok': d['access_token']})
    return d['access_token']


def api(path, extra=None):
    for attempt in range(2):
        h = {'Authorization': 'Bearer ' + token(force=bool(attempt)), 'Accept-Language': LANG, 'Nagra-Device-Type': 'Browser',
             'Nagra-Target': 'Desktop', 'Accept': 'application/json'}
        h.update(extra or {})
        try:
            return json.loads(http_get(API + path, h).decode('utf-8', 'replace'))
        except HttpError as e:
            if attempt or e.code not in (401, 403):
                raise
        except ValueError:
            raise RuntimeError('az ERTFLIX értelmezhetetlen választ adott')


def query(where, sort=None, offset=0, limit=300):
    q = {'filter': json.dumps(dict(where, locale=LANG))}
    if sort:
        q['sort'] = json.dumps(sort)
    return '?%s&offset=%d&limit=%d' % (urllib.parse.urlencode(q), offset, limit)


def editorials(where, sort=None, offset=0, limit=300):
    return api('/metadata/delivery/v2/ERT/vod/editorials' + query(where, sort, offset, limit))


def editorial(eid):
    e = (editorials({'id': eid}, limit=1).get('editorials') or [None])[0]
    if not e:
        raise RuntimeError('ez a műsor már nincs fent az ERTFLIX-en')
    return e


def contents(rail):
    return [c for s in (rail or {}).get('sections') or [] for c in s.get('contents') or [] if isinstance(c, dict)]


# ---------------------------------------------------------------- adatok
def field(v, *names):
    for n in names:
        x = v.get(n)
        if isinstance(x, (str, int, float)) and str(x).strip():
            return str(x).strip()
    return ''


def clean_title(t):
    """'E3 ‧ Compromises' -> 'Compromises'; '(AD, CC) The Net' -> 'The Net'"""
    t = re.sub(r'^\((?:AD|CC|AS|EN|,|\s)+\)\s*', '', t or '')
    return re.sub(r'^E\d+\s*[‧·•]\s*', '', t).strip()


def countries(v):
    return [c for c in re.split(r'[;,\s]+', field(v, 'Countries').upper()) if c]


def words(v, *names):
    for n in names:
        x = v.get(n)
        if isinstance(x, list) and x:
            return [str(i) for i in x if i]
        if isinstance(x, str) and x:
            return [i for i in x.split(';') if i]
    return []


def minutes(v):
    """A film és a rész hossza percben van megadva, az álrészé és a tévéfelvételé másodpercben."""
    n = number(v.get('duration'))
    if not n:
        return None
    return n * 60 if n < 600 else n


def plot_of(v):
    head = [', '.join(GENRE_HU.get(g, g) for g in words(v, 'Genre', 'genres')[:3]), field(v, 'Year', 'year'), '/'.join(countries(v))]
    body = field(v, 'Description', 'description', 'Synopsis', 'synopsis')
    out = ' · '.join(x for x in head if x)
    out = (out + '\n\n' if out else '') + body
    cast = words(v, 'Actors', 'actors')
    if cast:
        out += '\n\nSzereplők: ' + ', '.join(cast[:6])
    end_ = number((v.get('period') or {}).get('end') if isinstance(v.get('period'), dict) else v.get('end'))
    if end_ and time.time() < end_ < time.time() + 400 * 86400:
        out += '\n\nElérhető eddig: ' + time.strftime('%Y. %m. %d.', time.localtime(end_))
    return out


def art(iid, kind='movie'):
    b = IMG + '%s/%s/' % (kind, urllib.parse.quote(str(iid)))
    return (b + 'HorizontalPoster?aspect=16x9&width=640&imageFormat=jpeg', b + 'Wallpaper?aspect=16x9&width=1280&imageFormat=jpeg',
            b + 'VerticalPoster?aspect=2x3&width=400&imageFormat=jpeg')


def streams(e):
    """{'mpd': cím, 'hls': cím, 'drm': azonosító} – az üres (example.com) címek nélkül"""
    out = {}
    todo = list(e.get('technicals') or [])
    while todo:
        t = todo.pop(0)
        if isinstance(t, list):
            todo = t + todo
            continue
        m = ((t or {}).get('media') or {}).get('AV_PlaylistName') or {}
        u = m.get('uri') or ''
        if not u.startswith('http') or 'example.com' in u:
            continue
        if '.mpd' in u and 'mpd' not in out:
            out['mpd'], out['drm'] = u, t.get('drmId') or m.get('drmId') or ''
        elif '.m3u8' in u and 'hls' not in out:
            out['hls'] = u
    return out


def own_subs(e):
    """A jelölés szerint milyen nyelvű külön felirat van: CC = görög, EN = angol."""
    s = {str(x).upper() for x in e.get('Subtitles') or []}
    return [n for k, n in (('EN', 'angol'), ('CC', 'görög')) if k in s]


# ---------------------------------------------------------------- listaelemek
def add_item(label, url, plot='', images=('', '', ''), folder=True, playable=False, info=None, cm=None):
    li = xbmcgui.ListItem(label)
    thumb, fanart, poster = images
    li.setArt({'icon': thumb or ICON, 'thumb': thumb or ICON, 'fanart': fanart or thumb, 'poster': poster or thumb or ICON})
    tag = li.getVideoInfoTag()
    info = info or {}
    tag.setTitle(info.get('title') or re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label).strip())
    tag.setPlot(plot or '')
    if info.get('show'):
        tag.setTvShowTitle(info['show'])
    if info.get('episode'):
        tag.setMediaType('episode')
        tag.setSeason(int(info.get('season') or 1))
        tag.setEpisode(int(info['episode']))
    if info.get('duration'):
        tag.setDuration(int(info['duration']))
    if playable:
        li.setProperty('IsPlayable', 'true')
    if cm:
        li.addContextMenuItems(cm)
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def nothing(msg):
    add_item(grey(msg), url_for(m='noop'), folder=False)


def add_content(c):
    """Egy sáv vagy a keresés eleme: sorozat → mappa, film vagy tévéfelvétel → lejátszható."""
    cid = field(c, 'id')
    title = clean_title(field(c, 'Title', 'title'))
    if not cid or not title:
        return False
    if c.get('entityType') == 'BtvProgramme' or c.get('type') in ('stcu', 'programme'):     # tévéadás felvétele
        start = number((c.get('period') or {}).get('start')) or number(c.get('start')) or 0
        stop = number((c.get('period') or {}).get('end')) or number(c.get('end')) or 0
        if not start or stop > time.time() or c.get('type') == 'programme' and c.get('entityType') != 'BtvProgramme':
            return False
        ep = field(c, 'EpisodeTitle', 'episode')
        label = '%s  %s%s' % (grey(time.strftime('%m. %d. %H:%M', time.localtime(start))), title, ' – ' + ep if ep and ep != title else '')
        add_item(label, url_for(m='play', id=cid), plot_of(c), art(cid, 'tvshow'), folder=False, playable=True,
                 info={'title': title, 'duration': stop - start})
        return True
    if cid.endswith('_E0') or c.get('type') == 'series':
        add_item(title, url_for(m='series', id=cid), plot_of(c), art(cid))
        return True
    label = title + (' (%s)' % field(c, 'Year', 'year') if field(c, 'Year', 'year') else '')
    add_item(label, url_for(m='play', id=cid), plot_of(c), art(cid), folder=False, playable=True,
             info={'title': title, 'duration': minutes(c)})
    return True


# ---------------------------------------------------------------- menük
def root():
    token()                                   # ha nem görög a kapcsolat, itt derüljön ki
    add_item('Élő tévé', url_for(m='live'), 'ERT1, ERT2 Sport, ERT3, ERT News, sportcsatornák, BBC World, DW, TV5 Monde – a most futó műsorral')
    add_item('Élő rádió', url_for(m='live', r='1'), 'Az ERT rádióadói')
    add_item('Sorozatok', url_for(m='rows', s='series'), 'Görög és külföldi sorozatok')
    add_item('Filmek', url_for(m='rows', s='movies'), '')
    add_item('Dokumentumfilmek', url_for(m='rows', s='docs'), '')
    add_item('Szórakoztató műsorok, beszélgetések', url_for(m='rows', s='shows'), '')
    add_item('Hírek', url_for(m='rows', s='news'), '')
    add_item('Sport', url_for(m='rows', s='sports'), '')
    add_item('Gyerekeknek', url_for(m='rows', s='kids'), '')
    add_item('Ajánlatok', url_for(m='rows', s='home'), 'Az ERTFLIX kezdőlapjának sorai')
    add_item('Keresés', url_for(m='search'), 'Angol vagy görög cím, színész neve')
    end('files')


def rows(sec):
    d = api('/contentdelivery/v1/templatesummary/%s?lang=%s&parental=18' % (urllib.parse.quote(SECTIONS[sec]), LANG))
    n = 0
    for r in d.get('rails') or []:
        name = (r.get('title') or '').strip()
        raw = (r.get('name') or '').strip()
        if not name and re.search(r'carous', raw, re.I):
            name = 'Kiemelt műsorok'
        if not name or not r.get('id') or re.search(r'\bad\b|banner', name + ' ' + raw, re.I):
            continue
        add_item(ROW_HU.get(name, name), url_for(m='rail', s=sec, r=r['id']), name)
        n += 1
    if sec in ALL:
        add_item(ALL[sec][1], url_for(m='all', c=ALL[sec][0]), '')
    elif not n:
        nothing('Itt most nincs műsor')
    end('files')


def rail(sec, rid, page=1):
    d = api('/contentdelivery/v1/templateviews/%s/rails/%s?lang=%s&parental=18&page=%d&limit=%d' % (
        urllib.parse.quote(SECTIONS[sec]), rid, LANG, page, PAGE))
    seen = set()
    for c in contents(d):
        if c.get('id') not in seen and add_content(c):
            seen.add(c.get('id'))
    if not seen and page == 1:
        nothing('Ez a sor most üres')
    if d.get('hasNext'):
        add_item('[B]Továbbiak…[/B]', url_for(m='rail', s=sec, r=rid, p=page + 1))
    end('tvshows')


def find(q, page=1, limit=PAGE):
    """-> (találatok, van-e további oldal)"""
    d = api('/contentdelivery/v1/templateviews/Search?q=%s&page=%d&limit=%d&lang=%s&parental=18' % (
        urllib.parse.quote(q, safe=''), page, limit, LANG))
    r = (d.get('rails') or [{}])[0]
    return contents(r), bool(r.get('hasNext'))


def everything(cat):
    items, page, more = {}, 1, True
    while more and page <= 10:
        got, more = find('category:' + cat, page, 100)
        for c in got:
            if c.get('type') == 'vod':
                items.setdefault(c.get('id'), c)
        page += 1
    for c in sorted(items.values(), key=lambda c: clean_title(field(c, 'title')).lower()):
        add_content(c)
    if not items:
        nothing('Itt most nincs műsor')
    end('tvshows')


def master_of(cid):
    """Az „_E0” álrészből a sorozat azonosítója."""
    if not cid.endswith('_E0'):
        return cid
    try:
        m = field(editorial(cid), 'MasterSeries')
    except (HttpError, RuntimeError) as e:
        if isinstance(e, NoAccess):
            raise
        log('sorozat: %s' % e, xbmc.LOGWARNING)
        m = ''
    return m or cid[:-3]


def series(cid, season=None, offset=0):
    master = master_of(cid)
    seasons = api('/metadata/delivery/ERT/vod/series' + query({'seriesRef': master}, [['SeasonNumberNumeric', 1]])).get('series') or []
    try:
        show = clean_title(field(api('/metadata/v1/series/%s/mediacard?deviceType=Browser' % urllib.parse.quote(master)), 'Title'))
    except HttpError:
        show = ''
    if not season:
        if not seasons:
            nothing('Ehhez a műsorhoz most nincs elérhető rész')
            return end('episodes')
        if len(seasons) > 1:
            for s in seasons:
                no = number(s.get('SeasonNumber'))
                t = field(s, 'Title')
                label = '%d. évad' % no if no and (not t or re.match(r'^season\s*\d+$', t, re.I)) else t or 'Évad'
                add_item(label, url_for(m='series', id=master, sn=s.get('id')), plot_of(s), art(s.get('id'), 'season'))
            return end('seasons')
        season = seasons[0].get('id')
    this = next((s for s in seasons if s.get('id') == season), {})
    back = str(this.get('ReverseSortOrder')).lower() == 'true'              # napi műsor: a legfrissebb legyen elöl
    d = editorials({'editorial.seasonRef': season}, [['editorial.episodeNumber', -1 if back else 1]], offset, EPISODES)
    got = d.get('editorials') or []
    got.sort(key=lambda e: number(e.get('episodeNumber')) or 0, reverse=back)
    n = 0
    for e in got:
        if not streams(e).get('mpd'):
            continue
        add_episode(e, show, number(this.get('SeasonNumber')))
        n += 1
    if not n and not offset:
        nothing('Ebben az évadban most nincs elérhető rész')
    if offset + len(got) < (number(d.get('total_records')) or 0) and got:
        add_item('[B]Továbbiak…[/B]', url_for(m='series', id=master, sn=season, o=offset + EPISODES))
    end('episodes')


def add_episode(e, show, season=None):
    eid, title = field(e, 'id'), clean_title(field(e, 'Title', 'title'))
    ep = number(e.get('episodeNumber')) or number(e.get('EpisodeNumber'))
    label = title
    if ep:
        label = '%d. rész%s' % (ep, ' – ' + title if title and title.lower() != show.lower() else '')
    subs = own_subs(e)
    if subs:
        label += '  ' + grey('[felirat: %s]' % ', '.join(subs))
    add_item(label, url_for(m='play', id=eid, s=show), plot_of(e), art(eid, 'tvshow'), folder=False, playable=True,
             info={'title': title, 'show': show, 'season': number(e.get('SeasonNumber')) or season, 'episode': ep, 'duration': minutes(e)})


# ---------------------------------------------------------------- élő
def channels():
    out, seen = [], set()
    d = api('/metadata/delivery/ERT/btv/services?' + urllib.parse.urlencode({'filter': json.dumps({'locale': LANG})}))
    for s in d.get('services') or []:
        e, t = s.get('editorial') or {}, s.get('technical') or {}
        u = t.get('NetworkLocation') or ''
        if '.mpd' not in u or not e.get('id') or e['id'] in seen:
            continue
        seen.add(e['id'])
        out.append({'id': e['id'], 'name': (e.get('longName') or '').strip(), 'radio': e.get('serviceType') == 'radio',
                    'hidden': str(e.get('isHidden')).lower() == 'true', 'no': number(e.get('tvChannel')) or 999,
                    'url': u, 'drm': t.get('drmId') or ''})
    return sorted(out, key=lambda c: c['no'])


def now_next(ids):
    out = {}
    try:
        d = api('/metadata/v1/epg/now?next=true&channel=' + urllib.parse.quote(','.join(ids), safe=','))
    except Exception as e:
        log('műsorújság: %r' % e, xbmc.LOGWARNING)
        return out
    for r in d.get('results') or []:
        out[r.get('channelId')] = [((p.get('period') or {}).get('start') or 0, (p.get('period') or {}).get('end') or 0,
                                    clean_title(field(p, 'Title', 'title')), field(p, 'Description')) for p in r.get('programmes') or []]
    return out


def hm(ts):
    return time.strftime('%H:%M', time.localtime(ts))


def live(radio=False):
    chs = [c for c in channels() if c['radio'] == radio]
    epg = now_next([c['id'] for c in chs])
    now = time.time()
    for c in chs:
        prog = sorted(p for p in epg.get(c['id'], []) if p[1] > now)
        if c['hidden'] and not (prog and prog[0][0] <= now):              # alkalmi csatorna, most nincs rajta adás
            continue
        label, plot = '[B]%s[/B]' % c['name'], ''
        if prog and prog[0][0] <= now:
            label += '  ' + prog[0][2]
            plot = '%s–%s  %s\n%s' % (hm(prog[0][0]), hm(prog[0][1]), prog[0][2], prog[0][3])
        plot += ''.join('\n%s  %s' % (hm(p[0]), p[2]) for p in prog if p[0] > now)
        logo = IMG + 'Channel/%s/Logo?aspect=16x9&height=360&imageFormat=png' % c['id']
        add_item(label, url_for(m='playlive', id=c['id']), plot, (logo, '', ''), folder=False, playable=True)
    end('videos')


# ---------------------------------------------------------------- keresés
def hist_load():
    return (load_json('kereses.json', []) or [])[:20]


def hist_save(items):
    save_json('kereses.json', items[:20])


def search_menu():
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Angol vagy görög cím, színész neve (legalább 3 betű)')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None, page=1):
    if q is None:
        q = xbmcgui.Dialog().input('Keresés az ERTFLIX-en')
        q = (q or '').strip()
        if not q:
            return end('files')
        hist_save([q] + [h for h in hist_load() if h != q])
    got, more = find(re.sub(r'[:"()\[\]{}^~*?\\/!]', ' ', q).strip(), page)
    seen = set()
    for c in sorted(got, key=lambda c: c.get('type') != 'vod'):            # elöl a műsortár, utána a tévéfelvételek
        if c.get('id') not in seen and add_content(c):
            seen.add(c.get('id'))
    if more:
        add_item('[B]Továbbiak…[/B]', url_for(m='search_q', q=q, p=page + 1))
    if not seen and page == 1:
        nothing('Nincs találat: %s' % q)
    end('tvshows')


# ---------------------------------------------------------------- felirat
def fetch_many(urls, workers=24, limit=40):
    """Sok apró darab gyors letöltése, szálanként egy nyitva tartott kapcsolaton. Követi az átirányítást.
    Legfeljebb limit másodpercig tart, és feladja, ha az első darabok sem jönnek: a lejátszás ne várjon rá."""
    res, st, lock = [None] * len(urls), {'i': 0, 'ok': 0, 'bad': 0}, threading.Lock()
    stop = time.time() + limit

    def one(pool, url):
        for attempt in range(3):
            try:
                target = url
                for _ in range(4):
                    u = urllib.parse.urlsplit(target)
                    key = (u.scheme, u.netloc)
                    if key not in pool:
                        cls = http.client.HTTPConnection if u.scheme == 'http' else http.client.HTTPSConnection
                        pool[key] = cls(u.netloc, timeout=10)
                    pool[key].request('GET', u.path + ('?' + u.query if u.query else ''), headers={'User-Agent': UA})
                    r = pool[key].getresponse()
                    body = r.read()
                    if r.status in (301, 302, 303, 307, 308) and r.getheader('Location'):
                        target = urllib.parse.urljoin(target, r.getheader('Location'))
                        continue
                    if r.status == 200:
                        return body
                    break
                if r.status in (401, 403, 404):
                    return None
            except Exception:
                for c in pool.values():
                    c.close()
                pool.clear()
            if time.time() > stop:
                return None
            time.sleep(0.3 * (attempt + 1))
        return None

    def work():
        pool = {}
        while time.time() < stop:
            with lock:
                i = st['i']
                if i >= len(urls) or st['bad'] >= 20 and st['bad'] > st['ok']:
                    break
                st['i'] += 1
            body = one(pool, urls[i])
            with lock:
                res[i] = body
                st['ok' if body is not None else 'bad'] += 1
        for c in pool.values():
            c.close()
    ts = [threading.Thread(target=work, daemon=True) for _ in range(min(workers, len(urls)))]
    for t in ts:
        t.start()
    for t in ts:
        t.join(max(0.1, stop + 1 - time.time()))
    return list(res)


def sub_tracks(master, url):
    """{'en': cím, 'el': cím} a HLS-főlistából"""
    out = {}
    for l in master.splitlines():
        if l.startswith('#EXT-X-MEDIA:') and 'TYPE=SUBTITLES' in l:
            a, u = re.search(r'LANGUAGE="([a-z]{2})', l), re.search(r'URI="([^"]+)"', l)
            if a and u:
                out.setdefault(a.group(1), urllib.parse.urljoin(url, u.group(1)))
    return out


def subtitle(eid, hls):
    """(fájl, nyelv) – a beállított sorrend szerinti első külön felirat; ('', '') ha nincs."""
    import mpdsub
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    key = re.sub(r'\W', '', eid)[:60]
    tidy(folder)
    order = ['el', 'en'] if ADDON.getSetting('sub_first') == '1' else ['en', 'el']
    body, final = http_get(hls, timeout=15, final=True)
    tracks = sub_tracks(body.decode('utf-8', 'replace'), final)
    for lang in order:
        if lang not in tracks:
            continue
        path = os.path.join(folder, '%s.%s.srt' % (key, lang))
        if os.path.isfile(path) and os.path.getsize(path) > 100:
            return path, lang
        body, final = http_get(tracks[lang], timeout=15, final=True)
        lst = body.decode('utf-8', 'replace')
        urls = [urllib.parse.urljoin(final, l.strip()) for l in lst.splitlines() if l.strip() and not l.startswith('#')]
        if not urls:
            continue
        if not PREFETCH:
            notify('%s felirat letöltése…' % LANG_HU[lang].capitalize(), 4000)
        t0 = time.time()
        parts = fetch_many(urls)
        missing = sum(1 for p in parts if p is None)
        cues = []
        for p in parts:
            if p:
                cues += mpdsub.vtt_cues(p.decode('utf-8', 'replace').replace('\r\n', '\n'))
        log('felirat (%s): %d darab, %d hiányzik, %d kiírás, %.1f mp' % (lang, len(urls), missing, len(cues), time.time() - t0))
        if missing > len(urls) * 0.02:                                    # hiányos feliratot nem fordíttatunk le
            if not PREFETCH:
                notify('A felirat most nem jött le, a műsor felirat nélkül indul', 6000)
            return '', ''                                                 # a másik nyelvvel sem váratjuk a lejátszást
        if not cues:
            continue
        mpdsub.write(path, mpdsub.to_srt(merge(cues)))
        return path, lang
    return '', ''


def merge(cues):
    """A darabhatárokon megismételt vagy kettévágott kiírások egyesítése."""
    out = []
    for b, e, t in sorted(set(cues)):
        for k in range(len(out) - 1, max(-1, len(out) - 4), -1):
            if out[k][2] == t and b <= out[k][1] + 0.05:
                out[k] = (out[k][0], max(out[k][1], e), t)
                break
        else:
            out.append((b, e, t))
    return out


def tidy(folder):
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 14 * 86400:
                os.remove(os.path.join(folder, f))
        except OSError:
            pass


def announce(path, lang, show, title, season, episode, stream, **extra):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps(dict({
        'addon': ADDON_ID, 'kind': 'ertflix', 'path': mpdsub.coloured(path) if path else '', 'lang': lang, 'series': show,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}, **extra)))


def speech_lang(e, mpd):
    """A beszéd nyelve a hangsáv jelölése, különben a gyártó ország szerint; 'en', ha nem tudni."""
    for m in re.finditer(r'<AdaptationSet[^>]*contentType="audio"[^>]*>', mpd):
        a = re.search(r'lang="([a-z]{2})(?:-\w+)?"', m.group(0))
        if a:
            return a.group(1)
    for c in countries(e):
        if c in SPEECH:
            return SPEECH[c]
    return 'en'


# ---------------------------------------------------------------- lejátszás
def content_token(drm_id, url):
    d = api('/urlbuilder/v1/playout/content/token?content_id=%s&type=account&content_URL=%s' % (
        urllib.parse.quote(drm_id), urllib.parse.quote(url, safe='')), {'nv-tenant-id': 'nagra'})
    t = (d.get('contentAuthToken') or {}).get('content_token')
    if not t:
        raise RuntimeError('az ERTFLIX nem adott engedélyt ehhez a műsorhoz')
    return t


def manifest(what, url):
    try:
        body = http_get(url, timeout=20).decode('utf-8', 'replace')
    except HttpError as e:
        save_json('utolso_lejatszas.json', {'id': what, 'cím': url, 'hiba': str(e)})
        if e.code in (401, 403, 451):
            raise NoAccess('ezt az ERTFLIX csak görög kapcsolatról engedi – kapcsold be a görög VPN-t (GR profil)')
        raise RuntimeError('ehhez a műsorhoz most nincs videó (HTTP %d)' % e.code)
    save_json('utolso_lejatszas.json', {'id': what, 'cím': url, 'manifest': body[:3000]})
    if '<MPD' not in body:
        raise RuntimeError('az ERTFLIX nem adott lejátszható videót')
    return body


def stream_item(title, url, drm_id, mpd):
    li = xbmcgui.ListItem(title, path=url)
    li.setContentLookup(False)
    hdr = urllib.parse.urlencode({'User-Agent': UA, 'Origin': SITE, 'Referer': SITE + '/'}, quote_via=urllib.parse.quote)
    li.setMimeType('application/dash+xml')
    li.setProperty('inputstream', 'inputstream.adaptive')
    li.setProperty('inputstream.adaptive.manifest_type', 'mpd')
    li.setProperty('inputstream.adaptive.stream_headers', hdr)
    li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    if WIDEVINE in mpd.lower():
        if not drm_id:
            raise RuntimeError('ehhez a védett műsorhoz nem jött engedély')
        lic = '%s&nv-authorizations=%s&Content-Type=application%%2Foctet-stream' % (hdr, urllib.parse.quote(content_token(drm_id, url), safe=''))
        li.setProperty('inputstream.adaptive.license_type', 'com.widevine.alpha')
        li.setProperty('inputstream.adaptive.license_key', '%s|%s|R{SSM}|' % (LICENSE, lic))
    return li


def play(eid, show=''):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    e = editorial(eid)
    st = streams(e)
    if not st.get('mpd'):
        raise RuntimeError('ehhez a műsorhoz most nincs lejátszható videó')
    url = st['mpd']
    recorded = bool(e.get('isSTCU'))                                       # tévéadás felvétele (begin=…&end=…)
    title = clean_title(field(e, 'Title', 'title'))
    ep = None if recorded else number(e.get('episodeNumber')) or number(e.get('EpisodeNumber'))
    season = number(e.get('SeasonNumber')) or 1
    if ep and not show and e.get('seriesRef'):
        try:
            show = clean_title(field(api('/metadata/v1/series/%s/mediacard?deviceType=Browser' % urllib.parse.quote(e['seriesRef'])), 'Title'))
        except HttpError as x:
            log('sorozatcím: %s' % x, xbmc.LOGWARNING)
    mpd = '' if PREFETCH else manifest(eid, url)
    li = xbmcgui.ListItem(title) if PREFETCH else stream_item(title, url, st.get('drm'), mpd)
    tag = li.getVideoInfoTag()
    tag.setTitle(title)
    tag.setPlot(plot_of(e))
    if number(e.get('Year')) and not ep:
        tag.setYear(number(e.get('Year')))
    if ep:
        tag.setMediaType('episode')
        tag.setTvShowTitle(show or title)
        tag.setSeason(season)
        tag.setEpisode(ep)
    elif not recorded:
        tag.setMediaType('movie')
        tag.setOriginalTitle(field(e, 'OriginalTitle') or title)
    path = lang = ''
    if ADDON.getSetting('subs') != 'false' and st.get('hls') and not recorded:
        try:
            path, lang = subtitle(eid, st['hls'])
        except Exception as x:
            log('felirat: %r' % x, xbmc.LOGWARNING)
    who = (show or title) if ep else ''
    if path:
        li.setSubtitles([path])
        announce(path, lang, who, title, season if ep else None, ep, url)
    elif not PREFETCH and not recorded:
        # nincs külön felirat; ha nem védett, a PC-n futó Feliratgyár leírhatja a hangból
        free = WIDEVINE not in mpd.lower() and st.get('hls')
        announce('', speech_lang(e, mpd), who, title, season if ep else None, ep, url,
                 **({'pc_id': eid, 'pc_url': st['hls'], 'about': field(e, 'Description', 'Synopsis')[:600]} if free else {}))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def play_live(cid):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    c = next((x for x in channels() if x['id'] == cid), None)
    if not c:
        raise RuntimeError('ez a csatorna most nem elérhető')
    li = stream_item(c['name'], c['url'], c['drm'], manifest(cid, c['url']))
    li.getVideoInfoTag().setTitle(c['name'])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


# ---------------------------------------------------------------- beállítások gombjai
def remove(*names):
    for n in names:
        try:
            os.remove(profile_path(n))
        except OSError:
            pass


def reset():
    import shutil
    remove('belepo.json', 'utolso_hiba.txt', 'utolso_lejatszas.json')
    shutil.rmtree(xbmcvfs.translatePath(SUB_DIR), ignore_errors=True)
    notify('A tárolt adatokat töröltem')


def show_debug():
    txt = ''
    for fname, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(fname), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('ERTFLIX – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


# ---------------------------------------------------------------- belépési pont
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    page = number(p.get('p')) or 1
    try:
        if not m:
            root()
        elif m == 'rows':
            rows(p['s'])
        elif m == 'rail':
            rail(p['s'], p['r'], page)
        elif m == 'all':
            everything(p['c'])
        elif m == 'series':
            series(p['id'], p.get('sn'), number(p.get('o')) or 0)
        elif m == 'live':
            live(p.get('r') == '1')
        elif m == 'search':
            search_menu()
        elif m == 'search_new':
            search()
        elif m == 'search_q':
            search(p['q'], page)
        elif m == 'hist_del':
            hist_save([h for h in hist_load() if h != p['q']])
            xbmc.executebuiltin('Container.Refresh')
        elif m == 'hist_clear':
            hist_save([])
            xbmc.executebuiltin('Container.Refresh')
        elif m == 'play':
            play(p['id'], p.get('s', ''))
        elif m == 'playlive':
            play_live(p['id'])
        elif m == 'debug':
            show_debug()
        elif m == 'reset':
            reset()
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        if PREFETCH:
            return
        if isinstance(e, NoAccess):
            xbmcgui.Dialog().ok('ERTFLIX', str(e)[:1].upper() + str(e)[1:] + '.')
        else:
            notify('Hiba: %s' % str(e)[:100], 8000, err=True)
        import traceback
        tb = traceback.format_exc()
        try:
            with open(profile_path('utolso_hiba.txt'), 'w', encoding='utf-8') as f:
                f.write(tb)
        except Exception:
            pass
        if m in ('play', 'playlive'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('hist_del', 'hist_clear', 'noop', 'debug', 'reset'):
            log(tb, xbmc.LOGERROR)
            add_item('[COLOR red]Hiba: %s[/COLOR]' % str(e)[:120], url_for(m='debug'), tb[-1500:], folder=False)
            end()


sys_argv, HANDLE = ['plugin://plugin.video.ertflixhu/'], -1
