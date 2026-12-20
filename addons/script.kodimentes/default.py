# -*- coding: utf-8 -*-
"""Kodi-mentés – menü (Programok → Kodi-mentés)."""
import os
import sys
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON = xbmcaddon.Addon()
sys.path.insert(0, os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo("path")), "resources", "lib"))
import mentes  # noqa: E402
from github import GitHubHiba  # noqa: E402

D = xbmcgui.Dialog()


def beallitasok():
    a = xbmcaddon.Addon()
    doboz = a.getSetting("doboz").strip() or xbmc.getInfoLabel("System.FriendlyName") or "Kodi"
    try:
        megtart = int(a.getSetting("megtart") or 5)
    except ValueError:
        megtart = 5
    return {
        "tulaj": a.getSetting("tulaj").strip(),
        "tarolo": a.getSetting("tarolo").strip() or "kodi-mentes",
        "kulcs": a.getSetting("kulcs").strip(),
        "doboz": doboz,
        "kiegeszitok": a.getSetting("kiegeszitok") != "false",
        "megtart": max(1, megtart),
    }


def kesz_e(b):
    if not b["kulcs"]:
        if D.yesno("Kodi-mentés", "Még nincs megadva a GitHub-kulcs.\n"
                   "Betöltöd most egy szövegfájlból (például pendrive-ról)?"):
            kulcs_fajlbol()
        return False
    if not b["tulaj"]:
        if D.yesno("Kodi-mentés", "Hiányzik a GitHub-felhasználónév. Megnyitod a beállításokat?"):
            xbmcaddon.Addon().openSettings()
        return False
    return True


def kulcs_fajlbol():
    ut = D.browse(1, "Válaszd ki a kulcsot tartalmazó szövegfájlt (pl. kulcs.txt)", "files", ".txt")
    if not ut:
        return
    try:
        f = xbmcvfs.File(ut)
        tartalom = f.read()
        f.close()
    except Exception as e:  # noqa: BLE001
        D.ok("Kodi-mentés", "Nem tudom beolvasni a fájlt: %s" % e)
        return
    if isinstance(tartalom, bytes):
        tartalom = tartalom.decode("utf-8", "ignore")
    kulcs = ""
    for sor in tartalom.replace("\ufeff", "").splitlines():
        sor = sor.strip()
        if sor.startswith(("github_pat_", "ghp_")):
            kulcs = sor.split()[0]
            break
    if not kulcs:
        D.ok("Kodi-mentés", "A fájlban nem találtam GitHub-kulcsot.\n"
             "A kulcs „github_pat_” kezdetű, egy külön sorban legyen.")
        return
    xbmcaddon.Addon().setSetting("kulcs", kulcs)
    mentes.L("kulcs betoltve fajlbol")
    D.ok("Kodi-mentés", "A kulcs betöltve.\nMost ellenőrzöm a kapcsolatot.\n\n"
         "Utána töröld a kulcsfájlt a pendrive-ról!")
    kapcsolat_proba()


def mentes_most():
    b = beallitasok()
    if not kesz_e(b):
        return
    if xbmc.Player().isPlaying() and not D.yesno("Kodi-mentés", "Épp megy egy lejátszás. Mentsek most?"):
        return
    dlg = xbmcgui.DialogProgress()
    dlg.create("Kodi-mentés", "Előkészítés…")
    try:
        nev, meret, kihagyott = mentes.mentes(b, dlg)
    except GitHubHiba as e:
        dlg.close()
        D.ok("Kodi-mentés – nem sikerült", str(e))
        return
    except Exception as e:  # noqa: BLE001
        dlg.close()
        mentes.L("mentes hiba: %r" % e)
        D.ok("Kodi-mentés – nem sikerült", "Váratlan hiba: %s" % e)
        return
    dlg.close()
    xbmcaddon.Addon().setSetting("utolso", str(int(time.time())))
    szoveg = "Elmentve: %s\nMéret: %.1f MB" % (nev, meret / 1048576.0)
    if not kihagyott:
        D.ok("Kodi-mentés – SIKERÜLT", szoveg)
        return
    sorok = []
    for rel, m in kihagyott:
        mentes.L("tul nagy, kimaradt: %s (%.0f MB)" % (rel, m / 1048576.0))
        sorok.append("• %s  (%.0f MB)" % (rel, m / 1048576.0))
    D.textviewer("Kodi-mentés – SIKERÜLT",
                 szoveg + "\n\nEzek a fájlok túl nagyok (300 MB fölött), ezért kimaradtak:\n\n"
                 + "\n".join(sorok))


def _valaszt(b, cim):
    try:
        lista = mentes.mentesek(b)
    except GitHubHiba as e:
        D.ok("Kodi-mentés", str(e))
        return None
    if not lista:
        D.ok("Kodi-mentés", "Még nincs mentés a tárolóban.")
        return None
    sorok = ["%s   (%.0f MB)" % (k.get("name") or k["tag_name"], k["_meret"] / 1048576.0) for k in lista]
    i = D.select(cim, sorok)
    return lista[i] if i >= 0 else None


def visszaallitas():
    b = beallitasok()
    if not kesz_e(b):
        return
    k = _valaszt(b, "Melyik mentést állítsam vissza?")
    if not k:
        return
    if not D.yesno("Kodi-mentés – visszaállítás",
                   "A(z) „%s” mentés felülírja ennek a boxnak a Kodi-beállításait, kedvenceit és a "
                   "kiegészítők beállításait.\nA végén a Kodi bezárul, utána indítsd újra.\n\nFolytatod?"
                   % (k.get("name") or k["tag_name"])):
        return
    dlg = xbmcgui.DialogProgress()
    dlg.create("Kodi-mentés", "Letöltés…")
    try:
        munka, zip_ut = mentes.letolt(b, k, dlg)
        db = mentes.visszaallit(zip_ut, munka, dlg)
    except GitHubHiba as e:
        dlg.close()
        D.ok("Kodi-mentés – nem sikerült", str(e))
        return
    except Exception as e:  # noqa: BLE001
        dlg.close()
        mentes.L("visszaallitas hiba: %r" % e)
        D.ok("Kodi-mentés – nem sikerült", "Váratlan hiba: %s" % e)
        return
    dlg.close()
    D.ok("Kodi-mentés – SIKERÜLT",
         "%d fájl visszaállítva.\nA Kodi most bezárul, hogy ne írja felül a visszaállított "
         "beállításokat. Indítsd újra." % db)
    mentes.L("visszaallitas kesz, Kodi leall")
    xbmc.sleep(500)
    os._exit(0)     # szándékosan, mentés nélkül: így a régi beállítások nem írják felül az újakat


def mentesek_kezelese():
    b = beallitasok()
    if not kesz_e(b):
        return
    k = _valaszt(b, "Mentések (kiválasztva: törlés)")
    if k and D.yesno("Kodi-mentés", "Törlöd ezt a mentést?\n%s" % (k.get("name") or k["tag_name"])):
        from github import GitHub
        try:
            GitHub(b["tulaj"], b["tarolo"], b["kulcs"]).torol_kiadas(k)
            D.notification("Kodi-mentés", "Törölve")
        except GitHubHiba as e:
            D.ok("Kodi-mentés", str(e))


def kapcsolat_proba():
    b = beallitasok()
    if not kesz_e(b):
        return
    from github import GitHub
    try:
        info = GitHub(b["tulaj"], b["tarolo"], b["kulcs"]).ellenoriz()
        D.ok("Kodi-mentés", "A kapcsolat rendben.\nTároló: %s (privát)\nEnnek a boxnak a neve: %s"
             % (info.get("full_name"), b["doboz"]))
    except GitHubHiba as e:
        D.ok("Kodi-mentés – hiba", str(e))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "proba":
        kapcsolat_proba()
        return
    menu = [
        ("Mentés most", mentes_most),
        ("Visszaállítás egy mentésből", visszaallitas),
        ("Mentések listája / törlés", mentesek_kezelese),
        ("Kapcsolat ellenőrzése", kapcsolat_proba),
        ("GitHub-kulcs betöltése fájlból", kulcs_fajlbol),
        ("Beállítások", lambda: xbmcaddon.Addon().openSettings()),
    ]
    while True:
        utolso = xbmcaddon.Addon().getSetting("utolso")
        cim = "Kodi-mentés"
        if utolso:
            cim += "  –  utolsó mentés: " + time.strftime("%Y.%m.%d. %H:%M", time.localtime(int(utolso)))
        i = D.select(cim, [m[0] for m in menu])
        if i < 0:
            return
        menu[i][1]()


main()
