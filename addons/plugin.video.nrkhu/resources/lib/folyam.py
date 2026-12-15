# -*- coding: utf-8 -*-
"""Helyi „folyamatos adás” az NRK HLS-darabjaiból.

A Kodi egyes dobozokon minden HLS-darabhatáron eldobja az előtöltött puffert, ezért az NRK 4,8 mp-es
darabjainál pár másodpercenként megáll. Itt a doboz saját címén (127.0.0.1) egy kis szerver fut: a
darabokat egy nyitott kapcsolaton, néhánnyal előre letölti, és egyetlen folyamatos MPEG-TS adásként
adja tovább a Kodinak. Csak memóriában tart néhány darabot, lemezre semmit sem ír.
Csak az NRK TV kiegészítő használja.
"""
import queue
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 52186
AHEAD = 8                       # ennyi darabot tart előre (kb. 40 mp)
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'


def proxy_url(media_url):
    return 'http://127.0.0.1:%d/nrk.ts?u=%s' % (PORT, urllib.parse.quote(media_url, safe=''))


def _segments(session, url):
    """A darabok címei; ha mesterlistát kapunk, a legelső (alap) változat listáját olvassuk."""
    text = session.get(url, timeout=20).text
    lines = [l.strip() for l in text.splitlines()]
    if any(l.startswith('#EXT-X-STREAM-INF') for l in lines):
        for i, l in enumerate(lines):
            if l.startswith('#EXT-X-STREAM-INF'):
                nxt = next((x for x in lines[i + 1:] if x and not x.startswith('#')), '')
                if nxt:
                    return _segments(session, urllib.parse.urljoin(url, nxt))
        return []
    return [urllib.parse.urljoin(url, l) for l in lines if l and not l.startswith('#')]


def fix_cc(data, cc):
    """Az NRK minden darabja 0-ról kezdi a TS-csomagok folytonossági számlálóját; összefűzve ez a Kodinak
    sérült adásnak látszik (megakad, a kép megáll). Itt PID-enként folytatólagosra írjuk át."""
    b = bytearray(data)
    n = len(b) - len(b) % 188
    for o in range(0, n, 188):
        if b[o] != 0x47:
            continue
        pid = ((b[o + 1] & 0x1f) << 8) | b[o + 2]
        if pid == 0x1fff:
            continue
        x = b[o + 3]
        if x & 0x10:                                  # van hasznos teher -> lép a számláló
            c = (cc.get(pid, -1) + 1) & 15
            cc[pid] = c
            b[o + 3] = (x & 0xf0) | c
        elif pid in cc:
            b[o + 3] = (x & 0xf0) | cc[pid]
    return bytes(b[:n])


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'
    log_fn = None

    def log_message(self, *a):
        pass

    def _log(self, msg):
        if Handler.log_fn:
            Handler.log_fn(msg)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header('Content-Type', 'video/mp2t')
        self.end_headers()

    def do_GET(self):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
        src = q.get('u')
        if not src:
            self.send_error(404)
            return
        import requests
        sess = requests.Session()                      # egy nyitott kapcsolat az összes darabhoz
        sess.headers['User-Agent'] = UA
        try:
            segs = _segments(sess, src)
        except Exception as e:
            self._log('lista hiba: %r' % e)
            self.send_error(502)
            return
        if not segs:
            self.send_error(404)
            return
        self._log('folyamatos adás: %d darab' % len(segs))
        buf = queue.Queue(maxsize=AHEAD)
        stop = threading.Event()

        def worker():
            cc = {}
            for u in segs:
                if stop.is_set():
                    return
                data = None
                for attempt in range(4):
                    try:
                        r = sess.get(u, timeout=20)
                        if r.status_code == 200:
                            data = r.content
                            break
                    except Exception as e:
                        self._log('darab hiba (%d. próba): %r' % (attempt + 1, e))
                    if stop.wait(1.0):
                        return
                if data is None:
                    self._log('darab kimaradt: %s' % u)
                    continue
                data = fix_cc(data, cc)
                while not stop.is_set():
                    try:
                        buf.put(data, timeout=1)
                        break
                    except queue.Full:
                        pass
            while not stop.is_set():
                try:
                    buf.put(None, timeout=1)                 # vége
                    return
                except queue.Full:
                    pass

        t = threading.Thread(target=worker)
        t.daemon = True
        t.start()
        self.send_response(200)
        self.send_header('Content-Type', 'video/mp2t')
        self.send_header('Connection', 'close')
        self.end_headers()
        try:
            while True:
                data = buf.get()
                if data is None:
                    break
                if data:
                    self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, socket.error):
            pass                                          # a Kodi leállította a lejátszást
        finally:
            stop.set()
            try:
                sess.close()
            except Exception:
                pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(log=None):
    Handler.log_fn = log
    srv = Server(('127.0.0.1', PORT), Handler)
    th = threading.Thread(target=srv.serve_forever)
    th.daemon = True
    th.start()
    return srv
