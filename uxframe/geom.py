"""Pure 2D geometry. Units are pixels, origin at the layer's centre, Y up."""
import math


def rrect(w, h, radii, off=0.0, seg=10, soft=False):
    """Rounded rectangle, counter-clockwise. radii = (tl, tr, br, bl).
    Always returns 4 * (seg + 1) points so offset copies can be stitched into rings."""
    W, H = max(0.0, w / 2 + off), max(0.0, h / 2 + off)
    tl, tr, br, bl = radii
    out = []
    for r, sx, sy, a0 in ((tr, 1, 1, 0), (tl, -1, 1, 90), (bl, -1, -1, 180), (br, 1, -1, 270)):
        r = min(max(0.0, r), w / 2, h / 2)
        if r > 0 or (soft and off > 0):
            r = r + off
        r = min(max(0.0, r), W, H)
        cx, cy = sx * (W - r), sy * (H - r)
        for i in range(seg + 1):
            a = math.radians(a0 + 90 * i / seg)
            out.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return out


def ellipse(w, h, off=0.0, n=72):
    W, H = max(0.0, w / 2 + off), max(0.0, h / 2 + off)
    return [(W * math.cos(2 * math.pi * i / n), H * math.sin(2 * math.pi * i / n)) for i in range(n)]


def dedupe(pts, eps=1e-5):
    out = []
    for p in pts:
        if not out or abs(p[0] - out[-1][0]) > eps or abs(p[1] - out[-1][1]) > eps:
            out.append(p)
    while len(out) > 1 and abs(out[0][0] - out[-1][0]) <= eps and abs(out[0][1] - out[-1][1]) <= eps:
        out.pop()
    return out


def area(p):
    return 0.5 * sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p)))


def cut(poly, nx, ny, d):
    """Keep the part of poly where nx*x + ny*y <= d. Vertices may carry extra channels; all are interpolated."""
    out = []
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        da, db = nx * a[0] + ny * a[1] - d, nx * b[0] + ny * b[1] - d
        if da <= 0:
            out.append(a)
        if (da < 0 < db) or (db < 0 < da):
            t = da / (da - db)
            out.append(tuple(p + (q - p) * t for p, q in zip(a, b)))
    return out


def clip(poly, convex):
    """Clip poly to a convex counter-clockwise polygon."""
    n = len(convex)
    for i in range(n):
        a, b = convex[i], convex[(i + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        if ex * ex + ey * ey < 1e-12:
            continue
        poly = cut(poly, ey, -ex, ey * a[0] - ex * a[1])
        if len(poly) < 3:
            return []
    return poly


def inside(convex, pts, eps=1e-3):
    n = len(convex)
    for i in range(n):
        a, b = convex[i], convex[(i + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        L = math.hypot(ex, ey)
        if L < 1e-6:
            continue
        for p in pts:
            if (ey * (p[0] - a[0]) - ex * (p[1] - a[1])) / L > eps:
                return False
    return True


def to_linear(c):
    return tuple((v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4) for v in c[:3])


def shadow_falloff(t):
    """Gaussian edge profile, t in [-1, 1], reaching exactly 0 at t = 1."""
    f = lambda v: 0.5 * math.erfc(math.sqrt(2) * v)
    return max(0.0, (f(t) - f(1)) / (f(-1) - f(1)))


def distance(x, y, w, h, r):
    """Signed distance to a rounded rectangle, or to an ellipse when r is None. Negative inside."""
    if r is None:
        k = math.hypot(x / (w / 2), y / (h / 2))
        if k < 1e-6:
            return -min(w, h) / 2
        return math.hypot(x, y) * (1 - 1 / k)
    qx, qy = abs(x) - w / 2 + r, abs(y) - h / 2 + r
    return min(max(qx, qy), 0) + math.hypot(max(qx, 0), max(qy, 0)) - r
