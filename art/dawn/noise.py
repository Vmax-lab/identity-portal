"""Gradient noise and the fractal sums built on it. Everything is seeded, so the same command draws the same picture."""
import numpy as np
from numba import njit

PERM = np.random.default_rng(20261223).permutation(4096).astype(np.int64)
PERM = np.concatenate([PERM, PERM, PERM])
_a = np.random.default_rng(7).random(4096) * 2 * np.pi
GX, GY = np.cos(_a), np.sin(_a)
_v = np.random.default_rng(8).normal(size=(4096, 3))
G3 = _v / np.linalg.norm(_v, axis=1, keepdims=True)


@njit(cache=True, fastmath=True)
def n2(x, y, seed):
    """2D gradient noise, about -0.7..0.7."""
    xi, yi = np.floor(x), np.floor(y)
    fx, fy = x - xi, y - yi
    a, b = int(xi) & 4095, int(yi) & 4095
    a1, b1 = (a + 1) & 4095, (b + 1) & 4095
    s = (seed * 131) & 4095
    pa, pb = PERM[a + s] + 0, PERM[a1 + s] + 0
    h00, h10 = PERM[pa + b], PERM[pb + b]
    h01, h11 = PERM[pa + b1], PERM[pb + b1]
    u = fx * fx * fx * (fx * (fx * 6 - 15) + 10)
    v = fy * fy * fy * (fy * (fy * 6 - 15) + 10)
    d00 = GX[h00] * fx + GY[h00] * fy
    d10 = GX[h10] * (fx - 1) + GY[h10] * fy
    d01 = GX[h01] * fx + GY[h01] * (fy - 1)
    d11 = GX[h11] * (fx - 1) + GY[h11] * (fy - 1)
    return (d00 * (1 - u) + d10 * u) * (1 - v) + (d01 * (1 - u) + d11 * u) * v


@njit(cache=True, fastmath=True)
def n3(x, y, z, seed):
    xi, yi, zi = np.floor(x), np.floor(y), np.floor(z)
    fx, fy, fz = x - xi, y - yi, z - zi
    a, b, c = int(xi) & 4095, int(yi) & 4095, int(zi) & 4095
    s = (seed * 131) & 4095
    u = fx * fx * fx * (fx * (fx * 6 - 15) + 10)
    v = fy * fy * fy * (fy * (fy * 6 - 15) + 10)
    w = fz * fz * fz * (fz * (fz * 6 - 15) + 10)
    r = 0.0
    for i in range(2):
        pa = PERM[((a + i) & 4095) + s]
        wu = u if i else 1 - u
        for j in range(2):
            pb = PERM[pa + ((b + j) & 4095)]
            wv = v if j else 1 - v
            for k in range(2):
                g = PERM[pb + ((c + k) & 4095)]
                ww = w if k else 1 - w
                r += wu * wv * ww * (G3[g, 0] * (fx - i) + G3[g, 1] * (fy - j) + G3[g, 2] * (fz - k))
    return r


@njit(cache=True, fastmath=True)
def fbm2(x, y, octaves, seed, gain=.5):
    t, a, f = 0.0, 1.0, 1.0
    for i in range(octaves):
        t += a * n2(x * f + i * 17.3, y * f - i * 9.1, seed + i)
        a *= gain
        f *= 2.03
    return t


@njit(cache=True, fastmath=True)
def fbm3(x, y, z, octaves, seed, gain=.5):
    t, a, f = 0.0, 1.0, 1.0
    for i in range(octaves):
        t += a * n3(x * f + i * 17.3, y * f - i * 9.1, z * f + i * 5.7, seed + i)
        a *= gain
        f *= 2.03
    return t


@njit(cache=True, fastmath=True)
def ridged(x, y, octaves, seed, gain=.5):
    """Ridged multifractal, 0..about 1: every octave is stronger where the one before it made a ridge."""
    t, a, f, w = 0.0, .5, 1.0, 1.0
    for i in range(octaves):
        r = 1 - abs(n2(x * f + i * 7.7, y * f + i * 3.3, seed + i)) * 1.7
        r = max(r, 0.0) ** 2 * w
        w = min(max(r * 1.9, 0.0), 1.0)
        t += r * a
        a *= gain
        f *= 2.07
    return t
