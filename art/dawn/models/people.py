# The people behind Mission's paper doors, as their shadows fall on it: four of them round a low table, talking.
# Drawn from soft limbs that melt into each other; metres, x along the doors (0 = where they meet), z up from the floor.
from pathlib import Path
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter
R, X0, X1, Z1 = 340, -3.0, 3.0, 1.9                       # pixels a metre, left, right, top
X, Z = np.meshgrid(np.arange(X0, X1, 1 / R) + .5 / R, Z1 - np.arange(0, Z1, 1 / R) - .5 / R)


def limb(a, b, ra, rb):
    """Distance to a limb that is ra thick at a and rb at b."""
    a, b = np.array(a, float), np.array(b, float); d = b - a; t = np.clip(((X - a[0]) * d[0] + (Z - a[1]) * d[1]) / max(d @ d, 1e-9), 0, 1)
    return np.hypot(X - a[0] - t * d[0], Z - a[1] - t * d[1]) - (ra + (rb - ra) * t)


def melt(parts, k=.035):
    o = parts[0]
    for p in parts[1:]: h = np.clip(.5 + .5 * (p - o) / k, 0, 1); o = p + (o - p) * h - k * h * (1 - h)
    return o


def shape(P, at, size, face, turn=0):
    """A closed outline through points in head units; face 1 looks right, -1 left."""
    P = np.array(P, float); n = len(P); c, s = np.cos(turn), np.sin(turn); out = []
    for i in range(n):
        a, b, d, e = P[(i - 1) % n], P[i], P[(i + 1) % n], P[(i + 2) % n]
        for t in np.linspace(0, 1, 9)[:-1]: out.append(.5 * (2 * b + (d - a) * t + (2 * a - 5 * b + 4 * d - e) * t ** 2 + (3 * b - a - 3 * d + e) * t ** 3))
    Q = np.array(out); Q = np.stack([Q[:, 0] * c + Q[:, 1] * s, -Q[:, 0] * s + Q[:, 1] * c], 1) * size; Q[:, 0] *= face; Q += np.array(at)
    # signed distance to the outline
    d2 = np.full(X.shape, 1e9); ins = np.zeros(X.shape, bool)
    w = (X > Q[:, 0].min() - .1) & (X < Q[:, 0].max() + .1) & (Z > Q[:, 1].min() - .1) & (Z < Q[:, 1].max() + .1); x, z = X[w], Z[w]; d = np.full(x.shape, 1e9); io = np.zeros(x.shape, bool)
    for p, q in zip(Q, np.roll(Q, -1, 0)):
        e = q - p; t = np.clip(((x - p[0]) * e[0] + (z - p[1]) * e[1]) / max(e @ e, 1e-12), 0, 1); d = np.minimum(d, np.hypot(x - p[0] - t * e[0], z - p[1] - t * e[1]))
        io ^= ((p[1] > z) != (q[1] > z)) & (x < (q[0] - p[0]) * (z - p[1]) / (q[1] - p[1] + 1e-15) + p[0])
    d2[w] = np.where(io, -d, d); d2[~w] = .1
    return d2


# a face from the side; x forward, chin at 0, crown at 1
SIDE = [(-.20, -.12), (.06, -.13), (.11, -.02), (.22, -.03), (.315, .015), (.335, .075), (.318, .115), (.352, .155), (.332, .19), (.358, .225), (.345, .265), (.352, .285), (.452, .325), (.438, .355), (.372, .47), (.352, .515), (.378, .57), (.365, .69), (.28, .85), (.10, .96), (-.12, .965), (-.31, .86), (-.405, .67), (-.40, .47), (-.32, .30), (-.255, .16)]
FRONT = [(0, -.02), (.12, .01), (.225, .11), (.29, .27), (.315, .45), (.35, .44), (.365, .53), (.335, .60), (.33, .76), (.22, .92), (0, .985), (-.22, .92), (-.33, .76), (-.335, .60), (-.365, .53), (-.35, .44), (-.315, .45), (-.29, .27), (-.225, .11), (-.12, .01)]
HAIR = dict(
    short=[(.375, .66), (.40, .76), (.36, .93), (.20, 1.05), (.02, 1.085), (-.20, 1.05), (-.38, .92), (-.455, .72), (-.44, .50), (-.36, .32), (-.29, .30), (-.24, .42), (.02, .60), (.2, .74)],
    bob=[(.385, .62), (.40, .78), (.30, .98), (.06, 1.075), (-.22, 1.04), (-.43, .86), (-.50, .58), (-.50, .30), (-.46, .06), (-.30, -.03), (-.10, .01), (-.015, .12), (.0, .40), (.10, .60), (.26, .70)],
    tail=[(.37, .66), (.38, .80), (.24, .97), (.02, 1.04), (-.22, .99), (-.40, .84), (-.47, .74), (-.60, .72), (-.74, .56), (-.80, .28), (-.77, .02), (-.70, -.16), (-.66, .06), (-.62, .30), (-.55, .47), (-.45, .55), (-.40, .42), (-.30, .34), (.0, .56), (.2, .74)],
    messy=[(-.36, .50), (-.40, .66), (-.43, .80), (-.36, .86), (-.37, .99), (-.24, .99), (-.17, 1.11), (-.05, 1.045), (.06, 1.13), (.15, 1.04), (.28, 1.07), (.29, .96), (.41, .93), (.375, .80), (.40, .64), (.35, .50), (.31, .66), (.12, .74), (-.12, .72), (-.31, .66)],
)
G = 1.17                                                  # the lamp stands behind them, so their shadows are larger than they are
H = .255 * G                                              # height of a head


def person(x, face, head, hair, lean, arms, tilt=0, front=False, wide=.0, up=0.):
    """x: hips; head: where the chin is from there; arms: shoulder, elbow, wrist, fingers (from the hips, forward is +)."""
    f = lambda p: (x + p[0] * G * face, p[1] * G + up)
    neck, mid = (lean * .80, .635), (lean * .35, .33)
    body = [limb(f((-.03, .10)), f(mid), .185 * G, .165 * G), limb(f(mid), f((lean * .72 - .01, .535)), .165 * G, .125 * G + wide), limb(f((lean * .72 - .045 - wide, .565)), f((lean * .72 + .045 + wide, .565)), .078 * G, .078 * G)]
    chin = np.array(f(head)); nape = chin + np.array([(-.07 if not front else 0) * G * face, .02])
    body += [limb(f((neck[0] - .012, .60)), nape + np.array([0, .035]), .066 * G, .050 * G)]
    body += [limb(f((-.10, .06)), f((.30, .07)), .13 * G, .10 * G)]                                             # legs folded under the table
    o = melt(body, .06)
    face_ = shape(FRONT if front else SIDE, chin, H, face, tilt); o = melt([o, face_], .012)
    o = np.minimum(o, shape(HAIR[hair], chin, H, face, tilt))
    for a in arms:
        s, e, w, h = map(f, a[:4]); part = melt([limb(s, e, .062 * G, .050 * G), limb(e, w, .049 * G, .030 * G)], .03)       # sleeve, then wrist
        part = melt([part, limb(w, h, .030 * G, .021 * G)], .015)
        for q in a[4:]: part = np.minimum(part, limb(h, f(q), .0125 * G, .0095 * G))
        o = melt([o, part], .022)
    return o


def soft(d, blur, dark): return gaussian_filter(np.clip(.5 - d * R, 0, 1), blur * R) * dark


def everyone():
    a = np.zeros(X.shape); put = lambda d, blur=.006, dark=.80: np.maximum(a, soft(d, blur, dark))
    # left, further back: leaning back a little, cup in both hands
    p = person(-1.93, 1, (.055, .725), 'short', .02, [((.03, .55), (.20, .385), (.215, .60), (.225, .665))], -.04, wide=.012)
    cup = limb((-1.93 + .252 * G, .672 * G), (-1.93 + .258 * G, .735 * G), .034, .045); a = put(np.minimum(p, cup), .008, .76)
    # left of the knot: pony tail, leaning in, pointing at what lies on the table
    p = person(-1.20, 1, (.155, .69), 'tail', .13, [((.10, .53), (.235, .355), (.40, .455), (.45, .472), (.525, .482)), ((.07, .53), (.16, .33), (.33, .42), (.40, .418))], .10); a = put(p, .006, .82)
    # right of the knot: bob, hand open while she explains
    p = person(1.19, -1, (.105, .70), 'bob', .09, [((.07, .54), (.205, .36), (.345, .53), (.375, .575), (.40, .645), (.425, .635), (.44, .605), (.405, .545))], .0); a = put(p, .006, .82)
    # right, further back: towards us, elbow on the table, chin in hand
    p = person(2.08, -1, (.045, .70), 'messy', .03, [((.13, .54), (.25, .425), (.115, .665), (.095, .70)), ((-.12, .55), (-.19, .34), (.02, .42), (.10, .43))], .10, front=True, wide=.055); a = put(p, .010, .74)
    # table, pot, cups, papers
    y = .392 * G; put_ = lambda parts: put(np.minimum.reduce(parts), .006, .84)
    a = put(limb((-1.62, y), (1.62, y), .017, .017), .006, .84)
    a = put_([melt([limb((-.52, y + .075), (-.52, y + .105), .072, .060), limb((-.45, y + .09), (-.385, y + .155), .021, .013)], .01), limb((-.52, y + .175), (-.52, y + .19), .015, .014), np.abs(limb((-.52, y + .19), (-.52, y + .192), .068, .068)) - .007 + 9 * (Z < y + .15)])
    a = put_([limb((.50, y + .036), (.50, y + .066), .031, .037)]); a = put_([limb((-1.02, y + .034), (-1.02, y + .062), .029, .035)])
    return a


if __name__ == '__main__':
    a = everyone(); Image.fromarray(np.round(a * 255).astype(np.uint8)).save(Path(__file__).parents[1] / 'work' / 'people.png')
