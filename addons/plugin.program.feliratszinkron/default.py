# -*- coding: utf-8 -*-
import os
import sys
from urllib.parse import urlencode, parse_qsl

import xbmc
import xbmcgui
import xbmcplugin
import xbmcvfs

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'lib'))
import core  # noqa: E402

BASE = sys.argv[0]
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].lstrip('-').isdigit() else -1
ARGS = dict(parse_qsl(sys.argv[2][1:])) if len(sys.argv) > 2 else {}
ICON = os.path.join(core.ADDON.getAddonInfo('path'), 'resources', 'icon.png')
TITLE = 'Feliratszinkron'


def url(**kw):
    return BASE + '?' + urlencode(kw)


def notify(msg, ms=4000):
    xbmcgui.Dialog().notification(TITLE, msg, ICON, ms)


def run(action, **kw):
    return 'RunPlugin(%s)' % url(action=action, **kw)


def colored(text, color):
    return '[COLOR %s]%s[/COLOR]' % (color, text)


def count_label(have, total):
    if total == 0:
        return colored('üres', 'grey')
    if have == total:
        return colored('%d/%d' % (have, total), 'lime')
    if have == 0:
        return colored('0/%d' % total, 'grey')
    return colored('%d/%d' % (have, total), 'yellow')


def add_item(label, link, folder, ctx=None, plot=''):
    li = xbmcgui.ListItem(label)
    li.setArt({'icon': ICON, 'thumb': ICON})
    if plot:
        li.getVideoInfoTag().setPlot(plot)
    if ctx:
        li.addContextMenuItems(ctx)
    xbmcplugin.addDirectoryItem(HANDLE, link, li, folder)


# ---------------------------------------------------------------- nézetek
def check_setup():
    if not core.setting('source').strip():
        xbmcgui.Dialog().ok(TITLE, 'Még nincs beállítva a gép feliratmappája.\n'
                                   'A Beállításokban válaszd ki a megosztott mappát '
                                   '(pl. smb://192.168.1.10/Feliratok/).')
        core.ADDON.openSettings()
        return False
    if not core.source_ok():
        xbmcgui.Dialog().ok(TITLE, 'Nem érem el a gép feliratmappáját.\n'
                                   'Be van kapcsolva a gép, és ugyanazon a hálózaton van a box? '
                                   'Ellenőrizd a megosztást és a Kodi SMB-beállításait.')
        return False
    return True


def browse(rel=''):
    if not check_setup():
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    xbmcplugin.setContent(HANDLE, 'files')
    src_dir = core.join(core.source_root(), rel)
    dirs, files = core.listdir(src_dir)
    exts = core.extensions()
    files = [f for f in files if core.wanted(f, exts)]
    show_counts = core.setting_bool('show_counts') or bool(rel)

    if not rel:
        add_item(colored('» Minden hiányzó felirat letöltése', 'lime'), url(action='sync', rel=''), False,
                 plot='Végigmegy az összes sorozaton, és letölti, ami még nincs a boxon.')
    else:
        add_item(colored('» Ennek a mappának a szinkronizálása', 'lime'), url(action='sync', rel=rel), False,
                 plot='Letölti a mappából (és almappáiból) mindazt, ami még hiányzik a boxról.')

    progress = None
    if show_counts and len(dirs) > 15:
        progress = xbmcgui.DialogProgressBG()
        progress.create(TITLE, 'Állapot felmérése…')
    for i, d in enumerate(dirs):
        r = core.rel_join(rel, d)
        label = d
        if show_counts:
            if progress:
                progress.update(int(i * 100 / len(dirs)), TITLE, d)
            have, total = core.counts(r)
            label = '%s   %s' % (d, count_label(have, total))
        ctx = [('Mappa szinkronizálása', run('sync', rel=r)),
               ('Letöltési mappa megnyitása', 'Container.Update(%s)' % url(action='local', rel=r))]
        add_item(label, url(action='browse', rel=r), True, ctx)
    if progress:
        progress.close()

    compare = core.setting_bool('compare_size')
    for f in files:
        r = core.rel_join(rel, f)
        st = core.status_of(r, compare=compare)
        tag = {core.PRESENT: colored('[boxon]', 'lime'),
               core.CHANGED: colored('[frissült]', 'yellow'),
               core.MISSING: colored('[hiányzik]', 'grey')}[st]
        ctx = [('Letöltés / újra letöltés', run('get', rel=r, force='1'))]
        if st != core.MISSING:
            ctx.append(('Törlés a boxról', run('delete', rel=r)))
        add_item('%s   %s' % (f, tag), url(action='get', rel=r), False, ctx)

    add_item(colored('Beállítások', 'grey'), url(action='settings'), False)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def local_view(rel=''):
    """A boxon lévő letöltési mappa tartalma (csak megtekintés)."""
    path = core.join(core.target_root(), rel)
    dirs, files = core.listdir(path)
    for d in dirs:
        add_item(d, url(action='local', rel=core.rel_join(rel, d)), True)
    for f in files:
        add_item(f, url(action='noop'), False)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


# ---------------------------------------------------------------- műveletek
def get(rel, force=False):
    st = core.status_of(rel)
    if st == core.PRESENT and not force:
        if not xbmcgui.Dialog().yesno(TITLE, 'Ez a felirat már a boxon van.\nLetöltöd újra?'):
            return
    try:
        ok = core.download(rel)
    except Exception as exc:  # noqa
        xbmcgui.Dialog().ok(TITLE, 'Hiba a letöltéskor:\n%s' % exc)
        return
    notify(('Letöltve: ' if ok else 'Nem sikerült: ') + rel.rsplit('/', 1)[-1])
    xbmc.executebuiltin('Container.Refresh')


def do_sync(rel):
    if not check_setup():
        return
    dlg = xbmcgui.DialogProgress()
    dlg.create(TITLE, 'Felmérés: mi van már a boxon…')
    try:
        new, upd, err, total = core.sync(rel, dlg)
        cancelled = dlg.iscanceled()
    except Exception as exc:  # noqa
        dlg.close()
        xbmcgui.Dialog().ok(TITLE, 'Hiba a szinkronizáláskor:\n%s' % exc)
        return
    dlg.close()
    if new == upd == err == 0:
        msg = 'Minden megvan a boxon (%d felirat).' % total
    else:
        msg = 'Új: %d, frissített: %d' % (new, upd)
        if err:
            msg += ', hibás: %d' % err
        if cancelled:
            msg += ' (megszakítva)'
    xbmcgui.Dialog().ok(TITLE, msg + '\n\nHely: ' + core.join(core.target_root(), rel))
    xbmc.executebuiltin('Container.Refresh')


def delete(rel):
    if xbmcgui.Dialog().yesno(TITLE, 'Törlöd a boxról?\n%s' % rel):
        xbmcvfs.delete(core.join(core.target_root(), rel))
        xbmc.executebuiltin('Container.Refresh')


def main():
    action = ARGS.get('action', 'browse')
    rel = ARGS.get('rel', '')
    if action == 'browse':
        browse(rel)
    elif action == 'local':
        local_view(rel)
    elif action == 'get':
        get(rel, ARGS.get('force') == '1')
    elif action == 'sync':
        do_sync(rel)
    elif action == 'delete':
        delete(rel)
    elif action == 'settings':
        core.ADDON.openSettings()
        xbmc.executebuiltin('Container.Refresh')


if __name__ == '__main__':
    main()
