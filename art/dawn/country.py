# The quiet ground: low swells of dark country one behind another, a little mist between them. country.py [wide] [tall]: work/raw-*.pkl -> work/world-*.pkl
import pickle, sys
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter
from air import sm, INK
from where import WORK


def rough(n, px, seed):
    """One line of ground: big swells with scrub on them; -1..1, px = width of the largest swell in pixels."""
    from scipy.ndimage import gaussian_filter1d
    r = np.random.default_rng(seed); o = 0
    for k, a in ((1, 1.), (.42, .5), (.15, .22), (.05, .12), (.018, .10), (.007, .085)):
        x = gaussian_filter1d(r.normal(0, 1, n + 4000), max(px * k, .6))[2000:2000 + n]; o = o + a * x / x.std()
    return o / 1.6


def scrub(H, W, q, seed):
    """Low growth seen across the ground: flat clumps, finer towards the skyline."""
    r = np.random.default_rng(seed); o = 0
    for sy, sx, k in ((.5, 2.2, 1.), (1.1, 6, .9), (2.6, 18, .8)):
        x = gaussian_filter(r.normal(0, 1, (H, W)), (sy * q, sx * q)); o = o + k * x / x.std()
    return o / 1.6


def country(img, hz, on, warm, tint, q, seed):
    """hz: skyline per column (px), on: where there is land at all, q: px per page pixel."""
    H, W = img.shape[:2]; y = np.arange(H)[:, None] + .5; t0 = int(hz.min() - 20 * q); warm = warm[:, :, :]
    out = img[t0:].copy(); y = y[t0:]; bush = scrub(H - t0, W, q, seed + 50)[..., None]
    drift = np.dstack([gaussian_filter(np.random.default_rng(seed + 70 + k).normal(0, 1, (H - t0, W)), (7 * q, 110 * q)) for k in range(3)]); drift /= drift.std((0, 1))
    cool, hot = np.array([52, 52, 72.]), np.array([128, 78, 66.])
    for i, (off, amp, px, haze) in enumerate(((-2.6, 2.6, 130, 1.), (6, 4., 170, .72), (14, 5., 230, .47), (27, 7., 300, .29), (47, 9., 380, .15), (76, 10., 460, .05))):
        top = (hz + (off - amp * (.75 * rough(W, px * q, seed + i) + .4) * on) * q)[None]
        d = y - top; a = sm(-.6 * q, .6 * q, d) * on[None]
        far = cool + (hot - cool) * warm
        c = INK + (far - INK) * haze * (1 + bush * .13)
        c = c + np.exp(-np.maximum(d, 0) / (1.6 * q))[..., None] * np.array([84, 48, 30.]) * warm * haze ** .7 * .55
        out = out + (c - out) * a[..., None]
        band = 5 + 5.5 * i
        fog = np.exp(-((d - band * 1.5 * q) / (band * q)) ** 2) * np.clip(.42 + .30 * drift[:, :, i % 3], 0, 1) * on[None] * a
        out = out + (tint * (.92 - .07 * i) - out) * (fog * (.42 - .055 * i))[..., None]
    img = img.copy(); img[t0:] = out; img[-4:] = img[-5]
    return img


if __name__ == '__main__':
    for name in sys.argv[1:] or ('wide', 'tall'):
        w = pickle.load(open(WORK / f'raw-{name}.pkl', 'rb')); H, W = w['img'].shape[:2]
        on = w['on'] if name == 'tall' else sm(.02, .50, (np.arange(W) + .5) / W) ** .8      # the land comes out of the night slowly
        w['img'] = country(w['img'], w['edge'] * H, on, w['warm'], w['tint'], W / (390 if name == 'tall' else 1440), 11)
        pickle.dump(w, open(WORK / f'world-{name}.pkl', 'wb'))
        i = w['img'] + w['plume']; i = i + (w['tint'] - i) * w['mist'][..., None] * .8
        Image.fromarray(np.clip(i, 0, 255).astype(np.uint8)).save(WORK / f'world-{name}.png'); print(name, i.shape)
