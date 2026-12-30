"""The pen, point editing, shapes from presets and text, and SVG coming in."""
import math
import os
import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, StringProperty
from bpy.types import Operator
from . import combine, engine, export, geom, grad, morph, motion, ops, path, svgin, view, snapping

U = engine.U


# ---------------------------------------------------------------- layers and their paths

def scaled(lf):
    """The layer's path in its current size, before corner rounding."""
    sx, sy = lf.w / lf.pw, lf.h / lf.ph
    return path.move(path.parse(lf.path), lambda x, y: (x * sx, y * sy))


def fit(o, p):
    """Store an edited path. The layer's box follows the path, which stays where it is on the canvas.
    Returns the path measured from the new box."""
    lf = o.lf
    x0, y0, x1, y1 = path.box(p)
    w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
    dx, dy = x0 + w / 2 - lf.w / 2, y0 + h / 2 - lf.h / 2
    a = -o.rotation_euler.z
    cx = lf.x + lf.w / 2 + dx * math.cos(a) - dy * math.sin(a)
    cy = lf.y + lf.h / 2 + dx * math.sin(a) + dy * math.cos(a)
    p = path.move(p, lambda x, y: (x - x0, y - y0))
    kx, ky = lf.w / lf.pw, lf.h / lf.ph
    with engine.quiet():
        if lf.poses:            # the shapes it turns into keep their places too
            lf.poses = "|".join(path.text(path.move(path.parse(d), lambda x, y: (x * kx - x0, y * ky - y0))) for d in morph.poses(lf.poses))
            engine._override(o, 'poses')
        lf.path = path.text(p)
        lf.w = lf.pw = w
        lf.h = lf.ph = h
        lf.sx = lf.sy = 'FIXED'
        lf.x, lf.y = cx - w / 2, cy - h / 2
        for k in ('path', 'pw', 'ph', 'w', 'h', 'x', 'y'):
            engine._override(o, k)
    return p


def new_path(scene, parent, p, name="Path", **props):
    """A vector layer from a path given in the parent's coordinates."""
    o = engine.new_layer(scene, 'VECTOR', parent, name, fill_on=False, x=0, y=0, w=1, h=1, **props)
    fit(o, p)
    return o


def contours_of(ctx, o):
    """Any layer's outline as a path in its own pixels, or None."""
    lf = o.lf
    if lf.kind == 'VECTOR':
        return scaled(lf)
    if lf.kind in {'RECT', 'FRAME'}:
        r = (lf.r_tl, lf.r_tr, lf.r_br, lf.r_bl) if lf.radii_on else (lf.radius,) * 4
        p = path.rect(lf.w, lf.h)
        for q, v in zip(p[0][1], r):        # corners stay round, and stay adjustable
            if v > 0:
                q.append(min(v, lf.w / 2, lf.h / 2))
        return p
    if lf.kind == 'ELLIPSE':
        return path.ellipse(lf.w, lf.h)
    ev = o.evaluated_get(ctx.evaluated_depsgraph_get())
    cu = ev.to_curve(ctx.evaluated_depsgraph_get())
    out = []
    q = lambda v: (v[0] / U + lf.w / 2, lf.h / 2 - v[1] / U)
    for s in cu.splines:
        if s.type == 'BEZIER':
            out.append([s.use_cyclic_u, [[*q(b.co), *q(b.handle_left), *q(b.handle_right)] for b in s.bezier_points]])
        else:
            out.append([s.use_cyclic_u, [path.pt(*q(b.co)) for b in s.points]])
    ev.to_curve_clear()
    for c in out:           # straight sides carry handles along the line; put them back on the points
        ps = c[1]
        for i in range(len(ps)):
            a, b = ps[i], ps[(i + 1) % len(ps)]
            dx, dy = b[0] - a[0], b[1] - a[1]
            L = math.hypot(dx, dy) or 1
            if abs((a[4] - a[0]) * dy - (a[5] - a[1]) * dx) / L < .002 and \
                    abs((b[2] - b[0]) * dy - (b[3] - b[1]) * dx) / L < .002:
                a[4:6], b[2:4] = a[0:2], b[0:2]
    return out


# Widths at the start, middle and end of a line, and where the middle is.
LINES = {'EVEN': (100, 100, 100, 50), 'TAPER': (100, 70, 0, 50), 'GROW': (0, 70, 100, 50), 'SWELL': (0, 100, 0, 50), 'PINCH': (100, 25, 100, 50)}
KEEP = ('visible', 'move_x', 'move_y', 'zoom', 'repeat', 'starts', 'x', 'y', 'cx', 'cy', 'floating', 'opacity', 'fill_on', 'fill', 'fill_token', *export.GRADS,
        'dash_on', 'dash', 'dash_gap', 'cap', 'join', 'image', 'shader', 'stroke_on', 'stroke', 'stroke_token', 'stroke_w', 'stroke_at', 'shadow_on',
        'shadow', 'shadow_x', 'shadow_y', 'shadow_blur', 'depth', 'bevel', 'bevel_form', 'lift', 'role', 'act', 'act_to', 'act_url', 'alt',
        'h_on', 'h_fill_on', 'h_fill', 'h_opacity', 'h_scale', 'h_y', 'p_on', 'p_fill_on', 'p_fill', 'p_opacity',
        'p_scale', 'p_y', 'speed')


def to_path(ctx, o):
    """Replace a shape or text layer with a path that looks the same."""
    if engine.is_mix(o):        # the result is a path already, so only its parts have to go
        engine.remove([k for k in o.children if engine.is_layer(k)])
        with engine.quiet():
            o.lf.op = 'NONE'
        return o
    p = contours_of(ctx, o)
    if not p:
        return None
    n = engine.new_layer(ctx.scene, 'VECTOR', engine.parent_of(o), engine.title(o))
    with engine.quiet():
        for k in KEEP:
            v = getattr(o.lf, k)
            setattr(n.lf, k, tuple(v) if k in engine.VECTORS else v)
        n.lf.w, n.lf.h = o.lf.w, o.lf.h
        n.rotation_euler = o.rotation_euler
        n.lf.order = o.lf.order
    fit(n, p)
    motion.hand_over(o, n)
    for x in ctx.scene.objects:
        if x.lf.act_to == o:
            with engine.quiet():
                x.lf.act_to = n
    engine.remove([o])
    return n


# ---------------------------------------------------------------- shared by the pen and point editing

class Tool:
    @property
    def path(self):         # shared with the sidebar, which can change it too
        return self.show['path']

    @path.setter
    def path(self, p):
        self.show['path'] = p

    def open(self, ctx, o, p):
        self.o = o
        view.state['path'] = self.show = {'o': o, 'path': p, 'sel': set(), 'hot': None, 'ghost': None, 'spot': None}

    def put(self, ctx):
        self.path = fit(self.o, self.path)
        engine.refresh(ctx.scene, [self.o])
        view.redraw()

    def close(self, ctx):
        view.state.update(path=None, hint=None, guides=[])
        view.redraw()

    def spot(self, ctx, m):
        return view.local_px(ctx, m, self.o)

    def snap(self, ctx, x, y, skip=()):
        """Line up with the path's other points, or else with whole pixels."""
        size = view.px_size(ctx)
        view.state['guides'] = []
        best = [None, None]
        for ci, c in enumerate(self.path):
            for i, p in enumerate(c[1]):
                if (ci, i) in skip:
                    continue
                for ax, v in ((0, x), (1, y)):
                    d = abs(p[ax] - v)
                    if d < 5 * size and (best[ax] is None or d < best[ax][0]):
                        best[ax] = (d, p[ax], p)
        flat = abs(sum(q.rotation_euler.z for q in engine.chain(self.o))) < 1e-4
        ox, oy = engine.abs_xy(self.o)
        s = ctx.scene.lf
        out = [0, 0]
        if flat and s.snap and not (best[0] and best[1]):       # nothing in the path itself: look at the layers around it
            at = (x + ox, y + oy, 0, 0)
            lines, others = view.targets(ctx, engine.parent_of(self.o), {self.o}, at)
            out = snapping.snap(at, [(*q[:4], 'GRID') for q in lines], others, 5 * size, ((0,) if not best[0] else (), (0,) if not best[1] else ()), False)
            view.state['guides'] += [m[1:] for m in out[2]]
        whole = size > .2 and s.snap_px
        nx = best[0][1] if best[0] else x + out[0] if out[0] else round(x + ox) - ox if whole else x
        ny = best[1][1] if best[1] else y + out[1] if out[1] else round(y + oy) - oy if whole else y
        if flat:
            for ax, b in enumerate(best):
                if b:
                    q = b[2]
                    lo, hi = sorted((q[1 - ax], ny if ax == 0 else nx))
                    o = (ox, oy)
                    view.state['guides'].append((ax, b[1] + o[ax], lo + o[1 - ax], hi + o[1 - ax]))
        return nx, ny

    @staticmethod
    def straighten(x, y, x0, y0):
        """Shift keeps lines at multiples of 45 degrees."""
        d = math.hypot(x - x0, y - y0)
        a = round(math.atan2(y - y0, x - x0) / (math.pi / 4)) * math.pi / 4
        k = d * math.cos(math.atan2(y - y0, x - x0) - a)
        return x0 + math.cos(a) * k, y0 + math.sin(a) * k


def elsewhere(ctx, ev):
    """Is the mouse over the sidebar or another editor? Those keep working while a tool is running."""
    a = ctx.area
    x, y = ev.mouse_x, ev.mouse_y
    if ev.type in {'ESC', 'RET', 'NUMPAD_ENTER'} or (ev.type == 'Z' and (ev.ctrl or ev.oskey)):
        return False        # these belong to the running tool wherever the mouse is. Fields being typed in come first
    if not (a.x <= x < a.x + a.width and a.y <= y < a.y + a.height):
        return True
    return any(r.type in {'UI', 'HEADER'} and r.width > 1 and r.x <= x < r.x + r.width and r.y <= y < r.y + r.height
               for r in a.regions)


def set_corner(v):
    """The sidebar's corner radius for the points being edited."""
    show = view.state['path']
    if show and show['sel']:
        for c, i in show['sel']:
            show['path'][c][1][i][6:] = [v]
        show['path'] = fit(show['o'], show['path'])
        engine.refresh(bpy.context.scene, [show['o']])
        view.redraw()


def get_corner():
    show = view.state['path']
    if not show or not show['sel']:
        return 0.0
    c, i = min(show['sel'])
    r = path.radius(show['path'][c][1][i]) if c < len(show['path']) and i < len(show['path'][c][1]) else 0
    return show['o'].lf.radius if r is None else r


NAV = {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM', 'WHEELINMOUSE', 'WHEELOUTMOUSE'}


# ---------------------------------------------------------------- pen

class LF_OT_pen(Tool, Operator):
    """Click for corners, drag for curves. Click the first point to close the shape, Enter to finish"""
    bl_idname = "uxframe.pen"
    bl_label = "Pen"
    bl_options = {'UNDO', 'INTERNAL'}

    def invoke(self, ctx, ev):
        if not view.active(ctx) or not ctx.region_data:
            return {'CANCELLED'}
        m = (ev.mouse_region_x, ev.mouse_region_y)
        a = ctx.view_layer.objects.active
        self.made = True
        self.drag = False
        self.closing = False
        if engine.is_layer(a) and a.select_get() and a.lf.kind == 'VECTOR' and not a.lf.locked and not engine.is_mix(a):
            p = scaled(a.lf)
            for i, c in enumerate(p):
                for end in (0, -1):
                    if c[0]:
                        continue
                    q = view.to_region(ctx, a, c[1][end][0], c[1][end][1])
                    if q and math.hypot(q.x - m[0], q.y - m[1]) < 8 * view.ui():
                        # Pick up an unfinished line where it ended.
                        p[i] = path.reverse(c) if end == 0 else c
                        p.append(p.pop(i))
                        self.made = False
                        self.before = (a.lf.path, a.lf.x, a.lf.y, a.lf.w, a.lf.h, a.lf.pw, a.lf.ph)
                        self.open(ctx, a, p)
                        break
                if not self.made:
                    break
        if self.made:
            par = view.frame_under(ctx, m)
            w = view.world_px(ctx, m) if ev.ctrl else view.near(ctx, view.world_px(ctx, m), par)
            ox, oy = engine.origin(par)
            ink = (1, 1, 1, 1) if par is None else (.09, .1, .13, 1)
            x, y = round(w[0] - ox), round(w[1] - oy)
            o = engine.new_layer(ctx.scene, 'VECTOR', par, "Path", fill_on=False, stroke_on=True, stroke=ink, stroke_w=2,
                                 stroke_at='MID', cap='ROUND', join='ROUND', x=x, y=y, w=1, h=1,
                                 floating=bool(par and par.lf.mode != 'NONE'))
            engine.refresh(ctx.scene)
            ctx.view_layer.update()
            engine.select(ctx, [o])
            self.open(ctx, o, [[False, [path.pt(0, 0)]]])
            self.drag = True
            self.put(ctx)
        else:
            self.drag = True
        view.state['hint'] = "Click for corners, drag for curves.  Click the first point to close, Enter to finish"
        ctx.window_manager.modal_handler_add(self)
        view.redraw()
        return {'RUNNING_MODAL'}

    @property
    def points(self):
        return self.path[-1][1]

    def over_first(self, ctx, m):
        if len(self.points) < 2:
            return False
        q = view.to_region(ctx, self.o, *self.points[0][:2])
        return bool(q) and math.hypot(q.x - m[0], q.y - m[1]) < 8 * view.ui()

    def modal(self, ctx, ev):
        k = ev.type
        m = (ev.mouse_region_x, ev.mouse_region_y)
        if k in NAV:
            return {'PASS_THROUGH'}
        x, y = self.spot(ctx, m)
        if k == 'MOUSEMOVE' or k.endswith(('SHIFT', 'ALT')):
            if self.drag:
                p = self.points[0] if self.closing else self.points[-1]
                if ev.shift:
                    x, y = self.straighten(x, y, p[0], p[1])
                if math.hypot(x - p[0], y - p[1]) > 3 * view.px_size(ctx):
                    if self.closing:
                        p[2], p[3] = 2 * p[0] - x, 2 * p[1] - y
                    else:
                        p[4], p[5] = x, y
                        if not ev.alt:
                            p[2], p[3] = 2 * p[0] - x, 2 * p[1] - y
                    self.put(ctx)
            else:
                first = self.over_first(ctx, m)
                last = self.points[-1]
                if first:
                    x, y = self.points[0][:2]
                elif ev.shift:
                    x, y = self.straighten(x, y, last[0], last[1])
                else:
                    x, y = self.snap(ctx, x, y)
                self.show['hot'] = (len(self.path) - 1, 0) if first else None
                self.show['ghost'] = [last, path.pt(x, y) if not first else self.points[0]]
                view.redraw()
        elif k == 'LEFTMOUSE' and ev.value in {'PRESS', 'DOUBLE_CLICK'}:
            i = view.bar_under(ctx, m)
            if i >= 0:
                self.finish(ctx)
                bpy.ops.uxframe.tool(tool=view.BAR[i][0]) if view.BAR[i][0] in {'SELECT', 'FRAME', 'RECT', 'ELLIPSE', 'TEXT', 'LINE', 'PEN'} else None
                return {'FINISHED'}
            self.show['ghost'] = None
            if self.over_first(ctx, m):
                self.path[-1][0] = self.closing = True
                self.points[0][2:4] = self.points[0][0:2]
                with engine.quiet():
                    if self.made:
                        self.o.lf.fill_on, self.o.lf.fill = True, (.85, .86, .88, 1)
            else:
                last = self.points[-1]
                x, y = self.straighten(x, y, last[0], last[1]) if ev.shift else self.snap(ctx, x, y)
                if math.hypot(x - last[0], y - last[1]) > 1e-3:
                    self.points.append(path.pt(x, y))
            self.drag = True
            self.put(ctx)
        elif k == 'LEFTMOUSE' and ev.value == 'RELEASE':
            self.drag = False
            view.state['guides'] = []
            if self.closing:
                return self.finish(ctx)
        elif ev.value == 'PRESS' and (k == 'BACK_SPACE' or (k == 'Z' and (ev.ctrl or ev.oskey))):
            if len(self.points) > 1:
                self.points.pop()
                self.show['ghost'] = None
                self.put(ctx)
            elif self.made:
                return self.give_up(ctx)
        elif ev.value == 'PRESS' and k in {'ESC', 'RET', 'NUMPAD_ENTER', 'RIGHTMOUSE', 'V'}:
            return self.finish(ctx)
        return {'RUNNING_MODAL'}

    def give_up(self, ctx):
        self.close(ctx)
        engine.remove([self.o])
        engine.refresh(ctx.scene)
        ctx.scene.lf.tool = 'SELECT'
        return {'CANCELLED'}

    def finish(self, ctx):
        if len(self.points) < 2:
            return self.give_up(ctx) if self.made else self._end(ctx)
        self.points[-1][4:6] = self.points[-1][4:6] if self.path[-1][0] else self.points[-1][0:2]
        self.put(ctx)
        return self._end(ctx)

    def _end(self, ctx):
        self.close(ctx)
        ctx.scene.lf.tool = 'SELECT'
        engine.select(ctx, [self.o])
        return {'FINISHED'}


# ---------------------------------------------------------------- point editing

class LF_OT_edit_path(Tool, Operator):
    """Move, add and remove a path's points. Enter or a click outside finishes"""
    bl_idname = "uxframe.edit_path"
    bl_label = "Edit points"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, ctx):
        a = ctx.view_layer.objects.active
        return engine.is_layer(a) and a.lf.kind == 'VECTOR' and not engine.is_mix(a) and view.active(ctx)

    def invoke(self, ctx, ev):
        o = ctx.view_layer.objects.active
        engine.select(ctx, [o])
        self.open(ctx, o, scaled(o.lf))
        self.grab = None
        self.past = []
        view.state['hint'] = "Drag points, or pull a line to bend it.  Click a line to add a point, " \
                             "double-click a point for curve or corner"
        ctx.window_manager.modal_handler_add(self)
        view.redraw()
        return {'RUNNING_MODAL'}

    def remember(self):
        # The box moves with the outline, so both go back together.
        lf = self.o.lf
        self.past.append((path.copy(self.path), lf.x, lf.y, lf.w, lf.h))

    def under(self, ctx, m):
        """('point', c, i), ('handle', c, i, side), ('line', c, i, t) or None"""
        tol = 7 * view.ui()

        def far(x, y):
            q = view.to_region(ctx, self.o, x, y)
            return math.hypot(q.x - m[0], q.y - m[1]) if q else 1e9
        best = None
        for c, i in view.handles_shown(self.path, self.show['sel']):
            p = self.path[c][1][i]
            for side in (2, 4):
                if abs(p[side] - p[0]) + abs(p[side + 1] - p[1]) > 1e-3:
                    d = far(p[side], p[side + 1])
                    if d < tol and (best is None or d < best[0]):
                        best = (d, ('handle', c, i, side))
        for c, (_, ps) in enumerate(self.path):
            for i, p in enumerate(ps):
                d = far(p[0], p[1])
                if d < tol and (best is None or d <= best[0]):
                    best = (d, ('point', c, i))
        for (c, i), (x, y, _) in view.corner_grips(ctx, self.o, self.path, self.show['sel']).items():
            d = far(x, y)
            if d < tol and (best is None or d < best[0]):
                best = (d, ('round', c, i))
        if best:
            return best[1]
        x, y = self.spot(ctx, m)
        d, c, i, t = path.nearest(self.path, x, y)
        return ('line', c, i, t) if d < 6 * view.ui() * view.px_size(ctx) else None

    def modal(self, ctx, ev):
        k, show = ev.type, self.show
        m = (ev.mouse_region_x, ev.mouse_region_y)
        if k in NAV:
            return {'PASS_THROUGH'}
        try:
            self.o.name
        except ReferenceError:
            self.close(ctx)
            return {'CANCELLED'}
        if not self.grab and elsewhere(ctx, ev):
            return {'PASS_THROUGH'}
        if ctx.view_layer.objects.active != self.o or not self.o.select_get():     # another layer was picked in the list
            self.close(ctx)
            return {'FINISHED', 'PASS_THROUGH'}
        if k == 'MOUSEMOVE':
            if self.grab:
                self.pull(ctx, ev, m)
            else:
                u = self.under(ctx, m)
                show['hot'] = u[1:3] if u and u[0] == 'point' else None
                show['spot'] = path.at(self.path[u[1]][1][u[2]], self.path[u[1]][1][(u[2] + 1) % len(self.path[u[1]][1])],
                                       u[3]) if u and u[0] == 'line' else None
                view.redraw()
        elif k == 'LEFTMOUSE' and ev.value in {'PRESS', 'DOUBLE_CLICK'}:
            if view.bar_under(ctx, m) >= 0:
                self.close(ctx)
                return {'FINISHED', 'PASS_THROUGH'}
            u = self.under(ctx, m)
            show['spot'] = None
            if view.twice(ev) and u and u[0] == 'point':
                self.grab = None
                self.remember()
                path.toggle(self.path[u[1]], u[2])
                show['sel'] = {u[1:3]}
                self.put(ctx)
                return {'RUNNING_MODAL'}
            if u is None:
                x, y = self.spot(ctx, m)
                pad = 14 * view.ui() * view.px_size(ctx)
                out = not (-pad <= x <= self.o.lf.w + pad and -pad <= y <= self.o.lf.h + pad) and not show['sel']
                self.grab = ('box', m, set(show['sel']) if ev.shift else set(), out)
                show['sel'] = self.grab[2]
            else:
                if u[0] == 'point':
                    q = u[1:3]
                    if ev.shift:
                        show['sel'] = show['sel'] ^ {q}
                    elif q not in show['sel']:
                        show['sel'] = {q}
                self.grab = (u[0], m, self.spot(ctx, m), path.copy(self.path), u, False)
            view.redraw()
        elif k == 'LEFTMOUSE' and ev.value == 'RELEASE' and self.grab:
            g, self.grab = self.grab, None
            view.state.update(marquee=None, guides=[])
            if g[0] == 'box' and g[3] and max(abs(m[0] - g[1][0]), abs(m[1] - g[1][1])) < 4:
                self.close(ctx)
                return {'FINISHED'}
            if g[0] == 'line' and not g[5]:
                self.remember()
                i = path.split(self.path[g[4][1]], g[4][2], min(.98, max(.02, g[4][3])))
                show['sel'] = {(g[4][1], i)}
                self.put(ctx)
            view.redraw()
        elif ev.value == 'PRESS':
            return self.key(ctx, ev, k)
        return {'RUNNING_MODAL'}

    def pull(self, ctx, ev, m):
        g, show = self.grab, self.show
        if g[0] == 'box':
            view.state['marquee'] = (g[1], m)
            x0, x1 = sorted((g[1][0], m[0]))
            y0, y1 = sorted((g[1][1], m[1]))
            got = set(g[2])
            for c, (_, ps) in enumerate(self.path):
                for i, p in enumerate(ps):
                    q = view.to_region(ctx, self.o, p[0], p[1])
                    if q and x0 <= q.x <= x1 and y0 <= q.y <= y1:
                        got.add((c, i))
            show['sel'] = got
            return view.redraw()
        kind, m0, p0, start, u, moved = g
        if not moved:
            if max(abs(m[0] - m0[0]), abs(m[1] - m0[1])) < 3:
                return
            self.remember()
            # From here on, work in coordinates that don't shift when the layer's box does.
            self.base = engine.abs_xy(self.o)
        x, y = self.spot(ctx, m)
        now = engine.abs_xy(self.o)
        off = (now[0] - self.base[0], now[1] - self.base[1])
        x, y = x + off[0], y + off[1]
        work = path.copy(start)
        c, i = u[1:3]
        if kind == 'point':
            dx, dy = x - p0[0], y - p0[1]
            if ev.shift:
                dx, dy = (dx, 0) if abs(dx) > abs(dy) else (0, dy)
            p = work[c][1][i]
            tx, ty = p[0] + dx, p[1] + dy
            if not ev.ctrl:
                self.path = path.move(work, lambda a, b: (a - off[0], b - off[1]))
                sx, sy = self.snap(ctx, tx - off[0], ty - off[1], show['sel'])
                tx, ty = sx + off[0], sy + off[1]
            dx, dy = tx - p[0], ty - p[1]
            for c, i in show['sel']:
                path.shift(work[c][1][i], dx, dy)
        elif kind == 'round':
            # The grip slides along the corner's middle, which sets the radius.
            p = work[c][1][i]
            bx, by, sin = view.corner_way(work, c, i)
            d = (x - p[0]) * bx + (y - p[1]) * by
            r = d * sin if d > 9 * view.ui() * view.px_size(ctx) else 0
            for c, i in show['sel']:
                work[c][1][i][6:] = [max(0, r if ev.ctrl else round(r))]
        elif kind == 'handle':
            p = work[c][1][i]
            if ev.shift:
                x, y = self.straighten(x, y, p[0], p[1])
            path.set_handle(p, u[3], x, y, ev.alt)
        else:
            path.bend(work[c], i, u[3], x - p0[0], y - p0[1])
        self.path = path.move(work, lambda a, b: (a - off[0], b - off[1]))
        self.grab = g[:5] + (True,)
        self.put(ctx)

    def key(self, ctx, ev, k):
        show, cmd = self.show, ev.ctrl or ev.oskey
        step = {'LEFT_ARROW': (-1, 0), 'RIGHT_ARROW': (1, 0), 'UP_ARROW': (0, -1), 'DOWN_ARROW': (0, 1)}.get(k)
        if k in {'ESC', 'RET', 'NUMPAD_ENTER', 'V'}:
            if k == 'ESC' and show['sel']:
                show['sel'] = set()
                view.redraw()
                return {'RUNNING_MODAL'}
            self.close(ctx)
            return {'FINISHED'}
        if cmd and k == 'Z' and self.past:
            self.path, x, y, w, h = self.past.pop()
            show['sel'] = set()
            with engine.quiet():
                self.o.lf.x, self.o.lf.y, self.o.lf.w, self.o.lf.h = x, y, w, h
            self.put(ctx)
        elif cmd and k == 'A':
            show['sel'] = {(c, i) for c, (_, ps) in enumerate(self.path) for i in range(len(ps))}
            view.redraw()
        elif k in {'DEL', 'X', 'BACK_SPACE'} and show['sel']:
            left = path.drop(self.path, show['sel'])
            if not left:
                self.close(ctx)
                engine.remove([self.o])
                engine.refresh(ctx.scene)
                return {'FINISHED'}
            self.remember()
            self.path = left
            show['sel'] = set()
            self.put(ctx)
        elif step and show['sel']:
            self.remember()
            n = 10 if ev.shift else 1
            for c, i in show['sel']:
                path.shift(self.path[c][1][i], step[0] * n, step[1] * n)
            self.put(ctx)
        elif k == 'C' and not cmd:
            # Open or close the contour the selection is on.
            c = min(show['sel'])[0] if show['sel'] else 0
            self.remember()
            self.path[c][0] = not self.path[c][0]
            self.put(ctx)
        return {'RUNNING_MODAL'}


# ---------------------------------------------------------------- gradients on the canvas

class LF_OT_gradient(Operator):
    """Place the gradient on the canvas. Drag its ends and colors, click the line to add a color, Delete removes one"""
    bl_idname = "uxframe.gradient"
    bl_label = "Edit on canvas"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, ctx):
        a = ctx.view_layer.objects.active
        return engine.is_layer(a) and a.lf.grad_on and not a.lf.shader

    def invoke(self, ctx, ev):
        # Started from the sidebar, so the canvas has to be found first.
        r = next((r for r in ctx.area.regions if r.type == 'WINDOW'), None) if ctx.area else None
        if r is None or view.state['grad']:
            return {'CANCELLED'}
        self.region = r
        self.o = ctx.view_layer.objects.active
        self.grab = None
        self.past = []
        view.state.update(grad={'o': self.o, 'hot': None, 'sel': None},
                          hint="Drag the ends and the colors.  Click the line to add a color, Delete removes it")
        ctx.window_manager.modal_handler_add(self)
        view.redraw()
        return {'RUNNING_MODAL'}

    def close(self):
        view.state.update(grad=None, hint=None)
        view.redraw()

    def store(self, ctx, **k):
        with engine.quiet():
            for a, v in k.items():
                setattr(self.o.lf, a, v)
                engine._override(self.o, a)
        motion.record(self.o, k)
        engine.refresh(ctx.scene, [self.o])
        view.redraw()

    def keep(self):
        lf = self.o.lf
        self.past.append({k: tuple(getattr(lf, k)) if k in engine.VECTORS else getattr(lf, k)
                          for k in ('grad_free', 'grad_pts', 'grad_a', 'grad_b', 'grad_mid', 'grad_angle')})

    def under(self, ctx, m):
        best = None
        for key, (x, y), _ in view.gradient_spots(self.o.lf):
            q = view.to_region(ctx, self.o, x, y)
            d = math.hypot(q.x - m[0], q.y - m[1]) if q else 1e9
            if d < 9 * view.ui() and (best is None or d < best[0] - .5):
                best = (d, key)
        return best and best[1]

    def modal(self, ctx, ev):
        try:
            lf = self.o.lf
        except ReferenceError:
            self.close()
            return {'CANCELLED'}
        if ev.type in NAV or (not self.grab and elsewhere(ctx, ev)):
            return {'PASS_THROUGH'}
        if ctx.view_layer.objects.active != self.o or not lf.grad_on or lf.shader:
            self.close()
            return {'FINISHED', 'PASS_THROUGH'}
        m = (ev.mouse_x - self.region.x, ev.mouse_y - self.region.y)
        show, k = view.state['grad'], ev.type
        with ctx.temp_override(region=self.region):
            return self.act(ctx, ev, lf, m, show, k)

    def act(self, ctx, ev, lf, m, show, k):
        x, y = view.local_px(ctx, m, self.o)
        if k == 'MOUSEMOVE':
            if not self.grab:
                show['hot'] = self.under(ctx, m)
                view.redraw()
                return {'RUNNING_MODAL'}
            key, start = self.grab
            if isinstance(key, int):
                self.slide(ctx, lf, key, x, y)
            else:
                self.place(ctx, ev, lf, key, start, x, y)
        elif k == 'LEFTMOUSE' and ev.value in {'PRESS', 'DOUBLE_CLICK'}:
            key = self.under(ctx, m)
            if key is None:
                p = view.gradient_line(lf)
                d, _, i, t = path.nearest([[False, [path.pt(*q) for q in p]]], x, y)
                mids = grad.read_mid(lf.grad_mid)
                if d < 7 * view.ui() * view.px_size(ctx):
                    t = min(1, max(0, (i + t) / (len(p) - 1)))
                    self.keep()
                    mids.append((t, grad.color_at(grad.stops(lf, engine.color(ctx.scene, lf, 'fill')), t)))
                    mids.sort(key=lambda s: s[0])
                    key = 1 + [s[0] for s in mids].index(t)
                    self.store(ctx, grad_mid=grad.write_mid(mids))
                    show['sel'] = key
                    self.grab = (key, grad.handles(lf))
                    return {'RUNNING_MODAL'}
                if view.bar_under(ctx, m) >= 0 or not view._contains(self.o, x, y):
                    self.close()
                    return {'FINISHED'}
                show['sel'] = None
            else:
                self.keep()
                show['sel'] = key
                self.grab = (key, grad.handles(lf))
            view.redraw()
        elif k == 'LEFTMOUSE' and ev.value == 'RELEASE':
            self.grab = None
        elif ev.value == 'PRESS':
            if k in {'ESC', 'RET', 'NUMPAD_ENTER', 'V'}:
                self.close()
                return {'FINISHED'}
            if k in {'DEL', 'X', 'BACK_SPACE'} and isinstance(show['sel'], int):
                mids = grad.read_mid(lf.grad_mid)
                if 1 <= show['sel'] <= len(mids):
                    self.keep()
                    del mids[show['sel'] - 1]
                    show['sel'] = None
                    self.store(ctx, grad_mid=grad.write_mid(mids))
            if k == 'Z' and (ev.ctrl or ev.oskey) and self.past:
                show['sel'] = None
                self.store(ctx, **self.past.pop())
        return {'RUNNING_MODAL'}

    def slide(self, ctx, lf, i, x, y):
        """Move one color along the line."""
        t = min(1, max(0, grad.along(lf, x, y)))
        if lf.grad_type in {'RADIAL', 'DIAMOND'}:       # those have their colors on the line to the edge
            (a, b, c), _ = grad.rows(lf)
            t = min(1, max(0, a * x + b * y + c))
        mids = grad.read_mid(lf.grad_mid)
        if i == 0:
            return self.store(ctx, grad_a=min([t] + [s[0] for s in mids] + [lf.grad_b]))
        if i > len(mids):
            return self.store(ctx, grad_b=max([t] + [s[0] for s in mids] + [lf.grad_a]))
        lo = mids[i - 2][0] if i > 1 else lf.grad_a
        hi = mids[i][0] if i < len(mids) else lf.grad_b
        mids[i - 1] = (min(hi, max(lo, t)), mids[i - 1][1])
        self.store(ctx, grad_mid=grad.write_mid(mids))

    def place(self, ctx, ev, lf, key, start, x, y):
        (x0, y0), (x1, y1), (x2, y2) = start
        ax, ay, bx, by = x1 - x0, y1 - y0, x2 - x0, y2 - y0
        ratio = math.hypot(bx, by) / (math.hypot(ax, ay) or 1)
        if key == 'START' and lf.grad_type != 'LINEAR':     # the center takes everything along
            d = x - x0, y - y0
            p = [(q[0] + d[0], q[1] + d[1]) for q in start]
        elif key == 'WIDTH':
            L = math.hypot(ax, ay) or 1
            nx, ny = -ay / L, ax / L
            w = max(1, abs((x - x0) * nx + (y - y0) * ny))
            p = [start[0], start[1], (x0 + nx * w, y0 + ny * w)]
        else:
            fixed = (x1, y1) if key == 'START' else (x0, y0)
            if ev.shift:
                x, y = Tool.straighten(x, y, *fixed)
            a, b = ((x, y), fixed) if key == 'START' else (fixed, (x, y))
            k = 1 if lf.grad_type == 'LINEAR' else ratio
            p = [a, b, (a[0] - (b[1] - a[1]) * k, a[1] + (b[0] - a[0]) * k)]
        self.store(ctx, grad_free=True, grad_pts=[v for q in p for v in (q[0] / lf.w, q[1] / lf.h)])


class LF_OT_stop(ops.Layered, Operator):
    """Change the gradient's colors"""
    bl_idname = "uxframe.stop"
    bl_label = "Gradient colors"
    act: EnumProperty(items=[('ADD', "Add", ""), ('REMOVE', "Remove", ""), ('FLIP', "Flip", "")])

    @classmethod
    def description(cls, ctx, p):
        return {'ADD': "Add a color in the widest gap", 'REMOVE': "Remove the last color added in between",
                'FLIP': "Turn the colors around"}[p.act]

    def execute(self, ctx):
        for o in engine.selected(ctx):
            lf = o.lf
            if not lf.grad_on:
                continue
            first = engine.color(ctx.scene, lf, 'fill')
            s, mids = grad.stops(lf, first), grad.read_mid(lf.grad_mid)
            with engine.quiet():
                if self.act == 'ADD':
                    a, b = max(zip(s, s[1:]), key=lambda q: q[1][0] - q[0][0])
                    t = (a[0] + b[0]) / 2
                    mids = sorted(mids + [(t, grad.color_at(s, t))], key=lambda q: q[0])
                elif self.act == 'REMOVE' and mids:
                    e = view.state['grad']
                    i = e['sel'] - 1 if e and isinstance(e['sel'], int) and 1 <= e['sel'] <= len(mids) else -1
                    del mids[i]
                elif self.act == 'FLIP':
                    last = tuple(lf.fill2)
                    lf.fill_token = ""
                    lf.fill, lf.fill2 = last, first
                    lf.grad_a, lf.grad_b = 1 - lf.grad_b, 1 - lf.grad_a
                    mids = [(1 - p, c) for p, c in reversed(mids)]
                lf.grad_mid = grad.write_mid(mids)
                for k in ('grad_mid', 'fill', 'fill2', 'grad_a', 'grad_b', 'fill_token') if self.act == 'FLIP' else ('grad_mid',):
                    engine._override(o, k)
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- presets and conversion

class LF_OT_shape(Operator):
    """Add a shape you can edit point by point"""
    bl_idname = "uxframe.shape"
    bl_label = "Add shape"
    bl_options = {'REGISTER', 'UNDO'}
    what: EnumProperty(items=[('TRIANGLE', "Triangle", ""), ('HEXAGON', "Hexagon", ""), ('STAR', "Star", ""),
                              ('LINE', "Line", "")])
    sides: bpy.props.IntProperty(name="Points", default=0, min=0, max=60, description="0 uses the shape's usual number")

    def execute(self, ctx):
        s, a = ctx.scene, ctx.view_layer.objects.active
        par = None
        if engine.is_layer(a) and a.select_get() and not a.lf.src and not a.lf.component:
            par = a if a.lf.kind == 'FRAME' else engine.parent_of(a)
        n = self.sides or {'TRIANGLE': 3, 'HEXAGON': 6, 'STAR': 5, 'LINE': 2}[self.what]
        p = [[False, [path.pt(0, 0), path.pt(120, 0)]]] if self.what == 'LINE' else \
            path.star(120, 120 * (.866 if n == 3 else 1), max(3, n), .45 if self.what == 'STAR' else 1)
        cx, cy = (par.lf.w / 2, par.lf.h / 2) if par else (0, 0)
        if not par:
            r = engine.tree(s).get(None, [])
            cx = max((x.lf.x + x.lf.w for x in r), default=0) + 140
            cy = min((x.lf.y for x in r), default=0) + 60
        p = path.move(p, lambda x, y: (round(x + cx - 60, 3), round(y + cy - 60, 3)))
        look = dict(stroke_on=True, stroke_w=2, stroke_at='MID', cap='ROUND', stroke=(.09, .1, .13, 1) if par else
                    (1, 1, 1, 1)) if self.what == 'LINE' else dict(fill=(.05, .6, 1, 1))
        o = new_path(s, par, p, self.what.capitalize(), **look)
        o.lf.fill_on = self.what != 'LINE'
        engine.refresh(s)
        ctx.view_layer.update()
        engine.select(ctx, [o])
        view.redraw()
        return {'FINISHED'}


class LF_OT_combine(ops.Layered, Operator):
    """Combine the selected shapes. They stay separate inside, so you can still move and edit them"""
    bl_idname = "uxframe.combine"
    bl_label = "Combine"
    op: EnumProperty(items=[('UNION', "Union", ""), ('SUBTRACT', "Subtract", ""), ('INTERSECT', "Intersect", ""),
                            ('EXCLUDE', "Exclude", "")])

    @classmethod
    def description(cls, ctx, p):
        return {'UNION': "Melt the shapes into one", 'SUBTRACT': "Cut the upper shapes out of the lowest one",
                'INTERSECT': "Keep only where all shapes overlap", 'EXCLUDE': "Keep everything except the overlaps"}[p.op]

    def execute(self, ctx):
        sel = ops.free(engine.selected(ctx))
        if len(sel) == 1 and engine.is_mix(sel[0]):
            with engine.quiet():
                sel[0].lf.op = self.op
                engine._override(sel[0], 'op')
            engine.refresh(ctx.scene)
            view.redraw()
            return {'FINISHED'}
        objs = [o for o in sel if o.lf.kind != 'FRAME']
        if len(objs) < 2:
            self.report({'WARNING'}, "Select two or more shapes to combine. Frames can't be combined")
            return {'CANCELLED'}
        if any(o.lf.kind == 'TEXT' for o in objs):
            self.report({'INFO'}, "Text became paths, so it can be combined")
            objs = [(to_path(ctx, o) or o) if o.lf.kind == 'TEXT' else o for o in objs]
            engine.refresh(ctx.scene)
            ctx.view_layer.update()
        engine.select(ctx, [mix(ctx.scene, self.op, objs)])
        view.redraw()
        return {'FINISHED'}


def mix(scene, op, objs):
    """Put shapes, given back to front, into one combined layer."""
    top = objs[-1]
    look = objs[0] if op == 'SUBTRACT' else top
    par = engine.parent_of(top)
    at = [engine.abs_xy(o) for o in objs]
    ox, oy = engine.origin(par)
    order = top.lf.order
    with engine.quiet():
        g = engine.new_layer(scene, 'VECTOR', par, dict(UNION="Union", SUBTRACT="Subtract", INTERSECT="Intersect",
                                                        EXCLUDE="Exclude")[op])
        for k in KEEP:
            v = getattr(look.lf, k)
            setattr(g.lf, k, tuple(v) if k in engine.VECTORS else v)
        g.lf.op, g.lf.order = op, order
        g.lf.floating = top.lf.floating
        g.lf.x, g.lf.y = min(a[0] for a in at) - ox, min(a[1] for a in at) - oy
        g.lf.w = g.lf.h = 1
        for i, o in enumerate(objs):
            engine.reparent(o, g, i)
            o.lf.opacity = 100
    engine.refresh(scene)
    bpy.context.view_layer.update()
    return g


class LF_OT_morph(ops.Layered, Operator):
    """Turn one shape into another over time. Select the shape to start with, then Shift-click what it should become"""
    bl_idname = "uxframe.morph"
    bl_label = "Morph shapes"
    bl_options = {'REGISTER', 'UNDO'}
    length: bpy.props.FloatProperty(name="Seconds", default=.8, min=.05, soft_max=4, precision=2)
    ease: bpy.props.EnumProperty(name="Easing", items=motion.EASES, default='INOUT')
    place: bpy.props.EnumProperty(name="Place", default='STAY', items=[
        ('STAY', "Stay", "The new shape appears where the first one is"), ('GO', "Travel", "The shape moves to where the other one was")])
    recolor: BoolProperty(name="Change color too", default=True)
    keep: BoolProperty(name="Keep the other layers", default=False)
    back: BoolProperty(name="Back and forth", default=False, description="Repeat, and return the way it came")

    def execute(self, ctx):
        s = [o for o in ops.free(engine.selected(ctx)) if o.lf.kind != 'NONE']
        a = ctx.view_layer.objects.active
        if len(s) < 2:
            self.report({'INFO'}, "Select two shapes: first the one to start with, then what it should become")
            return {'CANCELLED'}
        goals = [o for o in s if o == a] if a in s else [s[-1]]
        rest = sorted((o for o in s if o not in goals), key=lambda o: (not o.lf.poses, engine.abs_xy(o)[0]))
        start, goals = rest[0], rest[1:] + goals
        drawn = {}
        for o in (start, *goals):
            if engine.is_mix(o) or o.lf.kind == 'VECTOR':
                drawn[o] = scaled(o.lf)
            else:
                drawn[o] = contours_of(ctx, o)
            if not drawn[o]:
                self.report({'WARNING'}, f"“{engine.title(o)}” has no outline to morph")
                return {'CANCELLED'}
        looks = [(engine.color(ctx.scene, o.lf, 'fill') if o.lf.fill_on else None, engine.color(ctx.scene, o.lf, 'stroke') if o.lf.stroke_on else None)
                 for o in goals]
        if start.lf.kind != 'VECTOR' or engine.is_mix(start):
            start = to_path(ctx, start)
        lf = start.lf
        ox, oy = engine.abs_xy(start)
        rules = {lf.rule, *(o.lf.rule for o in goals if o.lf.kind == 'VECTOR')}

        def clean(d, rule):         # different ideas of what a hole is would fill or empty shapes halfway
            return combine.text('UNION', ((d, rule),)) if len(rules) > 1 else d
        new = []
        for o in goals:
            p, q = drawn[o], o.lf
            turn = start.rotation_euler.z - o.rotation_euler.z
            c, n = math.cos(turn), math.sin(turn)
            mx, my = lf.w / 2, lf.h / 2
            if self.place == 'GO':
                gx, gy = engine.abs_xy(o)
                dx, dy = gx + q.w / 2 - ox - lf.w / 2, gy + q.h / 2 - oy - lf.h / 2
                r = start.rotation_euler.z
                mx, my = mx + dx * math.cos(r) - dy * math.sin(r), my + dx * math.sin(r) + dy * math.cos(r)
            f = lambda x, y: ((mx + (x - q.w / 2) * c - (y - q.h / 2) * n) * lf.pw / lf.w, (my + (x - q.w / 2) * n + (y - q.h / 2) * c) * lf.ph / lf.h)
            p = path.round_corners(p, q.radius if q.kind == 'VECTOR' else 0)
            new.append(clean(path.text(path.move(p, f)), q.rule if q.kind == 'VECTOR' else 'NONZERO'))
        with engine.quiet():
            if len(rules) > 1:
                lf.path, lf.rule = clean(lf.path, lf.rule), 'NONZERO'
            have = len(morph.poses(lf.poses))
            lf.poses = "|".join([*morph.poses(lf.poses), *new])
            scene = ctx.scene
            fps, at = scene.render.fps, scene.frame_current
            keys = motion.curves(start).get('morph')
            if keys:
                at = max(at, round(max(p.co.x for p in keys[0].keyframe_points)) + round(fps * .4))
            for i, (fill, line) in enumerate(looks):
                end = at + max(1, round(self.length * fps))
                for k, v in ([('morph', float(have + i + 1))] + ([('fill', fill)] if self.recolor and fill and lf.fill_on and not lf.grad_on and
                             not lf.shader and max(abs(x - y) for x, y in zip(fill, engine.color(scene, lf, 'fill'))) > .003 else []) +
                             ([('stroke', line)] if self.recolor and line and lf.stroke_on and
                              max(abs(x - y) for x, y in zip(line, engine.color(scene, lf, 'stroke'))) > .003 else [])):
                    if k == 'morph':
                        lf.morph = float(have + i)
                    motion.insert(start, k, at, self.ease)
                    setattr(lf, k, v)
                    motion.insert(start, k, end, self.ease)
                    engine._override(start, k)
                at = end + round(fps * .4)
            if self.back:
                lf.repeat = 'MIRROR'
                motion.repeat(start)
            scene.frame_end = max(scene.frame_end, at)
        if not self.keep:
            engine.remove(goals)
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, [start])
        motion.play(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_pose(ops.Layered, Operator):
    """Change the row of shapes this layer turns into"""
    bl_idname = "uxframe.pose"
    bl_label = "Shapes"
    bl_options = {'REGISTER', 'UNDO'}
    act: bpy.props.EnumProperty(items=[('LAST', "Remove the last shape", ""), ('ALL', "Remove all shapes", ""), ('KEEP', "Stay like this", "")],
                                options={'SKIP_SAVE', 'HIDDEN'})

    @classmethod
    def description(cls, ctx, p):
        return {'LAST': "Remove the last shape it turns into", 'ALL': "Remove all shapes but its own, with their keyframes",
                'KEEP': "Make the shape as it looks now the layer's only one"}[p.act]

    def execute(self, ctx):
        o = ctx.view_layer.objects.active
        if not engine.is_layer(o) or not o.lf.poses:
            return {'CANCELLED'}
        lf = o.lf
        now = path.parse(engine.path_now(lf)[0]) if self.act == 'KEEP' and lf.morph else None
        with engine.quiet():
            ps = morph.poses(lf.poses)[:-1] if self.act == 'LAST' else []
            lf.poses = "|".join(ps)
            engine._override(o, 'poses')
            for f in motion.curves(o).get('morph', ()):
                if not ps:
                    motion._list(o).remove(f)
                else:
                    for p in f.keyframe_points:
                        p.co.y = min(p.co.y, len(ps))
                    f.update()
            lf.morph = min(lf.morph, len(ps))
            if now:
                lf.radius = 0
                fit(o, now)
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_line(ops.Layered, Operator):
    """Give a line a ready-made way of changing width"""
    bl_idname = "uxframe.line"
    bl_label = "Line width"
    bl_options = {'REGISTER', 'UNDO'}
    form: bpy.props.EnumProperty(items=[(k, k.capitalize(), "") for k in LINES], options={'SKIP_SAVE'})

    @classmethod
    def description(cls, ctx, p):
        return {'EVEN': "The same width all along", 'TAPER': "Runs out to a point", 'SWELL': "Thin at both ends, like a brush stroke",
                'PINCH': "Thin in the middle", 'GROW': "Starts as a point"}[p.form]

    def execute(self, ctx):
        for o in ops.free(engine.selected(ctx)):
            if o.lf.kind != 'VECTOR':
                continue
            with engine.quiet():
                o.lf.wide_on = self.form != 'EVEN'
                o.lf.wide_a, o.lf.wide_m, o.lf.wide_b, o.lf.wide_at = LINES[self.form]
                for k in ('wide_on', 'wide_a', 'wide_m', 'wide_b', 'wide_at'):
                    engine._override(o, k)
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_to_path(ops.Layered, Operator):
    """Turn shapes, text or a combined shape into one path you can edit point by point. Text stops being editable as text"""
    bl_idname = "uxframe.to_path"
    bl_label = "Convert to path"

    def execute(self, ctx):
        out = []
        for o in ops.free(engine.selected(ctx)):
            if o.lf.kind in {'RECT', 'ELLIPSE', 'TEXT'} or engine.is_mix(o):
                n = to_path(ctx, o)
                out.append(n or o)
            else:
                out.append(o)
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, out)
        view.redraw()
        return {'FINISHED'}


SIZES = ('x', 'y', 'w', 'h', 'radius', 'r_tl', 'r_tr', 'r_br', 'r_bl', 'stroke_w', 'shadow_x', 'shadow_y', 'shadow_blur',
         'shadow_spread', 'size', 'gap', 'pt', 'pr', 'pb', 'pl', 'min_w', 'max_w', 'depth', 'bevel', 'lift',
         'dash', 'dash_gap')


def scale(o, k):
    """Make a layer and everything in it k times as large, lines, corners and text included."""
    with engine.quiet():
        for q in engine.subtree(o):
            lf = q.lf
            keep = (lf.x + lf.w / 2, lf.y + lf.h / 2)
            for name in SIZES:
                v = getattr(lf, name)
                if v and not (q is o and name in 'xy'):
                    setattr(lf, name, v * k)
                    engine._override(q, name)
            if 'R' in lf.path:
                p = path.parse(lf.path)
                for v in (v for c in p for v in c[1] if len(v) > 6):
                    v[6] *= k
                lf.path = path.text(p)
                engine._override(q, 'path')
            if q is o:
                lf.x, lf.y = keep[0] - lf.w / 2, keep[1] - lf.h / 2
            lf.lw, lf.lh = lf.w, lf.h


class LF_OT_scale(ops.Layered, Operator):
    """Resize layers together with their lines, corners, shadows and text. Dragging a corner leaves those alone"""
    bl_idname = "uxframe.scale"
    bl_label = "Scale"
    bl_options = {'REGISTER', 'UNDO'}
    by: bpy.props.FloatProperty(name="Scale", default=200, min=1, soft_max=800, max=10000, subtype='PERCENTAGE', precision=0)

    def invoke(self, ctx, ev):
        return ctx.window_manager.invoke_props_dialog(self, width=220)

    def execute(self, ctx):
        for o in ops.free(engine.selected(ctx)):
            scale(o, self.by / 100)
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- SVG in

def set_gradient(lf, g, box):
    """g: type, stops and three points as svgin gives them, in the same space as box."""
    s = g['stops']
    lf.fill, lf.fill2 = s[0][1], s[-1][1]
    lf.grad_on, lf.grad_type, lf.grad_a, lf.grad_b = True, g['type'], s[0][0], s[-1][0]
    lf.grad_mid = grad.write_mid(s[1:-1])
    w, h = max(1.0, box[2] - box[0]), max(1.0, box[3] - box[1])
    lf.grad_pts = [v for x, y in g['pts'] for v in ((x - box[0]) / w, (y - box[1]) / h)]
    lf.grad_free = True


def bring_in(ctx, src, name, at=None, parent=None):
    """Build layers from SVG text. Returns (frame, notes)."""
    w, h, shapes, notes = svgin.read(src)
    if not shapes:
        raise ValueError("There is nothing to draw in this SVG")
    s = ctx.scene
    x, y = at or (0, 0)
    # An SVG cuts off whatever pokes out of it.
    spills = False
    for q in shapes:
        b, m = path.box(q['path']), (q['width'] / 2 if q['stroke'] else 0)
        spills |= b[0] - m < -.5 or b[1] - m < -.5 or b[2] + m > w + .5 or b[3] + m > h + .5
    f = engine.new_layer(s, 'FRAME', parent, name, w=max(1, w), h=max(1, h), x=round(x - w / 2), y=round(y - h / 2),
                         fill_on=False, clip=spills)
    for i, q in enumerate(shapes):
        props = dict(order=i, cx='SCALE', cy='SCALE', rule=q['rule'], cap=q['cap'], join=q['join'], stroke_at='MID',
                     opacity=q['alpha'] * 100)
        if q['stroke']:
            props.update(stroke_on=True, stroke=q['stroke'][0], stroke_w=q['width'])
            if q['dash']:
                props.update(dash_on=True, dash=q['dash'][0], dash_gap=q['dash'][1])
        o = new_path(s, f, q['path'], q['name'], **props)
        if q['fill']:
            with engine.quiet():
                o.lf.fill_on, o.lf.fill = True, q['fill'][0]
                if q['fill'][1]:
                    set_gradient(o.lf, q['fill'][1], path.box(q['path']))
    engine.refresh(s)
    return f, notes


class Incoming:
    def place(self, ctx, items, m=None):
        """items: [(name, svg text)]"""
        par = at = None
        if m is not None and ctx.region_data:
            par = view.frame_under(ctx, m)
            at = view.world_px(ctx, m)
        elif ctx.region_data:
            at = view.world_px(ctx, (ctx.region.width / 2, ctx.region.height / 2))
        if at and par:
            ox, oy = engine.origin(par)
            at = (at[0] - ox, at[1] - oy)
        out, notes = [], []
        for i, (name, src) in enumerate(items):
            try:
                f, more = bring_in(ctx, src, name, at and (at[0] + i * 40, at[1]), par)
                out.append(f)
                notes += [n for n in more if n not in notes]
            except (ValueError, SyntaxError) as e:      # ElementTree's ParseError is a SyntaxError
                self.report({'ERROR'}, f"Couldn't read {name}: {e}")
        if out:
            ctx.view_layer.update()
            engine.select(ctx, out)
        for n in notes:
            self.report({'WARNING'}, n)
        view.redraw()
        return {'FINISHED'} if out else {'CANCELLED'}


class LF_OT_paste(Incoming, Operator):
    """Paste an SVG copied from Figma, a website or a text editor"""
    bl_idname = "uxframe.paste"
    bl_label = "Paste SVG"
    bl_options = {'REGISTER', 'UNDO'}

    def invoke(self, ctx, ev):
        t = ctx.window_manager.clipboard
        if "<svg" not in t:
            return {'PASS_THROUGH'}
        return self.place(ctx, [("Pasted SVG", t)], (ev.mouse_region_x, ev.mouse_region_y))

    def execute(self, ctx):
        t = ctx.window_manager.clipboard
        if "<svg" not in t:
            self.report({'INFO'}, "Copy an SVG first. In Figma: right-click, Copy as, SVG")
            return {'CANCELLED'}
        return self.place(ctx, [("Pasted SVG", t)])


class LF_OT_svg(Incoming, Operator):
    """Open SVG files as editable paths"""
    bl_idname = "uxframe.svg"
    bl_label = "Import SVG"
    bl_options = {'REGISTER', 'UNDO'}
    directory: StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE', 'HIDDEN'})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'SKIP_SAVE', 'HIDDEN'})
    filter_glob: StringProperty(default="*.svg", options={'HIDDEN'})

    def invoke(self, ctx, ev):
        self.at = None
        if self.directory and self.files:
            self.at = (ev.mouse_region_x, ev.mouse_region_y)
            return self.execute(ctx)
        ctx.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, ctx):
        items = []
        for f in self.files:
            p = os.path.join(self.directory, f.name)
            try:
                if os.path.getsize(p) > 20_000_000:
                    raise OSError("the file is larger than 20 MB")
                with open(p, encoding="utf-8", errors="replace") as h:
                    items.append((os.path.splitext(f.name)[0], h.read()))
            except OSError as e:
                self.report({'ERROR'}, f"Couldn't open {f.name}: {e}")
        return self.place(ctx, items, getattr(self, "at", None)) if items else {'CANCELLED'}


class LF_FH_svg(bpy.types.FileHandler):
    bl_idname = "LF_FH_svg"
    bl_label = "SVG as UXFrame paths"
    bl_import_operator = "uxframe.svg"
    bl_file_extensions = ".svg"

    @classmethod
    def poll_drop(cls, ctx):
        return ctx.area is not None and ctx.area.type == 'VIEW_3D' and ctx.scene.lf.enabled


classes = (LF_OT_morph, LF_OT_pose, LF_OT_line, LF_OT_pen, LF_OT_edit_path, LF_OT_shape, LF_OT_combine, LF_OT_gradient, LF_OT_stop, LF_OT_to_path, LF_OT_scale, LF_OT_paste, LF_OT_svg, LF_FH_svg)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
