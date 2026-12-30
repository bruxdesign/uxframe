"""Vector paths. Pure Python, no Blender imports.

A path is a list of contours. A contour is [closed, points]; a point is [x, y, in_x, in_y, out_x, out_y].
A handle that sits on its point means the side is straight. Units are pixels, Y down, as in SVG.
A seventh number is
the point's own corner radius. Paths are stored as SVG path text using only M, L, C and Z, plus R for that radius."""
import math
import re

_TOKEN = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")


def pt(x, y):
    return [x, y, x, y, x, y]


# ---------------------------------------------------------------- reading and writing

def _numbers(d):
    """Commands with their numbers. Arc flags may be glued to what follows, so they are read one digit at a time."""
    i, n, out = 0, len(d), []
    cmd, args = None, []
    while i < n:
        c = d[i]
        if c in " ,\t\r\n":
            i += 1
            continue
        if c.isalpha() and c not in "eE":
            if c not in "MmLlHhVvCcSsQqTtAaZzR":
                break
            if cmd:
                out.append((cmd, args))
            cmd, args = c, []
            i += 1
            continue
        if cmd and cmd in "Aa" and len(args) % 7 in (3, 4) and c in "01":
            args.append(float(c))
            i += 1
            continue
        m = _TOKEN.match(d, i)
        if not m or m.group(2) is None or cmd is None:
            break           # SVG says: draw everything up to the mistake
        args.append(float(m.group(2)))
        i = m.end()
    if cmd:
        out.append((cmd, args))
    return out


def arc(x0, y0, rx, ry, turn, large, sweep, x1, y1):
    """An SVG arc as cubic segments: [(c1x, c1y, c2x, c2y, x, y), ...]"""
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-9 or ry < 1e-9 or (abs(x0 - x1) < 1e-12 and abs(y0 - y1) < 1e-12):
        return [(x0, y0, x1, y1, x1, y1)]
    f = math.radians(turn)
    c, s = math.cos(f), math.sin(f)
    dx, dy = (x0 - x1) / 2, (y0 - y1) / 2
    a, b = c * dx + s * dy, -s * dx + c * dy
    k = (a / rx) ** 2 + (b / ry) ** 2
    if k > 1:
        rx, ry = rx * math.sqrt(k), ry * math.sqrt(k)
    q = max(0.0, (rx * ry) ** 2 - (rx * b) ** 2 - (ry * a) ** 2) / ((rx * b) ** 2 + (ry * a) ** 2)
    q = math.sqrt(q) * (-1 if bool(large) == bool(sweep) else 1)
    u, v = q * rx * b / ry, -q * ry * a / rx
    cx, cy = c * u - s * v + (x0 + x1) / 2, s * u + c * v + (y0 + y1) / 2
    t0 = math.atan2((b - v) / ry, (a - u) / rx)
    t1 = math.atan2((-b - v) / ry, (-a - u) / rx)
    d = t1 - t0
    if sweep and d < 0:
        d += 2 * math.pi
    if not sweep and d > 0:
        d -= 2 * math.pi
    n = max(1, math.ceil(abs(d) / (math.pi / 2) - 1e-9))
    h = d / n
    k = 4 / 3 * math.tan(h / 4)

    def at(ex, ey):
        return cx + c * rx * ex - s * ry * ey, cy + s * rx * ex + c * ry * ey
    out = []
    for i in range(n):
        p, r = t0 + i * h, t0 + (i + 1) * h
        c1 = at(math.cos(p) - k * math.sin(p), math.sin(p) + k * math.cos(p))
        c2 = at(math.cos(r) + k * math.sin(r), math.sin(r) - k * math.cos(r))
        e = (x1, y1) if i == n - 1 else at(math.cos(r), math.sin(r))
        out.append((*c1, *c2, *e))
    return out


def parse(d):
    out, cur = [], None
    x = y = sx = sy = 0.0
    last = None             # last control point, for S and T
    kind = ""

    def start():
        nonlocal cur
        if cur is None:
            cur = [False, [pt(x, y)]]
            out.append(cur)

    def curve(c1x, c1y, c2x, c2y, ex, ey):
        nonlocal x, y
        start()
        cur[1][-1][4:6] = [c1x, c1y]
        cur[1].append([ex, ey, c2x, c2y, ex, ey])
        x, y = ex, ey
    for cmd, a in _numbers(d):
        rel = cmd.islower()
        C = cmd.upper()
        if C == 'Z':
            if cur is not None:
                p = cur[1]
                # A contour that already came back to its start would otherwise get a doubled point.
                if len(p) > 1 and abs(p[0][0] - p[-1][0]) < 1e-4 and abs(p[0][1] - p[-1][1]) < 1e-4:
                    p[0][2:4] = p[-1][2:4]
                    p.pop()
                cur[0] = True
            x, y, cur, last, kind = sx, sy, None, None, C
            continue
        if C == 'R':            # our own addition: the corner radius of the point before it
            if cur is not None and a:
                cur[1][-1][6:] = [a[0]]
            continue
        n = {'M': 2, 'L': 2, 'H': 1, 'V': 1, 'C': 6, 'S': 4, 'Q': 4, 'T': 2, 'A': 7}[C]
        for i in range(0, len(a) - n + 1, n):
            v = a[i:i + n]
            ox, oy = (x, y) if rel else (0.0, 0.0)
            if C == 'M':
                x, y = v[0] + ox, v[1] + oy
                if i == 0:
                    sx, sy, cur = x, y, None
                    start()
                else:
                    cur[1].append(pt(x, y))
            elif C in 'LHV':
                start()
                x, y = (v[0] + ox, v[1] + oy) if C == 'L' else (v[0] + ox, y) if C == 'H' else (x, v[0] + oy)
                cur[1].append(pt(x, y))
            elif C == 'C':
                last = (v[2] + ox, v[3] + oy)
                curve(v[0] + ox, v[1] + oy, *last, v[4] + ox, v[5] + oy)
            elif C == 'S':
                c1 = (2 * x - last[0], 2 * y - last[1]) if last and kind in 'CS' else (x, y)
                last = (v[0] + ox, v[1] + oy)
                curve(*c1, *last, v[2] + ox, v[3] + oy)
            elif C in 'QT':
                if C == 'Q':
                    q = (v[0] + ox, v[1] + oy)
                    e = (v[2] + ox, v[3] + oy)
                else:
                    q = (2 * x - last[0], 2 * y - last[1]) if last and kind in 'QT' else (x, y)
                    e = (v[0] + ox, v[1] + oy)
                last = q
                curve(x + (q[0] - x) * 2 / 3, y + (q[1] - y) * 2 / 3, e[0] + (q[0] - e[0]) * 2 / 3,
                      e[1] + (q[1] - e[1]) * 2 / 3, *e)
            elif C == 'A':
                for seg in arc(x, y, v[0], v[1], v[2], v[3], v[4], v[5] + ox, v[6] + oy):
                    curve(*seg)
            kind = C
        if C not in 'CSQT':
            last = None
    return [c for c in out if len(c[1]) > 1 or c[0]]


def _n(v):
    return f"{round(v, 3):g}" if abs(v) < 1e5 else str(round(v, 2))


def _r(p):
    return f"R{_n(p[6])}" if len(p) > 6 else ""


def text(path):
    out = []
    for closed, p in path:
        s = f"M{_n(p[0][0])} {_n(p[0][1])}" + _r(p[0])
        for i, a in enumerate(p):
            if i == len(p) - 1 and not closed:
                break
            b = p[(i + 1) % len(p)]
            if is_line(a, b):
                if i < len(p) - 1:
                    s += f"L{_n(b[0])} {_n(b[1])}" + _r(b)
            else:
                s += "C" + " ".join(_n(v) for v in (a[4], a[5], b[2], b[3], b[0], b[1])) + (_r(b) if i < len(p) - 1 else "")
        out.append(s + ("Z" if closed else ""))
    return "".join(out)


# ---------------------------------------------------------------- basics

def is_line(a, b):
    return abs(a[4] - a[0]) + abs(a[5] - a[1]) + abs(b[2] - b[0]) + abs(b[3] - b[1]) < 1e-6


def copy(path):
    return [[c, [list(p) for p in ps]] for c, ps in path]


def move(path, f):
    """Run every point and handle through f(x, y)."""
    return [[c, [[*f(p[0], p[1]), *f(p[2], p[3]), *f(p[4], p[5]), *p[6:]] for p in ps]] for c, ps in path]


def reverse(contour):
    return [contour[0], [[p[0], p[1], p[4], p[5], p[2], p[3], *p[6:]] for p in reversed(contour[1])]]


def segments(contour):
    closed, p = contour
    return [(i, p[i], p[(i + 1) % len(p)]) for i in range(len(p) if closed and len(p) > 1 else len(p) - 1)]


def at(a, b, t):
    if is_line(a, b):
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
    u = 1 - t
    w = (u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3)
    return (w[0] * a[0] + w[1] * a[4] + w[2] * b[2] + w[3] * b[0],
            w[0] * a[1] + w[1] * a[5] + w[2] * b[3] + w[3] * b[1])


def box(path):
    """Exact bounds of the curves: x0, y0, x1, y1."""
    xs, ys = [], []
    for c in path:
        for p in c[1]:
            xs.append(p[0])
            ys.append(p[1])
        for _, a, b in segments(c):
            if is_line(a, b):
                continue
            for k, out in ((0, xs), (1, ys)):
                p0, p1, p2, p3 = a[k], a[4 + k], b[2 + k], b[k]
                A, B, C = -p0 + 3 * p1 - 3 * p2 + p3, 2 * (p0 - 2 * p1 + p2), p1 - p0
                if abs(A) < 1e-9:
                    ts = [-C / B] if abs(B) > 1e-9 else []
                else:
                    q = B * B - 4 * A * C
                    ts = [(-B + s * math.sqrt(q)) / (2 * A) for s in (1, -1)] if q >= 0 else []
                out += [at(a, b, t)[k] for t in ts if 0 < t < 1]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else (0, 0, 0, 0)


def flatten(path, tol=.04):
    """[(closed, [(x, y), ...]), ...] with enough points that the curves look smooth when zoomed in."""
    out = []
    for c in path:
        p = c[1]
        pts = [(p[0][0], p[0][1])]
        for _, a, b in segments(c):
            if is_line(a, b):
                pts.append((b[0], b[1]))
                continue
            d = max(math.hypot(a[0] - 2 * a[4] + b[2], a[1] - 2 * a[5] + b[3]),
                    math.hypot(a[4] - 2 * b[2] + b[0], a[5] - 2 * b[3] + b[1]))
            n = min(64, max(2, math.ceil(math.sqrt(6 * d / (8 * tol)))))
            pts += [at(a, b, i / n) for i in range(1, n)] + [(b[0], b[1])]
        clean = [pts[0]]
        for q in pts[1:]:
            if abs(q[0] - clean[-1][0]) + abs(q[1] - clean[-1][1]) > 1e-4:
                clean.append(q)
        if c[0] and len(clean) > 1 and abs(clean[0][0] - clean[-1][0]) + abs(clean[0][1] - clean[-1][1]) < 1e-4:
            clean.pop()
        out.append((c[0], clean))
    return out


def radius(p):
    """A point's own corner radius, or None when it follows the layer."""
    return p[6] if len(p) > 6 else None


def _trim(a, b, d, back):
    """How far along a side a corner has to start for the rounding to use up d pixels of it."""
    n = 32
    q = [at(a, b, i / n) for i in range(n + 1)]
    if back:
        q.reverse()
    run = 0.0
    for i in range(n):
        s = math.hypot(q[i + 1][0] - q[i][0], q[i + 1][1] - q[i][1])
        if run + s >= d:
            t = (i + (d - run) / max(s, 1e-12)) / n
            return 1 - t if back else t
        run += s
    return 0.0 if back else 1.0


def _length(a, b):
    if is_line(a, b):
        return math.hypot(b[0] - a[0], b[1] - a[1])
    q = [at(a, b, i / 32) for i in range(33)]
    return sum(math.hypot(q[i + 1][0] - q[i][0], q[i + 1][1] - q[i][1]) for i in range(32))


def _lean(a, b, t, back=False):
    """Direction of travel at t, as a unit vector. Turned around when back."""
    e = 1e-3
    p, q = at(a, b, max(0, t - e)), at(a, b, min(1, t + e))
    dx, dy = q[0] - p[0], q[1] - p[1]
    d = math.hypot(dx, dy) or 1
    return (-dx / d, -dy / d) if back else (dx / d, dy / d)


def _between(a, b, t0, t1):
    """The stretch of a side from t0 to t1, as two points."""
    c = [False, [list(a[:6]), list(b[:6])]]
    if t1 < 1:
        split(c, 0, t1)
        c[1] = c[1][:2]
    if t0 > 0:
        split(c, 0, t0 / t1 if t1 else 0)
        c[1] = c[1][1:]
    return c[1]


def round_corners(path, r):
    """Round corners by r, or by a point's own radius. Works between straight sides and curves alike."""
    if r <= 0 and not any(len(p) > 6 for c in path for p in c[1]):
        return path
    out = []
    for closed, p in path:
        n = len(p)
        segs = segments([closed, p])
        cut = [[0.0, 1.0] for _ in segs]        # what is left of every side
        fillet = {}
        size = [None] * len(segs)
        for i, b in enumerate(p):
            own = radius(b)
            want = r if own is None else own
            if want <= 0 or n < 2 or (not closed and i in (0, n - 1)):
                continue
            ia, ib = (i - 1) % n, i
            a0, a1 = segs[ia][1:]
            b0, b1 = segs[ib][1:]
            (ux, uy), (vx, vy) = _lean(a0, a1, 1, True), _lean(b0, b1, 0)
            half = math.acos(max(-1, min(1, ux * vx + uy * vy))) / 2
            if half < 1e-3 or half > math.pi / 2 - .02:
                continue
            for k in (ia, ib):
                if size[k] is None:
                    size[k] = _length(*segs[k][1:])
            # Each side is shared by two corners, so neither may use more than half of it.
            t = min(want / math.tan(half), size[ia] / 2, size[ib] / 2)
            if t < 1e-6:
                continue
            straight = is_line(a0, a1) and is_line(b0, b1)
            cut[ia][1] = 1 - t / size[ia] if is_line(a0, a1) else _trim(a0, a1, t, True)
            cut[ib][0] = t / size[ib] if is_line(b0, b1) else _trim(b0, b1, t, False)
            fillet[i] = (t, half, straight)
        if not fillet:
            out.append([closed, [q[:6] for q in p]])
            continue
        new = []
        for k, (i, a, b) in enumerate(segs):
            t0, t1 = cut[k]
            s, e = _between(a, b, t0, max(t0 + 1e-6, t1)) if t1 > t0 + 1e-6 else (pt(*at(a, b, t0)),) * 2
            j = (i + 1) % n
            if k == 0:
                new.append(list(s))
            else:
                new[-1][4:6] = s[4:6]
            new.append(list(e))
            if j in fillet and (closed or j not in (0, n - 1)):
                nk = (k + 1) % len(segs)
                c, d = segs[nk][1:]
                q = at(c, d, cut[nk][0])
                (ux, uy), (vx, vy) = _lean(a, b, t1), _lean(c, d, cut[nk][0], True)
                turn = math.acos(max(-1, min(1, -(ux * vx + uy * vy))))
                chord = math.hypot(q[0] - e[0], q[1] - e[1])
                # The handle length of a circular arc that turns this much over this distance.
                h = 4 / 3 * math.tan(turn / 4) * chord / (2 * math.sin(turn / 2)) if turn > 1e-3 else chord / 3
                new[-1][4:6] = [e[0] + ux * h, e[1] + uy * h]
                new.append([*q, q[0] + vx * h, q[1] + vy * h, *q])
        if closed:
            last = new.pop()
            new[0][2:4] = last[2:4]
        out.append([closed, new])
    return out


# ---------------------------------------------------------------- editing

def is_smooth(p):
    """Both handles are out and in line with each other."""
    ax, ay, bx, by = p[2] - p[0], p[3] - p[1], p[4] - p[0], p[5] - p[1]
    la, lb = math.hypot(ax, ay), math.hypot(bx, by)
    return la > 1e-3 and lb > 1e-3 and (ax * bx + ay * by) / (la * lb) < -.9995


def set_handle(p, side, x, y, free=False):
    """Drag a handle. side: 2 for in, 4 for out. On a smooth point the other handle keeps in line."""
    smooth, other = is_smooth(p) and not free, 6 - side
    la = math.hypot(p[side] - p[0], p[side + 1] - p[1])
    lb = math.hypot(p[other] - p[0], p[other + 1] - p[1])
    p[side], p[side + 1] = x, y
    d = math.hypot(x - p[0], y - p[1])
    if smooth and d > 1e-6:
        k = (d if abs(la - lb) < .01 * max(la, 1) else lb) / d
        p[other], p[other + 1] = p[0] - (x - p[0]) * k, p[1] - (y - p[1]) * k


def shift(p, dx, dy):
    for i in (0, 2, 4):
        p[i] += dx
        p[i + 1] += dy


def toggle(contour, i):
    """Switch a point between corner and smooth."""
    closed, ps = contour
    p, n = ps[i], len(ps)
    if abs(p[2] - p[0]) + abs(p[3] - p[1]) + abs(p[4] - p[0]) + abs(p[5] - p[1]) > 1e-3:
        p[2:6] = [p[0], p[1], p[0], p[1]]
        return
    a = ps[i - 1] if closed or i > 0 else p
    b = ps[(i + 1) % n] if closed or i < n - 1 else p
    dx, dy = b[0] - a[0], b[1] - a[1]
    d = math.hypot(dx, dy)
    if d < 1e-6:
        return
    la, lb = (math.hypot(q[0] - p[0], q[1] - p[1]) / 3 for q in (a, b))
    p[2:6] = [p[0] - dx / d * la, p[1] - dy / d * la, p[0] + dx / d * lb, p[1] + dy / d * lb]


def split(contour, i, t):
    """Add a point on segment i without changing the shape. Returns its index."""
    ps = contour[1]
    a, b = ps[i], ps[(i + 1) % len(ps)]
    if is_line(a, b):
        new = pt(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    else:
        L = lambda p, q: (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
        p0, p1, p2, p3 = (a[0], a[1]), (a[4], a[5]), (b[2], b[3]), (b[0], b[1])
        q0, q1, q2 = L(p0, p1), L(p1, p2), L(p2, p3)
        r0, r1 = L(q0, q1), L(q1, q2)
        s = L(r0, r1)
        a[4:6], b[2:4] = q0, q2
        new = [*s, *r0, *r1]
    ps.insert(i + 1, new)
    return i + 1


def bend(contour, i, t, dx, dy):
    """Pull segment i so that the spot at t moves by dx, dy."""
    ps = contour[1]
    a, b = ps[i], ps[(i + 1) % len(ps)]
    t = min(.9, max(.1, t))
    if is_line(a, b):
        ha = (a[0] + (b[0] - a[0]) / 3, a[1] + (b[1] - a[1]) / 3)
        hb = (b[0] + (a[0] - b[0]) / 3, b[1] + (a[1] - b[1]) / 3)
    else:
        ha, hb = (a[4], a[5]), (b[2], b[3])
    wa, wb = 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t
    k = wa * (1 - t) + wb * t
    set_handle(a, 4, ha[0] + dx * (1 - t) / k, ha[1] + dy * (1 - t) / k)
    set_handle(b, 2, hb[0] + dx * t / k, hb[1] + dy * t / k)


def nearest(path, x, y):
    """(distance, contour, segment, t) of the closest spot on the path."""
    best = (1e18, 0, 0, 0.0)
    for ci, c in enumerate(path):
        for i, a, b in segments(c):
            if is_line(a, b):
                dx, dy = b[0] - a[0], b[1] - a[1]
                t = min(1, max(0, ((x - a[0]) * dx + (y - a[1]) * dy) / max(1e-12, dx * dx + dy * dy)))
                best = min(best, (math.hypot(a[0] + dx * t - x, a[1] + dy * t - y), ci, i, t))
                continue
            f = lambda t: math.hypot(*(p - q for p, q in zip(at(a, b, t), (x, y))))
            t = min((k / 24 for k in range(25)), key=f)
            step = 1 / 48
            while step > 1e-5:
                t = min((max(0, t - step), t, min(1, t + step)), key=f)
                step /= 2
            best = min(best, (f(t), ci, i, t))
    return best


def drop(path, chosen):
    """Remove points, given as {(contour, index)}. Contours that become too short disappear."""
    out = []
    for ci, (closed, ps) in enumerate(path):
        keep = [p for i, p in enumerate(ps) if (ci, i) not in chosen]
        if len(keep) > 1:
            out.append([closed and (len(keep) > 2 or len(keep) == 2 and not all(is_line(a, b) for _, a, b in segments([True, keep]))),
                        keep])
    return out


def rect(w, h, radii=(0, 0, 0, 0)):
    k = .5522847498
    out = []
    for r, x, y, ax, ay, bx, by in ((radii[0], 0, 0, 0, 1, 1, 0), (radii[1], w, 0, -1, 0, 0, 1),
                                    (radii[2], w, h, 0, -1, -1, 0), (radii[3], 0, h, 1, 0, 0, -1)):
        r = min(r, w / 2, h / 2)
        if r <= 0:
            out.append(pt(x, y))
            continue
        s, e = (x + ax * r, y + ay * r), (x + bx * r, y + by * r)
        out.append([*s, *s, s[0] - ax * r * k, s[1] - ay * r * k])
        out.append([*e, e[0] - bx * r * k, e[1] - by * r * k, *e])
    if radii[0] > 0:            # browsers start after the first corner, and dashes are counted from there
        out = out[1:] + out[:1]
    return [[True, out]]


def dashes(pts, closed, on, off):
    """Cut a flattened outline into dashes. Returns open outlines."""
    if on + off <= 0:
        return [(closed, pts)]
    run = pts + pts[:1] if closed else pts
    out, cur, left, draw = [], [run[0]], on, True
    count = 0
    if on <= 0:
        out.append((False, [run[0]]))
        draw, left, cur = False, off, []
    for a, b in zip(run, run[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        s = 0.0
        while L - s > left:
            s += left
            q = (a[0] + (b[0] - a[0]) * s / L, a[1] + (b[1] - a[1]) * s / L)
            count += 1
            if count > 20000:
                return [(closed, pts)]
            if draw:
                out.append((False, cur + [q]))
                cur, draw, left = [], False, off
                if off <= 0:
                    cur, draw, left = [q], True, on
            elif on <= 0:
                out.append((False, [q]))
                left = off
            else:
                cur, draw, left = [q], True, on
        left -= L - s
        if draw and s < L:
            cur.append(b)
    if draw and len(cur) > 1:
        out.append((False, cur))
    return out


def ellipse(w, h):
    a, b, k = w / 2, h / 2, .5522847498
    return [[True, [[w, b, w, b - b * k, w, b + b * k], [a, h, a + a * k, h, a - a * k, h],
                    [0, b, 0, b + b * k, 0, b - b * k], [a, 0, a - a * k, 0, a + a * k, 0]]]]


def star(w, h, points, inner=1.0):
    """A star, or a regular polygon when inner is 1. Fitted to w by h."""
    n = points * (1 if inner >= 1 else 2)
    raw = [(math.sin(2 * math.pi * i / n) * (inner if inner < 1 and i % 2 else 1),
            -math.cos(2 * math.pi * i / n) * (inner if inner < 1 and i % 2 else 1)) for i in range(n)]
    x0, y0 = min(p[0] for p in raw), min(p[1] for p in raw)
    sx, sy = w / (max(p[0] for p in raw) - x0), h / (max(p[1] for p in raw) - y0)
    return [[True, [pt((x - x0) * sx, (y - y0) * sy) for x, y in raw]]]
