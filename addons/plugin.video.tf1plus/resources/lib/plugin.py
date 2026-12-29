# -*- coding: utf-8 -*-
"""TF1+ – a TF1-csoport (TF1, TMC, TFX, TF1 Séries Films, LCI) élő adásai és archívuma.

A lejátszáshoz TF1+ fiók kell (e-mail + jelszó a beállításokban) és francia IP-cím (VPN).
A videók Widevine-védelműek: az inputstream.adaptive és a Widevine kell hozzájuk (Androidon megvan).
Ha a műsorhoz van francia felirat, betölti, és jelzi a „Magyar felirat automatikusan”
szolgáltatásnak, amely magyarra fordítja.

Az API-hívások a Catch-up TV & More (GPL) TF1+ moduljában dokumentált végpontokra épülnek.
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request
import http.cookiejar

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
ADDON_ID = 'plugin.video.tf1plus'
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
ROOT = 'https://www.tf1.fr'
GRAPHQL = ROOT + '/graphql/web'
SMARTTV = 'https://smart-tv.tf1.fr/catalog/fr-fr/smarttv'
MEDIAINFO = 'https://mediainfo.tf1.fr/mediainfocombo/%s'
LICENSE_FALLBACK = 'https://drm-wide.tf1.fr/proxy?id=%s'
GIGYA_KEY = '3_hWgJdARhz_7l1oOp3a8BDLoR9cuWZpUaKG4aqF7gum9_iK3uTZ2VlDBl8ANf8FVk'
GIGYA_LOGIN = 'https://compte.tf1.fr/accounts.login'
GIGYA_BOOT = 'https://compte.tf1.fr/accounts.webSdkBootstrap'
TOKEN_URL = ROOT + '/token/gigya/web'
CONSENTS = ["1", "2", "3", "4", "10001", "10003", "10005", "10007", "10013", "10015", "10017", "10019", "10009",
            "10011", "13002", "13001", "10004", "10014", "10016", "10018", "10020", "10010", "10012", "10006",
            "10008"]
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/tf1plus/'

CHANNELS = [('tf1', 'TF1'), ('tmc', 'TMC'), ('tfx', 'TFX'), ('tf1-series-films', 'TF1 Séries Films'),
            ('lci', 'LCI')]
VIDEO_TYPES = [('REPLAY', 'Teljes adások (Replay)'), ('EXTRACT', 'Részletek (Extraits)'),
               ('BONUS', 'Exkluzív / bónusz')]
CTX = {'persona': 'PERSONA_2', 'application': 'WEB', 'device': 'DESKTOP', 'os': 'WINDOWS'}


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('TF1+', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def profile_path(name):
    folder = xbmcvfs.translatePath(PROFILE)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


_JAR = http.cookiejar.CookieJar()
_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_JAR))


def request(url, data=None, headers=None, timeout=25, raw=False):
    h = {'User-Agent': UA, 'Referer': ROOT + '/'}
    h.update(headers or {})
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode('utf-8')
        h.setdefault('Content-Type', 'application/x-www-form-urlencoded')
    elif isinstance(data, str):
        data = data.encode('utf-8')
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        body = e.read()
        if raw:
            return body
        try:
            return json.loads(body.decode('utf-8', 'replace'))
        except ValueError:
            raise RuntimeError('HTTP %d' % e.code)
    if raw:
        return body
    return json.loads(body.decode('utf-8', 'replace'))


def gql(qid, variables, base=GRAPHQL):
    url = '%s?%s' % (base, urllib.parse.urlencode({'id': qid, 'variables': json.dumps(variables)}))
    d = request(url, headers={'content-type': 'application/json', 'Referer': ROOT + '/programmes-tv'})
    if not isinstance(d, dict) or 'data' not in d:
        raise RuntimeError('a TF1+ katalógus most nem válaszol (lehet, hogy francia VPN kell)')
    return d['data']


def add_item(label, url, plot='', icon=None, fanart=None, folder=True, playable=False, duration=None,
             date=None, cm=None):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON, 'fanart': fanart or icon or ''})
    tag = li.getVideoInfoTag()
    tag.setTitle(re.sub(r'\[/?[A-Z]+[^\]]*\]', '', label))
    tag.setPlot(plot or '')
    if duration:
        try:
            tag.setDuration(int(duration))
        except Exception:
            pass
    if date:
        try:
            tag.setFirstAired(date)
        except Exception:
            pass
    if playable:
        li.setProperty('IsPlayable', 'true')
    if cm:
        li.addContextMenuItems(cm)
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def _img(d, *path):
    try:
        for p in path:
            d = d[p]
        return d
    except Exception:
        return None


# ---------------------------------------------------------------- bejelentkezés
def token(force=False):
    """TF1+ hozzáférési token (egy órára eltároljuk, hogy ne kelljen mindig belépni)."""
    cache = profile_path('token.json')
    if not force:
        try:
            with open(cache, encoding='utf-8') as f:
                t = json.load(f)
            if time.time() - t.get('ts', 0) < 3000 and t.get('token'):
                return t['token']
        except Exception:
            pass
    email, password = ADDON.getSetting('email').strip(), ADDON.getSetting('password')
    if not email or not password:
        xbmcgui.Dialog().ok('TF1+', 'A lejátszáshoz add meg a TF1+ fiókod e-mail-címét és jelszavát a '
                                    'beállításokban.\n\nA Google-gombbal létrehozott fióknak nincs TF1-jelszava: '
                                    'a tf1.fr-en a „Mot de passe oublié” linkkel adhatsz neki egyet.')
        ADDON.openSettings()
        raise RuntimeError('nincs megadva TF1+ fiók')
    request('%s?%s' % (GIGYA_BOOT, urllib.parse.urlencode({
        'apiKey': GIGYA_KEY, 'pageURL': ROOT + '/', 'sd': 'js_latest', 'sdkBuild': '13987', 'format': 'json'})))
    login = request(GIGYA_LOGIN, {
        'loginID': email, 'password': password, 'sessionExpiration': 31536000, 'targetEnv': 'jssdk',
        'include': 'identities-all,data,profile,preferences,', 'includeUserInfo': 'true',
        'loginMode': 'standard', 'lang': 'fr', 'APIKey': GIGYA_KEY, 'sdk': 'js_latest', 'authMode': 'cookie',
        'pageURL': ROOT, 'sdkBuild': 13987, 'format': 'json'})
    info = login.get('userInfo') if isinstance(login, dict) else None
    if not info:
        msg = (login or {}).get('errorDetails') or (login or {}).get('errorMessage') or 'ismeretlen hiba'
        raise RuntimeError('nem sikerült belépni: %s' % msg)
    body = json.dumps({'uid': info['UID'], 'signature': info['UIDSignature'],
                       'timestamp': int(info['signatureTimestamp']), 'consent_ids': CONSENTS})
    t = request(TOKEN_URL, body, headers={'content-type': 'application/json'})
    tok = (t or {}).get('token')
    if not tok:
        raise RuntimeError('a TF1+ nem adott hozzáférést')
    with open(cache, 'w', encoding='utf-8') as f:
        json.dump({'ts': time.time(), 'token': tok}, f)
    return tok


# ---------------------------------------------------------------- katalógus
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'TF1, TMC, TFX, TF1 Séries Films, LCI')
    for cid, name in CHANNELS:
        add_item(name, url_for(m='categories', ch=cid), '%s – műsorok kategóriánként' % name)
    add_item('Összes műsor', url_for(m='categories', ch='all'), 'A TF1+ teljes kínálata kategóriánként')
    add_item('[B]Keresés[/B]', url_for(m='search'), 'Műsorok és videók keresése, korábbi keresésekkel')
    add_item(grey('Beállítások (TF1+ fiók)'), url_for(m='settings'), 'E-mail-cím és jelszó', folder=False)
    add_item(grey('Hibakereső: az utolsó lejátszás adatai'), url_for(m='debug'),
             'Ha egy videó nem indul vagy nincs felirata, ebből látszik, mit adott a TF1+', folder=False)
    end('files')


def live_menu():
    for cid, name in CHANNELS:
        add_item(name, url_for(m='play_live', ch=cid), '%s élő adás (francia VPN kell)' % name,
                 folder=False, playable=True)
    end('files')


def categories(ch):
    data = gql('909c68c0', {})
    add_item('[B]Minden műsor[/B]', url_for(m='programs', ch=ch, c=''), '')
    for key in data:
        cat = data[key] or {}
        if isinstance(cat, dict) and cat.get('label'):
            add_item(cat['label'], url_for(m='programs', ch=ch, c=cat.get('id', '')), '')
    end('files')


def _programs(ch):
    out = []
    for page in range(10 if ch == 'all' else 1):
        v = {'context': CTX, 'filter': {'channel': '' if ch == 'all' else ch}, 'offset': page, 'limit': 500}
        items = gql('483ce0f', v)['programs']['items']
        out += items
        if len(items) < 500:
            break
    return out


def add_programs(items, cat=None):
    n = 0
    for p in items:
        if cat and not any(cat in (c.get('id') or '') for c in p.get('categories') or []):
            continue
        n += 1
        img = _img(p, 'decoration', 'image', 'sources', 0, 'url')
        bg = _img(p, 'decoration', 'background', 'sources', 0, 'url')
        add_item(p.get('name', ''), url_for(m='program', s=p['slug'], i=p['id'], n=p.get('name', '')),
                 _img(p, 'decoration', 'description') or '', img, bg)
    return n


def programs(ch, cat):
    if not add_programs(sorted(_programs(ch), key=lambda p: (p.get('name') or '').lower()), cat):
        add_item(grey('Ebben a kategóriában nincs műsor'), url_for(m='noop'), folder=False)
    end('tvshows')


def program(slug, pid, name):
    for vtype, label in VIDEO_TYPES:
        add_item(label, url_for(m='videos', s=slug, i=pid, n=name, t=vtype, o=0), name)
    end('files')


def seasons(slug, pid, name):
    """Évadok (a Replay-listák), ha a műsornak vannak; különben []."""
    try:
        d = request('%s?%s' % (SMARTTV, urllib.parse.urlencode({
            'id': '379fec96081ab1a2', 'variables': json.dumps({'programId': pid})})),
            headers={'content-type': 'application/json'})
        prog = d['data']['programById']
    except Exception as e:
        log('évadok: %r' % e, xbmc.LOGWARNING)
        return []
    out = []
    for sec in prog.get('editorialSections') or []:
        for lst in sec.get('lists') or []:
            out.append((lst.get('id'), lst.get('total') or 50, _img(lst, 'decoration', 'label') or 'Évad'))
        if out:
            break
    return out


def videos(slug, pid, name, vtype, offset):
    if vtype == 'REPLAY' and offset == 0:
        ss = seasons(slug, pid, name)
        if ss:
            for lid, total, label in ss:
                add_item(label, url_for(m='season', s=slug, l=lid, n=name, tt=total), name)
            return end('seasons')
    d = gql('a6f9cf0e', {'programSlug': slug, 'offset': offset, 'limit': 20,
                         'sort': {'type': 'DATE', 'order': 'DESC'}, 'types': [vtype]})
    items = d['programBySlug']['videos']['items']
    for v in items:
        add_video(v, name)
    if not items:
        add_item(grey('Itt nincs videó'), url_for(m='noop'), folder=False)
    if len(items) == 20:
        add_item('[B]Továbbiak »[/B]', url_for(m='videos', s=slug, i=pid, n=name, t=vtype, o=offset + 1))
    end('episodes')


def season(slug, lid, name, total):
    d = gql('76bc5c35edb166fa637a6c6686cb05c7140d2a8b',
            {'programSlug': slug, 'listId': lid, 'offset': 0, 'limit': int(total)})
    n = 0
    for sec in d['programBySlug']['editorialSections']:
        for it in (sec.get('listById') or {}).get('items') or []:
            v = it.get('video') or {}
            if v:
                v.setdefault('_image', _img(it, 'image', 'sourcesWithScales', 0, 'url'))
                add_video(v, name)
                n += 1
    if not n:
        add_item(grey('Itt nincs videó'), url_for(m='noop'), folder=False)
    end('episodes')


def _se(text):
    m = re.search(r'[Ss](?:aison)?\s*(\d{1,2})\s*[,.-]?\s*[EÉée](?:pisode|p\.?)?\s*(\d{1,3})', text or '')
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r'[EÉ]pisode\s*(\d{1,3})', text or '', re.I)
    return (None, int(m.group(1))) if m else (None, None)


def add_video(v, show):
    dec = v.get('decoration') or {}
    title = dec.get('label') or ''
    img = v.get('_image') or _img(dec, 'images', 1, 'sources', 0, 'url') or _img(dec, 'images', 0, 'sources', 0, 'url')
    plot = dec.get('summary') or dec.get('description') or ''
    dur = _img(v, 'playingInfos', 'duration')
    date = (v.get('date') or '')[:10]
    s, e = _se(title)
    add_item(title, url_for(m='play', v=v['id'], n=show, t=title, s=s or '', e=e or ''), plot, img,
             folder=False, playable=True, duration=dur, date=date)


# ---------------------------------------------------------------- keresés (előzményekkel)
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
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Műsor vagy videó keresése')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('TF1+ keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    n = add_programs(gql('e78b188', {'query': q, 'offset': 0, 'limit': 100})['searchPrograms']['items'])
    for v in gql('b2dc9439', {'query': q, 'offset': 0, 'limit': 100})['searchVideos']['items']:
        add_video(v, '')
        n += 1
    if not n:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('videos')


# ---------------------------------------------------------------- lejátszás
def mediainfo(vid, live=False):
    params = {'context': 'MYTF1', 'pver': '5029000' if live else '5010000', 'platform': 'web',
              'device': 'desktop', 'os': 'windows' if live else 'linux', 'osVersion': '10.0' if live else 'unknown',
              'topDomain': 'unknown' if live else ROOT, 'playerVersion': '5.29.0' if live else '5.19.0',
              'productName': 'mytf1', 'productVersion': '3.37.0' if live else '3.22.0'}
    url = '%s?%s' % (MEDIAINFO % vid, urllib.parse.urlencode(params))
    tok = token()
    d = request(url, headers={'authorization': 'Bearer %s' % tok})
    if isinstance(d, dict) and (d.get('delivery') or {}).get('code') == 401:
        d = request(url, headers={'authorization': 'Bearer %s' % token(force=True)})
    try:
        with open(profile_path('utolso_mediainfo.json'), 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    deliv = (d or {}).get('delivery') or {}
    code = deliv.get('code') or 0
    if code >= 400 or not deliv.get('url'):
        msg = deliv.get('error') or deliv.get('message') or ''
        if code in (403, 451) or 'geo' in json.dumps(deliv).lower():
            raise RuntimeError('ez csak Franciaországból nézhető – kapcsold be a francia VPN-t')
        raise RuntimeError('a TF1+ nem adja ki a videót (%s %s)' % (code, msg))
    return d


SUB_RX = re.compile(r'https?://[^"\s]+?\.(?:vtt|srt|ttml|dfxp|xml)(?:\?[^"\s]*)?$', re.I)


def find_subtitles(d):
    """A mediainfo-válaszban talált feliratok: [(url, nyelv)] – a francia elöl, a hallássérülteknek szóló
    (SDH) változat a végén."""
    found = []

    def walk(o, ctx):
        if isinstance(o, dict):
            lang = o.get('lang') or o.get('language') or o.get('languageCode') or ctx
            for k, v in o.items():
                if isinstance(v, str) and SUB_RX.match(v) and ('sub' in k.lower() or 'url' in k.lower()
                                                               or 'src' in k.lower() or 'file' in k.lower()):
                    found.append((v, str(lang or 'fr'), json.dumps(o)[:300].lower()))
                else:
                    walk(v, lang)
        elif isinstance(o, list):
            for v in o:
                walk(v, ctx)
    walk(d, '')
    seen, out = set(), []
    for url, lang, ctx in sorted(found, key=lambda x: (not x[1].lower().startswith('fr'),
                                                       'sdh' in x[2] or 'malentendant' in x[2])):
        if url not in seen:
            seen.add(url)
            out.append((url, lang.lower()[:2] or 'fr'))
    return out


def to_srt(text):
    """WebVTT / TTML -> SRT (a beszélők színe <font> címkében)."""
    import mpdsub
    text = text.replace('\ufeff', '')
    if '<tt' in text[:2000]:
        def ts(t):
            t = t.strip()
            m = re.match(r'(\d+):(\d+):(\d+)(?:[.:](\d+))?', t)
            if m:
                h, mi, s, f = m.groups()
                ms = int((f or '0').ljust(3, '0')[:3])
                return '%02d:%02d:%02d,%03d' % (int(h), int(mi), int(s), ms)
            m = re.match(r'([\d.]+)s', t)
            if m:
                x = float(m.group(1))
                return '%02d:%02d:%02d,%03d' % (x // 3600, x % 3600 // 60, x % 60, (x % 1) * 1000)
            return '00:00:00,000'
        out = []
        styles = mpdsub.ttml_styles(text)
        for i, m in enumerate(re.finditer(r'<p\b[^>]*begin="([^"]+)"[^>]*end="([^"]+)"[^>]*>(.*?)</p>', text, re.S), 1):
            attrs = m.group(0).split('>', 1)[0]
            body = '\n'.join(mpdsub.join_lines(mpdsub.trim(mpdsub.paint(
                m.group(3), lambda name, a: mpdsub.attr_colour(a, styles), mpdsub.attr_colour(attrs, styles) or '', br=True))))
            out.append('%d\n%s --> %s\n%s\n' % (i, ts(m.group(1)), ts(m.group(2)), body))
        return '\n'.join(out)
    out, n = [], 0
    styles = mpdsub.vtt_styles(text)
    for block in re.split(r'\r?\n\r?\n', text):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            if '-->' in line:
                t = re.sub(r'(?<![\d:])(\d\d:\d\d\.\d{3})', r'00:\1', line)
                t = re.sub(r'(\d\d:\d\d:\d\d)\.(\d{3})', r'\1,\2', t)
                t = re.sub(r'\s+(position|size|line|align|region):\S+', '', t).strip()
                body = mpdsub.vtt_body('\n'.join(lines[i + 1:]), styles)
                if body:
                    n += 1
                    out.append('%d\n%s\n%s\n' % (n, t, body))
                break
    return '\n'.join(out)


def fetch_subtitles(d, vid):
    import mpdsub
    out = []
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    for i, (url, lang) in enumerate(find_subtitles(d)[:3]):
        if 'storyboard' in url.lower():               # bélyegkép-sáv (lsb.vtt), nem felirat
            continue
        try:
            raw = request(url, raw=True).decode('utf-8', 'replace')
            if '#xywh=' in raw[:3000]:
                continue
            srt = to_srt(raw)
            if not srt.strip():
                continue
            path = os.path.join(folder, '%s.%d.%s.srt' % (re.sub(r'\W', '', vid), i, lang))
            mpdsub.write(path, srt)
            out.append((path, lang))
        except Exception as e:
            log('felirat %s: %r' % (url, e), xbmc.LOGWARNING)
    return out


STREAM = {'url': ''}


def announce(path, lang, show, title, season, episode):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'tf1', 'path': mpdsub.coloured(path), 'lang': lang, 'series': show or title,
        'season': season, 'episode': episode, 'title': title, 'stream': STREAM['url'], 'ts': time.time()}))


def resolve(d, title, subs=None, live=False):
    deliv = d['delivery']
    url = deliv['url']
    fmt = (deliv.get('format') or ('mpd' if '.mpd' in url else 'hls')).lower()
    fmt = 'hls' if fmt == 'hls' else 'mpd'
    hdr = urllib.parse.urlencode({'User-Agent': UA})
    li = xbmcgui.ListItem(title, path=url)
    li.setContentLookup(False)
    li.setProperty('inputstream', 'inputstream.adaptive')
    li.setProperty('inputstream.adaptive.manifest_type', fmt)
    li.setProperty('inputstream.adaptive.stream_headers', hdr)
    li.setProperty('inputstream.adaptive.manifest_headers', hdr)
    drms = deliv.get('drms') or []
    lic = drms[0].get('url') if drms else None
    if drms or fmt == 'mpd':
        lic_h = {'Content-Type': '', 'User-Agent': UA}
        for h in (drms[0].get('h') or []) if drms else []:
            if h.get('k') and h.get('v'):
                lic_h[h['k']] = h['v']
        li.setProperty('inputstream.adaptive.license_type', 'com.widevine.alpha')
        li.setProperty('inputstream.adaptive.license_key', '%s|%s|R{SSM}|' % (
            lic or LICENSE_FALLBACK % d.get('_vid', ''), urllib.parse.urlencode(lic_h)))
    tag = li.getVideoInfoTag()
    tag.setTitle(title)
    if subs:
        li.setSubtitles([p for p, _ in subs])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def play(vid, show, title, season, episode):
    if not has_addon('inputstream.adaptive'):
        raise RuntimeError('telepítsd az InputStream Adaptive kiegészítőt')
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')     # az előző műsor jelzése ne maradjon
    d = mediainfo(vid)
    d['_vid'] = vid
    STREAM['url'] = d['delivery']['url']
    subs = fetch_subtitles(d, vid)
    se = (int(season) if season else None, int(episode) if episode else None)
    if subs:
        announce(subs[0][0], subs[0][1], show, title, *se)
    resolve(d, title, subs)
    if not subs:
        subs_from_manifest(d, vid, show, title, se)


def subs_from_manifest(d, vid, show, title, se):
    """A felirat a DASH-manifestben van (külön sávként): kinyerjük, betöltjük és jelezzük a fordítónak."""
    import mpdsub
    report = []
    try:
        url = d['delivery']['url']
        mpd = request(url, raw=True).decode('utf-8', 'replace')
        tracks = mpdsub.text_tracks(mpd, url)
        report.append('Manifest: %s' % url.split('?')[0])
        report += ['Feliratsáv: %s %s %s, %d darab' % (t['lang'], t['codec'], t['label'].strip(), len(t['urls']))
                   for t in tracks]
        if not tracks:
            report.append('A manifestben nincs feliratsáv.')
            report.append(re.sub(r'\s+', ' ', mpd)[:3000])
            return
        fetch = lambda u: request(u, raw=True, timeout=30)
        srt = ''
        for t in tracks[:2]:
            srt = mpdsub.extract(t, fetch)
            if srt.strip():
                lang = t['lang'][:2]
                break
        if not srt.strip():
            report.append('A sávból nem jött ki szöveg.')
            return
        folder = xbmcvfs.translatePath(SUB_DIR)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, '%s.%s.srt' % (re.sub(r'\W', '', vid), lang))
        mpdsub.write(path, srt)
        report.append('Kész: %s (%d felirat)' % (path, srt.count('-->')))
        announce(path, lang, show, title, *se)
        player = xbmc.Player()
        for _ in range(60):
            if player.isPlayingVideo():
                player.setSubtitles(path)
                break
            xbmc.sleep(500)
    except Exception as e:
        report.append('Hiba: %r' % e)
        log('manifest-felirat: %r' % e, xbmc.LOGWARNING)
    finally:
        try:
            with open(profile_path('utolso_felirat.txt'), 'w', encoding='utf-8') as f:
                f.write('\n'.join(report))
        except Exception:
            pass


def play_live(ch):
    if not has_addon('inputstream.adaptive'):
        raise RuntimeError('telepítsd az InputStream Adaptive kiegészítőt')
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')
    vid = 'L_%s' % ch.upper()
    d = mediainfo(vid, live=True)
    d['_vid'] = vid
    resolve(d, dict(CHANNELS).get(ch, ch), live=True)


def show_debug():
    txt = ''
    try:
        with open(profile_path('utolso_felirat.txt'), encoding='utf-8') as f:
            txt = '== FELIRAT ==\n' + f.read() + '\n\n'
    except Exception:
        pass
    try:
        with open(profile_path('utolso_mediainfo.json'), encoding='utf-8') as f:
            txt += '== MEDIAINFO ==\n' + f.read()
    except Exception:
        txt = txt or 'Még nem indítottál videót.'
    xbmcgui.Dialog().textviewer('TF1+ – az utolsó lejátszás adatai', txt[:60000])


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
            live_menu()
        elif m == 'categories':
            categories(p['ch'])
        elif m == 'programs':
            programs(p['ch'], p.get('c', ''))
        elif m == 'program':
            program(p['s'], p['i'], p.get('n', ''))
        elif m == 'videos':
            videos(p['s'], p['i'], p.get('n', ''), p['t'], int(p.get('o', '0')))
        elif m == 'season':
            season(p['s'], p['l'], p.get('n', ''), p.get('tt', '50'))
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
            play(p['v'], p.get('n', ''), p.get('t', ''), p.get('s', ''), p.get('e', ''))
        elif m == 'play_live':
            play_live(p['ch'])
        elif m == 'settings':
            ADDON.openSettings()
        elif m == 'debug':
            show_debug()
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:100], 8000, err=True)
        if m in ('play', 'play_live'):
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('settings', 'debug', 'hist_del', 'hist_clear', 'noop'):
            end()


sys_argv, HANDLE = ['plugin://plugin.video.tf1plus/'], -1
