"""Build static/fonts/LMSLetter*.ttf.

Usage: python scripts/build_letter_fonts.py <dir with Noto TTFs> static/fonts
Needs fonttools. Sources: notofonts.github.io fonts/NotoSans, NotoSerif,
NotoSansEthiopic, NotoSerifEthiopic (hinted/ttf).

Merge Noto Latin + Noto Ethiopic into one font per style, for PDF and editor."""
import sys
from fontTools import subset
from fontTools.merge import Merger
from fontTools.ttLib import TTFont

src, out = sys.argv[1], sys.argv[2]
LATIN = [*range(0x20, 0x250), *range(0x2000, 0x2070), *range(0x20A0, 0x20C1),
         *range(0x2100, 0x2150), *range(0x2190, 0x219A), 0x25CF, 0x25CB, 0x25A0, 0x2713, 0x00A0]
ETH = [*range(0x1200, 0x13A0), *range(0x2D80, 0x2DE0), *range(0xAB00, 0xAB30), *range(0x1E7E0, 0x1E800)]

def sub(path, cps, dest):
    f = TTFont(path)
    o = subset.Options(); o.hinting = False; o.layout_features = ['kern', 'liga']
    o.name_IDs = ['*']; o.notdef_outline = True; o.glyph_names = False
    s = subset.Subsetter(o); s.populate(unicodes=cps); s.subset(f)
    for t in ('vhea', 'vmtx', 'DSIG'):
        if t in f:
            del f[t]
    f.save(dest)

FAMS = {'Sans': ('NotoSans', 'NotoSansEthiopic'), 'Serif': ('NotoSerif', 'NotoSerifEthiopic')}
for fam, (lat, eth) in FAMS.items():
    for style in ['Regular', 'Bold', 'Italic', 'BoldItalic']:
        ethstyle = 'Bold' if 'Bold' in style else 'Regular'
        a = f'/tmp/fsub-{fam}-{style}-lat.ttf'; b = f'/tmp/fsub-{fam}-{style}-eth.ttf'
        sub(f'{src}/{lat}-{style}.ttf', LATIN, a)
        sub(f'{src}/{eth}-{ethstyle}.ttf', ETH, b)
        m = Merger().merge([a, b])
        name = f'LMS Letter {fam}'
        for rec in m['name'].names:
            if rec.nameID in (1, 16):
                rec.string = name
            elif rec.nameID == 4:
                rec.string = f'{name} {style}'
            elif rec.nameID == 6:
                rec.string = f'LMSLetter{fam}-{style}'
            elif rec.nameID == 3:
                rec.string = f'LMSLetter{fam}-{style};merged'
        dest = f'{out}/LMSLetter{fam}-{style}.ttf'
        m.save(dest)
        print(dest)
