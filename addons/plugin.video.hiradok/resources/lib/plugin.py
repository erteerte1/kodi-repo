# -*- coding: utf-8 -*-
"""Híradók – európai híradók egy helyen.

Forrástípusok:
  addon    – egy telepített kiegészítő adott menüpontja (ARD, ZDF, ARTE, Rai Play, Mediaset)
  official – egy hivatalos kiegészítő (ORF ON, ČT, HRT, SRF, Médiaklikk), név alapján megkeresve
  rss      – a műsorszolgáltató saját podcast-/videó-RSS-e (RTV Vojvodine)
  yt       – a műsorszolgáltató hivatalos YouTube-lejátszási listája (a YouTube-kiegészítő játssza le)
Az élő hírcsatornák kizárólag a műsorszolgáltatók hivatalos adásai.
"""
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon()
ICON = ADDON.getAddonInfo('icon')
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
ARD_GW = 'https://api.ardmediathek.de/page-gateway/pages/ard/grouping/%s?embedded=true'
YT = 'plugin.video.youtube'

ARD = 'plugin.video.ardsub'
ZDF = 'plugin.video.zdfsub'
ARTE = 'plugin.video.artesub'
RAI = ('plugin.video.raitvhu'
       if xbmc.getCondVisibility('System.HasAddon(plugin.video.raitvhu)')
       else 'plugin.video.raitv')
# a VPN-es saját példányt használja, ha telepítve van
MEDIASET = ('plugin.video.videomediasethu'
            if xbmc.getCondVisibility('System.HasAddon(plugin.video.videomediasethu)')
            else 'plugin.video.videomediaset')

ADDON_NAMES = {ARD: 'ARD Mediathek + feliratok', ZDF: 'ZDF Mediathek + feliratok', ARTE: 'ARTE Mediathek + feliratok',
               RAI: 'Rai Play', MEDIASET: 'Mediaset Infinity – Piers', YT: 'YouTube'}

ORF, BBC, RTE, NRK, SVT = ('plugin.video.orfonhu', 'plugin.video.iplayerwwwhu', 'plugin.video.rteplayerhu',
                            'plugin.video.nrkhu', 'plugin.video.svtplayhu')
DR, YLE, RUV, TVP = 'plugin.video.drnuhu', 'plugin.video.yleareenahu', 'plugin.video.ruvhu', 'plugin.video.tvpvodhu'
CT, SRF, RTSCH, RSI = ('plugin.video.ivysilanihu', 'plugin.video.srfplaytvhu', 'plugin.video.rtsplaytvhu',
                       'plugin.video.rsiplaytvhu')
FTV, TF1, RTVSLO, TVR = ('plugin.video.francetvhu', 'plugin.video.tf1plus', 'plugin.video.rtvslohu',
                         'plugin.video.tvrplushu')
STVRA, RTSRS, HRTI = 'plugin.video.stvr', 'plugin.video.rts', 'plugin.video.hrtihu'
ADDON_NAMES.update({ORF: 'ORF ON (VPN)', BBC: 'BBC iPlayer (VPN)', RTE: 'RTÉ Player', NRK: 'NRK TV', SVT: 'SVT Play',
                    DR: 'DR TV (VPN)', YLE: 'Yle Areena', RUV: 'RÚV', TVP: 'TVP VOD', CT: 'iVysílání (VPN)',
                    SRF: 'SRF Play TV (VPN)', RTSCH: 'RTS Play TV (VPN)', RSI: 'RSI Play TV (VPN)',
                    FTV: 'france.tv', TF1: 'TF1+', RTVSLO: 'RTV Slovenija', TVR: 'TVR+',
                    STVRA: 'STVR', RTSRS: 'RTS – szerb közmédia', HRTI: 'HRTi (horvát közmédia)'})


def _ct(q):
    return (CT, {'action': 'program_search', 'query': q, 'label': q, 'page': 1})


def _bbc(q):
    # a BBC kiegészítő a kulcsszót változtatás nélkül teszi a webcímbe, ezért előre kódoljuk a szóközt
    return (BBC, {'mode': 104, 'keyword': q.replace(' ', '%20')})


# (ország, [(típus, cím, leírás, adat), ...])
FAV_IDS = ['UC8BRuUwMn6_ObKHR0XwqgcA', 'UCCrgn-XvnJzfITNrxnOSn_A', 'UClUvV6aoYe77KkV1hS92YiA',
           'UCIITmFAHQ4S1FMDWqhZyQKg', 'UCAEkL4yohbPpCm-HnAQ2PDQ', 'UC_fAjvoGnqySaNM6DRfFiCA',
           'UCW_zf7VdaFoeZqVTlYht4oA', 'UCIJvnG0gzEvKCULljVnkJPQ',
           'UCM-1sd-cXSuCsfWp8QMY_OQ', 'UC2LCz1KRAx0JaosGy-7RcKg', 'UCGoLa-QhHmTxLEdjv_8dxrg',
           'UCEFpEvuosfPGlV1VyUF6QOA', 'UCXWxrLy1LV7TWq6YhpC4WPw']

COUNTRIES = [
    ('Magyarország', [
        ('ytc', 'M1 Híradó – teljes adások', 'Az M1 hivatalos YouTube-csatornája: déli és esti Híradó',
         ('UCHJ8gW2vKH5R3VohymtBCrQ', r'^Híradó,')),
        ('yt', 'ATV Híradó', 'Az ATV hivatalos YouTube-listája (17:30, 18:45)', 'PLLbVIN5-thkpkZHQTqiwBTXC4KCv28KUt'),
        ('yt', 'ATV Heti Világhíradó', 'Heti külpolitikai összefoglaló az ATV-n', 'PLLbVIN5-thkqM0EJmu2BkC8zbk-apGgNS'),
        ('ytc', 'RTL Hírek – a legfrissebb riportok', 'Az RTL hivatalos hírcsatornája (egyes riportok, nem a teljes adás)',
         ('UCHd7a3FbnCbCGrmQ4uNPXdQ', None)),
        ('official', 'Médiaklikk', 'A hivatalos Médiaklikk-kiegészítő', r'mediaklikk|mtva'),
    ]),
    ('Magyar közélet', [
        ('livescan', 'Most élő és hamarosan', 'Az Országgyűlés, a kormány és Magyar Péter éppen futó és meghirdetett közvetítései',
         ['UCz4RJ6wkXoc3iG3cTxl5sOQ', 'UCHBJUOq1BvR7ptPJ_MAMvbg', 'UCDHjSN4vbfmzb8Cdfsob9Gg']),
        ('yts', 'Országgyűlés – minden közvetítés', 'Az OrszággyűlésÉLŐ hivatalos csatornája: élő, közelgő és '
         'visszanézhető közvetítések', ('UCz4RJ6wkXoc3iG3cTxl5sOQ', None)),
        ('yts', 'Országgyűlés – bizottsági ülések és meghallgatások', 'Bizottságok, vizsgálóbizottságok, '
         'miniszteri és jelölti meghallgatások', ('UCz4RJ6wkXoc3iG3cTxl5sOQ', r'(?i)bizotts|meghallgat|vizsgál')),
        ('yts', 'Országgyűlés – plenáris ülések', 'Az Országgyűlés ülésnapjai',
         ('UCz4RJ6wkXoc3iG3cTxl5sOQ', r'(?i)^(?!.*(bizotts|meghallgat|vizsgál)).*(ülés|napirend|plenáris|interpelláci|azonnali kérdés)')),
        ('yts', 'A kormány döntései (kormányinfó)', 'A kormány heti tájékoztatói és sajtótájékoztatói a '
         '„Magyarország Kormánya” hivatalos csatornán (élőben is)',
         ('UCHBJUOq1BvR7ptPJ_MAMvbg', r'(?i)kormány döntései|kormányinfó|tájékoztató|sajtótájékoztató')),
        ('ytx', 'Magyarország Kormánya – minden videó', 'A kormány hivatalos YouTube-csatornája',
         ('UCHBJUOq1BvR7ptPJ_MAMvbg', None)),
        ('ytx', 'Magyar Péter – bejelentkezések', 'Magyar Péter hivatalos YouTube-csatornája (élő adások is)',
         ('UCDHjSN4vbfmzb8Cdfsob9Gg', None)),
    ]),
    ('Kedvenc YouTube-műsorok', [
        ('ytall', 'Mind egyben – élő, hamarosan és friss videók',
         'Az összes kedvenc csatorna egy listában: felül ami most élőben megy és ami meg van hirdetve, alatta a friss videók időrendben',
         FAV_IDS),
        ('livescan', 'Most élő és hamarosan', 'Melyik műsor megy éppen élőben, és mi van meghirdetve', FAV_IDS),
        ('ytx', 'Magyarország Kedvenc Reggeli Műsora', 'Magyarország Kedvenc Műsora', ('UC8BRuUwMn6_ObKHR0XwqgcA', None)),
        ('ytx', 'Dömsödi Gábor – és Dömsödi', 'Dömsödi Gábor csatornája', ('UCCrgn-XvnJzfITNrxnOSn_A', None)),
        ('ytx', 'Juhász Péter – Juhi', 'Juhász Péter | Juhi', ('UClUvV6aoYe77KkV1hS92YiA', None)),
        ('ytx', 'Fókuszcsoport', 'Fókuszcsoport', ('UCIITmFAHQ4S1FMDWqhZyQKg', None)),
        ('ytx', 'Vitézy Dávid', 'Vitézy Dávid csatornája', ('UCAEkL4yohbPpCm-HnAQ2PDQ', None)),
        ('ytx', 'Pottyondy Edina', 'Pottyondy Edina heti műsora', ('UC_fAjvoGnqySaNM6DRfFiCA', None)),
        ('ytx', 'Kontroll', 'Kontroll – interjúk, riportok, meghallgatások', ('UCW_zf7VdaFoeZqVTlYht4oA', None)),
        ('ytx', 'Népszabadság', 'Az újraindult Népszabadság videói', ('UCIJvnG0gzEvKCULljVnkJPQ', None)),
        ('ytx', 'Telex', 'A Telex.hu videói', ('UCM-1sd-cXSuCsfWp8QMY_OQ', None)),
        ('ytx', 'HVG', 'HVG Videó', ('UC2LCz1KRAx0JaosGy-7RcKg', None)),
        ('ytx', '444', 'A 444.hu videói', ('UCGoLa-QhHmTxLEdjv_8dxrg', None)),
        ('ytx', 'Partizán', 'Partizán – interjúk, dokumentumfilmek', ('UCEFpEvuosfPGlV1VyUF6QOA', None)),
        ('ytx', 'Jámbor András', 'Jámbor András országgyűlési képviselő csatornája', ('UCXWxrLy1LV7TWq6YhpC4WPw', None)),
    ]),
    ('Németország', [
        ('addon', 'Tagesschau', 'ARD, 20:00', (ARD, {'mode': 'show', 'href': ARD_GW % 'Y3JpZDovL2Rhc2Vyc3RlLmRlL3RhZ2Vzc2NoYXU'})),
        ('addon', 'tagesthemen', 'ARD, késő esti hírmagazin',
         (ARD, {'mode': 'show', 'href': ARD_GW % 'Y3JpZDovL2Rhc2Vyc3RlLmRlL3RhZ2VzdGhlbWVu'})),
        ('addon', 'heute journal', 'ZDF, esti hírmagazin', (ZDF, {'mode': 'search', 'q': 'heute journal'})),
        ('addon', 'heute 19 Uhr', 'ZDF, főműsoridős híradó', (ZDF, {'mode': 'search', 'q': 'heute 19 Uhr'})),
        ('addon', 'ARTE Journal', 'ARTE, német–francia európai híradó', (ARTE, {'mode': 'search', 'q': 'ARTE Journal'})),
    ]),
    ('Ausztria', [
        ('addon', 'ZIB – az ORF híradói', 'ZIB 1, ZIB 2, ZIB 13 és társaik (ORF ON keresés)', (ORF, 'search/results/ZIB')),
        ('addon', 'ORF élő csatornák', 'ORF 1, ORF 2, ORF III, ORF Sport+', (ORF, 'livestreams')),
    ]),
    ('Svájc', [
        ('addon', 'SRF Tagesschau', 'Német nyelvű svájci híradó', (SRF, {'mode': 21, 'name': 'ff969c14-c5a7-44ab-ab72-14d4c9e427a9'})),
        ('addon', 'SRF 10 vor 10', 'Esti hírmagazin', (SRF, {'mode': 21, 'name': 'c38cc259-b5cd-4ac1-b901-e3fddd901a3d'})),
        ('addon', 'RTS 19h30', 'Francia nyelvű svájci híradó', (RTSCH, {'mode': 21, 'name': '105932'})),
        ('addon', 'RTS 12h45', 'Déli híradó', (RTSCH, {'mode': 21, 'name': '548307'})),
        ('addon', 'RSI Telegiornale', 'Olasz nyelvű svájci híradó', (RSI, {'mode': 21, 'name': '703571'})),
    ]),
    ('Nagy-Britannia', [
        ('addon', 'BBC News at Six / at Ten', 'Keresés az iPlayeren', _bbc('BBC News')),
        ('addon', 'Newsnight', 'BBC Two, esti hírelemző műsor', _bbc('Newsnight')),
        ('addon', 'BBC élő csatornák (BBC News is)', 'iPlayer élő adások', (BBC, {'mode': 101})),
    ]),
    ('Írország', [
        ('addon', 'Six One News', 'RTÉ, 18:01', (RTE, {'m': 'search_q', 'q': 'Six One'})),
        ('addon', 'Nine News', 'RTÉ, 21:00', (RTE, {'m': 'search_q', 'q': 'Nine News'})),
        ('addon', 'Prime Time', 'RTÉ közéleti magazin', (RTE, {'m': 'search_q', 'q': 'Prime Time'})),
    ]),
    ('Franciaország', [
        ('yt', 'France 2 – Le journal de 20h', 'France Télévisions, teljes adás (a franceinfo hivatalos YouTube-listája)',
         ('PLg6GanYvTasUlJYuk2RWi38V0iEyeeyQ4', r'^Le journal de 20h')),
        ('yt', 'France 2 – Le journal de 13h', 'France Télévisions, teljes adás',
         ('PLH7TKET4wDpM', r'^Le journal de 13h')),
        ('yt', "TV5MONDE – Le 64'", 'Nemzetközi hírek, teljes adás (TV5MONDE Info)',
         ('PLa2Yb4CBHpO5dmXNkms1lzziQ5E74eXHd', r"^Le 64")),
        ('yt', 'LCI – 24h Pujadas', 'A TF1-csoport hírcsatornájának esti műsora, teljes adás',
         ('PLdzIP_iC3tqvQsAmjGuMs-YZlT2kDqhCU', r'^24h Pujadas')),
        ('addon', 'France Télévisions – 20 Heures (france.tv)', 'Keresés a france.tv-n', (FTV, {'m': 'search_q', 'q': '20 heures'})),
        ('addon', 'TF1 – Le 20H', 'Keresés a TF1+ kínálatában', (TF1, {'m': 'search_q', 'q': 'journal de 20h'})),
        ('live', 'France 24 – élő adás (francia)', 'Hivatalos élő adás', 'France 24 Français'),
        ('live', 'France 24 – live (English)', 'Official live stream', 'France 24 English'),
    ]),
    ('Olaszország', [
        ('addon', 'Tg1, Tg2, Tg3', 'Rai – a legutóbbi kiadások', (RAI, {'mode': 'tg'})),
        ('addon', 'Tg5', 'Mediaset – a legutóbbi kiadások',
         (MEDIASET, {'action': 'search_results', 'q': 'Tg5', 'mode': 'episodes'})),
        ('addon', 'Rai élő csatornák (Rainews24 is)', 'Rai Play élő adások', (RAI, {'mode': 'live_tv'})),
    ]),
    ('Csehország', [
        ('addon', 'ČT – Události', 'A cseh közszolgálati főhíradó', _ct('Události')),
        ('addon', 'ČT élő csatornák (ČT24)', 'Élő adások', (CT, {'action': 'list_channels', 'label': 'Živě'})),
    ]),
    ('Horvátország', [
        ('addon', 'HRT – Dnevnik 2 (főhíradó)', 'A horvát közszolgálati esti híradó kiadásai', (HRTI, {'m': 'series', 'id': '12854'})),
        ('addon', 'HRT – minden hírműsor', 'Dnevnik 1, 2, 3, Otvoreno, Regionalni dnevnik…', (HRTI, {'m': 'listing', 'l': '2319'})),
    ]),
    ('Szlovákia', [
        ('stvr', 'STVR Hírek (magyarul)', 'A szlovák közmédia magyar nyelvű hírműsora (STVR, Dvojka)', '16917'),
        ('addon', 'STVR Správy (szlovákul)', 'Keresés az STVR archívumában', (STVRA, {'m': 'search_q', 'q': 'Správy'})),
    ]),
    ('Szlovénia', [
        ('addon', 'RTV Slovenija – hírműsorok', 'Dnevnik, Odmevi és társaik', (RTVSLO, {'m': 'news'})),
        ('addon', 'RTV Slovenija – magyar műsorok', 'A lendvai magyar szerkesztőség adásai', (RTVSLO, {'m': 'hun'})),
    ]),
    ('Lengyelország', [
        ('addon', 'TVP „19.30”', 'A lengyel közszolgálati főhíradó (keresés a TVP VOD-on)', (TVP, {'m': 'search_q', 'q': '19.30'})),
    ]),
    ('Dánia', [
        ('addon', 'DR – TV Avisen (keresés)', 'Írd be a keresőbe: TV Avisen', (DR, {'show': 'search'})),
    ]),
    ('Norvégia', [
        ('addon', 'NRK hírműsorok', 'Dagsrevyen, Urix, Debatten…', (NRK, {'m': 'news'})),
    ]),
    ('Svédország', [
        ('addon', 'SVT hírműsorok', 'Aktuellt, Rapport, Agenda', (SVT, {'m': 'news'})),
    ]),
    ('Finnország', [
        ('addon', 'Yle hírműsorok', 'Yle Uutiset, A-studio…', (YLE, {'m': 'news'})),
    ]),
    ('Izland', [
        ('addon', 'RÚV Fréttir', 'Az izlandi közszolgálati híradó', (RUV, {'m': 'search_q', 'q': 'Fréttir'})),
    ]),
    ('Románia', [
        ('addon', 'TVR – magyar adások', 'A román közszolgálati tévé magyar nyelvű műsorai (TVR+ fiók kell)', (TVR, {'m': 'hun'})),
        ('addon', 'TVR Telejurnal', 'Román nyelvű híradó (TVR+ fiók kell)', (TVR, {'m': 'search_q', 'q': 'Telejurnal'})),
        ('ytc', 'Erdély TV Híradó', 'Az Erdély TV hivatalos YouTube-csatornája – teljes adások',
         ('UCygomhFP-Neg4waF9hMgShQ', r'^Híradó')),
        ('ytc', 'Erdély TV – hírek (egyes tudósítások)', 'Az Erdély TV híradójának egyes riportjai',
         ('UCygomhFP-Neg4waF9hMgShQ', r'^(?!Híradó)')),
        ('ytc', 'Erdély TV 24plusz', 'Politikai háttérműsor az Erdély TV-n', ('UCS5t4xWMT6lIZ9tcPROUd5A', r'^24plusz')),
        ('ytc', 'TVR Marosvásárhely – magyar adás', 'A TVR marosvásárhelyi magyar szerkesztőségének műsorai',
         ('UCEW5GUgokgx4ezcxKCouP_g', None)),
    ]),
    ('Szerbia', [
        ('rss', 'RTV Híradó (magyarul)', 'Újvidéki Rádió-Televízió, RTV 2, 19:00',
         'https://media.rtv.rs/hu/rss/hirado.xml'),
        ('rss', 'RTV Napjaink', 'RTV – közéleti, bel- és külpolitikai műsor', 'https://media.rtv.rs/hu/rss/napjaink.xml'),
        ('rss', 'RTV Glóbusz', 'RTV – külpolitikai magazin', 'https://media.rtv.rs/hu/rss/globusz.xml'),
        ('rss', 'RTV Visszapillantó', 'RTV 2 – heti visszatekintés', 'https://media.rtv.rs/hu/rss/visszapillanto.xml'),
        ('rss', 'Újvidéki Rádió: PoliTér (hang)', 'Az Újvidéki Rádió magyar adásának politikai műsora',
         'https://media.rtv.rs/hu/rss/politer.xml'),
        ('rss', 'Újvidéki Rádió: Objektív (hang)', 'Az Újvidéki Rádió magyar adásának műsora',
         'https://media.rtv.rs/hu/rss/objektiv.xml'),
        ('rss', 'Újvidéki Rádió: Közös nevezőn (hang)', 'Az Újvidéki Rádió magyar adásának műsora',
         'https://media.rtv.rs/hu/rss/kozos-nevezon.xml'),
        ('rss', 'RTV Dnevnik (szerbül)', 'Újvidéki Rádió-Televízió, RTV 1, 17:00',
         'https://media.rtv.rs/sr_lat/rss/dnevnik.xml'),
        ('pannon', 'Pannon TV Híradó (magyarul)', 'Szabadka, 17:30 / 20:00 / 22:00 (a YouTube-kiegészítő kell hozzá)',
         '/tv/hirado'),
        ('addon', 'RTS Dnevnik 2', 'A szerb közszolgálati tévé esti főhíradója, 19:30', (RTSRS, {'m': 'rts_show', 'ch': 'rts1', 's': '34', 'n': 'Dnevnik 2'})),
        ('yt', 'N1 Dnevnik – Belgrád', 'N1, 19:00 (a YouTube-kiegészítő kell hozzá)',
         'PLtkTKfgc4b4VA7ytBRgVS1tHpQ7cC_VoT'),
    ]),
]

# ---------------------------------------------------------------- élő hírcsatornák (hivatalos adások)
LIVE = [
    ('tagesschau24', 'ARD – német hírcsatorna',
     'https://tagesschau.akamaized.net/hls/live/2020115/tagesschau/tagesschau_1/master.m3u8'),
    ('ORF 2 (ZIB 19:30-kor)', 'Csak osztrák IP-címről (VPN: Ausztria)',
     'https://orf2-247.mdn.ors.at/orf/orf2/qxa-247/manifest.m3u8'),
    ('DW English', 'Deutsche Welle – angol nyelvű',
     'https://dwamdstream102.akamaized.net/hls/live/2015525/dwstream102/master.m3u8'),
    ('France 24 English', 'angol nyelvű',
     'https://live.france24.com/hls/live/2037218/F24_EN_HI_HLS/master_5000.m3u8'),
    ('France 24 Français', 'francia nyelvű',
     'https://live.france24.com/hls/live/2037179/F24_FR_HI_HLS/master_5000.m3u8'),
    ('Euronews magyar', '', 'https://cdn-euronews.akamaized.net/live/eds/euronews-hu/25075/index.m3u8'),
    ('Euronews English', '', 'https://cdn-euronews.akamaized.net/live/eds/euronews-en/25002/index.m3u8'),
    ('Euronews Deutsch', '', 'https://cdn-euronews.akamaized.net/live/eds/euronews-de/25027/index.m3u8'),
    ('Euronews Italiano', '', 'https://cdn-euronews.akamaized.net/live/eds/euronews-it/25085/index.m3u8'),
    ('Pannon TV', 'Szabadka – magyar nyelvű vajdasági televízió', 'https://stream2.nmih.hu:4102/live.m3u8'),
    ('M1 (kísérleti)', 'MTVA élő adás a mediaklikk.hu lejátszójából', 'm1'),
]


# ---------------------------------------------------------------- segédek
def url_for(**kw):
    return sys_argv[0] + '?' + urllib.parse.urlencode(kw)


def has_addon(aid):
    return xbmc.getCondVisibility('System.HasAddon(%s)' % aid)


def add_item(label, url, plot='', icon=None, folder=True, playable=False, date=None, duration=None,
             watched=None, cm=None):
    li = xbmcgui.ListItem(label)
    if cm:
        li.addContextMenuItems(cm)
    li.setArt({'icon': icon or ICON, 'thumb': icon or ICON})
    tag = li.getVideoInfoTag()
    tag.setPlot(plot)
    if duration:
        tag.setDuration(int(duration))
    if date:
        try:
            tag.setFirstAired(date)
        except Exception:
            pass
    if watched is not None:
        try:
            tag.setPlaycount(1 if watched else 0)
        except Exception:
            pass
    if playable:
        li.setProperty('IsPlayable', 'true')
    xbmcplugin.addDirectoryItem(HANDLE, url, li, folder)


def grey(text):
    return '[COLOR grey]%s[/COLOR]' % text


def end(content='videos'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)      # ne mutasson régi, gyorsítótárazott menüt


def http(url, headers=None, timeout=20):
    h = {'User-Agent': UA}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read().decode('utf-8', 'replace')


def installed_video_addons():
    q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Addons.GetAddons',
         'params': {'type': 'xbmc.addon.video', 'enabled': True, 'properties': ['name']}}
    try:
        r = json.loads(xbmc.executeJSONRPC(json.dumps(q)))
        return [(a['addonid'], a.get('name', '')) for a in r.get('result', {}).get('addons', [])]
    except Exception:
        return []


def find_official(pattern, addons):
    rx = re.compile(pattern, re.I)
    for aid, name in addons:
        if aid == 'plugin.video.hiradok':
            continue
        if rx.search(aid) or rx.search(name):
            return aid, name
    return None, None


# ---------------------------------------------------------------- megnézett / új részek
STATE_FILE = 'special://profile/addon_data/plugin.video.hiradok/state.json'
YT_KINDS = ('yt', 'ytc', 'yts', 'ytx', 'ytall')
_STATE = None


def state():
    global _STATE
    if _STATE is None:
        try:
            with open(xbmcvfs.translatePath(STATE_FILE), encoding='utf-8') as f:
                _STATE = json.load(f)
        except Exception:
            _STATE = {}
        _STATE.setdefault('watched', {})
        _STATE.setdefault('seen', {})
    return _STATE


def save_state():
    st = state()
    if len(st['watched']) > 4000:                     # a legrégebbieket elengedjük
        keep = sorted(st['watched'].items(), key=lambda kv: kv[1])[-3000:]
        st['watched'] = dict(keep)
    path = xbmcvfs.translatePath(STATE_FILE)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(st, f)
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] state: %r' % e, xbmc.LOGWARNING)


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime())


def rss_for(kind, data):
    """A mappa YouTube-RSS-e az „új” számláláshoz: [(ts, videó)]."""
    pattern = None
    if kind == 'yt':
        pid = data
        if isinstance(data, (tuple, list)):
            pid, pattern = data
        rows = yt_entries(pid)
    elif kind == 'ytall':
        return _all_uploads(data)
    else:
        cid, pattern = data
        rows = yt_entries(None, 'channel_id=' + cid)
    if pattern:
        rows = [r for r in rows if re.search(pattern, r['title'])]
    return rows


def new_counts(name, items):
    st = state()
    jobs = [(it[1], it[0], it[3]) for it in items if it[0] in YT_KINDS and st['seen'].get(name + '|' + it[1])]
    out = {}

    def work(title, kind, data):
        try:
            since = st['seen'][name + '|' + title]
            out[title] = sum(1 for r in rss_for(kind, data)
                             if r.get('ts', '') > since and r.get('vid') not in st['watched'])
        except Exception as e:
            xbmc.log('[plugin.video.hiradok] új részek %s: %r' % (title, e), xbmc.LOGWARNING)
    threads = [threading.Thread(target=work, args=j) for j in jobs]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(12)
    return out


def resume_position():
    """Ha a „Folytatás” lett választva: a Kodi által ehhez a listaelemhez mentett pozíció (mp)."""
    if len(sys_argv) < 4 or 'resume:true' not in str(sys_argv[3]):
        return 0
    try:
        q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Files.GetFileDetails',
             'params': {'file': sys_argv[0] + sys_argv[2], 'media': 'video', 'properties': ['resume']}}
        r = json.loads(xbmc.executeJSONRPC(json.dumps(q)))
        return float((((r.get('result') or {}).get('filedetails') or {}).get('resume') or {}).get('position') or 0)
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] folytatási pont: %r' % e, xbmc.LOGWARNING)
        return 0


def seek_when_playing(pos):
    """A YouTube-kiegészítőn át indított videónál a Kodi „Folytatás” pontja elvész (a lejátszást egy másik
    kiegészítő oldja fel), ezért elindulás után mi tekerünk oda."""
    player, mon = xbmc.Player(), xbmc.Monitor()
    for _ in range(120):                        # legfeljebb 60 mp-et várunk az indulásra
        if mon.waitForAbort(0.5):
            return
        try:
            if player.isPlayingVideo() and player.getTotalTime() > pos:
                break
        except Exception:
            pass
    else:
        return
    xbmc.sleep(800)
    try:
        if player.getTime() < pos - 30:         # ha a YouTube-kiegészítő maga már odaugrott, nem bántjuk
            player.seekTime(pos)
            xbmc.log('[plugin.video.hiradok] folytatás innen: %d mp' % pos, xbmc.LOGINFO)
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] tekerés: %r' % e, xbmc.LOGWARNING)


HU_GROUPS = ('Magyarország', 'Magyar közélet', 'Kedvenc YouTube-műsorok')


def vpn_home(group):
    """A magyar csoportoknál kikapcsolja a VPN-t: külföldi IP-ről a YouTube bejelentkezést kér.
    A VPN-váltó sosem akasztja meg a lejátszást, ha a kikapcsolás nem sikerül."""
    if group not in HU_GROUPS:
        return
    try:
        import vpnvalto
    except ImportError:
        return
    try:
        vpnvalto.kiegeszito_indul('HU')
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] VPN kikapcsolás: %r' % e, xbmc.LOGWARNING)


def play_yt(vid, group=''):
    vpn_home(group)
    st = state()
    st['watched'][vid] = int(time.time())
    save_state()
    pos = resume_position()
    li = xbmcgui.ListItem(path='plugin://%s/play/?video_id=%s' % (YT, vid))
    if pos > 5:
        li.setProperty('StartOffset', str(int(pos)))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)
    if pos > 5:
        seek_when_playing(pos)


def set_watched(vid, on):
    st = state()
    if on:
        st['watched'][vid] = int(time.time())
    else:
        st['watched'].pop(vid, None)
    save_state()
    xbmc.executebuiltin('Container.Refresh')


# ---------------------------------------------------------------- menük
def root():
    for i, (country, _) in enumerate(COUNTRIES):
        add_item('[B]%s[/B]' % country, url_for(m='country', c=country))
    add_item('[B]Élő hírcsatornák[/B]', url_for(m='live'), 'Hivatalos élő adások')
    end('files')


def find_country(name):
    for c, items in COUNTRIES:
        if c == name:
            return items
    return []


def find_item(name, title):
    for it in find_country(name):
        if it[1] == title:
            return it
    return None


def live_index(title):
    titles = [t for t, _, _ in LIVE]
    return titles.index(title) if title in titles else -1


def country(name):
    vpn_home(name)
    items = find_country(name)
    addons = installed_video_addons() if any(it[0] == 'official' for it in items) else []
    counts = new_counts(name, items) if has_addon(YT) else {}
    for k, (kind, title, plot, data) in enumerate(items):
        if kind == 'addon':
            aid, params = data
            if has_addon(aid):
                # szöveg: útvonalas menüpont (ORF), szótár: paraméteres
                target = params if isinstance(params, str) else '?' + urllib.parse.urlencode(params)
                add_item(title, 'plugin://%s/%s' % (aid, target), plot)
            else:
                add_item(grey('%s (nincs telepítve: %s)' % (title, ADDON_NAMES.get(aid, aid))),
                         url_for(m='missing', a=aid), plot, folder=False)
        elif kind == 'official':
            aid, aname = find_official(data, addons)
            if aid:
                add_item(title, 'plugin://%s/' % aid, '%s (%s)' % (plot, aname))
            else:
                add_item(grey('%s (a hivatalos kiegészítő nincs telepítve)' % title),
                         url_for(m='missing_official'), plot, folder=False)
        elif kind == 'live':
            add_item(title, url_for(m='play_live', t=data), plot, folder=False, playable=True)
        elif kind in ('yt', 'ytc', 'pannon', 'yts', 'ytx', 'livescan', 'ytall') and not has_addon(YT):
            add_item(grey('%s (nincs telepítve: YouTube)' % title), url_for(m='missing', a=YT), plot, folder=False)
        else:
            label = title
            if counts.get(title):
                label = '%s  [COLOR yellow](%d új)[/COLOR]' % (title, counts[title])
            add_item(label, url_for(m='feed', c=name, t=title), plot)
    end('files')


def feed(name, ftitle):
    it = find_item(name, ftitle)
    if not it:
        return end()
    kind, title, plot, data = it
    try:
        entries = {'rss': rss_entries, 'yt': yt_entries, 'ytc': ytc_entries, 'pannon': pannon_entries,
                   'stvr': stvr_entries, 'yts': yts_entries, 'ytx': ytx_entries,
                   'livescan': livescan_entries, 'ytall': ytall_entries}[kind](data)
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] %s: %r' % (title, e), xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Híradók', '%s: nem sikerült betölteni (%s)' % (title, str(e)[:60]),
                                      xbmcgui.NOTIFICATION_ERROR, 6000)
        return end()
    st = state()
    key = name + '|' + ftitle
    since = st['seen'].get(key)
    if kind in YT_KINDS:
        st['seen'][key] = now_iso()
        save_state()
    for e in entries:
        label, url, watched, cm = e['title'], e['url'], None, None
        vid = e.get('vid')
        if vid and not e.get('upcoming'):
            watched = vid in st['watched']
            url = url_for(m='play_yt', v=vid, c=name)
            if watched:
                label = grey(label)
                cm = [('Megjelölés nem nézettként', 'RunPlugin(%s)' % url_for(m='watched', v=vid, on='0'))]
            else:
                cm = [('Megjelölés megnézettként', 'RunPlugin(%s)' % url_for(m='watched', v=vid, on='1'))]
                if since and e.get('ts', '') > since:
                    label = '[COLOR yellow]ÚJ[/COLOR]  ' + label
        add_item(label, url, e.get('plot') or plot, e.get('thumb'), folder=False,
                 playable=not e.get('upcoming'), date=e.get('date'), duration=e.get('duration'),
                 watched=watched, cm=cm)
    if not entries:
        add_item(grey('Most nincs itt semmi'), url_for(m='noop'), plot, folder=False)
    end('episodes')


def _dur(text):
    s = 0
    for p in re.findall(r'\d+', text or ''):
        s = s * 60 + int(p)
    return s or None


def rss_entries(url):
    root_el = ET.fromstring(http(url).encode('utf-8'))
    out = []
    for it in root_el.iter('item'):
        enc = it.find('enclosure')
        if enc is None or not enc.get('url'):
            continue
        media = enc.get('url').replace(' ', '%20')
        date = ''
        try:
            date = parsedate_to_datetime(it.findtext('pubDate') or '').strftime('%Y-%m-%d')
        except Exception:
            pass
        plot = re.sub(r'<[^>]+>', '', it.findtext('description') or '').strip()
        out.append({'title': (it.findtext('title') or '').strip(), 'plot': plot, 'date': date,
                    'duration': _dur(it.findtext('{http://www.itunes.com/dtds/podcast-1.0.dtd}duration')),
                    'url': url_for(m='play_url', u=media)})
    return out


def ytc_entries(data):
    channel_id, pattern = data
    out = yt_entries(None, 'channel_id=' + channel_id)
    if pattern:
        out = [e for e in out if re.search(pattern, e['title'])]
    seen, uniq = set(), []
    for e in out:                       # pl. élő közvetítés + feltöltés ugyanazzal a címmel
        if e['title'] not in seen:
            seen.add(e['title'])
            uniq.append(e)
    return uniq


def yt_entries(playlist_id, query=None):
    if isinstance(playlist_id, (tuple, list)):            # (lista, címszűrő)
        pid, pattern = playlist_id
        out, seen = [], set()
        for e in yt_entries(pid):
            if re.search(pattern, e['title']) and e['title'] not in seen:
                seen.add(e['title'])
                out.append(e)
        return out
    ns = {'a': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015',
          'media': 'http://search.yahoo.com/mrss/'}
    query = query or 'playlist_id=' + playlist_id
    try:
        root_el = ET.fromstring(http('https://www.youtube.com/feeds/videos.xml?' + query).encode('utf-8'))
    except Exception as e:
        # a YouTube RSS-szolgáltatása időnként leáll (HTTP 503/404): ilyenkor a csatorna- vagy listaoldalból
        xbmc.log('[plugin.video.hiradok] RSS nem elérhető (%r), a weboldalból olvasom' % e, xbmc.LOGWARNING)
        return page_entries(query)
    out = []
    for e in root_el.findall('a:entry', ns):
        vid = e.findtext('yt:videoId', '', ns)
        link = e.find('a:link', ns)
        if link is not None and '/shorts/' in (link.get('href') or ''):
            continue                                   # rövid (álló) Shorts-videók nélkül
        stats = e.find('media:group/media:community/media:statistics', ns)
        if stats is not None and stats.get('views') == '0':
            continue                                   # még el nem kezdődött, meghirdetett adás
        thumb = e.find('media:group/media:thumbnail', ns)
        out.append({'title': e.findtext('a:title', '', ns), 'date': (e.findtext('a:published', '', ns) or '')[:10],
                    'vid': vid, 'ts': e.findtext('a:published', '', ns) or '',
                    'thumb': thumb.get('url') if thumb is not None else None,
                    'url': 'plugin://%s/play/?video_id=%s' % (YT, vid)})
    return out


REL_RX = [(re.compile(r'(\d+)\s*(?:second|másodperc)', re.I), 1),
          (re.compile(r'(\d+)\s*(?:minute|perc)', re.I), 60),
          (re.compile(r'(\d+)\s*(?:hour|órá|óra)', re.I), 3600),
          (re.compile(r'(\d+)\s*(?:day|nap)', re.I), 86400),
          (re.compile(r'(\d+)\s*(?:week|hét|het)', re.I), 7 * 86400),
          (re.compile(r'(\d+)\s*(?:month|hónap)', re.I), 30 * 86400),
          (re.compile(r'(\d+)\s*(?:year|év)', re.I), 365 * 86400)]


def _rel_ts(text):
    """„3 hours ago”, „20 órával ezelőtt”, „2 napja” -> közelítő ISO-időpont (a rendezéshez és az ÚJ jelzéshez)."""
    for rx, mult in REL_RX:
        m = rx.search(text or '')
        if m:
            return time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(time.time() - int(m.group(1)) * mult))
    return ''


def page_entries(query):
    """Pótlás az RSS helyett. Csatornánál a „Videók” ÉS az „Élő” lap együtt, mert az élő műsorokat
    (pl. Magyarország Kedvenc Reggeli Műsora, Dömsödi) a YouTube csak az utóbbin sorolja fel."""
    if not query.startswith('channel_id='):
        return _page_items('/playlist?list=%s' % query.split('=', 1)[1])
    cid = query.split('=', 1)[1]
    out, seen = [], set()
    for tab in ('videos', 'streams'):
        try:
            items = _page_items('/channel/%s/%s' % (cid, tab))
        except Exception as e:
            xbmc.log('[plugin.video.hiradok] %s lap (%s): %r' % (tab, cid, e), xbmc.LOGWARNING)
            continue
        for e in items:
            if e['vid'] not in seen:
                seen.add(e['vid'])
                out.append(e)
    if not out:
        raise RuntimeError('a YouTube most nem elérhető')
    out.sort(key=lambda e: e.get('ts') or '', reverse=True)
    return out


def _page_items(path):
    page = http('https://www.youtube.com' + path, YT_HEADERS, timeout=20)
    m = re.search(r'var ytInitialData = (\{.*?\});</script>', page, re.S)
    if not m:
        raise RuntimeError('a YouTube most nem elérhető')
    data = json.loads(m.group(1))
    lockups = []

    def walk(o):
        if isinstance(o, dict):
            lv = o.get('lockupViewModel')
            if isinstance(lv, dict) and lv.get('contentId'):
                lockups.append(lv)
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data)
    out, seen = [], set()
    for lv in lockups:
        vid = lv['contentId']
        if len(vid) != 11 or vid in seen:
            continue
        seen.add(vid)
        raw = json.dumps(lv, ensure_ascii=False)
        if '/shorts/' in raw:
            continue
        title = (((lv.get('metadata') or {}).get('lockupMetadataViewModel') or {}).get('title') or {}).get('content', '')
        parts = re.findall(r'"metadataParts": \[(.*?)\]', raw)
        meta = ' | '.join(' | '.join(re.findall(r'"content": "([^"]+)"', p)) for p in parts)
        badge = re.search(r'"thumbnailBadgeViewModel": \{[^{}]*?"text": "([^"]+)"', raw)
        badge = badge.group(1) if badge else ''
        if not re.search(r'\d+:\d\d', badge):
            continue                                   # élő vagy meghirdetett: azokat a közvetítések lap adja
        ts = _rel_ts(meta)
        out.append({'title': title, 'date': ts[:10], 'vid': vid, 'ts': ts, 'duration': _dur(badge),
                    'thumb': 'https://i.ytimg.com/vi/%s/hqdefault.jpg' % vid,
                    'url': 'plugin://%s/play/?video_id=%s' % (YT, vid)})
    return out


# ---------------------------------------------------------------- YouTube élő / közvetítések lap
YT_HEADERS = {'Cookie': 'SOCS=CAI; CONSENT=YES+cb', 'Accept-Language': 'hu-HU,hu;q=0.9'}


def yt_streams(channel_id):
    """A csatorna „Élő” lapja: [(videó, cím, állapot, hossz)], állapot: live / upcoming / past."""
    page = http('https://www.youtube.com/channel/%s/streams' % channel_id, YT_HEADERS, timeout=15)
    m = re.search(r'var ytInitialData = (\{.*?\});</script>', page, re.S)
    if not m:
        return []
    data = json.loads(m.group(1))
    out, seen = [], set()

    def walk(o):
        if isinstance(o, dict):
            lv = o.get('lockupViewModel')
            if isinstance(lv, dict) and lv.get('contentId'):
                vid = lv['contentId']
                if vid not in seen:
                    seen.add(vid)
                    raw = json.dumps(lv, ensure_ascii=False)
                    title = (((lv.get('metadata') or {}).get('lockupMetadataViewModel') or {})
                             .get('title') or {}).get('content', '')
                    style = re.search(r'"badgeStyle": "([A-Z_]+)"', raw)
                    text = re.search(r'"thumbnailBadgeViewModel": \{[^{}]*?"text": "([^"]+)"', raw)
                    text = text.group(1) if text else ''
                    if re.search(r'\d+:\d\d', text):
                        state = 'past'
                        text = re.search(r'\d+(?::\d\d)+', text).group(0)
                    elif style and style.group(1).endswith('_LIVE'):
                        state = 'live'
                    elif text and re.search(r'upcoming|scheduled|premiere|premijer|zakazan|ütemez|planifi|geplant',
                                            raw, re.I):
                        state = 'upcoming'
                    else:
                        state = 'past'
                    out.append((vid, title, state, text if state == 'past' else ''))
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data)
    return out


def _stream_entry(vid, title, state, length='', who=''):
    pre = ''
    if state == 'live':
        pre = '[COLOR red]● ÉLŐ[/COLOR]  '
    elif state == 'upcoming':
        pre = '[COLOR orange]Közelgő[/COLOR]  '
    label = pre + ('%s: ' % who if who else '') + title
    e = {'title': label, 'vid': vid, 'thumb': 'https://i.ytimg.com/vi/%s/hqdefault.jpg' % vid,
         'duration': _dur(length) if length else None}
    if state == 'upcoming':
        e['upcoming'] = True
        e['url'] = url_for(m='upcoming', t=title)
    else:
        e['url'] = 'plugin://%s/play/?video_id=%s' % (YT, vid)
    return e


def yts_entries(data):
    """Élő, közelgő és visszanézhető közvetítések (pl. Országgyűlés), címszűrővel."""
    channel_id, pattern = data
    rows = yt_streams(channel_id)
    if pattern:
        rows = [r for r in rows if re.search(pattern, r[1])]
    order = {'live': 0, 'upcoming': 1, 'past': 2}
    rows.sort(key=lambda r: order[r[2]])
    return [_stream_entry(*r) for r in rows]


def ytx_entries(data):
    """A csatorna friss videói, felül az éppen futó vagy meghirdetett élő adással."""
    channel_id, pattern = data
    top = []
    try:
        rows = [r for r in yt_streams(channel_id) if r[2] in ('live', 'upcoming')]
        rows.sort(key=lambda r: r[2] != 'live')
        top = [_stream_entry(*r) for r in rows]
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] streams %s: %r' % (channel_id, e), xbmc.LOGWARNING)
    return top + ytc_entries((channel_id, pattern))


def _channel_names():
    names = {}
    for _, items in COUNTRIES:
        for kind, title, _, d in items:
            if kind in ('ytx', 'yts') and isinstance(d, tuple):
                names.setdefault(d[0], title.split(' – ')[0])
    return names


def _all_uploads(channel_ids):
    """Az összes csatorna friss videói (RSS) egy listában, a legújabb elöl, a csatorna nevével."""
    import threading
    found = {}

    def work(cid):
        try:
            found[cid] = yt_entries(None, 'channel_id=' + cid)
        except Exception as e:
            xbmc.log('[plugin.video.hiradok] mind egyben %s: %r' % (cid, e), xbmc.LOGWARNING)
    threads = [threading.Thread(target=work, args=(c,)) for c in channel_ids]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(15)
    names = _channel_names()
    out = []
    for cid in channel_ids:
        for e in found.get(cid, []):
            e = dict(e)
            e['who'] = names.get(cid, '')
            out.append(e)
    out.sort(key=lambda e: e.get('ts', ''), reverse=True)
    return out


def ytall_entries(channel_ids):
    """Élő és meghirdetett adások felül, alattuk minden csatorna friss videói időrendben."""
    import threading
    res = {}
    t = threading.Thread(target=lambda: res.setdefault('live', livescan_entries(channel_ids)))
    t.daemon = True
    t.start()
    uploads = _all_uploads(channel_ids)
    t.join(25)
    top = res.get('live', [])
    shown = {e.get('vid') for e in top}
    for e in uploads:
        if e.get('vid') in shown:
            continue
        if e.get('who'):
            e['title'] = '[COLOR lightblue]%s[/COLOR]  %s' % (e['who'], e['title'])
        top.append(e)
    return top


def livescan_entries(channel_ids):
    """Több csatorna élő és meghirdetett adásai egyszerre."""
    import threading
    found = {}

    def work(cid):
        try:
            found[cid] = yt_streams(cid)
        except Exception as e:
            xbmc.log('[plugin.video.hiradok] livescan %s: %r' % (cid, e), xbmc.LOGWARNING)
    threads = [threading.Thread(target=work, args=(c,)) for c in channel_ids]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(20)
    names = _channel_names()
    live, up = [], []
    for cid in channel_ids:
        for r in found.get(cid, []):
            if r[2] == 'live':
                live.append(_stream_entry(*r, who=names.get(cid, '')))
            elif r[2] == 'upcoming':
                up.append(_stream_entry(*r, who=names.get(cid, '')))
    return live + up


PANNON = 'https://pannonrtv.com'


def pannon_entries(path):
    out, seen = [], set()
    for page in (0, 1):
        html = http(PANNON + path + ('?page=%d' % page if page else ''))
        for href, title in re.findall(r'<a[^>]+href="(%s/[^"?#]+)"[^>]*>\s*([^<]{3,120}?)\s*</a>' % re.escape(path), html):
            if href in seen:
                continue
            seen.add(href)
            m = re.search(r'(\d{4})(\d{2})(\d{2})', href)
            out.append({'title': title.replace('&#039;', "'").replace('&amp;', '&'),
                        'date': '%s-%s-%s' % m.groups() if m else '',
                        'url': url_for(m='pannon_play', u=href)})
    return out


def pannon_play(path):
    try:
        html = http(PANNON + path)
        m = re.search(r'(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:embed/|watch\?v=))([\w-]{11})', html)
        if not m:
            raise RuntimeError('ehhez az adáshoz nem találok videót')
        li = xbmcgui.ListItem(path='plugin://%s/play/?video_id=%s' % (YT, m.group(1)))
        xbmcplugin.setResolvedUrl(HANDLE, True, li)
    except Exception as e:
        xbmcgui.Dialog().notification('Híradók', 'Pannon TV: %s' % str(e)[:80], xbmcgui.NOTIFICATION_ERROR, 6000)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())


STVR = 'https://www.stvr.sk'


def stvr_entries(series):
    data = json.loads(http('%s/json/tv/archiv?e=1&archive=1&s=%s&p=1&l=40&o=desc' % (STVR, series)))
    out = []
    for p in data.get('program') or []:
        air = p.get('air') or ''
        title = '%s – %s' % (p.get('name') or 'Hírek', air[:10].replace('-', '.') + '.' if air else '')
        out.append({'title': title, 'date': air[:10], 'thumb': p.get('image'),
                    'plot': p.get('synopsis') or p.get('description') or '',
                    'url': url_for(m='stvr_play', s=series, id=p.get('ID'))})
    return out


def stvr_play(series, vid):
    try:
        embed = http('%s/embed/archive/%s/%s' % (STVR, series, vid))
        m = re.search(r'var\s+url\s*=\s*"([^"]+)"\s*\+\s*ruurl', embed)
        if not m:
            raise RuntimeError('nem találom a lejátszó adatait')
        data = json.loads(http('https:%sb=mozilla&p=win&v=97&f=0&d=1' % m.group(1)))
        clip = (data.get('playlist') or [data.get('clip') or {}])[0]
        src = ((clip.get('sources') or [{}])[0]).get('src')
        if not src:
            raise RuntimeError('nincs lejátszható forrás')
        resolve(src, clip.get('title', ''), hls='.m3u8' in src)
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] STVR: %r' % e, xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Híradók', 'STVR: %s' % str(e)[:80], xbmcgui.NOTIFICATION_ERROR, 6000)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())


def live():
    for i, (title, plot, _) in enumerate(LIVE):
        add_item(title, url_for(m='play_live', t=title), plot, folder=False, playable=True)
    end('videos')


def missing(aid):
    xbmcgui.Dialog().ok('Híradók', 'Ehhez a „%s” kiegészítő kell. Telepítsd a Tamás Kodi-tárolójából vagy a Kodi '
                                   'hivatalos tárolójából.' % ADDON_NAMES.get(aid, aid))


def m1_stream():
    page = http('https://player.mediaklikk.hu/playernew/player.php?video=mtv1live&noflash=yes',
                {'Referer': 'https://mediaklikk.hu/'})
    m = re.search(r'"file"\s*:\s*"([^"]+\.m3u8[^"]*)"', page)
    if not m:
        raise RuntimeError('az M1 lejátszója nem adott stream-címet')
    url = m.group(1).replace('\\/', '/')
    return 'https:' + url if url.startswith('//') else url


def resolve(url, title='', hls=True):
    ia = hls and has_addon('inputstream.adaptive')
    li = xbmcgui.ListItem(title, path=url if ia else url + '|User-Agent=' + urllib.parse.quote(UA))
    if hls:
        li.setMimeType('application/vnd.apple.mpegurl')
        li.setContentLookup(False)
    if ia:
        li.setProperty('inputstream', 'inputstream.adaptive')
        li.setProperty('inputstream.adaptive.stream_headers', 'User-Agent=' + urllib.parse.quote(UA))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def play_live(i):
    k = live_index(i) if not str(i).isdigit() else int(i)
    title, plot, url = LIVE[k]
    try:
        resolve(m1_stream() if url == 'm1' else url, title)
    except Exception as e:
        xbmc.log('[plugin.video.hiradok] %s: %r' % (title, e), xbmc.LOGERROR)
        xbmcgui.Dialog().notification('Híradók', '%s: %s' % (title, str(e)[:80]), xbmcgui.NOTIFICATION_ERROR, 6000)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())


# ---------------------------------------------------------------- router
def run(argv):
    global sys_argv, HANDLE
    sys_argv, HANDLE = argv, int(argv[1])
    p = dict(urllib.parse.parse_qsl(argv[2][1:]))
    m = p.get('m')
    if not m:
        root()
    elif m == 'country':
        country(p.get('c') or COUNTRIES[int(p.get('i', 0))][0])
    elif m == 'feed':
        if 'c' in p:
            feed(p['c'], p['t'])
        else:
            end()
    elif m == 'live':
        live()
    elif m == 'play_live':
        play_live(p.get('t') or p.get('i'))
    elif m == 'stvr_play':
        stvr_play(p['s'], p['id'])
    elif m == 'pannon_play':
        pannon_play(p['u'])
    elif m == 'play_url':
        resolve(p['u'], hls=False)
    elif m == 'play_yt':
        play_yt(p['v'], p.get('c', ''))
    elif m == 'watched':
        set_watched(p['v'], p.get('on') == '1')
    elif m == 'upcoming':
        xbmcgui.Dialog().ok('Híradók', '%s\n\nEz a közvetítés még nem kezdődött el. Amikor elindul, a „Most élő” '
                                       'listában és itt is „● ÉLŐ” jelzéssel jelenik meg.' % p.get('t', ''))
    elif m == 'noop':
        pass
    elif m == 'missing':
        missing(p['a'])
    elif m == 'missing_official':
        xbmcgui.Dialog().ok('Híradók', 'Ehhez a hivatalos kiegészítőt kell telepíteni a Kodi tárolójából '
                                       '(Bővítmények → Telepítés tárolóból → Videó-bővítmények).')


sys_argv, HANDLE = ['plugin://plugin.video.hiradok/'], -1
