# -*- coding: utf-8 -*-
"""Feliratsáv kinyerése egy DASH (MPD) manifestből SRT-be.

Kezeli: egyetlen fájlos feliratot (BaseURL .vtt/.ttml/.xml), darabolt TTML-t (stpp: XML az mp4 mdat
dobozában) és darabolt WebVTT-t (wvtt: vttc/payl dobozok, időzítés a tfdt/trun dobozokból).
A felirat nem titkosított, csak a kép és a hang (Widevine).
"""
import re
import struct
import threading
import urllib.parse
import xml.etree.ElementTree as ET

NS = '{urn:mpeg:dash:schema:mpd:2011}'


def _ms(x):
    x = max(0, int(round(x * 1000)))
    return '%02d:%02d:%02d,%03d' % (x // 3600000, x // 60000 % 60, x // 1000 % 60, x % 1000)


def _ttml_time(t, tick_rate=10000000):
    t = (t or '').strip()
    m = re.match(r'^(\d+):(\d+):(\d+)(?:[.:](\d+))?$', t)
    if m:
        h, mi, s, f = m.groups()
        return int(h) * 3600 + int(mi) * 60 + int(s) + (float('0.' + f) if f else 0)
    m = re.match(r'^([\d.]+)(h|m|s|ms|t)$', t)
    if m:
        v, u = float(m.group(1)), m.group(2)
        return {'h': v * 3600, 'm': v * 60, 's': v, 'ms': v / 1000, 't': v / tick_rate}[u]
    return 0.0


def ttml_cues(text):
    tick = re.search(r'tickRate="(\d+)"', text)
    tick = int(tick.group(1)) if tick else 10000000
    cues = []
    for m in re.finditer(r'<(?:\w+:)?p\b([^>]*)>(.*?)</(?:\w+:)?p>', text, re.S):
        attrs = m.group(1)
        b = re.search(r'\bbegin="([^"]+)"', attrs)
        e = re.search(r'\bend="([^"]+)"', attrs)
        if not b or not e:
            continue
        body = re.sub(r'<(?:\w+:)?br\s*/?>', '\n', m.group(2))
        body = re.sub(r'<[^>]+>', '', body)
        body = body.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&apos;', "'") \
            .replace('&quot;', '"')
        body = '\n'.join(l.strip() for l in body.splitlines() if l.strip())
        if body:
            cues.append((_ttml_time(b.group(1), tick), _ttml_time(e.group(1), tick), body))
    return cues


def vtt_cues(text):
    def t(s):
        p = s.strip().replace(',', '.').split(':')
        p = [float(x) for x in p]
        return p[0] * 3600 + p[1] * 60 + p[2] if len(p) == 3 else p[0] * 60 + p[1]
    cues = []
    for block in re.split(r'\r?\n\r?\n', text.replace('﻿', '')):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            if '-->' in line:
                a, b = line.split('-->')[:2]
                body = '\n'.join(re.sub(r'<[^>]+>', '', x) for x in lines[i + 1:]).strip()
                if body:
                    cues.append((t(a), t(b.split()[0]), body))
                break
    return cues


def to_srt(cues):
    cues = sorted(set(cues))
    out, n, last = [], 0, None
    for b, e, txt in cues:
        if last and last[2] == txt and abs(last[1] - b) < 0.05:      # darabhatáron kettévágott sor
            out[-1] = (out[-1][0], e, txt)
            last = out[-1]
            continue
        out.append((b, e, txt))
        last = out[-1]
    lines = []
    for b, e, txt in out:
        n += 1
        lines.append('%d\n%s --> %s\n%s\n' % (n, _ms(b), _ms(e), txt))
    return '\n'.join(lines)


# ---------------------------------------------------------------- mp4-dobozok (wvtt)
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
        yield typ.decode('latin-1'), i + hdr, i + size
        i += size


def _find(data, path, start=0, end=None):
    for typ, s, e in _boxes(data, start, end):
        if typ == path[0]:
            if len(path) == 1:
                return s, e
            return _find(data, path[1:], s, e)
    return None


def wvtt_cues(seg, timescale):
    cues = []
    moof = _find(seg, ['moof'])
    if not moof:
        return cues
    base = 0
    tfdt = _find(seg, ['moof', 'traf', 'tfdt'])
    if tfdt:
        ver = seg[tfdt[0]]
        base = struct.unpack('>Q', seg[tfdt[0] + 4:tfdt[0] + 12])[0] if ver == 1 else \
            struct.unpack('>I', seg[tfdt[0] + 4:tfdt[0] + 8])[0]
    default_dur = 0
    tfhd = _find(seg, ['moof', 'traf', 'tfhd'])
    if tfhd:
        flags = struct.unpack('>I', seg[tfhd[0]:tfhd[0] + 4])[0] & 0xFFFFFF
        p = tfhd[0] + 8
        if flags & 0x1:
            p += 8
        if flags & 0x2:
            p += 4
        if flags & 0x8:
            default_dur = struct.unpack('>I', seg[p:p + 4])[0]
    samples = []
    trun = _find(seg, ['moof', 'traf', 'trun'])
    if trun:
        s = trun[0]
        flags = struct.unpack('>I', seg[s:s + 4])[0] & 0xFFFFFF
        count = struct.unpack('>I', seg[s + 4:s + 8])[0]
        p = s + 8
        if flags & 0x1:
            p += 4
        if flags & 0x4:
            p += 4
        for _ in range(count):
            dur = size = None
            if flags & 0x100:
                dur = struct.unpack('>I', seg[p:p + 4])[0]
                p += 4
            if flags & 0x200:
                size = struct.unpack('>I', seg[p:p + 4])[0]
                p += 4
            if flags & 0x400:
                p += 4
            if flags & 0x800:
                p += 4
            samples.append((dur if dur is not None else default_dur, size))
    mdat = _find(seg, ['mdat'])
    if not mdat:
        return cues
    pos, t = mdat[0], base
    if not samples:
        samples = [(default_dur, mdat[1] - mdat[0])]
    for dur, size in samples:
        size = size if size is not None else mdat[1] - pos
        texts = []
        for typ, s, e in _boxes(seg, pos, pos + size):
            if typ == 'vttc':
                pl = _find(seg, ['payl'], s, e)
                if pl:
                    texts.append(seg[pl[0]:pl[1]].decode('utf-8', 'replace').strip())
        txt = re.sub(r'<[^>]+>', '', '\n'.join(x for x in texts if x)).strip()
        if txt and timescale:
            cues.append((t / float(timescale), (t + dur) / float(timescale), txt))
        pos += size
        t += dur
    return cues


def stpp_cues(seg):
    cues = []
    for m in re.finditer(rb'<\?xml.*?</(?:\w+:)?tt>|<(?:\w+:)?tt\b.*?</(?:\w+:)?tt>', seg, re.S):
        cues += ttml_cues(m.group(0).decode('utf-8', 'replace'))
    return cues


# ---------------------------------------------------------------- MPD
def _base(url, *els):
    for el in els:
        if el is None:
            continue
        b = el.find(NS + 'BaseURL')
        if b is not None and (b.text or '').strip():
            url = urllib.parse.urljoin(url, b.text.strip())
    return url


def _fill(tpl, rep_id, number=None, time=None, bandwidth=None):
    def sub(m):
        name, fmt = m.group(1), m.group(2)
        val = {'RepresentationID': rep_id, 'Number': number, 'Time': time, 'Bandwidth': bandwidth}.get(name)
        if val is None:
            return m.group(0)
        if fmt and name != 'RepresentationID':
            return ('%' + fmt[1:]) % int(val)
        return str(val)
    return re.sub(r'\$(RepresentationID|Number|Time|Bandwidth)(%0\d+d)?\$', sub, tpl).replace('$$', '$')


def _dur(s):
    m = re.match(r'P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?', s or '')
    if not m:
        return 0
    d, h, mi, sec = m.groups()
    return int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + float(sec or 0)


def text_tracks(mpd_text, mpd_url):
    """[{'lang', 'codec', 'kind': 'file'|'segments', 'urls': [...], 'init', 'timescale', 'label'}]"""
    root = ET.fromstring(mpd_text)
    total = _dur(root.get('mediaPresentationDuration'))
    tracks = []
    for period in root.findall(NS + 'Period'):
        pbase = _base(_base(mpd_url, root), period)
        pdur = _dur(period.get('duration')) or total
        for aset in period.findall(NS + 'AdaptationSet'):
            mime = (aset.get('mimeType') or '').lower()
            ctype = (aset.get('contentType') or '').lower()
            reps = aset.findall(NS + 'Representation')
            codecs = ' '.join([aset.get('codecs') or ''] + [r.get('codecs') or '' for r in reps]).lower()
            roles = ' '.join(r.get('value', '') for r in aset.findall(NS + 'Role')).lower()
            if not (ctype == 'text' or mime.startswith('text/') or 'ttml' in mime
                    or 'wvtt' in codecs or 'stpp' in codecs):
                continue
            if 'image' in mime or 'thumbnail' in roles:
                continue
            lang = (aset.get('lang') or 'fr').lower()
            label = (aset.findtext(NS + 'Label') or '') + ' ' + roles
            for rep in reps[:1]:
                rbase = _base(pbase, aset, rep)
                rid = rep.get('id', '')
                codec = (rep.get('codecs') or aset.get('codecs') or mime).lower()
                tpl = rep.find(NS + 'SegmentTemplate')
                if tpl is None:
                    tpl = aset.find(NS + 'SegmentTemplate')
                if tpl is None:
                    tracks.append({'lang': lang, 'codec': codec, 'kind': 'file', 'urls': [rbase], 'init': None,
                                   'timescale': 1, 'label': label})
                    continue
                ts = int(tpl.get('timescale') or 1)
                media = tpl.get('media')
                init = tpl.get('initialization')
                start = int(tpl.get('startNumber') or 1)
                urls = []
                tl = tpl.find(NS + 'SegmentTimeline')
                if tl is not None:
                    t, n = 0, start
                    for s in tl.findall(NS + 'S'):
                        if s.get('t') is not None:
                            t = int(s.get('t'))
                        d = int(s.get('d'))
                        for _ in range(int(s.get('r') or 0) + 1):
                            urls.append(urllib.parse.urljoin(rbase, _fill(media, rid, n, t, rep.get('bandwidth'))))
                            t += d
                            n += 1
                elif tpl.get('duration'):
                    seg = int(tpl.get('duration')) / float(ts)
                    count = int(pdur / seg + 0.999) if pdur else 0
                    for n in range(start, start + count):
                        urls.append(urllib.parse.urljoin(rbase, _fill(media, rid, n, None, rep.get('bandwidth'))))
                tracks.append({'lang': lang, 'codec': codec, 'kind': 'segments', 'urls': urls,
                               'init': urllib.parse.urljoin(rbase, _fill(init, rid)) if init else None,
                               'timescale': ts, 'label': label})
    tracks.sort(key=lambda x: (not x['lang'].startswith('fr'),
                               bool(re.search(r'sdh|malentend|caption|forced', x['label'] + x['codec']))))
    return tracks


def mdhd_timescale(init):
    m = _find(init, ['moov', 'trak', 'mdia', 'mdhd'])
    if not m:
        return None
    ver = init[m[0]]
    return struct.unpack('>I', init[m[0] + (20 if ver == 1 else 12):m[0] + (24 if ver == 1 else 16)])[0]


def extract(track, fetch, workers=8):
    """A sávból SRT-szöveg. fetch(url) -> bytes."""
    if track['kind'] == 'file':
        raw = fetch(track['urls'][0])
        txt = raw.decode('utf-8', 'replace')
        cues = ttml_cues(txt) if '<tt' in txt[:3000] else vtt_cues(txt)
        if not cues and raw[4:8] in (b'ftyp', b'moof', b'styp'):
            cues = stpp_cues(raw) or wvtt_cues(raw, track['timescale'])
        return to_srt(cues)
    timescale = track['timescale']
    if track.get('init'):
        try:
            timescale = mdhd_timescale(fetch(track['init'])) or timescale
        except Exception:
            pass
    urls = track['urls']
    res = [None] * len(urls)
    lock = threading.Lock()
    idx = {'i': 0}

    def work():
        while True:
            with lock:
                i = idx['i']
                idx['i'] += 1
            if i >= len(urls):
                return
            try:
                res[i] = fetch(urls[i])
            except Exception:
                res[i] = b''
    threads = [threading.Thread(target=work) for _ in range(workers)]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(300)
    cues = []
    wv = 'wvtt' in track['codec']
    for seg in res:
        if not seg:
            continue
        if wv:
            cues += wvtt_cues(seg, timescale)
        else:
            c = stpp_cues(seg)
            if not c and b'vttc' in seg:
                c = wvtt_cues(seg, timescale)
            cues += c
    return to_srt(cues)
