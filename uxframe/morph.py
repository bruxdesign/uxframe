"""One shape turning into another. Pure Python, no Blender imports.

Both outlines get the same number of points, placed so that corners meet corners, and then every point travels in a
straight line. Outlines with more pieces than the other let the extra ones grow from, or shrink to, a dot."""
import functools
import math
from . import path

STEPS = 40


def poses(s):
    """The other shapes of a layer, as path texts."""
    return [p for p in s.split("|") if p]


def _area(c):
    q = [path.at(a, b, i / 8) for _, a, b in path.segments([True, c[1]]) for i in range(8)]
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(q, q[1:] + q[:1])) / 2


def _center(c):
    x0, y0, x1, y1 = path.box([c])
    return (x0 + x1) / 2, (y0 + y1) / 2


class _Run:
    """A contour measured along its length, from 0 to 1."""

    def __init__(self, c):
        self.closed, self.p = c
        self.segs = path.segments(c)
        self.table = []
        at, self.v = 0.0, [0.0]
        for _, a, b in self.segs:
            q = [path.at(a, b, i / STEPS) for i in range(STEPS + 1)]
            run = [0.0]
            for s, t in zip(q, q[1:]):
                run.append(run[-1] + math.hypot(t[0] - s[0], t[1] - s[1]))
            self.table.append((at, run))
            at += run[-1]
            self.v.append(at)
        self.total = at or 1.0
        self.v = [x / self.total for x in self.v]

    def find(self, u):
        """(side, t) for a place along the contour."""
        d = min(1.0, max(0.0, u)) * self.total
        k = next((i for i in range(len(self.segs)) if d <= self.table[i][0] + self.table[i][1][-1] + 1e-9), len(self.segs) - 1)
        at, run = self.table[k]
        d -= at
        for i in range(STEPS):
            if run[i + 1] >= d - 1e-12:
                w = run[i + 1] - run[i]
                return k, (i + (min(1, max(0, (d - run[i]) / w)) if w > 1e-12 else 0)) / STEPS
        return k, 1.0

    def spot(self, u):
        if not self.segs:
            return self.p[0][0], self.p[0][1]
        k, t = self.find(u)
        return path.at(self.segs[k][1], self.segs[k][2], t)

    def cut(self, us):
        """The contour with points at exactly these places. us rise from 0 to 1, and include its own points."""
        if not self.segs:
            return [path.pt(self.p[0][0], self.p[0][1]) for _ in us]
        out = []
        for u, w in zip(us, us[1:]):
            k, _ = self.find((u + w) / 2)
            lo, hi = self.v[k], self.v[k + 1]
            t0 = 0.0 if u <= lo + 1e-7 else self.find(u)[1]
            t1 = 1.0 if w >= hi - 1e-7 else self.find(w)[1]
            a, b = self.segs[k][1], self.segs[k][2]
            a, b = path._between(a, b, t0, t1) if t0 > 0 or t1 < 1 else (list(a[:6]), list(b[:6]))
            if out:
                out[-1][4:6] = a[4:6]
            else:
                out.append([a[0], a[1], a[0], a[1], a[4], a[5]])
            out.append([b[0], b[1], b[2], b[3], b[0], b[1]])
        return out


def _start(c, u):
    """A closed contour that begins at another place."""
    r = _Run(c)
    if u < 1e-6 or u > 1 - 1e-6:
        return c
    us = sorted({0.0, 1.0, u} | {v for v in r.v if abs(v - u) > 1e-6})
    p = r.cut(us)
    i = us.index(u)
    p[0][2:4] = p[-1][2:4]
    p.pop()
    return [True, p[i:] + p[:i]]


def _far(a, b, turn=0.0):
    """How far apart two contours are, point by point, once laid over each other."""
    n = 36
    p, q = [a.spot(i / n) for i in range(n)], [b.spot((i / n + turn) % 1.0) for i in range(n)]
    ca, cb = [sum(v) / n for v in zip(*p)], [sum(v) / n for v in zip(*q)]
    return sum((x[0] - ca[0] - y[0] + cb[0]) ** 2 + (x[1] - ca[1] - y[1] + cb[1]) ** 2 for x, y in zip(p, q))


def _match(a, b):
    """Two contours with points in step."""
    if a[0] != b[0]:            # a ring that opens: it starts and ends in one place
        a, b = ([False, c[1] + [[*c[1][0][:4], *c[1][0][:2]]]] if c[0] else c for c in (a, b))
        for c in (a, b):
            c[1][0][2:4] = c[1][0][0:2]
    if a[0]:
        if _area(a) * _area(b) < 0:
            b = path.reverse(b)
        ra, rb = _Run(a), _Run(b)
        tries = sorted(set(rb.v[:-1]) | {i / 24 for i in range(24)})
        cost = {u: _far(ra, rb, u) * (.92 if u in rb.v else 1) for u in tries}
        b = _start(b, min(cost, key=cost.get))
    elif _far(_Run(a), _Run(path.reverse(b))) < _far(_Run(a), _Run(b)) * .8:
        b = path.reverse(b)
    ra, rb = _Run(a), _Run(b)
    va, vb = ra.v or [0, 1], rb.v or [0, 1]
    if len(va) == len(vb):      # as many corners on both: they pair up in order
        pairs = list(zip(va, vb))
    else:
        # Corners that lie close together along the way become one point. The rest get a partner in between.
        near, used = [(0.0, 0.0)], 0.0
        for u in va[1:-1]:
            w = min((x for x in vb[1:-1] if x > used + 1e-6), key=lambda x: abs(x - u), default=None)
            if w is not None and abs(w - u) < .06 and all(abs(w - u) <= abs(w - o) for o in va[1:-1]):
                near.append((u, w))
                used = w
        near.append((1.0, 1.0))

        def over(u, i, j):
            for p, q in zip(near, near[1:]):
                if p[i] - 1e-9 <= u <= q[i] + 1e-9:
                    d = q[i] - p[i]
                    return p[j] + (q[j] - p[j]) * ((u - p[i]) / d if d > 1e-9 else 0)
            return u
        pairs = sorted(set(near) | {(u, over(u, 0, 1)) for u in va if all(abs(u - p[0]) > 1e-9 for p in near)} |
                       {(over(u, 1, 0), u) for u in vb if all(abs(u - p[1]) > 1e-9 for p in near)})
    p, q = ra.cut([x for x, _ in pairs]), rb.cut([x for _, x in pairs])
    for x in (p, q):
        if a[0]:                # the last point is the first one again
            x[0][2:4] = x[-1][2:4]
            x.pop()
    c, d = [a[0], p], [a[0], q]
    for i, (_, s, t) in enumerate(path.segments(c)):
        _, u, v = path.segments(d)[i]
        if path.is_line(s, t) != path.is_line(u, v):        # a straight side that has to bend needs handles
            for m, n in ((s, t), (u, v)):
                if path.is_line(m, n):
                    x, y = n[0] - m[0], n[1] - m[1]
                    m[4:6] = [m[0] + x / 3, m[1] + y / 3]
                    n[2:4] = [n[0] - x / 3, n[1] - y / 3]
    return c, d


@functools.lru_cache(300)
def pair(a, b):
    """Two path texts as paths whose points correspond."""
    A, B = path.parse(a), path.parse(b)
    if not A or not B:
        return A, B
    size = max(1.0, *(abs(v) for p in (A, B) for v in path.box(p)))
    left, right, out = list(A), list(B), []
    while left and right:
        def cost(x, y):
            p, q, s, t = _center(x), _center(y), abs(_area(x)), abs(_area(y))
            return math.hypot(p[0] - q[0], p[1] - q[1]) / size + abs(math.sqrt(s) - math.sqrt(t)) / size + (x[0] != y[0]) * .5
        x, y = min(((x, y) for x in left for y in right), key=lambda p: cost(*p))
        left.remove(x)
        right.remove(y)
        out.append((x, y))
    dot = lambda c: [c[0], [path.pt(*_center(c)) for _ in c[1]]]
    out = [_match([x[0], [p[:6] for p in x[1]]], [y[0], [p[:6] for p in y[1]]]) for x, y in out]
    out += [(x, dot(x)) for x in left] + [(dot(y), y) for y in right]
    return [p for p, _ in out], [q for _, q in out]


def mix(a, b, t):
    """The path between two path texts."""
    A, B = pair(a, b)
    if not A or not B:
        return A if t < .5 else B
    return [[c[0], [[x + (y - x) * t for x, y in zip(p, q)] for p, q in zip(c[1], d[1])]] for c, d in zip(A, B)]


@functools.lru_cache(600)
def between(shapes, t):
    """Path text for a place in a row of shapes: 0 is the first, 1 the second, 1.5 halfway to the third."""
    last = len(shapes) - 1
    i = min(max(0, math.floor(t)), max(0, last - 1))
    k = t - i
    if last < 1 or k == 0:
        return shapes[i if last else 0]
    return shapes[i + 1] if k == 1 else path.text(mix(shapes[i], shapes[i + 1], k))


def even(p):
    """Path text that always uses the same commands, so browsers can blend it."""
    f = lambda v: f"{round(v, 2) + 0:g}"
    out = []
    for c in p:
        out.append(f"M{f(c[1][0][0])} {f(c[1][0][1])}" + "".join(
            "C" + " ".join(f(v) for v in (a[4], a[5], b[2], b[3], b[0], b[1])) for _, a, b in path.segments(c)) + ("Z" if c[0] else ""))
    return "".join(out)


def steady(c, n=80):
    """A contour with a fixed number of points, evenly spread."""
    p = _Run(c)
    q = p.cut(sorted({0.0, 1.0} | set(p.v))) if p.segs else [path.pt(*c[1][0][:2])] * 2
    r = _Run([False, q])
    s = [r.spot(i / n) for i in range(n + 1)]
    return [c[0], [path.pt(*v) for v in (s[:-1] if c[0] else s)]]
