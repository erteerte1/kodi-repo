# -*- coding: utf-8 -*-
"""Helyi menü: „Letöltés leállítása”."""
import xbmcgui

if xbmcgui.Window(10000).getProperty('hudl.busy'):
    xbmcgui.Window(10000).setProperty('hudl.stop', '1')
else:
    xbmcgui.Dialog().notification('Letöltés', 'Most nem fut letöltés', time=3000)
