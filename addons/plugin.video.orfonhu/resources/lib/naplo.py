# -*- coding: utf-8 -*-
"""A Kodi naplójának ORF-lejátszáshoz tartozó sorai, a legfrissebb felül (a képernyőről lefotózható)."""
import re

import xbmcgui
import xbmcvfs

KEYS = ('inputstream.adaptive', 'orfonhu', 'orf.at', 'ors.at', 'manifest', 'Manifest', 'vpnvalto',
        'OpenFile', 'Opening:', 'CVideoPlayer', 'drm', 'DRM', 'icense', 'Traceback', 'Error Type', 'Error Contents')
SKIP = ('.jpg', '.png', 'Repository add-on', 'elementum', 'GL_EXTENSIONS')


def _short(line):
    line = re.sub(r'^\d{4}-\d\d-\d\d ', '', line)
    line = re.sub(r'(userToken|token|hdnts|hdnea)=[^&|\s>"]+', r'\1=…', line)

    def url(m):
        u = m.group(0).split('?')[0]
        return u if len(u) <= 110 else u[:60] + '…' + u[-45:]

    return re.sub(r'https?://[^\s<>"|]+', url, line)[:400]


def select(lines, limit=80):
    out = [_short(l.rstrip()) for l in lines
           if any(k in l for k in KEYS) and not any(s in l for s in SKIP)]
    return out[-limit:][::-1]


def show():
    path = xbmcvfs.translatePath('special://logpath/kodi.log')
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = f.readlines()[-6000:]
    except Exception as e:
        xbmcgui.Dialog().ok('ORF ON', 'A Kodi naplóját nem tudom megnyitni: %s' % e)
        return
    sel = select(lines)
    xbmcgui.Dialog().textviewer('ORF napló – a legfrissebb felül (%d sor)' % len(sel), '\n'.join(sel) or 'Nincs ilyen sor.')
