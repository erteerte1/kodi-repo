# -*- coding: utf-8 -*-
"""
VPN-váltó – közös modul Tamás Kodi-kiegészítőihez.

Használat egy kiegészítő legelején:

    import vpnvalto
    if not vpnvalto.biztosit("IT"):
        sys.exit()

Az "OpenVPN for Android" (de.blinkt.openvpn) profiljait kapcsolja.
Profilnevek: országkód (IT), a tartalék szerverek sorszámmal (IT-2, IT-3 …).
"HU" = otthon: ilyenkor a VPN kikapcsol.
"""
import json
import os
import sys
import re
import socket
import time
import urllib.request

import xbmc
import xbmcgui
import xbmcvfs

ADDON_ID = "script.vpnvalto"
OVPN_PKG = "de.blinkt.openvpn"
OTTHON = "HU"
MAX_TARTALEK = 6          # IT, IT-2 … IT-6 jelenik meg a szerverválasztóban

GYORSITOTAR_MP = 20       # ennyi ideig hiszi el ellenőrzés nélkül az utolsó országot
                          # (rövid, mert az OmniTV induláskor bonthatja a VPN-t)
BONTAS_MP = 20            # ennyi ideig várunk a régi kapcsolat megszűnésére
VARAKOZAS_MP = 30         # az első próbálkozás türelmi ideje (előtte nem indítunk rá)
TARTALEK_MP = 15          # a második módszer türelmi ideje
FOGLALT_MP = 120          # ennyi után elavultnak vesszük egy másik kiegészítő zárját
UJ_ORSZAG_MP = 10         # még nem bevált országnál (lehet, hogy nincs is profil)

ORSZAGOK = {
    "DE": ("német", "Németország"),
    "AT": ("osztrák", "Ausztria"),
    "CH": ("svájci", "Svájc"),
    "FR": ("francia", "Franciaország"),
    "IT": ("olasz", "Olaszország"),
    "PL": ("lengyel", "Lengyelország"),
    "CZ": ("cseh", "Csehország"),
    "SK": ("szlovák", "Szlovákia"),
    "SI": ("szlovén", "Szlovénia"),
    "HR": ("horvát", "Horvátország"),
    "RS": ("szerb", "Szerbia"),
    "RO": ("román", "Románia"),
    "SE": ("svéd", "Svédország"),
    "NO": ("norvég", "Norvégia"),
    "DK": ("dán", "Dánia"),
    "FI": ("finn", "Finnország"),
    "IS": ("izlandi", "Izland"),
    "GB": ("brit", "Egyesült Királyság"),
    "IE": ("ír", "Írország"),
    "ES": ("spanyol", "Spanyolország"),
    "PT": ("portugál", "Portugália"),
    "GR": ("görög", "Görögország"),
    "BE": ("belga", "Belgium"),
    "HU": ("magyar", "Magyarország (VPN ki)"),
}

_WIN = xbmcgui.Window(10000)
_PROP = "vpnvalto.orszag"
_ZAR = "vpnvalto.foglalt"
_HU_HIBA = "vpnvalto.hu_hiba"

NEM_VALASZOL = ("A VPN nem reagál, valószínűleg lefagyott az OpenVPN.\n"
                "Indítsd újra a boxot, utána menni fog.")
_utolso = {"nem_valaszol": False}      # a legutóbbi biztosit() hívás hibája


def _log(szoveg):
    xbmc.log("[vpnvalto] " + szoveg, xbmc.LOGINFO)


# ---------------------------------------------------------------- tárolt állapot

def _allapot_fajl():
    mappa = xbmcvfs.translatePath("special://profile/addon_data/%s/" % ADDON_ID)
    if not xbmcvfs.exists(mappa):
        xbmcvfs.mkdirs(mappa)
    return os.path.join(mappa, "allapot.json")


def _allapot():
    alap = {"modszer": None, "profil": {}, "bevalt": [], "automatikus": None}
    try:
        with open(_allapot_fajl(), encoding="utf-8") as f:
            alap.update(json.load(f))
    except Exception:  # noqa: BLE001
        # 1.0.x-ből megmaradt módszerfájl átvétele
        try:
            regi = os.path.join(os.path.dirname(_allapot_fajl()), "modszer.txt")
            with open(regi, encoding="utf-8") as f:
                alap["modszer"] = f.read().strip() or None
        except Exception:  # noqa: BLE001
            pass
    return alap


def _allapot_ment(a):
    try:
        with open(_allapot_fajl(), "w", encoding="utf-8") as f:
            json.dump(a, f, ensure_ascii=False, indent=1)
    except Exception as hiba:  # noqa: BLE001
        _log("allapot mentes hiba: %s" % hiba)


def bevalt_modszer():
    m = _allapot().get("modszer")
    return m if m in MODSZEREK else None


def alap_profil(orszag):
    """Melyik profil az alapértelmezett az adott országhoz (pl. IT-2)."""
    return _allapot()["profil"].get(orszag, orszag)


def alap_profil_beallit(orszag, profil):
    a = _allapot()
    if profil == orszag:
        a["profil"].pop(orszag, None)
    else:
        a["profil"][orszag] = profil
    _allapot_ment(a)


def bevalt_orszagok():
    return list(_allapot().get("bevalt", []))


def _siker_ment(orszag, modszer=None):
    a = _allapot()
    if orszag != OTTHON and orszag not in a["bevalt"]:
        a["bevalt"].append(orszag)
    if modszer:
        a["modszer"] = modszer
    _allapot_ment(a)


def automatikus_be():
    """
    Főkapcsoló: ha False, a kiegészítők nem váltanak VPN-t (kézi NordVPN-es mód).
    Amíg nincs kézzel beállítva, csak azon a boxon kapcsol be magától, ahol a
    VPN-váltó menüjéből már sikerült egy váltás (vagyis az OpenVPN be van állítva).
    """
    a = _allapot()
    if a.get("automatikus") is None:
        return bool(a.get("modszer"))
    return bool(a["automatikus"])


def automatikus_beallit(be):
    a = _allapot()
    a["automatikus"] = bool(be)
    _allapot_ment(a)
    torol_gyorsitotar()


def profil_lista(orszag):
    return [orszag] + ["%s-%d" % (orszag, i) for i in range(2, MAX_TARTALEK + 1)]


# ---------------------------------------------------------------- ország

def jelenlegi_orszag(timeout=4):
    """Melyik országból látszik most a box (kétbetűs kód), vagy None."""
    forrasok = (
        ("https://ipinfo.io/country", lambda t: t.strip()),
        ("https://api.country.is/", lambda t: json.loads(t).get("country", "")),
        ("http://ip-api.com/line/?fields=countryCode", lambda t: t.strip()),
    )
    for url, kinyer in forrasok:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Kodi-VPNvalto/1.1"})
            with urllib.request.urlopen(req, timeout=timeout) as valasz:
                kod = kinyer(valasz.read().decode("utf-8", "ignore")).upper()
            if re.fullmatch(r"[A-Z]{2}", kod or ""):
                return kod
        except Exception as hiba:  # noqa: BLE001
            _log("orszaglekeres hiba (%s): %s" % (url, hiba))
    return None


def _gyorsitotar():
    try:
        kod, ido = _WIN.getProperty(_PROP).split("|")
        if time.time() - float(ido) < GYORSITOTAR_MP:
            return kod
    except Exception:  # noqa: BLE001
        pass
    return None


def _gyorsitotar_ment(kod):
    _WIN.setProperty(_PROP, "%s|%f" % (kod, time.time()))


def torol_gyorsitotar():
    _WIN.clearProperty(_PROP)


# ---------------------------------------------------------------- Android

def _parancs(csomag, intent="", extrak=None, osztaly=""):
    ex = json.dumps(extrak) if extrak else ""
    args = [csomag, intent, "", "", "", ex, "", "", osztaly]
    while args and args[-1] == "":
        args.pop()
    cmd = "StartAndroidActivity(%s)" % ",".join('"%s"' % a.replace('"', '\\"') for a in args)
    _log(cmd)
    xbmc.executebuiltin(cmd)


def _kodi_csomag():
    for ut in ("special://xbmc/", "special://home/"):
        m = re.search(r"/(?:data|user/\d+)/([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)/",
                      xbmcvfs.translatePath(ut))
        if m:
            return m.group(1)
    return "org.xbmc.kodi"


def _kodi_elore():
    _parancs(_kodi_csomag())


def _inditas_api(profil):
    _parancs(OVPN_PKG, "android.intent.action.MAIN",
             [{"key": "de.blinkt.openvpn.api.profileName", "type": "string", "value": profil}],
             "de.blinkt.openvpn.api.ConnectVPN")


def _inditas_parancsikon(profil):
    _parancs(OVPN_PKG, "android.intent.action.MAIN",
             [{"key": "de.blinkt.openvpn.shortcutProfileName", "type": "string", "value": profil}],
             "de.blinkt.openvpn.LaunchVPN")


def _bontas():
    _parancs(OVPN_PKG, "android.intent.action.MAIN", None,
             "de.blinkt.openvpn.api.DisconnectVPN")


MODSZEREK = {"api": _inditas_api, "parancsikon": _inditas_parancsikon}


# ---------------------------------------------------------------- várakozás

def _var(cel, mp, dlg, szoveg):
    """Vár, amíg a box a cél országból látszik. True/False, megszakításnál None."""
    figyelo = xbmc.Monitor()
    kezdes = time.time()
    while time.time() - kezdes < mp:
        if dlg and dlg.iscanceled():
            return None
        if figyelo.waitForAbort(0.7):
            return None
        if dlg:
            dlg.update(min(99, int((time.time() - kezdes) * 100 / mp)), szoveg)
        if jelenlegi_orszag(3) == cel:
            return True
    return False


def _alagut():
    """Van-e élő VPN-alagút (tun) a boxon. None: nem deríthető ki."""
    try:
        return any(nev.startswith(("tun", "ppp")) for _, nev in socket.if_nameindex())
    except Exception:  # noqa: BLE001
        return None


def _regi_bontasa(visszahoz, dlg, szoveg):
    """Lekapcsolja az élő VPN-t, és megvárja, amíg tényleg megszűnik."""
    _bontas()
    if visszahoz:
        xbmc.sleep(1200)
        _kodi_elore()
    return _var(OTTHON, BONTAS_MP, dlg, szoveg)


# ---------------------------------------------------------------- zár
# Egyszerre csak egy kiegészítő váltson, különben egymásra indítják a kapcsolatokat.

def _zarol():
    figyelo = xbmc.Monitor()
    sajat = "%s|%f" % (id(figyelo), time.time())
    while True:
        try:
            ido = float(_WIN.getProperty(_ZAR).split("|")[1])
        except (IndexError, ValueError):
            ido = 0
        if not 0 <= time.time() - ido < FOGLALT_MP:
            _WIN.setProperty(_ZAR, sajat)
            xbmc.sleep(50)
            if _WIN.getProperty(_ZAR) == sajat:
                return sajat
        if figyelo.waitForAbort(0.5):
            return None


def _felold(sajat):
    if _WIN.getProperty(_ZAR) == sajat:
        _WIN.clearProperty(_ZAR)


# ---------------------------------------------------------------- fő függvény

def biztosit(orszag, visszahoz=True, csendes=False, reszletek=None, profil=None):
    """
    Gondoskodik róla, hogy a box a megadott országból látsszon.
    True: rendben, mehet a kiegészítő. False: nem sikerült (üzenet is megjelent).
    profil: konkrét profil (pl. "IT-3"); alapból az országhoz beállított.
    """
    orszag = (orszag or OTTHON).upper()
    naplo = reszletek if reszletek is not None else []
    _utolso["nem_valaszol"] = False

    if not xbmc.getCondVisibility("System.Platform.Android"):
        naplo.append("Nem Android – nincs teendő.")
        return True

    if profil is None and _gyorsitotar() == orszag:
        naplo.append("Gyorsítótár szerint már %s." % orszag)
        return True

    zar = _zarol()
    if zar is None:
        return False
    try:
        eredmeny, uzenet = _valt(orszag, visszahoz, naplo, profil)
    finally:
        _felold(zar)
    if eredmeny:
        _gyorsitotar_ment(orszag)
        _WIN.clearProperty(_HU_HIBA)
        return True
    _log("nem sikerult: " + " | ".join(naplo))
    if uzenet and not csendes:
        xbmcgui.Dialog().ok("Kapcsolódás", uzenet)
    return False


def _valt(orszag, visszahoz, naplo, profil):
    """A tényleges váltás. Visszaad: (sikerült-e, hibaüzenet vagy None)."""
    most = jelenlegi_orszag()
    naplo.append("Kiinduló ország: %s" % (most or "ismeretlen"))
    if profil is None and most == orszag:
        return True, None

    torol_gyorsitotar()
    dlg = xbmcgui.DialogProgress()

    # ---- haza: VPN ki
    if orszag == OTTHON:
        szoveg = "Egy pillanat, visszaváltás a magyar adáshoz…"
        dlg.create("Kapcsolódás", szoveg)
        eredmeny = _regi_bontasa(visszahoz, dlg, szoveg)
        dlg.close()
        naplo.append("VPN kikapcsolás: %s" % _szoval(eredmeny))
        if eredmeny is False:
            _utolso["nem_valaszol"] = True
            naplo.append(NEM_VALASZOL)
            return False, NEM_VALASZOL
        return bool(eredmeny), None

    # ---- külföld: előbb a régi kapcsolat bontása, hogy ne induljon rá az új
    beragadt = False
    if (most is not None and most != OTTHON) or (most is None and _alagut()):
        szoveg = "Az előző kapcsolat bontása…"
        dlg.create("Kapcsolódás", szoveg)
        bontva = _regi_bontasa(visszahoz, dlg, szoveg)
        dlg.close()
        naplo.append("Előző kapcsolat bontása: %s" % _szoval(bontva))
        if bontva is None:
            return False, None
        beragadt = not bontva
        if beragadt and most == orszag:
            # szerverpróba: a régi kapcsolatot mérnénk az új helyett
            _utolso["nem_valaszol"] = True
            naplo.append(NEM_VALASZOL)
            return False, NEM_VALASZOL
        # ha nem bomlott (pl. hiányzó engedély), egyszer azért megpróbáljuk az újat

    profil = profil or alap_profil(orszag)
    bevalt = orszag in bevalt_orszagok()
    naplo.append("Profil: %s%s" % (profil, "" if bevalt else " (ez az ország még nem volt kipróbálva)"))

    szoveg = "Egy pillanat, kapcsolódás a %s adáshoz…" % ORSZAGOK.get(orszag, (orszag, orszag))[0]
    dlg.create("Kapcsolódás", szoveg)

    elso = bevalt_modszer() or "api"
    if beragadt:
        sorrend = [(elso, TARTALEK_MP)]
    elif bevalt or not bevalt_modszer():
        sorrend = [(elso, VARAKOZAS_MP)] + [(m, TARTALEK_MP) for m in MODSZEREK if m != elso]
    else:
        # a módszer már bizonyított, csak a profil hiányozhat: elég egy rövid próba
        sorrend = [(elso, UJ_ORSZAG_MP)]

    eredmeny, bevalt_nev = False, None
    for nev, mp in sorrend:
        MODSZEREK[nev](profil)
        if visszahoz:
            xbmc.sleep(1200)
            _kodi_elore()
        eredmeny = _var(orszag, mp, dlg, szoveg)
        if eredmeny is False and _alagut() and not beragadt:
            # az alagút már áll, csak lassú: várunk még, nem indítunk rá másodszor
            eredmeny = _var(orszag, TARTALEK_MP, dlg, szoveg)
            if eredmeny is False:
                naplo.append("Az alagút él, de az ország nem stimmel.")
                break
        naplo.append("Módszer '%s': %s" % (nev, _szoval(eredmeny)))
        if eredmeny:
            bevalt_nev = nev
            break
        if eredmeny is None:
            break
    dlg.close()

    if eredmeny:
        _siker_ment(orszag, bevalt_nev)
        return True, None
    if eredmeny is None:
        return False, None
    if beragadt:
        _utolso["nem_valaszol"] = True
        naplo.append(NEM_VALASZOL)
        return False, NEM_VALASZOL
    if bevalt:
        return False, ("Most nem sikerült kapcsolódni. Kérlek, próbáld újra.\n"
                       "Ha másodszorra sem megy, indítsd újra a boxot.")
    return False, "Ehhez a műsorhoz még nincs beállítva kapcsolat.\nSzólj Tamásnak."


def _szoval(eredmeny):
    return {True: "sikerült", False: "nem sikerült", None: "megszakítva"}[eredmeny]


# ---------------------------------------------------------------- kiegészítőknek

def kiegeszito_indul(orszag):
    """
    A kiegészítők legelején hívandó:

        import vpnvalto
        if vpnvalto.kiegeszito_indul("NO"):
            plugin.run(sys.argv)

    Figyelembe veszi a VPN-váltó főkapcsolóját és a hívó kiegészítő
    "vpnvalto_auto" beállítását. True: mehet tovább a kiegészítő.
    """
    try:
        import xbmcaddon
        if xbmcaddon.Addon().getSetting("vpnvalto_auto") == "false":
            return True
    except Exception:  # noqa: BLE001
        pass
    if not automatikus_be():
        return True
    orszag = (orszag or OTTHON).upper()
    if orszag == OTTHON:
        # magyar tartalom: megpróbáljuk kikapcsolni, de sosem akasztjuk meg a kiegészítőt
        hiba_prop = _HU_HIBA
        try:
            if time.time() - float(_WIN.getProperty(hiba_prop) or 0) < 600:
                return True
        except ValueError:
            pass
        if biztosit(OTTHON, csendes=True):
            _WIN.clearProperty(hiba_prop)
        else:
            # lefagyott az OpenVPN, vagy a NordVPN alkalmazás él, azt innen nem lehet bontani
            _WIN.setProperty(hiba_prop, str(time.time()))
            xbmcgui.Dialog().notification("A VPN nem kapcsolt ki", "Ha nem megy a műsor, indítsd újra a boxot.",
                                          time=10000)
        return True
    bevalt = orszag in bevalt_orszagok()
    nincs_prop = "vpnvalto.nincs." + orszag
    if not bevalt and _WIN.getProperty(nincs_prop):
        return True          # ebben a Kodi-futásban már kiderült, hogy nincs hozzá profil
    if biztosit(orszag, csendes=not bevalt):
        _WIN.clearProperty(nincs_prop)
        return True
    if not bevalt and _utolso["nem_valaszol"]:
        xbmcgui.Dialog().notification("Lefagyott a VPN", "Indítsd újra a boxot.", time=10000)
        return True
    if not bevalt:
        # valószínűleg nincs ilyen profil: VPN nélkül engedjük tovább
        _WIN.setProperty(nincs_prop, "1")
        xbmcgui.Dialog().notification("VPN-váltó",
                                      "Ehhez nincs beállított VPN – VPN nélkül indul.", time=6000)
        return True
    try:
        import xbmcplugin
        handle = int(sys.argv[1])
        if handle >= 0:
            xbmcplugin.endOfDirectory(handle, succeeded=False)
    except Exception:  # noqa: BLE001
        pass
    return False
