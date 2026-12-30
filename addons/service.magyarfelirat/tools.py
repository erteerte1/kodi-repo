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


def upload():
    """A pendrive-on lévő magyar feliratok feltöltése a közös tárba (dobozonként elég egyszer)."""
    import megosztas
    import posta
    a = xbmcaddon.Addon()
    dlg = xbmcgui.Dialog()
    roots = felirat.sub_roots(a)
    if not felirat.sbool(a, 'share', True):
        dlg.ok('Magyar felirat', 'A közös tár ki van kapcsolva a beállításokban.')
        return
    client = felirat.posta_client(a, roots, 'share')
    if not client:
        dlg.ok('Magyar felirat', 'Nem találom a GitHub-kulcsot (Felirat/%s).' % posta.KEY_FILE)
        return
    fb = felirat.fallback_root()
    if xbmcvfs.exists(fb) and fb not in roots:
        roots.append(fb)
    bar = xbmcgui.DialogProgress()
    bar.create('Magyar felirat', 'Feliratok keresése…')
    loose = []
    try:
        files, skipped = megosztas.collect(roots, lambda name: bar.update(0, 'Feliratok olvasása: %s' % name), loose)
        for f in loose:
            felirat.log('sorozatmappán kívül van, kihagyva: %s' % f)
        own = sum(1 for p in files if p.startswith(megosztas.DIRS[0]))
        felirat.log('feltöltésre: %d saját, %d gépi; kihagyva: %d' % (own, len(files) - own, skipped))

        def progress(done, total):
            bar.update(int(100 * done / total) if total else 100, 'Feltöltés: %d / %d' % (done, total))
            return not bar.iscanceled()
        n = client.upload_many(files, progress) if files else 0
    except posta.PostaHiba as e:
        bar.close()
        dlg.ok('Magyar felirat', 'A feltöltés megszakadt: %s.[CR]Később nyugodtan újraindíthatod, folytatja.' % e)
        return
    except Exception as e:
        bar.close()
        felirat.log('feltöltési hiba: %r' % e)
        dlg.ok('Magyar felirat', 'A feltöltés hibával leállt. A részletek a naplóban vannak.')
        return
    bar.close()
    dlg.ok('Magyar felirat', 'Magyar felirat a meghajtókon: %d (saját: %d, gépi: %d).[CR]Most feltöltve: %d. A többi már fent volt.[CR]'
           'Kihagyva: %d (nem magyar vagy nem olvasható), %d (nincs sorozatmappában).'
           % (len(files), own, len(files) - own, n, skipped, len(loose))
           if not (n < len(files) and bar.iscanceled()) else 'Megszakítva. Eddig feltöltve: %d.' % n)


def show_log():
    import naplo
    text = naplo.read()
    lines = text.splitlines()[::-1]               # a legfrissebb elöl
    xbmcgui.Dialog().textviewer('Magyar felirat – napló (legfrissebb elöl)',
                                '\n'.join(lines) or 'A napló még üres.')


def redo():
    """Az épp nézett rész újrafordítása; a munkát a háttérszolgáltatás végzi."""
    import xbmc
    dlg = xbmcgui.Dialog()
    if not xbmc.Player().isPlayingVideo():
        dlg.ok('Magyar felirat', 'Indítsd el azt a részt, amelyet újra akarsz fordíttatni, és lejátszás közben '
                                 'válaszd ezt a menüpontot.')
        return
    if dlg.yesno('Magyar felirat', 'Újrafordítsam az épp nézett rész feliratát?[CR]A mostani a végéig a képernyőn '
                 'marad, a régi gépi változatot félreteszem. A saját feliratodhoz nem nyúlok.',
                 nolabel='Nem', yeslabel='Igen'):
        xbmcgui.Window(10000).setProperty(felirat.REDO_PROP, '1')


def menu():
    """A Programok közül vagy a Kedvencekből indítva."""
    items = [('Az épp nézett rész újrafordítása', redo), ('Gépi fordítások kezelése (lista, törlés)', manage),
             ('Meglévő magyar feliratok feltöltése', upload), ('Napló', show_log),
             ('Beállítások', lambda: xbmcaddon.Addon().openSettings())]
    i = xbmcgui.Dialog().select('Magyar felirat', [t for t, _ in items])
    if i >= 0:
        items[i][1]()


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'naplo':
        show_log()
    elif len(sys.argv) > 1 and sys.argv[1] == 'feltoltes':
        upload()
    elif len(sys.argv) > 1 and sys.argv[1] == 'ujra':
        redo()
    elif len(sys.argv) > 1 and sys.argv[1] == 'lista':
        manage()
    else:
        menu()
