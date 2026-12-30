"""The way a design is written down for an AI, and turned back into layers.

An answer is only ever read as a description of layers. Nothing in it is run, opened or fetched, so the worst a bad answer
can do is make a poor design, which one undo removes."""
import json
import math
import re
import bpy
from . import engine, grad, path, pen, svgin

MOST = 1500             # layers in one answer
DEEP = 40
SENT = 500              # layers described to the AI

GUIDE = """You design interfaces inside UXFrame, a layer-based design tool. You receive a request and a description of the current design. \
You answer with changes to that design, as ONE JSON object and nothing else: no explanation around it and no code fences.

{"say": "One short sentence about what you made or changed.", "styles": {"Primary": "#17634A"}, "do": [STEP, ...]}

"styles" is optional. It adds shared colors, or changes existing ones only when asked to.

STEPS
{"add": LAYER, "in": "id of a frame, or null for a new artboard", "at": 0}   "at" is the place among its layers, first to last. Leave it out to add last.
{"set": "id", "to": {only the keys that change}}
{"remove": "id"}
{"move": "id", "in": "id of a frame", "at": 0}
{"duplicate": "id", "as": "b", "name": "Name of the copy"}   Best for versions of something that exists. The copy lands beside it, and the layers in it are called "b.a5" for the copy of "a5".
Use the ids you are given. Give a new layer an "id" of your own if a later step needs it. Change only what the request asks for. \
Prefer "set" over removing and adding again.

LAYER
{"type": "frame", "name": "Card", "w": 320, "h": "hug", "layout": "column", "gap": 12, "pad": 16, "fill": "$Surface", "radius": 16, "kids": [LAYER, ...]}
type: frame, text, rect, ellipse, icon, path, copy
name: a short, plain name for what it is. Frame names become class names on the website.
w, h: pixels, "hug" (as big as the content) or "fill" (take the remaining room). "hug" needs a layout or a text. "fill" needs a parent with a layout.
min, max: the least and most pixels wide a "fill" layer may get.
x, y: pixels from the parent's top left. Only for layers in a parent without layout, or with "float": true.
pin: {"x": "left|right|center|stretch", "y": "top|bottom|center|stretch"} which edges a freely placed layer holds on to when its parent changes size.
fill: "#RRGGBB", "#RRGGBBAA", "$Style name", {"from": COLOR, "to": COLOR, "angle": 0} (0 runs top to bottom, 90 left to right) or null for none.
stroke: {"color": COLOR, "width": 1}   radius: number or [top left, top right, bottom right, bottom left]
shadow: {"x": 0, "y": 4, "blur": 16, "color": "#00000022"}   opacity: 0 to 100   rotate: degrees
Frames: layout "row", "column" or "free" (default); gap (0 if left out); pad: number or [top, right, bottom, left]; main: start|center|end|between along the layout; \
cross: start|center|end across it; wrap: true; clip: true to cut off what sticks out; scroll: "down", "across" or "both"; kids.
Text: text, size, weight 400|500|600|700, color, align left|center|right, line (line height in pixels), spacing (percent). \
A text hugs its content on one line. Give a longer text "w": "fill" so it wraps.
Icon: icon: one of ICON_NAMES, or your own "d" drawn as lines on a 24 by 24 grid; size; color; line (thickness, 1.8 suits 24 pixels).
Path: d: SVG path data, box: [width, height] it was drawn in, then w, h, fill, stroke.
Copy: {"type": "copy", "of": "Component name", "texts": {"layer name": "new text"}} places a copy of an existing component. "component": true makes a frame a component.
Behavior: link: "page:Artboard name", "https://...", "mailto:..."; role: button, link, input, area, form, h1, h2, h3, p, nav, header, main, section, footer; \
alt: description for screen readers; stick: "top" or "stay" inside something that scrolls; hover: {"fill": COLOR, "opacity": 90, "scale": 102}.
Depth: depth and bevel in pixels give a layer thickness in 3D. shader: one of SHADER_NAMES fills a layer with a moving material. Use these only when asked.

HOW TO DESIGN WELL
- An artboard is a frame with fixed w and h: phone 393 x 852, tablet 834 x 1194, desktop 1440 x 900 or taller. Give it "layout": "column".
- Build with row and column layouts, "fill" and "hug". Place things freely only for illustration and overlays.
- Use the existing styles ("$Name"), components, type sizes, spacing and corner radius of the design you are shown. New work should look like it belongs.
- Keep to a few type sizes and to spacing of 4, 8, 12, 16, 24, 32, 48. Clear hierarchy, one main action per screen.
- Text needs a contrast of at least 4.5 to 1. Body text is 14 to 17 pixels, nothing is under 11. Buttons are at least 44 pixels high on phones.
- Leave 20 to 24 pixels at the sides on phones, and room for the status bar (about 54) at the top.
- Write real, specific text for this product, never lorem ipsum. Don't use names or logos of real companies.
- You can't add photos. Use a plain or gradient box, an icon or a simple drawing made of paths instead.

EXAMPLE of an added card
{"say": "Added a reminder card with one clear action.", "do": [{"add": {"type": "frame", "name": "Reminder", "w": "fill", "h": "hug", "layout": "row", "gap": 14, \
"pad": 16, "cross": "center", "fill": "$Surface", "radius": 16, "kids": [{"type": "icon", "icon": "BELL", "size": 24, "color": "$Primary"}, \
{"type": "frame", "name": "Words", "w": "fill", "h": "hug", "layout": "column", "gap": 2, "kids": [{"type": "text", "text": "Water the fern", "size": 16, "weight": 600, "color": "$Ink"}, \
{"type": "text", "text": "Today before noon", "size": 14, "color": "$Soft ink"}]}, {"type": "frame", "name": "Done button", "h": 44, "w": "hug", "layout": "row", "pad": [0, 16, 0, 16], \
"cross": "center", "fill": "$Primary", "radius": 22, "role": "button", "kids": [{"type": "text", "text": "Done", "size": 15, "weight": 600, "color": "#FFFFFF"}]}]}, "in": "a1"}]}"""

def tone(v):
    """A color written as in CSS, or None if it isn't one."""
    s = v.strip().lower() if isinstance(v, str) else ""
    if s in svgin.NAMES or re.fullmatch(r"#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})", s) or re.fullmatch(r"(rgb|hsl)a?\([\d\s.,/%-]+\)", s):
        c = svgin.color(s)
        return tuple(c) if isinstance(c, tuple) and len(c) == 4 else None
    return None


KIND = {'frame': 'FRAME', 'text': 'TEXT', 'rect': 'RECT', 'ellipse': 'ELLIPSE', 'path': 'VECTOR'}
FLOW = {'row': 'ROW', 'column': 'COL', 'free': 'NONE'}
SPOT = {'start': 'START', 'center': 'CENTER', 'end': 'END', 'between': 'BETWEEN'}
PIN = {'left': 'START', 'top': 'START', 'right': 'END', 'bottom': 'END', 'center': 'CENTER', 'stretch': 'STRETCH'}
ROLL = {'down': 'Y', 'across': 'X', 'both': 'BOTH'}
STICK = {'top': 'STICKY', 'stay': 'FIXED'}
SIZE = {'hug': 'HUG', 'fill': 'FILL'}
back = lambda d: {v: k for k, v in reversed(list(d.items()))}


def guide():
    from . import shaders, templates
    return GUIDE.replace("ICON_NAMES", ", ".join(templates.ICONS)).replace("SHADER_NAMES", ", ".join(shaders.PRESETS))


# ---------------------------------------------------------------- from layers to words

def _n(v):
    v = round(v, 1)
    return int(v) if v == int(v) else v


def _hex(c):
    v = [max(0, min(255, round(x * 255))) for x in c]
    return "#" + "".join(f"{x:02X}" for x in (v if v[3] < 255 else v[:3]))


_known = {}


def drawing(lf):
    """The name of a ready-made icon with this outline."""
    from . import templates
    size = lambda p: path.text(path.move(p, lambda x, y: (round(x, 1), round(y, 1))))
    if not _known:
        for k, d in templates.ICONS.items():
            p = path.parse(d)
            x0, y0, x1, y1 = path.box(p)
            f = 20 / max(x1 - x0, y1 - y0)
            _known[size(path.move(p, lambda x, y: ((x - x0) * f, (y - y0) * f)))] = k
    f = 20 / max(lf.w, lf.h)
    return _known.get(size(path.move(pen.scaled(lf), lambda x, y: (x * f, y * f))))


def _paint(scene, lf, which):
    t = lf.fill_token if which == 'fill' else lf.stroke_token
    return "$" + t if t and t in scene.lf.tokens else _hex(getattr(lf, which))


class Writer:
    """Describes layers and remembers which id stands for which."""

    def __init__(self, scene):
        self.s, self.m = scene, engine.tree(scene)
        self.ids, self.names, self.left = {}, {}, 0

    def id(self, o):
        if o.name not in self.ids:
            i = f"a{len(self.ids) + 1}"
            self.ids[o.name], self.names[i] = i, o.name
        return self.ids[o.name]

    def layer(self, o, top=False, deep=0):
        lf, p = o.lf, engine.parent_of(o)
        d = {'id': self.id(o)}
        kids = self.m.get(o, ())
        icon = lf.kind == 'FRAME' and lf.mode == 'NONE' and len(kids) == 1 and kids[0].lf.kind == 'VECTOR' and engine.title(o).endswith(" icon")
        d['type'] = 'copy' if lf.component and not lf.bp else 'icon' if icon else back(KIND).get(lf.kind, 'rect')
        if lf.kind != 'TEXT' or engine.title(o) != lf.text[:28]:
            d['name'] = engine.title(o)
        if d['type'] == 'copy':
            d['of'] = engine.title(lf.component)
        if lf.is_component:
            d['component'] = True
        flows = p is not None and p.lf.mode != 'NONE' and not lf.floating and lf.stick != 'FIXED'
        if icon:
            d['size'], v = _n(lf.w), kids[0].lf
            k = drawing(v)
            if k:
                d['icon'] = k
            elif len(v.path) < 700:
                f = 24 / max(1, lf.w)
                d['d'] = path.text(path.move(pen.scaled(v), lambda x, y: ((x + v.x) * f, (y + v.y) * f)))
            if v.stroke_on and abs(v.stroke_w * 24 / max(1, lf.w) - 1.8) > .06:
                d['line'] = _n(v.stroke_w * 24 / max(1, lf.w))
            d['color'] = _paint(self.s, v, 'stroke' if v.stroke_on else 'fill')
        else:
            for k, s in (('w', lf.sx), ('h', lf.sy)):
                d[k] = back(SIZE).get(s) or _n(getattr(lf, k))
                if d[k] == 'fill' and (top or not flows):
                    d[k] = _n(getattr(lf, k))
            if top and 'hug' in (d['w'], d['h']):
                d['now'] = [_n(lf.w), _n(lf.h)]
        if not flows and not top:
            d['x'], d['y'] = _n(lf.x), _n(lf.y)
            pin = {a: t for a, t in (('x', {'END': 'right', 'CENTER': 'center', 'STRETCH': 'stretch'}.get(lf.cx)),
                                     ('y', {'END': 'bottom', 'CENTER': 'center', 'STRETCH': 'stretch'}.get(lf.cy))) if t}
            if pin:
                d['pin'] = pin
            if lf.floating and p.lf.mode != 'NONE':
                d['float'] = True
        if not lf.visible:
            d['hidden'] = True
        for k, v in (('min', lf.min_w), ('max', lf.max_w)):
            if v:
                d[k] = _n(v)
        self.look(o, d, icon)
        if lf.kind == 'VECTOR' and not icon:
            if len(lf.path) < 700:
                d['d'], d['box'] = lf.path, [_n(lf.pw), _n(lf.ph)]
            else:
                d['d'] = "kept"
        if lf.kind == 'TEXT':
            d['text'], d['size'] = lf.text, _n(lf.size)
            for k, v, usual in (('weight', int(lf.weight), 400), ('align', lf.align.lower(), 'left'), ('line', _n(lf.line_height), 0), ('spacing', _n(lf.spacing), 0)):
                if v != usual:
                    d[k] = v
        if lf.kind == 'FRAME' and not icon and d['type'] != 'copy':
            if lf.mode != 'NONE':
                d['layout'] = back(FLOW)[lf.mode]
                if lf.gap:
                    d['gap'] = _n(lf.gap)
                pad = [_n(getattr(lf, k)) for k in ('pt', 'pr', 'pb', 'pl')]
                if any(pad):
                    d['pad'] = pad[0] if len(set(pad)) == 1 else pad
                for k, v in (('main', lf.main), ('cross', lf.cross)):
                    if v != 'START':
                        d[k] = back(SPOT)[v]
                if lf.wrap:
                    d['wrap'] = True
            if lf.scroll != 'NONE':
                d['scroll'] = back(ROLL)[lf.scroll]
        self.meaning(lf, d)
        if d['type'] == 'copy':                 # what a copy says can change; how it is built belongs to the component
            words = [k for k in engine.walk(self.m, o) if k.lf.kind == 'TEXT' and k.lf.visible]
            if words:
                d['kids'] = [{'id': self.id(k), 'type': 'text', 'name': engine.title(k), 'text': k.lf.text} for k in words[:30]]
        elif kids and not icon and not engine.is_mix(o):
            if deep >= DEEP or len(self.ids) + len(kids) > SENT:
                d['more'] = f"{len(kids)} layers inside, not shown"
                self.left += len(kids)
            else:
                d['kids'] = [self.layer(k, deep=deep + 1) for k in kids]
        return d

    def look(self, o, d, icon):
        lf = o.lf
        if icon:
            return
        key = 'color' if lf.kind == 'TEXT' else 'fill'
        if lf.shader:
            d['shader'] = lf.shader.get("lf_preset", "own")
        elif lf.image:
            d[key] = "picture"
        elif lf.fill_on:
            d[key] = {'from': _paint(self.s, lf, 'fill'), 'to': _hex(lf.fill2), 'angle': _n(lf.grad_angle)} if lf.grad_on else _paint(self.s, lf, 'fill')
        if lf.stroke_on:
            d['stroke'] = {'color': _paint(self.s, lf, 'stroke'), 'width': _n(lf.stroke_w)}
        if lf.radii_on:
            d['radius'] = [_n(getattr(lf, k)) for k in ('r_tl', 'r_tr', 'r_br', 'r_bl')]
        elif lf.radius:
            d['radius'] = _n(lf.radius)
        if lf.shadow_on:
            d['shadow'] = {'x': _n(lf.shadow_x), 'y': _n(lf.shadow_y), 'blur': _n(lf.shadow_blur), 'color': _hex(lf.shadow)}
        if lf.opacity < 100:
            d['opacity'] = _n(lf.opacity)
        if abs(o.rotation_euler.z) > 1e-3:
            d['rotate'] = _n(-math.degrees(o.rotation_euler.z))
        for k in ('depth', 'bevel'):
            if getattr(lf, k):
                d[k] = _n(getattr(lf, k))

    def meaning(self, lf, d):
        if lf.act == 'PAGE' and lf.act_to:
            d['link'] = "page:" + engine.title(lf.act_to)
        elif lf.act == 'URL' and lf.act_url:
            d['link'] = lf.act_url
        if lf.role != 'AUTO':
            d['role'] = lf.role.lower()
        if lf.alt:
            d['alt'] = lf.alt
        if lf.stick != 'NONE':
            d['stick'] = back(STICK)[lf.stick]


def describe(scene, about):
    """(the current design as text, {id: object name}, how many layers were left out). about: the layers the request is about."""
    w = Writer(scene)
    d = {}
    if scene.lf.tokens:
        d['styles'] = {t.name: _hex(t.color) for t in scene.lf.tokens}
    comps = [o for o in scene.objects if engine.is_layer(o) and o.lf.is_component]
    if comps:
        d['components'] = [{'name': engine.title(c), 'size': [_n(c.lf.w), _n(c.lf.h)],
                            'texts': {engine.title(k): k.lf.text for k in engine.walk(w.m, c) if k.lf.kind == 'TEXT'}} for c in comps[:60]]
    pages = engine.pages(scene)
    d['artboards'] = [{'id': w.id(p), 'name': engine.title(p), 'size': [_n(p.lf.w), _n(p.lf.h)]} for p in pages[:60]]
    if about:
        d['selected'] = [w.layer(o, top=engine.parent_of(o) is None) for o in about]
        around = []
        for o in about:
            p = engine.parent_of(o)
            if p is not None and p.name not in around:
                around.append(p.name)
                d.setdefault('around', []).append({'id': w.id(p), 'name': engine.title(p), 'size': [_n(p.lf.w), _n(p.lf.h)], 'layout': back(FLOW)[p.lf.mode],
                                                   'fill': _paint(scene, p.lf, 'fill') if p.lf.fill_on else None,
                                                   'layers': [engine.title(k) for k in w.m.get(p, ())][:40]})
    elif pages:                 # nothing selected: show one screen, so a new one can look like it
        full = max(pages, key=lambda p: min(120, len(engine.subtree(p))))
        if w.m.get(full):
            d['an existing artboard, for its style'] = w.layer(full, top=True)
    return json.dumps(d, ensure_ascii=False, separators=(",", ":")), w.names, w.left


# ---------------------------------------------------------------- from an answer to layers

def parse(text):
    """The JSON in an answer, whatever is wrapped around it."""
    t = text.strip()
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no design")
    t = t[a:b + 1]
    for fix in (lambda s: s, lambda s: re.sub(r",(\s*[}\]])", r"\1", s), lambda s: re.sub(r",(\s*[}\]])", r"\1", re.sub(r"[\x00-\x1f]", " ", s))):
        try:
            d = json.loads(fix(t))
            break
        except (ValueError, RecursionError):
            d = None
    if not isinstance(d, dict):
        raise ValueError("not readable")
    if 'do' not in d:
        d = {'do': [{'add': d, 'in': None}]} if 'type' in d else {**d, 'do': []}
    if not isinstance(d['do'], list):
        raise ValueError("not readable")
    return d


def num(v, lo=-20000.0, hi=20000.0, default=None):
    if isinstance(v, str):
        m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*(?:px|%)?\s*", v)
        v = float(m.group(1)) if m else None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return default
    return max(lo, min(hi, float(v)))


def words(v, most=80):
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(v))[:most]


class Builder:
    def __init__(self, scene, ids):
        self.s, self.ids = scene, dict(ids)
        self.made, self.changed, self.notes, self.links, self.count = [], [], [], [], 0
        self.gone = 0

    def note(self, t):
        if t not in self.notes:
            self.notes.append(t)

    def find(self, i):
        o = self.s.objects.get(self.ids.get(str(i), "")) if i is not None else None
        return o if o is not None and engine.is_layer(o) and not engine.borrowed(o) else None

    # ------------------------------------------------------------ settings

    def color(self, v):
        """(color, style name) or None."""
        if not isinstance(v, str) or not v.strip():
            return None
        v = v.strip()
        if v.startswith("$"):
            t = self.s.lf.tokens.get(v[1:].strip()) or next((t for t in self.s.lf.tokens if t.name.lower() == v[1:].strip().lower()), None)
            if t is None:
                self.note(f"There is no color style “{words(v[1:], 30)}”, so gray was used.")
                return (.5, .5, .5, 1), ""
            return tuple(t.color), t.name
        c = tone(v)
        return (c, "") if c else None

    def paint(self, r, v, a, token, on):
        if isinstance(v, dict) and 'from' in v:
            c, c2 = self.color(v.get('from')), self.color(v.get('to'))
            if c and c2:
                r[on], r['grad_on'], r['grad_type'], r['grad_mid'] = True, True, 'LINEAR', ""
                r[a], r[token], r['fill2'], r['grad_angle'] = c[0], c[1], c2[0], num(v.get('angle'), -360, 360, 0)
            return
        c = self.color(v)
        if c is None and v is not None and str(v).strip().lower() not in {'none', 'transparent', ''}:
            return                          # not a color: leave it as it was
        r[on] = c is not None
        if a == 'fill':
            r['grad_on'] = False
        if c:
            r[a], r[token] = c

    def props(self, d, kind, par, floating, new):
        """Turns what the AI wrote into a layer's own settings."""
        r, get = {}, d.get
        flows = par is not None and par.lf.mode != 'NONE' and not floating
        mode = FLOW.get(str(get('layout')).lower()) if 'layout' in d else None
        if kind == 'FRAME' and mode:
            r['mode'] = mode
        for k, s in (('w', 'sx'), ('h', 'sy')):
            v = get(k)
            if v is None:
                if new and mode in {'ROW', 'COL'}:
                    r[s] = 'HUG'            # as a browser would
                continue
            q = SIZE.get(v.lower()) if isinstance(v, str) else None
            if q == 'FILL' and flows:
                r[s] = 'FILL'
            elif q == 'FILL' and par is not None:
                r[s], r[k] = 'FIXED', getattr(par.lf, k)
                r['x' if k == 'w' else 'y'] = 0
                r['cx' if k == 'w' else 'cy'] = 'STRETCH'
            elif q == 'HUG' and (kind == 'TEXT' or kind == 'FRAME'):
                r[s] = 'HUG'
            elif num(v) is not None:
                r[s], r[k] = 'FIXED', num(v, 1)
        for k, a in (('min', 'min_w'), ('max', 'max_w')):
            if num(d.get(k), 0) is not None:
                r[a] = num(d[k], 0)
        if kind == 'TEXT' and r.get('sx') in {'FIXED', 'FILL'} and 'h' not in d:
            r['sy'] = 'HUG'
        for k in ('x', 'y'):
            if num(get(k)) is not None and not flows:
                r[k] = num(get(k))
        if isinstance(get('pin'), dict):
            for k, a in (('x', 'cx'), ('y', 'cy')):
                if d['pin'].get(k) in PIN:
                    r[a] = PIN[d['pin'][k]]
        if 'float' in d:
            r['floating'] = bool(d['float'])
        if 'hidden' in d:
            r['visible'] = not d['hidden']
        if kind == 'FRAME':
            self.frame(d, r)
        if kind == 'TEXT':
            self.words(d, r)
        else:
            if 'fill' in d and d['fill'] != "picture":
                self.paint(r, d['fill'], 'fill', 'fill_token', 'fill_on')
            elif new and kind in {'FRAME', 'VECTOR'} and par is not None:
                r['fill_on'] = False
        self.edges(d, r, kind)
        self.behavior(d, r)
        return r

    def frame(self, d, r):
        if num(d.get('gap')) is not None:
            r['gap'] = num(d['gap'], 0)
        p = d.get('pad')
        if p is not None:
            p = p if isinstance(p, (list, tuple)) else [p]
            p = [num(v, 0, default=0) for v in p]
            p = p * 4 if len(p) == 1 else [p[0], p[1], p[0], p[1]] if len(p) == 2 else (p + [0] * 4)[:4]
            r.update(zip(('pt', 'pr', 'pb', 'pl'), p))
        for k in ('main', 'cross'):
            v = SPOT.get(str(d.get(k)).lower())
            if v and not (k == 'cross' and v == 'BETWEEN'):
                r[k] = v
        for k in ('wrap', 'clip'):
            if k in d:
                r[k] = bool(d[k])
        if 'scroll' in d:
            r['scroll'] = ROLL.get(str(d['scroll']).lower(), 'NONE')
            if r['scroll'] != 'NONE':
                r['clip'] = True

    def words(self, d, r):
        if 'text' in d:
            r['text'], r['tints'] = words(d['text'], 5000), ""
        if num(d.get('size')) is not None:
            r['size'] = num(d['size'], 1, 2000)
        w = num(d.get('weight'))
        if w is None and isinstance(d.get('weight'), str):
            w = {'regular': 400, 'normal': 400, 'medium': 500, 'semibold': 600, 'bold': 700}.get(d['weight'].lower())
        if w is not None:
            r['weight'] = str(min((400, 500, 600, 700), key=lambda q: abs(q - w)))
        if str(d.get('align')).upper() in {'LEFT', 'CENTER', 'RIGHT'}:
            r['align'] = d['align'].upper()
        v = num(d.get('line'))
        if v is not None:
            size = r.get('size') or 16
            r['line_height'] = v * size if 0 < v < 4 else max(0, v)     # 1.4 is meant as a multiple
        if num(d.get('spacing')) is not None:
            r['spacing'] = num(d['spacing'], -50, 500)
        c = d.get('color', d.get('fill'))
        if 'color' in d or 'fill' in d:
            self.paint(r, c, 'fill', 'fill_token', 'fill_on')

    def edges(self, d, r, kind):
        if 'stroke' in d:
            s = d['stroke']
            s = {'color': s} if isinstance(s, str) else s
            c = self.color(s.get('color')) if isinstance(s, dict) else None
            r['stroke_on'] = c is not None
            if c:
                r['stroke'], r['stroke_token'] = c
                r['stroke_w'] = num(s.get('width'), 0, 500, 1)
                if kind == 'VECTOR':
                    r['stroke_at'], r['cap'], r['join'] = 'MID', 'ROUND', 'ROUND'
        v = d.get('radius')
        if isinstance(v, (list, tuple)) and len(v) == 4:
            r['radii_on'] = True
            r.update(zip(('r_tl', 'r_tr', 'r_br', 'r_bl'), (num(q, 0, default=0) for q in v)))
        elif num(v) is not None:
            r['radii_on'], r['radius'] = False, num(v, 0)
        if 'shadow' in d:
            s = d['shadow']
            r['shadow_on'] = isinstance(s, dict)
            if isinstance(s, dict):
                c = self.color(s.get('color'))
                r['shadow'] = c[0] if c else (0, 0, 0, .15)
                r['shadow_x'], r['shadow_y'], r['shadow_blur'] = num(s.get('x'), default=0), num(s.get('y'), default=4), num(s.get('blur'), 0, 500, 16)
        if num(d.get('opacity')) is not None:
            r['opacity'] = num(d['opacity'], 0, 100)
        for k in ('depth', 'bevel'):
            if num(d.get(k)) is not None:
                r[k] = num(d[k], 0, 2000)

    def behavior(self, d, r):
        from .props import ROLES
        v = str(d.get('role', "")).upper()
        if v in {q[0] for q in ROLES}:
            r['role'] = v
        if 'alt' in d:
            r['alt'] = words(d['alt'], 300)
        if 'stick' in d:
            r['stick'] = STICK.get(str(d['stick']).lower(), 'NONE')
        h = d.get('hover')
        if isinstance(h, dict):
            r['h_on'] = True
            c = self.color(h.get('fill'))
            if c:
                r['h_fill_on'], r['h_fill'] = True, c[0]
            if num(h.get('opacity')) is not None:
                r['h_opacity'] = num(h['opacity'], 0, 100)
            if num(h.get('scale')) is not None:
                v = num(h['scale'], 0, 300)
                r['h_scale'] = max(10, v * 100 if v < 4 else v)

    # ------------------------------------------------------------ steps

    def put(self, o, r):
        for k, v in r.items():
            try:
                setattr(o.lf, k, v)
            except (TypeError, ValueError):
                continue
            engine._override(o, k)

    def extras(self, o, d):
        if num(d.get('rotate')) is not None:
            o.rotation_euler.z = -math.radians(num(d['rotate'], -3600, 3600))
        k = str(d.get('shader', "")).upper()
        if k:
            from . import shaders
            if k in shaders.PRESETS:
                self.put(o, {'shader': shaders.make(self.s, k), 'fill_on': True})
            elif k in {"NONE", "NULL"}:
                self.put(o, {'shader': None})
        if isinstance(d.get('link'), str) or 'link' in d and d['link'] is None:
            self.links.append((o.name, d['link']))
        if d.get('component') and o.lf.kind == 'FRAME' and not o.lf.component and not o.lf.src:
            o.lf.is_component = True

    def add(self, d, par, deep=0):
        if not isinstance(d, dict):
            return None
        if self.count >= MOST or deep > DEEP:
            self.note(f"The answer had more than {MOST} layers. The rest was left out.")
            return None
        self.count += 1
        t = str(d.get('type', "frame" if 'kids' in d or 'layout' in d else "text" if 'text' in d else "rect")).lower()
        name = words(d.get('name') or d.get('text') or "") or t.capitalize()
        name = name.replace("\n", " ")[:40]
        if par is None and t != 'frame':
            self.note("Something was meant to stand outside the artboards. It got one of its own.")
            d, t, name = {'type': 'frame', 'name': "Loose parts", 'layout': 'column', 'w': 'hug', 'h': 'hug', 'pad': 24, 'fill': "#FFFFFF", 'kids': [d]}, 'frame', "Loose parts"
        if t == 'copy':
            o = self.copy(d, par, name)
        elif t == 'icon':
            o = self.icon(d, par, name)
        elif t == 'path':
            o = self.path(d, par, name)
        else:
            kind = KIND.get(t, 'FRAME' if d.get('kids') else 'RECT')
            o = engine.new_layer(self.s, kind, par, name, x=0, y=0)
            self.put(o, {'gap': 0, **self.props(d, kind, par, bool(d.get('float')), True)} if kind == 'FRAME' else self.props(d, kind, par, bool(d.get('float')), True))
            if kind == 'FRAME' and 'clip' not in d and o.lf.scroll == 'NONE':
                o.lf.clip = par is None
        if o is None:
            return None
        if d.get('id') is not None:
            self.ids[str(d['id'])[:80]] = o.name
        if t in {'copy', 'icon', 'path'}:
            keep = {k: v for k, v in d.items() if k in {'x', 'y', 'pin', 'float', 'opacity', 'role', 'alt', 'stick', 'hover', 'hidden', 'shadow'}
                    or t != 'icon' and k in {'w', 'h'}}
            self.put(o, self.props(keep, o.lf.kind if t != 'icon' else 'RECT', par, bool(d.get('float')), False))
        self.extras(o, d)
        if o.lf.kind == 'FRAME' and t == 'frame':
            for k in d.get('kids') or () if isinstance(d.get('kids'), (list, tuple)) else ():
                self.add(k, o, deep + 1)
            if o.lf.mode == 'NONE' and 'FILL' not in {o.lf.sx, o.lf.sy}:        # what is in it was placed for this size
                o.lf.lw, o.lf.lh = o.lf.w, o.lf.h
        return o

    def icon(self, d, par, name):
        from . import templates
        size, key = num(d.get('size', d.get('w')), 4, 2000, 24), str(d.get('icon', "")).upper()
        src = words(d['d'], 20000) if isinstance(d.get('d'), str) else templates.ICONS.get(key)
        if not src:
            self.note(f"There is no icon called “{words(key.lower(), 30)}”. A circle stands in for it.")
            src = "M12 4A8 8 0 1 1 12 20A8 8 0 1 1 12 4Z"
        if not name.lower().endswith("icon"):
            name += " icon"
        f = engine.new_layer(self.s, 'FRAME', par, name, x=0, y=0, w=size, h=size, fill_on=False, clip=False)
        k = size / 24
        try:
            p = path.move(path.parse(src), lambda x, y: (x * k, y * k))
        except Exception:
            self.note(f"The drawing of “{name}” couldn't be read.")
            p = path.move(path.parse(templates.ICONS['BOX']), lambda x, y: (x * k, y * k))
        o = pen.new_path(self.s, f, p, "Shape", stroke_on=True, stroke_w=num(d.get('line'), .2, 100, 1.8) * k, stroke_at='MID', cap='ROUND', join='ROUND')
        self.put(o, dict(zip(('stroke', 'stroke_token'), self.color(d.get('color')) or ((.1, .1, .12, 1), ""))))
        f.lf.lw, f.lf.lh = size, size
        o.lf.cx = o.lf.cy = 'SCALE'
        self.count += 1
        return f

    def path(self, d, par, name):
        try:
            p = path.parse(words(d.get('d', ""), 60000))
            x0, y0, x1, y1 = path.box(p)
        except Exception:
            self.note(f"The drawing “{name}” couldn't be read, so it was left out.")
            return None
        b = d.get('box')
        bw, bh = (num(b[0], .01), num(b[1], .01)) if isinstance(b, (list, tuple)) and len(b) == 2 else (None, None)
        w, h = num(d.get('w'), 1), num(d.get('h'), 1)
        kx = w / (bw or max(.01, x1 - x0)) if w else h / (bh or max(.01, y1 - y0)) if h else 1
        ky = h / (bh or max(.01, y1 - y0)) if h else kx
        ox, oy = num(d.get('x'), default=0), num(d.get('y'), default=0)
        o = pen.new_path(self.s, par, path.move(p, lambda x, y: ((x - (0 if bw else x0)) * kx + ox, (y - (0 if bh else y0)) * ky + oy)), name)
        r = {}
        self.paint(r, d.get('fill'), 'fill', 'fill_token', 'fill_on')
        self.edges(d, r, 'VECTOR')
        if not r.get('fill_on') and not r.get('stroke_on'):
            r['fill_on'], r['fill'] = True, (.5, .5, .5, 1)
        self.put(o, r)
        d_extra = {k: v for k, v in d.items() if k in {'pin', 'opacity', 'role', 'alt', 'float', 'stick', 'hidden', 'shadow'}}
        self.put(o, self.props(d_extra, 'VECTOR', par, bool(d.get('float')), False))
        return o

    def copy(self, d, par, name):
        want = str(d.get('of', d.get('name', ""))).strip().lower()
        c = next((o for o in self.s.objects if engine.is_layer(o) and o.lf.is_component and engine.title(o).lower() == want), None)
        if c is None or par is not None and c in engine.chain(par):
            self.note(f"There is no component called “{words(d.get('of', ''), 30)}”, so its copy was left out.")
            return None
        o = engine.instance(self.s, c, par)
        engine.sync_components(self.s)
        o.lf.x = o.lf.y = 0
        t = d.get('texts')
        if isinstance(t, dict):
            say = {str(k).lower(): v for k, v in t.items()}
            for k in engine.subtree(o):
                v = say.get(engine.title(k).lower())
                if k.lf.kind == 'TEXT' and v is not None:
                    self.put(k, {'text': words(v, 5000)})
        return o

    def place(self, o, par, at):
        kids = [k for k in engine.tree(self.s).get(par, []) if k != o]
        i = num(at, 0, len(kids), len(kids))
        kids.insert(int(i), o)
        for n, k in enumerate(kids):
            k.lf.order = n

    def step(self, d):
        if not isinstance(d, dict):
            return
        if 'add' in d:
            par = self.find(d.get('in'))
            if d.get('in') is not None and par is None:
                self.note("A layer was meant for a frame that isn't there. It was put on an artboard of its own.")
            if par is not None and (par.lf.kind != 'FRAME' or par.lf.src or par.lf.component and not par.lf.bp):
                self.note(f"Nothing can be added inside “{engine.title(par)}”, because it is a copy or not a frame.")
                return
            o = self.add(d['add'], par)
            if o is not None:
                if par is None:
                    self.outside(o)
                else:
                    self.place(o, par, d.get('at'))
                self.made.append(o.name)
        elif 'duplicate' in d:
            self.twin(d)
        elif 'set' in d and isinstance(d.get('to'), dict):
            o = self.find(d['set'])
            if o is None:
                self.note("One change was meant for a layer that isn't there anymore.")
                return
            self.change(o, d['to'])
            self.changed.append(o.name)
        elif 'remove' in d:
            o = self.find(d['remove'])
            if o is not None and o.lf.src:
                self.put(o, {'visible': False})         # a copy keeps the layers of its component, but can hide them
                self.changed.append(o.name)
            elif o is not None:
                self.gone += len(engine.subtree(o))
                engine.remove([o])
        elif 'move' in d:
            o, par = self.find(d['move']), self.find(d.get('in'))
            if o is None or par is None or o.lf.src or par.lf.src or par.lf.kind != 'FRAME' or par.lf.component or o in engine.chain(par):
                self.note("One layer couldn't be moved to where the answer wanted it.")
                return
            engine.reparent(o, par)
            self.place(o, par, d.get('at'))
            self.changed.append(o.name)

    def twin(self, d):
        o = self.find(d['duplicate'])
        if o is None or o.lf.src or self.count + len(engine.subtree(o)) > MOST:
            self.note("One layer couldn't be duplicated.")
            return
        par, pairs = engine.parent_of(o), {}
        self.count += len(engine.subtree(o))
        c = engine.duplicate(self.s, o, par, whole=True, pairs=pairs)
        if d.get('name'):
            c.lf.label = words(d['name'], 40)      # may rename it, so before it is noted
        n = words(d.get('as') or "copy", 40)
        self.ids[n] = c.name
        for i, name in list(self.ids.items()):
            k = pairs.get(self.s.objects.get(name))
            if k is not None:
                self.ids[f"{n}.{i}"] = k.name
        if par is None:
            self.outside(c)
        else:
            self.place(c, par, engine.tree(self.s)[par].index(o) + 1 if d.get('at') is None else d['at'])
        self.made.append(c.name)

    def change(self, o, d):
        lf, par = o.lf, engine.parent_of(o)
        inner = [k for k in o.children if engine.is_layer(k)]
        if lf.kind == 'FRAME' and ('color' in d or 'size' in d) and len(inner) == 1 and inner[0].lf.kind == 'VECTOR':       # an icon
            c = self.color(d.get('color'))
            if c:
                a = 'stroke' if inner[0].lf.stroke_on else 'fill'
                self.put(inner[0], {a: c[0], a + '_token': c[1]})
            if num(d.get('size'), 4) is not None:
                self.put(o, {'w': num(d['size'], 4), 'h': num(d['size'], 4)})
        free = bool(d['float']) if 'float' in d else lf.floating
        if lf.kind == 'TEXT' and 'line' in d and 'size' not in d:
            v = num(d['line'])
            d = {**d, 'line': v * lf.size if v is not None and 0 < v < 4 else v}
        r = self.props(d, lf.kind, par, free, False)
        if 'mode' in r and r['mode'] == 'NONE':
            for s in ('sx', 'sy'):
                if r.get(s, getattr(lf, s)) == 'HUG':
                    r[s] = 'FIXED'
        self.put(o, r)
        if 'name' in d and not lf.src:
            lf.label = words(d['name'], 40) or lf.label
        self.extras(o, d)
        for k in d.get('kids') or () if isinstance(d.get('kids'), (list, tuple)) and lf.kind == 'FRAME' and not lf.src and not lf.component else ():
            if isinstance(k, dict) and self.find(k.get('id')) is None:      # new parts written inside a change
                self.add(k, o)

    def outside(self, o):
        """Artboards stand side by side."""
        rest = [r for r in engine.tree(self.s).get(None, ()) if r != o]
        o.lf.x = max((r.lf.x + r.lf.w for r in rest), default=-80) + 80
        o.lf.y = min((r.lf.y for r in rest if engine.is_page(r)), default=0)
        o.lf.floating = False

    def connect(self):
        pages = {engine.title(p).lower(): p for p in engine.pages(self.s)}
        for n, to in self.links:
            o = self.s.objects.get(n)
            if o is None:
                continue
            if not to:
                self.put(o, {'act': 'NONE'})
            elif to.lower().startswith("page:"):
                p = pages.get(to[5:].strip().lower())
                if p is not None and p not in engine.chain(o):
                    self.put(o, {'act': 'PAGE', 'act_to': p})
            elif re.match(r"(https?://|mailto:|tel:)", to.strip(), re.I):
                self.put(o, {'act': 'URL', 'act_url': words(to.strip(), 500)})


def apply(scene, answer, ids):
    """Carry out an answer. Returns the Builder, with names of what was made and changed."""
    b = Builder(scene, ids)
    with engine.quiet():
        if isinstance(answer.get('styles'), dict):
            for k, v in list(answer['styles'].items())[:60]:
                c = tone(v)
                if c and words(k, 40).strip():
                    t = scene.lf.tokens.get(words(k, 40).strip())
                    if t is None:
                        t = scene.lf.tokens.add()
                        t.name = words(k, 40).strip()
                    t.color = c
        for d in answer['do'][:2000]:
            try:
                b.step(d)
            except (KeyError, TypeError, ValueError, AttributeError, IndexError, ReferenceError) as e:
                print("UXFrame AI:", type(e).__name__, e)
                b.note("Part of the answer couldn't be used.")
        engine.refresh_now(scene)
        for r in engine.tree(scene).get(None, ()):
            if r.name in b.made:
                b.outside(r)                # now that their sizes are known
                engine.refresh_now(scene, r)
        b.connect()
    engine.refresh(scene)
    return b


# ---------------------------------------------------------------- a second look

def problems(scene, roots):
    """What looks wrong in these layers, in words: [(layer name, sentence)]."""
    from . import web
    m, out = engine.tree(scene), []
    say = lambda o, t: out.append((o.name, t))
    q = lambda o: f"“{engine.title(o)[:28]}”"
    for root in roots:
        layers = [root, *engine.walk(m, root)]
        for o in dict.fromkeys(layers):
            lf = o.lf
            if not lf.visible or lf.kind == 'NONE':
                continue
            p = engine.parent_of(o)
            if lf.kind == 'TEXT':
                if lf.size < 11:
                    say(o, f"{q(o)} is very small text ({lf.size:.0f} pixels).")
                if lf.w < lf.size * 1.2 and len(lf.text) > 3:
                    say(o, f"{q(o)} has no room for its text.")
            if p is not None and p in layers and lf.stick != 'FIXED':
                over = [(lf.x + lf.w - p.lf.w, "wide", p.lf.scroll in {'X', 'BOTH'}), (lf.y + lf.h - p.lf.h, "tall", p.lf.scroll in {'Y', 'BOTH'})]
                flows = p.lf.mode != 'NONE' and not lf.floating
                for v, word, rolls in over:
                    if v > 1.5 and not rolls and (flows or lf.kind == 'TEXT' and p.lf.clip):
                        say(o, f"{q(o)} is {v:.0f} pixels too {word} for {q(p)}.")
            if lf.kind == 'FRAME' and lf.mode == 'NONE' and not lf.component:
                t = [k for k in m.get(o, ()) if k.lf.kind == 'TEXT' and k.lf.visible]
                for i, a in enumerate(t):
                    for b in t[i + 1:]:
                        w = min(a.lf.x + a.lf.w, b.lf.x + b.lf.w) - max(a.lf.x, b.lf.x)
                        h = min(a.lf.y + a.lf.h, b.lf.y + b.lf.h) - max(a.lf.y, b.lf.y)
                        if w > 2 and h > min(a.lf.h, b.lf.h) * .3:
                            say(a, f"{q(a)} and {q(b)} overlap.")
        for o, ratio, need in web.unreadable(scene, m, root):
            say(o, f"{q(o)} is hard to read: contrast {ratio:.1f}, needs {need}.")
    seen = set()
    return [q for q in out if not (q[1] in seen or seen.add(q[1]))]
