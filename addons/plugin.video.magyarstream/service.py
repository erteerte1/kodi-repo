# -*- coding: utf-8 -*-
"""Background service.

1. Teaching: observes only the add-on chosen for teaching, only while teaching is active.
2. Playback tracking: resume point and watched state for titles started from the collector.
3. Background refresh: prefetches the latest lists and checks followed series.
"""
import json, threading, time
import xbmc, xbmcgui
from catalog import safe_route, TEMPLATE_KINDS
from search_profiles import learn, teaching_status, sample_template

ID = 'plugin.video.magyarstream'
PENDING = 'magyarstream.v4.pending'; CANDIDATE = 'magyarstream.v4.candidate'; RUNNING = 'magyarstream.v4.running'
STATUS = 'magyarstream.v4.teaching_status'; LAST = 'magyarstream.v4.lastpath'
NOWPLAYING = 'magyarstream.v5.nowplaying'
win = xbmcgui.Window(10000); monitor = xbmc.Monitor()


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('%s service: %s' % (ID, msg), level)


def teaching_step():
    raw = win.getProperty(PENDING)
    if not raw:
        return
    try:
        request = json.loads(raw)
        if time.time() > request['expires']:
            win.clearProperty(PENDING); win.clearProperty(CANDIDATE); win.clearProperty(STATUS)
            return
        tpl = request['kind'] in TEMPLATE_KINDS
        path = xbmc.getInfoLabel('Container.FolderPath')
        if tpl and path.startswith('plugin://' + request['aid'] + '/') and path.rstrip('/') != 'plugin://' + request['aid'] and not win.getProperty(CANDIDATE):
            win.setProperty(LAST, path[:1000])
        if tpl and path:
            status = teaching_status(path, request['aid'], request['term'])
            if status != 'outside' and path.rstrip('/') != 'plugin://' + request['aid'] and not win.getProperty(CANDIDATE):
                if not safe_route(request['aid'], path): status = 'restricted'
                previous = win.getProperty(STATUS)
                rank = {'outside': 0, 'absent': 1, 'invalid': 1, 'restricted': 2, 'embedded': 3, 'multiple': 3, 'exact': 4}
                if rank.get(status, 0) >= rank.get(previous, 0): win.setProperty(STATUS, status)
        if path and safe_route(request['aid'], path):
            p = (sample_template(path, request['aid'], request['term']) if request.get('stage') else learn(path, request['aid'], request['term'])) if tpl else path
            if p and safe_route(request['aid'], p, tpl) and path.rstrip('/') != 'plugin://' + request['aid'] and not (tpl and win.getProperty(CANDIDATE)):
                first = not win.getProperty(CANDIDATE)
                win.setProperty(CANDIDATE, p)
                if tpl:
                    win.setProperty(STATUS, 'captured')
                    if first:
                        xbmcgui.Dialog().notification('Magyar Stream', 'Minta felismerve. Térj vissza a Szolgáltatások menübe.', time=4500)
    except Exception as e:
        log('betanítási hiba – %s: %s' % (type(e).__name__, e), xbmc.LOGERROR)
        win.setProperty(STATUS, 'invalid')


class Tracker(xbmc.Player):
    """Remembers how far a title started from the collector was played."""
    def __init__(self):
        super().__init__()
        self.info = None; self.pos = 0; self.total = 0; self.seek_to = 0; self.saved = 0; self.show_info = None

    def onAVStarted(self):
        raw = win.getProperty(NOWPLAYING)
        self.info = None
        if not raw:
            return
        try:
            info = json.loads(raw)
        except ValueError:
            return
        win.clearProperty(NOWPLAYING)
        if time.time() - info.get('t', 0) > 180:   # stale: something else is playing
            return
        self.info = info; self.pos = 0; self.total = 0; self.saved = time.time()
        self.seek_to = info.get('resume', 0) if info.get('source') != 'local' else 0
        # the source add-on's own item often has no plot: show the TMDb data instead
        self.show_info = info.get('row') if info.get('source') != 'local' and info.get('row') else None

    def _finish(self, ended):
        if self.info:
            info = self.info
            near_end = ended or (self.total and self.pos / float(self.total) >= 0.95)
            try:
                import core, watch
                if core.setting_bool('track', True):
                    watch.record(core.PROFILE, info, self.pos, self.total, ended=ended)
                if near_end and core.setting_bool('next_episode', True):
                    offer_next_episode(info)
            except Exception as e:
                log('lejátszás mentése nem sikerült: %s' % e, xbmc.LOGWARNING)
        self.info = None

    def update_info(self, row):
        if not hasattr(self, 'updateInfoTag'):      # Kodi 19: not possible during playback
            return
        try:
            from listitem import set_info
            m = row.get('tmdb') or {}
            li = xbmcgui.ListItem(label=m.get('title') or row.get('title', ''))
            try: li.setPath(self.getPlayingFile())
            except Exception: pass
            set_info(li, row)
            self.updateInfoTag(li)
        except Exception as e:
            log('lejátszási adatok frissítése nem sikerült: %s' % e, xbmc.LOGWARNING)

    def onPlayBackEnded(self): self._finish(True)
    def onPlayBackStopped(self): self._finish(False)

    def onPlayBackError(self):
        self.info = None
        try:
            import playback
            playback.try_next('lejátszási hiba')
        except Exception as e:
            log('következő forrás indítása nem sikerült: %s' % e, xbmc.LOGWARNING)

    def check_start(self):
        """A launched source that never started: try the next one."""
        try:
            import playback
            info = playback.pending()
            if info and info.get('fallback') and not self.isPlaying() and time.time() - info.get('t', 0) > playback.FALLBACK_WAIT:
                playback.try_next('nem indult el')
        except Exception as e:
            log('forrásváltás hiba: %s' % e, xbmc.LOGWARNING)

    def tick(self):
        if not self.info or not self.isPlayingVideo():
            return
        if self.show_info:
            row, self.show_info = self.show_info, None
            self.update_info(row)
        try:
            if self.seek_to:
                if self.getTotalTime() > self.seek_to:
                    self.seekTime(float(self.seek_to))
                self.seek_to = 0
            self.pos = self.getTime(); self.total = self.getTotalTime()
        except Exception:
            return
        if time.time() - self.saved > 60:     # survive a crash or power cut
            self.saved = time.time()
            try:
                import core, watch
                if core.setting_bool('track', True):
                    watch.record(core.PROFILE, self.info, self.pos, self.total)
            except Exception:
                pass


def offer_next_episode(info):
    """After an episode: offer the next one (own thread, the dialog closes itself)."""
    row = info.get('row') or {}
    m = row.get('tmdb') or {}
    s, e = info.get('season'), info.get('episode')
    if info.get('kind') != 'episode' or m.get('type') != 'tv' or not m.get('id') or not isinstance(s, int) or not isinstance(e, int) or s < 0 or e < 0:
        return

    def ask():
        if monitor.waitForAbort(1.5):
            return
        try:
            yes = xbmcgui.Dialog().yesno('Következő rész', '%s – S%02dE%02d\nLejátsszam? (20 mp múlva magától bezárul)' % (m.get('title', ''), s, e + 1),
                                         nolabel='Nem', yeslabel='Lejátszás', autoclose=20000)
        except TypeError:
            yes = xbmcgui.Dialog().yesno('Következő rész', '%s – S%02dE%02d – lejátsszam?' % (m.get('title', ''), s, e + 1))
        if yes:
            xbmc.executebuiltin('RunPlugin(plugin://%s/?action=episode_play&id=%s&s=%d&e=%d&next=1)' % (ID, m['id'], s, e + 1))
    threading.Thread(target=ask, daemon=True).start()


def background_refresh(player):
    """Prefetch latest lists and look for new episodes of followed series."""
    import core, watch
    if not core.setting_bool('bg_enabled', True):
        return
    if player.isPlaying():
        return 'later'
    busy = win.getProperty(core.BUSY)
    if busy and time.time() - float(busy) < 600:
        log('háttérfrissítés elhalasztva: a gyűjtő éppen keres')
        return 'later'
    win.setProperty(core.BG, '%d' % time.time())
    log('háttérfrissítés indul')
    try:
        rows, _, _, _ = core.cached_collect('shows', force=True)
        fresh = watch.check_new(core.PROFILE, rows)
        if monitor.abortRequested() or player.isPlaying() or win.getProperty(core.BUSY):
            return
        core.cached_collect('movies', force=True)
        if fresh and core.setting_bool('notify', True):
            names = sorted({f.get('showtitle') or f.get('title', '') for f in fresh})
            xbmcgui.Dialog().notification('Új epizód', ', '.join(names)[:120], time=8000)
        log('háttérfrissítés kész, %d új epizód' % len(fresh))
    except Exception as e:
        log('háttérfrissítés hiba: %s' % e, xbmc.LOGWARNING)
    finally:
        win.clearProperty(core.BG)


def main():
    win.setProperty(RUNNING, '1')
    player = Tracker()
    next_refresh = time.time() + 90          # let Kodi finish starting first
    worker = None
    try:
        while not monitor.abortRequested():
            teaching_step()
            player.tick()
            player.check_start()
            if time.time() >= next_refresh and not win.getProperty(PENDING):
                try:
                    import core
                    hours = core.setting_int('bg_hours', 6)
                except Exception:
                    hours = 6
                busy = win.getProperty('magyarstream.v5.busy')
                if player.isPlaying() or (busy and time.time() - float(busy) < 600):
                    next_refresh = time.time() + 900       # not while watching or searching; try again later
                elif not (worker and worker.is_alive()):
                    # own thread, so teaching and playback tracking keep running
                    worker = threading.Thread(target=background_refresh, args=(player,), daemon=True)
                    worker.start()
                    next_refresh = time.time() + max(1, hours) * 3600
            if monitor.waitForAbort(.5):
                break
    finally:
        for k in (RUNNING, PENDING, CANDIDATE, STATUS, LAST):
            win.clearProperty(k)


if __name__ == '__main__':
    main()
