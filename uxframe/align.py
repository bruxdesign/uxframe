"""Lining up and spacing out a selection: align, distribute, tidy up, equal sizes, and the snapping settings."""
import bpy
from bpy.props import BoolProperty, EnumProperty
from bpy.types import Operator
from . import engine, motion, ops, snapping, view


def loose(ctx):
    """The selected layers that can be placed freely. The ones in an auto layout can't."""
    out = []
    for o in ops.free(engine.selected(ctx)):
        p = engine.parent_of(o)
        if not o.lf.locked and (p is None or p.lf.mode == 'NONE' or o.lf.floating):
            out.append(o)
    return out


def shift(o, dx, dy):
    was = {'x': o.lf.x, 'y': o.lf.y}
    with engine.quiet():
        o.lf.x += dx
        o.lf.y += dy
        for k, d in (('x', dx), ('y', dy)):
            if abs(d) > 1e-6:
                engine._override(o, k)
    motion.record(o, [k for k in was if getattr(o.lf, k) != was[k]], was)


def gap(ctx, ax):
    s = loose(ctx) if getattr(ctx, "selected_objects", None) else []
    v = snapping.spaces(ax, [view.box_of(o) for o in s]) if len(s) > 1 else []
    return sum(v) / len(v) if v else 0.0


def set_gap(ctx, ax, v):
    s = loose(ctx)
    if len(s) > 1:
        place(s, ax, snapping.spread(ax, [view.box_of(o) for o in s], v))
        engine.refresh(ctx.scene)
        view.redraw()


def place(objs, ax, starts):
    for o, v in zip(objs, starts):
        d = v - view.box_of(o)[ax]
        if abs(d) > 1e-4:
            shift(o, d if ax == 0 else 0, d if ax else 0)


class LF_OT_align(ops.Layered, Operator):
    """Align the selection. A single layer aligns to its frame"""
    bl_idname = "uxframe.align"
    bl_label = "Align"
    bl_options = {'REGISTER', 'UNDO'}
    to: EnumProperty(items=[('L', "Left", ""), ('CX', "Horizontal center", ""), ('R', "Right", ""), ('T', "Top", ""),
                            ('CY', "Vertical center", ""), ('B', "Bottom", "")])
    frame: BoolProperty(name="To the frame around them", description="Line up with the frame instead of with each other", options={'SKIP_SAVE'})

    @classmethod
    def description(cls, ctx, p):
        key = {'L': "Alt A", 'CX': "Alt H", 'R': "Alt D", 'T': "Alt W", 'CY': "Alt V", 'B': "Alt S"}[p.to]
        return "Align " + {'L': "left", 'CX': "horizontal centers", 'R': "right", 'T': "top", 'CY': "vertical centers",
                           'B': "bottom"}[p.to] + f"  ({key}). One layer aligns to its frame. Several align to each other, or to their frame with Shift"

    def invoke(self, ctx, ev):
        self.frame = ev.shift
        return self.execute(ctx)

    def execute(self, ctx):
        s = loose(ctx)
        if not s:
            if engine.selected(ctx):
                self.report({'INFO'}, "Auto layout places these. Change its alignment instead")
            return {'CANCELLED'}
        i = 0 if self.to in {'L', 'CX', 'R'} else 1
        f = {'L': 0, 'T': 0, 'CX': .5, 'CY': .5, 'R': 1, 'B': 1}[self.to]
        p = engine.parent_of(s[0])
        if len(s) == 1 or self.frame:
            if not p:
                return {'CANCELLED'}
            lo, size = engine.abs_xy(p)[i], (p.lf.w, p.lf.h)[i]
        else:
            b = snapping.around([view.box_of(o) for o in s])
            lo, size = b[i], b[i + 2]
        place(s, i, [lo + f * (size - view.box_of(o)[i + 2]) for o in s])
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_space(ops.Layered, Operator):
    """Space out the selection"""
    bl_idname = "uxframe.space"
    bl_label = "Space out"
    bl_options = {'REGISTER', 'UNDO'}
    how: EnumProperty(items=[('X', "Distribute across", ""), ('Y', "Distribute down", ""), ('TIDY', "Tidy up", ""), ('W', "Same width", ""), ('H', "Same height", "")])

    @classmethod
    def description(cls, ctx, p):
        return {'X': "The same distance between all layers, from left to right. The outer ones stay  (Alt Shift H)",
                'Y': "The same distance between all layers, from top to bottom. The outer ones stay  (Alt Shift V)",
                'TIDY': "Turn a loose bunch into neat rows with even spacing  (Alt Shift T)",
                'W': "Give all of them the width of the one you selected last", 'H': "Give all of them the height of the one you selected last"}[p.how]

    def execute(self, ctx):
        s = loose(ctx) if self.how not in {'W', 'H'} else [o for o in ops.free(engine.selected(ctx)) if not o.lf.locked]
        if len(s) < (3 if self.how in {'X', 'Y'} else 2):
            self.report({'INFO'}, "Select three or more layers" if self.how in {'X', 'Y'} else "Select two or more layers")
            return {'CANCELLED'}
        boxes = [view.box_of(o) for o in s]
        if self.how in {'X', 'Y'}:
            ax = 'XY'.index(self.how)
            place(s, ax, snapping.spread(ax, boxes))
        elif self.how == 'TIDY':
            for o, b, (x, y) in zip(s, boxes, snapping.tidy(boxes)):
                shift(o, x - b[0], y - b[1])
        else:
            k, m = ('w', 'sx') if self.how == 'W' else ('h', 'sy')
            a = ctx.view_layer.objects.active
            v = getattr((a if a in s else s[-1]).lf, k)
            with engine.quiet():
                for o in s:
                    setattr(o.lf, m, 'FIXED'), setattr(o.lf, k, v)
                    engine._override(o, m), engine._override(o, k)
        engine.refresh(ctx.scene)
        view.redraw()
        return {'FINISHED'}


class LF_OT_snapping(Operator):
    """Choose what layers snap to"""
    bl_idname = "uxframe.snapping"
    bl_label = "Snapping"

    def execute(self, ctx):
        bpy.ops.wm.call_panel(name="LF_PT_snapping", keep_open=True)
        return {'FINISHED'}


class LF_OT_guides(Operator):
    """Remove ruler guides"""
    bl_idname = "uxframe.guides"
    bl_label = "Remove all guides"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        ctx.scene.lf.guides = ""
        with engine.quiet():
            for f in engine.tree(ctx.scene).get(None, ()):
                f.lf.guides = ""
        view.redraw()
        return {'FINISHED'}


class LF_PT_snapping(bpy.types.Panel):
    bl_label = "Snapping"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'INSTANCED'}
    bl_ui_units_x = 13

    def draw(self, ctx):
        l, s = self.layout, ctx.scene.lf
        l.prop(s, "snap", toggle=True, icon='SNAP_ON' if s.snap else 'SNAP_OFF')
        c = l.column(align=True)
        c.enabled = s.snap
        for k in ("snap_layers", "snap_all", "snap_gaps", "snap_sizes", "snap_grid", "snap_guides"):
            c.prop(s, k)
        c.prop(s, "snap_reach")
        l.prop(s, "snap_px")
        l.prop(s, "nudge", text="Shift and arrows move")
        l.separator()
        c = l.column(align=True)
        c.prop(s, "rulers", text="Rulers   Shift R")
        c.prop(s, "show_grids", text="Layout guides   Shift G")
        if s.guides or any(f.lf.guides for f in engine.tree(ctx.scene).get(None, ())):
            l.operator("uxframe.guides", icon='X')
        c = l.column(align=True)
        c.scale_y = .85
        c.label(text="Hold Ctrl to move freely", icon='INFO')
        c.label(text="Hold Alt to see distances", icon='BLANK1')


classes = (LF_OT_align, LF_OT_space, LF_OT_snapping, LF_OT_guides, LF_PT_snapping)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
