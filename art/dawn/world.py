# The one world under everything: sky, the bent edge of the planet, light behind the horizon, dark ground, thin mist.
# world.py [wide] [tall] -> work/raw-*.pkl
import pickle, sys
import numpy as np
from scipy.ndimage import gaussian_filter
import scene as S, air
from where import WORK
from air import sm, INK
from noise import fbm2
from numba import njit


@njit(cache=False, fastmath=True)
def drift(W, H, hz, seed):
    """Mist lying on the ground: flat streaks in perspective."""
    o = np.zeros((H, W))
    for j in range(H):
        s = (j + .5) / H - hz
        if s < -.05: continue
        d = .10 / (max(s, 0.0) + .030)
        for i in range(W):
            x = (i / W - .5) * d * 2.2
            q = fbm2(x * .5 + 2, d * .55, 3, seed)
            v = fbm2(x * .35 + .8 * q, d * .9 + .5 * q, 5, seed + 3) + .24
            o[j, i] = min(max(v * 1.5, 0.0), 1.0)
    return o


# The planet's edge is a true circle, so a camera can lay it exactly over another one: its top at LIMB[0], radius LIMB[1],
# both as parts of the picture's width.
LIMB = (.34, 1.02)


def world(phone, scale):
    s = S.Scene()
    s.name = 'world'
    s.orbit, s.curve = (lambda u: 1 - sm(.03, .36, u)), (lambda u: LIMB[1] * 1.6 - 1.6 * np.sqrt(LIMB[1] ** 2 - np.clip(LIMB[0] - u, 0, 1) ** 2))
    s.hz, s.sun, s.spread, s.fall = .60, .715, .30, (.70, .95)
    s.start, s.end = (.066, None), (.250, .192)
    s.ground = lambda u: 1 - sm(.16, .42, u)
    s.mist = lambda u: .55 + 0 * u
    # one faint line of hills, far away
    s.box, s.ends, s.level, s.top = (-34, 34, 7, 60), (-7.5, 9), .22, .05
    s.land = [(-6, 55, 7, 2, .1, .62, .9), (9, 57, 9, 2, -.1, .80, .9), (22, 55, 6, 2, .1, .66, .9)]
    if phone:
        s.size, s.fov, s.hz, s.fall, s.sun = (1080, 2337), 21.0, .735, (.84, .985), .64
        s.orbit = s.curve = None; s.air = .46
        s.start = None; s.ground = lambda u: 0 * u
    L = S.render(s, scale, log=lambda *_: None)
    W, H = L['sky'][0].shape[1], L['sky'][0].shape[0]
    u, v = (np.arange(W) + .5) / W, (np.arange(H) + .5) / H
    img = L['sky'][0]
    c, a = L['far']
    if s.orbit: a = a * (1 - s.orbit(u))[None]
    a = gaussian_filter(a, 1.2 * scale); img = img + (c - img) * (a * .27)[..., None] * (v < s.hz + .004)[:, None, None]
    hz = s.hz + (s.curve(u) if s.curve else 0 * u)
    below = v[:, None] - hz[None]
    warm = np.exp(-((u - s.sun) / .42) ** 2)[None, :, None]
    # ground: nearly black, a little light grazing it close to the horizon
    if phone: img = np.where((below > 0)[..., None], np.array(INK, float) + np.array([16, 14, 22.]) * np.exp(-np.maximum(below, 0) / .05)[..., None], img)
    lit = np.exp(-np.maximum(below, 0) / .035)[..., None] * (below > 0)[..., None]
    img = img + lit * (np.array([20, 24, 38.]) + np.array([62, 36, 24.]) * warm) * (1 - (s.orbit(u) if s.orbit else 0 * u))[None, :, None]
    m = gaussian_filter(drift(W, H, s.hz, 7), (.8, 3))
    band = np.exp(-np.abs(below - .012) / .020) * .85 + np.exp(-np.abs(below - .05) / .045) * .34
    mist = m * band * (1 - .75 * (s.orbit(u) if s.orbit else 0 * u))[None]
    tint = np.array([86, 88, 112.]) + (np.array([214, 142, 112.]) - np.array([86, 88, 112.])) * warm
    if phone: # the climb, bent the other way: it leaves room for the name
        a0, e0 = (.085, .515), (.40, .150)
        p = air.plume(W, H, a0, e0, np.full((1, W), s.hz)) * (1 - sm(.40, .487, v))[:, None, None]
        plume = p; mist = mist * .36
    else: plume = L['plume'][0]
    on = 1 - sm(.0, .9, s.orbit(u)) if s.orbit else np.ones(W)
    raw = dict(img=img, on=on, warm=warm, edge=hz)
    mist = mist * (.9 * (1 - on) + .06)[None]
    return dict(raw, plume=plume, mist=mist, tint=tint, hz=s.hz, sun=s.sun)


if __name__ == '__main__':
    for name, k in (('wide', dict(phone=False, scale=1.125)), ('tall', dict(phone=True, scale=1560 / 1080))):
        if len(sys.argv) > 1 and name not in sys.argv[1:]: continue
        w = world(**k); pickle.dump(w, open(WORK / f'raw-{name}.pkl', 'wb'))
        print(name, w['img'].shape)
