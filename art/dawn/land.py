"""Mountains. A rough shape is carved by running water (stream power: the more water passes, the deeper it cuts), which
is where the branching valleys and the sharp dividing ridges come from. Lengths are in km."""
import heapq
import numpy as np
from numba import njit, prange
from noise import fbm2, ridged

NB = np.array([(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)])


@njit(cache=True)
def fill(h, eps):
    """Raise closed hollows until they spill over, so every drop finds a way out."""
    H, W = h.shape
    done = np.zeros((H, W), np.bool_)
    heap = [(h[0, 0], 0)]
    done[0, 0] = True
    for y in range(H):
        for x in range(W):
            if (y == 0 or x == 0 or y == H - 1 or x == W - 1) and not done[y, x]:
                done[y, x] = True
                heapq.heappush(heap, (h[y, x], y * W + x))
    while heap:
        z, k = heapq.heappop(heap)
        y, x = k // W, k % W
        for i in range(8):
            b, a = y + NB[i, 0], x + NB[i, 1]
            if 0 <= b < H and 0 <= a < W and not done[b, a]:
                done[b, a] = True
                if h[b, a] < z + eps:
                    h[b, a] = z + eps
                heapq.heappush(heap, (h[b, a], b * W + a))


@njit(cache=True)
def carve(h, order, dx, k, m, talus, lift):
    H, W = h.shape
    n = H * W
    f = h.ravel()
    to = np.arange(n)
    far = np.ones(n)
    area = np.full(n, dx * dx)
    for i in range(n - 1, -1, -1):
        c = order[i]
        y, x = c // W, c % W
        best = 0.0
        for j in range(8):
            b, a = y + NB[j, 0], x + NB[j, 1]
            if 0 <= b < H and 0 <= a < W:
                l = dx * (1.0 if j < 4 else 1.41421356)
                s = (f[c] - f[b * W + a]) / l
                if s > best:
                    best, to[c], far[c] = s, b * W + a, l
        if to[c] != c:
            area[to[c]] += area[c]
    for i in range(n):
        c = order[i]
        r = to[c]
        if r == c:
            continue
        q = k * area[c] ** m / far[c]
        z = (f[c] + lift.flat[c] + q * f[r]) / (1 + q)
        f[c] = min(max(z, f[r]), f[r] + talus.flat[c] * far[c])


@njit(cache=True, parallel=True)
def raw(x0, y0, dx, W, H, M, seed, lo, hi):
    """M: one row per massif (x, y, half-width, half-depth, turn, height, sharpness)."""
    out = np.zeros((H, W))
    for j in prange(H):
        for i in range(W):
            x, y = x0 + i * dx, y0 + j * dx
            wx, wy = x + 1.1 * fbm2(x / 5, y / 5, 4, seed + 3), y + 1.1 * fbm2(x / 5 + 9, y / 5, 4, seed + 7)
            t = 0.0
            for m in range(M.shape[0]):
                c, s = np.cos(M[m, 4]), np.sin(M[m, 4])
                a, b = wx - M[m, 0], wy - M[m, 1]
                p, q = (a * c + b * s) / M[m, 2], (b * c - a * s) / M[m, 3]
                e = np.exp(-(p * p + q * q) ** M[m, 6])
                t = max(t, e * M[m, 5]) + .25 * min(t, e * M[m, 5])
            r = ridged(wx / 5.2, wy / 5.2, 6, seed)
            # The range ends inside its own part of the picture: towards lo and hi (left and right, as x / y) it runs out.
            e = x / max(y, .1) + .035 * fbm2(x / 2.5, y / 4, 3, seed + 15)
            p, q = min(max((e - lo) / .085, 0.0), 1.0), min(max((hi - e) / .085, 0.0), 1.0)
            t *= p * p * (3 - 2 * p) * q * q * (3 - 2 * q)
            out[j, i] = t * (.42 + .95 * r) + .012 * fbm2(x * 3, y * 3, 3, seed + 11)
    return out


@njit(cache=True, parallel=True)
def strength(x0, y0, dx, W, H, seed):
    """How steep the rock can stand before it falls: soft and hard bands, so no slope is a straight line."""
    out = np.zeros((H, W))
    for j in prange(H):
        for i in range(W):
            x, y = x0 + i * dx, y0 + j * dx
            out[j, i] = min(max(1.18 + 1.2 * fbm2(x / .9, y / .9, 4, seed + 60, .6), .5), 2.2)
    return out


def terrain(box, dx, massifs, seed, lo=-9., hi=9., rounds=46, k=.05):
    x0, x1, y0, y1 = box
    W, H = int((x1 - x0) / dx), int((y1 - y0) / dx)
    h = raw(x0, y0, dx, W, H, np.array(massifs, float), seed, lo, hi)
    h = np.maximum(h, -.05)
    lift = h * .004
    hard = strength(x0, y0, dx, W, H, seed)
    for i in range(rounds):
        if i % 8 == 0:
            fill(h, 1e-6)
        carve(h, np.argsort(h, axis=None), dx, k, .5, hard, lift)
        g = np.zeros_like(h)
        g[1:-1, 1:-1] = h[:-2, 1:-1] + h[2:, 1:-1] + h[1:-1, :-2] + h[1:-1, 2:] - 4 * h[1:-1, 1:-1]
        h += .035 * g
    return h


@njit(cache=True, fastmath=True)
def cubic(g, fx, fy):
    """Smooth (B-spline) reading of the height map."""
    H, W = g.shape
    if fx < 1 or fx > W - 3:
        return -1.0
    fy = min(max(fy, 1.0), H - 3.001)
    ix, iy = int(fx), int(fy)
    u, v = fx - ix, fy - iy
    t = 0.0
    for j in range(4):
        wv = ((1 - v) ** 3 if j == 0 else 3 * v ** 3 - 6 * v * v + 4 if j == 1 else -3 * v ** 3 + 3 * v * v + 3 * v + 1 if j == 2 else v ** 3) / 6
        r = 0.0
        for i in range(4):
            wu = ((1 - u) ** 3 if i == 0 else 3 * u ** 3 - 6 * u * u + 4 if i == 1 else -3 * u ** 3 + 3 * u * u + 3 * u + 1 if i == 2 else u ** 3) / 6
            r += wu * g[iy + j - 1, ix + i - 1]
        t += wv * r
    return t


@njit(cache=True, fastmath=True)
def height(g, x0, y0, dx, x, y, px, seed):
    """The map, plus rock too small for it. Detail stops at the size of a pixel (px, km)."""
    z = cubic(g, (x - x0) / dx, (y - y0) / dx)
    k = min(max(z * 2.6, 0.0), 1.0)
    if k <= 0:
        return z
    a, f, w = .046, 1 / .42, 1.0
    from_ = 0.0
    for i in range(8):
        if 1 / f < px * 2.2:
            break
        r = 1 - abs(fbm2(x * f + i * 3.1, y * f - i * 1.7, 1, seed + 40 + i)) * 1.8
        r = max(r, 0.0) ** 2 * w
        w = min(r * 1.8 + .25, 1.0)
        from_ += (r - .42) * a
        a *= .56
        f *= 2.05
    return z + from_ * k


@njit(cache=True, parallel=True)
def shade_line(g, dx, sx, sy, tan):
    """How high the shadow of the land reaches at every place, for light from direction (sx, sy) at slope tan."""
    H, W = g.shape
    out = np.full((H, W), -9.0)
    for j in prange(H):
        for i in range(W):
            best = -9.0
            for s in range(2, 260, 2):
                b, a = int(j + sy * s), int(i + sx * s)
                if not (0 <= b < H and 0 <= a < W):
                    break
                best = max(best, g[b, a] - tan * s * dx)
            out[j, i] = best
    return out


@njit(cache=True, fastmath=True, parallel=True)
def march(g, x0, y0, dx, az, cam, slope_top, slope_step, rows, d0, d1, seed, px_ang):
    """For every column az and every row the first land met between d0 and d1. Rows run from slope_top downwards
    (slope = rise per km). Returns distance (0 where there is none)."""
    W = az.size
    out = np.zeros((rows, W), np.float32)
    n = int(np.log(d1 / d0) / .00045)
    for i in prange(W):
        c, s = np.cos(az[i]), np.sin(az[i])
        top = rows                       # rows below this index are already hidden
        for k in range(n):
            d = d0 * (d1 / d0) ** (k / n)
            z = height(g, x0, y0, dx, s * d, c * d, d * px_ang, seed)
            solid = z > .045                 # lower ground is under mist or water: it hides what is behind, nothing more
            r = (slope_top - (max(z, 0.0) - cam[i]) / d) / slope_step
            q = int(np.ceil(max(r, 0.0)))
            while top > q:
                top -= 1
                if solid:
                    out[top, i] = d
            if top == 0:
                break
    return out


@njit(cache=True, fastmath=True, parallel=True)
def normals(g, x0, y0, dx, az, dist, seed, px_ang):
    H, W = dist.shape
    out = np.zeros((H, W, 3), np.float32)
    zz = np.zeros((H, W), np.float32)
    for j in prange(H):
        for i in range(W):
            d = dist[j, i]
            if d <= 0:
                continue
            x, y = np.sin(az[i]) * d, np.cos(az[i]) * d
            p = max(d * px_ang * 2.0, .006)
            z = height(g, x0, y0, dx, x, y, d * px_ang, seed)
            a = height(g, x0, y0, dx, x + p, y, d * px_ang, seed) - height(g, x0, y0, dx, x - p, y, d * px_ang, seed)
            b = height(g, x0, y0, dx, x, y + p, d * px_ang, seed) - height(g, x0, y0, dx, x, y - p, d * px_ang, seed)
            l = np.sqrt(a * a + b * b + 4 * p * p)
            out[j, i, 0], out[j, i, 1], out[j, i, 2] = -a / l, -b / l, 2 * p / l
            zz[j, i] = z
    return out, zz
