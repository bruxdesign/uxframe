"""Frames whose content scrolls: moving through them on the canvas, stopping at items, and animating it."""
import math
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from bpy.types import Operator
from . import engine, motion, ops, view


def ways(o):
    """The directions there is something to scroll in: (0 for across, 1 for down)."""
    return [i for i, v in enumerate((o.lf.far_x, o.lf.far_y)) if v > 0]


def stops(o, ax):
    """Where scrolling can come to rest with an item at the edge, first to last."""
    lf = o.lf
    far = (lf.far_x, lf.far_y)[ax]
    pad = 0 if lf.mode == 'NONE' else (lf.pl, lf.pt)[ax]
    at = {round(min(far, max(0, (k.lf.x, k.lf.y)[ax] - pad)), 2) for k in o.children if engine.is_layer(k) and k.lf.visible and k.lf.stick == 'NONE'}
    return sorted(at | {0.0})


def to(o, ax, v, settle=False):
    """Scroll a frame. settle: come to rest at an item, for frames that do so."""
    lf = o.lf
    k = ('roll_x', 'roll_y')[ax]
    v = max(0.0, min(v, (lf.far_x, lf.far_y)[ax]))
    if settle and lf.roll_stop:
        v = min(stops(o, ax), key=lambda s: abs(s - v))
    with engine.quiet():
        setattr(lf, k, round(v, 2))
        engine._override(o, k)


class LF_OT_wheel(Operator):
    """Scroll the frame under the mouse"""
    bl_idname = "uxframe.wheel"
    bl_label = "Scroll frame"
    bl_options = {'UNDO_GROUPED', 'INTERNAL'}
    bl_undo_group = "Scroll frame"
    by: IntProperty()
    across: BoolProperty()

    def invoke(self, ctx, ev):
        if not view.active(ctx) or not ctx.region_data:
            return {'PASS_THROUGH'}
        m = (ev.mouse_region_x, ev.mouse_region_y)
        for o in reversed([o for o in view.hits(ctx, m) if ways(o)]):       # the innermost one that can still move
            w = ways(o)
            ax = 0 if self.across and 0 in w or w == [0] else 1
            if ax not in w:
                continue
            k = ('roll_x', 'roll_y')[ax]
            now = engine.roll(o)[ax]
            if o.lf.roll_stop:
                s = stops(o, ax)
                on = [v for v in s if v > now + .5] if self.by > 0 else [v for v in reversed(s) if v < now - .5]
                want = on[0] if on else now
            else:
                want = now + self.by * 60
            to(o, ax, want)
            if abs(getattr(o.lf, k) - now) < .01:
                continue
            motion.record(o, [k], {k: now})
            engine.refresh(ctx.scene, [o])
            view.redraw()
            return {'FINISHED'}
        return {'PASS_THROUGH'}


class LF_OT_one_screen(ops.Layered, Operator):
    """Make the artboard as tall as one screen, so the rest scrolls"""
    bl_idname = "uxframe.one_screen"
    bl_label = "Cut to one screen"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        for o in engine.selected(ctx):
            lf = o.lf
            if lf.kind == 'FRAME':
                h = 852 if lf.w < 600 else 1180 if lf.w < 1000 else 900
                if lf.h > h:
                    with engine.quiet():
                        lf.h, lf.sy = h, 'FIXED'
                        engine._override(o, 'h'), engine._override(o, 'sy')
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_scroll_through(ops.Layered, Operator):
    """Add keyframes that scroll from the start to the end, beginning at the current time"""
    bl_idname = "uxframe.scroll_through"
    bl_label = "Animate scrolling"
    bl_options = {'REGISTER', 'UNDO'}
    length: FloatProperty(name="Seconds", default=2, min=.05, soft_max=10, step=10, precision=2, description="From the start to the end, or from one item to the next")
    rest: FloatProperty(name="Rest at each item", default=.8, min=0, soft_max=3, step=10, precision=2)
    ease: EnumProperty(name="Easing", items=motion.EASES, default='INOUT')
    back: BoolProperty(name="And back again", default=False)

    def invoke(self, ctx, ev):
        o = next((o for o in engine.selected(ctx) if ways(o)), None)
        if o:
            ax = ways(o)[-1]
            self.length = .6 if o.lf.roll_stop else round(max(1.2, min(8, (o.lf.far_x, o.lf.far_y)[ax] / 500)), 1)
        return self.execute(ctx)

    def draw(self, ctx):
        l = self.layout
        l.prop(self, "length")
        if any(o.lf.roll_stop for o in engine.selected(ctx)):
            l.prop(self, "rest")
        l.prop(self, "ease")
        l.prop(self, "back")

    def execute(self, ctx):
        s = ctx.scene
        fps = s.render.fps / s.render.fps_base
        objs = [o for o in engine.selected(ctx) if ways(o)]
        if not objs:
            self.report({'INFO'}, "Select a scrolling frame that has more in it than fits")
            return {'CANCELLED'}
        for o in objs:
            ax = ways(o)[-1]
            k = ('roll_x', 'roll_y')[ax]
            at = stops(o, ax) if o.lf.roll_stop else [0.0, (o.lf.far_x, o.lf.far_y)[ax]]
            if self.back:
                at = at + at[-2::-1]
            old = motion.curves(o).get(k, ())
            for f in old:                       # doing it again replaces what was there
                motion._list(o).remove(f)
            t = s.frame_current
            for i, v in enumerate(at):
                with engine.quiet():
                    setattr(o.lf, k, v)
                    engine._override(o, k)
                    motion.insert(o, k, t, self.ease)
                    if o.lf.roll_stop and self.rest and 0 < i < len(at) - 1:
                        t += max(1, round(self.rest * fps))
                        motion.insert(o, k, t, self.ease)
                if i < len(at) - 1:
                    t += max(1, round(self.length * fps))
            s.frame_end = max(s.frame_end, math.ceil(t))
        motion._last.clear()
        engine.refresh(s)
        motion.play(s)
        view.redraw()
        return {'FINISHED'}


classes = (LF_OT_wheel, LF_OT_one_screen, LF_OT_scroll_through)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
