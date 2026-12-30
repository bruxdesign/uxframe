"""Reads SVG into plain shapes. Nothing is fetched or run."""
import math
import re
import xml.etree.ElementTree as ET
from . import combine, path

NAMES = {"black": "000", "white": "fff", "red": "f00", "green": "008000", "blue": "00f", "gray": "808080", "grey": "808080",
         "silver": "c0c0c0", "yellow": "ff0", "orange": "ffa500", "purple": "800080", "pink": "ffc0cb", "teal": "008080",
         "navy": "000080", "maroon": "800000", "lime": "0f0", "aqua": "0ff", "cyan": "0ff", "magenta": "f0f",
         "fuchsia": "f0f", "olive": "808000", "brown": "a52a2a", "gold": "ffd700", "tomato": "ff6347", "coral": "ff7f50"}
PASSED = {'fill', 'stroke', 'stroke-width', 'stroke-linecap', 'stroke-linejoin', 'fill-rule', 'fill-opacity',
          'stroke-opacity', 'color', 'visibility', 'stroke-dasharray'}
SKIP = {'defs', 'symbol', 'clippath', 'mask', 'lineargradient', 'radialgradient', 'pattern', 'marker', 'filter', 'style',
        'title', 'desc', 'metadata', 'script', 'foreignobject'}


def num(s, default=0.0, whole=100.0):
    m = re.match(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)\s*(px|pt|pc|mm|cm|in|em|rem|%)?", s or "", re.I)
    if not m:
        return default
    k = {'pt': 4 / 3, 'pc': 16, 'mm': 96 / 25.4, 'cm': 96 / 2.54, 'in': 96, 'em': 16, 'rem': 16, '%': whole / 100}
    return float(m.group(1)) * k.get((m.group(2) or "").lower(), 1)


def color(s, current=(0, 0, 0, 1)):
    """(r, g, b, a) in 0 to 1, None for no paint, or 'url:id'."""
    s = (s or "").strip()
    low = s.lower()
    if low in {"none", "transparent", ""}:
        return None
    if low == "currentcolor":
        return current
    m = re.match(r"url\(\s*['\"]?#([^'\")]+)", s)
    if m:
        return "url:" + m.group(1)
    if low in NAMES:
        low = "#" + NAMES[low]
    if low.startswith("#"):
        h = low[1:]
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) in (6, 8) and re.fullmatch(r"[0-9a-f]+", h):
            v = [int(h[i:i + 2], 16) / 255 for i in range(0, len(h), 2)]
            return tuple(v + [1.0])[:4]
    m = re.match(r"(rgb|hsl)a?\(([^)]*)\)", low)
    if m:
        a = [x for x in re.split(r"[\s,/]+", m.group(2).strip()) if x]
        if len(a) >= 3:
            al = num(a[3], 1, 1) if len(a) > 3 else 1.0
            if m.group(1) == "rgb":
                return tuple(min(1, max(0, num(x, 0, 255) / 255)) for x in a[:3]) + (al,)
            import colorsys
            return colorsys.hls_to_rgb(num(a[0]) / 360 % 1, num(a[2], 0, 1), num(a[1], 0, 1)) + (al,)
    return (0.0, 0.0, 0.0, 1.0)


def mul(a, b):
    return (a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1], a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3],
            a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5])


def matrix(s):
    m = (1, 0, 0, 1, 0, 0)
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", s or ""):
        v = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", args)]
        name = name.lower()
        if name == "matrix" and len(v) == 6:
            t = tuple(v)
        elif name == "translate" and v:
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale" and v:
            t = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate" and v:
            a = math.radians(v[0])
            t = (math.cos(a), math.sin(a), -math.sin(a), math.cos(a), 0, 0)
            if len(v) > 2:
                t = mul(mul((1, 0, 0, 1, v[1], v[2]), t), (1, 0, 0, 1, -v[1], -v[2]))
        elif name == "skewx" and v:
            t = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "skewy" and v:
            t = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        else:
            continue
        m = mul(m, t)
    return m


def run(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


class Reader:
    def __init__(self, src):
        if "<!ENTITY" in src:
            raise ValueError("This SVG defines its own entities, which isn't supported")
        i = src.find("<svg")
        self.root = ET.fromstring(src[i:src.rfind("</svg>") + 6] if i > 0 and "</svg>" in src else src)
        if local(self.root.tag) != "svg":
            raise ValueError("This isn't an SVG")
        self.ids = {e.get("id"): e for e in self.root.iter() if e.get("id")}
        self.css, self.shapes, self.notes, self.clips = [], [], [], []
        for e in self.root.iter():
            if local(e.tag) == "style" and e.text:
                for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", re.sub(r"/\*.*?\*/", "", e.text, flags=re.S)):
                    for q in sel.split(","):
                        self.css.append((q.strip(), self.decl(body)))
        vb = [float(v) for v in re.findall(r"[-+]?[\d.]+(?:e[-+]?\d+)?", self.root.get("viewBox") or "")]
        if len(vb) == 4 and vb[2] > 0 and vb[3] > 0:
            # With only one side given, the other follows from the drawing's proportions.
            w, h = (num(self.root.get(k), 0) if "%" not in (self.root.get(k) or "") else 0 for k in ("width", "height"))
            self.w = w or (h * vb[2] / vb[3] if h else vb[2])
            self.h = h or self.w * vb[3] / vb[2]
            k = min(self.w / vb[2], self.h / vb[3])
            top = (k, 0, 0, k, (self.w - vb[2] * k) / 2 - vb[0] * k, (self.h - vb[3] * k) / 2 - vb[1] * k)
        else:
            self.w, self.h = num(self.root.get("width"), 0), num(self.root.get("height"), 0)
            top = (1, 0, 0, 1, 0, 0)
        self.walk(self.root, top, {'fill': 'black', 'stroke-width': '1'}, 1.0, 0)
        if self.w <= 0 or self.h <= 0:
            bs = [path.box(s['path']) for s in self.shapes] or [(0, 0, 100, 100)]
            self.w, self.h = max(b[2] for b in bs), max(b[3] for b in bs)

    @staticmethod
    def decl(s):
        return {k.strip().lower(): v.replace("!important", "").strip() for k, _, v in
                (p.partition(":") for p in s.split(";")) if v}

    def note(self, s):
        if s not in self.notes:
            self.notes.append(s)

    def style(self, e, up):
        s = {k: v for k, v in up.items() if k in PASSED}
        for k, v in e.attrib.items():
            k = local(k)
            if k in PASSED or k in {'opacity', 'display', 'clip-path', 'mask', 'filter', 'stroke-dasharray'}:
                s[k] = v
        cls = (e.get("class") or "").split()
        for sel, body in self.css:
            if sel == local(e.tag) or (sel[:1] == "." and sel[1:] in cls) or (sel[:1] == "#" and sel[1:] == e.get("id")):
                s.update(body)
        s.update(self.decl(e.get("style") or ""))
        for k in PASSED:
            if s.get(k, "").lower() == "inherit":
                s[k] = up.get(k, "")
        return s

    def whole(self, ref):
        """Figma clips icons to a box as large as the drawing, which changes nothing."""
        t = self.ids.get(ref.strip().removeprefix("url(").rstrip(")").strip("'\"#"))
        k = list(t) if t is not None else []
        return len(k) == 1 and local(k[0].tag) == 'rect' and not k[0].get("transform") and not k[0].get("rx") and \
            num(k[0].get("x")) <= 0 and num(k[0].get("y")) <= 0 and \
            num(k[0].get("width"), self.w, self.w) >= self.w - .01 and num(k[0].get("height"), self.h, self.h) >= self.h - .01

    def walk(self, e, m, up, alpha, depth):
        tag = local(e.tag)
        if depth > 60 or tag in SKIP or not tag:
            return
        s = self.style(e, up)
        if s.get('display') == 'none':
            return
        m = mul(m, matrix(e.get("transform")))
        alpha *= min(1, max(0, num(s.get('opacity'), 1, 1)))
        kept = len(self.clips)
        if s.get('clip-path', 'none') != 'none' and not self.whole(s['clip-path']):
            self.clip(s['clip-path'], m)
        for k, what in (('mask', "masks"), ('filter', "filters")):
            if s.get(k, 'none') != 'none':
                self.note(f"Skipped {what} (not supported yet).")
        if tag in {'g', 'svg', 'a', 'switch'}:
            if tag == 'svg' and depth:
                m = mul(m, (1, 0, 0, 1, num(e.get("x")), num(e.get("y"))))
            for c in e:
                self.walk(c, m, s, alpha, depth + 1)
        elif tag == 'use':
            t = self.ids.get((e.get("href") or e.get("{http://www.w3.org/1999/xlink}href") or "").lstrip("#"))
            if t is not None and t is not e:
                m = mul(m, (1, 0, 0, 1, num(e.get("x")), num(e.get("y"))))
                for c in (t if local(t.tag) == 'symbol' else [t]):
                    self.walk(c, m, s, alpha, depth + 10)
        elif tag in {'text', 'image'}:
            self.note("Skipped text. In Figma, choose Outline text when copying as SVG to bring it along."
                      if tag == 'text' else "Skipped a picture inside the SVG.")
        else:
            p = self.outline(e, tag)
            if p and s.get('visibility') not in {'hidden', 'collapse'}:
                self.shape(e, tag, p, s, m, alpha)
        del self.clips[kept:]

    def clip(self, ref, m):
        """Remember a clipping shape. Everything drawn while it is in force gets cut to it."""
        t = self.ids.get(ref.strip().removeprefix("url(").rstrip(")").strip("'\"#"))
        if t is None or t.get("clipPathUnits") == "objectBoundingBox":
            return self.note("Skipped some clipping.")
        m, parts = mul(m, matrix(t.get("transform"))), []
        for e in t:
            if local(e.tag) == 'use':
                e = self.ids.get((e.get("href") or e.get("{http://www.w3.org/1999/xlink}href") or "").lstrip("#"))
            p = self.outline(e, local(e.tag)) if e is not None else None
            if p:
                k = mul(m, matrix(e.get("transform")))
                rule = self.style(e, {}).get('clip-rule') or e.get('clip-rule')
                parts.append((path.text(path.move(p, lambda x, y: run(k, x, y))), 'EVENODD' if rule == 'evenodd' else 'NONZERO'))
        self.clips.append(tuple(parts))

    def clipped(self, p, rule, line):
        """A shape cut to the clips in force. Returns path and rule, or None when nothing is left."""
        for parts in self.clips:
            if not parts:
                return None
            c = parts[0] if len(parts) == 1 else (combine.text('UNION', parts), 'NONZERO')
            outer, b = path.parse(c[0]), path.box(p)
            q = path.box(outer)
            if b[0] >= q[2] or b[2] <= q[0] or b[1] >= q[3] or b[3] <= q[1]:
                return None
            box = len(outer) == 1 and len(outer[0][1]) == 4 and all(path.is_line(a, z) and (
                abs(a[0] - z[0]) < 1e-3 or abs(a[1] - z[1]) < 1e-3) for _, a, z in path.segments(outer[0]))
            if box and b[0] >= q[0] - .01 and b[1] >= q[1] - .01 and b[2] <= q[2] + .01 and b[3] <= q[3] + .01:
                continue
            if line:
                self.note("Lines keep their full length where the SVG clips them.")
                continue
            p, rule = path.parse(combine.text('INTERSECT', ((path.text(p), rule), c))), 'NONZERO'
            if not p:
                return None
        return p, rule

    def outline(self, e, tag):
        g = lambda k, whole=100.0: num(e.get(k), 0, whole)
        if tag == 'path':
            return path.parse(e.get("d") or "")
        if tag == 'rect':
            w, h = g("width"), g("height")
            if w <= 0 or h <= 0:
                return None
            r = g("rx") if e.get("rx") else g("ry")
            return path.move(path.rect(w, h, (r,) * 4), lambda x, y: (x + g("x"), y + g("y")))
        if tag in {'circle', 'ellipse'}:
            rx, ry = (g("r"),) * 2 if tag == 'circle' else (g("rx"), g("ry"))
            if rx <= 0 or ry <= 0:
                return None
            return path.move(path.ellipse(rx * 2, ry * 2), lambda x, y: (x + g("cx") - rx, y + g("cy") - ry))
        if tag == 'line':
            return [[False, [path.pt(g("x1"), g("y1")), path.pt(g("x2"), g("y2"))]]]
        if tag in {'polyline', 'polygon'}:
            v = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", e.get("points") or "")]
            q = [path.pt(v[i], v[i + 1]) for i in range(0, len(v) - 1, 2)]
            return [[tag == 'polygon', q]] if len(q) > 1 else None
        return None

    def paint(self, s, which, bounds, m):
        """(color, gradient or None). bounds: the shape's box before m, which moves it into place."""
        cur = color(s.get('color', 'black')) or (0, 0, 0, 1)
        c = color(s.get(which, 'none'), cur)
        op = num(s.get(which + '-opacity'), 1, 1)
        if c is None:
            return None
        if isinstance(c, str):
            g = self.ids.get(c[4:])
            stops, node = [], g
            for _ in range(5):          # gradients may borrow their stops from another one
                if node is None:
                    break
                stops = [q for q in node if local(q.tag) == 'stop']
                if stops:
                    break
                node = self.ids.get((node.get("href") or node.get("{http://www.w3.org/1999/xlink}href") or "").lstrip("#"))
            if g is None or not stops:
                self.note("Replaced a pattern fill with gray.")
                return (.6, .6, .6, op), None
            cols, at = [], 0.0
            for q in stops:
                st = self.style(q, {})
                st = {**{local(k): v for k, v in q.attrib.items()}, **self.decl(q.get("style") or ""), **{
                    k: v for k, v in st.items() if k.startswith("stop")}}
                k = color(st.get("stop-color", "black"), cur) or (0, 0, 0, 0)
                at = min(1, max(at, num(st.get("offset"), 0, 1)))
                cols.append((at, k[:3] + (k[3] * num(st.get("stop-opacity"), 1, 1) * op,)))
            if len(cols) < 2:
                return cols[0][1], None
            # Attributes a gradient lacks come from the one it refers to.
            def att(k):
                q = g
                for _ in range(5):
                    if q is None or q.get(k) is not None:
                        break
                    q = self.ids.get((q.get("href") or q.get("{http://www.w3.org/1999/xlink}href") or "").lstrip("#"))
                return q.get(k) if q is not None else None
            box = att("gradientUnits") != "userSpaceOnUse"
            f = lambda k, d, whole: num(att(k), d, 1 if box else whole)
            if local(g.tag) == 'radialgradient':
                x, y, r = f("cx", .5 if box else self.w / 2, self.w), f("cy", .5 if box else self.h / 2, self.h), \
                    f("r", .5 if box else (self.w + self.h) / 4, (self.w + self.h) / 2)
                if abs(f("fx", x, self.w) - x) + abs(f("fy", y, self.h) - y) > .02 * r:
                    self.note("Centered a round gradient whose bright spot was off to one side.")
                pts, kind = [(x, y), (x + r, y), (x, y + r)], 'RADIAL'
            else:
                x1, y1, x2, y2 = f("x1", 0, self.w), f("y1", 0, self.h), f("x2", 1 if box else self.w, self.w), f("y2", 0, self.h)
                pts, kind = [(x1, y1), (x2, y2), (x1 - (y2 - y1), y1 + (x2 - x1))], 'LINEAR'
            if (att("spreadMethod") or "pad") != "pad":
                self.note("Gradients that repeat run only once.")
            t = matrix(att("gradientTransform"))
            if box:
                t = mul((bounds[2] - bounds[0], 0, 0, bounds[3] - bounds[1], bounds[0], bounds[1]), t)
            t = mul(m, t)
            return cols[0][1], dict(type=kind, stops=cols, pts=[run(t, *q) for q in pts])
        return c[:3] + (c[3] * op,), None

    def shape(self, e, tag, p, s, m, alpha):
        b = path.box(p)
        p = path.move(p, lambda x, y: run(m, x, y))
        fill, stroke = self.paint(s, 'fill', b, m), self.paint(s, 'stroke', b, m)
        sw = num(s.get('stroke-width'), 1) * math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
        if all(len(q) < 3 for _, q in path.flatten(p)):       # straight lines have nothing to fill
            fill = None
        if stroke and (sw <= 0 or stroke[0][3] <= 0):
            stroke = None
        if not fill and not stroke:
            return
        dash = [abs(num(v)) for v in re.split(r"[\s,]+", s.get('stroke-dasharray', 'none').strip()) if re.match(r"[\d.]", v)]
        k = math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
        dash = [v * k for v in dash]
        if stroke and stroke[1]:
            self.note("Lines with a gradient use its first color.")
        if stroke and len(dash) > 2 and any(abs(v - dash[i % 2]) > .01 for i, v in enumerate(dash)):
            self.note("Dashes that vary in length use the first dash and gap.")
        rule = 'EVENODD' if s.get('fill-rule') == 'evenodd' else 'NONZERO'
        if self.clips:
            got = self.clipped(p, rule, stroke is not None)
            if not got:
                return
            p, rule = got
        self.shapes.append(dict(
            path=p, fill=fill, stroke=stroke, width=sw, rule=rule,
            dash=(dash[0], dash[1] if len(dash) > 1 else dash[0]) if stroke and sum(dash) > 0 else None,
            cap={'round': 'ROUND', 'square': 'SQUARE'}.get(s.get('stroke-linecap'), 'BUTT'),
            join={'round': 'ROUND', 'bevel': 'BEVEL'}.get(s.get('stroke-linejoin'), 'MITER'), alpha=alpha,
            name=(e.get("id") or {'rect': "Rectangle", 'circle': "Circle"}.get(tag, tag.capitalize()))[:60]))


def tidy(shapes):
    """Join parts that share one look, such as the strokes of a line icon, into a single layer."""
    out = []
    look = lambda s: tuple(repr(s[k]) for k in ('fill', 'stroke', 'width', 'rule', 'cap', 'join', 'alpha', 'dash'))
    for s in shapes:
        q = out[-1] if out else None
        if q and look(q) == look(s) and s['alpha'] == 1 and (not s['fill'] or not s['fill'][1]):
            a, b = path.box(q['path']), path.box(s['path'])
            apart = a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
            # Overlapping fills could cut holes in each other, so only lines and separate shapes are joined.
            if not s['fill'] or apart:
                q['path'] = q['path'] + s['path']
                q['name'] = "Icon"
                continue
        out.append(dict(s))
    return out


def read(src):
    r = Reader(src)
    return r.w, r.h, tidy(r.shapes), r.notes
