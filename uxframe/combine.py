"""Combining shapes: union, subtract, intersect and exclude. Curves stay curves.

Every side is cut where outlines cross. A piece belongs to the result's edge when one side of it is inside the
result and the other isn't, so all four operations, holes and self-crossings follow the same rule."""
import functools
import math
import numpy as np
from . import path
from .region import winding

TOL = .003      # points closer than this are the same point, in pixels
EPS = .012      # how far to look to either side of a piece


class _Side:
    """One side of an outline: a line or a cubic curve."""

    def __init__(self, a, b, shape):
        self.p = np.array([(a[0], a[1]), (a[4], a[5]), (b[2], b[3]), (b[0], b[1])], float)
        self.line = path.is_line(a, b)
        self.shape = shape
        self.cuts = [0.0, 1.0]

    def at(self, t):
        t = np.asarray(t, float)[..., None]
        p = self.p
        if self.line:
            return p[0] + (p[3] - p[0]) * t
        u = 1 - t
        return p[0] * u ** 3 + p[1] * 3 * u * u * t + p[2] * 3 * u * t * t + p[3] * t ** 3

    def slope(self, t):
        t = np.asarray(t, float)[..., None]
        p = self.p
        if self.line:
            return (p[3] - p[0]) + 0 * t
        u = 1 - t
        return 3 * u * u * (p[1] - p[0]) + 6 * u * t * (p[2] - p[1]) + 3 * t * t * (p[3] - p[2])

    def turns(self):
        """Where the curve is at its leftmost, rightmost, top and bottom. Between those it can't cross itself."""
        if self.line:
            return []
        out = []
        for k in (0, 1):
            p0, p1, p2, p3 = self.p[:, k]
            r = np.roots([c for c in (-p0 + 3 * p1 - 3 * p2 + p3, 2 * (p0 - 2 * p1 + p2), p1 - p0)]) \
                if abs(-p0 + 3 * p1 - 3 * p2 + p3) > 1e-9 else \
                ([(p0 - p1) / (2 * (p0 - 2 * p1 + p2))] if abs(p0 - 2 * p1 + p2) > 1e-9 else [])
            out += [float(np.real(t)) for t in r if abs(np.imag(t)) < 1e-9 and 1e-4 < np.real(t) < 1 - 1e-4]
        return sorted(out)

    def steps(self, t0, t1, tol):
        if self.line:
            return np.array([t0, t1])
        p = self.p
        d = max(np.hypot(*(p[0] - 2 * p[1] + p[2])), np.hypot(*(p[1] - 2 * p[2] + p[3]))) * (t1 - t0) ** 2
        return np.linspace(t0, t1, int(min(400, max(3, math.ceil(math.sqrt(.75 * d / tol)) + 1))))

    def part(self, t0, t1):
        """Control points of the piece between t0 and t1."""
        if self.line:
            a, b = self.at(t0), self.at(t1)
            return np.array([a, a, b, b])
        a, b, k = self.at(t0), self.at(t1), (t1 - t0) / 3
        return np.array([a, a + self.slope(t0) * k, b - self.slope(t1) * k, b])

    def cut(self, t):
        """Remember a cut, unless it is as good as at an end or at another cut."""
        q = self.at(t)
        # A curve that loops passes the same spot twice, so the way between the two counts as well.
        if not any(np.hypot(*(self.at(c) - q)) < TOL and np.hypot(*(self.at((c + t) / 2) - q)) < 2 * TOL
                   for c in self.cuts):
            self.cuts.append(float(t))


def _refine(a, b, t, s):
    """Newton's method on the crossing of two sides."""
    for _ in range(8):
        d = a.at(t) - b.at(s)
        u, v = a.slope(t), b.slope(s)
        det = -u[0] * v[1] + u[1] * v[0]
        if abs(det) < 1e-4 * math.hypot(*u) * math.hypot(*v) + 1e-12:
            return None         # running alongside each other: shared ends take care of those
        dt = (d[0] * v[1] - d[1] * v[0]) / det
        ds = (u[1] * d[0] - u[0] * d[1]) / det
        t, s = min(1, max(0, t + dt)), min(1, max(0, s + ds))
        if abs(dt) + abs(ds) < 1e-12:
            break
    return (t, s) if np.hypot(*(a.at(t) - b.at(s))) < TOL else None


def _cross(sides):
    """Cut all sides where they meet."""
    pieces = []
    for i, s in enumerate(sides):
        k = [0.0] + s.turns() + [1.0]
        for t0, t1 in zip(k, k[1:]):
            ts = s.steps(t0, t1, .02)
            pieces.append((i, ts, s.at(ts)))
    lo = np.array([q.min(0) for _, _, q in pieces]) - TOL
    hi = np.array([q.max(0) for _, _, q in pieces]) + TOL
    for i, (a, ta, pa) in enumerate(pieces):
        near = np.nonzero((lo[i + 1:] <= hi[i]).all(1) & (hi[i + 1:] >= lo[i]).all(1))[0] + i + 1
        for j in near:
            b, tb, pb = pieces[j]
            if a == b and abs(i - j) == 1 and len(pieces) == 2:
                continue
            p, r = pa[:-1][:, None], np.diff(pa, axis=0)[:, None]
            q, s = pb[:-1][None], np.diff(pb, axis=0)[None]
            w = q - p
            det = r[..., 0] * s[..., 1] - r[..., 1] * s[..., 0]
            with np.errstate(divide='ignore', invalid='ignore'):
                u = (w[..., 0] * s[..., 1] - w[..., 1] * s[..., 0]) / det
                v = (w[..., 0] * r[..., 1] - w[..., 1] * r[..., 0]) / det
                m = (np.abs(det) > 1e-12) & (u >= -.02) & (u <= 1.02) & (v >= -.02) & (v <= 1.02)
            for x, y in zip(*np.nonzero(m)):
                t = ta[x] + (ta[x + 1] - ta[x]) * u[x, y]
                z = tb[y] + (tb[y + 1] - tb[y]) * v[x, y]
                got = _refine(sides[a], sides[b], min(1, max(0, t)), min(1, max(0, z)))
                if got:
                    sides[a].cut(got[0])
                    sides[b].cut(got[1])
    # Corners that rest on another side cut it too. That is also how sides lying on top of each other line up.
    ends = np.unique(np.round(np.array([s.p[k] for s in sides for k in (0, 3)]), 6), axis=0)
    for i, (a, ta, pa) in enumerate(pieces):
        inside = ends[(ends >= lo[i]).all(1) & (ends <= hi[i]).all(1)]
        for e in inside:
            r = np.diff(pa, axis=0)
            u = np.clip(((e - pa[:-1]) * r).sum(1) / np.maximum(1e-18, (r * r).sum(1)), 0, 1)
            k = int(np.argmin(np.hypot(*(pa[:-1] + r * u[:, None] - e).T)))
            t = ta[k] + (ta[k + 1] - ta[k]) * u[k]
            s = sides[a]
            for _ in range(6 if not s.line else 0):
                g = s.slope(t)
                t = min(1, max(0, t + float(((e - s.at(t)) * g).sum() / max(1e-18, (g * g).sum()))))
            if np.hypot(*(s.at(t) - e)) < TOL:
                s.cut(t)


class _Spots:
    """Gives points that are practically the same one number."""

    def __init__(self):
        self.grid, self.at = {}, []

    def __call__(self, q):
        c = (round(q[0] / TOL / 4), round(q[1] / TOL / 4))
        for dx in (0, -1, 1):
            for dy in (0, -1, 1):
                for i in self.grid.get((c[0] + dx, c[1] + dy), ()):
                    if math.hypot(self.at[i][0] - q[0], self.at[i][1] - q[1]) < 2.5 * TOL:
                        return i
        self.grid.setdefault(c, []).append(len(self.at))
        self.at.append((float(q[0]), float(q[1])))
        return len(self.at) - 1


def _wanted(op, inside):
    """inside: one row of booleans per shape."""
    if op == 'UNION':
        return inside.any(0)
    if op == 'INTERSECT':
        return inside.all(0)
    if op == 'SUBTRACT':
        return inside[0] & ~inside[1:].any(0)
    return inside.sum(0) % 2 == 1


def combine(op, shapes):
    """shapes: [(path, rule), ...] back to front. SUBTRACT takes the others away from the first."""
    sides, flats = [], []
    for k, (p, rule) in enumerate(shapes):
        for closed, ps in p:
            c = [True, ps]
            if len(ps) < 2 or len(path.flatten([c])[0][1]) < 3:
                continue
            for _, a, b in path.segments(c):
                s = _Side(a, b, k)
                if np.ptp(s.p, axis=0).max() < TOL / 2:
                    continue
                sides.append(s)
        flats.append((_edges(sides, k, .002), rule))
    if not sides or (op == 'SUBTRACT' and not len(flats[0][0])) or \
            (op == 'INTERSECT' and any(not len(e) for e, _ in flats)):
        return []
    _cross(sides)
    spot = _Spots()
    bits, seen = [], {}
    for i, s in enumerate(sides):
        k = sorted(set(s.cuts) | set(s.turns()))
        for t0, t1 in zip(k, k[1:]):
            q0, m, q1 = s.at(np.array([t0, (t0 + t1) / 2, t1]))
            a, b = spot(q0), spot(q1)
            if a == b and np.hypot(*(m - q0)) < 3 * TOL:
                continue
            # Sides that lie on top of each other count once.
            same = False
            for j in seen.get((min(a, b), max(a, b)), ()):
                o, u0, u1 = sides[bits[j][0]], bits[j][1], bits[j][2]
                near = o.at(np.linspace(u0, u1, 41))
                r = np.diff(near, axis=0)
                u = np.clip(((m - near[:-1]) * r).sum(1) / np.maximum(1e-18, (r * r).sum(1)), 0, 1)
                if np.hypot(*(near[:-1] + r * u[:, None] - m).T).min() < 3 * TOL:
                    same = True
                    break
            if not same:
                seen.setdefault((min(a, b), max(a, b)), []).append(len(bits))
                bits.append((i, t0, t1, a, b))
    if not bits:
        return []
    n = len(bits)
    L, R = _sides_of(op, sides, flats, bits, EPS)
    count = {}
    for (_, _, _, a, b), l, r in zip(bits, L, R):
        if l != r:
            count[a] = count.get(a, 0) + (1 if l else -1)
            count[b] = count.get(b, 0) - (1 if l else -1)
    # Loose ends mean a fold too thin to see from that far. Look again there, much closer.
    again = [k for k in range(n) if L[k] == R[k] and (count.get(bits[k][3]) or count.get(bits[k][4]))]
    if again:
        fine = [(_edges(sides, k, .0002), rule) for k, (_, rule) in enumerate(shapes)]
        l, r = _sides_of(op, sides, fine, [bits[k] for k in again], EPS / 10)
        L[again], R[again] = l, r
    # Pieces run with the inside on the same hand, so holes turn the other way by themselves.
    out = {}
    run = []
    for k, (i, t0, t1, a, b) in enumerate(bits):
        if L[k] == R[k]:
            continue
        run.append((i, t0, t1, a, b, False) if L[k] else (i, t0, t1, b, a, True))
        out.setdefault(run[-1][3], []).append(len(run) - 1)
    return _join(sides, run, out, spot.at)


def _edges(sides, k, tol):
    e = [s.at(s.steps(0, 1, tol)) for s in sides if s.shape == k]
    return np.vstack([np.hstack([q[:-1], q[1:]]) for q in e]) if e else np.zeros((0, 4))


def _sides_of(op, sides, flats, bits, eps):
    """Is the result on the left of each piece, and on the right? Looks in three places and lets them vote."""
    left, right = [], []
    for i, t0, t1, _, _ in bits:
        t = t0 + (t1 - t0) * np.array([.5, .29, .74])
        q, g = sides[i].at(t), sides[i].slope(t)
        g = g / np.maximum(1e-12, np.hypot(*g.T))[:, None]
        nrm = np.stack([-g[:, 1], g[:, 0]], 1) * eps
        left.append(q + nrm)
        right.append(q - nrm)
    pts = np.vstack(left + right)
    inside = np.array([(winding(pts, e) % 2 != 0) if rule == 'EVENODD' else (winding(pts, e) != 0) for e, rule in flats])
    ok = _wanted(op, inside).reshape(2, len(bits), 3)
    return ok[0].sum(1) >= 2, ok[1].sum(1) >= 2


def _heading(sides, r, start):
    """Direction at the start of a piece, or arriving at its end."""
    i, t0, t1, _, _, back = r
    d = (t1 - t0) * .03
    u, v = (t0, t0 + d) if start != back else (t1 - d, t1)
    a, b = sides[i].at(u), sides[i].at(v)
    return math.atan2(b[1] - a[1], b[0] - a[0]) + (math.pi if back else 0)


def _join(sides, run, out, spots):
    # In needle-thin tips a tiny piece can be judged wrongly, which leaves loose ends. Those are bridged.
    count = {}
    for r in run:
        count[r[3]] = count.get(r[3], 0) + 1
        count[r[4]] = count.get(r[4], 0) - 1
    loose = {k for k, r in enumerate(run) if count[r[3]] > 0}
    used = [False] * len(run)
    result = []
    order = sorted(range(len(run)), key=lambda k: k in loose)
    for first in order:
        if used[first]:
            continue
        loop, cur = [], first
        while True:
            used[cur] = True
            loop.append(cur)
            end = run[cur][4]
            if end == run[first][3]:
                break
            c = [k for k in out.get(end, ()) if not used[k]]
            if c:
                h = _heading(sides, run[cur], False)
                cur = max(c, key=lambda k: (_heading(sides, run[k], True) - h + math.pi) % (2 * math.pi))
                continue
            far = lambda k: math.hypot(spots[run[k][3]][0] - spots[end][0], spots[run[k][3]][1] - spots[end][1])
            c = [k for k in loose if not used[k] and far(k) < 2]
            if not c or far(first) < min(map(far, c)):
                break
            cur = min(c, key=far)
        contour = _outline(sides, [run[k] for k in loop], spots)
        if contour:
            result.append(contour)
    return result


def _outline(sides, loop, spots):
    """Put a loop's pieces back together, with as few points as the original had."""
    def same_curve(a, b):
        return a[0] == b[0] and a[5] == b[5] and abs((a[1] - b[2]) if a[5] else (a[2] - b[1])) < 1e-9

    def merge(a, b):
        if same_curve(a, b):
            return (a[0], min(a[1], b[1]), max(a[2], b[2]), a[3], b[4], a[5])
        return ('line', 0, 0, a[3], b[4], False)
    line = lambda r: r[0] == 'line' or sides[r[0]].line
    out = []
    full = []
    for a, b in zip(loop, loop[1:] + loop[:1]):
        full.append(a)
        if a[4] != b[3]:
            full.append(('line', 0, 0, a[4], b[3], False))
    loop = full
    can = lambda a, b: (a[0] != 'line' and b[0] != 'line' and same_curve(a, b)) or \
        (line(a) and line(b) and _flat(spots, a[3], a[4], b[4]))
    for r in loop:
        if out and can(out[-1], r):
            out[-1] = merge(out[-1], r)
        else:
            out.append(r)
    while len(out) > 2 and can(out[-1], out[0]):
        out[0] = merge(out[-1], out[0])
        out.pop()
    pts = []
    for r in out:
        x, y = spots[r[3]]
        if line(r):
            c = [(x, y), (x, y), spots[r[4]], spots[r[4]]]
        else:
            c = sides[r[0]].part(r[1], r[2])
            c = c[::-1] if r[5] else c
            c = [(x, y), tuple(c[1]), tuple(c[2]), spots[r[4]]]
        pts.append(c)
    n = len(pts)
    ps = [[*map(float, pts[i][0]), *map(float, pts[i - 1][2]), *map(float, pts[i][1])] for i in range(n)]
    contour = [True, ps]
    flat = path.flatten([contour])[0][1]
    area = sum(flat[i][0] * flat[(i + 1) % len(flat)][1] - flat[(i + 1) % len(flat)][0] * flat[i][1]
               for i in range(len(flat))) / 2
    return contour if n > 1 and abs(area) > .01 else None


def _flat(spots, a, b, c):
    (x0, y0), (x1, y1), (x2, y2) = spots[a], spots[b], spots[c]
    ux, uy, vx, vy = x1 - x0, y1 - y0, x2 - x1, y2 - y1
    L = math.hypot(x2 - x0, y2 - y0)
    return ux * vx + uy * vy > 0 and L > 0 and abs(ux * vy - uy * vx) / L < TOL


@functools.lru_cache(300)
def text(op, shapes):
    """combine() for path text: shapes is ((path text, rule), ...). Remembers earlier answers."""
    return path.text(combine(op, [(path.parse(d), rule) for d, rule in shapes]))
