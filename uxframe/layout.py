"""Auto layout and constraints. Pure Python, no Blender imports.

Widths are solved first (hug bottom-up, fill top-down), then heights, because text
height depends on the final width. Positions come last."""


class Node:
    def __init__(self, **k):
        self.ref = None
        self.kind = 'RECT'
        self.x = self.y = 0.0
        self.w = self.h = 100.0
        self.sx = self.sy = 'FIXED'          # FIXED | HUG | FILL
        self.mode = 'NONE'                    # NONE | ROW | COL
        self.gap = 0.0
        self.wrap = False
        self.scroll = 'NONE'                  # NONE | X | Y | BOTH: content may be larger and is reached by scrolling
        self.min_w = self.max_w = 0.0         # 0 means no limit
        self.pad = (0.0, 0.0, 0.0, 0.0)       # top right bottom left
        self.main = 'START'                   # START CENTER END BETWEEN
        self.cross = 'START'                  # START CENTER END
        self.cx = self.cy = 'START'           # START END CENTER STRETCH SCALE
        self.lw = self.lh = 0.0               # size at the previous layout, for constraints
        self.visible = True
        self.floating = False                 # ignores the parent's auto layout
        self.measure = None                   # text: f(width or None) -> (w, h)
        self.kids = []
        self.__dict__.update(k)

    def flow(self):
        return [k for k in self.kids if k.visible and not k.floating] if self.mode != 'NONE' else []

    def loose(self):
        return [k for k in self.kids if self.mode == 'NONE' or k.floating]


def _clamp(k, v):
    if k.max_w > 0:
        v = min(v, k.max_w)
    return max(v, k.min_w, 1.0)


def _hugs(n, ax):
    return n.kind == 'FRAME' and n.mode != 'NONE' and (n.sx if ax == 'x' else n.sy) == 'HUG' and bool(n.flow())


def _hug_w(n):
    for k in n.kids:
        _hug_w(k)
    if n.kind == 'TEXT' and n.sx == 'HUG':
        n.w = n.measure(None)[0]
        if n.max_w > 0:
            n.w = min(n.w, n.max_w)
    elif _hugs(n, 'x'):
        f = n.flow()
        core = sum(k.w for k in f) + n.gap * (len(f) - 1) if n.mode == 'ROW' else max(k.w for k in f)
        n.w = _clamp(n, core + n.pad[1] + n.pad[3])


def _hug_h(n, loose=False):
    """loose: the parent takes its height from this one, so Fill has nothing to fill yet and starts from the content."""
    own = n.kind == 'FRAME' and n.mode != 'NONE' and bool(n.flow()) and (n.sy == 'HUG' or loose and n.sy == 'FILL')
    for k in n.kids:
        _hug_h(k, own and not k.floating)
    if n.kind == 'TEXT' and n.sy == 'HUG':
        n.h = n.measure(None if n.sx == 'HUG' and not n.max_w else n.w)[1]
    elif loose and n.sy == 'FILL' and n.kind == 'FRAME' and n.mode != 'NONE' and not n.kids:
        n.h = 1.0                   # an empty spacer takes only what is left over
    elif own:
        f = n.flow()
        if n.mode == 'COL':
            core = sum(k.h for k in f) + n.gap * (len(f) - 1)
        else:
            rows = _lines(n)
            core = sum(max(k.h for k in r) for r in rows) + n.gap * (len(rows) - 1)
        n.h = core + n.pad[0] + n.pad[2]


def _lines(n):
    """Rows of a wrapping frame. Everything else is one row."""
    f = n.flow()
    if n.mode != 'ROW' or not n.wrap:
        return [f]
    inner = n.w - n.pad[1] - n.pad[3]
    rows, used = [], 0.0
    for k in f:
        w = max(k.min_w, 1.0) if k.sx == 'FILL' else k.w
        if rows and used + n.gap + w <= inner + .01:
            rows[-1].append(k)
            used += n.gap + w
        else:
            rows.append([k])
            used = w
    return rows


def _share(kids, avail):
    """Split space between Fill layers the way CSS flexbox does, honoring min and max widths."""
    todo = list(kids)
    while todo:
        each = avail / len(todo)
        want = {id(k): _clamp(k, each) for k in todo}
        over = sum(want.values()) - each * len(todo)
        stuck = [k for k in todo if (over > 1e-6 and want[id(k)] > each + 1e-9) or
                 (over < -1e-6 and want[id(k)] < each - 1e-9)]
        if not stuck:
            stuck = todo[:]
        for k in stuck:
            k.w = want[id(k)]
            avail -= k.w
            todo.remove(k)


def _constrain(k, how, pos, size, old, new):
    p, s = getattr(k, pos), getattr(k, size)
    d = new - old
    if how == 'END':
        p += d
    elif how == 'CENTER':
        p += d / 2
    elif how == 'STRETCH':
        s = max(1.0, s + d)
    elif how == 'SCALE' and old > 0:
        p, s = p * new / old, max(1.0, s * new / old)
    setattr(k, pos, p)
    setattr(k, size, s)


def _fill(n, axis):
    x = axis == 'x'
    size, last, mode, con, pos = ('w', 'lw', 'sx', 'cx', 'x') if x else ('h', 'lh', 'sy', 'cy', 'y')
    total = getattr(n, size)
    if n.flow():
        a, b = (n.pad[3], n.pad[1]) if x else (n.pad[0], n.pad[2])
        inner = total - a - b
        rows = _lines(n)
        for row in rows:
            grow = [k for k in row if getattr(k, mode) == 'FILL']
            if not grow:
                continue
            if (n.mode == 'ROW') == x:
                room = inner - sum(getattr(k, size) for k in row if k not in grow) - n.gap * (len(row) - 1)
                if x:
                    _share(grow, room)
                else:
                    for k in grow:
                        k.h = max(1.0, room / len(grow))
            else:
                full = inner if x or not n.wrap else max(k.h for k in row)
                for k in grow:
                    setattr(k, size, _clamp(k, inner) if x else max(1.0, full))
    old = getattr(n, last)
    if old > 0 and abs(old - total) > 1e-4:
        for k in n.loose():
            _constrain(k, getattr(k, con), pos, size, old, total)
    for k in n.kids:
        _fill(k, axis)


def _place(n):
    if n.flow():
        row = n.mode == 'ROW'
        size, csize = ('w', 'h') if row else ('h', 'w')
        a, b = (n.pad[3], n.pad[1]) if row else (n.pad[0], n.pad[2])
        ca, cb = (n.pad[0], n.pad[2]) if row else (n.pad[3], n.pad[1])
        inner = getattr(n, size) - a - b
        rows = _lines(n)
        top = ca
        for f in rows:
            deep = max(getattr(k, csize) for k in f) if n.wrap and row else getattr(n, csize) - ca - cb
            content = sum(getattr(k, size) for k in f)
            gap = n.gap
            if n.main == 'BETWEEN' and len(f) > 1:
                gap = max(gap, (inner - content) / (len(f) - 1))
            free = inner - content - gap * (len(f) - 1)
            if n.scroll in ('X' if row else 'Y', 'BOTH'):
                free = max(0.0, free)       # nobody can scroll to what lies before the start
            p = a + {'CENTER': free / 2, 'END': free}.get(n.main, 0.0)
            for k in f:
                room = deep - getattr(k, csize)
                if n.scroll in ('Y' if row else 'X', 'BOTH'):
                    room = max(0.0, room)
                q = top + {'CENTER': 0.5, 'END': 1.0}.get(n.cross, 0.0) * room
                k.x, k.y = (p, q) if row else (q, p)
                p += getattr(k, size) + gap
            top += deep + n.gap
    for k in n.kids:
        _place(k)
    n.lw, n.lh = n.w, n.h


def solve(root):
    _hug_w(root)
    _fill(root, 'x')
    _hug_h(root)
    _fill(root, 'y')
    _place(root)
    return root
