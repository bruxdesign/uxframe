"""Turns layer settings into Blender objects: tree, layout, meshes, text, materials, components."""
import math
from contextlib import contextmanager
import bpy
from . import morph, combine, geom, grad, layout, path, region, typeset

U = 0.01            # one pixel in Blender units
STEP = 0.001        # gap between stacked layers
BIG = 1e6
_busy = 0
_made = 0
_pending = set()

STYLE = ('move_x', 'move_y', 'zoom', 'repeat', 'starts', 'visible', 'x', 'y', 'w', 'h', 'sx', 'sy', 'cx', 'cy', 'floating', 'mode', 'gap', 'pt', 'pr', 'pb', 'pl',
         'main', 'cross', 'clip', 'opacity', 'fill_on', 'fill', 'fill_token', 'grad_on', 'fill2', 'grad_angle',
         'grad_type', 'grad_a', 'grad_b', 'grad_mid', 'grad_free', 'grad_pts', 'dash_on', 'dash', 'dash_gap', 'op',
         'image', 'shader', 'radius', 'radii_on', 'r_tl', 'r_tr', 'r_br', 'r_bl', 'stroke_on', 'stroke', 'stroke_token',
         'stroke_w', 'stroke_at', 'shadow_on', 'shadow', 'shadow_x', 'shadow_y', 'shadow_blur', 'shadow_spread',
         'wrap', 'min_w', 'max_w', 'role', 'act', 'act_to', 'act_url', 'alt', 'field', 'required', 'stick', 'shut',
         'extra_css', 'h_on', 'h_fill_on', 'h_fill', 'h_opacity', 'h_scale', 'h_y', 'p_on', 'p_fill_on', 'p_fill',
         'p_opacity', 'p_scale', 'p_y', 'speed',
         'path', 'pw', 'ph', 'rule', 'cap', 'join', 'wide_on', 'wide_a', 'wide_m', 'wide_b', 'wide_at', 'trim_a', 'trim_b', 'poses', 'morph',
         'text', 'tints', 'size', 'weight', 'font_file', 'line_height', 'spacing', 'align', 'depth', 'bevel', 'bevel_form', 'lift',
         'fx', 'fx_n', 'fx_cols', 'fx_rows', 'fx_x', 'fx_y', 'fx_brick', 'fx_turn', 'fx_r', 'fx_arc', 'fx_spin', 'fx_face', 'fx_path',
         'fx_from', 'fx_to', 'fx_shift', 'fx_w', 'fx_h', 'fx_loose', 'fx_size', 'fx_fade', 'fx_tint_on', 'fx_tint', 'fx_rsize',
         'fx_rturn', 'fx_seed', 'fx_show', 'fx_under', 'fx_nodes',
         'wob_on', 'wob', 'wob_scale', 'wob_speed', 'wob_z', 'wob_seed', 'wob_nodes',
         'cols_on', 'cols', 'cols_gap', 'cols_edge', 'cols_w', 'rows_on', 'rows', 'rows_gap', 'rows_edge', 'unit_on', 'unit', 'guides',
         'scroll', 'roll_x', 'roll_y', 'roll_stop', 'roll_bar')
PLACE = {'x', 'y', 'cx', 'cy', 'floating'}
VECTORS = {'grad_pts', 'fx_tint', 'fill', 'fill2', 'stroke', 'shadow', 'h_fill', 'p_fill'}
SHELF = "shelf"     # where a tree keeps the hidden copies of library components
version = 0         # goes up with every change, so the live preview knows when to rebuild


@contextmanager
def quiet():
    """Change properties without triggering a rebuild for each one."""
    global _busy
    _busy += 1
    try:
        yield
    finally:
        _busy -= 1


# ---------------------------------------------------------------- tree

def is_layer(o):
    return o is not None and o.lf.kind != 'NONE'


def parent_of(o):
    return o.parent if is_layer(o.parent) else None


def tree(scene):
    """{parent or None: [children back to front]}. Hidden copies of library components are under SHELF instead of None."""
    m = {}
    for o in scene.objects:
        if is_layer(o):
            p = parent_of(o)
            m.setdefault(SHELF if p is None and o.lf.lib else p, []).append(o)
    for v in m.values():
        v.sort(key=lambda o: (o.lf.order, o.name))
    return m


def is_mix(o):
    """A layer made by combining the ones inside it."""
    return is_layer(o) and o.lf.op != 'NONE'


def drawn(scene):
    """The tree as it looks from outside: parts of a combined shape have no look of their own."""
    return {p: k for p, k in tree(scene).items() if not any(is_mix(q) for q in (chain(p) if p and p != SHELF else ()))}


def walk(m, top=None):
    """Depth first, back to front."""
    for o in m.get(top, ()):
        yield o
        yield from walk(m, o)


def chain(o):
    """From the root down to o."""
    out = []
    while o is not None:
        out.append(o)
        o = parent_of(o)
    return out[::-1]


def borrowed(o):
    """Does the layer belong to a hidden copy of a library component?"""
    return o is not None and chain(o)[0].lf.lib != ""


def abs_xy(o):
    """Where a layer's corner is on the canvas, with every frame around it scrolled as it is now."""
    x = y = 0.0
    for p in chain(o):
        dx, dy = shift(p)
        x, y = x + p.lf.x + dx, y + p.lf.y + dy
    return x, y


# ---------------------------------------------------------------- scrolling frames

def roll(p):
    """How far a frame is scrolled. It can't go further than its content does."""
    lf = p.lf
    if lf.scroll == 'NONE':
        return 0.0, 0.0
    return max(0.0, min(lf.roll_x, lf.far_x)), max(0.0, min(lf.roll_y, lf.far_y))


def _held(p):
    """How much a layer in p that stays in place has to make up for."""
    q = p
    while q is not None:                    # it stays put in its own frame, also in a copy that has scrolling turned off
        if q.lf.scroll != 'NONE':
            return 0.0, 0.0
        q = q.lf.src or q.lf.component
    r = [roll(q) for q in chain(p)]         # further out, it stays put in the window
    return sum(v[0] for v in r), sum(v[1] for v in r)


def _stuck(o):
    """How far a layer that sticks to the top has been pushed down, by the rules browsers use for position: sticky."""
    q, top = parent_of(o), o.lf.y
    while q is not None and q.lf.scroll == 'NONE':
        top += q.lf.y + (_stuck(q) if q.lf.stick == 'STICKY' else 0)
        q = parent_of(q)
    if q is None:
        return 0.0
    top -= roll(q)[1]
    if top >= 0:
        return 0.0
    p = parent_of(o)
    end = p.lf.h + p.lf.far_y if p == q else p.lf.h - (p.lf.pb if p.lf.mode != 'NONE' else 0)
    return min(-top, max(0.0, end - o.lf.y - o.lf.h))      # it leaves together with the frame it is in


def shift(o):
    """What scrolling adds to a layer's place in its parent."""
    p = parent_of(o)
    if p is None:
        return 0.0, 0.0
    if o.lf.stick == 'FIXED':
        return _held(p)
    x, y = roll(p)
    return -x, (_stuck(o) if o.lf.stick == 'STICKY' else 0.0) - y


def origin(p, o=None):
    """The place on the canvas that X and Y of a layer in p count from. o: the layer, if it already exists."""
    if p is None:
        return 0.0, 0.0
    x, y = abs_xy(p)
    a, b = _held(p) if o is not None and o.lf.stick == 'FIXED' else tuple(-v for v in roll(p))
    return x + a, y + b


def stacked(kids):
    """Layers in the order they are drawn. Those that don't scroll along lie on top, as on the web."""
    return sorted(kids, key=lambda k: ('NONE', 'STICKY', 'FIXED').index(k.lf.stick))


def _extent(scene, o, m):
    """How far the content of a frame reaches to the right and down, in the frame's own pixels."""
    from . import snapping
    lf, x, y = o.lf, 0.0, 0.0
    for k in m.get(o, ()):
        f = k.lf
        if not f.visible or f.shut and not scene.lf.show_shut or f.stick == 'FIXED':
            continue
        b = snapping.turned(f.x, f.y, f.w, f.h, k.rotation_euler.z)
        a = (lf.pr, lf.pb) if lf.mode != 'NONE' and not f.floating else (0, 0)
        x, y = max(x, b[0] + b[2] + a[0]), max(y, b[1] + b[3] + a[1])
        if f.kind == 'FRAME' and not f.clip and f.scroll == 'NONE':
            ex, ey = _extent(scene, k, m)
            x, y = max(x, f.x + ex), max(y, f.y + ey)
    return x, y


def _reach_far(scene, o, m):
    lf = o.lf
    x, y = _extent(scene, o, m) if lf.scroll != 'NONE' else (0, 0)
    for k, on, v in (('far_x', lf.scroll in {'X', 'BOTH'}, x - lf.w), ('far_y', lf.scroll in {'Y', 'BOTH'}, y - lf.h)):
        v = v if on and v > .5 else 0.0
        if abs(getattr(lf, k) - v) > 1e-3:
            setattr(lf, k, v)


def is_page(o):
    """Artboards are pages, unless they are a component or another page's screen size."""
    lf = o.lf
    return lf.kind == 'FRAME' and parent_of(o) is None and not lf.is_component and not lf.component and not lf.src and \
        not lf.is_set and not lf.lib


def pages(scene):
    return [o for o in tree(scene).get(None, ()) if is_page(o)]


def sizes(scene, page):
    """Other screen sizes of a page, widest first."""
    return sorted((o for o in scene.objects if o.lf.bp and o.lf.component == page), key=lambda o: -o.lf.bp_max)


def inside_instance(o):
    """True for layers generated by an instance (the instance's own frame is not included)."""
    return o.lf.src is not None


def title(o):
    """The layer's name as typed. Blender makes object names unique by adding .001 and so on."""
    return o.lf.label or o.name


def scene_of(o):
    return o.users_scene[0] if o.users_scene else bpy.context.scene


# ---------------------------------------------------------------- materials

LOOKS = 2           # goes up when the materials below change


def _material(name, blend, lit, image=None, rebuild=False):
    mat = bpy.data.materials.get(name)
    if mat and not rebuild and mat.get("lf_v") == LOOKS:
        return mat
    mat = mat or bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = 'BLENDED' if blend else 'DITHERED'
    mat.use_transparent_shadow = True
    mat["lf_v"] = LOOKS
    t = mat.node_tree
    t.nodes.clear()
    N, L = t.nodes.new, t.links.new
    out = N('ShaderNodeOutputMaterial')
    text = "Text" in name
    if text:
        if "Tint" in name:
            info = N('ShaderNodeAttribute')
            info.attribute_type, info.attribute_name = 'OBJECT', "lf_tint" + name.split("Tint")[1][0]
        else:
            info = N('ShaderNodeObjectInfo')
        color, alpha = info.outputs['Color'], info.outputs['Alpha']
    else:
        a = N('ShaderNodeAttribute')
        a.attribute_type, a.attribute_name = 'GEOMETRY', "lf_color"
        color, alpha = a.outputs['Color'], a.outputs['Alpha']
        if image:
            tex = N('ShaderNodeTexImage')
            tex.image = image
            tex.extension = 'EXTEND'
            color = tex.outputs['Color']
            k = N('ShaderNodeMath')
            k.operation = 'MULTIPLY'
            L(alpha, k.inputs[0])
            L(tex.outputs['Alpha'], k.inputs[1])
            alpha = k.outputs[0]
    if text or " Cut" in name:
        # Text is cut to its frame here, because the letters stay live, editable curves. So are shapes that nodes change.
        co = N('ShaderNodeTexCoord').outputs['Object']
        cuts = []
        for attr, op in (("lf_min", 'LESS_THAN'), ("lf_max", 'GREATER_THAN')):
            a = N('ShaderNodeAttribute')
            a.attribute_type, a.attribute_name = 'OBJECT', attr
            s1, s2 = N('ShaderNodeSeparateXYZ'), N('ShaderNodeSeparateXYZ')
            L(co, s1.inputs[0])
            L(a.outputs['Vector'], s2.inputs[0])
            for ax in (0, 1):
                c = N('ShaderNodeMath')
                c.operation = op
                L(s1.outputs[ax], c.inputs[0])
                L(s2.outputs[ax], c.inputs[1])
                cuts.append(c.outputs[0])
        for c in cuts:
            k = N('ShaderNodeMath')
            k.operation = 'SUBTRACT'
            k.use_clamp = True
            L(alpha, k.inputs[0])
            L(c, k.inputs[1])
            alpha = k.outputs[0]
        # What copies made with nodes add: "lf_less" fades, "lf_over" mixes in another color. Both are 0 when missing.
        a = [N('ShaderNodeAttribute') for _ in range(3)]
        for q, attr in zip(a, ("lf_less", "lf_over", "lf_overk")):
            q.attribute_type, q.attribute_name = 'GEOMETRY', attr
        f, k, m = N('ShaderNodeMath'), N('ShaderNodeMath'), N('ShaderNodeMix')
        f.operation, k.operation, m.data_type = 'SUBTRACT', 'MULTIPLY', 'RGBA'
        f.inputs[0].default_value = 1
        L(a[0].outputs['Fac'], f.inputs[1])
        L(alpha, k.inputs[0])
        L(f.outputs[0], k.inputs[1])
        alpha = k.outputs[0]
        sides = [q for q in m.inputs if q.type == 'RGBA']
        L(a[2].outputs['Fac'], m.inputs[0])
        L(color, sides[0])
        L(a[1].outputs['Color'], sides[1])
        color = next(q for q in m.outputs if q.type == 'RGBA')
    if lit:
        sh = N('ShaderNodeBsdfPrincipled')
        sh.inputs['Roughness'].default_value = 0.42
        L(color, sh.inputs['Base Color'])
    else:
        sh = N('ShaderNodeEmission')
        L(color, sh.inputs['Color'])
    mix, clear = N('ShaderNodeMixShader'), N('ShaderNodeBsdfTransparent')
    L(alpha, mix.inputs[0])
    L(clear.outputs[0], mix.inputs[1])
    L(sh.outputs[0], mix.inputs[2])
    L(mix.outputs[0], out.inputs['Surface'])
    return mat


def _suffix(scene):
    return " Lit" if scene.lf.lit else ""


def materials(scene, rebuild=False):
    lit, s = scene.lf.lit, _suffix(scene)
    return {k: _material(f"LF {k}{s}", b, lit, None, rebuild)
            for k, b in (("Shape", False), ("Shape Blend", True), ("Text", False), ("Text Blend", True),
                         ("Shape Cut", False), ("Shape Blend Cut", True))}


TINTS = 6           # different colors, besides its own, that one text can have


def tint_material(scene, i):
    return _material(f"LF Text Tint{i}{_suffix(scene)}", True, scene.lf.lit)


def image_material(scene, image, alpha, cut=False):
    blend = alpha < .999 or image.depth in (32, 64, 128)
    name = f"LF Image {image.name}{' Blend' if blend else ''}{' Cut' if cut else ''}{_suffix(scene)}"
    mat = _material(name, blend, scene.lf.lit, image)
    if not any(n.type == 'TEX_IMAGE' and n.image == image for n in mat.node_tree.nodes):
        mat = _material(name, blend, scene.lf.lit, image, True)
    return mat


# ---------------------------------------------------------------- colors

def tone(scene, c):
    """Flat scenes hold sRGB values as they are and are shown with the Raw view, so blending and antialiasing
    happen in the same space as Figma and browsers. Lit scenes need real, linear colors."""
    return geom.to_linear(c) if scene.lf.lit else tuple(c[:3])


def color_management(scene):
    lit = scene.lf.lit
    want = 'Standard' if lit else 'Raw'
    if scene.view_settings.view_transform != want:
        scene.view_settings.view_transform = want
    w = scene.world
    if w and w.name.startswith("LF Canvas"):
        bg = next((n for n in w.node_tree.nodes if n.type == 'BACKGROUND'), None)
        if bg:
            bg.inputs[0].default_value = (.45, .46, .48, 1) if lit else (.118, .118, .125, 1)
    back = scene.objects.get("LF Backdrop")
    if back:
        back.hide_viewport = back.hide_render = not lit
    for o in scene.objects:
        im = o.lf.image if o.lf.kind != 'NONE' else None
        if im:
            cs = 'sRGB' if lit else 'Non-Color'
            if im.colorspace_settings.name != cs:
                im.colorspace_settings.name = cs


def color(scene, lf, which):
    tok = lf.fill_token if which == 'fill' else lf.stroke_token if which == 'stroke' else ""
    if tok:
        t = scene.lf.tokens.get(tok)
        if t:
            return tuple(t.color)
    return tuple(getattr(lf, which))


def state_of(scene, lf):
    """'h', 'p' or None: which interaction state the canvas should show for this layer."""
    s = scene.lf.show_state
    return 'h' if s == 'HOVER' and lf.h_on else 'p' if s == 'PRESS' and lf.p_on else None


def seen(scene, lf):
    """The fill as shown on the canvas, which may be previewing hover or pressed."""
    s = state_of(scene, lf)
    if s and getattr(lf, s + '_fill_on'):
        return tuple(getattr(lf, s + '_fill'))
    return color(scene, lf, 'fill')


# ---------------------------------------------------------------- meshes

def outline(lf, off=0.0, soft=False):
    if lf.kind == 'VECTOR':         # its box; only used to see whether a frame cuts it off
        return geom.rrect(lf.w, lf.h, (0,) * 4, off, 1)
    if lf.kind == 'ELLIPSE':
        return geom.ellipse(lf.w, lf.h, off)
    r = (lf.r_tl, lf.r_tr, lf.r_br, lf.r_bl) if lf.radii_on else (lf.radius,) * 4
    seg = 6 if max(r) <= 8 else 12 if max(r) <= 60 else 24
    return geom.rrect(lf.w, lf.h, r, off, seg, soft)


def _corner(lf, x, y):
    """Corner radius nearest to a point, or None for an ellipse."""
    if lf.kind == 'ELLIPSE':
        return None
    r = lf.radius
    if lf.radii_on:
        r = (lf.r_tl if x < 0 else lf.r_tr) if y > 0 else (lf.r_bl if x < 0 else lf.r_br)
    return min(r, lf.w / 2, lf.h / 2)


class _Faces:
    def __init__(self, clips):
        self.v, self.f, self.c, self.uv, self.m, self.n = [], [], [], [], [], []
        self.clips = clips
        self.soft = False       # does any face have its own shading?
        self.part, self.p = 0, []       # what a face belongs to: 0 fill, 1 line, 2 shadow

    def add(self, pts, z, mat, clip=True, face=None):
        """pts: (x, y, r, g, b, a, u, v) with y up. z: a number, or one per point. face: which way the surface faces at every
        point, when that isn't straight up."""
        if clip and not isinstance(z, list):
            for c in self.clips:
                pts = geom.clip(pts, c)
                if not pts:
                    return
        pts2 = pts if isinstance(z, list) else geom.dedupe(pts)
        if len(pts2) < 3:
            return
        n = len(self.v)
        self.soft = self.soft or face is not None
        self.n += face or [(0.0, 0.0, 1.0)] * len(pts2)
        for i, p in enumerate(pts2):
            self.v.append((p[0] * U, p[1] * U, z[i] if isinstance(z, list) else z))
            self.c.extend(p[2:6])
            self.uv.append((p[6], p[7]))
        self.f.append(tuple(range(n, n + len(pts2))))
        self.m.append(mat)
        self.p.append(self.part)


def _paint(scene, lf, alpha):
    """Returns (function (x, y) -> r, g, b, a, u, v in linear color, gradient direction or None)."""
    w, h = lf.w, lf.h
    a = seen(scene, lf)
    ua = [1.0, 0.0, 1.0, 0.0]
    if lf.image and lf.image.size[0]:
        ir, r = lf.image.size[0] / lf.image.size[1], w / h     # cover, like Figma's Fill mode
        ua = [r / ir, (1 - r / ir) / 2, 1, 0] if ir > r else [1, 0, ir / r, (1 - ir / r) / 2]

    def uv(x, y):
        return (x / w + .5) * ua[0] + ua[1], (y / h + .5) * ua[2] + ua[3]
    if not lf.grad_on or own_surface(lf):
        base = tone(scene, a) + (a[3] * alpha,)
        return (lambda x, y: base + uv(x, y)), None
    b = tuple(lf.fill2)
    t = math.radians(lf.grad_angle)
    dx, dy = math.sin(t), -math.cos(t)
    half = (abs(dx) * w + abs(dy) * h) / 2 or 1

    def g(x, y):
        k = min(1, max(0, (x * dx + y * dy) / half / 2 + .5))
        c = [p + (q - p) * k for p, q in zip(a, b)]
        return tone(scene, c) + (c[3] * alpha,) + uv(x, y)
    return g, (dx, dy, half)


def own_surface(lf):
    """Does the fill need a material of its own?"""
    return lf.shader is not None or (lf.grad_on and lf.fill_on and lf.image is None and
                                     (lf.kind == 'TEXT' or not grad.plain(lf)))


def surface(scene, o):
    """The layer's shader, or the material that draws its gradient."""
    if o.lf.shader or not own_surface(o.lf):
        return o.lf.shader
    from . import shaders
    return shaders.gradient(scene, o)


def edge(lf, off=0.0):
    """A rectangle's or ellipse's outline moved outwards by off, in its own pixels."""
    w, h = max(.01, lf.w + 2 * off), max(.01, lf.h + 2 * off)
    if lf.kind == 'ELLIPSE':
        p = path.ellipse(w, h)
    else:
        r = (lf.r_tl, lf.r_tr, lf.r_br, lf.r_bl) if lf.radii_on else (lf.radius,) * 4
        r = [min(v, lf.w / 2, lf.h / 2) for v in r]
        p = path.rect(w, h, [max(0, v + off) if v else 0 for v in r])
    return path.move(p, lambda x, y: (x - off, y - off))


def own_path(lf):
    """The outline a layer brings into a combined shape, in its own pixels."""
    if lf.kind != 'VECTOR':
        return edge(lf) if lf.kind != 'TEXT' else []
    d, sx, sy, r = path_now(lf)
    return path.round_corners(path.move(path.parse(d), lambda x, y: (x * sx, y * sy)), r)


def _mix(o, m):
    """Work out a combined shape from its parts, and fit its box to the result."""
    lf = o.lf
    kids = m.get(o, ())
    if not kids:
        lf.op = 'NONE'      # nothing left to combine: what was there stays as an ordinary path
        return
    if lf.lw > 0 and lf.lh > 0 and abs(lf.w - lf.lw) + abs(lf.h - lf.lh) > 1e-3:
        kx, ky = lf.w / lf.lw, lf.h / lf.lh
        for k in kids:
            k.lf.x, k.lf.y, k.lf.w, k.lf.h = k.lf.x * kx, k.lf.y * ky, k.lf.w * kx, k.lf.h * ky
    shapes = []
    for k in kids:
        if is_mix(k):
            _mix(k, m)
        q = k.lf
        if not q.visible:
            continue
        a, cx, cy = -k.rotation_euler.z, q.w / 2, q.h / 2
        c, s = math.cos(a), math.sin(a)
        p = path.move(own_path(q), lambda x, y: (q.x + cx + (x - cx) * c - (y - cy) * s, q.y + cy + (x - cx) * s + (y - cy) * c))
        shapes.append((path.text(p), q.rule if q.kind == 'VECTOR' else 'NONZERO'))
    p = path.parse(combine.text(lf.op, tuple(shapes))) if shapes else []
    if p:
        x0, y0, x1, y1 = path.box(p)
    else:
        x0, y0 = min(k.lf.x for k in kids), min(k.lf.y for k in kids)
        x1, y1 = max(k.lf.x + k.lf.w for k in kids), max(k.lf.y + k.lf.h for k in kids)
    w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
    if abs(x0) + abs(y0) > .002:
        for k in kids:
            k.lf.x -= x0
            k.lf.y -= y0
        p = path.move(p, lambda x, y: (x - x0, y - y0))
    if abs(x0) + abs(y0) + abs(w - lf.w) + abs(h - lf.h) > .002:
        # The result stays put on the canvas while its box changes around it.
        dx, dy = x0 + w / 2 - lf.w / 2, y0 + h / 2 - lf.h / 2
        a = -o.rotation_euler.z
        cx = lf.x + lf.w / 2 + dx * math.cos(a) - dy * math.sin(a)
        cy = lf.y + lf.h / 2 + dx * math.sin(a) + dy * math.cos(a)
        lf.w, lf.h = w, h
        lf.x, lf.y = cx - w / 2, cy - h / 2
    d = path.text(p)
    for k, v in (('path', d), ('pw', lf.w), ('ph', lf.h), ('lw', lf.w), ('lh', lf.h), ('rule', 'NONZERO')):
        if getattr(lf, k) != v:
            setattr(lf, k, v)


def shapes_of(lf):
    """All shapes a layer can turn into, its own first, in its current size and with rounded corners."""
    sx, sy = lf.w / lf.pw, lf.h / lf.ph
    return tuple(path.text(path.round_corners(path.move(path.parse(d), lambda x, y: (x * sx, y * sy)), lf.radius))
                 for d in (lf.path, *morph.poses(lf.poses)))


def path_now(lf):
    """The outline as it is right now: (path text, width factor, height factor, corner radius)."""
    from . import view
    busy = view.state['path']           # while its points are being edited, a layer shows its own shape
    if not lf.poses or abs(lf.morph) < 1e-4 or lf.op != 'NONE' or (busy and busy['o'] == lf.id_data):
        return lf.path, round(lf.w / lf.pw, 6), round(lf.h / lf.ph, 6), lf.radius
    return morph.between(shapes_of(lf), round(lf.morph, 4)), 1.0, 1.0, 0.0


def path_key(lf):
    """What region.shape needs to know about a vector layer."""
    return (*path_now(lf), lf.rule, bool(lf.fill_on or lf.image or lf.shader), lf.stroke_w if lf.stroke_on else 0.0, lf.cap, lf.join,
            lf.stroke_at, dash_of(lf), wide_of(lf), trim_of(lf))


def wide_of(lf):
    """The line's width along the way, or None when it is even."""
    w = lf.wide_a / 100, lf.wide_m / 100, lf.wide_b / 100, lf.wide_at / 100
    return tuple(round(v, 4) for v in w) if lf.kind == 'VECTOR' and lf.wide_on and w[:3] != (1, 1, 1) else None


def trim_of(lf):
    """The part of the line that shows, or None when all of it does."""
    a, b = sorted((lf.trim_a / 100, lf.trim_b / 100))
    return (round(a, 5), round(b, 5)) if lf.kind == 'VECTOR' and (a > 0 or b < 1) else None


def dash_of(lf):
    return (lf.dash, lf.dash_gap) if lf.dash_on and lf.dash_gap > 0 else None


def _vector(scene, lf, alpha, F):
    hw, hh = lf.w / 2, lf.h / 2
    key = path_key(lf)
    fill, line = region.shape(*key)
    put = lambda x, y: (x - hw, hh - y)
    if lf.shadow_on and lf.shadow[3] > 0 and not scene.lf.lit:
        col, peak, z = tone(scene, lf.shadow), lf.shadow[3] * alpha, -STEP * .4
        F.part = 2
        if lf.shadow_blur <= 0:
            for part in (fill, line):
                for t in part[1] if part else ():
                    F.add([(put(*part[0][i])[0] + lf.shadow_x, put(*part[0][i])[1] - lf.shadow_y) + col + (peak, 0, 0)
                           for i in reversed(t)], z, 1)
        else:
            xs, ys, g = region.soft(*key, lf.shadow_blur, lf.w, lf.h)
            for j in range(len(ys) - 1):
                for i in range(len(xs) - 1):
                    a = g[j, i], g[j + 1, i], g[j + 1, i + 1], g[j, i + 1]
                    if max(a) > .003:
                        F.add([(put(x, y)[0] + lf.shadow_x, put(x, y)[1] - lf.shadow_y) + col + (float(k) * peak, 0, 0)
                               for (x, y), k in zip(((xs[i], ys[j]), (xs[i], ys[j + 1]), (xs[i + 1], ys[j + 1]),
                                                     (xs[i + 1], ys[j])), a)], z, 1)
        F.part = 0
    top = lf.depth * U
    if lf.depth > 0:
        return _solid(scene, lf, alpha, F, key)
    if fill and fill[1]:
        g, ramp = _paint(scene, lf, alpha)
        slot = 2 if lf.image or own_surface(lf) else 0
        pts = [put(*q) for q in fill[0]]
        see = min(seen(scene, lf)[3], lf.fill2[3] if lf.grad_on else 1) * alpha
        mat = 2 if slot else 0 if see > .999 else 1
        for t in fill[1]:
            p = [pts[i] for i in reversed(t)]
            if ramp and scene.lf.lit and not own_surface(lf):
                dx, dy, half = ramp
                at = [(x * dx + y * dy + half) / (2 * half) * 24 for x, y in p]
                for k in range(max(0, int(min(at))), min(24, int(max(at)) + 1)):
                    band = geom.cut(p, -dx, -dy, half - 2 * half * k / 24)
                    band = geom.cut(band, dx, dy, -half + 2 * half * (k + 1) / 24) if len(band) > 2 else ()
                    if len(band) > 2:
                        F.add([q[:2] + g(*q[:2]) for q in band], top, mat)
            else:
                F.add([q + g(*q) for q in p], top, mat)
    if line:
        s = color(scene, lf, 'stroke')
        c = tone(scene, s) + (s[3] * alpha, 0, 0)
        F.part = 1
        for t in line[1]:
            F.add([put(*line[0][i]) + c for i in reversed(t)], top + STEP * .35, 0 if c[3] > .999 else 1)
    return F


BEVELS = {      # how far down the surface is at a share of the bevel's width, and which way it faces: (outwards, up)
    'ROUND': (lambda q: 1 - math.sqrt(max(0, 1 - (1 - q) ** 2)), lambda q: (1 - q, math.sqrt(max(0, 1 - (1 - q) ** 2)))),
    'FLAT': (lambda q: 1 - q, lambda q: (.7071, .7071)),
    'HOLLOW': (lambda q: math.sqrt(max(0, 1 - q * q)), lambda q: (q, math.sqrt(max(0, 1 - q * q))))}
LEVELS = {'ROUND': tuple(round(1 - math.cos(math.pi / 2 * i / 7), 4) for i in range(1, 8)),
          'FLAT': (.2, .4, .6, .8, 1.0), 'HOLLOW': tuple(round(math.sin(math.pi / 2 * i / 7), 4) for i in range(1, 8))}


def _solid(scene, lf, alpha, F, key):
    """A raised shape, with its line and its beveled edge in one piece."""
    bev = min(lf.bevel, lf.depth, min(lf.w, lf.h) if lf.fill_on else 1e6) if not F.clips else 0
    body = region.solid(key, round(bev, 3), LEVELS[lf.bevel_form] if bev > 0 else ())
    if body is None:
        return F
    drop, lean = BEVELS[lf.bevel_form]
    top, hw, hh = lf.depth * U, lf.w / 2, lf.h / 2
    pts = [(x - hw, hh - y) for x, y in body['points']]
    share = [min(1.0, d / bev) if bev > 0 else 1.0 for d in body['dist']]
    zs = [top - (drop(q) * bev * U if q < 1 else 0) for q in share]
    g, ramp = _paint(scene, lf, alpha)
    slot = 2 if lf.image or own_surface(lf) else 0
    see = min(seen(scene, lf)[3], lf.fill2[3] if lf.grad_on else 1) * alpha
    ink = color(scene, lf, 'stroke')
    c = tone(scene, ink) + (ink[3] * alpha, 0, 0)
    mats = {False: slot or (0 if see > .999 else 1), True: 0 if c[3] > .999 else 1}
    paint = lambda line, p: c if line else g(*p)
    for t, line, out, flat in zip(body['triangles'], body['line'], body['out'], body['top']):
        t, out = t[::-1], out[::-1]             # Y points the other way here
        p = [pts[i] for i in t]
        mat = mats[line]
        F.part = int(line)
        if flat:
            if ramp and scene.lf.lit and not own_surface(lf) and not line:
                dx, dy, half = ramp             # a mix of colors has to be cut into bands in linear light
                at = [(x * dx + y * dy + half) / (2 * half) * 24 for x, y in p]
                for k in range(max(0, int(min(at))), min(24, int(max(at)) + 1)):
                    band = geom.cut(p, -dx, -dy, half - 2 * half * k / 24)
                    band = geom.cut(band, dx, dy, -half + 2 * half * (k + 1) / 24) if len(band) > 2 else ()
                    if len(band) > 2:
                        F.add([q[:2] + g(*q[:2]) for q in band], top, mat)
            else:
                F.add([q + paint(line, q) for q in p], top, mat)
            continue
        n = []
        for i, (x, y) in zip(t, out):
            s, u = lean(share[i])
            n.append((x * s, -y * s, max(u, 1e-3)))
        F.add([q + paint(line, q) for q in p], [zs[i] for i in t], mat, face=n)
    for i, j, line, m, n in body['rim']:
        a, b = pts[j], pts[i]
        if F.clips and any(len(geom.clip([(*a, 0), (*b, 0), ((a[0] + b[0]) / 2 + .01, (a[1] + b[1]) / 2 + .01, 0)], k) or ()) < 2 for k in F.clips):
            continue
        n, m = (n[0], -n[1], 0.0), (m[0], -m[1], 0.0)
        F.part = int(line)
        F.add([q + paint(line, q) for q in (a, b, b, a)], [0.0, 0.0, zs[i], zs[j]], mats[line], face=[n, m, m, n])
    return F


def _shape(scene, lf, alpha, clips):
    F = _Faces(clips)
    if lf.kind == 'VECTOR':
        return _vector(scene, lf, alpha, F)
    # Lit scenes cast real shadows, so the painted ones step aside.
    if lf.shadow_on and lf.shadow[3] > 0 and not scene.lf.lit:
        col = tone(scene, lf.shadow)
        z = -STEP * .4
        F.part = 2
        peak = lf.shadow[3] * alpha
        if lf.shadow_blur <= 0:
            F.add([(x + lf.shadow_x, y - lf.shadow_y) + col + (peak, 0, 0) for x, y in
                   outline(lf, lf.shadow_spread, True)], z, 1)
        else:
            # Rings from the layer's edge outwards, so a see-through layer doesn't show its own shadow.
            solid_fill = lf.fill_on and not own_surface(lf) and alpha * seen(scene, lf)[3] > .999
            near = -1.0 if solid_fill and min(lf.w, lf.h) > 4 else 0.0
            far = lf.shadow_blur + max(0, lf.shadow_spread) + math.hypot(lf.shadow_x, lf.shadow_y)
            n = 14
            rings = []
            for i in range(n + 1):
                r = []
                for x, y in outline(lf, near + (far - near) * i / n, True):
                    d = geom.distance(x - lf.shadow_x, y + lf.shadow_y, lf.w, lf.h, _corner(lf, x, y))
                    t = min(1, max(-1, (d - lf.shadow_spread) / lf.shadow_blur))
                    r.append((x, y) + col + (peak * geom.shadow_falloff(t), 0, 0))
                rings.append(r)
            for r0, r1 in zip(rings, rings[1:]):
                for i in range(len(r0)):
                    j = (i + 1) % len(r0)
                    if max(r0[i][5], r0[j][5], r1[i][5], r1[j][5]) > 0:
                        F.add([r0[i], r1[i], r1[j], r0[j]], z, 1)
        F.part = 0
    top = lf.depth * U
    if lf.depth > 0 and not clips:
        return _solid(scene, lf, alpha, F, (path.text(edge(lf)), 1.0, 1.0, 0.0, 'NONZERO', bool(lf.fill_on or lf.image or lf.shader),
                                            lf.stroke_w if lf.stroke_on else 0.0, lf.cap, lf.join, lf.stroke_at, dash_of(lf), None, None))
    if lf.fill_on or lf.image or lf.shader:
        g, ramp = _paint(scene, lf, alpha)
        full = [(x, y) for x, y in outline(lf)]
        cropped = bool(clips)
        slot = 2 if lf.image or own_surface(lf) else 0
        solid = (lambda p: slot if slot == 2 or min(q[5] for q in p) > .999 else 1)
        bev = min(lf.bevel, lf.depth, lf.w / 2, lf.h / 2) if lf.depth > 0 and not cropped else 0
        face = outline(lf, -bev) if bev else full
        poly = geom.dedupe(face)
        for c in clips:
            poly = geom.dedupe(geom.clip(poly, c)) if poly else []
        if len(poly) > 2:
            if ramp and scene.lf.lit and not own_surface(lf):
                # In linear light the mix has to be cut into bands to still look like the sRGB one.
                dx, dy, half = ramp
                n = 24
                for i in range(n):
                    lo, hi = -half + 2 * half * i / n, -half + 2 * half * (i + 1) / n
                    band = poly
                    if i:
                        band = geom.cut(band, -dx, -dy, -lo)
                    if i < n - 1 and len(band) > 2:
                        band = geom.cut(band, dx, dy, hi)
                    if len(band) > 2:
                        p = [q[:2] + g(*q[:2]) for q in band]
                        F.add(p, top, solid(p), False)
            else:
                p = [q[:2] + g(*q[:2]) for q in poly]
                F.add(p, top, solid(p), False)
            if lf.depth > 0:
                rings = []
                if bev:
                    for i in range(5):
                        t = math.pi / 2 * i / 4
                        rings.append((outline(lf, -bev * (1 - math.sin(t))), top - bev * U * (1 - math.cos(t))))
                    rings.append((full, 0.0))
                else:
                    rings = [(poly, top), (poly, 0.0)]
                for (r0, z0), (r1, z1) in zip(rings, rings[1:]):
                    for i in range(len(r0)):
                        j = (i + 1) % len(r0)
                        if abs(r1[i][0] - r1[j][0]) + abs(r1[i][1] - r1[j][1]) < 1e-5:
                            continue
                        p = [q[:2] + g(*q[:2]) for q in (r1[i], r1[j], r0[j], r0[i])]
                        F.add(p, [z1, z1, z0, z0], 2 if own_surface(lf) else 0 if solid(p) != 1 else 1)
    if lf.stroke_on and lf.stroke_w > 0:
        s = color(scene, lf, 'stroke')
        c = tone(scene, s) + (s[3] * alpha, 0, 0)
        F.part = 1
        if dash_of(lf):
            off = {'IN': -.5, 'MID': 0, 'OUT': .5}[lf.stroke_at] * lf.stroke_w
            d = region.shape(path.text(edge(lf, off)), 1.0, 1.0, 0.0, 'NONZERO', False, lf.stroke_w, lf.cap, lf.join, 'MID',
                             dash_of(lf))[1]
            for t in d[1] if d else ():
                F.add([(d[0][i][0] - lf.w / 2, lf.h / 2 - d[0][i][1]) + c for i in reversed(t)], top + STEP * .35,
                      0 if c[3] > .999 else 1)
            return F
        a, b = {'IN': (-1, 0), 'MID': (-.5, .5), 'OUT': (0, 1)}[lf.stroke_at]
        r0, r1 = outline(lf, a * lf.stroke_w), outline(lf, b * lf.stroke_w)
        for i in range(len(r0)):
            j = (i + 1) % len(r0)
            F.add([q + c for q in (r0[i], r1[i], r1[j], r0[j])], top + STEP * .35, 0 if c[3] > .999 else 1)
    return F


def _dots(lf):
    """A layer's outline as [(closed, [(x, y)])], for nodes that ask for it."""
    if lf.kind != 'VECTOR':
        return [(True, geom.dedupe(outline(lf)))]
    d, sx, sy, r = path_now(lf)
    p = path.round_corners(path.move(path.parse(d), lambda x, y: (x * sx, y * sy)), r)
    return [(c, geom.dedupe([(x - lf.w / 2, lf.h / 2 - y) for x, y in pts]) if c else [(x - lf.w / 2, lf.h / 2 - y) for x, y in pts])
            for c, pts in path.flatten(p)]


def _fill_mesh(me, F, tell=None):
    """tell: (outlines, size, order, color). Nodes find these on loose points, which are never drawn."""
    me.clear_geometry()
    n = len(F.v)
    dots = [(k + 1, c, x, y) for k, (c, pts) in enumerate(tell[0]) for x, y in pts] if tell else []
    if not n and not dots:
        return
    verts, faces, parts = F.v, F.f, F.p
    if not faces:       # Blender's canvas draws the points of a mesh without any faces, so it gets one that has no size
        verts, faces, parts = verts + [(dots[0][2] * U, dots[0][3] * U, 0.0)] * 3, [(n, n + 1, n + 2)], [2]
        n += 3
    me.from_pydata(verts + [(x * U, y * U, 0.0) for _, _, x, y in dots], [], faces)
    a = me.attributes.new("lf_color", 'FLOAT_COLOR', 'POINT')
    a.data.foreach_set("color", F.c + list(tell[3]) * (len(verts) - len(F.v) + len(dots)) if tell else F.c)
    if tell:
        for name, kind, blank, vals in (("lf_line", 'INT', (0,), [d[0] for d in dots]), ("lf_closed", 'BOOLEAN', (False,), [d[1] for d in dots]),
                                        ("lf_size", 'FLOAT_VECTOR', (0, 0, 0), [v * U for v in tell[1]] * len(dots)),
                                        ("lf_order", 'INT', (0,), [tell[2]] * len(dots))):
            me.attributes.new(name, kind, 'POINT').data.foreach_set("vector" if len(blank) > 1 else "value", list(blank) * n + vals)
        me.attributes.new("lf_part", 'INT', 'FACE').data.foreach_set("value", parts)
    if not F.f:
        me.update()
        return
    uv = me.uv_layers.new(name="UV")
    flat = [c for f in F.f for i in f for c in F.uv[i]]
    uv.data.foreach_set("uv", flat)
    me.polygons.foreach_set("material_index", F.m)
    if F.soft:
        me.polygons.foreach_set("use_smooth", [True] * len(F.f))
        me.normals_split_custom_set_from_vertices(F.n + [(0.0, 0.0, 1.0)] * len(dots))
    me.update()


def _slots(data, mats):
    have = list(data.materials)
    if len(have) == len(mats):
        for i, (a, b) in enumerate(zip(have, mats)):
            if a != b:
                data.materials[i] = b
    else:
        data["lf_sig"] = ""
        data.materials.clear()
        for m in mats:
            data.materials.append(m)


def _own_data(o):
    if o.data.users > 1:
        o.data = o.data.copy()


def _build_shape(scene, o, alpha, clips, mats, outer=None, tell=False, fades=False):
    """outer: when nodes change the shape, the clips to cut the result with instead of the layer itself."""
    lf = o.lf
    clips = [c for c in clips if not geom.inside(c, outline(lf, _reach(lf)) if not lf.shadow_on else
                                                 [(x + lf.shadow_x, y - lf.shadow_y) for x, y in outline(lf, _reach(lf))]
                                                 + outline(lf))]
    keys = ('kind', 'w', 'h', 'radius', 'radii_on', 'r_tl', 'r_tr', 'r_br', 'r_bl', 'fill_on', 'grad_on',
            'grad_angle', 'stroke_on', 'stroke_w', 'stroke_at', 'shadow_on', 'shadow_x', 'shadow_y',
            'shadow_blur', 'shadow_spread', 'depth', 'bevel', 'dash_on', 'dash', 'dash_gap', 'cap', 'join') + (
                ('path', 'pw', 'ph', 'rule', 'wide_on', 'wide_a', 'wide_m', 'wide_b', 'wide_at', 'trim_a', 'trim_b', 'poses', 'morph') if
                lf.kind == 'VECTOR' else ()) + ('bevel_form',)
    im = lf.image
    from . import view
    sig = repr([bool(lf.poses and view.state['path'] and view.state['path']['o'] == o)] + [getattr(lf, k) for k in keys] +
               [[round(v, 4) for v in c] for c in (seen(scene, lf), lf.fill2, color(scene, lf, 'stroke'),
                                                   lf.shadow)] +
               [round(alpha, 4), scene.lf.lit, own_surface(lf), im and (im.name, tuple(im.size)),
                [[(round(x, 2), round(y, 2)) for x, y in c] for c in clips]] + (["told 2", lf.order] if tell else []))
    _own_data(o)
    own = surface(scene, o)
    cut = "" if outer is None else " Cut"
    m = [mats[("Shape Blend" if fades else "Shape") + cut], mats["Shape Blend" + cut]] + (
        [own] if own else [image_material(scene, im, 0 if fades else alpha * lf.fill[3], bool(cut))] if im else [])
    lo, hi = _bounds(outer or ())
    if own:
        _shader_inputs(scene, o, alpha if lf.fill_on else 0, lo, hi)
    elif cut:
        _tell(o, lf_min=lo, lf_max=hi)
    _slots(o.data, m)       # first, because changing slots resets the faces' material index
    if o.data.get("lf_sig") != sig:
        ink = seen(scene, lf) if lf.fill_on else color(scene, lf, 'stroke')
        _fill_mesh(o.data, _shape(scene, lf, alpha, clips),
                   (_dots(lf), (lf.w, lf.h, lf.radius), lf.order, (*tone(scene, ink), ink[3] * alpha)) if tell else None)
        o.data["lf_sig"] = sig


def _bounds(clips):
    """The box that all clips leave, in Blender units."""
    lo, hi = [-BIG, -BIG, 0], [BIG, BIG, 0]
    for poly in clips:
        xs, ys = [q[0] * U for q in poly], [q[1] * U for q in poly]
        lo[0], lo[1] = max(lo[0], min(xs)), max(lo[1], min(ys))
        hi[0], hi[1] = min(hi[0], max(xs)), min(hi[1], max(ys))
    return lo, hi


def _tell(o, **vals):
    for k, v in vals.items():
        if o.get(k) is None or list(o[k]) != list(v):
            o[k] = v
            o.update_tag()


def _shader_inputs(scene, o, alpha, lo, hi):
    """What the "LF Layer" node group reads."""
    lf = o.lf
    c = seen(scene, lf)
    for k, v in (("lf_fill", tuple(c[:3])), ("lf_alpha", alpha), ("lf_size", (lf.w, lf.h, 0.0)),
                 ("lf_min", tuple(lo)), ("lf_max", tuple(hi))) + (_grad_rows(lf) if lf.grad_on else ()):
        old = o.get(k)
        if old is None or (tuple(old) if hasattr(old, "__len__") else old) != v:
            o[k] = v
            o.update_tag()


def _grad_rows(lf):
    """The gradient's place, measured from the layer's middle with Y up."""
    return tuple((k, (a, -b, a * lf.w / 2 + b * lf.h / 2 + c)) for k, (a, b, c) in zip(("lf_gu", "lf_gv"), grad.rows(lf)))


def _reach(lf):
    r = {'IN': 0, 'MID': .5, 'OUT': 1}[lf.stroke_at] * lf.stroke_w if lf.stroke_on else 0
    if lf.kind == 'VECTOR' and lf.stroke_on:
        at = lf.stroke_at if lf.path.count("Z") == lf.path.count("M") else 'MID'
        r = lf.stroke_w * {'IN': 0, 'MID': .5, 'OUT': 1}[at] * (4 if lf.join == 'MITER' else 1.5)      # sharp corners reach far out
        r *= max(1, *wide_of(lf)[:3]) if wide_of(lf) else 1
    if lf.kind == 'VECTOR' and lf.poses and lf.morph:           # the next shape may be larger than the layer's own box
        b = path.box(path.parse(path_now(lf)[0]))
        r += max(0, -b[0], -b[1], b[2] - lf.w, b[3] - lf.h)
    return max(r, lf.shadow_blur + max(0, lf.shadow_spread) + math.hypot(lf.shadow_x, lf.shadow_y)) if lf.shadow_on else r


def _build_text(scene, o, alpha, clips, mats, outer=None, tell=False, fades=False):
    lf, cu = o.lf, o.data
    _own_data(o)
    cu = o.data
    p = typeset.path(lf)
    c = seen(scene, lf)
    a = c[3] * alpha if lf.fill_on else 0
    col = tone(scene, c) + (a,)
    if any(abs(x - y) > 1e-4 for x, y in zip(o.color, col)):
        o.color = col
    lines = typeset.lines_of(lf)
    spans = [] if surface(scene, o) else typeset.tints(lf)
    cols = list(dict.fromkeys(t[2] for t in spans))[:TINTS]
    for i, t in enumerate(cols):
        v = tone(scene, t) + (t[3] * alpha,)
        if o.get(f"lf_tint{i}") is None or tuple(round(x, 4) for x in o[f"lf_tint{i}"]) != tuple(round(x, 4) for x in v):
            o[f"lf_tint{i}"] = v
            o.update_tag()
    # Slots come before the letters, because changing them resets which one a letter uses.
    own = surface(scene, o)
    _slots(cu, [own] if own else [mats["Text"] if a > .999 and not fades else mats["Text Blend"]] + [tint_material(scene, i) for i in range(len(cols))])
    sig = repr(([(s, e, cols.index(t)) for s, e, t in spans if t in cols], lines, p, lf.size, lf.line_height, lf.spacing, lf.align, round(lf.w, 3), round(lf.h, 3), lf.depth,
                lf.bevel, lf.bevel_form, typeset.CUT))
    if cu.get("lf_sig") != sig:
        f = typeset.vfont(p)
        cu.font = cu.font_bold = cu.font_italic = cu.font_bold_italic = f
        cu.body = "\n".join(s for _, s in lines)
        if spans or cu.get("lf_tinted"):
            k = 0
            for start, s in lines:
                for i in range(len(s) + 1):
                    t = next((t for a_, b_, t in spans if a_ <= start + i < b_), None)
                    if k < len(cu.body_format):
                        cu.body_format[k].material_index = cols.index(t) + 1 if t in cols else 0
                    k += 1
            cu["lf_tinted"] = bool(spans)
        k = typeset.unit(p)
        cu.size = lf.size * U * k
        cu.space_line = typeset.line_height(lf) * U / cu.size
        cu.space_character = max(0.0, 1 + 2 * lf.spacing / 100 / k)
        cu.align_x, cu.align_y = lf.align, 'TOP_BASELINE'
        cu.offset_x = {'LEFT': -lf.w / 2, 'CENTER': 0, 'RIGHT': lf.w / 2}[lf.align] * U
        cu.offset_y = (lf.h / 2 - typeset.baseline(lf)) * U
        cu.resolution_u = 4 if lf.size < 40 else 10
        cu.fill_mode = 'BOTH' if lf.depth > 0 else 'FRONT'
        cu.extrude = lf.depth * U / 2
        cu.bevel_depth = min(lf.bevel, lf.depth / 2) * U
        cu.offset = -cu.bevel_depth * .9        # Blender's bevel grows outwards, which would make letters bolder
        cu.bevel_resolution = 0 if lf.bevel_form == 'FLAT' else 3
        cu["lf_sig"] = sig
    lo, hi = _bounds(clips if outer is None else outer)
    _tell(o, lf_min=lo, lf_max=hi)
    if own:
        _shader_inputs(scene, o, a if lf.shader else alpha, lo, hi)


# ---------------------------------------------------------------- layout and refresh

def _node(o, m, scene):
    lf = o.lf
    return layout.Node(
        ref=o, kind=lf.kind, x=lf.x, y=lf.y, w=lf.w, h=lf.h, sx=lf.sx, sy=lf.sy,
        mode=lf.mode if lf.kind == 'FRAME' else 'NONE', gap=lf.gap, wrap=lf.wrap, scroll=lf.scroll, min_w=lf.min_w, max_w=lf.max_w, pad=(lf.pt, lf.pr, lf.pb, lf.pl), main=lf.main,
        cross=lf.cross, cx=lf.cx, cy=lf.cy, lw=lf.lw, lh=lf.lh,
        visible=lf.visible and (not lf.shut or scene.lf.show_shut), floating=lf.floating or lf.stick == 'FIXED',
        measure=(lambda limit: typeset.measure(lf, limit)) if lf.kind == 'TEXT' else None,
        kids=[_node(k, m, scene) for k in m.get(o, ())] if lf.kind == 'FRAME' else [])


def _store(n):
    lf = n.ref.lf
    for k in ('x', 'y', 'w', 'h') if lf.op != 'NONE' else ('x', 'y', 'w', 'h', 'lw', 'lh'):
        v = getattr(n, k)
        if abs(getattr(lf, k) - v) > 1e-4:
            setattr(lf, k, v)
    for k in n.kids:
        _store(k)


def place(o):
    """Where the layer's centre belongs, relative to its parent's centre, in Blender units."""
    lf, p = o.lf, parent_of(o)
    x, y = lf.x + lf.w / 2 + lf.move_x, lf.y + lf.h / 2 + lf.move_y
    if p:
        dx, dy = shift(o)
        x, y = x + dx - p.lf.w / 2, y + dy - p.lf.h / 2
    return x * U, -y * U


def native(o, what):
    """Is the object itself animated the Blender way? Then the layout leaves that alone."""
    ad = o.animation_data
    if ad is None:
        return False
    from . import motion
    return what in motion.names(o)


def _build(scene, o, m, mats, count, base, pbase, alpha, clips, level, shown, part=False, stack=(), free=None):
    """stack: the effects of the layers around this one. free: how many of the clips are outside of the first effect."""
    from . import proc
    first = count[0]
    _raise(scene, o, m, mats, count, base, pbase, alpha, clips, level, shown, part, stack, free)
    if proc.on(o.lf) and not part:
        n, high = proc.number(o.lf), count[0] - first
        count.size[o] = n, high, any(q.lf.depth > 0 or q.lf.lift for q in subtree(o))
        count[0] += math.ceil(max(0, proc.pile(n, high) - high))     # what lies above has to clear all copies


def _raise(scene, o, m, mats, count, base, pbase, alpha, clips, level, shown, part, stack, free):
    from . import proc
    lf = o.lf
    count[0] += 1
    shown = shown and lf.visible and (not lf.shut or scene.lf.show_shut)
    # Only layers with a surface rise. Text and bare groups stay on what is under them.
    rises = lf.kind != 'TEXT' and (lf.kind != 'FRAME' or lf.fill_on or lf.stroke_on or lf.image is not None
                                    or lf.shader is not None)
    z = base + lf.lift * U + (count[0] * STEP) + (scene.lf.pop * U if level and rises else 0)
    # Text extrudes both ways from its middle, so its centre sits half its depth up.
    zo = z + (lf.depth * U / 2 if lf.kind == 'TEXT' else 0)
    x, y = place(o)
    st = state_of(scene, lf)
    if st:
        y -= getattr(lf, st + '_y') * U
    size = max(.0005, lf.zoom / 100) * (getattr(lf, st + '_scale') / 100 if st else 1.0)
    if (size != 1 or o.get("lf_scaled")) and not native(o, 'scale'):
        if abs(o.scale.x - size) > 1e-7:
            o.scale = (size, size, size)
        o["lf_scaled"] = size != 1
    loc = (x, y, zo - pbase)
    if any(abs(a - b) > 1e-6 for a, b in zip(o.location, loc)) and not native(o, 'location'):
        o.location = loc
    for k in ('hide_viewport', 'hide_render'):
        if getattr(o, k) == shown:
            setattr(o, k, not shown)
    alpha *= (getattr(lf, st + '_opacity') if st else lf.opacity) / 100
    if part:            # its parent draws it
        if o.data.get("lf_sig") != "part":
            _own_data(o)
            o.data.clear_geometry()
            o.data["lf_sig"] = "part"
        for q in proc.managed(o):
            o.modifiers.remove(q)
    else:
        stack = proc.enter(o, stack)
        if stack and free is None:
            free = len(clips)
        if shown or count.reading:
            alone = not stack and proc.working(o)
            # Copies are cut off by what is around the effect, so that part is done after the nodes.
            outer = clips[:free] if stack else clips if alone else None
            (_build_text if lf.kind == 'TEXT' else _build_shape)(
                scene, o, alpha, clips[free:] if stack else [] if alone else clips, mats, outer, count.reading,
                any(g.lf.fx != 'NONE' and g.lf.fx_fade < 100 for g, *_ in stack))
            count.todo.append((o, stack))
    kids = m.get(o, ())
    if not kids:
        return
    surface = z - count[0] * STEP + lf.depth * U
    if lf.kind == 'FRAME' and lf.clip:
        clips = clips + [geom.dedupe(outline(lf))]
    for k in stacked(kids):
        kx, ky = place(k)
        r = k.rotation_euler.z
        c, s = math.cos(-r), math.sin(-r)
        g = 1 / max(.0005, k.lf.zoom / 100)
        local = [[(((px - kx / U) * c - (py - ky / U) * s) * g, ((px - kx / U) * s + (py - ky / U) * c) * g) for px, py in poly]
                 for poly in clips]
        _build(scene, k, m, mats, count, surface, zo, alpha, local, level + 1, shown, part or is_mix(o), stack, free)


def arrange(scene, r, m=None):
    """Work out sizes and places of everything in one artboard."""
    m = m or tree(scene)
    mixes = [o for o in walk(m, r) if is_mix(o) and not is_mix(parent_of(o))]
    for o in mixes:
        _mix(o, m)
    n = _node(r, m, scene)
    layout.solve(n)
    _store(n)
    for o in (r, *walk(m, r)):
        if o.lf.scroll != 'NONE' or o.lf.far_x or o.lf.far_y:
            _reach_far(scene, o, m)
    for o in mixes:
        if abs(o.lf.w - o.lf.lw) + abs(o.lf.h - o.lf.lh) > 1e-3 and is_mix(o):
            _mix(o, m)


def refresh_now(scene, o=None):
    """Only work out copies, sizes and places, also in the middle of making a batch of changes."""
    sync_components(scene)
    m = tree(scene)
    for r in ([chain(o)[0]] if o is not None else m.get(None, ())):
        arrange(scene, r, m)


def refresh(scene, only=None, play=False):
    """Lay out and rebuild. only: limit the work to the artboards holding these layers. play: a frame of an animation."""
    global _busy, version
    if _busy:
        return
    _busy += 1
    if not play:
        version += 1
    try:
        m = tree(scene) if play else None
        if play:        # copies only need attention when what moves is copied somewhere
            used = {o.lf.component for o in walk(m) if o.lf.component is not None}
            local = not any(o.lf.src is not None or any(p in used for p in chain(o)) for o in only)
        if not play or not local:
            sync_components(scene)
            m = tree(scene)
        for kids in m.values():
            for i, k in enumerate(kids):
                if k.lf.order != i:
                    k.lf.order = i
        roots = m.get(None, ())
        from . import proc, shaders
        reads = proc.wanted(m)
        if reads and not scene.get("lf_reads"):         # from now on every layer tells its outline
            scene["lf_reads"], play, only = True, False, None
        if play and local:
            keep = {chain(o)[0] for o in only}
            roots = [r for r in roots if r in keep]
        elif only is not None and not any(o.lf.is_component or o.lf.component for o in walk(m)):
            keep = {chain(o)[0] for o in only if is_layer(o)}
            roots = [r for r in roots if r in keep]
        color_management(scene)
        shaders.set_lit(scene.lf.lit)
        mats = materials(scene)
        todo = []
        for r in roots:
            arrange(scene, r, m)
            todo.append(proc.Pass(reads))
            _build(scene, r, m, mats, todo[-1], 0.0, 0.0, 1.0, [], 0, scene.lf.staged in (None, r))
        for p in todo:          # copies may follow a layer that is built later
            proc.finish(scene, p)
        a = bpy.context.view_layer.objects.active if bpy.context.view_layer else None
        if is_layer(a) and a.name in scene.objects and not play:
            sync_index(scene, a)
    finally:
        _busy -= 1


def _root(o):
    """The outermost instance a layer is part of."""
    while o.lf.src is not None and parent_of(o) is not None:
        o = parent_of(o)
    return o


def on_prop(o, name):
    if _busy or not is_layer(o):
        return
    lf = o.lf
    with quiet():
        # Typing a size turns off Hug or Fill on that axis, as in Figma.
        if name == 'w' and lf.sx != 'FIXED':
            lf.sx = 'FIXED'
            _override(o, 'sx')
        if name == 'h' and lf.sy != 'FIXED':
            lf.sy = 'FIXED'
            _override(o, 'sy')
        if name == 'fill' and lf.fill_token:
            lf.fill_token = ""
            _override(o, 'fill_token')
        if name == 'stroke' and lf.stroke_token:
            lf.stroke_token = ""
            _override(o, 'stroke_token')
        if name in {'grad_type', 'grad_angle'} and lf.grad_free:
            lf.grad_free = False
            _override(o, 'grad_free')
        if name == 'image' and lf.image:
            lf.grad_on = False
        if name == 'cols_on' and lf.cols_on and not o.get("lf_cols"):       # a first guess that suits the frame's width
            o["lf_cols"] = True
            lf.cols, lf.cols_gap, lf.cols_edge = (4, 16, 20) if lf.w < 600 else (8, 20, 32) if lf.w < 1000 else \
                (12, 24, max(48, round((lf.w - 1240) / 2)))
        if name == 'mode' and lf.mode != 'NONE':
            _guess_order(o)
        if name == 'scroll':
            _start_scrolling(o)
        if name in {'roll_x', 'roll_y'}:
            i = name == 'roll_y'
            v = max(0.0, min(getattr(lf, name), (lf.far_x, lf.far_y)[i]))
            if abs(getattr(lf, name) - v) > 1e-4:
                setattr(lf, name, v)
        if name == 'stick' and lf.stick == 'FIXED' and parent_of(o):
            p = parent_of(o).lf         # hold on to the nearest edge, so a bar at the bottom stays at the bottom
            for k, a, s, whole in (('cx', lf.x, lf.w, p.w), ('cy', lf.y, lf.h, p.h)):
                if getattr(lf, k) == 'START' and s < whole:
                    b = whole - a - s
                    setattr(lf, k, 'STRETCH' if k == 'cx' and s > whole * .7 and abs(a - b) < 1 else 'END' if b < a - 1 else 'START')
                    _override(o, k)
                elif getattr(lf, k) == 'START' and k == 'cx':
                    lf.cx = 'STRETCH'
                    _override(o, k)
        if name == 'text' and lf.tints:
            from . import typeset
            old = o.get("lf_was") or (lf.src.lf.text if lf.src else lf.text)
            lf.tints = typeset.write_tints(typeset.moved(typeset.tints_of(lf.tints), old, lf.text))
            _override(o, 'tints')
        if name in {'text', 'tints'}:
            o["lf_was"] = lf.text
        _override(o, name)
        # One property can drive several layers of an instance.
        tag = {'visible': 'tag_visible', 'text': 'tag_text'}.get(name)
        named = getattr(lf.src.lf, tag) if tag and lf.src else ""
        if named:
            for q in subtree(_root(o)):
                if q != o and q.lf.src and getattr(q.lf.src.lf, tag) == named:
                    setattr(q.lf, name, getattr(lf, name))
                    _override(q, name)
    from . import motion
    if name == 'repeat':
        motion.repeat(o)
    motion.record(o, [name])
    refresh(scene_of(o), [o])


def _start_scrolling(o):
    """Content can only scroll in a frame that has a size of its own and hides the rest."""
    lf, p = o.lf, parent_of(o)
    if lf.scroll == 'NONE':
        lf.roll_x = lf.roll_y = 0
        return
    was = {k: getattr(lf, k) for k in ('clip', 'sx', 'sy', 'w', 'h', 'wrap')}
    lf.clip = True
    if lf.scroll != 'Y':
        lf.wrap = False         # a row that wraps never gets too wide
    for ax, size, at, end in (('X', 'w', 'x', 'pr'), ('Y', 'h', 'y', 'pb')):
        if lf.scroll not in {ax, 'BOTH'}:
            continue
        s = 's' + ax.lower()
        if getattr(lf, s) == 'HUG':
            setattr(lf, s, 'FIXED')
        if p and getattr(lf, s) == 'FIXED':     # a list that runs off the bottom of its page stops there
            room = getattr(p.lf, size) - getattr(lf, at) - (getattr(p.lf, end) if p.lf.mode != 'NONE' else 0)
            if 40 < room < getattr(lf, size):
                setattr(lf, size, room)
    for k, v in was.items():
        if getattr(lf, k) != v:
            _override(o, k)


def _override(o, name):
    if o.lf.src or o.lf.component:
        s = set(filter(None, o.lf.overrides.split(",")))
        if name not in s:
            o.lf.overrides = ",".join(sorted(s | {name}))


def _guess_order(o):
    """Turning on auto layout keeps the visual order of the layers."""
    ax = 'x' if o.lf.mode == 'ROW' else 'y'
    for i, k in enumerate(sorted((c for c in o.children if is_layer(c)), key=lambda c: getattr(c.lf, ax))):
        k.lf.order = i


# ---------------------------------------------------------------- creating, copying, deleting

NAMES = {'FRAME': "Frame", 'RECT': "Rectangle", 'ELLIPSE': "Ellipse", 'TEXT': "Text", 'VECTOR': "Path"}


def new_layer(scene, kind, parent=None, name=None, **props):
    global _made
    name = name or NAMES[kind]
    data = bpy.data.curves.new(name, 'FONT') if kind == 'TEXT' else bpy.data.meshes.new(name)
    o = bpy.data.objects.new(name, data)
    if parent is not None and borrowed(parent):
        parent.users_collection[0].objects.link(o)
        o.hide_viewport = o.hide_render = True
    else:
        scene.collection.objects.link(o)
    with quiet():
        lf = o.lf
        lf.kind = kind
        lf.label = name
        _made += 1
        lf.order = 100000 + _made       # on top of the others, in the order they were made
        if kind == 'FRAME':
            lf.fill = (1, 1, 1, 1)
        if kind == 'TEXT':
            lf.fill = (.07, .07, .09, 1)
            lf.sx = lf.sy = 'HUG'
        for k, v in props.items():
            setattr(lf, k, v)
        if parent:
            o.parent = parent
    return o


def subtree(o, parts=True):
    """A layer and everything in it. parts: also what combined shapes are made of."""
    out = [o]
    for c in o.children if parts or not is_mix(o) else ():
        if is_layer(c):
            out += subtree(c, parts)
    return out


def remove(objs):
    seen = []
    for o in objs:
        for s in subtree(o):
            if s not in seen:
                seen.append(s)
    for o in reversed(seen):
        d = o.data
        bpy.data.objects.remove(o)
        if d and d.users == 0:
            (bpy.data.curves if isinstance(d, bpy.types.Curve) else bpy.data.meshes).remove(d)


def copy_props(a, b, skip=()):
    for k in STYLE:
        if k in skip:
            continue
        v, old = getattr(a, k), getattr(b, k)
        if k in VECTORS:
            if tuple(v) != tuple(old):
                setattr(b, k, tuple(v))
        elif v != old:
            setattr(b, k, v)


def duplicate(scene, o, parent=None, whole=False, pairs=None, top=True):
    """Copy a layer and everything in it. Copying a main component gives an instance, unless whole."""
    pairs = {} if pairs is None else pairs
    parent = parent if parent is not None else parent_of(o)
    if o.lf.is_component and not whole:
        n = instance(scene, o, parent)
        with quiet():
            n.lf.x, n.lf.y = o.lf.x, o.lf.y
        return n
    n = o.copy()
    n.data = o.data.copy()
    from . import motion, proc
    motion.own(n)
    scene.collection.objects.link(n)
    n.parent = parent
    with quiet():
        n.lf.order = o.lf.order
        n.lf.uid = ""
        for c in sorted((c for c in o.children if is_layer(c)), key=lambda c: c.lf.order):
            duplicate(scene, c, n, False, pairs, False)
        pairs[o] = n
        if top:         # what refers to something inside now refers to its copy
            for q in pairs.values():
                if q.lf.fx_path in pairs:
                    q.lf.fx_path = pairs[q.lf.fx_path]
                for md in q.modifiers:
                    if md.type == 'NODES' and md.node_group:
                        for k in proc.ids(md.node_group).values():
                            v = proc.read(md, k)
                            if isinstance(v, bpy.types.Object) and v in pairs:
                                proc.write(md, k, pairs[v])
    return n


def reparent(o, parent, index=None):
    """Move a layer to another frame without moving it on the canvas."""
    with quiet():
        x, y = abs_xy(o)
        px, py = origin(parent, o)
        o.parent = parent
        o.matrix_parent_inverse.identity()
        o.lf.x, o.lf.y = x - px, y - py
        o.lf.order = 100000 if index is None else index


# ---------------------------------------------------------------- components

def instance(scene, master, parent=None):
    with quiet():
        p = parent_of(master)
        o = new_layer(scene, 'FRAME', parent, title(p if p and p.lf.is_set else master))
        o.lf.component = master
        o.lf.x, o.lf.y = master.lf.x + master.lf.w + 40, master.lf.y
    return o


def component_of(o):
    """The component an instance shows. Inside another instance that comes from there, unless it was swapped."""
    while o is not None:
        if o.lf.component is not None:
            return o.lf.component
        o = o.lf.src
    return None


def _sync(scene, a, b, m, root):
    ov = set(filter(None, b.lf.overrides.split(",")))
    own = b.lf.component if not root else None
    if own is not None and (own.lf.kind == 'NONE' or own.name not in scene.objects or own in chain(b)):
        with quiet():
            b.lf.component = own = None
            b.lf.overrides = ",".join(sorted(ov - {'component'}))
    if own is not None:
        # A swapped part looks like its own component, but stays where the outer one puts it.
        held = (PLACE | {'visible'} | set(filter(None, a.lf.overrides.split(",")))) - {'component'}
        copy_props(own.lf, b.lf, ov | held)
        copy_props(a.lf, b.lf, set(STYLE) - held | ov)
    else:
        copy_props(a.lf, b.lf, ov | (PLACE if root else set()))
    if tuple(a.rotation_euler) != tuple(b.rotation_euler) and not root:
        b.rotation_euler = a.rotation_euler
    a = own or a
    # The children's positions come from the main component, so constraints start from its size.
    if b.lf.lw != a.lf.lw or b.lf.lh != a.lf.lh:
        b.lf.lw, b.lf.lh = a.lf.lw, a.lf.lh
    have, now = {}, []
    for c in m.get(b, ()):
        have.setdefault(c.lf.src, []).append(c)
    for i, k in enumerate(m.get(a, ())):
        mine = have.get(k)
        if mine:
            c = mine.pop(0)
        else:
            c = new_layer(scene, k.lf.kind, b, title(k))
            c.lf.src = k
            c.lf.lw, c.lf.lh = 0, 0
        if c.lf.order != i:
            c.lf.order = i
        if c.lf.label != k.lf.label:
            c.lf.label = k.lf.label
        now.append(c)
        _sync(scene, k, c, m, False)
        _sync_nodes(k, c)
    for rest in have.values():
        remove(rest)
    if now:
        m[b] = now
    else:
        m.pop(b, None)


def _sync_nodes(a, b):
    """Modifiers added to the main component by hand, such as a node setup, work on its copies too."""
    if not a.modifiers and not b.modifiers:
        return
    from . import proc
    top = _root(b)

    def swap(x):
        if not is_layer(x):
            return x
        for q in subtree(top):
            s = q
            while s is not None:
                if s == x:
                    return q
                s = s.lf.src
        return x
    proc.follow(a, b, swap)


def sync_components(scene, also=()):
    """Bring every instance up to date, inner components before the ones that use them. also: hidden library copies to
    include even if nothing on the canvas uses them."""
    m = tree(scene)
    done = set()

    def valid(o):
        a = o.lf.component
        return a is not None and a.lf.kind != 'NONE' and a.name in scene.objects and a not in chain(o)

    def follow(o, path):
        for q in [o] + [q for q in walk(m, o) if q.lf.component is not None and q.lf.src is not None]:
            if valid(q):
                ready(q.lf.component, path)
        if valid(o):
            _sync(scene, o.lf.component, o, m, True)
            _sync_nodes(o.lf.component, o)
        else:
            o.lf.component = None

    def ready(c, path):
        if c in done or c in path:
            return
        for o in [o for o in walk(m, c) if o != c and o.lf.component is not None and o.lf.src is None]:
            follow(o, path + (c,))
        done.add(c)
    everyone = list(walk(m))
    for o in [o for o in everyone if o.lf.is_component]:
        ready(o, ())
    for o in also:
        ready(o, ())
    for o in everyone:
        try:
            if o.lf.component is not None and o.lf.src is None and not any(p.lf.is_component for p in chain(o)):
                follow(o, ())
        except ReferenceError:      # replaced while another instance was brought up to date
            pass


def detach(o):
    """Turn an instance into ordinary layers. Instances inside it stay instances."""
    def go(s):
        lf = s.lf
        k, own = lf.src, lf.component
        kids = [c for c in s.children if is_layer(c)]
        lf.src = k.lf.src if k and s != o else None
        lf.component = None if s == o else own or (k.lf.component if k else None)
        if lf.src is None and lf.component is None:
            lf.overrides = ""
        elif k:         # it now follows its component directly, so changes made in between become its own
            lf.overrides = ",".join(sorted(set(filter(None, (lf.overrides + "," + k.lf.overrides).split(","))) - {'component'}))
        if s == o or own is None:       # what is inside a swapped part follows that part already
            for c in kids:
                go(c)
    with quiet():
        go(o)
        o.lf.bp = False
        if "lf_kept" in o:
            del o["lf_kept"]


# ---------------------------------------------------------------- selection

def select(ctx, objs, add=False):
    vl = ctx.view_layer
    if not add:
        for o in list(ctx.selected_objects):
            o.select_set(False)
    last = None
    for o in objs:
        if o.name in vl.objects and not o.hide_viewport:
            o.select_set(True)
            last = o
    if last or not add:
        vl.objects.active = last
    sync_index(ctx.scene, last)


def sync_index(scene, o):
    global _busy
    i = bpy.data.objects.find(o.name) if o else -1
    if scene.lf.layer_index != i:
        _busy += 1
        scene.lf.layer_index = i
        _busy -= 1


def pick_from_list(ctx, i):
    if _busy or not 0 <= i < len(bpy.data.objects):
        return
    o = bpy.data.objects[i]
    if is_layer(o) and o.name in ctx.view_layer.objects:
        select(ctx, [o])


def selected(ctx):
    """Selected layers, without the ones whose parent is selected too. Back to front."""
    s = [o for o in ctx.selected_objects if is_layer(o)]
    keep = set(s)
    return [o for o in walk(tree(ctx.scene)) if o in keep and not any(p in keep for p in chain(o)[:-1])]


# ---------------------------------------------------------------- following Blender's own tools

@bpy.app.handlers.persistent
def _on_depsgraph(scene, dg):
    if _busy or not scene.lf.enabled or scene.lf.show_state != 'NONE':
        return
    hit = False
    for u in dg.updates:
        if isinstance(u.id, bpy.types.Action) and not bpy.app.timers.is_registered(_rekey):
            bpy.app.timers.register(_rekey, first_interval=.03)
        if u.is_updated_transform and isinstance(u.id, bpy.types.Object) and u.id.lf.kind != 'NONE':
            _pending.add(u.id.name)
            hit = True
    from . import motion
    if not bpy.app.timers.is_registered(_rekey) and motion.driven(scene, dg):
        bpy.app.timers.register(_rekey, first_interval=.01)
    if hit and not bpy.app.timers.is_registered(_follow):
        bpy.app.timers.register(_follow, first_interval=.1)


def _rekey():
    """Keyframes were changed in the timeline or the graph editor, so show what they say now."""
    global version
    scene = bpy.context.scene
    if scene and scene.lf.enabled:
        from . import motion
        motion.play(scene, bpy.context.evaluated_depsgraph_get())
        version += 1
    return None


def _follow():
    """G and other native moves change the object; copy that back into X and Y."""
    scene = bpy.context.scene
    names = list(_pending)
    _pending.clear()
    moved = []
    for n in names:
        o = scene.objects.get(n)
        if not is_layer(o) or native(o, 'location'):
            continue
        x, y = place(o)
        dx, dy = (o.location.x - x) / U, (y - o.location.y) / U
        if abs(dx) > .01 or abs(dy) > .01:
            with quiet():
                o.lf.x += dx
                o.lf.y += dy
            moved.append(o)
    if moved:
        refresh(scene, moved)
    return None


def register():
    bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph)


def unregister():
    if _on_depsgraph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph)
    if bpy.app.timers.is_registered(_rekey):
        bpy.app.timers.unregister(_rekey)
    if bpy.app.timers.is_registered(_follow):
        bpy.app.timers.unregister(_follow)
