import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       IntProperty, PointerProperty, StringProperty)
from . import engine, grad, proc

KINDS = [('NONE', "None", ""), ('FRAME', "Frame", ""), ('RECT', "Rectangle", ""), ('ELLIPSE', "Ellipse", ""),
         ('TEXT', "Text", ""), ('VECTOR', "Path", "")]
SIZING = [('FIXED', "Fixed", "Keep the size you set"), ('HUG', "Hug", "Shrink to fit the content"),
          ('FILL', "Fill", "Grow to fill the auto layout parent")]
CON_X = [('START', "Left", ""), ('END', "Right", ""), ('CENTER', "Center", ""), ('STRETCH', "Left and right", ""),
         ('SCALE', "Scale", "")]
CON_Y = [('START', "Top", ""), ('END', "Bottom", ""), ('CENTER', "Center", ""), ('STRETCH', "Top and bottom", ""),
         ('SCALE', "Scale", "")]


ROLES = [('AUTO', "Automatic", "Worked out from the layer's name, content and link"),
         ('BUTTON', "Button", ""), ('LINK', "Link", ""), ('INPUT', "Text field", "The text becomes the placeholder"),
         ('AREA', "Long text field", ""), ('FORM', "Form", "Groups fields with the button that sends them"),
         ('H1', "Heading 1", "The page's title. Use one per page"), ('H2', "Heading 2", ""), ('H3', "Heading 3", ""),
         ('P', "Paragraph", ""), ('NAV', "Navigation", ""), ('HEADER', "Header", ""), ('MAIN', "Main content", ""),
         ('SECTION', "Section", ""), ('FOOTER', "Footer", ""), ('DIV', "Plain box", "")]
ACTS = [('NONE', "Do nothing", ""), ('PAGE', "Go to page", ""), ('URL', "Open address", ""),
        ('SCROLL', "Scroll to layer", ""), ('TOGGLE', "Open or close layer", "For menus, dialogs and answers")]
FIELDS = [('text', "Text", ""), ('email', "Email", ""), ('password', "Password", ""), ('search', "Search", ""),
          ('tel', "Phone", ""), ('number', "Number", ""), ('date', "Date", ""), ('url', "Web address", "")]


OPS = [('NONE', "None", ""), ('UNION', "Union", "Melt the shapes into one"),
       ('SUBTRACT', "Subtract", "Cut the upper shapes out of the lowest one"),
       ('INTERSECT', "Intersect", "Keep only where all shapes overlap"),
       ('EXCLUDE', "Exclude", "Keep everything except the overlaps")]
STOPS = 10          # colors between the first and last that the sidebar can show


def _parts():
    from . import parts
    return parts


_choices = {}       # Blender needs the texts of a menu to stay in memory


def _axis(i, what):
    """The i-th variant property. PICK: an instance's choice, VALUE: a variant's own value, NAME: what it is called."""
    def comp(self):
        o = self.id_data
        return o if what != 'PICK' else engine.component_of(o)

    def items(self, ctx):
        p, c = _parts(), comp(self)
        s = p.set_of(c)
        ax = list(p.axes(s).items()) if s else []
        out = [(v, v, "", n) for n, v in enumerate(ax[i][1])] if i < len(ax) else [('NONE', "None", "", 0)]
        _choices[self.id_data.name, i] = out
        return out

    def get(self):
        p, c = _parts(), comp(self)
        if what == 'NAME':
            k = list(p.axes(self.id_data))
            return k[i] if i < len(k) else ""
        s = p.set_of(c)
        k = list(p.axes(s)) if s else []
        v = p.values(c).get(k[i], "") if i < len(k) else ""
        if what == 'VALUE':
            return v
        opts = p.axes(s)[k[i]] if i < len(k) else []
        return opts.index(v) if v in opts else 0

    def put(self, v):
        p, o, c = _parts(), self.id_data, comp(self)
        scene = engine.scene_of(o)
        s = o if what == 'NAME' else p.set_of(c)
        ax = p.axes(s) if s else {}
        if i >= len(ax):
            return
        k = list(ax)[i]
        if what == 'PICK':
            return p.switch(scene, o, p.choose(c, k, ax[k][v]))
        if not v.strip():
            return
        with engine.quiet():
            if what == 'VALUE':
                p.put_values(c, {**p.values(c), k: v})
            elif v not in ax:
                for q in p.variants(s):
                    p.put_values(q, {(v if a == k else a): b for a, b in p.values(q).items()})
        engine.refresh(scene)
    if what == 'PICK':
        return EnumProperty(name="Variant", items=items, get=get, set=put, options=set())
    return StringProperty(name="Value" if what == 'VALUE' else "Property", get=get, set=put, options=set())


def _named(kind):
    tag = {'visible': 'tag_visible', 'text': 'tag_text', 'component': 'tag_swap'}[kind]
    return StringProperty(name="Property", description="What this is called on every instance", options=set(),
                          get=lambda self: getattr(self, tag), set=lambda self, v: _parts().rename(self.id_data, kind, v))


def _mid(i, part):
    """Read and write the color or place of one in-between gradient stop, which are stored together as text."""
    def get(self):
        s = grad.read_mid(self.grad_mid)
        return (s[i][part] if i < len(s) else (0.0, (0.0,) * 4)[part])

    def put(self, v):
        s = grad.read_mid(self.grad_mid)
        if i < len(s):
            s[i] = (s[i][0], tuple(v)) if part else (v, s[i][1])
            self.grad_mid = grad.write_mid(s)
    return dict(get=get, set=put, options=set())


def _pen():
    from . import pen
    return pen


def _can_target(self, o):
    if o.lf.kind == 'NONE' or o.name not in bpy.context.scene.objects or engine.borrowed(o):
        return False
    return engine.is_page(o) if self.act == 'PAGE' else o != self.id_data and not o.lf.is_component


def up(name):
    return lambda self, ctx: engine.on_prop(self.id_data, name)


def F(name, label, default=0.0, lo=-1e6, hi=1e6, desc="", soft=None):
    k = {} if soft is None else {'soft_min': soft[0], 'soft_max': soft[1]}
    return FloatProperty(name=label, default=default, min=lo, max=hi, description=desc, precision=1, step=100,
                         update=up(name), options={'ANIMATABLE'}, **k)


def C(name, label, default):
    # COLOR_GAMMA: stored as sRGB, so the hex value you type is the one that gets exported.
    return FloatVectorProperty(name=label, subtype='COLOR_GAMMA', size=4, min=0, max=1, default=default,
                               update=up(name), options={'ANIMATABLE'})


def E(name, label, items, default):
    return EnumProperty(name=label, items=items, default=default, update=up(name), options=set())


def B(name, label, default=False, desc=""):
    return BoolProperty(name=label, default=default, description=desc, update=up(name), options={'ANIMATABLE'})


def _label(self, ctx):
    if self.label:
        self.id_data.name = self.label
    from . import view
    view.redraw()


def _can_guide(self, o):
    return o != self.id_data and (o.lf.kind not in {'NONE', 'TEXT'} or o.lf.kind == 'NONE' and o.type in {'CURVE', 'MESH'})


class LF_Layer(bpy.types.PropertyGroup):
    kind: EnumProperty(items=KINDS, default='NONE')
    label: StringProperty(name="Name", update=_label)
    order: IntProperty()
    collapsed: BoolProperty(name="Collapsed")
    locked: BoolProperty(name="Locked", description="Ignore this layer when clicking on the canvas")
    visible: B('visible', "Visible", True)

    x: F('x', "X")
    y: F('y', "Y")
    w: F('w', "W", 100, 1)
    h: F('h', "H", 100, 1)
    lw: FloatProperty()
    lh: FloatProperty()
    sx: E('sx', "Horizontal sizing", SIZING, 'FIXED')
    sy: E('sy', "Vertical sizing", SIZING, 'FIXED')
    cx: E('cx', "Horizontal constraint", CON_X, 'START')
    cy: E('cy', "Vertical constraint", CON_Y, 'START')
    floating: B('floating', "Ignore auto layout", False, "Place this layer freely inside an auto layout frame")

    mode: E('mode', "Auto layout", [('NONE', "Free", "Place layers by hand"), ('ROW', "Row", "Left to right"),
                                    ('COL', "Column", "Top to bottom")], 'NONE')
    gap: F('gap', "Gap", 8, 0)
    pt: F('pt', "Top", 0, 0)
    pr: F('pr', "Right", 0, 0)
    pb: F('pb', "Bottom", 0, 0)
    pl: F('pl', "Left", 0, 0)
    main: E('main', "Distribute", [('START', "Start", ""), ('CENTER', "Center", ""), ('END', "End", ""),
                                   ('BETWEEN', "Space between", "")], 'START')
    cross: E('cross', "Align", [('START', "Start", ""), ('CENTER', "Center", ""), ('END', "End", "")], 'START')
    clip: B('clip', "Clip content", True, "Hide anything outside the frame")
    scroll: E('scroll', "Scrolling", [('NONE', "Off", "The content stays where it is"), ('Y', "Down", "Content that is too tall scrolls up and down"),
                                      ('X', "Across", "Content that is too wide scrolls sideways"), ('BOTH', "Both", "Scrolls in every direction, like a map")], 'NONE')
    roll_x: F('roll_x', "Scrolled X", 0, 0, desc="How far the content is scrolled sideways. Can have keyframes")
    roll_y: F('roll_y', "Scrolled Y", 0, 0, desc="How far the content is scrolled down. Can have keyframes")
    roll_stop: B('roll_stop', "Stop at each item", False, "Scrolling comes to rest with an item at the edge, as in a carousel")
    roll_bar: B('roll_bar', "Scroll bar on the website", False, "A thin bar beside the content. Without it people scroll by wheel, touch, keyboard or dragging")
    far_x: FloatProperty()      # how far the content can be scrolled, worked out by the layout
    far_y: FloatProperty()

    opacity: FloatProperty(name="Opacity", default=100, min=0, max=100, subtype='PERCENTAGE', precision=0,
                           update=up('opacity'), options={'ANIMATABLE'})
    move_x: F('move_x', "Move X", 0, desc="Shifts the layer without disturbing the layout around it")
    move_y: F('move_y', "Move Y", 0, desc="Shifts the layer without disturbing the layout around it")
    zoom: FloatProperty(name="Scale", default=100, min=0, soft_max=300, subtype='PERCENTAGE', precision=0, update=up('zoom'),
                        options={'ANIMATABLE'}, description="Grows or shrinks the layer and everything in it, from its middle")
    repeat: E('repeat', "Repeat", [('ONCE', "Once", ""), ('LOOP', "Loop", "Start over at the end"),
                                   ('MIRROR', "Back and forth", "")], 'ONCE')
    starts: E('starts', "Starts", [('LOAD', "With the page", ""), ('VIEW', "When scrolled to", "")], 'LOAD')
    fill_on: B('fill_on', "Fill", True)
    fill: C('fill', "Fill", (.85, .85, .85, 1))
    fill_token: StringProperty(name="Style", description="Use a shared color style", update=up('fill_token'),
                               options=set())
    grad_on: B('grad_on', "Gradient")
    fill2: C('fill2', "Second color", (.05, .6, 1, 1))
    grad_angle: F('grad_angle', "Angle", 0, -360, 360, "0 runs top to bottom, 90 runs left to right")
    grad_type: E('grad_type', "Type", grad.TYPES, 'LINEAR')
    grad_a: FloatProperty(default=0, min=0, max=1, update=up('grad_a'), options={'ANIMATABLE'}, name="Place", subtype='FACTOR')
    grad_b: FloatProperty(default=1, min=0, max=1, update=up('grad_b'), options={'ANIMATABLE'}, name="Place", subtype='FACTOR')
    grad_mid: StringProperty(update=up('grad_mid'), options=set())
    grad_free: BoolProperty()
    grad_pts: FloatVectorProperty(size=6, default=(0, 0, 0, 1, -1, 0), update=up('grad_pts'), options={'ANIMATABLE'})
    shader: PointerProperty(type=bpy.types.Material, name="Shader", update=up('shader'), options=set(),
                            description="Any Blender material. Colors, noise, textures and your own nodes all work")
    image: PointerProperty(type=bpy.types.Image, name="Image", update=up('image'), options=set())
    radius: F('radius', "Radius", 0, 0)
    radii_on: B('radii_on', "Separate corners")
    r_tl: F('r_tl', "Top left", 0, 0)
    r_tr: F('r_tr', "Top right", 0, 0)
    r_br: F('r_br', "Bottom right", 0, 0)
    r_bl: F('r_bl', "Bottom left", 0, 0)
    stroke_on: B('stroke_on', "Stroke")
    stroke: C('stroke', "Stroke", (.1, .1, .1, 1))
    stroke_token: StringProperty(name="Style", description="Use a shared color style", update=up('stroke_token'),
                                 options=set())
    stroke_w: F('stroke_w', "Weight", 1, 0)
    stroke_at: E('stroke_at', "Position", [('IN', "Inside", ""), ('MID', "Center", ""), ('OUT', "Outside", "")], 'IN')
    dash_on: B('dash_on', "Dashes")
    dash: F('dash', "Dash", 8, 0, desc="Length of a dash. 0 with round ends makes dots")
    dash_gap: F('dash_gap', "Gap", 6, 0)
    wide_on: B('wide_on', "Vary width", False, "Let the line get thinner or thicker along the way")
    wide_a: FloatProperty(name="Start", default=100, min=0, soft_max=100, max=1000, subtype='PERCENTAGE', precision=0, update=up('wide_a'),
                          options={'ANIMATABLE'}, description="Width where the line starts, as a share of its weight")
    wide_m: FloatProperty(name="Middle", default=100, min=0, soft_max=200, max=1000, subtype='PERCENTAGE', precision=0, update=up('wide_m'),
                          options={'ANIMATABLE'}, description="Width in the middle, as a share of the weight")
    wide_b: FloatProperty(name="End", default=100, min=0, soft_max=100, max=1000, subtype='PERCENTAGE', precision=0, update=up('wide_b'),
                          options={'ANIMATABLE'}, description="Width where the line ends, as a share of its weight")
    wide_at: FloatProperty(name="Middle at", default=50, min=1, max=99, subtype='PERCENTAGE', precision=0, update=up('wide_at'),
                           options={'ANIMATABLE'}, description="How far along the line its middle width sits")
    trim_a: FloatProperty(name="From", default=0, min=0, max=100, subtype='PERCENTAGE', precision=0, update=up('trim_a'),
                          options={'ANIMATABLE'}, description="Where the visible part of the line starts")
    trim_b: FloatProperty(name="To", default=100, min=0, max=100, subtype='PERCENTAGE', precision=0, update=up('trim_b'),
                          options={'ANIMATABLE'}, description="Where the visible part of the line ends. Animate it to draw the line")
    poses: StringProperty(update=up('poses'), options=set())        # other shapes to turn into, as path texts with | between them
    morph: FloatProperty(name="Shape", default=0, min=-1, soft_min=0, soft_max=1, max=60, precision=2, update=up('morph'),
                         options={'ANIMATABLE'}, description="0 is the layer's own shape, 1 the next one. In between, one turns into the other")
    op: E('op', "Combine", OPS, 'NONE')
    path: StringProperty(name="Path", update=up('path'), options=set(), description="The outline, as SVG path text")
    pw: FloatProperty(default=1, min=.001)
    ph: FloatProperty(default=1, min=.001)
    rule: E('rule', "Overlaps", [('NONZERO', "Filled", "Overlapping parts stay filled"),
                                 ('EVENODD', "Cut out", "Overlapping parts become holes")], 'NONZERO')
    cap: E('cap', "Ends", [('BUTT', "Flat", ""), ('ROUND', "Round", ""), ('SQUARE', "Square", "")], 'BUTT')
    join: E('join', "Corners", [('MITER', "Sharp", ""), ('ROUND', "Round", ""), ('BEVEL', "Cut", "")], 'MITER')
    shadow_on: B('shadow_on', "Drop shadow")
    shadow: C('shadow', "Color", (0, 0, 0, .25))
    shadow_x: F('shadow_x', "X")
    shadow_y: F('shadow_y', "Y", 4)
    shadow_blur: F('shadow_blur', "Blur", 12, 0)
    shadow_spread: F('shadow_spread', "Spread")

    text: StringProperty(name="Text", default="Text", update=up('text'), options=set())
    tints: StringProperty(update=up('tints'), options=set())        # words in another color: "start end r g b a;..."
    size: F('size', "Size", 16, 1)
    weight: E('weight', "Weight", [('400', "Regular", ""), ('500', "Medium", ""), ('600', "Semibold", ""),
                                   ('700', "Bold", "")], '400')
    font_file: StringProperty(name="Font file", subtype='FILE_PATH', update=up('font_file'), options=set(),
                              description="Leave empty for Inter, or pick a .ttf, .otf or .woff2 file")
    line_height: F('line_height', "Line height", 0, 0, desc="In pixels. 0 picks one that suits the size")
    spacing: F('spacing', "Letter spacing", 0, -50, 500, "Percent of the font size", (-10, 50))
    align: E('align', "Align", [('LEFT', "Left", ""), ('CENTER', "Center", ""), ('RIGHT', "Right", "")], 'LEFT')

    depth: F('depth', "Depth", 0, 0, desc="Thickness in 3D")
    bevel: F('bevel', "Bevel", 0, 0, desc="Rounds the front edge when the layer has depth")
    bevel_form: E('bevel_form', "Edge", [('ROUND', "Round", "Like a pebble"), ('FLAT', "Flat", "Cut off at an angle, like a chisel"),
                                         ('HOLLOW', "Hollow", "Scooped out, like a picture frame")], 'ROUND')
    lift: F('lift', "Lift", 0, desc="Raise the layer, and everything in it, off its parent")

    # Copies and movement made with Geometry Nodes. proc.py turns these into modifiers.
    fx: E('fx', "Copies", proc.KINDS, 'NONE')
    fx_n: IntProperty(name="Copies", default=5, min=1, max=5000, soft_max=200, description="How many there are, with the first one", update=up('fx_n'), options={'ANIMATABLE'})
    fx_cols: IntProperty(name="Columns", default=4, min=1, max=500, soft_max=30, description="", update=up('fx_cols'), options={'ANIMATABLE'})
    fx_rows: IntProperty(name="Rows", default=3, min=1, max=500, soft_max=30, description="", update=up('fx_rows'), options={'ANIMATABLE'})
    fx_x: FloatProperty(name="Distance X", default=120, precision=1, step=100, description="From one copy to the next, in pixels",
        update=up('fx_x'), options={'ANIMATABLE'})
    fx_y: FloatProperty(name="Distance Y", default=0, precision=1, step=100, description="From one copy to the next, in pixels",
        update=up('fx_y'), options={'ANIMATABLE'})
    fx_brick: FloatProperty(name="Stagger", default=0, min=-100, max=100, soft_min=0, soft_max=100, subtype='PERCENTAGE', precision=0, description="Shifts every other row, like bricks",
        update=up('fx_brick'), options={'ANIMATABLE'})
    fx_turn: FloatProperty(name="Turn each", default=0, soft_min=-180, soft_max=180, precision=1, step=100, description="Degrees that every copy turns further than the one before",
        update=up('fx_turn'), options={'ANIMATABLE'})
    fx_r: FloatProperty(name="Radius", default=150, min=0, precision=1, step=100,
        update=up('fx_r'), options={'ANIMATABLE'})
    fx_arc: FloatProperty(name="Angle", default=360, min=-3600, max=3600, soft_min=0, soft_max=360, precision=1, step=100, description="How far around the copies go, in degrees",
        update=up('fx_arc'), options={'ANIMATABLE'})
    fx_spin: FloatProperty(name="Start at", default=0, soft_min=-360, soft_max=360, precision=1, step=100, description="Degrees from the top. Animate it to make the circle go round",
        update=up('fx_spin'), options={'ANIMATABLE'})
    fx_face: B('fx_face', "Follow direction", True, "Turn the copies along with the circle or path")
    fx_path: PointerProperty(type=bpy.types.Object, name="Path", poll=_can_guide, update=up('fx_path'), options=set(),
        description="A layer whose outline the copies follow or fill. Blender's own curves and meshes work too")
    fx_from: FloatProperty(name="From", default=0, min=0, max=100, subtype='PERCENTAGE', precision=0, description="Where on the path the first copy sits",
        update=up('fx_from'), options={'ANIMATABLE'})
    fx_to: FloatProperty(name="To", default=100, min=0, max=100, subtype='PERCENTAGE', precision=0, description="Where on the path the last copy sits",
        update=up('fx_to'), options={'ANIMATABLE'})
    fx_shift: FloatProperty(name="Move along", default=0, soft_min=-100, soft_max=100, subtype='PERCENTAGE', precision=0, description="Slides all copies along the path. Animate it to make them travel",
        update=up('fx_shift'), options={'ANIMATABLE'})
    fx_w: FloatProperty(name="Width", default=400, min=0, precision=1, step=100, description="Of the area to fill",
        update=up('fx_w'), options={'ANIMATABLE'})
    fx_h: FloatProperty(name="Height", default=300, min=0, precision=1, step=100, description="Of the area to fill",
        update=up('fx_h'), options={'ANIMATABLE'})
    fx_loose: FloatProperty(name="Looseness", default=50, min=0, max=100, subtype='PERCENTAGE', precision=0, description="0 spreads the copies evenly, 100 leaves it all to chance",
        update=up('fx_loose'), options={'ANIMATABLE'})
    fx_size: FloatProperty(name="Size at end", default=100, min=0, max=1000, soft_min=0, soft_max=200, subtype='PERCENTAGE', precision=0, description="Size of the last copy. The ones in between change step by step",
        update=up('fx_size'), options={'ANIMATABLE'})
    fx_fade: FloatProperty(name="Opacity at end", default=100, min=0, max=100, subtype='PERCENTAGE', precision=0, description="Opacity of the last copy",
        update=up('fx_fade'), options={'ANIMATABLE'})
    fx_tint_on: B('fx_tint_on', "Color at end", False, "Mix in another color toward the last copy")
    fx_tint: C('fx_tint', "Color at end", (.2, .45, 1, 1))
    fx_rsize: FloatProperty(name="Vary size", default=0, min=0, max=100, subtype='PERCENTAGE', precision=0, description="Makes some copies smaller by chance",
        update=up('fx_rsize'), options={'ANIMATABLE'})
    fx_rturn: FloatProperty(name="Vary turn", default=0, min=0, max=180, precision=1, step=100, description="Turns copies by up to this many degrees either way",
        update=up('fx_rturn'), options={'ANIMATABLE'})
    fx_seed: IntProperty(name="Seed", default=0, min=0, max=100000, description="Another number gives another arrangement", update=up('fx_seed'), options={'ANIMATABLE'})
    fx_show: FloatProperty(name="Show", default=100, min=0, max=100, subtype='PERCENTAGE', precision=0, description="How many of the copies are there. Animate it and they appear one after another",
        update=up('fx_show'), options={'ANIMATABLE'})
    fx_under: B('fx_under', "First on top", False, "Later copies go behind earlier ones")
    fx_nodes: PointerProperty(type=bpy.types.NodeTree, update=up('fx_nodes'), options=set())
    wob_on: B('wob_on', "Wobble", False, "Bends the layer as if it were made of jelly")
    wob: FloatProperty(name="Strength", default=6, min=0, soft_min=0, soft_max=60, precision=1, step=100, description="How far things move, in pixels",
        update=up('wob'), options={'ANIMATABLE'})
    wob_scale: FloatProperty(name="Wave size", default=80, min=1, soft_min=5, soft_max=600, precision=1, step=100, description="Small numbers give nervous edges, large ones a slow bend",
        update=up('wob_scale'), options={'ANIMATABLE'})
    wob_speed: FloatProperty(name="Speed", default=.4, soft_min=0, soft_max=3, precision=2, step=5, update=up('wob_speed'), options={'ANIMATABLE'},
        description="0 keeps still. Play the timeline to see it move")
    wob_z: FloatProperty(name="Waves in 3D", default=0, min=0, soft_min=0, soft_max=200, precision=1, step=100, description="Lifts the surface up and down, for scenes staged in 3D",
        update=up('wob_z'), options={'ANIMATABLE'})
    wob_seed: IntProperty(name="Seed", default=0, min=0, max=100000, description="Another number gives another wobble", update=up('wob_seed'), options={'ANIMATABLE'})
    wob_nodes: PointerProperty(type=bpy.types.NodeTree, update=up('wob_nodes'), options=set())

    # Layout guides: only for looking at and snapping to, never part of the design itself.
    cols_on: B('cols_on', "Columns", False, "Show columns to line things up with")
    cols: IntProperty(name="Count", default=12, min=1, max=48, update=up('cols'), options=set())
    cols_gap: F('cols_gap', "Gutter", 24, 0, desc="Between columns")
    cols_edge: F('cols_edge', "Margin", 48, 0, desc="Left and right of the columns")
    cols_w: F('cols_w', "Width", 0, 0, desc="Of one column. 0 shares the room, anything else centers the columns")
    rows_on: B('rows_on', "Rows", False, "Show rows to line things up with")
    rows: IntProperty(name="Count", default=6, min=1, max=96, update=up('rows'), options=set())
    rows_gap: F('rows_gap', "Gutter", 24, 0, desc="Between rows")
    rows_edge: F('rows_edge', "Margin", 48, 0, desc="Above and below the rows")
    unit_on: B('unit_on', "Square grid", False, "Show a grid of equal squares")
    unit: F('unit', "Size", 8, 1, desc="Of the squares")
    guides: StringProperty(update=up('guides'), options=set())      # ruler guides: "x120 y40"

    wrap: B('wrap', "Wrap", False, "Move layers to a new row when they run out of width")
    min_w: F('min_w', "Min", 0, 0, desc="Smallest width when filling. 0 means no limit")
    max_w: F('max_w', "Max", 0, 0, desc="Largest width when filling or hugging. 0 means no limit")

    role: E('role', "Element", ROLES, 'AUTO')
    act: E('act', "Click", ACTS, 'NONE')
    act_to: PointerProperty(type=bpy.types.Object, name="Target", poll=_can_target, update=up('act_to'), options=set())
    act_url: StringProperty(name="Address", description="For example https://example.com or mailto:hello@example.com",
                            update=up('act_url'), options=set())
    alt: StringProperty(name="Description", update=up('alt'), options=set(),
                        description="Read aloud by screen readers. Describe an image, or name a button that has no text")
    field: E('field', "Accepts", FIELDS, 'text')
    required: B('required', "Required")
    stick: E('stick', "When scrolling", [('NONE', "Scroll along", ""), ('STICKY', "Stick to top", "Stays at the top once reached"),
                                         ('FIXED', "Stay in place", "Always visible, held by its constraints")], 'NONE')
    shut: B('shut', "Starts closed", False, "Hidden until something set to Open or close shows it, such as a menu")
    extra_css: StringProperty(name="Extra CSS", update=up('extra_css'), options=set(),
                              description="Anything the panels don't cover, such as: mix-blend-mode: multiply; cursor: grab")

    h_on: B('h_on', "Hover", False, "How the layer looks with the mouse over it, or over the button it is part of")
    h_fill_on: B('h_fill_on', "Fill")
    h_fill: C('h_fill', "Fill", (.05, .45, .85, 1))
    h_opacity: FloatProperty(name="Opacity", default=100, min=0, max=100, subtype='PERCENTAGE', precision=0,
                             update=up('h_opacity'), options=set())
    h_scale: FloatProperty(name="Size", default=100, min=10, max=300, subtype='PERCENTAGE', precision=0,
                           update=up('h_scale'), options=set())
    h_y: F('h_y', "Move Y", 0)
    p_on: B('p_on', "Pressed", False, "How the layer looks while it is being pressed")
    p_fill_on: B('p_fill_on', "Fill")
    p_fill: C('p_fill', "Fill", (.03, .35, .7, 1))
    p_opacity: FloatProperty(name="Opacity", default=100, min=0, max=100, subtype='PERCENTAGE', precision=0,
                             update=up('p_opacity'), options=set())
    p_scale: FloatProperty(name="Size", default=97, min=10, max=300, subtype='PERCENTAGE', precision=0,
                           update=up('p_scale'), options=set())
    p_y: F('p_y', "Move Y", 0)
    speed: IntProperty(name="Speed (ms)", default=160, min=0, soft_max=1000, update=up('speed'), options=set())

    slug: StringProperty(name="Address", description="The page's file name. Leave empty to use the artboard's name",
                         update=up('slug'), options=set())
    page_title: StringProperty(name="Title", description="Shown in the browser tab and search results",
                               update=up('page_title'), options=set())
    page_desc: StringProperty(name="Description", description="Shown in search results", update=up('page_desc'),
                              options=set())
    bp: BoolProperty(name="Screen size")
    bp_max: IntProperty(name="Up to", default=767, min=200, max=4000, update=up('bp_max'), options=set(),
                        description="Browsers this wide or narrower get this version, in pixels")

    is_component: BoolProperty(name="Main component")
    is_set: BoolProperty(name="Component set")
    variant: StringProperty()
    tag_visible: StringProperty()
    tag_text: StringProperty()
    tag_swap: StringProperty()
    component: PointerProperty(type=bpy.types.Object, name="Component")
    src: PointerProperty(type=bpy.types.Object, name="Source layer")
    overrides: StringProperty()
    uid: StringProperty()           # stays the same between published versions of a component
    lib: StringProperty()           # on hidden copies: the library they came from, and the version
    rev: StringProperty()


for _i in range(6):
    for _k in ('PICK', 'VALUE', 'NAME'):
        LF_Layer.__annotations__[f"{_k.lower()}{_i}"] = _axis(_i, _k)
for _k in ('visible', 'text', 'component'):
    LF_Layer.__annotations__[f"name_{_k}"] = _named(_k)
for _i in range(STOPS):
    LF_Layer.__annotations__[f"mid_c{_i}"] = FloatVectorProperty(name="Color", subtype='COLOR_GAMMA', size=4, min=0, max=1, **_mid(_i, 1))
    LF_Layer.__annotations__[f"mid_p{_i}"] = FloatProperty(name="Place", subtype='FACTOR', min=0, max=1, **_mid(_i, 0))


class LF_Token(bpy.types.PropertyGroup):
    def _changed(self, ctx):
        engine.refresh(self.id_data)

    def _renamed(self, ctx):
        old = self.get_old()
        if old and old != self.name:
            with engine.quiet():
                for o in self.id_data.objects:
                    if o.lf.fill_token == old:
                        o.lf.fill_token = self.name
                    if o.lf.stroke_token == old:
                        o.lf.stroke_token = self.name
        self.old = self.name

    def get_old(self):
        return self.old

    uid: StringProperty()
    lib: StringProperty()
    name: StringProperty(name="Name", update=_renamed)
    old: StringProperty()
    color: FloatVectorProperty(name="Color", subtype='COLOR_GAMMA', size=4, min=0, max=1, default=(.05, .6, 1, 1),
                               update=_changed)


class LF_Shelf(bpy.types.PropertyGroup):
    """A library this file uses."""
    name: StringProperty()
    sid: StringProperty()
    path: StringProperty()
    near: StringProperty()
    rev: IntProperty()


def _scene_up(self, ctx):
    engine.refresh(self.id_data)


def _shade_up(self, ctx):
    engine.materials(self.id_data, rebuild=True)
    engine.refresh(self.id_data)


def _look():
    from . import view
    view.redraw()


def _gap(ax, v=None):
    from . import align
    return align.gap(bpy.context, ax) if v is None else align.set_gap(bpy.context, ax, v)


def _pick(self, ctx):
    engine.pick_from_list(ctx, self.layer_index)


class LF_Scene(bpy.types.PropertyGroup):
    enabled: BoolProperty()
    corner: FloatProperty(name="Corner radius", min=0, precision=1, step=100, options=set(),
                          description="Rounds only the selected points",
                          get=lambda self: _pen().get_corner(), set=lambda self, v: _pen().set_corner(v))
    find: StringProperty(name="Search", description="Find a component by name", options={'TEXTEDIT_UPDATE'})
    tool: EnumProperty(name="Tool", items=[('SELECT', "Move", ""), ('FRAME', "Frame", ""), ('RECT', "Rectangle", ""),
                                           ('ELLIPSE', "Ellipse", ""), ('TEXT', "Text", ""), ('PEN', "Pen", ""),
                                           ('LINE', "Line", "")], default='SELECT')
    layer_index: IntProperty(update=_pick)
    tokens: CollectionProperty(type=LF_Token)
    token_index: IntProperty()
    shelves: CollectionProperty(type=LF_Shelf)
    tab: EnumProperty(name="Panel", items=[('DESIGN', "Design", "Layout, color and type"),
                                           ('WEB', "Web", "Links, states, screen sizes and code"),
                                           ('MOTION', "Motion", "Keyframes and ready-made moves"),
                                           ('SPACE', "3D", "Depth, light and camera")], default='DESIGN')
    show_state: EnumProperty(name="Show", update=_scene_up, items=[('NONE', "Normal", ""), ('HOVER', "Hover", ""),
                                                                   ('PRESS', "Pressed", "")], default='NONE')
    show_shut: BoolProperty(name="Show closed layers", update=_scene_up,
                            description="Show layers that start closed, such as menus, so you can edit them")
    site_name: StringProperty(name="Site name", default="My site", update=_scene_up)
    pop: FloatProperty(name="Layer spacing", default=0, min=0, soft_max=80, precision=1, step=100, update=_scene_up,
                       description="Pull nested layers apart in 3D, in pixels per level")
    lit: BoolProperty(name="Lit", update=_shade_up,
                      description="React to lights and cast shadows. Off keeps the exact colors you picked")
    staged: PointerProperty(type=bpy.types.Object, name="Artboard on stage")
    snap: BoolProperty(name="Snapping", default=True, description="Hold Ctrl while dragging to leave it out for a moment")
    snap_layers: BoolProperty(name="Layers", default=True, description="Edges and centers of the layers beside it, and of the frame around it")
    snap_all: BoolProperty(name="Layers in other frames too", default=False, description="Everything on the same artboard, however deep it sits")
    snap_gaps: BoolProperty(name="Equal spacing", default=True, description="The same distance to its neighbors as they have among themselves")
    snap_sizes: BoolProperty(name="Equal sizes", default=True, description="While resizing: the width or height of a layer beside it")
    snap_grid: BoolProperty(name="Columns, rows and grid", default=True, description="The layout guides of the frames around it, while they are visible")
    snap_guides: BoolProperty(name="Ruler guides", default=True, description="The guides you pulled out of the rulers, while they are visible")
    snap_px: BoolProperty(name="Whole pixels", default=True, description="Round places and sizes to whole pixels when nothing else is near")
    snap_reach: IntProperty(name="Reach", default=6, min=1, max=30, subtype='PIXEL', description="How close something has to be, on screen")
    nudge: IntProperty(name="Shift and arrow keys move by", default=10, min=2, soft_max=100, description="In pixels. Without Shift it's always one")
    rulers: BoolProperty(name="Rulers", default=False, update=lambda s, c: _look(), description="Show rulers. Pull guides out of them, and push guides back in to remove them")
    show_grids: BoolProperty(name="Layout guides", default=True, update=lambda s, c: _look(), description="Show the columns, rows and grids of frames")
    guides: StringProperty()
    gap_x: FloatProperty(name="Between, across", precision=1, step=100, get=lambda s: _gap(0), set=lambda s, v: _gap(0, v), options=set(),
                         description="Horizontal distance between the selected layers")
    gap_y: FloatProperty(name="Between, down", precision=1, step=100, get=lambda s: _gap(1), set=lambda s, v: _gap(1, v), options=set(),
                         description="Vertical distance between the selected layers")
    export_scale: EnumProperty(name="Scale", items=[('1', "1x", ""), ('2', "2x", ""), ('3', "3x", ""), ('4', "4x", "")],
                               default='2')


classes = (LF_Layer, LF_Token, LF_Shelf, LF_Scene)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Object.lf = PointerProperty(type=LF_Layer)
    bpy.types.Scene.lf = PointerProperty(type=LF_Scene)


def unregister():
    del bpy.types.Object.lf
    del bpy.types.Scene.lf
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
