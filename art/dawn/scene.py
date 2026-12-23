"""Draws the home page's dawn: one sky, one horizon, one sun, cut into layers the page can move against each other.

  python scene.py                      every scene, at full quality, into dist/dawn/
  python scene.py smt --draft out/     one scene, small and fast, as PNG
  python scene.py --sea                only the sea of the Tail page, its boat and its lamp
  python scene.py --places             only the windows of the account panel and the strips on inner pages, cut from what is published

A scene is named after the platforms on it: s = STARGATE (the edge of the planet and a launch), m = Mission (mountains
in mist), t = Tail (the sea with lamps). "smt" is all three, "m" is the mountains alone. -tall is the phone version.
Needs numpy, scipy, numba and pillow; nothing here runs on the server."""
import argparse
import time
from pathlib import Path
import numpy as np
from scipy.ndimage import gaussian_filter
from PIL import Image
import air
import land
from air import INK, sm

OUT = Path(__file__).resolve().parents[2] / 'dist' / 'dawn'
RAD = np.pi / 180


class Scene:
    size, hz, sun, spread = (2560, 1600), .56, .70, .32
    fov, mid, lift = 46.0, .5, 1.7               # degrees across, column that looks straight ahead, vertical stretch
    orbit = curve = wet = start = None           # per column; start: where the climb begins
    air, level, split, seed = .60, None, 12.6, 5   # height of the air in frame heights, height of the eye in km
    top, base, fade = .33, None, .5              # top of the mist in km; rows between which the near land sinks into shadow
    fall = (.66, .93)                            # where the ground sinks into the dark the names stand on
    ground = lambda self, u: 1 - sm(.62, .80, u)   # how far the planet's night side runs on under the mountains and the sea, where a walk into STARGATE uncovers it


def ramp(a, b):
    return lambda u: sm(a, b, u)


def wide(name):
    s = Scene()
    s.name = name
    if name == 'smt':
        s.orbit = lambda u: 1 - sm(.05, .44, u)
        s.curve = lambda u: .55 * np.clip(.40 - u, 0, 1) ** 1.95
        s.start, s.end = (.070, None), (.262, .165)
        s.mist = lambda u: sm(.12, .42, u) * (1 - sm(.65, .83, u))
        s.wet = ramp(.44, .56)
        s.box, s.ends = (-13, 13, 7, 46), (-.180, .165)
        s.land = [(-.9, 25.5, 2.5, 1.9, .25, 5.6, .9), (-4.0, 36, 3.0, 2.4, -.1, 5.2, .9), (3.1, 35, 2.8, 2.2, -.25, 4.4, .9),
                  (1.55, 17.0, 1.25, 1.0, -.35, 2.0, .9), (-1.75, 15.0, 1.2, .9, .3, 1.6, .9), (.15, 10.0, 2.0, .50, .10, .43, 1.)]
        s.lamps = [(.765, 14.5, .5), (.806, 7.2, 1.0), (.858, 19., .5), (.897, 10.0, .85), (.962, 6.2, .8)]
    elif name == 's':
        s.orbit, s.sun, s.hz = lambda u: 1 - .22 * np.exp(-((u - .74) / .2) ** 2), .74, .600
        s.curve = lambda u: .40 * np.abs(u - .70) ** 2.0
        s.start, s.end = (.330, None), (.640, .150)
        s.fall = (.72, .97)
    elif name == 'm':
        s.sun, s.mist = .70, lambda u: 1 + 0 * u
        s.box, s.ends = (-24, 24, 7, 46), (-9, 9)
        s.land = [(-3.4, 25.0, 3.0, 2.0, .25, 5.8, .9), (-11, 36, 3.6, 2.6, -.1, 4.8, .9), (-2.0, 39, 3.6, 2.4, .2, 5.6, .9), (8.4, 34, 3.6, 2.4, -.25, 5.0, .9), (14.5, 38, 3.4, 2.4, .1, 4.4, .9),
                  (3.6, 18.5, 1.7, 1.1, -.35, 2.2, .9), (-7.2, 17.5, 1.7, 1.0, .3, 1.9, .9), (7.0, 15.0, 1.5, .9, .2, 1.4, .9), (-1.4, 14.2, 1.3, .8, .1, 1.2, .9),
                  (-3.0, 10.2, 1.7, .6, .10, .86, 1.), (2.3, 9.4, 1.9, .55, -.12, .62, 1.)]
    elif name == 't':
        s.sun, s.wet, s.hz = .66, lambda u: 1 + 0 * u, .54
        s.mist = lambda u: (1 - sm(.16, .50, u)) * .55
        s.box, s.ends, s.level, s.top = (-24, 24, 7, 46), (-9, -.115), .22, .10
        s.land = [(-13.6, 34, 4.2, 2.2, .1, 2.6, .9), (-8.4, 38, 3.4, 2.0, -.2, 1.9, .9), (-7.6, 22, 1.5, .9, .2, .75, .9)]
        s.lamps = [(.300, 9.0, .8), (.418, 14.0, .6), (.470, 5.6, 1.0), (.560, 22., .5), (.735, 11.5, .7), (.790, 6.8, 1.0), (.862, 17., .5), (.930, 8.2, .8)]
    elif name == 'sm':
        s.orbit, s.sun = lambda u: 1 - sm(.10, .60, u), .885
        s.curve = lambda u: .42 * np.clip(.54 - u, 0, 1) ** 1.95
        s.start, s.end = (.120, None), (.365, .160)
        s.mist = ramp(.24, .56)
        s.box, s.ends = (-16, 26, 7, 46), (-.045, 9)
        s.land = [(4.6, 25.5, 2.8, 1.9, .25, 5.8, .9), (3.0, 37, 3.0, 2.4, -.1, 4.8, .9), (9.6, 36, 3.2, 2.2, -.25, 5.0, .9), (16.2, 38, 3.0, 2.2, .1, 3.6, .9),
                  (6.6, 17.0, 1.5, 1.0, -.35, 2.0, .9), (2.0, 15.5, 1.3, .9, .3, 1.6, .9), (3.2, 10.0, 1.8, .62, .10, .80, 1.)]
    elif name == 'mt':
        s.sun, s.mist = .555, lambda u: 1 - sm(.40, .66, u)
        s.wet = ramp(.36, .47)
        s.box, s.ends = (-26, 12, 7, 46), (-9, .030)
        s.land = [(-6.0, 25.5, 2.8, 1.9, .25, 5.8, .9), (-13.6, 36, 3.4, 2.4, -.1, 5.0, .9), (-3.4, 36, 3.0, 2.2, -.25, 4.6, .9),
                  (-2.0, 17.0, 1.4, 1.0, -.35, 2.0, .9), (-6.6, 15.5, 1.5, .9, .3, 1.7, .9), (-2.6, 10.0, 1.9, .62, .10, .80, 1.)]
        s.lamps = [(.640, 14.5, .55), (.700, 7.0, 1.0), (.778, 19., .5), (.838, 10.5, .85), (.935, 6.2, .8)]
    elif name == 'st':
        s.orbit, s.sun = lambda u: 1 - sm(.10, .56, u), .69
        s.curve = lambda u: .42 * np.clip(.52 - u, 0, 1) ** 1.95
        s.start, s.end = (.120, None), (.365, .160)
        s.wet = ramp(.34, .58)
        s.lamps = [(.610, 12.5, .6), (.735, 7.2, 1.0), (.795, 17., .5), (.860, 9.6, .85), (.945, 6.0, .8)]
    return s


def tall(name):
    s = wide(name)
    s.name, s.size, s.fov, s.fall, s.level = name + '-tall', (1080, 2160), 21.0, (.80, .99), None
    s.orbit = s.curve = None
    s.fade = 2.6
    if name in ('s', 'sm', 'st', 'smt'):
        s.start, s.end = (.44, None), (.80, .070)
    if 's' in name:
        s.air = .46
    s.level, s.top = (.36, .26) if 't' in name else (.80, .33)
    if name == 'smt':
        s.hz, s.sun, s.base = .590, .80, (.575, .66)
    elif name == 'sm':
        s.hz, s.sun, s.fall, s.start, s.ground = .660, .80, (.82, .97), (.55, None), lambda u: 1 + 0 * u
    elif name == 'mt':
        s.hz, s.sun, s.base = .400, .80, (.385, .48)
    elif name == 'st':
        s.hz, s.sun, s.start = .660, .70, (.56, None)
    elif name == 's':
        s.hz, s.sun, s.fall = .700, .72, (.80, .96)
        s.orbit = lambda u: 1 - .22 * np.exp(-((u - .72) / .4) ** 2)
        s.curve = lambda u: .16 * np.abs(u - .66) ** 2.0
        s.start, s.end = (.22, None), (.74, .150)
    elif name == 'm':
        s.hz, s.sun, s.fall = .520, .78, (.74, .94)
    elif name == 't':
        s.hz, s.sun = .430, .64
    if 'm' in name:
        s.mist = lambda u: 1 + 0 * u
        s.box, s.ends = (-11, 11, 7, 46), (-9, 9)
        s.land = [(-.6, 25.0, 2.3, 1.9, .25, 5.2, .9), (-5.0, 35, 2.8, 2.4, -.1, 4.8, .9), (4.2, 36, 2.6, 2.2, -.25, 3.9, .9),
                  (2.2, 17.5, 1.1, 1.0, -.35, 1.7, .9), (-2.3, 15.6, 1.1, .9, .3, 1.5, .9), (-.7, 10.4, 1.25, .55, .12, .66, 1.)]
        if 't' not in name:
            s.fade, s.box = .8, (-11, 11, 3.4, 46)
            s.land += [(1.5, 8.7, 1.2, .34, -.1, .42, 1.), (-.45, 5.0, 1.5, .42, .06, .40, 1.)]
    if 't' in name:
        s.wet = lambda u: 1 + 0 * u
        s.lamps = [(.16, 7.6, .7), (.70, 6.0, 1.0), (.88, 9.0, .6), (.40, 4.1, 1.0), (.79, 3.3, .8)] if 'm' in name else [(.20, 10., .7), (.44, 6.0, 1.0), (.86, 14., .6), (.76, 4.6, .9), (.30, 3.6, .8), (.62, 24., .5)]
    if name == 't':
        s.box, s.ends, s.level, s.top = (-11, 11, 7, 46), (-9, -.060), .22, .08
        s.land, s.mist = [(-5.2, 30, 2.6, 2.0, .1, 1.9, .9), (-3.4, 38, 2.4, 2.0, -.2, 1.3, .9)], lambda u: (1 - sm(.20, .60, u)) * .5
    return s


def render(s, scale, log=print):
    t0 = time.time()
    W, H = int(s.size[0] * scale), int(s.size[1] * scale)
    u, v = (np.arange(W) + .5) / W, (np.arange(H) + .5) / H
    asp = W / H
    one = np.ones(W)
    orbit = s.orbit(u) if s.orbit else 0 * one
    depth = np.exp(np.log(s.air) * (1 - orbit) + np.log(.082) * orbit)
    hz = s.hz + (s.curve(u) if s.curve else 0 * u)
    row = int(round(s.hz * H))
    U, h = np.broadcast_to(u, (H, W)), hz[None, :] - v[:, None]
    layers = {}
    rng = np.random.default_rng(3)

    # ---- sky
    img = air.sky(U, h, np.broadcast_to(depth, (H, W)), np.broadcast_to(orbit, (H, W)), s.sun, s.spread)
    warm = np.exp(-((u - s.sun) / (s.spread * 1.2)) ** 2)[None, :]
    veil = air.cirrus(W, H, hz, asp, s.sun, 12, np.zeros((H, W)))
    veil *= (1 - orbit)[None, :] ** 2 * sm(.012, .07, h) * (1 - sm(.30, .50, h))
    glow = (warm * (1 - sm(.06, .34, h)))[..., None]
    under = np.array([250, 178, 140.]) * glow + np.array([96, 108, 138.]) * (1 - glow)
    img += (under - img) * (veil * .50)[..., None]
    keep = np.clip(1 - img.max(-1) / 62, 0, 1) ** 1.3 * (h > .01)
    img += air.stars(W, H, rng, 5200, keep)
    # ---- the planet's night side, and plain dark under everything that is not land or sea
    floor = np.broadcast_to(INK, (H, W, 3)).copy()
    if s.wet is None and not s.start:
        b = np.maximum(-h, 0)
        floor += (air_near(u, s) * .9 - floor) * np.exp(-b / .10)[..., None]
    if s.start and s.wet is None or orbit.max() > 0:
        cover, relief = np.zeros((H, W)), np.zeros((H, W))
        air.night_side(W, H, hz, asp, s.sun, 31, cover, relief)
        b = np.maximum(-h, 0)
        lit = np.exp(-b / .060) * .95 + np.exp(-b / .20) * .22
        near = np.exp(-((U - s.sun) / (s.spread * 1.35)) ** 2)
        tint = np.array([92, 118, 164.]) + (np.array([246, 168, 128.]) - np.array([92, 118, 164.])) * near[..., None]
        cloud = tint * (cover * (.10 + .90 * relief) * lit)[..., None]
        ground = np.array([10, 14, 24.]) + tint * (.10 * np.exp(-b / .035))[..., None]
        ground += air_near(u, s) * (np.exp(-b / .016) * (1 - orbit) * .8)[..., None]        # deeper air softens the edge
        floor += (ground * (1 - .55 * cover[..., None] * lit[..., None]) + cloud - floor) * np.maximum(sm(0, .5, orbit), s.ground(u))[None, :, None]
    edge = np.clip(-h * H + .5, 0, 1)
    img += (floor - img) * edge[..., None]
    # the lit edge itself: one thin line that follows the horizon while there is little air in front of it
    line = np.exp(-(h * H / (1.35 * scale * s.size[1] / 1600)) ** 2) * .8 + np.exp(-np.abs(h) / .0042) * .30
    img += (line * (.22 + .78 * np.exp(-((U - s.sun) / (s.spread * 1.5)) ** 2)) * sm(.12, .8, orbit))[..., None] * np.array([190, 176, 160.])
    dark = sm(*s.fall, v)[:, None, None] * .96
    sky_only = img.copy()
    img = img + (INK - img) * dark
    layers['sky'] = (img, None)
    log(f'  sky {time.time() - t0:.0f}s')

    # ---- the climb
    if s.start:
        a = (s.start[0], float(np.interp(s.start[0], u, hz)))
        layers['plume'] = air.plume(W, H, a, s.end, hz[None, :]) * sm(-.001, .004, h)[..., None], 'add'
        log(f'  plume {time.time() - t0:.0f}s')

    # ---- land and mist
    az = (u - s.mid) * s.fov * RAD
    px = s.fov * RAD / W
    step = px / s.lift
    sun_az = (s.sun - s.mid) * s.fov * RAD
    skyline = np.full(W, -1.0)
    if hasattr(s, 'land'):
        cam, wm = np.full(W, s.level or .80), s.mist(u)
        g = land.terrain(s.box, .04, s.land, s.seed, *s.ends)
        sx, sy = np.sin(.72), np.cos(.72)          # from behind on the right, turned a little so that the flanks show
        shade = land.shade_line(g, .04, sx, sy, .085)
        log(f'  land {time.time() - t0:.0f}s, highest {g.max():.2f} km')
        soft = gaussian_filter(g, 6)
        top_row = int(.18 * H)
        rows = H - top_row
        slope_top = (row - top_row) * step
        air_c = air.sky(np.broadcast_to(u, (1, W)), np.full((1, W), .030), np.full((1, W), s.air), np.zeros((1, W)), s.sun, s.spread)[0]
        for name, d0, d1 in (('far', s.split, s.box[3] - .5), ('near', s.box[2] + .5, s.split)):
            dist = land.march(g, s.box[0], s.box[2], .04, az, cam, slope_top, step, rows, d0, d1, s.seed, px)
            n, z = land.normals(g, s.box[0], s.box[2], .04, az, dist, s.seed, px)
            hit = dist > 0
            if name == 'far':
                first = np.where(hit.any(0), hit.argmax(0), rows)
                skyline = (row - top_row - first) * step
            key = np.clip((n[..., 0] * sx + n[..., 1] * sy) * .92 + n[..., 2] * .10 + .16, 0, 1.2)
            gx = np.clip(((np.sin(az)[None, :] * dist - s.box[0]) / .04).astype(int), 0, g.shape[1] - 1)
            gy = np.clip(((np.cos(az)[None, :] * dist - s.box[2]) / .04).astype(int), 0, g.shape[0] - 1)
            hollow = np.clip(.5 + (z - soft[gy, gx]) * 3.4, .12, 1.15)         # gullies see less of the sky
            key *= .20 + .80 * sm(-.05, .30, z - shade[gy, gx])
            fill = (.42 + .40 * n[..., 2] - .22 * n[..., 0]) * hollow * 1.5
            snow = sm(.50, .82, n[..., 2] + .10 * (z - 1.2)) * sm(1.00, 1.75, z)
            rock = np.array([16, 19, 31.]) * fill[..., None] + np.array([196, 118, 84.]) * (key ** 1.4 * .78)[..., None]
            white = np.array([62, 74, 108.]) * fill[..., None] + np.array([255, 188, 148.]) * (key ** 1.2 * .82)[..., None]
            c = rock + (white - rock) * (snow * .62)[..., None]
            # Distance: every ridge a step lighter and bluer, and warmer towards the sun.
            blue = np.array([96, 108, 146.]) + (air_c - np.array([96, 108, 146.])) * (.50 * warm[0])[:, None]
            f = 1 - np.exp(-np.maximum(dist - 6.5, 0) / 25.0)
            c += (blue[None] - c) * (f * .92)[..., None]
            stop = np.where(hit, dist, 0).astype(np.float64)
            a, l, hh = np.zeros((rows, W)), np.zeros((rows, W)), np.zeros((rows, W))
            air.mist(az, cam, slope_top, step, rows, stop, d0, d1, wm, shade, s.box[0], s.box[2], .04, sx, sy, 23, 1.15 if name == 'far' else .95, s.top, .010, s.fade if name == 'near' else .01, a, l, hh)
            sunny = np.array([255, 190, 146.]) * (.60 + .40 * warm[0])[:, None]
            cool = np.array([70, 80, 112.]) + (np.array([132, 104, 112.]) - np.array([70, 80, 112.])) * (.75 * warm[0])[:, None]
            m = cool[None] + (sunny[None] - cool[None]) * np.clip(l / np.maximum(1 - hh, .05), 0, 1)[..., None] ** 1.1
            m += (blue[None] * .95 - m) * hh[..., None]
            if name == 'near':
                m = m * .80
            alpha = np.where(hit, 1.0, a)
            col = np.where(hit[..., None], c + (m - c) * a[..., None], m)
            full_c, full_a = np.zeros((H, W, 3)), np.zeros((H, W))
            full_c[top_row:], full_a[top_row:] = col, alpha
            full_c = full_c + (INK - full_c) * dark
            if s.base and name == 'near':
                full_c += (INK - full_c) * (sm(*s.base, v) * .82)[:, None, None]
            layers[name] = (full_c, full_a)
            log(f'  {name} {time.time() - t0:.0f}s')

    # ---- the sea
    if s.wet is not None:
        cam = np.full(W, s.level or .20)               # the water is seen from lower down than the mountains
        out = np.zeros((H, W, 3))
        lamps = np.array([((x - s.mid) * s.fov * RAD, d, b) for x, d, b in s.lamps], float).reshape(-1, 3)
        sky_soft = gaussian_filter(sky_only, (2 * scale, 6 * scale, 0))
        air.water(W, H, row, row, az, sun_az, cam, step, px, sky_soft, skyline, 41, lamps, out, 8)
        for x, d, b in s.lamps:
            boat(out, layers['sky'][0], x * W, row + float(np.interp(x, u, cam)) * (1 / d - 1 / 50) / step, .030 / d / px, b, scale)
        out = out + (INK - out) * dark
        a = np.where(np.arange(H)[:, None] >= row, np.broadcast_to(s.wet(u), (H, W)), 0.0)
        layers['sea'] = (np.clip(out, 0, 255), a)
        log(f'  sea {time.time() - t0:.0f}s')
    return layers


def air_near(u, s):
    n = u.size
    return air.sky(u[None], np.full((1, n), .015), np.full((1, n), s.air), np.zeros((1, n)), s.sun, s.spread)[0][None]


def boat(img, sky, x, y, length, b, scale):
    """A working boat: a dark hull, a mast, and one lamp that is far brighter than anything near it."""
    H, W = img.shape[:2]
    k = length / 2
    r = int(max(70 * scale, k * 3))
    x0, x1, y0, y1 = max(int(x) - r, 0), min(int(x) + r, W), max(int(y) - r, 0), min(int(y) + r, H)
    gy, gx = np.mgrid[y0:y1, x0:x1] + .5
    dx, dy = (gx - x) / k, (gy - y) / k
    hull = np.clip((1 - np.abs(dx - .02) ** 3.2 - np.maximum(-dy - .02, 0) * 4.4) * k * .5, 0, 1) * np.clip((.10 - dy) * k, 0, 1) * np.clip((dy + .24 + .10 * np.abs(dx)) * k, 0, 1)
    cabin = np.clip((.17 - np.abs(dx + .30)) * k, 0, 1) * np.clip((dy + .48) * k, 0, 1) * np.clip((-.1 - dy) * k, 0, 1)
    mast = np.clip(.8 * scale - np.abs(gx - x - .10 * k), 0, 1) * np.clip((dy + .82) * k, 0, 1) * np.clip((-.1 - dy) * k, 0, 1)
    solid = np.clip(hull + cabin + mast, 0, 1)[..., None]
    for tgt in (img, sky):
        tgt[y0:y1, x0:x1] += (np.array([7, 9, 15.]) - tgt[y0:y1, x0:x1]) * solid
    rr = np.hypot(gx - x - .10 * k, gy - y + .62 * k) / scale
    glow = np.exp(-(rr / 2.3) ** 2) * 1.6 + np.exp(-rr / 5.5) * .50 * b + np.exp(-rr / 22) * .20 * b
    for tgt in (img, sky):
        tgt[y0:y1, x0:x1] += glow[..., None] * np.array([255, 212, 158.])


def stack(layers):
    img = layers['sky'][0].copy()
    for name in ('plume', 'sea', 'far', 'near'):
        if name in layers:
            c, a = layers[name]
            img = img + c if isinstance(a, str) else img + (c - img) * a[..., None]
    return img


def pixels(layer, rng=None):
    """One layer as 8-bit pixels. Rounding is dithered, and what is see-through takes its neighbours' colour, so no
    edge shows when the browser scales it."""
    c, a = layer
    if a is None:
        out = c
    elif isinstance(a, str):
        a = np.clip(c.max(-1), 0, 255) / 255
        out = c / np.maximum(a, 1e-4)[..., None]
    else:
        out = c
    if a is not None:
        w = np.maximum(a, 0)[..., None] ** 2 + 1e-7
        far = sum(gaussian_filter(out * w, (r, r, 0)) for r in (4, 32)) / sum(gaussian_filter(w, (r, r, 0)) for r in (4, 32))
        k = np.clip(a * 12, 0, 1)[..., None]
        out = far + (out - far) * k
        out = np.concatenate([out, (a * 255)[..., None]], -1)
    noise = (rng.random(out.shape) + rng.random(out.shape) - 1) * .5 if rng else 0
    return np.clip(np.round(out + noise), 0, 255).astype(np.uint8)


def shrink(a, size):
    """Area average down to the published size."""
    W, H = size
    k = a.shape[1] / W
    if k == 1:
        return a
    ch = [np.asarray(Image.fromarray(a[..., i].astype(np.float32)).resize((W, H), Image.LANCZOS)) for i in range(a.shape[-1])]
    return np.stack(ch, -1).astype(float)


QUALITY = {'sky': 78, 'plume': 68, 'sea': 60, 'far': 68, 'near': 66}
OLD = {'sky': 80, 'plume': 72, 'sea': 60, 'far': 68, 'near': 66}


def publish(name, layers, size):
    """dist/dawn/<scene>-<layer>.avif, and .webp for browsers that are too old for it"""
    OUT.mkdir(exist_ok=True)
    rng, total = np.random.default_rng(1), {'avif': 0, 'webp': 0}
    for layer, (c, a) in layers.items():
        if isinstance(a, np.ndarray):
            if layer == 'near' and a.mean() < .01:
                continue   # nothing stands in front of the sea
            p = shrink(np.concatenate([c * a[..., None], a[..., None]], -1), size)
            a = np.clip(p[..., 3], 0, 1)
            c = p[..., :3] / np.maximum(p[..., 3:], 1e-4)
        else:
            c = shrink(c, size)
        im = Image.fromarray(pixels((c, a), rng))
        # WebP is no good at grain: left in, it would cost the see-through layers four times the bytes. Three quarters of the size is enough here.
        plain = Image.fromarray(pixels((c, a), None if im.mode == 'RGBA' else rng)).resize((size[0] * 3 // 4, size[1] * 3 // 4), Image.LANCZOS)
        less = 12 if name.endswith('-tall') and layer == 'sea' else 0
        for kind, picture, how in (('avif', im, dict(quality=QUALITY[layer] - less, speed=1, subsampling='4:2:0', max_threads=8)),
                                   ('webp', plain, dict(quality=OLD[layer] - less, method=6))):
            f = OUT / f'{name}-{layer}.{kind}'
            picture.save(f, **how)
            total[kind] += f.stat().st_size
            print(f'  {f.name}: {f.stat().st_size / 1000:.0f} KB')
    print(f'{name}: {total["avif"] / 1000:.0f} KB, webp {total["webp"] / 1000:.0f} KB')


# The windows in the account panel: name, the layers it is made of, and the part of the picture in fractions of its width and height.
PLACES = {**{f'home-{name}': (name, ('sky', 'plume', 'sea', 'far', 'near'), (0, .13, 1, .81)) for name in ('smt', 'sm', 'mt', 'st', 's', 'm', 't')},
          'orbit': ('smt', ('sky', 'plume'), (0, .13, .46, .71)),
          'ridge': ('smt', ('sky', 'sea', 'far', 'near'), (.26, .39, .70, .73)),
          'sea': ('smt', ('sky', 'sea'), (.64, .42, 1, .72))}


def published(scene, layers, box):
    """Part of a published scene as one picture: the named layers, cut to a box in fractions of its width and height."""
    im = None
    for file in (OUT / f'{scene}-{layer}.avif' for layer in layers):
        if file.exists():
            im = Image.alpha_composite(im, Image.open(file).convert('RGBA')) if im else Image.open(file).convert('RGBA')
    W, H = im.size
    return im.convert('RGB').crop((round(box[0] * W), round(box[1] * H), round(box[2] * W), round(box[3] * H)))


def places():
    """dist/places/<name>.webp, cut from the published layers: the panel shows the very picture the home page does."""
    out = OUT.parent / 'places'
    out.mkdir(exist_ok=True)
    for name, (scene, layers, box) in PLACES.items():
        im = published(scene, layers, box)
        im.resize((800, round(800 * im.height / im.width)), Image.LANCZOS).save(out / f'{name}.webp', quality=62 if name == 'sea' else 80, method=6)
        print(f'  places/{name}.webp: {im.size} {(out / f"{name}.webp").stat().st_size / 1000:.0f} KB')


def strips():
    """dist/strips/<scene>.webp: the horizon on top of the pages inside the site, one flat picture each."""
    out = OUT.parent / 'strips'
    out.mkdir(exist_ok=True)
    for name in ('smt', 'sm', 'mt', 'st', 's', 'm', 't'):
        im = published(name, ('sky', 'plume', 'sea', 'far', 'near'), (0, .20, 1, .64) if name != 's' else (0, .24, 1, .68))
        im.save(out / f'{name}.webp', quality=74, method=6)
        print(f'  strips/{name}: {im.size} {(out / f"{name}.webp").stat().st_size / 1000:.0f} KB')


def boats():
    """dist/strips/tail.webp, boat.webp and lamp.webp: the sea of the Tail page from close to the water, one boat, and what its lamp
    adds. The page puts a boat there for every device and lights only those that are connected, so the sea itself has none."""
    s = Scene()
    s.name, s.size, s.hz, s.sun, s.fov, s.lift, s.level, s.air = 'tail', (2560, 1000), .33, .66, 34.0, 2.2, .10, .66
    s.wet, s.lamps, s.fall = lambda u: 1 + 0 * u, [], (.50, .92)
    L = render(s, 1.5)
    c = shrink(stack(L), s.size)
    keep = {'tail': (Image.fromarray(pixels((c, None), np.random.default_rng(1))), 58)}

    # One boat from the side. A unit is half its length, y = 0 is the water; the pictures below share this measure.
    unit, over = 80, 4
    X, Y = np.meshgrid(np.arange(-1.2, 1.2, 1 / unit / over) + .5 / unit / over, np.arange(-1.7, .3, 1 / unit / over) + .5 / unit / over)
    deck = -.20 - .13 * np.clip(X, 0, 2) ** 2.2 - .05 * np.clip(-X, 0, 2) ** 2
    hull = (Y > deck) & (Y < .10 - .10 * np.clip((np.abs(X) - .55) / .40, 0, 1) ** 2) & (X < .86 + .16 * np.clip(-Y / .36, 0, 1.3)) & (X > -.90 - .03 * np.clip(-Y / .3, 0, 1))
    rail = (np.abs(Y - deck + .075) < .011) & (X < .95) & (X > .12) | (np.abs(((X - .12) / .135) % 1 - .5) < .055) & (Y > deck - .075) & (Y < deck) & (X > .12) & (X < .94)
    house = (X > -.62) & (X < -.10 - .10 * np.clip((-.20 - Y) / .34, 0, 1)) & (Y > -.62) & (Y < -.15) | (X > -.68) & (X < -.12) & (np.abs(Y + .64) < .022)
    pole = (np.abs(X + .06) < .014) & (Y > -1.42) & (Y < -.18) | (np.abs(Y + .30 + .62 * (X + .06)) < .012) & (X > -.06) & (X < .62)
    glass = (X > -.54) & (X < -.26) & (Y > -.54) & (Y < -.40)
    small = lambda m: m.astype(float).reshape(m.shape[0] // over, over, m.shape[1] // over, over).mean((1, 3))
    a, g = small(hull | rail | house | pole), small(glass)
    rim = np.clip(a - np.roll(a, 1, 0), 0, 1)[..., None]
    keep['boat'] = (Image.fromarray(pixels((np.array([8, 11, 19.]) + np.array([104, 76, 66.]) * rim + np.array([20, 26, 40.]) * g[..., None], a))), 82)

    # The lamp: a point on the mast, its glow in the damp air, the window under it, and its light on the water below.
    W, H, level = 2400, 1600, np.full(2400, .10)
    px = 34.0 * RAD / 3840
    step, u = px / 2.2, (np.arange(W) + .5) / W
    sea = []
    for b in (1., 0.):
        o = np.zeros((H, W, 3))
        air.water(W, H, 100, 100, (u - .5) * W * px, 9., level, step, px, np.zeros((H, W, 3)), np.full(W, -1.), 41, np.array([[0, 7., b]]), o, 8)
        sea.append(o)
    top = 100 + int(round(.10 * (1 / 7 - 1 / 50) / step))
    streak = np.clip(sea[0] - sea[1], 0, None)[top:top + 616, W // 2 - 340:W // 2 + 340]
    k = .39
    streak = np.stack([np.asarray(Image.fromarray(streak[..., i].astype(np.float32)).resize((round(680 * k), round(616 * k)), Image.LANCZOS)) for i in range(3)], -1)
    x, y = np.meshgrid(np.arange(-1.66, 1.54, 1 / unit) + .5 / unit, np.arange(-2.9, 3.1, 1 / unit) + .5 / unit)
    r = np.hypot(x + .06, y + 1.42)
    glow = np.exp(-(r / .05) ** 2) * 1.8 + np.exp(-r / .13) * .72 + np.exp(-r / .50) * .34
    light = glow[..., None] * np.array([255, 212, 158.])
    gy, gx = int(round((-.54 + 2.9) * unit)), int(round((-.54 + 1.66) * unit))
    light[gy:gy + 11, gx:gx + 22] += np.array([190, 138, 84.])
    y0, x0 = int(round(2.96 * unit)), int(round(1.60 * unit)) - streak.shape[1] // 2
    cut = max(-x0, 0)
    light[y0:y0 + streak.shape[0], max(x0, 0):max(x0, 0) + min(streak.shape[1] - cut, light.shape[1])] += np.clip(streak[:light.shape[0] - y0, cut:cut + light.shape[1]], 0, None) * 2.6
    fade = np.clip(np.minimum(np.minimum(x + 1.66, 1.54 - x) / .3, np.minimum(y + 2.9, 3.1 - y) / .3), 0, 1)[..., None]
    keep['lamp'] = (Image.fromarray(pixels((light * fade, 'add'))), 80)
    for name, (im, q) in keep.items():
        f = OUT.parent / 'strips' / f'{name}.webp'
        im.save(f, quality=q, method=6)
        print(f'  strips/{name}: {im.size} {f.stat().st_size / 1000:.0f} KB')


def grain():
    """A tile of noise two or three steps deep. It is laid over the whole window and hides the steps of dark gradients."""
    rng = np.random.default_rng(9)
    n = rng.normal(0, 1.5, (128, 128))
    a = np.clip(np.round(np.abs(n)), 0, 4).astype(np.uint8)
    Image.fromarray(np.stack([np.where(n > 0, 255, 0).astype(np.uint8), a], -1), 'LA').save(OUT / 'grain.png', optimize=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('scenes', nargs='*')
    p.add_argument('--draft')
    p.add_argument('--scale', type=float)
    p.add_argument('--places', action='store_true')
    p.add_argument('--sea', action='store_true')
    o = p.parse_args()
    if o.places:
        return places(), strips()
    if o.sea:
        return boats()
    every = [n + t for n in ('smt', 'sm', 'mt', 'st', 's', 'm', 't') for t in ('', '-tall')]
    for name in o.scenes or every:
        s = tall(name[:-5]) if name.endswith('-tall') else wide(name)
        L = render(s, o.scale or (.5 if o.draft else 1.5))
        if o.draft:
            Path(o.draft).mkdir(exist_ok=True)
            Image.fromarray(pixels((stack(L), None), np.random.default_rng(1))).save(f'{o.draft}/{name}.png')
        else:
            publish(name, L, s.size)
    if not o.draft:
        grain()
        places()
        strips()
        boats()


if __name__ == '__main__':
    main()
