# -*- coding: utf-8 -*-
"""Minimális GitHub-kiadás (Releases) kliens a Kodi-mentéshez."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"


class GitHubHiba(Exception):
    pass


class _NincsAtiranyitas(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_nyers = urllib.request.build_opener(_NincsAtiranyitas)


class Feltolto(object):
    """Fájlszerű olvasó, amely jelenti a feltöltés előrehaladását."""

    def __init__(self, ut, kezdet, hossz, jelzo=None):
        self.f = open(ut, "rb")
        self.f.seek(kezdet)
        self.marad = hossz
        self.hossz = hossz
        self.jelzo = jelzo

    def read(self, n=-1):
        if self.marad <= 0:
            return b""
        if n is None or n < 0 or n > self.marad:
            n = min(self.marad, 1024 * 1024)
        adat = self.f.read(n)
        self.marad -= len(adat)
        if self.jelzo:
            self.jelzo(self.hossz - self.marad, self.hossz)
        return adat

    def close(self):
        self.f.close()


class GitHub(object):
    def __init__(self, tulaj, tarolo, kulcs):
        self.tulaj = tulaj.strip()
        self.tarolo = tarolo.strip()
        self.kulcs = kulcs.strip()

    # ------------------------------------------------------------ alap
    def _fejlec(self, extra=None):
        f = {
            "Authorization": "Bearer " + self.kulcs,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "Kodi-mentes/1.0",
        }
        if extra:
            f.update(extra)
        return f

    def _keres(self, modszer, url, adat=None, fejlec=None, timeout=60):
        if isinstance(adat, (dict, list)):
            adat = json.dumps(adat).encode("utf-8")
            fejlec = dict(fejlec or {}, **{"Content-Type": "application/json"})
        req = urllib.request.Request(url, data=adat, method=modszer, headers=self._fejlec(fejlec))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as v:
                tartalom = v.read()
                return json.loads(tartalom.decode("utf-8")) if tartalom else None
        except urllib.error.HTTPError as e:
            try:
                uzenet = json.loads(e.read().decode("utf-8")).get("message", "")
            except Exception:  # noqa: BLE001
                uzenet = ""
            raise GitHubHiba(_magyar_hiba(e.code, uzenet))
        except urllib.error.URLError as e:
            raise GitHubHiba("Nincs kapcsolat a GitHubbal (%s)." % e.reason)

    def _repo(self, ut):
        return "%s/repos/%s/%s%s" % (API, self.tulaj, self.tarolo, ut)

    # ------------------------------------------------------------ ellenőrzés
    def ellenoriz(self):
        info = self._keres("GET", self._repo(""))
        if not info.get("private"):
            raise GitHubHiba("A(z) %s tároló NYILVÁNOS. A mentésben bejelentkezések is vannak, "
                             "ezért csak privát tárolóba mentek." % self.tarolo)
        if info.get("size", 0) == 0 and not info.get("default_branch"):
            raise GitHubHiba("A tároló üres. Hozd létre README-vel (Add a README file).")
        return info

    # ------------------------------------------------------------ kiadások
    def kiadasok(self):
        eredmeny, oldal = [], 1
        while True:
            r = self._keres("GET", self._repo("/releases?per_page=100&page=%d" % oldal))
            eredmeny += r or []
            if not r or len(r) < 100:
                return eredmeny
            oldal += 1

    def uj_kiadas(self, cimke, nev, leiras):
        return self._keres("POST", self._repo("/releases"),
                           {"tag_name": cimke, "name": nev, "body": leiras,
                            "draft": False, "prerelease": False})

    def torol_kiadas(self, kiadas):
        self._keres("DELETE", self._repo("/releases/%d" % kiadas["id"]))
        try:
            self._keres("DELETE", self._repo("/git/refs/tags/%s" % urllib.parse.quote(kiadas["tag_name"])))
        except GitHubHiba:
            pass

    def feltolt(self, kiadas, ut, nev, kezdet=0, hossz=None, jelzo=None):
        if hossz is None:
            hossz = os.path.getsize(ut) - kezdet
        url = "%s/repos/%s/%s/releases/%d/assets?name=%s" % (
            UPLOADS, self.tulaj, self.tarolo, kiadas["id"], urllib.parse.quote(nev))
        olvaso = Feltolto(ut, kezdet, hossz, jelzo)
        try:
            req = urllib.request.Request(url, data=olvaso, method="POST", headers=self._fejlec({
                "Content-Type": "application/octet-stream", "Content-Length": str(hossz)}))
            try:
                with urllib.request.urlopen(req, timeout=600) as v:
                    return json.loads(v.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                raise GitHubHiba(_magyar_hiba(e.code, ""))
            except urllib.error.URLError as e:
                raise GitHubHiba("Megszakadt a feltöltés (%s)." % e.reason)
        finally:
            olvaso.close()

    def letolt(self, eszkoz, cel, jelzo=None):
        """A GitHub átirányít a tényleges tárhelyre; oda már kulcs nélkül megyünk."""
        url = self._repo("/releases/assets/%d" % eszkoz["id"])
        req = urllib.request.Request(url, headers=self._fejlec({"Accept": "application/octet-stream"}))
        try:
            valasz = _nyers.open(req, timeout=60)
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                raise GitHubHiba(_magyar_hiba(e.code, ""))
            valasz = urllib.request.urlopen(
                urllib.request.Request(e.headers["Location"], headers={"User-Agent": "Kodi-mentes/1.0"}),
                timeout=120)
        except urllib.error.URLError as e:
            raise GitHubHiba("Nincs kapcsolat a GitHubbal (%s)." % e.reason)
        osszes = int(valasz.headers.get("Content-Length") or eszkoz.get("size") or 0)
        kesz = 0
        with valasz, open(cel, "wb") as f:
            while True:
                darab = valasz.read(1024 * 1024)
                if not darab:
                    break
                f.write(darab)
                kesz += len(darab)
                if jelzo:
                    jelzo(kesz, osszes)


def _magyar_hiba(kod, uzenet):
    if kod == 401:
        return "A GitHub-kulcs érvénytelen vagy lejárt. Ellenőrizd a beállításokban."
    if kod == 403:
        return "A kulcsnak nincs joga ehhez (Contents: Read and write kell). %s" % uzenet
    if kod == 404:
        return "Nem találom a tárolót. Ellenőrizd a felhasználónevet és a tároló nevét."
    if kod == 422:
        return "A GitHub elutasította a kérést: %s" % (uzenet or "érvénytelen adat")
    return "GitHub-hiba (%s) %s" % (kod, uzenet)
