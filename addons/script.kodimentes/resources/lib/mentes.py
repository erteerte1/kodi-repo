# -*- coding: utf-8 -*-
"""A Kodi adatainak összecsomagolása és visszaállítása."""
import json
import os
import re
import shutil
import sqlite3
import time
import zipfile

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from github import GitHub, GitHubHiba

ADDON = xbmcaddon.Addon("script.kodimentes")
ADDON_ID = "script.kodimentes"
DARAB = 1900 * 1024 * 1024            # 2 GiB alatt maradó feltöltési darabok
NAGY_FAJL = 300 * 1024 * 1024         # ennél nagyobb egyedi fájlt kihagyunk


def L(szoveg):
    xbmc.log("[kodimentes] " + szoveg, xbmc.LOGINFO)


def otthon():
    return xbmcvfs.translatePath("special://home/")


def munkamappa():
    ut = xbmcvfs.translatePath("special://temp/kodimentes/")
    if os.path.isdir(ut):
        shutil.rmtree(ut, ignore_errors=True)
    os.makedirs(ut, exist_ok=True)
    return ut


# ------------------------------------------------------------ mit mentünk
KIHAGY_MINTAK = [
    r"^userdata/Thumbnails/",
    r"^userdata/Database/Textures\d*\.db",
    r"^userdata/addon_data/script\.kodimentes/",          # a saját kulcsunk ne kerüljön a mentésbe
    r"^userdata/addon_data/script\.vpnvalto/",            # boxonként kell beállítani
    r"^userdata/addon_data/script\.module\.inputstreamhelper/",  # eszközfüggő DRM-modul
    r"^userdata/addon_data/[^/]+/(cache|temp|tmp)/",
    r"^userdata/(peripheral_data|library)/.*\.tmp$",
    r"^addons/packages/",
    r"^addons/temp/",
    r"^addons/script\.kodimentes/",
    r"^temp/",
    r"^cache/",
    r"\.log(\.old)?$",
    r"\.db-journal$",
    r"(^|/)__pycache__/",
    r"\.pyc$",
]
_kihagy = [re.compile(m) for m in KIHAGY_MINTAK]


def kihagyando(rel, kiegeszitokkel):
    if not kiegeszitokkel and rel.startswith("addons/"):
        return True
    if not (rel.startswith("userdata/") or rel.startswith("addons/")):
        return True
    return any(m.search(rel) for m in _kihagy)


def fajlok(kiegeszitokkel):
    gyoker = otthon()
    eredmeny, kihagyott = [], []
    for felso in ("userdata", "addons"):
        for mappa, almappak, nevek in os.walk(os.path.join(gyoker, felso)):
            for nev in nevek:
                teljes = os.path.join(mappa, nev)
                rel = os.path.relpath(teljes, gyoker).replace(os.sep, "/")
                if kihagyando(rel, kiegeszitokkel):
                    continue
                try:
                    meret = os.path.getsize(teljes)
                except OSError:
                    continue
                if meret > NAGY_FAJL:
                    kihagyott.append((rel, meret))
                    continue
                eredmeny.append((rel, teljes, meret))
    return eredmeny, kihagyott


def _db_masolat(teljes, cel):
    """Futó adatbázisról is ép másolatot ad (sqlite backup API)."""
    try:
        forras = sqlite3.connect("file:%s?mode=ro" % teljes, uri=True)
        celdb = sqlite3.connect(cel)
        with celdb:
            forras.backup(celdb)
        celdb.close()
        forras.close()
        return True
    except Exception as e:  # noqa: BLE001
        L("db masolas hiba %s: %s" % (teljes, e))
        return False


# ------------------------------------------------------------ mentés
def mentes(beallitas, dlg=None):
    """Visszaad: (kiadás neve, méret bájtban, kihagyott nagy fájlok)."""
    gh = GitHub(beallitas["tulaj"], beallitas["tarolo"], beallitas["kulcs"])
    gh.ellenoriz()
    lista, kihagyott = fajlok(beallitas["kiegeszitok"])
    munka = munkamappa()
    zip_ut = os.path.join(munka, "mentes.zip")
    osszes = sum(m for _, _, m in lista) or 1
    kesz = 0
    adatbazisok = 0
    with zipfile.ZipFile(zip_ut, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        z.writestr("kodimentes.json", json.dumps({
            "doboz": beallitas["doboz"], "ido": time.strftime("%Y-%m-%d %H:%M"),
            "kodi": xbmc.getInfoLabel("System.BuildVersion"), "fajlok": len(lista),
        }, ensure_ascii=False))
        for rel, teljes, meret in lista:
            if dlg and dlg.iscanceled():
                raise GitHubHiba("Megszakítva.")
            try:
                if rel.startswith("userdata/Database/") and rel.endswith(".db"):
                    tmp = os.path.join(munka, "db.tmp")
                    if _db_masolat(teljes, tmp):
                        z.write(tmp, rel)
                        os.remove(tmp)
                        adatbazisok += 1
                    else:
                        z.write(teljes, rel)
                else:
                    z.write(teljes, rel)
            except (OSError, ValueError) as e:
                L("kihagyva %s: %s" % (rel, e))
            kesz += meret
            if dlg:
                dlg.update(int(kesz * 60 / osszes), "Összecsomagolás… %d%%" % (kesz * 100 // osszes))
    meret = os.path.getsize(zip_ut)
    ido = time.strftime("%Y%m%d-%H%M%S")
    doboz_cimke = re.sub(r"[^A-Za-z0-9._-]+", "-", beallitas["doboz"]).strip("-") or "box"
    cimke = "%s-%s" % (doboz_cimke, ido)
    kiadas = gh.uj_kiadas(cimke, "%s – %s" % (beallitas["doboz"], time.strftime("%Y.%m.%d. %H:%M")),
                          "Kodi-mentés\nDoboz: %s\nKodi: %s\nFájlok: %d\nMéret: %.1f MB" % (
                              beallitas["doboz"], xbmc.getInfoLabel("System.BuildVersion"),
                              len(lista), meret / 1048576.0))
    try:
        darabok = max(1, -(-meret // DARAB))
        for i in range(darabok):
            kezdet = i * DARAB
            hossz = min(DARAB, meret - kezdet)
            nev = "kodi-mentes.zip" if darabok == 1 else "kodi-mentes.zip.%03d" % (i + 1)

            def jelzo(k, h, i=i):
                if dlg:
                    arany = (kezdet + k) / float(meret or 1)
                    dlg.update(60 + int(arany * 40), "Feltöltés a GitHubra… %d%% (%.0f / %.0f MB)" % (
                        arany * 100, (kezdet + k) / 1048576.0, meret / 1048576.0))
            gh.feltolt(kiadas, zip_ut, nev, kezdet, hossz, jelzo)
    except Exception:
        try:
            gh.torol_kiadas(kiadas)      # félkész mentés ne maradjon
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        shutil.rmtree(munka, ignore_errors=True)
    regi_torlese(gh, doboz_cimke, beallitas["megtart"])
    return kiadas["name"], meret, kihagyott


def regi_torlese(gh, doboz_cimke, megtart):
    sajat = [k for k in gh.kiadasok() if re.match(re.escape(doboz_cimke) + r"-\d{8}-\d{4,6}$", k["tag_name"])]
    sajat.sort(key=lambda k: k["tag_name"], reverse=True)
    for k in sajat[max(1, megtart):]:
        try:
            gh.torol_kiadas(k)
            L("regi mentes torolve: %s" % k["tag_name"])
        except GitHubHiba as e:
            L("regi mentes torlese hiba: %s" % e)


def mentesek(beallitas):
    gh = GitHub(beallitas["tulaj"], beallitas["tarolo"], beallitas["kulcs"])
    lista = []
    for k in gh.kiadasok():
        eszkozok = sorted([a for a in k.get("assets", []) if a["name"].startswith("kodi-mentes.zip")],
                          key=lambda a: a["name"])
        if eszkozok:
            k["_darabok"] = eszkozok
            k["_meret"] = sum(a["size"] for a in eszkozok)
            lista.append(k)
    lista.sort(key=lambda k: k.get("created_at", ""), reverse=True)
    return lista


# ------------------------------------------------------------ visszaállítás
def letolt(beallitas, kiadas, dlg=None):
    gh = GitHub(beallitas["tulaj"], beallitas["tarolo"], beallitas["kulcs"])
    munka = munkamappa()
    zip_ut = os.path.join(munka, "mentes.zip")
    osszes = kiadas["_meret"] or 1
    kesz_elotte = 0
    with open(zip_ut, "wb") as ki:
        for eszkoz in kiadas["_darabok"]:
            darab = os.path.join(munka, "darab")

            def jelzo(k, h):
                if dlg:
                    if dlg.iscanceled():
                        raise GitHubHiba("Megszakítva.")
                    dlg.update(int((kesz_elotte + k) * 70 / osszes), "Letöltés… %.0f / %.0f MB" % (
                        (kesz_elotte + k) / 1048576.0, osszes / 1048576.0))
            gh.letolt(eszkoz, darab, jelzo)
            with open(darab, "rb") as be:
                shutil.copyfileobj(be, ki, 1024 * 1024)
            kesz_elotte += os.path.getsize(darab)
            os.remove(darab)
    with zipfile.ZipFile(zip_ut) as z:
        hibas = z.testzip()
        if hibas:
            raise GitHubHiba("A letöltött mentés sérült (%s)." % hibas)
    return munka, zip_ut


def visszaallit(zip_ut, munka, dlg=None):
    """Kicsomagolás ideiglenes helyre, majd fájlonként csere. A futó Kodit nem zavarja,
    mert a nyitott fájlok a régi tartalmat látják; újraindítás után az új él."""
    gyoker = otthon()
    ki = os.path.join(munka, "ki")
    with zipfile.ZipFile(zip_ut) as z:
        nevek = [n for n in z.namelist() if not n.endswith("/") and n != "kodimentes.json"]
        for i, nev in enumerate(nevek):
            rel = nev.replace("\\", "/")
            if ".." in rel.split("/") or rel.startswith("/") or kihagyando(rel, True):
                continue
            z.extract(nev, ki)
            if dlg and i % 25 == 0:
                dlg.update(70 + int(i * 20 / max(1, len(nevek))), "Kicsomagolás…")
    db = 0
    for mappa, _, fajlnevek in os.walk(ki):
        for fn in fajlnevek:
            forras = os.path.join(mappa, fn)
            rel = os.path.relpath(forras, ki)
            cel = os.path.join(gyoker, rel)
            os.makedirs(os.path.dirname(cel), exist_ok=True)
            try:
                os.replace(forras, cel)
            except OSError:
                shutil.copy2(forras, cel)
            db += 1
    if dlg:
        dlg.update(100, "Kész.")
    shutil.rmtree(munka, ignore_errors=True)
    return db
