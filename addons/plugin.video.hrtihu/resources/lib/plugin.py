# -*- coding: utf-8 -*-
"""HRTi – a horvát közmédia (HRT) új felülete (More Screens „Spectar” rendszer, 2026 vége óta).

Munkamenet: config/identify (POST: uuid, PUT: beállítások és session_id), majd user/login. Fiók nélkül a
weboldal vendégként lép be (felhasználónév = jelszó = uuid), mi is így. access_token = sha1(uuid + session_token).
Fiókkal nincs jelszó: az e-mail-címre hatjegyű kódot küldenek, azzal egyszer kell belépni; a kapott session_token
tartósan érvényes, országváltás után is (a PUT identify frissíti az országot). Lejártakor 401-et kapunk.
Katalógus: vod_catalog/search az identify válaszában kapott címen, a látogató zónájával (delivery_zone_id).
Lejátszás: video/get_streaming_url (videó) és channel/list (élő) adja a DASH-címet; Widevine-licenc: nyers kérés
a drm.php-hoz. Amihez nincs jogosultság (nem horvát kapcsolat vagy nincs fiók), ahhoz a szerver hibakód nélkül
egy 160 másodperces néma táblát ad: ezt a manifestből ismerjük fel (nincs benne Widevine).
A horvát feliratot SRT-be alakítja, betölti, és jelzi a „Magyar felirat automatikusan” szolgáltatásnak.
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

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
ADDON_ID = 'plugin.video.hrtihu'
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/hrtihu/'

SITE = 'https://hrti.hrt.hr'
IDENTIFY = 'https://prd-hrti.spectar.tv/client_api.php/config/identify/format/json'
WIDEVINE = 'edef8ba9-79d6-4ace-a3c8-27dcd51d21ed'
SESSION_AGE = 20 * 60                       # a listákhoz ennyi ideig jó a tárolt munkamenet (lejátszáshoz mindig új)
PAGE = 50
SEARCH = ('/legacy_search/false/exact_match/true/kids_mode/false/advanced_search/true/epg_program_sort_catchup/true'
          '/split_content/true/content_types/%s/all/%s/limit/%d/offset/%d')
NEWS_LISTING = '2319'                       # „Vijesti i aktualnosti”

ROW_HU = {'Najgledanije ovoga tjedna': 'A hét legnézettebbjei', 'HRTi izdvojeno': 'Kiemelt műsorok',
          'Vijesti i aktualnosti': 'Hírek, aktuális műsorok', 'Kostimirane drame': 'Kosztümös drámák',
          'Uživaj u krimićima': 'Krimik', 'Krimići': 'Krimik', 'Najnoviji dokumentarci': 'A legújabb dokumentumfilmek',
          'Filmski klasici': 'Filmklasszikusok', 'Top 10 najslušanijih emisija': 'A 10 leghallgatottabb rádióműsor',
          'Za velike i male': 'Kicsiknek és nagyoknak', 'Serije za dobro raspoloženje': 'Sorozatok jókedvhez',
          'Putuj s nama': 'Utazz velünk', 'U duhu Božića': 'Karácsonyi hangulatban', 'Danas izdvajamo': 'Mai ajánlatunk',
          'Dnevna doza kulture': 'Napi kultúra', 'Svi ste uključeni': 'Mindenkinek', 'Zabavljamo vas': 'Szórakoztató műsorok',
          'Top 5 filmova': 'Top 5 film', 'Filmovi s Trećeg': 'Filmek a HRT 3-ról', 'Romantični filmovi': 'Romantikus filmek',
          'Psihološki trileri': 'Pszichothrillerek', 'Nagrađivani filmovi': 'Díjnyertes filmek', 'Hrvatski filmovi': 'Horvát filmek',
          'Top 5 Serije': 'Top 5 sorozat', 'Naše najpoznatije serije': 'A legismertebb horvát sorozatok',
          'Antologijske serije': 'Klasszikus sorozatok', 'Komedije': 'Vígjátékok', 'Dječje serije': 'Gyereksorozatok',
          'Telenovele': 'Telenovellák', 'Dokumentarci izdvojeno': 'Kiemelt dokumentumfilmek',
          'Biografski dokumentarci': 'Életrajzi filmek', 'Aktualno u fokusu': 'Aktuális témák', 'Pozitivne priče': 'Pozitív történetek',
          'Putovi duhovnosti': 'A lelkiség útjai', 'Sportski dokumentarci': 'Sportfilmek', 'Glazbeni dokumentarci': 'Zenei dokumentumfilmek',
          'Zapisi prošlosti': 'A múlt lapjai', 'Hrvatska tradicija': 'Horvát hagyományok', 'Hrvati u svijetu': 'Horvátok a világban',
          'Domovinski rat': 'A honvédő háború', 'Životne priče': 'Életutak', 'Putopisi': 'Útifilmek',
          'Radio - izdvojeno za naslovnicu': 'Kiemelt rádióműsorok', 'Ne propusti poslušati najnovije vijesti': 'A legfrissebb rádióhírek',
          'Ljudi koje vrijedi poslušati': 'Akiket érdemes meghallgatni', 'Radiodrame': 'Hangjátékok', 'Žanrovi': 'Műfajok',
          'Podžanrovi': 'Részletes műfajok', 'Razgovori s potpisom': 'Beszélgetések', 'Tvoji prijatelji!': 'Mesehősök'}
SKIP_ROWS = ('Uživo', 'Nastavi gledati', 'Slušaj radio uživo')     # élő sor és „folytatás”: külön menüpont, ill. üres


class NoAccess(RuntimeError):
    pass


class HttpError(RuntimeError):
    def __init__(self, code, status, message):
        RuntimeError.__init__(self, message or 'a HRTi elutasította a kérést (HTTP %s)' % code)
        self.code, self.status = code, status


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, '')})


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('HRTi', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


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


def text(v):
    """Az üres mezők hol null, hol {} vagy [] alakban jönnek."""
    return str(v).strip() if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ''


def number(v):
    try:
        return int(text(v))
    except ValueError:
        return None


# ---------------------------------------------------------------- hálózat
def request(url, data=None, method=None, timeout=30, raw=False):
    h = {'User-Agent': UA, 'Accept': 'application/json, */*', 'Origin': SITE, 'Referer': SITE + '/',
         'Accept-Encoding': 'gzip'}
    if data is not None:
        data = json.dumps(data).encode('utf-8')
        h['Content-Type'] = 'application/json'
    last = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, data=data, headers=h, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                if r.headers.get('Content-Encoding', '').lower() == 'gzip':
                    import gzip
                    body = gzip.decompress(body)
            break
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403, 404, 406, 422, 429, 451):
                try:
                    err = json.loads(e.read().decode('utf-8', 'replace')).get('error') or {}
                except Exception:
                    err = {}
                raise HttpError(e.code, text(err.get('status')), text(err.get('message')))
            last = e
        except Exception as e:
            last = e
        log('kérés: %r' % last, xbmc.LOGWARNING)          # a címet nem írjuk ki: hozzáférési jelző lehet benne
        if not attempt:
            xbmc.sleep(1000)
    else:
        raise RuntimeError('nem sikerült elérni a HRTi-t (%s)' % str(last)[:80])
    if raw:
        return body
    try:
        return json.loads(body.decode('utf-8', 'replace'))
    except ValueError:
        raise RuntimeError('a HRTi értelmezhetetlen választ adott')


# ---------------------------------------------------------------- munkamenet
def new_uuid():
    uuid = text(request(IDENTIFY, {'application_publication_id': 'web'}, 'POST').get('uuid'))
    if not uuid:
        raise RuntimeError('a HRTi nem adott eszközazonosítót')
    return uuid


def identify(uuid):
    """-> (beállítások, session_id, API-alapcím); az ország és a zóna mindig a mostani kapcsolaté"""
    c = request(IDENTIFY, {'uuid': uuid, 'application_version': '1.0.0', 'app_platform': 'Chrome',
                           'app_platform_version': '131'}, 'PUT')
    sid = text(c.get('session_id'))
    if not sid:
        raise RuntimeError('a HRTi nem adott munkamenetet')
    return c, sid, (text(c.get('base_url')) or 'https://prd-hrti.spectar.tv/client_api.php').rstrip('/')


def login_url(base, sid):
    return '%s/user/login/session_id/%s/format/json' % (base, sid)


def access_token(uuid, session_token):
    return hashlib.sha1((uuid + session_token).encode('utf-8')).hexdigest()


def remove(*names):
    for n in names:
        try:
            os.remove(profile_path(n))
        except OSError:
            pass


def account_session(acc):
    """Munkamenet a tárolt belépéssel; None, ha a belépés már nem érvényes."""
    c, sid, base = identify(acc['uuid'])
    at = access_token(acc['uuid'], acc['tok'])
    try:
        request('%s/user/profile/session_id/%s/access_token/%s/format/json' % (base, sid, at))
    except HttpError as e:
        if e.code != 401:
            raise
        return None
    return c, sid, base, at


def session(force=False):
    acc = load_json('fiok.json', {}) or {}
    who = acc.get('uuid') if acc.get('tok') else 'vendeg'
    old = load_json('munkamenet.json', {}) or {}
    fresh = PREFETCH or 0 <= time.time() - old.get('t', 0) < SESSION_AGE     # előfordításkor nem lépünk be újra
    if not force and old.get('at') and old.get('who') == who and fresh:
        return old
    got = None
    if who != 'vendeg':
        got = account_session(acc)
        if got:
            uuid, st, partner = acc['uuid'], acc['st'], acc['partner']
        else:
            remove('fiok.json')
            who = 'vendeg'
            log('a tárolt belépés lejárt', xbmc.LOGWARNING)
            if not PREFETCH:
                notify('A HRTi-belépés lejárt – lépj be újra a bővítmény főmenüjében', 8000, err=True)
    if not got:
        uuid = old.get('uuid') if old.get('who') == 'vendeg' and old.get('uuid') else new_uuid()
        try:
            c, sid, base = identify(uuid)
            u = request(login_url(base, sid), {'username': uuid, 'password': uuid}, 'POST')
        except HttpError:                                 # a tárolt eszközazonosító lejárt: új kell
            uuid = new_uuid()
            c, sid, base = identify(uuid)
            u = request(login_url(base, sid), {'username': uuid, 'password': uuid}, 'POST')
        tok = text(u.get('session_token'))
        if not tok:
            raise RuntimeError('a HRTi nem engedett be (%s)' % text((u.get('error') or {}).get('message'))[:60])
        got = c, sid, base, access_token(uuid, tok)
        st, partner = text(u.get('secure_streaming_token')), text(u.get('partner_id'))
    c, sid, base, at = got
    try:
        search = c['modules']['vod_catalog']['resources']['search']['uri']
    except (KeyError, TypeError):
        raise RuntimeError('a HRTi felülete megváltozott (nincs katalóguscím)')
    search = search.replace('{language}', 'hr').replace('{partner_id}', partner or '2')
    search = search.replace('{delivery_zone_id}', text(c.get('delivery_zone_id')))
    guest = who == 'vendeg'
    s = {'t': time.time(), 'uuid': uuid, 'who': who, 'sid': sid, 'base': base, 'guest': guest, 'at': at, 'st': st,
         'search': search + '/format/json', 'country': text(c.get('country_code')),
         'img': text(((c.get('modules') or {}).get('image', {}).get('resources', {}).get('transform') or {}).get('uri')),
         'epg': text(c.get('epg_mini_dump_v2_json_url'))}
    save_json('munkamenet.json', s)
    log('munkamenet: ország=%s, %s' % (s['country'], 'vendég' if guest else 'fiókkal'))
    return s


def api(path, s=None):
    s = s or session()
    return request('%s/%s/session_id/%s/access_token/%s%s/format/json' % (
        s['base'], path.split('|')[0], s['sid'], s['at'], path.split('|')[1] if '|' in path else ''))


def catalog(params):
    return request(session()['search'] + params)


def entitled(s=None):
    """A vendégként is nézhető tartalmak azonosítói; None, ha nem tudjuk vagy fiókkal vagyunk bent (azzal minden elérhető)."""
    s = s or session()
    if not s['guest']:
        return None
    d = load_json('jogosultsag.json', {}) or {}
    if d.get('sid') == s['sid'] and d.get('ids') and 0 <= time.time() - d.get('t', 0) < 6 * 3600:
        return set(d['ids'])
    try:
        ids = [text(x.get('id')) for x in api('purchase/list', s).get('purchased_contents') or []]
    except Exception as e:
        log('jogosultságok: %r' % e, xbmc.LOGWARNING)
        return None
    if not ids:
        return None
    save_json('jogosultsag.json', {'sid': s['sid'], 't': time.time(), 'ids': ids})
    return set(ids)


# ---------------------------------------------------------------- segédek
EP_RX = re.compile(r'\s*\|\s*S(\d+)\s*E(\d+)\s*$')


def raw_title(v):
    return text((v.get('title') or {}).get('title_long'))


def parse_title(t):
    """'Vera: Morsko staklo | S06 E04' -> ('Vera: Morsko staklo', 6, 4); napi műsornál (Dnevnik) nincs részszám."""
    m = EP_RX.search(t)
    return (EP_RX.sub('', t).strip(), int(m.group(1)), int(m.group(2))) if m else (t, None, None)


def episode_name(title, show):
    """A sorozatcím levágása a részcímről."""
    if show and title.lower().startswith(show.lower()):
        return title[len(show):].lstrip(' :-–').strip()
    return title


def plot_of(v):
    t = v.get('title') or {}
    p = v.get('properties') or {}
    head = ' · '.join(x for x in (
        ', '.join(g.get('name', '') for g in (p.get('genres') or []) if isinstance(g, dict)), text(p.get('year')),
        text(p.get('country_of_origin'))) if x)
    body = text(t.get('summary_long')) or text(t.get('summary_short'))
    end_ = text((v.get('availability') or {}).get('end_date'))[:10]
    if end_:
        body += '\n\nElérhető eddig: %s' % end_.replace('-', '. ') + '.'
    return (head + '\n\n' if head else '') + body


def image(vid, fmt='thumbnail', width=640):
    base = session().get('img')
    return '%s/img_format/jpg/lang/hr/video_id/%s/format/%s/tasks/thumbnail_w/width/%d' % (base, vid, fmt, width) if base else ''


def art_of(v):
    have = v.get('available_still_images') or []
    vid = text(v.get('id'))
    th = image(vid) if 'thumbnail' in have else (image(vid, 'poster') if 'poster' in have else '')
    return th, (image(vid, 'poster', 1280) if 'poster' in have else ''), (image(vid, 'cover', 500) if 'cover' in have else '')


def captions(v):
    for m in ((v.get('video_assets') or {}).get('movie') or []):
        cc = [c for c in m.get('closed_captions') or [] if c.get('file') and c.get('format') in ('srt', 'vtt')]
        if cc:
            return sorted(cc, key=lambda c: (c.get('culture') != 'hr', c.get('format') != 'srt'))
    return []


def duration(v):
    for m in ((v.get('video_assets') or {}).get('movie') or []):
        if number(m.get('duration')):
            return number(m.get('duration'))
    return None


# ---------------------------------------------------------------- listaelemek
def add_item(label, url, plot='', thumb='', fanart='', poster='', folder=True, playable=False, info=None, cm=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': thumb or ICON, 'thumb': thumb or ICON, 'fanart': fanart or thumb, 'poster': poster or thumb or ICON})
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot or '')
    info = info or {}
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


def marks(v, own):
    """Miért nem indulna most el: rossz ország vagy hiányzó jogosultság."""
    if ADDON.getSetting('jelzes') == 'false':
        return ''
    out = []
    if v.get('available_in_delivery_zone') is False:
        out.append('horvát VPN kell')
    if own is not None and text(v.get('id')) not in own:
        out.append('HRTi-fiók kell')
    return '  ' + grey('(%s)' % ', '.join(out)) if out else ''


def title_menu(vid):
    return [('Eredeti cím a feliratkereséshez…', 'RunPlugin(%s)' % url_for(m='cim', id=vid))]


def add_entry(v, own=None, show=''):
    """Egy katalóguselem: sorozat, alkategória vagy sor → mappa; film/rész → lejátszható."""
    vid, title = text(v.get('id')), raw_title(v)
    if not vid or not title or v.get('content_type') == 'linear':
        return False
    if vid.startswith('category-'):
        add_item(ROW_HU.get(title, title), url_for(m='rows', c=vid[9:]), title)
        return True
    if vid.startswith('listing-'):
        add_item(ROW_HU.get(title, title), url_for(m='listing', l=vid[8:]), title)
        return True
    th, fa, po = art_of(v)
    if v.get('content_type') == 'serie':
        add_item(title, url_for(m='series', id=vid), plot_of(v), th, fa, po, cm=title_menu(vid))
        return True
    if v.get('content_type') != 'vod':
        return False
    name, season, ep = parse_title(title)
    label = name
    if ep:
        part = episode_name(name, show)
        label = '%s%d. évad %d. rész%s' % ('' if show else name + ' – ', season, ep, ' – ' + part if show and part else '')
    if captions(v):
        label += '  ' + grey('[felirat]')
    add_item(label + marks(v, own), url_for(m='play', id=vid, s=show), plot_of(v), th, fa, po, folder=False, playable=True,
             info={'show': show, 'season': season, 'episode': ep, 'duration': duration(v)},
             cm=title_menu(text(v.get('serie_id')) or vid))
    return True


def add_entries(videos, show='', order=None):
    if order:
        pos = {text(k): i for i, k in enumerate(order)}
        videos = sorted(videos, key=lambda v: pos.get(text(v.get('id')), 9999))
    own = entitled() if any(v.get('content_type') == 'vod' for v in videos) else None
    return sum(1 for v in videos if add_entry(v, own, show))


def order_of(listing):
    for a in listing.get('alternatives') or []:
        if a.get('list'):
            return a['list']
    return []


def nothing(msg):
    add_item(grey(msg), url_for(m='noop'), folder=False)


# ---------------------------------------------------------------- menük
def root():
    s = session()
    if s['guest']:
        add_item('[COLOR yellow]Belépés a HRTi-fiókba…[/COLOR]', url_for(m='login'),
                 'Most vendégként vagy bent. A HRT 1, 2 és 3 élő adásához és a legtöbb sorozathoz ingyenes HRTi-fiók kell. '
                 'Jelszó nincs: beírod az e-mail-címedet, a HRTi levélben küld egy hatjegyű kódot, és azt is beírod. '
                 'Dobozonként egyszer kell megcsinálni.', folder=False)
    add_item('Élő tévé', url_for(m='live'), 'HRT 1–4, HRT Int. és az alkalmi csatornák, a most futó műsorral')
    add_item('Élő rádió', url_for(m='live', r='1'), 'A HRT országos, regionális és zenei adói')
    add_item('Híradók, aktuális műsorok', url_for(m='listing', l=NEWS_LISTING), 'Dnevnik 1, 2, 3, Otvoreno, Regionalni dnevnik…')
    add_item('Ajánlatok', url_for(m='rows', c='3'), 'A HRTi kezdőlapjának sorai')
    add_item('Sorozatok', url_for(m='rows', c='87'), '')
    add_item('Filmek', url_for(m='rows', c='5'), '')
    add_item('Dokumentumfilmek', url_for(m='rows', c='88'), '')
    add_item('Műfajok szerint', url_for(m='rows', c='92'), 'Az összes műfaj és alműfaj')
    add_item('Gyerekeknek (Juhuhu)', url_for(m='rows', c='11'), '')
    add_item('Rádióműsorok, podcastok', url_for(m='rows', c='79'), '')
    add_item('Keresés', url_for(m='search'), 'Cím vagy egy szava (horvátul)')
    end('files')


def rows(cat):
    d = catalog('/category_id/%s/limit/1/offset/0/limit_y/60/offset_y/0' % cat)
    n = 0
    for l in d.get('video_listings') or []:
        name = text(l.get('name'))
        if not name or name in SKIP_ROWS or l.get('listing_type') == 'cta' or not order_of(l):
            continue
        if 'programskom vodiču' in name:                       # műsorújság-találatok: nem lejátszhatók
            continue
        add_item(ROW_HU.get(name, name), url_for(m='listing', l=text(l.get('id'))), text(l.get('description')) or name)
        n += 1
    if not n:
        nothing('Itt most nincs műsor')
    end('files')


def listing(lid, offset=0):
    d = catalog('/listing_id/%s/limit/%d/offset/%d' % (lid, PAGE, offset))
    ls = d.get('video_listings') or []
    videos = d.get('videos') or []
    if not add_entries(videos, order=order_of(ls[0]) if ls else None) and not offset:
        nothing('Ez a sor most üres')
    if len(videos) >= PAGE:
        add_item('[B]Továbbiak…[/B]', url_for(m='listing', l=lid, o=offset + PAGE))
    end('tvshows')


def series(vid, season=None, offset=0):
    base = '/video_id/%s/include_listings/seasons/listing_id/-1' % vid
    seasons = []
    if not season:
        d = catalog(base + '/limit/1/offset/0')
        seasons = [l for l in d.get('video_listings') or [] if order_of(l)]
        main = (d.get('video') or [{}])[0]
        if len(seasons) > 1:
            th, fa, po = art_of(main)
            for l in seasons:
                m = re.match(r'^S(\d+)$', text(l.get('name')))
                add_item('%d. évad' % int(m.group(1)) if m else text(l.get('name')),
                         url_for(m='series', id=vid, sn=text(l.get('id'))), plot_of(main), th, fa, po)
            return end('seasons')
        if not seasons:
            nothing('Ehhez a sorozathoz most nincs elérhető rész')
            return end('episodes')
        season = text(seasons[0].get('id'))
    size = 200
    d = catalog('%s/season_id/%s/limit/%d/offset/%d' % (base, season, size, offset))
    show = raw_title((d.get('video') or [{}])[0])
    videos = d.get('videos') or []
    order = next((order_of(l) for l in d.get('video_listings') or [] if text(l.get('id')) == season), [])
    if order:
        videos = [v for v in videos if text(v.get('id')) in {text(x) for x in order}]
        videos.sort(key=lambda v: [text(x) for x in order].index(text(v.get('id'))))
    numbered = videos and all(parse_title(raw_title(v))[2] for v in videos)
    if numbered:                                                # sorozat: az első résztől; napi műsor: a legfrissebbtől
        videos.sort(key=lambda v: parse_title(raw_title(v))[1:])
    if not add_entries(videos, show):
        nothing('Ebben az évadban most nincs elérhető rész')
    if len(videos) >= size:
        add_item('[B]Továbbiak…[/B]', url_for(m='series', id=vid, sn=season, o=offset + size))
    end('episodes')


# ---------------------------------------------------------------- élő
def epg_time(t):
    """'20261231122811 +0100' -> időbélyeg (UTC)"""
    m = re.match(r'(\d{14})\s*([+-])(\d\d)(\d\d)', t or '')
    if not m:
        return 0
    v = m.group(1)
    dt = datetime(int(v[:4]), int(v[4:6]), int(v[6:8]), int(v[8:10]), int(v[10:12]), int(v[12:14]))
    off = timedelta(hours=int(m.group(3)), minutes=int(m.group(4)))
    return (dt - off if m.group(2) == '+' else dt + off).replace(tzinfo=timezone.utc).timestamp()


def now_next():
    """{csatorna: [(kezdés, vége, cím, leírás), ...]} a most futó és a következő műsorokkal"""
    out, now = {}, time.time()
    try:
        progs = request(session()['epg'], timeout=15).get('programme') or []
    except Exception as e:
        log('műsorújság: %r' % e, xbmc.LOGWARNING)
        return out
    for p in progs:
        a = p.get('@attributes') or {}
        b, e = epg_time(a.get('start')), epg_time(a.get('stop'))
        if e > now:
            out.setdefault(text(a.get('channel')), []).append((b, e, text(p.get('title')), text(p.get('desc'))))
    for v in out.values():
        v.sort()
    return out


def channels(s=None):
    d = api('channel/list', s)
    return [c for c in (d if isinstance(d, list) else list(d.values())) if isinstance(c, dict) and c.get('id')]


def hm(ts):
    return time.strftime('%H:%M', time.localtime(ts))


def live(radio=False):
    s = session()
    epg, own = now_next(), entitled(s)
    for c in channels(s):
        if bool(c.get('audio_only')) != radio:
            continue
        cid, name = text(c.get('id')), text(c.get('name'))
        prog = [p for p in epg.get(cid, []) if p[0] < time.time() + 6 * 3600]
        label, plot = '[B]%s[/B]' % name, ''
        if prog and prog[0][0] <= time.time():
            label += '  %s' % prog[0][2]
            plot = '%s–%s  %s\n%s' % (hm(prog[0][0]), hm(prog[0][1]), prog[0][2], prog[0][3])
        plot += ''.join('\n%s  %s' % (hm(p[0]), p[2]) for p in prog if p[0] > time.time())
        if ADDON.getSetting('jelzes') != 'false':
            why = []
            if not radio and s['country'] != 'HR' and cid in ('5978', '6878', '7449', '202903', '202905'):
                why.append('horvát VPN')
            if own is not None and cid not in own:
                why.append('HRTi-fiók')
            if why:
                label += '  ' + grey('(%s kell)' % ' és '.join(why))
        add_item(label, url_for(m='playlive', id=cid), plot, text(c.get('img')), folder=False, playable=True)
    end('videos')


# ---------------------------------------------------------------- keresés
def hist_load():
    return (load_json('kereses.json', []) or [])[:20]


def hist_save(items):
    save_json('kereses.json', items[:20])


def search_menu():
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def find(kind, q, limit, offset=0):
    d = catalog(SEARCH % (kind, urllib.parse.quote(q.replace('/', ' '), safe=''), limit, offset))
    # ha nincs találat, a szerver a legnézettebb műsorok listáját adja vissza: az nem találat
    return d if number(d.get('total_results')) else {}


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('HRTi – keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    n = 0
    for kind in ('serie', 'vod'):
        n += add_entries(find(kind, q, PAGE).get('videos') or [])
    eps = find('episode', q, 1)
    total = number(eps.get('total_results')) or 0
    if total:
        add_item('[B]Találatok a sorozatok részei között (%d)[/B]' % total, url_for(m='search_ep', q=q))
    if not n and not total:
        nothing('Nincs találat: %s' % q)
    end('tvshows')


def search_episodes(q, offset=0):
    videos = find('episode', q, PAGE, offset).get('videos') or []
    add_entries(videos)
    if len(videos) >= PAGE:
        add_item('[B]Továbbiak…[/B]', url_for(m='search_ep', q=q, o=offset + PAGE))
    end('episodes')


# ---------------------------------------------------------------- nemzetközi cím a feliratkeresőknek
def tmdb_key():
    """Saját kulcs, vagy a Hol nézhetem?, illetve a Magyar Stream Gyűjtő beállításaiból."""
    k = (ADDON.getSetting('tmdb_key') or '').strip()
    for aid in ('plugin.video.holnezhetem', 'plugin.video.magyarstream'):
        if not k:
            try:
                k = (xbmcaddon.Addon(aid).getSetting('tmdb_key') or '').strip()
            except Exception:
                pass
    return k


def tmdb_get(path, **params):
    params['api_key'] = tmdb_key()
    url = 'https://api.themoviedb.org/3%s?%s' % (path, urllib.parse.urlencode(params))
    req = urllib.request.Request(url, headers={'User-Agent': 'Kodi hrtihu', 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode('utf-8'))


def intl_title(v, tv):
    """A sorozat vagy film nemzetközi címe: kézzel megadott, tárolt vagy most kikeresett; {} ha nincs."""
    vid = text(v.get('id'))
    p = v.get('properties') or {}
    import cimek
    store = load_json('cimek.json', {}) or {}
    e = store.get(vid) or {}
    if e.get('kezi'):
        return {'cim': e['kezi']}
    if 't' in e and 0 <= time.time() - e['t'] < (60 if e.get('cim') else 7) * 86400:
        return e if e.get('cim') else {}
    if ADDON.getSetting('intl') == 'false' or not tmdb_key() or 'HR' in cimek.countries(text(p.get('country_of_origin'))):
        return {}
    try:
        kind = 'tv' if tv else 'movie'
        lst = load_json('tmdb_%s.json' % kind, {}) or {}
        if not 0 <= time.time() - lst.get('t', 0) < 7 * 86400:
            lst = {'t': time.time(), 'lista': cimek.hrti_list(tmdb_get, kind)}
            save_json('tmdb_%s.json' % kind, lst)
        got = cimek.find(tmdb_get, lst['lista'], raw_title(v), text(p.get('country_of_origin')), number(p.get('year')), tv)
    except Exception as ex:
        log('TMDb: %s' % type(ex).__name__, xbmc.LOGWARNING)          # a címben kulcs van: nem írjuk ki
        return {}
    store = load_json('cimek.json', {}) or {}
    store[vid] = dict(got or {}, t=time.time())
    save_json('cimek.json', store)
    log('nemzetközi cím: %s -> %s' % (raw_title(v), (got or {}).get('cim') or 'nincs biztos találat'))
    return got or {}


def edit_title(vid):
    """Kézi cím megadása (helyi menü); üresen hagyva újra magától keres."""
    store = load_json('cimek.json', {}) or {}
    now = store.get(vid) or {}
    new = xbmcgui.Dialog().input('Eredeti vagy angol cím (üresen: automatikus)', defaultt=now.get('kezi') or now.get('cim') or '')
    new = (new or '').strip()
    if new == (now.get('kezi') or now.get('cim') or '') and new:
        return
    if new:
        store[vid] = {'kezi': new}
    else:
        store.pop(vid, None)
    save_json('cimek.json', store)
    notify('A feliratkereső ezt a címet kapja: %s' % new if new else 'A címet ezután magától keresi')


# ---------------------------------------------------------------- lejátszás
def save_srt(key, srt):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except OSError:
            pass
    path = os.path.join(folder, '%s.hr.srt' % re.sub(r'\W', '', key)[:40])
    import mpdsub
    mpdsub.write(path, srt)
    return path


def announce(path, show, title, season, episode, stream):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'hrt', 'path': mpdsub.coloured(path), 'lang': 'hr', 'series': show,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}))


def hide(s, t):
    """A hibakereső adatokból kivesszük a hozzáférési jelzőket."""
    for k in ('st', 'at', 'sid', 'uuid'):
        if s.get(k):
            t = t.replace(s[k], '***')
    return t


def check_stream(s, vid, url, protected):
    """Lejátszás előtt: valódi adás-e, vagy a „nem elérhető” tábla. -> 'mpd' | 'hls'"""
    body = request(url, raw=True, timeout=20).decode('utf-8', 'replace')
    save_json('utolso_lejatszas.json', {'id': vid, 'ország': s['country'], 'vendég': s['guest'], 'cím': hide(s, url),
                                        'manifest': hide(s, body)[:3000]})
    if body.lstrip().startswith('#EXTM3U'):
        return 'hls'
    if '<MPD' not in body:
        raise RuntimeError('a HRTi nem adott lejátszható videót')
    if protected and WIDEVINE not in body.lower():
        own = entitled(s)
        if own is not None and vid not in own:
            raise NoAccess('ehhez HRTi-fiók kell – lépj be a bővítmény főmenüjének első sorában')
        if s['country'] != 'HR':
            raise NoAccess('ez csak Horvátországból nézhető – horvát VPN kell (most: %s)' % (s['country'] or '?'))
        raise NoAccess('a HRTi ezt most nem engedi lejátszani')
    return 'mpd'


def stream_item(s, title, url, drm, kind):
    li = xbmcgui.ListItem(title, path=url)
    li.setContentLookup(False)
    if kind == 'hls':                                   # rádió: titkosítatlan HLS, a Kodi saját lejátszója viszi
        li.setMimeType('application/vnd.apple.mpegurl')
        return li
    hdr = urllib.parse.urlencode({'User-Agent': UA, 'Origin': SITE, 'Referer': SITE + '/'}, quote_via=urllib.parse.quote)
    li.setMimeType('application/dash+xml')
    li.setProperty('inputstream', 'inputstream.adaptive')
    li.setProperty('inputstream.adaptive.manifest_type', 'mpd')
    li.setProperty('inputstream.adaptive.stream_headers', hdr)
    li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    lic = text((drm or {}).get('widevine_la_url'))
    if (drm or {}).get('protected') and lic:
        if lic.endswith('token='):
            lic += s['st']
        li.setProperty('inputstream.adaptive.license_type', 'com.widevine.alpha')
        li.setProperty('inputstream.adaptive.license_key', '%s|%s&Content-Type=application%%2Foctet-stream|R{SSM}|' % (lic, hdr))
    return li


def play(vid, show=''):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    s = session(force=not PREFETCH)                      # friss belépés: a VPN-váltás óta más lehet az ország
    v = (catalog('/video_id/%s/include_listings/none' % vid).get('video') or [{}])[0]
    name, season, ep = parse_title(raw_title(v))
    sid = text(v.get('serie_id'))
    cc, main = captions(v), v
    look = not cc and not PREFETCH and not v.get('audio_only')        # nincs horvát felirat: a feliratkereső segíthet
    if ep and sid and (look or not show):
        try:
            main = (catalog('/video_id/%s/include_listings/none' % sid).get('video') or [{}])[0]
            show = show or raw_title(main)
        except Exception as e:
            log('sorozatcím: %r' % e, xbmc.LOGWARNING)
            look = False
    title = (episode_name(name, show) or name) if ep else name
    url, drm, kind = '', {}, 'mpd'
    if not PREFETCH:
        d = api('video/get_streaming_url|/video_id/%s/asset_type/Movie' % vid, s)
        url, drm = text(d.get('url')).replace('{TOKEN}', s['st']), d.get('drm') or {}
        if not url.startswith('http'):
            raise RuntimeError('ehhez a műsorhoz nincs lejátszható videó')
        kind = check_stream(s, vid, url, drm.get('protected'))
    li = stream_item(s, name, url, drm, kind)
    tag = li.getVideoInfoTag()
    tag.setTitle(title)
    tag.setPlot(plot_of(v))
    intl = intl_title(main, bool(ep)) if look and (ep or not sid) else {}
    if not ep and intl:
        tag.setMediaType('movie')
        tag.setOriginalTitle(intl['cim'])
        if number(intl.get('ev')):
            tag.setYear(number(intl['ev']))
        if intl.get('imdb'):
            tag.setUniqueIDs({'imdb': intl['imdb'], 'tmdb': str(intl['id'])}, 'imdb')
    if ep:
        tag.setMediaType('episode')
        # sorozatnál csak a cím, évad, rész megy: a sorozat azonosítóját a keresők a részének vennék
        tag.setTvShowTitle(intl.get('cim') or show)
        tag.setSeason(season)
        tag.setEpisode(ep)
    if ADDON.getSetting('subs') != 'false':
        import mpdsub
        for c in cc[:2]:
            try:
                cues = mpdsub.vtt_cues(request(c['file'], raw=True).decode('utf-8-sig', 'replace').replace('\r\n', '\n'))
                if cues:
                    path = save_srt(vid, mpdsub.to_srt(cues))
                    li.setSubtitles([path])
                    announce(path, show if ep else '', title, season, ep, url)
                    break
            except Exception as ex:
                log('felirat: %r' % ex, xbmc.LOGWARNING)
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def play_live(cid):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    s = session(force=True)
    c = next((x for x in channels(s) if text(x.get('id')) == cid), None)
    if not c or not text(c.get('url')).startswith('http'):
        raise RuntimeError('ez a csatorna most nem elérhető')
    url = text(c['url']).replace('{TOKEN}', s['st'])
    drm = c.get('drm') or {}
    li = stream_item(s, text(c.get('name')), url, drm, check_stream(s, cid, url, drm.get('protected')))
    li.setArt({'thumb': text(c.get('img')), 'icon': text(c.get('img'))})
    li.getVideoInfoTag().setTitle(text(c.get('name')))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


# ---------------------------------------------------------------- beállítások gombjai
def do_login():
    """Jelszó nélküli belépés: e-mail-cím, majd a levélben kapott kód (mint a weboldalon)."""
    dlg = xbmcgui.Dialog()
    last = text((load_json('email.json', {}) or {}).get('email'))
    email = (dlg.input('HRTi – az e-mail-címed', defaultt=last) or '').strip()
    if not email:
        return
    if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
        return dlg.ok('HRTi', 'Ez nem érvényes e-mail-cím: %s' % email)
    save_json('email.json', {'email': email})
    uuid = new_uuid()
    c, sid, base = identify(uuid)
    u = request(login_url(base, sid), {'email': email, 'auto_login': 'false'}, 'POST')
    if text(u.get('message')) == 'registration_required':
        return dlg.ok('HRTi', 'Ezzel a címmel még nincs HRTi-fiók:\n%s\nElőbb regisztrálj a hrti.hrt.hr oldalon.' % email)
    if text(u.get('message')) != 'verification_code_sent':
        raise RuntimeError('a HRTi nem küldött kódot (%s)' % (text(u.get('message')) or 'ismeretlen válasz')[:60])
    head = 'A levélben kapott 6 jegyű kód'
    for attempt in range(3):
        code = re.sub(r'\D', '', dlg.input(head, type=xbmcgui.INPUT_NUMERIC) or '')
        if not code:
            return notify('A belépés megszakítva')
        try:
            u = request(login_url(base, sid), {'email': email, 'verification_code': code, 'auto_login': 'false'}, 'POST')
        except HttpError as e:
            log('kód: %s' % e, xbmc.LOGWARNING)
            u = {}
        if text(u.get('session_token')) and text(u.get('is_demo_user')) != '1':
            break
        head = 'Hibás vagy lejárt kód – próbáld újra'
    else:
        return dlg.ok('HRTi', 'A belépés nem sikerült. A kód 5 percig érvényes; kezdd újra, és az új levélben lévő kódot írd be.')
    save_json('fiok.json', {'uuid': uuid, 'tok': text(u['session_token']), 'st': text(u.get('secure_streaming_token')),
                            'partner': text(u.get('partner_id')), 'email': email})
    s = session(force=True)
    dlg.ok('HRTi', 'Sikeres belépés, ezen a dobozon többet nem kell.\nA HRTi szerint most itt vagy: %s' % (s['country'] or '?'))
    xbmc.executebuiltin('Container.Refresh')


def do_logout():
    if not (load_json('fiok.json', {}) or {}).get('tok'):
        return notify('Nem vagy belépve')
    try:
        s = session()
        request('%s/user/logout/session_id/%s/access_token/%s/format/json' % (s['base'], s['sid'], s['at']), {}, 'POST')
    except Exception as e:
        log('kijelentkezés: %r' % e, xbmc.LOGWARNING)
    remove('fiok.json', 'munkamenet.json')
    notify('Kijelentkeztél a HRTi-ből')
    xbmc.executebuiltin('Container.Refresh')


def show_debug():
    txt = ''
    for fname, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(fname), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('HRTi – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


# ---------------------------------------------------------------- belépési pont
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    off = number(p.get('o')) or 0
    try:
        if not m:
            root()
        elif m == 'rows':
            rows(p['c'])
        elif m == 'listing':
            listing(p['l'], off)
        elif m == 'series':
            series(p['id'], p.get('sn'), off)
        elif m == 'live':
            live(p.get('r') == '1')
        elif m == 'search':
            search_menu()
        elif m == 'search_new':
            search()
        elif m == 'search_q':
            search(p['q'])
        elif m == 'search_ep':
            search_episodes(p['q'], off)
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
        elif m == 'login':
            do_login()
        elif m == 'logout':
            do_logout()
        elif m == 'cim':
            edit_title(p['id'])
        elif m == 'debug':
            show_debug()
        elif m == 'reset':
            remove('munkamenet.json', 'jogosultsag.json', 'utolso_hiba.txt', 'utolso_lejatszas.json')
            notify('A tárolt adatokat töröltem (a belépésed megmaradt)')
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        if PREFETCH:
            return
        if isinstance(e, NoAccess):
            xbmcgui.Dialog().ok('HRTi', str(e)[:1].upper() + str(e)[1:] + '.')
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
        elif m not in ('hist_del', 'hist_clear', 'noop', 'debug', 'reset', 'login', 'logout', 'cim'):
            log(tb, xbmc.LOGERROR)
            add_item('[COLOR red]Hiba: %s[/COLOR]' % str(e)[:120], url_for(m='debug'), tb[-1500:], folder=False)
            end()


sys_argv, HANDLE = ['plugin://plugin.video.hrtihu/'], -1
