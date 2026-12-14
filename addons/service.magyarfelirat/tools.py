# -*- coding: utf-8 -*-
"""A beállításokból indítható eszköz: a gépi (automatikus) fordítások listája és törlése."""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'lib'))

import xbmcaddon  # noqa: E402
import xbmcgui  # noqa: E402
import xbmcvfs  # noqa: E402

import felirat  # noqa: E402
import forras  # noqa: E402

LEGACY = re.compile(r'^[^\s_.]+S\d+E\d{2,3}\.srt$')     # régi gépi név: SorozatS1E05.srt


def walk(root, depth=3):
    out = []
    dirs, files = felirat.listdir(root)
    out += [felirat.join(root, f) for f in files if f.lower().endswith(forras.SUB_EXT)]
    if depth:
        for d in dirs:
            out += walk(felirat.join(root, d, True), depth - 1)
    return out


def manage():
    a = xbmcaddon.Addon()
    custom = [a.getSetting('custom%d' % i) for i in (1, 2, 3)]
    roots = felirat.find_subtitle_roots(a.getSetting('folder_name'), felirat.sbool(a, 'auto_scan', True), custom)
    internal = [felirat.fallback_root(),
                xbmcvfs.translatePath('special://profile/addon_data/service.magyarfelirat/Felirat/')]
    for r in internal:
        if xbmcvfs.exists(r) and r not in roots:
            roots.append(r)
    fb = [r.rstrip('/\\').lower() for r in internal]
    items, seen = [], set()
    for r in roots:
        for path in walk(r):
            if path in seen:
                continue
            seen.add(path)
            name = os.path.basename(path)
            in_internal = any(path.lower().startswith(x) for x in fb)
            if forras.is_auto(path) or in_internal:
                items.append((path, True))
            elif LEGACY.match(name):
                items.append((path, False))           # lehet saját is: alapból nincs kijelölve
    if not items:
        xbmcgui.Dialog().ok('Magyar felirat', 'Nem találtam gépi fordítást.')
        return
    labels = []
    for path, _ in items:
        li = xbmcgui.ListItem(os.path.basename(path), felirat.short_path(path))
        labels.append(li)
    pre = [i for i, (_, sure) in enumerate(items) if sure]
    sel = xbmcgui.Dialog().multiselect('Gépi fordítások – a kijelölteket törlöm', labels, preselect=pre,
                                       useDetails=True)
    if not sel:
        return
    if not xbmcgui.Dialog().yesno('Magyar felirat', '%d feliratfájlt törlök. Biztos?' % len(sel)):
        return
    n = 0
    for i in sel:
        if xbmcvfs.delete(items[i][0]):
            n += 1
    xbmcgui.Dialog().notification('Magyar felirat', '%d gépi fordítás törölve' % n)


def show_log():
    import naplo
    text = naplo.read()
    lines = text.splitlines()[::-1]               # a legfrissebb elöl
    xbmcgui.Dialog().textviewer('Magyar felirat – napló (legfrissebb elöl)',
                                '\n'.join(lines) or 'A napló még üres.')


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'naplo':
        show_log()
    else:
        manage()
