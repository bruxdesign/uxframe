"""Buttons and panels for procedural layers, and the UXFrame nodes in the node editor's Add menu."""
import math
import bpy
from bpy.props import EnumProperty
from bpy.types import Operator
from . import engine, ops, path, proc, shaders, ui, view

ICONS = {'LINE': 'MOD_ARRAY', 'GRID': 'MESH_GRID', 'CIRCLE': 'MESH_CIRCLE', 'PATH': 'CURVE_PATH', 'SCATTER': 'OUTLINER_OB_POINTCLOUD'}


def _put(o, **vals):
    for k, v in vals.items():
        setattr(o.lf, k, v)
        engine._override(o, k)


def _length(g):
    """About how long a layer's outline is, in pixels."""
    if not engine.is_layer(g):
        return 600
    lf = g.lf
    if lf.kind != 'VECTOR':
        return 2 * (lf.w + lf.h)
    d, sx, sy, _ = engine.path_now(lf)
    n = 0
    for c, pts in path.flatten(path.move(path.parse(d), lambda x, y: (x * sx, y * sy))):
        n += sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) + (math.dist(pts[0], pts[-1]) if c else 0)
    return n


def start(o, kind, g=None):
    """Settings that look right at once for a layer of this size."""
    lf = o.lf
    w, h = max(1, lf.w), max(1, lf.h)
    v = {'fx': kind, 'fx_nodes': None}
    if kind == 'LINE':
        v.update(fx_n=5, fx_x=round(w * 1.15), fx_y=0, fx_turn=0)
    elif kind == 'GRID':
        v.update(fx_cols=4, fx_rows=3, fx_x=round(w + max(8, w * .15)), fx_y=round(h + max(8, w * .15)), fx_brick=0)
    elif kind == 'CIRCLE':
        v.update(fx_n=12, fx_r=round(max(12 * w * 1.3 / (2 * math.pi), h * 1.5)), fx_arc=360, fx_spin=0, fx_face=True)
    elif kind == 'PATH':
        v.update(fx_n=max(2, min(200, round(_length(g) / (w * 1.4)))) if g else 12, fx_from=0, fx_to=100, fx_shift=0, fx_face=True, fx_path=g)
    elif kind == 'SCATTER':
        p = engine.parent_of(o)
        v.update(fx_n=40, fx_path=g, fx_w=round(p.lf.w * .8) if p else 400, fx_h=round(p.lf.h * .8) if p else 300, fx_loose=50)
    return v


class LF_OT_copies(ops.Layered, Operator):
    """Show the selected layers many times, with settings you can change and animate"""
    bl_idname = "uxframe.copies"
    bl_label = "Copies"
    bl_options = {'REGISTER', 'UNDO'}
    kind: EnumProperty(items=proc.KINDS)

    @classmethod
    def description(cls, ctx, p):
        return {'NONE': "Go back to a single layer", 'LINE': "Repeat the layer step by step. A frame repeats with everything in it",
                'GRID': "Repeat the layer in rows and columns", 'CIRCLE': "Repeat the layer around a circle",
                'PATH': "Repeat the layer along a path. Select the layer, then Shift-click the path",
                'SCATTER': "Spread the layer over an area. Or select it, Shift-click a shape, and fill that shape"}[p.kind]

    def execute(self, ctx):
        s = ctx.scene
        objs = ops.free(engine.selected(ctx))
        g = None
        a = ctx.view_layer.objects.active
        if self.kind in {'PATH', 'SCATTER'} and a is not None and a.select_get() and len(ctx.selected_objects) > 1:
            if engine.is_layer(a) and a.lf.kind != 'TEXT' or a.type in {'CURVE', 'MESH'}:
                g = a
        objs = [o for o in objs if o != g]
        if not objs:
            self.report({'INFO'}, "Select a layer first")
            return {'CANCELLED'}
        with engine.quiet():
            for o in objs:
                near = g
                if self.kind == 'PATH' and g is None:           # with only one path around, that must be the one
                    p = engine.parent_of(o)
                    lines = [k for k in engine.tree(s).get(p, ()) if k.lf.kind == 'VECTOR' and k != o and k.lf.visible]
                    near = lines[0] if len(lines) == 1 else None
                _put(o, **(start(o, self.kind, near) if self.kind != 'NONE' else {'fx': 'NONE', 'fx_nodes': None}))
        engine.refresh(s)
        engine.select(ctx, objs)
        if self.kind == 'PATH' and any(proc.guide(o) is None for o in objs):
            self.report({'INFO'}, "Now choose the path in the Procedural panel")
        view.redraw()
        return {'FINISHED'}


class LF_OT_nodes(ops.Layered, Operator):
    """Work with the nodes behind a layer"""
    bl_idname = "uxframe.nodes"
    bl_label = "Nodes"
    bl_options = {'REGISTER', 'UNDO'}
    act: EnumProperty(items=[('COPIES', "Edit nodes", ""), ('WOBBLE', "Edit nodes", ""), ('NEW', "Start your own nodes", ""),
                             ('RESET', "Back to the standard nodes", ""), ('STILL', "Back to the standard nodes", "")])

    @classmethod
    def description(cls, ctx, p):
        return {'COPIES': "Open the nodes behind the copies. You get your own version, so nothing else changes",
                'WOBBLE': "Open the nodes behind the wobble. You get your own version, so nothing else changes",
                'NEW': "Add an empty node setup to this layer, with its outline, size and color ready to use",
                'RESET': "Drop your own version", 'STILL': "Drop your own version"}[p.act]

    def execute(self, ctx):
        o = engine.selected(ctx)[0]
        if self.act in {'RESET', 'STILL'}:
            with engine.quiet():
                _put(o, **{'fx_nodes' if self.act == 'RESET' else 'wob_nodes': None})
            engine.refresh(ctx.scene)
            return {'FINISHED'}
        if self.act == 'NEW':
            m = o.modifiers.new("Nodes", 'NODES')
            m.node_group = blank(engine.title(o))
            at = len(proc.yours(o)) - 1
            o.modifiers.move(len(o.modifiers) - 1, at)          # before the copies, so they all get it
        else:
            k = 'fx_nodes' if self.act == 'COPIES' else 'wob_nodes'
            old = getattr(o.lf, k)
            if old is None or old.get("lf_kind") != (o.lf.fx if self.act == 'COPIES' else 'WOBBLE'):
                t = (proc.arrangement(o.lf.fx) if self.act == 'COPIES' else proc.wobble()).copy()
                t.name = f"{engine.title(o)} {t.name.removeprefix(proc.MARK).split('.')[0].lower()}"
                del t["lf_v"]
                with engine.quiet():
                    _put(o, **{k: t})
        engine.refresh(ctx.scene)
        tree = m.node_group if self.act == 'NEW' else getattr(o.lf, k)
        m = next((q for q in o.modifiers if q.type == 'NODES' and q.node_group == tree), None)
        if m:
            o.modifiers.active = m
        ctx.view_layer.objects.active = o
        shaders.beside(ctx, 'GeometryNodeTree', o)
        return {'FINISHED'}


def blank(name):
    """A setup that changes nothing yet, with the layer's outline and settings at hand."""
    t = bpy.data.node_groups.new(f"{name} nodes", 'GeometryNodeTree')
    for side in ('INPUT', 'OUTPUT'):
        t.interface.new_socket("Geometry", in_out=side, socket_type='NodeSocketGeometry')
    t.is_modifier = True
    a, b = t.nodes.new('NodeGroupInput'), t.nodes.new('NodeGroupOutput')
    r = t.nodes.new('GeometryNodeGroup')
    r.node_tree = proc.layer_node()
    r.width = 170
    a.location, r.location, b.location = (-420, 0), (-160, -140), (320, 0)
    t.links.new(a.outputs[0], b.inputs[0])
    t.links.new(a.outputs[0], r.inputs[0])
    return t


class LF_OT_add_node(Operator):
    """Reads a layer: its shape, outline, size, corner radius, color and place among its neighbors"""
    bl_idname = "uxframe.add_node"
    bl_label = "UXFrame Layer"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, ctx):
        sp = ctx.space_data
        return sp is not None and sp.type == 'NODE_EDITOR' and sp.tree_type == 'GeometryNodeTree' and sp.edit_tree is not None

    def invoke(self, ctx, ev):
        ctx.space_data.cursor_location_from_region(ev.mouse_region_x, ev.mouse_region_y)
        self.execute(ctx)
        return bpy.ops.node.translate_attach_remove_on_cancel('INVOKE_DEFAULT') and {'FINISHED'}

    def execute(self, ctx):
        t = ctx.space_data.edit_tree
        for n in t.nodes:
            n.select = False
        n = t.nodes.new('GeometryNodeGroup')
        n.node_tree = proc.layer_node()
        n.width = 170
        n.location = ctx.space_data.cursor_location
        n.select, t.nodes.active = True, n
        s = ctx.scene
        if s.lf.enabled:            # layers tell their outline from now on
            engine.refresh(s)
        return {'FINISHED'}


def _menu(self, ctx):
    sp = ctx.space_data
    if sp and sp.type == 'NODE_EDITOR' and sp.tree_type == 'GeometryNodeTree':
        self.layout.separator()
        self.layout.operator_context = 'INVOKE_DEFAULT'
        self.layout.operator("uxframe.add_node", icon='MESH_GRID')


# ---------------------------------------------------------------- panel

def _extra(l, o, tree):
    """Inputs that somebody added to their own version."""
    m = next((q for q in proc.managed(o) if q.node_group == tree), None)
    if m is None or tree is None or tree.get("lf_v") is not None:
        return
    kind = tree.get("lf_kind")
    usual = {s[0] for s in proc.PLACE + proc.LOOK + (proc.OWN[kind][1] if kind in proc.OWN else [])} | \
        {"Geometry", "Closed", "Strength", "Scale", "Speed", "Waves", "Seed", "Detail"}
    for n, k in proc.ids(tree).items():
        if n not in usual:
            if hasattr(m, "properties"):
                l.prop(getattr(m.properties.inputs, k), "value", text=n)
            elif k in m:
                l.prop(m, f'["{k}"]', text=n)


def _nodes(l, own, act, back):
    r = l.row(align=True)
    r.operator("uxframe.nodes", text="Edit nodes" if own is None else "Open your nodes", icon='NODETREE').act = act
    if own is not None:
        r.operator("uxframe.nodes", text="", icon='LOOP_BACK').act = back


class LF_PT_proc(ui.LayerPanel, bpy.types.Panel):
    bl_label = "Procedural"

    @classmethod
    def poll(cls, ctx):
        return super().poll(ctx) and ui.layer(ctx).lf.kind != 'NONE'

    def draw(self, ctx):
        l, o = self.layout, ui.layer(ctx)
        lf = o.lf
        g = l.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
        for k, t, _ in proc.KINDS[1:]:
            g.operator("uxframe.copies", text="Path" if k == 'PATH' else t, icon=ICONS[k], depress=lf.fx == k).kind = k
        if lf.fx != 'NONE':
            g.operator("uxframe.copies", text="Remove", icon='X').kind = 'NONE'
            self.copies(l, lf, o)
        l.separator(factor=.5)
        l.prop(lf, "wob_on", toggle=True, icon='FORCE_TURBULENCE')
        if lf.wob_on:
            c = l.column(align=True)
            c.prop(lf, "wob")
            c.prop(lf, "wob_scale")
            r = c.row(align=True)
            r.prop(lf, "wob_speed")
            r.prop(lf, "wob_seed")
            c.prop(lf, "wob_z")
            _extra(c, o, lf.wob_nodes)
            _nodes(l, lf.wob_nodes, 'WOBBLE', 'STILL')
        l.separator(factor=.5)
        mine = proc.yours(o)
        for m in mine:
            r = l.row(align=True)
            r.label(text=m.name, icon='MODIFIER')
            r.prop(m, "show_viewport", text="")
        l.operator("uxframe.nodes", text="Start your own nodes", icon='ADD').act = 'NEW'

    def copies(self, l, lf, o):
        c = l.column(align=True)
        k = lf.fx
        if k in {'PATH', 'SCATTER'}:
            c.prop(lf, "fx_path", text="Path" if k == 'PATH' else "Inside", icon='CURVE_PATH')
            if k == 'PATH' and proc.guide(o) is None:
                c.label(text="Choose a layer to follow", icon='INFO')
        if k == 'GRID':
            r = c.row(align=True)
            r.prop(lf, "fx_cols")
            r.prop(lf, "fx_rows")
        else:
            c.prop(lf, "fx_n")
        if k in {'LINE', 'GRID'}:
            r = c.row(align=True)
            r.prop(lf, "fx_x", text="X")
            r.prop(lf, "fx_y", text="Y")
            c.prop(lf, "fx_turn" if k == 'LINE' else "fx_brick")
        elif k == 'CIRCLE':
            c.prop(lf, "fx_r")
            r = c.row(align=True)
            r.prop(lf, "fx_arc")
            r.prop(lf, "fx_spin")
        elif k == 'PATH':
            r = c.row(align=True)
            r.prop(lf, "fx_from")
            r.prop(lf, "fx_to")
            c.prop(lf, "fx_shift")
        elif k == 'SCATTER':
            if lf.fx_path is None:
                r = c.row(align=True)
                r.prop(lf, "fx_w")
                r.prop(lf, "fx_h")
            c.prop(lf, "fx_loose")
        if k in {'CIRCLE', 'PATH'}:
            c.prop(lf, "fx_face", toggle=True)
        r = c.row(align=True)
        r.prop(lf, "fx_show", slider=True)
        r.operator("uxframe.key", text="", icon='KEYFRAME').what = 'build'
        head, body = l.panel("lf_vary", default_closed=True)
        head.label(text="Vary the copies")
        if body:
            c = body.column(align=True)
            c.prop(lf, "fx_size")
            c.prop(lf, "fx_fade")
            r = c.row(align=True)
            r.prop(lf, "fx_tint_on")
            if lf.fx_tint_on:
                r.prop(lf, "fx_tint", text="")
            r = c.row(align=True)
            r.prop(lf, "fx_rsize")
            r.prop(lf, "fx_rturn")
            c.prop(lf, "fx_seed")
            c.prop(lf, "fx_under")
        _extra(l, o, lf.fx_nodes)
        _nodes(l, lf.fx_nodes, 'COPIES', 'RESET')


classes = (LF_OT_copies, LF_OT_nodes, LF_OT_add_node)          # the panel is registered in ui.py, which decides its place


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.NODE_MT_add.append(_menu)


def unregister():
    bpy.types.NODE_MT_add.remove(_menu)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
