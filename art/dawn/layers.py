# From renders to the page's pictures: one world, and one transparent layer for every platform. Units are page pixels of a
# 1440 x 900 window (a 390 x 844 one for phones); a layer is placed from the skyline, so it can stand anywhere along it.
# layers.py [wide|tall|near|nearwide|neartall] [s|m|t|e] -> work/out/
import pickle, sys, json
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter
from numba import njit
from air import sm
from noise import fbm2
from where import WORK
import cords


def load(name):
    a = np.asarray(Image.open(WORK / name).convert('RGBA')).astype(float)
    return a[..., :3], a[..., 3] / 255


def fit(c, a, k):
    h, w = a.shape; size = (max(1, round(w * k)), max(1, round(h * k)))
    r = lambda x: np.asarray(Image.fromarray(x.astype(np.float32)).resize(size, Image.LANCZOS)).astype(float)
    al = np.clip(r(a), 0, 1); return np.stack([r(c[..., i] * a) for i in range(3)], -1) / np.maximum(al, 1e-3)[..., None], al


class Layer:
    """Light on glass: what covers (c * a) and what only adds light, kept together until the end."""
    def __init__(s, box, q):
        s.box, s.q = box, q; s.W, s.H = round(box[2] * q), round(box[3] * q); s.c, s.a = np.zeros((s.H, s.W, 3)), np.zeros((s.H, s.W))
        s.X, s.Y = (np.arange(s.W) + .5) / q + box[0], (np.arange(s.H) + .5) / q + box[1]

    def over(s, c, a, x, y):
        """A picture (pixels) with its top left at x, y (units)."""
        h, w = a.shape; x0, y0 = round((x - s.box[0]) * s.q), round((y - s.box[1]) * s.q); i, j = max(0, -x0), max(0, -y0); e, f = min(w, s.W - x0), min(h, s.H - y0)
        if e <= i or f <= j: return
        t = np.s_[y0 + j:y0 + f, x0 + i:x0 + e]; k = a[j:f, i:e, None]; s.c[t] = c[j:f, i:e] * k + s.c[t] * (1 - k); s.a[t] = a[j:f, i:e] + s.a[t] * (1 - a[j:f, i:e])

    def add(s, light): s.c += light

    def line(s, a, b, w, col, s0, s1):
        a, b = np.array(a, float), np.array(b, float); X, Y = np.meshgrid(s.X, s.Y); d = b - a; t = np.clip(((X - a[0]) * d[0] + (Y - a[1]) * d[1]) / (d @ d), 0, 1); r = np.hypot(X - a[0] - t * d[0], Y - a[1] - t * d[1])
        s.add(((np.exp(-(r / w) ** 2) * .8 + .15 * np.exp(-r / (4 * w)) * np.clip((9 - r) / 4, 0, 1)) * (s0 + (s1 - s0) * t) * (.55 + .45 * (2 * t - 1) ** 2))[..., None] * np.array(col))

    def spark(s, x, y, r, b, col=(255, 214, 160)):
        X, Y = np.meshgrid(s.X, s.Y); d = np.hypot(X - x, Y - y) / r
        s.add(((np.exp(-d ** 2) * 1.5 + np.exp(-d / 2.4) * .42 + np.exp(-d / 8) * .13) * b * np.clip((22 - d) / 10, 0, 1))[..., None] * np.array(col))

    def air(s, x, y, rx, ry, col, b):
        """Damp air lit by something bright; gone before the edge of the picture."""
        X, Y = np.meshgrid(s.X, s.Y); d = np.sqrt(((X - x) / rx) ** 2 + ((Y - y) / ry) ** 2); s.add((b * np.clip(1 - d, 0, 1) ** 2.2)[..., None] * np.array(col))

    def image(s):
        c = np.clip(s.c, 0, 255); a = np.clip(np.maximum(s.a, c.max(-1) / 255), 0, 1); rgb = np.where(a[..., None] > 1 / 512, c / np.maximum(a, 1e-4)[..., None], 0)
        # under nearly nothing the colour of the neighbourhood, so that compression has no black edge to spread
        w = a[..., None]; near = sum(gaussian_filter(rgb * w, (r, r, 0)) for r in (3, 24)) / np.maximum(sum(gaussian_filter(w, (r, r, 0)) for r in (3, 24)), 1e-5)
        rgb = np.where(w < .02, near, rgb); return Image.fromarray(np.round(np.dstack([np.clip(rgb, 0, 255), a * 255])).astype(np.uint8), 'RGBA')


@njit(fastmath=True)
def cone(W, H, ex, ez, lx, lz, wide, apex, corner, across, up, out):
    """The projector's light: from the lens to the edges of the picture on the cloth, wider and thinner the further it gets."""
    n = np.cross(across, up); n /= np.sqrt((n ** 2).sum()); D = ((corner - apex) * n).sum(); la, lu = (across ** 2).sum(), (up ** 2).sum(); near, far = apex[1], (corner + across)[1] + .3
    if corner[1] > far: far = corner[1]
    for j in range(H):
        for i in range(W):
            ray = np.array([(lx - ex + ((i + .5) / W - .5) * wide) / 40.0, 1.0, (lz - ez - ((j + .5) / W - .5 * H / W) * wide) / 40.0]); s = 0.0; m = 56; h = (far - near) / m
            for q in range(m):
                y = near + (q + .5) * h; p = np.array([ex, 0.0, ez]) + ray * (y + 40.0); p[1] = y; v = p - apex; r = (v * n).sum() / D
                if r <= .012 or r >= 1: continue
                hit = apex + v / r - corner; a, b = (hit * across).sum() / la, (hit * up).sum() / lu; e = .018 / r * .35 + .012
                g = min(max(a / e, 0.), 1.) * min(max((1 - a) / e, 0.), 1.) * min(max(b / e, 0.), 1.) * min(max((1 - b) / e, 0.), 1.)
                if g > 0: s += g * (1 + .30 * fbm2(a * 7 + 3, b * 5, 3, 9)) / (.09 + r) ** 1.1
            out[j, i] = s * h


SW, SH, SZ, YAW, AT, EYE = 4.5, 2.53, 1.05, np.radians(27), (1.35, 1.6), (0., -40., 2.35)
P = lambda x, z: np.array([AT[0] + x * np.cos(YAW), AT[1] - x * np.sin(YAW), z])


def projector(W, H):
    """Beam and dust in a picture of the screen, W x H pixels, 10.6 m across."""
    a = np.array([-3.55, -3.0, 1.30]); mid = P(0, SZ + SH / 2); a = a + (mid - a) / np.linalg.norm(mid - a) * .455
    k, across, up = P(-SW * .465, SZ + SH * .055), P(SW * .465, 0) - P(-SW * .465, 0), np.array([0, 0, SH * .89]); out = np.zeros((H, W)); cone(W, H, 0., 2.35, -.35, 1.72, 10.6, a, k, across, up, out)
    r = np.random.default_rng(6); dust = np.zeros((H, W)); z = W / 848
    for _ in range(720):
        t = .07 + .93 * r.random() ** 1.5; e = k + across * r.uniform(.02, .98) + up * r.uniform(.02, .98); p = a + (e - a) * t; s = 40 / (p[1] + 40); x = W * (.5 + (p[0] * s + .35) / 10.6); y = H / 2 - W * (((p[2] - 2.35) * s + 2.35 - 1.72) / 10.6)
        if 2 < x < W - 3 and 2 < y < H - 3: dust[int(y), int(x)] += .10 + .90 * r.random() ** 3
    return out, gaussian_filter(dust, FINE * z) * z * z * (FINE / .2) ** 1.2


def ground(L, name, x, m, drop, edge, light=None, paint=None):
    """A subject that stands on the ground: x its middle, m units to a metre, its grass fading into the dark land."""
    c, a = load(name); h, w = a.shape; px = w / 10.6; k = m * L.q / px
    if paint: c = paint(c, a, w, h)
    u, v = np.abs((np.arange(w) + .5) / w - .5) * 2, (np.arange(h) + .5) / h; sky, foot = .5 - .63 * px / h, .5 + 1.72 * px / h
    a = a * np.where(v[:, None] > sky + .015, 1 - sm(*edge, u)[None], 1) * (1 - sm(foot + .005, foot + .125, v))[:, None]
    c1, a1 = fit(c, a, k); X, Y = x - 5.3 * m, drop - (h / px / 2 - .63) * m; L.over(c1, a1, X, Y)
    if light is not None:
        g = Layer((X, Y, a1.shape[1] / L.q, a1.shape[0] / L.q), L.q); full = light(c, a, w, h)
        full = np.stack([np.asarray(Image.fromarray(full[..., i].astype(np.float32)).resize((a1.shape[1], a1.shape[0]), Image.LANCZOS)) for i in range(3)], -1)
        x0, y0 = round((X - L.box[0]) * L.q), round((Y - L.box[1]) * L.q); i, j = max(0, -x0), max(0, -y0); e, f = min(full.shape[1], L.W - x0), min(full.shape[0], L.H - y0); L.c[y0 + j:y0 + f, x0 + i:x0 + e] += np.clip(full[j:f, i:e], 0, None)
    return lambda q: ((q[0] / px - 5.3) * m + x, (q[1] / px - h / px / 2 + .63) * m + drop)       # from pixels of the render to units


def mission(L, x, m, drop):
    L.air(x - .2 * m, drop + 1.0 * m, 5.6 * m, 2.5 * m, (255, 168, 98), .20); at = ground(L, 'hut.png', x, m, drop, (.60, .98)); d = {k: at(v) for k, v in json.load(open(WORK / 'hut.json')).items()}; shade(L, d); return d


def shade(L, d):
    """The knot's own soft shadow on the paper, down and to the right of where home.css hangs it."""
    x, w = (d['tl'][0] + d['tr'][0]) / 2, (d['tr'][0] - d['tl'][0]) * .5034; y = d['tl'][1] + .47 * (d['bl'][1] - d['tl'][1]); s = w / 220; p = KNOT[::3]
    X, Y = np.meshgrid(L.X, L.Y); q = np.stack([x + (p[:, 0] - 110) * s * .934, y + (p[:, 1] - 84) * s], 1) + np.array([2.3, 2.6]) * w / 51.85; r = np.full(X.shape, 1e9)
    for a, b in q: r = np.minimum(r, np.hypot(X - a, Y - b))
    k = gaussian_filter(sm(12.5 * s, 9.5 * s, r), .95 * w / 51.85 * L.q) * .46; L.c = L.c * (1 - k[..., None] * np.array([.86, .95, 1.])); print('shade', k.max())


def emby(L, x, m, drop, off=False):
    def light(c, a, w, h):
        b, d = projector(w, h); q = w / 848; lit = gaussian_filter((c.max(-1) > 100) * (a > .5) * 1., 1.2 * q); calm = 1 - np.clip(lit * 1.3, 0, 1)
        b = gaussian_filter(b, .8 * q) * 52 * (.07 + .93 * calm); b = 175 * (1 - np.exp(-b / 175)) + d * 95 * calm; return np.stack([b, b * .955, b * .885], -1)
    if off: return ground(L, 'screen.png', x, m, drop, (.70, .965), paint=unlit)
    L.air(x + 1.7 * m, drop - .1 * m, 3.4 * m, 2.6 * m, (222, 224, 250), .15); ground(L, 'screen.png', x, m, drop, (.70, .965), light)


def unlit(c, a, w, h):
    """The projector is off: the cloth has only the sky's own blue on it, and the lens is black."""
    z = w / 1696; X, Y = np.meshgrid(np.arange(w) / z, np.arange(h) / z); lum = c.max(-1); box = lambda l, t, r, b: (X > l) & (X < r) & (Y > t) & (Y < b)
    k = sm(56, 96, lum) * box(812, 276, 1424, 656); cloth = np.array([37, 38, 54.]) * (1.10 - .34 * np.clip((Y - 290) / 350, 0, 1))[..., None] * (1 + .10 * np.sin(X / 47) * np.clip(1 - np.abs(Y - 465) / 200, 0, 1))[..., None]
    c = c + (cloth - c) * k[..., None]; k = sm(60, 110, lum) * box(330, 612, 366, 664); return c + (np.array([26, 25, 32.]) - c) * k[..., None]


def tail(L, cx, cy, k, lamps, near=1., spread=1., west=0):
    S = [('a', -6, 14, near), ('b', 122, -96, .36), ('c', -124, -70, .27), ('d', 146, 66, .22), ('e', -118 + west, 84, .17), ('b', 34, 122, .135)]; at = [(cx + x * k * spread, cy + y * k) for _, x, y, _ in S]
    w, cold, warm = min(.62 * max(k, .8), 1.0), (150, 184, 255), (255, 196, 138)
    for i, j, b in ((0, 1, .40), (0, 2, .38), (0, 3, .38), (0, 4, .34), (1, 2, .18), (1, 3, .24), (2, 4, .18), (3, 5, .24), (4, 5, .20), (0, 5, .34)): L.line(at[i], at[j], w, cold, b, b)
    for x, y, b, i in lamps: L.line(at[i], (x, y), w, warm, .12, .55); L.spark(x, y, min(1.7 * max(k, .8), 2.4), .85 * b)
    for i in (5, 4, 3, 2, 1, 0):
        c, a = load(f'sat-{S[i][0]}.png'); c, a = fit(c, a, 196 * S[i][3] * k * L.q / (a.shape[1] * .80)); small = S[i][3] < .5
        if small: c = c + (np.array([120, 116, 140.]) - c) * .12
        L.over(c, a, at[i][0] - a.shape[1] / 2 / L.q, at[i][1] - a.shape[0] / 2 / L.q)
        if small: L.spark(*at[i], .95, .22, (255, 206, 160))


def plume(L, name, wide, hz):
    p = np.maximum(pickle.load(open(WORK / f'raw-{name}.pkl', 'rb'))['plume'], 0); k = p.shape[1] / wide; x, y, w, h = L.box; pad = round(40 * k); p = np.pad(p, ((pad, 0), (pad, 0), (0, 0))); b = (x * k + pad, (y + hz) * k + pad, (x + w) * k + pad, (y + h + hz) * k + pad)
    e = 26 / 360 * w if name == 'wide' else 20; near = lambda d: sm(0, 1, np.clip(d / e, 0, 1)); fade = (near(L.X - x) * near(x + w - L.X))[None] * (near(L.Y - y) * near(y + h - L.Y))[:, None]
    L.add(fade[..., None] * np.stack([np.asarray(Image.fromarray(p[..., i].astype(np.float32)).resize((L.W, L.H), Image.LANCZOS, box=b)) for i in range(3)], -1))


FINE = .20
KNOT = np.vstack([cords.cord(-1), cords.cord(1)])      # both cords' middle lines, in the knot's own 220 x 250 drawing
# box: left, top from the skyline, width, height. The lines land where the ground is.
SHAPES = dict(
    wide=dict(q=2, hz=540, wide=1440, s=(-20, -424, 480, 504), m=((392, -96, 396, 222), (588, 37.5, 0)), t=((772, -444, 332, 556), (918, -314, 1., [(816, 60, .9, 4), (912, 96, 1., 5), (1018, 48, .7, 3)])), e=((1020, -92, 420, 222), (1240, 42, 0))),
    tall=dict(q=2.5, fine=dict(m=4), hz=620.5, wide=390, s=(-24, -570, 240, 390), m=((0, -50, 204, 124), (98, 19.6, 2)), t=((196, -444, 194, 480), (288, -358.5, .60, [(190 + 10, 26, .9, 4), (384 - 4, 14, .8, 3)], 1.24, .94, -20)), e=((178, -50, 212, 124), (291, 21.4, 2))),
    # Alone on the page: the same things from close by, drawn finer. The house and the screen serve every window; the satellites spread out over theirs.
    near=dict(q=4, m=((392, -96, 396, 222), (588, 37.5, 0)), e=((1020, -92, 420, 222), (1240, 42, 0))),
    nearwide=dict(q=1.8, t=((330, -650, 1060, 800), (850, -326, 2.2, [(395, 38, .8, 2), (610, 84, .95, 4), (948, 128, 1., 5), (1256, 66, .85, 3), (1340, 30, .6, 1)]))),
    neartall=dict(q=2.5, t=((0, -540, 390, 640), (196, -322, 1.22, [(66, 44, .9, 4), (226, 84, 1., 5), (344, 32, .8, 3)], 1., .95))))


def layer(shape, key):
    s = SHAPES[shape]
    if key == 's': L = Layer(s['s'], s['q']); plume(L, shape, s['wide'], s['hz']); return L, None
    L = Layer(s[key][0], s.get('fine', {}).get(key, s['q'])); return L, dict(m=mission, t=tail, e=emby)[key](L, *s[key][1])


if __name__ == '__main__':
    OUT = WORK / 'out'; OUT.mkdir(exist_ok=True); spec = json.load(open(OUT / 'spec.json')) if (OUT / 'spec.json').exists() else {}
    for shape in SHAPES:
        for key in 'smte':
            if key not in SHAPES[shape]: continue
            FINE = .11 if shape == 'near' else .20
            if len(sys.argv) > 1 and shape not in sys.argv[1:] and shape + key not in sys.argv[1:] and key not in sys.argv[1:]: continue
            L, more = layer(shape, key); L.image().save(OUT / f'{shape}-{key}.png'); spec[shape + key] = dict(box=L.box, points=more); print(shape, key, L.W, L.H, more)
            if key == 'e':      # the same screen with the projector off, for while Emby is open in the other tab
                L = Layer(SHAPES[shape]['e'][0], SHAPES[shape]['q']); emby(L, *SHAPES[shape]['e'][1], off=True); L.image().save(OUT / f'{shape}-e-off.png')
    json.dump(spec, open(OUT / 'spec.json', 'w'))
