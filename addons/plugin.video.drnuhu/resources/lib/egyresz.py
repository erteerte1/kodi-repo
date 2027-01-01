# -*- coding: utf-8 -*-
"""„Csak a kiválasztott rész induljon el”: indításkor kivesszük a lejátszási sorból a mostani utáni részeket,
így ha az adás megszakad, a Kodi nem tud a következőre ugrani. A Kodi beállításaihoz nem nyúl."""
import urllib.parse as urlparse

import xbmc
import xbmcaddon


def _id(url):
    return dict(urlparse.parse_qsl((url or '').partition('?')[2])).get('playVideo')


def bekapcsolva():
    return xbmcaddon.Addon().getSetting('csak_ez_a_resz') != 'false'


def indul(query):
    """A lejátszás legelején (a VPN-váltás és a DR megkérdezése előtt) hívandó. Visszaadja, hány elemet vett ki."""
    try:
        if 'mfprefetch=1' in query or not bekapcsolva():
            return 0
        most = _id(query)
        if not most:
            return 0
        sor = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        utak = [sor[i].getPath() for i in range(sor.size())]
        hely = next((i for i, u in enumerate(utak) if 'plugin.video.drnu' in u and _id(u) == most), None)
        if hely is None:
            return 0
        # csak a mostani utániakat: az előtte lévők kivétele elcsúsztatná, hol tart a Kodi a sorban
        ki = [u for u in utak[hely + 1:] if u not in utak[:hely + 1]]
        for u in ki:
            sor.remove(u)
        if ki:
            xbmc.log('[drnuhu] csak ez a rész: %d további elem kivéve a lejátszási sorból' % len(ki), xbmc.LOGINFO)
        return len(ki)
    except Exception as e:  # noqa: BLE001  – kényelmi funkció, a lejátszást nem akaszthatja meg
        xbmc.log('[drnuhu] lejátszási sor: %r' % e, xbmc.LOGWARNING)
        return 0
