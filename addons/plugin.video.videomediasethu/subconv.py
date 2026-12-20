# -*- coding: utf-8 -*-
"""Convert ZDF captions (WebVTT or EBU-TT-D XML) to SubRip (.srt)."""
import html
import re
import xml.etree.ElementTree as ET

LANG2 = {'deu': 'de', 'ger': 'de', 'eng': 'en', 'fra': 'fr', 'fre': 'fr', 'ita': 'it',
         'spa': 'es', 'tur': 'tr', 'ara': 'ar', 'ukr': 'uk', 'rus': 'ru', 'pol': 'pl', 'hun': 'hu'}


def lang2(code):
    code = (code or 'deu').lower()
    return LANG2.get(code, code[:2])


def _fmt(t):
    if t < 0:
        t = 0
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return '%02d:%02d:%02d,%03d' % (h, m, s, ms)


def _clock(s, tick_rate=None):
    s = s.strip()
    m = re.match(r'^(?:(\d+):)?(\d+):(\d+(?:[.,]\d+)?)$', s)
    if m:
        return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + float(m.group(3).replace(',', '.'))
    m = re.match(r'^(\d+(?:\.\d+)?)(h|m|s|ms|t)$', s)
    if m:
        v, u = float(m.group(1)), m.group(2)
        return {'h': v * 3600, 'm': v * 60, 's': v, 'ms': v / 1000.0,
                't': v / float(tick_rate or 10000000)}[u]
    return 0.0


def _write_srt(cues):
    out = []
    for i, (a, b, text) in enumerate(cues, 1):
        text = '\n'.join(l.rstrip() for l in text.strip().splitlines() if l.strip())
        if text:
            out.append('%d\n%s --> %s\n%s\n' % (len(out) + 1, _fmt(a), _fmt(b), text))
    return '\n'.join(out)


_COLOURS = {'yellow': '#FFFF00', 'cyan': '#00FFFF', 'green': '#00FF00', 'blue': '#5F9FFF',
            'red': '#FF5050', 'magenta': '#FF00FF'}


def _colour_tags(text):
    """ARD/ZDF mark speakers with colours (<c.textYellow>...</c>); keep them as SRT font colours."""
    def repl(m):
        classes = m.group(1).lower()
        colour = next((v for k, v in _COLOURS.items() if k in classes), None)
        return '<font color="%s">%s</font>' % (colour, m.group(2)) if colour else m.group(2)
    return re.sub(r'<c((?:\.[\w-]+)*)>(.*?)</c>', repl, text, flags=re.S)


def vtt_to_srt(data):
    data = data.replace('\r\n', '\n').replace('\r', '\n')
    cues = []
    for block in re.split(r'\n{2,}', data):
        lines = block.strip('\n').split('\n')
        idx = next((i for i, l in enumerate(lines) if '-->' in l), None)
        if idx is None:
            continue
        a, b = lines[idx].split('-->')
        b = b.strip().split(' ')[0]
        text = '\n'.join(lines[idx + 1:])
        text = _colour_tags(text)
        # keep <i>/<b>/<u>/<font>, drop other tags (voice, class...)
        text = re.sub(r'<(?!/?(?:[ibu]|font)[ >])[^>]+>', '', text)
        cues.append((_clock(a), _clock(b), html.unescape(text)))
    return _write_srt(cues)


def _local(tag):
    return tag.split('}', 1)[-1]


def ebutt_to_srt(data, duration=None):
    root = ET.fromstring(data)
    tick_rate = None
    for k, v in root.attrib.items():
        if _local(k) == 'tickRate':
            tick_rate = float(v)

    # style id -> italic?
    italic_styles = set()
    for el in root.iter():
        if _local(el.tag) == 'style':
            sid = next((v for k, v in el.attrib.items() if _local(k) == 'id'), None)
            if sid and any(_local(k) == 'fontStyle' and v == 'italic' for k, v in el.attrib.items()):
                italic_styles.add(sid)

    def text_of(el):
        parts = [el.text or '']
        for ch in el:
            name = _local(ch.tag)
            if name == 'br':
                parts.append('\n')
            elif name == 'span':
                inner = text_of(ch)
                styles = set((ch.attrib.get('style') or '').split())
                if styles & italic_styles and inner.strip():
                    inner = '<i>%s</i>' % inner
                parts.append(inner)
            else:
                parts.append(text_of(ch))
            parts.append(ch.tail or '')
        return ''.join(parts)

    cues = []
    for p in root.iter():
        if _local(p.tag) != 'p':
            continue
        attrs = {_local(k): v for k, v in p.attrib.items()}
        if 'begin' not in attrs:
            continue
        a = _clock(attrs['begin'], tick_rate)
        b = _clock(attrs['end'], tick_rate) if 'end' in attrs else a + _clock(attrs.get('dur', '3s'), tick_rate)
        cues.append([a, b, text_of(p)])

    # Broadcast-style timecodes often start at 10:00:00 - shift them to 0.
    if cues:
        first = min(c[0] for c in cues)
        if first >= 36000 and (duration is None or duration < 36000):
            for c in cues:
                c[0] -= 36000
                c[1] -= 36000
    cues.sort(key=lambda c: c[0])
    return _write_srt(cues)


def to_srt(raw_bytes, fmt='', uri='', duration=None):
    text = raw_bytes.decode('utf-8-sig', errors='replace')
    head = text.lstrip()[:200]
    if 'webvtt' in (fmt or '').lower() or uri.lower().endswith('.vtt') or head.startswith('WEBVTT'):
        return vtt_to_srt(text)
    if head.startswith('<'):
        return ebutt_to_srt(raw_bytes, duration)
    if re.match(r'^\d+\s*\n\d\d:\d\d', head):  # already SRT
        return text
    return vtt_to_srt(text)


def rank_captions(captions, pref_lang='deu'):
    """Deduplicate by language; prefer WebVTT, then EBU-TT. Preferred language first."""
    by_lang = {}
    for c in captions:
        uri = c.get('uri') or c.get('url')
        if not uri:
            continue
        lang = (c.get('language') or 'deu').lower()
        fmt = (c.get('format') or '').lower()
        rank = 0 if ('webvtt' in fmt or uri.endswith('.vtt')) else 1 if 'ebu' in fmt or uri.endswith('.xml') else 2
        key = (lang, (c.get('class') or '').lower())
        if key not in by_lang or rank < by_lang[key][0]:
            by_lang[key] = (rank, {'uri': uri, 'format': fmt, 'language': lang, 'class': key[1]})
    items = [v[1] for v in by_lang.values()]
    items.sort(key=lambda c: (not c['language'].startswith(pref_lang[:2].lower()), c['class'] == 'hoh'))
    return items


def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|]+', ' ', s or '').strip()
    return re.sub(r'\s+', ' ', s)[:150] or 'zdf'


def nice_filename(video):
    """'Sorozat S03E03' like Tamas' own folder, or the film title."""
    series, title = video.get('series'), video.get('title')
    s, e = video.get('season'), video.get('episode')
    if series and e is not None:
        # ZDF often uses the year as season number; keep it as-is
        sn = 'S%02d' % s if isinstance(s, int) and s < 100 else ('S%s' % s if s else '')
        return safe_name('%s %sE%02d' % (series, sn, int(e)))
    return safe_name(title)
