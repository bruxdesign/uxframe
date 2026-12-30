"""Shader fills: node groups that know about layers, and a set of adjustable presets.

Presets work on display (sRGB) values. "LF Surface" turns the result into light: exact colors on the flat
canvas, a lit material in 3D. "LF Layer" gives any material the layer's position, size, fill and time, so
hand-made shaders can use the same inputs."""
import math
import os
import bpy
from bpy.props import EnumProperty
from bpy.types import NodeSocket
from bpy.utils import previews
from . import engine, geom, grad

U = engine.U
VERSION = 1
BASE = 2            # the version of "LF Layer" and "LF Surface"


class Net:
    """Small helper for writing node trees as expressions."""

    def __init__(self, tree):
        self.t = tree
        self.col = 0

    def put(self, sock, v):
        if isinstance(v, NodeSocket):
            self.t.links.new(v, sock)
        elif v is not None:
            if hasattr(sock.default_value, "__len__") and not hasattr(v, "__len__"):
                v = (v,) * len(sock.default_value)
            sock.default_value = v

    def node(self, kind, **props):
        n = self.t.nodes.new(kind)
        self.col += 1
        n.location = ((self.col // 6) * 190, -(self.col % 6) * 170)
        for k, v in props.items():
            setattr(n, k, v)
        return n

    def m(self, op, a, b=None, c=None, clamp=False):
        n = self.node('ShaderNodeMath', operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b, c)):
            if v is not None:
                self.put(n.inputs[i], v)
        return n.outputs[0]

    def add(self, a, b): return self.m('ADD', a, b)
    def sub(self, a, b): return self.m('SUBTRACT', a, b)
    def mul(self, a, b): return self.m('MULTIPLY', a, b)
    def div(self, a, b): return self.m('DIVIDE', a, b)

    def v(self, op, a, b=None):
        n = self.node('ShaderNodeVectorMath', operation=op)
        self.put(n.inputs[0], a)
        if b is not None:
            self.put(n.inputs['Scale'] if op == 'SCALE' else n.inputs[1], b)
        return n.outputs['Value'] if op in {'LENGTH', 'DOT_PRODUCT', 'DISTANCE'} else n.outputs[0]

    def xyz(self, x=0.0, y=0.0, z=0.0):
        n = self.node('ShaderNodeCombineXYZ')
        for i, v in enumerate((x, y, z)):
            self.put(n.inputs[i], v)
        return n.outputs[0]

    def split(self, v):
        n = self.node('ShaderNodeSeparateXYZ')
        self.put(n.inputs[0], v)
        return n.outputs[0], n.outputs[1], n.outputs[2]

    def noise(self, vec, scale=1.0, w=0.0, detail=1.0, rough=.5):
        """Returns factor, color."""
        n = self.node('ShaderNodeTexNoise', noise_dimensions='4D')
        for k, val in (('Vector', vec), ('W', w), ('Scale', scale), ('Detail', detail), ('Roughness', rough)):
            self.put(n.inputs[k], val)
        return n.outputs[0], n.outputs[1]

    def smooth(self, x, lo, hi, a=0.0, b=1.0):
        n = self.node('ShaderNodeMapRange', interpolation_type='SMOOTHSTEP')
        for k, val in (('Value', x), ('From Min', lo), ('From Max', hi), ('To Min', a), ('To Max', b)):
            self.put(n.inputs[k], val)
        return n.outputs[0]

    def mix(self, f, a, b, blend='MIX'):
        n = self.node('ShaderNodeMix', data_type='RGBA', blend_type=blend, clamp_factor=True)
        rgba = [s for s in n.inputs if s.type == 'RGBA']
        self.put(n.inputs[0], f)
        for s, v in zip(rgba, (a, b)):
            self.put(s, tuple(v) + (1,) if isinstance(v, tuple) and len(v) == 3 else v)
        return next(s for s in n.outputs if s.type == 'RGBA')

    def group(self, tree, **inputs):
        n = self.node('ShaderNodeGroup', node_tree=tree)
        for k, v in inputs.items():
            self.put(n.inputs[k], v)
        return n.outputs


def _group(name, ins, outs, rebuild=False, version=VERSION):
    """Returns (tree, net, inputs) or (tree, None, None) when it already exists."""
    t = bpy.data.node_groups.get(name)
    if t and t.get("lf_v") == version and not rebuild:
        return t, None, None
    if t is None:
        t = bpy.data.node_groups.new(name, 'ShaderNodeTree')
    t["lf_v"] = version
    t.nodes.clear()
    if not t.interface.items_tree:
        kinds = {'F': 'NodeSocketFloat', 'C': 'NodeSocketColor', 'V': 'NodeSocketVector', 'S': 'NodeSocketShader'}
        for d, side in ((ins, 'INPUT'), (outs, 'OUTPUT')):
            for key, spec in d:
                s = t.interface.new_socket(key, in_out=side, socket_type=kinds[spec[0]])
                if side == 'INPUT' and len(spec) > 1:
                    s.default_value = spec[1]
                    if spec[0] == 'F' and len(spec) > 3:
                        s.min_value, s.max_value = spec[2], spec[3]
    net = Net(t)
    gi = net.node('NodeGroupInput')
    return t, net, {s.name: s for s in gi.outputs if s.name}


def _finish(net, **outs):
    o = net.node('NodeGroupOutput')
    for k, v in outs.items():
        net.put(o.inputs[k.replace("_", " ")], v)


def _curve(name, encode):
    t, n, i = _group(name, [("Color", ('C', (0, 0, 0, 1)))], [("Color", ('C',))])
    if n:
        s = n.node('ShaderNodeSeparateColor')
        n.put(s.inputs[0], i["Color"])
        out = []
        for c in s.outputs[:3]:
            c = n.m('MAXIMUM', c, 0)
            if encode:
                low, high = n.mul(c, 12.92), n.sub(n.mul(n.m('POWER', c, 1 / 2.4), 1.055), .055)
                small = n.m('LESS_THAN', c, .0031308)
            else:
                low, high = n.div(c, 12.92), n.m('POWER', n.div(n.add(c, .055), 1.055), 2.4)
                small = n.m('LESS_THAN', c, .04045)
            out.append(n.add(n.mul(low, small), n.mul(high, n.sub(1, small))))
        j = n.node('ShaderNodeCombineColor')
        for k, v in enumerate(out):
            n.put(j.inputs[k], v)
        _finish(n, Color=j.outputs[0])
    return t


def encode(): return _curve("LF Encode sRGB", True)
def decode(): return _curve("LF Decode sRGB", False)


def _stored(n, name, out='Vector'):
    return n.node('ShaderNodeAttribute', attribute_type='GEOMETRY', attribute_name=name).outputs[out]


def layer_group():
    t, n, _ = _group("LF Layer", [], [("UV", ('V',)), ("Position", ('V',)), ("Pixel", ('V',)), ("Fill", ('C',)),
                                      ("Alpha", ('F',)), ("Time", ('F',)), ("Tilt", ('F',))], version=BASE)
    if not n:
        return t

    def attr(name, out='Vector'):
        return n.node('ShaderNodeAttribute', attribute_type='OBJECT', attribute_name=name).outputs[out]
    co = n.node('ShaderNodeTexCoord').outputs['Object']
    # Copies made with nodes remember where their points were on the layer itself, so every copy looks the same.
    was, kept = _stored(n, "lf_at"), _stored(n, "lf_on", 'Fac')
    px = n.v('SCALE', n.v('ADD', n.v('SCALE', co, n.sub(1, kept)), n.v('SCALE', was, kept)), 1 / U)
    size = attr("lf_size")
    w, h, _ = n.split(size)
    x, y, _ = n.split(px)
    uv = n.xyz(n.add(n.div(x, w), .5), n.add(n.div(y, h), .5))
    pos = n.v('SCALE', n.xyz(x, y), n.div(1, n.m('MAXIMUM', n.m('MAXIMUM', w, h), 1)))
    alpha = attr("lf_alpha", 'Fac')
    for name, op in (("lf_min", 'GREATER_THAN'), ("lf_max", 'LESS_THAN')):
        a, b = n.split(co), n.split(attr(name))
        for k in (0, 1):
            alpha = n.mul(alpha, n.m(op, a[k], b[k]))
    alpha = n.mul(alpha, n.sub(1, _stored(n, "lf_less", 'Fac')))
    clock = n.node('ShaderNodeValue', label="Seconds")
    d = clock.outputs[0].driver_add("default_value").driver
    d.type = 'SCRIPTED'
    d.expression = "frame / 24"
    # Changes with the angle you look from, so foil and metal move as the camera does.
    g = n.node('ShaderNodeNewGeometry')
    ix, iy, _ = n.split(g.outputs['Incoming'])
    _finish(n, UV=uv, Position=pos, Pixel=n.xyz(x, y), Fill=attr("lf_fill", 'Color'), Alpha=alpha,
            Time=clock.outputs[0], Tilt=n.add(ix, iy))
    return t


def surface_group(lit, rebuild=False):
    t, n, i = _group("LF Surface", [("Color", ('C', (1, 1, 1, 1))), ("Alpha", ('F', 1.0, 0, 1)),
                                    ("Metallic", ('F', 0.0, 0, 1)), ("Roughness", ('F', .45, 0, 1))],
                     [("Surface", ('S',))], rebuild, BASE)
    if n:
        over = lambda c: n.mix(_stored(n, "lf_overk", 'Fac'), c, _stored(n, "lf_over", 'Color'))
        if lit:
            s = n.node('ShaderNodeBsdfPrincipled')
            n.put(s.inputs['Base Color'], over(n.group(decode(), Color=i["Color"])[0]))
            n.put(s.inputs['Metallic'], i["Metallic"])
            n.put(s.inputs['Roughness'], i["Roughness"])
        else:
            s = n.node('ShaderNodeEmission')
            n.put(s.inputs[0], over(i["Color"]))
        m = n.node('ShaderNodeMixShader')
        n.put(m.inputs[0], i["Alpha"])
        n.put(m.inputs[1], n.node('ShaderNodeBsdfTransparent').outputs[0])
        n.put(m.inputs[2], s.outputs[0])
        _finish(n, Surface=m.outputs[0])
    return t


def set_lit(lit):
    """Rewire the shared surface when the scene switches between flat and lit."""
    t = bpy.data.node_groups.get("LF Surface")
    if t and (bool(t.get("lit", False)) != lit or t.get("lf_v") != BASE):
        surface_group(lit, True)
        t["lit"] = lit
    t = bpy.data.node_groups.get("LF Layer")
    if t and t.get("lf_v") != BASE:         # from a file saved with an older version
        layer_group()


# ---------------------------------------------------------------- presets

def hx(s):
    return geom.to_linear(tuple(int(s[i:i + 2], 16) / 255 for i in (0, 2, 4))) + (1.0,)


def _grain(n, col, px, amount, t=0.0):
    w = n.node('ShaderNodeTexWhiteNoise', noise_dimensions='4D')
    n.put(w.inputs['Vector'], n.v('FLOOR', n.v('SCALE', px, 1.0)))
    n.put(w.inputs['W'], t)
    k = n.mul(n.sub(w.outputs['Value'], .5), n.mul(amount, .5))
    return n.v('ADD', col, n.xyz(k, k, k))


def _warp(n, p, amount, scale, w):
    _, c = n.noise(p, scale, w, 1.0)
    return n.v('ADD', p, n.v('SCALE', n.v('SUBTRACT', c, (.5, .5, .5)), amount))


def flow(n, i, L):
    w = n.mul(L["Time"], n.mul(i["Speed"], .12))
    p = _warp(n, L["Position"], n.mul(i["Swirl"], 1.6), n.mul(i["Scale"], .9), w)
    c = [n.group(encode(), Color=i[f"Color {k}"])[0] for k in "ABCD"]
    col = c[0]
    for k, (a, b) in enumerate(((.40, .60), (.44, .66), (.50, .70))):
        f, _ = n.noise(n.v('ADD', p, (k * 7.3, k * 3.1, 0)), i["Scale"], n.add(w, k * 5.0), 0.0)
        col = n.mix(n.smooth(f, a, b), col, c[k + 1])
    return _grain(n, col, L["Pixel"], i["Grain"]), 0.0, .5


def foil(n, i, L):
    w = n.mul(L["Time"], n.mul(i["Speed"], .1))
    p = _warp(n, L["Position"], n.mul(i["Crinkle"], .9), 2.4, w)
    x, y, _ = n.split(p)
    ph = n.add(n.add(n.mul(n.add(x, n.mul(y, .6)), i["Bands"]), w), n.mul(L["Tilt"], 1.2))
    rgb = [n.add(.5, n.mul(.5, n.m('COSINE', n.mul(n.add(ph, k), math.tau)))) for k in (0, .33, .67)]
    col = n.mix(i["Pastel"], n.xyz(*rgb), (.93, .95, 1.0))
    glint = n.m('POWER', n.add(.5, n.mul(.5, n.m('SINE', n.mul(ph, math.tau * 1.7)))), 10.0)
    col = n.mix(n.mul(glint, .6), col, (1.0, 1.0, 1.0))
    return col, .55, .25


def chrome(n, i, L):
    w = n.mul(L["Time"], n.mul(i["Speed"], .1))
    p = _warp(n, L["Position"], n.mul(i["Melt"], 1.1), i["Scale"], w)
    p = _warp(n, p, n.mul(i["Melt"], .5), n.mul(i["Scale"], 1.7), n.add(w, 9.0))
    _, y, _ = n.split(p)
    f, _ = n.noise(p, i["Scale"], w, 0.0)
    ph = n.add(n.add(n.mul(f, i["Bands"]), n.mul(y, 1.4)), n.mul(L["Tilt"], .8))
    s = n.add(.5, n.mul(.5, n.m('SINE', n.mul(ph, math.tau))))
    dark, light = (n.group(encode(), Color=i[k])[0] for k in ("Shadow", "Light"))
    col = n.mix(n.smooth(s, .05, .8), dark, light)
    col = n.mix(n.m('POWER', s, 14.0), col, (1.0, 1.0, 1.0))
    return col, .9, .2


def grain(n, i, L):
    x, y, _ = n.split(L["Position"])
    a = n.mul(i["Angle"], math.pi / 180)
    d = n.sub(n.mul(x, n.m('SINE', a)), n.mul(y, n.m('COSINE', a)))
    f, _ = n.noise(L["Position"], 1.6, n.mul(L["Time"], n.mul(i["Speed"], .12)), 0.0)
    d = n.add(d, n.mul(n.sub(f, .5), n.mul(i["Wobble"], 1.4)))
    w = n.node('ShaderNodeTexWhiteNoise', noise_dimensions='2D')
    n.put(w.inputs['Vector'], n.v('FLOOR', L["Pixel"]))
    d = n.add(n.add(n.div(d, i["Softness"]), .5), n.mul(n.sub(w.outputs['Value'], .5), i["Grain"]))
    k = n.m('MINIMUM', n.m('MAXIMUM', d, 0), 1)
    A, B = (n.group(encode(), Color=i[c])[0] for c in ("Color A", "Color B"))
    return n.mix(k, A, B), 0.0, .7


def halftone(n, i, L):
    size = n.m('MAXIMUM', i["Dot size"], 1.0)
    x, y, _ = n.split(L["Pixel"])
    r = math.sqrt(.5)       # the screen sits at 45 degrees, as in print
    g = n.v('SCALE', n.xyz(n.mul(n.add(x, y), r), n.mul(n.sub(y, x), r)), n.div(1, size))
    cell = n.v('SUBTRACT', n.v('FRACTION', g), (.5, .5, 0))
    d = n.v('LENGTH', cell)
    f, _ = n.noise(L["Position"], i["Scale"], n.mul(L["Time"], n.mul(i["Speed"], .15)), 0.0)
    _, py, _ = n.split(L["Position"])
    tone = n.smooth(n.sub(n.add(f, i["Amount"]), n.mul(py, .5)), .55, 1.35)
    rad = n.mul(n.m('SQRT', tone), .72)
    edge = n.div(.6, size)
    k = n.smooth(d, n.sub(rad, edge), n.add(rad, edge), 1.0, 0.0)
    paper, ink = (n.group(encode(), Color=i[c])[0] for c in ("Paper", "Ink"))
    return n.mix(k, paper, ink), 0.0, .7


def water(n, i, L):
    w = n.mul(L["Time"], n.mul(i["Speed"], .5))
    p = _warp(n, L["Position"], .35, 3.0, n.mul(w, .4))
    lines = None
    for k in (0, 1):
        v = n.node('ShaderNodeTexVoronoi', voronoi_dimensions='4D', feature='SMOOTH_F1')
        for name, val in (('Vector', n.v('ADD', p, (k * 4.7, k * 2.3, 0))), ('W', n.add(w, k * 3.0)),
                          ('Scale', n.mul(i["Scale"], 1 + k * .45)), ('Smoothness', .35)):
            n.put(v.inputs[name], val)
        c = n.m('POWER', n.m('MINIMUM', n.mul(v.outputs['Distance'], 1.25), 1.0), 3.2)
        lines = c if lines is None else n.m('MAXIMUM', lines, n.mul(c, .75))
    f, _ = n.noise(p, 1.4, n.mul(w, .3), 0.0)
    deep, shallow = (n.group(encode(), Color=i[c])[0] for c in ("Deep", "Shallow"))
    col = n.mix(n.smooth(f, .3, .7), deep, shallow)
    return n.mix(n.mul(lines, i["Light"]), col, (1.0, 1.0, .97)), 0.0, .15


def contour(n, i, L):
    w = n.mul(L["Time"], n.mul(i["Speed"], .08))
    f, _ = n.noise(L["Position"], i["Scale"], w, 1.5, .4)
    bands = n.mul(f, n.mul(i["Lines"], 2.0))
    d = n.m('ABSOLUTE', n.sub(n.m('FRACT', bands), .5))
    # Dividing by the slope keeps the lines the same width on steep and gentle hills.
    e = .004
    fx, _ = n.noise(n.v('ADD', L["Position"], (e, 0, 0)), i["Scale"], w, 1.5, .4)
    fy, _ = n.noise(n.v('ADD', L["Position"], (0, e, 0)), i["Scale"], w, 1.5, .4)
    slope = n.div(n.v('LENGTH', n.xyz(n.sub(fx, f), n.sub(fy, f))), e)
    dist = n.div(d, n.m('MAXIMUM', n.mul(slope, n.mul(i["Lines"], 2.0)), .5))
    k = n.smooth(dist, n.mul(i["Width"], .0010), n.mul(i["Width"], .0030), 1.0, 0.0)
    back, line = (n.group(encode(), Color=i[c])[0] for c in ("Background", "Line"))
    return n.mix(k, back, line), 0.0, .7


F = lambda d, lo, hi: ('F', d, lo, hi)
C = lambda s: ('C', hx(s))
PRESETS = {
    'FLOW': ("Flow", "Soft colors that drift and fold into each other", flow, [
        ("Color A", C("1B1464")), ("Color B", C("F2603C")), ("Color C", C("F7B267")), ("Color D", C("E84A8A")),
        ("Scale", F(1.6, .1, 10)), ("Swirl", F(.6, 0, 2)), ("Grain", F(.12, 0, 1)), ("Speed", F(1, 0, 10))]),
    'FOIL': ("Holographic foil", "Rainbow foil that shifts as the camera moves", foil, [
        ("Bands", F(1.3, .1, 10)), ("Crinkle", F(.5, 0, 2)), ("Pastel", F(.5, 0, 1)), ("Speed", F(1, 0, 10))]),
    'CHROME': ("Liquid chrome", "Molten metal with bright, sliding highlights", chrome, [
        ("Shadow", C("14161C")), ("Light", C("C9D3E0")), ("Scale", F(1.5, .1, 10)), ("Bands", F(2.6, .1, 12)),
        ("Melt", F(.6, 0, 2)), ("Speed", F(1, 0, 10))]),
    'GRAIN': ("Grainy gradient", "A two-color blend with a sprayed texture", grain, [
        ("Color A", C("FF5A36")), ("Color B", C("2B1D8C")), ("Angle", F(20, -360, 360)), ("Softness", F(.8, .02, 3)),
        ("Wobble", F(.4, 0, 2)), ("Grain", F(.45, 0, 2)), ("Speed", F(1, 0, 10))]),
    'HALFTONE': ("Halftone", "Printed dots that grow and shrink", halftone, [
        ("Paper", C("F4EFE6")), ("Ink", C("0F4C45")), ("Dot size", F(9, 1, 100)), ("Amount", F(.4, 0, 1.2)),
        ("Scale", F(2.2, .1, 10)), ("Speed", F(1, 0, 10))]),
    'WATER': ("Water", "Sunlight rippling over a pool", water, [
        ("Deep", C("0B5FA5")), ("Shallow", C("3CC4D6")), ("Scale", F(5, .5, 30)), ("Light", F(.8, 0, 1)),
        ("Speed", F(1, 0, 10))]),
    'CONTOUR': ("Contour lines", "A shifting topographic map", contour, [
        ("Background", C("17211E")), ("Line", C("F7B267")), ("Scale", F(2.2, .1, 10)), ("Lines", F(9, 1, 40)),
        ("Width", F(1, .2, 6)), ("Speed", F(1, 0, 10))]),
    'GLASS': ("Frosted glass", "Blurs whatever is behind the layer", None, [
        ("Tint", C("FFFFFF")), ("Tint amount", F(.28, 0, 1)), ("Blur", F(.75, 0, 1))]),
}


def _preset_group(key):
    title, _, build, ins = PRESETS[key]
    t, n, i = _group(f"LF {title}", ins,
                     [("Surface", ('S',))] + ([("Cycles", ('S',))] if key == 'GLASS' else []))
    if not n:
        return t
    L = {s.name: s for s in n.group(layer_group())}
    if key == 'GLASS':
        coat = n.group(surface_group(bpy.context.scene.lf.lit), Color=n.group(encode(), Color=i["Tint"])[0])[0]
        res = {}
        # EEVEE loses about a tenth of the light in rough refraction and Cycles loses none, so each gets its own.
        for name, gain in (("Surface", 1.115), ("Cycles", 1.0)):
            r = n.node('ShaderNodeBsdfRefraction')
            n.put(r.inputs['Color'], (gain, gain, gain, 1))
            n.put(r.inputs['Roughness'], i["Blur"])
            n.put(r.inputs['IOR'], 1.12)
            m = n.node('ShaderNodeMixShader')
            n.put(m.inputs[0], i["Tint amount"])
            n.put(m.inputs[1], r.outputs[0])
            n.put(m.inputs[2], coat)
            o = n.node('ShaderNodeMixShader')
            n.put(o.inputs[0], L["Alpha"])
            n.put(o.inputs[1], n.node('ShaderNodeBsdfTransparent').outputs[0])
            n.put(o.inputs[2], m.outputs[0])
            res[name] = o.outputs[0]
        _finish(n, **res)
        return t
    col, metal, rough = build(n, i, L)
    _finish(n, Surface=n.group(surface_group(bpy.context.scene.lf.lit), Color=col, Alpha=L["Alpha"], Metallic=metal,
                               Roughness=rough)[0])
    return t


def _blank(name):
    mat = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.node_tree.nodes.clear()
    mat.surface_render_method = 'DITHERED'
    return mat


def _gradient_group(kind):
    """How far along its colors a gradient is, from the place the layer gives it."""
    t, n, _ = _group(f".LF Gradient {kind}", [], [("Along", ('F',)), ("Alpha", ('F',))])
    if not n:
        return t
    L = {s.name: s for s in n.group(layer_group())}
    x, y, _ = n.split(L["Pixel"])
    at = n.xyz(x, y, 1.0)
    u, v = (n.v('DOT_PRODUCT', at, n.node('ShaderNodeAttribute', attribute_type='OBJECT', attribute_name=k).outputs['Vector'])
            for k in ("lf_gu", "lf_gv"))
    if kind == 'RADIAL':
        u = n.v('LENGTH', n.xyz(u, v))
    elif kind == 'DIAMOND':
        u = n.add(n.m('ABSOLUTE', u), n.m('ABSOLUTE', v))
    elif kind == 'ANGULAR':
        u = n.m('FRACT', n.div(n.m('ARCTAN2', v, u), 2 * math.pi))
    _finish(n, Along=u, Alpha=L["Alpha"])
    return t


def gradient(scene, o):
    """The material for a layer's gradient. Layers with the same colors share one."""
    import hashlib
    lf = o.lf
    s = grad.stops(lf, engine.seen(scene, lf))
    name = ".LF Gradient " + hashlib.sha1(repr((lf.grad_type, [(round(p, 4), [round(v, 4) for v in c]) for p, c in s]))
                                          .encode()).hexdigest()[:12]
    mat = bpy.data.materials.get(name)
    if mat:
        return mat
    # Room for more colors than needed, because every new size makes Blender prepare another shader.
    s += [(1.0 if s[-1][0] < 1 else s[-1][0], s[-1][1])] * (next(n for n in (4, 8, 16, 32, 64, 128) if n >= len(s)) - len(s))
    form = f"{lf.grad_type} {len(s)}"
    # While a color is being dragged the same material changes along, instead of leaving a trail of new ones.
    mat = next((m for m in o.data.materials if m and m.get("lf_grad") == form and m.users == 1), None)
    if mat is None:
        mat = _blank(name)
        mat["lf_grad"] = form
        n = Net(mat.node_tree)
        g = n.group(_gradient_group(lf.grad_type))
        col = alpha = None
        for i in range(len(s)):
            if not i:
                a = n.node('ShaderNodeRGB', name="C0")
                b = n.node('ShaderNodeValue', name="A0")
                col, alpha = a.outputs[0], b.outputs[0]
                continue
            k = n.node('ShaderNodeMapRange', name=f"K{i}", clamp=True)
            n.put(k.inputs['Value'], g["Along"])
            c = n.node('ShaderNodeMix', name=f"C{i}", data_type='RGBA', clamp_factor=True)
            n.put(c.inputs[0], k.outputs[0])
            n.put([q for q in c.inputs if q.type == 'RGBA'][0], col)
            f = n.node('ShaderNodeMix', name=f"A{i}", data_type='FLOAT', clamp_factor=True)
            n.put(f.inputs[0], k.outputs[0])
            n.put(f.inputs[2], alpha)
            col, alpha = next(q for q in c.outputs if q.type == 'RGBA'), f.outputs[0]
        set_lit(scene.lf.lit)
        r = n.group(surface_group(scene.lf.lit), Color=col, Alpha=n.mul(alpha, g["Alpha"]))
        bpy.data.node_groups["LF Surface"]["lit"] = scene.lf.lit
        n.t.links.new(r[0], n.node('ShaderNodeOutputMaterial').inputs['Surface'])
    N = mat.node_tree.nodes
    for i, (p, c) in enumerate(s):
        if not i:
            N["C0"].outputs[0].default_value = (*c[:3], 1)
            N["A0"].outputs[0].default_value = c[3]
            continue
        N[f"K{i}"].inputs['From Min'].default_value = s[i - 1][0]
        N[f"K{i}"].inputs['From Max'].default_value = max(p, s[i - 1][0] + 1e-5)
        [q for q in N[f"C{i}"].inputs if q.type == 'RGBA'][1].default_value = (*c[:3], 1)
        N[f"A{i}"].inputs[3].default_value = c[3]
    mat.name = name
    return mat


def make(scene, key):
    set_lit(scene.lf.lit)
    mat = _blank(f"LF {PRESETS[key][0]}")
    mat["lf_preset"] = key
    t = mat.node_tree
    g = t.nodes.new('ShaderNodeGroup')
    g.node_tree = _preset_group(key)
    g.name = "LF Preset"
    g.width = 220
    out = t.nodes.new('ShaderNodeOutputMaterial')
    out.location = (320, 0)
    t.links.new(g.outputs[0], out.inputs['Surface'])
    if key == 'GLASS':
        out.target = 'EEVEE'
        cy = t.nodes.new('ShaderNodeOutputMaterial')
        cy.target, cy.location = 'CYCLES', (320, -140)
        t.links.new(g.outputs["Cycles"], cy.inputs['Surface'])
        mat.use_raytrace_refraction = True
        scene.eevee.use_raytracing = True
    s = bpy.data.node_groups.get("LF Surface")
    if s:
        s["lit"] = scene.lf.lit
    return mat


def make_custom(scene):
    """A starting point for hand-made shaders: layer inputs on the left, surface on the right."""
    set_lit(scene.lf.lit)
    mat = _blank("LF Custom shader")
    mat["lf_preset"] = 'CUSTOM'
    t = mat.node_tree
    a = t.nodes.new('ShaderNodeGroup')
    a.node_tree, a.location, a.width = layer_group(), (-620, 0), 180
    wave = t.nodes.new('ShaderNodeTexNoise')
    wave.location = (-380, 60)
    wave.noise_dimensions = '4D'
    wave.inputs['Scale'].default_value = 3
    mix = t.nodes.new('ShaderNodeMix')
    mix.data_type, mix.location = 'RGBA', (-150, 60)
    b = t.nodes.new('ShaderNodeGroup')
    b.node_tree, b.location, b.width = surface_group(scene.lf.lit), (90, 60), 180
    out = t.nodes.new('ShaderNodeOutputMaterial')
    out.location = (330, 60)
    t.links.new(a.outputs["Position"], wave.inputs['Vector'])
    t.links.new(a.outputs["Time"], wave.inputs['W'])
    t.links.new(wave.outputs[0], mix.inputs[0])
    rgba = [s for s in mix.inputs if s.type == 'RGBA']
    t.links.new(a.outputs["Fill"], rgba[0])
    rgba[1].default_value = (1, 1, 1, 1)
    t.links.new(next(s for s in mix.outputs if s.type == 'RGBA'), b.inputs["Color"])
    t.links.new(a.outputs["Alpha"], b.inputs["Alpha"])
    t.links.new(b.outputs[0], out.inputs['Surface'])
    bpy.data.node_groups["LF Surface"]["lit"] = scene.lf.lit
    return mat


def controls(mat):
    """The sliders and colors to show in the sidebar."""
    n = mat.node_tree.nodes.get("LF Preset") if mat and mat.node_tree else None
    return [s for s in n.inputs if not s.is_linked] if n else []


# ---------------------------------------------------------------- operators

def _targets(ctx):
    return [o for o in ctx.selected_objects if engine.is_layer(o)]


class LF_OT_shader(bpy.types.Operator):
    """Fill the selected layers with a shader"""
    bl_idname = "uxframe.shader"
    bl_label = "Shader fill"
    bl_options = {'REGISTER', 'UNDO'}
    key: EnumProperty(items=[(k, v[0], v[1]) for k, v in PRESETS.items()] +
                      [('CUSTOM', "Your own", "Start a shader of your own, wired to the layer")])

    @classmethod
    def poll(cls, ctx):
        return bool(_targets(ctx))

    @classmethod
    def description(cls, ctx, p):
        return PRESETS[p.key][1] if p.key in PRESETS else "Start a shader of your own, wired to the layer"

    def execute(self, ctx):
        s = ctx.scene
        mat = make_custom(s) if self.key == 'CUSTOM' else make(s, self.key)
        with engine.quiet():
            for o in _targets(ctx):
                o.lf.shader = mat
                o.lf.fill_on = True
                engine._override(o, 'shader')
                # Blur needs distance between the glass and what it blurs. Seen straight on, the gap is invisible.
                if self.key == 'GLASS' and o.lf.lift < 30:
                    o.lf.lift = 40
                    engine._override(o, 'lift')
        engine.refresh(s)
        return {'FINISHED'}


def beside(ctx, kind, o):
    """Open a node editor below the canvas, or use the one that is there."""
    if ctx.screen is None:
        return
    area = next((a for a in ctx.screen.areas if a.type == 'NODE_EDITOR'), None)
    if area is None and ctx.area and ctx.area.type == 'VIEW_3D':
        before = set(ctx.screen.areas)
        bpy.ops.screen.area_split(direction='HORIZONTAL', factor=.4)
        area = min(set(ctx.screen.areas) - before | {ctx.area}, key=lambda a: a.y)
        top = max(set(ctx.screen.areas) - before | {ctx.area}, key=lambda a: a.y)
        from . import ops
        bpy.app.timers.register(lambda: ops.fit(top, [engine.chain(o)[0]]), first_interval=.1)
    if area:
        area.ui_type = kind

        def show():
            r = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if r and area.type == 'NODE_EDITOR':
                with bpy.context.temp_override(window=win, area=area, region=r):
                    bpy.ops.node.view_all()
        win = ctx.window
        bpy.app.timers.register(show, first_interval=.3)


class LF_OT_shader_do(bpy.types.Operator):
    """Work with the layer's shader"""
    bl_idname = "uxframe.shader_do"
    bl_label = "Shader"
    bl_options = {'REGISTER', 'UNDO'}
    act: EnumProperty(items=[('REMOVE', "Remove", ""), ('EDIT', "Edit nodes", ""), ('RESET', "Reset", "")])

    @classmethod
    def poll(cls, ctx):
        return any(o.lf.shader for o in _targets(ctx))

    @classmethod
    def description(cls, ctx, p):
        return {'REMOVE': "Go back to the plain fill", 'EDIT': "Open the shader's nodes beside the canvas",
                'RESET': "Put the sliders and colors back"}[p.act]

    def execute(self, ctx):
        t = [o for o in _targets(ctx) if o.lf.shader]
        if self.act == 'REMOVE':
            with engine.quiet():
                for o in t:
                    if o.lf.shader.get("lf_preset") == 'GLASS' and o.lf.lift == 40:
                        o.lf.lift = 0
                    o.lf.shader = None
                    engine._override(o, 'shader')
            engine.refresh(ctx.scene)
        elif self.act == 'RESET':
            for o in t:
                key = o.lf.shader.get("lf_preset")
                if key in PRESETS:
                    for s in controls(o.lf.shader):
                        s.default_value = dict(PRESETS[key][3])[s.name][1]
        else:
            o = t[0]
            ctx.view_layer.objects.active = o
            o.active_material_index = 2 if o.lf.kind != 'TEXT' else 0
            beside(ctx, 'ShaderNodeTree', o)
        return {'FINISHED'}


_icons = None


SHORT = {'FLOW': "Flow", 'FOIL': "Foil", 'CHROME': "Chrome", 'GRAIN': "Grain", 'HALFTONE': "Halftone", 'WATER': "Water",
         'CONTOUR': "Contour", 'GLASS': "Glass"}


def icon(key):
    return _icons[key].icon_id if _icons and key in _icons else 0


def register():
    global _icons
    if not bpy.app.background:
        _icons = previews.new()
        for k in PRESETS:
            _icons.load(k, os.path.join(os.path.dirname(__file__), "previews", k + ".png"), 'IMAGE')
    bpy.utils.register_class(LF_OT_shader)
    bpy.utils.register_class(LF_OT_shader_do)


def unregister():
    global _icons
    if _icons:
        previews.remove(_icons)
        _icons = None
    bpy.utils.unregister_class(LF_OT_shader_do)
    bpy.utils.unregister_class(LF_OT_shader)
