# -*- coding: utf-8 -*-
"""Nem létező („halandzsa”) szavak keresése a kész magyar feliratban, keret nélkül, a dobozon.
A szótárt a script.module.magyarszotar adja; ha nincs meg, az ellenőrzés egyszerűen kimarad."""
import re

WORD = re.compile(r'[^\W\d_]+(?:[-–\'’][^\W\d_]+)*')
VOWEL = re.compile('[aáeéiíoóöőuúüű]')
# beszélt nyelvi alakok és indulatszavak, amelyeket a helyesírási szótár nem ismer
COMMON = set('nemtom asszem aszem szal szval szivi köcce köszcsi hüm ühüm aham juhé juhú húha hujuj ejha '
             'izé pszt sss brr hopp hoppá ajjaj jajaj jézusom úristen uramisten naná dehogyis '
             'légyszi figyu baszki holdat légkondit kitudódik '
             'vki vmi vhol kábé stb okés okesz ciao signora signore signorina signor'.split())
SAME_MAX = 3          # ennél több kiírásban szereplő ismeretlen szó inkább név vagy szakszó


def _words(text):
    """(szó, mondat elején áll-e) párok, címkék nélkül."""
    t = re.sub(r'<[^>]+>|\{[^}]*\}', ' ', text)
    for m in WORD.finditer(t):
        head = t[:m.start()].rstrip(' \n„"»«-–—(\'')
        yield m.group(), not head or head[-1] in '.!?…:♪#'


class Checker(object):
    def __init__(self, src_texts, glossary='', exists=None):
        if exists is None:
            import magyarszotar
            exists = magyarszotar.Szotar().letezik
        self.exists, self.cache = exists, {}
        # nevek: az eredetiben nagybetűs szavak; a szószedet szavai kisbetűsen is rendben vannak
        self.names = set(w.lower() for t in src_texts for w in re.findall(r'[^\W\d_]+', re.sub(r'<[^>]+>', ' ', t))
                         if w[0].isupper())
        self.own = set(w.lower() for w in re.findall(r'[^\W\d_]+', glossary or ''))

    @staticmethod
    def _known(w, words):
        """A szó szerepel a listában, esetleg magyar raggal (Colemannel, Montalbanóék, Roccónak)."""
        if w in words:
            return True
        flat = w.replace('á', 'a').replace('é', 'e').replace('ó', 'o')      # a tővégi magánhangzó megnyúlhat
        return any(w[:n] in words or flat[:n] in words for n in range(max(4, len(w) - 6), len(w)))

    def _bad(self, word, first):
        w = word.lower()
        if len(w) < 4 or w in COMMON or re.search(r'(.)\1\1', w) or not VOWEL.search(w):
            return False
        if word[0].isupper() and not first:                 # mondat közben nagybetűs: név
            return False
        if word.isupper():
            return False
        if self.exists(word) or self.exists(w):
            return False
        if w.startswith('ellenőrz') and self.exists(w.replace('őrz', 'őriz', 1)):     # a szótárolvasó hézaga
            return False
        if self._known(w, self.own) or (word[0].isupper() and self._known(w, self.names)):
            return False
        return True

    def bad(self, word, first=False):
        parts = re.split(r'[-–\'’]', word)
        if len(parts) > 1:                                   # „n-nem”, „DNS-t”, „tévé-rádió”: a részek számítanak
            return any(self.bad(p, first and k == 0) for k, p in enumerate(parts) if len(p) >= 5)
        k = (word, first)
        if k not in self.cache:
            try:
                self.cache[k] = self._bad(word, first)
            except Exception:                                # a szótár hibája sosem jelenthet gyanút
                self.cache[k] = False
        return self.cache[k]

    def line(self, text):
        return [w for w, first in _words(text) if self.bad(w, first)]

    def scan(self, hu, only=None):
        """{sorszám: [gyanús szavak]}. A sokszor ismétlődő szót (név, szakszó) nem jelzi."""
        found = {}
        for i, t in enumerate(hu):
            if only is None or i in only:
                w = self.line(t)
                if w:
                    found[i] = w
        count = {}
        for ws in found.values():
            for w in set(x.lower() for x in ws):
                count[w] = count.get(w, 0) + 1
        out = {}
        for i, ws in found.items():
            ws = [w for w in ws if count[w.lower()] <= SAME_MAX]
            if ws:
                out[i] = ws
        return out
