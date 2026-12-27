# -*- coding: utf-8 -*-
"""Óra lejátszás közben: a teljes képernyős videó ablakába (12005) kiteszi a pontos időt.
A vezérlő az ablak része, így nem veszi el a távirányító gombjait; másodpercenként csak egy állapotot
ellenőriz, és percenként egyszer cseréli a változó számjegyet."""
import os
import time

import xbmc
import xbmcaddon
import xbmcgui

ADDON = xbmcaddon.Addon()
KEYS = ('be', 'hely', 'meret', 'hatter_mod', 'osd')
RES = os.path.join(ADDON.getAddonInfo('path'), 'resources')
BG = os.path.join(RES, 'hatter.png')
# A számok képek, nem a skin betűi: a betűkészletek neve és mérete skinenként más, a képek viszont
# mindenhol pontosan akkorák, amekkorát kérünk. Érték: egy számjegy képének magassága.
MERETEK = {'0': 28, '1': 40, '2': 60, '3': 88}


def beallitasok():
    a = xbmcaddon.Addon()      # mindig friss példány, hogy a módosítás azonnal látszódjék
    return {k: a.getSetting(k) for k in KEYS}


def log(m):
    xbmc.log('[service.lejatszasiora] %s' % m, xbmc.LOGINFO)


def kep(ch):
    return os.path.join(RES, 'szam_%s.png' % ('kp' if ch == ':' else ch))


class Ora(object):
    def __init__(self):
        self.win = None
        self.controls = []      # minden, ami a képernyőn van
        self.jegyek = []        # az öt karakter (ÓÓ:PP), mindegyikhez a kirakott képei
        self.text = ''
        self.visible = None

    def remove(self):
        for c in reversed(self.controls):
            try:
                self.win.removeControl(c)
            except Exception:
                pass
        self.__init__()

    def _kep(self, x, y, w, h, fajl, szin):
        c = xbmcgui.ControlImage(x, y, w, h, fajl, colorDiffuse=szin)
        self.win.addControl(c)
        self.controls.append(c)
        return c

    def add(self, st):
        dh = MERETEK.get(st['meret'], MERETEK['1'])
        dw, kw = dh * 3 // 4, dh * 3 // 8            # számjegy és kettőspont szélessége
        px, py = dh // 2, dh // 4                    # belső margó
        w, h = 4 * dw + kw + 2 * px, dh + 2 * py
        self.win = xbmcgui.Window(12005)
        try:
            W, H = self.win.getWidth() or 1920, self.win.getHeight() or 1080
        except Exception:
            W, H = 1920, 1080
        m = 24
        pos = st['hely'] or '0'
        x = W - w - m if pos in ('0', '2') else m
        y = m if pos in ('0', '1') else H - h - m
        mod = st['hatter_mod'] or '0'
        if mod == '0':
            self._kep(x, y, w, h, BG, '99000000')
        now = time.strftime('%H:%M')
        helyek, cx = [], x + px
        for ch in now:
            cw = kw if ch == ':' else dw
            helyek.append((cx, cw))
            cx += cw
        self.jegyek = [[] for _ in now]
        retegek = [(0, 'FFFFFFFF')]
        if mod == '2':
            retegek.insert(0, (max(2, dh // 20), 'FF000000'))       # az árnyék kerül alulra
        for eltolas, szin in retegek:
            for i, (jx, jw) in enumerate(helyek):
                self.jegyek[i].append(self._kep(jx + eltolas, y + py + eltolas, jw, dh, kep(now[i]), szin))
        self.text = now

    def show(self, on):
        if on == self.visible:
            return
        for c in self.controls:
            c.setVisible(on)
        self.visible = on

    def tick(self):
        now = time.strftime('%H:%M')
        if now == self.text:
            return
        for i, ch in enumerate(now):
            if ch != self.text[i]:              # csak a megváltozott számjegyet cseréli
                for c in self.jegyek[i]:
                    c.setImage(kep(ch))
        self.text = now


def main():
    mon = xbmc.Monitor()
    ora = Ora()
    last = None
    while not mon.abortRequested():
        try:
            st = beallitasok()
            if st != last:              # változott valami: az új beállításokkal rakja ki újra
                ora.remove()
                last = st
            want = (st['be'] != 'false'
                    and xbmc.getCondVisibility('Window.IsActive(fullscreenvideo) + Player.HasVideo'))
            if want:
                if ora.win is None:
                    ora.add(st)
                hide = st['osd'] != 'false' and xbmc.getCondVisibility(
                    'Window.IsVisible(videoosd) | Player.ShowInfo | Window.IsVisible(seekbar)')
                ora.show(not hide)
                ora.tick()
            elif ora.win is not None:
                ora.remove()
        except Exception as e:
            log('hiba: %r' % e)
            ora.remove()
        if mon.waitForAbort(1):
            break
    ora.remove()


if __name__ == '__main__':
    main()
