"""Fonts, text measuring and line breaking."""
import os
import blf
import bpy

FONTS = os.path.join(os.path.dirname(__file__), "fonts")
CUT = 2             # version of the bundled fonts. In 2, strokes no longer overlap, which Blender 4.5 can't fill
ASC, DESC = 0.96875, 0.2412     # Inter's line box, as a share of the font size
_blf, _scale, _width = {}, {}, {}


def path(lf):
    if lf.font_file:
        p = bpy.path.abspath(lf.font_file)
        if os.path.isfile(p):
            return p
    return os.path.join(FONTS, f"Inter-{lf.weight}.woff2")


def vfont(p):
    base = os.path.basename(p)
    for f in bpy.data.fonts:
        if f.get("lf_path") == base and f.get("lf_v", 1) == CUT:
            return f
    f = bpy.data.fonts.load(p)
    f["lf_path"], f["lf_v"] = base, CUT
    try:
        f.pack()        # keeps the .blend readable on machines without the add-on
    except RuntimeError:
        pass
    return f


def _face(p):
    if p not in _blf:
        _blf[p] = blf.load(p)
        if _blf[p] == -1:
            _blf[p] = 0
    return _blf[p]


def advance(p, s):
    """Width of a string at font size 1."""
    k = (p, s)
    w = _width.get(k)
    if w is None:
        f = _face(p)
        blf.size(f, 200)
        # Bracketing keeps leading and trailing spaces, which a plain measurement drops.
        w = (blf.dimensions(f, "|" + s + "|")[0] - blf.dimensions(f, "||")[0]) / 200 if s else 0.0
        if len(_width) > 20000:
            _width.clear()
        _width[k] = w
    return w


def width(lf, p, s):
    return advance(p, s) * lf.size + max(0, len(s)) * lf.spacing / 100 * lf.size


def unit(p):
    """Blender scales every font to its own bounding box. Returns the curve size that gives a 1-unit em."""
    if p not in _scale:
        cu = bpy.data.curves.new("lf_probe", 'FONT')
        ob = bpy.data.objects.new("lf_probe", cu)
        cu.font = vfont(p)
        cu.size = 1
        ink = []
        for n in (21, 1):       # the difference is 20 plain advances, free of side bearings
            cu.body = "H" * n
            xs = [v.co.x for v in ob.to_mesh().vertices]
            ink.append(max(xs) - min(xs) if xs else 0)
            ob.to_mesh_clear()
        real = ink[0] - ink[1]
        bpy.data.objects.remove(ob)
        bpy.data.curves.remove(cu)
        f = _face(p)
        blf.size(f, 200)
        _scale[p] = (blf.dimensions(f, "H" * 21)[0] - blf.dimensions(f, "H")[0]) / 200 / real if real else 1
    return _scale[p]


def tints(lf):
    """[(start, end, (r, g, b, a))] for words that don't have the layer's color."""
    n = len(lf.text)
    return [(a, min(b, n), c) for a, b, c in tints_of(lf.tints) if min(b, n) > a]


def tints_of(s):
    v = [q.split() for q in s.split(";")] if s else []
    return sorted((int(q[0]), int(q[1]), tuple(float(x) for x in q[2:])) for q in v if len(q) == 6)


def write_tints(ts):
    return ";".join(f"{a} {b} " + " ".join(f"{x:.4g}" for x in c) for a, b, c in sorted(ts) if b > a)


def pieces(lf, start, s):
    """A line cut where its color changes: [(text, color or None)]."""
    out, i, end = [], start, start + len(s)
    for a, b, c in tints(lf):
        a, b = max(a, i), min(b, end)
        if b <= a:
            continue
        if a > i:
            out.append((s[i - start:a - start], None))
        out.append((s[a - start:b - start], c))
        i = b
    if i < end or not out:
        out.append((s[i - start:], None))
    return out


def moved(ts, old, new):
    """Colored ranges after the text changed, so the same words keep their color."""
    n = min(len(old), len(new))
    a = next((i for i in range(n) if old[i] != new[i]), n)
    z = next((i for i in range(n - a) if old[-1 - i] != new[-1 - i]), n - a)
    b, d = len(old) - z, len(new) - len(old)

    def at(i, first):
        return i if i <= a and not (first and i == a and b == a) else i + d if i >= b else a if first else b + d
    return [(at(s, True), at(e, False), c) for s, e, c in ts if at(e, False) > at(s, True)]


def line_height(lf):
    return lf.line_height if lf.line_height > 0 else round(lf.size * 1.21 * 2) / 2


def wrap(lf, limit=None):
    """Returns [(start index, line text)]. limit None means only break on newlines."""
    p = path(lf)
    out, base = [], 0
    for para in lf.text.split("\n"):
        if limit is None or width(lf, p, para) <= limit + 0.5:
            out.append((base, para))
        else:
            start = i = 0
            last_space = -1
            while i < len(para):
                if para[i] == " ":
                    last_space = i
                if para[i] != " " and width(lf, p, para[start:i + 1]) > limit + 0.5 and i > start:
                    end = last_space if last_space >= start else i
                    nxt = last_space + 1 if last_space >= start else i
                    out.append((base + start, para[start:end]))
                    start, last_space = nxt, -1
                    i = max(i, start)
                    continue
                i += 1
            out.append((base + start, para[start:]))
        base += len(para) + 1
    return out


def measure(lf, limit=None):
    p = path(lf)
    lines = wrap(lf, limit)
    gap = lf.spacing / 100 * lf.size
    return max(1.0, max(width(lf, p, s) - (gap if s else 0) for _, s in lines)), len(lines) * line_height(lf)


def lines_of(lf):
    return wrap(lf, None if lf.sx == 'HUG' and not lf.max_w else lf.w)


def baseline(lf):
    """Distance from the top of the box to the first baseline."""
    return (line_height(lf) - (ASC + DESC) * lf.size) / 2 + ASC * lf.size


def line_left(lf, s):
    free = lf.w - (width(lf, path(lf), s) - (lf.spacing / 100 * lf.size if s else 0))
    return {'LEFT': 0.0, 'CENTER': free / 2, 'RIGHT': free}[lf.align]
