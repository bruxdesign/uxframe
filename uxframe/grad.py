"""Gradients: where they lie, their colors, and how to write them as CSS or SVG.

A gradient lies between three points: its start (or center), its end, and one that gives its width. Any spot is
start + u * (end - start) + v * (width - start), and its type turns u and v into a place along the colors. Figma
describes gradients the same way, and SVG's gradients fit too."""
import base64
import math

TYPES = [('LINEAR', "Linear", "In a straight line"), ('RADIAL', "Radial", "From the center outwards"),
         ('ANGULAR', "Angular", "Around the center, like a clock"), ('DIAMOND', "Diamond", "Outwards in a diamond")]


def read_mid(s):
    """[(position, (r, g, b, a)), ...] from stored text."""
    out = []
    for part in s.split(";"):
        v = [float(x) for x in part.split()] if part.strip() else []
        if len(v) == 5:
            out.append((v[0], tuple(v[1:])))
    return out


def write_mid(stops):
    return ";".join(" ".join(f"{x:.5g}" for x in (p, *c)) for p, c in stops)


def plain(lf):
    """Two colors in a straight line from edge to edge need no material of their own."""
    return lf.grad_type == 'LINEAR' and not lf.grad_mid and not lf.grad_free and lf.grad_a == 0 and lf.grad_b == 1


def stops(lf, first=None):
    """All colors in order. first: the fill, when it comes from a color style or a hover state."""
    s = [(lf.grad_a, tuple(first or lf.fill))] + read_mid(lf.grad_mid) + [(lf.grad_b, tuple(lf.fill2))]
    s.sort(key=lambda q: q[0])
    return s


def color_at(s, t):
    if t <= s[0][0]:
        return s[0][1]
    for (a, c), (b, d) in zip(s, s[1:]):
        if t <= b:
            k = (t - a) / (b - a) if b - a > 1e-9 else 1
            return tuple(x + (y - x) * k for x, y in zip(c, d))
    return s[-1][1]


def handles(lf):
    """Start, end and width in the layer's pixels, Y down."""
    w, h = lf.w, lf.h
    if lf.grad_free:
        p = lf.grad_pts
        return [(p[i] * w, p[i + 1] * h) for i in (0, 2, 4)]
    cx, cy = w / 2, h / 2
    if lf.grad_type in {'RADIAL', 'DIAMOND'}:
        return [(cx, cy), (w, cy), (cx, h)]
    a = math.radians(lf.grad_angle)
    dx, dy = math.sin(a), math.cos(a)
    if lf.grad_type == 'ANGULAR':       # 0 starts at the top and runs clockwise, as in CSS
        r = min(w, h) / 2
        return [(cx, cy), (cx + dx * r, cy - dy * r), (cx + dy * r, cy + dx * r)]
    half = (abs(dx) * w + abs(dy) * h) / 2 or 1
    return [(cx - dx * half, cy - dy * half), (cx + dx * half, cy + dy * half),
            (cx - dx * half - dy * half, cy - dy * half + dx * half)]


def rows(lf):
    """(a, b, c), (d, e, f) with u = a * x + b * y + c and v = d * x + e * y + f."""
    (x0, y0), (x1, y1), (x2, y2) = handles(lf)
    ax, ay, bx, by = x1 - x0, y1 - y0, x2 - x0, y2 - y0
    det = ax * by - ay * bx
    if abs(det) < 1e-6 * max(1e-6, ax * ax + ay * ay):
        bx, by = -ay, ax
        det = ax * by - ay * bx
    if abs(det) < 1e-9:
        return (0, 0, 1), (0, 0, 0)
    u = (by / det, -bx / det)
    v = (-ay / det, ax / det)
    return (*u, -(u[0] * x0 + u[1] * y0)), (*v, -(v[0] * x0 + v[1] * y0))


def along(lf, x, y):
    """How far along the colors a spot is."""
    (a, b, c), (d, e, f) = rows(lf)
    u, v = a * x + b * y + c, d * x + e * y + f
    if lf.grad_type == 'RADIAL':
        return math.hypot(u, v)
    if lf.grad_type == 'DIAMOND':
        return abs(u) + abs(v)
    if lf.grad_type == 'ANGULAR':
        return math.atan2(v, u) / (2 * math.pi) % 1
    return u


# ---------------------------------------------------------------- CSS and SVG

def _n(v):
    return f"{round(v, 2) + 0:g}"


def _hexed(c):
    r = [max(0, min(255, round(v * 255))) for v in c]
    return "#%02X%02X%02X" % tuple(r[:3]) if r[3] > 254 else f"rgba({r[0]}, {r[1]}, {r[2]}, {round(c[3], 3):g})"


def _smooth(s):
    """CSS fades to transparent through its own route. Extra stops along the way keep it to ours."""
    out = [s[0]]
    for p, q in zip(s, s[1:]):
        if abs(p[1][3] - q[1][3]) > .02 and max(abs(x - y) for x, y in zip(p[1][:3], q[1][:3])) > .02:
            out += [(p[0] + (q[0] - p[0]) * i / 8, tuple(x + (y - x) * i / 8 for x, y in zip(p[1], q[1]))) for i in range(1, 8)]
        out.append(q)
    return out


def css(lf, first=None, paint=None):
    """A CSS background, or None when CSS has no such gradient. paint: how to write the first color."""
    s = stops(lf, first)
    named = paint and s[0][1] == tuple(first or lf.fill)
    s = _smooth(s)
    kind = lf.grad_type

    def lst(place=lambda t: t):
        out = []
        ends = [place(s[0][0]), place(s[-1][0])]
        for i, (p, c) in enumerate(s):
            t = paint if named and i == 0 else _hexed(c)
            edge = (i == 0 and abs(ends[0]) < 5e-4) or (i == len(s) - 1 and abs(ends[1] - 1) < 5e-4)
            out.append(t if edge else f"{t} {_n(place(p) * 100)}%")
        return ", ".join(out)
    (x0, y0), (x1, y1), (x2, y2) = handles(lf)
    ax, ay, bx, by = x1 - x0, y1 - y0, x2 - x0, y2 - y0
    if kind == 'LINEAR':
        (a, b, c), _ = rows(lf)
        g = math.hypot(a, b)
        if g < 1e-12:
            return _hexed(s[-1][1])
        # CSS's line runs from corner to corner, so the stops move to where this one puts them.
        dx, dy = a / g, b / g
        half = (abs(dx) * lf.w + abs(dy) * lf.h) / 2
        mid = a * lf.w / 2 + b * lf.h / 2 + c
        t0, t1 = mid - g * half, mid + g * half
        deg = math.degrees(math.atan2(dx, -dy)) % 360
        return f"linear-gradient({_n(deg)}deg, {lst(lambda t: (t - t0) / (t1 - t0))})"
    at = f"{_n(x0 / lf.w * 100)}% {_n(y0 / lf.h * 100)}%"
    la, lb = math.hypot(ax, ay), math.hypot(bx, by)
    square = abs(ax * bx + ay * by) < 1e-3 * la * lb
    round_ = square and abs(la - lb) < 1e-3 * la
    if kind == 'RADIAL' and la > 0 and lb > 0:
        if round_:
            rx = ry = la
        elif square and min(abs(ax), abs(ay)) < 1e-3 * la:
            rx, ry = (la, lb) if abs(ax) > abs(ay) else (lb, la)
        else:
            return None
        return f"radial-gradient({_n(rx / lf.w * 100)}% {_n(ry / lf.h * 100)}% at {at}, {lst()})"
    if kind == 'ANGULAR' and round_ and ax * by - ay * bx > 0:
        return f"conic-gradient(from {_n(math.degrees(math.atan2(ax, -ay)) % 360)}deg at {at}, {lst()})"
    return None


def svg(lf, name, first=None, paint=None):
    """An SVG gradient definition, or None. paint: a CSS color for the first stop."""
    s = stops(lf, first)
    named = paint and s[0][1] == tuple(first or lf.fill)
    out = []
    for i, (p, c) in enumerate(s):
        pos = f' offset="{round(max(0, min(1, p)), 4):g}"' if p > 0 else ""
        if named and i == 0:
            out.append(f'<stop{pos} style="stop-color:{paint}"/>')
        else:
            see = f' stop-opacity="{round(c[3], 3):g}"' if c[3] < .999 else ""
            out.append(f'<stop{pos} stop-color="{_hexed((*c[:3], 1))}"{see}/>')
    (x0, y0), (x1, y1), (x2, y2) = handles(lf)
    if lf.grad_type == 'LINEAR':
        (a, b, c), _ = rows(lf)
        g = a * a + b * b
        if g > 1e-18:       # the shortest line across the same colors
            x1, y1 = x0 + a / g, y0 + b / g
        return f'<linearGradient id="{name}" gradientUnits="userSpaceOnUse" x1="{_n(x0)}" y1="{_n(y0)}" x2="{_n(x1)}" ' \
               f'y2="{_n(y1)}">{"".join(out)}</linearGradient>'
    if lf.grad_type == 'RADIAL':
        m = " ".join(_n(v) for v in (x1 - x0, y1 - y0, x2 - x0, y2 - y0, x0, y0))
        return f'<radialGradient id="{name}" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="1" ' \
               f'gradientTransform="matrix({m})">{"".join(out)}</radialGradient>'
    return None


def as_picture(lf, first=None):
    """A stretchable CSS background for gradients that SVG can draw and CSS can't."""
    d = svg(lf, "g", first)
    if d is None:
        return None
    s = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_n(lf.w)} {_n(lf.h)}" preserveAspectRatio="none"><defs>{d}</defs>' \
        f'<rect width="100%" height="100%" fill="url(#g)"/></svg>'
    return f"url(data:image/svg+xml;base64,{base64.b64encode(s.encode()).decode()}) 0 0 / 100% 100%"
