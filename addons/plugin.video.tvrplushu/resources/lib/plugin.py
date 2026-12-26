# -*- coding: utf-8 -*-
"""TVR+ – a Román Televízió archívuma és élő adásai (tvrplus.ro).

Katalógus: api.dejacast.com/api/v2 (bejelentkezés nélkül is olvasható).
Lejátszás: a TVR+ csak bejelentkezett felhasználónak ad videócímet; a felhasználó a saját
e-mail-címét és jelszavát a kiegészítő beállításaiban adja meg, a kiegészítő azzal jelentkezik be.
Külön csoportban a magyar adás („Magyaradás az egyesen”) és a TVR Kolozsvár / Marosvásárhely élő adása.
"""
import json
import os
import re
import time
import urllib.parse
import uuid

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

# ---- Magyar felirat előfordítás: „mfprefetch=1” esetén nincs lejátszás, a rész feliratát csak
# bejelentjük (magyarfelirat.prefetch), így a fordító a következő részt előre lefordíthatja.
import sys as _mf_sys
if len(_mf_sys.argv) > 2 and 'mfprefetch=1' in str(_mf_sys.argv[2]):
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
ADDON_ID = 'plugin.video.tvrplushu'
ICON = ADDON.getAddonInfo('icon')
API = 'https://api.dejacast.com/api/v2'
CDN = 'https://i.cdn.dejacast.com/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
HUN_SHOWS = [('magyoadas-az-egyes-maghiara-de-pe-1', 'Magyaradás az egyesen (TVR 1)')]
HUN_LIVE = [('tvrcluj', 'TVR Cluj (Kolozsvár)'), ('tvrtargumures', 'TVR Târgu Mureș (Marosvásárhely)')]


def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('TVR+', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def profile_path(name):
    folder = xbmcvfs.translatePath(PROFILE)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


def pic(path):
    if not path:
        return ''
    return path if path.startswith('http') else CDN + path.lstrip('/')


# ---------------------------------------------------------------- hálózat és bejelentkezés
class ApiError(Exception):
    def __init__(self, code, msg):
        Exception.__init__(self, msg)
        self.code = code


def device_id():
    p = profile_path('eszkoz.txt')
    try:
        with open(p) as f:
            d = f.read().strip()
            if d:
                return d
    except Exception:
        pass
    d = str(uuid.uuid4())
    with open(p, 'w') as f:
        f.write(d)
    return d


def load_session():
    try:
        with open(profile_path('munkamenet.json'), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_session(s):
    with open(profile_path('munkamenet.json'), 'w', encoding='utf-8') as f:
        json.dump(s, f)


BASE_HEADERS = {'Accept': 'application/json, text/plain, */*', 'X-Platform-Slug': 'tvrplus', 'X-Device-OS': 'web',
                'X-Device-Language': 'ro', 'X-App-Version': '1.0.0', 'User-Agent': UA,
                'Origin': 'https://tvrplus.ro', 'Referer': 'https://tvrplus.ro/'}
_PLATFORM = {}


def platform_session():
    """A webes lejátszó is így kezd: a /platform válaszában kapott munkamenet-azonosítót küldi minden kérésben."""
    if _PLATFORM.get('sid'):
        return _PLATFORM['sid']
    p = profile_path('platform.json')
    try:
        with open(p) as f:
            d = json.load(f)
        if time.time() - d.get('at', 0) < 6 * 3600 and d.get('sid'):
            _PLATFORM['sid'] = d['sid']
            return d['sid']
    except Exception:
        pass
    import requests
    try:
        r = requests.get(API + '/platform', headers=BASE_HEADERS, timeout=20)
        sid = (r.json() or {}).get('session_id') if r.status_code == 200 else None
        log('platform -> %s' % r.status_code)
    except Exception as e:
        log('platform: %r' % e)
        sid = None
    if sid:
        _PLATFORM['sid'] = sid
        with open(p, 'w') as f:
            json.dump({'sid': sid, 'at': time.time()}, f)
    return sid


def headers(sess=None):
    """A böngészőben bevált fejlécek (Origin is) és a szervertől kapott munkamenet-azonosító."""
    h = dict(BASE_HEADERS)
    sid = (sess or {}).get('session_id') or platform_session()
    if sid:
        h['X-Session-ID'] = str(sid)
    if sess and sess.get('token'):
        h['Authorization'] = 'Bearer %s' % sess['token']
        if sess.get('profile_id'):
            h['X-Profile-ID'] = str(sess['profile_id'])
    return h


def call(path, params=None, method='get', body=None, auth=False):
    import requests
    sess = load_session() if auth else None
    url = API + path
    if method == 'get':
        r = requests.get(url, params=params, headers=headers(sess), timeout=30)
    else:
        r = requests.post(url, json=body, headers=dict(headers(sess), **{'Content-Type': 'application/json'}), timeout=30)
    log('%s %s -> %s' % (method.upper(), path, r.status_code))
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code == 400 and isinstance(d, dict) and d.get('error_code') == 'invalid_headers':
        try:
            os.remove(profile_path('platform.json'))
        except OSError:
            pass
        _PLATFORM.clear()
        log('invalid_headers: %s' % sorted(headers(sess).keys()), xbmc.LOGWARNING)
        slim = headers(sess)                       # friss munkamenet-azonosítóval még egyszer
        if method == 'get':
            r = requests.get(url, params=params, headers=slim, timeout=30)
        else:
            r = requests.post(url, json=body, headers=dict(slim, **{'Content-Type': 'application/json'}), timeout=30)
        try:
            d = r.json()
        except ValueError:
            d = {}
    if r.status_code >= 400:
        log('%s %s -> %s %s' % (method.upper(), path, r.status_code, str(d)[:200]), xbmc.LOGWARNING)
        msg = d.get('error') or d.get('message') or ('HTTP %s' % r.status_code) if isinstance(d, dict) else 'HTTP %s' % r.status_code
        raise ApiError(r.status_code, str(msg))
    return d


def login(force=False):
    """Bejelentkezés a beállításokban megadott saját fiókkal; a jelszót sehova nem írjuk ki."""
    sess = load_session()
    if sess.get('token') and not force:
        return sess
    email = (ADDON.getSetting('email') or '').strip()
    pw = ADDON.getSetting('password') or ''
    if not email or not pw:
        raise RuntimeError('a lejátszáshoz add meg a TVR+ e-mail-címedet és jelszavadat a beállításokban')
    try:
        d = call('/customer/auth', method='post', body={'email': email, 'password': pw})
    except ApiError as e:
        raise RuntimeError('a TVR+ bejelentkezés nem sikerült: %s' % e)
    data = d.get('data') if isinstance(d.get('data'), dict) else d
    token = data.get('token') or data.get('access_token') or (data.get('session') or {}).get('token')
    if not token:
        log('bejelentkezési válasz kulcsai: %s' % sorted(data.keys()), xbmc.LOGWARNING)
        raise RuntimeError('a TVR+ bejelentkezés váratlan választ adott')
    sess = {'token': token, 'profile_id': data.get('profile_id') or data.get('profileId'),
            'session_id': data.get('session_id'), 'at': time.time()}
    save_session(sess)
    if not sess.get('profile_id'):
        try:
            cust = call('/customer', auth=True)
            cust = cust.get('data') if isinstance(cust.get('data'), dict) else cust
            profs = cust.get('profiles') or []
            if profs:
                sess['profile_id'] = profs[0].get('id')
                save_session(sess)
        except Exception as e:
            log('profil: %r' % e)
    log('TVR+ bejelentkezés rendben')
    return sess


def authed(path):
    login()
    try:
        return call(path, auth=True)
    except ApiError as e:
        if e.code in (401, 403):
            login(force=True)
            return call(path, auth=True)
        raise


# ---------------------------------------------------------------- listaelemek
def add_item(label, url, plot='', thumb='', fanart='', folder=True, playable=False, info=None, cm=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': thumb or ICON, 'thumb': thumb or ICON, 'fanart': fanart or thumb, 'poster': thumb or ICON})
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot or '')
    if (info or {}).get('duration'):
        tag.setDuration(int(info['duration']))
    if playable:
        li.setProperty('IsPlayable', 'true')
    if cm:
        li.addContextMenuItems(cm)
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def secs(length):
    try:
        h, m, s = [int(x) for x in (length or '').split(':')]
        return h * 3600 + m * 60 + s
    except Exception:
        return None


def add_show_item(it):
    slug = it.get('slug')
    if not slug:
        return
    add_item(it.get('name') or slug, url_for(m='show', s=slug, n=it.get('name') or ''), it.get('description') or '',
             pic(it.get('poster_art_image') or it.get('thumbnail')))


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'TVR 1, 2, 3, Info, Cultural, regionális stúdiók…')
    add_item('[B]Magyar adások[/B]', url_for(m='hun'), 'Magyaradás az egyesen, TVR Kolozsvár és Marosvásárhely élőben')
    add_item('Válogatások', url_for(m='home'), 'A TVR+ kezdőlapjának sorai: hírek, archívum, sorozatok, dokumentumfilmek…')
    add_item('Keresés', url_for(m='search'), 'Román (vagy magyar) cím vagy egy szava, előzményekkel')
    if not ADDON.getSetting('email'):
        add_item(grey('A lejátszáshoz add meg a TVR+ fiókodat a beállításokban'), url_for(m='settings'), folder=False)
    end('files')


def live():
    home = call('/pages/home')
    for w in (home.get('layout') or {}).get('widgets') or []:
        if w.get('content_type') == 'live':
            for it in w.get('items') or []:
                slug = it.get('stream_slug') or it.get('slug')
                label = '[B]%s[/B]' % it.get('name', slug)
                if it.get('now_playing'):
                    label += ' – ' + it['now_playing']
                add_item(label, url_for(m='live_play', s=slug, n=it.get('name', slug)), '', pic(it.get('poster_art_image')),
                         folder=False, playable=True)
    end('videos')


def hun():
    for slug, name in HUN_LIVE:
        add_item('[B]%s – élő[/B]' % name, url_for(m='live_play', s=slug, n=name), '', folder=False, playable=True)
    for slug, name in HUN_SHOWS:
        add_item(name, url_for(m='show', s=slug, n=name))
    end('files')


def home():
    d = call('/pages/home')
    for w in (d.get('layout') or {}).get('widgets') or []:
        if w.get('content_type') == 'show' and w.get('items') and w.get('id'):
            title = (w.get('title') or '').strip(' |') or 'Válogatás'
            add_item('%s %s' % (title, grey('(%d)' % len(w['items']))), url_for(m='widget', w=w['id'], t=title))
    end('files')


def widget(wid, offset=0):
    offset = int(offset)
    d = call('/widgets/%s/items' % wid, {'offset': offset, 'limit': 50})
    items = d.get('items') or d.get('data') or []
    for it in items:
        add_show_item(it)
    if len(items) >= 50:
        add_item('[B]Továbbiak »[/B]', url_for(m='widget', w=wid, o=offset + 50))
    end('tvshows')


def show(slug, name, page=1, season=''):
    page = int(page)
    sh = call('/shows/%s' % slug)
    seasons = sh.get('seasons') or []
    if seasons and not season:
        for s in seasons:
            add_item(s.get('name') or s.get('title') or 'Sezonul %s' % s.get('number', ''),
                     url_for(m='show', s=slug, n=name, se=s.get('id')))
        end('files')
        return
    params = {'filter[show.slug]': slug, 'page': page}
    if season:
        params['filter[season_id]'] = season
    if sh.get('content_order') in ('newest_first', 'oldest_first'):
        params['content_order'] = sh['content_order']
    d = call('/videos', params)
    for v in d.get('data') or []:
        uid = v.get('uuid') or v.get('guid')
        if not uid:
            continue
        date = (v.get('published_at') or '')[:10]
        title = v.get('title') or ''
        add_item(title, url_for(m='play', i=uid, n=name, t=title), ('[B]%s[/B]\n' % date if date else '') + (v.get('description') or ''),
                 pic(v.get('thumbnail')), folder=False, playable=True, info={'duration': secs(v.get('length'))})
    meta = d.get('meta') or {}
    if meta.get('current_page') and meta.get('last_page') and meta['current_page'] < meta['last_page']:
        add_item('[B]Régebbi adások »[/B] %s' % grey('(%d / %d)' % (page + 1, meta['last_page'])),
                 url_for(m='show', s=slug, n=name, p=page + 1, se=season))
    if not d.get('data'):
        add_item(grey('Ehhez a műsorhoz most nincs nézhető adás.'), url_for(m='noop'), folder=False)
    end('episodes')


# ---------------------------------------------------------------- keresés
def hist_load():
    try:
        with open(profile_path('keresesek.json'), encoding='utf-8') as f:
            return [h for h in json.load(f) if isinstance(h, str)]
    except Exception:
        return []


def hist_save(items):
    with open(profile_path('keresesek.json'), 'w', encoding='utf-8') as f:
        json.dump(items[:40], f, ensure_ascii=False)


def search_menu():
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Román vagy magyar cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('TVR+ keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    d = call('/pages/search', {'q': q})
    n = 0
    for w in (d.get('layout') or {}).get('widgets') or []:
        for it in w.get('items') or []:
            add_show_item(it)
            n += 1
    if not n:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('tvshows')


# ---------------------------------------------------------------- lejátszás
def stream_url(d):
    data = d.get('data') if isinstance(d, dict) else d
    if isinstance(data, dict):
        data = data.get('url') or data.get('playback_url') or data.get('dataPlayurl') or ''
    return data if isinstance(data, str) and data.startswith('http') else ''


def stream_item(url, title, live=False):
    li = xbmcgui.ListItem(title, path=url)
    li.setContentLookup(False)
    if '.m3u8' in url and has_addon('inputstream.adaptive'):
        li.setMimeType('application/vnd.apple.mpegurl')
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.manifest_type', 'hls')
        hdr = urllib.parse.urlencode({'User-Agent': UA})
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    if live:
        li.setProperty('IsLive', 'true')
    return li


def save_debug(d):
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def play(uid, show_name, title):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    d = authed('/videos/%s/playback' % uid)
    save_debug(d)
    url = stream_url(d)
    if not url:
        raise RuntimeError('a TVR+ nem adott lejátszási címet (részletek: beállítások → utolsó lejátszás)')
    li = stream_item(url, title or show_name)
    li.getVideoInfoTag().setTitle(title or show_name)
    if '.m3u8' in url:     # ha az adásban román felirat van, a fordító kiolvassa
        xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
            'addon': ADDON_ID, 'kind': 'tvr', 'path': '', 'hls': url, 'lang': 'ro', 'series': show_name or title,
            'season': None, 'episode': None, 'title': title, 'stream': url, 'ts': time.time()}))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def live_play(slug, name):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    d = authed('/publishers/%s/live' % slug)
    save_debug(d)
    url = stream_url(d)
    if not url:
        raise RuntimeError('a TVR+ nem adott élő címet (részletek: beállítások → utolsó lejátszás)')
    xbmcplugin.setResolvedUrl(HANDLE, True, stream_item(url, name, live=True))


def show_debug():
    txt = ''
    for fname, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(fname), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('TVR+ – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


def logout():
    save_session({})
    notify('Kijelentkezve; a következő lejátszásnál újra bejelentkezik')


# ---------------------------------------------------------------- belépési pont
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
        elif m == 'hun':
            hun()
        elif m == 'home':
            home()
        elif m == 'widget':
            widget(p['w'], p.get('o', 0))
        elif m == 'show':
            show(p['s'], p.get('n', ''), p.get('p', 1), p.get('se', ''))
        elif m == 'search':
            search_menu()
        elif m == 'search_new':
            search()
        elif m == 'search_q':
            search(p['q'])
        elif m == 'hist_del':
            hist_save([h for h in hist_load() if h != p['q']])
            xbmc.executebuiltin('Container.Refresh')
        elif m == 'hist_clear':
            hist_save([])
            xbmc.executebuiltin('Container.Refresh')
        elif m == 'play':
            play(p['i'], p.get('n', ''), p.get('t', ''))
        elif m == 'live_play':
            live_play(p['s'], p.get('n', ''))
        elif m == 'settings':
            ADDON.openSettings()
        elif m == 'logout':
            logout()
        elif m == 'debug':
            show_debug()
    except Exception as e:
        log('hiba (%s): %s' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:100], 8000, err=True)
        try:
            with open(profile_path('utolso_hiba.txt'), 'w', encoding='utf-8') as f:
                f.write('%s\nművelet: %s\nhiba: %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), m, e))
        except Exception:
            pass
        if m in ('play', 'live_play'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('hist_del', 'hist_clear', 'noop', 'debug', 'settings', 'logout'):
            import traceback
            tb = traceback.format_exc()
            try:
                with open(profile_path('utolso_hiba.txt'), 'w', encoding='utf-8') as f:
                    f.write(tb)
            except Exception:
                pass
            add_item('[COLOR red]Hiba: %s[/COLOR]' % str(e)[:120], url_for(m='debug'), tb[-1500:], folder=False)
            end()


sys_argv, HANDLE = ['plugin://plugin.video.tvrplushu/'], -1
