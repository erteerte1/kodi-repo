# -*- coding: utf-8 -*-
"""Honnan van idegen nyelvű felirat a lejátszott részhez, és hova mentsük a magyart."""
import json
import os
import re
import time
import urllib.parse

import xbmc
import xbmcgui
import xbmcvfs

import forditas

PROP = 'magyarfelirat.source'      # a saját kiegészítők (Mediaset-fork stb.) ide jelzik a feliratot
RAI_BASE = 'https://www.raiplay.it'


def log(msg):
    xbmc.log('[service.magyarfelirat] %s' % msg, xbmc.LOGINFO)
    import naplo
    naplo.write(msg)


# ---------------------------------------------------------------- forrás felismerése
def source_kind(it_path, prop):
    """'raiplay' | 'mediaset' | 'ivysilani' | 'stvr' | 'tf1' | 'srgssr' | 'tvp' | 'playerpl' | 'francetv' | 'dr' | 'svt' | 'ruv' | 'nrk' | 'rtvslo' | 'yle' | 'tvr' | 'bbc' | 'rte' | 'orf' | 'hrt' | 'ertflix' | 'other' | ''"""
    p = (it_path or '') + ' ' + (xbmc.getInfoLabel('Player.Filenameandpath') or '')
    if is_dr(p):
        return 'dr'
    if prop:
        addon = prop.get('addon', '')
        if 'videomediaset' in addon:
            return 'mediaset'
        if 'plugin.video.stvr' in addon:
            return 'stvr'
        if 'plugin.video.tf1plus' in addon:
            return 'tf1'
        if 'plugin.video.tvpvodhu' in addon:
            return 'tvp'
        if 'plugin.video.playerplhu' in addon:
            return 'playerpl'
        if 'plugin.video.francetvhu' in addon:
            return 'francetv'
        if 'plugin.video.svtplayhu' in addon:
            return 'svt'
        if 'plugin.video.ruvhu' in addon:
            return 'ruv'
        if 'plugin.video.nrkhu' in addon:
            return 'nrk'
        if 'plugin.video.rtvslohu' in addon:
            return 'rtvslo'
        if 'plugin.video.yleareenahu' in addon:
            return 'yle'
        if 'plugin.video.tvrplushu' in addon:
            return 'tvr'
        if 'plugin.video.iplayerwwwhu' in addon:
            return 'bbc'
        if 'plugin.video.rteplayerhu' in addon:
            return 'rte'
        if 'plugin.video.orfonhu' in addon:
            return 'orf'
        if 'plugin.video.hrtihu' in addon:
            return 'hrt'
        if 'plugin.video.ertflixhu' in addon:
            return 'ertflix'
        if addon:
            return 'other'
    if 'plugin.video.raitv' in p or 'raiplay' in p.lower() or 'mediapolis' in p.lower():
        return 'raiplay'
    if srg_bu(p):
        return 'srgssr'
    if 'ivysilani' in p.lower() or 'ceskatelevize' in p.lower():
        return 'ivysilani'
    if 'plugin.video.stvr' in p:
        return 'stvr'
    if 'plugin.video.tf1plus' in p:
        return 'tf1'
    if 'plugin.video.tvpvodhu' in p:
        return 'tvp'
    if 'plugin.video.playerplhu' in p:
        return 'playerpl'
    if 'plugin.video.francetvhu' in p:
        return 'francetv'
    if 'plugin.video.svtplayhu' in p:
        return 'svt'
    if 'plugin.video.ruvhu' in p:
        return 'ruv'
    if 'plugin.video.nrkhu' in p:
        return 'nrk'
    if 'plugin.video.rtvslohu' in p:
        return 'rtvslo'
    if 'plugin.video.yleareenahu' in p:
        return 'yle'
    if 'plugin.video.tvrplushu' in p:
        return 'tvr'
    if 'plugin.video.iplayerwwwhu' in p:
        return 'bbc'
    if 'plugin.video.rteplayerhu' in p:
        return 'rte'
    if 'plugin.video.orfonhu' in p:
        return 'orf'
    if 'plugin.video.hrtihu' in p:
        return 'hrt'
    if 'plugin.video.ertflixhu' in p:
        return 'ertflix'
    if 'videomediaset' in p or 'mediaset' in p.lower():
        return 'mediaset'
    return ''


def read_prop(min_ts=0, max_age=300):
    """A kiegészítő jelzése, ha ehhez a lejátszáshoz tartozik (min_ts: a kattintás ideje)."""
    raw = xbmcgui.Window(10000).getProperty(PROP)
    if not raw:
        return {}
    try:
        d = json.loads(raw)
    except ValueError:
        return {}
    ts = d.get('ts', 0)
    if time.time() - ts > max_age or ts < min_ts:       # régi jelzés: nem ehhez a részhez tartozik
        log('a jelzés túl régi, nem használom: %s (%.0f mp)' % (d.get('title', ''), time.time() - ts))
        return {}
    stream = (d.get('stream') or '').split('|')[0]
    if stream:                                      # a kiegészítő megadta, melyik adáshoz szól
        try:
            playing = xbmc.Player().getPlayingFile().split('|')[0]
        except Exception:
            playing = ''
        if playing and playing.split('?')[0] != stream.split('?')[0]:
            log('a jelzés egy másik adáshoz tartozik, nem használom: %s' % d.get('title', ''))
            return {}
    return d


def plugin_params(path):
    if not path or '?' not in path:
        return {}
    return dict(urllib.parse.parse_qsl(path.split('?', 1)[1]))


def rai_url(path_id):
    url = path_id.replace(' ', '%20')
    if url.startswith('/raiplay/'):
        url = url.replace('/raiplay/', 'https://www.raiplay.it/', 1)
    if url.startswith('//'):
        url = 'https:' + url
    elif url.startswith('/'):
        url = RAI_BASE + url
    if url.endswith('.html'):
        url = url[:-5] + '.json'
    url = url.replace('.html?json', '.json')
    return url


def _int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def rai_about(data):
    """A rész és a műsor ismertetője a RaiPlay adataiból: ebből érti a fordító, miről van szó."""
    out = []
    for t in (data.get('description'), (data.get('program_info') or {}).get('description')):
        t = re.sub(r'\s+', ' ', t).strip() if isinstance(t, str) else ''
        if t and t not in ' '.join(out):
            out.append(t[:400])
    return ' '.join(out)


def rai_episode(path_id):
    """RaiPlay rész adatai + olasz felirat letöltve: dict vagy None."""
    data = json.loads(forditas.http(rai_url(path_id), timeout=30))
    video = data.get('video') or {}
    subs = list(video.get('subtitlesArray') or video.get('subtitleList') or data.get('subtitlesArray') or [])
    for k in ('subtitles', 'subtitlesUrl'):
        if isinstance(video.get(k), str) and video.get(k):
            subs.append({'url': video[k]})
    if not subs:
        log('RaiPlay: ehhez a részhez nincs felirat (%s)' % path_id)
        return None
    subs = sorted(subs, key=lambda s: 0 if str(s.get('language', '')).lower().startswith('it') else 1)
    pi = data.get('program_info') or {}
    info = {
        'series': pi.get('name') or data.get('program_name') or '',
        'season': _int(data.get('season')) or _int(pi.get('season')),
        'episode': _int(data.get('episode')),
        'title': data.get('episode_title') or data.get('name') or '',
        'lang': 'it',
        'about': rai_about(data),
    }
    urls = []
    for s in subs:
        url = s.get('url') or ''
        if not isinstance(url, str) or not url:
            continue
        if url.startswith('//'):
            url = 'https:' + url
        elif url.startswith('/'):
            url = RAI_BASE + url
        url = urllib.parse.quote(url, safe=':/?&=%')
        if url.lower().endswith('.stl'):          # a bináris STL mellett általában van SRT is
            urls.append(url[:-3] + 'srt')
        urls.append(url)
    for url in urls:
        try:
            text = forditas.decode(forditas.http(url, timeout=30))
        except Exception as e:
            log('RaiPlay felirat letöltési hiba: %r' % e)
            continue
        cues = forditas.parse_subs(text)
        if cues:
            info['cues'] = cues
            return info
    log('RaiPlay: a feliratot nem tudtam értelmezni (%s)' % urls[:2])
    return None


def rai_without_subs(path_id):
    """Egy felirat nélküli RaiPlay-videó adatai a PC-s leíráshoz; None, ha van felirata vagy nem videó."""
    if '/video/' not in (path_id or ''):
        return None
    data = json.loads(forditas.http(rai_url(path_id), timeout=30))
    video = data.get('video') or {}
    if video.get('subtitlesArray') or video.get('subtitleList') or data.get('subtitlesArray') or \
            video.get('subtitles') or video.get('subtitlesUrl') or not video.get('content_url'):
        return None
    pi = data.get('program_info') or {}
    episode = _int(data.get('episode'))
    meta = {'source': 'raiplay', 'path_id': path_id, 'lang': 'it', 'kind': 'raiplay',
            'series': pi.get('name') or data.get('program_name') or '',
            'season': _int(data.get('season')), 'episode': episode,
            'title': (data.get('episode_title') if episode else '') or data.get('name') or ''}
    meta['about'] = rai_about(data)
    if not episode:
        meta['film'] = True
        meta['title'] = short_title(meta['title'])
    return meta


def short_title(title):
    """A film- és egyedi műsorcím fájlnévnek való, legfeljebb 78 betűs alakja; a végén gyakran dátum van, az megmarad."""
    title = (title or '').replace('/', '.')                  # „… 27/12/2026” fájlnévben is olvasható legyen
    return title if len(title) <= 78 else title[:55].rstrip() + ' - ' + title[-18:].lstrip(' -')


def stvr_without_subs(prop):
    """Egy felirat nélküli, archív STVR-műsor adatai a PC-s leíráshoz (a kiegészítő jelzéséből); None, ha nem az."""
    path = (prop or {}).get('archive') or ''
    if prop.get('kind') != 'stvr' or not re.match(r'^/archive/\d+/\d+$', path):
        return None
    return {'source': 'stvr', 'path_id': path, 'lang': 'sk', 'kind': 'stvr', 'series': prop.get('series') or '',
            'season': None, 'episode': None, 'film': True, 'title': short_title(prop.get('title') or prop.get('series')),
            'about': prop.get('about') or ''}


def ertflix_without_subs(prop):
    """Egy külön felirat nélküli, nem védett ERTFLIX-műsor adatai a PC-s leíráshoz; None, ha nem az."""
    prop = prop or {}
    pid, url = prop.get('pc_id') or '', prop.get('pc_url') or ''
    if prop.get('kind') != 'ertflix' or not re.match(r'^ERT_[\w.-]+$', pid) or not url.startswith('https://ert-ucdn.broadpeak-aas.com/'):
        return None
    ep = _int(prop.get('episode'))
    return {'source': 'ertflix', 'path_id': pid, 'url': url, 'lang': (prop.get('lang') or 'en')[:2], 'kind': 'ertflix',
            'series': (prop.get('series') or '') if ep else '', 'season': (_int(prop.get('season')) or 1) if ep else None,
            'episode': ep, 'film': not ep, 'title': short_title(prop.get('title') or prop.get('series') or ''),
            'about': prop.get('about') or ''}


IVY_LANG = {'cze': 'cs', 'ces': 'cs', 'slk': 'sk', 'slo': 'sk', 'eng': 'en', 'ger': 'de', 'deu': 'de'}


def ivysilani_source(it_path, since):
    """Az iVysílání kiegészítő a feliratot a saját adatmappájába menti (pl. cze.sub) lejátszás előtt."""
    import os
    aid = 'plugin.video.ivysilani.cz'
    m = re.search(r'plugin://([^/?]+)', it_path or '')
    if m and 'ivysilani' in m.group(1):
        aid = m.group(1)
    folder = xbmcvfs.translatePath('special://profile/addon_data/%s/' % aid)
    best = None
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for f in names:
        if not f.lower().endswith(('.sub', '.srt', '.vtt')):
            continue
        full = os.path.join(folder, f)
        mt = os.path.getmtime(full)
        if mt >= since and (best is None or mt > best[0]):
            best = (mt, full, f)
    if not best:
        return None
    with open(best[1], 'rb') as fh:
        cues = forditas.parse_subs(forditas.decode(fh.read()))
    if not cues:
        log('iVysílání: a feliratfájl nem értelmezhető (%s)' % best[2])
        return None
    lang = IVY_LANG.get(best[2].split('.')[0].lower(), 'cs')
    return {'cues': cues, 'lang': lang, 'series': '', 'season': None, 'episode': None, 'title': '', 'kind': 'ivysilani'}


# ---------------------------------------------------------------- SRG SSR (RTS Play, RSI Play, SRF Play)
SRG_ADDONS = {'plugin.video.rtsplaytv': 'rts', 'plugin.video.rsiplaytv': 'rsi', 'plugin.video.srfplaytv': 'srf',
              'plugin.video.swiplaytv': 'swi', 'plugin.video.rtrplaytv': 'rtr'}
SRG_LANG = {'rts': 'fr', 'rsi': 'it', 'srf': 'de', 'swi': 'en', 'rtr': 'rm'}
SRG_IL = 'https://il.srgssr.ch/integrationlayer/2.0/mediaComposition/byUrn/%s.json'


def srg_bu(text):
    for aid, bu in SRG_ADDONS.items():
        if aid in (text or ''):
            return bu
    m = re.search(r'\b(rts|rsi|srf|swi|rtr)-vod[\w-]*\.akamaized\.net/ww/', text or '')   # a lejátszott címből
    return m.group(1) if m else None


def srg_urn(it_path, playing):
    bu = srg_bu(it_path) or srg_bu(playing) or 'rts'
    params = plugin_params(it_path)
    name = params.get('name') or params.get('urn') or ''
    if name.startswith('urn:'):
        return name
    if re.match(r'^[0-9a-f-]{6,}$', name):
        return 'urn:%s:video:%s' % (bu, name)
    m = re.search(r'/ww/([0-9a-f-]{6,})(?:/|\.mp4)', playing or '')     # a lejátszott címből
    if m:
        return 'urn:%s:video:%s' % (bu, m.group(1))
    return None


LANG_ALIASES = {'sv': ('sv', 'sw', 'swe'), 'fi': ('fi', 'fin')}


def _hls_sub_tracks(master_url):
    """[(nyelv, név, lejátszási-lista-cím)] a HLS-mesterlista feliratsávjaiból."""
    master = forditas.decode(forditas.http(master_url, timeout=30))
    subs = []
    for line in master.splitlines():
        if line.startswith('#EXT-X-MEDIA') and 'TYPE=SUBTITLES' in line:
            uri = re.search(r'URI="([^"]+)"', line)
            lang = re.search(r'LANGUAGE="([^"]+)"', line)
            name = re.search(r'NAME="([^"]+)"', line)
            if uri:
                subs.append(((lang.group(1) if lang else '').lower(), name.group(1) if name else '',
                             urllib.parse.urljoin(master_url, uri.group(1))))
    return subs


def _lang_of(code):
    for k, al in LANG_ALIASES.items():
        if (code or '').lower().startswith(al):
            return k
    return (code or '')[:2]


def yle_source(prop):
    """Yle: a feliratsávok közül a beállított sorrendben (alapból svéd, majd finn) az első nem üres."""
    order = prop.get('lang_order') or [prop.get('lang', 'fi')[:2]]
    try:
        tracks = _hls_sub_tracks(prop['hls'])
    except Exception as e:
        log('Yle: a HLS-lista nem olvasható: %r' % e)
        return None
    log('Yle feliratsávok: %s' % [(l, n) for l, n, _ in tracks])
    if not tracks:
        return None
    rank = {k: i for i, k in enumerate(order)}
    # a nevükben „hörsel”/„kuulo” (hallássérülteknek szóló) sávok a sima feliratok mögé kerülnek
    tracks.sort(key=lambda t: (rank.get(_lang_of(t[0]), len(order)),
                               bool(re.search(r'kuulo|hörsel|horsel|sdh|cc', t[1].lower()))))
    for code, name, url in tracks:
        try:
            text = _vtt_from_playlist(url)
        except Exception as e:
            log('Yle %s felirat hiba: %r' % (code, e))
            continue
        cues = forditas.parse_subs(text) if text else []
        log('Yle %s (%s) sáv: %d sor' % (code, name, len(cues)))
        if len(cues) >= 10:
            return {'cues': cues, 'lang': _lang_of(code), 'series': prop.get('series', ''),
                    'season': _int(prop.get('season')), 'episode': _int(prop.get('episode')),
                    'title': prop.get('title', ''), 'kind': 'yle'}
    return None


def _vtt_segments_from_hls(master_url, want_lang):
    """HLS-mesterlista feliratsávja (darabolt WebVTT) -> egy összefűzött felirat-szöveg."""
    subs = [(l, u) for l, _, u in _hls_sub_tracks(master_url)]
    if not subs:
        return None, None
    subs.sort(key=lambda x: not x[0].startswith(want_lang))
    lang, pl_url = subs[0]
    return lang, _vtt_from_playlist(pl_url)


def _vtt_from_playlist(pl_url):
    """Egy feliratsáv lejátszási listájának összes WebVTT-darabja -> egy felirat-szöveg."""
    import threading
    pl = forditas.decode(forditas.http(pl_url, timeout=30))
    segs = [urllib.parse.urljoin(pl_url, l.strip()) for l in pl.splitlines() if l.strip() and not l.startswith('#')]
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
                res[i] = forditas.decode(forditas.http(segs[i], timeout=30))
            except Exception:
                res[i] = ''
    threads = [threading.Thread(target=work) for _ in range(16)]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(240)
    seen, blocks = set(), []
    for text in res:
        # az X-TIMESTAMP-MAP eltolást nem alkalmazzuk: a lejátszó idővonala ugyanattól a ponttól indul
        for block in re.split(r'\r?\n\r?\n', text.replace('\r\n', '\n')):
            if '-->' not in block:
                continue
            key = re.sub(r'\s+', ' ', block.strip())
            if key in seen:                         # a darabhatáron ismétlődő sor
                continue
            seen.add(key)
            blocks.append(block.strip())
    return 'WEBVTT\n\n' + '\n\n'.join(blocks) + '\n'


def srgssr_source(it_path):
    playing = xbmc.getInfoLabel('Player.Filenameandpath') or ''
    urn = srg_urn(it_path, playing)
    if not urn:
        log('SRG: nem találom a műsor azonosítóját (%s)' % it_path)
        return None
    bu = urn.split(':')[1]
    want = SRG_LANG.get(bu, 'fr')
    data = json.loads(forditas.http(SRG_IL % urn, timeout=30))
    chapters = data.get('chapterList') or []
    ch = next((c for c in chapters if c.get('urn') == urn), chapters[0] if chapters else {})
    ep = data.get('episode') or {}
    info = {'series': (data.get('show') or {}).get('title') or '',
            'season': _int(ep.get('seasonNumber')), 'episode': _int(ep.get('number')),
            'title': ch.get('title') or ep.get('title') or '', 'lang': want, 'kind': 'srgssr'}
    if (info['series'] or '').lower() in ('film', 'films', 'filme', 'cinéma', 'cinema'):
        info['series'] = ''                       # filmeknél a „műsor” csak a gyűjtőnév
        info['episode'] = None
    text = None
    subs = [x for x in ch.get('subtitleList') or [] if (x.get('format') or '').upper() in ('VTT', 'SRT', 'TTML')]
    subs.sort(key=lambda x: (not str(x.get('locale', '')).startswith(want), (x.get('format') or '') != 'VTT'))
    for x in subs:
        try:
            text = forditas.decode(forditas.http(x['url'], timeout=30))
            info['lang'] = str(x.get('locale') or want)[:2]
            break
        except Exception as e:
            log('SRG felirat letöltési hiba: %r' % e)
    if not text:
        for r in ch.get('resourceList') or []:
            if (r.get('protocol') or r.get('streaming')) == 'HLS' and not r.get('drmList'):
                try:
                    lang, text = _vtt_segments_from_hls(r['url'], want)
                except Exception as e:
                    log('SRG HLS-felirat hiba: %r' % e)
                    text = None
                if text:
                    info['lang'] = (lang or want)[:2]
                    break
    if not text:
        log('SRG: ehhez a műsorhoz nincs felirat (%s)' % urn)
        return None
    cues = forditas.parse_subs(text)
    if not cues:
        log('SRG: a felirat nem értelmezhető (%s)' % urn)
        return None
    info['cues'] = cues
    return info


def get_source(it, prop, since=0):
    """Az aktuális részhez tartozó idegen nyelvű felirat: dict(cues, lang, series, season, episode)."""
    if is_dr(it.get('path', '') + ' ' + xbmc.getInfoLabel('Player.Filenameandpath')):
        try:
            return dr_source(since)
        except Exception as e:
            log('DR felirat hiba: %r' % e)
            return None
    if prop and prop.get('kind') == 'yle' and prop.get('hls'):
        src = yle_source(prop)                     # a Yle-nél a HLS-sávok közül a kért nyelvűt választjuk
        if src:
            return src
    if prop and prop.get('path'):
        try:
            f = xbmcvfs.File(prop['path'])
            text = forditas.decode(f.readBytes())
            f.close()
            cues = forditas.parse_subs(text)
            if cues:
                return {'cues': cues, 'lang': prop.get('lang', 'it'), 'series': prop.get('series', ''),
                        'season': _int(prop.get('season')), 'episode': _int(prop.get('episode')),
                        'title': prop.get('title', ''), 'kind': prop.get('kind', '')}
        except Exception as e:
            log('jelzett felirat nem olvasható: %r' % e)
    if prop and prop.get('hls'):                    # a felirat a HLS-adásban van (Yle): darabokból rakjuk össze
        try:
            lang, text = _vtt_segments_from_hls(prop['hls'], prop.get('lang', 'fi')[:2])
            cues = forditas.parse_subs(text) if text else []
            if cues:
                lang = (lang or prop.get('lang', 'fi'))[:2]
                lang = {'fi': 'fi', 'sv': 'sv', 'sw': 'sv'}.get(lang, lang)
                return {'cues': cues, 'lang': lang, 'series': prop.get('series', ''),
                        'season': _int(prop.get('season')), 'episode': _int(prop.get('episode')),
                        'title': prop.get('title', ''), 'kind': prop.get('kind', '')}
            log('a HLS-adásban nincs felirat')
        except Exception as e:
            log('HLS-felirat hiba: %r' % e)
        return None
    if 'ivysilani' in (it.get('path', '') + xbmc.getInfoLabel('Player.Filenameandpath')).lower():
        try:
            return ivysilani_source(it.get('path', ''), since)
        except Exception as e:
            log('iVysílání felirat hiba: %r' % e)
            return None
    if srg_bu(it.get('path', '') + ' ' + xbmc.getInfoLabel('Player.Filenameandpath')):
        try:
            return srgssr_source(it.get('path', ''))
        except Exception as e:
            log('SRG adatok hiba: %r' % e)
            return None
    params = plugin_params(it.get('path', ''))
    if 'plugin.video.raitv' in it.get('path', '') and params.get('path_id'):
        try:
            return rai_episode(params['path_id'])
        except Exception as e:
            log('RaiPlay adatok hiba: %r' % e)
    return None


# ---------------------------------------------------------------- DR TV (dán közmédia)
DR_ADDON = 'plugin.video.drnu'          # a VPN-es saját példány (plugin.video.drnuhu) is erre illeszkedik
DR_ADDONS = ('plugin.video.drnuhu', 'plugin.video.drnu')


def is_dr(text):
    t = (text or '') + ' ' + (xbmc.getInfoLabel('Container.FolderPath') or '')
    return DR_ADDON in t


def dr_files(since):
    """A DR TV kiegészítő a lejátszás előtt a profilmappájába menti a dán feliratot
    ('Danish (file).da.srt', idegen nyelvű beszédhez 'Foreign language text (file).da.srt').
    Mindig ugyanaz a név, ezért csak az ennél a lejátszásnál frissen írt fájl számít."""
    paths = []
    for aid in DR_ADDONS:
        folder = xbmcvfs.translatePath('special://profile/addon_data/%s/' % aid)
        try:
            paths += [os.path.join(folder, n) for n in os.listdir(folder) if n.lower().endswith('.srt')]
        except OSError:
            pass
    if not paths:
        return []
    full = foreign = ''
    for aid in DR_ADDONS:
        try:
            import xbmcaddon
            dr = xbmcaddon.Addon(aid)
            full, foreign = dr.getLocalizedString(30050), dr.getLocalizedString(30051)
            break
        except Exception:
            pass
    out = []
    for p in paths:
        n = os.path.basename(p)
        try:
            mt = os.path.getmtime(p)
        except OSError:
            continue
        if mt < since - 5:
            continue
        low = n.lower()
        if foreign and n.startswith(foreign) or 'foreign' in low or 'fremmed' in low:
            rank = 1                      # csak az idegen nyelvű részek dán fordítása
        else:
            rank = 0                      # teljes dán felirat
        out.append((rank, -mt, p))
    return [p for _, _, p in sorted(out)]


def dr_source(since):
    files = []
    for _ in range(20):                   # a kiegészítő a lejátszás indításakor írja ki
        files = dr_files(since)
        if files:
            break
        xbmc.sleep(500)
    for p in files:
        with open(p, 'rb') as fh:
            cues = forditas.parse_subs(forditas.decode(fh.read()))
        if cues:
            log('DR felirat: %s (%d sor)' % (p, len(cues)))
            return {'cues': cues, 'lang': 'da', 'kind': 'dr'}
    return None


# ---------------------------------------------------------------- következő rész (RaiPlay)
def next_rai_item(container, current_path):
    if not container or 'plugin.video.raitv' not in container:
        return None
    q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Files.GetDirectory',
         'params': {'directory': container, 'media': 'video'}}
    try:
        r = json.loads(xbmc.executeJSONRPC(json.dumps(q)))
        files = [f.get('file', '') for f in r.get('result', {}).get('files', [])]
    except Exception:
        return None
    files = [f for f in files if 'mode=play' in f]
    if current_path in files:
        i = files.index(current_path)
        if i + 1 < len(files):
            return files[i + 1]
    return None


# ---------------------------------------------------------------- mentés
def compact(name):
    """'Mare fuori' -> 'Marefuori' (Tamás fájlnév-szokása: SorozatnévS1E01)."""
    return re.sub(r'[^\w]', '', name or '', flags=re.UNICODE)


def safe_folder(name):
    return re.sub(r'[\\/:*?"<>|]', '', name or '').strip().rstrip('.') or 'Ismeretlen sorozat'


AUTO_MARK = '.gepi'      # a gépi fordítások jele a fájlnévben: SorozatS1E05.gepi.srt


def file_name(folder_name, season, episode, title=''):
    if episode:
        return '%sS%dE%02d%s.srt' % (compact(folder_name), season or 1, episode, AUTO_MARK)
    if title:                                       # film: Felirat/Filmek/<Cím>.gepi.srt
        return safe_folder(title)[:80] + AUTO_MARK + '.srt'
    return '%s%s.srt' % (compact(folder_name), AUTO_MARK)


def is_auto(path):
    return AUTO_MARK + '.' in os.path.basename(path).lower()


# ---------------------------------------------------------------- letöltött feliratok (OpenSubtitles stb.)
LANG_HINTS = [('en', r'(?<![a-z])(en|eng|english|angol)(?![a-z])'), ('de', r'(?<![a-z])(de|ger|deu|german|deutsch|nemet)(?![a-z])'),
              ('fr', r'(?<![a-z])(fr|fre|fra|french|francais|francia)(?![a-z])'), ('it', r'(?<![a-z])(it|ita|italian|italiano|olasz)(?![a-z])'),
              ('es', r'(?<![a-z])(es|spa|spanish|espanol|spanyol)(?![a-z])')]
HU_HINT = r'(?<![a-z])(hu|hun|hungarian|magyar)(?![a-z])'
SUB_EXT = ('.srt', '.vtt', '.ass', '.ssa', '.sub')
OWN_DIRS = ('magyarfelirat', 'mediaset_subs')


def lang_from_name(name):
    n = name.lower()
    if re.search(HU_HINT, n):
        return 'hu'
    for code, rx in LANG_HINTS:
        if re.search(rx, n):
            return code
    return 'auto'


def download_dirs():
    """Ahová a Kodi és a feliratkereső kiegészítők (OpenSubtitles .org/.com) a letöltött feliratot teszik."""
    dirs = ['special://temp/', 'special://temp/oss/', 'special://temp/subtitles/']
    base = 'special://profile/addon_data/'
    try:
        for d in xbmcvfs.listdir(base)[0]:
            if d.startswith('service.subtitles.'):
                dirs += [base + d + '/temp/', base + d + '/']
    except Exception:
        pass
    try:
        q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.GetSettingValue',
             'params': {'setting': 'subtitles.custompath'}}
        cp = json.loads(xbmc.executeJSONRPC(json.dumps(q))).get('result', {}).get('value')
        if cp:
            dirs.append(cp)
    except Exception:
        pass
    return dirs


def fresh_downloaded(since):
    """A 'since' óta letöltött, nem magyar feliratfájl (a legújabb), vagy None."""
    import os
    best = None
    for d in download_dirs():
        if any(o in d for o in OWN_DIRS):
            continue
        try:
            files = xbmcvfs.listdir(d)[1]
        except Exception:
            continue
        for f in files:
            fl = f.lower()
            if not fl.endswith(SUB_EXT) or '.hu.' in fl or fl.endswith('.hu.srt'):
                continue
            path = xbmcvfs.translatePath(d + f) if d.startswith('special://') else d.rstrip('/\\') + '/' + f
            try:
                mt = os.path.getmtime(path)
            except OSError:
                try:
                    mt = xbmcvfs.Stat(path).st_mtime()
                except Exception:
                    continue
            if mt >= since and (best is None or mt > best[0]):
                best = (mt, path, f)
    if not best:
        return None
    lang = lang_from_name(best[2])
    if lang == 'hu':
        return None
    return {'path': best[1], 'lang': lang, 'name': best[2]}


def write_text(path, text):
    f = xbmcvfs.File(path, 'w')
    try:
        ok = f.write(text.encode('utf-8'))
    finally:
        f.close()
    return bool(ok) and xbmcvfs.exists(path)


def save(srt_text, series_dirs, roots, series_name, season, episode, title, fallback_root):
    """Elmenti a magyar feliratot. Először a sorozat meglévő mappájába, aztán a meghajtók
    Felirat mappájába, végül (ha a pendrive nem írható) a belső tárhelyre."""
    from felirat import join, basename                     # körkörös import elkerülése
    targets = []
    for d in series_dirs:
        targets.append((d, basename(d)))
    folder = safe_folder(series_name)
    fb = (fallback_root or '').rstrip('/\\').lower()
    # előbb a pendrive(ok) Felirat mappája, a belső tárhely csak a legvégén
    for r in roots:
        if r.rstrip('/\\').lower() != fb:
            targets.append((join(r, folder, True), folder))
    targets.append((join(fallback_root, folder, True), folder))
    for d, fname_base in targets:
        try:
            if not xbmcvfs.exists(d):
                xbmcvfs.mkdirs(d)
            path = join(d, file_name(fname_base, season, episode, title))
            if write_text(path, srt_text):
                return path
        except Exception as e:
            log('nem írható: %s (%r)' % (d, e))
    return None
