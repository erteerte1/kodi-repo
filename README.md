# Tamás Kodi-tárolója

Saját Kodi-bővítmények egy helyen, automatikus frissítéssel.

## Telepítés egy dobozra (egyszer kell)
1. Kodi → Beállítások → Rendszer → Bővítmények → *Ismeretlen források* bekapcsolva.
2. Telepítsd a `repository.erteerte1-1.0.0.zip` fájlt: Bővítmények → *Telepítés zip-fájlból*.
3. Bővítmények → *Telepítés tárolóból* → **Tamás Kodi-tárolója** → válaszd ki a kívánt bővítményt.

A már feltelepített bővítmények (ugyanazzal az azonosítóval) újratelepítés nélkül is innen kapják a frissítéseket.

## Frissítés kiadása
1. Cseréld le / javítsd a bővítményt az `addons/<azonosító>/` mappában, és **emeld a verziószámot** az `addon.xml`-ben.
2. `python build.py`
3. Commit és push.

## Bővítmények
| Azonosító | Név |
|---|---|
| plugin.video.zdfsub | ZDF Mediathek + feliratok |
| plugin.video.ardsub | ARD Mediathek + feliratok |
| plugin.video.artesub | ARTE Mediathek + feliratok |
| plugin.video.videomediaset | Mediaset Infinity – Piers (GPL-3.0 fork; eredeti szerzők: phate89, aracnoz) |
| plugin.video.videomediasethu | Mediaset Infinity – Piers (VPN) – saját azonosítójú példány automatikus VPN-váltással |
| script.vpnvalto | VPN-váltó – automatikus OpenVPN-országváltás a kiegészítőkhöz |
| plugin.video.magyarstream | Magyar Stream Gyűjtő |
| service.magyarfelirat | Magyar felirat automatikusan |
| plugin.program.feliratszinkron | Feliratszinkron |
