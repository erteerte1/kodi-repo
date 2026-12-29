# -*- coding: utf-8 -*-
"""A LibreOffice hu_HU szótárából a spylls által olvasható, kisebb változatot készít (csak fejlesztéshez kell).
Az eredetiben a jelzők egybájtosak, a szöveg UTF-8; itt minden jelző egy-egy U+4E00+bájt karakter lesz.
A nyelvtani adatokat (AM, po:, ph: …) elhagyja, mert a szó létezéséhez nem kellenek.
Használat: python3 keszit.py <hu_HU.aff és .dic mappája> <célmappa>"""
import re
import sys

FLAG1 = ('COMPOUNDFLAG COMPOUNDFORBIDFLAG COMPOUNDPERMITFLAG NOSUGGEST KEEPCASE COMPOUNDBEGIN COMPOUNDEND NEEDAFFIX '
         'ONLYINCOMPOUND COMPOUNDROOT FORBIDDENWORD SUBSTANDARD').encode().split()
KEEP = ('SET LANG COMPOUNDMIN COMPOUNDSYLLABLE COMPOUNDWORDMAX CHECKCOMPOUNDDUP CHECKCOMPOUNDTRIPLE CHECKCOMPOUNDREP '
        'CHECKCOMPOUNDCASE CHECKCOMPOUNDPATTERN BREAK ICONV REP IGNORE').encode().split()


def f(raw, keep=b''):
    return ''.join(chr(b) if b in keep else chr(0x4E00 + b) for b in raw)


def u(raw):
    return raw.decode('utf-8')


def main(src, dst):
    out = []
    for ln in open(src + '/hu_HU.aff', 'rb').read().split(b'\n'):
        v = ln.split(b'#')[0].split(b' ') if ln[:3] == b'AF ' else ln.split(b' ')
        v = [x for x in v if x]
        if not v or v[0].startswith(b'#'):
            continue
        k = v[0]
        if k in FLAG1:
            out.append('%s %s' % (u(k), f(v[1])))
        elif k == b'AF':
            raw = ln[3:].rsplit(b' #', 1)[0].rstrip(b' ')
            out.append('AF ' + (u(raw) if not any(x.startswith('AF') for x in out) else f(raw)))
        elif k == b'COMPOUNDRULE':
            first = not any(x.startswith('COMPOUNDRULE') for x in out)
            out.append('COMPOUNDRULE ' + (u(v[1]) if first else f(v[1], b'*?')))
        elif k in (b'SFX', b'PFX'):
            if len(v) == 4 and v[2] in (b'Y', b'N') and v[3].isdigit():
                out.append(' '.join([u(k), f(v[1]), u(v[2]), u(v[3])]))
            else:
                add, sep, fl = v[3].partition(b'/')
                if sep and not fl.isdigit():
                    fl = f(fl)
                elif sep:
                    fl = u(fl)
                out.append(' '.join([u(k), f(v[1]), u(v[2]), u(add) + ('/' + fl if sep else ''), u(v[4]) if len(v) > 4 else '.']))
        elif k in KEEP:
            out.append(u(b' '.join(v)))
    open(dst + '/hu.aff', 'w', encoding='utf-8', newline='\n').write('\n'.join(out) + '\n')
    words = []
    for ln in open(src + '/hu_HU.dic', 'rb').read().split(b'\n')[1:]:
        w = re.sub(r'\[[^\]]*\]', '', u(ln.split(b'\t')[0])).strip()
        if w:
            w, sep, fl = w.partition('/')
            if sep and not fl.isdigit():
                raise ValueError(ln)
            words.append(w + sep + fl)
    open(dst + '/hu.dic', 'w', encoding='utf-8', newline='\n').write('%d\n%s\n' % (len(words), '\n'.join(words)))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
