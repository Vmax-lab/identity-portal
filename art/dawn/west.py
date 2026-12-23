# The night to the left of the wide world: shown only while the camera turns towards STARGATE. Same circle, same air, own stars.
import pickle
import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates, median_filter, gaussian_filter
from where import WORK, DAWN as OUT
LIMB, FROM, WIDE, LAP = (.34, 1.02), .6, .30, .004
if __name__ == '__main__':
    w = pickle.load(open(WORK / 'world-wide.pkl', 'rb')); img = w['img'] + (w['tint'] - w['img']) * w['mist'][..., None] * .8; H, W = img.shape[:2]
    part = img[:, :W // 6]; still = np.where((np.arange(H)[:, None] < .74 * H)[..., None], np.minimum(part, median_filter(part, (9, 9, 1)) + 1.2), part)
    cy = FROM * H + LIMB[1] * W; n = round((WIDE + LAP) * W); X, Y = np.meshgrid(np.arange(n) + .5 - WIDE * W, np.arange(H) + .5)
    dx, dy = LIMB[0] * W - X, cy - Y; r = np.hypot(dx, dy); phi, edge = np.arctan2(dx, dy), np.arcsin(np.clip(LIMB[0] * W / r, 0, 1)); d = phi - edge
    span = .045; t = np.abs((np.maximum(d, 0) / span + 1) % 2 - 1); t = np.where(d > 0, t * span, d); src = edge - t      # back and forth over the picture's outermost part
    sx, sy = LIMB[0] * W - r * np.sin(src), cy - r * np.cos(src); out = np.dstack([map_coordinates(still[..., k], [sy - .5, sx - .5], order=1, mode='nearest') for k in range(3)])
    g = np.random.default_rng(3); stars = np.zeros((H, n)); up = r - LIMB[1] * W
    for _ in range(90):
        x, y = g.integers(4, n - 30), g.integers(4, int(.8 * H))
        if up[y, x] > .06 * W: stars[y, x] = g.random() ** 3 * 900 + 120
    out = np.clip(out + gaussian_filter(stars, .9)[..., None] * np.array([.95, .97, 1.]), 0, 255)
    im = Image.fromarray(np.round(out).astype(np.uint8)); im = im.resize((round(n * 1000 / H), 1000), Image.LANCZOS)
    im.save(OUT / 'west.avif', quality=62, speed=2, subsampling='4:2:0', max_threads=2); im.save(OUT / 'west.webp', quality=70, method=6)
    print(im.size, n / W, [(p.name, p.stat().st_size) for p in OUT.glob('west.*')])
