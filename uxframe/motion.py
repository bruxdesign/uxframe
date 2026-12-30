"""Animated design settings: playing them, recording changes, ready-made moves, and describing them as CSS.

Keyframes are ordinary Blender keyframes on a layer's settings ("lf.opacity"), so the timeline, graph editor and
renders all work with them. Blender doesn't tell add-ons that a keyframe changed a setting, so after every change of
frame the values are read back and the layers concerned are rebuilt."""
import math
from contextlib import contextmanager
import bpy
from . import engine

TURN = 'rotation_euler'         # Blender's own rotation, which layers use too
GROUPS = [('opacity', "Opacity", ('opacity',)), ('move', "Move", ('move_x', 'move_y')), ('zoom', "Scale", ('zoom',)),
          ('turn', "Rotate", (TURN,)), ('fill', "Fill", ('fill',)), ('place', "Position", ('x', 'y')),
          ('size', "Size", ('w', 'h')), ('roll', "Scroll", ('roll_x', 'roll_y')), ('corners', "Corners", ('radius',)),
          ('grad', "Gradient", ('fill2', 'grad_angle', 'grad_a', 'grad_b', 'grad_pts')),
          ('shape', "Shape", ('morph',)), ('draw', "Line drawn", ('trim_a', 'trim_b')),
          ('line', "Stroke", ('stroke', 'stroke_w', 'dash', 'dash_gap')),
          ('width', "Line width", ('wide_a', 'wide_m', 'wide_b', 'wide_at')),
          ('shade', "Shadow", ('shadow', 'shadow_x', 'shadow_y', 'shadow_blur', 'shadow_spread')),
          ('copies', "Copies", ('fx_n', 'fx_cols', 'fx_rows', 'fx_x', 'fx_y', 'fx_brick', 'fx_turn', 'fx_r', 'fx_arc', 'fx_spin', 'fx_from', 'fx_to',
                                 'fx_shift', 'fx_w', 'fx_h', 'fx_loose', 'fx_size', 'fx_fade', 'fx_tint', 'fx_rsize', 'fx_rturn')),
          ('build', "Copies shown", ('fx_show',)), ('wobble', "Wobble", ('wob', 'wob_scale', 'wob_speed', 'wob_z')),
          ('type', "Text size", ('size', 'spacing', 'line_height')), ('depth', "Depth", ('depth', 'bevel', 'lift'))]
EASES = [('OUT', "Ease out", "Starts fast and settles. Best for things that appear"),
         ('IN', "Ease in", "Starts slowly and speeds up. Best for things that leave"),
         ('INOUT', "Ease in and out", "Slow at both ends. Best for moving between two places"),
         ('SMOOTH', "Smooth", "Blender's own smooth curves, which you can shape in the Graph Editor"),
         ('LINEAR', "Linear", "The same speed all the way"), ('SPRING', "Spring", "Goes a little too far and comes back"),
         ('WOBBLE', "Wobble", "Swings around its goal"), ('BOUNCE', "Bounce", "Drops and bounces"),
         ('HOLD', "Hold", "Jumps without a transition")]
_KIND = {'OUT': ('CUBIC', 'EASE_OUT'), 'IN': ('CUBIC', 'EASE_IN'), 'INOUT': ('CUBIC', 'EASE_IN_OUT'),
         'SMOOTH': ('BEZIER', 'AUTO'), 'LINEAR': ('LINEAR', 'AUTO'), 'SPRING': ('BACK', 'EASE_OUT'),
         'WOBBLE': ('ELASTIC', 'EASE_OUT'), 'BOUNCE': ('BOUNCE', 'EASE_OUT'), 'HOLD': ('CONSTANT', 'AUTO')}


# ---------------------------------------------------------------- keyframes

def _list(o, make=False):
    """The collection that holds an object's curves, or None."""
    ad = o.animation_data
    a = ad.action if ad else None
    if a is None:
        return None
    if getattr(a, "layers", None):
        for strip in a.layers[0].strips:
            bag = strip.channelbag(ad.action_slot) if ad.action_slot else None
            if bag:
                return bag.fcurves
        return None
    return getattr(a, "fcurves", None)


def curves(o):
    """{setting: [curves]} for the settings of a layer that have keyframes."""
    out = {}
    for f in _list(o) or ():
        p = f.data_path
        n = p[3:] if p.startswith("lf.") else p if p == TURN else None
        if n and len(f.keyframe_points):
            out.setdefault(n, []).append(f)
    return out


def names(o):
    """Settings that keyframes, drivers or the NLA control."""
    ad = o.animation_data
    if ad is None:
        return set()
    paths = [f.data_path for f in _list(o) or ()] + [d.data_path for d in ad.drivers]
    for t in ad.nla_tracks:
        for s in t.strips:
            a = s.action
            if a and getattr(a, "layers", None):
                for st in a.layers[0].strips:
                    for bag in st.channelbags:
                        paths += [f.data_path for f in bag.fcurves]
            elif a:
                paths += [f.data_path for f in a.fcurves]
    return {p[3:] for p in paths if p.startswith("lf.")} | {p for p in paths if p in {TURN, 'location', 'scale'}}


def can(name):
    p = bpy.types.Object.bl_rna.properties['lf'].fixed_type.properties.get(name)
    return p is not None and p.is_animatable


def path_of(name):
    return name if name == TURN else "lf." + name


def insert(o, name, frame, ease=None):
    tok = {'fill': 'fill_token', 'stroke': 'stroke_token'}.get(name)
    if tok and getattr(o.lf, tok):      # a shared style can't change over time, so the layer gets its own color
        with engine.quiet():
            setattr(o.lf, name, engine.color(engine.scene_of(o), o.lf, name))
            setattr(o.lf, tok, "")
    k = {'index': 2} if name == TURN else {}
    o.keyframe_insert(path_of(name), frame=frame, **k)
    for f in curves(o).get(name, ()):
        for p in f.keyframe_points:
            if ease and abs(p.co.x - frame) < .01:
                _ease(p, ease)
        f.update()
    if o.lf.repeat != 'ONCE':
        repeat(o)
    scene = engine.scene_of(o)
    if not scene.render.use_lock_interface:
        # Layers are rebuilt on every frame of a render, which must not happen while the canvas draws them.
        scene.render.use_lock_interface = True


def _ease(p, ease):
    p.interpolation, p.easing = _KIND[ease]
    p.handle_left_type = p.handle_right_type = 'AUTO_CLAMPED'


def ease_of(fs):
    """The easing all keyframes of these curves share, or ''."""
    kinds = {(p.interpolation, p.easing if p.interpolation not in {'BEZIER', 'LINEAR', 'CONSTANT'} else 'AUTO')
             for f in fs for p in list(f.keyframe_points)[:-1]}
    return next((k for k, v in _KIND.items() if kinds == {v}), "")


def repeat(o):
    """Loop all of a layer's keyframes, or stop looping them."""
    how = {'LOOP': 'REPEAT', 'MIRROR': 'MIRROR'}.get(o.lf.repeat)
    for fs in curves(o).values():
        for f in fs:
            m = next((m for m in f.modifiers if m.type == 'CYCLES'), None)
            if how is None:
                if m:
                    f.modifiers.remove(m)
                continue
            m = m or f.modifiers.new('CYCLES')
            m.mode_before, m.mode_after = 'NONE', how
            f.update()


def own(o):
    """Give a copied layer its own keyframes, so editing them leaves the original's alone."""
    ad = o.animation_data
    if ad and ad.action and ad.action.users > 1:
        ad.action = ad.action.copy()


def hand_over(a, b):
    """Move keyframes from one layer to the one that replaces it."""
    if a.animation_data and a.animation_data.action:
        b.animation_data_create().action = a.animation_data.action
        if b.animation_data.action_slot is None and a.animation_data.action.slots:
            b.animation_data.action_slot = a.animation_data.action.slots[0]


# ---------------------------------------------------------------- playing

_last = {}


def _value(o, name):
    v = o.rotation_euler.z if name == TURN else getattr(o.lf, name)
    return tuple(v) if hasattr(v, "__len__") else v


def _put(o, name, v):
    if name == TURN:
        o.rotation_euler.z = v
    elif _value(o, name) != v:
        setattr(o.lf, name, v)


def play(scene, dg=None):
    """Bring layers in line with their keyframes at the current frame."""
    moved = []
    with engine.quiet():
        for o in scene.objects:
            if o.animation_data is None or not engine.is_layer(o):
                continue
            ns = names(o) - {'location', 'scale'}
            if not ns:
                continue
            e = o.evaluated_get(dg) if dg else o
            # Blender doesn't work out keyframes of hidden objects, and copies of library components are hidden.
            now = {n: at_frame(o, n, scene.frame_current) for n in curves(o)} if engine.borrowed(o) else \
                {n: _value(e, n) for n in ns}
            for n, v in now.items():
                _put(o, n, v)
                if n != TURN:
                    engine._override(o, n)
            if _last.get(o.name) != now:
                _last[o.name] = now
                moved.append(o)
    if moved:
        engine.refresh(scene, moved, play=True)


def driven(scene, dg):
    """Has a driver given a design setting another value? Blender tells nobody, so this compares."""
    for o in scene.objects:
        ad = o.animation_data
        if ad is None or not len(ad.drivers) or not engine.is_layer(o) or engine.borrowed(o):
            continue
        e = o.evaluated_get(dg)
        for d in ad.drivers:
            n = d.data_path[3:] if d.data_path.startswith("lf.") else d.data_path if d.data_path == TURN else None
            if n and _last.get(o.name, {}).get(n) != _value(e, n):
                return True
    return False


@bpy.app.handlers.persistent
def _on_frame(scene, dg=None):
    if scene.lf.enabled:
        play(scene, dg)


# ---------------------------------------------------------------- recording

def recording(scene):
    return scene.tool_settings.use_keyframe_insert_auto


def record(o, wanted, old=None):
    """Turn changes just made into keyframes at the current frame. old: values from before the change."""
    scene = engine.scene_of(o)
    if not recording(scene) or not scene.lf.enabled:
        return
    frame, start = scene.frame_current, scene.frame_start
    have = curves(o)
    for n in wanted:
        if n != TURN and not can(n):
            continue
        if n not in have and frame > start:
            # The first change also needs a keyframe to come from.
            v = old.get(n) if old else None
            if v is None:
                vl = bpy.context.view_layer
                e = o.evaluated_get(vl.depsgraph) if vl and vl.depsgraph else o
                v = _value(e, n)
            new = _value(o, n)
            if v == new:
                continue
            with engine.quiet():
                _put(o, n, v)
                insert(o, n, start, 'INOUT')
                _put(o, n, new)
        insert(o, n, frame, 'INOUT')
    _last.pop(o.name, None)


# ---------------------------------------------------------------- ready-made moves

MOVES = {
    'FADE': ("Fade", {'opacity': 0}), 'RISE': ("Rise", {'opacity': 0, 'move_y': 40}), 'DROP': ("Drop", {'opacity': 0, 'move_y': -40}),
    'LEFT': ("From left", {'opacity': 0, 'move_x': -70}), 'RIGHT': ("From right", {'opacity': 0, 'move_x': 70}),
    'POP': ("Pop", {'opacity': 0, 'zoom': 60}), 'DRAW': ("Draw line", {'trim_b': 0}),
}
LOOPS = {'FLOAT': ("Float", 'move_y', -12, 'MIRROR', 1.6), 'PULSE': ("Pulse", 'zoom', 106, 'MIRROR', .8),
         'SPIN': ("Spin", TURN, -2 * math.pi, 'LOOP', 2.0), 'BLINK': ("Blink", 'opacity', 25, 'MIRROR', .7)}


def move(o, key, frame, length, ease, leave=False):
    """Make a layer appear, or leave, starting at a frame."""
    fps = engine.scene_of(o).render.fps
    end = frame + max(1, round(length * fps))
    rest = {'opacity': 100.0, 'move_x': 0.0, 'move_y': 0.0, 'zoom': 100.0, 'trim_b': 100.0}
    with engine.quiet():
        for n, off in MOVES[key][1].items():
            cs = curves(o).get(n)
            home = cs[0].evaluate(1e6) if cs and o.lf.repeat == 'ONCE' else _value(o, n) if not cs else rest[n]
            if leave:
                home = cs[0].evaluate(frame) if cs else _value(o, n)
            # Fading with an overshoot looks wrong, so only the movement springs.
            e = 'OUT' if n == 'opacity' and ease in {'SPRING', 'WOBBLE', 'BOUNCE'} else ease
            for f, v in ((frame, home), (end, off)) if leave else ((frame, off), (end, home)):
                _put(o, n, float(v))
                insert(o, n, f, e)
    _last.pop(o.name, None)
    return end


def loop(o, key, frame, length):
    _, n, to, how, _ = LOOPS[key]
    fps = engine.scene_of(o).render.fps
    with engine.quiet():
        start = _value(o, n)
        for c in curves(o).get(n, ()):
            _list(o).remove(c)
        insert(o, n, frame, 'LINEAR' if key == 'SPIN' else 'INOUT')
        _put(o, n, start + to if n == TURN else start + to if n == 'move_y' else float(to))
        insert(o, n, frame + max(1, round(length * fps)), 'LINEAR' if key == 'SPIN' else 'INOUT')
        o.lf.repeat = how
        repeat(o)
        _put(o, n, start)
    _last.pop(o.name, None)


# ---------------------------------------------------------------- resting state

def movers(scene):
    return [o for o in scene.objects if o.animation_data and engine.is_layer(o) and curves(o)]


def last(o):
    return max(p.co.x for fs in curves(o).values() for f in fs for p in f.keyframe_points)


@contextmanager
def resting(scene):
    """Show the design as it looks once all animation has finished. Code is written from that."""
    ms = movers(scene)
    if not ms:
        yield
        return
    v = engine.version
    keep = {o: {n: _value(o, n) for n in curves(o)} for o in ms}
    with engine.quiet():
        for o in ms:
            for n, fs in curves(o).items():
                # Loops go back to where they start.
                at = lambda f: f.keyframe_points[0 if o.lf.repeat != 'ONCE' else -1].co.x
                if n == TURN:
                    _put(o, n, fs[0].evaluate(at(fs[0])))
                else:
                    _put(o, n, at_frame(o, n, None, fs, at))
    engine.refresh(scene)
    engine.version = v
    try:
        yield
    finally:
        with engine.quiet():
            for o, vals in keep.items():
                for n, x in vals.items():
                    _put(o, n, x)
        engine.refresh(scene)
        engine.version = v


def at_frame(o, name, frame, fs=None, when=None):
    """A setting's value at a frame, straight from its curves."""
    fs = fs or curves(o)[name]
    v = _value(o, name)
    if isinstance(v, tuple):
        v = list(v)
        for f in fs:
            v[f.array_index] = f.evaluate(when(f) if when else frame)
        return tuple(v)
    x = fs[0].evaluate(when(fs[0]) if when else frame)
    return x > .5 if isinstance(v, bool) else type(v)(x)


# ---------------------------------------------------------------- CSS timing

def _n(v):
    return f"{round(v, 3) + 0:g}"


def timing(f, a, b):
    """The CSS easing for a curve between two of its keyframes."""
    kind, way = a.interpolation, a.easing
    if kind == 'LINEAR':
        return "linear"
    if kind == 'CONSTANT':
        return "step-end"
    dx, dy = b.co.x - a.co.x, b.co.y - a.co.y
    if f.modifiers and any(m.type != 'CYCLES' for m in f.modifiers) or abs(dy) < 1e-9:
        kind = None
    c = None
    if kind == 'CUBIC' and way == 'EASE_IN_OUT':
        return "cubic-bezier(0.65, 0, 0.35, 1)"      # the usual CSS way to write this one
    if kind == 'BEZIER':
        c = ((a.handle_right.x - a.co.x) / dx, (a.handle_right.y - a.co.y) / dy, (b.handle_left.x - a.co.x) / dx,
             (b.handle_left.y - a.co.y) / dy)
        c = (min(1, max(0, c[0])), c[1], min(1, max(0, c[2])), c[3])
    elif kind in {'QUAD', 'CUBIC', 'BACK'} and way in {'EASE_IN', 'EASE_OUT', 'AUTO'}:
        # These are cubic curves in disguise, so CSS can write them exactly.
        y1, y2 = {'QUAD': (0, 1 / 3), 'CUBIC': (0, 0), 'BACK': (0, -a.back / 3)}[kind]
        c = (1 / 3, y1, 2 / 3, y2) if way == 'EASE_IN' or (way == 'AUTO' and kind != 'BACK') else (1 / 3, 1 - y2, 2 / 3, 1 - y1)
    if c:
        return f"cubic-bezier({', '.join(_n(v) for v in c)})"
    if abs(dy) < 1e-9:
        return "linear"
    k = 30
    return "linear(" + ", ".join(_n((f.evaluate(a.co.x + dx * i / k) - a.co.y) / dy) if 0 < i < k else _n(i // k)
                                 for i in range(k + 1)) + ")"


def shape(f, a, b):
    """How a curve gets from one keyframe to the next, as numbers from 0 to 1. None when it stays put."""
    dy = f.evaluate(b) - f.evaluate(a)
    if abs(dy) < 1e-6:
        return None
    return [(f.evaluate(a + (b - a) * i / 8) - f.evaluate(a)) / dy for i in range(1, 8)]


def register():
    bpy.app.handlers.frame_change_post.append(_on_frame)


def unregister():
    if _on_frame in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.remove(_on_frame)
    _last.clear()
