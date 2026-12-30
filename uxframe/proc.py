"""Procedural layers: ready-made Geometry Nodes setups that a designer can use without opening the node editor, and a
node that hands a layer's outline and settings to setups made by hand.

A ready-made effect belongs to a layer and works on everything in it, so a card repeats with its text and picture. Every
layer inside gets the same setup as a modifier, together with where it sits in the card. The layer's own settings are
the source of truth: the engine writes them into the modifiers on every refresh."""
import math
import bpy
from . import engine, path
from .shaders import Net

U = engine.U
VERSION = 1
MARK = "UXFrame "             # what the names of managed modifiers start with
LAYER = "UXFrame Layer"
OLD = "Layerform "              # the same before the add-on was renamed, in libraries published back then

KINDS = [('NONE', "None", "One layer, once"), ('LINE', "Repeat", "Copies one after another, each a step further"),
         ('GRID', "Grid", "Rows and columns"), ('CIRCLE', "Circle", "Copies around a circle"),
         ('PATH', "Along a path", "Copies that follow another layer's outline"),
         ('SCATTER', "Scatter", "Copies spread over an area, or inside a shape")]
NAMES = {k: MARK + n for k, n, _ in KINDS}
WOBBLE = MARK + "Wobble"
SETTINGS = ('fx', 'fx_n', 'fx_cols', 'fx_rows', 'fx_x', 'fx_y', 'fx_brick', 'fx_turn', 'fx_r', 'fx_arc', 'fx_spin', 'fx_face', 'fx_path',
            'fx_from', 'fx_to', 'fx_shift', 'fx_w', 'fx_h', 'fx_loose', 'fx_size', 'fx_fade', 'fx_tint_on', 'fx_tint', 'fx_rsize',
            'fx_rturn', 'fx_seed', 'fx_show', 'fx_under', 'fx_nodes',
            'wob_on', 'wob', 'wob_scale', 'wob_speed', 'wob_z', 'wob_seed', 'wob_nodes')
NODES = {'fx_nodes', 'wob_nodes'}


# ---------------------------------------------------------------- writing node trees

TYPES = {'G': 'NodeSocketGeometry', 'F': 'NodeSocketFloat', 'I': 'NodeSocketInt', 'B': 'NodeSocketBool', 'V': 'NodeSocketVector',
         'C': 'NodeSocketColor', 'O': 'NodeSocketObject'}


class Geo(Net):
    """Geometry nodes, written as expressions."""

    def geo(self, kind, inputs=(), out=0, **props):
        n = self.node(kind, **props)
        for k, v in dict(inputs).items():
            self.put(n.inputs[k], v)
        return n if out is None else n.outputs[out]

    def put(self, sock, v):
        if isinstance(v, (bpy.types.ID, bool, str)):
            sock.default_value = v
        else:
            super().put(sock, v)

    def index(self): return self.geo('GeometryNodeInputIndex')
    def position(self): return self.geo('GeometryNodeInputPosition')
    def stored(self, name, kind): return self.geo('GeometryNodeInputNamedAttribute', {'Name': name}, data_type=kind)

    def store(self, g, name, kind, v, domain='POINT'):
        return self.geo('GeometryNodeStoreNamedAttribute', {'Geometry': g, 'Name': name, 'Value': v}, data_type=kind, domain=domain)

    def forget(self, g, name): return self.geo('GeometryNodeRemoveAttribute', {'Geometry': g, 'Name': name})

    def join(self, *gs):
        n = self.node('GeometryNodeJoinGeometry')
        for g in gs:
            self.t.links.new(g, n.inputs[0])
        return n.outputs[0]

    def split_by(self, g, sel, domain='POINT'):
        n = self.node('GeometryNodeSeparateGeometry', domain=domain)
        self.put(n.inputs[0], g)
        self.put(n.inputs[1], sel)
        return n.outputs[0], n.outputs[1]

    def more(self, a, b): return self.m('GREATER_THAN', a, b)
    def less(self, a, b): return self.m('LESS_THAN', a, b)
    def inv(self, a): return self.sub(1.0, a)
    def mix_(self, a, b, t): return self.add(a, self.mul(self.sub(b, a), t))

    def dice(self, i, seed, k):
        """An even random number from 0 to 1 for copy i."""
        return self.geo('ShaderNodeTexWhiteNoise', {'Vector': self.xyz(i, seed, float(k))}, out='Value', noise_dimensions='3D')

    def move(self, g, t=None, r=None, s=None):
        return self.geo('GeometryNodeTransform', {k: v for k, v in (('Geometry', g), ('Translation', t), ('Rotation', r), ('Scale', s))
                                                  if v is not None})

    def swap(self, on, a, b, kind='GEOMETRY'):
        """b when on, else a."""
        return self.geo('GeometryNodeSwitch', {'Switch': on, 'False': a, 'True': b}, input_type=kind)


def tidy(t):
    """Lay a tree out from left to right, in the order things happen, with small steps folded up."""
    after = {n: [] for n in t.nodes}
    for k in t.links:
        after[k.from_node].append(k.to_node)
    far = {}

    def steps(n):
        if n not in far:
            far[n] = max((steps(q) + 1 for q in after[n]), default=0)
        return far[n]
    cols = {}
    for n in t.nodes:
        n.select = False
        cols.setdefault(steps(n), []).append(n)
    first = next((n for n in t.nodes if n.type == 'GROUP_INPUT'), None)
    if first:               # the inputs always come first
        cols[far[first]].remove(first)
        cols[max(cols) + 1] = [first]
    at = {}
    for c in sorted(c for c in cols if cols[c]):
        want = {n: sum(at[q] for q in after[n]) / len(after[n]) if after[n] else 0 for n in cols[c]}
        row = sorted(cols[c], key=lambda n: -want[n])
        tall = []
        for n in row:
            if n.bl_idname in {'ShaderNodeMath', 'ShaderNodeVectorMath', 'ShaderNodeCombineXYZ', 'ShaderNodeSeparateXYZ', 'GeometryNodeInputIndex',
                               'GeometryNodeInputPosition', 'GeometryNodeInputNamedAttribute', 'GeometryNodeSwitch'}:
                n.hide = True
                if n.bl_idname == 'GeometryNodeInputNamedAttribute':
                    n.label = n.inputs[0].default_value
            tall.append(50 if n.hide else 120 + 24 * sum(s.enabled and not s.hide for s in (*n.inputs, *n.outputs)))
        y = sum(want.values()) / len(want) + sum(tall) / 2
        for n, h in zip(row, tall):
            y = min(y, want[n] + h / 2) if n is not row[0] else y
            at[n] = y - h / 2
            n.location = (-c * 210, y)
            y -= h


def group(name, ins, outs, hidden=(), build=None):
    """The node group with this name, made or brought up to date if needed. hidden: inputs that the engine fills in."""
    t = bpy.data.node_groups.get(name)
    if t is not None and t.bl_idname == 'GeometryNodeTree' and t.get("lf_v") == VERSION:
        return t
    if t is None or t.bl_idname != 'GeometryNodeTree':
        t = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    t.nodes.clear()
    have = {(s.name, s.in_out) for s in t.interface.items_tree if s.item_type == 'SOCKET'}
    folder = None
    for side, rows in (('OUTPUT', outs), ('INPUT', ins), ('INPUT', hidden)):
        for key, kind, *rest in rows:
            if (key, side) in have:
                continue
            if rows is hidden and folder is None:
                folder = next((s for s in t.interface.items_tree if s.item_type == 'PANEL'), None) or \
                    t.interface.new_panel("Filled in by UXFrame", default_closed=True)
            s = t.interface.new_socket(key, in_out=side, socket_type=TYPES[kind], **({'parent': folder} if rows is hidden else {}))
            if rest and side == 'INPUT':
                s.default_value = rest[0]
                if len(rest) > 1:
                    s.min_value, s.max_value = rest[1], rest[2]
                if len(rest) > 3:
                    s.subtype = rest[3]
    n = Geo(t)
    gi = n.node('NodeGroupInput')
    got = build(n, {s.name: s for s in gi.outputs if s.name})
    go = n.node('NodeGroupOutput')
    for k, v in got.items():
        n.put(go.inputs[k], v)
    t.is_modifier = any(s[0] == "Geometry" for s in outs)
    tidy(t)
    t["lf_v"] = VERSION
    return t


# ---------------------------------------------------------------- the node that reads a layer

def layer_node():
    def build(n, i):
        oi = n.geo('GeometryNodeObjectInfo', {'Object': i["Layer"]}, out=None, transform_space='RELATIVE')
        g = n.join(i["Geometry"], oi.outputs['Geometry'])
        parts = n.node('GeometryNodeSeparateComponents')
        n.put(parts.inputs[0], g)
        dots, body = n.split_by(parts.outputs['Mesh'], n.more(n.stored("lf_line", 'INT'), .5))
        body, _ = n.split_by(body, n.less(n.stored("lf_part", 'INT'), 1.5), 'FACE')
        # The outline travels along as loose points, because a mesh has no curves.
        pts = n.geo('GeometryNodeMeshToPoints', {'Mesh': dots})
        own = n.geo('GeometryNodePointsToCurves', {'Points': pts, 'Curve Group ID': n.stored("lf_line", 'INT'), 'Weight': n.index()})
        sc = n.node('GeometryNodeSetSplineCyclic')
        n.put(sc.inputs['Geometry'], own)
        n.put(sc.inputs['Cyclic'], n.stored("lf_closed", 'BOOLEAN'))
        own = sc.outputs[0]
        # Text and ordinary meshes: walk around the edges that have a face on one side only.
        one = n.geo('GeometryNodeMergeByDistance', {'Geometry': body, 'Distance': 1e-5})
        rim = n.geo('GeometryNodeInputMeshEdgeNeighbors')
        rim = n.geo('GeometryNodeMeshToCurve', {'Mesh': one, 'Selection': n.m('COMPARE', rim, 1.0, .1)})
        size = n.node('GeometryNodeAttributeDomainSize', component='MESH')
        n.put(size.inputs[0], dots)
        known = n.more(size.outputs[0], .5)
        line = n.join(n.swap(known, rim, own), parts.outputs['Curve'])

        def first(name, kind):
            s = n.node('GeometryNodeSampleIndex', data_type=kind, domain='POINT')
            n.put(s.inputs['Geometry'], dots)
            n.put(s.inputs['Value'], n.stored(name, kind))
            return s.outputs[0]
        w, h, r = n.split(first("lf_size", 'FLOAT_VECTOR'))
        box = n.node('GeometryNodeBoundBox')
        n.put(box.inputs[0], n.join(body, parts.outputs['Curve']))
        bw, bh, _ = n.split(n.v('SUBTRACT', box.outputs['Max'], box.outputs['Min']))
        return {"Geometry": body, "Outline": line, "Width": n.swap(known, bw, w, 'FLOAT'), "Height": n.swap(known, bh, h, 'FLOAT'),
                "Radius": r, "Color": first("lf_color", 'FLOAT_COLOR'), "Order": first("lf_order", 'INT')}
    return group(LAYER, [("Geometry", 'G'), ("Layer", 'O')],
                 [("Geometry", 'G'), ("Outline", 'G'), ("Width", 'F'), ("Height", 'F'), ("Radius", 'F'), ("Color", 'C'), ("Order", 'I')],
                 build=build)


# ---------------------------------------------------------------- arrangements

PLACE = [("Place", 'V', (0, 0, 0)), ("Place turn", 'F', 0.0), ("Place size", 'F', 1.0), ("Rise", 'F', .001), ("Squash", 'F', 1.0)]
LOOK = [("Size at end", 'F', 1.0, 0, 10), ("Opacity at end", 'F', 1.0, 0, 1), ("Tint", 'C', (1, 1, 1, 0)), ("Tint amount", 'F', 0.0, 0, 1),
        ("Random size", 'F', 0.0, 0, 1), ("Random turn", 'F', 0.0, 0, 7), ("Seed", 'I', 0), ("Show", 'F', 1.0, 0, 1),
        ("First on top", 'B', False)]


def _to(n, i, g):
    """From the layer's own space to that of the layer the effect belongs to."""
    k = i["Place size"]
    return n.move(g, i["Place"], n.xyz(0.0, 0.0, i["Place turn"]), n.xyz(k, k, k))


def _back(n, i, g):
    g = n.move(g, n.v('SCALE', i["Place"], -1.0))
    k = n.div(1.0, i["Place size"])
    # Turn first, then size: both around the same middle and the size is even, so the order doesn't matter.
    return n.move(g, None, n.xyz(0.0, 0.0, n.mul(i["Place turn"], -1.0)), n.xyz(k, k, k))


def _keep(n, g):
    """Remember where every point was, so gradients and shaders repeat with the copies."""
    was = n.more(n.stored("lf_on", 'FLOAT'), .5)
    at = n.swap(was, n.position(), n.stored("lf_at", 'FLOAT_VECTOR'), 'VECTOR')
    return n.store(n.store(g, "lf_at", 'FLOAT_VECTOR', at), "lf_on", 'FLOAT', 1.0)


def copies():
    """What all arrangements share: put a copy on every point and vary them."""
    def build(n, i):
        dots, body = n.split_by(i["Geometry"], n.more(n.stored("lf_line", 'INT'), .5))
        body = _to(n, i, _keep(n, body))
        num, count, seed = i["Number"], i["Count"], i["Seed"]
        t = n.div(num, n.m('MAXIMUM', n.sub(count, 1.0), 1.0))
        # The last few copies grow in together, which looks smoother than popping in one by one.
        soft = n.m('MINIMUM', count, 3.0)
        come = n.m('MULTIPLY', n.div(n.sub(n.mul(i["Show"], n.add(count, n.sub(soft, 1.0))), num), soft), 1.0, clamp=True)
        come = n.mul(n.mul(come, come), n.sub(3.0, n.mul(come, 2.0)))
        size = n.mul(n.mul(n.mix_(1.0, i["Size at end"], t), come), n.inv(n.mul(i["Random size"], n.dice(num, seed, 3))))
        turn = n.add(i["Turn"], n.mul(i["Random turn"], n.sub(n.mul(n.dice(num, seed, 4), 2.0), 1.0)))
        up = n.mul(n.index(), i["Rise"])
        pts = n.geo('GeometryNodeSetPosition', {'Geometry': i["Points"], 'Offset': n.xyz(0.0, 0.0, up)})
        body = n.move(body, None, None, n.xyz(1.0, 1.0, i["Squash"]))
        ip = n.geo('GeometryNodeInstanceOnPoints', {'Points': pts, 'Instance': body, 'Rotation': n.xyz(0.0, 0.0, turn),
                                                    'Scale': n.xyz(size, size, 1.0)})
        ip = n.store(ip, "lf_new1", 'FLOAT', n.mul(n.inv(i["Opacity at end"]), t), 'INSTANCE')
        ip = n.store(ip, "lf_new2", 'FLOAT', n.mul(i["Tint amount"], t), 'INSTANCE')
        g = n.geo('GeometryNodeRealizeInstances', {'Geometry': ip})
        # Copies of copies: fading and tinting add up.
        less = n.inv(n.mul(n.inv(n.stored("lf_less", 'FLOAT')), n.inv(n.stored("lf_new1", 'FLOAT'))))
        g = n.store(g, "lf_less", 'FLOAT', less)
        a1, a2 = n.stored("lf_overk", 'FLOAT'), n.stored("lf_new2", 'FLOAT')
        k = n.inv(n.mul(n.inv(a1), n.inv(a2)))
        c1 = n.v('SCALE', n.stored("lf_over", 'FLOAT_VECTOR'), n.mul(a1, n.inv(a2)))
        c = n.v('SCALE', n.v('ADD', c1, n.v('SCALE', i["Tint"], a2)), n.div(1.0, n.m('MAXIMUM', k, 1e-5)))
        g = n.store(g, "lf_over", 'FLOAT_VECTOR', c)
        g = n.store(g, "lf_overk", 'FLOAT', k)
        g = n.forget(n.forget(g, "lf_new1"), "lf_new2")
        return {"Geometry": n.join(dots, _back(n, i, g))}
    return group("UXFrame Copies", [("Geometry", 'G'), ("Points", 'G'), ("Turn", 'F', 0.0), ("Number", 'F', 0.0), ("Count", 'F', 1.0)] + LOOK,
                 [("Geometry", 'G')], PLACE, build)


def _finish(n, i, pts, turn, num, count):
    got = {"Geometry": i["Geometry"], "Points": pts, "Turn": turn, "Number": num, "Count": count}
    got.update((k[0], i[k[0]]) for k in LOOK + PLACE)
    g = n.node('GeometryNodeGroup', node_tree=copies())
    for k, v in got.items():
        n.put(g.inputs[k], v)
    return {"Geometry": g.outputs[0]}


def _points(n, count, pos=None):
    return n.geo('GeometryNodePoints', {'Count': count, **({'Position': pos} if pos else {})})


def _number(n, i, count):
    """The number of a copy. Counted backwards when the first one belongs on top, because later copies cover earlier ones."""
    return n.swap(i["First on top"], n.index(), n.sub(n.sub(count, 1.0), n.index()), 'FLOAT')


def _line(n, i):
    num = _number(n, i, i["Count"])
    pts = _points(n, i["Count"], n.xyz(n.mul(num, i["Distance X"]), n.mul(num, i["Distance Y"])))
    return _finish(n, i, pts, n.mul(num, i["Turn each"]), num, i["Count"])


def _grid(n, i):
    cols = n.m('MAXIMUM', i["Columns"], 1.0)
    count = n.mul(cols, i["Rows"])
    num = _number(n, i, count)
    row = n.m('FLOOR', n.div(n.add(num, .01), cols))
    col = n.sub(num, n.mul(row, cols))
    odd = n.m('MODULO', row, 2.0)
    pts = _points(n, count, n.xyz(n.mul(n.add(col, n.mul(odd, i["Shift every other row"])), i["Distance X"]), n.mul(row, i["Distance Y"])))
    return _finish(n, i, pts, 0.0, num, count)


def _circle(n, i):
    count = i["Count"]
    num = _number(n, i, count)
    full = n.more(n.m('ABSOLUTE', i["Angle"]), 2 * math.pi - 1e-3)
    a = n.div(n.mul(num, i["Angle"]), n.m('MAXIMUM', n.sub(count, n.inv(full)), 1.0))
    a = n.add(a, i["Start"])                    # clockwise from the top
    pts = _points(n, count, n.xyz(n.mul(n.m('SINE', a), i["Radius"]), n.mul(n.m('COSINE', a), i["Radius"])))
    return _finish(n, i, pts, n.mul(n.mul(a, -1.0), i["Follow"]), num, count)


def _reader(n, i, obj):
    g = n.node('GeometryNodeGroup', node_tree=layer_node())
    n.put(g.inputs["Layer"], obj)
    return g


def _path(n, i):
    count = i["Count"]
    num = _number(n, i, count)
    line = _to(n, i, _reader(n, i, i["Path"]).outputs["Outline"])
    span = n.sub(i["To"], i["From"])
    whole = n.more(n.m('ABSOLUTE', span), .999)
    loop = n.mul(i["Closed"], whole)            # the last copy on a whole ring would sit on the first
    at = n.div(n.mul(num, span), n.m('MAXIMUM', n.sub(count, n.inv(loop)), 1.0))
    at = n.add(n.add(at, i["From"]), i["Along"])
    out = n.m('ADD', n.more(at, 1.00001), n.less(at, 0.0), clamp=True)          # past the end, start again
    at = n.mix_(at, n.m('FRACT', at), out)
    s = n.node('GeometryNodeSampleCurve', mode='FACTOR', use_all_curves=True)
    n.put(s.inputs['Curves'], line)
    n.put(s.inputs['Factor'], at)
    x, y, _ = n.split(s.outputs['Position'])
    dx, dy, _ = n.split(s.outputs['Tangent'])
    pts = _points(n, count)
    # The turn has to be looked up at the points, not at the copies, so it travels as an attribute.
    pts = n.store(pts, "lf_turn", 'FLOAT', n.mul(n.m('ARCTAN2', dy, dx), i["Follow"]))
    pts = n.geo('GeometryNodeSetPosition', {'Geometry': pts, 'Position': n.xyz(x, y)})
    size = n.node('GeometryNodeAttributeDomainSize', component='CURVE')
    n.put(size.inputs[0], line)
    pts, _ = n.split_by(pts, n.more(size.outputs['Spline Count'], .5))          # no path, no copies
    return _finish(n, i, pts, n.stored("lf_turn", 'FLOAT'), num, count)


def _scatter(n, i):
    count, seed = i["Count"], i["Seed"]
    shape = _to(n, i, _reader(n, i, i["Inside"]).outputs["Geometry"])
    size = n.node('GeometryNodeAttributeDomainSize', component='MESH')
    n.put(size.inputs[0], shape)
    has = n.more(size.outputs['Face Count'], .5)
    box = n.node('GeometryNodeBoundBox')
    n.put(box.inputs[0], shape)
    half = n.xyz(n.div(i["Width"], 2.0), n.div(i["Height"], 2.0))
    lo = n.swap(has, n.v('SCALE', half, -1.0), box.outputs['Min'], 'VECTOR')
    hi = n.swap(has, half, box.outputs['Max'], 'VECTOR')
    # Evenly spread places that never line up, loosened by chance. A shape gets spares, as many fall outside it.
    k = n.index()
    even = [n.m('FRACT', n.add(n.mul(n.add(k, 1.0), g), n.mul(seed, h))) for g, h in ((.7548776662, .381), (.5698402910, .727))]
    any_ = [n.dice(k, seed, 1), n.dice(k, seed, 2)]
    x0, y0, _ = n.split(lo)
    x1, y1, _ = n.split(hi)
    room = n.div(n.mul(i["Looseness"], 1.6), n.m('SQRT', n.m('MAXIMUM', count, 1.0)))         # about the distance between two of them
    x, y = (n.mix_(a, b, n.m('FRACT', n.add(e, n.mul(n.sub(r, .5), room)))) for a, b, e, r in ((x0, x1, even[0], any_[0]), (y0, y1, even[1], any_[1])))
    many = n.swap(has, count, n.m('MINIMUM', n.add(n.mul(count, 12.0), 100.0), 40000.0), 'FLOAT')
    pts = _points(n, many, n.xyz(x, y))
    ray = n.node('GeometryNodeRaycast')
    n.put(ray.inputs['Target Geometry'], shape)
    n.put(ray.inputs['Source Position'], n.v('ADD', n.position(), (0, 0, 1000.0)))
    n.put(ray.inputs['Ray Direction'], (0, 0, -1.0))
    n.put(ray.inputs['Ray Length'], 5000.0)
    pts, _ = n.split_by(pts, n.m('MAXIMUM', n.inv(n.mul(has, 1.0)), ray.outputs['Is Hit']))
    pts, _ = n.split_by(pts, n.less(n.index(), count))
    return _finish(n, i, pts, 0.0, _number(n, i, count), count)


LEN = (-1e4, 1e4, 'DISTANCE')
OWN = {
    'LINE': (_line, [("Count", 'I', 5, 0, 5000), ("Distance X", 'F', 1.0, *LEN), ("Distance Y", 'F', 0.0, *LEN), ("Turn each", 'F', 0.0, -100, 100, 'ANGLE')]),
    'GRID': (_grid, [("Columns", 'I', 4, 1, 500), ("Rows", 'I', 3, 0, 500), ("Distance X", 'F', 1.0, *LEN), ("Distance Y", 'F', -1.0, *LEN),
                     ("Shift every other row", 'F', 0.0, -1, 1)]),
    'CIRCLE': (_circle, [("Count", 'I', 12, 0, 5000), ("Radius", 'F', 2.0, *LEN), ("Angle", 'F', 2 * math.pi, -100, 100, 'ANGLE'),
                         ("Start", 'F', 0.0, -1e4, 1e4, 'ANGLE'), ("Follow", 'F', 1.0, 0, 1)]),
    'PATH': (_path, [("Path", 'O'), ("Count", 'I', 12, 0, 5000), ("From", 'F', 0.0, 0, 1), ("To", 'F', 1.0, 0, 1), ("Along", 'F', 0.0, -1e4, 1e4),
                     ("Follow", 'F', 1.0, 0, 1)]),
    'SCATTER': (_scatter, [("Inside", 'O'), ("Count", 'I', 40, 0, 5000), ("Width", 'F', 4.0, *LEN), ("Height", 'F', 4.0, *LEN),
                           ("Looseness", 'F', .5, 0, 1)])}


def arrangement(kind):
    build, ins = OWN[kind]
    extra = [("Closed", 'F', 0.0)] if kind == 'PATH' else []
    t = group(NAMES[kind], [("Geometry", 'G')] + ins + LOOK, [("Geometry", 'G')], PLACE + extra, build)
    t["lf_kind"] = kind
    return t


def wobble():
    def build(n, i):
        dots, body = n.split_by(i["Geometry"], n.more(n.stored("lf_line", 'INT'), .5))
        body = _to(n, i, _keep(n, body))
        body = n.geo('GeometryNodeSubdivideMesh', {'Mesh': body, 'Level': i["Detail"]})
        x, y, _ = n.split(n.position())
        clock = n.geo('GeometryNodeInputSceneTime', out='Seconds')
        w = n.add(n.mul(clock, i["Speed"]), n.mul(i["Seed"], 7.31))
        # Flat noise, so layers on top of each other move together.
        noise = n.geo('ShaderNodeTexNoise', {'Vector': n.xyz(x, y), 'W': w, 'Scale': n.div(1.0, n.m('MAXIMUM', i["Scale"], 1e-4)), 'Detail': 0.0},
                      out='Color', noise_dimensions='4D')
        dx, dy, dz = n.split(n.v('SUBTRACT', noise, (.5, .5, .5)))
        # The noise rarely gets far from its middle, so this makes "Strength" about the distance things really move.
        off = n.xyz(n.mul(n.mul(dx, 4.0), i["Strength"]), n.mul(n.mul(dy, 4.0), i["Strength"]), n.mul(n.mul(n.add(dz, .25), 4.0), i["Waves"]))
        body = n.geo('GeometryNodeSetPosition', {'Geometry': body, 'Offset': off})
        return {"Geometry": n.join(dots, _back(n, i, body))}
    t = group(WOBBLE, [("Geometry", 'G'), ("Strength", 'F', .1, *LEN), ("Scale", 'F', 1.0, 0, 1e4, 'DISTANCE'), ("Speed", 'F', .5, -100, 100),
                       ("Waves", 'F', 0.0, *LEN), ("Seed", 'I', 0)], [("Geometry", 'G')], PLACE[:3] + [("Detail", 'I', 0, 0, 11)], build)
    t["lf_kind"] = 'WOBBLE'
    return t


# ---------------------------------------------------------------- modifiers

def _extras(o, t, vals):
    """Inputs somebody added to their own version of an effect. They are set on the layer the effect belongs to."""
    return {n: k for n, k in ids(t).items() if n not in vals and n != "Geometry" and t.get("lf_v") is None}


def ids(t):
    return {s.name: s.identifier for s in t.interface.items_tree if s.item_type == 'SOCKET' and s.in_out == 'INPUT'}


def read(mod, key):
    if hasattr(mod, "properties"):
        s = getattr(mod.properties.inputs, key, None)
        return getattr(s, "value", None)
    return mod.get(key)


def write(mod, key, v):
    """Set an input of a Geometry Nodes modifier. Where it is kept changed in Blender 5.2. Returns whether it was different."""
    old = read(mod, key)
    if isinstance(old, bpy.types.ID) or isinstance(v, bpy.types.ID) or v is None:
        same = old == v
    elif hasattr(old, "__len__"):
        same = len(old) == len(v) and all(abs(a - b) < 1e-7 for a, b in zip(old, v))
    else:
        same = old is not None and abs(old - v) < 1e-7
    if same:
        return False
    if hasattr(mod, "properties"):
        getattr(mod.properties.inputs, key).value = v
    elif v is None:
        if key in mod:
            del mod[key]
            mod.node_group = mod.node_group         # puts the empty input back
    else:
        mod[key] = v
    return True


def managed(o):
    return [m for m in o.modifiers if m.name.startswith((MARK, OLD))]


def yours(o):
    """Modifiers somebody added by hand."""
    return [m for m in o.modifiers if not m.name.startswith((MARK, OLD))]


def working(o):
    """Is there a modifier of the person's own that changes the layer's shape?"""
    return any(m.show_viewport or m.show_render for m in yours(o))


def on(lf):
    return lf.fx != 'NONE' or lf.wob_on


def pile(n, high):
    """How many layer steps all copies take together. Large piles are pressed flatter, so they don't float in 3D."""
    return min(n * high, max(60, n * high * .1))


def number(lf):
    """How many copies a layer has."""
    if lf.fx == 'NONE' or lf.fx == 'PATH' and guide(lf.id_data) is None:
        return 1
    return max(1, lf.fx_cols * lf.fx_rows if lf.fx == 'GRID' else lf.fx_n)


def guide(o):
    """The layer that copies follow or fill. Inside an instance, that's the instance's own copy of it."""
    g = o.lf.fx_path
    if g is None or g == o or not g.users_scene:
        return None
    if not engine.is_layer(g):
        return g if g.type in {'CURVE', 'MESH', 'FONT', 'CURVES'} else None
    for r in reversed(engine.chain(o)):
        if r.lf.component is None:
            continue
        for q in engine.subtree(r):
            s = q
            while s is not None:
                if s == g:
                    return q
                s = s.lf.src
    return g


def closed(g):
    if g is None:
        return False
    if not engine.is_layer(g):
        return g.type != 'CURVE' or all(s.use_cyclic_u for s in g.data.splines)
    return g.lf.kind != 'VECTOR' or all(c for c, _ in path.parse(engine.path_now(g.lf)[0]))


def values(scene, o, n, high, deep):
    """What a layer's settings mean in Blender's units. high: how many layer steps one copy takes. deep: does it have depth?"""
    lf, r = o.lf, math.radians
    squash = pile(n, high) / max(1, n * high)
    v = {"Rise": high * engine.STEP * squash, "Squash": 1.0 if deep else squash, "Size at end": lf.fx_size / 100, "Opacity at end": lf.fx_fade / 100,
         "Tint": (*engine.tone(scene, lf.fx_tint), 1.0), "Tint amount": lf.fx_tint[3] if lf.fx_tint_on else 0.0, "Random size": lf.fx_rsize / 100,
         "Random turn": r(lf.fx_rturn), "Seed": lf.fx_seed, "Show": lf.fx_show / 100, "First on top": lf.fx_under, "Count": lf.fx_n,
         "Distance X": lf.fx_x * U, "Distance Y": -lf.fx_y * U, "Follow": float(lf.fx_face)}
    if lf.fx == 'LINE':
        v.update({"Turn each": -r(lf.fx_turn)})
    elif lf.fx == 'GRID':
        v.update({"Columns": lf.fx_cols, "Rows": lf.fx_rows, "Shift every other row": lf.fx_brick / 100})
    elif lf.fx == 'CIRCLE':
        v.update({"Radius": lf.fx_r * U, "Angle": r(lf.fx_arc), "Start": r(lf.fx_spin)})
    elif lf.fx == 'PATH':
        g = guide(o)
        v.update({"Path": g, "Closed": float(closed(g)), "From": lf.fx_from / 100, "To": lf.fx_to / 100, "Along": lf.fx_shift / 100})
    elif lf.fx == 'SCATTER':
        v.update({"Inside": guide(o), "Width": lf.fx_w * U, "Height": lf.fx_h * U, "Looseness": lf.fx_loose / 100})
    return v


def _detail(o, step, copies_):
    """How finely a layer has to be divided to bend smoothly."""
    lf = o.lf
    if lf.kind == 'TEXT':
        long, faces = lf.size * U * .5, 60 * max(1, len(lf.text)) * (4 if lf.depth else 1)
    else:
        me = o.data
        if not len(me.polygons):
            return 0
        import numpy as np
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        e = np.empty(len(me.edges) * 2, np.int32)
        me.edges.foreach_get("vertices", e)
        long = float(np.linalg.norm(co[e[::2]] - co[e[1::2]], axis=1).max())
        faces = len(me.loops) / 3
    level = max(0, math.ceil(math.log2(max(1.0, long / max(step, .02)))))
    room = 150000 / max(1, faces * copies_)
    return min(level, 9, max(0, int(math.log(max(1, room), 4))))


class Pass(list):
    """Goes along while an artboard is built. The first item counts layers; the rest collects what effects need."""

    def __init__(self, read_):
        super().__init__([0])
        self.reading = read_
        self.todo, self.size = [], {}


def reading():
    """Does anything want to know outlines?"""
    t = bpy.data.node_groups.get(LAYER)
    return t is not None and t.users > 0


def wanted(m):
    return reading() or any(o.lf.fx in {'PATH', 'SCATTER'} for o in engine.walk(m))


def enter(o, stack):
    """The effects that work on a layer, outermost first: [(owner, place, turn, size)]."""
    x, y, z = o.location
    t, s = o.rotation_euler.z, o.scale.x
    out = []
    for g, (gx, gy, gz), gt, gs in stack:
        c, q = math.cos(gt) * gs, math.sin(gt) * gs
        out.append((g, (gx + x * c - y * q, gy + x * q + y * c, gz + z * gs), gt + t, gs * s))
    if on(o.lf):
        out.append((o, (0.0, 0.0, 0.0), 0.0, 1.0))
    return out


def apply(scene, o, stack, sizes):
    """Give a layer the modifiers of all effects that work on it."""
    want, lead = [], []
    many = 1
    for g, at, turn, size in reversed(stack):
        n, high, deep = sizes[g]
        where = {"Place": at, "Place turn": turn, "Place size": size}
        inner = "" if g == o else f" of {engine.title(g)}"
        if g.lf.fx != 'NONE' and not (g.lf.fx == 'PATH' and guide(g) is None) and not (g.lf.fx in {'PATH', 'SCATTER'} and guide(g) is not None and guide(g) in engine.chain(o)):
            mine = g.lf.fx_nodes
            t = mine if mine and mine.get("lf_kind") == g.lf.fx else arrangement(g.lf.fx)
            want.append((MARK + dict((k, v) for k, v, _ in KINDS)[g.lf.fx] + inner, t, {**values(scene, g, n, high, deep), **where}))
            lead.append(g)
            many *= n
        if g.lf.wob_on:
            lf = g.lf
            step = lf.wob_scale * U / 5
            t = lf.wob_nodes if lf.wob_nodes and lf.wob_nodes.get("lf_kind") == 'WOBBLE' else wobble()
            lead.append(g)
            want.append((WOBBLE + inner, t, {"Strength": lf.wob * U, "Scale": lf.wob_scale * U, "Speed": lf.wob_speed, "Waves": lf.wob_z * U,
                                             "Seed": lf.wob_seed, "Detail": _detail(o, step / max(size, .01), many), **where}))
    have = managed(o)
    for m in have[len(want):]:
        o.modifiers.remove(m)
    hit = False
    for i, (name, t, vals) in enumerate(want):
        m = have[i] if i < len(have) else o.modifiers.new(MARK + str(i), 'NODES')
        if m.node_group != t:
            m.node_group = t
        if not m.name.startswith(name):
            m.name = name
        if m.show_expanded and i >= len(have):
            m.show_expanded = False
        known = ids(t)
        for k, v in vals.items():
            if k in known:
                hit = write(m, known[k], v) or hit
        g = lead[i]
        if g != o and t.get("lf_v") is None:
            mine = next((q for q in managed(g) if q.node_group == t), None)
            for k in _extras(o, t, vals).values() if mine else ():
                v = read(mine, k)
                if v is not None:
                    hit = write(m, k, tuple(v) if hasattr(v, "__len__") and not isinstance(v, str) else v) or hit
    if hit:
        o.update_tag()


def finish(scene, p):
    for o, stack in p.todo:
        if stack or o.modifiers:
            apply(scene, o, stack, p.size)


# ---------------------------------------------------------------- the person's own modifiers

def _inputs(m):
    return ids(m.node_group).values() if m.type == 'NODES' and m.node_group else ()


def follow(a, b, swap=None):
    """Give b the modifiers that were added to a by hand. swap: finds the copy of an object that a modifier refers to."""
    src, dst = yours(a), yours(b)
    if not src and not b.get("lf_mods"):
        return
    names = [m.name for m in src]
    for m in dst:
        if m.name not in names:
            b.modifiers.remove(m)
    change = False
    for m in src:
        n = b.modifiers.get(m.name)
        if n is not None and n.type != m.type:
            b.modifiers.remove(n)
            n = None
        if n is None:
            n = b.modifiers.new(m.name, m.type)
            change = True
        for p in m.bl_rna.properties:
            k = p.identifier
            if p.is_readonly or k in {'name', 'rna_type', 'is_active', 'persistent_uid', 'show_expanded', 'show_in_editmode', 'execution_time'}:
                continue
            try:
                v, old = getattr(m, k), getattr(n, k)
                v = swap(v) if swap and isinstance(v, bpy.types.Object) else v
                if (tuple(v) != tuple(old)) if getattr(p, "is_array", False) else v != old:
                    setattr(n, k, v)
                    change = True
            except (AttributeError, TypeError, ValueError):
                pass
        for k in _inputs(m):
            v = read(m, k)
            if v is not None and not isinstance(v, bpy.types.bpy_struct) or isinstance(v, bpy.types.ID):
                v = swap(v) if swap and isinstance(v, bpy.types.Object) else v
                change = write(n, k, v if isinstance(v, bpy.types.ID) or not hasattr(v, "__len__") or isinstance(v, str) else tuple(v)) or change
    mine = names + [m.name for m in managed(b)]
    if [m.name for m in b.modifiers] != mine:
        for i, name in enumerate(mine):
            b.modifiers.move(b.modifiers.find(name), i)
    b["lf_mods"] = len(names)
    if change:
        b.update_tag()


def owner(o):
    """The outermost layer whose effect works on this one, or None."""
    return next((p for p in engine.chain(o) if on(p.lf)), None)


def flat(o):
    """How a layer has to be exported when code can't describe it. ALL: the layer with everything in it becomes a picture,
    OWN: only its own surface."""
    return 'ALL' if on(o.lf) else 'OWN' if working(o) else None


USES = {'LINE': ('fx_n', 'fx_x', 'fx_y', 'fx_turn'), 'GRID': ('fx_cols', 'fx_rows', 'fx_x', 'fx_y', 'fx_brick'),
        'CIRCLE': ('fx_n', 'fx_r', 'fx_arc', 'fx_spin'), 'PATH': ('fx_n', 'fx_from', 'fx_to', 'fx_shift'),
        'SCATTER': ('fx_n', 'fx_w', 'fx_h', 'fx_loose'), 'NONE': ()}


def used(lf, names):
    """The settings among these that do something for this layer."""
    every = {n for v in USES.values() for n in v}
    mine = set(USES[lf.fx]) - ({'fx_w', 'fx_h'} if lf.fx_path else set())
    look = {'fx_size', 'fx_fade', 'fx_rsize', 'fx_rturn', 'fx_show'} | ({'fx_tint'} if lf.fx_tint_on else set())
    return [n for n in names if not (n in every and n not in mine or n in look | {'fx_tint'} and (lf.fx == 'NONE' or n not in look)
                                     or n.startswith('wob') and not lf.wob_on)]
