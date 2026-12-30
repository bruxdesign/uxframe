"""Ready-made screens. They all show one made-up plant shop, "Fern", so they fit together, and they share a few color styles, so
changing one style changes every screen. All of it is ordinary layers, meant to be taken apart."""
import math
import os
import bpy
from bpy.props import EnumProperty
from bpy.types import Operator
from bpy.utils import previews
from . import engine, ops, path, pen, view

W4, W5, W6, W7 = '400', '500', '600', '700'


def hx(s, a=1.0):
    return tuple(int(s[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (a,)


COLORS = (("Primary", "17634A"), ("Primary soft", "E0EEE6"), ("Accent", "F4B63F"), ("Ink", "15211C"), ("Soft ink", "5C6963"),
          ("Canvas", "F4F6F1"), ("Surface", "FFFFFF"), ("Line", "DFE4DD"))

ICONS = {       # drawn on a 24 by 24 grid, as lines
    'HOME': "M4 11L12 4L20 11V20H14V14H10V20H4Z", 'SEARCH': "M11 4A7 7 0 1 1 11 18A7 7 0 1 1 11 4ZM16 16L20.5 20.5",
    'BELL': "M6 17V11A6 6 0 0 1 18 11V17L20 19H4ZM10 21.5H14", 'USER': "M12 4A4 4 0 1 1 12 12A4 4 0 1 1 12 4ZM4 21C4 16.5 7.5 15 12 15C16.5 15 20 16.5 20 21",
    'BACK': "M14 5L7 12L14 19", 'NEXT': "M10 5L17 12L10 19", 'PLUS': "M12 5V19M5 12H19", 'MINUS': "M5 12H19", 'CHECK': "M5 12.5L10 17.5L19 7",
    'HEART': "M12 20C7 16 3.5 13 3.5 8.8C3.5 6 5.6 4 8 4C9.8 4 11.2 5 12 6.5C12.8 5 14.2 4 16 4C18.4 4 20.5 6 20.5 8.8C20.5 13 17 16 12 20Z",
    'CART': "M3 4H5.5L8 15H18L20.5 7.5H6.4M9.5 19.5V20M16.5 19.5V20", 'DROP': "M12 3.5C15.5 8 18 11 18 14.5A6 6 0 0 1 6 14.5C6 11 8.5 8 12 3.5Z",
    'SUN': "M12 8A4 4 0 1 1 12 16A4 4 0 1 1 12 8ZM12 2.5V4.5M12 19.5V21.5M2.5 12H4.5M19.5 12H21.5M5.3 5.3L6.7 6.7M17.3 17.3L18.7 18.7M5.3 18.7L6.7 17.3M17.3 6.7L18.7 5.3",
    'SIZE': "M4 20L20 4M12 4H20V12M4 12V20H12", 'LEAF': "M5 19C5 10 10 4.5 20 4C20.5 14 15 19.5 8 17M5 21C7 16 10 12.5 14 10",
    'BOX': "M4 8L12 4L20 8V16.5L12 20.5L4 16.5ZM4 8L12 12L20 8M12 12V20.5", 'CARD': "M3.5 6H20.5V18H3.5ZM3.5 10H20.5",
    'PIN': "M12 21C7.5 16.5 5.5 13 5.5 10A6.5 6.5 0 0 1 18.5 10C18.5 13 16.5 16.5 12 21ZM12 8A2 2 0 1 1 12 12A2 2 0 1 1 12 8Z",
    'CHART': "M5 20V11M12 20V4M19 20V14", 'SEND': "M4 11.5L20 4L14.5 20L11 13.5Z", 'CHAT': "M4 5H20V16H11L6.5 20V16H4Z"}


def _leaf(length, width, angle, x=50.0, y=80.0, bend=0.0):
    """A leaf that grows from a point. The angle is measured from straight up."""
    p = path.parse(f"M0 0C{-width} {-length * .3} {-width * .8 + bend} {-length * .78} {bend} {-length}"
                   f"C{width * .8 + bend} {-length * .78} {width} {-length * .3} 0 0Z")
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    return path.move(p, lambda u, v: (x + u * c - v * s, y + u * s + v * c))


def _disc(length, r, angle):
    a = math.radians(angle)
    x, y = 50 + math.sin(a) * length, 80 - math.cos(a) * length
    stem = _leaf(length, 1.1, angle)
    return stem + path.move(path.ellipse(2 * r, 2 * r), lambda u, v: (u + x - r, v + y - r))


PLANTS = {      # (dark leaves, light leaves)
    'FAN': lambda: (sum((_leaf(n, 13, a) for n, a in ((56, -58), (62, -4), (54, 60))), []),
                    sum((_leaf(n, 11, a) for n, a in ((60, -31), (60, 30), (42, -84), (42, 86))), [])),
    'SNAKE': lambda: (sum((_leaf(n, 5.5, a, x) for n, a, x in ((62, -13, 44), (72, 2, 50), (56, 16, 57))), []),
                      sum((_leaf(n, 4.5, a, x) for n, a, x in ((48, -24, 41), (64, 9, 54), (66, -5, 47), (42, 27, 60))), [])),
    'CACTUS': lambda: (path.move(path.rect(24, 62, (12, 12, 0, 0)), lambda u, v: (u + 38, v + 20)),
                       path.parse("M36 52H31C27 52 26 49 26 46V40A4.5 4.5 0 0 0 17 40V48C17 56 21 61 29 61H36ZM64 46H68C72 46 73 43 73 40V34A4.5 4.5 0 0 1 82 34V42C82 50 78 55 70 55H64Z")),
    'COIN': lambda: (sum((_disc(n, r, a) for n, r, a in ((52, 11, -44), (60, 12, 2), (50, 11, 48))), []),
                     sum((_disc(n, r, a) for n, r, a in ((40, 9, -80), (58, 10, -21), (56, 10, 25), (38, 9, 82))), [])),
    'FERN': lambda: (sum((_leaf(n, 4, a, bend=b) for n, a, b in ((64, -50, -16), (68, -14, -7), (66, 22, 10), (60, 58, 16))), []),
                     sum((_leaf(n, 3.6, a, bend=b) for n, a, b in ((60, -32, -11), (70, 4, 2), (62, 40, 13), (48, -76, -18), (48, 78, 18))), []))}
POTS = ("C65F3C", "E9A23B", "2F4858", "D8C9B5", "8A4F7D")
GREENS = (("1E7A50", "4FAE6E"), ("17634A", "7DB98A"), ("2C7D5B", "93C47D"))


class Kit:
    """Short ways to make the parts that screens consist of."""

    def __init__(self, scene, x=0.0, y=0.0):
        self.s, self.x, self.y = scene, x, y
        self.doors = []         # (layer, the screen it leads to)

    def layer(self, kind, parent, name, **k):
        for a, t in (('fill', 'fill_token'), ('stroke', 'stroke_token')):
            v = k.get(a)
            if isinstance(v, str):
                k.pop(a)
                k[t] = v
        return engine.new_layer(self.s, kind, parent, name, **k)

    def box(self, parent, name, mode='COL', pad=0, **k):
        p = (pad,) * 4 if isinstance(pad, (int, float)) else pad
        k.setdefault('clip', False), k.setdefault('gap', 0)
        if mode != 'NONE':
            k.setdefault('sx', 'HUG'), k.setdefault('sy', 'HUG')
        if 'fill' not in k:
            k['fill_on'] = False
        if 'stroke' in k:
            k['stroke_on'] = True
            k.setdefault('stroke_w', 1)
        o = self.layer('FRAME', parent, name, mode=mode, pt=p[0], pr=p[1], pb=p[2], pl=p[3], **k)
        if mode == 'NONE':          # what is in it was placed for this size, and follows from there
            o.lf.lw, o.lf.lh = o.lf.w, o.lf.h
        return o

    def screen(self, name, w, h, pad=0, **k):
        k.setdefault('fill', "Canvas")
        return self.box(None, name, 'COL', pad, x=self.x, y=self.y, w=w, h=h, sx='FIXED', sy='FIXED', clip=True, **k)

    def text(self, parent, t, size=16, weight=W4, ink="Ink", name=None, **k):
        if len(t) > 34 and 'line_height' not in k:
            k['line_height'] = round(size * 1.45)
        return self.layer('TEXT', parent, name or t[:28], text=t, size=size, weight=weight, fill=ink, **k)

    def icon(self, parent, what, ink="Ink", size=24, w=1.8, name=None):
        f = self.box(parent, name or what.capitalize() + " icon", 'NONE', w=size, h=size)
        k = size / 24
        o = pen.new_path(self.s, f, path.move(path.parse(ICONS[what]), lambda x, y: (x * k, y * k)), "Shape", stroke_on=True, stroke_w=w * k,
                         stroke_at='MID', cap='ROUND', join='ROUND')
        if isinstance(ink, str):
            o.lf.stroke_token = ink
        else:
            o.lf.stroke = ink
        return f

    def plant(self, parent, kind, w, h, bg, pot=0, green=0, size=.8, name=None, radius=16, **k):
        """A potted plant standing at the bottom of a colored box."""
        f = self.box(parent, name or "Plant picture", 'NONE', w=w, h=h, fill=bg, clip=True, radius=radius, **k)
        q = h * size / 112
        put = lambda p: path.move(p, lambda x, y: (w / 2 + (x - 50) * q, h * (.5 + size / 2) + (y - 120) * q))
        stand = lambda d, n, c, **z: pen.new_path(self.s, f, put(d), n)
        dark, light = PLANTS[kind]()
        for shape, n, c in ((dark, "Leaves", GREENS[green][0]), (light, "Leaves in front", GREENS[green][1]),
                            (path.parse("M32 84H68L63.5 117C63.2 119 62.3 120 60 120H40C37.7 120 36.8 119 36.5 117Z"), "Pot", POTS[pot]),
                            (path.move(path.rect(44, 11, (3,) * 4), lambda x, y: (x + 28, y + 77)), "Rim", POTS[pot])):
            o = stand(shape, n, c)
            o.lf.fill_on, o.lf.fill = True, hx(c)
            for a in ('cx', 'cy'):
                setattr(o.lf, a, 'CENTER' if a == 'cx' else 'END')
        shade = f.children[-1]
        shade.lf.fill = tuple(v * .88 for v in shade.lf.fill[:3]) + (1,)
        return f

    def button(self, parent, label, kind='MAIN', to=None, name=None, pad=(15, 22, 15, 22), size=16, icon=None, **k):
        fill, ink = {'MAIN': ("Primary", "Surface"), 'SOFT': ("Primary soft", "Primary"), 'LINE': (None, "Ink"), 'SUN': ("Accent", "Ink"),
                     'PLAIN': (None, "Primary"), 'WHITE': ("Surface", "Primary")}[kind]
        if fill:
            k['fill'] = fill
        if kind == 'LINE':
            k.update(stroke="Line", stroke_w=1.5)
        b = self.box(parent, name or label + " button", 'ROW', pad, gap=8, radius=14, main='CENTER', cross='CENTER', role='BUTTON', h_on=True,
                     h_opacity=86, **k)
        if icon:
            self.icon(b, icon, ink, round(size * 1.25))
        self.text(b, label, size, W6, ink, "Label")
        if to:
            self.doors.append((b, to))
        return b

    def field(self, parent, label, hint, kind='text', **k):
        f = self.box(parent, label + " field", 'COL', 0, gap=8, sx='FILL', **k)
        self.text(f, label, 14, W6, "Ink", "Name")
        b = self.box(f, "Box", 'ROW', (15, 16, 15, 16), sx='FILL', radius=14, fill="Surface", stroke="Line", stroke_w=1.5, cross='CENTER')
        self.text(b, hint, 16, W4, "Soft ink", "Hint", sx='FILL', role='INPUT', field=kind, alt=label)
        return f

    def round(self, parent, icon, fill="Surface", ink="Ink", size=44, to=None, name=None, alt="", **k):
        b = self.box(parent, name or icon.capitalize() + " button", 'ROW', 0, w=size, h=size, sx='FIXED', sy='FIXED', radius=size / 2, fill=fill,
                     main='CENTER', cross='CENTER', role='BUTTON', alt=alt or icon.capitalize(), **k)
        self.icon(b, icon, ink, round(size * .5))
        if to:
            self.doors.append((b, to))
        return b

    def rule(self, parent):
        return self.layer('RECT', parent, "Rule", h=1, w=100, sx='FILL', fill="Line")

    def space(self, parent):
        """Pushes what follows to the far end."""
        return self.box(parent, "Space", 'COL', 0, sx='FILL', sy='FILL')

    def logo(self, parent, ink="Primary", size=24):
        r = self.box(parent, "Logo", 'ROW', 0, gap=8, cross='CENTER')
        self.icon(r, 'LEAF', ink, size, 2.2)
        self.text(r, "Fern", size, W7, ink, spacing=-2)
        return r

    def tabs(self, parent, on):
        b = self.box(parent, "Tab bar", 'ROW', (12, 28, 26, 28), sx='FILL', main='BETWEEN', cross='CENTER', fill="Surface", stroke="Line", role='NAV')
        for i, (icon, label, to) in enumerate((('HOME', "Home", 'HOME'), ('SEARCH', "Shop", 'DETAIL'), ('CART', "Cart", 'CART'), ('USER', "You", 'SETTINGS'))):
            c = "Primary" if i == on else "Soft ink"
            t = self.box(b, label + " tab", 'COL', 4, gap=4, cross='CENTER', role='BUTTON')
            self.icon(t, icon, c)
            self.text(t, label, 12, W6 if i == on else W5, c, "Label")
            if i != on:
                self.doors.append((t, to))
        return b


# ---------------------------------------------------------------- phone

def welcome(k):
    p = k.screen("Welcome", 393, 852, fill="Surface")
    pic = k.box(p, "Picture", 'NONE', w=393, h=470, sx='FILL', fill="Primary soft", clip=True)
    k.layer('ELLIPSE', pic, "Sun", x=206, y=70, w=170, h=170, fill="Accent", cx='CENTER')
    for kind, x, w, h, pot, g in (('SNAKE', -6, 190, 300, 2, 1), ('COIN', 214, 160, 178, 1, 2), ('FAN', 62, 250, 330, 0, 0)):
        o = k.plant(pic, kind, w, h, (0, 0, 0, 0), pot, g, 1, kind.capitalize() + " plant", x=x, y=446 - h, cx='CENTER', cy='END')
        o.lf.fill_on, o.lf.clip = False, False
    k.layer('RECT', pic, "Shelf", x=0, y=446, w=393, h=24, fill="Primary", cx='STRETCH', cy='END')
    b = k.box(p, "Words", 'COL', (32, 28, 40, 28), gap=14, sx='FILL', sy='FILL')
    k.text(b, "Plants that stay alive", 34, W7, name="Title", sx='FILL', spacing=-3, line_height=40)
    k.text(b, "Pick a plant that suits your home. We remind you when it needs water or light.", 17, W4, "Soft ink", "Intro", sx='FILL')
    d = k.box(b, "Steps", 'ROW', (6, 0, 0, 0), gap=6)
    for i in range(3):
        k.layer('RECT', d, f"Step {i + 1}", w=24 if i == 0 else 8, h=8, radius=4, fill="Primary" if i == 0 else "Line")
    k.space(b)
    k.button(b, "Get started", to='SIGNIN', sx='FILL')
    k.button(b, "I have an account", 'PLAIN', 'SIGNIN', sx='FILL', pad=(8, 0, 0, 0))
    return p


def signin(k):
    p = k.screen("Sign in", 393, 852, (84, 28, 36, 28), gap=22)
    k.logo(p, size=30)
    h = k.box(p, "Heading", 'COL', (22, 0, 6, 0), gap=8, sx='FILL')
    k.text(h, "Welcome back", 32, W7, name="Title", spacing=-3)
    k.text(h, "Your plants missed you.", 17, W4, "Soft ink", "Intro")
    k.field(p, "Email", "you@example.com", 'email')
    k.field(p, "Password", "Your password", 'password')
    r = k.box(p, "Forgot row", 'ROW', 0, sx='FILL', main='END')
    k.text(k.box(r, "Forgot password", 'ROW', 0, role='LINK', act='URL', act_url="mailto:hello@example.com"), "Forgot password?", 15, W6, "Primary", "Label")
    k.button(p, "Sign in", to='HOME', sx='FILL')
    k.button(p, "Email me a link instead", 'LINE', sx='FILL')
    k.space(p)
    r = k.box(p, "Sign up row", 'ROW', 0, gap=6, sx='FILL', main='CENTER')
    k.text(r, "New to Fern?", 15, W4, "Soft ink")
    a = k.box(r, "Create account", 'ROW', 0, role='LINK')
    k.text(a, "Create an account", 15, W6, "Primary", "Label")
    k.doors.append((a, 'WELCOME'))
    return p


def home(k):
    p = k.screen("Home", 393, 852)
    b = k.box(p, "Content", 'COL', (64, 20, 0, 20), gap=20, sx='FILL', sy='FILL', clip=True, scroll='Y')
    r = k.box(b, "Header", 'ROW', 0, sx='FILL', main='BETWEEN', cross='CENTER')
    t = k.box(r, "Greeting", 'COL', 0, gap=2)
    k.text(t, "Good morning, Noor", 15, W5, "Soft ink")
    k.text(t, "Your plants", 30, W7, name="Title", spacing=-3)
    k.round(r, 'BELL', alt="Notifications")
    f = k.box(b, "Search", 'ROW', (13, 16, 13, 14), gap=10, sx='FILL', cross='CENTER', radius=14, fill="Surface", stroke="Line")
    k.icon(f, 'SEARCH', "Soft ink", 20)
    k.text(f, "Search plants and tips", 16, W4, "Soft ink", "Hint", sx='FILL', role='INPUT', field='search', alt="Search")
    c = k.box(b, "Today", 'ROW', 18, gap=14, sx='FILL', cross='CENTER', radius=20, fill="Primary")
    i = k.box(c, "Drop", 'ROW', 11, radius=14, fill="Accent")
    k.icon(i, 'DROP')
    t = k.box(c, "Words", 'COL', 0, gap=3, sx='FILL')
    k.text(t, "3 plants need water", 17, W6, "Surface")
    k.text(t, "Best before noon", 14, W4, "Primary soft")
    k.button(c, "Done", 'WHITE', pad=(9, 15, 9, 15), size=14)
    for row in ((("Monstera", "Living room", 'FAN', "E0EEE6", 0, 0), ("Snake plant", "Bedroom", 'SNAKE', "FBEBCB", 2, 1)),
                (("Coin plant", "Kitchen", 'COIN', "F6DDD2", 1, 2), ("Boston fern", "Bathroom", 'FERN', "DCE6EE", 3, 0))):
        r = k.box(b, "Row of plants", 'ROW', 0, gap=14, sx='FILL')
        for name, room, kind, bg, pot, g in row:
            c = k.box(r, name, 'COL', (8, 8, 14, 8), gap=10, sx='FILL', radius=20, fill="Surface", role='BUTTON')
            k.plant(c, kind, 150, 128, hx(bg), pot, g, .84, sx='FILL', radius=14)
            t = k.box(c, "Words", 'COL', (0, 6, 0, 6), gap=2, sx='FILL')
            k.text(t, name, 16, W6, name="Name")
            k.text(t, room, 14, W4, "Soft ink", "Room")
            k.doors.append((c, 'DETAIL'))
    k.tabs(p, 0)
    return p


def detail(k):
    p = k.screen("Product", 393, 852, fill="Surface")
    pic = k.box(p, "Picture", 'NONE', w=393, h=388, sx='FILL', fill="Primary soft", clip=True)
    o = k.plant(pic, 'FAN', 393, 388, "Primary soft", 0, 0, .78, "Monstera", 0, cx='STRETCH')
    k.round(pic, 'BACK', x=20, y=58, to='HOME')
    k.round(pic, 'HEART', x=329, y=58, cx='END', alt="Save")
    b = k.box(p, "Details", 'COL', (24, 24, 0, 24), gap=18, sx='FILL', sy='FILL')
    r = k.box(b, "Heading", 'ROW', 0, sx='FILL', main='BETWEEN', cross='CENTER')
    t = k.box(r, "Words", 'COL', 0, gap=4)
    k.text(t, "Monstera", 30, W7, name="Name", spacing=-3)
    k.text(t, "Swiss cheese plant", 16, W4, "Soft ink", "Other name")
    q = k.box(r, "Difficulty", 'ROW', (7, 12, 7, 12), radius=99, fill="Accent")
    k.text(q, "Easy care", 14, W6, name="Label")
    r = k.box(b, "Facts", 'ROW', 0, gap=10, sx='FILL')
    for icon, a, c in (('SUN', "Light", "Bright, indirect"), ('DROP', "Water", "Every 8 days"), ('SIZE', "Height", "60 to 80 cm")):
        f = k.box(r, a, 'COL', 12, gap=6, sx='FILL', sy='FILL', radius=16, fill="Canvas")
        k.icon(f, icon, "Primary", 22)
        k.text(f, a, 13, W4, "Soft ink", "What")
        k.text(f, c, 14, W6, name="Value", sx='FILL', line_height=18)
    k.text(b, "Its leaves split as they grow. Turn the pot a little every week and it stays straight.", 16, W4, "Soft ink", "About", sx='FILL')
    k.space(b)
    r = k.box(p, "Buy bar", 'ROW', (14, 24, 32, 24), gap=20, sx='FILL', cross='CENTER', fill="Surface", stroke="Line")
    t = k.box(r, "Price", 'COL', 0, gap=1)
    k.text(t, "Price", 13, W4, "Soft ink")
    k.text(t, "$38", 24, W7, name="Amount")
    k.button(r, "Add to cart", icon='CART', to='CART', sx='FILL')
    return p


def cart(k):
    p = k.screen("Cart", 393, 852)
    b = k.box(p, "Content", 'COL', (58, 20, 20, 20), gap=14, sx='FILL', sy='FILL', clip=True, scroll='Y')
    r = k.box(b, "Header", 'ROW', (0, 0, 6, 0), gap=14, sx='FILL', cross='CENTER')
    k.round(r, 'BACK', to='DETAIL')
    k.text(r, "Your cart", 26, W7, name="Title", spacing=-2)
    for name, note, price, n, kind, bg, pot, g in (("Monstera", "Clay pot, medium", "$38", "1", 'FAN', "E0EEE6", 0, 0),
                                                   ("Snake plant", "Slate pot, small", "$24", "2", 'SNAKE', "FBEBCB", 2, 1),
                                                   ("Tall cactus", "Clay pot, small", "$19", "1", 'CACTUS', "F6DDD2", 0, 0)):
        c = k.box(b, name, 'ROW', 10, gap=14, sx='FILL', cross='CENTER', radius=18, fill="Surface")
        k.plant(c, kind, 76, 84, hx(bg), pot, g, .84, radius=12)
        t = k.box(c, "Words", 'COL', 0, gap=3, sx='FILL')
        k.text(t, name, 16, W6, name="Name")
        k.text(t, note, 14, W4, "Soft ink", "Pot")
        k.text(t, price, 16, W7, name="Price")
        s = k.box(c, "Amount", 'ROW', 4, gap=8, cross='CENTER', radius=99, fill="Canvas")
        k.round(s, 'MINUS', "Surface", size=30, name="Fewer", alt="One less")
        k.text(s, n, 15, W6, name="Number")
        k.round(s, 'PLUS', "Surface", size=30, name="More", alt="One more")
    k.space(b)
    s = k.box(b, "Summary", 'COL', (0, 4, 4, 4), gap=10, sx='FILL')
    for a, v in (("Plants and pots", "$105"), ("Delivery, Thursday", "$6")):
        r = k.box(s, a, 'ROW', 0, sx='FILL', main='BETWEEN')
        k.text(r, a, 15, W4, "Soft ink", "What"), k.text(r, v, 15, W5, name="Amount")
    k.rule(s)
    r = k.box(s, "Total", 'ROW', 0, sx='FILL', main='BETWEEN', cross='CENTER')
    k.text(r, "Total", 18, W6, name="What"), k.text(r, "$111", 24, W7, name="Amount")
    k.button(b, "Check out", icon='CARD', sx='FILL')
    k.tabs(p, 2)
    return p


def settings(k):
    p = k.screen("Settings", 393, 852)
    b = k.box(p, "Content", 'COL', (64, 20, 0, 20), gap=18, sx='FILL', sy='FILL', clip=True, scroll='Y')
    k.text(b, "You", 30, W7, name="Title", spacing=-3)
    r = k.box(b, "Profile", 'ROW', 16, gap=14, sx='FILL', cross='CENTER', radius=20, fill="Surface")
    a = k.box(r, "Avatar", 'ROW', 0, w=56, h=56, sx='FIXED', sy='FIXED', main='CENTER', cross='CENTER', radius=28, fill="Accent")
    k.text(a, "NH", 20, W7, name="Initials")
    t = k.box(r, "Words", 'COL', 0, gap=2, sx='FILL')
    k.text(t, "Noor Haddad", 18, W6, name="Name")
    k.text(t, "4 plants, since March", 14, W4, "Soft ink", "About")
    k.icon(r, 'NEXT', "Soft ink", 20)
    for title, rows in (("Reminders", (('DROP', "Watering", True), ('SUN', "Move toward the light", False), ('BELL', "Offers", False))),
                        ("Account", (('BOX', "Orders", None), ('PIN', "Addresses", None), ('CARD', "Payment", None)))):
        g = k.box(b, title, 'COL', 0, gap=8, sx='FILL')
        k.text(g, title, 14, W6, "Soft ink", "Group name")
        c = k.box(g, "List", 'COL', (2, 16, 2, 16), sx='FILL', radius=20, fill="Surface")
        for i, (icon, label, on) in enumerate(rows):
            if i:
                k.rule(c)
            r = k.box(c, label, 'ROW', (13, 0, 13, 0), gap=12, sx='FILL', cross='CENTER')
            k.icon(r, icon, "Primary", 22)
            k.text(r, label, 16, W5, name="Label", sx='FILL')
            if on is None:
                k.icon(r, 'NEXT', "Soft ink", 18)
            else:
                s = k.box(r, "Switch", 'ROW', 3, w=46, h=28, sx='FIXED', sy='FIXED', main='END' if on else 'START', cross='CENTER', radius=14,
                          fill="Primary" if on else "Line")
                k.layer('ELLIPSE', s, "Knob", w=22, h=22, fill="Surface")
    k.button(b, "Sign out", 'LINE', 'SIGNIN', sx='FILL')
    k.tabs(p, 3)
    return p


# ---------------------------------------------------------------- tablet, watch, posts

def messages(k):
    p = k.screen("Messages", 834, 1194)
    p.lf.mode = 'ROW'
    s = k.box(p, "People", 'COL', (52, 16, 16, 16), gap=4, w=300, sx='FIXED', sy='FILL', fill="Surface")
    k.text(k.box(s, "Heading", 'ROW', (0, 10, 14, 10)), "Messages", 28, W7, name="Title", spacing=-3)
    for i, (name, says, when, c) in enumerate((("Ask Fern", "Yellow leaves often mean...", "9:12", "Primary soft"), ("Ola Berg", "The cutting has roots!", "8:40", "Accent"),
                                               ("Plant swap", "Saturday at the library?", "Fri", "Primary soft"), ("Tomas Lind", "Thanks for the cactus", "Thu", "Accent"),
                                               ("Delivery", "Left with your neighbor", "Tue", "Primary soft"))):
        r = k.box(s, name, 'ROW', 10, gap=12, sx='FILL', cross='CENTER', radius=14, **({'fill': "Canvas"} if i == 0 else {}))
        a = k.box(r, "Avatar", 'ROW', 0, w=44, h=44, sx='FIXED', sy='FIXED', main='CENTER', cross='CENTER', radius=22, fill=c)
        k.text(a, "".join(w[0] for w in name.split()[:2]).upper(), 15, W7, name="Initials")
        t = k.box(r, "Words", 'COL', 0, gap=2, sx='FILL')
        q = k.box(t, "Top", 'ROW', 0, sx='FILL', main='BETWEEN', cross='CENTER')
        k.text(q, name, 16, W6, name="Name"), k.text(q, when, 13, W4, "Soft ink", "Time")
        k.text(t, says, 14, W4, "Soft ink", "Last message")
    c = k.box(p, "Chat", 'COL', 0, sx='FILL', sy='FILL')
    h = k.box(c, "Header", 'ROW', (48, 24, 18, 24), gap=12, sx='FILL', cross='CENTER', fill="Surface", stroke="Line")
    k.text(h, "Ask Fern", 20, W7, name="Name", sx='FILL')
    k.icon(h, 'SEARCH', "Soft ink")
    b = k.box(c, "Conversation", 'COL', 24, gap=12, sx='FILL', sy='FILL', main='END')
    for mine, says in ((False, "Hi Noor. How is the monstera doing?"), (True, "Two leaves turned yellow this week."), ('PIC', ""),
                       (False, "That often means too much water. Is the soil wet a finger deep?"), (True, "Yes, quite wet."),
                       (False, "Then skip the next watering. I moved your reminder to next Friday.")):
        r = k.box(b, "Mine" if mine else "Theirs", 'ROW', 0, sx='FILL', main='END' if mine else 'START')
        if mine == 'PIC':
            k.plant(r, 'FAN', 210, 200, hx("FBEBCB"), 0, 0, .84, "Photo", 20)
            continue
        q = k.box(r, "Bubble", 'ROW', (13, 18, 13, 18), radius=20, fill="Primary" if mine else "Surface", max_w=360)
        t = k.text(q, says, 16, W4, "Surface" if mine else "Ink", "Words", line_height=23)
        if len(says) > 40:
            q.lf.sx, q.lf.w, t.lf.sx = 'FIXED', 350, 'FILL'
    r = k.box(c, "Write", 'ROW', (14, 24, 28, 24), gap=12, sx='FILL', cross='CENTER', fill="Surface", stroke="Line")
    f = k.box(r, "Box", 'ROW', (14, 18, 14, 18), sx='FILL', radius=24, fill="Canvas")
    k.text(f, "Write a message", 16, W4, "Soft ink", "Hint", sx='FILL', role='INPUT', alt="Message")
    k.round(r, 'SEND', "Primary", "Surface", 48)
    return p


def article(k):
    p = k.screen("Article", 834, 1194, fill="Surface")
    pic = k.box(p, "Picture", 'NONE', w=834, h=470, sx='FILL', fill="Accent", clip=True)
    for i, (kind, pot, g) in enumerate((('SNAKE', 2, 1), ('FERN', 3, 0), ('CACTUS', 0, 0), ('COIN', 4, 2))):
        o = k.plant(pic, kind, 200, (330, 270, 250, 240)[i], (0, 0, 0, 0), pot, g, 1, kind.capitalize() + " plant", x=(4, 194, 392, 600)[i], y=440 - (330, 270, 250, 240)[i], cx='CENTER', cy='END')
        o.lf.fill_on, o.lf.clip = False, False
    k.layer('RECT', pic, "Shelf", x=0, y=440, w=834, h=30, fill="Primary", cx='STRETCH', cy='END')
    c = k.box(p, "Column", 'COL', (44, 60, 60, 60), sx='FILL', cross='CENTER')
    b = k.box(c, "Text", 'COL', 0, gap=20, sx='FILL', max_w=640)
    k.text(b, "Care guide, 4 minutes", 15, W6, "Primary", "Kind")
    k.text(b, "Water less, look more", 50, W7, name="Title", sx='FILL', spacing=-4, line_height=56)
    k.text(b, "Most houseplants die from kindness. Here is how to tell what yours needs before you reach for the watering can.", 21, W4, "Soft ink", "Intro",
           sx='FILL', line_height=32)
    k.text(b, "Push a finger into the soil. If it feels damp down to the second knuckle, wait. Roots need air as much as water, and wet soil has no room for it.",
           18, W4, name="Paragraph", sx='FILL', line_height=30)
    q = k.box(b, "Tip", 'ROW', 20, gap=16, sx='FILL', cross='CENTER', radius=18, fill="Primary soft")
    k.icon(q, 'DROP', "Primary", 30)
    k.text(q, "Lift the pot. A light pot is a thirsty one.", 18, W6, "Primary", "Words", sx='FILL')
    k.text(b, "Leaves talk too. Soft and yellow means too much. Crisp and brown at the tips means too little, or air that is too dry.", 18, W4, name="Paragraph",
           sx='FILL', line_height=30)
    return p


def _ring(k, parent, size, w, share, center, track):
    f = k.box(parent, "Ring", 'NONE', w=size, h=size)
    d = path.move(path.parse("M.5 0A.5 .5 0 0 1 .5 1A.5 .5 0 0 1 .5 0Z"), lambda x, y: (w / 2 + x * (size - w), w / 2 + y * (size - w)))
    for name, c, part in (("Track", "Line", 100), ("Progress", "Accent", share)):
        o = pen.new_path(k.s, f, d, name, stroke_on=True, stroke_w=w, stroke_at='MID', cap='ROUND')
        o.lf.stroke_token, o.lf.stroke, o.lf.trim_b = "" if part == 100 else c, track, part
    if center:
        t = k.text(f, center, round(size * .26), W7, "Surface", "Number", sx='FIXED', align='CENTER')
        t.lf.w, t.lf.x, t.lf.y = size, 0, size * .34
    return f


def watch_task(k):
    p = k.screen("Watch reminder", 208, 248, (18, 14, 12, 14), gap=8, fill=hx("0B120F"), cross='CENTER')
    k.plant(p, 'FAN', 92, 88, hx("1D3A2E"), 0, 0, .84, radius=44)
    k.text(p, "Monstera", 20, W7, "Surface", "Name")
    k.text(p, "Needs water today", 14, W4, hx("A9B8B0"), "Task")
    k.space(p)
    k.button(p, "Done", 'SUN', sx='FILL', pad=(11, 12, 11, 12), size=16)
    return p


def watch_ring(k):
    p = k.screen("Watch progress", 208, 248, (16, 14, 14, 14), gap=10, fill=hx("0B120F"), cross='CENTER', main='CENTER')
    _ring(k, p, 142, 14, 60, "3/5", hx("26352E"))
    k.text(p, "Plants watered", 17, W6, "Surface", "What")
    k.text(p, "2 to go before noon", 14, W4, hx("A9B8B0"), "Left")
    return p


def post(k):
    p = k.screen("Square post", 1080, 1080, 72, fill="Primary")
    r = k.box(p, "Top", 'ROW', 0, sx='FILL', main='BETWEEN', cross='CENTER')
    k.logo(r, "Surface", 46)
    q = k.box(r, "Badge", 'ROW', (14, 28, 14, 28), radius=99, fill="Accent")
    k.text(q, "New in", 30, W7, name="Label")
    k.space(p)
    k.text(p, "The plant\nthat\nforgives", 136, W7, "Surface", "Title", spacing=-5, line_height=138)
    k.text(p, "Snake plant, from $24", 36, W5, "Primary soft", "Line", line_height=80)
    o = k.plant(p, 'SNAKE', 400, 710, (0, 0, 0, 0), 1, 2, 1, floating=True, x=664, y=370, cx='END', cy='END')
    o.lf.fill_on, o.lf.clip = False, False
    return p


def story(k):
    p = k.screen("Story", 1080, 1920, (150, 80, 150, 80), gap=30, fill="Accent", cross='CENTER')
    k.logo(p, "Ink", 54)
    k.text(p, "Bring your\nplant along", 138, W7, name="Title", align='CENTER', spacing=-5, line_height=142)
    k.text(p, "Free repotting, all weekend", 46, W5, name="Line", line_height=66)
    k.space(p)
    pic = k.box(p, "Picture", 'NONE', w=920, h=860)
    k.layer('ELLIPSE', pic, "Sun", x=130, y=60, w=660, h=660, fill="Surface")
    for kind, x, w, h, pot, g in (('FERN', 20, 420, 470, 3, 0), ('COIN', 500, 400, 440, 2, 2), ('FAN', 190, 540, 740, 0, 0)):
        o = k.plant(pic, kind, w, h, (0, 0, 0, 0), pot, g, 1, kind.capitalize() + " plant", x=x, y=850 - h)
        o.lf.fill_on, o.lf.clip = False, False
    q = k.box(p, "When", 'ROW', (30, 54, 30, 54), radius=99, fill="Ink")
    k.text(q, "Saturday and Sunday, 10 to 4", 40, W6, "Surface", "Label", line_height=48)
    return p


# ---------------------------------------------------------------- desktop

def _top(k, p, on=""):
    h = k.box(p, "Header", 'COL', (20, 48, 20, 48), sx='FILL', cross='CENTER', fill="Surface", role='HEADER')
    h = k.box(h, "Header row", 'ROW', 0, gap=16, sx='FILL', max_w=1240, main='BETWEEN', cross='CENTER')
    k.logo(h, size=26)
    n = k.box(h, "Links", 'ROW', 0, gap=34, cross='CENTER', role='NAV')
    for t, to in (("Shop", 'SHOP'), ("Care plans", 'PRICING'), ("Guides", 'ARTICLE')):
        a = k.box(n, t + " link", 'ROW', (6, 0, 6, 0), role='LINK', h_on=True, h_opacity=60)
        k.text(a, t, 16, W6 if t == on else W5, "Primary" if t == on else "Ink", "Label")
        k.doors.append((a, to))
    k.button(n, "Sign in", 'SOFT', 'SIGNIN', pad=(11, 20, 11, 20))
    return h


def landing(k):
    p = k.screen("Landing page", 1440, 900, cross='CENTER')
    p.lf.sy = 'HUG'
    _top(k, p)
    a = k.box(p, "Hero", 'COL', (72, 48, 88, 48), sx='FILL', cross='CENTER', role='SECTION')
    r = k.box(a, "Hero row", 'ROW', 0, gap=40, sx='FILL', max_w=1240, cross='CENTER')
    t = k.box(r, "Hero words", 'COL', 0, gap=22, sx='FILL')
    k.text(t, "Houseplants for people who forget", 66, W7, name="Headline", sx='FILL', spacing=-4, line_height=70)
    k.text(t, "Tell us about your light and your schedule. We send plants that can cope, and a nudge when they can't.", 20, W4, "Soft ink", "Intro", sx='FILL',
           max_w=500, line_height=31)
    c = k.box(t, "Actions", 'ROW', (8, 0, 0, 0), gap=12, wrap=True, sx='FILL')
    k.button(c, "Find my plant", to='SHOP', pad=(17, 26, 17, 26), size=17)
    k.button(c, "See care plans", 'LINE', 'PRICING', pad=(17, 26, 17, 26), size=17)
    pic = k.box(r, "Hero picture", 'NONE', w=588, h=520, sx='FILL', fill="Primary soft", radius=32, clip=True)
    k.layer('ELLIPSE', pic, "Sun", x=296, y=50, w=220, h=220, fill="Accent", cx='CENTER')
    for kind, x, w, h, pot, g in (('SNAKE', 34, 210, 350, 2, 1), ('COIN', 350, 210, 270, 1, 2), ('FAN', 142, 300, 390, 0, 0)):
        o = k.plant(pic, kind, w, h, (0, 0, 0, 0), pot, g, 1, kind.capitalize() + " plant", x=x, y=492 - h, cx='CENTER', cy='END')
        o.lf.fill_on, o.lf.clip = False, False
    k.layer('RECT', pic, "Shelf", x=0, y=492, w=588, h=28, fill="Primary", cx='STRETCH', cy='END')
    b = k.box(p, "How section", 'COL', (80, 48, 80, 48), sx='FILL', cross='CENTER', fill="Surface", role='SECTION')
    b = k.box(b, "How it works", 'COL', 0, gap=36, sx='FILL', max_w=1240)
    k.text(b, "How it works", 40, W7, name="How title", spacing=-3)
    r = k.box(b, "Steps", 'ROW', 0, gap=24, sx='FILL')
    for icon, a, w in (('SUN', "Show us your window", "A photo is enough for us to judge the light."),
                       ('BOX', "Unpack your plant", "Potted, watered and ready to stand where you want it."),
                       ('BELL', "Wait for the nudge", "We write when it's time to water. Not before.")):
        c = k.box(r, a, 'COL', 28, gap=12, sx='FILL', sy='FILL', radius=24, fill="Canvas")
        i = k.box(c, "Picture", 'ROW', 13, radius=16, fill="Primary soft")
        k.icon(i, icon, "Primary", 28)
        k.text(c, a, 22, W6, name="Step", sx='FILL')
        k.text(c, w, 17, W4, "Soft ink", "Words", sx='FILL', line_height=26)
    b = k.box(p, "Offer section", 'COL', (72, 48, 72, 48), gap=20, sx='FILL', cross='CENTER', fill="Primary", role='SECTION')
    k.text(b, "Your first plant is on us", 44, W7, "Surface", "Offer title", align='CENTER', spacing=-3, sx='FILL', line_height=50)
    k.button(b, "Claim it", 'SUN', 'SIGNIN', pad=(17, 30, 17, 30), size=17)
    f = k.box(p, "Footer", 'COL', (28, 48, 28, 48), sx='FILL', cross='CENTER', fill="Surface", role='FOOTER')
    f = k.box(f, "Footer row", 'ROW', 0, gap=16, sx='FILL', max_w=1240, main='BETWEEN', cross='CENTER')
    k.logo(f, size=20)
    k.text(f, "Made with care, and UXFrame", 15, W4, "Soft ink", "Note")
    return p


GOODS = (("Monstera", "Easy care", "$38", 'FAN', "E0EEE6", 0, 0), ("Snake plant", "Hard to kill", "$24", 'SNAKE', "FBEBCB", 2, 1),
         ("Coin plant", "Loves company", "$21", 'COIN', "F6DDD2", 1, 2), ("Boston fern", "Likes it damp", "$27", 'FERN', "DCE6EE", 3, 0),
         ("Tall cactus", "Full sun", "$19", 'CACTUS', "FBEBCB", 0, 0), ("Mini monstera", "Fast climber", "$22", 'FAN', "DCE6EE", 4, 2),
         ("Slate snake", "Low light", "$31", 'SNAKE', "E0EEE6", 1, 0), ("Lace fern", "Soft light", "$29", 'FERN', "F6DDD2", 2, 1))


def shop(k):
    p = k.screen("Shop", 1440, 900, cross='CENTER')
    p.lf.sy = 'HUG'
    _top(k, p, "Shop")
    b = k.box(p, "Shop section", 'COL', (48, 48, 80, 48), sx='FILL', cross='CENTER')
    b = k.box(b, "Shop content", 'COL', 0, gap=28, sx='FILL', max_w=1240)
    r = k.box(b, "Heading", 'COL', 0, sx='FILL', gap=18)
    k.text(r, "All plants", 48, W7, name="Title", spacing=-4)
    f = k.box(r, "Filters", 'ROW', 0, gap=8, sx='FILL', wrap=True)
    for i, t in enumerate(("Everything", "Low light", "Pet safe", "Small")):
        c = k.box(f, t, 'ROW', (10, 18, 10, 18), radius=99, role='BUTTON', **({'fill': "Primary"} if i == 0 else {'fill': "Surface", 'stroke': "Line"}))
        k.text(c, t, 15, W6, "Surface" if i == 0 else "Ink", "Label")
    for n in (0, 4):
        r = k.box(b, "Row of plants", 'ROW', 0, gap=24, sx='FILL')
        for name, note, price, kind, bg, pot, g in GOODS[n:n + 4]:
            c = k.box(r, name, 'COL', (10, 10, 18, 10), gap=14, sx='FILL', radius=24, fill="Surface", h_on=True, h_y=-4)
            k.plant(c, kind, 272, 250, hx(bg), pot, g, .8, sx='FILL', radius=16)
            t = k.box(c, "Words", 'ROW', (0, 8, 0, 8), sx='FILL', main='BETWEEN', cross='CENTER')
            q = k.box(t, "Name and note", 'COL', 0, gap=3)
            k.text(q, name, 18, W6, name="Name"), k.text(q, note, 15, W4, "Soft ink", "Note")
            k.text(t, price, 20, W7, name="Price")
            k.doors.append((c, 'DETAIL'))
    return p


def pricing(k):
    p = k.screen("Pricing", 1440, 900, cross='CENTER')
    p.lf.sy = 'HUG'
    _top(k, p, "Care plans")
    b = k.box(p, "Plans section", 'COL', (64, 48, 88, 48), gap=44, sx='FILL', cross='CENTER')
    t = k.box(b, "Heading", 'COL', 0, gap=12, cross='CENTER', sx='FILL')
    k.text(t, "A plan for every thumb", 52, W7, name="Title", align='CENTER', spacing=-4, sx='FILL', line_height=58)
    k.text(t, "Change or stop whenever you like.", 19, W4, "Soft ink", "Intro", align='CENTER')
    r = k.box(b, "Plans", 'ROW', 0, gap=24, sx='FILL', max_w=1120)
    for i, (name, price, note, has) in enumerate((("Sprout", "$0", "For your first plant", ("Watering reminders", "Up to 3 plants", "Care guides")),
                                                  ("Grove", "$6", "For a full windowsill", ("Everything in Sprout", "Unlimited plants", "Ask an expert, any day", "10% off new plants")),
                                                  ("Jungle", "$14", "For offices and collectors", ("Everything in Grove", "Shared with your team", "A home visit each season")))):
        main = i == 1
        ink, soft = ("Surface", "Primary soft") if main else ("Ink", "Soft ink")
        c = k.box(r, name, 'COL', 32, gap=18, sx='FILL', sy='FILL', radius=28, **({'fill': "Primary"} if main else {'fill': "Surface", 'stroke': "Line"}))
        h = k.box(c, "Top", 'ROW', 0, sx='FILL', main='BETWEEN', cross='CENTER')
        k.text(h, name, 24, W7, ink, "Plan")
        if main:
            q = k.box(h, "Badge", 'ROW', (6, 12, 6, 12), radius=99, fill="Accent")
            k.text(q, "Most chosen", 13, W6, name="Label")
        h = k.box(c, "Price", 'ROW', 0, gap=8, cross='END')
        k.text(h, price, 56, W7, ink, "Amount", spacing=-4), k.text(h, "a month", 16, W4, soft, "Per", line_height=34)
        k.text(c, note, 17, W4, soft, "For whom")
        for t in has:
            h = k.box(c, t, 'ROW', 0, gap=10, sx='FILL', cross='CENTER')
            k.icon(h, 'CHECK', "Accent" if main else "Primary", 20, 2.4)
            k.text(h, t, 16, W5, ink, "What", sx='FILL')
        k.space(c)
        k.button(c, "Choose " + name, 'SUN' if main else 'SOFT', 'SIGNIN', sx='FILL')
    return p


def dashboard(k):
    p = k.screen("Dashboard", 1440, 900)
    p.lf.mode = 'ROW'
    s = k.box(p, "Sidebar", 'COL', (28, 18, 24, 18), gap=6, w=240, sx='FIXED', sy='FILL', fill="Surface", role='NAV')
    k.logo(k.box(s, "Logo row", 'ROW', (0, 10, 22, 10)), size=26)
    for i, (icon, t) in enumerate((('HOME', "Overview"), ('BOX', "Orders"), ('LEAF', "Plants"), ('USER', "Customers"), ('CHAT', "Messages"), ('CHART', "Reports"))):
        r = k.box(s, t, 'ROW', (11, 12, 11, 12), gap=12, sx='FILL', cross='CENTER', radius=12, role='BUTTON', **({'fill': "Primary soft"} if i == 0 else {}))
        k.icon(r, icon, "Primary" if i == 0 else "Soft ink", 20)
        k.text(r, t, 16, W6 if i == 0 else W5, "Primary" if i == 0 else "Ink", "Label")
    b = k.box(p, "Main", 'COL', (28, 32, 28, 32), gap=22, sx='FILL', sy='FILL')
    r = k.box(b, "Header", 'ROW', 0, sx='FILL', main='BETWEEN', cross='CENTER')
    k.text(r, "Overview", 32, W7, name="Title", spacing=-3)
    q = k.box(r, "Tools", 'ROW', 0, gap=12, cross='CENTER')
    k.button(q, "This week", 'LINE', pad=(10, 16, 10, 16), size=15), k.button(q, "New order", icon='PLUS', pad=(11, 18, 11, 14), size=15)
    r = k.box(b, "Numbers", 'ROW', 0, gap=18, sx='FILL')
    for t, v, d, up in (("Sales", "$8,420", "12% more than last week", True), ("Orders", "214", "9% more than last week", True),
                        ("Plants sent", "367", "Same as last week", None), ("Returns", "6", "2 fewer than last week", True)):
        c = k.box(r, t, 'COL', 20, gap=8, sx='FILL', radius=20, fill="Surface")
        k.text(c, t, 15, W5, "Soft ink", "What"), k.text(c, v, 32, W7, name="Number", spacing=-3)
        k.text(c, d, 14, W5, "Primary" if up else "Soft ink", "Change")
    r = k.box(b, "Charts", 'ROW', 0, gap=18, h=290, sx='FILL', sy='FIXED')
    c = k.box(r, "Orders per day", 'COL', 22, gap=18, sx='FILL', sy='FILL', radius=20, fill="Surface")
    k.text(c, "Orders per day", 18, W6, name="Chart title")
    g = k.box(c, "Bars", 'ROW', 0, gap=18, sx='FILL', sy='FILL', cross='END')
    for d, v in (("Mon", 24), ("Tue", 31), ("Wed", 22), ("Thu", 38), ("Fri", 47), ("Sat", 35), ("Sun", 17)):
        q = k.box(g, d, 'COL', 0, gap=6, sx='FILL', cross='CENTER')
        k.text(q, str(v), 14, W6, name="Number")
        k.layer('RECT', q, "Bar", h=v * 2.9, w=40, sx='FILL', radius=8, fill="Accent" if v == 47 else "Primary")
        k.text(q, d, 14, W4, "Soft ink", "Day")
    c = k.box(r, "Best sellers", 'COL', 22, gap=12, w=330, sx='FIXED', sy='FILL', radius=20, fill="Surface")
    k.text(c, "Best sellers", 18, W6, name="List title")
    for name, note, price, kind, bg, pot, gr in GOODS[:3]:
        q = k.box(c, name, 'ROW', 0, gap=12, sx='FILL', cross='CENTER')
        k.plant(q, kind, 54, 54, hx(bg), pot, gr, .86, radius=12)
        t = k.box(q, "Words", 'COL', 0, gap=2, sx='FILL')
        k.text(t, name, 16, W6, name="Name"), k.text(t, {'FAN': "82 sold", 'SNAKE': "71 sold", 'COIN': "44 sold"}[kind], 14, W4, "Soft ink", "Sold")
        k.text(q, price, 16, W6, name="Price")
    c = k.box(b, "Latest orders", 'COL', (18, 22, 6, 22), sx='FILL', sy='FILL', radius=20, fill="Surface", clip=True)
    for i, row in enumerate((("Order", "Customer", "Plant", "Total", "Status"), ("#1048", "Noor Haddad", "Monstera", "$44", "Packed"), ("#1047", "Ola Berg", "Coin plant, 2", "$48", "On its way"),
                             ("#1046", "Tomas Lind", "Tall cactus", "$25", "On its way"), ("#1045", "Mei Tanaka", "Boston fern", "$33", "Delivered"),
                             ("#1044", "Ada Osei", "Monstera", "$44", "Delivered"))):
        if i:
            k.rule(c)
        r = k.box(c, row[0], 'ROW', (12, 0, 12, 0), gap=16, sx='FILL', cross='CENTER')
        for j, t in enumerate(row):
            k.text(r, t, 15, W6 if i == 0 or j == 0 else W4, "Soft ink" if i == 0 else "Primary" if t == "Packed" else "Ink", ("Order", "Customer", "Plant", "Total", "Status")[j], sx='FILL')
    return p


# ---------------------------------------------------------------- gallery

SETS = (("Phone", (('WELCOME', "Welcome", welcome), ('SIGNIN', "Sign in", signin), ('HOME', "Home", home), ('DETAIL', "Product", detail), ('CART', "Cart", cart),
                   ('SETTINGS', "Settings", settings))),
        ("Desktop", (('LANDING', "Landing page", landing), ('SHOP', "Shop", shop), ('PRICING', "Pricing", pricing), ('DASHBOARD', "Dashboard", dashboard))),
        ("Tablet", (('MESSAGES', "Messages", messages), ('ARTICLE', "Article", article))),
        ("Watch and social posts", (('WATCH1', "Reminder", watch_task), ('WATCH2', "Progress", watch_ring), ('POST', "Square post", post), ('STORY', "Story", story))))
MAKE = {key: (name, f) for _, rows in SETS for key, name, f in rows}
APP = tuple(r[0] for r in SETS[0][1])


def colors(scene):
    """The styles the screens use. Ones that exist already keep their color, so new screens match the file."""
    for name, c in COLORS:
        if name not in scene.lf.tokens:
            t = scene.lf.tokens.add()
            t.name, t.color = name, hx(c)


def add(scene, keys):
    """Put ready-made screens to the right of everything, and connect their buttons to each other."""
    roots = [r for r in engine.tree(scene).get(None, ())]
    x = max((r.lf.x + r.lf.w for r in roots), default=-80) + 80
    y = min((r.lf.y for r in roots if engine.is_page(r)), default=0)
    out = []
    for key in keys:
        with engine.quiet():
            colors(scene)
            k = Kit(scene, x, y)
            p = MAKE[key][1](k)
            names = {engine.title(r) for r in roots + out}
            base, n = p.lf.label, 2
            while p.lf.label in names:
                p.lf.label, n = f"{base} {n}", n + 1
            p["lf_template"] = key
            for o, to in k.doors:
                o["lf_door"] = to
        engine.refresh(scene, [p])
        out.append(p)
        x += p.lf.w + 80
    connect(scene)
    engine.refresh(scene)
    return out


def connect(scene):
    """Buttons lead to the newest screen of the kind they were made for, once there is one. Links made by hand stay."""
    at = {}
    for r in engine.tree(scene).get(None, ()):
        if r.get("lf_template") and engine.is_page(r):
            at[r["lf_template"]] = r
    with engine.quiet():
        for o in scene.objects:
            to = at.get(o.get("lf_door"))
            if to is not None and engine.is_layer(o) and o.lf.act == 'NONE':
                o.lf.act, o.lf.act_to = 'PAGE', to


_icons = None


def icon(key):
    return _icons[key].icon_id if _icons and key in _icons else 0


class LF_OT_template(Operator):
    """Add this screen beside your artboards. Everything in it can be changed"""
    bl_idname = "uxframe.template"
    bl_label = "Add screen"
    bl_options = {'REGISTER', 'UNDO'}
    key: EnumProperty(items=[(q, v[0], "") for q, v in MAKE.items()] + [('APP', "All phone screens", "")])

    @classmethod
    def description(cls, ctx, p):
        return "Add all six phone screens. Their buttons already lead from one to the next" if p.key == 'APP' else cls.__doc__

    def execute(self, ctx):
        s = ctx.scene if ctx.scene.lf.enabled else next((x for x in bpy.data.scenes if x.lf.enabled), None)
        fresh = s is None
        if fresh:
            s = bpy.data.scenes.new("Design")
            ops.setup_scene(s)
        made = add(s, APP if self.key == 'APP' else (self.key,))
        if ctx.window and (fresh or ctx.scene != s or not view.active(ctx)):
            ops.open_workspace(ctx, s)
            return {'FINISHED'}
        ctx.view_layer.update()
        engine.select(ctx, made[:1])
        if ctx.area and ctx.area.type == 'VIEW_3D':
            ops.fit(ctx.area, made)
        view.redraw()
        return {'FINISHED'}


class LF_OT_templates(Operator):
    """Choose a ready-made screen for a phone, tablet, desktop, watch or social post"""
    bl_idname = "uxframe.templates"
    bl_label = "Ready-made screens"

    def execute(self, ctx):
        bpy.ops.wm.call_panel(name="LF_PT_templates", keep_open=False)
        return {'FINISHED'}


class LF_PT_templates(bpy.types.Panel):
    bl_label = "Ready-made screens"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'INSTANCED'}
    bl_ui_units_x = 34

    def draw(self, ctx):
        l = self.layout

        def shelf(l, title, rows, columns, every=False):
            r = l.row()
            r.label(text=title)
            if every:
                r.operator("uxframe.template", text="Add all six, linked", icon='LINKED').key = 'APP'
            g = l.grid_flow(row_major=True, columns=columns, even_columns=True, even_rows=True, align=False)
            for key, name, _ in rows:
                c = g.column(align=True)
                c.box().template_icon(icon(key), scale=4.6)
                c.operator("uxframe.template", text=name).key = key
        shelf(l, *SETS[0], 6, True)
        r = l.split(factor=.667)
        shelf(r.column(), *SETS[1], 4)
        shelf(r.column(), *SETS[2], 2)
        r = l.split(factor=.667)
        shelf(r.column(), *SETS[3], 4)
        c = r.column()
        c.separator(factor=3)
        c = c.column(align=True)
        c.scale_y = .9
        for t in ("They share color styles, so", "changing one color changes", "every screen."):
            c.label(text=t)


classes = (LF_OT_template, LF_OT_templates, LF_PT_templates)


def register():
    global _icons
    for c in classes:
        bpy.utils.register_class(c)
    if not bpy.app.background:
        _icons = previews.new()
        d = os.path.join(os.path.dirname(__file__), "previews")
        for k in MAKE:
            f = os.path.join(d, f"screen-{k}.png")
            if os.path.isfile(f):
                _icons.load(k, f, 'IMAGE')


def unregister():
    global _icons
    if _icons is not None:
        previews.remove(_icons)
        _icons = None
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
