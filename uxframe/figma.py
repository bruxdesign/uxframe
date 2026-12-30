"""Opens designs from Figma.

The UXFrame Export plugin describes a design in one JSON file. Layers, auto layout, components, color styles and pictures
become the same things here, so they can be edited like anything drawn in UXFrame. What has no counterpart is replaced by
the closest thing and listed in a report."""
import base64
import binascii
import json
import math
import os
import re
import bpy
from bpy.props import CollectionProperty, StringProperty
from bpy.types import Operator
from . import engine, fontfind, grad, parts, path, pen, typeset, view

BIGGEST = 400_000_000
BOXES = {'FRAME', 'COMPONENT', 'COMPONENT_SET', 'INSTANCE', 'GROUP', 'SECTION'}
OPS = {'UNION': 'UNION', 'SUBTRACT': 'SUBTRACT', 'INTERSECT': 'INTERSECT', 'EXCLUDE': 'EXCLUDE'}
CON = {'MIN': 'START', 'LEFT': 'START', 'TOP': 'START', 'MAX': 'END', 'RIGHT': 'END', 'BOTTOM': 'END', 'CENTER': 'CENTER',
       'STRETCH': 'STRETCH', 'LEFT_RIGHT': 'STRETCH', 'TOP_BOTTOM': 'STRETCH', 'SCALE': 'SCALE'}
ALIGN = {'MIN': 'START', 'CENTER': 'CENTER', 'MAX': 'END', 'SPACE_BETWEEN': 'BETWEEN'}
GRADS = {'GRADIENT_LINEAR': 'LINEAR', 'GRADIENT_RADIAL': 'RADIAL', 'GRADIENT_ANGULAR': 'ANGULAR', 'GRADIENT_DIAMOND': 'DIAMOND'}
ONE = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


# ---------------------------------------------------------------- numbers

def _mat(m):
    """Figma's rows as (a, b, c, d, e, f), the order SVG uses."""
    return m[0][0], m[1][0], m[0][1], m[1][1], m[0][2], m[1][2]


def _inv(m):
    a, b, c, d, e, f = m
    k = a * d - b * c
    if abs(k) < 1e-12:
        return ONE
    return d / k, -b / k, -c / k, a / k, (c * f - d * e) / k, (b * e - a * f) / k


def _mul(m, n):
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return a * p + c * q, b * p + d * q, a * r + c * s, b * r + d * s, a * t + c * u + e, b * t + d * u + f


def _run(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def _over(top, low):
    """One color painted over another."""
    a = top[3] + low[3] * (1 - top[3])
    if a <= 0:
        return 0.0, 0.0, 0.0, 0.0
    return (*((t * top[3] + b * low[3] * (1 - top[3])) / a for t, b in zip(top[:3], low[:3])), a)


def _plain_color(p):
    return (*p['c'], p.get('o', 1))


def _solid(p):
    return p['t'] == 'SOLID'


# ---------------------------------------------------------------- colors and pictures

def _stops(p):
    out, at = [], 0.0
    for s in p['stops']:
        at = min(1.0, max(at, s[0]))
        out.append((at, (s[1], s[2], s[3], s[4] * p.get('o', 1))))
    return out if len(out) > 1 else out * 2


def _fine(s):
    """More stops, so that blending with another layer of color stays true between them."""
    out = [s[0]]
    for (a, c), (b, d) in zip(s, s[1:]):
        if abs(c[3] - d[3]) > .01 and b - a > .05:
            out += [(a + (b - a) * i / 4, tuple(x + (y - x) * i / 4 for x, y in zip(c, d))) for i in (1, 2, 3)]
        out.append((b, d))
    return out


def _covers(p):
    """Does a paint hide everything below it?"""
    if p.get('o', 1) < .999 or p.get('blend'):
        return False
    return p['t'] != 'IMAGE' if 'stops' not in p else all(s[4] > .999 for s in p['stops'])


def _merge(paints):
    """Few paints that look the same as many. Bottom first."""
    i = max((i for i, p in enumerate(paints) if _covers(p)), default=0)
    out = []
    for p in paints[i:]:
        low = out[-1] if out else None
        if low and _solid(low) and _solid(p):
            c = _over(_plain_color(p), _plain_color(low))
            out[-1] = {'t': 'SOLID', 'c': list(c[:3]), 'o': c[3]}
        elif low and _solid(low) and 'stops' in p:
            c = _plain_color(low)
            out[-1] = {**p, 'o': 1, 'stops': [[a, *_over(k, c)] for a, k in _fine(_stops(p))]}
        elif low and 'stops' in low and _solid(p):
            c = _plain_color(p)
            out[-1] = {**low, 'o': 1, 'stops': [[a, *_over(c, k)] for a, k in _stops(low)]}
        else:
            out.append(p)
    return out


class Reader:
    def __init__(self, scene, data, beside=""):
        self.scene, self.data, self.beside = scene, data, beside
        self.made, self.nodes, self.up = {}, {}, {}
        self.uses, self.clicks, self.notes, self.images, self.names = [], [], {}, {}, {}
        self.count = 0

    def note(self, what, n=None):
        self.notes.setdefault(what, [])
        if n is not None and n['name'] not in self.notes[what]:
            self.notes[what].append(n['name'])

    # ------------------------------------------------------------ colors

    def token(self, key):
        """The color style for one of Figma's styles or variables."""
        t = self.data['tokens'].get(key) if key else None
        if not t:
            return ""
        if key not in self.names:
            ts, n, i = self.scene.lf.tokens, t['name'], 2
            same = lambda x: all(abs(a - b) < .003 for a, b in zip(x.color, t['color']))
            while ts.get(n) and not (same(ts[n]) and not ts[n].lib):
                n, i = f"{t['name']} {i}", i + 1
            if not ts.get(n):
                x = ts.add()
                x.name, x.color = n, t['color']
            self.names[key] = n
        return self.names[key]

    def image(self, key, n):
        if key not in self.images:
            self.images[key] = None
            have = next((im for im in bpy.data.images if im.get("lf_figma") == key), None)
            raw = self.data.get('images', {}).get(key)
            if have:
                self.images[key] = have
            elif raw:
                try:
                    b = base64.b64decode(raw)
                    im = bpy.data.images.new(f"Figma {n['name']}"[:50], 1, 1)
                    im.pack(data=b, data_len=len(b))
                    im.source = 'FILE'
                    if im.size[0] > 0:
                        im["lf_figma"] = key
                        self.images[key] = im
                except (binascii.Error, RuntimeError):
                    pass
        if self.images[key] is None:
            self.note("Pictures that couldn't be read are gray", n)
        return self.images[key]

    def cropped(self, im, key, m):
        """The part of a picture a crop shows, as a picture of its own."""
        import numpy as np
        a, b, c, d, e, f = _mat(m)
        name = f"{key}{[round(v, 3) for v in (a, d, e, f)]}"
        have = next((q for q in bpy.data.images if q.get("lf_figma") == name), None)
        if have:
            return have
        w, h = im.size
        x0, x1 = sorted((round(e * w), round((e + a) * w)))
        y0, y1 = sorted((round(f * h), round((f + d) * h)))
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(w, max(x0 + 1, x1)), min(h, max(y0 + 1, y1))
        px = np.empty(w * h * 4, np.float32)
        im.pixels.foreach_get(px)
        px = px.reshape(h, w, 4)[h - y1:h - y0, x0:x1]
        out = bpy.data.images.new(im.name + " crop", x1 - x0, y1 - y0, alpha=True)
        out.colorspace_settings.name = im.colorspace_settings.name
        out.pixels.foreach_set(np.ascontiguousarray(px).ravel())
        out.pack()
        out["lf_figma"] = name
        return out

    def paint(self, p, n):
        """Settings that show one paint."""
        if _solid(p):
            r = dict(fill_on=True, fill=_plain_color(p), grad_on=False, image=None, fill_token="")
            if p.get('token') and p.get('o', 1) > .999:
                r['fill_token'] = self.token(p['token'])
            return r
        if p['t'] in GRADS:
            s = _stops(p)
            g = _inv(_mat(p['m']))
            at = ((0, .5), (1, .5), (0, 1)) if p['t'] == 'GRADIENT_LINEAR' else ((.5, .5), (1, .5), (.5, 1))
            return dict(fill_on=True, fill=s[0][1], fill2=s[-1][1], grad_on=True, grad_type=GRADS[p['t']], grad_a=s[0][0],
                        grad_b=s[-1][0], grad_mid=grad.write_mid(s[1:-1]), grad_free=True, image=None, fill_token="",
                        grad_pts=tuple(v for q in at for v in _run(g, *q)))
        if p['t'] == 'IMAGE':
            im = self.image(p.get('image'), n)
            if im is None:
                return dict(fill_on=True, fill=(.8, .8, .82, p.get('o', 1)), grad_on=False, image=None, fill_token="")
            if p.get('fit') in {'CROP', 'STRETCH'} and p.get('m'):
                a, b, c, d, e, f = _mat(p['m'])
                if abs(b) + abs(c) > 1e-3 or a <= 0 or d <= 0:
                    self.note("Turned pictures inside a shape are shown upright", n)
                elif abs(a - 1) + abs(d - 1) + abs(e) + abs(f) > 2e-3:
                    im = self.cropped(im, p['image'], p['m'])
            elif p.get('fit') in {'FIT', 'TILE'}:
                self.note("Pictures set to Fit or Tile fill their shape instead", n)
            return dict(fill_on=True, fill=(1, 1, 1, p.get('o', 1)), grad_on=False, image=im, fill_token="")
        self.note("Fills of a kind UXFrame doesn't have, such as video or patterns, are gray", n)
        return dict(fill_on=True, fill=(.8, .8, .82, 1), grad_on=False, image=None, fill_token="")

    def fills(self, n, paints):
        """(settings, paints that need a layer of their own above)"""
        ps = _merge([p for p in paints or () if p.get('o', 1) > 0])
        if not ps:
            return dict(fill_on=False, grad_on=False, image=None, fill_token=""), []
        if any(p.get('blend') for p in ps):
            self.note("Blend modes of single fills are left out", n)
        return self.paint(ps[0], n), ps[1:]

    def strokes(self, n):
        ps = _merge(n.get('strokes') or [])
        w = n.get('sw', 1)
        if not ps or not (max(w) if isinstance(w, list) else w):
            return dict(stroke_on=False, stroke_token=""), []
        p = ps[-1]
        if _solid(p):
            c, tok = _plain_color(p), self.token(p.get('token')) if p.get('o', 1) > .999 else ""
        else:
            c, tok = grad.color_at(_stops(p), .5) if 'stops' in p else (.5, .5, .5, 1), ""
            self.note("Strokes with a gradient or picture have one color", n)
        r = dict(stroke_on=True, stroke=c, stroke_token=tok, stroke_at={'INSIDE': 'IN', 'OUTSIDE': 'OUT'}.get(n.get('at'), 'MID'),
                 cap={'ROUND': 'ROUND', 'SQUARE': 'SQUARE'}.get(n.get('cap'), 'BUTT'),
                 join={'ROUND': 'ROUND', 'BEVEL': 'BEVEL'}.get(n.get('join'), 'MITER'), dash_on=False)
        if n.get('cap') not in {None, 'NONE', 'ROUND', 'SQUARE'}:
            self.note("Arrowheads on lines are left out", n)
        d = n.get('dash')
        if d:
            r.update(dash_on=True, dash=d[0], dash_gap=d[1] if len(d) > 1 else d[0])
        if isinstance(w, list):
            if max(w) - min(w) < 1e-3:
                w = w[0]
            else:           # a line on some sides only becomes thin layers
                return dict(stroke_on=False, stroke_token=""), [(i, v, c, tok) for i, v in enumerate(w) if v > 0]
        r['stroke_w'] = w
        return r, []

    def effects(self, n):
        r = dict(shadow_on=False, extra_css="")
        es = n.get('effects') or []
        css = []
        drops = [e for e in es if e['t'] == 'DROP_SHADOW']
        if drops:
            e = max(drops, key=lambda e: e['c'][3] * (e['r'] + abs(e['x']) + abs(e['y']) + 1))
            r.update(shadow_on=True, shadow=tuple(e['c']), shadow_x=e['x'], shadow_y=e['y'], shadow_blur=e['r'], shadow_spread=e['s'])
        boxy = n['type'] not in {'TEXT', 'VECTOR', 'STAR', 'POLYGON', 'BOOLEAN_OPERATION', 'LINE'}
        inner = [e for e in es if e['t'] == 'INNER_SHADOW']
        if len(drops) > 1:
            self.note("Layers have one drop shadow. The strongest is kept" + (", and the website shows all" if boxy else ""), n)
        if inner:
            self.note("Inner shadows show on the website only" if boxy else "Inner shadows are left out", n)
        if boxy and (inner or len(drops) > 1):
            css.append("box-shadow: " + ", ".join(
                ("inset " if e in inner else "") + f"{e['x']:g}px {e['y']:g}px {e['r']:g}px {e['s']:g}px rgba({', '.join(str(round(v * 255)) for v in e['c'][:3])}, {e['c'][3]:g})"
                for e in drops + inner))
        for e in es:
            if e['t'] == 'LAYER_BLUR':
                css.append(f"filter: blur({e['r'] / 2:g}px)")
                self.note("Blur shows on the website only", n)
            elif e['t'] == 'BACKGROUND_BLUR':
                css.append(f"backdrop-filter: blur({e['r'] / 2:g}px)")
                self.note("Blur shows on the website only", n)
            elif e['t'] not in {'DROP_SHADOW', 'INNER_SHADOW'}:
                self.note("Noise, texture and glass effects are left out", n)
        if n.get('blend'):
            css.append("mix-blend-mode: " + {'LINEAR_BURN': 'color-burn', 'LINEAR_DODGE': 'plus-lighter'}.get(
                n['blend'], n['blend'].lower().replace("_", "-")))
            self.note("Blend modes show on the website only", n)
        r['extra_css'] = "; ".join(css)
        return r

    # ------------------------------------------------------------ text

    def font(self, n, q):
        """(font file, weight, extra CSS)"""
        w, it = fontfind.style(q['style'])
        w = q.get('weight') or w
        near = '400' if w <= 400 else '500' if w <= 500 else '600' if w <= 600 else '700'
        if q['font'].lower() in {"inter", "inter variable"} and not it and 400 <= w <= 700:
            return "", near
        p, exact = fontfind.find(q['font'], q['style'], self.beside)
        if p and (exact or q['font'].lower() != "inter"):
            if not exact:
                self.note(f"{q['font']} {q['style']} isn't on this computer, so the closest style of it is used")
            return p, near
        self.note(f"{q['font']} {q['style']} isn't on this computer, so Inter is used" if q['font'].lower() != "inter" else
                  f"Inter {q['style']} isn't on this computer, so the closest style is used")
        return "", near

    def text(self, n):
        runs = n.get('runs') or []
        if not runs:
            return dict(text=n.get('text', ""), size=16)
        most = {}
        for k in runs:
            f = k['font'], k['style'], k['size']
            most[f] = most.get(f, 0) + k['b'] - k['a']
        most = max(most, key=most.get)
        q = max((k for k in runs if (k['font'], k['style'], k['size']) == most), key=lambda q: q['b'] - q['a'])
        full, t = n['text'], ""
        for k in runs:          # Figma counts in UTF-16 units
            s = _u16(full, k['a'], k['b'])
            t += {'UPPER': s.upper(), 'LOWER': s.lower(), 'TITLE': s.title()}.get(k.get('caps'), s)
        t = t.replace("\u2028", "\n").rstrip("\n") or " "
        r, more = self.fills(n, q.get('fills') or n.get('fills'))
        if more:
            self.note("Text has one fill. The lowest is kept", n)
        r['font_file'], r['weight'] = self.font(n, q)
        size = r['size'] = q['size']
        unit, v = q['spacing']
        r['spacing'] = v if unit == 'PERCENT' else v / size * 100
        unit, v = q['line']
        r['line_height'] = 0 if unit == 'AUTO' else v if unit == 'PIXELS' else size * v / 100
        if unit == 'AUTO' and r['font_file'] and n.get('resize') == 'WIDTH_AND_HEIGHT':
            r['line_height'] = n['h'] / (t.count("\n") + 1)
        r['align'] = {'CENTER': 'CENTER', 'RIGHT': 'RIGHT'}.get(n.get('align'), 'LEFT')
        r['text'] = t
        # Words in another color stay that way. A layer has one font, size and weight.
        tints, at = [], 0
        for k in runs:
            a, at = at, at + len(_u16(full, k['a'], k['b']))
            ps = _merge(k.get('fills') or [])
            if ps and _solid(ps[0]) and not r['grad_on'] and not r['image']:
                c = _plain_color(ps[0])
                if any(abs(x - y) > .004 for x, y in zip(c, r.get('fill', c))):
                    tints.append((a, min(at, len(t)), c))
        r['tints'] = typeset.write_tints(tints)
        if any((k['font'], k['style'], k['size']) != (q['font'], q['style'], q['size']) for k in runs):
            self.note("Text with several sizes, weights or fonts uses the one most of it has", n)
        if n.get('para') and "\n" in t:
            self.note("Extra space between paragraphs is left out", n)
        if q.get('deco') in {'UNDERLINE', 'STRIKETHROUGH'}:
            r['deco'] = f"text-decoration: {'underline' if q['deco'] == 'UNDERLINE' else 'line-through'}"
            self.note("Underlines show on the website only", n)
        if any(k.get('caps') in {'SMALL_CAPS', 'SMALL_CAPS_FORCED'} for k in runs):
            self.note("Small caps are shown as ordinary letters", n)
        return r

    # ------------------------------------------------------------ outlines

    def outline(self, n):
        """(path, rule) in the layer's own pixels, for everything that isn't a box, ellipse or text."""
        t = n['type']
        if t == 'LINE':         # Figma draws lines above their place, with their ends inside their length
            w = n.get('sw', 0) if isinstance(n.get('sw', 0), (int, float)) else 0
            i = min(w / 2, n['w'] / 2.01) if n.get('cap') in {'ROUND', 'SQUARE'} else 0
            return [[False, [path.pt(i, -w / 2), path.pt(n['w'] - i, -w / 2)]]], 'NONZERO', 0
        if t == 'ELLIPSE':
            return _arc(n['w'], n['h'], *n['arc']), 'EVENODD', 0
        r = n.get('radius') or 0
        src = n.get('paths') if t == 'VECTOR' and not isinstance(r, str) else None
        if src is None:
            src, r = n.get('shape') or n.get('paths') or n.get('line'), 0
        p = []
        for _, d in src or ():
            p += path.parse(d)
        rule = 'EVENODD' if src and src[0][0] == 'EVENODD' else 'NONZERO'
        return p, rule, r if isinstance(r, (int, float)) else 0

    # ------------------------------------------------------------ one layer

    def flows(self, n):
        """Can UXFrame's auto layout do what this frame does?"""
        a = n.get('auto')
        if not a:
            return False
        kids = [k for k in n.get('kids', ()) if not k.get('free')]
        odd = a['mode'] not in {'HORIZONTAL', 'VERTICAL'} or a['gap'] < 0 or \
            (a['cross'] == 'BASELINE' and len({k['h'] for k in kids}) > 1) or \
            (a['wrap'] and (abs((a['gap'] if a.get('gap2') is None else a['gap2']) - a['gap']) > .1 or a['main'] == 'SPACE_BETWEEN' or a['mode'] == 'VERTICAL'))
        if odd:
            self.note("Grids, overlapping rows, baseline rows and wraps with two gaps are placed by hand instead of auto layout", n)
        return not odd

    def kind(self, n):
        t = n['type']
        if t in BOXES:
            return 'FRAME'
        if t == 'TEXT':
            return 'TEXT'
        if t == 'RECTANGLE':
            return 'FRAME' if self.fills(n, n.get('fills'))[1] or self.strokes(n)[1] else 'RECT'
        if t == 'ELLIPSE' and (n.get('arc') or [0, 6.2832, 0])[2] < .001 and _whole(n):
            return 'ELLIPSE'
        return 'VECTOR'

    def look(self, n, up):
        """Everything about a layer except where it is and what is in it."""
        t, k = n['type'], self.kind(n)
        r = dict(visible=not n.get('hidden'), opacity=n.get('opacity', 1) * 100)
        r.update(self.effects(n))
        r.update(self.strokes(n)[0])
        if t == 'TEXT':
            r.update(self.text(n))
            deco = r.pop('deco', "")
            r['extra_css'] = "; ".join(filter(None, (r['extra_css'], deco)))
        else:
            r.update(self.fills(n, n.get('fills'))[0])
        if t == 'GROUP':
            r['fill_on'] = False
        rad = n.get('radius') or 0
        if k in {'FRAME', 'RECT'}:
            if isinstance(rad, list):
                r.update(radii_on=True, r_tl=rad[0], r_tr=rad[1], r_br=rad[2], r_bl=rad[3])
            else:
                r.update(radii_on=False, radius=rad if not isinstance(rad, str) else 0)
        if k == 'FRAME':
            r['scroll'] = {'VERTICAL': 'Y', 'HORIZONTAL': 'X', 'BOTH': 'BOTH'}.get(n.get('scroll'), 'NONE')
            r['clip'] = bool(n.get('clip')) or r['scroll'] != 'NONE' if t != 'RECTANGLE' else True
            if self.flows(n):
                a = n['auto']
                pad = list(a['pad'])
                if a.get('lines') and n.get('strokes'):     # the stroke takes up room around the content
                    w, part = n.get('sw', 0), {'INSIDE': 1, 'CENTER': .5}.get(n.get('at'), 0)
                    pad = [p + v * part for p, v in zip(pad, w if isinstance(w, list) else [w] * 4)]
                r.update(mode='ROW' if a['mode'] == 'HORIZONTAL' else 'COL', gap=max(0, a['gap']), wrap=a['wrap'], main=ALIGN[a['main']],
                         cross=ALIGN.get(a['cross'], 'START'), pt=pad[0], pr=pad[1], pb=pad[2], pl=pad[3])
            else:
                r['mode'] = 'NONE'
        # Sizing. Fill needs a parent with auto layout, and Hug one that has it itself.
        s = n.get('size') or ['FIXED', 'FIXED']
        inside = up is not None and not n.get('free') and self.flows(up)
        ok = lambda v: 'FILL' if v == 'FILL' and inside else 'HUG' if v == 'HUG' and (r.get('mode', 'NONE') != 'NONE' or t == 'TEXT') else 'FIXED'
        r['sx'], r['sy'] = ok(s[0]), ok(s[1])
        if t == 'TEXT':
            if n.get('resize') == 'WIDTH_AND_HEIGHT':
                r['sx'] = r['sy'] = 'HUG'
            elif r['sx'] != 'FILL':
                r['sx'] = 'FIXED'
            if n.get('resize') == 'HEIGHT' or not inside:
                r['sy'] = 'HUG'
        r['stick'] = 'FIXED' if n.get('stay') and up is not None else 'NONE'
        r['floating'] = bool(n.get('free')) and up is not None and self.flows(up)
        for a, b in (('min_w', 'minWidth'), ('max_w', 'maxWidth')):
            r[a] = n.get(b, 0)
        c = n.get('con') or (['SCALE', 'SCALE'] if up is not None and up['type'] == 'GROUP' else ['MIN', 'MIN'])
        r['cx'], r['cy'] = CON.get(c[0], 'START'), CON.get(c[1], 'START')
        return r

    def where(self, n, base):
        """(x, y, turn, flipped) in the parent, whose place is base."""
        m = _mul(_inv(base), _mat(n['m']))
        flip = m[0] * m[3] - m[1] * m[2] < 0
        if flip:
            m = _mul(m, (-1, 0, 0, 1, n['w'], 0))
        cx, cy = _run(m, n['w'] / 2, n['h'] / 2)
        return cx - n['w'] / 2, cy - n['h'] / 2, -math.atan2(m[1], m[0]), flip

    def put(self, o, props):
        lf = o.lf
        for k, v in props.items():
            if k in engine.VECTORS:
                v = tuple(v)
            setattr(lf, k, v)

    def build(self, n, parent=None, up=None, base=ONE, order=0):
        """Make a layer with everything in it."""
        s = self.scene
        self.nodes[n['id']], self.up[n['id']] = n, up
        if n['type'] == 'SECTION':          # just an area of Figma's canvas
            return [self.build(k, parent, None, base, order + i) for i, k in enumerate(n.get('kids', ()))][-1:] or None
        k = self.kind(n)
        r = self.look(n, up)
        x, y, turn, flip = self.where(n, base)
        self.count += 1
        o = engine.new_layer(s, k, parent, n['name'] or None)
        self.made[n['id']] = o
        lf = o.lf
        self.put(o, r)
        lf.x, lf.y, lf.w, lf.h, lf.order, lf.locked = x, y, max(1, n['w']), max(1, n['h']), order, bool(n.get('locked'))
        o.rotation_euler.z = turn if abs(turn) > 1e-5 else 0
        if k == 'TEXT':
            self.settle(n, o)
        if k == 'VECTOR':
            self.shape(n, o, flip)
        elif flip and k in {'FRAME', 'TEXT'}:
            self.note("Mirrored frames and text are shown unmirrored", n)
        lf.lw, lf.lh = lf.w, lf.h
        for key, kind in (('visible', 'tag_visible'), ('characters', 'tag_text'), ('mainComponent', 'tag_swap')):
            if n.get('refs', {}).get(key):
                setattr(lf, kind, n['refs'][key].rsplit("#", 1)[0])
        if n.get('click'):
            self.clicks.append((o, n))
        t = n['type']
        if t == 'INSTANCE' and self.main(n):
            self.uses.append((o, n))
            return o
        if t == 'COMPONENT':
            lf.is_component = True
            if n.get('variant'):
                parts.put_values(o, dict(p.split("=", 1) for p in n['variant'].split(", ") if "=" in p) or {"Style": n['variant']})
        lf.is_set = t == 'COMPONENT_SET'
        if k == 'FRAME':
            self.fill(n, o, _mul(_mat(n['m']), (-1, 0, 0, 1, n['w'], 0)) if flip else _mat(n['m']))
        return o

    def settle(self, n, o):
        """Text in a box taller than its words sits at the top, middle or bottom."""
        lf = o.lf
        o["lf_was"] = lf.text
        if lf.sy == 'HUG' and n.get('resize') != 'WIDTH_AND_HEIGHT':
            h = typeset.measure(lf, n['w'])[1]
            free = n['h'] - h
            lf.y += {'CENTER': free / 2, 'BOTTOM': free}.get(n.get('valign'), 0)
            lf.h = h
            if n.get('valign') in {'CENTER', 'BOTTOM'} and lf.cy == 'START' and free > 1:
                lf.cy = 'CENTER' if n['valign'] == 'CENTER' and lf.cy == 'STRETCH' else lf.cy
        elif lf.sy != 'HUG' and n.get('valign') in {'CENTER', 'BOTTOM'} and n['h'] - typeset.measure(lf, n['w'])[1] > 2:
            self.note("Text in a taller box inside auto layout sits at its top", n)

    def shape(self, n, o, flip):
        lf = o.lf
        if n['type'] == 'BOOLEAN_OPERATION' and self.simple(n):
            lf.op = OPS[n['op']]
            for i, k in enumerate(n['kids']):
                self.build(k, o, n, _mat(n['m']), i)
            return
        p, rule, r = self.outline(n)
        if not p:
            lf.path, lf.visible = "M0 0H1", False
            self.note("Some shapes came without an outline and are hidden", n)
            return
        if flip:
            p = path.move(p, lambda x, y: (n['w'] - x, y))
        lf.rule, lf.radius = rule, r
        pen.fit(o, p)

    def simple(self, n):
        """Can a combined shape stay editable?"""
        return n.get('op') in OPS and not n.get('radius') and len(n.get('kids', ())) > 1 and all(
            not k.get('mask') and not k.get('hidden') and (self.simple(k) if k['type'] == 'BOOLEAN_OPERATION' else
                                   k['type'] in {'RECTANGLE', 'ELLIPSE', 'VECTOR', 'STAR', 'POLYGON'} and k.get('fills') and not k.get('strokes'))
            for k in n['kids'])

    def fill(self, n, o, base):
        """What is in a frame: extra paints, its layers with their masks, and lines along single sides."""
        order, flows = 0, o.lf.mode != 'NONE'
        if o.lf.opacity < 99.9 and _touch([_box(k) for k in n.get('kids', ()) if not k.get('hidden')]):
            self.note("Overlapping layers show through each other in see-through groups", n)
        whole = dict(x=0, y=0, w=o.lf.w, h=o.lf.h, cx='STRETCH', cy='STRETCH', floating=flows)
        for p in self.fills(n, n.get('fills'))[1] if n['type'] != 'GROUP' else ():
            q = engine.new_layer(self.scene, 'RECT', o, "Fill", **whole)
            self.put(q, self.paint(p, n))
            q.lf.order, q.lf.lw, q.lf.lh = order, q.lf.w, q.lf.h
            order += 1
        kids = n.get('kids', ())
        i = 0
        while i < len(kids):
            k = kids[i]
            if k.get('mask') and not k.get('hidden'):
                j = next((j for j in range(i + 1, len(kids)) if kids[j].get('mask')), len(kids))
                self.mask(k, kids[i + 1:j], o, n, base, order)
                i = j
            else:
                self.build(k, o, n, base, order)
                i += 1
            order += 1
        for side, v, c, tok in self.strokes(n)[1]:
            w, h = o.lf.w, o.lf.h
            q = engine.new_layer(self.scene, 'RECT', o, ("Top", "Right", "Bottom", "Left")[side] + " line", fill=c, floating=flows,
                                 x=w - v if side == 1 else 0, y=h - v if side == 2 else 0, w=w if side in {0, 2} else v,
                                 h=v if side in {0, 2} else h, cx=('STRETCH', 'END', 'STRETCH', 'START')[side],
                                 cy=('START', 'STRETCH', 'END', 'STRETCH')[side], order=order)
            q.lf.fill_token = tok
            q.lf.lw, q.lf.lh = q.lf.w, q.lf.h
            order += 1

    def mask(self, k, kids, parent, up, base, order):
        """A mask becomes a frame that clips, or a combined shape when both are outlines."""
        if not kids:
            return
        kind = self.kind(k)
        if k.get('mask') == 'LUMINANCE':
            self.note("Masks that go by brightness go by shape instead", k)
        if kind == 'VECTOR' and len(kids) == 1 and self.kind(kids[0]) in {'RECT', 'ELLIPSE', 'VECTOR'} and not kids[0].get('hidden'):
            a = {**k, 'fills': [{'t': 'SOLID', 'c': [0, 0, 0], 'o': 1}], 'strokes': [], 'mask': None}
            self.count += 1
            g = engine.new_layer(self.scene, 'VECTOR', parent, kids[0]['name'], order=order, op='INTERSECT')
            x, y, turn, _ = self.where(k, base)
            g.lf.x, g.lf.y, g.lf.w, g.lf.h = x, y, max(1, k['w']), max(1, k['h'])
            g.lf.lw, g.lf.lh = g.lf.w, g.lf.h
            keep = {q: v for q, v in self.look(kids[0], up).items() if q not in {'sx', 'sy', 'radius', 'clip', 'mode'}}
            self.put(g, keep)
            g.rotation_euler.z = turn
            self.build(a, g, up, _mat(k['m']), 0)
            self.build(kids[0], g, up, _mat(k['m']), 1)
            return
        f = engine.new_layer(self.scene, 'FRAME', parent, k['name'], order=order, fill_on=False, clip=True)
        x, y, turn, _ = self.where(k, base)
        r = k.get('radius') or 0
        f.lf.x, f.lf.y, f.lf.w, f.lf.h = x, y, max(1, k['w']), max(1, k['h'])
        f.lf.lw, f.lf.lh = f.lf.w, f.lf.h
        f.rotation_euler.z = turn
        c = k.get('con') or (['SCALE', 'SCALE'] if up['type'] == 'GROUP' else ['MIN', 'MIN'])
        f.lf.cx, f.lf.cy, f.lf.floating = CON.get(c[0], 'START'), CON.get(c[1], 'START'), parent.lf.mode != 'NONE'
        if kind == 'ELLIPSE':
            f.lf.radius = min(k['w'], k['h']) / 2
            if abs(k['w'] - k['h']) > 1:
                self.note("Oval masks have rounded ends instead", k)
        elif isinstance(r, list):
            f.lf.radii_on, f.lf.r_tl, f.lf.r_tr, f.lf.r_br, f.lf.r_bl = True, *r
        elif kind in {'RECT', 'FRAME'}:
            f.lf.radius = r
        else:
            self.note("Masks with a free outline cut to their box instead", k)
        self.made[k['id']] = f
        for i, q in enumerate(kids):
            self.build({**q, 'free': True} if q.get('con') else q, f, {'type': 'FRAME', 'kids': []}, _mat(k['m']), i)

    # ------------------------------------------------------------ components

    def main(self, n):
        """The description of the component an instance shows."""
        return self.nodes.get(n.get('main')) or self.find(n.get('main'))

    def find(self, i):
        if not hasattr(self, 'index'):
            self.index = {}

            def go(n):
                self.index[n['id']] = n
                for k in n.get('kids', ()):
                    go(k)
            for n in [*self.data['nodes'], *self.data['mains'].values()]:
                go(n)
        return self.index.get(i)

    def depth(self, i, seen=()):
        """How many components deep a component is."""
        n = self.find(i)
        if n is None or i in seen:
            return 0

        def go(k):
            d = self.depth(k['main'], (*seen, i)) + 1 if k['type'] == 'INSTANCE' and k.get('main') else 0
            return max([d] + [go(q) for q in k.get('kids', ())])
        return go(n)

    def connect(self):
        """Point instances at their components, then repeat what each of them changes. Inner components come first."""
        s = self.scene
        for o, n in self.uses:
            o.lf.component = self.made.get(n['main'])
        holder = {}
        for o, n in self.uses:
            c = next((p for p in reversed(engine.chain(o)) if p.lf.is_component), None)
            holder.setdefault(c, []).append((o, n))
        ids = {o: i for i, o in self.made.items()}
        mains = sorted((c for c in holder if c is not None), key=lambda c: self.depth(ids[c]))
        levels = {}
        for c in mains:
            levels.setdefault(self.depth(ids[c]), []).extend(holder[c])
        steps = [levels[k] for k in sorted(levels)] + ([holder[None]] if None in holder else [])
        for todo in steps:
            jobs = [(o, n, self.main(n), None) for o, n in todo]
            while jobs:
                engine.sync_components(s, [c for c in (o.lf.component for o, *_ in jobs) if c is not None])
                again = []
                for o, n, m, _ in jobs:
                    self.differ(o, n, m, again, True)
                jobs = again

    def differ(self, o, n, m, again, top=False, up=None, mup=None):
        """Give an instance's layer what Figma shows there, and mark it as changed."""
        a, b = self.look(n, up), self.look(m, mup)
        lf, own = o.lf, set()
        skip = {'cx', 'cy', 'floating'}
        if n['type'] == 'BOOLEAN_OPERATION' or self.kind(n) == 'VECTOR':
            skip |= {'sx', 'sy'}
        for k, v in a.items():
            if k in skip or k not in engine.STYLE:
                continue
            if (k not in b or not _same(v, b[k])) and lf.kind == self.kind(n):
                setattr(lf, k, tuple(v) if k in engine.VECTORS else v)
                own.add(k)
        flow = up is not None and self.flows(up)
        for k, s in (('w', 'sx'), ('h', 'sy')):
            if a[s] == 'FIXED' and abs(n[k] - m[k]) > .01 and (top or flow) and self.kind(n) != 'VECTOR':
                setattr(lf, k, max(1, n[k]))
                own.add(k)
        if {'text', 'tints'} & own:
            own |= {'text', 'tints'}
            o["lf_was"] = lf.text
        if own:
            lf.overrides = ",".join(sorted(own | set(filter(None, lf.overrides.split(",")))))
        if self.kind(n) != 'FRAME' or not (n.get('kids') or m.get('kids')):
            return
        if n['type'] == 'INSTANCE' and not top:
            c, now = engine.component_of(o), self.made.get(n.get('main'))
            if now is not None and now != c:        # another component was put in its place
                lf.component = now
                lf.overrides = ",".join(sorted(set(filter(None, lf.overrides.split(","))) | {'component'}))
                again.append((o, n, self.main(n), None))
                return
        have = {}
        for c in o.children:
            if engine.is_layer(c) and c.lf.src is not None:
                q = c
                while q.lf.src is not None:
                    q = q.lf.src
                have[q] = c
        mk = {k['id'].rsplit(";", 1)[-1]: k for k in m.get('kids', ())}
        there = {k['id'].rsplit(";", 1)[-1] for k in n.get('kids', ())}
        for i, k in mk.items():         # Figma may leave hidden layers of an instance out
            c = have.get(self.made.get(i))
            if i not in there and c is not None and not k.get('hidden'):
                c.lf.visible = False
                c.lf.overrides = ",".join(sorted({'visible', *filter(None, c.lf.overrides.split(","))}))
        for k in n.get('kids', ()):
            i = k['id'].rsplit(";", 1)[-1]
            c = have.get(self.made.get(i))
            if c is not None and i in mk:
                self.differ(c, k, mk[i], again, False, n, m)

    # ------------------------------------------------------------ all of it

    def run(self):
        s, d = self.scene, self.data
        old = engine.tree(s).get(None, [])
        nodes = [*d['nodes'], *d['mains'].values()]
        if not nodes:
            raise ValueError("The file has no layers in it. Select something in Figma before exporting")
        left = min(_box(n)[0] for n in nodes)
        top = min(_box(n)[1] for n in nodes)
        dx = max((o.lf.x + o.lf.w for o in old), default=-120) + 120 - left if old else 0
        base = (1, 0, 0, 1, -dx, -(min((o.lf.y for o in old), default=0) - top) if old else 0)
        x = max(_box(n)[2] for n in d['nodes']) + 120 if d['nodes'] else 0
        with engine.quiet():
            for i, n in enumerate(d['nodes']):
                self.build(n, None, None, base, 100000 + i)
            y = top
            for n in d['mains'].values():       # from another page or a library: next to the rest
                b = _box(n)
                self.build(n, None, None, _mul(base, (1, 0, 0, 1, b[0] - x, b[1] - y)), 200000)
                y += b[3] - b[1] + 60
            self.connect()
            for o, n in self.clicks:
                how, to = n['click']
                if how == 'URL':
                    o.lf.act, o.lf.act_url = 'URL', to or ""
                elif self.made.get(to) is not None:
                    t = self.made[to]
                    o.lf.act = 'PAGE' if engine.is_page(t) else 'SCROLL'
                    o.lf.act_to = t
        engine.refresh(s)
        return [self.made[n['id']] for n in d['nodes'] if n['id'] in self.made]


def _box(n):
    m = _mat(n['m'])
    q = [_run(m, x, y) for x in (0, n['w']) for y in (0, n['h'])]
    return min(p[0] for p in q), min(p[1] for p in q), max(p[0] for p in q), max(p[1] for p in q)


def _touch(boxes):
    return any(a[0] < b[2] - .5 and b[0] < a[2] - .5 and a[1] < b[3] - .5 and b[1] < a[3] - .5
               for i, a in enumerate(boxes[:200]) for b in boxes[i + 1:200])


def _u16(s, a, b):
    return s.encode("utf-16-le")[a * 2:b * 2].decode("utf-16-le", "ignore")


def _same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) < 1e-3
    if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _whole(n):
    a = n.get('arc')
    return not a or abs(abs(a[1] - a[0]) - 2 * math.pi) < 1e-3


def _arc(w, h, a, b, hole):
    """A pie slice or ring."""
    rx, ry = w / 2, h / 2
    pt = lambda t, k: (rx + rx * k * math.cos(t), ry + ry * k * math.sin(t))
    if abs(abs(b - a) - 2 * math.pi) < 1e-3:
        out = path.ellipse(w, h)
        return out + path.move(path.ellipse(w * hole, h * hole), lambda x, y: (x + rx * (1 - hole), y + ry * (1 - hole)))
    big, on = int(abs(b - a) > math.pi), int(b > a)
    p, q = pt(a, 1), pt(b, 1)
    d = f"M{p[0]} {p[1]}A{rx} {ry} 0 {big} {on} {q[0]} {q[1]}"
    if hole > .001:
        p, q = pt(b, hole), pt(a, hole)
        d += f"L{p[0]} {p[1]}A{rx * hole} {ry * hole} 0 {big} {1 - on} {q[0]} {q[1]}Z"
    else:
        d += f"L{rx} {ry}Z"
    return path.parse(d)


def load(file):
    if os.path.getsize(file) > BIGGEST:
        raise ValueError("The file is larger than 400 MB. Export fewer pages at a time")
    with open(file, encoding="utf-8") as f:
        try:
            d = json.load(f)
        except (ValueError, UnicodeDecodeError):
            raise ValueError("This isn't a file from the UXFrame Export plugin") from None
    if not isinstance(d, dict) or d.get('app') != 'figma' or 'nodes' not in d:
        raise ValueError("This isn't a file from the UXFrame Export plugin")
    if d.get('format', 0) > 1:
        raise ValueError("This file comes from a newer version of the plugin. Update UXFrame to open it")
    return {'tokens': {}, 'images': {}, 'mains': {}, 'notes': [], **d}


def bring_in(scene, file):
    """Returns (top layers, number of layers, [(what, names)])."""
    d = load(file)
    r = Reader(scene, d, os.path.dirname(file))
    for t in d['notes']:
        r.note(t)
    before = set(scene.objects)
    try:
        out = r.run()
    except (KeyError, TypeError, IndexError) as e:
        engine.remove([o for o in scene.objects if o not in before and engine.is_layer(o)])
        engine.refresh(scene)
        raise ValueError(f"The file is damaged or incomplete ({type(e).__name__}: {e})") from e
    return out, r.count, list(r.notes.items())


# ---------------------------------------------------------------- operators

class LF_OT_figma(Operator):
    """Open a design exported from Figma with the UXFrame Export plugin"""
    bl_idname = "uxframe.figma"
    bl_label = "Import from Figma"
    bl_options = {'REGISTER', 'UNDO'}
    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE', 'HIDDEN'})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'SKIP_SAVE', 'HIDDEN'})
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})

    def invoke(self, ctx, ev):
        if self.filepath and os.path.isfile(self.filepath):
            return self.execute(ctx)
        ctx.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, ctx):
        from . import ops
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] or [self.filepath]
        scene = ctx.scene
        if not scene.lf.enabled:
            scene = next((s for s in bpy.data.scenes if s.lf.enabled), None)
            if scene is None:
                scene = bpy.data.scenes.new("Design")
                ops.setup_scene(scene)
        blank = engine.tree(scene).get(None, [])
        tops, n, notes = [], 0, []
        fontfind.forget()
        for p in paths:
            try:
                a, b, c = bring_in(scene, bpy.path.abspath(p))
                tops, n, notes = tops + a, n + b, notes + c
            except (OSError, ValueError) as e:
                self.report({'ERROR'}, str(e) if isinstance(e, ValueError) else f"Couldn't open {os.path.basename(p)}")
        if not tops:
            return {'CANCELLED'}
        if len(blank) == 1 and blank[0].lf.label == "Desktop" and len(blank[0].children) == 0 and engine.is_page(blank[0]):
            x, y = tops[0].lf.x, tops[0].lf.y       # the empty artboard every new design starts with
            with engine.quiet():
                engine.remove(blank)
                for o in engine.tree(scene).get(None, []):
                    o.lf.x, o.lf.y = o.lf.x - x, o.lf.y - y
            engine.refresh(scene)
        if ctx.scene != scene and ctx.window:
            ops.open_workspace(ctx, scene)
        else:
            ctx.view_layer.update()
            engine.select(ctx, tops)
        if not bpy.app.background:
            area = next((a for a in ctx.screen.areas if a.type == 'VIEW_3D'), None) if ctx.screen else None
            if area:
                bpy.app.timers.register(lambda: ops.fit(area, tops), first_interval=.1)
            bpy.app.timers.register(lambda: _show(n, notes), first_interval=.3)
        self.report({'INFO'}, f"Imported {n} layers" + (f". {len(notes)} thing{'s' if len(notes) != 1 else ''} to know" if notes else ""))
        for what, names in notes:
            print("UXFrame, from Figma:", what + (": " + ", ".join(names[:20]) if names else ""))
        view.redraw()
        return {'FINISHED'}


def _show(n, notes):
    """What didn't come across as it was."""
    if not notes:
        return

    def draw(self, ctx):
        c = self.layout.column(align=True)
        for what, names in notes[:14]:
            c.label(text=what + ".", icon='DOT')
            if names:
                some = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
                c.label(text=some[:90], icon='BLANK1')
    wm = bpy.context.window_manager
    with bpy.context.temp_override(window=wm.windows[0]):
        wm.popup_menu(draw, title=f"Imported {n} layers", icon='INFO')


class LF_FH_figma(bpy.types.FileHandler):
    bl_idname = "LF_FH_figma"
    bl_label = "Figma design for UXFrame"
    bl_import_operator = "uxframe.figma"
    bl_file_extensions = ".json"

    @classmethod
    def poll_drop(cls, ctx):
        return ctx.area is not None and ctx.area.type == 'VIEW_3D' and ctx.scene.lf.enabled


classes = (LF_OT_figma, LF_FH_figma)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
