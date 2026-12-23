# publish.py: work/out/*.png and the finished world -> dist/dawn, AVIF first and WebP for old browsers. Prints what a first view weighs.
import pickle
import numpy as np
from PIL import Image
from where import WORK, DAWN as OUT
Q = dict(world=(76, 82), s=(62, 66), m=(68, 72), t=(66, 72), e=(66, 70)); SIZE = dict(wide=(2560, 1600), tall=(1170, 2531)); TALL = -6
def world(shape):
    w = pickle.load(open(WORK / f'world-{shape}.pkl', 'rb')); i = w['img']; i = i + (w['tint'] - i) * w['mist'][..., None] * .8
    return Image.fromarray(np.clip(np.round(i), 0, 255).astype(np.uint8)).resize(SIZE[shape], Image.LANCZOS)
if __name__ == "__main__":
    total = {}
    for shape, tail in (('wide', ''), ('tall', '-tall')):
        for key in Q:
            im = world(shape) if key == 'world' else Image.open(WORK / 'out' / f'{shape}-{key}.png'); q, o = Q[key]; less = TALL if tail else 0
            a, w = OUT / f'{key}{tail}.avif', OUT / f'{key}{tail}.webp'
            im.save(a, quality=q + less, speed=2, subsampling='4:4:4' if key == 'world' else '4:2:0', max_threads=2); im.save(w, quality=o + less, method=6)
            for f in (a, w): total.setdefault((shape, f.suffix), []).append((key, im.size, f.stat().st_size))
    for name, key in (('near-m', 'm'), ('near-e', 'e'), ('nearwide-t', 't'), ('neartall-t', 't')):
        im = Image.open(WORK / 'out' / f'{name}.png'); q, o = Q[key]; f = f"{key}-near{'-tall' if 'tall' in name else ''}"; im.save(OUT / f'{f}.avif', quality=q - 4, speed=2, subsampling='4:2:0', max_threads=2); im.save(OUT / f'{f}.webp', quality=o - 4, method=6)
        print(f, im.size, *((OUT / f'{f}.{x}').stat().st_size // 1000 for x in ('avif', 'webp')), 'KB')
    for name, tail in (('wide-e-off', ''), ('tall-e-off', '-tall'), ('near-e-off', '-near')):
        im = Image.open(WORK / 'out' / f'{name}.png'); f = f'e-off{tail}'; im.save(OUT / f'{f}.avif', quality=60, speed=2, subsampling='4:2:0', max_threads=2); im.save(OUT / f'{f}.webp', quality=66, method=6)
        print(f, im.size, *((OUT / f'{f}.{x}').stat().st_size // 1000 for x in ('avif', 'webp')), 'KB')
    for k, v in total.items(): print(k, sum(x[2] for x in v) // 1000, 'KB', [(n, s, b // 1000) for n, s, b in v])
