# -*- coding: utf-8 -*-
"""Magyar helyesírási szótár: letezik('szó') -> True/False. Használat után engedd el (del), mert sok memóriát fog."""
import os

from spylls.hunspell import readers
from spylls.hunspell.algo.lookup import Lookup
from spylls.hunspell.readers.file_reader import FileReader


class Szotar(object):
    def __init__(self):
        ut = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'adat', 'hu')
        aff, ctx = readers.read_aff(FileReader(ut + '.aff'))
        dic = readers.read_dic(FileReader(ut + '.dic', encoding=ctx.encoding), aff=aff, context=ctx)
        self._keres = Lookup(aff, dic)      # javaslattevő nem kell, így kisebb és gyorsabb

    def letezik(self, szo):
        return bool(self._keres(szo))
