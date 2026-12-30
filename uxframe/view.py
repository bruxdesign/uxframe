"""Mouse to canvas conversion, hit testing, snapping, and everything drawn over the viewport."""
import math
import time
import blf
import bpy
import gpu
from bpy_extras import view3d_utils as v3d
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from . import engine, geom, grad, path, region, snapping, typeset

U = engine.U
TOOL_ID = "layerform.canvas"      # saved in files from before the add-on was renamed, so it stays
BLUE, PURPLE, PINK = (.05, .6, 1, 1), (.59, .28, 1, 1), (1, .14, .54, 1)
RED = (1, .3, .2, 1)
state = {'hover': None, 'guides': [], 'marquee': None, 'draft': None, 'edit': None, 'path': None, 'grad': None, 'hint': None, 'bar': -1, 'insert': None, 'busy': False, 'quiet': False,
         'marks': [], 'pull': None, 'measure': False, 'rolls': (), 'say': None, 'grip': None}
BAR = [('SELECT', "Move  V"), ('FRAME', "Frame  F"), ('RECT', "Rectangle  R"), ('ELLIPSE', "Ellipse  O"),
       ('LINE', "Line  L"), ('PEN', "Pen  P"),
       ('TEXT', "Text  T"), ('SNAP', "Snapping"), ('PARTS', "Components  Shift I"), ('FIT', "Zoom to fit  Shift 1"), ('3D', "Flat or 3D view  Tab")]
_handle = None


def active(ctx):
    if not ctx.scene.lf.enabled or ctx.mode != 'OBJECT' or not ctx.workspace:
        return False
    t = ctx.workspace.tools.from_space_view3d_mode('OBJECT', create=False)
    return bool(t) and t.idname == TOOL_ID


# ---------------------------------------------------------------- coordinates

def _ray(ctx, m):
    r, rv = ctx.region, ctx.region_data
    return v3d.region_2d_to_origin_3d(r, rv, m), v3d.region_2d_to_vector_3d(r, rv, m)


def _hit_plane(o, d, z=0.0):
    if abs(d.z) < 1e-6:
        return None
    return o + d * ((z - o.z) / d.z)


def world_px(ctx, m):
    p = _hit_plane(*_ray(ctx, m))
    return (p.x / U, -p.y / U) if p else (0, 0)


def matrix(o):
    """World matrix from current settings; matrix_world lags behind until Blender's next update."""
    mw = o.matrix_basis.copy()
    p = o.parent
    while p:
        mw = p.matrix_basis @ mw
        p = p.parent
    return mw


def local_px(ctx, m, o):
    """Mouse position on the layer's face, in pixels from its top left."""
    a, d = _ray(ctx, m)
    inv = matrix(o).inverted_safe()
    p = _hit_plane(inv @ a, inv.to_3x3() @ d, 0 if o.lf.kind == 'TEXT' else o.lf.depth * U)
    if p is None:
        return (-1e9, -1e9)
    return p.x / U + o.lf.w / 2, o.lf.h / 2 - p.y / U


def to_region(ctx, o, x, y, mw=None):
    lf = o.lf
    z = lf.depth * U * (.5 if lf.kind == 'TEXT' else 1)
    p = (mw or matrix(o)) @ Vector(((x - lf.w / 2) * U, (lf.h / 2 - y) * U, z))
    return v3d.location_3d_to_region_2d(ctx.region, ctx.region_data, p)


def world_to_region(ctx, x, y):
    return v3d.location_3d_to_region_2d(ctx.region, ctx.region_data, Vector((x * U, -y * U, 0)))


def px_size(ctx):
    """Canvas pixels covered by one screen pixel."""
    c = (ctx.region.width / 2, ctx.region.height / 2)
    a, b = world_px(ctx, c), world_px(ctx, (c[0] + 100, c[1]))
    return max(1e-4, math.hypot(a[0] - b[0], a[1] - b[1]) / 100)


def ui():
    return bpy.context.preferences.system.ui_scale


# ---------------------------------------------------------------- hit testing

def _contains(o, x, y, reach=3.0):
    lf = o.lf
    if lf.kind == 'VECTOR':
        far = reach + (lf.stroke_w / 2 if lf.stroke_on else 0)
        k = engine.path_key(lf)
        return -far <= x <= lf.w + far and -far <= y <= lf.h + far and region.hit(*k[:6], x, y, far)
    if not (0 <= x <= lf.w and 0 <= y <= lf.h):
        return False
    if lf.kind == 'ELLIPSE':
        return ((x / lf.w - .5) ** 2 + (y / lf.h - .5) ** 2) <= .25
    return True


def hits(ctx, m, skip=()):
    """Every layer under the mouse, back to front."""
    t = engine.tree(ctx.scene)
    out = []
    cur = ctx.view_layer.objects.active
    inside = set(engine.chain(cur)) if engine.is_layer(cur) and cur.select_get() else set()
    reach = 4 * ui() * px_size(ctx)

    def go(o):
        if o.hide_viewport or o.lf.locked or o in skip:
            return
        ok = _contains(o, *local_px(ctx, m, o), reach)
        if ok:
            out.append(o)
        if engine.is_mix(o) and not ok and o not in inside:
            return          # a hole in a combined shape is a hole, unless you are working inside it
        if ok or not (o.lf.kind == 'FRAME' and o.lf.clip):
            for k in engine.stacked(t.get(o, ())):
                go(k)
    for r in t.get(None, ()):
        go(r)
    return out


def frame_under(ctx, m, skip=()):
    f = [o for o in hits(ctx, m, skip) if o.lf.kind == 'FRAME' and not o.lf.component and not o.lf.src and not o.lf.is_set]
    return f[-1] if f else None


def _solid(o):
    lf = o.lf
    return lf.kind != 'FRAME' or lf.fill_on or lf.stroke_on or lf.image is not None or lf.shader is not None


def pick(ctx, m, deep=False, inward=False):
    """The layer a click selects. Clicks stay at the level you are working on; double-click goes one deeper."""
    label = label_under(ctx, m)
    if label:
        return label
    h = [o for o in hits(ctx, m) if _solid(o)]
    if not h:
        return None
    c = engine.chain(h[-1])
    if deep:
        return c[-1]
    cur = ctx.view_layer.objects.active
    cur = cur if engine.is_layer(cur) and cur.select_get() else None
    if inward and cur in c:
        return c[min(c.index(cur) + 1, len(c) - 1)]
    # A component on the canvas is picked as a whole first; frames let you straight in.
    if (c[0].lf.is_component or c[0].lf.component) and engine.chain(cur)[:1] != c[:1]:
        return c[0]
    if engine.is_mix(c[0]) and cur not in c[1:] and engine.parent_of(cur) not in c:
        return c[0]
    if len(c) == 1:
        kids = any(engine.is_layer(k) for k in c[0].children)
        return None if c[0].lf.kind == 'FRAME' and kids and not inward else c[0]
    if cur:
        for o in reversed(c[1:]):
            if engine.parent_of(o) == engine.parent_of(cur):
                return o
    return c[1]


# ---------------------------------------------------------------- snapping (canvas coordinates)

def box_of(o):
    """The upright box a layer takes up on the canvas."""
    return snapping.turned(*engine.abs_xy(o), o.lf.w, o.lf.h, o.rotation_euler.z)


def seen_area(ctx):
    """The part of the canvas on screen, or None when it is looked at from an angle."""
    if not is_flat(ctx.region_data):
        return None
    (x0, y0), (x1, y1) = world_px(ctx, (0, ctx.region.height)), world_px(ctx, (ctx.region.width, 0))
    return x0, y0, x1 - x0, y1 - y0


def _on_screen(b, area):
    return area is None or (b[0] < area[0] + area[2] and b[0] + b[2] > area[0] and b[1] < area[1] + area[3] and b[1] + b[3] > area[1])


def rails(lf, x=0.0, y=0.0):
    """A frame's layout guides as snapping lines, with its corner at x, y."""
    out = []
    for ax, on, n, gap, rim, width, size, across in ((0, lf.cols_on, lf.cols, lf.cols_gap, lf.cols_edge, lf.cols_w, lf.w, lf.h),
                                                     (1, lf.rows_on, lf.rows, lf.rows_gap, lf.rows_edge, 0, lf.h, lf.w)):
        at, off = (x, y) if ax == 0 else (y, x)
        for a, b in snapping.columns(size, n, gap, rim, width) if on else ():
            out += [(ax, at + a, off, off + across, 'GRID'), (ax, at + b, off, off + across, 'GRID')]
    return out


def targets(ctx, parent, skip, box=None):
    """What a layer in this frame can line up with: (lines, boxes of its neighbors)."""
    s = ctx.scene.lf
    t = engine.tree(ctx.scene)
    area = seen_area(ctx)
    inside = box_of(parent) if parent and parent.lf.scroll != 'NONE' else None      # nothing lines up with what is scrolled away
    lines, boxes = [], []
    if s.snap_layers:
        if parent:
            lines += snapping.lines_of((*engine.abs_xy(parent), parent.lf.w, parent.lf.h), 'MID')
    for o in t.get(parent, ()):
        if o not in skip and o.lf.visible and not o.hide_viewport:
            b = box_of(o)
            if _on_screen(b, area) and _on_screen(b, inside):
                boxes.append(b)
                if s.snap_layers:
                    lines += snapping.lines_of(b)
    ring = engine.chain(parent) if parent else []
    if s.snap_all and ring:
        beside = set(t.get(parent, ()))
        n = 0

        def go(o):
            nonlocal n
            for k in t.get(o, ()):
                if k in skip or k.hide_viewport or not k.lf.visible or n > 600:
                    continue
                if k not in beside and k not in ring:
                    b = box_of(k)
                    if _on_screen(b, area):
                        lines.extend(snapping.lines_of(b))
                        n += 1
                go(k)
        go(ring[0])
    for f in ring:
        x, y = engine.abs_xy(f)
        if s.snap_grid and s.show_grids:
            lines += rails(f.lf, x, y)
            if f.lf.unit_on and box:       # only the squares around the layer matter
                for ax, at in ((0, x), (1, y)):
                    for v in (box[ax], box[ax] + box[ax + 2]):
                        i = round((v - at) / f.lf.unit)
                        lines += [(ax, at + k * f.lf.unit, box[1 - ax], box[1 - ax], 'GRID') for k in (i - 1, i, i + 1)]
        if s.snap_guides and s.rulers:
            lines += [(ax, v + (x, y)[ax], (y, x)[ax], (y + f.lf.h, x + f.lf.w)[ax], 'GUIDE') for ax, v in snapping.read(f.lf.guides)]
    if s.snap_guides and s.rulers:
        lines += [(ax, v, 0, 0, 'GUIDE') for ax, v in snapping.read(s.guides)]
    return lines, boxes


def near(ctx, p, parent, skip=()):
    """A place on the canvas, moved onto an edge or middle that is close by."""
    s = ctx.scene.lf
    if not s.snap:
        return p
    at = (*p, 0, 0)
    lines, others = targets(ctx, parent, set(skip), at)
    dx, dy, marks = snapping.snap(at, [(*q[:4], 'GRID') for q in lines], others, s.snap_reach * ui() * px_size(ctx), ((0,), (0,)), False)
    show(marks)
    return p[0] + dx, p[1] + dy


def show(marks):
    """Remember what to draw. Lines are shared with point editing, which only has those."""
    state['guides'] = [m[1:] for m in marks if m[0] == 'LINE']
    state['marks'] = [m for m in marks if m[0] != 'LINE']


# ---------------------------------------------------------------- rulers and guides

RULER = 20


def ruler_edges(ctx):
    """Where the rulers begin: (left, top) in the region, clear of Blender's own bars."""
    left, top = 0, ctx.region.height
    if ctx.preferences.system.use_region_overlap:
        for r in ctx.area.regions:
            if r.type in {'HEADER', 'TOOL_HEADER'} and r.height > 1 and r.y + r.height / 2 > ctx.region.y + ctx.region.height / 2:
                top = min(top, r.y - ctx.region.y)
            elif r.type == 'TOOLS' and r.width > 1:
                left = max(left, r.x + r.width - ctx.region.x)
    return left, top


def ruler_under(ctx, m):
    """1 over the top ruler, which gives guides that lie, 0 over the left one, else None."""
    if not ctx.scene.lf.rulers or not is_flat(ctx.region_data):
        return None
    left, top = ruler_edges(ctx)
    r = RULER * ui()
    if m[1] > top - r and m[0] > left:
        return 1
    return 0 if left <= m[0] < left + r else None


def all_guides(ctx):
    """[(frame or None, axis, place on the canvas, from, to)]"""
    out = [(None, ax, v, None, None) for ax, v in snapping.read(ctx.scene.lf.guides)]
    for f in engine.tree(ctx.scene).get(None, ()):
        if f.lf.guides and not f.hide_viewport:
            x, y = engine.abs_xy(f)
            out += [(f, ax, v + (x, y)[ax], (y, x)[ax], (y + f.lf.h, x + f.lf.w)[ax]) for ax, v in snapping.read(f.lf.guides)]
    return out


def guide_under(ctx, m):
    if not ctx.scene.lf.rulers or not is_flat(ctx.region_data) or ctx.scene.lf.tool != 'SELECT':
        return None
    p, tol = world_px(ctx, m), 4 * ui() * px_size(ctx)
    for g in all_guides(ctx):
        _, ax, v, lo, hi = g
        if abs(p[ax] - v) <= tol and (lo is None or lo - tol <= p[1 - ax] <= hi + tol):
            return g
    return None


def change_guides(ctx, frame, add=(), drop=()):
    """Canvas places in, frame places stored."""
    home = frame.lf if frame else ctx.scene.lf
    o = engine.abs_xy(frame) if frame else (0, 0)
    have = snapping.read(home.guides)
    for ax, v in drop:
        have = [g for g in have if not (g[0] == ax and abs(g[1] - (v - o[ax])) < .01)]
    home.guides = snapping.write(have + [(ax, v - o[ax]) for ax, v in add])


# ---------------------------------------------------------------- spacing a selection by hand

def spacing_grips(ctx):
    """Handles between evenly spaced layers: [(axis, number, place along, place across, gap)]"""
    s = [o for o in engine.selected(ctx) if not o.lf.src]
    if len(s) < 3 or len({engine.parent_of(o) for o in s}) > 1 or ctx.scene.lf.tool != 'SELECT':
        return []
    p = engine.parent_of(s[0])
    if p and p.lf.mode != 'NONE' and not all(o.lf.floating for o in s):
        return []
    boxes = [box_of(o) for o in s]
    whole = snapping.around(boxes)
    out = []
    for ax in (0, 1):
        g = snapping.groups(ax, boxes)
        gaps = [b[1] - a[2] for a, b in zip(g, g[1:])]
        if len(gaps) > 1 and max(gaps) - min(gaps) < .6 and min(gaps) > -.01 or len(gaps) == 1 and len(s) > 3 and gaps[0] > 0:
            for i, (a, b) in enumerate(zip(g, g[1:])):
                out.append((ax, i, (a[2] + b[1]) / 2, whole[1 - ax] + whole[3 - ax] / 2, sum(gaps) / len(gaps)))
    return out


def spacing_under(ctx, m):
    for g in spacing_grips(ctx):
        p = world_to_region(ctx, *((g[2], g[3]) if g[0] == 0 else (g[3], g[2])))
        if p and abs(p.x - m[0]) < (7 if g[0] == 0 else 14) * ui() and abs(p.y - m[1]) < (14 if g[0] == 0 else 7) * ui():
            return g
    return None


def turn_under(ctx, m):
    """Just outside a corner of the selected layer, where it can be turned."""
    s = engine.selected(ctx)
    if len(s) != 1 or s[0].lf.src or s[0].lf.locked or ctx.scene.lf.tool != 'SELECT' or engine.parent_of(s[0]) is None and s[0].lf.kind == 'FRAME':
        return None
    o = s[0]
    x, y = local_px(ctx, m, o)
    if -1 <= x <= o.lf.w + 1 and -1 <= y <= o.lf.h + 1:
        return None
    near = min(((Vector(m) - c).length, i) for i, c in enumerate(corners(ctx, o) or [Vector((1e6, 1e6))]))
    return near[1] if 7 * ui() < near[0] < 22 * ui() else None


# ---------------------------------------------------------------- scroll bars

def scrollers(ctx, m=None):
    """Names of the frames that show their scroll bars: around the selection and under the mouse."""
    own = {p for o in ctx.selected_objects if engine.is_layer(o) for p in engine.chain(o)}
    own |= set(hits(ctx, m)) if m else set()
    return tuple(sorted(o.name for o in own if (o.lf.far_x or o.lf.far_y) and not o.hide_viewport))


def scroll_bars(ctx, o):
    """[(axis, from, to, place across, distance the bar can travel)] in the frame's own pixels."""
    lf, k = o.lf, px_size(ctx) * ui()
    now, out = engine.roll(o), []
    for ax, far, size, across in ((0, lf.far_x, lf.w, lf.h), (1, lf.far_y, lf.h, lf.w)):
        room = size - 20 * k
        if not far or room < 30 * k:
            continue
        part = max(24 * k, room * size / (size + far))
        a = 10 * k + now[ax] / far * (room - part)
        out.append((ax, a, a + part, across - 7 * k, room - part))
    return out


def scroll_under(ctx, m):
    if ctx.scene.lf.tool != 'SELECT':
        return None
    for name in reversed(scrollers(ctx, m)):
        o = ctx.scene.objects.get(name)
        p, k = local_px(ctx, m, o), px_size(ctx) * ui()
        for ax, a, b, at, room in scroll_bars(ctx, o):
            if a - 4 * k <= p[ax] <= b + 4 * k and abs(p[1 - ax] - at) <= 6 * k and room > 0:
                return 'ROLL', name, ax
    return None


def _draw_scroll_bars(ctx):
    for name in set(scrollers(ctx)) | set(state['rolls']):
        o = ctx.scene.objects.get(name)
        if o is None or not engine.is_layer(o) or o.hide_viewport:
            continue
        mw = matrix(o)
        for ax, a, b, at, _ in scroll_bars(ctx, o):
            p, q = (to_region(ctx, o, *((v, at) if ax == 0 else (at, v)), mw) for v in (a, b))
            if p and q:
                hot = state['grip'] == ('ROLL', name, ax)
                _line([p, q], (1, 1, 1, .85), 8 if hot else 6)
                _line([p, q], (.2, .2, .23, .95) if hot else (.42, .42, .46, .95), 6 if hot else 4)


# ---------------------------------------------------------------- drawing

def _tris(pts, col):
    if len(pts) < 3:
        return
    gpu.state.blend_set('ALPHA')      # drawing text in between changes it
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    b = batch_for_shader(sh, 'TRIS', {"pos": pts}, indices=[(0, i, i + 1) for i in range(1, len(pts) - 1)])
    sh.bind()
    sh.uniform_float("color", col)
    b.draw(sh)


def _line(pts, col, width=1.5, closed=False):
    if closed:
        pts = list(pts) + [pts[0]]
    pts = [(p[0], p[1], 0) for p in pts]
    gpu.state.blend_set('ALPHA')      # drawing text in between changes it
    sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
    b = batch_for_shader(sh, 'LINE_STRIP', {"pos": pts})
    sh.bind()
    vp = gpu.state.viewport_get()
    sh.uniform_float("viewportSize", (vp[2], vp[3]))
    sh.uniform_float("lineWidth", width * ui())
    sh.uniform_float("color", col)
    b.draw(sh)


def _box(x, y, w, h, r, col, border=None):
    pts = [(px + x + w / 2, py + y + h / 2) for px, py in geom.dedupe(geom.rrect(w, h, (r,) * 4, seg=8))]
    _tris(pts, col)
    _line(pts, border or col, .5 if border is None else 1, True)


def _text(s, x, y, size, col, center=False):
    f = typeset._face(typeset.FONTS + "/Inter-500.woff2")
    blf.size(f, size * ui())
    if center:
        x -= blf.dimensions(f, s)[0] / 2
    blf.position(f, round(x), round(y), 0)
    blf.color(f, *col)
    blf.draw(f, s)


def _text_w(s, size):
    f = typeset._face(typeset.FONTS + "/Inter-500.woff2")
    blf.size(f, size * ui())
    return blf.dimensions(f, s)[0]


def corners(ctx, o):
    mw = matrix(o)
    w, h = o.lf.w, o.lf.h
    c = [to_region(ctx, o, *p, mw) for p in ((0, 0), (w, 0), (w, h), (0, h))]
    return None if any(p is None for p in c) else c


HANDLES = ((0, 0), (.5, 0), (1, 0), (1, .5), (1, 1), (.5, 1), (0, 1), (0, .5))


def handle_under(ctx, m):
    s = engine.selected(ctx)
    if len(s) != 1 or s[0].lf.src or s[0].lf.locked or ctx.scene.lf.tool != 'SELECT':
        return None
    c = corners(ctx, s[0])
    if not c:
        return None
    tol = 7 * ui()
    p = Vector(m)
    for f in ((0, 0), (1, 0), (1, 1), (0, 1)):
        q = to_region(ctx, s[0], f[0] * s[0].lf.w, f[1] * s[0].lf.h)
        if (q - p).length <= tol:
            return f
    # Anywhere along an edge works, not only its midpoint. Small layers keep room to be dragged.
    size = min((c[1] - c[0]).length, (c[3] - c[0]).length)
    tol = min(4 * ui(), size / 6)
    for (a, b), f in (((0, 1), (.5, 0)), ((1, 2), (1, .5)), ((2, 3), (.5, 1)), ((3, 0), (0, .5))):
        d = c[b] - c[a]
        t = (p - c[a]).dot(d) / max(1e-6, d.length_squared)
        if 0 <= t <= 1 and (c[a] + d * t - p).length <= tol:
            return f
    return None


def _labels(ctx):
    for o in engine.tree(ctx.scene).get(None, ()):
        if o.lf.kind == 'FRAME' and not o.hide_viewport:
            p = to_region(ctx, o, 0, 0)
            if p:
                yield o, p.x, p.y + 7 * ui(), _text_w(engine.title(o), 11)


def label_under(ctx, m):
    for o, x, y, w in _labels(ctx):
        if x - 3 <= m[0] <= x + w + 3 and y - 5 * ui() <= m[1] <= y + 13 * ui():
            return o
    return None


def bar_rects(ctx):
    s = 34 * ui()
    n = len(BAR)
    # The sidebar floats over the viewport, so center the bar in what is left.
    side = sum(r.width for r in ctx.area.regions if r.type in {'UI'} and r.width > 1) \
        if ctx.preferences.system.use_region_overlap else 0
    x = (ctx.region.width - side - n * s) / 2
    return [(x + i * s, 16 * ui(), s, s) for i in range(n)]


def bar_under(ctx, m):
    for i, (x, y, w, h) in enumerate(bar_rects(ctx)):
        if x <= m[0] <= x + w and y <= m[1] <= y + h:
            return i
    return -1


def _icon(kind, cx, cy, col):
    k = ui()
    P = lambda pts: [(cx + x * k, cy + y * k) for x, y in pts]
    if kind == 'SELECT':
        pts = P([(-5, 7), (7, -1), (1.2, -2.2), (-2, -7)])
        _tris(pts, col)
        _line(pts, col, 1, True)
    elif kind == 'FRAME':
        for a, b in (((-4, -8), (-4, 8)), ((4, -8), (4, 8)), ((-8, -4), (8, -4)), ((-8, 4), (8, 4))):
            _line(P([a, b]), col, 1.4)
    elif kind == 'RECT':
        _line(P([(-7, -6), (7, -6), (7, 6), (-7, 6)]), col, 1.4, True)
    elif kind == 'ELLIPSE':
        _line(P(geom.ellipse(14, 14, n=32)), col, 1.4, True)
    elif kind == 'PARTS':
        for x, y in ((-4, 0), (4, 0), (0, 4), (0, -4)):
            _line(P([(x - 3, y), (x, y + 3), (x + 3, y), (x, y - 3)]), col, 1.3, True)
    elif kind == 'LINE':
        _line(P([(-6, -6), (6, 6)]), col, 1.4)
    elif kind == 'PEN':
        _line(P([(-7, -7), (-4.5, 2), (1.5, 6.5), (6.5, 1.5), (2, -4.5)]), col, 1.4, True)
        _line(P([(-7, -7), (-.5, -.5)]), col, 1.2)
        _tris(P(geom.ellipse(3.6, 3.6, n=12)), col)
    elif kind == 'TEXT':
        _line(P([(-6, 3.5), (-6, 6.5), (6, 6.5), (6, 3.5)]), col, 1.4)
        _line(P([(0, 6.5), (0, -7)]), col, 1.4)
        _line(P([(-2.5, -7), (2.5, -7)]), col, 1.4)
    elif kind == 'SNAP':
        on = bpy.context.scene.lf.snap
        col = col if on else (*col[:3], .4)
        arc = lambda q: [(q * math.cos(a), -1 + q * math.sin(a)) for a in (math.pi + math.pi * i / 12 for i in range(13))]
        shape = [(-7, 7), (-7, -1), *arc(7), (7, 7), (3, 7), (3, -1), *arc(3)[::-1], (-3, 7)]
        _line(P(shape), col, 1.3, True)
        for x in (-7, 3):
            _line(P([(x, 3.6), (x + 4, 3.6)]), col, 1.3)
        if not on:
            _line(P([(-8, -8), (8, 8)]), (1, 1, 1, .85), 1.4)
    elif kind == 'FIT':
        for sx, sy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            _line(P([(3 * sx, 7 * sy), (7 * sx, 7 * sy), (7 * sx, 3 * sy)]), col, 1.4)
    elif kind == '3D':
        _line(P([(0, 8), (7, 4), (7, -4), (0, -8), (-7, -4), (-7, 4)]), col, 1.4, True)
        _line(P([(-7, 4), (0, 0), (7, 4)]), col, 1.4)
        _line(P([(0, 0), (0, -8)]), col, 1.4)


def _draw_bar(ctx):
    r = bar_rects(ctx)
    k = ui()
    if state['hint']:
        tw = _text_w(state['hint'], 11)
        mid = r[0][0] + r[0][2] * len(r) / 2
        _box(mid - tw / 2 - 12 * k, r[0][1] + r[0][3] + 16 * k, tw + 24 * k, 26 * k, 7 * k, (.17, .17, .18, 1), (.28, .28, .3, 1))
        _text(state['hint'], mid, r[0][1] + r[0][3] + 25 * k, 11, (1, 1, 1, 1), True)
    x, y, s, _ = r[0]
    _box(x - 5 * k, y - 5 * k, s * len(r) + 10 * k, s + 10 * k, 11 * k, (.17, .17, .18, 1), (.28, .28, .3, 1))
    for i, ((bx, by, w, h), (kind, tip)) in enumerate(zip(r, BAR)):
        on = kind == ctx.scene.lf.tool or (kind == '3D' and not is_flat(ctx.region_data))
        if on:
            _box(bx + 2 * k, by + 2 * k, w - 4 * k, h - 4 * k, 7 * k, BLUE)
        elif state['bar'] == i:
            _box(bx + 2 * k, by + 2 * k, w - 4 * k, h - 4 * k, 7 * k, (.26, .26, .28, 1))
        _icon(kind, bx + w / 2, by + h / 2, (1, 1, 1, 1 if on else .85))
        if state['bar'] == i:
            tw = _text_w(tip, 11)
            _box(bx + w / 2 - tw / 2 - 8 * k, by + h + 14 * k, tw + 16 * k, 22 * k, 5 * k, (.17, .17, .18, 1), (.28, .28, .3, 1))
            _text(tip, bx + w / 2, by + h + 21 * k, 11, (1, 1, 1, 1), True)


def _pill(s, x, y, col):
    w = _text_w(s, 10.5) + 10 * ui()
    h = 16 * ui()
    _box(x - w / 2, y - h / 2, w, h, 4 * ui(), col)
    _text(s, x, y - 4 * ui(), 10.5, (1, 1, 1, 1), True)


def _bar(ctx, ax, a, b, at, col, say=None, off=0.0, ticks=True):
    """A distance with little end marks and its number. off: moved aside by this many screen pixels."""
    p, q = (world_to_region(ctx, *((v, at) if ax == 0 else (at, v))) for v in (a, b))
    if not p or not q:
        return
    d = Vector((0, -off)) if ax == 0 else Vector((off, 0))
    p, q = p + d, q + d
    _line([p, q], col, 1)
    t = Vector((0, 4 * ui())) if ax == 0 else Vector((4 * ui(), 0))
    for e in (p, q) if ticks else ():
        _line([e - t, e + t], col, 1)
    if say:
        mid = (p + q) / 2
        room = (q - p).length
        if ax == 0:
            _pill(say, mid.x, mid.y - (13 * ui() if room < _text_w(say, 10.5) + 18 * ui() else 0), col)
        else:
            _pill(say, mid.x + ((_text_w(say, 10.5) / 2 + 10 * ui()) if room < 24 * ui() else 0), mid.y, col)


def _num(v):
    return f"{round(v, 1):g}"


def _draw_marks(ctx):
    for kind, ax, a, b, at, v in state['marks']:
        if kind == 'GAP':
            _bar(ctx, ax, a, b, at, PINK, _num(v))
        elif kind == 'SIZE':
            _bar(ctx, ax, a, b, at, PINK, None, 9 * ui())       # the size itself is on the layer's label


def _draw_measure(ctx, sel):
    """Alt shows how far the selection is from what the mouse is over, or from the frame around it."""
    s = engine.selected(ctx)
    h = state['hover']
    if not s or state['busy']:
        return
    if h is None or h in s or any(p in s for p in engine.chain(h)):
        h = engine.parent_of(s[0])
    if h is None:
        return
    mine, other = snapping.around([box_of(o) for o in s]), box_of(h)
    c = [world_to_region(ctx, *q) for q in ((other[0], other[1]), (other[0] + other[2], other[1]), (other[0] + other[2], other[1] + other[3]),
                                            (other[0], other[1] + other[3]))]
    if all(c):
        _line(c, RED, 1.2, True)
    for ax, a, b, at, reach in snapping.measure(mine, other):
        if reach:
            _dashes(ctx, *reach)
        _bar(ctx, ax, a, b, at, RED, _num(b - a), ticks=False)


def _dashes(ctx, ax, a, b, at):
    p, q = (world_to_region(ctx, *((v, at) if ax == 0 else (at, v))) for v in (a, b))
    if p and q:
        n = max(1, int((q - p).length / (6 * ui())))
        for i in range(0, min(n, 400), 2):
            _line([p.lerp(q, i / n), p.lerp(q, min(1, (i + 1) / n))], RED, 1)


def _draw_grids(ctx):
    """Columns, rows and square grids of the frames that have them."""
    tint, thin = (1, .25, .25, .09), (1, .25, .25, .22)
    for o in ctx.scene.objects:
        lf = o.lf
        if lf.kind != 'FRAME' or not (lf.cols_on or lf.rows_on or lf.unit_on) or o.hide_viewport:
            continue
        mw = matrix(o)
        R = lambda x, y: to_region(ctx, o, x, y, mw)
        if lf.unit_on:
            a, b = R(0, 0), R(lf.unit, 0)
            if a and b and (b - a).length >= 4 * ui():
                seg = []
                for ax, size, other in ((0, lf.w, lf.h), (1, lf.h, lf.w)):
                    for i in range(1, min(1000, math.ceil(size / lf.unit))):
                        v = i * lf.unit
                        p, q = (R(v, 0), R(v, other)) if ax == 0 else (R(0, v), R(other, v))
                        if p and q and (0 <= p.x <= ctx.region.width or ax):
                            seg += [(p.x, p.y), (q.x, q.y)]
                if seg:
                    gpu.state.blend_set('ALPHA')
                    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
                    batch = batch_for_shader(sh, 'LINES', {"pos": seg})
                    sh.bind()
                    sh.uniform_float("color", thin)
                    batch.draw(sh)
        for on, n, gap, rim, width, size, across, ax in ((lf.cols_on, lf.cols, lf.cols_gap, lf.cols_edge, lf.cols_w, lf.w, lf.h, 0),
                                                         (lf.rows_on, lf.rows, lf.rows_gap, lf.rows_edge, 0, lf.h, lf.w, 1)):
            for a, b in snapping.columns(size, n, gap, rim, width) if on else ():
                c = [R(*q) for q in (((a, 0), (b, 0), (b, across), (a, across)) if ax == 0 else ((0, a), (across, a), (across, b), (0, b)))]
                if all(c):
                    _tris(c, tint)


def _nice(px):
    """The distance between numbers on a ruler, so they stay readable at any zoom."""
    want = 62 * ui() * px
    for k in (1, 2, 5, 10, 25, 50, 100, 200, 250, 500, 1000, 2500, 5000, 10000, 50000):
        if k >= want:
            return k
    return 100000


def _draw_rulers(ctx, sel):
    k = ui()
    left, top = ruler_edges(ctx)
    r = RULER * k
    W, area, px = ctx.region.width, seen_area(ctx), px_size(ctx)
    if not area:
        return
    # Guides first, so the rulers cover their ends.
    pull = state['pull']
    for f, ax, v, lo, hi in all_guides(ctx):
        if ax == 0:
            p, q = world_to_region(ctx, v, lo if lo is not None else area[1]), world_to_region(ctx, v, hi if hi is not None else area[1] + area[3])
        else:
            p, q = world_to_region(ctx, lo if lo is not None else area[0], v), world_to_region(ctx, hi if hi is not None else area[0] + area[2], v)
        if p and q:
            _line([p, q], RED, 1.6 if state['grip'] == ('GUIDE', f, ax, v) else 1)
    roots = {engine.chain(o)[0] for o in sel}
    home = engine.abs_xy(next(iter(roots))) if len(roots) == 1 else (0, 0)
    back, ink, faint = (.11, .11, .115, 1), (.72, .72, .74, 1), (.4, .4, .42, 1)
    _tris([(left, top - r), (W, top - r), (W, top), (left, top)], back)
    _tris([(left, 0), (left + r, 0), (left + r, top), (left, top)], back)
    if sel:
        b = snapping.around([box_of(o) for o in sel])
        p, q = world_to_region(ctx, b[0], b[1]), world_to_region(ctx, b[0] + b[2], b[1] + b[3])
        if p and q:
            x0, x1, y0, y1 = max(p.x, left + r), max(q.x, left + r), min(p.y, top - r), min(q.y, top - r)
            _tris([(x0, top - r), (x1, top - r), (x1, top), (x0, top)], BLUE[:3] + (.28,))
            _tris([(left, y1), (left + r, y1), (left + r, y0), (left, y0)], BLUE[:3] + (.28,))
    step = _nice(px)
    small = step / (5 if step not in (2, 25, 250, 2500) else 4 if step == 2 else 5)
    for ax in (0, 1):
        i = math.ceil((area[ax] - home[ax]) / small)
        while home[ax] + i * small < area[ax] + area[ax + 2]:
            v = i * small
            p = world_to_region(ctx, *((home[0] + v, 0) if ax == 0 else (0, home[1] + v)))
            i += 1
            if p is None:
                break
            big = abs(v / step - round(v / step)) < 1e-6
            if ax == 0 and p.x > left + r:
                _line([(p.x, top - r), (p.x, top - r + (r * .45 if big else r * .22))], faint, 1)
                if big:
                    _text(f"{v:g}", p.x + 3 * k, top - r + 8 * k, 9, ink)
            elif ax == 1 and p.y < top - r:
                _line([(left + r, p.y), (left + r - (r * .45 if big else r * .22), p.y)], faint, 1)
                if big:
                    f = typeset._face(typeset.FONTS + "/Inter-500.woff2")
                    blf.enable(f, blf.ROTATION)
                    blf.rotation(f, math.pi / 2)
                    _text(f"{v:g}", left + r - 8 * k, p.y + 3 * k, 9, ink)
                    blf.disable(f, blf.ROTATION)
    _tris([(left, top - r), (left + r, top - r), (left + r, top), (left, top)], back)
    _line([(left + r, 0), (left + r, top - r), (W, top - r)], (.2, .2, .21, 1), 1)
    if pull:
        ax, v = pull[0], pull[1]
        p = world_to_region(ctx, *((v, area[1]) if ax == 0 else (area[0], v)))
        if p:
            _line([(p.x, 0), (p.x, top)] if ax == 0 else [(left, p.y), (W, p.y)], RED, 1.4)
            say = _num(v - pull[2][ax])
            _pill(say, *((p.x + _text_w(say, 10.5) / 2 + 9 * k, top - r - 14 * k) if ax == 0 else (left + r + _text_w(say, 10.5) / 2 + 9 * k, p.y - 12 * k)), RED)


def is_flat(rv):
    v = rv.view_rotation @ Vector((0, 0, 1))
    return v.z > .99999


def _tint(o):
    return PURPLE if any(p.lf.is_component or p.lf.component or p.lf.is_set for p in engine.chain(o)) else BLUE


def _badge(o):
    def f(v, mode):
        return f"{round(v, 1):g}" + {'HUG': " Hug", 'FILL': " Fill"}.get(mode, "")
    return f"{f(o.lf.w, o.lf.sx)} × {f(o.lf.h, o.lf.sy)}"


def draw():
    ctx = bpy.context
    if state['quiet'] or not ctx.region_data or not active(ctx):
        return
    # Undo can delete layers that are still referenced here.
    for k in ('hover', 'edit'):
        try:
            state[k] and state[k].name
        except ReferenceError:
            state[k] = None
    try:
        state['path'] and state['path']['o'].name
    except ReferenceError:
        state['path'] = None
    try:
        state['grad'] and state['grad']['o'].name
    except ReferenceError:
        state['grad'] = None
    busy = state['edit'] or state['path'] or state['grad']
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    k = ui()
    sel = [o for o in ctx.selected_objects if engine.is_layer(o)]
    if ctx.scene.lf.show_grids:
        _draw_grids(ctx)
    for o, x, y, w in _labels(ctx):
        _text(engine.title(o), x, y, 11, _tint(o) if o in sel or (_tint(o) == PURPLE and not o.lf.bp) else (.55, .55, .57, 1))
    h = state['hover']
    if h and h not in sel and h.name in ctx.scene.objects and not busy:
        c = corners(ctx, h)
        if c:
            _line(c, _tint(h), 2, True)
    for o in sel:
        c = corners(ctx, o) if not state['path'] else None
        if c:
            _line(c, _tint(o), 1.2, True)
    for g in {g for o in sel for g in engine.chain(o) if engine.is_mix(g)}:
        _draw_parts(ctx, g, sel)
    if ctx.scene.lf.tab == 'WEB':
        _links(ctx, sel)
    top = engine.selected(ctx) if sel else []
    if len(top) == 1 and not busy:
        o = top[0]
        c = corners(ctx, o)
        if c:
            col = _tint(o)
            if not o.lf.src:
                for p in c:
                    s = 4 * k
                    _box(p.x - s, p.y - s, 2 * s, 2 * s, 1, (1, 1, 1, 1), col)
            low = min(p.y for p in c)
            mid = (min(p.x for p in c) + max(p.x for p in c)) / 2
            s = state['say'] if state['say'] and not state['draft'] else _badge(o)
            w = _text_w(s, 11) + 12 * k
            if any(m[0] == 'SIZE' and m[1] == 0 for m in state['marks']) and not state['draft']:
                low -= 9 * k
            _box(mid - w / 2, low - 26 * k, w, 19 * k, 4 * k, col)
            _text(s, mid, low - 20 * k, 11, (1, 1, 1, 1), True)
    for ax, v, a, b in state['guides']:
        p = world_to_region(ctx, *((v, a) if ax == 0 else (a, v)))
        q = world_to_region(ctx, *((v, b) if ax == 0 else (b, v)))
        if p and q:
            _line([p, q], PINK, 1)
    _draw_marks(ctx)
    if not busy and not state['busy']:
        hot = state['grip'] if isinstance(state['grip'], tuple) and state['grip'][0] in (0, 1) else None
        for g in spacing_grips(ctx) if len(sel) > 2 else ():
            p = world_to_region(ctx, *((g[2], g[3]) if g[0] == 0 else (g[3], g[2])))
            if p:
                d = Vector((0, 8 * k)) if g[0] == 0 else Vector((8 * k, 0))
                on = hot is not None and hot[:2] == g[:2]
                _line([p - d, p + d], PINK, 4 if on else 2.4)
                if on:
                    _pill(_num(g[4]), p.x, p.y - 20 * k, PINK)
        if state['grip'] is not None and isinstance(state['grip'], int) and len(top) == 1:
            c = corners(ctx, top[0])
            if c:
                mid = (c[0] + c[2]) / 2
                q = c[state['grip'] % 4]
                a0 = math.atan2(q.y - mid.y, q.x - mid.x)
                q = q + (q - mid).normalized() * 9 * k
                arc = [(q.x + 7 * k * math.cos(a0 + t) - 4 * k * math.cos(a0), q.y + 7 * k * math.sin(a0 + t) - 4 * k * math.sin(a0))
                       for t in (-1.25 + 2.5 * i / 10 for i in range(11))]
                _line(arc, (1, 1, 1, .9), 5)
                _line(arc, (.1, .1, .11, 1), 2.2)
    if not busy:
        _draw_scroll_bars(ctx)
    if state['measure'] and sel and not busy:
        _draw_measure(ctx, sel)
    if state['draft'] and ctx.scene.lf.tool == 'LINE':
        _line(state['draft'], BLUE, 2)
    for key in ('marquee',) if ctx.scene.lf.tool == 'LINE' else ('marquee', 'draft'):
        if state[key]:
            (x0, y0), (x1, y1) = state[key]
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            _tris(pts, BLUE[:3] + (.1,))
            _line(pts, BLUE, 1, True)
            if key == 'draft' and state['say']:
                _pill(state['say'], (x0 + x1) / 2, min(y0, y1) - (26 if any(m[0] == 'SIZE' for m in state['marks']) else 16) * k, BLUE)
    if state['edit']:
        _draw_caret(ctx, state['edit'])
    if state['path']:
        _draw_path(ctx, state['path'])
    if state['grad']:
        _draw_gradient(ctx, state['grad'])
    if ctx.scene.lf.rulers and is_flat(ctx.region_data):
        _draw_rulers(ctx, sel)
    _draw_bar(ctx)
    gpu.state.blend_set('NONE')


def handles_shown(p, sel):
    """Points whose handles are visible: the selected ones and their neighbors."""
    out = set()
    for c, i in sel:
        if c >= len(p) or i >= len(p[c][1]):
            continue
        n = len(p[c][1])
        out.add((c, i))
        for j in (i - 1, i + 1):
            if p[c][0] or 0 <= j < n:
                out.add((c, j % n))
    return out


def twice(ev):
    """Was this press the second of a double-click? Blender doesn't always say so while a tool is running."""
    m, now = (ev.mouse_region_x, ev.mouse_region_y), time.monotonic()
    t, p = state.get('press') or (0, (-99, -99))
    hit = ev.value == 'DOUBLE_CLICK' or (now - t < bpy.context.preferences.inputs.mouse_double_click_time / 1000 and
                                         abs(m[0] - p[0]) + abs(m[1] - p[1]) < 6)
    state['press'] = (0, m) if hit else (now, m)
    return hit


def _draw_parts(ctx, g, sel):
    """The shapes a combined layer is made of, as thin outlines."""
    for o in g.children:
        if engine.is_layer(o) and o.lf.visible and not engine.is_mix(o):
            mw = matrix(o)
            for closed, pts in path.flatten(engine.own_path(o.lf), .3):
                q = [to_region(ctx, o, *v, mw) for v in pts]
                if len(q) > 1 and all(q):
                    _line(q, BLUE if o in sel else BLUE[:3] + (.55,), 1.6 if o in sel else 1, closed)


def _dot(x, y, r, col, border):
    pts = [(x + px, y + py) for px, py in geom.ellipse(2 * r, 2 * r, n=20)]
    _tris(pts, col)
    _line(pts, border, 1, True)


def _draw_path(ctx, s):
    o, p, k = s['o'], s['path'], ui()
    mw = matrix(o)
    R = lambda x, y: to_region(ctx, o, x, y, mw)
    for closed, pts in path.flatten(path.round_corners(p, o.lf.radius), .3):
        q = [R(*v) for v in pts]
        if len(q) > 1 and all(q):
            _line(q, BLUE, 1.4, closed)
    if s['ghost']:
        q = [R(*v) for v in path.flatten([[False, s['ghost']]], .3)[0][1]]
        if len(q) > 1 and all(q):
            _line(q, BLUE[:3] + (.55,), 1.2)
    show = handles_shown(p, s['sel']) if s['sel'] else {(len(p) - 1, len(p[-1][1]) - 1)} if state['hint'] and s['ghost'] \
        else set()
    if not s['sel'] and not s['ghost'] and ctx.scene.lf.tool == 'PEN':
        show = {(len(p) - 1, len(p[-1][1]) - 1), (len(p) - 1, 0)}
    for c, i in show:
        v = p[c][1][i]
        a = R(v[0], v[1])
        for side in (2, 4):
            if abs(v[side] - v[0]) + abs(v[side + 1] - v[1]) > 1e-3:
                b = R(v[side], v[side + 1])
                if a and b:
                    _line([a, b], BLUE, 1)
                    _dot(b.x, b.y, 3.2 * k, (1, 1, 1, 1), BLUE)
    if s['spot']:
        q = R(*s['spot'])
        if q:
            _dot(q.x, q.y, 4 * k, BLUE[:3] + (.5,), BLUE)
    for c, (_, ps) in enumerate(p):
        for i, v in enumerate(ps):
            q = R(v[0], v[1])
            if q:
                on, hot = (c, i) in s['sel'], (c, i) == s['hot']
                r = (5.5 if hot else 4.2) * k
                _dot(q.x, q.y, r, BLUE if on else (1, 1, 1, 1), (1, 1, 1, 1) if on else BLUE)
    if not s['ghost']:
        for x, y, r in corner_grips(ctx, o, p, s['sel']).values():
            q = R(x, y)
            if q:
                _dot(q.x, q.y, 5 * k, (1, 1, 1, .9), BLUE)
                _dot(q.x, q.y, 1.6 * k, BLUE, BLUE)


def corner_way(p, c, i):
    """The direction a corner opens in, and the sine of half its angle. None where there is no corner."""
    closed, ps = p[c]
    n = len(ps)
    if n < 2 or (not closed and i in (0, n - 1)):
        return None
    a, b, d = ps[i - 1], ps[i], ps[(i + 1) % n]
    if n == 2 and path.is_line(a, b) and path.is_line(b, d):
        return None
    (ux, uy), (vx, vy) = path._lean(a, b, 1, True), path._lean(b, d, 0)
    half = math.acos(max(-1, min(1, ux * vx + uy * vy))) / 2
    if half < .02 or half > math.pi / 2 - .02:
        return None
    L = math.hypot(ux + vx, uy + vy)
    return (ux + vx) / L, (uy + vy) / L, math.sin(half)


def corner_grips(ctx, o, p, sel):
    """Where the round grips of the selected corners are: {(contour, point): (x, y, radius)}"""
    out = {}
    for c, i in sel:
        w = corner_way(p, c, i) if c < len(p) and i < len(p[c][1]) else None
        if w:
            q = p[c][1][i]
            r = path.radius(q)
            r = o.lf.radius if r is None else r
            d = max(r / w[2], 18 * ui() * px_size(ctx))
            out[c, i] = (q[0] + w[0] * d, q[1] + w[1] * d, r)
    return out


def gradient_line(lf):
    """The line a gradient's colors sit on: straight, or around the center."""
    (x0, y0), (x1, y1), (x2, y2) = grad.handles(lf)
    if lf.grad_type != 'ANGULAR':
        return [(x0, y0), (x1, y1)]
    return [(x0 + math.cos(a) * (x1 - x0) + math.sin(a) * (x2 - x0), y0 + math.cos(a) * (y1 - y0) + math.sin(a) * (y2 - y0))
            for a in (2 * math.pi * i / 64 for i in range(65))]


def gradient_spots(lf):
    """Everything that can be dragged: [(key, (x, y), color or None)]. Colors are numbered from 0."""
    h = grad.handles(lf)
    out = [('START', h[0], None), ('END', h[1], None)]
    if lf.grad_type != 'LINEAR':
        out.append(('WIDTH', h[2], None))
    s = [(lf.grad_a, None)] + grad.read_mid(lf.grad_mid) + [(lf.grad_b, tuple(lf.fill2))]
    s[0] = (s[0][0], tuple(engine.color(bpy.context.scene, lf, 'fill')))
    (x0, y0), (x1, y1), (x2, y2) = h
    # Colors sit just beside the line, so the ones at its ends don't cover the ends themselves.
    L = math.hypot(x1 - x0, y1 - y0) or 1
    off = 17 * ui() * px_size(bpy.context)
    for i, (t, c) in enumerate(s):
        if lf.grad_type == 'ANGULAR':
            a = 2 * math.pi * t
            k = 1 + off / L
            q = (x0 + (math.cos(a) * (x1 - x0) + math.sin(a) * (x2 - x0)) * k, y0 + (math.cos(a) * (y1 - y0) + math.sin(a) * (y2 - y0)) * k)
        else:
            q = (x0 + (x1 - x0) * t + (y1 - y0) / L * off, y0 + (y1 - y0) * t - (x1 - x0) / L * off)
        out.append((i, q, c))
    return out


def _draw_gradient(ctx, s):
    o, k = s['o'], ui()
    mw = matrix(o)
    R = lambda q: to_region(ctx, o, *q, mw)
    dark, white = (0, 0, 0, .55), (1, 1, 1, 1)
    lines = [gradient_line(o.lf)]
    h = grad.handles(o.lf)
    if o.lf.grad_type != 'LINEAR':
        lines.append([h[0], h[2]])
        if o.lf.grad_type == 'ANGULAR':
            lines.append([h[0], h[1]])
    for pts in lines:
        q = [R(p) for p in pts]
        if all(q):
            _line(q, dark, 3.5)
            _line(q, white, 1.5)
    for key, p, c in gradient_spots(o.lf):
        q = R(p)
        if not q:
            continue
        big = 1.2 if key in (s['hot'], s['sel']) else 1
        if c is None:
            _dot(q.x, q.y, 4.5 * k * big, white, BLUE)
        else:
            _dot(q.x, q.y, 8.5 * k * big, BLUE if key == s['sel'] else white, dark)
            _dot(q.x, q.y, 6 * k * big, (*c[:3], 1), dark)


def _links(ctx, sel):
    """Curves from clickable layers to where they lead: all of them, or the selected layer's own."""
    lit = {o for o in sel if o.lf.act_to}
    for o in ctx.scene.objects:
        lf = o.lf
        if lf.kind == 'NONE' or lf.act not in {'PAGE', 'SCROLL', 'TOGGLE'} or not lf.act_to or o.hide_viewport \
                or lf.act_to.hide_viewport or lf.act_to.name not in ctx.scene.objects:
            continue
        # Other screen sizes repeat the page's links, so show them only when selected.
        if (sel or engine.chain(o)[0].lf.bp) and o not in lit:
            continue
        a = to_region(ctx, o, lf.w, lf.h / 2)
        t = lf.act_to
        b = to_region(ctx, t, 0, min(t.lf.h / 2, 40) if lf.act != 'PAGE' else 24)
        if not a or not b:
            continue
        on = o in lit
        col = BLUE[:3] + ((1,) if on else (.45,))
        k = max(40 * ui(), abs(b.x - a.x) * .4)
        pts = []
        for i in range(25):
            u = i / 24
            v = 1 - u
            pts.append((v ** 3 * a.x + 3 * v * v * u * (a.x + k) + 3 * v * u * u * (b.x - k) + u ** 3 * b.x,
                        v ** 3 * a.y + 3 * v * v * u * a.y + 3 * v * u * u * b.y + u ** 3 * b.y))
        _line(pts, col, 2 if on else 1.2)
        s = 5 * ui()
        _tris([(b.x, b.y), (b.x - s * 1.6, b.y + s), (b.x - s * 1.6, b.y - s)], col)
        r = 3.5 * ui()
        _tris([(a.x + r * math.cos(q * math.pi / 6), a.y + r * math.sin(q * math.pi / 6)) for q in range(12)], col)


def _draw_caret(ctx, o):
    lf = o.lf
    c = corners(ctx, o)
    if c:
        _line(c, BLUE, 1, True)
    lh = typeset.line_height(lf)
    p = typeset.path(lf)
    lines = typeset.lines_of(lf)
    if state.get('all'):
        for i, (_, s) in enumerate(lines):
            x = typeset.line_left(lf, s)
            q = [to_region(ctx, o, *v) for v in ((x, i * lh), (x + typeset.width(lf, p, s), i * lh),
                                                 (x + typeset.width(lf, p, s), (i + 1) * lh), (x, (i + 1) * lh))]
            if all(q):
                _tris(q, BLUE[:3] + (.3,))
        return
    i, x = caret_xy(lf, state.get('caret', 0))
    a, b = to_region(ctx, o, x, i * lh + lh * .1), to_region(ctx, o, x, (i + 1) * lh - lh * .1)
    if a and b:
        _line([a, b], BLUE, 1.6)


def caret_xy(lf, pos):
    lines = typeset.lines_of(lf)
    i = max(j for j, (start, _) in enumerate(lines) if start <= pos)
    start, s = lines[i]
    return i, typeset.line_left(lf, s) + typeset.width(lf, typeset.path(lf), s[:pos - start])


def caret_at(lf, x, y):
    lines = typeset.lines_of(lf)
    i = min(len(lines) - 1, max(0, int(y // typeset.line_height(lf))))
    start, s = lines[i]
    x -= typeset.line_left(lf, s)
    p = typeset.path(lf)
    return start + min(range(len(s) + 1), key=lambda n: abs(typeset.width(lf, p, s[:n]) - x))


def redraw(ctx=None):
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                a.tag_redraw()


def register():
    global _handle
    if not bpy.app.background:
        _handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), 'WINDOW', 'POST_PIXEL')


def unregister():
    global _handle
    if _handle:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
        _handle = None
