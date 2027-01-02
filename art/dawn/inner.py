# The windows in the home page's account panel.
import numpy as np
from pathlib import Path
from PIL import Image
from publish import world
from layers import Layer, plume, tail, mission, emby
import layers
from where import WORK, PLACES
W = world('wide'); w, h = W.size                       # 2560 x 1600, the skyline at .6


def save(im, stem, q, o):
    if q: im.save(f'{stem}.avif', quality=q, speed=2, subsampling='4:2:0', max_threads=2)
    im.save(f'{stem}.webp', quality=o, method=6); print(Path(stem).name, im.size, [Path(f'{stem}.{x}').stat().st_size // 1000 for x in (('avif', 'webp') if q else ('webp',))])


def window(name, box, size, parts=()):
    """A piece of the world (its middle, the skyline's height in it and how many units wide) with a layer on it. Units as in layers.py: 1440 to the world's width."""
    cx, sky, wide = box; W2, H2 = size; k = W2 / wide; u = w / 1440; tall = H2 / k; x0, y0 = cx - wide / 2, -sky * tall
    im = W.crop([round(v) for v in ((x0) * u, (y0 + 540) * u, (x0 + wide) * u, (y0 + tall + 540) * u)]).resize(size, Image.LANCZOS).convert('RGBA')
    for make in parts:
        L = Layer((x0, y0, wide, tall), k); make(L); im.alpha_composite(L.image().resize(size))
    save(im.convert('RGB'), PLACES / name, None, 76)


def places():
    window('home', (720, .70, 1400), (840, 336))
    layers.FINE = .15
    window('orbit', (286, .93, 572), (480, 320), [lambda L: trail(L)])
    window('house', (624, .56, 537), (480, 320), [lambda L: mission(L, 712, 37.5, 4), lambda L: knot(L, 712, 37.5, 4)])
    window('satellites', (925, .93, 430), (480, 320), [lambda L: tail(L, 925, -172, 1.32, [(812, 8, .9, 4), (930, 14, 1., 5), (1052, 6, .7, 3)])])
    window('screen', (944, .50, 424), (480, 320), [lambda L: emby(L, 962, 42, 0)])


def trail(L):
    p = Layer((-20, -424, 480, 504), 2); plume(p, 'wide', 1440, 540); i = p.image(); z = L.q / 2; i = i.resize((round(i.width * z), round(i.height * z)), Image.LANCZOS); a = np.asarray(i).astype(float)
    L.over(a[..., :3], a[..., 3] / 255, -20, -424)


def knot(L, x, m, drop):
    """The knot as the page hangs it, drawn once from the shared doors (work/knot.png, see knot.mjs)."""
    k = m / 37.5; i = Image.open(WORK / 'knot.png').convert('RGBA'); wide = 48.4 * k; high = 58.9 * k; i = i.resize((round(wide * L.q), round(high * L.q)), Image.LANCZOS); a = np.asarray(i).astype(float)
    L.over(a[..., :3], a[..., 3] / 255, x + .5 * k - wide / 2, drop + 1.1 * k + .47 * 68 * k - high * .34)


if __name__ == '__main__':
    places()
