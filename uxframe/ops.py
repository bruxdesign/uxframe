import math
import time
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty
from bpy.types import Operator
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Euler, Quaternion, Vector
from . import engine, library, motion, parts, geom, snapping, typeset, view, proc

U = engine.U


class Layered:
    """Operators that need at least one selected layer."""
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, ctx):
        return any(engine.is_layer(o) for o in ctx.selected_objects)


def free(objs):
    """Layers whose place in the tree may change. Contents of an instance follow the main component."""
    return [o for o in objs if not o.lf.src]


# ---------------------------------------------------------------- canvas setup

def look_flat(rv):
    rv.view_perspective = 'ORTHO'
    rv.view_rotation = Quaternion((1, 0, 0, 0))


def _setup_view(ctx, area):
    sp = area.spaces.active
    look_flat(sp.region_3d)
    sp.shading.type = 'RENDERED'
    ov = sp.overlay
    for k in ('show_floor', 'show_axis_x', 'show_axis_y', 'show_axis_z', 'show_ortho_grid', 'show_cursor',
              'show_object_origins', 'show_outline_selected', 'show_text', 'show_extras', 'show_relationship_lines',
              'show_stats'):
        if hasattr(ov, k):
            setattr(ov, k, False)
    sp.show_gizmo = False
    sp.show_region_ui = True
    sp.show_region_toolbar = False
    sp.clip_end = 300


def setup_scene(scene):
    scene.lf.enabled = True
    ids = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items]
    scene.render.engine = next((e for e in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT') if e in ids), scene.render.engine)
    scene.view_settings.look = 'None'
    w = bpy.data.worlds.get("LF Canvas") or bpy.data.worlds.new("LF Canvas")
    if bpy.app.version < (5, 0, 0):
        w.use_nodes = True
    bg = next((n for n in w.node_tree.nodes if n.type == 'BACKGROUND'), None)
    if bg is None:
        bg = w.node_tree.nodes.new('ShaderNodeBackground')
        out = w.node_tree.nodes.new('ShaderNodeOutputWorld')
        w.node_tree.links.new(bg.outputs[0], out.inputs[0])
    scene.world = w
    scene.render.fps, scene.frame_start, scene.frame_end = 30, 0, 90
    scene.frame_set(0)
    scene.sync_mode = 'FRAME_DROP'         # animations keep their pace even when the canvas can't draw every frame
    engine.color_management(scene)


def open_workspace(ctx, scene):
    """Switch to the Design workspace, creating it as a copy of the current one the first time."""
    win = ctx.window
    ws = next((w for w in bpy.data.workspaces if w.get("uxframe")), None)
    fresh = ws is None
    if fresh:
        old = win.workspace
        # Lets Blender bring the previous scene back along with the previous workspace.
        old.use_pin_scene = True
        before = set(bpy.data.workspaces)
        bpy.ops.workspace.duplicate()
        ws = next(iter(set(bpy.data.workspaces) - before), old)
        if ws != old:
            ws.name = "Design"
            ws["uxframe"] = True
            ws.use_pin_scene = True
    win.workspace = ws
    # Blender switches workspaces between events, so the rest has to wait a moment.
    bpy.app.timers.register(lambda: _finish_workspace(win, ws, scene, fresh), first_interval=.1)


def _finish_workspace(win, ws, scene, fresh, tries=[0]):
    if win.workspace != ws and tries[0] < 20:
        tries[0] += 1
        return .1
    tries[0] = 0
    win.scene = scene
    views = [a for a in win.screen.areas if a.type == 'VIEW_3D']
    if not views:
        return None
    main = max(views, key=lambda a: a.width * a.height)
    if fresh:
        for a in [a for a in win.screen.areas if a != main]:
            try:
                with bpy.context.temp_override(window=win, screen=win.screen, area=a):
                    bpy.ops.screen.area_close()
            except RuntimeError:
                pass        # some layouts can't lose an area; the canvas works beside it
        main = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    region = next(r for r in main.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=main, region=region):
        _setup_view(bpy.context, main)
        bpy.ops.wm.tool_set_by_id(name=view.TOOL_ID, space_type='VIEW_3D')

    def later():
        for r in main.regions:
            if r.type == 'UI':
                try:
                    r.active_panel_category = "UXFrame"
                except (AttributeError, TypeError):
                    pass
        return fit(main)
    bpy.app.timers.register(later, first_interval=.3)
    return None


class LF_OT_tint(Operator):
    """Give some words of a text their own color"""
    bl_idname = "uxframe.tint"
    bl_label = "Color words"
    bl_options = {'REGISTER', 'UNDO'}
    act: EnumProperty(items=[('ADD', "Add", ""), ('REMOVE', "Remove", "")], options={'SKIP_SAVE', 'HIDDEN'})
    index: IntProperty(options={'SKIP_SAVE', 'HIDDEN'})
    words: StringProperty(name="Words", description="As they are written in the text", options={'SKIP_SAVE'})
    color: FloatVectorProperty(name="Color", subtype='COLOR_GAMMA', size=4, min=0, max=1, default=(.36, .29, .95, 1))

    def invoke(self, ctx, ev):
        return self.execute(ctx) if self.act == 'REMOVE' else ctx.window_manager.invoke_props_dialog(self, width=260)

    def execute(self, ctx):
        o = ctx.view_layer.objects.active
        if not engine.is_layer(o) or o.lf.kind != 'TEXT':
            return {'CANCELLED'}
        lf = o.lf
        ts = typeset.tints(lf)
        if self.act == 'REMOVE':
            if self.index < len(ts):
                ts.pop(self.index)
        else:
            w = self.words.strip()
            i = lf.text.lower().find(w.lower()) if w else -1
            if i < 0:
                self.report({'WARNING'}, f"“{w}” isn't in this text" if w else "Type the words to color")
                return {'CANCELLED'}
            j = i + len(w)
            cut = []
            for a, b, c in ts:          # the new color wins where two meet
                cut += [(a, min(b, i), c), (max(a, j), b, c)]
            ts = [t for t in cut if t[1] > t[0]] + [(i, j, tuple(self.color))]
        lf.tints = typeset.write_tints(ts)
        view.redraw()
        return {'FINISHED'}


class LF_OT_start(Operator):
    """Open a flat design canvas in its own workspace and scene. Your existing scenes are left alone"""
    bl_idname = "uxframe.start"
    bl_label = "Start designing"
    bl_options = {'REGISTER', 'UNDO'}

    sample: BoolProperty(name="Sample file", options={'SKIP_SAVE'})

    def execute(self, ctx):
        scene = next((s for s in bpy.data.scenes if s.lf.enabled), None)
        if scene is None:
            scene = bpy.data.scenes.new("Design")
            setup_scene(scene)
        if self.sample:
            from . import sample
            sample.build(scene)
        elif not engine.tree(scene):
            engine.new_layer(scene, 'FRAME', None, "Desktop", w=1440, h=900)
            engine.refresh(scene)
        if ctx.window:
            open_workspace(ctx, scene)
        return {'FINISHED'}


def fit(area, objs=None):
    """Zoom so the given layers, or every artboard, fill the viewport."""
    try:
        rv = area.spaces.active.region_3d
        to = framing(area, rv.view_rotation, objs) if rv else None
    except (ReferenceError, AttributeError):
        return None
    if to:
        rv.view_location, rv.view_distance = to
        area.tag_redraw()
    return None


def glide(area, rotation, seconds=.45):
    """Turn the view smoothly, ending with everything in frame."""
    rv = area.spaces.active.region_3d
    to = framing(area, rotation)
    if not to:
        rv.view_rotation = rotation
        return
    r0, l0, d0 = rv.view_rotation.copy(), rv.view_location.copy(), rv.view_distance
    start = time.time()

    def step():
        try:
            k = min(1, (time.time() - start) / seconds)
            blend_view(rv, (r0, l0, d0), (rotation, *to), k)
            area.tag_redraw()
        except ReferenceError:
            return None
        return None if k >= 1 else 1 / 60
    bpy.app.timers.register(step)


def blend_view(rv, a, b, k):
    k = k * k * (3 - 2 * k)
    rv.view_rotation = a[0].slerp(b[0], k)
    rv.view_location = a[1].lerp(b[1], k)
    rv.view_distance = a[2] + (b[2] - a[2]) * k


def framing(area, rotation, objs=None):
    """The view location and distance that show the layers from the given angle."""
    ctx = bpy.context
    try:
        region = next(r for r in area.regions if r.type == 'WINDOW')
    except (ReferenceError, StopIteration, AttributeError):
        return None
    if ctx.window is None:
        return None
    objs = objs or engine.tree(ctx.window.scene).get(None, [])
    if not objs:
        return None
    pts = [view.matrix(o) @ Vector((x * o.lf.w / 2 * U, y * o.lf.h / 2 * U, 0)) for o in objs for x in (-1, 1)
           for y in (-1, 1)]
    q = rotation.inverted()
    loc = [q @ p for p in pts]
    lo, hi = [min(p[i] for p in loc) for i in (0, 1, 2)], [max(p[i] for p in loc) for i in (0, 1, 2)]
    side = sum(r.width for r in area.regions if r.type == 'UI' and r.width > 1)
    wide = max(100, region.width - side - 120)
    tall = max(100, region.height - 220)
    # In an orthographic view, the longer side of the region spans distance * sensor / lens.
    lens = area.spaces.active.lens
    px = max((hi[0] - lo[0]) / wide, (hi[1] - lo[1]) / tall, 1e-4)
    distance = px * max(region.width, region.height) * lens / 72
    mid = Vector(((lo[0] + hi[0]) / 2 + side / 2 * px, (lo[1] + hi[1]) / 2 - 15 * px, (lo[2] + hi[2]) / 2))
    return rotation @ mid, distance


class LF_OT_fit(Operator):
    """Zoom to fit"""
    bl_idname = "uxframe.fit"
    bl_label = "Zoom to fit"
    selection: BoolProperty(options={'SKIP_SAVE'})

    def execute(self, ctx):
        if ctx.area.type == 'VIEW_3D':
            fit(ctx.area, engine.selected(ctx) if self.selection else None)
        return {'FINISHED'}


class LF_OT_flip(Operator):
    """Switch between the flat canvas and an angled 3D view"""
    bl_idname = "uxframe.flip"
    bl_label = "Flat or 3D view"

    def execute(self, ctx):
        rv = ctx.region_data or ctx.space_data.region_3d
        if view.is_flat(rv):
            glide(ctx.area, Euler((math.radians(52), 0, math.radians(32))).to_quaternion())
        else:
            rv.view_perspective = 'ORTHO'
            glide(ctx.area, Quaternion((1, 0, 0, 0)))
        return {'FINISHED'}


class LF_OT_tool(Operator):
    """Pick a tool"""
    bl_idname = "uxframe.tool"
    bl_label = "Tool"
    tool: StringProperty()

    def execute(self, ctx):
        ctx.scene.lf.tool = self.tool
        view.state['hover'] = None
        view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- mouse

class LF_OT_hover(Operator):
    bl_idname = "uxframe.hover"
    bl_label = "Hover"
    bl_options = {'INTERNAL'}

    def invoke(self, ctx, ev):
        if view.active(ctx) and ctx.region_data:
            a = ctx.view_layer.objects.active
            if engine.is_layer(a):
                engine.sync_index(ctx.scene, a)     # names sort differently after undo or rename
            m = (ev.mouse_region_x, ev.mouse_region_y)
            b = view.bar_under(ctx, m)
            h = view.pick(ctx, m, deep=ev.ctrl) if b < 0 and ctx.scene.lf.tool == 'SELECT' else None
            grip = None
            if b < 0 and ctx.scene.lf.tool == 'SELECT':
                g = view.guide_under(ctx, m)
                grip = ('GUIDE', *g[:3]) if g else view.scroll_under(ctx, m) or view.spacing_under(ctx, m)
                if grip is None and view.handle_under(ctx, m) is None:
                    grip = view.turn_under(ctx, m)
            alt = ev.value == 'PRESS' if ev.type in {'LEFT_ALT', 'RIGHT_ALT'} else ev.alt
            rolls = view.scrollers(ctx, m) if b < 0 else ()
            if (b, h, grip, alt, rolls) != tuple(view.state[k] for k in ('bar', 'hover', 'grip', 'measure', 'rolls')):
                view.state.update(bar=b, hover=h, grip=grip, measure=alt, rolls=rolls)
                ctx.area.tag_redraw()
        return {'PASS_THROUGH'}


def ui_size():
    return bpy.context.preferences.system.ui_scale


class Pointer:
    """Everything the mouse does on the canvas."""

    def invoke(self, ctx, ev):
        if not view.active(ctx) or not ctx.region_data:
            return {'PASS_THROUGH'}
        m = self.m0 = (ev.mouse_region_x, ev.mouse_region_y)
        i = view.bar_under(ctx, m)
        if i >= 0:
            kind = view.BAR[i][0]
            if kind == 'FIT':
                bpy.ops.uxframe.fit()
            elif kind == '3D':
                bpy.ops.uxframe.flip()
            elif kind == 'PARTS':
                bpy.ops.uxframe.picker('INVOKE_DEFAULT')
            elif kind == 'SNAP':
                bpy.ops.uxframe.snapping('INVOKE_DEFAULT')
            else:
                bpy.ops.uxframe.tool(tool=kind)
            return {'FINISHED'}
        view.state['hover'] = None
        self.p0 = view.world_px(ctx, m)
        self.objs, self.later = [], None
        tool = ctx.scene.lf.tool
        if tool == 'PEN':
            bpy.ops.uxframe.pen('INVOKE_DEFAULT')
            return {'FINISHED'}
        ruler = view.ruler_under(ctx, m)
        guide = view.guide_under(ctx, m) if ruler is None else None
        if ruler is not None or guide:
            self._start_guide(ctx, ruler, guide)
        elif view.scroll_under(ctx, m):
            self._start_roll(ctx, view.scroll_under(ctx, m), m)
        elif tool != 'SELECT':
            self.mode = 'DRAW'
            self.p0 = self._point(ctx, ev, m)
            q = view.world_to_region(ctx, *self.p0)
            self.d0 = (q.x, q.y) if q else m
        else:
            grip = None if self.double else view.handle_under(ctx, m)
            space = None if grip or self.double or ev.shift else view.spacing_under(ctx, m)
            turn = None if grip or space or self.double or ev.shift else view.turn_under(ctx, m)
            if grip:
                self._start_resize(ctx, grip)
            elif space:
                self._start_space(ctx, space)
            elif turn is not None:
                self._start_turn(ctx)
            else:
                if self._start_press(ctx, ev, m) is False:
                    return {'FINISHED'}
        ctx.window_manager.modal_handler_add(self)
        view.state['busy'] = True
        return {'RUNNING_MODAL'}

    # -- pressing on the canvas

    def _start_press(self, ctx, ev, m):
        cur = ctx.view_layer.objects.active
        o = view.pick(ctx, m, deep=ev.ctrl or ev.oskey, inward=self.double)
        if self.double and o and o.lf.kind == 'TEXT':
            engine.select(ctx, [o])
            bpy.ops.uxframe.edit_text('INVOKE_DEFAULT')
            return False
        if self.double and o and o.lf.kind == 'VECTOR' and not engine.is_mix(o) and (o == cur or engine.parent_of(o) is None):
            engine.select(ctx, [o])
            bpy.ops.uxframe.edit_path('INVOKE_DEFAULT')
            return False
        # Pressing on something already selected keeps the whole selection, so it can be dragged.
        sel = engine.selected(ctx)
        held = None
        if not self.double and not ev.shift and not ev.ctrl:
            under = view.hits(ctx, m)
            held = next((s for s in reversed(sel) if s in under), None)
        if held:
            self.later = o if o != held or len(sel) > 1 else None
            self.mode = 'PRESS'
        elif o:
            if ev.shift and o.select_get():
                o.select_set(False)
                view.redraw()
                return False
            engine.select(ctx, [o], add=ev.shift)
            self.mode = 'PRESS'
        else:
            if not ev.shift:
                engine.select(ctx, [])
            self.mode = 'MARQUEE'
        view.redraw()

    def _start_move(self, ctx, ev):
        objs = free(engine.selected(ctx))
        objs = [o for o in objs if not o.lf.locked]
        if not objs:
            self.mode = 'IDLE'
            return
        self.before = [(o, engine.parent_of(o), o.lf.order, o.lf.x, o.lf.y) for o in objs]
        self.copies = ev.alt
        self.at = [engine.abs_xy(o) for o in objs]
        self.around = [view.box_of(o) for o in objs]
        if ev.alt:
            objs = [engine.duplicate(ctx.scene, o) for o in objs]
            engine.refresh(ctx.scene)
            engine.select(ctx, objs)
        self.objs = objs
        self.mode = 'MOVE'

    def _move(self, ctx, ev, m):
        p = view.world_px(ctx, m)
        dx, dy = p[0] - self.p0[0], p[1] - self.p0[1]
        free_x = free_y = True
        if ev.shift:
            free_x = abs(dx) > abs(dy)
            free_y = not free_x
            dx, dy = (dx, 0) if free_x else (0, dy)
        lead = self.objs[0]
        cur = engine.parent_of(lead)
        under = view.frame_under(ctx, m, skip=set(self.objs))
        # Stay in an auto layout frame while the mouse is over it, so dragging there means reordering.
        if cur and cur.lf.mode != 'NONE' and not lead.lf.floating and (not cur.lf.is_set or lead.lf.is_component) and \
                view._contains(cur, *view.local_px(ctx, m, cur)):
            under = cur
        if under and under != cur and lead.lf.kind == 'FRAME' and \
                (under.lf.w < lead.lf.w or under.lf.h < lead.lf.h) and not cur:
            under = None
        # An instance can't live inside the component it copies.
        if under and any(q.lf.component in engine.chain(under) for o in self.objs for q in engine.subtree(o)
                         if q.lf.component):
            under = cur
        if lead.lf.is_component and engine.is_layer(cur) and cur.lf.is_set:
            under = cur     # variants stay in their set
        if motion.recording(ctx.scene) and not self.copies:
            under = cur     # recorded, a drag is a movement and not a new place in the layer tree
        if engine.is_mix(cur):          # parts of a combined shape stay in it
            under = cur
        if under != cur:
            for o in self.objs:
                engine.reparent(o, under)
            cur = under
        auto = cur and cur.lf.mode != 'NONE'
        view.show([])
        if auto and not lead.lf.floating:
            self._reorder(ctx, m, cur)
        else:
            sx = sy = 0
            set_ = ctx.scene.lf
            if set_.snap and not ev.ctrl:
                b = snapping.around([(q[0] + dx, q[1] + dy, q[2], q[3]) for q in self.around])
                lines, others = view.targets(ctx, cur, set(self.objs), b)
                every = (0, .5, 1)
                sx, sy, marks = snapping.snap(b, lines, others, set_.snap_reach * ui_size() * view.px_size(ctx),
                                              (every if free_x else (), every if free_y else ()), set_.snap_gaps)
                view.show(marks)
            whole = round if set_.snap_px else float
            with engine.quiet():
                for o, a in zip(self.objs, self.at):
                    ox, oy = engine.origin(cur, o)
                    x, y = a[0] + dx + sx - ox, a[1] + dy + sy - oy
                    # Rounding would undo a snap, and take away what lies between pixels already.
                    o.lf.x = x if sx or not free_x or view.state['guides'] and self._held(0) else whole(x)
                    o.lf.y = y if sy or not free_y or view.state['guides'] and self._held(1) else whole(y)
        engine.refresh(ctx.scene)

    @staticmethod
    def _held(ax):
        """Is something lined up on this axis right now?"""
        return any(g[0] == ax for g in view.state['guides']) or any(m[1] == ax for m in view.state['marks'])

    def _reorder(self, ctx, m, frame):
        x, y = (a + b for a, b in zip(view.local_px(ctx, m, frame), engine.roll(frame)))
        row = frame.lf.mode == 'ROW'
        rest = [k for k in engine.tree(ctx.scene).get(frame, ()) if k not in self.objs]
        i = 0
        for k in rest:
            mid = k.lf.x + k.lf.w / 2 if row else k.lf.y + k.lf.h / 2
            if not k.lf.floating and (x if row else y) > mid:
                i = rest.index(k) + 1
        for n, k in enumerate(rest[:i] + self.objs + rest[i:]):
            k.lf.order = n

    # -- resizing

    def _start_resize(self, ctx, grip):
        o = self.o = engine.selected(ctx)[0]
        lf = o.lf
        self.grip, self.mode = grip, 'RESIZE'
        self.start = (lf.x, lf.y, lf.w, lf.h, lf.sx, lf.sy)
        p = engine.parent_of(o)
        self.home = engine.abs_xy(p) if p else (0, 0)
        self.over = lf.overrides

    def _resize(self, ctx, ev, m):
        o, lf = self.o, self.o.lf
        x, y, w, h = self.start[:4]
        if engine.parent_of(o):         # a combined shape's box moves along with its parts
            a = engine.abs_xy(engine.parent_of(o))
            x, y = x + self.home[0] - a[0], y + self.home[1] - a[1]
        p = view.world_px(ctx, m)
        dx, dy = p[0] - self.p0[0], p[1] - self.p0[1]
        ang = -sum(c.rotation_euler.z for c in engine.chain(o))
        c, s = math.cos(ang), math.sin(ang)
        dx, dy = dx * c + dy * s, -dx * s + dy * c
        gx, gy = self.grip
        flat = abs(ang) < 1e-4
        view.show([])
        if flat and ctx.scene.lf.snap and not ev.ctrl:
            par, set_ = engine.parent_of(o), ctx.scene.lf
            ax, ay = engine.origin(par, o)
            # The box as it would be without snapping. Alt moves the far side along.
            two = 2 if ev.alt else 1
            now = [ax + x, ay + y, w, h]
            for i, (g, d) in enumerate(((gx, dx), (gy, dy))):
                if g == 1:
                    now[i + 2] += d * two
                    now[i] -= d * (two - 1)
                elif g == 0:
                    now[i] += d
                    now[i + 2] -= d * two
            if now[2] > 1 and now[3] > 1:
                which = tuple(() if g == .5 else (g,) for g in (gx, gy))
                lines, others = view.targets(ctx, par, {o}, now)
                ddx, ddy, marks = snapping.snap(tuple(now), lines, others, set_.snap_reach * ui_size() * view.px_size(ctx), which,
                                                set_.snap_gaps, set_.snap_sizes)
                if not ev.alt or not any(m[0] == 'SIZE' for m in marks):
                    view.show(marks)
                    dx, dy = dx + ddx, dy + ddy
        mx, my = (0 if gx == .5 else 1 if gx else -1), (0 if gy == .5 else 1 if gy else -1)
        k = 2 if ev.alt else 1
        whole = round if ctx.scene.lf.snap_px else float
        nw = max(1, (float if self._held(0) else whole)(w + dx * mx * k)) if mx else w
        nh = max(1, (float if self._held(1) else whole)(h + dy * my * k)) if my else h
        if ev.shift and w and h:
            r = max(nw / w, nh / h) if mx and my else nw / w if mx else nh / h
            nw, nh = max(1, w * r), max(1, h * r)
        # The edge opposite the grip stays put, unless Alt resizes around the middle.
        ox = 0 if ev.alt or not mx else mx * (nw - w) / 2
        oy = 0 if ev.alt or not my else my * (nh - h) / 2
        r = -o.rotation_euler.z
        ox, oy = ox * math.cos(r) - oy * math.sin(r), ox * math.sin(r) + oy * math.cos(r)
        with engine.quiet():
            if mx or ev.shift:
                lf.w, lf.sx = nw, 'FIXED'
                engine._override(o, 'w'), engine._override(o, 'sx')
            if my or ev.shift:
                lf.h, lf.sy = nh, 'FIXED'
                engine._override(o, 'h'), engine._override(o, 'sy')
            lf.x, lf.y = x + w / 2 + ox - lf.w / 2, y + h / 2 + oy - lf.h / 2
        engine.refresh(ctx.scene, [o])

    # -- scroll bars

    def _start_roll(self, ctx, g, m):
        o = self.o = ctx.scene.objects[g[1]]
        self.mode, self.axis = 'ROLL', g[2]
        self.room = next(b[4] for b in view.scroll_bars(ctx, o) if b[0] == self.axis)
        self.from_ = view.local_px(ctx, m, o)[self.axis]
        self.start, self.over = engine.roll(o)[self.axis], o.lf.overrides

    def _roll(self, ctx, m, settle=False):
        from . import scroll
        d = view.local_px(ctx, m, self.o)[self.axis] - self.from_
        far = (self.o.lf.far_x, self.o.lf.far_y)[self.axis]
        scroll.to(self.o, self.axis, self.start + d / self.room * far, settle)
        engine.refresh(ctx.scene, [self.o])
        view.state.update(grip=('ROLL', self.o.name, self.axis), rolls=(self.o.name,))

    # -- turning, spacing and ruler guides

    def _start_turn(self, ctx):
        o = self.o = engine.selected(ctx)[0]
        self.mode, self.turn0 = 'TURN', o.rotation_euler.z
        x, y, w, h = view.box_of(o)
        self.mid = x + w / 2, y + h / 2
        self.a0 = math.atan2(self.p0[1] - self.mid[1], self.p0[0] - self.mid[0])

    def _turn(self, ctx, ev, m):
        p = view.world_px(ctx, m)
        deg = math.degrees(math.atan2(p[1] - self.mid[1], p[0] - self.mid[0]) - self.a0) - math.degrees(self.turn0)
        deg = (deg + 180) % 360 - 180
        if ev.shift:
            deg = round(deg / 15) * 15
        elif ctx.scene.lf.snap and not ev.ctrl:
            near = round(deg / 45) * 45         # upright, flat and diagonal hold on a little
            deg = near if abs(deg - near) < 2.5 else round(deg) if ctx.scene.lf.snap_px else deg
        self.o.rotation_euler.z = -math.radians(deg)
        view.state['say'] = f"{round(deg, 1):g}°"
        engine.refresh(ctx.scene, [self.o])

    def _start_space(self, ctx, g):
        self.mode, self.space = 'SPACE', g
        self.objs = [o for o in engine.selected(ctx) if not o.lf.src]
        self.before = [(o, o.lf.x, o.lf.y) for o in self.objs]
        self.around = [view.box_of(o) for o in self.objs]

    def _space(self, ctx, ev, m):
        ax, i, _, _, gap = self.space
        p = view.world_px(ctx, m)
        # The first one stays, so the handle under the mouse moves by half a gap plus all gaps before it.
        v = gap + (p[ax] - self.p0[ax]) / (i + .5)
        v = max(0, round(v / 10) * 10 if ev.shift else round(v) if ctx.scene.lf.snap_px else v)
        with engine.quiet():
            for (o, x, y), b, at in zip(self.before, self.around, snapping.spread(ax, self.around, v)):
                o.lf.x, o.lf.y = (x + at - b[0], y) if ax == 0 else (x, y + at - b[1])
        engine.refresh(ctx.scene)
        view.show(snapping.gap_marks(ax, view.box_of(self.objs[0]), [view.box_of(o) for o in self.objs[1:]]))

    def _start_guide(self, ctx, ax, g):
        self.mode, self.guide = 'GUIDE', g
        self.was = (ctx.scene.lf.guides, [(f, f.lf.guides) for f in engine.tree(ctx.scene).get(None, ())])
        if g:
            view.change_guides(ctx, g[0], drop=[(g[1], g[2])])
        self.axis = g[1] if g else ax
        view.state['pull'] = (self.axis, g[2] if g else self.p0[self.axis], (0, 0))

    def _artboard(self, ctx, m):
        h = view.hits(ctx, m)
        r = engine.chain(h[0])[0] if h else None
        return r if r is not None and r.lf.kind == 'FRAME' else None

    def _guide(self, ctx, ev, m):
        ax, p, s = self.axis, view.world_px(ctx, m), ctx.scene.lf
        r = self._artboard(ctx, m)
        v = p[ax]
        view.show([])
        if s.snap and not ev.ctrl:
            lines, _ = view.targets(ctx, r, set(), (*p, 0, 0))
            d = snapping.snap((*p, 0, 0), [(*q[:4], 'GRID') for q in lines if q[4] != 'GUIDE'], [], s.snap_reach * ui_size() * view.px_size(ctx),
                              ((0,), ()) if ax == 0 else ((), (0,)), False)
            v += d[ax]
            v = v if d[ax] else round(v)
        view.state['pull'] = (ax, v, engine.abs_xy(r) if r else (0, 0))

    def _drop_guide(self, ctx, m):
        if view.ruler_under(ctx, m) is None and 0 <= m[0] <= ctx.region.width and 0 <= m[1] <= ctx.region.height:
            view.change_guides(ctx, self._artboard(ctx, m), add=[(self.axis, view.state['pull'][1])])

    # -- drawing new layers

    def _draw_new(self, ctx, ev, m):
        kind = ctx.scene.lf.tool
        p = self._point(ctx, ev, m, self.p0) if kind != 'TEXT' else view.world_px(ctx, m)
        view.show([])
        x0, y0 = min(p[0], self.p0[0]), min(p[1], self.p0[1])
        w, h = abs(p[0] - self.p0[0]), abs(p[1] - self.p0[1])
        if ev.shift:
            w = h = max(w, h)
            x0, y0 = (self.p0[0] if p[0] > self.p0[0] else self.p0[0] - w), (self.p0[1] if p[1] > self.p0[1] else self.p0[1] - h)
        click = max(abs(m[0] - self.m0[0]), abs(m[1] - self.m0[1])) < 4
        if click:
            x0, y0 = self.p0
            w = h = 100
        parent = view.frame_under(ctx, self.m0)
        if kind == 'LINE':
            return self._draw_line(ctx, ev, p, parent)
        ox, oy = engine.origin(parent)
        props = dict(x=round(x0 - ox), y=round(y0 - oy))
        if kind == 'TEXT':
            props.update(text="", size=16)
            if parent is None:
                props['fill'] = (1, 1, 1, 1)
            if not click:
                props.update(sx='FIXED', w=max(1, round(w)))
        else:
            props.update(w=max(1, round(w)), h=max(1, round(h)))
        order = None
        o = engine.new_layer(ctx.scene, kind, parent, **props)
        if parent and parent.lf.mode != 'NONE':
            self.objs = [o]
            self._reorder(ctx, self.m0, parent)
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, [o])
        ctx.scene.lf.tool = 'SELECT'
        if kind == 'TEXT':
            bpy.ops.uxframe.edit_text('INVOKE_DEFAULT')

    def _point(self, ctx, ev, m, start=None):
        """The mouse as a place on the canvas, lined up with what is near. start: the other corner of what is being drawn."""
        p, s = view.world_px(ctx, m), ctx.scene.lf
        view.show([])
        if s.tool == 'TEXT' and start is None:
            return p
        if s.snap and not ev.ctrl and not (ev.shift and start):
            par = view.frame_under(ctx, self.m0)
            reach = s.snap_reach * ui_size() * view.px_size(ctx)
            if start and s.tool != 'LINE' and abs(p[0] - start[0]) > 1 and abs(p[1] - start[1]) > 1:
                b = (min(p[0], start[0]), min(p[1], start[1]), abs(p[0] - start[0]), abs(p[1] - start[1]))
                lines, others = view.targets(ctx, par, set(), b)
                which = (1,) if p[0] > start[0] else (0,), (1,) if p[1] > start[1] else (0,)
                dx, dy, marks = snapping.snap(b, lines, others, reach, which, s.snap_gaps, s.snap_sizes)
            else:
                return view.near(ctx, p, par)
            view.show(marks)
            p = p[0] + dx, p[1] + dy
        return p

    def _draw_line(self, ctx, ev, p, parent):
        from . import path, pen
        a = (round(self.p0[0]), round(self.p0[1]))
        b = tuple(round(v) for v in (pen.Tool.straighten(*p, *a) if ev.shift else p))
        if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 2:
            b = (a[0] + 100, a[1])
        ox, oy = engine.origin(parent)
        o = pen.new_path(ctx.scene, parent, [[False, [path.pt(a[0] - ox, a[1] - oy), path.pt(b[0] - ox, b[1] - oy)]]], "Line",
                         stroke_on=True, stroke_w=2, stroke_at='MID', cap='ROUND',
                         stroke=(.09, .1, .13, 1) if parent else (1, 1, 1, 1), floating=bool(parent and parent.lf.mode != 'NONE'))
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, [o])
        ctx.scene.lf.tool = 'SELECT'

    # -- event loop

    def modal(self, ctx, ev):
        m = (ev.mouse_region_x, ev.mouse_region_y)
        if ev.type == 'MOUSEMOVE' or ev.type.endswith(('SHIFT', 'ALT', 'CTRL')):
            far = max(abs(m[0] - self.m0[0]), abs(m[1] - self.m0[1])) >= 4
            if self.mode == 'PRESS' and far:
                self._start_move(ctx, ev)
            if self.mode == 'MOVE':
                self._move(ctx, ev, m)
            elif self.mode == 'RESIZE':
                self._resize(ctx, ev, m)
            elif self.mode in {'TURN', 'SPACE', 'GUIDE'} and (far or self.mode == 'GUIDE'):
                {'TURN': self._turn, 'SPACE': self._space, 'GUIDE': self._guide}[self.mode](ctx, ev, m)
            elif self.mode == 'ROLL' and (far or view.state['grip']):
                self._roll(ctx, m)
            elif self.mode == 'MARQUEE' and far:
                view.state['marquee'] = (self.m0, m)
                self._marquee(ctx, m, ev.shift)
            elif self.mode == 'DRAW' and far:
                at = self._point(ctx, ev, m, self.p0)
                if ctx.scene.lf.tool == 'LINE' and ev.shift:
                    from . import pen
                    at = pen.Tool.straighten(*at, *self.p0)
                w, h = abs(at[0] - self.p0[0]), abs(at[1] - self.p0[1])
                if ev.shift and ctx.scene.lf.tool != 'LINE':
                    w = h = max(w, h)
                    at = (self.p0[0] + math.copysign(w, at[0] - self.p0[0]), self.p0[1] + math.copysign(h, at[1] - self.p0[1]))
                q = view.world_to_region(ctx, *at)
                view.state['draft'] = (self.d0, (q.x, q.y) if q else m)
                view.state['say'] = f"{round(w):g} × {round(h):g}"
            view.redraw()
        elif ev.type == 'LEFTMOUSE' and ev.value == 'RELEASE':
            if self.mode == 'DRAW':
                self._clear()
                self._draw_new(ctx, ev, m)
            elif self.mode == 'PRESS' and self.later:
                engine.select(ctx, [self.later])
            elif self.mode == 'MOVE' and not self.copies:
                for o, p, _, x, y in self.before:
                    if engine.parent_of(o) == p and (p is None or p.lf.mode == 'NONE' or o.lf.floating):
                        motion.record(o, ('x', 'y'), {'x': x, 'y': y})
            elif self.mode == 'RESIZE' and motion.recording(ctx.scene):
                was = dict(zip(('x', 'y', 'w', 'h'), self.start))
                motion.record(self.o, [k for k in was if getattr(self.o.lf, k) != was[k]], was)
            elif self.mode == 'TURN':
                motion.record(self.o, [motion.TURN], {motion.TURN: self.turn0})
            elif self.mode == 'SPACE':
                for o, x, y in self.before:
                    motion.record(o, [k for k, v in (('x', x), ('y', y)) if getattr(o.lf, k) != v], {'x': x, 'y': y})
            elif self.mode == 'GUIDE':
                self._drop_guide(ctx, m)
            elif self.mode == 'ROLL' and view.state['grip']:
                self._roll(ctx, m, True)
                k = ('roll_x', 'roll_y')[self.axis]
                motion.record(self.o, [k], {k: self.start})
            self._clear()
            return {'FINISHED'}
        elif ev.type in {'ESC', 'RIGHTMOUSE'} and ev.value == 'PRESS':
            self._cancel(ctx)
            self._clear()
            return {'CANCELLED'}
        return {'RUNNING_MODAL'}

    def _marquee(self, ctx, m, add):
        x0, x1 = sorted((self.m0[0], m[0]))
        y0, y1 = sorted((self.m0[1], m[1]))
        t = engine.tree(ctx.scene)
        got = []
        for r in t.get(None, ()):
            inner = view._contains(r, *view.local_px(ctx, self.m0, r)) and r.lf.kind == 'FRAME'
            for o in (t.get(r, ()) if inner else [r]):
                c = view.corners(ctx, o)
                if c and not o.lf.locked and o.lf.visible and min(p.x for p in c) <= x1 and \
                        max(p.x for p in c) >= x0 and min(p.y for p in c) <= y1 and max(p.y for p in c) >= y0:
                    got.append(o)
        engine.select(ctx, got, add)

    def _cancel(self, ctx):
        if self.mode == 'MOVE':
            if self.copies:
                engine.remove(self.objs)
            with engine.quiet():
                for o, p, order, x, y in self.before:
                    if engine.parent_of(o) != p:
                        o.parent = p
                    o.lf.x, o.lf.y, o.lf.order = x, y, order
            engine.select(ctx, [b[0] for b in self.before])
            engine.refresh(ctx.scene)
        elif self.mode == 'RESIZE':
            lf = self.o.lf
            with engine.quiet():
                lf.x, lf.y, lf.w, lf.h, lf.sx, lf.sy = self.start
                lf.overrides = self.over
            engine.refresh(ctx.scene, [self.o])

        elif self.mode == 'TURN':
            self.o.rotation_euler.z = self.turn0
            engine.refresh(ctx.scene, [self.o])
        elif self.mode == 'SPACE':
            with engine.quiet():
                for o, x, y in self.before:
                    o.lf.x, o.lf.y = x, y
            engine.refresh(ctx.scene)
        elif self.mode == 'ROLL':
            with engine.quiet():
                setattr(self.o.lf, ('roll_x', 'roll_y')[self.axis], self.start)
                self.o.lf.overrides = self.over
            engine.refresh(ctx.scene, [self.o])
        elif self.mode == 'GUIDE':
            ctx.scene.lf.guides = self.was[0]
            for f, g in self.was[1]:
                f.lf.guides = g

    def _clear(self):
        view.state.update(guides=[], marks=[], marquee=None, draft=None, busy=False, pull=None, say=None, grip=None)
        view.redraw()


class LF_OT_pointer(Pointer, Operator):
    """Select, move, resize and draw layers"""
    bl_idname = "uxframe.pointer"
    bl_label = "Canvas pointer"
    bl_options = {'UNDO', 'INTERNAL'}
    double: BoolProperty(options={'SKIP_SAVE'})


# ---------------------------------------------------------------- typing

class LF_OT_edit_text(Operator):
    """Type into the text layer. Esc or a click outside finishes"""
    bl_idname = "uxframe.edit_text"
    bl_label = "Edit text"
    bl_options = {'UNDO'}

    def invoke(self, ctx, ev):
        o = ctx.view_layer.objects.active
        if not engine.is_layer(o) or o.lf.kind != 'TEXT' or not view.active(ctx):
            return {'CANCELLED'}
        self.o = o
        view.state.update(edit=o, caret=len(o.lf.text), all=bool(o.lf.text))
        ctx.window_manager.modal_handler_add(self)
        view.redraw()
        return {'RUNNING_MODAL'}

    def _put(self, s, back=0, ahead=0):
        lf, st = self.o.lf, view.state
        t, c = lf.text, st['caret']
        if st['all']:
            t, c, back, ahead = "", 0, 0, 0
        lf.text = t[:max(0, c - back)] + s + t[c + ahead:]
        st.update(caret=max(0, c - back) + len(s), all=False)

    def modal(self, ctx, ev):
        st = view.state
        try:
            lf = self.o.lf
        except ReferenceError:
            st['edit'] = None
            return {'CANCELLED'}
        k, cmd = ev.type, ev.ctrl or ev.oskey
        if k == 'LEFTMOUSE' and ev.value in {'PRESS', 'DOUBLE_CLICK'}:
            x, y = view.local_px(ctx, (ev.mouse_region_x, ev.mouse_region_y), self.o)
            if view._contains(self.o, x, y):
                st.update(caret=view.caret_at(lf, x, y), all=view.twice(ev))
                view.redraw()
                return {'RUNNING_MODAL'}
            return self._done(ctx)
        if ev.value != 'PRESS' or k in {'MOUSEMOVE', 'TIMER', 'WINDOW_DEACTIVATE'}:
            return {'RUNNING_MODAL'}
        if k in {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM'}:
            return {'PASS_THROUGH'}
        n = len(lf.text)
        if k == 'ESC' or (k in {'RET', 'NUMPAD_ENTER'} and cmd):
            return self._done(ctx)
        elif k in {'RET', 'NUMPAD_ENTER'}:
            self._put("\n")
        elif k == 'BACK_SPACE':
            self._put("", back=1)
        elif k == 'DEL':
            self._put("", ahead=1)
        elif k == 'LEFT_ARROW':
            st.update(caret=0 if st['all'] else max(0, st['caret'] - 1), all=False)
        elif k == 'RIGHT_ARROW':
            st.update(caret=n if st['all'] else min(n, st['caret'] + 1), all=False)
        elif k in {'UP_ARROW', 'DOWN_ARROW'}:
            i, x = view.caret_xy(lf, st['caret'])
            lh = typeset.line_height(lf)
            st.update(caret=view.caret_at(lf, x, (i + (1 if k == 'DOWN_ARROW' else -1) + .5) * lh), all=False)
        elif k in {'HOME', 'END'}:
            lines = typeset.lines_of(lf)
            i, _ = view.caret_xy(lf, st['caret'])
            st.update(caret=lines[i][0] + (len(lines[i][1]) if k == 'END' else 0), all=False)
        elif cmd and k == 'A':
            st['all'] = True
        elif cmd and k == 'C' and st['all']:
            ctx.window_manager.clipboard = lf.text
        elif cmd and k == 'V':
            self._put(ctx.window_manager.clipboard.replace("\r", ""))
        elif ev.unicode and ev.unicode.isprintable() and not cmd:
            self._put(ev.unicode)
        view.redraw()
        return {'RUNNING_MODAL'}

    def _done(self, ctx):
        view.state.update(edit=None, all=False)
        if not self.o.lf.text.strip():
            engine.remove([self.o])
            engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- layer commands

class LF_OT_add(Operator):
    """Add a layer inside the selected frame, or on the canvas"""
    bl_idname = "uxframe.add"
    bl_label = "Add layer"
    bl_options = {'REGISTER', 'UNDO'}
    kind: EnumProperty(items=[('FRAME', "Frame", ""), ('RECT', "Rectangle", ""), ('ELLIPSE', "Ellipse", ""),
                              ('TEXT', "Text", "")])
    label: StringProperty()
    w: FloatProperty(default=100)
    h: FloatProperty(default=100)
    artboard: BoolProperty()

    def execute(self, ctx):
        s = ctx.scene
        a = ctx.view_layer.objects.active
        par = None
        if not self.artboard and engine.is_layer(a) and a.select_get() and not a.lf.src and not a.lf.component:
            par = a if a.lf.kind == 'FRAME' else engine.parent_of(a)
        k = {} if self.kind == 'TEXT' else dict(w=self.w, h=self.h)
        if par:
            k.update(x=round((par.lf.w - self.w) / 2), y=round((par.lf.h - self.h) / 2))
        else:
            roots = engine.tree(s).get(None, [])
            if roots:
                k.update(x=max(r.lf.x + r.lf.w for r in roots) + 80, y=min(r.lf.y for r in roots))
        o = engine.new_layer(s, self.kind, par, self.label or None, **k)
        engine.refresh(s)
        ctx.view_layer.update()
        engine.select(ctx, [o])
        if self.artboard and ctx.area and ctx.area.type == 'VIEW_3D':
            fit(ctx.area)
        view.redraw()
        return {'FINISHED'}


class LF_OT_delete(Layered, Operator):
    """Delete the selected layers and everything in them"""
    bl_idname = "uxframe.delete"
    bl_label = "Delete"

    def execute(self, ctx):
        s = engine.selected(ctx)
        # Part of an instance can only be hidden, since the main component decides what exists.
        for o in s:
            if o.lf.src:
                o.lf.visible = False
        gone = free(s)
        up = engine.parent_of(gone[0]) if gone else None
        for o in [c for g in gone for c in engine.subtree(g) if c.lf.is_component]:
            for i in [i for i in ctx.scene.objects if i.lf.component == o and i.lf.src is None]:
                engine.detach(i)
            for i in [i for i in ctx.scene.objects if i.lf.component == o]:      # swapped inside another instance
                with engine.quiet():
                    i.lf.component = None
                    i.lf.overrides = ""
        engine.remove(gone)
        while (engine.is_mix(up) or engine.is_layer(up) and up.lf.is_set) and not any(engine.is_layer(k) for k in up.children):     # nothing left inside
            empty, up = up, engine.parent_of(up)
            engine.remove([empty])
        engine.refresh(ctx.scene)
        engine.sync_index(ctx.scene, up)
        view.state['hover'] = None
        view.redraw()
        return {'FINISHED'}


class LF_OT_duplicate(Layered, Operator):
    """Duplicate the selected layers. A main component gives an instance"""
    bl_idname = "uxframe.duplicate"
    bl_label = "Duplicate"

    def execute(self, ctx):
        new = []
        for o in free(engine.selected(ctx)):
            if parts.set_of(o) and o.lf.is_component:       # in a set, a copy is another variant
                new.append(parts.add_variant(ctx.scene, o))
                continue
            n = engine.duplicate(ctx.scene, o)
            with engine.quiet():
                p = engine.parent_of(o)
                if p is None:
                    n.lf.x += o.lf.w + 80
                elif p.lf.mode == 'NONE':
                    n.lf.x += 10
                    n.lf.y += 10
                for k in engine.tree(ctx.scene).get(p, ()):
                    if k != n and k.lf.order > o.lf.order:
                        k.lf.order += 1
                n.lf.order = o.lf.order + 1
            new.append(n)
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, new)
        view.redraw()
        return {'FINISHED'}


def wrap_in_frame(ctx, objs, **props):
    par = engine.parent_of(objs[0])
    objs = [o for o in objs if engine.parent_of(o) == par]
    x0, y0 = min(o.lf.x for o in objs), min(o.lf.y for o in objs)
    x1, y1 = max(o.lf.x + o.lf.w for o in objs), max(o.lf.y + o.lf.h for o in objs)
    f = engine.new_layer(ctx.scene, 'FRAME', par, x=x0, y=y0, w=x1 - x0, h=y1 - y0, fill_on=False, clip=False)
    with engine.quiet():
        f.lf.order = objs[0].lf.order
        for i, o in enumerate(objs):
            engine.reparent(o, f, i)
    return f


class LF_OT_frame_selection(Layered, Operator):
    """Put the selected layers in a new frame"""
    bl_idname = "uxframe.frame_selection"
    bl_label = "Frame selection"

    def execute(self, ctx):
        objs = free(engine.selected(ctx))
        if not objs:
            return {'CANCELLED'}
        f = wrap_in_frame(ctx, objs)
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, [f])
        view.redraw()
        return {'FINISHED'}


class LF_OT_ungroup(Layered, Operator):
    """Take the layers out of the frame and remove it"""
    bl_idname = "uxframe.ungroup"
    bl_label = "Ungroup"

    def execute(self, ctx):
        out = []
        for f in free(engine.selected(ctx)):
            if not (f.lf.kind == 'FRAME' or engine.is_mix(f)) or f.lf.component or f.lf.is_component:
                continue
            kids = engine.tree(ctx.scene).get(f, [])
            for i, k in enumerate(kids):
                engine.reparent(k, engine.parent_of(f), f.lf.order)
            out += kids
            engine.remove([f])
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, out)
        view.redraw()
        return {'FINISHED'}


class LF_OT_auto_layout(Layered, Operator):
    """Arrange with auto layout. Several layers, or a shape, are framed first"""
    bl_idname = "uxframe.auto_layout"
    bl_label = "Add auto layout"

    def execute(self, ctx):
        objs = free(engine.selected(ctx))
        if not objs:
            self.report({'INFO'}, "Edit the main component to change its layout")
            return {'CANCELLED'}
        f = objs[0]
        fresh = len(objs) > 1 or f.lf.kind != 'FRAME'
        if fresh:
            f = wrap_in_frame(ctx, objs)
        kids = engine.tree(ctx.scene).get(f, [])
        lf = f.lf
        with engine.quiet():
            if kids:
                # Read direction, spacing and padding from how the layers already sit.
                wide = max(k.lf.x + k.lf.w for k in kids) - min(k.lf.x for k in kids)
                tall = max(k.lf.y + k.lf.h for k in kids) - min(k.lf.y for k in kids)
                row = wide - max(k.lf.w for k in kids) > tall - max(k.lf.h for k in kids)
                pos, size = ('x', 'w') if row else ('y', 'h')
                kids.sort(key=lambda k: getattr(k.lf, pos))
                gaps = [getattr(b.lf, pos) - getattr(a.lf, pos) - getattr(a.lf, size) for a, b in zip(kids, kids[1:])]
                lf.mode = 'ROW' if row else 'COL'
                lf.gap = max(0, round(sum(gaps) / len(gaps))) if gaps else 8
                lf.pl, lf.pt = (max(0, round(min(getattr(k.lf, a) for k in kids))) for a in ('x', 'y'))
                lf.pr = max(0, round(lf.w - max(k.lf.x + k.lf.w for k in kids)))
                lf.pb = max(0, round(lf.h - max(k.lf.y + k.lf.h for k in kids)))
                for i, k in enumerate(kids):
                    k.lf.order = i
                c = [getattr(k.lf, 'y' if row else 'x') + getattr(k.lf, 'h' if row else 'w') / 2 for k in kids]
                s = [getattr(k.lf, 'y' if row else 'x') for k in kids]
                lf.cross = 'CENTER' if max(c) - min(c) < max(s) - min(s) - .5 else 'START'
                if engine.parent_of(f) or fresh:
                    lf.sx = lf.sy = 'HUG'
            else:
                lf.mode = 'COL'
                lf.pt = lf.pr = lf.pb = lf.pl = 16
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, [f])
        view.redraw()
        return {'FINISHED'}


class LF_OT_nudge(Layered, Operator):
    """Nudge the selected layers"""
    bl_idname = "uxframe.nudge"
    bl_label = "Nudge"
    dx: IntProperty()
    dy: IntProperty()

    def execute(self, ctx):
        far = ctx.scene.lf.nudge
        dx, dy = (d // 10 * far if abs(d) == 10 else d for d in (self.dx, self.dy))
        for o in free(engine.selected(ctx)):
            p = engine.parent_of(o)
            if p and p.lf.mode != 'NONE' and not o.lf.floating:
                step = self.dx if p.lf.mode == 'ROW' else self.dy
                kids = engine.tree(ctx.scene)[p]
                i = kids.index(o)
                j = i + (step > 0) - (step < 0)
                if 0 <= j < len(kids):
                    kids[i].lf.order, kids[j].lf.order = j, i
            else:
                was = {'x': o.lf.x, 'y': o.lf.y}
                with engine.quiet():
                    o.lf.x += dx
                    o.lf.y += dy
                motion.record(o, [k for k in was if getattr(o.lf, k) != was[k]], was)
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_arrange(Layered, Operator):
    """Change the stacking order"""
    bl_idname = "uxframe.arrange"
    bl_label = "Arrange"
    to: EnumProperty(items=[('FRONT', "Bring to front", ""), ('UP', "Bring forward", ""), ('DOWN', "Send backward", ""),
                            ('BACK', "Send to back", "")])

    def execute(self, ctx):
        for o in free(engine.selected(ctx)):
            kids = engine.tree(ctx.scene)[engine.parent_of(o)]
            i = kids.index(o)
            kids.pop(i)
            j = {'FRONT': len(kids), 'UP': min(len(kids), i + 1), 'DOWN': max(0, i - 1), 'BACK': 0}[self.to]
            kids.insert(j, o)
            for n, k in enumerate(kids):
                k.lf.order = n
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_step(Operator):
    """Move the selection through the layer tree"""
    bl_idname = "uxframe.step"
    bl_label = "Step through layers"
    how: EnumProperty(items=[('IN', "Into", ""), ('OUT', "Out", ""), ('NONE', "Deselect", "")])

    def execute(self, ctx):
        a = ctx.view_layer.objects.active
        if ctx.scene.lf.tool != 'SELECT':
            ctx.scene.lf.tool = 'SELECT'
        elif self.how == 'NONE' or not engine.is_layer(a):
            engine.select(ctx, [])
        elif self.how == 'OUT':
            if engine.parent_of(a):
                engine.select(ctx, [engine.parent_of(a)])
        elif a.lf.kind == 'TEXT':
            bpy.ops.uxframe.edit_text('INVOKE_DEFAULT')
        elif a.lf.kind == 'VECTOR':
            bpy.ops.uxframe.edit_path('INVOKE_DEFAULT')
        else:
            k = engine.tree(ctx.scene).get(a)
            if k:
                engine.select(ctx, k)
        view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- components and styles

class LF_OT_component(Layered, Operator):
    """Turn the selection into a main component. Instances follow every change you make to it"""
    bl_idname = "uxframe.component"
    bl_label = "Create component"

    def execute(self, ctx):
        s = free(engine.selected(ctx))
        if not s:
            return {'CANCELLED'}
        f = s[0]
        if len(s) == 1 and (f.lf.is_component or f.lf.is_set):
            return {'CANCELLED'}
        if len(s) > 1 or f.lf.kind != 'FRAME' or f.lf.component:
            f = wrap_in_frame(ctx, s)
        f.lf.is_component = True
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, [f])
        view.redraw()
        return {'FINISHED'}


class LF_OT_instance(Operator):
    """Place an instance of this component in the selected frame, or on the canvas"""
    bl_idname = "uxframe.instance"
    bl_label = "Insert instance"
    bl_options = {'REGISTER', 'UNDO'}
    name: StringProperty()

    def execute(self, ctx):
        a = ctx.scene.objects.get(self.name)
        if not a or not a.lf.is_component:
            return {'CANCELLED'}
        t = ctx.view_layer.objects.active
        par = None
        if engine.is_layer(t) and t.select_get() and not t.lf.src:
            par = t if t.lf.kind == 'FRAME' and not t.lf.component and not t.lf.is_component and not t.lf.is_set else engine.parent_of(t)
            if engine.is_layer(par) and par.lf.is_set:
                par = None
        if par and any(p == a for p in engine.chain(par)):
            par = None
        o = engine.instance(ctx.scene, a, par)
        if par:
            with engine.quiet():
                o.lf.x, o.lf.y = 0, 0
        engine.refresh(ctx.scene)
        ctx.view_layer.update()
        engine.select(ctx, [o])
        view.redraw()
        return {'FINISHED'}


class LF_OT_instance_do(Layered, Operator):
    """Work with the selected instance"""
    bl_idname = "uxframe.instance_do"
    bl_label = "Instance"
    act: EnumProperty(items=[('MAIN', "Go to main component", ""), ('RESET', "Reset changes", ""),
                             ('DETACH', "Detach instance", "")])

    def execute(self, ctx):
        o = ctx.view_layer.objects.active
        root = next((p for p in reversed(engine.chain(o)) if p.lf.component and not p.lf.src), None)
        if not root:
            return {'CANCELLED'}
        if self.act == 'MAIN':
            near = parts.instance_of(o) or root
            to = engine.component_of(near)
            if engine.borrowed(to):
                self.report({'INFO'}, f"“{parts.name(to)}” belongs to {library.origin(ctx.scene, to)}. Open the library to edit it")
                return {'CANCELLED'}
            engine.select(ctx, [to])
            if ctx.area.type == 'VIEW_3D':
                fit(ctx.area, [parts.set_of(to) or to])
        elif self.act == 'RESET':
            with engine.quiet():
                if root.lf.src is None and o == root and "lf_kept" in o:
                    del o["lf_kept"]
                for s in engine.subtree(o):
                    if s.lf.src is not None and s.lf.component is not None:
                        s.lf.component = None       # swapped parts go back too
                    s.lf.overrides = ""
        else:
            engine.detach(root)
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_picker(Operator):
    """Pick a component to place"""
    bl_idname = "uxframe.picker"
    bl_label = "Components"

    def execute(self, ctx):
        ctx.scene.lf.find = ""
        bpy.ops.wm.call_panel(name="LF_PT_picker", keep_open=False)
        return {'FINISHED'}


class LF_OT_place(Pointer, Operator):
    """Click to pick it up, then click on the canvas to put it down"""
    bl_idname = "uxframe.place"
    bl_label = "Place component"
    bl_options = {'UNDO', 'INTERNAL'}
    name: StringProperty()
    sid: StringProperty(options={'SKIP_SAVE'})      # for a component that is still in a library: the library's ID and its own
    uid: StringProperty(options={'SKIP_SAVE'})

    def invoke(self, ctx, ev):
        self.region = next((r for r in ctx.area.regions if r.type == 'WINDOW'), None) if ctx.area else None
        try:
            self.comp = library.bring(ctx.scene, self.sid, self.uid) if self.sid else ctx.scene.objects.get(self.name)
        except library.Trouble as e:
            self.report({'WARNING'}, str(e))
            return {'CANCELLED'}
        if self.region is None or ctx.area.type != 'VIEW_3D' or not self.comp:
            return {'CANCELLED'}
        ctx.scene.lf.tool = 'SELECT'
        self.objs, self.copies, self.later, self.mode = [], True, None, 'MOVE'
        self.was = [o for o in ctx.selected_objects if engine.is_layer(o)]
        view.state.update(busy=True, bar=-1, hover=None, hint=f"Click where “{parts.name(self.comp)}” should go.  Esc puts it away")
        ctx.window_manager.modal_handler_add(self)
        view.redraw()
        return {'RUNNING_MODAL'}

    def modal(self, ctx, ev):
        from . import pen
        if ev.type in pen.NAV:
            return {'PASS_THROUGH'}
        m = (ev.mouse_x - self.region.x, ev.mouse_y - self.region.y)
        with ctx.temp_override(region=self.region):
            if ev.type in {'ESC', 'RIGHTMOUSE'} and ev.value == 'PRESS':
                engine.remove(self.objs)
                library.tidy(ctx.scene)
                engine.refresh(ctx.scene)
                engine.select(ctx, self.was)
                return self.stop({'CANCELLED'})
            if ev.type == 'MOUSEMOVE' and not pen.elsewhere(ctx, ev):
                if not self.objs:
                    o = engine.instance(ctx.scene, self.comp)
                    x, y = view.world_px(ctx, m)
                    with engine.quiet():
                        o.lf.x, o.lf.y = round(x - o.lf.w / 2), round(y - o.lf.h / 2)
                    engine.refresh(ctx.scene)
                    with engine.quiet():
                        o.lf.x, o.lf.y = round(x - o.lf.w / 2), round(y - o.lf.h / 2)
                    ctx.view_layer.update()
                    self.objs, self.p0, self.at = [o], (x, y), [(o.lf.x, o.lf.y)]
                    self.before = []
                    engine.select(ctx, [o])
                self._move(ctx, ev, m)
                view.redraw()
            elif ev.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and ev.value == 'PRESS' and self.objs and \
                    not pen.elsewhere(ctx, ev):
                return self.stop({'FINISHED'})
        return {'RUNNING_MODAL'}

    def stop(self, result):
        self._clear()
        view.state['hint'] = None
        view.redraw()
        return result


def _choices(self, ctx):
    m = engine.tree(ctx.scene)
    LF_OT_swap.found = [(c.name, n, "") for n, c in parts.everything(ctx.scene, m)] + \
        [(f"{s.sid}/{i['id']}", f"{i['name']}  ({s.name})", "") for s in ctx.scene.lf.shelves
         for i in library.shown(s)] or [('NONE', "No components yet", "")]
    return LF_OT_swap.found


class LF_OT_swap(Operator):
    """Replace this with another component. Changes stay where the new one has a matching layer"""
    bl_idname = "uxframe.swap"
    bl_label = "Swap component"
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = "to"
    found = []
    to: EnumProperty(items=_choices, options={'SKIP_SAVE'})
    layers: StringProperty(options={'SKIP_SAVE', 'HIDDEN'}, description="The instances to swap. Empty means the selected one")

    def invoke(self, ctx, ev):
        ctx.window_manager.invoke_search_popup(self)
        return {'FINISHED'}

    def execute(self, ctx):
        a = ctx.view_layer.objects.active
        o = parts.instance_of(a) if engine.is_layer(a) else None
        objs = [ctx.scene.objects.get(n) for n in self.layers.split("|")] if self.layers else [o]
        if not any(objs):
            return {'CANCELLED'}
        try:
            c = library.bring(ctx.scene, *self.to.split("/")) if self.to not in ctx.scene.objects and "/" in self.to else \
                ctx.scene.objects.get(self.to)
            if c is None:
                return {'CANCELLED'}
            for o in filter(None, objs):
                parts.switch(ctx.scene, o, c)
        except (ValueError, library.Trouble) as e:
            self.report({'WARNING'}, str(e))
            return {'CANCELLED'}
        view.redraw()
        return {'FINISHED'}


class LF_OT_expose(Operator):
    """Put this on every instance's panel, so it can be changed there without opening the layers"""
    bl_idname = "uxframe.expose"
    bl_label = "Component property"
    bl_options = {'REGISTER', 'UNDO'}
    kind: EnumProperty(items=[('visible', "Show or hide", ""), ('text', "Text", ""), ('component', "Component", "")])
    on: BoolProperty(default=True)

    def execute(self, ctx):
        a = ctx.view_layer.objects.active
        if not engine.is_layer(a) or parts.main_of(a) is None:
            return {'CANCELLED'}
        parts.expose(ctx.scene, a, self.kind, self.on)
        view.redraw()
        return {'FINISHED'}


class LF_OT_variant(Operator):
    """Work with a component's variants"""
    bl_idname = "uxframe.variant"
    bl_label = "Variants"
    bl_options = {'REGISTER', 'UNDO'}
    act: EnumProperty(items=[('ADD', "Add variant", ""), ('COMBINE', "Combine as variants", ""), ('AXIS', "Add property", ""),
                             ('DROP', "Remove property", "")])
    index: IntProperty(options={'SKIP_SAVE'})

    @classmethod
    def description(cls, ctx, p):
        return {'ADD': "Copy this as another version of the same component",
                'COMBINE': "Make the selected components versions of one. Names like Button/Primary become its properties",
                'AXIS': "Another way in which versions differ, such as size", 'DROP': "Remove this property from all variants"}[p.act]

    def execute(self, ctx):
        s, a = ctx.scene, ctx.view_layer.objects.active
        sel = [o for o in engine.selected(ctx) if o.lf.is_component]
        if self.act == 'COMBINE':
            sel = [o for o in sel if parts.set_of(o) is None]
            if len(sel) < 2:
                self.report({'WARNING'}, "Select two or more main components")
                return {'CANCELLED'}
            title, vals = parts.from_names(sel)
            pick = [parts.make_set(s, sel, title, vals)]
        elif self.act == 'ADD':
            c = parts.main_of(a) if engine.is_layer(a) else None
            if c is None and engine.is_layer(a) and a.lf.is_set:
                c = parts.variants(a)[-1]
            if c is None:
                return {'CANCELLED'}
            pick = [parts.add_variant(s, c)]
        else:
            f = a if a.lf.is_set else parts.set_of(parts.main_of(a))
            if f is None:
                return {'CANCELLED'}
            ax = parts.axes(f)
            with engine.quiet():
                if self.act == 'AXIS':
                    if len(ax) >= parts.AXES:
                        self.report({'WARNING'}, f"A set can have up to {parts.AXES} properties")
                        return {'CANCELLED'}
                    n = next(n for n in ["Size", "State", "Style"] + [f"Option {i}" for i in range(1, 99)] if n not in ax)
                    for v in parts.variants(f):
                        parts.put_values(v, {**parts.values(v), n: "Default"})
                elif len(ax) > 1 and self.index < len(ax):
                    n = list(ax)[self.index]
                    for v in parts.variants(f):
                        parts.put_values(v, {k: x for k, x in parts.values(v).items() if k != n})
            pick = [a]
        engine.refresh(s)
        ctx.view_layer.update()
        engine.select(ctx, pick)
        view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- motion

class LF_OT_key(Layered, Operator):
    """Remember this setting at the current time. Set it differently at another time and the layer moves between the two"""
    bl_idname = "uxframe.key"
    bl_label = "Add keyframe"
    what: StringProperty()

    def execute(self, ctx):
        n = next((g[2] for g in motion.GROUPS if g[0] == self.what), ())
        for o in engine.selected(ctx):
            for name in proc.used(o.lf, n):
                if name in {'x', 'y'} and engine.parent_of(o) and engine.parent_of(o).lf.mode != 'NONE' and not o.lf.floating:
                    self.report({'WARNING'}, "Auto layout decides this layer's position. Use Move instead")
                    continue
                motion.insert(o, name, ctx.scene.frame_current, 'INOUT')
        engine.refresh(ctx.scene)
        return {'FINISHED'}


class LF_OT_unkey(Layered, Operator):
    """Remove these keyframes. The layer keeps the look it has now"""
    bl_idname = "uxframe.unkey"
    bl_label = "Remove keyframes"
    what: StringProperty(description="Which group. Empty means all")
    here: BoolProperty(options={'SKIP_SAVE'})

    def execute(self, ctx):
        frame = ctx.scene.frame_current
        for o in engine.selected(ctx):
            fcs = motion._list(o)
            for g, _, ns in motion.GROUPS:
                if self.what in {"", g}:
                    for f in [f for n in ns for f in motion.curves(o).get(n, ())]:
                        if self.here:
                            for p in [p for p in f.keyframe_points if abs(p.co.x - frame) < .5]:
                                f.keyframe_points.remove(p)
                        if not self.here or not len(f.keyframe_points):
                            fcs.remove(f)
            if not motion.curves(o):
                with engine.quiet():
                    o.lf.repeat = 'ONCE'
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_ease(Layered, Operator):
    """How the change runs between keyframes"""
    bl_idname = "uxframe.ease"
    bl_label = "Easing"
    what: StringProperty()
    ease: EnumProperty(name="Easing", items=motion.EASES)

    @classmethod
    def description(cls, ctx, p):
        return next(e[2] for e in motion.EASES if e[0] == p.ease)

    def execute(self, ctx):
        for o in engine.selected(ctx):
            for g, _, ns in motion.GROUPS:
                if self.what in {"", g}:
                    for f in [f for n in ns for f in motion.curves(o).get(n, ())]:
                        for p in f.keyframe_points:
                            motion._ease(p, self.ease)
                        f.update()
        motion._last.clear()
        motion.play(ctx.scene)
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_move(Layered, Operator):
    """Give the selected layers a ready-made movement, starting at the current time"""
    bl_idname = "uxframe.move"
    bl_label = "Animate"
    key: EnumProperty(items=[(k, v[0], "") for k, v in list(motion.MOVES.items()) + list(motion.LOOPS.items())])
    leave: BoolProperty(name="Leave", description="Make the layers go away instead of appear")
    length: FloatProperty(name="Seconds", default=.5, min=.05, soft_max=3, step=5, precision=2)
    gap: FloatProperty(name="Delay between layers", default=.1, min=0, soft_max=1, step=1, precision=2)
    inside: BoolProperty(name="One after another inside",
                         description="Animate what is in the selected frame, piece by piece, instead of the frame as a whole")
    ease: EnumProperty(name="Easing", items=motion.EASES, default='OUT')

    def invoke(self, ctx, ev):
        loop = self.key in motion.LOOPS
        self.length = motion.LOOPS[self.key][4] if loop else 1.0 if self.key == 'DRAW' else .5
        self.ease = 'INOUT' if self.key == 'DRAW' else 'SPRING' if self.key == 'POP' and not self.leave else 'IN' if self.leave else 'OUT'
        self.gap = .1
        # A frame without a look of its own is only there to hold its contents, so those move one after another.
        s = engine.selected(ctx)
        f = s[0].lf if len(s) == 1 else None
        self.inside = not loop and f is not None and f.kind == 'FRAME' and f.component is None and \
            not (f.fill_on or f.stroke_on or f.image or f.shader) and len(engine.tree(ctx.scene).get(s[0], ())) > 1
        return self.execute(ctx)

    def draw(self, ctx):
        l = self.layout
        l.prop(self, "length")
        if self.key not in motion.LOOPS:
            l.prop(self, "ease")
            l.prop(self, "inside")
            l.prop(self, "gap")

    def execute(self, ctx):
        s = ctx.scene
        objs = engine.selected(ctx)
        if self.inside:
            t = engine.tree(s)
            objs = [k for o in objs for k in (t.get(o, ()) if not engine.is_mix(o) else [o])] or objs
        if self.key == 'DRAW':
            objs = [q for o in objs for q in engine.subtree(o, False) if q.lf.kind == 'VECTOR' and q.lf.stroke_on and q.lf.stroke_w > 0]
            if not objs:
                self.report({'INFO'}, "This draws paths that have a stroke. Shapes can be converted to paths first")
                return {'CANCELLED'}
        for p in {engine.parent_of(o) for o in objs} - {None}:
            f = p.lf
            if f.kind == 'FRAME' and f.clip and f.scroll == 'NONE' and not (f.fill_on or f.stroke_on or f.image or f.shader) and not f.src:
                f.clip = False      # an invisible frame shouldn't cut off what moves through it
        step, frame, end = self.gap * s.render.fps, s.frame_current, 0
        for i, o in enumerate(objs):
            if self.key in motion.LOOPS:
                motion.loop(o, self.key, frame, self.length)
                end = max(end, frame + self.length * s.render.fps)
            else:
                if o.lf.repeat != 'ONCE':
                    with engine.quiet():
                        o.lf.repeat = 'ONCE'
                        motion.repeat(o)
                end = max(end, motion.move(o, self.key, round(frame + i * step), self.length, self.ease, self.leave))
        if end > s.frame_end:
            s.frame_end = math.ceil(end)
        engine.refresh(s)
        motion.play(s)
        view.redraw()
        return {'FINISHED'}


class LF_OT_jump(Operator):
    """Go to the previous or next keyframe of the selected layers"""
    bl_idname = "uxframe.jump"
    bl_label = "Go to keyframe"
    way: IntProperty(default=1)

    def execute(self, ctx):
        s, now = ctx.scene, ctx.scene.frame_current
        at = sorted({round(p.co.x) for o in ctx.selected_objects if engine.is_layer(o) for fs in motion.curves(o).values()
                     for f in fs for p in f.keyframe_points})
        at = [f for f in at if (f - now) * self.way > 0]
        if at:
            s.frame_set(at[0] if self.way > 0 else at[-1])
        return {'FINISHED'}


class LF_OT_timeline(Operator):
    """Show or hide the timeline below the canvas"""
    bl_idname = "uxframe.timeline"
    bl_label = "Timeline"

    def execute(self, ctx):
        have = next((a for a in ctx.screen.areas if a.type == 'DOPESHEET_EDITOR'), None)
        if have:
            with ctx.temp_override(area=have):
                bpy.ops.screen.area_close()
            canvas = next((a for a in ctx.screen.areas if a.type == 'VIEW_3D'), None)
            bpy.app.timers.register(lambda: fit(canvas) if canvas else None, first_interval=.2)
            return {'FINISHED'}
        canvas = ctx.area if ctx.area and ctx.area.type == 'VIEW_3D' else \
            next((a for a in ctx.screen.areas if a.type == 'VIEW_3D'), None)
        if canvas is None:
            return {'CANCELLED'}
        before = set(ctx.screen.areas)
        with ctx.temp_override(area=canvas, region=next(r for r in canvas.regions if r.type == 'WINDOW')):
            bpy.ops.screen.area_split(direction='HORIZONTAL', factor=.24)
        new = next(iter(set(ctx.screen.areas) - before), None)
        if new is None:
            return {'CANCELLED'}
        low = new           # the canvas keeps the upper part
        low.type = 'DOPESHEET_EDITOR'
        sp = low.spaces.active
        sp.mode = 'DOPESHEET'
        sp.show_seconds = True
        sp.dopesheet.show_only_selected = False
        bpy.app.timers.register(lambda: fit(canvas), first_interval=.2)
        return {'FINISHED'}


class LF_OT_token(Operator):
    """Manage shared color styles"""
    bl_idname = "uxframe.token"
    bl_label = "Color style"
    bl_options = {'REGISTER', 'UNDO'}
    act: EnumProperty(items=[('ADD', "Add", ""), ('REMOVE', "Remove", ""), ('FROM_FILL', "Create from fill", ""),
                             ('APPLY', "Apply to fill", ""), ('UNLINK', "Unlink", "")])

    @classmethod
    def description(cls, ctx, p):
        return {'ADD': "Add a color style", 'REMOVE': "Remove the style. Layers keep its color",
                'FROM_FILL': "Save this fill as a shared color style", 'APPLY': "Use this style for the selection's fill",
                'UNLINK': "Stop using the style and keep its color"}[p.act]

    def execute(self, ctx):
        s = ctx.scene
        t = s.lf.tokens
        a = ctx.view_layer.objects.active
        if self.act in {'ADD', 'FROM_FILL'}:
            col = engine.color(s, a.lf, 'fill') if self.act == 'FROM_FILL' and engine.is_layer(a) else None
            names, n = {x.name for x in t}, 1
            while f"Color {n}" in names:
                n += 1
            x = t.add()
            x.name = f"Color {n}"
            if col:
                x.color = col
                a.lf.fill_token = x.name
            s.lf.token_index = len(t) - 1
        elif self.act == 'APPLY' and 0 <= s.lf.token_index < len(t):
            for o in ctx.selected_objects:
                if engine.is_layer(o):
                    o.lf.fill_token = t[s.lf.token_index].name
        elif self.act == 'UNLINK' and engine.is_layer(a):
            c = engine.color(s, a.lf, 'fill')
            with engine.quiet():
                a.lf.fill_token, a.lf.fill = "", c
                engine._override(a, 'fill'), engine._override(a, 'fill_token')
            engine.refresh(s)
        elif self.act == 'REMOVE' and 0 <= s.lf.token_index < len(t):
            x = t[s.lf.token_index]
            if x.lib:
                self.report({'INFO'}, "This style belongs to a library. Change or remove it there")
                return {'CANCELLED'}
            with engine.quiet():
                for o in s.objects:
                    if o.lf.fill_token == x.name:
                        o.lf.fill, o.lf.fill_token = tuple(x.color), ""
                    if o.lf.stroke_token == x.name:
                        o.lf.stroke, o.lf.stroke_token = tuple(x.color), ""
            t.remove(s.lf.token_index)
            s.lf.token_index = max(0, s.lf.token_index - 1)
            engine.refresh(s)
        view.redraw()
        return {'FINISHED'}


class LF_OT_image(Operator):
    """Fill the layer with an image file"""
    bl_idname = "uxframe.image"
    bl_label = "Choose image"
    bl_options = {'REGISTER', 'UNDO'}
    filepath: StringProperty(subtype='FILE_PATH')
    filter_image: BoolProperty(default=True, options={'HIDDEN'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN'})

    def invoke(self, ctx, ev):
        ctx.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, ctx):
        a = ctx.view_layer.objects.active
        if not engine.is_layer(a) or a.lf.kind == 'TEXT':
            return {'CANCELLED'}
        try:
            a.lf.image = bpy.data.images.load(self.filepath, check_existing=True)
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        return {'FINISHED'}


# ---------------------------------------------------------------- 3D

class LF_OT_stage(Operator):
    """Set up an angled camera, soft lights and depth for a 3D shot of the selected artboard"""
    bl_idname = "uxframe.stage"
    bl_label = "Stage in 3D"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        s = ctx.scene
        r = engine.selected(ctx) or sorted(engine.tree(s).get(None, []),
                                           key=lambda o: (o.lf.is_component, -o.lf.w * o.lf.h))[:1]
        if not r:
            return {'CANCELLED'}
        r = engine.chain(r[0])[0]
        if r.lf.depth == 0:
            with engine.quiet():
                r.lf.depth, r.lf.bevel = 14, 4
        s.lf.staged = r
        s.lf.lit = True
        s.lf.pop = max(s.lf.pop, 9)
        engine.refresh(s)
        ctx.view_layer.update()
        mid = Vector(((r.lf.x + r.lf.w / 2) * U, -(r.lf.y + r.lf.h / 2) * U, 0))
        size = max(r.lf.w, r.lf.h) * U

        def put(name, data, at):
            o = s.objects.get(name)
            if o is None:
                o = bpy.data.objects.new(name, data())
                s.collection.objects.link(o)
            o.location = at
            return o

        def face(o, to):
            o.rotation_euler = (to - o.location).to_track_quat('-Z', 'Y').to_euler()
        for name, off, power, w in (("LF Key", (-.75, .65, 1.15), 13, .6), ("LF Fill", (1.3, -.3, 1.1), 5, 1.6)):
            o = put(name, lambda n=name: bpy.data.lights.new(n, 'AREA'), mid + Vector(off) * size)
            o.data.size = w * size
            o.data.energy = power * size * size
            face(o, mid)

        def plane():
            me = bpy.data.meshes.new("LF Backdrop")
            me.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
            mat = bpy.data.materials.new("LF Backdrop")
            if bpy.app.version < (5, 0, 0):
                mat.use_nodes = True
            sh = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
            c = engine.color(s, r.lf, 'fill')
            dark = tuple(v * .9 for v in c[:3])        # a shade deeper than the artboard
            sh.inputs['Base Color'].default_value = geom.to_linear(dark) + (1,)
            sh.inputs['Roughness'].default_value = .8
            me.materials.append(mat)
            return me
        back = put("LF Backdrop", plane, mid - Vector((0, 0, .045 * size)))
        back.scale = (size * 30,) * 3
        back.hide_select = True

        cam = put("LF Camera", lambda: bpy.data.cameras.new("LF Camera"), mid)
        cam.data.lens, cam.data.clip_start, cam.data.clip_end = 70, 1, 1000
        way = Vector((-.34, -.62, 1)).normalized()
        turn = Quaternion((0, 0, 1), math.radians(18))
        pts = [mid + Vector((x * r.lf.w / 2 * U, y * r.lf.h / 2 * U, 0)) for x in (-1, 1) for y in (-1, 1)]
        lo, hi = size * .3, size * 30
        for _ in range(30):         # closest distance that keeps every corner in frame
            d = (lo + hi) / 2
            cam.location = mid + way * d
            face(cam, mid)
            cam.rotation_euler = (cam.rotation_euler.to_quaternion() @ turn).to_euler()
            ctx.view_layer.update()
            cam.matrix_world = cam.matrix_basis
            uv = [world_to_camera_view(s, cam, p) for p in pts]
            if all(.07 < p.x < .93 and .07 < p.y < .93 and p.z > 0 for p in uv):
                hi = d
            else:
                lo = d
        s.camera = cam
        engine.sync_index(s, ctx.view_layer.objects.active)
        view.redraw()
        if ctx.area and ctx.area.type == 'VIEW_3D':
            ctx.space_data.region_3d.view_perspective = 'CAMERA'
        return {'FINISHED'}


class LF_OT_unstage(Operator):
    """Back to the flat canvas with exact colors"""
    bl_idname = "uxframe.unstage"
    bl_label = "Back to flat"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        ctx.scene.lf.staged = None
        ctx.scene.lf.pop = 0
        ctx.scene.lf.lit = False
        if ctx.area and ctx.area.type == 'VIEW_3D':
            look_flat(ctx.space_data.region_3d)
            fit(ctx.area)
        return {'FINISHED'}


classes = [c for c in list(globals().values()) if isinstance(c, type) and issubclass(c, Operator) and c is not Operator]


# ---------------------------------------------------------------- the canvas tool and its shortcuts

def _k(op, key, value='PRESS', props=None, **mods):
    return (op, {"type": key, "value": value, **mods}, {"properties": list((props or {}).items())})


class LF_Tool(bpy.types.WorkSpaceTool):
    bl_space_type = 'VIEW_3D'
    bl_context_mode = 'OBJECT'
    bl_idname = view.TOOL_ID
    bl_label = "Design canvas"
    bl_description = "Draw and edit interface layers"
    bl_icon = "ops.transform.vertex_random"
    bl_widget = None
    bl_keymap = tuple(
        [_k("uxframe.pointer", 'LEFTMOUSE', any=True),
         _k("uxframe.pointer", 'LEFTMOUSE', 'DOUBLE_CLICK', {"double": True}, any=True),
         _k("uxframe.hover", 'MOUSEMOVE', 'ANY', any=True), _k("uxframe.hover", 'LEFT_ALT', 'ANY', any=True),
         _k("uxframe.hover", 'RIGHT_ALT', 'ANY', any=True),
         *(_k("uxframe.align", k, alt=True, props={"to": v}) for k, v in
           (('A', 'L'), ('H', 'CX'), ('D', 'R'), ('W', 'T'), ('V', 'CY'), ('S', 'B'))),
         *(_k("uxframe.space", k, alt=True, shift=True, props={"how": v}) for k, v in (('H', 'X'), ('V', 'Y'), ('T', 'TIDY'))),
         _k("wm.context_toggle", 'R', shift=True, props={"data_path": "scene.lf.rulers"}),
         _k("wm.context_toggle", 'G', shift=True, props={"data_path": "scene.lf.show_grids"}),
         _k("view3d.move", 'MIDDLEMOUSE'), _k("view3d.rotate", 'MIDDLEMOUSE', alt=True),
         _k("view3d.move", 'TRACKPADPAN', 'ANY'),
         *(_k("uxframe.wheel", k, alt=True, shift=w, props={"by": d, "across": w}) for k, d in (('WHEELUPMOUSE', -1), ('WHEELDOWNMOUSE', 1))
           for w in (False, True))] +
        [_k("uxframe.tool", k, props={"tool": t}) for k, t in
         (('V', 'SELECT'), ('F', 'FRAME'), ('R', 'RECT'), ('O', 'ELLIPSE'), ('T', 'TEXT'), ('P', 'PEN'), ('L', 'LINE'))] +
        [_k("uxframe.delete", k) for k in ('X', 'DEL', 'BACK_SPACE')] +
        [_k("uxframe.duplicate", 'D', ctrl=True), _k("uxframe.duplicate", 'D', oskey=True),
         _k("uxframe.auto_layout", 'A', shift=True),
         _k("uxframe.frame_selection", 'G', ctrl=True), _k("uxframe.ungroup", 'G', ctrl=True, shift=True),
         _k("uxframe.component", 'K', ctrl=True, alt=True), _k("uxframe.picker", 'I', shift=True),
         _k("wm.call_menu", 'I', props={"name": "LF_MT_keys"}),
         *(_k("uxframe.combine", k, alt=True, shift=True, props={"op": v}) for k, v in
           (('U', 'UNION'), ('S', 'SUBTRACT'), ('I', 'INTERSECT'), ('E', 'EXCLUDE'))),
         _k("uxframe.paste", 'V', ctrl=True), _k("uxframe.paste", 'V', oskey=True),
         _k("uxframe.to_path", 'E', ctrl=True), _k("uxframe.scale", 'K'),
         _k("uxframe.fit", 'ONE', shift=True), _k("uxframe.fit", 'TWO', shift=True, props={"selection": True}),
         _k("uxframe.flip", 'TAB'),
         _k("uxframe.step", 'RET', props={"how": 'IN'}), _k("uxframe.step", 'RET', shift=True, props={"how": 'OUT'}),
         _k("uxframe.step", 'ESC', props={"how": 'NONE'}),
         _k("uxframe.arrange", 'RIGHT_BRACKET', props={"to": 'FRONT'}),
         _k("uxframe.arrange", 'LEFT_BRACKET', props={"to": 'BACK'}),
         _k("uxframe.arrange", 'RIGHT_BRACKET', ctrl=True, props={"to": 'UP'}),
         _k("uxframe.arrange", 'LEFT_BRACKET', ctrl=True, props={"to": 'DOWN'})] +
        [_k("uxframe.nudge", k, props={"dx": x * s, "dy": y * s}, shift=s == 10, repeat=True) for s in (1, 10) for k, x, y in
         (('LEFT_ARROW', -1, 0), ('RIGHT_ARROW', 1, 0), ('UP_ARROW', 0, -1), ('DOWN_ARROW', 0, 1))])


@bpy.app.handlers.persistent
def _on_load(*_):
    """Another file was opened: forget what belonged to the last one, and show the canvas in color again."""
    from . import export, thumbs, typeset, web
    thumbs.forget()
    motion._last.clear()
    typeset._blf.clear()        # Blender unloads fonts along with the old file
    export._baked.clear()
    export._flats.clear()
    web._guess[:] = [None, None, {}]
    view.state.update(hover=None, guides=[], marquee=None, draft=None, edit=None, path=None, grad=None, hint=None, insert=None)
    # Blender always reopens files in plain gray shading.
    for ws in bpy.data.workspaces:
        if ws.get("uxframe"):
            for a in (a for sc in ws.screens for a in sc.areas if a.type == 'VIEW_3D'):
                if a.spaces.active.shading.type == 'SOLID':
                    a.spaces.active.shading.type = 'RENDERED'


def register():
    bpy.app.handlers.load_post.append(_on_load)
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


def register_tool():
    """Runs after every operator exists, because shortcuts lose their settings otherwise."""
    if not bpy.app.background:
        bpy.utils.register_tool(LF_Tool, separator=True)


def unregister_tool():
    if not bpy.app.background:
        bpy.utils.unregister_tool(LF_Tool)
