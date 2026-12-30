"""Turns artboards into a working website: semantic HTML, one stylesheet, links, states and screen sizes.

How layers map to code
- An artboard is a page. Its other screen sizes share the same HTML and become media queries.
- Auto layout is flexbox. Fill, Hug and Fixed are flex, content and fixed sizes. Constraints are offsets.
- A main component is a shared class. Instances use that class, plus a second one for what they change.
- Color styles are CSS variables."""
import html
import math
import os
import re
import bpy
from . import engine, export, grad, morph, motion, parts, proc, path, typeset

n = export.n
CSS_FROM = {
    'opacity': ('opacity',), 'translate': ('move_x', 'move_y', 'x', 'y'), 'scale': ('zoom',), 'rotate': (motion.TURN,),
    'background': ('fill', 'fill2', 'grad_angle', 'grad_a', 'grad_b', 'grad_pts'), 'color': ('fill',), 'fill': ('fill',),
    'width': ('w',), 'height': ('h',), 'border-radius': ('radius', 'r_tl', 'r_tr', 'r_br', 'r_bl'),
    'box-shadow': ('stroke', 'stroke_w', 'shadow', 'shadow_x', 'shadow_y', 'shadow_blur', 'shadow_spread'),
    'filter': ('shadow', 'shadow_x', 'shadow_y', 'shadow_blur'), 'stroke': ('stroke',), 'stroke-width': ('stroke_w',),
    'stroke-dasharray': ('dash', 'dash_gap', 'trim_a', 'trim_b'), 'stroke-dashoffset': ('trim_a', 'trim_b'), 'font-size': ('size',), 'line-height': ('size', 'line_height'),
    'letter-spacing': ('spacing',), 'gap': ('gap',), 'padding': ('pt', 'pr', 'pb', 'pl'), 'visibility': ('visible',)}
PLAIN = {'opacity': "1", 'border-radius': "0px", 'box-shadow': "none", 'letter-spacing': "0em", 'filter': "none",
         'padding': "0", 'gap': "0px", 'background': "transparent"}
GENERIC = {"text", "label", "frame", "rectangle", "ellipse", "title", "icon", "group", "image", "photo"}
INLINE = {'button', 'a', 'span', 'p', 'h1', 'h2', 'h3', 'label'}


def slugify(s, fallback="layer"):
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or fallback
    return "l-" + s if s[0].isdigit() else s


def page_file(scene, page):
    ps = engine.pages(scene)
    if ps and page == ps[0]:
        return "index.html"
    names = {}
    for p in ps[1:]:
        b = slugify(p.lf.slug or engine.title(p), "page")
        b = "page-" + b if b == "index" else b
        while b in names.values():
            b += "-2"
        names[p] = b
    return names.get(page, "index") + ".html"


def rem(px):
    return n(px / 16) + "rem" if px % 1 == 0 else f"{round(px / 16, 4):g}rem"


def unreadable(scene, tree, page, skip=lambda o: False):
    """Text that is hard to read against its background, by the usual web standard (WCAG AA): (layer, contrast, needed)."""
    def lum(c):
        r, g, b = export.geom_linear(c)
        return .2126 * r + .7152 * g + .0722 * b
    for o in engine.walk(tree, page):
        lf = o.lf
        if lf.kind != 'TEXT' or not lf.fill_on or lf.shader or lf.grad_on or not lf.visible or skip(o):
            continue
        behind = []         # shapes next to the text that lie under its middle
        mates = tree.get(engine.parent_of(o), [])
        mx, my = lf.x + lf.w / 2, lf.y + lf.h / 2
        for k in mates[:mates.index(o)] if o in mates else ():
            f = k.lf
            if f.visible and f.kind != 'TEXT' and (f.fill_on or f.image or f.shader) and \
                    f.x <= mx <= f.x + f.w and f.y <= my <= f.y + f.h:
                behind.append(k)
        for up in reversed(engine.chain(o)[:-1] + behind):
            if up.lf.shader or up.lf.image or up.lf.grad_on:
                break
            if up.lf.fill_on and (up.lf.kind == 'FRAME' or up in behind):
                a = lum(engine.color(scene, lf, 'fill'))
                b = lum(engine.color(scene, up.lf, 'fill'))
                ratio = (max(a, b) + .05) / (min(a, b) + .05)
                need = 3 if lf.size >= 24 or (lf.size >= 18.66 and int(lf.weight) >= 700) else 4.5
                if ratio < need:
                    yield o, ratio, need
                break


class Site:
    def __init__(self, scene, engine_id=None, only=None, inline=False):
        self.scene, self.engine_id, self.inline = scene, engine_id, inline
        self.by_nodes = []
        self.tree = {p: k for p, k in engine.drawn(scene).items() if p in (None, engine.SHELF) or not any(proc.on(q.lf) for q in engine.chain(p))}
        self.pages = [only] if only else engine.pages(scene)
        self.files, self.notes = {}, []
        self.base, self.mods, self.states, self.media = [], [], [], {}
        self.cls, self.sig, self.taken, self.first = {}, {}, {'scroll'}, {}
        self.weights, self.faces, self.ids = set(), {}, {}
        self.tokens = {}
        self.script = False
        self.drawings, self.uid = {}, 0
        self.still, self.keyframes = False, {}
        inuse = {n for o in scene.objects if engine.is_layer(o) for n in (o.lf.fill_token, o.lf.stroke_token)}
        for t in scene.lf.tokens:
            if t.lib and t.name not in inuse:       # a library can hold many more than the site needs
                continue
            v = b = "--" + slugify(t.name, "color")
            i = 2
            while v in self.tokens.values():
                v, i = f"{b}-{i}", i + 1
            self.tokens[t.name] = v
        # A layer's versions at other screen sizes: {layer: [(screen size artboard, twin), ...]}
        self.twins = {}
        for p in self.pages:
            for s in engine.sizes(scene, p):
                self.twins.setdefault(p, []).append((s, s))
                self.pair(s, p, s)
        # Frames around something that sticks: cutting off the normal way would stop that.
        self.lets = {p for o in scene.objects if engine.is_layer(o) and o.lf.stick == 'STICKY' for p in engine.chain(o)[:-1]}
        self.piles = {engine.parent_of(o) for o in scene.objects if engine.is_layer(o) and proc.flat(o)}
        self.splits = self.divided()
        self.ranks = {}
        for p in self.pages:
            big = sorted({round(o.lf.size) for o in engine.subtree(p) if o.lf.kind == 'TEXT' and o.lf.size >= 20
                          and int(o.lf.weight) >= 600 and not self.pressable(o)}, reverse=True)
            self.ranks[p] = {s: min(i, 2) for i, s in enumerate(big)}
        self.h1 = set()

    def scrolls(self, o):
        """A frame that scrolls by itself. An artboard scrolls with the browser's window instead."""
        return o is not None and o.lf.kind == 'FRAME' and o.lf.scroll != 'NONE' and proc.flat(o) != 'ALL' and \
            not (engine.parent_of(o) is None and (engine.is_page(o) or o.lf.bp))

    def divided(self):
        """Scrolling frames that need a separate box for what scrolls. Copies and other screen sizes share their markup, so they go together."""
        got = {o for o in self.scene.objects if engine.is_layer(o) and self.scrolls(o) and export.holds(o, self.tree.get(o, ()))}
        more = got
        while more:
            links = [(o, t) for o, ts in self.twins.items() for _, t in ts] + \
                [(o, self.source(o)) for o in self.scene.objects if engine.is_layer(o) and o.lf.kind == 'FRAME' and self.source(o)]
            more = {x for a, b in links if (a in got) != (b in got) for x in (a, b)} - got
            got |= more
        return got

    # ------------------------------------------------------------ meaning

    def clicks(self, o):
        lf = o.lf
        return (lf.act in {'PAGE', 'SCROLL', 'TOGGLE'} and lf.act_to is not None) or (lf.act == 'URL' and bool(lf.act_url))

    def own_tag(self, o):
        """'button', 'a' or None."""
        lf = o.lf
        if lf.role in {'BUTTON', 'LINK'}:
            return 'a' if lf.role == 'LINK' or (self.clicks(o) and lf.act in {'PAGE', 'URL', 'SCROLL'}) else 'button'
        if lf.role != 'AUTO' and lf.role not in {'DIV'}:
            return None
        if self.clicks(o):
            return 'button' if lf.act == 'TOGGLE' else 'a'
        if lf.kind == 'FRAME' and lf.role == 'AUTO' and re.search(r"\b(button|btn|cta)\b", engine.title(o), re.I):
            return 'button'
        return None

    def pressable(self, o):
        """The nearest button or link at or above this layer."""
        c = o
        while c is not None:
            if self.own_tag(c):
                return c
            c = engine.parent_of(c)
        return None

    def form_of(self, o):
        for p in engine.chain(o)[:-1]:
            if self.tag(p) == 'form':
                return p
        return None

    def is_field(self, o):
        lf = o.lf
        if lf.kind != 'TEXT':
            return False
        if lf.role in {'INPUT', 'AREA'}:
            return True
        p = engine.parent_of(o)
        return lf.role == 'AUTO' and p is not None and p.lf.role == 'AUTO' and self.own_tag(p) is None and \
            bool(re.search(r"\b(input|field|search box|text box)\b", engine.title(p), re.I)) and \
            sum(1 for k in self.tree.get(p, ()) if k.lf.kind == 'TEXT') == 1

    def drawing(self, o):
        """Is this frame an icon or illustration, made of nothing but plain shapes? Those become one <svg>."""
        if o in self.drawings:
            return self.drawings[o]
        self.drawings[o] = got = self._drawing(o)
        return got

    def _drawing(self, o):
        lf = o.lf
        if lf.kind != 'FRAME' or lf.mode != 'NONE' or engine.parent_of(o) is None or lf.image or lf.shader or \
                lf.role not in {'AUTO', 'DIV'} or self.clicks(o) or lf.scroll != 'NONE':
            return False
        inner = [k for k in engine.subtree(o, False) if k is not o]
        if not any(k.lf.kind == 'VECTOR' for k in inner) or len(inner) > 400:
            return False
        for k in inner:
            f = k.lf
            if f.kind not in {'VECTOR', 'RECT', 'ELLIPSE'} or engine.parent_of(k) != o or f.image or f.shader or export.pictured(f, True) or \
                    f.shadow_on or f.h_on or f.p_on or f.role != 'AUTO' or f.act != 'NONE' or f.alt or f.extra_css or \
                    f.shut or f.stick != 'NONE' or f.zoom != 100 or f.move_x or f.move_y or self.mover(k) or export.drawn_line(f):
                return False
        fixed = lf.sx != 'FILL' and lf.sy != 'FILL' and lf.cx not in {'STRETCH', 'SCALE'} and lf.cy not in {'STRETCH', 'SCALE'}
        whole = all(k.lf.cx == 'SCALE' and k.lf.cy == 'SCALE' for k in inner)
        look = self.looks(o)
        for _, t in self.twins.get(o, ()):
            fixed = fixed and abs(t.lf.w - lf.w) + abs(t.lf.h - lf.h) < .1
            if self.looks(t) != look:
                return False
        return fixed or whole

    def looks(self, o):
        """What a drawing shows, whatever its size."""
        W, H = o.lf.w, o.lf.h
        out = []
        for k in self.tree.get(o, ()):
            f = k.lf
            out.append((f.kind, f.visible, *(round(v, 2) for v in (f.x / W, f.y / H, f.w / W, f.h / H)), round(k.rotation_euler.z, 3),
                        engine.path_now(f), engine.trim_of(f), f.rule, f.cap, f.join, engine.dash_of(f), f.fill_on, self.paint(f, 'fill'), f.grad_on,
                        grad.svg(f, "g") if f.grad_on else "", f.stroke_on,
                        self.paint(f, 'stroke'), f.stroke_w, f.stroke_at, f.opacity, f.radius))
        return repr(out)

    def tag(self, o):
        lf = o.lf
        up = self.pressable(o)
        if up is o:
            t = self.own_tag(o)
            par = engine.parent_of(o)
            if par is not None and self.pressable(par):
                self.note(f"“{engine.title(o)}” is a button or link inside another one, so only the outer one works.")
                return 'span'
            return t
        if up is not None and (proc.flat(o) or lf.kind != 'VECTOR' and not self.drawing(o)):
            return 'span'
        if (lf.kind == 'VECTOR' or self.drawing(o)) and not proc.flat(o):
            return 'svg'
        if lf.kind == 'TEXT':
            if self.is_field(o):
                return 'textarea' if lf.role == 'AREA' else 'input'
            if lf.role in {'H1', 'H2', 'H3', 'P'}:
                return lf.role.lower()
            page = engine.chain(o)[0]
            r = self.ranks.get(page, {}).get(round(lf.size)) if int(lf.weight) >= 600 else None
            if r is None:
                return 'p'
            if r == 0:
                if page in self.h1:
                    return 'h2'
                self.h1.add(page)
            return ('h1', 'h2', 'h3')[r]
        fixed = {'NAV': 'nav', 'HEADER': 'header', 'MAIN': 'main', 'SECTION': 'section', 'FOOTER': 'footer',
                 'FORM': 'form'}.get(lf.role)
        if fixed:
            return fixed
        if lf.kind == 'FRAME' and lf.role == 'AUTO':
            t = engine.title(o)
            for word, tag in ((r"nav|navigation|tab bar|links", 'nav'), (r"header", 'header'), (r"footer", 'footer'),
                              (r"section", 'section'), (r"form", 'form')):
                if re.search(rf"\b({word})\b", t, re.I):
                    # A card's footer is not the page's footer.
                    return tag if tag in {'nav', 'form', 'section'} or len(engine.chain(o)) == 2 else 'div'
            if any(self.is_field(k) for k in self.tree.get(o, ())):
                return 'label'
        if lf.image and not self.tree.get(o) and not export.dashed(lf) and not proc.flat(o):
            return 'img'
        return 'div'

    def note(self, s):
        if s not in self.notes:
            self.notes.append(s)

    def shaped(self, name):
        """One note for all layers that nodes change."""
        all_ = self.by_nodes
        if name in all_:
            return
        say = lambda: (f"“{all_[0]}” is shaped by nodes, so the website shows a picture of it." if len(all_) == 1 else
                       f"{len(all_)} layers are shaped by nodes, so the website shows pictures of them: {', '.join(all_[:4])}" +
                       (f" and {len(all_) - 4} more." if len(all_) > 4 else "."))
        if all_:
            self.notes.remove(say())
        all_.append(name)
        self.note(say())

    # ------------------------------------------------------------ values

    def paint(self, lf, which):
        tok = lf.fill_token if which == 'fill' else lf.stroke_token if which == 'stroke' else ""
        if tok in self.tokens:
            return f"var({self.tokens[tok]})"
        return export.css(tuple(getattr(lf, which)))

    def image_url(self, im):
        if self.inline:
            return export._data_uri(im)
        uri = export._data_uri(im)
        if not uri:
            self.note(f"The image “{im.name}” is missing on disk.")
            return ""
        import base64
        ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(uri[5:uri.index(";")], ".png")
        f = f"images/{slugify(os.path.splitext(im.name)[0], 'image')}{ext}"
        self.files[f] = base64.b64decode(uri[uri.index(",") + 1:])
        return f

    def shader_url(self, o):
        import base64
        uri = export.bake_one(self.scene, o, self.engine_id)
        if self.inline:
            return uri
        import hashlib
        raw = base64.b64decode(uri[uri.index(",") + 1:])
        ext = "jpg" if uri.startswith("data:image/jpeg") else "png"
        f = f"images/{slugify(engine.title(o))}-{hashlib.sha1(raw).hexdigest()[:6]}.{ext}"
        self.files[f] = raw
        return f

    def keep_flat(self, o, uri):
        """The address of a picture made here: the picture itself for a preview, otherwise a file."""
        import base64
        import hashlib
        if self.inline:
            return uri
        raw = base64.b64decode(uri[uri.index(",") + 1:])
        f = f"images/{slugify(engine.title(o))}-{hashlib.sha1(raw).hexdigest()[:6]}.png"
        self.files[f] = raw
        return f

    def family(self, lf):
        if lf.font_file:
            p = bpy.path.abspath(lf.font_file)
            if os.path.isfile(p):
                name = os.path.splitext(os.path.basename(p))[0].replace("'", "")
                if name not in self.faces:
                    self.note(f"The site includes the font file {os.path.basename(p)}. Check that its license allows that.")
                self.faces[name] = p
                return f"'{name}', var(--font)"
        self.weights.add(lf.weight)
        return None

    # ------------------------------------------------------------ rules for one layer

    def rules(self, o):
        """Everything about how a layer looks and where it sits, as CSS."""
        lf, p = o.lf, engine.parent_of(o)
        r = {}
        kids = [k for k in self.tree.get(o, ()) if k.lf.visible]
        page = p is None and (engine.is_page(o) or lf.bp)
        loose = p is not None and (p.lf.mode == 'NONE' or lf.floating or lf.stick == 'FIXED')
        flows = p is not None and not loose
        row = flows and p.lf.mode == 'ROW'
        auto = lf.kind == 'FRAME' and lf.mode != 'NONE' and bool(kids)
        text = lf.kind == 'TEXT'
        if not lf.visible:
            r['display'] = 'none'
        inside = self.scrolls(p) or p in self.splits        # also where one copy or screen size doesn't scroll
        if lf.stick == 'FIXED' and inside:
            r['position'] = 'absolute'
        elif lf.stick == 'FIXED':
            r['position'] = 'fixed'
            r['z-index'] = '20'
        elif lf.stick == 'STICKY':
            r['position'], r['top'], r['z-index'] = 'sticky', '0', '10'
        elif loose:
            r['position'] = 'absolute'
        elif any(k.lf.floating or lf.mode == 'NONE' for k in kids):
            r['position'] = 'relative'
        if loose and lf.stick == 'STICKY':      # it has to take part in the flow to stick, so margins put it in its place
            r['margin'] = f"{n(lf.y)}px 0 {n(-lf.y - lf.h)}px {n(lf.x)}px"
            if lf.cx == 'STRETCH':
                r['width'] = f"calc(100% - {n(p.lf.w - lf.w)}px)"
        elif loose:
            self.pin(r, lf, p.lf.w, p.lf.h)
        for ax, size, mode in (('x', 'w', lf.sx), ('y', 'h', lf.sy)):
            name = 'width' if ax == 'x' else 'height'
            if page:
                if ax == 'x':
                    r['width'] = '100%'
                else:
                    r['min-height'] = f"max(100vh, {n(lf.h + lf.far_y)}px)" if lf.sy == 'FIXED' and lf.mode == 'NONE' else '100vh'
                continue
            if name in r:
                continue
            main = flows and row == (ax == 'x')
            if flows and mode == 'FILL':
                if main:
                    basis = f"{n(lf.min_w)}px" if p.lf.wrap and lf.min_w and ax == 'x' else '0'
                    r['flex'] = f"1 1 {basis}"
                    if ax == 'x' and not lf.min_w:
                        r['min-width'] = '0'
                elif ax == 'x':
                    r['width'] = '100%'
                else:
                    r['align-self'] = 'stretch'
            elif mode == 'HUG' and (auto or text):
                if loose:
                    r[name] = 'max-content' if ax == 'x' else 'auto'
                elif main:
                    # Text may give way when space runs out; everything else keeps its size.
                    r['flex'] = '0 1 auto' if text and ax == 'x' and not (inside and p.lf.scroll != 'Y') else 'none'
            else:
                r[name] = n(getattr(lf, size)) + "px"
                if main:
                    r['flex'] = 'none'
        if not page:
            if lf.min_w:
                r['min-width'] = n(lf.min_w) + "px"
            if lf.max_w:
                r['max-width'] = n(lf.max_w) + "px"
            elif lf.sx == 'HUG' and flows and not (inside and p.lf.scroll != 'Y') and (lf.wrap or text and not self.pressable(o)):
                r['max-width'] = '100%'
        if auto:
            r['display'] = r.get('display', 'flex')
            r['flex-direction'] = 'row' if lf.mode == 'ROW' else 'column'
            if lf.wrap and lf.mode == 'ROW':
                r['flex-wrap'] = 'wrap'
            if lf.main != 'START':
                r['justify-content'] = {'CENTER': 'center', 'END': 'flex-end', 'BETWEEN': 'space-between'}[lf.main]
            r['align-items'] = {'START': 'flex-start', 'CENTER': 'center', 'END': 'flex-end'}[lf.cross]
            if lf.gap and len(kids) > 1:
                r['gap'] = n(lf.gap) + "px"
            pad = [lf.pt, lf.pr, lf.pb, lf.pl]
            if any(pad):
                if pad[0] == pad[2] and pad[1] == pad[3]:
                    pad = pad[:1] if pad[0] == pad[1] else pad[:2]
                r['padding'] = " ".join(n(v) + "px" if v else "0" for v in pad)
        elif lf.kind == 'FRAME' or (not text):
            r.setdefault('display', 'block')
        if self.scrolls(o) and kids:
            export.scrolling(r, lf)
            r['scroll-behavior'] = 'smooth'
        elif page and lf.scroll != 'NONE':
            if lf.scroll == 'Y':
                r['overflow-x'] = 'clip'
        elif lf.kind == 'FRAME' and lf.clip and kids:
            r['overflow'] = 'clip' if page or o in self.lets else 'hidden'
        if flows and 'position' not in r and p in self.piles:       # pictures of copies would cover what lies above them
            r['position'] = 'relative'
        if o in self.lets and lf.mode == 'NONE' and r.get('display') == 'block' and any(k.lf.stick == 'STICKY' for k in kids):
            r['display'] = 'flow-root'
        if self.scrolls(p) and p.lf.roll_stop and lf.stick == 'NONE':
            r['scroll-snap-align'] = 'start'
        rad = export._radii(lf)
        if lf.kind == 'ELLIPSE':
            r['border-radius'] = '50%'
        elif any(rad) and not text and lf.kind != 'VECTOR':
            r['border-radius'] = n(rad[0]) + "px" if len(set(rad)) == 1 else " ".join(n(v) + "px" for v in rad)
        if proc.flat(o):
            export.flat_rules(r, o)
        elif text:
            self.type_rules(o, r)
        else:
            self.box_rules(o, r)
        if lf.opacity < 100:
            r['opacity'] = n(lf.opacity / 100)
        if abs(o.rotation_euler.z) > 1e-4:
            r['transform'] = f"rotate({n(-math.degrees(o.rotation_euler.z))}deg)"
        if lf.h_on or lf.p_on:
            r['transition'] = f"{'fill' if lf.kind == 'VECTOR' else 'background'} {lf.speed}ms, color {lf.speed}ms, opacity {lf.speed}ms, transform {lf.speed}ms"
        export.shifted(r, lf)
        if not self.still and not page:
            self.animate(o, r)
        if o in self.splits:
            r.update({'>' + k: v for k, v in export.split(r).items()})
        for part in lf.extra_css.split(";"):
            k, _, v = part.partition(":")
            if k.strip() and v.strip() and re.fullmatch(r"[-a-zA-Z]+", k.strip()) and not set("{}<>") & set(v):
                r[k.strip().lower()] = v.strip()
        return r

    # ------------------------------------------------------------ animation

    def mover(self, o):
        """The layer whose keyframes move this one: itself, or the one it is a copy of."""
        while o is not None:
            if o.animation_data and motion.curves(o):
                return o
            o = o.lf.src or (o.lf.component if o.lf.component else None)
        return None

    def animate(self, o, r):
        """Describe a layer's keyframes as CSS. Every setting is run through the normal rules at each keyframe."""
        src = self.mover(o)
        if src is None:
            return
        lf, cs = o.lf, motion.curves(src)
        p = engine.parent_of(o)
        flows = p is not None and p.lf.mode != 'NONE' and not lf.floating
        if flows:
            cs = {k: v for k, v in cs.items() if k not in {'x', 'y'}}
        rest = {k: motion._value(o, k) for k in cs}
        turn = o.rotation_euler.z

        def look(frame):
            """This layer's CSS at a frame."""
            with engine.quiet():
                for k, fs in cs.items():
                    v = fs[0].evaluate(frame) if k == motion.TURN else motion.at_frame(o, k, frame, fs)
                    motion._put(o, k, v)
                self.still = True
                try:
                    c = self.rules(o)
                finally:
                    self.still = False
                dx, dy = (0, 0) if flows else (lf.x - rest.get('x', lf.x), lf.y - rest.get('y', lf.y))
                c['translate'] = f"{n(lf.move_x + dx)}px {n(lf.move_y + dy)}px"
                c['scale'] = n(lf.zoom / 100)
                c['rotate'] = n(-math.degrees(o.rotation_euler.z - turn)) + "deg"
                c['visibility'] = 'visible' if lf.visible else 'hidden'
            return c
        used, out, jumpy = set(), {}, False
        fps = self.scene.render.fps / self.scene.render.fps_base
        zero = self.scene.frame_start
        if src.lf.starts == 'VIEW':
            zero = min(q.co.x for k in self.tree.get(engine.parent_of(src), (src,)) if k.lf.starts == 'VIEW'
                       for fs in motion.curves(k).values() for f in fs for q in f.keyframe_points)
        try:
            for prop, names in CSS_FROM.items():
                fs = [f for k in names for f in cs.get(k, ())]
                at = sorted({q.co.x for f in fs for q in f.keyframe_points})
                if len(at) < 2:
                    continue
                see = lambda f: look(f).get(prop)
                looks = [see(f) for f in at]
                if any(v is not None for v in looks) and None in looks and prop in PLAIN:
                    see = lambda f: look(f).get(prop) or PLAIN[prop]     # normal values aren't written out elsewhere
                    looks = [see(f) for f in at]
                ways = []
                for a, b in zip(at, at[1:]):
                    ways.append(self.way(fs, a, b))
                if None not in looks and "gradient" in "".join(looks):
                    ways, jumpy = [None] * len(ways), True       # CSS can't blend these, so they change in small steps
                if None in ways:
                    fine = [at[0]]
                    for a, b, w in zip(at, at[1:], ways):
                        k = 1 if w else max(1, min(40, round((b - a) / 2)))
                        fine += [a + (b - a) * i / k for i in range(1, k + 1)]
                    if len(fine) > len(at):
                        ways = ["linear"] * (len(fine) - 1)
                        at = fine
                        looks = [see(f) for f in at]
                if len(set(looks)) < 2 or None in looks:
                    continue
                used |= {k for k in names if k in cs}
                out.setdefault((tuple(at), tuple(ways)), {})[prop] = looks
        finally:
            with engine.quiet():
                for k, v in rest.items():
                    motion._put(o, k, v)
        if 'morph' in cs and lf.poses and not export.drawn_line(lf):
            used.add('morph')           # written into the <svg> itself
        if self.scrolls(o) and {'roll_x', 'roll_y'} & set(cs):
            self.note(f"“{engine.title(o)}” scrolls by itself in videos. On the website, visitors scroll it.")
        lost = {k for k in cs if k not in used and k not in {'roll_x', 'roll_y'} and len({q.co.y for f in cs[k] for q in f.keyframe_points}) > 1}
        if lost:
            names = [g[1].lower() for g in motion.GROUPS if set(g[2]) & lost] or ["some settings"]
            self.note(f"“{engine.title(o)}” animates its {' and '.join(names)}, which the website shows without movement.")
        if not out:
            return
        parts_ = []
        for (at, ways), props in out.items():
            one = ways[0] if len(set(ways)) == 1 else None
            span = at[-1] - at[0]
            body = ""
            for i, f in enumerate(at):
                css = "".join(f" {k}: {v[i]};" for k, v in props.items())
                if one is None and i < len(ways):
                    css += f" animation-timing-function: {ways[i]};"
                body += f"  {n((f - at[0]) / span * 100)}% {{{css} }}\n"
            name = self.keyframes.get(body)
            if name is None:
                b = slugify(engine.title(o)) + "-motion"
                name, i = b, 2
                while name in self.keyframes.values():
                    name, i = f"{b}-{i}", i + 1
                self.keyframes[body] = name
            wait = (at[0] - zero) / fps
            parts_.append(f"{name} {n(span / fps)}s {one or 'linear'}" + (f" {n(wait)}s" if abs(wait) > .001 else "") +
                          {'LOOP': " infinite", 'MIRROR': " infinite alternate"}.get(src.lf.repeat, "") + " backwards")
        r['animation'] = ", ".join(parts_)

    def way(self, fs, a, b):
        """The easing between two moments when all curves agree on it, or None."""
        found = None
        for f in fs:
            s = motion.shape(f, a, b)
            if s is None:
                continue
            q = {round(p.co.x, 3): p for p in f.keyframe_points}
            if round(a, 3) not in q or round(b, 3) not in q:
                return None
            if found and max(abs(x - y) for x, y in zip(found[0], s)) > .01:
                return None
            found = found or (s, motion.timing(f, q[round(a, 3)], q[round(b, 3)]))
        return found[1] if found else "linear"

    def pin(self, r, lf, pw, ph):
        """Constraints: which edges the layer holds on to as its parent changes size."""
        for how, a, s, whole, near, far, name, hug in (
                (lf.cx, lf.x, lf.w, pw, 'left', 'right', 'width', lf.sx == 'HUG'),
                (lf.cy, lf.y, lf.h, ph, 'top', 'bottom', 'height', lf.sy == 'HUG')):
            b = whole - a - s
            if how == 'END':
                r[far] = n(b) + "px"
            elif how == 'CENTER':
                off = a - whole / 2
                r[near] = f"calc(50% {'+' if off >= 0 else '-'} {n(abs(off))}px)"
            elif how == 'STRETCH':
                r[near] = n(a) + "px"
                r[name] = f"calc(100% - {n(a + b)}px)"
            elif how == 'SCALE' and whole:
                r[near] = n(a / whole * 100) + "%"
                r[name] = n(s / whole * 100) + "%"
            else:
                r[near] = n(a) + "px"

    def type_rules(self, o, r):
        lf = o.lf
        r['font-size'] = rem(lf.size)
        r['line-height'] = f"{round(typeset.line_height(lf) / lf.size, 4):g}"
        r['font-weight'] = lf.weight
        fam = self.family(lf)
        if fam:
            r['font-family'] = fam
        if lf.spacing:
            r['letter-spacing'] = f"{round(lf.spacing / 100, 4):g}em"
        if lf.align != 'LEFT':
            r['text-align'] = lf.align.lower()
        if self.is_field(o):
            r['color'] = self.typed_ink(o)
            r['--hint'] = self.paint(lf, 'fill')
            return
        r['color'] = self.paint(lf, 'fill') if lf.fill_on else 'transparent'
        ramp = lf.grad_on and lf.fill_on and not lf.shader and export.backdrop(lf, engine.color(self.scene, lf, 'fill'), self.paint(lf, 'fill'))
        if ramp or export.pictured(lf):
            r['background'] = ramp or f"url({self.shader_url(o)}) center / 100% 100%"
            r['-webkit-background-clip'] = r['background-clip'] = 'text'
            r['color'] = 'transparent'
        if self.pressable(o) and lf.sx == 'HUG':
            r['white-space'] = 'nowrap'

    def typed_ink(self, o):
        """Placeholder text is faint on purpose. What people type needs full contrast."""
        for p in reversed(engine.chain(o)[:-1]):
            if p.lf.fill_on and p.lf.kind == 'FRAME':
                c = engine.color(self.scene, p.lf, 'fill')
                if c[3] > .5:
                    dark = .299 * c[0] + .587 * c[1] + .114 * c[2] < .5
                    return "#FFFFFF" if dark else f"var({self.tokens['Ink']})" if 'Ink' in self.tokens else "#16181D"
        return "#16181D"

    def box_rules(self, o, r):
        lf = o.lf
        glass = export._glass(lf)
        if lf.kind == 'VECTOR':
            export.vector_rules(r, lf, export.css(glass[1]) if glass else self.paint(lf, 'fill'), self.paint(lf, 'stroke'), *self.draws(o))
            return
        leaf_image = lf.image and not self.tree.get(o) and not export.dashed(lf)
        if glass:
            r['background'] = export.css(glass[1])
            r['backdrop-filter'] = f"blur({n(glass[0])}px)"
        elif lf.shader:
            r['background'] = f"url({self.shader_url(o)}) center / cover"
        elif leaf_image:
            r['object-fit'] = 'cover'
        elif lf.image:
            r['background'] = f"url({self.image_url(lf.image)}) center / cover"
        elif lf.fill_on and lf.grad_on:
            r['background'] = export.backdrop(lf, engine.color(self.scene, lf, 'fill'), self.paint(lf, 'fill')) or \
                f"url({self.shader_url(o)}) center / 100% 100%"
        elif lf.fill_on:
            r['background'] = self.paint(lf, 'fill')
        shadows = []
        if export.dashed(lf):
            r.setdefault('position', 'relative')
            if lf.stroke_at != 'IN' and r.get('overflow') in {'hidden', 'clip'}:
                self.note(f"“{engine.title(o)}” clips its content, which cuts off dashes outside its edge. Place them inside.")
        elif lf.stroke_on and lf.stroke_w:
            c, w = self.paint(lf, 'stroke'), lf.stroke_w
            if lf.stroke_at == 'IN':
                shadows.append(f"inset 0 0 0 {n(w)}px {c}")
            elif lf.stroke_at == 'OUT':
                shadows.append(f"0 0 0 {n(w)}px {c}")
            else:
                shadows += [f"inset 0 0 0 {n(w / 2)}px {c}", f"0 0 0 {n(w / 2)}px {c}"]
        if lf.shadow_on:
            sp = f" {n(lf.shadow_spread)}px" if lf.shadow_spread else ""
            shadows.append(f"{n(lf.shadow_x)}px {n(lf.shadow_y)}px {n(lf.shadow_blur)}px{sp} {export.css(lf.shadow)}")
        if shadows:
            r['box-shadow'] = ", ".join(shadows)

    def state_rules(self, o, s):
        lf = o.lf
        r = {}
        if not getattr(lf, s + '_on'):
            return r
        if getattr(lf, s + '_fill_on'):
            r[{'TEXT': 'color', 'VECTOR': 'fill'}.get(lf.kind, 'background')] = self.paint(lf, s + '_fill')
        if getattr(lf, s + '_opacity') != lf.opacity:
            r['opacity'] = n(getattr(lf, s + '_opacity') / 100)
        t = []
        if getattr(lf, s + '_y'):
            t.append(f"translateY({n(getattr(lf, s + '_y'))}px)")
        if abs(o.rotation_euler.z) > 1e-4:
            t.append(f"rotate({n(-math.degrees(o.rotation_euler.z))}deg)")
        if getattr(lf, s + '_scale') != 100:
            t.append(f"scale({n(getattr(lf, s + '_scale') / 100)})")
        if t:
            r['transform'] = " ".join(t)
        return r

    def trigger(self, o):
        """Hovering a button changes everything in it, so its layers react to the button."""
        t = self.pressable(o)
        if t:
            return t
        best = o
        for p in engine.chain(o)[:-1]:
            if p.lf.h_on or p.lf.p_on:
                best = p
                break
        return best

    # ------------------------------------------------------------ classes

    def source(self, o):
        """The layer this one is a copy of, or None."""
        got = o.lf.component if o.lf.component and not o.lf.bp else o.lf.src
        if got is None:         # a variant shares the class of the first one and lists only what differs
            if o not in self.first:
                self.first[o] = parts.counterpart(o, self.tree)
            got = self.first[o]
        return got

    def variant_name(self, o):
        """The class for what a variant changes: button-large, button-label-large."""
        comp = parts.main_of(o)
        s = parts.set_of(comp)
        if s is None or self.first.get(o) is None:      # not a layer that differs from the first variant's
            return None
        base = parts.values(parts.variants(s, self.tree)[0])
        diff = [v for k, v in parts.values(comp).items() if base.get(k) != v]
        return f"{self.classes(self.source(o))[0]}-{slugify(' '.join(diff), 'variant')}"

    def pair(self, size, a, b):
        """Note which layer at another screen size (b) stands for which layer of the page (a)."""
        mates = {}
        for k in self.tree.get(b, ()):
            mates[k.lf.src] = k
        if b.lf.component is not None and not b.lf.bp:      # a different variant there: go by names
            mates = {x: y for x, y in parts.match(self.tree, a, b).items() if y in self.tree.get(b, ())}
            if len(mates) < max(len(self.tree.get(a, ())), len(self.tree.get(b, ()))):
                self.note(f"“{engine.title(a)}” uses a variant with other layers at another screen size. "
                          "The website keeps the layers of the main one.")
        for x in self.tree.get(a, ()):
            y = mates.get(x)
            if y is not None:
                self.twins.setdefault(x, []).append((size, y))
                self.pair(size, x, y)

    def name_for(self, o):
        t = slugify(re.sub(r"\.\d+$", "", parts.name(o) if o.lf.is_component else engine.title(o)))
        comp = next((p for p in engine.chain(o)[:-1] if p.lf.is_component), None)
        if comp:
            return f"{slugify(parts.name(comp))}-{t}"
        p = engine.parent_of(o)
        if t in GENERIC and p is not None and engine.parent_of(p) is not None:
            return f"{slugify(engine.title(p))}-{t}"
        return t

    def unique(self, b):
        c, i = b, 2
        while c in self.taken:
            c, i = f"{b}-{i}", i + 1
        self.taken.add(c)
        return c

    def diff(self, base, new):
        # What goes back to normal comes first: "overflow: initial" would also undo an overflow-x before it.
        d = {k: 'initial' for k in base if k not in new and k not in {'transition', '-webkit-background-clip'}}
        d.update({k: v for k, v in new.items() if base.get(k) != v})
        return d

    def classes(self, o):
        """Class list for a layer. Adds its rules to the stylesheet the first time."""
        if o in self.cls:
            return self.cls[o]
        src = self.source(o)
        rules = self.rules(o)
        states = {s: self.state_rules(o, s) for s in 'hp'}
        media = {}
        for size, twin in self.twins.get(o, ()):
            tr = self.rules(twin)
            d = self.diff(rules, tr)
            if twin.lf.shut != o.lf.shut:
                d['@shut'] = twin.lf.shut
            if d:
                media[size.lf.bp_max] = d
        shut = o.lf.shut
        trig = self.trigger(o)
        first = []
        if src is not None:
            first = self.classes(src)
            whole, _ = self.sig[src]
            own = self.diff(whole, rules)
            if src.lf.shut == shut:
                shut = False
            old = {s: self.state_rules(src, s) for s in 'hp'}
            states = {s: self.diff(old[s], v) for s, v in states.items()}
            out = self.mods
        else:
            own, out = rules, self.base
        self.sig[o] = (rules, None)
        if not own and not media and not any(states.values()) and not shut:
            self.cls[o] = first
            return first
        tkey = None
        if any(states.values()) and trig is not o:
            tkey = self.classes(trig)[-1]
        body = repr((own, media, states, shut, tkey))
        b = (self.variant_name(o) or first[-1]) if first else self.name_for(o)
        for c, (bb, kind) in list(self.sig.items()):
            if isinstance(c, str) and bb == body and kind == b:
                self.cls[o] = first + [c]
                return self.cls[o]
        c = self.unique(b)
        self.sig[c] = (body, b)
        out.append((f".{c}", own))
        if shut:
            out.append((f".{c}:not(.open)", {'display': 'none'}))
        for mx, d in media.items():
            d = dict(d)
            closed = d.pop('@shut', None)
            block = self.media.setdefault(mx, [])
            if d:
                block.append((f".{c}", d))
            if closed is not None:
                block.append((f".{c}:not(.open)", {'display': 'none' if closed else rules.get('display', 'block')}))
        for s, pseudo in (('h', 'hover'), ('p', 'active')):
            if states[s]:
                sel = f".{c}:{pseudo}" if tkey is None else f".{tkey}:{pseudo} .{c}"
                self.states.append((s, sel, states[s]))
        self.cls[o] = first + [c]
        return self.cls[o]

    # ------------------------------------------------------------ markup

    def anchor(self, o):
        """A stable id for a layer that something links to."""
        o = self.home(o)
        if o not in self.ids:
            b = slugify(engine.title(o))
            i, k = 2, b
            while k in self.ids.values():
                k, i = f"{b}-{i}", i + 1
            self.ids[o] = k
        return self.ids[o]

    def home(self, o):
        """Links made inside another screen size point at the layer's twin on the page itself."""
        root = engine.chain(o)[0]
        while root.lf.bp and o.lf.src:
            o = o.lf.src
            root = engine.chain(o)[0]
        return root.lf.component if root.lf.bp and o == root else o

    def link(self, o):
        """Attributes for a clickable layer."""
        lf = o.lf
        to = lf.act_to
        if lf.act == 'PAGE' and to and engine.is_page(to):
            return {'href': page_file(self.scene, to)} if to in self.pages or not self.inline else {'href': '#'}
        if lf.act == 'URL' and lf.act_url:
            u = lf.act_url.strip()
            if re.match(r"\s*(javascript|data|vbscript):", u, re.I):
                self.note(f"“{engine.title(o)}” has an address that browsers block, so it was left out.")
                return {'href': '#'}
            if re.match(r"[\w.-]+\.[a-z]{2,}(/|$)", u, re.I) and "://" not in u:
                u = "https://" + u
            a = {'href': u}
            if u.startswith("http"):
                a.update(target='_blank', rel='noopener')
            return a
        if lf.act == 'SCROLL' and to:
            t = self.home(to)
            pg = engine.chain(t)[0]
            here = engine.chain(self.home(o))[0]
            f = "" if pg == here or self.inline or not engine.is_page(pg) else page_file(self.scene, pg)
            return {'href': f"{f}#{self.anchor(to)}"}
        if lf.act == 'TOGGLE' and to:
            self.script = True
            return {'aria-controls': self.anchor(to), 'aria-expanded': 'true' if not to.lf.shut else 'false',
                    'data-toggle': self.anchor(to)}
        return {}

    def words(self, o):
        """Text, with line breaks. A different text at another screen size is shown only there."""
        def esc(s, lf=None):
            if lf is None or not lf.tints or lf.grad_on or lf.shader:
                return html.escape(s, False).replace("\n", "<br>")
            return "".join(esc(w) if c is None else f'<span style="color: {export.css(c)}">{esc(w)}</span>'
                           for w, c in typeset.pieces(lf, 0, s))
        t = o.lf.text
        for size, twin in self.twins.get(o, ()):
            if twin.lf.text != t:
                mx = size.lf.bp_max
                self.swaps.add(mx)
                return f'<span class="above-{mx}">{esc(t, o.lf)}</span><span class="upto-{mx}">{esc(twin.lf.text, twin.lf)}</span>'
        return esc(t, o.lf)

    def shown_anywhere(self, o):
        return o.lf.visible or any(t.lf.visible for _, t in self.twins.get(o, ()))

    def element(self, o, out, depth, inside=None):
        if not self.shown_anywhere(o):
            return
        lf = o.lf
        tag = self.tag(o)
        a = {'class': " ".join(self.classes(o))}
        if o in self.wanted:
            a['id'] = self.anchor(o)
        name = engine.title(o)
        kids = self.tree.get(o, ())
        if tag == 'a':
            a.update(self.link(o) or {'href': '#'})
            if a['href'] == '#':
                self.note(f"The link “{name}” has nowhere to go yet.")
        elif tag == 'button':
            a.update(self.link(o))
            sends = self.form_of(o) is not None and lf.act == 'NONE'
            a['type'] = 'submit' if sends else 'button'
        elif tag == 'form':
            a.update(self.form_attrs(o))
        elif tag in {'input', 'textarea'}:
            a.update(type=lf.field) if tag == 'input' else a.update(rows='4')
            a['name'] = slugify(lf.alt or engine.title(engine.parent_of(o) or o), "field")
            a['placeholder'] = lf.text.replace("\n", " ")
            a['aria-label'] = lf.alt or lf.text.replace("\n", " ")
            auto = {'email': 'email', 'password': 'current-password', 'tel': 'tel'}.get(lf.field)
            if auto and tag == 'input':
                a['autocomplete'] = auto
            if lf.required:
                a['required'] = None
        elif tag == 'img':
            a.update(src=self.image_url(lf.image), alt=lf.alt)
            if not lf.alt:
                self.note(f"The image “{name}” has no description for screen readers.")
        elif lf.alt and lf.kind != 'TEXT':
            a.update({'role': 'img', 'aria-label': lf.alt} if not kids or tag == 'svg' else {'aria-label': lf.alt})
        elif tag == 'svg':
            a['aria-hidden'] = 'true'
        if tag in {'a', 'button'}:
            says = " ".join(k.lf.text for k in engine.subtree(o) if k.lf.kind == 'TEXT').strip()
            if lf.alt:
                a['aria-label'] = lf.alt
            elif not says:
                a['aria-label'] = name
        mv = self.mover(o)
        if mv is not None and mv.lf.starts == 'VIEW' and 'animation' in self.sig[o][0]:
            a['data-view'] = None
            self.script = True
        roll = {}
        if any(self.scrolls(q) for q in (o, *(t for _, t in self.twins.get(o, ())))) and kids:
            if tag not in {'a', 'button', 'span', 'label'}:       # the arrow keys work once it has the focus
                roll['tabindex'] = '0'
                if tag == 'div' or o in self.splits:
                    roll.update({'role': 'group', 'aria-label': lf.alt or name})
            if any(q.lf.scroll in {'X', 'BOTH'} for q in (o, *(t for _, t in self.twins.get(o, ())))):
                roll['data-drag'] = None
                self.script = True
            if o not in self.splits:
                a.update(roll)
        attrs = "".join(f' {k}' if v is None else f' {k}="{html.escape(str(v), True)}"' for k, v in a.items())
        pad = "  " * depth
        if proc.flat(o) and tag not in {'input', 'textarea'}:
            got = export.flat(self.scene, o, self.engine_id)
            deco = lf.kind != 'TEXT' and proc.flat(o) == 'OWN' or 'aria-label' in a
            out.append(f"{pad}<{tag}{attrs}>" + (export.flat_img(o, got, self.keep_flat(o, got[0]), "" if deco else None) if got else ""))
            self.shaped(name)
            if proc.on(lf) and any(q.lf.act != 'NONE' or q.lf.role in {'BUTTON', 'LINK'} for q in engine.subtree(o)[1:]):
                self.note(f"Links and buttons in “{name}” don't work on the website, because its copies are one picture.")
            for k in kids:
                self.element(k, out, depth + 1)
            out.append(f"{pad}</{tag}>")
        elif lf.kind == 'VECTOR':
            box = f' viewBox="0 0 {n(lf.w)} {n(lf.h)}" preserveAspectRatio="none">'
            body = self.vector(o)
            out.append(f"{pad}<svg{attrs}{box}{body}</svg>" if tag == 'svg' else
                       f'{pad}<{tag}{attrs}><svg width="100%" height="100%" aria-hidden="true"{box}{body}</svg></{tag}>')
        elif tag == 'svg':
            out.append(f'{pad}<svg{attrs} viewBox="0 0 {n(lf.w)} {n(lf.h)}" preserveAspectRatio="none">')
            out.extend(f"{pad}  {q}" for q in self.shapes(o))
            out.append(f"{pad}</svg>")
        elif tag in {'img', 'input'}:
            out.append(f"{pad}<{tag}{attrs}>")
        elif tag == 'textarea':
            out.append(f"{pad}<textarea{attrs}></textarea>")
        elif lf.kind == 'TEXT':
            out.append(f"{pad}<{tag}{attrs}>{self.words(o)}</{tag}>")
        elif not kids and not export.dashed(lf):
            out.append(f"{pad}<{tag}{attrs}></{tag}>")
        else:
            out.append(f"{pad}<{tag}{attrs}>")
            if export.dashed(lf):
                out.append(f"{pad}  {export.dash_box(lf, self.paint(lf, 'stroke'))}")
            if o in self.splits:
                more = "".join(f' {k}' if v is None else f' {k}="{html.escape(str(v), True)}"' for k, v in roll.items())
                box = 'span' if tag in {'a', 'button', 'span', 'label', 'p'} else 'div'
                out.append(f'{pad}  <{box} class="scroll"{more}>')
                for k in kids:
                    if k.lf.stick != 'FIXED':
                        self.element(k, out, depth + 2)
                out.append(f"{pad}  </{box}>")
                kids = [k for k in kids if k.lf.stick == 'FIXED']
            for k in kids:
                self.element(k, out, depth + 1)
            out.append(f"{pad}</{tag}>")

    def ident(self, p):
        self.uid += 1
        return f"{p}{self.uid}"

    def gives(self, o):
        """Can this layer be a different size in the browser than it is here?"""
        lf = o.lf
        return 'FILL' in (lf.sx, lf.sy) or bool({'STRETCH', 'SCALE'} & {lf.cx, lf.cy}) or \
            any(abs(t.lf.w - lf.w) + abs(t.lf.h - lf.h) > .1 for _, t in self.twins.get(o, ()))

    def vector(self, o):
        """What goes inside a vector layer's <svg>. Colors and line style come from its class."""
        lf = o.lf
        name = engine.title(o)
        if any(t.lf.path != lf.path for _, t in self.twins.get(o, ())):
            self.note(f"“{name}” has another outline at another screen size. The website uses the main one everywhere.")
        glass = export._glass(lf)
        pic = "" if glass else self.shader_url(o) if export.pictured(lf) else self.image_url(lf.image) if lf.image else ""
        paint, extra = "", []
        if lf.fill_on and lf.grad_on and not pic and not glass:
            g = self.ident("grad")
            extra = [grad.svg(lf, g, engine.color(self.scene, lf, 'fill'), self.paint(lf, 'fill'))]
            paint = f'fill="url(#{g})"'
            if lf.h_fill_on and lf.h_on or lf.p_fill_on and lf.p_on:
                self.note(f"“{name}” has a gradient, so its fill can't change on hover or press.")
        a, b = export.vector(lf, self.ident, paint, "", pic, self.gives(o), rule=False, drawing=self.draws(o)[0],
                             ink=f'style="fill:{self.paint(lf, "stroke")};stroke:none"' if lf.stroke_on else "")
        a = extra + a
        turns = self.morphs(o)
        if turns:
            d = f'd="{export.outline(lf)[0]}"'
            a, b = ([re.sub(rf"(<path {re.escape(d)}[^>]*)/>", lambda m: m.group(1) + ">" + turns + "</path>", q) for q in x] for x in (a, b))
        return (f"<defs>{''.join(a)}</defs>" if a else "") + "".join(b)

    def draws(self, o):
        """(is the layer's line being drawn by an animation?, does its start move too?)"""
        src = self.mover(o)
        cs = motion.curves(src) if src else {}
        on = o.lf.stroke_on and ('trim_a' in cs or 'trim_b' in cs) and not engine.dash_of(o.lf)
        return bool(on), 'trim_a' in cs

    def morphs(self, o):
        """Elements that turn the outline of a path into another over time, or ''. CSS can't do this in every browser."""
        src, lf = self.mover(o), o.lf
        fs = motion.curves(src).get('morph') if src and lf.poses else None
        if not fs or export.drawn_line(lf):
            return ""
        f, shapes = fs[0], engine.shapes_of(lf)
        at = sorted({q.co.x for q in f.keyframe_points})
        fps = self.scene.render.fps / self.scene.render.fps_base
        if len(at) < 2:
            return ""
        when = []
        for a, b in zip(at, at[1:]):
            k = max(1, round((b - a) / fps * 20)) if abs(f.evaluate(a) - f.evaluate((a + b) / 2)) + abs(f.evaluate(b) - f.evaluate(a)) > 1e-4 else 1
            when += [a + (b - a) * i / k for i in range(k)]
        when.append(at[-1])
        last = len(shapes) - 1

        def see(t):
            i = min(max(0, math.floor(t)), last - 1)
            return morph.mix(shapes[i], shapes[i + 1], t - i)
        ps = [see(f.evaluate(x)) for x in when]
        if last > 1:            # different pairs of shapes have different points, so all get the same number
            most = max(len(p) for p in ps)
            ps = [[morph.steady(c) for c in p] + [morph.steady([p[0][0], [path.pt(lf.w / 2, lf.h / 2)] * 2])] * (most - len(p)) for p in ps]
        vals = [morph.even(p) for p in ps]
        times = [n((x - at[0]) / (at[-1] - at[0]) * 1000) for x in when]
        if src.lf.repeat == 'MIRROR':
            vals, when = vals + vals[-2::-1], when + [2 * at[-1] - x for x in when[-2::-1]]
            times = [n((x - at[0]) / (when[-1] - at[0]) * 1000) for x in when]
        times = ";".join(f"{float(t) / 1000:g}" for t in times)
        view = src.lf.starts == 'VIEW'
        zero = self.scene.frame_start
        if view:
            zero = min(q.co.x for k in self.tree.get(engine.parent_of(src), (src,)) if k.lf.starts == 'VIEW'
                       for c in motion.curves(k).values() for g in c for q in g.keyframe_points)
        wait = (at[0] - zero) / fps
        self.script = True
        hold = f'<set attributeName="d" to="{vals[0]}" begin="0s"/>' if view or wait > 0 else ""
        return hold + f'<animate attributeName="d" dur="{n((when[-1] - at[0]) / fps)}s" ' + (
            f'begin="indefinite" data-wait="{n(wait)}"' if view else f'begin="{n(wait)}s"') + \
            (' fill="freeze"' if src.lf.repeat == 'ONCE' else ' repeatCount="indefinite"') + f' values="{";".join(vals)}" keyTimes="{times}"/>'

    def shapes(self, o):
        """A drawing's layers as SVG elements. What they all share moves up to a group."""
        defs, rows = [], []
        steady = self.gives(o)
        for k in self.tree.get(o, ()):
            lf = k.lf
            if not lf.visible:
                continue
            a = {'fill': self.paint(lf, 'fill') if lf.fill_on else 'none'}
            if lf.fill_on and lf.grad_on:
                g = self.ident("grad")
                defs.append(grad.svg(lf, g, engine.color(self.scene, lf, 'fill'), self.paint(lf, 'fill')))
                a['fill'] = f"url(#{g})"
            t = f"translate({n(lf.x)} {n(lf.y)})" if lf.x or lf.y else ""
            if abs(k.rotation_euler.z) > 1e-4:
                t += f" rotate({n(-math.degrees(k.rotation_euler.z))} {n(lf.w / 2)} {n(lf.h / 2)})"
            if t:
                a['transform'] = t.strip()
            if lf.opacity < 100:
                a['opacity'] = n(lf.opacity / 100)
            line = lf.stroke_on and lf.stroke_w
            if lf.kind == 'VECTOR':
                closed = export.outline(lf)[1]
                if line:
                    a.update(stroke=self.paint(lf, 'stroke'), **export.line_attrs(lf, closed))
                d, body = export.vector(lf, self.ident, keep_width=steady)
                defs += d
            else:
                off = {'IN': -.5, 'MID': 0, 'OUT': .5}[lf.stroke_at] * lf.stroke_w
                keep = ' vector-effect="non-scaling-stroke"' if steady and line else ""
                if line:
                    a.update(stroke=self.paint(lf, 'stroke'), **{'stroke-width': n(lf.stroke_w)}, **export.dash_attrs(lf))
                body = [export._path(lf) + keep + "/>"] if not line or not off else \
                    [export._path(lf) + ' stroke="none"/>', export._path(lf, off) + f' fill="none"{keep}/>']
            rows.append((a, body))
        own = {'transform', 'opacity'}
        same = {key: v for key, v in rows[0][0].items() if key not in own and all(a.get(key) == v for a, _ in rows)} \
            if len(rows) > 1 else {}

        def attrs(a):
            # Color styles are CSS variables, which only work inside a style.
            css = ";".join(f"{x}:{v}" for x, v in a.items() if v.startswith("var("))
            return "".join(f' {x}="{v}"' for x, v in a.items() if not v.startswith("var(")) + (f' style="{css}"' if css else "")
        out = [f"<defs>{''.join(defs)}</defs>"] if defs else []
        pad = ""
        if same:
            out.append(f"<g{attrs(same)}>")
            pad = "  "
        for a, body in rows:
            x = attrs({key: v for key, v in a.items() if key not in same})
            if len(body) == 1:
                i = body[0].index(" ")
                out.append(f"{pad}{body[0][:i]}{x}{body[0][i:]}")
            else:
                out.append(f"{pad}<g{x}>{''.join(body)}</g>")
        if same:
            out.append("</g>")
        return out

    def form_attrs(self, o):
        """Where a form goes: its own address, or the page its button links to."""
        lf = o.lf
        if lf.act == 'URL' and lf.act_url:
            return {'action': lf.act_url, 'method': 'post'}
        self.script = True
        if lf.act == 'PAGE' and lf.act_to:
            return {'data-next': page_file(self.scene, lf.act_to)}
        self.note(f"The form “{engine.title(o)}” doesn't send anywhere yet. Give it a page or an address.")
        return {'data-next': ''}

    # ------------------------------------------------------------ files

    def check(self):
        for p in self.pages:
            for o, ratio, need in unreadable(self.scene, self.tree, p, self.is_field):
                self.note(f"“{o.lf.text[:24]}” is hard to read here: contrast {ratio:.1f}, needs {need}.")

    def build(self):
        self.swaps = set()
        self.wanted = {self.home(o.lf.act_to) for o in self.scene.objects
                       if o.lf.kind != 'NONE' and o.lf.act in {'SCROLL', 'TOGGLE'} and o.lf.act_to}
        bodies = {}
        for p in self.pages:
            out = []
            self.root(p, out)
            bodies[p] = "\n".join(out)
        self.check()
        self.bodies = "\n".join(bodies.values())
        sheet = self.stylesheet()
        for p in self.pages:
            f = "index.html" if self.inline else page_file(self.scene, p)
            self.files[f] = self.document(p, bodies[p], sheet).encode()
        if not self.inline:
            self.files["styles.css"] = sheet.encode()
            if self.script:
                self.files["script.js"] = SCRIPT.encode()
        return self

    def root(self, p, out):
        kids = self.tree.get(p, ())
        tags = {self.tag(k) for k in kids}
        self.h1.discard(p)
        a = f' class="{" ".join(self.classes(p))}"' + (f' id="{self.anchor(p)}"' if p in self.wanted else "")
        # Without header, nav or footer, the whole page is the main content.
        outer = 'div' if tags & {'header', 'footer', 'nav', 'main'} else 'main'
        out.append(f"<{outer}{a}>")
        for k in kids:
            self.element(k, out, 1)
        out.append(f"</{outer}>")

    def document(self, p, body, sheet):
        site = self.scene.lf.site_name
        t = p.lf.page_title or (engine.title(p) if len(self.pages) == 1 else f"{engine.title(p)} | {site}")
        desc = f'\n<meta name="description" content="{html.escape(p.lf.page_desc, True)}">' if p.lf.page_desc else ""
        fill = f'\n<meta name="theme-color" content="{export.css(tuple(engine.color(self.scene, p.lf, "fill"))[:3] + (1,))}">'
        css = f"<style>\n{sheet}</style>" if self.inline else '<link rel="stylesheet" href="styles.css">'
        js = "" if not self.script else f"\n<script>\n{SCRIPT}</script>" if self.inline else '\n<script src="script.js"></script>'
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(t)}</title>{desc}{fill}
{css}
</head>
<body>
{body}{js}
</body>
</html>
"""

    def stylesheet(self):
        out = []

        def rule(sel, r, pad=""):
            inner = {k[1:]: v for k, v in r.items() if k[0] == '>'}
            for s, q in ((sel, {k: v for k, v in r.items() if k[0] != '>'}), (sel + " > .scroll", inner)):
                if q:
                    out.append(f"{pad}{s} {{\n" + "".join(f"{pad}  {k}: {v};\n" for k, v in q.items()) + f"{pad}}}\n")
                    if q.get('scrollbar-width') == 'none':       # Safari before 18.2
                        out.append(f"{pad}{s}::-webkit-scrollbar {{ display: none; }}\n")
        for w in sorted(self.weights):
            src = os.path.join(typeset.FONTS, f"Inter-{w}.woff2")
            with open(src, "rb") as f:
                raw = f.read()
            url = f"fonts/Inter-{w}.woff2"
            if self.inline:
                import base64
                url = "data:font/woff2;base64," + base64.b64encode(raw).decode()
            else:
                self.files[url] = raw
            out.append(f"@font-face {{\n  font-family: Inter;\n  font-weight: {w};\n  font-display: swap;\n"
                       f"  src: url({url}) format(\"woff2\");\n}}\n")
        if self.weights and not self.inline:
            with open(os.path.join(typeset.FONTS, "OFL.txt"), "rb") as f:
                self.files["fonts/OFL.txt"] = f.read()
        for name, p in self.faces.items():
            f = f"fonts/{slugify(name, 'font')}{os.path.splitext(p)[1].lower()}"
            with open(p, "rb") as g:
                raw = g.read()
            if self.inline:
                import base64
                f = "data:font/" + (os.path.splitext(p)[1][1:].lower() or "ttf") + ";base64," + base64.b64encode(raw).decode()
            else:
                self.files[f] = raw
            out.append(f"@font-face {{\n  font-family: '{name}';\n  font-display: swap;\n  src: url({f});\n}}\n")
        v = {name: export.css(tuple(self.scene.lf.tokens[t].color)) for t, name in self.tokens.items()}
        v["--font"] = "Inter, system-ui, -apple-system, 'Segoe UI', sans-serif"
        rule(":root", v)
        out.append(RESET)
        for part in (self.base, self.mods):
            for sel, r in part:
                rule(sel, r)
        for body, name in self.keyframes.items():
            out.append(f"@keyframes {name} {{\n{body}}}\n")
        if "data-view" in self.bodies:
            out.append("[data-view]:not(.seen) { animation-play-state: paused; }\n"
                       "@media (scripting: none) {\n  [data-view] { animation-play-state: running !important; }\n}\n")
        if 'data-drag' in self.bodies:
            out.append("[data-drag].dragging { cursor: grabbing; user-select: none; scroll-snap-type: none; }\n[data-drag] img { -webkit-user-drag: none; }\n")
        hov = [(s, r) for k, s, r in self.states if k == 'h']
        if hov:
            out.append("@media (hover: hover) {\n")
            for s, r in hov:
                rule(s, r, "  ")
            out.append("}\n")
        for k, s, r in self.states:
            if k == 'p':
                rule(s, r)
        for mx in sorted(self.media.keys() | self.swaps, reverse=True):
            out.append(f"@media (max-width: {mx}px) {{\n")
            for sel, r in self.media.get(mx, ()):
                rule(sel, r, "  ")
            if mx in self.swaps:
                out.append(f"  .above-{mx} {{ display: none; }}\n")
            out.append("}\n")
        for mx in sorted(self.swaps):
            out.append(f"@media (min-width: {mx + 1}px) {{\n  .upto-{mx} {{ display: none; }}\n}}\n")
        out.append("@media (prefers-reduced-motion: reduce) {\n  * { animation: none !important; transition: none !important; scroll-behavior: auto "
                   "!important; }\n}\n")
        return "\n".join(s.rstrip("\n") if s.endswith("{\n") else s for s in out).replace("}\n\n}\n", "}\n}\n")


RESET = """*, *::before, *::after { box-sizing: border-box; }
html { scroll-behavior: smooth; -webkit-text-size-adjust: 100%; }
body { margin: 0; font-family: var(--font); -webkit-font-smoothing: antialiased; }
h1, h2, h3, p, form { margin: 0; }
h1, h2, h3, p, span, a { overflow-wrap: break-word; }
a { color: inherit; text-decoration: none; }
svg { display: block; overflow: visible; }
button { margin: 0; border: 0; padding: 0; background: none; color: inherit; font: inherit; text-align: inherit; cursor: pointer; }
input, textarea { margin: 0; border: 0; padding: 0; min-width: 0; background: none; font-family: inherit; }
input:focus, textarea:focus { outline: none; }
input::placeholder, textarea::placeholder { color: var(--hint); opacity: 1; }
label { cursor: text; }
a:focus-visible, button:focus-visible, label:focus-within, [tabindex]:focus-visible { outline: 2px solid currentColor; outline-offset: 3px; }
"""

SCRIPT = """// Opens and closes menus, dialogs and answers.
const toggles = document.querySelectorAll('[data-toggle]');
function setOpen(id, open) {
  document.getElementById(id)?.classList.toggle('open', open);
  toggles.forEach(b => { if (b.dataset.toggle === id) b.setAttribute('aria-expanded', open); });
}
toggles.forEach(b => {
  const t = document.getElementById(b.dataset.toggle);
  if (!t) return;
  b.setAttribute('aria-expanded', getComputedStyle(t).display !== 'none');
  b.addEventListener('click', () => setOpen(t.id, !t.classList.contains('open')));
  t.addEventListener('click', e => { if (e.target.closest('a')) setOpen(t.id, false); });
});
// Shapes that turn into others stay still for people who asked for less motion.
if (matchMedia('(prefers-reduced-motion: reduce)').matches) document.querySelectorAll('svg animate, svg set').forEach(e => e.remove());
// Animations that wait until they are scrolled to.
const watch = new IntersectionObserver(all => all.forEach(e => {
  if (!e.isIntersecting) return;
  e.target.classList.add('seen');
  e.target.querySelectorAll('animate').forEach(a => a.beginElementAt(+a.dataset.wait || 0));
  watch.unobserve(e.target);
}), { threshold: .15 });
document.querySelectorAll('[data-view]').forEach(e => watch.observe(e));
// Rows that scroll sideways can also be dragged with the mouse. Touch and trackpads already do this by themselves.
document.querySelectorAll('[data-drag]').forEach(s => {
  let from = null, moved = false;
  s.addEventListener('pointerdown', e => {
    if (e.pointerType !== 'mouse' || e.button || e.target.closest('input, textarea, select')) return;
    from = [e.clientX, s.scrollLeft];
    moved = false;
  });
  addEventListener('pointermove', e => {
    if (!from || (!moved && Math.abs(e.clientX - from[0]) < 5)) return;
    moved = true;
    s.classList.add('dragging');
    s.scrollTo({ left: from[1] + from[0] - e.clientX, behavior: 'instant' });
  });
  const drop = () => {
    if (!from) return;
    from = null;
    if (!moved) return;
    const css = getComputedStyle(s), edge = s.getBoundingClientRect().left + (parseFloat(css.scrollPaddingLeft) || 0);
    const gaps = [...s.children].filter(k => getComputedStyle(k).scrollSnapAlign !== 'none').map(k => k.getBoundingClientRect().left - edge);
    if (gaps.length) s.scrollBy({ left: gaps.reduce((a, b) => Math.abs(b) < Math.abs(a) ? b : a), behavior: 'smooth' });
    setTimeout(() => s.classList.remove('dragging'), gaps.length ? 450 : 0);
  };
  addEventListener('pointerup', drop);
  addEventListener('pointercancel', drop);
  s.addEventListener('click', e => { if (moved) { e.preventDefault(); e.stopPropagation(); moved = false; } }, true);
  s.addEventListener('dragstart', e => e.preventDefault());
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') toggles.forEach(b => setOpen(b.dataset.toggle, false));
});
// Forms move on to their next page once every field is valid. Connect your own server here.
document.querySelectorAll('form[data-next]').forEach(f => f.addEventListener('submit', e => {
  e.preventDefault();
  if (f.dataset.next) location.href = f.dataset.next;
}));
"""


_guess = [None, None, {}]


def guess(scene, o):
    """The tag a layer will get, for the panel. Remembered until something changes, since panels redraw constantly."""
    if _guess[0] != (engine.version, scene.name):
        site = Site(scene)
        _guess[:] = [(engine.version, scene.name), site, {}]
    site, known = _guess[1:]
    o = site.home(o)
    page = engine.chain(o)[0]
    if page not in known:
        site.h1.discard(page)
        known[page] = {k: site.tag(k) for k in engine.walk(site.tree, page)}
    return known[page].get(o, "div")


def build(scene, engine_id=None, only=None, inline=False):
    with motion.resting(scene):         # the code describes how things look once they have settled
        return Site(scene, engine_id, only, inline).build()
