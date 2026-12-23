"""The sky of the one world: the planet's bent edge, the air over it, the light behind the horizon, the climb and a line of
hills far away. world.py says where they stand. On its own it draws the grain that hides the steps of dark gradients."""
import time
import numpy as np
from scipy.ndimage import gaussian_filter
from PIL import Image
import air
import land
from air import INK, sm
from where import DAWN

RAD = np.pi / 180


class Scene:
    size, hz, sun, spread = (2560, 1600), .56, .70, .32
    fov, mid, lift = 46.0, .5, 1.7               # degrees across, column that looks straight ahead, vertical stretch
    orbit = curve = start = None                 # per column; start: where the climb begins
    air, level, split, seed = .60, None, 12.6, 5   # height of the air in frame heights, height of the eye in km
    top = .33                                    # top of the mist in km
    fall = (.66, .93)                            # where the ground sinks into the dark the names stand on
    ground = lambda self, u: 1 - sm(.62, .80, u)   # how far the planet's night side runs on under the land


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
    # ---- the planet's night side, and plain dark under everything else
    floor = np.broadcast_to(INK, (H, W, 3)).copy()
    if not s.start:
        b = np.maximum(-h, 0)
        floor += (air_near(u, s) * .9 - floor) * np.exp(-b / .10)[..., None]
    if s.start or orbit.max() > 0:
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
        d0, d1 = s.split, s.box[3] - .5
        dist = land.march(g, s.box[0], s.box[2], .04, az, cam, slope_top, step, rows, d0, d1, s.seed, px)
        n, z = land.normals(g, s.box[0], s.box[2], .04, az, dist, s.seed, px)
        hit = dist > 0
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
        air.mist(az, cam, slope_top, step, rows, stop, d0, d1, wm, shade, s.box[0], s.box[2], .04, sx, sy, 23, 1.15, s.top, .010, .01, a, l, hh)
        sunny = np.array([255, 190, 146.]) * (.60 + .40 * warm[0])[:, None]
        cool = np.array([70, 80, 112.]) + (np.array([132, 104, 112.]) - np.array([70, 80, 112.])) * (.75 * warm[0])[:, None]
        m = cool[None] + (sunny[None] - cool[None]) * np.clip(l / np.maximum(1 - hh, .05), 0, 1)[..., None] ** 1.1
        m += (blue[None] * .95 - m) * hh[..., None]
        alpha = np.where(hit, 1.0, a)
        col = np.where(hit[..., None], c + (m - c) * a[..., None], m)
        full_c, full_a = np.zeros((H, W, 3)), np.zeros((H, W))
        full_c[top_row:], full_a[top_row:] = col, alpha
        full_c = full_c + (INK - full_c) * dark
        layers['far'] = (full_c, full_a)
        log(f'  far {time.time() - t0:.0f}s')
    return layers


def air_near(u, s):
    n = u.size
    return air.sky(u[None], np.full((1, n), .015), np.full((1, n), s.air), np.zeros((1, n)), s.sun, s.spread)[0][None]


def grain():
    """A tile of noise two or three steps deep. It is laid over the whole window and hides the steps of dark gradients."""
    rng = np.random.default_rng(9)
    n = rng.normal(0, 1.5, (128, 128))
    a = np.clip(np.round(np.abs(n)), 0, 4).astype(np.uint8)
    Image.fromarray(np.stack([np.where(n > 0, 255, 0).astype(np.uint8), a], -1), 'LA').save(DAWN / 'grain.png', optimize=True)


if __name__ == '__main__':
    grain()
