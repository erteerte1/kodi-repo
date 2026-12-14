# -*- coding: utf-8 -*-
"""Saját, rövid napló a hibakereséshez: a beállításokból megnézhető (Kodi naplója nélkül is)."""
import os
import threading
import time

import xbmcvfs

PATH = 'special://profile/addon_data/service.magyarfelirat/naplo.txt'
MAX_LINES = 400
_lock = threading.Lock()


def write(msg):
    try:
        p = xbmcvfs.translatePath(PATH)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        line = '%s  %s\n' % (time.strftime('%m-%d %H:%M:%S'), str(msg).replace('\n', ' ')[:600])
        with _lock:
            lines = []
            if os.path.exists(p):
                with open(p, encoding='utf-8', errors='replace') as f:
                    lines = f.readlines()[-(MAX_LINES - 1):]
            lines.append(line)
            with open(p, 'w', encoding='utf-8') as f:
                f.writelines(lines)
    except Exception:
        pass


def read():
    try:
        with open(xbmcvfs.translatePath(PATH), encoding='utf-8', errors='replace') as f:
            return f.read()
    except Exception:
        return ''
