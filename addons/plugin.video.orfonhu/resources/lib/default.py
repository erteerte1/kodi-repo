#!/usr/bin/python
# -*- coding: utf-8 -*-
import sys

import xbmcgui
import xbmcplugin

# ---- Magyar felirat előfordítás: „mfprefetch=1” esetén nincs lejátszás, a rész feliratát csak
# bejelentjük (magyarfelirat.prefetch), így a fordító a következő részt előre lefordíthatja.
if len(sys.argv) > 2 and 'mfprefetch=1' in str(sys.argv[2]):
    _MF_Window = xbmcgui.Window

    class _MFWindow(object):
        def __init__(self, *a):
            self._w = _MF_Window(*a)

        def __getattr__(self, n):
            return getattr(self._w, n)

        @staticmethod
        def _k(k):
            return 'magyarfelirat.prefetch' if k == 'magyarfelirat.source' else k

        def setProperty(self, k, v):
            return self._w.setProperty(self._k(k), v)

        def clearProperty(self, k):
            return self._w.clearProperty(self._k(k))

        def getProperty(self, k):
            return self._w.getProperty(self._k(k))

    xbmcgui.Window = _MFWindow

    def _mf_resolved(*a, **k):
        raise SystemExit(0)            # lejátszás nélkül kilépünk, a most futó műsorhoz nem nyúlunk
    xbmcplugin.setResolvedUrl = _mf_resolved
    sys.argv[2] = sys.argv[2].replace('&mfprefetch=1', '').replace('?mfprefetch=1', '?')
elif '/dialog/log' not in sys.argv[0]:
    # Automatikus VPN-váltás (VPN-váltó / OpenVPN): megnyitáskor osztrák szerverre kapcsol
    try:
        import vpnvalto
    except ImportError:
        vpnvalto = None
    if vpnvalto is not None and not vpnvalto.kiegeszito_indul('AT'):
        sys.exit(0)
# ----

import addon  # noqa: E402

addon.run()
