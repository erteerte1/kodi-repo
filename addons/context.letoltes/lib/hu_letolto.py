# -*- coding: utf-8 -*-
"""Közös letöltő a saját közmédia-bővítményekhez (RaiPlay, iVysílání, france.tv).

Működése: a helyi menü „Letöltés” pontja a rész lejátszási címét „hudl=1” paraméterrel futtatja
(RunPlugin). A bővítmény elején a `shim()` hívás ilyenkor elfogja a lejátszást (setResolvedUrl):
nem indul el a videó, hanem a bővítmény által előkészített címet ez a modul tölti le.

- HLS (egyben lévő TS vagy fMP4 darabok): a darabokat egy fájlba fűzi.
- DASH / HLS külön kép- és hangsávval (fMP4): a két sávot külön letölti, majd egy MP4-be
  egyesíti (a hang sávszámát átírja, a darabokat időrendben összefésüli) – ffmpeg nélkül.
- Közvetlen MP4: egyszerű letöltés.
- Másolásvédett (Widevine) vagy AES-titkosított adást NEM tölt le, ezt jelzi.
A feliratokat SRT-ként menti a videó mellé (név.<nyelv>.srt), így a Kodi és a
„Magyar felirat automatikusan” szolgáltatás is megtalálja.
"""
import json
import os
import re
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ME = 'context.letoltes'
BUSY = 'hudl.busy'
STOP = 'hudl.stop'
META = 'hudl.meta'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'


class Stop(Exception):
    pass


class Refused(Exception):
    """Nem tölthető le (pl. másolásvédett) – csak értesítést kap a felhasználó."""


def log(m, level=xbmc.LOGINFO):
    xbmc.log('[%s] %s' % (ME, m), level)


def icon():
    try:
        return xbmcaddon.Addon(ME).getAddonInfo('icon')
    except Exception:
        return ''


def notify(msg, ms=6000):
    xbmcgui.Dialog().notification('Letöltés', msg, icon(), ms)


# ====================================================================== elfogás a bővítményben
def is_download(argv=None):
    argv = argv or sys.argv
    return len(argv) > 2 and 'hudl=1' in str(argv[2])


def shim(addon_id):
    """A bővítmény belépési pontján hívandó. Ha letöltés-kérés jött, elfogja a lejátszást."""
    if not is_download():
        return False
    sys.argv[2] = re.sub(r'[&?]?hudl=1', '', sys.argv[2])
    if sys.argv[2] and not sys.argv[2].startswith('?'):
        sys.argv[2] = '?' + sys.argv[2]
    captured = {'subs': []}
    base_li = xbmcgui.ListItem

    class _LI(base_li):
        def setSubtitles(self, subs):
            try:
                captured['subs'] = list(subs or [])
            except Exception:
                pass
            return base_li.setSubtitles(self, subs)

    xbmcgui.ListItem = _LI
    base_win = xbmcgui.Window

    class _Win(object):                      # a Magyar felirat jelzése ne zavarja a most futó műsort
        def __init__(self, *a):
            self._w = base_win(*a)

        def __getattr__(self, n):
            return getattr(self._w, n)

        @staticmethod
        def _k(k):
            return 'hudl.source' if k == 'magyarfelirat.source' else k

        def setProperty(self, k, v):
            return self._w.setProperty(self._k(k), v)

        def clearProperty(self, k):
            return self._w.clearProperty(self._k(k))

        def getProperty(self, k):
            return self._w.getProperty(self._k(k))

    xbmcgui.Window = _Win

    def _resolved(*a, **k):
        li = k.get('listitem') if 'listitem' in k else (a[2] if len(a) > 2 else None)
        ok = k.get('succeeded', a[1] if len(a) > 1 else True)
        try:
            if ok and li is not None:
                run(addon_id, li, captured['subs'])
            else:
                notify('A bővítmény nem adott letölthető címet')
        except Refused as e:
            notify(str(e), 8000)
        except Exception as e:
            import traceback
            log(traceback.format_exc(), xbmc.LOGERROR)
            xbmcgui.Dialog().ok('Letöltés', 'Nem sikerült: %s' % str(e)[:300])
        raise SystemExit(0)

    xbmcplugin.setResolvedUrl = _resolved
    return True


# ====================================================================== hálózat
def fetch(url, headers, timeout=40, tries=4):
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404, 410, 451):
                raise RuntimeError('a szerver elutasította (HTTP %d)' % e.code)
            last = e
        except Exception as e:
            last = e
        time.sleep(1 + 2 * i)
    raise last


def stream_to(url, headers, fh, progress=None):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get('Content-Length') or 0)
        got = 0
        while True:
            check_stop()
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    return got


def check_stop():
    if xbmcgui.Window(10000).getProperty(STOP) or xbmc.Monitor().abortRequested():
        raise Stop()


def _hdr_dict(s):
    return dict(urllib.parse.parse_qsl(s or '', keep_blank_values=True))


# ====================================================================== HLS
def _attrs(line):
    return dict((k, v.strip('"')) for k, v in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line))


def _pick(items, quality):
    items = sorted(items, key=lambda x: x[0], reverse=True)
    return items[{0: 0, 1: len(items) // 2, 2: len(items) - 1}.get(quality, 0)]


def hls_plan(url, text, headers, quality):
    """-> {'video': (init, [segs]), 'audio': (init, [segs]) | None, 'ts': bool}"""
    if '#EXT-X-STREAM-INF' in text:
        lines = text.splitlines()
        variants = []
        for i, l in enumerate(lines):
            if l.startswith('#EXT-X-STREAM-INF'):
                a = _attrs(l)
                for nxt in lines[i + 1:]:
                    if nxt.strip() and not nxt.startswith('#'):
                        variants.append((int(a.get('BANDWIDTH', '0') or 0), a, urllib.parse.urljoin(url, nxt.strip())))
                        break
        bw, a, vurl = _pick(variants, quality)
        log('HLS-változat: %d bit/s %s' % (bw, a.get('RESOLUTION', '')))
        audio_url = None
        if a.get('AUDIO'):
            cands = []
            for l in lines:
                if l.startswith('#EXT-X-MEDIA') and 'TYPE=AUDIO' in l:
                    m = _attrs(l)
                    if m.get('GROUP-ID') == a['AUDIO'] and m.get('URI'):
                        score = (m.get('DEFAULT') == 'YES') * 2 + ('description' not in (m.get('CHARACTERISTICS') or '')) * 4
                        cands.append((score, urllib.parse.urljoin(url, m['URI'])))
            if cands:
                audio_url = sorted(cands, reverse=True)[0][1]
        v = hls_media(vurl, headers)
        aud = hls_media(audio_url, headers) if audio_url else None
        return {'video': v, 'audio': aud}
    return {'video': hls_media(url, headers, text), 'audio': None}


def hls_media(url, headers, text=None):
    if text is None:
        text = fetch(url, headers).decode('utf-8', 'replace')
    init, segs = None, []
    for l in text.splitlines():
        l = l.strip()
        if l.startswith('#EXT-X-KEY'):
            meth = _attrs(l).get('METHOD', 'NONE')
            if meth != 'NONE':
                raise Refused('Ez az adás titkosított (%s), nem tölthető le' % meth)
        elif l.startswith('#EXT-X-MAP'):
            init = urllib.parse.urljoin(url, _attrs(l).get('URI', ''))
        elif l and not l.startswith('#'):
            segs.append(urllib.parse.urljoin(url, l))
    if not segs:
        raise RuntimeError('üres lejátszási lista')
    return init, segs


# ====================================================================== DASH
def _local(tag):
    return tag.split('}')[-1]


def _kids(el, name):
    return [c for c in el if _local(c.tag) == name]


def _dur(s):
    if not s:
        return 0.0
    m = re.match(r'P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?', s)
    if not m:
        return 0.0
    d, h, mi, se = m.groups()
    return int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + float(se or 0)


def _fill(tpl, rep_id, bw, number=None, t=None):
    def rep(m):
        name, fmt = m.group(1), m.group(2)
        val = {'RepresentationID': rep_id, 'Bandwidth': bw, 'Number': number, 'Time': t}.get(name)
        if val is None:
            return m.group(0)
        if fmt:
            return ('%' + fmt[1:]) % int(val)
        return str(val)
    return re.sub(r'\$(RepresentationID|Bandwidth|Number|Time)(%0\d+d)?\$', rep, tpl).replace('$$', '$')


def _base(url, *els):
    for el in els:
        if el is None:
            continue
        b = _kids(el, 'BaseURL')
        if b and (b[0].text or '').strip():
            url = urllib.parse.urljoin(url, b[0].text.strip())
    return url


def _protected(*els):
    for el in els:
        if el is not None and _kids(el, 'ContentProtection'):
            return True
    return False


def dash_plan(url, text, quality):
    root = ET.fromstring(text)
    if (root.get('type') or 'static') == 'dynamic':
        raise Refused('Élő adás – ez nem tölthető le')
    periods = _kids(root, 'Period')
    if not periods:
        raise RuntimeError('üres DASH-leírás')
    total = _dur(root.get('mediaPresentationDuration'))
    period = max(periods, key=lambda p: _dur(p.get('duration')) or total)     # a reklámos rövid szakaszok helyett
    pdur = _dur(period.get('duration')) or total
    videos, audios = [], []
    for aset in _kids(period, 'AdaptationSet'):
        ctype = (aset.get('contentType') or aset.get('mimeType') or '').split('/')[0]
        for rep in _kids(aset, 'Representation'):
            kind = ctype or (rep.get('mimeType') or '').split('/')[0]
            if kind not in ('video', 'audio'):
                continue
            if _protected(aset, rep):
                raise Refused('Ez a műsor másolásvédett (DRM), nem tölthető le')
            roles = ' '.join((r.get('value') or '') for r in _kids(aset, 'Role'))
            item = (int(rep.get('bandwidth') or 0), aset, rep, roles)
            (videos if kind == 'video' else audios).append(item)
    if not videos:
        raise RuntimeError('nincs videósáv a DASH-leírásban')
    vbw, vas, vrep, _ = _pick(videos, quality)
    out = {'video': dash_track(url, root, period, vas, vrep, pdur), 'audio': None}
    muxed = (vrep.get('codecs') or vas.get('codecs') or '').count(',') >= 1
    if audios and not muxed:
        good = [a for a in audios if 'description' not in a[3] and 'commentary' not in a[3]] or audios
        mains = [a for a in good if 'main' in a[3]] or good
        abw, aas, arep, _ = sorted(mains, key=lambda a: a[0], reverse=True)[0]
        out['audio'] = dash_track(url, root, period, aas, arep, pdur)
    log('DASH: videó %d bit/s, hang: %s' % (vbw, 'van' if out['audio'] else 'nincs külön'))
    return out


def dash_track(mpd_url, root, period, aset, rep, pdur):
    base = _base(mpd_url, root, period, aset, rep)
    rid, bw = rep.get('id', ''), rep.get('bandwidth', '')
    tpl_el = (_kids(rep, 'SegmentTemplate') or _kids(aset, 'SegmentTemplate') or _kids(period, 'SegmentTemplate') or [None])[0]
    if tpl_el is not None:
        outer = (_kids(aset, 'SegmentTemplate') or [None])[0]
        g = lambda k, d=None: tpl_el.get(k) if tpl_el.get(k) is not None else (outer.get(k) if outer is not None and outer.get(k) is not None else d)
        media, init = g('media'), g('initialization')
        start, ts = int(g('startNumber', '1')), int(g('timescale', '1'))
        init_url = urllib.parse.urljoin(base, _fill(init, rid, bw)) if init else None
        tl = _kids(tpl_el, 'SegmentTimeline') or (_kids(outer, 'SegmentTimeline') if outer is not None else [])
        segs = []
        if tl:
            t, n = 0, start
            ss = _kids(tl[0], 'S')
            for i, s in enumerate(ss):
                if s.get('t') is not None:
                    t = int(s.get('t'))
                d, r = int(s.get('d')), int(s.get('r') or 0)
                if r < 0:
                    nxt = int(ss[i + 1].get('t')) if i + 1 < len(ss) and ss[i + 1].get('t') else None
                    end = nxt if nxt is not None else int(pdur * ts)
                    r = max(0, (end - t + d - 1) // d - 1)
                for _ in range(r + 1):
                    segs.append(urllib.parse.urljoin(base, _fill(media, rid, bw, n, t)))
                    t += d
                    n += 1
        else:
            d = int(g('duration', '0'))
            if not d or not pdur:
                raise RuntimeError('a DASH-leírásból nem derül ki a hossz')
            count = int((pdur * ts + d - 1) // d)
            segs = [urllib.parse.urljoin(base, _fill(media, rid, bw, start + i, i * d)) for i in range(count)]
        return init_url, segs
    sl = (_kids(rep, 'SegmentList') or _kids(aset, 'SegmentList') or [None])[0]
    if sl is not None:
        ini = _kids(sl, 'Initialization')
        init_url = urllib.parse.urljoin(base, ini[0].get('sourceURL')) if ini and ini[0].get('sourceURL') else None
        segs = [urllib.parse.urljoin(base, s.get('media')) for s in _kids(sl, 'SegmentURL') if s.get('media')]
        return init_url, segs
    return None, [base]                     # SegmentBase: egyetlen teljes fájl


# ====================================================================== MP4-egyesítés
def _boxes(data, start=0, end=None):
    end = len(data) if end is None else end
    i = start
    while i + 8 <= end:
        size, typ = struct.unpack('>I4s', data[i:i + 8])
        hdr = 8
        if size == 1:
            size = struct.unpack('>Q', data[i + 8:i + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - i
        if size < hdr:
            break
        yield typ.decode('latin-1'), i, i + hdr, i + size
        i += size


def _child(data, s, e, name):
    for t, bs, ps, be in _boxes(data, s, e):
        if t == name:
            return bs, ps, be
    return None


def _box(name, payload):
    return struct.pack('>I4s', 8 + len(payload), name.encode()) + payload


def _track_info(moov):
    """[(track_id, timescale)] a moov trak-jaiból."""
    out = []
    for t, bs, ps, be in _boxes(moov):
        if t != 'trak':
            continue
        tk = _child(moov, ps, be, 'tkhd')
        v = moov[tk[1]]
        tid = struct.unpack('>I', moov[tk[1] + (20 if v == 1 else 12):][:4])[0]
        md = _child(moov, ps, be, 'mdia')
        mh = _child(moov, md[1], md[2], 'mdhd')
        v2 = moov[mh[1]]
        tscale = struct.unpack('>I', moov[mh[1] + (20 if v2 == 1 else 12):][:4])[0]
        out.append((tid, tscale))
    return out


def _set_tkhd_id(trak, new_id):
    trak = bytearray(trak)
    tk = _child(bytes(trak), 8, len(trak), 'tkhd')
    off = tk[1] + (20 if trak[tk[1]] == 1 else 12)
    trak[off:off + 4] = struct.pack('>I', new_id)
    return bytes(trak)


def merge_init(vinit, ainit):
    """Két egysávos init (ftyp+moov) -> egy kétsávos; visszaadja (init, hang_új_id, v_tscale, a_tscale)."""
    vm = _child(vinit, 0, len(vinit), 'moov')
    am = _child(ainit, 0, len(ainit), 'moov')
    if not vm or not am:
        raise RuntimeError('hiányzó moov az init-darabban')
    vmoov, amoov = vinit[vm[1]:vm[2]], ainit[am[1]:am[2]]
    vinfo, ainfo = _track_info(vmoov), _track_info(amoov)
    new_id = max(t for t, _ in vinfo) + 1
    old_aid = ainfo[0][0]
    parts, vmvex = [], None
    for t, bs, ps, be in _boxes(vmoov):
        if t == 'mvhd':
            mv = bytearray(vmoov[bs:be])
            mv[-4:] = struct.pack('>I', new_id + 1)
            parts.append(bytes(mv))
        elif t == 'mvex':
            vmvex = vmoov[ps:be]
        else:
            parts.append(vmoov[bs:be])
    atrak, atrex = None, None
    for t, bs, ps, be in _boxes(amoov):
        if t == 'trak' and atrak is None:
            atrak = _set_tkhd_id(amoov[bs:be], new_id)
        elif t == 'mvex':
            for t2, bs2, ps2, be2 in _boxes(amoov, ps, be):
                if t2 == 'trex':
                    tr = bytearray(amoov[bs2:be2])
                    if struct.unpack('>I', tr[12:16])[0] == old_aid or atrex is None:
                        tr[12:16] = struct.pack('>I', new_id)
                        atrex = bytes(tr)
    if atrex is None:
        atrex = _box('trex', struct.pack('>IIIIII', 0, new_id, 1, 0, 0, 0))
    mvex = _box('mvex', (vmvex or b'') + atrex)
    moov = _box('moov', b''.join(parts) + atrak + mvex)
    ftyp = vinit[:vm[0]]
    return ftyp + moov, new_id, vinfo[0][1], ainfo[0][1]


def _fragments(path, tscale, new_id=None):
    """(idő mp, bájtok) darabonként egy letöltött sávfájlból; az init utáni részből."""
    with open(path, 'rb') as f:
        pending = b''
        t_sec = 0.0
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            size, typ = struct.unpack('>I4s', hdr)
            extra = b''
            if size == 1:
                extra = f.read(8)
                size = struct.unpack('>Q', extra)[0]
            body = f.read(size - 8 - len(extra))
            typ = typ.decode('latin-1')
            box = hdr + extra + body
            if typ == 'moof':
                if pending:
                    yield t_sec, pending
                box = bytearray(box)
                for tt, bs, ps, be in _boxes(bytes(box), 8, len(box)):
                    if tt != 'traf':
                        continue
                    th = _child(bytes(box), ps, be, 'tfhd')
                    if th and new_id is not None:
                        box[th[1] + 4:th[1] + 8] = struct.pack('>I', new_id)
                    tf = _child(bytes(box), ps, be, 'tfdt')
                    if tf:
                        v = box[tf[1]]
                        bmdt = struct.unpack('>Q' if v == 1 else '>I', bytes(box[tf[1] + 4:tf[1] + (12 if v == 1 else 8)]))[0]
                        t_sec = bmdt / float(tscale or 1)
                pending = bytes(box)
            elif typ in ('mdat',):
                pending += box
            # ftyp/moov/styp/sidx/emsg/free: kimarad
        if pending:
            yield t_sec, pending


def _init_and_rest_offset(path):
    """A sávfájl eleje (ftyp+moov) bájtjai."""
    with open(path, 'rb') as f:
        data = b''
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            size, typ = struct.unpack('>I4s', hdr)
            extra = b''
            if size == 1:
                extra = f.read(8)
                size = struct.unpack('>Q', extra)[0]
            if typ in (b'moof', b'sidx', b'styp', b'mdat'):
                break
            data += hdr + extra + f.read(size - 8 - len(extra))
    return data


def merge_tracks(vpath, apath, out_path):
    vinit, ainit = _init_and_rest_offset(vpath), _init_and_rest_offset(apath)
    init, new_id, vts, ats = merge_init(vinit, ainit)
    vg, ag = _fragments(vpath, vts), _fragments(apath, ats, new_id)
    with open(out_path, 'wb') as out:
        out.write(init)
        v, a = next(vg, None), next(ag, None)
        while v or a:
            check_stop()
            if a is None or (v is not None and v[0] <= a[0]):
                out.write(v[1])
                v = next(vg, None)
            else:
                out.write(a[1])
                a = next(ag, None)


# ====================================================================== feliratok
def to_srt(text):
    text = text.replace('\r\n', '\n').replace('\ufeff', '')
    if '-->' in text and 'WEBVTT' not in text[:20] and re.search(r'\d+:\d\d:\d\d,\d', text):
        return text                                                       # már SRT
    if '<tt' in text[:3000]:
        cues = []
        for m in re.finditer(r'<p[^>]*?begin="([^"]+)"[^>]*?end="([^"]+)"[^>]*>(.*?)</p>', text, re.S):
            body = re.sub(r'<br\s*/?>', '\n', m.group(3))
            body = re.sub(r'<[^>]+>', '', body).strip()
            if body:
                cues.append((_tt(m.group(1)), _tt(m.group(2)), body))
        return ''.join('%d\n%s --> %s\n%s\n\n' % (i + 1, a, b, c) for i, (a, b, c) in enumerate(cues))
    out, n = [], 0
    for block in re.split(r'\n\s*\n', text):
        lines = block.strip().splitlines()
        for i, l in enumerate(lines):
            if '-->' in l:
                a, b = [x.strip().split(' ')[0] for x in l.split('-->')[:2]]
                body = '\n'.join(re.sub(r'<[^>]+>', '', x) for x in lines[i + 1:]).strip()
                if body:
                    n += 1
                    out.append('%d\n%s --> %s\n%s\n' % (n, _vt(a), _vt(b), body))
                break
    return '\n'.join(out)


def _vt(t):
    t = t.replace('.', ',')
    if t.count(':') == 1:
        t = '00:' + t
    return t


def _tt(t):
    m = re.match(r'(\d+):(\d+):(\d+)(?:[.:](\d+))?', t)
    if m:
        h, mi, s, f = m.groups()
        ms = int((f or '0').ljust(3, '0')[:3])
        return '%02d:%02d:%02d,%03d' % (int(h), int(mi), int(s), ms)
    m = re.match(r'([\d.]+)s', t)
    sec = float(m.group(1)) if m else 0.0
    return '%02d:%02d:%02d,%03d' % (sec // 3600, sec % 3600 // 60, sec % 60, (sec * 1000) % 1000)


def _lang_of(path, default):
    name = os.path.basename(urllib.parse.urlparse(path).path).lower()
    m = re.search(r'(?:^|[._-])([a-z]{2,3})(?:[._-]\d+)?\.(?:srt|vtt|ttml|xml|sub)$', name)
    lang = m.group(1) if m else default
    lang = {'ita': 'it', 'ces': 'cs', 'cze': 'cs', 'fra': 'fr', 'fre': 'fr', 'eng': 'en', 'deu': 'de', 'ger': 'de',
            'slk': 'sk', 'hun': 'hu'}.get(lang, lang)
    return lang if lang in ('it', 'cs', 'fr', 'en', 'de', 'sk', 'hu', 'es', 'pl', 'el') else default


# ====================================================================== fő folyamat
def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|]', '', s or '').strip().rstrip('.')
    return re.sub(r'\s+', ' ', s)[:120] or 'video'


def choose_folder():
    a = xbmcaddon.Addon(ME)
    folder = a.getSetting('folder')
    if folder and xbmcvfs.exists(folder):
        return folder
    folder = xbmcgui.Dialog().browse(3, 'Hova mentsem a letöltéseket? (pl. a pendrive)', 'files')
    if folder:
        a.setSetting('folder', folder)
    return folder


def _meta(li, announced):
    m = {}
    try:
        m = json.loads(xbmcgui.Window(10000).getProperty(META) or '{}')
    except Exception:
        pass
    show = announced.get('series') or m.get('show') or ''
    season = announced.get('season') or m.get('season')
    episode = announced.get('episode') or m.get('episode')
    title = m.get('title') or announced.get('title') or ''
    try:
        tag = li.getVideoInfoTag()
        show = show or tag.getTVShowTitle()
        title = title or tag.getTitle()
        season = season or (tag.getSeason() if tag.getSeason() > 0 else None)
        episode = episode or (tag.getEpisode() if tag.getEpisode() > 0 else None)
    except Exception:
        pass
    title = re.sub(r'\[/?[A-Z]+[^\]]*\]', '', title or li.getLabel() or '').strip()
    if show and episode:
        stem = '%s S%02dE%02d' % (show, int(season or 1), int(episode))
        if title and title.lower() != show.lower():
            stem += ' – ' + title
    else:
        stem = title or show or 'video'
    return safe_name(stem)


def run(addon_id, li, subs):
    win = xbmcgui.Window(10000)
    if win.getProperty(BUSY):
        notify('Már fut egy letöltés – várd meg, vagy állítsd le')
        return
    for prop in ('inputstream.adaptive.license_key', 'inputstream.adaptive.license_type', 'inputstream.adaptive.drm',
                 'inputstream.adaptive.drm_legacy'):
        if li.getProperty(prop):
            raise Refused('Ez a műsor másolásvédett (DRM), nem tölthető le')
    path = li.getPath() or ''
    url, _, hdrs = path.partition('|')
    headers = {'User-Agent': UA}
    headers.update(_hdr_dict(hdrs))
    headers.update(_hdr_dict(li.getProperty('inputstream.adaptive.stream_headers')))
    if not url.startswith('http'):
        raise Refused('Ehhez a műsorhoz nincs letölthető cím')
    try:
        announced = json.loads(win.getProperty('hudl.source') or '{}')
    except Exception:
        announced = {}
    folder = choose_folder()
    if not folder:
        return
    real = xbmcvfs.translatePath(folder)
    if not os.path.isdir(real):
        raise RuntimeError('a letöltési mappa nem helyi mappa: %s' % folder)
    stem = _meta(li, announced)
    try:
        quality = int(xbmcaddon.Addon(ME).getSetting('quality') or 0)
    except ValueError:
        quality = 0

    win.setProperty(BUSY, stem)
    win.clearProperty(STOP)
    bg = xbmcgui.DialogProgressBG()
    bg.create('Letöltés', stem)
    tmp_files = []
    final = None
    try:
        head = fetch(url, headers) if not re.search(r'\.(mp4|m4v|mkv)(\?|$)', url, re.I) else b''
        txt = head[:200].decode('utf-8', 'ignore')
        if head and '#EXTM3U' in txt:
            plan = hls_plan(url, head.decode('utf-8', 'replace'), headers, quality)
        elif head and '<MPD' in head[:3000].decode('utf-8', 'ignore'):
            plan = dash_plan(url, head.decode('utf-8', 'replace'), quality)
        else:
            plan = None
        state = {'done': 0, 'total': 1, 'bytes': 0, 't0': time.time()}

        def tick(extra=0):
            pct = int(100 * state['done'] / max(1, state['total']))
            mb = (state['bytes'] + extra) / 1048576.0
            bg.update(min(pct, 99), 'Letöltés – %d%%' % pct,
                      '%s  (%.0f MB, %.1f MB/s)' % (stem, mb, mb / max(1, time.time() - state['t0'])))

        if plan is None:                                    # közvetlen fájl
            final = os.path.join(real, stem + '.mp4')
            with open(final + '.resz', 'wb') as fh:
                tmp_files.append(final + '.resz')

                def prog(got, total):
                    state['total'], state['done'] = max(total, 1), got
                    tick()
                stream_to(url, headers, fh, prog)
            os.replace(final + '.resz', final)
            tmp_files.remove(final + '.resz')
        else:
            v_init, v_segs = plan['video']
            a = plan.get('audio')
            state['total'] = len(v_segs) + (len(a[1]) if a else 0)

            def get_track(init, segs, target):
                with open(target, 'wb') as fh:
                    if not init and len(segs) == 1:          # egyetlen teljes fájl (DASH SegmentBase)
                        def prog(got, total):
                            tick(got)
                        state['bytes'] += stream_to(segs[0], headers, fh, prog)
                        state['done'] += 1
                        return
                    if init:
                        fh.write(fetch(init, headers))
                    for s in segs:
                        check_stop()
                        data = fetch(s, headers)
                        fh.write(data)
                        state['done'] += 1
                        state['bytes'] += len(data)
                        if state['done'] % 3 == 0:
                            tick()

            is_ts = not v_init and v_segs and not re.search(r'\.(m4s|mp4|m4v|cmfv)(\?|$)', v_segs[0], re.I) \
                and not url.lower().split('?')[0].endswith('.mpd')
            if a is None:
                final = os.path.join(real, stem + ('.ts' if is_ts else '.mp4'))
                tmp_files.append(final + '.resz')
                get_track(v_init, v_segs, final + '.resz')
                os.replace(final + '.resz', final)
                tmp_files.remove(final + '.resz')
            else:
                if is_ts:
                    raise Refused('Ennél az adásnál a kép és a hang külön TS-folyam – ezt nem tudom egyesíteni')
                vt, at = os.path.join(real, stem + '.kep.resz'), os.path.join(real, stem + '.hang.resz')
                tmp_files += [vt, at]
                get_track(v_init, v_segs, vt)
                get_track(a[0], a[1], at)
                bg.update(99, 'Letöltés – egyesítés', stem)
                final = os.path.join(real, stem + '.mp4')
                tmp_files.append(final + '.resz')
                merge_tracks(vt, at, final + '.resz')
                os.replace(final + '.resz', final)
                tmp_files.remove(final + '.resz')
        # feliratok
        saved = 0
        default_lang = announced.get('lang') or {'plugin.video.raitvhu': 'it', 'plugin.video.ivysilanihu': 'cs',
                                                  'plugin.video.francetvhu': 'fr', 'plugin.video.ertflixhu': 'el'}.get(addon_id, 'xx')
        if not subs and announced.get('path'):
            subs = [announced['path']]
        used = set()
        for s in subs:
            try:
                if s.startswith('http'):
                    raw = fetch(s, headers)
                else:
                    f = xbmcvfs.File(s)
                    raw = bytes(f.readBytes())
                    f.close()
                text = raw.decode('utf-8-sig', 'replace')
                srt = to_srt(text)
                if not srt.strip():
                    continue
                lang = _lang_of(s, default_lang)
                if lang in used:
                    lang = '%s%d' % (lang, len(used))
                used.add(lang)
                with open(os.path.join(real, '%s.%s.srt' % (stem, lang)), 'w', encoding='utf-8') as fh:
                    fh.write(srt)
                saved += 1
            except Exception as e:
                log('felirat %s: %r' % (s, e), xbmc.LOGWARNING)
        bg.close()
        size = os.path.getsize(final) / 1048576.0
        notify('Kész: %s (%.0f MB%s)' % (stem, size, ', felirattal' if saved else ''), 9000)
        log('kész: %s, %d felirat' % (final, saved))
    except Stop:
        bg.close()
        notify('Letöltés leállítva', 4000)
    except Exception:
        bg.close()
        raise
    finally:
        for p in tmp_files:
            try:
                os.remove(p)
            except Exception:
                pass
        win.clearProperty(BUSY)
        win.clearProperty(STOP)
        win.clearProperty(META)
