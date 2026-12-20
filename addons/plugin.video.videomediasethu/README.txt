Mediaset Infinity – Piers 2.3.5+piers.14

Kodi 22 kompatibilis javítás.

Piers.14 változások:
- A Minden sorozat (A–Z) többé nem használja a HTTP 500-at adó anonymous/login/v1.0 + azlisting/v1.0 útvonalat.
- A betűs katalógus a működő v2 fiction blokkokból és a v2 searchStagioni indexből épül fel, helyi A–Z szűréssel.
- A sorozat évadkeresése akkor is lefut, ha a klasszikus seasons feed 0 találatot ad vagy HTTP 400-zal hibázik.
- A searchEpisodi eredményeiből is felismeri a seasonNumber / seasonId / subBrandId adatokat, így a külön videóágon publikált későbbi évadok is egy közös sorozatmappába kerülhetnek.
- Megmaradnak a korábbi Kodi 22 és képi javítások.

A lejátszás a Mediaset hivatalos v2 playback/entitlement folyamatát használja.


Piers.17:
- Viola come il mare (SE000000001800): 12 teljes puntata közvetlen, ellenőrzött Mediaset content ID manifestből.
- A speciális fallback csak az exact SE azonosítóra fut, így más sorozatokat nem von össze.


Piers.18:
- Általános dinamikus sorozatcsalád-felderítés ugyanazon SE szülő alatt.
- searchStagioni + searchEpisodi + searchClip együtt dolgozik; a clip találatok csak évadág/azonosító-felderítésre szolgálnak, nem kerülnek epizódként a listába.
- Brand -> subBrand -> programs feed lánccal megpróbálja megtalálni a külön publikált későbbi évadok teljes részeit.
- A fő sorozatoldalhoz tartozó azonos SE-jű cikkekből is keres egyértelmű teljes epizód linkeket.
- A Piers.17 Viola 12 részes manifestje seedként megmarad; a dinamikus találatok ráépülnek, ezért egy későbbi 3. évad új addonverzió nélkül is hozzáadható, ha a Mediaset katalógusban bármelyik támogatott jelből felismerhető.
- Seed nélküli sorozatnál csak akkor lapít egy listába, ha legalább két igazolt évadág/szezon látszik.


Piers.19:
- Feliratok: a lejátszási válasz (theplatform SMIL) textstream elemeiből kinyeri a Mediaset feliratát
  (WebVTT / SRT / TTML), SRT-vé alakítja, betölti a lejátszóba és automatikusan bekapcsolja.
- Ha a választott formátumváltozat nem ad feliratot, a többi változatot (M3U, MPEG4, MPEG-DASH) is megkérdezi.
- Új beállítások (Feliratok): be/ki, automatikus bekapcsolás, nyelv, SRT mentése mappába
  "Sorozat S03E03.srt" néven (a sorozat/évad/rész adatait a Mediaset katalógusából veszi).
- Új ikon.
Piers.20:
- Gyorsítás: a lejátszás azonnal indul, a felirat a háttérben töltődik és utána kapcsolódik be;
  az anonim Mediaset-bejelentkezést 2 órán át újrahasználja; a katalógus- és sorozatlistákat
  30 percig gyorsítótárazza (Beállítások → Sebesség; 0 = ki, "Gyorsítótár törlése most").
