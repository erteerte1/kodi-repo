# -*- coding: utf-8 -*-
"""Az NRK TV kiegészítő háttérszolgáltatása: a helyi folyamatos adás (lásd resources/lib/folyam.py)."""
import os
import sys

import xbmc
import xbmcaddon

sys.path.insert(0, os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'lib'))
import folyam  # noqa: E402


def log(msg):
    xbmc.log('[plugin.video.nrkhu/folyam] %s' % msg, xbmc.LOGINFO)


if __name__ == '__main__':
    srv = None
    try:
        srv = folyam.serve(log)
        log('helyi adás indult: 127.0.0.1:%d' % folyam.PORT)
    except Exception as e:
        log('nem indult el: %r' % e)
    mon = xbmc.Monitor()
    while not mon.abortRequested():
        if mon.waitForAbort(5):
            break
    if srv:
        srv.shutdown()
