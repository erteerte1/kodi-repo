# -*- coding: utf-8 -*-
"""VPN-váltó menü: Programok → VPN-váltó."""
import os
import sys

import xbmcaddon
import xbmcgui
import xbmcvfs

sys.path.insert(0, os.path.join(xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("path")), "lib"))
import vpnvalto  # noqa: E402

D = xbmcgui.Dialog()
KULFOLD = [k for k in vpnvalto.ORSZAGOK if k != vpnvalto.OTTHON]


def nev(kod):
    return vpnvalto.ORSZAGOK[kod][1]


def orszag_valaszto(cim):
    tetelek = []
    bevalt = vpnvalto.bevalt_orszagok()
    for k in KULFOLD:
        jelek = []
        if k in bevalt:
            jelek.append("bevált")
        if vpnvalto.alap_profil(k) != k:
            jelek.append("alap: %s" % vpnvalto.alap_profil(k))
        tetelek.append("%s (%s)%s" % (nev(k), k, "  –  " + ", ".join(jelek) if jelek else ""))
    i = D.select(cim, tetelek)
    return KULFOLD[i] if i >= 0 else None


def futtat(kod, profil=None):
    vpnvalto.torol_gyorsitotar()
    naplo = []
    # a menüből nem hozzuk vissza a Kodit, hogy az esetleges engedélykérő ablakok látszódjanak
    ok = vpnvalto.biztosit(kod, visszahoz=False, csendes=True, reszletek=naplo, profil=profil)
    D.ok("VPN-váltó – %s" % ("SIKERÜLT" if ok else "NEM SIKERÜLT"), "\n".join(naplo))
    return ok


def hol_latszik():
    kod = vpnvalto.jelenlegi_orszag()
    D.ok("VPN-váltó", "Jelenlegi ország: %s\nBevált módszer: %s"
         % (kod or "nem sikerült lekérdezni", vpnvalto.bevalt_modszer() or "még nincs"))


def szerver_proba():
    kod = orszag_valaszto("Melyik ország szerverét próbálnád?")
    if not kod:
        return
    profilok = vpnvalto.profil_lista(kod)
    alap = vpnvalto.alap_profil(kod)
    tetelek = [p + ("  (jelenlegi alapértelmezett)" if p == alap else "") for p in profilok]
    i = D.select("%s – melyik szerver?" % nev(kod), tetelek)
    if i < 0:
        return
    profil = profilok[i]
    if futtat(kod, profil) and profil != alap:
        if D.yesno("VPN-váltó", "A(z) %s szerver működik.\nLegyen ez az alapértelmezett "
                   "%s esetén?\n(Előbb érdemes kipróbálni vele egy műsort.)" % (profil, nev(kod))):
            vpnvalto.alap_profil_beallit(kod, profil)
            D.notification("VPN-váltó", "%s alapértelmezett szervere: %s" % (nev(kod), profil))


def alap_beallitas():
    kod = orszag_valaszto("Melyik ország alapértelmezett szerverét állítod?")
    if not kod:
        return
    profilok = vpnvalto.profil_lista(kod)
    alap = vpnvalto.alap_profil(kod)
    i = D.select("%s – alapértelmezett szerver" % nev(kod),
                 [p + ("  (jelenlegi)" if p == alap else "") for p in profilok],
                 preselect=profilok.index(alap) if alap in profilok else 0)
    if i >= 0:
        vpnvalto.alap_profil_beallit(kod, profilok[i])
        D.notification("VPN-váltó", "%s alapértelmezett szervere: %s" % (nev(kod), profilok[i]))


def osszesites():
    sorok = []
    bevalt = vpnvalto.bevalt_orszagok()
    for k in KULFOLD:
        if k in bevalt or vpnvalto.alap_profil(k) != k:
            sorok.append("%s: alap %s%s" % (nev(k), vpnvalto.alap_profil(k),
                                            ", bevált" if k in bevalt else ""))
    D.textviewer("VPN-váltó – beállított országok",
                 "\n".join(sorok) if sorok else "Még egy ország sem volt kipróbálva.")


def fokapcsolo():
    if vpnvalto.automatikus_be():
        if D.yesno("VPN-váltó", "Most BE van kapcsolva: a kiegészítők maguk váltanak országot.\n"
                   "Kikapcsolod mindenhol? (Utána a NordVPN alkalmazással váltasz kézzel.)"):
            vpnvalto.automatikus_beallit(False)
    else:
        if D.yesno("VPN-váltó", "Most KI van kapcsolva (kézi NordVPN-es mód).\n"
                   "Visszakapcsolod az automatikus váltást mindenhol?"):
            vpnvalto.automatikus_beallit(True)


def main():
    menu = [
        ("Hol látszik most a box?", hol_latszik),
        ("Váltás országra (alapértelmezett szerverrel)",
         lambda: (lambda k: k and futtat(k))(orszag_valaszto("Váltás országra"))),
        ("Szerver kipróbálása (IT-2, PL-3 …)", szerver_proba),
        ("Alapértelmezett szerver beállítása", alap_beallitas),
        ("VPN kikapcsolása (Magyarország)", lambda: futtat(vpnvalto.OTTHON)),
        ("Beállított országok áttekintése", osszesites),
        ("Automatikus váltás mindenhol: BE/KI", fokapcsolo),
    ]
    while True:
        cim = "VPN-váltó  –  automatikus váltás: %s" % ("BE" if vpnvalto.automatikus_be() else "KI")
        i = D.select(cim, [m[0] for m in menu])
        if i < 0:
            return
        menu[i][1]()


main()
