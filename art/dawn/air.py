"""Everything that is not rock: the sky, stars, the edge of the planet, mist, the sea and the climbing plume.
Colours are display values (0..255) throughout, because the browser stacks the layers in display values too."""
import numpy as np
from numba import njit, prange
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import gaussian_filter
from noise import fbm2, fbm3, n2

INK = np.array([7., 9., 15.])


def sm(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _lab(c):
    c = np.asarray(c, float) / 255
    c = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)
    l = np.cbrt(c @ np.array([[.4122214708, .2119034982, .0883024619], [.5363325363, .6806995451, .2817188376], [.0514459929, .1073969566, .6299787005]]))
    return l @ np.array([[.2104542553, 1.9779984951, .0259040371], [.7936177850, -2.4285922050, .7827717662], [-.0040720468, .4505937099, -.8086757660]])


def _rgb(lab):
    l = (lab @ np.array([[1, 1, 1], [.3963377774, -.1055613458, -.0894841775], [.2158037573, -.0638541728, -1.2914855480]])) ** 3
    c = l @ np.array([[4.0767416621, -1.2684380046, -.0041960863], [-3.3077115913, 2.6097574011, -.7034186147], [.2309699292, -.3413193965, 1.7076147010]])
    c = np.clip(c, 0, 1)
    return np.where(c <= .0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - .055) * 255


class Ramp:
    """Colour against depth of air, smooth in a perceptual space so no stop shows as a line."""
    def __init__(self, *stops):
        x = np.array([s[0] for s in stops], float)
        self.x = np.linspace(0, x[-1], 4096)
        self.c = _rgb(PchipInterpolator(np.sqrt(x), np.array([_lab(s[1]) for s in stops]))(np.sqrt(self.x)))

    def __call__(self, e):
        e = np.clip(e, 0, self.x[-1])
        return np.stack([np.interp(e, self.x, self.c[:, i]) for i in range(3)], -1)


# Depth of air above the horizon -> colour. Towards the sun, away from it, and the thin shell seen from orbit.
WARM = Ramp((0, (255, 206, 150)), (.035, (253, 193, 139)), (.09, (238, 163, 124)), (.17, (201, 135, 120)), (.27, (147, 111, 122)), (.40, (92, 84, 111)), (.58, (50, 55, 82)), (.80, (25, 31, 52)), (1.1, (12, 16, 29)), (1.7, (7, 9, 16)), (3, (5, 6, 11)))
COOL = Ramp((0, (176, 162, 164)), (.05, (150, 148, 164)), (.13, (112, 122, 150)), (.25, (78, 91, 124)), (.40, (50, 62, 92)), (.60, (30, 38, 61)), (.85, (17, 22, 38)), (1.2, (9, 12, 22)), (1.8, (6, 8, 14)), (3, (5, 6, 11)))
LIMB = Ramp((0, (255, 226, 186)), (.05, (252, 206, 164)), (.13, (214, 186, 184)), (.24, (140, 166, 214)), (.42, (66, 104, 178)), (.66, (27, 50, 104)), (.95, (11, 21, 48)), (1.35, (6, 9, 19)), (2, (5, 6, 11)), (3, (5, 6, 11)))
LIMB_FAR = Ramp((0, (132, 152, 190)), (.06, (108, 136, 188)), (.15, (76, 110, 172)), (.28, (46, 76, 136)), (.45, (24, 44, 90)), (.7, (12, 22, 48)), (1.0, (7, 11, 23)), (1.4, (5, 7, 13)), (2, (5, 6, 11)), (3, (5, 6, 11)))


def sky(u, s, depth, orbit, sun, spread=.30):
    """s: height above the horizon in frame heights; depth: how much of the frame the air fills in this column."""
    e = np.maximum(s, 0) / depth
    az = np.abs(u - sun)
    near = np.exp(-(az / (spread * (1 + .35 * np.exp(-e * 3)))) ** 2)
    limb_near = np.exp(-(az / (spread * 1.55)) ** 2)
    ground = COOL(e) + (WARM(e) - COOL(e)) * near[..., None]
    shell = LIMB_FAR(e) + (LIMB(e) - LIMB_FAR(e)) * limb_near[..., None]
    c = ground + (shell - ground) * orbit[..., None]
    # The place where the sun is about to come up.
    glow = np.exp(-np.hypot((u - sun) / .16, s / (.13 * np.sqrt(np.maximum(depth, .2)))) ** 1.25)
    core = np.exp(-np.hypot((u - sun) / .055, s / .022) ** 1.2)
    return c + glow[..., None] * np.array([46, 26, 8.]) + core[..., None] * np.array([26, 30, 26.])


@njit(cache=True, fastmath=True, parallel=True)
def cirrus(W, H, hz, asp, sun, seed, out):
    """Thin high cloud, a flat sheet seen from below: it closes up towards the horizon."""
    for j in prange(H):
        for i in range(W):
            s = hz[i] - (j + .5) / H
            if s < .012:
                continue
            d = .16 / (s + .035)
            x, y = ((i + .5) / W - sun) * asp * d * 1.35, d * 2.1
            a, b = x * .82 - y * .30, x * .22 + y * .9
            q, r = fbm2(a * .55, b * 1.2, 4, seed), fbm2(a * .7 + 5, b * 1.6, 4, seed + 9)
            body = fbm2(a * .42 + .5 * q, b * 1.5 + .5 * r, 5, seed + 20, .52)
            thread = fbm2(a * 1.3 + 1.6 * q, b * 7.5 + 1.7 * r, 5, seed + 30, .6)
            v = body + .36 * thread - .10
            out[j, i] = min(max(v / .46, 0.0), 1.0) ** 1.35
    return out


def stars(W, H, rng, n, keep):
    """Real star counts: many faint, few bright, and never on top of the glow (keep: 0..1 per pixel)."""
    out = np.zeros((H, W, 3))
    k = W / 2560
    for x, y, m, t in zip(rng.random(n) * W, rng.random(n) * H * .75, rng.random(n), rng.normal(size=n)):
        a = keep[min(int(y), H - 1), min(int(x), W - 1)]
        b = (.085 + .9 * m ** 11) * a
        if b < .02:
            continue
        w = (.62 + .55 * m ** 14) * max(k, .55)
        x0, y0 = int(x) - 4, int(y) - 4
        if x0 < 0 or y0 < 0 or x0 + 9 > W or y0 + 9 > H:
            continue
        gy, gx = np.mgrid[y0:y0 + 9, x0:x0 + 9]
        g = np.exp(-((gx + .5 - x) ** 2 + (gy + .5 - y) ** 2) / (2 * w * w)) * b * 235
        tint = np.array([1 + .05 * t, 1., 1 - .06 * t])
        out[y0:y0 + 9, x0:x0 + 9] += g[..., None] * tint
    return out


@njit(cache=True, fastmath=True)
def band(x, y, fine, seed):
    """Noise that leaves out whatever is smaller than a pixel, instead of letting it flicker."""
    t, a, f = 0.0, 1.0, 1.0
    for i in range(8):
        k = min(max((1 / f / fine - 1.2) / 2.0, 0.0), 1.0)
        if k <= 0:
            break
        t += k * a * n2(x * f + i * 17.3, y * f - i * 9.1, seed + i)
        a *= .56
        f *= 2.03
    return t


@njit(cache=True, fastmath=True, parallel=True)
def night_side(W, H, hz, asp, sun, seed, cover, relief):
    """Cloud tops below the edge of the planet, in perspective. cover: how thick; relief: how much they face the sun."""
    for j in prange(H):
        for i in range(W):
            s = (j + .5) / H - hz[i]
            if s <= 0:
                continue
            d = .16 / (s + .050)
            u = ((i + .5) / W - sun) * asp
            x, y = u * d * 1.3, d * 1.5
            fine = d * d / .16 / H * 1.5 * 1.7                        # size of one pixel along the ground
            q, r = fbm2(x * .8 + 3, y * .8, 3, seed), fbm2(x * .8 - 7, y * .8 + 2, 3, seed + 5)
            sys = fbm2(x * .75 + .8 * q, y * .95 + .8 * r, 3, seed + 21)
            a, b = x * 6.2 + .9 * q, y * 3.0 + .9 * r
            v = .70 * sys + .74 * band(a, b, fine * 1.3, seed + 11)
            l = np.sqrt(x * x + y * y) + .3
            t = .10 + .03 * d
            w = .70 * sys + .74 * band(a - x / l * t, b + t, fine * 1.3, seed + 11)
            cover[j, i] = min(max((v + .04) / .42, 0.0), 1.0)
            relief[j, i] = min(max(.42 + (v - w) * 2.6, 0.0), 1.3)


@njit(cache=True, fastmath=True, parallel=True)
def mist(az, cam, slope_top, step, rows, stop, d0, d1, weight, shade, x0, y0, dx, sx, sy, seed, dens, top0, haze_k, fade, out_a, out_l, out_h):
    """Walk every ray through the valley mist between d0 and d1 (stop: where rock is in the way).
    out_a: how much of what lies behind is hidden, out_l: how much of the mist's light is sun, out_h: share of plain haze."""
    W = az.size
    n = 150
    for j in prange(rows):
        for i in range(W):
            if weight[i] <= 0:
                continue
            c, s = np.cos(az[i]), np.sin(az[i])
            sl = slope_top - (j + .5) * step
            end = stop[j, i] if stop[j, i] > 0 else d1
            t, light, hz_, tot = 1.0, 0.0, 0.0, 0.0
            prev = d0
            for k in range(1, n + 1):
                d = d0 * (d1 / d0) ** (k / n)
                if d > end:
                    d = end
                l = d - prev
                mid = .5 * (d + prev)
                prev = d
                if l <= 0:
                    break
                z = cam[i] + sl * mid
                if z < -.02:
                    break
                x, y = s * mid, c * mid
                thin = min(max((mid - d0) / fade, 0.0), 1.0)            # no wall of mist right in front of the eye
                hz = haze_k * weight[i] * np.exp(-max(z, 0.0) / .9)
                m, lit = 0.0, 0.0
                if z < top0 + .75:
                    big = fbm2(x / 5.2, y / 6.5, 3, seed)
                    top = top0 - .55 * (1 - weight[i]) + .30 * big + .10 * fbm2(x / 1.3, y / 1.7, 3, seed + 4)
                    if z < top + .24:
                        w = fbm3(x / .95, y / 1.2, z / .30, 4, seed + 8, .55)
                        m = 1 / (1 + np.exp(-(top + .15 * w - z) / .042)) * dens * thin * thin * weight[i] * (1 + .9 * w)
                        m = max(m, 0.0)
                        e = .45
                        tb = top0 - .55 * (1 - weight[i]) + .30 * fbm2((x + sx * e) / 5.2, (y + sy * e) / 6.5, 3, seed) + .10 * fbm2((x + sx * e) / 1.3, (y + sy * e) / 1.7, 3, seed + 4)
                        lit = min(max(.46 + (top - tb) * 3.1 + (z - top) * 2.2, 0.0), 1.0)
                        gx, gy = int((x - x0) / dx), int((y - y0) / dx)
                        if 0 <= gy < shade.shape[0] and 0 <= gx < shade.shape[1]:
                            q = min(max((z - shade[gy, gx] + .12) / .42, 0.0), 1.0)
                            lit *= .22 + .78 * q
                a = 1 - np.exp(-(m + hz) * l)
                if a > 0:
                    f = t * a
                    light += f * lit * m / (m + hz)
                    hz_ += f * hz / (m + hz)
                    tot += f
                    t *= 1 - a
                if t < .004 or d >= end:
                    break
            out_a[j, i] = 1 - t
            if tot > 0:
                out_l[j, i] = light / tot
                out_h[j, i] = hz_ / tot


@njit(cache=True, fastmath=True, parallel=True)
def water(W, H, first, hz_row, az, sun_az, cam, step, px, sky_img, skyline, seed, lamps, out, ss):
    """The sea as tilted facets, each showing the piece of sky (or lamp) it mirrors. Waves too small for the distance
    become roughness, so glints close up towards the horizon the way they do on real water."""
    OCT = 9
    for j in prange(first, H):
        for i in range(W):
            c0 = c1 = c2 = 0.0
            for q in range(ss):
                a = (j + (q + .5) / ss - hz_row) * step + cam[i] / 50         # how far down we look; the sea ends 50 km out
                d = cam[i] / a
                x = np.sin(az[i]) * d + ((q * 7 % ss) / ss - .5) * px * d
                y = np.cos(az[i]) * d
                fx, fy = d * px * 2.0, d * d / cam[i] * step * 1.1
                gx = gy = lost = 0.0
                lam, amp = .085, .034
                for o in range(OCT):
                    keep = min(max(lam / fy / .30, 0.0), 1.0) ** .55 * min(max((lam / fx - 1.0) / 2.0, 0.0), 1.0)
                    if keep > 0:
                        r = .35 * np.sin(o * 2.1)
                        X, Y = (x * np.cos(r) - y * np.sin(r)) / (lam * 2.6), (x * np.sin(r) + y * np.cos(r)) / lam
                        e = .12
                        b = n2(X, Y, seed + o)
                        gx += keep * amp * (n2(X + e, Y, seed + o) - b) / e * 4.6
                        gy += keep * amp * (n2(X, Y + e, seed + o) - b) / e * 7.0
                    lost += (1 - keep) * amp * amp * 22
                    lam *= .66
                    amp *= .96
                rough = np.sqrt(lost)
                up = a + 2 * abs(gy + .16 * rough + .004)                       # facets that face away are hidden
                side = az[i] + 2 * gx * (a * 1.2 + .020)
                fres = .05 + .95 * (1 - min(.5 * (up + a), 1.0)) ** 6
                row = hz_row - up * .62 / step
                col = (side - az[0]) / (az[W - 1] - az[0]) * (W - 1)
                ci = min(max(int(col), 0), W - 1)
                if up * .62 < skyline[ci]:
                    r0, r1, r2 = 30.0, 28.0, 36.0
                    k = min(up * .62 / max(skyline[ci], 1e-6), 1.0)
                    r0, r1, r2 = r0 * (1.3 - .5 * k), r1 * (1.3 - .5 * k), r2 * (1.3 - .5 * k)
                else:
                    ri = min(max(int(row), 0), hz_row - 1)
                    r0, r1, r2 = sky_img[ri, ci, 0], sky_img[ri, ci, 1], sky_img[ri, ci, 2]
                g = np.exp(-((side - sun_az) / (.022 + .30 * a)) ** 2 - (up / .20) ** 2) * 2.6
                r0, r1, r2 = r0 + g * 255, r1 + g * 186, r2 + g * 128
                for m in range(lamps.shape[0]):
                    D = lamps[m, 1]
                    if d < D:
                        el = .012 / max(D - d, .05) + a * .10
                        w = np.exp(-((az[i] + gx * a - lamps[m, 0]) / .0030) ** 2 - ((up - el) / .13) ** 2) * lamps[m, 2] * 6.5 * (d / D) ** 2.2
                        r0, r1, r2 = r0 + w * 255, r1 + w * 200, r2 + w * 140
                c0 += min(9 + fres * r0, 420.0)
                c1 += min(13 + fres * r1, 400.0)
                c2 += min(21 + fres * r2, 380.0)
            out[j, i, 0], out[j, i, 1], out[j, i, 2] = c0 / ss, c1 / ss, c2 / ss


@njit(cache=True, fastmath=True)
def _puffs(n, seed, path, wind, unit, buf, hot):
    H, W = buf.shape
    np.random.seed(seed)
    m = path.shape[0]
    for _ in range(n):
        t = np.random.random() ** .85
        k = min(int(t * (m - 1)), m - 2)
        f = t * (m - 1) - k
        x, y = path[k, 0] * (1 - f) + path[k + 1, 0] * f, path[k, 1] * (1 - f) + path[k + 1, 1] * f
        tx, ty = path[k + 1, 0] - path[k, 0], path[k + 1, 1] - path[k, 1]
        l = np.sqrt(tx * tx + ty * ty) + 1e-9
        age = 1 - t
        w = (.00040 + .0135 * age ** 1.6) * unit
        a = np.random.random() * 6.2831853
        ring = np.sqrt(.25 + .75 * np.random.random()) if np.random.random() < .7 else np.random.random()
        off = np.cos(a) * ring * w
        deep = np.sin(a) * ring
        x += -ty / l * off + (np.random.random() - .5) * w * .5
        y += tx / l * off + (np.random.random() - .5) * w * .5
        # Winds blow different ways at different heights, and the oldest smoke has felt them longest.
        i = min(max(int(y / H * (wind.shape[0] - 1)), 0), wind.shape[0] - 1)
        g = age ** 1.35
        x += wind[i, 0] * g * unit
        y += wind[i, 1] * g * unit
        # Then it curls.
        for s in range(9):
            q = unit * .021 * (1 + .6 * s / 9)
            e = .06
            z = deep * .35
            p, r = x / q, y / q
            c = fbm3(p, r, z, 3, 77, .6)
            cx, cy = (fbm3(p, r + e, z, 3, 77, .6) - c) / e, -(fbm3(p + e, r, z, 3, 77, .6) - c) / e
            v = unit * .00115 * age ** 1.1
            x += cx * v
            y += cy * v
        ix, iy = int(np.floor(x - .5)), int(np.floor(y - .5))
        if ix < 0 or iy < 0 or ix > W - 2 or iy > H - 2:
            continue
        fx, fy = x - .5 - ix, y - .5 - iy
        for b in range(2):
            for c_ in range(2):
                ww = (fx if c_ else 1 - fx) * (fy if b else 1 - fy)
                buf[iy + b, ix + c_] += ww
                hot[iy + b, ix + c_] += ww * t


def plume(W, H, start, end, hz_v, seed=5, n=2600000, bend=1.55):
    """A launch an hour before sunrise. Returns light to add (0..255 per colour)."""
    t = np.linspace(0, 1, 1200)
    x = start[0] + (end[0] - start[0]) * t ** bend
    y = start[1] + (end[1] - start[1]) * (1 - (1 - t) ** 1.85)
    path = np.stack([x * W, y * H], -1)
    v = np.linspace(0, 1, 2048)
    q = np.array([[fbm2(i * 7.5, .5, 4, 61, .42), fbm2(i * 9.0, 3.5, 3, 67, .4)] for i in v])
    wind = np.stack([q[:, 0] * .060 + .004, q[:, 1] * .018], -1)
    unit = max(W, H)                                                    # so the smoke is as thick on a tall picture
    buf, hot = np.zeros((H, W)), np.zeros((H, W))
    _puffs(n, seed, path, wind, unit, buf, hot)
    s = unit / 2560
    age = 1 - hot / np.maximum(buf, 1e-6)
    d = gaussian_filter(buf, .75 * s) * (2600000 / n) * s * s
    age = np.clip(gaussian_filter(age * buf, 2.5 * s) / np.maximum(gaussian_filter(buf, 2.5 * s), 1e-6), 0, 1)
    soft = gaussian_filter(d, 5 * s)
    d = d + (soft - d) * (.55 * age ** .8)                             # old smoke has spread out
    dens = 1 - np.exp(-d * (.0011 + .0125 * age))
    up = np.clip((hz_v - (np.arange(H) + .5)[:, None] / H) / max(start[1] - end[1], .01), 0, 1)
    # Highest smoke is already in full sun; lower down it is lit by the glow under the horizon, last by almost nothing.
    white, gold, rose, blue = np.array([255, 247, 232.]), np.array([255, 214, 168.]), np.array([226, 150, 124.]), np.array([128, 160, 208.])
    c = rose + (gold - rose) * sm(.12, .55, up)[..., None]
    c = c + (white - c) * sm(.45, .90, up)[..., None]
    c = c + (blue - c) * (.42 * sm(.25, .60, age) * sm(.22, .45, up))[..., None]
    k = (.50 + .50 * sm(0, .30, up)) * sm(-.002, .03, up)
    light = c * (dens * k)[..., None] * (1.12 - .42 * age[..., None])
    # The engine: a hard point and the light around it.
    hx, hy = end[0] * W, end[1] * H
    gy, gx = np.mgrid[0:H, 0:W]
    r = np.hypot(gx + .5 - hx, gy + .5 - hy) / s
    light += (np.exp(-(r / 2.4) ** 2) * 1.4)[..., None] * np.array([255, 252, 244.])
    light += (.34 * np.exp(-r / 8) + .10 * np.exp(-r / 46))[..., None] * np.array([200, 215, 255.])
    return light
