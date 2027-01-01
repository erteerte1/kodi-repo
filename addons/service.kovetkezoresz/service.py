# -*- coding: utf-8 -*-
"""Következő rész automatikusan: ha egy rész a végéig lement, elindítja a következőt ugyanabból a mappából.

A következő részt az évad- és részszám alapján keressük (a lista sorrendjétől függetlenül), ha nincs
részszám, a címből („S01E05”, „Afsnit 5”, „Díl 5”, „5. rész” …). Stop után nem indul semmi."""
import json
import re
import time

import xbmc
import xbmcaddon
import xbmcgui

ADDON = xbmcaddon.Addon()
ADDONS = ('plugin.video.drnuhu', 'plugin.video.nrkhu', 'plugin.video.svtplayhu', 'plugin.video.ruvhu',
          'plugin.video.yleareenahu', 'plugin.video.ivysilanihu',
          'plugin.video.raitvhu',
          'plugin.video.videomediasethu',
          'plugin.video.videomediaset',
          'plugin.video.zdfsub',
          'plugin.video.ardsub',
          'plugin.video.artesub',
          'plugin.video.francetvhu',
          'plugin.video.tf1plus',
          'plugin.video.rtsplaytvhu',
          'plugin.video.rsiplaytvhu',
          'plugin.video.srfplaytvhu',
          'plugin.video.tvpvodhu',
          'plugin.video.stvr',
          'plugin.video.rtvslohu',
          'plugin.video.tvrplushu',
          'plugin.video.rts',
          'plugin.video.rtvvojvodina',
          'plugin.video.iplayerwwwhu',
          'plugin.video.rteplayerhu',
          'plugin.video.orfonhu',
          'plugin.video.hrtihu',
          'plugin.video.ertflixhu')
RX = re.compile(r'(?:S\d+\s*E|\b(?:[ée]pisode|episodio|puntata|folge|odcinek|odc|epizoda|epizod|episode|afsnit|avsnitt|episod|jakso|osa|þáttur|d[íi]l|epiz[óo]da|del|ep)'
                r'\.?\s*)(\d+)\b|\b(\d+)\.\s*(?:rész|díl|del)', re.I)


def log(m):
    xbmc.log('[service.kovetkezoresz] %s' % m, xbmc.LOGINFO)


def info(label):
    return xbmc.getInfoLabel(label) or ''


def to_int(v):
    try:
        return int(str(v).strip())
    except Exception:
        return None


def label_episode(label):
    m = RX.search(label or '')
    return int(m.group(1) or m.group(2)) if m else None


def next_episode(container, season, episode):
    q = {'jsonrpc': '2.0', 'id': 1, 'method': 'Files.GetDirectory',
         'params': {'directory': container, 'media': 'video', 'properties': ['season', 'episode', 'title']}}
    try:
        files = json.loads(xbmc.executeJSONRPC(json.dumps(q))).get('result', {}).get('files', []) or []
    except Exception as e:
        log('mappa olvasása: %r' % e)
        return None
    best, by_label = None, []
    for f in files:
        if f.get('filetype') == 'directory':
            continue
        ep = f.get('episode') if isinstance(f.get('episode'), int) and f.get('episode') > 0 else None
        sn = f.get('season') if isinstance(f.get('season'), int) and f.get('season') > 0 else None
        if ep is None:
            if label_episode(f.get('label')) == episode + 1:
                by_label.append(f)
            continue
        if (season is None or sn in (None, season)) and ep == episode + 1:
            return f
        if season is not None and sn == season + 1 and ep == 1:
            best = f
    if not best and len(by_label) == 1:
        best = by_label[0]
    return best


class Figyelo(xbmc.Player):
    def __init__(self):
        xbmc.Player.__init__(self)
        self.item = {}          # utoljára kijelölt elem a listában (mappa, cím, évad, rész)
        self.cur = None         # a most játszott rész (ha a figyelt bővítményből jön)
        self.nxt = None
        self.warned = False
        self.reset()

    def reset(self):
        self.total = self.pos = self.played = 0.0

    # -- a listában kijelölt elem követése (a lejátszás indulása előtt)
    def track(self):
        if xbmc.getCondVisibility('Player.HasVideo'):
            return
        c = info('Container.FolderPath')
        if not c.startswith('plugin://'):
            return
        self.item = {'container': c, 'path': info('ListItem.FileNameAndPath'), 'label': info('ListItem.Label'),
                     'season': to_int(info('ListItem.Season')), 'episode': to_int(info('ListItem.Episode')),
                     'time': time.time()}

    def enabled(self, container):
        m = re.match(r'plugin://([^/?]+)', container or '')
        aid = m.group(1) if m else ''
        if aid not in ADDONS or ADDON.getSetting(aid) == 'false':
            return False
        if aid == 'plugin.video.drnuhu':                 # a DR saját kapcsolója: csak a kiválasztott rész induljon el
            try:
                return xbmcaddon.Addon(aid).getSetting('csak_ez_a_resz') != 'true'
            except Exception:
                pass
        return True

    def onAVStarted(self):
        self.warned, self.nxt = False, None
        self.reset()
        if self.cur and self.cur.get('chained'):          # mi indítottuk: a láncot folytatjuk
            self.cur['chained'] = False
            return
        it = self.item
        if not it or time.time() - it.get('time', 0) > 300 or not self.enabled(it.get('container', '')):
            self.cur = None
            return
        season = to_int(info('VideoPlayer.Season')) or it.get('season')
        episode = to_int(info('VideoPlayer.Episode')) or it.get('episode') or label_episode(it.get('label'))
        self.cur = {'container': it['container'], 'season': season, 'episode': episode} if episode else None
        if self.cur:
            log('figyelem: %s S%sE%s' % (it['container'][:60], season, episode))

    def onPlayBackStopped(self):
        self.cur, self.nxt = None, None                  # Stop: nem indítunk semmit

    def onPlayBackError(self):
        self.cur, self.nxt = None, None

    def measure(self):
        """Másodpercenként: hol tart a rész, és ténylegesen mennyi ment le belőle (a tekerés nem számít)."""
        try:
            total, pos = self.getTotalTime(), self.getTime()
        except Exception:
            return
        if 0 < pos - self.pos < 5:
            self.played += pos - self.pos
        self.total, self.pos = total, pos

    def finished(self):
        """Tényleg a végéig ment-e. A Kodi a megszakadt adást is „véget ért” jelzéssel zárja, és olyankor
        egymás után elindulna az összes többi rész is."""
        if self.total <= 0:                              # ismeretlen hossz
            return self.played >= 300
        lead = to_int(ADDON.getSetting('elore')) or 20
        return self.total - self.pos <= max(30, lead + 10) and self.played >= 60   # hamis, pár másodperces hossznál sem

    def near_end(self):
        if not self.cur or self.warned:
            return
        try:
            total, pos = self.getTotalTime(), self.getTime()
        except Exception:
            return
        lead = to_int(ADDON.getSetting('elore')) or 20
        if total < 300 or total - pos > lead:
            return
        self.warned = True
        self.nxt = next_episode(self.cur['container'], self.cur['season'], self.cur['episode'])
        if self.nxt:
            title = re.sub(r'\[/?[^\]]+\]', '', self.nxt.get('label') or 'következő rész')
            xbmcgui.Dialog().notification('Következő rész', '%s – ha nem kéred: Stop' % title[:60],
                                          xbmcgui.NOTIFICATION_INFO, lead * 1000)
        else:
            log('nincs következő rész a mappában')

    def onPlayBackEnded(self):
        if not self.cur:
            return
        if not self.finished():
            log('a rész nem ment végig (%.0f / %.0f mp, lement: %.0f mp), nem indítom a következőt'
                % (self.pos, self.total, self.played))
            self.cur, self.nxt = None, None
            xbmcgui.Dialog().notification('Következő rész', 'A lejátszás megszakadt, nem léptem tovább',
                                          xbmcgui.NOTIFICATION_INFO, 7000)
            return
        nxt = self.nxt or next_episode(self.cur['container'], self.cur['season'], self.cur['episode'])
        if not nxt:
            self.cur = None
            return
        sn = nxt.get('season') if isinstance(nxt.get('season'), int) and nxt.get('season') > 0 else self.cur['season']
        ep = nxt.get('episode') if isinstance(nxt.get('episode'), int) and nxt.get('episode') > 0 else self.cur['episode'] + 1
        self.cur = {'container': self.cur['container'], 'season': sn, 'episode': ep, 'chained': True}
        self.nxt = None
        log('következő rész indul: %s' % nxt.get('file'))
        li = xbmcgui.ListItem(nxt.get('label') or '', path=nxt.get('file'))
        xbmc.sleep(800)
        self.play(nxt.get('file'), li)


def main():
    mon = xbmc.Monitor()
    p = Figyelo()
    while not mon.abortRequested():
        try:
            if p.isPlayingVideo():
                p.measure()
                p.near_end()
            else:
                p.track()
        except Exception as e:
            log('hiba: %r' % e)
        if mon.waitForAbort(1):
            break


if __name__ == '__main__':
    main()
