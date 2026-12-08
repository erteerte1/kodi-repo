# -*- coding: utf-8 -*-
"""Opcionális: a Kodi indulásakor csendben letölti a hiányzó feliratokat."""
import os
import sys

import xbmc
import xbmcgui

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'lib'))
import core  # noqa: E402

if __name__ == '__main__':
    monitor = xbmc.Monitor()
    # várunk, hogy a hálózat és a Kodi felálljon
    if not monitor.waitForAbort(30) and core.setting_bool('autosync') and core.source_ok():
        try:
            new, upd, err, total = core.sync('')
            if new or upd or err:
                icon = os.path.join(core.ADDON.getAddonInfo('path'), 'resources', 'icon.png')
                msg = 'Új felirat: %d, frissített: %d' % (new, upd) + (', hibás: %d' % err if err else '')
                xbmcgui.Dialog().notification('Feliratszinkron', msg, icon, 6000)
        except Exception as exc:  # noqa
            core.log('Automatikus szinkron hiba: %s' % exc, xbmc.LOGERROR)
