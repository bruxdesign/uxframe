"""What a moving box lines up with. Pure Python in canvas pixels, no Blender imports.

A box is (x, y, w, h). A line is (axis, value, from, to, kind): axis 0 stands at an x and runs down, axis 1 sits at a y and runs
across. Kinds: EDGE and CENTER of a layer, MID the middle of the frame around it, GRID a layout column or row, GUIDE a ruler guide."""
import math

EPS = .02
RANK = {'EDGE': 0, 'GUIDE': 0, 'GAP': 1, 'MID': 1, 'CENTER': 2, 'GRID': 2, 'SIZE': 3}


def turned(x, y, w, h, angle):
    """The upright box around a box that is turned around its middle."""
    if abs(angle) < 1e-5:
        return x, y, w, h
    c, s = abs(math.cos(angle)), abs(math.sin(angle))
    ww, hh = w * c + h * s, w * s + h * c
    return x + (w - ww) / 2, y + (h - hh) / 2, ww, hh


def around(boxes):
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return x0, y0, max(b[0] + b[2] for b in boxes) - x0, max(b[1] + b[3] for b in boxes) - y0


def lines_of(box, middle='CENTER'):
    x, y, w, h = box
    return [(0, x, y, y + h, 'EDGE'), (0, x + w, y, y + h, 'EDGE'), (0, x + w / 2, y, y + h, middle),
            (1, y, x, x + w, 'EDGE'), (1, y + h, x, x + w, 'EDGE'), (1, y + h / 2, x, x + w, middle)]


def _fits(kind, f):
    """Edges look for edges and middles for middles. The frame's middle, guides and columns take anything."""
    return kind in {'MID', 'GUIDE', 'GRID'} or (kind == 'CENTER') == (f == .5)


# ---------------------------------------------------------------- equal gaps

def _band(ax, box, others):
    """Boxes beside this one: they share some height with it (or width, for the other axis)."""
    q, t = box[1 - ax], box[3 - ax]
    return sorted((b for b in others if min(q + t, b[1 - ax] + b[3 - ax]) - max(q, b[1 - ax]) > EPS), key=lambda b: (b[ax], b[ax + 2]))


def _gaps(ax, row):
    """[(from, to, box before, box after)] between neighbors in a row."""
    out, end, last = [], None, None
    for b in row:
        if end is not None and b[ax] - end > EPS:
            out.append((end, b[ax], last, b))
        if end is None or b[ax] + b[ax + 2] > end:
            end, last = b[ax] + b[ax + 2], b
    return out


def _gap_moves(ax, box, others, which):
    """Shifts that give this box the same distance to its neighbors as something else has."""
    row = _band(ax, box, others)
    if not row:
        return []
    p, s = box[ax], box[ax + 2]
    mid = p + s / 2
    before = max((b for b in row if b[ax] + b[ax + 2] / 2 < mid), key=lambda b: b[ax] + b[ax + 2], default=None)
    after = min((b for b in row if b[ax] + b[ax + 2] / 2 > mid), key=lambda b: b[ax], default=None)
    lo = before[ax] + before[ax + 2] if before else None
    hi = after[ax] if after else None
    known = {round(b - a, 3) for a, b, _, _ in _gaps(ax, row)}
    out = []
    whole = len(which) > 1
    if whole and before and after and hi - lo - s >= -EPS:
        out.append(lo + (hi - lo - s) / 2 - p)
    for g in known:
        if before and 0 in which:
            out.append(lo + g - p)
        if after and 1 in which:
            out.append(hi - g - s - p)
    return out


def gap_marks(ax, box, others, sides=(0, 1)):
    """The distances to draw: all equal gaps in the row, if one of them touches this box, on its near (0) or far (1) side."""
    row = _band(ax, box, others)
    me = tuple(box)
    gs = _gaps(ax, sorted(row + [me], key=lambda b: (b[ax], b[ax + 2])))
    out = []
    for v in {round(b - a, 1) for a, b, c, d in gs if me == d and 0 in sides or me == c and 1 in sides}:
        same = [g for g in gs if abs(g[1] - g[0] - v) < .06]
        if len(same) > 1:
            for a, b, c, d in same:
                lo, hi = max(c[1 - ax], d[1 - ax]), min(c[1 - ax] + c[3 - ax], d[1 - ax] + d[3 - ax])
                if hi < lo:
                    lo = hi = box[1 - ax] + box[3 - ax] / 2
                out.append(('GAP', ax, a, b, (lo + hi) / 2, b - a))
    return out


# ---------------------------------------------------------------- snapping

def snap(box, lines, others, tol, which=((0, .5, 1), (0, .5, 1)), gaps=True, sizes=False):
    """Returns (dx, dy, marks). which: the parts of the box that may line up on each axis: 0 its start, .5 its middle, 1 its end.
    sizes: the box is being resized by these parts, so it may also get the size of another layer."""
    move = [0.0, 0.0]
    for ax in (0, 1):
        if not which[ax]:
            continue
        p, s = box[ax], box[ax + 2]
        found = [(ln[1] - (p + s * f), RANK[ln[4]]) for ln in lines if ln[0] == ax for f in which[ax] if _fits(ln[4], f)]
        if gaps:
            found += [(d, RANK['GAP']) for d in _gap_moves(ax, box, others, which[ax])]
        if sizes and s > 0:
            grow = 1 if which[ax] == (1,) else -1
            found += [((b[ax + 2] - s) * grow, RANK['SIZE']) for b in others]
        found = [(d, r) for d, r in found if abs(d) <= tol]
        if found:
            near = min(abs(d) for d, _ in found)
            for _, _, d in sorted((r, abs(d), d) for d, r in found if abs(d) <= near + tol * .12):
                trial = _moved(box, d, 0, which, sizes) if ax == 0 else _moved(box, move[0], d, which, sizes)
                if _shown(ax, marks(trial, lines, others, which, gaps, sizes)):
                    move[ax] = d
                    break
    got = marks(_moved(box, *move, which, sizes), lines, others, which, gaps, sizes)
    if move[0] and not _shown(0, got):      # moving up or down took away the reason
        move[0] = 0.0
        got = marks(_moved(box, *move, which, sizes), lines, others, which, gaps, sizes)
    return move[0], move[1], got


def _shown(ax, ms):
    return any(m[1] == ax for m in ms)


def _moved(box, dx, dy, which, sizes):
    now = list(box)
    for ax, d in ((0, dx), (1, dy)):
        if not sizes or which[ax] == (0,):
            now[ax] += d
        if sizes and which[ax] == (0,):
            now[ax + 2] -= d
        elif sizes and which[ax] == (1,):
            now[ax + 2] += d
    return tuple(now)


def marks(box, lines, others, which=((0, .5, 1), (0, .5, 1)), gaps=True, sizes=False):
    """Everything this box lines up with right now, ready to draw."""
    out, seen = [], {}
    for ln in lines:
        ax, v, lo, hi, kind = ln
        if lo == hi:            # a guide without ends of its own
            lo, hi = box[1 - ax], box[1 - ax] + box[3 - ax]
        if any(abs(v - (box[ax] + box[ax + 2] * f)) < EPS and _fits(kind, f) for f in which[ax]):
            a, b = min(lo, box[1 - ax]), max(hi, box[1 - ax] + box[3 - ax])
            k = ax, round(v, 1)
            seen[k] = (min(a, seen[k][0]), max(b, seen[k][1]), v) if k in seen else (a, b, v)
    out += [('LINE', ax, v, a, b) for (ax, _), (a, b, v) in seen.items()]
    for ax in (0, 1):
        if gaps and which[ax]:
            out += gap_marks(ax, box, others, which[ax])
        if sizes and which[ax]:
            same = [b for b in others if abs(b[ax + 2] - box[ax + 2]) < EPS]
            if same:
                out += [('SIZE', ax, b[ax], b[ax] + b[ax + 2], b[1 - ax] + b[3 - ax], b[ax + 2]) for b in [box] + same[:3]]
    return out


def measure(a, b):
    """Distances from box a to box b, as Figma shows them with Alt: [(axis, from, to, at, helper or None)]."""
    out = []
    for ax in (0, 1):
        p, e, q, f = a[ax], a[ax] + a[ax + 2], b[ax], b[ax] + b[ax + 2]
        lo, hi = max(a[1 - ax], b[1 - ax]), min(a[1 - ax] + a[3 - ax], b[1 - ax] + b[3 - ax])
        at = (lo + hi) / 2 if hi > lo else a[1 - ax] + a[3 - ax] / 2
        if a[1 - ax] >= b[1 - ax] - EPS and a[1 - ax] + a[3 - ax] <= b[1 - ax] + b[3 - ax] + EPS:
            at = a[1 - ax] + a[3 - ax] / 2
        # Where the other box doesn't reach this height, a dashed line shows which edge is meant.
        def reach(v):
            y0, y1 = b[1 - ax], b[1 - ax] + b[3 - ax]
            return (1 - ax, y1 if at > y1 else y0, at, v) if not y0 - EPS <= at <= y1 + EPS else None
        if f <= p + EPS:
            pairs = [(f, p, f)]
        elif q >= e - EPS:
            pairs = [(e, q, q)]
        else:
            pairs = [(min(p, q), max(p, q), q), (min(e, f), max(e, f), f)]
        out += [(ax, u, v, at, reach(far)) for u, v, far in pairs if v - u > EPS]
    return out


# ---------------------------------------------------------------- spacing a selection

def groups(ax, boxes):
    """Indexes of boxes that stand above each other, as columns from left to right (or rows from top to bottom)."""
    out = []
    for i in sorted(range(len(boxes)), key=lambda i: (boxes[i][ax], boxes[i][ax + 2])):
        b = boxes[i]
        if out and b[ax] < out[-1][2] - EPS:
            out[-1][0].append(i)
            out[-1][2] = max(out[-1][2], b[ax] + b[ax + 2])
        else:
            out.append([[i], b[ax], b[ax] + b[ax + 2]])
    return out


def spaces(ax, boxes):
    g = groups(ax, boxes)
    return [b[1] - a[2] for a, b in zip(g, g[1:])]


def spread(ax, boxes, gap=None):
    """New starts for every box, so all gaps are the same. Without a gap the outer ones stay where they are."""
    g = groups(ax, boxes)
    if len(g) < 2:
        return [b[ax] for b in boxes]
    if gap is None:
        gap = (g[-1][2] - g[0][1] - sum(q[2] - q[1] for q in g)) / (len(g) - 1)
    out, at = [b[ax] for b in boxes], g[0][1]
    for idx, lo, hi in g:
        for i in idx:
            out[i] += at - lo
        at += hi - lo + gap
    return out


def tidy(boxes):
    """Put boxes that roughly form rows into neat ones. Returns [(x, y)]."""
    rows = []
    for i in sorted(range(len(boxes)), key=lambda i: boxes[i][1] + boxes[i][3] / 2):
        b = boxes[i]
        mid = b[1] + b[3] / 2
        if rows and rows[-1][1] <= mid <= rows[-1][2]:
            rows[-1][0].append(i)
            rows[-1][2] = max(rows[-1][2], b[1] + b[3])
        else:
            rows.append([[i], b[1], b[1] + b[3]])

    def usual(v, other=16):
        v = sorted(q for q in v if q > .5)
        return round(v[len(v) // 2]) if v else other
    for r in rows:
        r[0].sort(key=lambda i: boxes[i][0])
    gx = usual([boxes[b][0] - boxes[a][0] - boxes[a][2] for r in rows for a, b in zip(r[0], r[0][1:])])
    gy = usual([b[1] - a[2] for a, b in zip(rows, rows[1:])], gx)
    out = [None] * len(boxes)
    x0, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
    many = max(len(r[0]) for r in rows)
    wide = [max(boxes[r[0][c]][2] for r in rows if c < len(r[0])) for c in range(many)]
    even = len(rows) > 1 and max(wide) - min(b[2] for b in boxes) < max(wide) * .35      # looks like a grid of equal cells
    for idx, _, _ in rows:
        x = x0
        for c, i in enumerate(idx):
            out[i] = (x, y)
            x += (wide[c] if even else boxes[i][2]) + gx
        y += max(boxes[i][3] for i in idx) + gy
    return out


# ---------------------------------------------------------------- layout guides

def columns(size, n, gap, edge, width=0.0):
    """[(from, to)] of columns or rows. width: 0 shares the room, anything else centers columns of that width."""
    n = max(1, int(n))
    if width > 0:
        at = (size - n * width - (n - 1) * gap) / 2
    else:
        at, width = edge, (size - 2 * edge - (n - 1) * gap) / n
    if width <= 0:
        return []
    return [(at + i * (width + gap), at + i * (width + gap) + width) for i in range(n)]


def read(s):
    """Guides are kept as text: "x120 y40.5"."""
    out = []
    for q in s.split():
        try:
            out.append((0 if q[0] == 'x' else 1, float(q[1:])))
        except ValueError:
            pass
    return out


def write(gs):
    return " ".join(f"{'xy'[ax]}{round(v, 2):g}" for ax, v in gs)
