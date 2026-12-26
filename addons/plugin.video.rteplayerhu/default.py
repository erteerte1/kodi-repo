# -*- coding: utf-8 -*-
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'resources', 'lib'))

import plugin  # noqa: E402

if __name__ == '__main__':
    # Automatikus VPN-váltás (VPN-váltó / OpenVPN); a beállításokban kikapcsolható
    try:
        import vpnvalto
    except ImportError:
        vpnvalto = None
    if 'mfprefetch=1' in str(sys.argv[2:]) or vpnvalto is None or vpnvalto.kiegeszito_indul('IE'):
        plugin.run(sys.argv)
