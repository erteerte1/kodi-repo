import sys

from resources.lib import addon

# ---- Magyar felirat előfordítás: „mfprefetch=1” esetén nincs lejátszás. A kiegészítő a feliratot a
# szokott módon a saját mappájába menti, mi pedig a rész adatait bejelentjük (magyarfelirat.prefetch).
if len(sys.argv) > 2 and 'mfprefetch=1' in str(sys.argv[2]):
    import json as _mf_json
    import xbmcgui as _mf_gui
    import xbmcplugin as _mf_plugin

    def _mf_resolved(handle, ok, li=None, *a, **k):
        d = {'kind': 'dr', 'lang': 'da'}
        try:
            tag = li.getVideoInfoTag()
            d.update(series=tag.getTVShowTitle(), season=tag.getSeason(), episode=tag.getEpisode(),
                     title=tag.getTitle())
        except Exception:
            pass
        _mf_gui.Window(10000).setProperty('magyarfelirat.prefetch', _mf_json.dumps(d))
        raise SystemExit(0)            # ne nyúljon a most futó lejátszáshoz
    _mf_plugin.setResolvedUrl = _mf_resolved
# ----

# Start of Module
if __name__ == "__main__":
    from resources.lib import egyresz
    egyresz.indul(sys.argv[2] if len(sys.argv) > 2 else '')
    # Automatikus VPN-váltás (VPN-váltó / OpenVPN); a beállításokban kikapcsolható
    try:
        import vpnvalto
    except ImportError:
        vpnvalto = None
    if vpnvalto is None or vpnvalto.kiegeszito_indul('DK'):
        handle = addon.DrDkTvAddon(plugin_url=sys.argv[0], plugin_handle=int(sys.argv[1]))
        handle.route(sys.argv[2])
