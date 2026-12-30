"""PNG through Blender's renderer; SVG and HTML written directly from the layer settings."""
import base64
import html
import math
import mimetypes
import os
import re
import bpy
from bpy.props import EnumProperty, StringProperty
from . import engine, grad, path, proc, region, typeset
from .geom import to_linear as geom_linear

U = engine.U
FONT = "Inter, system-ui, sans-serif"


def n(v):
    return f"{round(v, 2):g}"


def css(c, k=1.0):
    r, g, b = (round(v * 255) for v in c[:3])
    a = c[3] * k
    return f"#{r:02X}{g:02X}{b:02X}" if a >= .999 else f"rgba({r}, {g}, {b}, {round(a, 3):g})"


def _family(lf):
    if lf.font_file:
        return "'" + os.path.splitext(os.path.basename(lf.font_file))[0].replace("'", "") + "', " + FONT
    return FONT


def _data_uri(im):
    if im.packed_file:
        raw = bytes(im.packed_file.data)
    else:
        p = bpy.path.abspath(im.filepath)
        if not os.path.isfile(p):
            return ""
        with open(p, "rb") as f:
            raw = f.read()
    mime = mimetypes.guess_type(im.filepath or im.name)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


def _radii(lf):
    return (lf.r_tl, lf.r_tr, lf.r_br, lf.r_bl) if lf.radii_on else (lf.radius,) * 4


# ---------------------------------------------------------------- CSS and HTML

def _glass(lf):
    """Blur radius and tint for frosted glass, which CSS can do live."""
    if not lf.shader or lf.shader.get("lf_preset") != 'GLASS':
        return None
    from . import shaders
    v = {s.name: s.default_value for s in shaders.controls(lf.shader)}
    tint = tuple(c * 12.92 if c <= .0031308 else 1.055 * c ** (1 / 2.4) - .055 for c in v["Tint"][:3])
    return v["Blur"] * 10, tint + (v["Tint amount"],)


GRADS = ('grad_on', 'fill2', 'grad_type', 'grad_angle', 'grad_a', 'grad_b', 'grad_mid', 'grad_free', 'grad_pts')


def pictured(lf, svg=False):
    """Fills that code can't describe, so they are exported as a picture. svg: SVG has fewer gradients than CSS."""
    if lf.shader:
        return not _glass(lf)
    if not (lf.grad_on and lf.fill_on) or lf.image:
        return False
    return grad.svg(lf, "g") is None if svg or lf.kind == 'VECTOR' else backdrop(lf) is None


def backdrop(lf, first=None, paint=None):
    """A gradient as a CSS background, or None."""
    return grad.css(lf, first, paint) or grad.as_picture(lf, first)


def dash_attrs(lf):
    a = {}
    if engine.dash_of(lf):
        a['stroke-dasharray'] = f"{n(lf.dash)} {n(lf.dash_gap)}"
        if lf.cap != 'BUTT':
            a['stroke-linecap'] = lf.cap.lower()
    return a


def dashed(lf):
    """A dashed outline CSS can't draw itself, on something that isn't a path."""
    return lf.kind in {'RECT', 'ELLIPSE', 'FRAME'} and lf.stroke_on and lf.stroke_w > 0 and engine.dash_of(lf) is not None


def dash_box(lf, paint):
    """An <svg> that lays dashes around its parent, whatever size the parent gets."""
    w = lf.stroke_w
    off = {'IN': .5, 'MID': 0, 'OUT': -.5}[lf.stroke_at] * w
    a = " ".join(f'{k}="{v}"' for k, v in dash_attrs(lf).items())
    look = f'fill="none" stroke-width="{n(w)}" {a} style="stroke:{paint}'
    r = _radii(lf)
    style = "position:absolute;inset:0;width:100%;height:100%;overflow:visible;pointer-events:none"
    less = f" - {n(2 * off)}px" if off >= 0 else f" + {n(-2 * off)}px"
    half = f" - {n(off)}px" if off >= 0 else f" + {n(-off)}px"
    size = lambda *q: "".join(f";{k}:calc({v}{by})" if off else f";{k}:{v}" for k, v, by in q)
    box = ""
    if lf.kind == 'ELLIPSE':
        body = f'<ellipse cx="50%" cy="50%" {look}{size(("rx", "50%", half), ("ry", "50%", half))}"/>'
    elif len(set(r)) == 1:
        k = max(0, min(r[0], lf.w / 2, lf.h / 2) - off) if r[0] else 0
        at = f' x="{n(off)}" y="{n(off)}"' if off else ""
        round_ = f' rx="{n(k)}"' if k else ""
        body = f'<rect{at}{round_} {look}{size(("width", "100%", less), ("height", "100%", less))}"/>'
    else:
        body = f'<path d="{path.text(engine.edge(lf, -off))}" vector-effect="non-scaling-stroke" {look}"/>'
        box = f' viewBox="0 0 {n(lf.w)} {n(lf.h)}" preserveAspectRatio="none"'
    return f'<svg aria-hidden="true"{box} style="{style}">{body}</svg>'


def bake(scene, root, engine_id=None, one=False):
    """Pictures of the shader fills under root, as {layer name: data URI}. Browsers can't run Blender's shaders."""
    import tempfile
    out = {}
    with tempfile.TemporaryDirectory() as d:
        for i, o in enumerate([root] if one else engine.subtree(root, False)):
            lf = o.lf
            if (one or not o.hide_render) and pictured(lf, True) and not any(proc.flat(p) == 'ALL' for p in engine.chain(o)) and not proc.flat(o):
                p = os.path.join(d, f"{i}.png")
                tmp = None
                # A plain rectangle: letters are cut out of it, and the web rounds its own corners.
                if lf.kind == 'TEXT' or one:
                    tmp = engine.new_layer(scene, 'RECT', None, "lf_bake", w=lf.w, h=lf.h, shader=lf.shader,
                                           fill=engine.color(scene, lf, 'fill'),
                                           **({} if lf.shader else {k: getattr(lf, k) for k in GRADS}))
                    engine.refresh(scene)
                    bpy.context.view_layer.update()
                try:
                    solid = one and engine.color(scene, lf, 'fill')[3] > .999
                    render_png(scene, tmp or o, p, min(2, BAKE_WIDTH / lf.w) if one else 2, engine_id, alone=True, jpeg=solid)
                finally:
                    if tmp:
                        engine.remove([tmp])
                with open(p, "rb") as f:
                    out[o.name] = f"data:image/{'jpeg' if solid else 'png'};base64," + base64.b64encode(f.read()).decode()
    return out


BAKE_WIDTH = 2200
_baked = {}


def bake_one(scene, o, engine_id=None):
    """A picture of one layer's shader, kept until the shader, size or fill changes."""
    from . import shaders
    lf, mat = o.lf, o.lf.shader
    vals = [(q.name, tuple(q.default_value) if hasattr(q.default_value, "__len__") else q.default_value)
            for q in shaders.controls(mat)] if mat else [tuple(getattr(lf, k)) if k in engine.VECTORS else getattr(lf, k) for k in GRADS]
    # Shaders made by hand have no list of settings to compare, so watch every value in the material.
    if not vals and mat.node_tree:
        vals = [(nd.name, q.name, repr(getattr(q, "default_value", None))) for nd in mat.node_tree.nodes for q in nd.inputs]
    key = repr((mat and mat.name, vals, round(lf.w), round(lf.h), engine.color(scene, lf, 'fill'), export_shape(lf),
                scene.frame_current))
    if key not in _baked:
        if len(_baked) > 60:
            _baked.clear()
        got = bake(scene, o, engine_id, one=True)
        _baked[key] = got.get(o.name, "")
    return _baked[key]


_flats = {}


def flat(scene, o, engine_id=None):
    """A picture of a layer that nodes have changed: (data URI, x, y, width, height) in the layer's own pixels, or None.
    It can be larger than the layer, because copies lie around it."""
    import tempfile
    import numpy as np
    whole = proc.flat(o) == 'ALL'
    up = engine.chain(o)
    every = [q for q in (engine.subtree(o, False) if whole else [o]) if not q.hide_render]
    # On a page, the browser fades, turns and cuts off the picture, so none of that belongs in it.
    keep = [(p.lf, k, getattr(p.lf, k)) for p in up for k in ('opacity', 'clip', 'zoom', 'move_x', 'move_y') if p == o or k in {'opacity', 'clip'}]
    v = engine.version
    try:
        with engine.quiet():
            for lf, k, _ in keep:
                if not (lf == o.lf and k == 'clip' and whole):
                    setattr(lf, k, {'opacity': 100, 'zoom': 100, 'clip': False}.get(k, 0))
        engine.refresh(scene)
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        back, lo, hi, key = o.matrix_world.inverted(), [1e9, 1e9], [-1e9, -1e9], [scene.frame_current, scene.lf.lit, engine_id]
        for q in every:
            e = q.evaluated_get(dg)
            me = e.to_mesh()
            used = np.empty(len(me.loops), np.int32)
            me.loops.foreach_get("vertex_index", used)
            co = np.empty(len(me.vertices) * 3, np.float32)
            me.vertices.foreach_get("co", co)
            mat = np.array(back @ q.matrix_world)
            co = co.reshape(-1, 3)[np.unique(used)] @ mat[:3, :3].T + mat[:3, 3]
            c = me.attributes.get("lf_color")
            ink = np.empty(len(me.vertices) * 4, np.float32) if c else None
            if c:
                c.data.foreach_get("color", ink)
            key += [co.round(5).tobytes(), ink.round(4).tobytes() if c else b"", repr([getattr(q.lf, k) if k not in engine.VECTORS else
                                                                                      tuple(getattr(q.lf, k)) for k in engine.STYLE])]
            if q.lf.shader:
                key.append(repr([(nd.name, s.name, _plain(s)) for nd in q.lf.shader.node_tree.nodes for s in nd.inputs]))
            if len(co):
                lo = [min(lo[i], float(co[:, i].min())) for i in (0, 1)]
                hi = [max(hi[i], float(co[:, i].max())) for i in (0, 1)]
            e.to_mesh_clear()
        if hi[0] < lo[0]:
            return None
        w, h = o.lf.w, o.lf.h
        x0, x1 = lo[0] / U + w / 2 - 2, hi[0] / U + w / 2 + 2
        y0, y1 = h / 2 - hi[1] / U - 2, h / 2 - lo[1] / U + 2
        if all(abs(p.rotation_euler.z) < 1e-4 and p.lf.zoom == 100 and p.lf.scroll == 'NONE' for p in up):        # nobody sees what lies beyond the page
            ox, oy = engine.abs_xy(o)
            px, py = engine.abs_xy(up[0])
            x0, y0 = max(x0, px - ox), max(y0, py - oy)
            x1, y1 = min(x1, px - ox + up[0].lf.w), min(y1, py - oy + up[0].lf.h)
        x0, y0, x1, y1 = math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1)
        if x1 <= x0 or y1 <= y0:
            return None
        import hashlib
        k = hashlib.sha1(repr((key, x0, y0, x1, y1)).encode()).hexdigest()
        if k not in _flats:
            if len(_flats) > 60:
                _flats.clear()
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "flat.png")
                render_png(scene, o, p, min(2, 4096 / max(x1 - x0, y1 - y0)), engine_id, box=(x0, y0, x1 - x0, y1 - y0), only=every)
                with open(p, "rb") as f:
                    _flats[k] = "data:image/png;base64," + base64.b64encode(f.read()).decode()
        return _flats[k], x0, y0, x1 - x0, y1 - y0
    finally:
        with engine.quiet():
            for lf, k, val in keep:
                setattr(lf, k, val)
        engine.refresh(scene)
        engine.version = v


def _plain(s):
    d = getattr(s, "default_value", None)
    return tuple(d) if hasattr(d, "__len__") and not isinstance(d, str) else repr(d)


def words_in(o):
    """What a picture of this layer says, for screen readers."""
    return o.lf.alt or " ".join(q.lf.text for q in engine.subtree(o, False) if q.lf.kind == 'TEXT' and q.lf.visible).replace("\n", " ").strip()


def flat_img(o, got, src=None, alt=None):
    """The picture as an <img> that grows with the layer around it."""
    uri, x, y, w, h = got
    lf = o.lf
    p = lambda v, whole: n(v / whole * 100) + "%"
    return (f'<img src="{src or uri}" alt="{html.escape(words_in(o) if alt is None else alt, True)}" style="position:absolute;z-index:-1;left:{p(x, lf.w)};'
            f'top:{p(y, lf.h)};width:{p(w, lf.w)};height:{p(h, lf.h)};max-width:none;pointer-events:none">')


LOOKS = ('background', 'backdrop-filter', 'object-fit', 'box-shadow', 'fill', 'fill-rule', 'stroke', 'filter', 'color', 'background-clip',
         '-webkit-background-clip', 'overflow', 'outline', 'outline-offset', 'border-radius')


def flat_rules(r, o):
    """Leave only a layer's place and size, because its look comes from a picture."""
    for k in [k for k in r if k in LOOKS or k.startswith(('stroke-', 'font', 'letter-', 'line-', 'text-'))]:
        del r[k]
    r.setdefault('position', 'relative')
    r['isolation'] = 'isolate'
    if proc.flat(o) == 'ALL' or o.lf.kind in {'TEXT', 'VECTOR'}:
        r['display'] = 'block' if r.get('display') != 'none' else 'none'
        if r.get('flex') != '1 1 0':
            r['width'] = n(o.lf.w) + "px"
        r['height'] = n(o.lf.h) + "px"
        for k in ('padding', 'gap', 'flex-direction', 'flex-wrap', 'align-items', 'justify-content'):
            r.pop(k, None)


def export_shape(lf):
    return lf.kind == 'TEXT', _radii(lf)


def vector_rules(r, lf, fill, stroke, drawing=False, both=False):
    """The CSS for an <svg> that holds a vector layer. Its path inherits these."""
    r['fill'] = fill if lf.fill_on else 'none'
    if lf.rule == 'EVENODD':
        r['fill-rule'] = 'evenodd'
    if lf.stroke_on and lf.stroke_w:
        r['stroke'] = stroke
        r.update((k, v + ("px" if k == 'stroke-width' else "")) for k, v in line_attrs(lf, outline(lf)[1]).items())
        if drawing:
            r.update(trim_attrs(lf, both))
    if lf.shadow_on:
        r['filter'] = f"drop-shadow({n(lf.shadow_x)}px {n(lf.shadow_y)}px {n(lf.shadow_blur / 2)}px {css(lf.shadow)})"


def svg_tag(lf, body, attrs=""):
    return f'<svg{attrs} viewBox="0 0 {n(lf.w)} {n(lf.h)}" preserveAspectRatio="none">{body}</svg>'


def shifted(r, lf):
    """Move and scale, which CSS keeps apart from the layout just like we do."""
    if lf.move_x or lf.move_y:
        r['translate'] = f"{n(lf.move_x)}px {n(lf.move_y)}px"
    if lf.zoom != 100:
        r['scale'] = n(lf.zoom / 100)


SCROLLER = ('flex-direction', 'flex-wrap', 'justify-content', 'align-items', 'gap', 'padding', 'overflow-x', 'overflow-y', 'overscroll-behavior-x',
            'scroll-behavior', 'scroll-snap-type', 'scroll-padding', 'scrollbar-width')


def scrolling(r, lf, bar=True):
    """The CSS that lets a frame's content scroll."""
    x, y = lf.scroll in {'X', 'BOTH'}, lf.scroll in {'Y', 'BOTH'}
    r['overflow-x'], r['overflow-y'] = ('auto' if x else 'hidden'), ('auto' if y else 'hidden')
    if x:
        r['overscroll-behavior-x'] = 'contain'      # or the browser takes the swipe as "go back"
    if lf.roll_stop:
        r['scroll-snap-type'] = {'X': 'x', 'Y': 'y', 'BOTH': 'both'}[lf.scroll] + ' mandatory'
        if 'padding' in r:
            r['scroll-padding'] = r['padding']
    r['scrollbar-width'] = 'thin' if lf.roll_bar else 'none'
    for k, on in (('justify-content', x if lf.mode == 'ROW' else y), ('align-items', y if lf.mode == 'ROW' else x)):
        if on and r.get(k) in {'center', 'flex-end'}:
            r[k] = 'safe ' + r[k]                   # what lies before the start could never be reached


def holds(o, kids):
    """Does something in this scrolling frame stay where it is? Then the content scrolls in a box of its own."""
    return o.lf.scroll != 'NONE' and (dashed(o.lf) or proc.flat(o) == 'OWN' or any(k.lf.stick == 'FIXED' and k.lf.visible for k in kids))


def split(r):
    """Divide a scrolling frame's CSS between the frame and the box in it that scrolls."""
    inner = {'display': r.get('display', 'block') if r.get('display') != 'none' else 'flex' if 'flex-direction' in r else 'block',
             'position': 'relative', 'flex': '1 1 auto', 'min-width': '0', 'min-height': '0'}
    inner.update({k: r.pop(k) for k in SCROLLER if k in r})
    if r.get('display') != 'none':
        r['display'] = 'flex'
    r['flex-direction'], r['overflow'] = 'column', 'hidden'
    r.setdefault('position', 'relative')
    return inner


def rules(scene, o, m, images=True, baked=None):
    lf, p = o.lf, engine.parent_of(o)
    r = {}
    grads = lf.grad_on and lf.fill_on and not lf.shader and not lf.image
    ramp = backdrop(lf, engine.color(scene, lf, 'fill')) if grads and lf.kind != 'VECTOR' else None
    flows = p is not None and p.lf.mode != 'NONE' and not lf.floating and lf.stick != 'FIXED'
    if p is None or not dashed(lf):
        pass
    else:
        r['position'] = 'relative'
    if p is not None and not flows:
        r['position'], r['left'], r['top'] = 'absolute', n(lf.x) + "px", n(lf.y) + "px"
    elif lf.kind == 'FRAME' or p is None:
        r['position'] = 'relative'
    if p is not None and lf.stick == 'STICKY' and any(q.lf.scroll != 'NONE' for q in engine.chain(p)):
        r['position'], r['top'], r['z-index'] = 'sticky', '0', '1'
        if not flows:
            r.pop('left')
            r['margin'] = f"{n(lf.y)}px 0 {n(-lf.y - lf.h)}px {n(lf.x)}px"
    row = flows and p.lf.mode == 'ROW'
    auto = lf.kind == 'FRAME' and lf.mode != 'NONE' and bool(m.get(o))
    for ax, size, mode in (('x', 'w', lf.sx), ('y', 'h', lf.sy)):
        name = 'width' if ax == 'x' else 'height'
        if flows and mode == 'FILL':
            if row == (ax == 'x'):
                r['flex'] = '1 1 0'
                r['min-' + name] = '0'
            else:
                r['align-self'] = 'stretch'
        elif mode == 'HUG' and (auto or lf.kind == 'TEXT'):
            if p is None or not flows:
                r[name] = 'max-content' if ax == 'x' else 'auto'
            elif row == (ax == 'x') and p.lf.scroll != 'NONE':
                r['flex-shrink'] = '0'
        else:
            r[name] = n(getattr(lf, size)) + "px"
            if flows and row == (ax == 'x'):
                r['flex-shrink'] = '0'
    if auto:
        r['display'] = 'flex'
        r['flex-direction'] = 'row' if lf.mode == 'ROW' else 'column'
        if lf.main == 'BETWEEN':
            r['justify-content'] = 'space-between'
        else:
            r['gap'] = n(lf.gap) + "px"
            if lf.main != 'START':
                r['justify-content'] = 'center' if lf.main == 'CENTER' else 'flex-end'
        r['align-items'] = {'START': 'flex-start', 'CENTER': 'center', 'END': 'flex-end'}[lf.cross]
        pad = [lf.pt, lf.pr, lf.pb, lf.pl]
        if any(pad):
            if pad[0] == pad[2] and pad[1] == pad[3]:
                pad = pad[:1] if pad[0] == pad[1] else pad[:2]
            r['padding'] = " ".join(n(v) + "px" for v in pad)
    if lf.kind == 'FRAME' and lf.scroll != 'NONE' and m.get(o):
        scrolling(r, lf)
    elif lf.kind == 'FRAME' and lf.clip:
        r['overflow'] = 'clip' if any(k.lf.stick == 'STICKY' for k in m.get(o, ())) else 'hidden'
    if flows and p.lf.scroll != 'NONE' and p.lf.roll_stop:
        r['scroll-snap-align'] = 'start'
    rad = _radii(lf)
    if lf.kind == 'ELLIPSE':
        r['border-radius'] = '50%'
    elif any(rad) and lf.kind not in {'TEXT', 'VECTOR'}:
        r['border-radius'] = n(rad[0]) + "px" if len(set(rad)) == 1 else " ".join(n(v) + "px" for v in rad)
    fill = engine.color(scene, lf, 'fill')
    if lf.kind == 'VECTOR':
        glass = _glass(lf)
        vector_rules(r, lf, css(glass[1]) if glass else css(fill), css(engine.color(scene, lf, 'stroke')))
        r['overflow'] = 'visible'
    elif lf.kind == 'TEXT':
        r['font'] = f"{lf.weight} {n(lf.size)}px/{n(typeset.line_height(lf))}px {_family(lf)}"
        r['color'] = css(fill) if lf.fill_on else 'transparent'
        if ramp or baked and o.name in baked:
            r['background'] = ramp or f"url({baked[o.name]}) center / 100% 100%"
            r['-webkit-background-clip'] = r['background-clip'] = 'text'
            r['color'] = 'transparent'
        if lf.spacing:
            r['letter-spacing'] = n(lf.spacing / 100) + "em"
        if lf.align != 'LEFT':
            r['text-align'] = lf.align.lower()
        r['white-space'] = 'pre' if lf.sx == 'HUG' else 'pre-wrap'
    else:
        glass = _glass(lf)
        if glass:
            r['background'] = css(glass[1])
            r['backdrop-filter'] = f"blur({n(glass[0])}px)"
        elif lf.shader:
            r['background'] = f"url({(baked or {}).get(o.name, 'shader.png')}) center / cover"
        elif lf.image:
            r['background'] = f"url({_data_uri(lf.image) if images else lf.image.name}) center / cover"
        elif grads:
            r['background'] = ramp or f"url({(baked or {}).get(o.name, 'gradient.png')}) center / 100% 100%"
        elif lf.fill_on:
            r['background'] = css(fill)
        shadows = []
        if lf.stroke_on and lf.stroke_w and not dashed(lf):
            c, w = css(engine.color(scene, lf, 'stroke')), lf.stroke_w
            if lf.stroke_at == 'IN':
                shadows.append(f"inset 0 0 0 {n(w)}px {c}")
            else:
                r['outline'] = f"{n(w)}px solid {c}"
                if lf.stroke_at == 'MID':
                    r['outline-offset'] = f"{n(-w / 2)}px"
        if lf.shadow_on:
            sp = f" {n(lf.shadow_spread)}px" if lf.shadow_spread else ""
            shadows.append(f"{n(lf.shadow_x)}px {n(lf.shadow_y)}px {n(lf.shadow_blur)}px{sp} {css(lf.shadow)}")
        if shadows:
            r['box-shadow'] = ", ".join(shadows)
    if lf.opacity < 100:
        r['opacity'] = n(lf.opacity / 100)
    if abs(o.rotation_euler.z) > 1e-4:
        r['transform'] = f"rotate({n(-math.degrees(o.rotation_euler.z))}deg)"
    shifted(r, lf)
    return r


def to_html(scene, root, baked=None):
    m = engine.drawn(scene)
    out, styles, used, uid = [], [], {}, [0]

    def ident(p):
        uid[0] += 1
        return f"{p}{uid[0]}"

    def go(o, d):
        if not o.lf.visible:
            return
        base = re.sub(r"[^a-z0-9]+", "-", engine.title(o).lower()).strip("-") or "layer"
        if base[0].isdigit():
            base = "l-" + base
        r = rules(scene, o, m, baked=baked)
        how = proc.flat(o)
        if how:
            flat_rules(r, o)
        if o is root:
            r.pop('left', None), r.pop('top', None)
            r['position'] = 'relative'
        inner = split(r) if not how and holds(o, m.get(o, ())) else None
        body = "; ".join(f"{k}: {v}" for k, v in (*r.items(), *(inner or {}).items()))
        # Layers that look the same share one class.
        for name, b in used.items():
            if b == body and re.fullmatch(re.escape(base) + r"(-\d+)?", name):
                break
        else:
            name, i = base, 2
            while name in used:
                name, i = f"{base}-{i}", i + 1
            used[name] = body
            styles.append(f".{name} {{\n" + "".join(f"  {k}: {v};\n" for k, v in r.items()) + "}")
            if inner:
                styles.append(f".{name} > .scroll {{\n" + "".join(f"  {k}: {v};\n" for k, v in inner.items()) + "}")
        pad = "  " * d
        if how:
            got = flat(scene, o)
            out.append(f'{pad}<div class="{name}">{flat_img(o, got) if got else ""}')
            for k in m.get(o, ()) if how == 'OWN' else ():
                go(k, d + 1)
            out.append(f"{pad}</div>")
        elif o.lf.kind == 'TEXT':
            out.append(f'{pad}<div class="{name}">{html.escape(o.lf.text)}</div>')
        elif o.lf.kind == 'VECTOR':
            lf, paint, extra = o.lf, "", []
            pic = (baked or {}).get(o.name) or (_data_uri(lf.image) if lf.image else "")
            if lf.fill_on and lf.grad_on and not pic:
                g = ident("grad")
                extra, paint = [grad.svg(lf, g, engine.color(scene, lf, 'fill'))], f'fill="url(#{g})"'
            a, b = vector(lf, ident, paint, "", pic, rule=False,
                          ink=f'style="fill:{css(engine.color(scene, lf, "stroke"))};stroke:none"' if lf.stroke_on else "")
            a = extra + a
            out.append(pad + svg_tag(lf, (f"<defs>{''.join(a)}</defs>" if a else "") + "".join(b),
                                     f' class="{name}" aria-hidden="true"'))
        elif m.get(o) or dashed(o.lf):
            out.append(f'{pad}<div class="{name}">')
            if dashed(o.lf):
                out.append(f"{pad}  " + dash_box(o.lf, css(engine.color(scene, o.lf, 'stroke'))))
            kids = m.get(o, ())
            if inner:
                out.append(f'{pad}  <div class="scroll">')
                for k in kids:
                    if k.lf.stick != 'FIXED':
                        go(k, d + 2)
                out.append(f"{pad}  </div>")
                kids = [k for k in kids if k.lf.stick == 'FIXED']
            for k in kids:
                go(k, d + 1)
            out.append(f"{pad}</div>")
        else:
            out.append(f'{pad}<div class="{name}"></div>')
    go(root, 1)
    return ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>{html.escape(engine.title(root))}</title>\n<style>\n* {{ box-sizing: border-box; }}\nbody {{ margin: 0; }}\n"
            + "\n".join(styles) + "\n</style>\n</head>\n<body>\n" + "\n".join(out) + "\n</body>\n</html>\n")


# ---------------------------------------------------------------- SVG

def outline(lf):
    """A vector layer's path in its current size, corners rounded, as SVG path text."""
    d, sx, sy, r = engine.path_now(lf)
    p = path.move(path.parse(d), lambda x, y: (x * sx, y * sy))
    return path.text(path.round_corners(p, r)), all(c for c, _ in p)


def drawn_line(lf):
    """Does the line need an outline of its own, because SVG strokes can't look like it?"""
    return bool(lf.stroke_on and lf.stroke_w > 0 and (engine.wide_of(lf) or (engine.trim_of(lf) and (
        engine.dash_of(lf) or len(path.parse(engine.path_now(lf)[0])) > 1))))


def line_shape(lf, whole=False):
    """A line as a filled shape. whole: also the part that is trimmed away."""
    k = list(engine.path_key(lf))
    k[5] = False
    if whole:
        k[12] = None
    part = region.shape(*k)[1]
    f = lambda v: f"{round(v, 2) + 0:g}"
    return "".join("M" + "L".join(f"{f(x)} {f(y)}" for x, y in r) + "Z" for r in region.outline(part)) if part and part[1] else ""


def trim_attrs(lf, both=False):
    """The visible part of a line, as a dash. Goes with pathLength="100". both: its start moves too."""
    a, b = engine.trim_of(lf) or (0, 1)
    if a == 0 and not both:     # one long dash that slides in. Pushed a little further back, its round end hides too
        return {'stroke-dasharray': "100 200", 'stroke-dashoffset': n(100 - b * 100 + (0 if b else 1))}
    return {'stroke-dasharray': f"{n((b - a) * 100)} 200", 'stroke-dashoffset': n(-a * 100)}


def line_attrs(lf, closed):
    """Stroke width, ends and corners. Lines on one side are drawn twice as wide, then cut in half."""
    a = {'stroke-width': n(lf.stroke_w * (1 if lf.stroke_at == 'MID' or not closed else 2)), **dash_attrs(lf),
         **(trim_attrs(lf) if engine.trim_of(lf) and not drawn_line(lf) else {})}
    if lf.cap != 'BUTT':
        a['stroke-linecap'] = lf.cap.lower()
    if lf.join != 'MITER':
        a['stroke-linejoin'] = lf.join.lower()
    return a


def vector(lf, ident, fill="", stroke="", picture="", keep_width=False, rule=True, ink="", drawing=False):
    """(definitions, elements) for a vector layer. fill, stroke and ink are ready-made attributes. ink: the stroke's color as
    a fill. drawing: the line is being drawn by an animation."""
    d, closed = outline(lf)
    line = lf.stroke_on and lf.stroke_w > 0
    even = ' fill-rule="evenodd"' if lf.rule == 'EVENODD' and rule else ""
    cut = ' clip-rule="evenodd"' if lf.rule == 'EVENODD' else ""
    P = f'<path d="{d}"' + (' pathLength="100"' if line and (drawing or engine.trim_of(lf)) and not engine.dash_of(lf) else "")
    steady = ' vector-effect="non-scaling-stroke"' if keep_width and line else ""
    pad = lambda s: " " + s if s else ""
    defs, out = [], []
    if picture:
        c = ident("clip")
        defs.append(f'<clipPath id="{c}">{P}{cut}/></clipPath>')
        out.append(f'<image width="{n(lf.w)}" height="{n(lf.h)}" preserveAspectRatio="xMidYMid slice" '
                   f'clip-path="url(#{c})" href="{html.escape(picture, True)}"/>')
    side = lf.stroke_at if closed else 'MID'
    if line and drawn_line(lf):
        if not picture:
            out.append(f'{P}{even}{pad(fill)} stroke="none"/>')
        edge = ""
        if drawing:             # the finished line, uncovered bit by bit
            c, w = ident("mask"), lf.stroke_w * max(1, *(engine.wide_of(lf) or (1,))[:3]) * 1.1
            box = f'x="{n(-w)}" y="{n(-w)}" width="{n(lf.w + 2 * w)}" height="{n(lf.h + 2 * w)}"'
            defs.append(f'<mask id="{c}" maskUnits="userSpaceOnUse" {box}>{P} fill="none" style="stroke:#fff;stroke-width:{n(w)}px"/></mask>')
            edge = f' mask="url(#{c})"'
        out.append(f'<path d="{line_shape(lf, drawing)}"{pad(ink)}{edge}/>')
        return defs, out
    if not line or (side == 'MID' and not picture):
        if not picture:
            out.append(f"{P}{even}{steady}{pad(fill)}{pad(stroke) if line else ''}/>")
        return defs, out
    if not picture:
        out.append(f'{P}{even}{pad(fill)} stroke="none"/>')
    edge = ""
    if side == 'IN':
        c = ident("clip")
        defs.append(f'<clipPath id="{c}">{P}{cut}/></clipPath>')
        edge = f' clip-path="url(#{c})"'
    elif side == 'OUT':
        c, w = ident("mask"), lf.stroke_w * 5
        box = f'x="{n(-w)}" y="{n(-w)}" width="{n(lf.w + 2 * w)}" height="{n(lf.h + 2 * w)}"'
        ev = ' fill-rule="evenodd"' if lf.rule == 'EVENODD' else ""
        defs.append(f'<mask id="{c}" maskUnits="userSpaceOnUse" {box}><rect {box} fill="#fff" stroke="none"/>'
                    f'{P}{ev} fill="#000" stroke="none"/></mask>')
        edge = f' mask="url(#{c})"'
    out.append(f'{P} fill="none"{steady}{pad(stroke)}{edge}/>')
    return defs, out



def _path(lf, off=0.0):
    if lf.kind == 'ELLIPSE':
        return f'<ellipse cx="{n(lf.w / 2)}" cy="{n(lf.h / 2)}" rx="{n(max(0, lf.w / 2 + off))}" ' \
               f'ry="{n(max(0, lf.h / 2 + off))}"'
    r = [min(v, lf.w / 2, lf.h / 2) for v in _radii(lf)]
    r = [max(0, v + off) if v else 0 for v in r]
    x0, y0, x1, y1 = -off, -off, lf.w + off, lf.h + off
    if len(set(r)) == 1:
        rx = f' rx="{n(r[0])}"' if r[0] else ""
        return f'<rect x="{n(x0)}" y="{n(y0)}" width="{n(x1 - x0)}" height="{n(y1 - y0)}"{rx}'
    a, b, c, d = r
    A = lambda q, x, y: f"A{n(q)} {n(q)} 0 0 1 {n(x)} {n(y)}"
    return (f'<path d="M{n(x0 + a)} {n(y0)}H{n(x1 - b)}{A(b, x1, y0 + b)}V{n(y1 - c)}{A(c, x1 - c, y1)}'
            f'H{n(x0 + d)}{A(d, x0, y1 - d)}V{n(y0 + a)}{A(a, x0 + a, y0)}Z"')


def _words(lf, start, s):
    """A line of text, with its colored words marked."""
    if not lf.tints or lf.grad_on or lf.shader:
        return html.escape(s)
    return "".join(html.escape(w) if c is None else f"<tspan {_op(c)}>{html.escape(w)}</tspan>"
                   for w, c in typeset.pieces(lf, start, s))


def _op(c, name="fill"):
    return f'{name}="{css(tuple(c[:3]) + (1,))}"' + (f' {name}-opacity="{n(c[3])}"' if c[3] < .999 else "")


def to_svg(scene, root, baked=None):
    m = engine.drawn(scene)
    defs, out, uid = [], [], [0]

    def ident(p):
        uid[0] += 1
        return f"{p}{uid[0]}"

    def go(o, d):
        lf = o.lf
        if not lf.visible:
            return
        pad = "  " * d
        x, y = (0, 0) if o is root else (a + b for a, b in zip((lf.x, lf.y), engine.shift(o)))
        t = f"translate({n(x)} {n(y)})" if x or y else ""
        if abs(o.rotation_euler.z) > 1e-4:
            t += f" rotate({n(-math.degrees(o.rotation_euler.z))} {n(lf.w / 2)} {n(lf.h / 2)})"
        if o is not root and (lf.move_x or lf.move_y):
            t = f"translate({n(lf.move_x)} {n(lf.move_y)}) {t}"
        if lf.zoom != 100:
            k, cx, cy = lf.zoom / 100, lf.w / 2, lf.h / 2
            t += f" translate({n(cx - cx * k)} {n(cy - cy * k)}) scale({k:g})"
        attrs = (f' transform="{t.strip()}"' if t else "") + (f' opacity="{n(lf.opacity / 100)}"' if lf.opacity < 100 else "")
        out.append(f'{pad}<g id="{html.escape(engine.title(o), True)}"{attrs}>')
        fill = engine.color(scene, lf, 'fill')
        how = proc.flat(o)
        if how:
            got = flat(scene, o)
            if got:
                out.append(f'{pad}  <image x="{n(got[1])}" y="{n(got[2])}" width="{n(got[3])}" height="{n(got[4])}" href="{got[0]}"/>')
        elif lf.kind == 'TEXT':
            if lf.fill_on:
                anchor = {'LEFT': "", 'CENTER': ' text-anchor="middle"', 'RIGHT': ' text-anchor="end"'}[lf.align]
                tx = {'LEFT': 0, 'CENTER': lf.w / 2, 'RIGHT': lf.w}[lf.align]
                sp = f' letter-spacing="{n(lf.spacing / 100 * lf.size)}"' if lf.spacing else ""
                paint = _op(fill)
                if lf.grad_on and not lf.shader and not pictured(lf, True):
                    q = ident("grad")
                    defs.append(grad.svg(lf, q, fill))
                    paint = f'fill="url(#{q})"'
                if baked and o.name in baked:
                    q = ident("shader")
                    defs.append(f'<pattern id="{q}" patternUnits="userSpaceOnUse" width="{n(lf.w)}" height="{n(lf.h)}">'
                                f'<image width="{n(lf.w)}" height="{n(lf.h)}" preserveAspectRatio="none" '
                                f'href="{baked[o.name]}"/></pattern>')
                    paint = f'fill="url(#{q})"'
                spans = "".join(
                    f'<tspan x="{n(tx)}" y="{n(typeset.baseline(lf) + i * typeset.line_height(lf))}">{_words(lf, a, s)}</tspan>'
                    for i, (a, s) in enumerate(typeset.lines_of(lf)))
                out.append(f'{pad}  <text font-family="{html.escape(_family(lf), True)}" font-size="{n(lf.size)}" '
                           f'font-weight="{lf.weight}" xml:space="preserve"{sp}{anchor} {paint}>{spans}</text>')
        elif lf.kind == 'VECTOR':
            closed = outline(lf)[1]
            wide = " ".join(f'{k}="{v}"' for k, v in line_attrs(lf, closed).items())
            if lf.shadow_on:
                f, b = ident("blur"), lf.shadow_blur
                far = b * 2 + engine._reach(lf)
                defs.append(f'<filter id="{f}" x="{n(-far)}" y="{n(-far)}" width="{n(lf.w + far * 2)}" '
                            f'height="{n(lf.h + far * 2)}" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB">'
                            f'<feGaussianBlur stdDeviation="{n(b / 2)}"/></filter>')
                ink = tuple(lf.shadow)[:3] + (1,)
                solid = lf.fill_on or lf.image or lf.shader
                a, b = vector(lf, ident, _op(ink) if solid else 'fill="none"', f'{_op(ink, "stroke")} {wide}', ink=_op(ink))
                defs.extend(a)
                out.append(f'{pad}  <g transform="translate({n(lf.shadow_x)} {n(lf.shadow_y)})" opacity="{n(lf.shadow[3])}" '
                           f'filter="url(#{f})">{"".join(b)}</g>')
            glass, pic = _glass(lf), (baked or {}).get(o.name)
            paint = _op(glass[1]) if glass else _op(fill) if lf.fill_on else 'fill="none"'
            if lf.fill_on and lf.grad_on and not glass and not lf.shader and not pictured(lf, True):
                g = ident("grad")
                defs.append(grad.svg(lf, g, fill))
                paint = f'fill="url(#{g})"'
            a, b = vector(lf, ident, paint, f'{_op(engine.color(scene, lf, "stroke"), "stroke")} {wide}',
                          "" if glass else pic or (_data_uri(lf.image) if lf.image else ""), ink=_op(engine.color(scene, lf, "stroke")))
            defs.extend(a)
            out.extend(f"{pad}  {q}" for q in b)
        else:
            if lf.shadow_on:
                f = ident("blur")
                b = lf.shadow_blur
                defs.append(f'<filter id="{f}" x="{n(-b * 2)}" y="{n(-b * 2)}" width="{n(lf.w + b * 4)}" '
                            f'height="{n(lf.h + b * 4)}" filterUnits="userSpaceOnUse" color-interpolation-filters="sRGB">'
                            f'<feGaussianBlur stdDeviation="{n(b / 2)}"/></filter>')
                out.append(f'{pad}  <g transform="translate({n(lf.shadow_x)} {n(lf.shadow_y)})" filter="url(#{f})">'
                           f'{_path(lf, lf.shadow_spread)} {_op(lf.shadow)}/></g>')
            glass, pic = _glass(lf), (baked or {}).get(o.name)
            if glass:
                out.append(f"{pad}  {_path(lf)} {_op(glass[1])}/>")
            elif pic or lf.image:
                c = ident("clip")
                defs.append(f'<clipPath id="{c}">{_path(lf)}/></clipPath>')
                out.append(f'{pad}  <image width="{n(lf.w)}" height="{n(lf.h)}" preserveAspectRatio="xMidYMid slice" '
                           f'clip-path="url(#{c})" href="{pic or _data_uri(lf.image)}"/>')
            elif lf.fill_on:
                paint = _op(fill)
                if lf.grad_on:
                    g = ident("grad")
                    defs.append(grad.svg(lf, g, fill))
                    paint = f'fill="url(#{g})"'
                out.append(f"{pad}  {_path(lf)} {paint}/>")
            if lf.stroke_on and lf.stroke_w:
                off = {'IN': -.5, 'MID': 0, 'OUT': .5}[lf.stroke_at] * lf.stroke_w
                out.append(f'{pad}  {_path(lf, off)} fill="none" {_op(engine.color(scene, lf, "stroke"), "stroke")} '
                           f'stroke-width="{n(lf.stroke_w)}"{"".join(f" {k}={chr(34)}{v}{chr(34)}" for k, v in dash_attrs(lf).items())}/>')
        kids = m.get(o, ()) if how != 'ALL' else ()
        if kids:
            clip = lf.kind == 'FRAME' and lf.clip
            if clip:
                c = ident("clip")
                defs.append(f'<clipPath id="{c}">{_path(lf)}/></clipPath>')
                out.append(f'{pad}  <g clip-path="url(#{c})">')
            for k in engine.stacked(kids):
                go(k, d + 2 if clip else d + 1)
            if clip:
                out.append(f"{pad}  </g>")
        out.append(f"{pad}</g>")
    go(root, 1)
    w, h = n(root.lf.w), n(root.lf.h)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
            + (f"  <defs>{''.join(defs)}</defs>\n" if defs else "") + "\n".join(out) + "\n</svg>\n")


# ---------------------------------------------------------------- PNG

def render_video(scene, o, path, scale=2, engine_id=None):
    """Render the whole animation of one layer as an MP4."""
    f, r = scene.render.ffmpeg, scene.render
    keep = [(f, k, getattr(f, k)) for k in ('format', 'codec', 'constant_rate_factor', 'audio_codec')]
    now = scene.frame_current
    try:
        render_png(scene, o, path, scale, engine_id, video=True)
    finally:
        for a, k, v in keep:
            setattr(a, k, v)
        scene.frame_set(now)


def render_png(scene, o, path, scale=2, engine_id=None, alone=False, jpeg=False, video=False, box=None, only=None):
    """Render one layer, straight on, with a transparent background. box: another area, in the layer's pixels. only: these layers."""
    r, v = scene.render, scene.view_settings
    keep = [(r, k, getattr(r, k)) for k in ('resolution_x', 'resolution_y', 'resolution_percentage', 'film_transparent',
                                             'filepath', 'use_border', 'engine', 'use_file_extension')]
    if hasattr(r.image_settings, "media_type"):         # decides which file formats there are, so it goes first
        keep += [(r.image_settings, 'media_type', r.image_settings.media_type)]
    keep += [(r.image_settings, k, getattr(r.image_settings, k)) for k in ('file_format', 'color_mode', 'color_depth', 'quality', 'compression')]
    keep += [(v, k, getattr(v, k)) for k in ('exposure', 'gamma')]
    keep += [(scene, 'camera', scene.camera), (scene.lf, 'lit', scene.lf.lit), (scene.lf, 'pop', scene.lf.pop)]
    if alone:       # a flat pattern is clean after a few samples
        keep += [(scene.eevee, 'taa_render_samples', scene.eevee.taa_render_samples)]
        scene.eevee.taa_render_samples = 8
        # Without this, pixels at the edge mix in what lies beyond it and leave a dark hairline.
        keep += [(r, 'filter_size', r.filter_size)]
        r.filter_size = 0
        if hasattr(scene, "cycles"):
            keep += [(scene.cycles, 'pixel_filter_type', scene.cycles.pixel_filter_type)]
            scene.cycles.pixel_filter_type = 'BOX'
    mine = set(only) if only else {o} if alone else set(engine.subtree(o))
    hidden = [(x, x.hide_render) for x in scene.objects if x not in mine]
    cam = bpy.data.objects.new("lf_export", bpy.data.cameras.new("lf_export"))
    scene.collection.objects.link(cam)
    try:
        if scene.lf.lit:
            scene.lf.lit = False
        if scene.lf.pop:
            scene.lf.pop = 0
        bpy.context.view_layer.update()
        for x, _ in hidden:
            x.hide_render = True
        lf = o.lf
        bx, by, bw, bh = box or (0, 0, lf.w, lf.h)
        W, H = max(1, round(bw * scale)), max(1, round(bh * scale))
        cam.data.type = 'ORTHO'
        cam.data.sensor_fit = 'HORIZONTAL'
        cam.data.ortho_scale = W / scale * U
        cam.data.clip_start, cam.data.clip_end = 50, 150
        mw = o.matrix_world.copy()
        from mathutils import Matrix
        cam.matrix_world = mw @ Matrix.Translation(((bx + bw / 2 - lf.w / 2) * U, (lf.h / 2 - by - bh / 2) * U, 100))
        scene.camera = cam
        if engine_id:
            r.engine = engine_id
        r.resolution_x, r.resolution_y, r.resolution_percentage = W, H, 100
        r.film_transparent, r.use_border = True, False
        r.image_settings.file_format, r.image_settings.color_mode, r.image_settings.color_depth = 'PNG', 'RGBA', '8'
        if only:
            r.image_settings.compression = 95
        if jpeg:
            r.image_settings.color_mode, r.image_settings.file_format, r.image_settings.quality = 'RGB', 'JPEG', 86
            r.film_transparent, r.use_file_extension = False, False
        if video:
            keep += [(scene.eevee, 'taa_render_samples', scene.eevee.taa_render_samples)]
            scene.eevee.taa_render_samples = 16
            r.resolution_x, r.resolution_y = W + W % 2, H + H % 2       # the format needs even sizes
            if hasattr(r.image_settings, "media_type"):
                r.image_settings.media_type = 'VIDEO'
            r.image_settings.file_format, r.film_transparent, r.use_file_extension = 'FFMPEG', False, False
            r.image_settings.color_mode = 'RGB'
            r.ffmpeg.format, r.ffmpeg.codec, r.ffmpeg.constant_rate_factor, r.ffmpeg.audio_codec = 'MPEG4', 'H264', 'HIGH', 'NONE'
        v.exposure, v.gamma = 0, 1
        r.filepath = path
        if video:
            bpy.ops.render.render(animation=True, scene=scene.name)
        else:
            bpy.ops.render.render(write_still=True, scene=scene.name)
    finally:
        for x, h in hidden:
            x.hide_render = h
        for a, k, val in keep:
            if getattr(a, k) != val:
                setattr(a, k, val)
        d = cam.data
        bpy.data.objects.remove(cam)
        bpy.data.cameras.remove(d)


def target(ctx):
    a = ctx.view_layer.objects.active
    if engine.is_layer(a) and a.select_get():
        return a
    roots = engine.tree(ctx.scene).get(None, [])
    return roots[0] if len(roots) == 1 else None


class LF_OT_export(bpy.types.Operator):
    """Export the selected layer"""
    bl_idname = "uxframe.export"
    bl_label = "Export"
    kind: EnumProperty(items=[('PNG', "PNG", ""), ('SVG', "SVG", ""), ('HTML', "HTML", ""),
                                  ('MP4', "Video", "")])
    filepath: StringProperty(subtype='FILE_PATH')

    @classmethod
    def poll(cls, ctx):
        return target(ctx) is not None

    def invoke(self, ctx, ev):
        name = re.sub(r'[\\/:*?"<>|]+', "-", engine.title(target(ctx)))
        self.filepath = os.path.join(os.path.dirname(bpy.data.filepath), f"{name}.{self.kind.lower()}")
        ctx.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, ctx):
        o = target(ctx)
        ext = "." + self.kind.lower()
        path = bpy.path.abspath(self.filepath)
        if not path.lower().endswith(ext):
            path += ext
        try:
            if self.kind == 'MP4':
                render_video(ctx.scene, o, path, int(ctx.scene.lf.export_scale))
            elif self.kind == 'PNG':
                render_png(ctx.scene, o, path, int(ctx.scene.lf.export_scale))
            else:
                text = (to_svg if self.kind == 'SVG' else to_html)(ctx.scene, o, bake(ctx.scene, o))
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
        except (OSError, RuntimeError) as e:
            self.report({'ERROR'}, f"Couldn't export: {e}")
            return {'CANCELLED'}
        self.report({'INFO'}, f"Saved {os.path.basename(path)}")
        return {'FINISHED'}


class LF_OT_copy_svg(bpy.types.Operator):
    """Copy the selected layer as SVG, ready to paste into code, Figma or another drawing app"""
    bl_idname = "uxframe.copy_svg"
    bl_label = "Copy as SVG"

    @classmethod
    def poll(cls, ctx):
        return engine.is_layer(ctx.view_layer.objects.active)

    def execute(self, ctx):
        o = ctx.view_layer.objects.active
        eng = 'CYCLES' if bpy.app.background else None
        ctx.window_manager.clipboard = to_svg(ctx.scene, o, bake(ctx.scene, o, eng))
        self.report({'INFO'}, f"Copied “{engine.title(o)}” as SVG")
        return {'FINISHED'}


class LF_OT_copy_css(bpy.types.Operator):
    """Copy the layer's CSS to the clipboard"""
    bl_idname = "uxframe.copy_css"
    bl_label = "Copy CSS"

    @classmethod
    def poll(cls, ctx):
        return target(ctx) is not None

    def execute(self, ctx):
        r = rules(ctx.scene, target(ctx), engine.tree(ctx.scene), images=False)
        ctx.window_manager.clipboard = "\n".join(f"{k}: {v};" for k, v in r.items())
        self.report({'INFO'}, "CSS copied")
        return {'FINISHED'}


def register():
    bpy.utils.register_class(LF_OT_export)
    bpy.utils.register_class(LF_OT_copy_css)
    bpy.utils.register_class(LF_OT_copy_svg)


def unregister():
    bpy.utils.unregister_class(LF_OT_copy_svg)
    bpy.utils.unregister_class(LF_OT_copy_css)
    bpy.utils.unregister_class(LF_OT_export)
