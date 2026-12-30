import textwrap
import bpy
from . import engine, export, grad, library, morph, motion, parts, pen, props, shaders, thumbs, typeset, view, web, webops, proc

ICON = {'FRAME': 'MESH_GRID', 'RECT': 'MESH_PLANE', 'ELLIPSE': 'MESH_CIRCLE', 'TEXT': 'FONT_DATA', 'VECTOR': 'CURVE_BEZCURVE'}
SIZES = (("Phone", 393, 852), ("Tablet", 834, 1194), ("Desktop", 1440, 900), ("Full HD", 1920, 1080),
         ("Square post", 1080, 1080), ("Watch", 208, 248))


def layer(ctx):
    a = ctx.view_layer.objects.active
    return a if engine.is_layer(a) and a.select_get() else None


MIX = (('UNION', ("Union", 'SELECT_EXTEND')), ('SUBTRACT', ("Subtract", 'SELECT_SUBTRACT')),
       ('INTERSECT', ("Intersect", 'SELECT_INTERSECT')), ('EXCLUDE', ("Exclude", 'SELECT_DIFFERENCE')))


def mix_row(l, now=None):
    r = l.row(align=True)
    for k, (t, icon) in MIX:
        r.operator("uxframe.combine", text="", icon=icon, depress=k == now).op = k
    return r


class LF_UL_layers(bpy.types.UIList):
    def draw_item(self, ctx, lay, data, o, icon, ad, ap, index):
        lf = o.lf
        row = lay.row(align=True)
        for _ in range(len(engine.chain(o)) - 1):
            row.separator(factor=1.6)
        kids = (lf.kind == 'FRAME' or engine.is_mix(o)) and any(engine.is_layer(c) for c in o.children)
        if kids:
            row.prop(lf, "collapsed", text="", icon='RIGHTARROW' if lf.collapsed else 'DOWNARROW_HLT', emboss=False)
        else:
            row.label(text="", icon='BLANK1')
        ic = 'OUTLINER_COLLECTION' if lf.is_set else 'OUTLINER_OB_GROUP_INSTANCE' if lf.is_component else \
            'LINKED' if engine.component_of(o) else \
            'IMAGE_DATA' if lf.image else dict(MIX)[lf.op][1] if engine.is_mix(o) else ICON[lf.kind]
        if lf.kind == 'FRAME' and lf.mode != 'NONE' and not (lf.is_component or lf.is_set or engine.component_of(o)):
            ic = 'SNAP_EDGE' if lf.mode == 'COL' else 'PAUSE'
        sub = row.row(align=True)
        sub.active = lf.visible
        sub.prop(lf, "label", text="", icon=ic, emboss=False)
        if o.select_get() and index != getattr(ad, ap):
            row.label(text="", icon='LAYER_ACTIVE')
        row.prop(lf, "locked", text="", icon='LOCKED' if lf.locked else 'UNLOCKED', emboss=False)
        row.prop(lf, "visible", text="", icon='HIDE_OFF' if lf.visible else 'HIDE_ON', emboss=False)

    def filter_items(self, ctx, data, prop):
        objs = getattr(data, prop)
        m = engine.tree(ctx.scene)
        order, find = [], self.filter_name.lower()

        def go(o):
            order.append(o)
            if o.lf.collapsed and not find:
                return
            k = m.get(o, [])
            # Auto layout reads in flow order; free layers read front to back, as in Figma.
            for c in (k if o.lf.mode != 'NONE' else reversed(k)):
                go(c)
        for r in m.get(None, []):
            go(r)
        if find:
            order = [o for o in order if find in engine.title(o).lower()]
        rank = {o.name: i for i, o in enumerate(order)}
        flags, new, rest = [], [], len(order)
        for o in objs:
            i = rank.get(o.name)
            flags.append(self.bitflag_filter_item if i is not None else 0)
            if i is None:
                i, rest = rest, rest + 1
            new.append(i)
        return flags, new

    def draw_filter(self, ctx, lay):
        lay.prop(self, "filter_name", text="", icon='VIEWZOOM')


class LF_UL_tokens(bpy.types.UIList):
    def draw_item(self, ctx, lay, data, t, icon, ad, ap, index):
        row = lay.row(align=True)
        s = row.row(align=True)
        s.ui_units_x = 1.6
        s.enabled = not t.lib
        s.prop(t, "color", text="")
        if t.lib:
            row.label(text=t.name)
            row.label(text="", icon='ASSET_MANAGER')
        else:
            row.prop(t, "name", text="", emboss=False)


class LF_MT_frames(bpy.types.Menu):
    bl_label = "New artboard"

    def draw(self, ctx):
        self.layout.operator_context = 'INVOKE_DEFAULT'
        self.layout.operator("uxframe.templates", text="Ready-made screens", icon='IMGDISPLAY')
        self.layout.separator()
        for name, w, h in SIZES:
            p = self.layout.operator("uxframe.add", text=f"{name}   {w} × {h}")
            p.kind, p.label, p.w, p.h, p.artboard = 'FRAME', name, w, h, True
        self.layout.separator()
        self.layout.operator_context = 'INVOKE_DEFAULT'
        self.layout.operator("uxframe.figma", icon='IMPORT')


class LF_MT_shapes(bpy.types.Menu):
    bl_label = "Paths"

    def draw(self, ctx):
        l = self.layout
        p = l.operator("uxframe.tool", text="Pen", icon='CURVE_BEZCURVE')
        p.tool = 'PEN'
        for k in ('TRIANGLE', 'HEXAGON', 'STAR', 'LINE'):
            l.operator("uxframe.shape", text=k.capitalize()).what = k
        l.separator()
        l.operator("uxframe.paste", icon='PASTEDOWN')
        l.operator("uxframe.svg", text="Import SVG", icon='IMPORT')


class LF_MT_more(bpy.types.Menu):
    bl_label = "Layer"

    def draw(self, ctx):
        l = self.layout
        l.operator("uxframe.duplicate")
        l.operator("uxframe.frame_selection")
        l.operator("uxframe.ungroup")
        l.operator("uxframe.scale", text="Scale with lines and text")
        for k, t in MIX:
            l.operator("uxframe.combine", text=t[0], icon=t[1]).op = k
        l.operator("uxframe.to_path")
        l.operator("uxframe.morph")
        l.operator("uxframe.copy_svg")
        l.separator()
        for k, t in (('FRONT', "Bring to front"), ('UP', "Bring forward"), ('DOWN', "Send backward"),
                     ('BACK', "Send to back")):
            l.operator("uxframe.arrange", text=t).to = k
        l.separator()
        l.operator("uxframe.delete")


class Panel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "UXFrame"

    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled


class LayerPanel(Panel):
    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled and ctx.scene.lf.tab == 'DESIGN' and layer(ctx) is not None


class DesignTab(Panel):
    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled and ctx.scene.lf.tab == 'DESIGN'


class WebTab(Panel):
    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled and ctx.scene.lf.tab == 'WEB'


class LF_PT_start(Panel, bpy.types.Panel):
    bl_label = "UXFrame"

    @classmethod
    def poll(cls, ctx):
        from . import view
        return not view.active(ctx)

    def draw(self, ctx):
        c = self.layout.column()
        c.scale_y = 1.4
        if ctx.scene.lf.enabled:
            c.operator("uxframe.start", text="Back to the canvas", icon='RESTRICT_SELECT_OFF')
        else:
            c.operator("uxframe.start", icon='GREASEPENCIL')
            c.operator("uxframe.templates", text="Choose a ready-made screen", icon='IMGDISPLAY')
            c.operator("uxframe.website", text="Start a website", icon='WORLD')
            c.operator("uxframe.figma", text="Import from Figma", icon='IMPORT')
            c.operator("uxframe.start", text="Open the sample app", icon='FILE_NEW').sample = True


class LF_PT_layers(Panel, bpy.types.Panel):
    bl_label = "Layers"

    def draw(self, ctx):
        l = self.layout
        l.template_list("LF_UL_layers", "", bpy.data, "objects", ctx.scene.lf, "layer_index", rows=6)
        r = l.row(align=True)
        r.menu("LF_MT_frames", text="Artboard", icon='ADD')
        for k in ('FRAME', 'RECT', 'ELLIPSE', 'TEXT'):
            r.operator("uxframe.add", text="", icon=ICON[k]).kind = k
        r.menu("LF_MT_shapes", text="", icon='CURVE_BEZCURVE')
        r.menu("LF_MT_more", text="", icon='DOWNARROW_HLT')
        r = l.row(align=True)
        r.scale_y = 1.15
        r.prop(ctx.scene.lf, "tab", expand=True)


class LF_PT_design(LayerPanel, bpy.types.Panel):
    bl_label = "Design"

    def draw(self, ctx):
        l, o = self.layout, layer(ctx)
        lf, par = o.lf, engine.parent_of(o)
        flows = par is not None and par.lf.mode != 'NONE' and not lf.floating
        root = next((p for p in engine.chain(o) if p.lf.component and p.lf.bp), None)
        if root:
            b = l.box().column(align=True)
            b.label(text=f"Screen size of {engine.title(root.lf.component)}", icon='WINDOW')
            r = b.row(align=True)
            for k, t in (('MAIN', "Go to main"), ('RESET', "Reset"), ('DETACH', "Detach")):
                r.operator("uxframe.instance_do", text=t).act = k
        if sum(1 for q in ctx.selected_objects if engine.is_layer(q)) > 1:
            mix_row(l)
        r = l.row(align=True)
        r.enabled = not flows and not lf.src
        r.scale_x = 1.55
        for k, i in (('L', 'ALIGN_LEFT'), ('CX', 'ALIGN_CENTER'), ('R', 'ALIGN_RIGHT'), ('T', 'ALIGN_TOP'),
                     ('CY', 'ALIGN_MIDDLE'), ('B', 'ALIGN_BOTTOM')):
            r.operator("uxframe.align", text="", icon=i).to = k
        many = [q for q in engine.selected(ctx) if not q.lf.src] if len(ctx.selected_objects) > 1 else []
        if len(many) > 1:
            r = l.row(align=True)
            r.enabled = not flows
            for k, t, i in (('X', "Across", 'ALIGN_JUSTIFY'), ('Y', "Down", 'ALIGN_FLUSH'), ('TIDY', "Tidy", 'MESH_GRID')):
                q = r.row(align=True)
                q.enabled = len(many) > 2 or k == 'TIDY'
                q.operator("uxframe.space", text=t, icon=i).how = k
            r = l.row(align=True)
            r.enabled = not flows
            r.prop(ctx.scene.lf, "gap_x", text="Gap X")
            r.prop(ctx.scene.lf, "gap_y", text="Gap Y")
            r = l.row(align=True)
            r.operator("uxframe.space", text="Same width").how = 'W'
            r.operator("uxframe.space", text="Same height").how = 'H'
        r = l.row(align=True)
        r.enabled = not flows
        r.prop(lf, "x")
        r.prop(lf, "y")
        r = l.row(align=True)
        r.prop(lf, "w")
        r.prop(lf, "h")
        hug = lf.kind == 'TEXT' or (lf.kind == 'FRAME' and lf.mode != 'NONE')
        if hug or flows:
            for k, t in (('sx', "Width"), ('sy', "Height")):
                r = l.split(factor=.28)
                r.label(text=t)
                rr = r.row(align=True)
                rr.prop_enum(lf, k, 'FIXED')
                if hug:
                    rr.prop_enum(lf, k, 'HUG')
                if flows:
                    rr.prop_enum(lf, k, 'FILL')
            if lf.sx != 'FIXED':
                r = l.row(align=True)
                r.prop(lf, "min_w")
                r.prop(lf, "max_w")
        if par and not flows:
            r = l.row(align=True)
            r.prop(lf, "cx", text="")
            r.prop(lf, "cy", text="")
        if par and par.lf.mode != 'NONE':
            l.prop(lf, "floating")
        r = l.row(align=True)
        r.prop(o, "rotation_euler", index=2, text="Rotate")
        if lf.kind in {'FRAME', 'RECT'}:
            r.prop(lf, "radius")
            r.prop(lf, "radii_on", text="", icon='MOD_BEVEL')
            if lf.radii_on:
                for a, b in (("r_tl", "r_tr"), ("r_bl", "r_br")):
                    r = l.row(align=True)
                    r.prop(lf, a)
                    r.prop(lf, b)
        if lf.kind == 'VECTOR':
            r.prop(lf, "radius")
            if engine.is_mix(o):
                mix_row(l, lf.op).operator("uxframe.to_path", text="Flatten")
            else:
                r = l.row(align=True)
                r.operator("uxframe.edit_path", icon='EDITMODE_HLT')
                r.prop(lf, "rule", text="")
                e = view.state['path']
                if e and e['sel']:
                    l.prop(ctx.scene.lf, "corner")
        elif lf.kind in {'RECT', 'ELLIPSE', 'TEXT'}:
            l.operator("uxframe.to_path", icon='CURVE_BEZCURVE')
        l.prop(lf, "opacity", slider=True)
        if lf.move_x or lf.move_y or lf.zoom != 100:
            r = l.row(align=True)
            r.prop(lf, "move_x")
            r.prop(lf, "move_y")
            l.prop(lf, "zoom")


class LF_MT_keys(bpy.types.Menu):
    bl_label = "Add keyframe"

    def draw(self, ctx):
        o = layer(ctx)
        flows = o and engine.parent_of(o) and engine.parent_of(o).lf.mode != 'NONE' and not o.lf.floating
        for k, t, ns in motion.GROUPS:
            if o and (k == 'type') != (o.lf.kind == 'TEXT') and k in {'type', 'size', 'corners', 'line', 'shade'} or \
                    k == 'place' and flows or k == 'roll' and o and o.lf.scroll == 'NONE' or k == 'grad' and o and not o.lf.grad_on or k == 'shape' and o and not o.lf.poses or \
                    k == 'draw' and o and o.lf.kind != 'VECTOR' or k == 'width' and o and not o.lf.wide_on or o and not proc.used(o.lf, ns):
                continue
            self.layout.operator("uxframe.key", text=t).what = k


class LF_MT_ease(bpy.types.Menu):
    bl_label = "Easing"

    def draw(self, ctx):
        for k, t, _ in motion.EASES:
            p = self.layout.operator("uxframe.ease", text=t)
            p.ease, p.what = k, ""


class MotionTab(Panel):
    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled and ctx.scene.lf.tab == 'MOTION'


class LF_PT_time(MotionTab, bpy.types.Panel):
    bl_label = "Time"

    def draw(self, ctx):
        l, s = self.layout, ctx.scene
        play = ctx.screen.is_animation_playing
        r = l.row(align=True)
        r.scale_y = 1.3
        r.operator("screen.frame_jump", text="", icon='REW').end = False
        r.operator("uxframe.jump", text="", icon='PREV_KEYFRAME').way = -1
        r.operator("screen.animation_play", text="Pause" if play else "Play", icon='PAUSE' if play else 'PLAY')
        r.operator("uxframe.jump", text="", icon='NEXT_KEYFRAME').way = 1
        r = l.row(align=True)
        r.prop(s, "frame_current", text="Frame")
        r.prop(s, "frame_end", text="End")
        fps = s.render.fps / s.render.fps_base
        l.label(text=f"{(s.frame_current - s.frame_start) / fps:.2f} of {(s.frame_end - s.frame_start) / fps:.2f} seconds")
        l.prop(s.tool_settings, "use_keyframe_insert_auto", text="Record changes", icon='REC', toggle=True)
        l.operator("uxframe.timeline", text="Hide timeline" if any(a.type == 'DOPESHEET_EDITOR' for a in ctx.screen.areas)
                   else "Show timeline", icon='ACTION')


class LF_PT_moves(MotionTab, bpy.types.Panel):
    bl_label = "Animate"

    @classmethod
    def poll(cls, ctx):
        return super().poll(ctx) and layer(ctx) is not None

    def draw(self, ctx):
        l = self.layout
        for t, leave in (("Appear", False), ("Leave", True)):
            c = l.column(align=True)
            c.label(text=t)
            g = c.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
            for k, v in motion.MOVES.items():
                if k == 'DRAW' and not any(q.lf.kind == 'VECTOR' and q.lf.stroke_on for q in engine.subtree(layer(ctx), False)):
                    continue
                p = g.operator("uxframe.move", text=v[0])
                p.key, p.leave, p.inside = k, leave, False
        c = l.column(align=True)
        c.label(text="Keep moving")
        r = c.row(align=True)
        for k, v in motion.LOOPS.items():
            r.operator("uxframe.move", text=v[0]).key = k


class LF_PT_morph(MotionTab, bpy.types.Panel):
    bl_label = "Morph"

    @classmethod
    def poll(cls, ctx):
        return super().poll(ctx) and layer(ctx) is not None and layer(ctx).lf.kind != 'NONE'

    def draw(self, ctx):
        l, lf = self.layout, layer(ctx).lf
        n = sum(engine.is_layer(o) for o in ctx.selected_objects)
        r = l.row()
        r.enabled = n > 1
        r.operator("uxframe.morph", icon='MOD_CAST')
        if n < 2:
            c = l.column(align=True)
            c.scale_y = .85
            c.label(text="Select a shape, then Shift-click")
            c.label(text="what it should turn into")
        k = len(morph.poses(lf.poses))
        if k:
            c = l.column(align=True)
            r = c.row(align=True)
            r.prop(lf, "morph", slider=k == 1)
            r.operator("uxframe.key", text="", icon='KEYFRAME').what = 'shape'
            c.label(text=f"Turns into {k} other shape{'s' if k > 1 else ''}")
            r = c.row(align=True)
            r.operator("uxframe.pose", text="Remove last").act = 'LAST'
            r.operator("uxframe.pose", text="Remove all").act = 'ALL'
            r.operator("uxframe.pose", text="Stay like this").act = 'KEEP'


class LF_PT_keys(MotionTab, bpy.types.Panel):
    bl_label = "Keyframes"

    @classmethod
    def poll(cls, ctx):
        return super().poll(ctx) and layer(ctx) is not None

    def draw(self, ctx):
        l, o, now = self.layout, layer(ctx), ctx.scene.frame_current
        have = motion.curves(o)
        l.menu("LF_MT_keys", icon='KEYFRAME')
        c = l.column(align=True)
        for g, t, ns in motion.GROUPS:
            fs = [f for n in ns for f in have.get(n, ())]
            if not fs:
                continue
            r = c.row(align=True)
            r.label(text=t)
            here = any(abs(p.co.x - now) < .5 for f in fs for p in f.keyframe_points)
            if here:
                p = r.operator("uxframe.unkey", text="", icon='KEYFRAME_HLT')
                p.what, p.here = g, True
            else:
                r.operator("uxframe.key", text="", icon='KEYFRAME').what = g
            r.operator("uxframe.unkey", text="", icon='X').what = g
            for n in ns:
                if n in have and n != 'grad_pts':
                    r = c.row(align=True)
                    r.prop(o, "rotation_euler", index=2, text="") if n == motion.TURN else r.prop(o.lf, n)
        if not have:
            l.label(text="Nothing moves yet", icon='INFO')
            return
        e = motion.ease_of([f for fs in have.values() for f in fs])
        l.menu("LF_MT_ease", text=next((x[1] for x in motion.EASES if x[0] == e), "Mixed easing"), icon='IPO_EASE_IN_OUT')
        l.prop(o.lf, "repeat", text="")
        l.prop(o.lf, "starts", text="Website")


class LF_PT_part(LayerPanel, bpy.types.Panel):
    bl_label = "Component"

    @classmethod
    def poll(cls, ctx):
        o = layer(ctx) if ctx.scene.lf.enabled and ctx.scene.lf.tab == 'DESIGN' else None
        return o is not None and (o.lf.is_set or parts.main_of(o) is not None or parts.instance_of(o) is not None or
                                  sum(q.lf.is_component for q in ctx.selected_objects if engine.is_layer(q)) > 1)

    def draw(self, ctx):
        l, o, m = self.layout, layer(ctx), engine.tree(ctx.scene)
        if sum(q.lf.is_component for q in ctx.selected_objects if engine.is_layer(q)) > 1:
            l.operator("uxframe.variant", text="Combine as variants", icon='OUTLINER_COLLECTION').act = 'COMBINE'
        inst = parts.instance_of(o)
        if inst is not None:
            self.instance(l, ctx, inst, m, o)
        main = parts.main_of(o)
        if o.lf.is_set or main is not None:
            self.main(l, o, main, m)

    def instance(self, l, ctx, inst, m, o):
        comp = engine.component_of(inst)
        if inst != o:
            l.label(text=f"In {engine.title(inst)}", icon='LINKED')
        r = l.row(align=True)
        r.operator("uxframe.swap", text=parts.name(comp), icon='LINKED').layers = inst.name
        far = library.origin(ctx.scene, comp)
        if far:
            l.label(text=f"From {far}", icon='ASSET_MANAGER')
        s = parts.set_of(comp)
        if s:
            c = l.column(align=True)
            for i, (k, v) in enumerate(list(parts.axes(s, m).items())[:parts.AXES]):
                r = c.split(factor=.38)
                r.label(text=k)
                r.prop(inst.lf, f"pick{i}", text="")
        opts = parts.options(inst, m)
        if opts:
            c = l.column()
            for kind, n, layers in opts:
                q = layers[0]
                if kind == 'visible':
                    c.prop(q.lf, "visible", text=n)
                    continue
                r = c.split(factor=.38)
                r.label(text=n)
                if kind == 'text':
                    r.prop(q.lf, "text", text="")
                else:
                    x = engine.component_of(q)
                    r.operator("uxframe.swap", text=parts.name(x) if x else "Choose").layers = "|".join(k.name for k in layers)
        if inst.lf.src is None:
            r = l.row(align=True)
            for k, t in (('MAIN', "Go to main"), ('RESET', "Reset"), ('DETACH', "Detach")):
                if k == 'MAIN' and far:
                    p = r.operator("uxframe.library", text="Edit in library")
                    p.act, p.sid = 'OPEN', engine.chain(comp)[0].lf.lib
                else:
                    r.operator("uxframe.instance_do", text=t).act = k
        elif not far:
            l.operator("uxframe.instance_do", text="Go to main").act = 'MAIN'

    def main(self, l, o, main, m):
        s = o if o.lf.is_set else parts.set_of(main)
        l.label(text=f"{engine.title(s)}, {len(parts.variants(s, m))} variants" if s else "Main component",
                icon='OUTLINER_COLLECTION' if s else 'OUTLINER_OB_GROUP_INSTANCE')
        if s:
            c = l.column(align=True)
            ax = parts.axes(s, m)
            for i, k in enumerate(list(ax)[:parts.AXES]):
                r = c.row(align=True)
                t = r.split(factor=.45, align=True)
                t.prop(s.lf, f"name{i}", text="")
                if main is not None:
                    t.prop(main.lf, f"value{i}", text="")
                else:
                    t.label(text=", ".join(ax[k]))
                if len(ax) > 1:
                    d = r.operator("uxframe.variant", text="", icon='X')
                    d.act, d.index = 'DROP', i
            all_ = [c.lf.variant for c in parts.variants(s, m)]
            if main is not None and all_.count(main.lf.variant) > 1:
                l.label(text="Another variant has the same values", icon='ERROR')
        r = l.row(align=True)
        r.operator("uxframe.variant", text="Add variant", icon='ADD').act = 'ADD'
        if s:
            r.operator("uxframe.variant", text="Add property", icon='ADD').act = 'AXIS'
        if main is None or o == main:
            return
        # What instances may change about this layer
        kinds = [('visible', "Show or hide", o.lf.tag_visible)]
        if o.lf.kind == 'TEXT':
            kinds.append(('text', "Text", o.lf.tag_text))
        if o.lf.component is not None and o.lf.src is None:
            kinds.append(('component', "Component", o.lf.tag_swap))
        if o.lf.src is not None:
            return
        c = l.column(align=True)
        c.label(text="Let instances change")
        for kind, t, on in kinds:
            r = c.row(align=True)
            p = r.operator("uxframe.expose", text=t if not on else "", icon='CHECKBOX_HLT' if on else 'CHECKBOX_DEHLT',
                           depress=bool(on))
            p.kind, p.on = kind, not on
            if on:
                r.prop(o.lf, f"name_{kind}", text="")


def picker(l, ctx, columns, scale, ready=False):
    """Component pictures with a search field."""
    s = ctx.scene
    found = parts.everything(s)
    shelves = [(q, library.shown(q)) for q in s.lf.shelves]
    if not found and not any(i for _, i in shelves):
        l.label(text="No components yet")
        l.label(text="Select layers and press Ctrl Alt K", icon='INFO')
        return
    r = l.row()
    r.activate_init = ready         # start typing right away
    r.prop(s.lf, "find", text="", icon='VIEWZOOM')
    find = s.lf.find.lower().split()
    fits = lambda n: all(w in n.lower() for w in find)
    found = [(n, c) for n, c in found if fits(n)]
    shelves = [(q, [i for i in items if fits(i['name'])]) for q, items in shelves]
    if not found and not any(i for _, i in shelves):
        l.label(text="Nothing found")

    def shelf(title, entries):
        if title and entries:
            l.label(text=title, icon='ASSET_MANAGER' if title != "This file" else 'FILE_BLEND')
        g = l.grid_flow(row_major=True, columns=columns, even_columns=True, even_rows=True, align=False)
        for n, ic, name, sid, uid in entries[:60]:
            k = g.column(align=True)
            k.operator_context = 'INVOKE_DEFAULT'
            b = k.box()
            b.template_icon(ic, scale=scale)
            p = k.operator("uxframe.place", text=n)
            p.name, p.sid, p.uid = name, sid, uid
        if len(entries) > 60:
            l.label(text=f"{len(entries) - 60} more. Search to find them")
    shelf("This file" if shelves else "", [(n, thumbs.icon(c), c.name, "", "") for n, c in found])
    for q, items in shelves:
        shelf(q.name, [(i['name'], thumbs.shelf_icon(i), "", q.sid, i['id']) for i in items])


class LF_PT_picker(bpy.types.Panel):
    bl_label = "Components"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'INSTANCED'}
    bl_ui_units_x = 18

    def draw(self, ctx):
        picker(self.layout, ctx, 3, 5)


class LF_PT_auto(LayerPanel, bpy.types.Panel):
    bl_label = "Auto layout"

    @classmethod
    def poll(cls, ctx):
        o = layer(ctx) if ctx.scene.lf.enabled and ctx.scene.lf.tab == 'DESIGN' else None
        return o is not None and o.lf.kind == 'FRAME'

    def draw(self, ctx):
        l, lf = self.layout, layer(ctx).lf
        if lf.mode == 'NONE':
            l.operator("uxframe.auto_layout", icon='ADD')
        else:
            l.row(align=True).prop(lf, "mode", expand=True)
            r = l.row(align=True)
            r.prop(lf, "gap")
            if lf.mode == 'ROW':
                r.prop(lf, "wrap", toggle=True)
            c = l.column(align=True)
            c.label(text="Padding")
            for a, b in (("pt", "pb"), ("pl", "pr")):
                r = c.row(align=True)
                r.prop(lf, a)
                r.prop(lf, b)
            r = l.row(align=True)
            r.prop(lf, "main", text="")
            r.prop(lf, "cross", text="")
        r = l.row()
        r.enabled = lf.scroll == 'NONE'
        r.prop(lf, "clip")


class LF_PT_scroll(LayerPanel, bpy.types.Panel):
    bl_label = "Scrolling"

    @classmethod
    def poll(cls, ctx):
        o = layer(ctx) if ctx.scene.lf.enabled and ctx.scene.lf.tab == 'DESIGN' else None
        return o is not None and (o.lf.kind == 'FRAME' or cls.around(o))

    @staticmethod
    def around(o):
        return any(p.lf.scroll != 'NONE' for p in engine.chain(o)[:-1])

    def draw(self, ctx):
        l, o = self.layout, layer(ctx)
        lf = o.lf
        if self.around(o):
            l.prop(lf, "stick")
        if lf.kind != 'FRAME':
            return
        l.row(align=True).prop(lf, "scroll", expand=True)
        if lf.scroll == 'NONE':
            return
        c = l.column(align=True)
        for k, far in (('roll_x', lf.far_x), ('roll_y', lf.far_y)):
            if far:
                r = c.row(align=True)
                r.prop(lf, k)
                r.label(text=f"of {far:.0f}")
        page = engine.is_page(o)
        if not (lf.far_x or lf.far_y):
            c.label(text="Everything fits, so nothing scrolls yet", icon='INFO')
            if page and lf.scroll != 'X' and lf.h > (852 if lf.w < 600 else 1180 if lf.w < 1000 else 900):
                c.operator("uxframe.one_screen")
        if not page:
            l.prop(lf, "roll_stop")
            l.prop(lf, "roll_bar")
        if lf.far_x or lf.far_y:
            l.operator("uxframe.scroll_through", icon='KEYFRAME')


class LF_PT_guides(LayerPanel, bpy.types.Panel):
    bl_label = "Layout guides"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, ctx):
        return LF_PT_auto.poll(ctx)

    def draw(self, ctx):
        l, lf, s = self.layout, layer(ctx).lf, ctx.scene.lf
        for on, rows in (('cols_on', (("cols", "cols_gap"), ("cols_edge", "cols_w"))), ('rows_on', (("rows", "rows_gap"), ("rows_edge",))), ('unit_on', (("unit",),))):
            c = l.column(align=True)
            c.prop(lf, on)
            for row in rows if getattr(lf, on) else ():
                r = c.row(align=True)
                for k in row:
                    r.prop(lf, k)
        if (lf.cols_on or lf.rows_on or lf.unit_on) and not s.show_grids:
            l.prop(s, "show_grids", text="Hidden. Show layout guides", icon='HIDE_ON', toggle=True)


class LF_PT_text(LayerPanel, bpy.types.Panel):
    bl_label = "Text"

    @classmethod
    def poll(cls, ctx):
        o = layer(ctx) if ctx.scene.lf.enabled and ctx.scene.lf.tab == 'DESIGN' else None
        return o is not None and o.lf.kind == 'TEXT'

    def draw(self, ctx):
        l, lf = self.layout, layer(ctx).lf
        l.prop(lf, "text", text="")
        r = l.row(align=True)
        s = r.row(align=True)
        s.enabled = not lf.font_file
        s.prop(lf, "weight", text="")
        r.prop(lf, "size")
        r = l.row(align=True)
        r.prop(lf, "line_height")
        r.prop(lf, "spacing")
        l.row(align=True).prop(lf, "align", expand=True)
        l.prop(lf, "font_file", text="Font")
        c = l.column(align=True)
        c.operator_context = 'INVOKE_DEFAULT'
        for i, (a, b, col) in enumerate(typeset.tints(lf)):
            r = c.row(align=True)
            r.label(text=f"“{lf.text[a:b].strip()}”", icon='COLOR')
            r.label(text=export.css(col))
            p = r.operator("uxframe.tint", text="", icon='X')
            p.act, p.index = 'REMOVE', i
        c.operator("uxframe.tint", icon='ADD')


class LF_PT_fill(LayerPanel, bpy.types.Panel):
    bl_label = "Fill and stroke"

    def draw(self, ctx):
        l, lf, s = self.layout, layer(ctx).lf, ctx.scene
        r = l.row(align=True)
        r.prop(lf, "fill_on", text="")
        c = r.row(align=True)
        c.active = lf.fill_on
        if lf.grad_on and not lf.fill_token:
            c.label(text="Fill")
        elif lf.fill_token and lf.fill_token in s.lf.tokens:
            c.prop(s.lf.tokens[lf.fill_token], "color", text="")
            c.prop_search(lf, "fill_token", s.lf, "tokens", text="", icon='COLOR')
            c.operator("uxframe.token", text="", icon='UNLINKED').act = 'UNLINK'
        else:
            c.prop(lf, "fill", text="")
            if len(s.lf.tokens):
                c.prop_search(lf, "fill_token", s.lf, "tokens", text="", icon='COLOR')
            c.operator("uxframe.token", text="", icon='ADD').act = 'FROM_FILL'
        r = l.row(align=True)
        r.prop(lf, "grad_on")
        if lf.grad_on:
            r.prop(lf, "grad_type", text="")
            if lf.grad_type in {'LINEAR', 'ANGULAR'}:
                r.prop(lf, "grad_angle", text="")
            c = l.column(align=True)
            n = min(len(grad.read_mid(lf.grad_mid)), props.STOPS)
            for a, b in [("fill", "grad_a")] + [(f"mid_c{i}", f"mid_p{i}") for i in range(n)] + [("fill2", "grad_b")]:
                r = c.row(align=True)
                s1 = r.split(factor=.4, align=True)
                tok = s.lf.tokens.get(lf.fill_token) if a == "fill" and lf.fill_token else None
                s1.prop(tok, "color", text="") if tok else s1.prop(lf, a, text="")
                s1.prop(lf, b, text="", slider=True)
            r = l.row(align=True)
            r.operator("uxframe.gradient", icon='EMPTY_ARROWS', depress=bool(view.state['grad']))
            r.operator("uxframe.stop", text="", icon='ADD').act = 'ADD'
            r.operator("uxframe.stop", text="", icon='REMOVE').act = 'REMOVE'
            r.operator("uxframe.stop", text="", icon='ARROW_LEFTRIGHT').act = 'FLIP'
        if lf.kind == 'TEXT':
            return
        r = l.row(align=True)
        if lf.image:
            r.template_ID(lf, "image", open="uxframe.image")
        else:
            r.operator("uxframe.image", text="Fill with image", icon='IMAGE_DATA')
        l.separator()
        l.prop(lf, "stroke_on")
        if lf.stroke_on:
            r = l.row(align=True)
            if lf.stroke_token in s.lf.tokens:
                r.prop(s.lf.tokens[lf.stroke_token], "color", text="")
            else:
                r.prop(lf, "stroke", text="")
            if len(s.lf.tokens):
                r.prop_search(lf, "stroke_token", s.lf, "tokens", text="", icon='COLOR')
            r = l.row(align=True)
            r.prop(lf, "stroke_w")
            r.prop(lf, "stroke_at", text="")
            if lf.kind == 'VECTOR' or lf.dash_on:
                r = l.row(align=True)
                r.prop(lf, "cap", text="")
                r.prop(lf, "join", text="")
            r = l.row(align=True)
            r.prop(lf, "dash_on")
            if lf.dash_on:
                r.prop(lf, "dash", text="")
                r.prop(lf, "dash_gap", text="")
            if lf.kind == 'VECTOR':
                l.prop(lf, "wide_on")
                if lf.wide_on:
                    c = l.column(align=True)
                    r = c.row(align=True)
                    for k, v in pen.LINES.items():
                        if k != 'EVEN':
                            now = all(abs(getattr(lf, a) - b) < .5 for a, b in zip(('wide_a', 'wide_m', 'wide_b', 'wide_at'), v))
                            r.operator("uxframe.line", text=k.capitalize(), depress=now).form = k
                    r = c.row(align=True)
                    for k, t in (('wide_a', "Start"), ('wide_m', "Middle"), ('wide_b', "End")):
                        q = r.column(align=True)
                        q.label(text=t)
                        q.prop(lf, k, text="")
                    c.prop(lf, "wide_at", slider=True)
                c = l.column(align=True)
                c.label(text="Visible part of the line")
                r = c.row(align=True)
                r.prop(lf, "trim_a")
                r.prop(lf, "trim_b")
        l.prop(lf, "shadow_on")
        if lf.shadow_on:
            l.prop(lf, "shadow", text="")
            r = l.row(align=True)
            r.prop(lf, "shadow_x")
            r.prop(lf, "shadow_y")
            r = l.row(align=True)
            r.prop(lf, "shadow_blur")
            if lf.kind != 'VECTOR':
                r.prop(lf, "shadow_spread")


class LF_PT_shader(LayerPanel, bpy.types.Panel):
    bl_label = "Shader"

    def draw(self, ctx):
        l, lf = self.layout, layer(ctx).lf
        mat = lf.shader
        g = l.grid_flow(row_major=True, columns=4, even_columns=True, even_rows=True, align=True)
        for k, title in shaders.SHORT.items():
            c = g.column(align=True)
            c.template_icon(shaders.icon(k), scale=2.6)
            c.operator("uxframe.shader", text=title, depress=bool(mat) and mat.get("lf_preset") == k).key = k
        if not mat:
            r = l.row(align=True)
            r.template_ID(lf, "shader")
            r.operator("uxframe.shader", text="Your own", icon='NODETREE').key = 'CUSTOM'
            return
        l.template_ID(lf, "shader")
        c = l.column(align=True)
        for s in shaders.controls(mat):
            c.prop(s, "default_value", text=s.name)
        r = l.row(align=True)
        play = ctx.screen.is_animation_playing
        r.operator("screen.animation_play", text="Pause" if play else "Play", icon='PAUSE' if play else 'PLAY')
        r.operator("uxframe.shader_do", text="Edit nodes", icon='NODETREE').act = 'EDIT'
        r = l.row(align=True)
        if mat.get("lf_preset") in shaders.PRESETS:
            r.operator("uxframe.shader_do", text="Reset").act = 'RESET'
        r.operator("uxframe.shader_do", text="Remove").act = 'REMOVE'


class LF_PT_3d(Panel, bpy.types.Panel):
    bl_label = "3D"

    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled and ctx.scene.lf.tab == 'SPACE'

    def draw(self, ctx):
        l, s, o = self.layout, ctx.scene.lf, layer(ctx)
        if o:
            r = l.row(align=True)
            r.prop(o.lf, "depth")
            r.prop(o.lf, "bevel")
            if o.lf.depth > 0 and o.lf.bevel > 0:
                r = l.row(align=True)
                r.prop(o.lf, "bevel_form", expand=True)
            l.prop(o.lf, "lift")
            l.separator()
        l.prop(s, "pop")
        l.prop(s, "lit")
        r = l.row(align=True)
        r.operator("uxframe.stage", icon='CAMERA_DATA')
        r.operator("uxframe.unstage", icon='MESH_PLANE')


class LF_PT_tokens(DesignTab, bpy.types.Panel):
    bl_label = "Color styles"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, ctx):
        l, s = self.layout, ctx.scene.lf
        r = l.row()
        r.template_list("LF_UL_tokens", "", s, "tokens", s, "token_index", rows=4)
        c = r.column(align=True)
        c.operator("uxframe.token", text="", icon='ADD').act = 'ADD'
        c.operator("uxframe.token", text="", icon='REMOVE').act = 'REMOVE'
        if layer(ctx) and len(s.tokens):
            l.operator("uxframe.token", text="Use for this fill").act = 'APPLY'


class LF_PT_components(DesignTab, bpy.types.Panel):
    bl_label = "Components"

    def draw(self, ctx):
        l = self.layout
        if layer(ctx):
            l.operator("uxframe.component", icon='OUTLINER_OB_GROUP_INSTANCE')
        picker(l, ctx, 2, 4.4)


class LF_PT_updates(Panel, bpy.types.Panel):
    bl_label = "Library updates"

    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled and ctx.scene.lf.tab == 'DESIGN' and bool(library.updates(ctx.scene))

    def draw(self, ctx):
        l, s = self.layout, ctx.scene
        todo = library.updates(s)
        for q in s.lf.shelves:
            mine = [u for u in todo if u[0] == q.sid]
            if not mine:
                continue
            c = l.column(align=True)
            c.label(text=f"{q.name}: {len(mine)} update{'s' if len(mine) != 1 else ''}", icon='INFO')
            for t in library.news(s, q.sid)[:3]:
                n = c.column(align=True)
                n.scale_y = .8
                for w in textwrap.wrap(f"“{t}”", max(24, int(ctx.region.width / (7.5 * ctx.preferences.system.ui_scale)))):
                    n.label(text=w)
            for sid, kind, uid, name, what in mine[:12]:
                r = c.row(align=True)
                r.label(text=name if what == "changed" else f"{name}, {what}",
                        icon='COLOR' if kind == 'TOKEN' else 'OUTLINER_OB_GROUP_INSTANCE')
                b = r.row()
                b.alignment = 'RIGHT'
                p = b.operator("uxframe.update", text="Update")
                p.sid, p.uid = sid, uid
            if len(mine) > 12:
                c.label(text=f"and {len(mine) - 12} more", icon='BLANK1')
        c = l.column()
        c.scale_y = 1.2
        c.operator("uxframe.update", text="Update all", icon='FILE_REFRESH')


class LF_PT_library(DesignTab, bpy.types.Panel):
    bl_label = "Libraries"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, ctx):
        l, s = self.layout, ctx.scene
        for q in s.lf.shelves:
            c = l.column(align=True)
            r = c.row(align=True)
            r.label(text=q.name, icon='ASSET_MANAGER')
            err = library.error(q)
            for act, icon in (('FIND', 'FILE_FOLDER'),) * bool(err) + (('OPEN', 'GREASEPENCIL'), ('CHECK', 'FILE_REFRESH'), ('REMOVE', 'X')):
                p = r.operator("uxframe.library", text="", icon=icon)
                p.act, p.sid = act, q.sid
            if err:
                for i, w in enumerate(textwrap.wrap(err, max(24, int(ctx.region.width / (7.5 * ctx.preferences.system.ui_scale))))):
                    c.label(text=w, icon='ERROR' if not i else 'BLANK1')
        r = l.row()
        r.operator_context = 'INVOKE_DEFAULT'
        r.operator("uxframe.library", text="Use a library", icon='ADD').act = 'ADD'
        r.operator("uxframe.publish", text="Publish this file", icon='EXPORT')


class LF_PT_export(DesignTab, bpy.types.Panel):
    bl_label = "Export picture"

    def draw(self, ctx):
        l = self.layout
        t = export.target(ctx)
        l.label(text=engine.title(t) if t else "Select a layer or artboard first", icon='EXPORT' if t else 'INFO')
        r = l.row(align=True)
        r.prop(ctx.scene.lf, "export_scale", text="")
        r.operator("uxframe.export", text="PNG").kind = 'PNG'
        r = l.row(align=True)
        r.operator("uxframe.export", text="SVG").kind = 'SVG'
        r.operator("uxframe.export", text="Video").kind = 'MP4'


class LF_PT_page(WebTab, bpy.types.Panel):
    bl_label = "Site"

    def draw(self, ctx):
        l, s = self.layout, ctx.scene.lf
        c = l.column(align=True)
        c.scale_y = 1.3
        if webops.live.server:
            r = c.row(align=True)
            r.operator("uxframe.preview", text="Open preview", icon='WORLD')
            r.operator("uxframe.preview_stop", text="", icon='X')
        else:
            c.operator("uxframe.preview", text="Preview in browser", icon='WORLD')
        r = l.row(align=True)
        r.operator("uxframe.code", text="HTML", icon='TEXT').what = 'HTML'
        r.operator("uxframe.code", text="CSS").what = 'CSS'
        r.operator("uxframe.site", text="Export", icon='EXPORT')
        l.prop(s, "site_name")
        p = webops.page_of(ctx)
        if not p:
            l.label(text="Add an artboard to make a page", icon='INFO')
            return
        b = l.box().column(align=True)
        b.label(text=f"{engine.title(p)}   /{web.page_file(ctx.scene, p)}", icon='FILE')
        b.prop(p.lf, "page_title")
        b.prop(p.lf, "page_desc", text="About")
        if web.page_file(ctx.scene, p) != "index.html":
            b.prop(p.lf, "slug")
        l.label(text="Screen sizes")
        have = engine.sizes(ctx.scene, p)
        for z in have:
            r = l.row(align=True)
            r.label(text=f"{engine.title(z).split(', ')[-1].capitalize()}, {z.lf.w:g} wide", icon='WINDOW')
            r.prop(z.lf, "bp_max")
        r = l.row(align=True)
        for k, (name, w, upto) in webops.SIZES.items():
            if not any(z.lf.bp_max == upto for z in have):
                r.operator("uxframe.size", text=name, icon='ADD').kind = k


class LF_PT_element(WebTab, bpy.types.Panel):
    bl_label = "Element"

    @classmethod
    def poll(cls, ctx):
        return super().poll(ctx) and layer(ctx) is not None

    def draw(self, ctx):
        l, o = self.layout, layer(ctx)
        lf = o.lf
        if engine.parent_of(o) is None:
            l.label(text="Select something on the page", icon='INFO')
            return
        l.prop(lf, "role")
        if lf.role == 'AUTO':
            r = l.row()
            r.active = False
            r.label(text=f"Becomes <{web.guess(ctx.scene, o)}>")
        field = lf.kind == 'TEXT' and (lf.role in {'INPUT', 'AREA'} or web.guess(ctx.scene, o) == 'input')
        if field:
            l.prop(lf, "field")
            l.prop(lf, "required")
        else:
            l.prop(lf, "act")
            if lf.act == 'URL':
                l.prop(lf, "act_url", text="")
            elif lf.act != 'NONE':
                l.prop(lf, "act_to", text="")
        l.prop(lf, "alt", text="Label" if field else "Alt text")
        l.prop(lf, "stick")
        l.prop(lf, "shut")
        if lf.shut:
            l.prop(ctx.scene.lf, "show_shut")
        l.prop(lf, "extra_css")


class LF_PT_states(WebTab, bpy.types.Panel):
    bl_label = "States"

    @classmethod
    def poll(cls, ctx):
        return super().poll(ctx) and layer(ctx) is not None and engine.parent_of(layer(ctx)) is not None

    def draw(self, ctx):
        l, lf = self.layout, layer(ctx).lf
        r = l.row(align=True)
        r.prop(ctx.scene.lf, "show_state", expand=True)
        for k, name in (('h', "Hover"), ('p', "Pressed")):
            b = l.box().column(align=True)
            b.prop(lf, k + "_on")
            if not getattr(lf, k + "_on"):
                continue
            r = b.row(align=True)
            r.prop(lf, k + "_fill_on")
            s = r.row(align=True)
            s.active = getattr(lf, k + "_fill_on")
            s.prop(lf, k + "_fill", text="")
            r = b.row(align=True)
            r.prop(lf, k + "_scale")
            r.prop(lf, k + "_y")
            b.prop(lf, k + "_opacity")
        if lf.h_on or lf.p_on:
            l.prop(lf, "speed")


class LF_PT_checks(WebTab, bpy.types.Panel):
    bl_label = "Checks"

    def draw(self, ctx):
        l = self.layout
        if not webops.live.server and not webops.notes:
            l.label(text="Preview or export to check the site")
            return
        if not webops.notes:
            l.label(text="No problems found", icon='CHECKMARK')
        for t in webops.notes[:8]:
            c = l.box().column(align=True)
            c.scale_y = .8
            for i, w in enumerate(textwrap.wrap(t, max(24, int(ctx.region.width / (7.5 * ctx.preferences.system.ui_scale))))):
                c.label(text=w, icon='ERROR' if i == 0 else 'BLANK1')


classes = (LF_UL_layers, LF_UL_tokens, LF_MT_frames, LF_MT_shapes, LF_MT_more, LF_PT_start, LF_PT_layers, LF_PT_updates, LF_PT_part, LF_PT_design, LF_PT_auto, LF_PT_scroll, LF_PT_guides, LF_PT_picker, LF_MT_keys, LF_MT_ease, LF_PT_time, LF_PT_moves, LF_PT_morph, LF_PT_keys,
           LF_PT_text, LF_PT_fill, LF_PT_shader, LF_PT_3d, LF_PT_components, LF_PT_tokens, LF_PT_library, LF_PT_export,
           LF_PT_page, LF_PT_element, LF_PT_states, LF_PT_checks)


def register():
    from . import nodes, ai
    i = classes.index(LF_PT_shader)
    for c in classes[:i] + (nodes.LF_PT_proc,) + classes[i:]:
        bpy.utils.register_class(c)
        if c is LF_PT_layers:       # panels show in the order they are registered
            ai.register()


def unregister():
    from . import nodes, ai
    ai.unregister()
    for c in reversed(classes + (nodes.LF_PT_proc,)):
        bpy.utils.unregister_class(c)
