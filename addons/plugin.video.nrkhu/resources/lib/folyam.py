# -*- coding: utf-8 -*-
"""Helyi „folyamatos adás” az NRK HLS-darabjaiból.

A Kodi egyes dobozokon minden HLS-darabhatáron eldobja az előtöltött puffert, ezért az NRK 4,8 mp-es
darabjainál pár másodpercenként megáll. Itt a doboz saját címén (127.0.0.1) egy kis szerver fut: a
darabokat egy nyitott kapcsolaton, néhánnyal előre letölti, és egyetlen folyamatos MPEG-TS adásként
adja tovább a Kodinak. Csak memóriában tart néhány darabot, lemezre semmit sem ír.
Csak az NRK TV kiegészítő használja.
"""
import queue
import re
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 52186
AHEAD = 8                       # ennyi darabot tart előre (kb. 40 mp)
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'


def proxy_url(media_url):
    return 'http://127.0.0.1:%d/nrk.ts?u=%s' % (PORT, urllib.parse.quote(media_url, safe=''))


def hls_url(media_url):
    """Javított HLS: a lista ugyanaz, de minden darab ezen a szerveren át, összefésülve jut a Kodihoz
    (tekerhető, folytatható, a feliratok is a megszokott módon működnek)."""
    return 'http://127.0.0.1:%d/nrk.m3u8?u=%s' % (PORT, urllib.parse.quote(media_url, safe=''))


_SESS = []


def _session():
    if not _SESS:
        import requests
        sess = requests.Session()
        sess.headers['User-Agent'] = UA
        _SESS.append(sess)
    return _SESS[0]


def rewrite_playlist(text, base):
    out = []
    for line in text.splitlines():
        l = line.strip()
        if l and not l.startswith('#'):
            u = urllib.parse.urljoin(base, l)
            if '.m3u8' in l.split('?')[0]:
                l = hls_url(u)
            else:
                l = 'http://127.0.0.1:%d/seg.ts?u=%s' % (PORT, urllib.parse.quote(u, safe=''))
        elif l.startswith('#EXT-X-MAP') or l.startswith('#EXT-X-KEY'):
            l = re.sub(r'URI="([^"]+)"', lambda m: 'URI="%s"' % urllib.parse.urljoin(base, m.group(1)), l)
        out.append(l)
    return '\n'.join(out) + '\n'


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


def _pcr_packet(pid, base):
    base &= (1 << 33) - 1
    pk = bytearray(b'\xff' * 188)
    pk[0:4] = bytes([0x47, (pid >> 8) & 0x1f, pid & 0xff, 0x20])     # csak adaptációs mező
    pk[4] = 183
    pk[5] = 0x10                                                       # PCR van
    pk[6:12] = bytes([(base >> 25) & 0xff, (base >> 17) & 0xff, (base >> 9) & 0xff, (base >> 1) & 0xff,
                      ((base & 1) << 7) | 0x7e, 0])
    return bytes(pk)


def _ts(b, o):
    return (((b[o] >> 1) & 7) << 30) | (b[o + 1] << 22) | ((b[o + 2] >> 1) << 15) | (b[o + 3] << 7) | (b[o + 4] >> 1)


def interleave(data):
    """Az NRK egy darabon belül előbb a teljes 4,8 mp képet küldi, utána a teljes hangot. A Kodi sorban olvas,
    így a darab első felében elfogy a hangja („audio stream stalled”), ezért minden darabnál kiüríti a puffert
    és újraszinkronizál – ez az akadás. Itt a kép- és hangcsomagokat időbélyeg szerint összefésüljük."""
    n = len(data) - len(data) % 188
    head, units, cur = [], {}, {}
    for o in range(0, n, 188):
        if data[o] != 0x47:
            continue
        pid = ((data[o + 1] & 0x1f) << 8) | data[o + 2]
        pk = data[o:o + 188]
        afc = (data[o + 3] >> 4) & 3
        p = o + 4 + (1 + data[o + 4] if afc & 2 else 0)
        is_pes = (data[o + 1] & 0x40 and afc & 1 and p + 14 <= o + 188 and data[p] == 0 and data[p + 1] == 0
                  and data[p + 2] == 1 and data[p + 3] >= 0xbd)
        if is_pes:
            fl = data[p + 7]
            ts = _ts(data, p + 14) if fl & 0x40 else (_ts(data, p + 9) if fl & 0x80 else None)
            if ts is None:
                ts = cur[pid][0] if pid in cur else -1
            u = [ts, [pk]]
            units.setdefault(pid, []).append(u)
            cur[pid] = u
        elif pid in cur:
            cur[pid][1].append(pk)
        else:
            head.append(pk)                                # PAT, PMT és ami a darab elején jön
    if len(units) < 2:
        return data[:n]
    order = []
    for pid, lst in units.items():
        for i, u in enumerate(lst):
            order.append((u[0], pid, i, u[1]))
    order.sort(key=lambda x: (x[0], x[1], x[2]))
    return b''.join(head) + b''.join(b''.join(u[3]) for u in order)


def fix_cc(data, st):
    """Az NRK darabjainak hibái, amelyek miatt a Kodi a darabhatárokon megakad:
    - minden darab 0-ról kezdi a TS-csomagok folytonossági számlálóját -> PID-enként folytatólagosra írjuk;
    - a műsortábla megnevez egy PCR-csatornát (az adás órája), de abban egyetlen csomag sincs ->
      minden képkocka elé beszúrunk egy órajel-csomagot a kocka időbélyegéből."""
    b = bytearray(data)
    n = len(b) - len(b) % 188
    cc = st.setdefault('cc', {})
    out = []
    for o in range(0, n, 188):
        if b[o] != 0x47:
            continue
        pid = ((b[o + 1] & 0x1f) << 8) | b[o + 2]
        if pid == 0x1fff:
            continue
        x = b[o + 3]
        afc = (x >> 4) & 3
        p = o + 4 + (1 + b[o + 4] if afc & 2 else 0)
        pusi = b[o + 1] & 0x40
        if pid == st.get('pcr') and afc & 2 and b[o + 4] and b[o + 5] & 0x10:
            st['has_pcr'] = True                         # van saját órája, nem kell pótolni
        if pusi and afc & 1 and p < o + 188:
            if pid == 0 and 'pmt' not in st and p + 13 <= o + 188:
                q = p + 1 + b[p]
                st['pmt'] = ((b[q + 10] & 0x1f) << 8) | b[q + 11]
            elif pid == st.get('pmt') and 'pcr' not in st:
                q = p + 1 + b[p]
                st['pcr'] = ((b[q + 8] & 0x1f) << 8) | b[q + 9]
                il = ((b[q + 10] & 15) << 8) | b[q + 11]
                r = q + 12 + il
                sl = ((b[q + 1] & 15) << 8) | b[q + 2]
                while r + 5 <= min(q + 3 + sl - 4, o + 188):
                    if b[r] in (0x1b, 0x24, 0x02) and 'vid' not in st:
                        st['vid'] = ((b[r + 1] & 0x1f) << 8) | b[r + 2]
                    r += 5 + (((b[r + 3] & 15) << 8) | b[r + 4])
            elif (pid == st.get('vid') and not st.get('has_pcr') and st.get('pcr') not in (None, pid)
                  and b[p] == 0 and b[p + 1] == 0 and b[p + 2] == 1 and p + 19 <= o + 188):
                fl = b[p + 7]
                t = _ts(b, p + 14) if fl & 0x40 else (_ts(b, p + 9) if fl & 0x80 else None)
                if t is not None:
                    out.append(_pcr_packet(st['pcr'], max(0, t - 9000)))
        if afc & 1:
            c = (cc.get(pid, -1) + 1) & 15
            cc[pid] = c
            b[o + 3] = (x & 0xf0) | c
        elif pid in cc:
            b[o + 3] = (x & 0xf0) | cc[pid]
        out.append(bytes(b[o:o + 188]))
    return b''.join(out)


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
        self.send_header('Content-Type', 'application/vnd.apple.mpegurl' if '.m3u8' in self.path else 'video/mp2t')
        self.end_headers()

    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, socket.error):
            pass

    def _get(self, url, tries=4):
        last = None
        for attempt in range(tries):
            try:
                r = _session().get(url, timeout=20)
                if r.status_code == 200:
                    return r.content
                last = 'HTTP %s' % r.status_code
            except Exception as e:
                last = repr(e)
            self._log('letöltés hiba (%d. próba) %s: %s' % (attempt + 1, url[-60:], last))
        raise RuntimeError(last)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(parsed.query))
        src = q.get('u')
        if not src:
            self.send_error(404)
            return
        if parsed.path == '/nrk.m3u8':
            try:
                text = self._get(src).decode('utf-8', 'replace')
            except Exception:
                self.send_error(502)
                return
            self._send(rewrite_playlist(text, src).encode('utf-8'), 'application/vnd.apple.mpegurl')
            return
        if parsed.path == '/seg.ts':
            try:
                data = self._get(src)
            except Exception:
                self.send_error(502)
                return
            try:
                data = fix_cc(interleave(data), {})
            except Exception as e:
                self._log('összefésülés hiba: %r' % e)
            self._send(data, 'video/mp2t')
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
            cc = {}                                   # az összefűzés állapota (számlálók, PID-ek)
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
                data = fix_cc(interleave(data), cc)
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
