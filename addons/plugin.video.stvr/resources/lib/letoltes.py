# -*- coding: utf-8 -*-
"""STVR-adás letöltése: a HLS-darabokat sorban letölti és egy fájlba fűzi (ffmpeg nélkül),
a szlovák feliratot .srt-ként mellé menti, és ha már van magyar fordítás, azt is."""
import os
import re
import time
import urllib.parse
import urllib.request

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = 'plugin.video.stvr'
STOP_PROP = 'stvr.download.stop'
BUSY_PROP = 'stvr.download.busy'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
REFERER = 'https://www.stvr.sk/'


class Stop(Exception):
    pass


def log(msg, level=xbmc.LOGINFO):
    xbmc.log('[%s] letöltés: %s' % (ADDON_ID, msg), level)


def fetch(url, timeout=30, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': REFERER})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
            time.sleep(1 + 2 * i)
    raise last


def _attrs(line):
    return dict((k, v.strip('"')) for k, v in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line))


def pick_variant(master, url, quality):
    """A master-lista változatai közül: quality 0 = legjobb, 1 = közepes, 2 = legkisebb."""
    lines = master.splitlines()
    variants = []
    for i, l in enumerate(lines):
        if l.startswith('#EXT-X-STREAM-INF'):
            a = _attrs(l)
            for nxt in lines[i + 1:]:
                if nxt and not nxt.startswith('#'):
                    variants.append((int(a.get('BANDWIDTH', '0') or 0), a, urllib.parse.urljoin(url, nxt.strip())))
                    break
    if not variants:
        return url, None
    variants.sort(key=lambda v: v[0], reverse=True)
    idx = {0: 0, 1: len(variants) // 2, 2: len(variants) - 1}.get(quality, 0)
    bw, a, vurl = variants[idx]
    audio = None
    if a.get('AUDIO'):                                  # külön hangsáv (ritka): azt is le kell tölteni
        for l in lines:
            if l.startswith('#EXT-X-MEDIA') and 'TYPE=AUDIO' in l:
                m = _attrs(l)
                if m.get('GROUP-ID') == a['AUDIO'] and m.get('URI'):
                    audio = urllib.parse.urljoin(url, m['URI'])
                    if m.get('DEFAULT') == 'YES':
                        break
    log('változat: %d bit/s, %s' % (bw, a.get('RESOLUTION', '?')))
    return vurl, audio


def segments(media_url):
    text = fetch(media_url).decode('utf-8', 'replace')
    if '#EXT-X-STREAM-INF' in text:                      # még egy szint
        media_url, _ = pick_variant(text, media_url, 0)
        text = fetch(media_url).decode('utf-8', 'replace')
    init, segs = None, []
    for l in text.splitlines():
        l = l.strip()
        if l.startswith('#EXT-X-KEY'):
            if _attrs(l).get('METHOD', 'NONE') != 'NONE':
                raise RuntimeError('ez az adás titkosított, nem tölthető le')
        elif l.startswith('#EXT-X-MAP'):
            init = urllib.parse.urljoin(media_url, _attrs(l).get('URI', ''))
        elif l and not l.startswith('#'):
            segs.append(urllib.parse.urljoin(media_url, l))
    if not segs:
        raise RuntimeError('üres lejátszási lista')
    return init, segs


def vtt_to_srt(text):
    out, n = [], 0
    for block in re.split(r'\r?\n\r?\n', text.replace('\ufeff', '')):
        lines = [l for l in block.strip().splitlines()]
        for i, l in enumerate(lines):
            if '-->' in l:
                times = re.sub(r'(\d\d:\d\d)\.(\d{3})', r'\1,\2',
                               re.sub(r'(?<![\d:])(\d\d:\d\d\.\d{3})', r'00:\1', l.split(' line')[0].split(' align')[0]))
                times = re.sub(r'\s+(position|size|line|align):\S+', '', times).strip()
                body = '\n'.join(re.sub(r'<[^>]+>', '', x) for x in lines[i + 1:]).strip()
                if body:
                    n += 1
                    out.append('%d\n%s\n%s\n' % (n, times, body))
                break
    return '\n'.join(out)


def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|]', '', s or '').strip().rstrip('.')
    return re.sub(r'\s+', ' ', s)[:120] or 'STVR'


def write_file(path, data):
    f = xbmcvfs.File(path, 'w')
    try:
        ok = f.write(bytearray(data))
    finally:
        f.close()
    return ok


def hungarian_translation(title_key):
    """A Magyar felirat szolgáltatás korábbi fordítása (Felirat/Filmek/<cím> <dátum>.gepi.srt), ha van."""
    want = safe_name(title_key).lower()
    roots = []
    for base in ('/storage/', '/mnt/media_rw/', '/media/'):
        if os.path.isdir(base):
            try:
                roots += [os.path.join(base, d) for d in os.listdir(base)]
            except Exception:
                pass
    roots.append(xbmcvfs.translatePath('special://profile/addon_data/service.magyarfelirat'))
    for r in roots:
        for felirat in ('Felirat', 'felirat', 'Feliratok'):
            d = os.path.join(r, felirat, 'Filmek')
            if not os.path.isdir(d):
                continue
            for f in os.listdir(d):
                stem = re.sub(r'(\.gepi)?\.(srt|vtt)$', '', f, flags=re.I).lower()
                if stem == want or stem == want[:80].rstrip():
                    return os.path.join(d, f)
    return None


def choose_folder(addon):
    folder = addon.getSetting('download_folder')
    if folder and xbmcvfs.exists(folder):
        return folder
    folder = xbmcgui.Dialog().browse(3, 'Hova mentsem a letöltött adásokat? (pl. a pendrive)', 'files')
    if folder:
        addon.setSetting('download_folder', folder)
    return folder


def download(clip, name, sub, day, vid):
    win = xbmcgui.Window(10000)
    if win.getProperty(BUSY_PROP):
        xbmcgui.Dialog().notification('STVR', 'Már fut egy letöltés – várd meg, vagy állítsd le', ADDON_ICON(), 5000)
        return
    addon = xbmcaddon.Addon(ADDON_ID)
    src = ((clip.get('sources') or [{}])[0]).get('src')
    if not src:
        raise RuntimeError('ehhez a részhez nincs letölthető forrás (lehet, hogy csak Szlovákiából érhető el)')
    folder = choose_folder(addon)
    if not folder:
        return
    title = name + (' – ' + sub if sub else '')
    stem = safe_name('%s %s' % (title, day.replace('-', '.')))
    sep = '' if folder.endswith(('/', '\\')) else '/'
    try:
        quality = int(addon.getSetting('download_quality') or 0)
    except ValueError:
        quality = 0

    win.setProperty(BUSY_PROP, stem)
    win.clearProperty(STOP_PROP)
    bg = xbmcgui.DialogProgressBG()
    bg.create('STVR letöltés', stem)
    done_path = None
    try:
        master = fetch(src).decode('utf-8', 'replace')
        vurl, audio = pick_variant(master, src, quality)
        init, segs = segments(vurl)
        ext = '.mp4' if init else '.ts'
        path = folder + sep + stem + ext
        tmp = path + '.resz'
        out = xbmcvfs.File(tmp, 'w')
        total_bytes, t0 = 0, time.time()
        try:
            if init:
                out.write(bytearray(fetch(init)))
            for i, s in enumerate(segs):
                if win.getProperty(STOP_PROP) or xbmc.Monitor().abortRequested():
                    raise Stop()
                data = fetch(s)
                if not out.write(bytearray(data)):
                    raise RuntimeError('nem tudok írni ide: %s' % folder)
                total_bytes += len(data)
                if i % 3 == 0 or i == len(segs) - 1:
                    mb = total_bytes / 1048576.0
                    speed = mb / max(1, time.time() - t0)
                    bg.update(int(100 * (i + 1) / len(segs)), 'STVR letöltés – %d%%' % (100 * (i + 1) // len(segs)),
                              '%s  (%.0f MB, %.1f MB/s)' % (stem, mb, speed))
        finally:
            out.close()
        if xbmcvfs.exists(path):
            xbmcvfs.delete(path)
        if not xbmcvfs.rename(tmp, path):
            xbmcvfs.copy(tmp, path)
            xbmcvfs.delete(tmp)
        done_path = path
        if audio:
            a_init, a_segs = segments(audio)
            apath = folder + sep + stem + '.hang' + ('.mp4' if a_init else '.ts')
            af = xbmcvfs.File(apath, 'w')
            try:
                if a_init:
                    af.write(bytearray(fetch(a_init)))
                for s in a_segs:
                    if win.getProperty(STOP_PROP):
                        raise Stop()
                    af.write(bytearray(fetch(s)))
            finally:
                af.close()
        # feliratok a videó mellé, azonos néven (a Kodi magától felkínálja őket)
        for t in ((clip.get('subtitles') or {}).get('tracks')) or []:
            if not t.get('src'):
                continue
            lang = (t.get('lang') or 'sk').lower()
            try:
                text = fetch(urllib.parse.urljoin(REFERER, t['src'])).decode('utf-8', 'replace')
                if 'WEBVTT' in text[:20]:
                    write_file(folder + sep + stem + '.%s.srt' % lang, vtt_to_srt(text).encode('utf-8'))
            except Exception as e:
                log('felirat: %r' % e, xbmc.LOGWARNING)
        hu = hungarian_translation('%s %s' % (title, day.replace('-', '.')))
        if hu:
            with open(hu, 'rb') as fh:
                write_file(folder + sep + stem + '.hu.srt', fh.read())
        bg.close()
        xbmcgui.Dialog().notification('STVR', 'Letöltve: %s (%.0f MB)' % (stem, total_bytes / 1048576.0),
                                      ADDON_ICON(), 8000)
        log('kész: %s' % done_path)
    except Stop:
        bg.close()
        for p in (folder + sep + stem + '.ts.resz', folder + sep + stem + '.mp4.resz'):
            if xbmcvfs.exists(p):
                xbmcvfs.delete(p)
        xbmcgui.Dialog().notification('STVR', 'Letöltés leállítva', ADDON_ICON(), 4000)
    except Exception:
        bg.close()
        raise
    finally:
        win.clearProperty(BUSY_PROP)
        win.clearProperty(STOP_PROP)


def ADDON_ICON():
    return xbmcaddon.Addon(ADDON_ID).getAddonInfo('icon')


def stop():
    win = xbmcgui.Window(10000)
    if win.getProperty(BUSY_PROP):
        win.setProperty(STOP_PROP, '1')
    else:
        xbmcgui.Dialog().notification('STVR', 'Most nem fut letöltés', ADDON_ICON(), 3000)
