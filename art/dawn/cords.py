# The middle lines of the two cords that tie the knot on the paper doors (templates/doors.html), for its shadow in the picture.
import numpy as np
W, H, CX, CY, D, R, S, N = 220, 250, 110, 84, 30, 48, 4.1, 5      # ring centres at CX -+ D, five strands S apart


def dense(P, n=40):
    P = np.array(P, float); P = np.vstack([2 * P[0] - P[1], P, 2 * P[-1] - P[-2]]); out = []
    for i in range(1, len(P) - 2):
        a, b, c, d = P[i - 1:i + 3]; t = np.linspace(0, 1, n, endpoint=False)[:, None]
        out.append(.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t ** 2 + (3 * b - a - 3 * c + d) * t ** 3))
    return np.vstack(out + [P[-2][None]])


def cord(side):
    """One cord: an end hanging, up through its own crossing, round the ring, back through, the other end hanging."""
    ang = lambda a: (D * side + R * np.sin(np.radians(a)), CY - R * np.cos(np.radians(a)))
    x, low = D * side, CY + R
    ring = [ang(a * side) for a in np.linspace(-158, 158, 23)]
    first = [(x + 34 * side, low + 94), (x + 29 * side, low + 62), (x + 17 * side, low + 29), (x + 2 * side, low + 6)]
    last = [(x - side, low + 5), (x - 6 * side, low + 25), (x - 6 * side, low + 46), (x - side, low + 68)]
    p = dense(first + ring + last); p[:, 0] += CX
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]; u = np.linspace(0, s[-1], 900)
    return np.stack([np.interp(u, s, p[:, k]) for k in (0, 1)], 1)
