# -*- coding: utf-8 -*-
"""france.tv – a francia közmédia (France 2, 3, 4, 5, franceinfo, Arte, LCP…) archívuma és élő adásai.

Katalógus: api-mobile.yatta.francetv.fr (a france.tv alkalmazások API-ja).
Lejátszás: k7.ftven.fr + hdfauth.ftven.fr token; DRM-es adásnál Widevine (api-drm.ftven.fr).
Francia IP-cím (VPN) kell. Ha a műsorhoz van francia felirat (külön fájl vagy a manifest feliratsávja),
SRT-be alakítja, betölti, és jelzi a „Magyar felirat automatikusan” szolgáltatásnak.

Az API-k leírása a Catch-up TV & More (GPL) france.tv moduljából származik.
"""
import json
import os
import re
import time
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
ADDON_ID = 'plugin.video.francetvhu'
ICON = ADDON.getAddonInfo('icon')
API = 'https://api-mobile.yatta.francetv.fr'
K7 = 'https://k7.ftven.fr/videos/%s'
TOKEN = 'https://hdfauth.ftven.fr/esi/TA'
DRM_TOKEN = 'https://api-drm.ftven.fr/v1/wvls/contentlicenseservice/v1/licenses/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
PROFILE = 'special://profile/addon_data/%s/' % ADDON_ID
SUB_DIR = 'special://temp/francetvhu/'

CHANNELS = [('channels/france-2', 'France 2'), ('channels/france-3', 'France 3'), ('channels/france-4', 'France 4'),
            ('channels/france-5', 'France 5'), ('channels/franceinfo', 'franceinfo'),
            ('channels/spectacles-et-culture', 'Culturebox'), ('categories/arte', 'Arte'),
            ('categories/lcp', 'LCP – Assemblée nationale'), ('categories/public-senat', 'Public Sénat'),
            ('categories/tv5-monde', 'TV5MONDE'), ('categories/france-24', 'France 24'),
            ('categories/enfants', 'Okoo (gyerekeknek)'), ('regions/outre-mer', 'Outre-mer la 1ère')]
VIDEO_TYPES = ('integrale', 'unitaire', 'extrait', 'resume', 'bande-annonce', 'bonus')
TYPE_HU = {'extrait': 'részlet', 'resume': 'összefoglaló', 'bande-annonce': 'előzetes', 'bonus': 'bónusz'}


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def notify(msg, ms=5000, err=False):
    xbmcgui.Dialog().notification('france.tv', msg, xbmcgui.NOTIFICATION_ERROR if err else ICON, ms)


def grey(t):
    return '[COLOR grey]%s[/COLOR]' % t


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def profile_path(name):
    folder = xbmcvfs.translatePath(PROFILE)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, name)


def request(url, params=None, data=None, headers=None, timeout=25, raw=False, site_headers=True):
    if params:
        url += ('&' if '?' in url else '?') + urllib.parse.urlencode(params)
    h = {'User-Agent': UA, 'Accept': 'application/json, text/plain, */*', 'Accept-Encoding': 'gzip'}
    if site_headers:
        h.update({'Origin': 'https://www.france.tv', 'Referer': 'https://www.france.tv/'})
    h.update(headers or {})
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode('utf-8')
        h['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            if r.headers.get('Content-Encoding', '').lower() == 'gzip':
                import gzip
                body = gzip.decompress(body)
    except urllib.error.HTTPError as e:
        body = e.read()
        if e.headers.get('Content-Encoding', '').lower() == 'gzip':
            import gzip
            try:
                body = gzip.decompress(body)
            except Exception:
                pass
        if raw:
            raise
        try:
            d = json.loads(body.decode('utf-8', 'replace'))
        except ValueError:
            d = {}
        d['_http'] = e.code
        return d
    if raw:
        return body
    return json.loads(body.decode('utf-8', 'replace'))


def api(path, **params):
    """A katalógus-API. Az alkalmazások nem küldenek Origin/Referer fejlécet, mi sem; ha mégis hibát ad,
    egyszer a weboldal fejléceivel is megpróbáljuk. Az utolsó választ a hibakeresőnek elmentjük."""
    params.setdefault('platform', 'apps')
    try:
        d = request(API + path, params, site_headers=False, timeout=60)
    except Exception as e:
        d = {'_http': 'kapcsolódási hiba: %r' % e}
    if not isinstance(d, dict) or d.get('_http'):
        try:
            d2 = request(API + path, params, site_headers=True, timeout=60)
        except Exception as e:
            d2 = {'_http': 'kapcsolódási hiba: %r' % e}
        if isinstance(d2, dict) and not d2.get('_http'):
            d = d2
    try:
        with open(profile_path('utolso_katalogus.txt'), 'w', encoding='utf-8') as f:
            f.write('%s %s\n%s' % (path, json.dumps(params), json.dumps(d, ensure_ascii=False)[:20000]))
    except Exception:
        pass
    if isinstance(d, dict) and d.get('_http'):
        raise RuntimeError('a france.tv katalógusa hibát adott (HTTP %s)' % d['_http'])
    return d


def images(it):
    out = {}
    for im in it.get('images') or []:
        urls = im.get('urls') or {}
        best = urls.get('w:1024') or urls.get('w:800') or urls.get('w:400') or next(iter(urls.values()), None)
        if best:
            out[im.get('type')] = best
    thumb = out.get('vignette_16x9') or out.get('vignette_3x4') or out.get('carre') or ICON
    return thumb, out.get('background_16x9') or thumb, out.get('vignette_3x4') or thumb


def add_item(label, url, plot='', art=None, folder=True, playable=False, duration=None, date=None, cm=None):
    li = xbmcgui.ListItem(label)
    thumb, fan, poster = art or (ICON, '', ICON)
    li.setArt({'icon': thumb, 'thumb': thumb, 'fanart': fan, 'poster': poster})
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


def clean(text):
    return re.sub(r'<[^>]+>', '', text or '').replace('&nbsp;', ' ').strip()


# ---------------------------------------------------------------- menük
def root():
    add_item('[B]Élő adás[/B]', url_for(m='live'), 'France 2, 3, 4, 5, franceinfo, Arte, LCP…')
    add_item('[B]Csatornák[/B]', url_for(m='channels'), 'A csatornák saját kínálata')
    try:
        home = api('/generic/homepage', platform='apps_tv')
        for c in home.get('collections') or []:
            if c.get('type') == 'playlist_categories':
                for cat in c.get('items') or []:
                    add_item(cat.get('label', '').capitalize(), url_for(m='page', p='/apps/categories/%s' % cat['url_complete']),
                             '', images(cat))
    except Exception as e:
        log('kategóriák: %r' % e, xbmc.LOGWARNING)
    add_item('[B]Keresés[/B]', url_for(m='search'), 'Műsorok és videók keresése, korábbi keresésekkel')
    add_item(grey('Hibakereső: az utolsó lejátszás adatai'), url_for(m='debug'),
             'Ha egy videó nem indul vagy nincs felirata, ebből látszik, mit adott a france.tv', folder=False)
    end('files')


def channels():
    for path, name in CHANNELS:
        add_item(name, url_for(m='page', p='/apps/%s' % path), name)
    end('files')


def live():
    d = api('/generic/directs')
    for it in d.get('items') or []:
        ch = it.get('channel') or it.get('partner') or {}
        if not ch.get('si_id'):
            continue
        prog = (it.get('program') or {}).get('label') or ''
        ep = it.get('episode_title') or ''
        now = ' – '.join(x for x in (prog, ep) if x)
        label = ch.get('label', '') + ('  [COLOR orange]%s[/COLOR]' % now if now else '')
        add_item(label, url_for(m='play', v=ch['si_id'], live=1, n=ch.get('label', ''), t=now or ch.get('label', '')),
                 now, images(it.get('program') or it), folder=False, playable=True)
    end('files')


def item_url(it):
    t = it.get('type')
    if t in VIDEO_TYPES and it.get('si_id'):
        return None
    if t == 'program' and it.get('program_path'):
        return '/apps/program/%s' % it['program_path']
    if t == 'collection' and it.get('collection_path'):
        return '/apps/collections/%s' % it['collection_path']
    if t in ('categorie', 'sous_categorie') and it.get('url_complete'):
        return '/apps/sub-categories/%s' % it['url_complete']
    if t == 'event' and it.get('url_complete'):
        return '/apps/events/%s' % it['url_complete']
    if t == 'region' and it.get('region_path'):
        return '/apps/regions/%s' % it['region_path']
    return None


def add_video(it):
    title = it.get('episode_title') or it.get('title') or ''
    prog = (it.get('program') or {}).get('label') or ''
    season = it.get('saison') or it.get('season')
    ep = it.get('episode')
    label = title
    if season and ep:
        label = 'S%sE%s – %s' % (season, ep, title)
    elif ep:
        label = '%s. rész – %s' % (ep, title)
    if prog and prog.lower() not in title.lower():
        label = '%s: %s' % (prog, label)
    t = it.get('type')
    if t in TYPE_HU:
        label = grey('[%s] ' % TYPE_HU[t]) + label
    date = ''
    if it.get('begin_date'):
        try:
            date = time.strftime('%Y-%m-%d', time.localtime(int(it['begin_date'])))
        except Exception:
            pass
    plot = clean(it.get('text') or it.get('description'))
    add_item(label, url_for(m='play', v=it['si_id'], n=prog or title, t=title, sn=season or '', en=ep or ''),
             plot, images(it), folder=False, playable=True, duration=it.get('duration'), date=date)


def add_entry(it):
    try:
        return _add_entry(it)
    except Exception as e:
        log('elem kihagyva: %r' % e, xbmc.LOGWARNING)
        return False


def _add_entry(it):
    if not isinstance(it, dict):
        return False
    if it.get('type') in VIDEO_TYPES and it.get('si_id'):
        add_video(it)
        return True
    path = item_url(it)
    if path:
        label = it.get('label') or it.get('title') or ''
        add_item(label[:1].upper() + label[1:], url_for(m='page', p=path), clean(it.get('description')), images(it))
        return True
    return False


def page(path, coll=None, pg=0):
    """Egy API-oldal: a gyűjtemények mappaként, vagy egy gyűjtemény elemei (lapozva)."""
    d = api(path, page=pg)
    colls = d.get('collections') if 'collections' in d else [d]
    if coll is not None:
        c = colls[int(coll)] if int(coll) < len(colls) else {}
        for it in c.get('items') or []:
            add_entry(it)
        nxt = (c.get('cursor') or {}).get('next')
        if nxt:
            add_item('[B]Továbbiak »[/B]', url_for(m='page', p=path, c=coll, pg=nxt))
        return end('episodes')
    # az oldal élő adása(i) legfelül
    for c in colls:
        if c.get('type') == 'live':
            for it in c.get('items') or []:
                ch = it.get('channel') if isinstance(it.get('channel'), dict) else None
                ch = ch or (it.get('partner') if isinstance(it.get('partner'), dict) else None) or {}
                sid = ch.get('si_id') or it.get('si_id')
                if not sid:
                    continue
                prog = (it.get('program') or {}).get('label') or ''
                now = ' – '.join(x for x in (prog, it.get('title') or '') if x)
                add_item('[COLOR red]● ÉLŐ[/COLOR]  %s  [COLOR orange]%s[/COLOR]' % (ch.get('label', ''), now),
                         url_for(m='play', v=sid, live=1, n=ch.get('label', ''), t=now), now, images(it),
                         folder=False, playable=True)
    # egyetlen „videók” gyűjtemény: rögtön a tartalmát mutatjuk
    useful = [i for i, c in enumerate(colls) if c.get('items') and c.get('type') not in ('live',)]
    if len(useful) == 1 and not any(c.get('type') == 'live' for c in colls):
        return page(path, useful[0], pg)
    for i, c in enumerate(colls):
        if not c.get('items') or c.get('type') == 'live':
            continue
        label = c.get('label') or c.get('title') or ''
        if c.get('type') == 'playlist_sous_categories':
            for it in c['items']:
                add_entry(it)
            continue
        if not label:
            continue
        add_item(label, url_for(m='page', p=path, c=i), '%d elem' % len(c['items']))
    if not any(c.get('items') for c in colls):
        add_item(grey('A france.tv üres választ adott – nézd meg a hibakeresőt'), url_for(m='debug'), folder=False)
    it = d.get('item') or {}
    tax = it.get('program_path') or it.get('url_complete')
    if tax and path.startswith(('/apps/program/', '/apps/sub-categories/', '/apps/categories/', '/apps/channels/')):
        add_item('[B]Összes videó[/B]', url_for(m='page', p='/generic/taxonomy/%s/contents' % tax, c=0),
                 'Minden rész és videó a legújabbal kezdve')
    end('files')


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
    add_item('[B]Új keresés…[/B]', url_for(m='search_new'), 'Francia cím vagy egy szava')
    for q in hist_load():
        add_item(q, url_for(m='search_q', q=q), 'Korábbi keresés', cm=[
            ('Törlés az előzményekből', 'RunPlugin(%s)' % url_for(m='hist_del', q=q)),
            ('Összes előzmény törlése', 'RunPlugin(%s)' % url_for(m='hist_clear'))])
    end('files')


def search(q=None):
    if q is None:
        q = (xbmcgui.Dialog().input('france.tv keresés') or '').strip()
        if not q:
            return end()
    hist_save([q] + [h for h in hist_load() if h.lower() != q.lower()])
    d = api('/apps/search', filters='with-collections', term=q)
    n = 0
    for c in d.get('collections') or []:
        for it in c.get('items') or []:
            n += add_entry(it)
    if not n:
        add_item(grey('Nincs találat: %s' % q), url_for(m='noop'), folder=False)
    end('videos')


# ---------------------------------------------------------------- felirat
SUB_RX = re.compile(r'https?://[^"\s]+?\.(?:vtt|srt|ttml|dfxp|xml)(?:\?[^"\s]*)?$', re.I)


def subs_in_json(d):
    found = []

    def walk(o, ctx=''):
        if isinstance(o, dict):
            lang = o.get('lang') or o.get('language') or ctx
            for k, v in o.items():
                if isinstance(v, str) and SUB_RX.match(v) and 'thumb' not in v and 'storyboard' not in v:
                    found.append((v, str(lang or 'fr')[:2].lower()))
                else:
                    walk(v, lang)
        elif isinstance(o, list):
            for v in o:
                walk(v, ctx)
    walk(d)
    return found


def hls_text(master_url):
    master = request(master_url, raw=True).decode('utf-8', 'replace')
    subs = []
    for line in master.splitlines():
        if line.startswith('#EXT-X-MEDIA') and 'TYPE=SUBTITLES' in line:
            uri = re.search(r'URI="([^"]+)"', line)
            lang = re.search(r'LANGUAGE="([^"]+)"', line)
            name = re.search(r'NAME="([^"]+)"', line)
            if uri:
                subs.append(((lang.group(1) if lang else 'fr').lower(), (name.group(1) if name else '').lower(),
                             urllib.parse.urljoin(master_url, uri.group(1))))
    if not subs:
        return None, None
    subs.sort(key=lambda s: (not s[0].startswith('fr'), 'sourd' in s[1] or 'sdh' in s[1] or 'malentend' in s[1]))
    lang, _, pl_url = subs[0]
    pl = request(pl_url, raw=True).decode('utf-8', 'replace')
    segs = [urllib.parse.urljoin(pl_url, l.strip()) for l in pl.splitlines() if l.strip() and not l.startswith('#')]
    import threading
    res = [''] * len(segs)
    idx = {'i': 0}
    lock = threading.Lock()

    def work():
        while True:
            with lock:
                i = idx['i']
                idx['i'] += 1
            if i >= len(segs):
                return
            try:
                res[i] = request(segs[i], raw=True).decode('utf-8', 'replace')
            except Exception:
                res[i] = ''
    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(240)
    import mpdsub
    cues = []
    for text in res:
        cues += mpdsub.vtt_cues(text)
    return lang[:2], mpdsub.to_srt(cues)


def save_srt(vid, i, lang, srt):
    folder = xbmcvfs.translatePath(SUB_DIR)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, f)) > 86400:
                os.remove(os.path.join(folder, f))
        except Exception:
            pass
    path = os.path.join(folder, '%s.%d.%s.srt' % (re.sub(r'\W', '', vid)[:40], i, lang))
    import mpdsub
    mpdsub.write(path, srt)
    return path


def announce(path, lang, show, title, season, episode, stream):
    import mpdsub
    xbmcgui.Window(10000).setProperty('magyarfelirat.source', json.dumps({
        'addon': ADDON_ID, 'kind': 'francetv', 'path': mpdsub.coloured(path), 'lang': lang, 'series': show or title,
        'season': season, 'episode': episode, 'title': title, 'stream': stream, 'ts': time.time()}))


def subs_from_manifest(url, kind, vid, show, title, se):
    """Lejátszás után: a manifest feliratsávjából kinyert felirat betöltése és jelzése."""
    import mpdsub
    report = ['Manifest: %s' % url.split('?')[0]]
    try:
        if kind == 'hls':
            lang, srt = hls_text(url)
        else:
            mpd = request(url, raw=True).decode('utf-8', 'replace')
            tracks = mpdsub.text_tracks(mpd, url)
            report += ['Feliratsáv: %s %s %d darab' % (t['lang'], t['codec'], len(t['urls'])) for t in tracks]
            lang, srt = None, ''
            for t in tracks[:2]:
                srt = mpdsub.extract(t, lambda u: request(u, raw=True, timeout=30))
                if srt.strip():
                    lang = t['lang'][:2]
                    break
        if not srt or not srt.strip():
            report.append('Nincs felirat ehhez az adáshoz.')
            return
        path = save_srt(vid, 9, lang or 'fr', srt)
        report.append('Kész: %d felirat' % srt.count('-->'))
        announce(path, lang or 'fr', show, title, se[0], se[1], url)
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


# ---------------------------------------------------------------- lejátszás
def play(vid, show, title, season, episode, is_live=False):
    xbmcgui.Window(10000).clearProperty('magyarfelirat.source')     # az előző műsor jelzése ne maradjon
    d = request(K7 % vid, {'country_code': 'FR', 'capabilities': 'drm', 'os': 'androidtv',
                           'diffusion_mode': 'tunnel_first', 'offline': 'false'})
    try:
        with open(profile_path('utolso_lejatszas.json'), 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    v = d.get('video') if isinstance(d, dict) else None
    if not v or not v.get('url'):
        msg = json.dumps(d)[:400].lower()
        if 'geo' in msg or d.get('_http') in (403, 451):
            raise RuntimeError('ez csak Franciaországból nézhető – kapcsold be a francia VPN-t')
        if d.get('_http') == 401 or 'auth' in msg or 'login' in msg:
            raise RuntimeError('ehhez a videóhoz bejelentkezés kell (szólj, és beépítem)')
        raise RuntimeError('a france.tv nem adja ki a videót')
    tok = v.get('token')
    if isinstance(tok, dict):
        tok_url = tok.get('akamai') or tok.get('drm') or TOKEN
    elif isinstance(tok, str) and tok.startswith('http'):
        tok_url = tok
    else:
        tok_url = TOKEN
    fmt = (v.get('format') or '').lower()
    kind = 'hls' if 'hls' in fmt else 'mpd'
    drm = bool(v.get('drm'))
    final = request(TOKEN if drm and kind == 'mpd' else tok_url, {'format': 'json', 'url': v['url']}).get('url')
    if not final:
        raise RuntimeError('a france.tv nem adott lejátszási címet')
    li = xbmcgui.ListItem(title or show, path=final)
    li.setContentLookup(False)
    hdr = urllib.parse.urlencode({'User-Agent': UA, 'Origin': 'https://www.france.tv', 'Referer': 'https://www.france.tv/'})
    if has_addon('inputstream.adaptive'):
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.manifest_type', kind)
        li.setProperty('inputstream.adaptive.stream_headers', hdr)
        li.setProperty('inputstream.adaptive.manifest_headers', hdr)
        if drm:
            lic_tok = request(tok_url, data={'id': vid, 'drm_type': 'widevine', 'license_type': 'online'}).get('token')
            lh = urllib.parse.urlencode({'User-Agent': UA, 'nv-authorizations': lic_tok or '',
                                         'Content-Type': 'Application/octet-stream',
                                         'Origin': 'https://www.france.tv', 'Referer': 'https://www.france.tv/'})
            li.setProperty('inputstream.adaptive.license_type', 'com.widevine.alpha')
            li.setProperty('inputstream.adaptive.license_key', '%s|%s|R{SSM}|R' % (DRM_TOKEN, lh))
    elif drm:
        raise RuntimeError('ehhez az InputStream Adaptive kell (Widevine-védett adás)')
    li.getVideoInfoTag().setTitle(title or show)
    se = (int(season) if str(season).isdigit() else None, int(episode) if str(episode).isdigit() else None)
    subs = []
    if not is_live:
        for i, (u, lang) in enumerate(subs_in_json(d)[:2]):
            try:
                text = request(u, raw=True).decode('utf-8', 'replace')
                import mpdsub
                cues = mpdsub.ttml_cues(text) if '<tt' in text[:3000] else mpdsub.vtt_cues(text)
                if cues:
                    subs.append((save_srt(vid, i, lang, mpdsub.to_srt(cues)), lang))
            except Exception as e:
                log('felirat %s: %r' % (u, e), xbmc.LOGWARNING)
    if subs:
        announce(subs[0][0], subs[0][1], show, title, se[0], se[1], final)
        li.setSubtitles([p for p, _ in subs])
    xbmcplugin.setResolvedUrl(HANDLE, True, li)
    if not subs and not is_live:
        subs_from_manifest(final, kind, vid, show, title, se)


def show_debug():
    txt = ''
    for name, head in (('utolso_hiba.txt', 'HIBA'), ('utolso_katalogus.txt', 'KATALÓGUS'), ('utolso_felirat.txt', 'FELIRAT'),
                       ('utolso_lejatszas.json', 'LEJÁTSZÁS')):
        try:
            with open(profile_path(name), encoding='utf-8') as f:
                txt += '== %s ==\n%s\n\n' % (head, f.read())
        except Exception:
            pass
    xbmcgui.Dialog().textviewer('france.tv – az utolsó lejátszás adatai', (txt or 'Még nem indítottál videót.')[:60000])


# ---------------------------------------------------------------- belépési pont
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    try:
        if not m:
            root()
        elif m == 'channels':
            channels()
        elif m == 'live':
            live()
        elif m == 'page':
            page(p['p'], p.get('c'), p.get('pg', 0))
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
            play(p['v'], p.get('n', ''), p.get('t', ''), p.get('sn', ''), p.get('en', ''), bool(p.get('live')))
        elif m == 'debug':
            show_debug()
    except Exception as e:
        log('hiba (%s): %r' % (m, e), xbmc.LOGERROR)
        notify('Hiba: %s' % str(e)[:100], 8000, err=True)
        if m == 'play':
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        elif m not in ('hist_del', 'hist_clear', 'noop', 'debug'):
            import traceback
            tb = traceback.format_exc()
            log(tb, xbmc.LOGERROR)
            try:
                with open(profile_path('utolso_hiba.txt'), 'w', encoding='utf-8') as f:
                    f.write(tb)
            except Exception:
                pass
            add_item('[COLOR red]Hiba: %s[/COLOR]' % str(e)[:120], url_for(m='debug'), tb[-1500:], folder=False)
            end()


sys_argv, HANDLE = ['plugin://plugin.video.francetvhu/'], -1
