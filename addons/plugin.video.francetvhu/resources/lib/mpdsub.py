# -*- coding: utf-8 -*-
"""Feliratsáv kinyerése egy DASH (MPD) manifestből SRT-be.

Kezeli: egyetlen fájlos feliratot (BaseURL .vtt/.ttml/.xml), darabolt TTML-t (stpp: XML az mp4 mdat
dobozában) és darabolt WebVTT-t (wvtt: vttc/payl dobozok, időzítés a tfdt/trun dobozokból).
A felirat nem titkosított, csak a kép és a hang (Widevine).
"""
import os
import re
import struct
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET

NS = '{urn:mpeg:dash:schema:mpd:2011}'


def _ms(x):
    x = max(0, int(round(x * 1000)))
    return '%02d:%02d:%02d,%03d' % (x // 3600000, x // 60000 % 60, x // 1000 % 60, x % 1000)


# ---------------------------------------------------------------- a beszélők színe
# A kijelzett felirat színtelen marad; a színes változat (<név>.szines.srt) a „Magyar felirat” fordítónak készül.
COLOURS = {'yellow': '#ffff00', 'cyan': '#00ffff', 'aqua': '#00ffff', 'lime': '#00ff00', 'green': '#00ff00',
           'magenta': '#ff00ff', 'fuchsia': '#ff00ff', 'red': '#ff0000', 'blue': '#0000ff'}
_FONT = re.compile(r'</?font[^>]*>')


def colour(value):
    """Színnév, #rrggbb(aa) vagy rgb() -> '#rrggbb'; fehérnél, feketénél és ismeretlennél ''."""
    v = (value or '').strip().lower()
    m = re.match(r'rgba?\((\d+)[,\s]+(\d+)[,\s]+(\d+)', v)
    if m:
        v = '#%02x%02x%02x' % tuple(min(255, int(x)) for x in m.groups())
    m = re.match(r'^(#[0-9a-f]{6})(?:[0-9a-f]{2})?$', v)
    v = m.group(1) if m else COLOURS.get(v, '')
    return '' if v in ('#ffffff', '#000000') else v


def class_colour(classes, styles):
    for c in classes.lower().split('.'):
        if not c or c.startswith(('bg', 'back')):
            continue
        if c in styles:
            return styles[c]
        n = re.sub(r'^(?:text|colou?r|fg)[_-]?', '', c)
        got = colour('#' + n if re.match(r'^[0-9a-f]{6}$', n) else n)
        if got or n == 'white':
            return got
    return None


def vtt_styles(text):
    out = {}
    for m in re.finditer(r'::cue\(\s*c?\.([\w-]+)\s*\)\s*\{([^}]*)\}', text):
        c = re.search(r'(?<![\w-])color\s*:\s*([^;}]+)', m.group(2))
        if c:
            out[m.group(1).lower()] = colour(c.group(1))
    return out


def ttml_styles(text):
    out = {}
    for m in re.finditer(r'<(?:\w+:)?style\b([^>]*)>', text):
        i, c = re.search(r'\bid="([^"]+)"', m.group(1)), re.search(r'(?<![\w-])color="([^"]+)"', m.group(1))
        if i and c:
            out[i.group(1)] = colour(c.group(1))
    return out


def attr_colour(attrs, styles):
    """Egy TTML-elem színe; None, ha nem ad meg színt (akkor a szülőé marad)."""
    c = re.search(r'(?<![\w-])color="([^"]+)"', attrs)
    if c:
        return colour(c.group(1))
    m = re.search(r'\bstyle="([^"]+)"', attrs)
    for x in (m.group(1).split() if m else []):
        if x in styles:
            return styles[x]
    return None


def paint(body, pick, start='', br=False):
    """[[(szín, szöveg), ...], ...] soronként. pick(címkenév, jellemzők) -> szín vagy None."""
    lines, stack = [[]], [start]
    for part in re.split(r'(<[^>]+>)' if br else r'(<[^>\n]+>)', body):
        m = re.match(r'<(/?)([\w:]*)(.*?)(/?)>$', part, re.S)
        if m:
            name = m.group(2).split(':')[-1].lower()
            if br and name == 'br' and not m.group(1):
                lines.append([])
            elif name in ('c', 'span') and m.group(1):
                if len(stack) > 1:
                    stack.pop()
            elif name in ('c', 'span') and not m.group(4):
                got = pick(name, m.group(3))
                stack.append(stack[-1] if got is None else got)
            continue
        for k, x in enumerate(part.splitlines(True)):
            t = x.rstrip('\r\n')
            if t:
                lines[-1].append((stack[-1], t))
            if t != x:
                lines.append([])
    return lines


def join_lines(lines, strip=False):
    """A sorok szöveggé fűzve, a színes részek <font> címkében. strip: soronként levágja a szélső szóközöket."""
    out = []
    for segs in lines:
        segs = [list(x) for x in segs]
        merged = []
        for c, t in segs:
            if merged and merged[-1][0] == c:
                merged[-1][1] += t
            else:
                merged.append([c, t])
        if strip:
            while merged and not merged[0][1].strip():
                merged.pop(0)
            while merged and not merged[-1][1].strip():
                merged.pop()
            if merged:
                merged[0][1] = merged[0][1].lstrip()
                merged[-1][1] = merged[-1][1].rstrip()
        out.append(''.join('<font color="%s">%s</font>' % (c, t) if c and t.strip() else t for c, t in merged))
    return out


def trim(lines):
    """A teljes szöveg elejéről és végéről levágja az üres sorokat és a szóközöket."""
    while lines and not ''.join(t for _, t in lines[0]).strip():
        lines = lines[1:]
    while lines and not ''.join(t for _, t in lines[-1]).strip():
        lines = lines[:-1]
    lines = [list(l) for l in lines]
    if lines:
        while not lines[0][0][1].strip():
            lines[0].pop(0)
        while not lines[-1][-1][1].strip():
            lines[-1].pop()
        c, t = lines[0][0]
        lines[0][0] = (c, t.lstrip())
        c, t = lines[-1][-1]
        lines[-1][-1] = (c, t.rstrip())
    return lines


def vtt_body(text, styles):
    return '\n'.join(join_lines(trim(paint(text, lambda name, a: class_colour(a.split(' ')[0], styles) if name == 'c' else None))))


def plain(srt):
    return _FONT.sub('', srt)


def write(path, srt):
    """A színtelen felirat a megadott helyre; ha van benne szín, mellé a színes változat is."""
    side = re.sub(r'\.srt$', '', path) + '.szines.srt'
    with open(path, 'w', encoding='utf-8') as f:
        f.write(plain(srt))
    if plain(srt) != srt:
        with open(side, 'w', encoding='utf-8') as f:
            f.write(srt)
    elif os.path.exists(side):
        os.remove(side)


def coloured(path):
    """A fordítónak átadandó fájl: a színes változat, ha van."""
    side = re.sub(r'\.srt$', '', path or '') + '.szines.srt'
    return side if path and os.path.exists(side) else path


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
    styles = ttml_styles(text)
    for m in re.finditer(r'<(?:\w+:)?p\b([^>]*)>(.*?)</(?:\w+:)?p>', text, re.S):
        attrs = m.group(1)
        b = re.search(r'\bbegin="([^"]+)"', attrs)
        e = re.search(r'\bend="([^"]+)"', attrs)
        if not b or not e:
            continue
        lines = paint(m.group(2), lambda name, a: attr_colour(a, styles), attr_colour(attrs, styles) or '', br=True)
        lines = [[(c, t.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&apos;', "'")
                   .replace('&quot;', '"')) for c, t in l] for l in lines]
        body = '\n'.join(l for l in join_lines(lines, strip=True) if l)
        if body:
            cues.append((_ttml_time(b.group(1), tick), _ttml_time(e.group(1), tick), body))
    return cues


def vtt_cues(text):
    def t(s):
        p = s.strip().replace(',', '.').split(':')
        p = [float(x) for x in p]
        return p[0] * 3600 + p[1] * 60 + p[2] if len(p) == 3 else p[0] * 60 + p[1]
    cues = []
    styles = vtt_styles(text)
    for block in re.split(r'\r?\n\r?\n', text.replace('﻿', '')):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            if '-->' in line:
                a, b = line.split('-->')[:2]
                body = vtt_body('\n'.join(lines[i + 1:]), styles)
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
        txt = vtt_body('\n'.join(x for x in texts if x), {})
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


def fetch_all(urls, fetch, workers=8, rounds=3, pause=1.0, limit=100):
    """A feliratdarabok letöltése; ami nem jön le, azt újra kéri. (darabok, végleg hiányzók száma)
    Hiányos eredeti felirathoz a máshol már elkészült fordítás sem ismerhető fel."""
    res, gone = [None] * len(urls), set()
    stop = time.time() + limit
    for n in range(rounds):
        todo = [i for i, r in enumerate(res) if r is None and i not in gone]
        if not todo or (n and time.time() > stop):
            break
        if n:
            time.sleep(pause * n)
        it, lock = iter(todo), threading.Lock()

        def work():
            while True:
                with lock:
                    i = next(it, None)
                if i is None:
                    return
                if n and time.time() > stop:
                    return
                try:
                    res[i] = fetch(urls[i])
                except Exception as e:
                    if getattr(e, 'code', 0) in (404, 410):      # ilyen darab nincs (pl. az adás végén túl)
                        gone.add(i)
        threads = [threading.Thread(target=work) for _ in range(workers)]
        for t in threads:
            t.daemon = True
            t.start()
        for t in threads:
            t.join(300)
    return res, sum(1 for i, r in enumerate(res) if r is None and i not in gone)


def extract(track, fetch, workers=8):
    """A sávból SRT-szöveg. fetch(url) -> bytes. A track['missing'] a végleg le nem jött darabok száma."""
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
    res, track['missing'] = fetch_all(track['urls'], fetch, workers)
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
