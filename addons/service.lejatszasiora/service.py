# -*- coding: utf-8 -*-
"""Óra lejátszás közben: a teljes képernyős videó ablakába (12005) egy kis feliratot tesz a pontos idővel.
A vezérlő az ablak része, így nem veszi el a távirányító gombjait; másodpercenként csak egy állapotot
ellenőriz, és percenként egyszer írja át a szöveget."""
import os
import time

import xbmc
import xbmcaddon
import xbmcgui

ADDON = xbmcaddon.Addon()
KEYS = ('be', 'hely', 'meret', 'hatter_mod', 'osd')
BG = os.path.join(ADDON.getAddonInfo('path'), 'resources', 'hatter.png')
FONTS = {'0': ('font12', 150, 44), '1': ('font14', 190, 54), '2': ('font30', 250, 70)}   # betű, szélesség, magasság


def beallitasok():
    a = xbmcaddon.Addon()      # mindig friss példány, hogy a módosítás azonnal látszódjék
    return {k: a.getSetting(k) for k in KEYS}


def log(m):
    xbmc.log('[service.lejatszasiora] %s' % m, xbmc.LOGINFO)


class Ora(object):
    def __init__(self):
        self.win = None
        self.label = None
        self.bg = None
        self.shadow = None
        self.text = ''
        self.visible = None

    def remove(self):
        if self.win is not None:
            for c in (self.label, self.shadow, self.bg):
                if c is not None:
                    try:
                        self.win.removeControl(c)
                    except Exception:
                        pass
        self.win = self.label = self.shadow = self.bg = None
        self.text = ''
        self.visible = None

    def add(self, st):
        font, w, h = FONTS.get(st['meret'] or '1', FONTS['1'])
        win = xbmcgui.Window(12005)
        try:
            W, H = win.getWidth() or 1920, win.getHeight() or 1080
        except Exception:
            W, H = 1920, 1080
        m = 24
        pos = st['hely'] or '0'
        x = W - w - m if pos in ('0', '2') else m
        y = m if pos in ('0', '1') else H - h - m
        self.win = win          # már itt, hogy hiba esetén a remove() mindent levegyen
        mod = st['hatter_mod'] or '0'
        if mod == '0':
            self.bg = xbmcgui.ControlImage(x, y, w, h, BG, colorDiffuse='99000000')
            win.addControl(self.bg)
        if mod == '2':
            self.shadow = xbmcgui.ControlLabel(x + 2, y + 2, w, h, '', font=font, textColor='0xFF000000',
                                               alignment=0x00000002 | 0x00000004)
            win.addControl(self.shadow)
        self.label = xbmcgui.ControlLabel(x, y, w, h, '', font=font, textColor='0xFFFFFFFF',
                                          alignment=0x00000002 | 0x00000004)        # középre, függőlegesen is
        win.addControl(self.label)

    def show(self, on):
        if on == self.visible:
            return
        for c in (self.label, self.shadow, self.bg):
            if c is not None:
                c.setVisible(on)
        self.visible = on

    def tick(self):
        now = time.strftime('%H:%M')
        if now != self.text:
            self.label.setLabel(now)
            if self.shadow is not None:
                self.shadow.setLabel(now)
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
