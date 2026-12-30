"""Fills any outline: curves, holes, crossings and strokes become clean, non-overlapping triangles."""
import functools
import math
import numpy as np
from mathutils import Vector
from mathutils.geometry import delaunay_2d_cdt
from . import path


def winding(points, edges):
    """How many times the edges wind around each point. edges: (n, 4) array of x0, y0, x1, y1."""
    out = np.zeros(len(points), int)
    if not len(edges):
        return out
    x0, y0, x1, y1 = edges.T
    for i in range(0, len(points), 400):
        p = points[i:i + 400]
        px, py = p[:, :1], p[:, 1:]
        side = (x1 - x0) * (py - y0) - (px - x0) * (y1 - y0)
        out[i:i + 400] = (((y0 <= py) & (y1 > py) & (side > 0)).sum(1) - ((y0 > py) & (y1 <= py) & (side < 0)).sum(1))
    return out


def _edges(polys):
    e = [(*p[i], *p[(i + 1) % len(p)]) for p in polys for i in range(len(p)) if len(p) > 1]
    return np.array(e, float).reshape(-1, 4)


def _outer(polys):
    """Edges of touching pieces, without the ones two pieces share."""
    seen = {}
    for p in polys:
        for i in range(len(p)):
            a, b = p[i], p[(i + 1) % len(p)]
            k = (round(a[0], 5), round(a[1], 5)), (round(b[0], 5), round(b[1], 5))
            if k[0] == k[1]:
                continue
            r = (k[1], k[0])
            if seen.get(r):
                seen[r].pop()
            else:
                seen.setdefault(k, []).append((*a, *b))
    return np.array([e for v in seen.values() for e in v], float).reshape(-1, 4)


def triangles(edges, keep):
    """Cut the plane along edges and return (points, triangles) for which keep(centers) is true."""
    if len(edges) < 2:
        return [], []
    ids, verts, links = {}, [], set()
    for x0, y0, x1, y1 in edges:
        k = []
        for x, y in ((x0, y0), (x1, y1)):
            q = (round(x, 4), round(y, 4))
            if q not in ids:
                ids[q] = len(verts)
                verts.append(Vector(q))
            k.append(ids[q])
        if k[0] != k[1]:
            links.add((min(k), max(k)))
    if len(verts) < 3:
        return [], []
    r = delaunay_2d_cdt(verts, sorted(links), [], 0, 1e-5)
    pts = [(v.x, v.y) for v in r[0]]
    if not r[2]:
        return [], []
    tri = np.array([list(f) for f in r[2]], int)
    xy = np.array(pts)[tri]
    area = (
        (xy[:, 1, 0] - xy[:, 0, 0]) * (xy[:, 2, 1] - xy[:, 0, 1]) - (xy[:, 2, 0] - xy[:, 0, 0]) * (xy[:, 1, 1] - xy[:, 0, 1]))
    tri[area < 0] = tri[area < 0][:, ::-1]
    ok = keep(xy.mean(1)) & (np.abs(area) > 1e-9)
    return pts, [tuple(int(v) for v in t) for t in tri[ok]]


def _disc(x, y, r):
    n = max(8, min(64, math.ceil(math.pi / math.acos(max(-1, 1 - .04 / max(r, .05))))))
    return [(x + r * math.cos(2 * math.pi * i / n), y + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _fan(x, y, r, a0, a1):
    n = max(1, math.ceil(abs(a1 - a0) / max(.1, 2 * math.acos(max(-1, 1 - .04 / max(r, .05))))))
    return [(x, y)] + [(x + r * math.cos(a0 + (a1 - a0) * i / n), y + r * math.sin(a0 + (a1 - a0) * i / n))
                       for i in range(n + 1)]


def stroke_pieces(pts, closed, w, cap='BUTT', join='MITER', limit=4.0):
    """Small counter-clockwise polygons that together cover a line. w: its width, or one for every point."""
    n = len(pts)
    hs = [max(.0005, v / 2) for v in w] if hasattr(w, "__len__") else [w / 2] * n
    if len(pts) < 2:
        return [_disc(*pts[0], hs[0])] if cap == 'ROUND' and pts else []
    m = n if closed and n > 2 else n - 1
    closed = m == n
    d, ln = [], []
    for i in range(m):
        a, b = pts[i], pts[(i + 1) % n]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        d.append(((b[0] - a[0]) / L, (b[1] - a[1]) / L))
        ln.append(L)
    left = [[None, None] for _ in range(m)]     # offset from the center line at each segment's start and end
    out = []

    def add(p):
        s = sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p)))
        if abs(s) > 1e-9:
            out.append(p if s > 0 else p[::-1])
    for i in range(m):
        left[i] = [(-d[i][1] * h, d[i][0] * h) for h in (hs[i], hs[(i + 1) % n])]
    for v in range(0 if closed else 1, n if closed else n - 1):
        a, b = (v - 1) % m, v
        dot = d[a][0] * d[b][0] + d[a][1] * d[b][1]
        turn = d[a][0] * d[b][1] - d[a][1] * d[b][0]
        half = math.acos(max(-1, min(1, dot))) / 2
        x, y = pts[v]
        h = hs[v]
        if dot > .966 and h * math.tan(half) < .9 * min(ln[a], ln[b]):
            # Along a curve, neighbors share their ends, so the line has no seams.
            sx, sy = left[a][1][0] + left[b][0][0], left[a][1][1] + left[b][0][1]
            k = h / math.cos(half) / math.hypot(sx, sy)
            left[a][1] = left[b][0] = (sx * k, sy * k)
            continue
        s = -1 if turn > 0 else 1               # the gap opens on the outside of the turn
        pa = (x + left[a][1][0] * s, y + left[a][1][1] * s)
        pb = (x + left[b][0][0] * s, y + left[b][0][1] * s)
        if join == 'ROUND' or dot > .966:
            a0 = math.atan2(pa[1] - y, pa[0] - x)
            a1 = math.atan2(pb[1] - y, pb[0] - x)
            while a1 - a0 > math.pi:
                a1 -= 2 * math.pi
            while a1 - a0 < -math.pi:
                a1 += 2 * math.pi
            add(_fan(x, y, h, a0, a1))
        elif join == 'MITER' and math.cos(half) > 1 / limit:
            k = h / math.cos(half)
            mx, my = pa[0] + pb[0] - 2 * x, pa[1] + pb[1] - 2 * y
            q = math.hypot(mx, my)
            add([(x, y), pa, (x + mx / q * k, y + my / q * k), pb])
        else:
            add([(x, y), pa, pb])
    for i in range(m):
        (ax, ay), (bx, by) = pts[i], pts[(i + 1) % n]
        if not closed and cap == 'SQUARE':
            if i == 0:
                ax, ay = ax - d[i][0] * hs[0], ay - d[i][1] * hs[0]
            if i == m - 1:
                bx, by = bx + d[i][0] * hs[-1], by + d[i][1] * hs[-1]
        (lx, ly), (rx, ry) = left[i]
        # The center points are included so neighboring pieces share whole edges.
        add([(ax + lx, ay + ly), (ax, ay), (ax - lx, ay - ly), (bx - rx, by - ry), (bx, by), (bx + rx, by + ry)])
    if not closed and cap == 'ROUND':
        for (x, y), (dx, dy), h in ((pts[0], (-d[0][0], -d[0][1]), hs[0]), (pts[-1], d[-1], hs[-1])):
            a = math.atan2(dy, dx)
            add(_fan(x, y, h, a - math.pi / 2, a + math.pi / 2))
    return out


def width_at(wide, u):
    """How wide a line is at a place along it, as a share of its weight. wide: (start, middle, end, where the middle is)."""
    a, m, b, at = wide
    at = min(.999, max(.001, at))
    p, q, k = (a, m, u / at) if u < at else (m, b, (u - at) / (1 - at))
    k = min(1, max(0, k))
    return p + (q - p) * k * k * (3 - 2 * k)


def _lines(flat, dash, wide, trim):
    """Lines as they are drawn: [(closed, points, places along the line)], with dashes and unseen ends cut away."""
    out = []
    for closed, pts in flat:
        if len(pts) < 2:
            if not trim or trim[0] < trim[1]:
                out.append((closed, pts, [0.0] * len(pts)))
            continue
        run = pts + pts[:1] if closed else pts
        far = [0.0]
        for a, b in zip(run, run[1:]):
            far.append(far[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        total = far[-1] or 1.0
        q = [(x, y, f / total) for (x, y), f in zip(run, far)]
        if wide:                # enough points for the width to change smoothly
            fine = [q[0]]
            for a, b in zip(q, q[1:]):
                n = max(1, math.ceil((b[2] - a[2]) * 48))
                fine += [tuple(s + (t - s) * i / n for s, t in zip(a, b)) for i in range(1, n + 1)]
            q = fine
        lo, hi = trim or (0.0, 1.0)
        if not dash and lo <= 0 and hi >= 1:
            q = q[:-1] if closed else q
            out.append((closed, [p[:2] for p in q], [p[2] for p in q]))
            continue
        if dash:
            step, i, spans = (dash[0] + dash[1]) / total, 0, []
            while i * step < 1 and i < 5000:
                spans.append((max(lo, i * step), min(hi, i * step + dash[0] / total, 1.0)))
                i += 1
        else:
            spans = [(lo, hi)]
        for a, b in spans:
            if b < a or (b == a and not dash):
                continue
            cut = []
            for p, r in zip(q, q[1:]):
                if r[2] < a or p[2] > b or r[2] - p[2] < 1e-12:
                    continue
                for k in (max(a, p[2]), min(b, r[2])):
                    t = (k - p[2]) / (r[2] - p[2])
                    s = tuple(x + (y - x) * t for x, y in zip(p, r))
                    if not cut or abs(s[0] - cut[-1][0]) + abs(s[1] - cut[-1][1]) > 1e-4:
                        cut.append(s)
            if cut:
                out.append((False, [p[:2] for p in cut], [p[2] for p in cut]))
    return out


@functools.lru_cache(400)
def shape(d, sx, sy, radius, rule, fill, sw, cap, join, at, dash=None, wide=None, trim=None):
    """Triangles for a path's fill and stroke, in the path's own pixels.
    Returns ((points, triangles), (points, triangles)), or None in place of a part that isn't drawn."""
    p = path.round_corners(path.move(path.parse(d), lambda x, y: (x * sx, y * sy)), radius)
    flat = path.flatten(p)
    polys = [q for _, q in flat if len(q) > 2]
    fe = _edges(polys)
    inside = (lambda c: winding(c, fe) % 2 != 0) if rule == 'EVENODD' else (lambda c: winding(c, fe) != 0)
    a = triangles(fe, inside) if fill and len(fe) else None
    b = None
    if sw > 0:
        if not all(c for c, _ in flat):
            at = 'MID'                  # open lines have no inside
        w = sw * (1 if at == 'MID' else 2)
        if wide or trim:
            pieces = [q for c, pts, us in _lines(flat, dash, wide, trim)
                      for q in stroke_pieces(pts, c, [w * width_at(wide, u) for u in us] if wide else w, cap, join)]
        else:
            lines = [q for c, pts in flat for q in path.dashes(pts, c, *dash)] if dash else flat
            pieces = [q for c, pts in lines for q in stroke_pieces(pts, c, w, cap, join)]
        e = _outer(pieces)
        if len(e):
            if at == 'MID':
                b = triangles(e, lambda c: winding(c, e) != 0)
            else:
                want = at == 'IN'
                b = triangles(np.vstack([e, fe]), lambda c: (winding(c, e) != 0) & (inside(c) == want))
    return a, b


def rim(tris):
    """Edges on the outside of a set of triangles, in order around the shape."""
    seen = set()
    for t in tris:
        for i in range(3):
            e = (t[i], t[(i + 1) % 3])
            if (e[1], e[0]) in seen:
                seen.discard((e[1], e[0]))
            else:
                seen.add(e)
    return seen


def loops(edges):
    """Edges (index pairs) joined into closed rounds."""
    nxt = {}
    for i, j in edges:
        nxt.setdefault(i, []).append(j)
    out = []
    while nxt:
        i = next(iter(nxt))
        r = [i]
        while i in nxt:
            j = nxt[i].pop()
            if not nxt[i]:
                del nxt[i]
            if j == r[0]:
                break
            r.append(j)
            i = j
        if len(r) > 2:
            out.append(r)
    return out


def outline(part, tol=.03):
    """The edge of a triangulated part as closed rounds of points, without points a straight line doesn't need."""
    out = []
    for r in loops(rim(part[1])):
        p = [part[0][i] for i in r]
        far = max(range(len(p)), key=lambda i: (p[i][0] - p[0][0]) ** 2 + (p[i][1] - p[0][1]) ** 2)
        keep = _thin(p[:far + 1], tol)[:-1] + _thin(p[far:] + p[:1], tol)[:-1]
        if len(keep) > 2:
            out.append(keep)
    return out


def _thin(p, tol):
    keep, todo = {0, len(p) - 1}, [(0, len(p) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        x, y = p[b][0] - p[a][0], p[b][1] - p[a][1]
        L = math.hypot(x, y)
        d = [abs((q[0] - p[a][0]) * y - (q[1] - p[a][1]) * x) / L if L > 1e-9 else math.hypot(q[0] - p[a][0], q[1] - p[a][1])
             for q in p[a + 1:b]]
        m = max(range(len(d)), key=d.__getitem__)
        if d[m] > tol:
            keep.add(a + 1 + m)
            todo += [(a, a + 1 + m), (a + 1 + m, b)]
    return [p[i] for i in sorted(keep)]


# ---------------------------------------------------------------- solid shapes

def _nearest(points, e):
    """(distance, edge, place on it) of the closest edge for every point."""
    x0, y0, x1, y1 = e.T
    dx, dy = x1 - x0, y1 - y0
    L = np.maximum(dx * dx + dy * dy, 1e-18)
    dist, which, at = np.empty(len(points)), np.empty(len(points), int), np.empty(len(points))
    for i in range(0, len(points), 1500):
        px, py = points[i:i + 1500, :1], points[i:i + 1500, 1:]
        t = np.clip(((px - x0) * dx + (py - y0) * dy) / L, 0, 1)
        d = (px - x0 - t * dx) ** 2 + (py - y0 - t * dy) ** 2
        k = d.argmin(1)
        r = np.arange(len(k))
        dist[i:i + 1500], which[i:i + 1500], at[i:i + 1500] = np.sqrt(d[r, k]), k, t[r, k]
    return dist, which, at


def _creases(rounds, steps):
    """Lines from sharp corners inwards, where the bevels of two sides meet. Without them the fold would look torn."""
    out = []
    for r in rounds:
        n = len(r)
        for i in range(n):
            a, b, c = r[i - 1], r[i], r[(i + 1) % n]
            u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
            p, q = math.hypot(*u), math.hypot(*v)
            if p < 1e-9 or q < 1e-9:
                continue
            u, v = (u[0] / p, u[1] / p), (v[0] / q, v[1] / q)
            if u[0] * v[1] - u[1] * v[0] < .12:         # only where the outline turns inwards enough to fold
                continue
            half = math.sqrt(max(1e-6, (1 + u[0] * v[0] + u[1] * v[1]) / 2))    # share of the way in that counts as distance
            w = v[0] - u[0], v[1] - u[1]
            k = math.hypot(*w)
            at = b
            for d, ring in steps:       # from ring corner to ring corner
                far = d / half
                x, y = b[0] + w[0] / k * far, b[1] + w[1] / k * far
                gap = np.hypot(ring[:, 0] - x, ring[:, 1] - y)
                j = int(gap.argmin())
                if gap[j] > max(.02, far * .06):
                    break
                out.append((*at, *ring[j]))
                at = tuple(ring[j])
    return np.array(out, float).reshape(-1, 4)


@functools.lru_cache(200)
def solid(key, bevel, levels):
    """A shape and its line as one body, ready to be raised.
    levels: how far from the edge the bevel needs points, as shares of its size.
    Returns None or a dict: points, triangles, line (is a triangle part of the line?), dist (from the edge, for every
    point), out (the direction towards the edge at every corner of every triangle), top (is a triangle past the bevel?),
    and rim: [(point, point, is it the line's?, direction, direction)]."""
    fill, line = shape(*key)
    parts = [np.array([(*p[0][i], *p[0][j]) for i, j in rim(p[1])], float).reshape(-1, 4) if p and p[1] else np.empty((0, 4))
             for p in (fill, line)]
    both = np.vstack(parts)
    if not len(both):
        return None
    has = lambda c, e: winding(c, e) != 0
    body = lambda c: has(c, parts[0]) | has(c, parts[1])
    pts, tris = triangles(both, body)
    if not tris:
        return None
    edge = np.array([(*pts[i], *pts[j]) for i, j in rim(tris)], float)
    rounds = [[pts[i] for i in r] for r in loops(rim(tris))]
    if bevel > 0:
        rings, steps = [], []
        for k in levels:
            d = bevel * k
            e = _outer([q for r in rounds for q in stroke_pieces(r, True, 2 * d, 'BUTT', 'ROUND')])
            if len(e):
                mid = (e[:, :2] + e[:, 2:]) / 2
                on = np.zeros(len(e), bool)
                for q in (e[:, :2], e[:, 2:], mid):
                    on |= (_nearest(q, edge)[0] > d - max(2e-3, d * .004)) & body(q)
                # Where two sides meet the raw edges overshoot. Cutting them clean first keeps the final mesh whole.
                rp, rt = triangles(e[on], lambda c, d=d: body(c) & (_nearest(c, edge)[0] > d * .999))
                if rt:
                    rings.append(np.array([(*rp[i], *rp[j]) for i, j in rim(rt)], float))
                    steps.append((d, rings[-1][:, :2]))
        rings.append(_creases(rounds, steps))
        pts, tris = triangles(np.vstack([both, *rings]), body)
    P, T = np.array(pts, float), np.array(tris, int)
    edge = np.array([(*pts[i], *pts[j]) for i, j in rim(tris)], float)
    dist, _, _ = _nearest(P, edge)
    mid = P[T].mean(1)
    # Which way is out: across the closest edge, turning gradually where edges follow a curve.
    way = np.stack([edge[:, 3] - edge[:, 1], edge[:, 0] - edge[:, 2]], 1)
    way /= np.maximum(np.hypot(way[:, 0], way[:, 1]), 1e-12)[:, None]
    ends = {}
    q = lambda x, y: (round(x, 4), round(y, 4))
    for i, (a, b, c, d) in enumerate(edge):
        ends.setdefault(q(a, b), []).append(i)
        ends.setdefault(q(c, d), []).append(i)

    def soft_way(i, k):
        s = sum(way[j] for j in ends[k] if way[j] @ way[i] > .8)
        return s / max(1e-12, math.hypot(*s))
    first = np.array([soft_way(i, q(e[0], e[1])) for i, e in enumerate(edge)])
    last = np.array([soft_way(i, q(e[2], e[3])) for i, e in enumerate(edge)])
    near = (P[T] * .94 + mid[:, None] * .06).reshape(-1, 2)
    d, k, t = _nearest(near, edge)
    g = first[k] * (1 - t)[:, None] + last[k] * t[:, None]
    foot = edge[k, :2] + (edge[k, 2:] - edge[k, :2]) * t[:, None] - near
    corner = ((t <= 0) | (t >= 1)) & (d > 1e-6)
    g[corner] = foot[corner]
    g /= np.maximum(np.hypot(g[:, 0], g[:, 1]), 1e-12)[:, None]
    # In a corner between two bevels the edge that was closest from the triangle's middle decides.
    is_line = has(mid, parts[1]) if len(parts[1]) else np.zeros(len(T), bool)
    where = {q(e[0], e[1]) + q(e[2], e[3]): i for i, e in enumerate(edge)}
    sides = []
    owner = {}
    for n, tri in enumerate(tris):
        for i in range(3):
            owner[tri[i], tri[(i + 1) % 3]] = n
    for i, j in rim(tris):
        n = where[q(*pts[i]) + q(*pts[j])]
        sides.append((i, j, bool(is_line[owner[i, j]]), tuple(first[n]), tuple(last[n])))
    return {'points': pts, 'triangles': tris, 'line': is_line.tolist(), 'dist': dist.tolist(),
            'out': g.reshape(-1, 3, 2).tolist(), 'top': (_nearest(mid, edge)[0] >= bevel - 1e-3).tolist(), 'rim': sides}


@functools.lru_cache(200)
def soft(d, sx, sy, radius, rule, fill, sw, cap, join, at, dash, wide, trim, blur, w, h):
    """A blurred copy of the shape as a grid: (x values, y values, strength array)."""
    a, b = shape(d, sx, sy, radius, rule, fill, sw, cap, join, at, dash, wide, trim)
    m = blur + sw * 2
    step = max(blur / 4, (max(w, h) + 2 * m) / 110, .4)
    xs, ys = np.arange(-m, w + m + step, step), np.arange(-m, h + m + step, step)
    gx, gy = np.meshgrid(xs, ys)
    pts = np.stack([gx.ravel(), gy.ravel()], 1)
    hit = np.zeros(len(pts), bool)
    for part in (a, b):
        if part and part[1]:
            e = np.array([(*part[0][i], *part[0][j]) for i, j in rim(part[1])], float)
            hit |= winding(pts, e) != 0
    g = hit.reshape(gx.shape).astype(float)
    s = blur / 2 / step
    n = max(1, math.ceil(s * 2.6))
    k = np.exp(-.5 * (np.arange(-n, n + 1) / max(s, 1e-3)) ** 2)
    k /= k.sum()
    for ax in (0, 1):
        g = np.apply_along_axis(lambda v: np.convolve(v, k, 'same'), ax, g) if min(g.shape) > 2 * n else g
    return xs.tolist(), ys.tolist(), g


def hit(d, sx, sy, radius, rule, fill, x, y, reach):
    """Is a spot on the shape, or within reach of its line?"""
    p = path.move(path.parse(d), lambda a, b: (a * sx, b * sy))
    if fill:
        polys = [q for _, q in path.flatten(p, .5) if len(q) > 2]
        w = int(winding(np.array([(x, y)], float), _edges(polys))[0])
        if (w % 2 if rule == 'EVENODD' else w) != 0:
            return True
    return path.nearest(p, x, y)[0] <= reach
