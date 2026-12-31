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
| script.kodimentes | Kodi-mentés – beállítások mentése és visszaállítása egy privát GitHub-tároló kiadásaiba |
| plugin.video.raitvhu | Rai Play (VPN) – a hivatalos Rai Play 4.6.0 saját példánya (GPL-3.0; eredeti szerzők: Nightflyer, cttynul, maxbambi, fabpolli) |
| plugin.video.drnuhu | DR TV (VPN) – a hivatalos DR TV 7.3.0 saját példánya (GPL-2.0; eredeti szerző: TermeHansen) |
| plugin.video.ivysilanihu | iVysílání (VPN) – az iVysílání 2.4.0 saját példánya (eredeti szerző: waladir) |
| plugin.video.srfplaytvhu | SRF Play TV (VPN) – a hivatalos SRF Play TV 3.1.0 saját példánya (GPL-3.0; eredeti szerző: Alexander Seiler) |
| plugin.video.rsiplaytvhu | RSI Play TV (VPN) – a hivatalos RSI Play TV 3.1.0 saját példánya (GPL-3.0; eredeti szerző: Alexander Seiler) |
| plugin.video.rtsplaytvhu | RTS Play TV (VPN) – a hivatalos RTS Play TV 3.1.0 saját példánya (GPL-3.0; eredeti szerző: Alexander Seiler) |
| plugin.video.hrtihu | HRTi (horvát közmédia) – élő adók, archívum, magyar feliratfordítás, automatikus VPN |
| plugin.video.ertflixhu | ERTFLIX (görög közmédia) – élő adók, sorozatok, filmek, magyar feliratfordítás, letöltés, automatikus VPN |
| plugin.video.magyarstream | Magyar Stream Gyűjtő |
| service.magyarfelirat | Magyar felirat automatikusan |
| plugin.program.feliratszinkron | Feliratszinkron |
