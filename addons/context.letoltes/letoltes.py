# -*- coding: utf-8 -*-
"""Helyi menü: „Letöltés” – a kijelölt rész lejátszási címét letöltési módban futtatja."""
import json
import sys

import xbmc
import xbmcgui


def main():
    li = sys.listitem
    path = li.getPath() or xbmc.getInfoLabel('ListItem.FileNameAndPath')
    if not path.startswith('plugin://'):
        return
    if xbmcgui.Window(10000).getProperty('hudl.busy'):
        xbmcgui.Dialog().notification('Letöltés', 'Már fut egy letöltés – várd meg, vagy állítsd le', time=5000)
        return
    meta = {'title': li.getLabel()}
    try:
        tag = li.getVideoInfoTag()
        meta.update({'title': tag.getTitle() or li.getLabel(), 'show': tag.getTVShowTitle(),
                     'season': tag.getSeason() if tag.getSeason() > 0 else None,
                     'episode': tag.getEpisode() if tag.getEpisode() > 0 else None})
    except Exception:
        pass
    xbmcgui.Window(10000).setProperty('hudl.meta', json.dumps(meta))
    xbmc.executebuiltin('RunPlugin(%s%shudl=1)' % (path, '&' if '?' in path else '?'))


if __name__ == '__main__':
    main()
