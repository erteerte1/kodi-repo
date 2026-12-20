# -*- coding: utf-8 -*-
"""Kodi-mentés – automatikus mentés a háttérben (ha be van kapcsolva)."""
import os
import sys
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

sys.path.insert(0, os.path.join(xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("path")),
                                "resources", "lib"))
import mentes  # noqa: E402
from github import GitHubHiba  # noqa: E402

GYAKORISAG = {"0": 7 * 86400, "1": 86400}   # hetente, naponta


def esedekes():
    a = xbmcaddon.Addon()
    if a.getSetting("auto") != "true" or not a.getSetting("tulaj") or not a.getSetting("kulcs"):
        return False
    try:
        utolso = int(a.getSetting("utolso") or 0)
    except ValueError:
        utolso = 0
    return time.time() - utolso >= GYAKORISAG.get(a.getSetting("gyakorisag"), 7 * 86400)


def _szam(ertek, alap):
    try:
        return max(1, int(ertek or alap))
    except ValueError:
        return alap


def futtat():
    a = xbmcaddon.Addon()
    b = {
        "tulaj": a.getSetting("tulaj").strip(),
        "tarolo": a.getSetting("tarolo").strip() or "kodi-mentes",
        "kulcs": a.getSetting("kulcs").strip(),
        "doboz": a.getSetting("doboz").strip() or xbmc.getInfoLabel("System.FriendlyName") or "Kodi",
        "kiegeszitok": a.getSetting("kiegeszitok") != "false",
        "megtart": _szam(a.getSetting("megtart"), 5),
    }
    dlg = xbmcgui.DialogProgressBG()
    dlg.create("Kodi-mentés", "Automatikus mentés…")
    try:
        mentes.mentes(b, None)
        a.setSetting("utolso", str(int(time.time())))
        mentes.L("automatikus mentes kesz")
    except GitHubHiba as e:
        mentes.L("automatikus mentes hiba: %s" % e)
        xbmcgui.Dialog().notification("Kodi-mentés", "Az automatikus mentés nem sikerült.", time=6000)
    except Exception as e:  # noqa: BLE001
        mentes.L("automatikus mentes varatlan hiba: %r" % e)
    finally:
        dlg.close()


if __name__ == "__main__":
    figyelo = xbmc.Monitor()
    # indulás után várunk, hogy ne lassítsuk a Kodi betöltését
    if not figyelo.waitForAbort(300):
        while not figyelo.abortRequested():
            if esedekes() and not xbmc.Player().isPlaying() and \
                    xbmc.getGlobalIdleTime() > 120:
                futtat()
            if figyelo.waitForAbort(900):
                break
