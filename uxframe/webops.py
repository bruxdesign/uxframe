"""Screen sizes, the live browser preview, code view and website export."""
import http.server
import json
import os
import threading
import webbrowser
import bpy
from bpy.props import EnumProperty, IntProperty, StringProperty
from bpy.types import Operator
from . import engine, export, ops, view, web

SIZES = {'PHONE': ("Phone", 390, 767), 'TABLET': ("Tablet", 834, 1100), 'WIDE': ("Laptop", 1180, 1280)}


def page_of(ctx):
    """The page being worked on: the selected layer's, or the first."""
    a = ctx.view_layer.objects.active
    if engine.is_layer(a) and a.select_get():
        r = engine.chain(a)[0]
        if r.lf.bp and r.lf.component:
            return r.lf.component
        if engine.is_page(r):
            return r
    p = engine.pages(ctx.scene)
    return p[0] if p else None


# ---------------------------------------------------------------- screen sizes

def adapt(scene, root, width):
    """First pass at a narrower layout. Every change is an ordinary edit on the new screen size."""
    def put(o, **k):
        with engine.quiet():
            for name, v in k.items():
                if getattr(o.lf, name) != v:
                    setattr(o.lf, name, v)
                    engine._override(o, name)
    small = width < 600
    press = web.Site(scene).pressable
    for _ in range(10):
        t = engine.tree(scene)
        moved = []

        def visit(o):
            """Outer layers first. Once a frame changes, what is inside it waits until it has been laid out again."""
            lf = o.lf
            if lf.kind == 'TEXT':
                if small and lf.size > 34:
                    put(o, size=float(round(34 + (min(lf.size, 96) - 34) * .16)), line_height=0.0)
                    moved.append(o)
                p = engine.parent_of(o)
                if lf.sx == 'HUG' and p.lf.mode == 'COL' and lf.w > p.lf.w - p.lf.pl - p.lf.pr + .5 and not press(o):
                    put(o, sx='FILL')
                    moved.append(o)
                return
            if lf.kind == 'FRAME' and lf.mode != 'NONE':
                was = len(moved)
                if small and max(lf.pl, lf.pr) > 24:
                    put(o, pl=min(lf.pl, 20.0), pr=min(lf.pr, 20.0))
                    moved.append(o)
                if small and max(lf.pt, lf.pb) > 64:
                    put(o, pt=min(lf.pt, 56.0), pb=min(lf.pb, 56.0))
                    moved.append(o)
                if lf.sx == 'FIXED' and o != root and lf.w > width - 40:
                    put(o, sx='FILL')
                    moved.append(o)
                flow = [k for k in t.get(o, ()) if k.lf.visible and not k.lf.shut and not k.lf.floating]
                if lf.mode == 'ROW' and len(flow) > 1 and not lf.wrap and len(moved) == was:
                    inner = lf.w - lf.pl - lf.pr
                    need = sum(max(k.lf.min_w, 240 if small else 140) if k.lf.sx == 'FILL' else k.lf.w for k in flow) + \
                        lf.gap * (len(flow) - 1)
                    if need > inner + 1:
                        if any(k.lf.sx == 'FILL' or k.lf.w > inner * .55 for k in flow):
                            put(o, mode='COL', cross='START')
                            for k in flow:
                                if k.lf.sx != 'FILL' and k.lf.w > inner:
                                    put(k, sx='FILL')
                                if k.lf.sy == 'FILL':
                                    put(k, sy='HUG' if k.lf.mode != 'NONE' or k.lf.kind == 'TEXT' else 'FIXED')
                        else:
                            put(o, wrap=True)
                        moved.append(o)
                if len(moved) > was:
                    return
            for k in t.get(o, ()):
                visit(k)
        visit(root)
        engine.refresh(scene)
        if not moved:
            break


def add_size(scene, page, width, upto, name):
    o = engine.instance(scene, page)
    with engine.quiet():
        o.lf.bp, o.lf.bp_max = True, upto
        o.lf.label = f"{engine.title(page)}, {name.lower()}"
        o.lf.w, o.lf.sx = width, 'FIXED'
        engine._override(o, 'w'), engine._override(o, 'sx')
        right = max(r.lf.x + r.lf.w for r in [page] + [x for x in engine.sizes(scene, page) if x != o])
        o.lf.x, o.lf.y = right + 80, page.lf.y
        # Keep later pages clear of the new one.
        for r in engine.tree(scene).get(None, ()):
            if r not in {o, page} and r.lf.x > page.lf.x and abs(r.lf.y - page.lf.y) < page.lf.h and \
                    r not in engine.sizes(scene, page):
                r.lf.x += width + 80
    engine.refresh(scene)
    adapt(scene, o, width)
    return o


class LF_OT_size(Operator):
    """Add another screen size. It shares the page's content, and whatever you change on it applies only there"""
    bl_idname = "uxframe.size"
    bl_label = "Add screen size"
    bl_options = {'REGISTER', 'UNDO'}
    kind: EnumProperty(items=[(k, v[0], f"{v[1]} pixels wide") for k, v in SIZES.items()])

    @classmethod
    def poll(cls, ctx):
        return page_of(ctx) is not None

    def execute(self, ctx):
        p = page_of(ctx)
        name, w, upto = SIZES[self.kind]
        if any(s.lf.bp_max == upto for s in engine.sizes(ctx.scene, p)):
            self.report({'INFO'}, f"{engine.title(p)} already has a {name.lower()} size")
            return {'CANCELLED'}
        o = add_size(ctx.scene, p, w, upto, name)
        ctx.view_layer.update()
        engine.select(ctx, [o])
        if ctx.area and ctx.area.type == 'VIEW_3D':
            ops.fit(ctx.area, [p, o])
        view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- live preview

LIVE = """
<script>
// Added by UXFrame's live preview. Exported sites don't have this.
(async () => {
  let v = null;
  for (;;) {
    try {
      const r = await fetch('/__uxframe?v=' + (v ?? ''), { cache: 'no-store' });
      const n = await r.text();
      if (v !== null && n !== v) {
        const [css, all] = [n.split(' ')[1], n.split(' ')[0]];
        if (all !== v.split(' ')[0]) { location.reload(); return; }
        const l = document.querySelector('link[rel=stylesheet]');
        const c = l.cloneNode();
        c.href = 'styles.css?' + css;
        c.onload = () => l.remove();
        l.after(c);
      }
      v = n;
    } catch { await new Promise(r => setTimeout(r, 1000)); }
  }
})();
</script>
</body>"""


class Preview:
    """Serves the site from memory, to this computer only."""

    def __init__(self):
        self.files, self.stamp, self.server = {}, "0 0", None
        self.changed = threading.Condition()

    def start(self):
        me = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                port = me.server.server_address[1]
                # Refuse other host names, so no website can reach this through a rebound address.
                if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                    return self.reply(403, b"", "text/plain")
                path, _, query = self.path.partition("?")
                if path == "/__uxframe":
                    from urllib.parse import unquote
                    seen = unquote(query[2:])
                    with me.changed:
                        if seen == me.stamp:
                            me.changed.wait(20)
                    return self.reply(200, me.stamp.encode(), "text/plain")
                f = path.lstrip("/") or "index.html"
                body = me.files.get(f)
                if body is None:
                    return self.reply(404, b"Not found", "text/plain")
                kind = {"html": "text/html; charset=utf-8", "css": "text/css; charset=utf-8", "js": "text/javascript",
                        "png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "woff2": "font/woff2"}
                if f.endswith(".html"):
                    body = body.replace(b"</body>", LIVE.encode())
                self.reply(200, body, kind.get(f.rsplit(".", 1)[-1], "application/octet-stream"))

            def reply(self, code, body, kind):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *a):
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        if self.server:
            s, self.server = self.server, None
            with self.changed:
                self.changed.notify_all()
            threading.Thread(target=s.shutdown, daemon=True).start()
            s.server_close()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/" if self.server else ""

    def put(self, files):
        def digest(names):
            import hashlib
            h = hashlib.sha1()
            for k in sorted(names):
                h.update(k.encode() + files[k])
            return h.hexdigest()[:10]
        # A change to styles alone is swapped in place, without reloading the page.
        stamp = f"{digest([k for k in files if k != 'styles.css'])} {digest(['styles.css'])}"
        with self.changed:
            self.files = files
            if stamp != self.stamp:
                self.stamp = stamp
                self.changed.notify_all()


live = Preview()
_seen = [None, None]        # last built version; version seen at the previous tick
notes = []


def _tick():
    if not live.server:
        return None
    try:
        s = next((s for s in bpy.data.scenes if s.lf.enabled), None)
        now = engine.version
        # Build once changes pause, so dragging stays smooth.
        if s and now != _seen[0]:
            if now == _seen[1]:
                push(s)
            else:
                _seen[1] = now
    except Exception as e:          # a preview that fails must not take the timer down with it
        print("UXFrame preview:", e)
        _seen[0] = engine.version
    return .25


def push(scene):
    site = web.build(scene)
    live.put(site.files)
    notes[:] = site.notes
    _seen[0] = _seen[1] = engine.version


class LF_OT_preview(Operator):
    """Open the site in your browser. It updates as you design, and only this computer can see it"""
    bl_idname = "uxframe.preview"
    bl_label = "Live preview"

    @classmethod
    def poll(cls, ctx):
        return bool(engine.pages(ctx.scene))

    def execute(self, ctx):
        if not live.server:
            live.start()
        push(ctx.scene)
        if not bpy.app.timers.is_registered(_tick):
            bpy.app.timers.register(_tick, first_interval=.25, persistent=True)
        p = page_of(ctx)
        f = web.page_file(ctx.scene, p)
        webbrowser.open(live.url + ("" if f == "index.html" else f))
        self.report({'INFO'}, f"Preview running at {live.url}")
        return {'FINISHED'}


class LF_OT_preview_stop(Operator):
    """Stop the live preview"""
    bl_idname = "uxframe.preview_stop"
    bl_label = "Stop preview"

    def execute(self, ctx):
        live.stop()
        return {'FINISHED'}


# ---------------------------------------------------------------- code and export

class LF_OT_site(Operator):
    """Save the whole site to a folder: HTML pages, one stylesheet, images and fonts"""
    bl_idname = "uxframe.site"
    bl_label = "Export website"
    directory: StringProperty(subtype='DIR_PATH')
    filter_folder: bpy.props.BoolProperty(default=True, options={'HIDDEN'})

    @classmethod
    def poll(cls, ctx):
        return bool(engine.pages(ctx.scene))

    def invoke(self, ctx, ev):
        ctx.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, ctx):
        site = web.build(ctx.scene)
        # A folder of its own, so nothing already in the chosen folder is touched.
        top = os.path.join(bpy.path.abspath(self.directory), web.slugify(ctx.scene.lf.site_name, "site"))
        try:
            for f, body in site.files.items():
                p = os.path.join(top, *f.split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as h:
                    h.write(body)
        except OSError as e:
            self.report({'ERROR'}, f"Couldn't save the site: {e}")
            return {'CANCELLED'}
        notes[:] = site.notes
        n = sum(f.endswith(".html") for f in site.files)
        self.report({'INFO'}, f"Saved {n} page{'s' if n != 1 else ''} to {top}")
        return {'FINISHED'}


class LF_OT_code(Operator):
    """Show the page's HTML and CSS beside the canvas"""
    bl_idname = "uxframe.code"
    bl_label = "View code"
    what: EnumProperty(items=[('CSS', "CSS", "Show the stylesheet"), ('HTML', "HTML", "Show the page's markup")])

    @classmethod
    def poll(cls, ctx):
        return page_of(ctx) is not None

    def execute(self, ctx):
        site = web.build(ctx.scene)
        f = "styles.css" if self.what == 'CSS' else web.page_file(ctx.scene, page_of(ctx))
        t = bpy.data.texts.get(f) or bpy.data.texts.new(f)
        t.clear()
        t.write(site.files[f].decode())
        a = ctx.view_layer.objects.active
        row = 0
        if engine.is_layer(a) and a.select_get():
            c = site.cls.get(site.home(a))
            if c:
                want = f".{c[-1]} {{" if self.what == 'CSS' else f'class="{" ".join(c)}"'
                row = next((i for i, l in enumerate(t.lines) if want in l.body), 0)
        t.cursor_set(row, character=0)
        area = next((x for x in ctx.screen.areas if x.type == 'TEXT_EDITOR'), None)
        if area is None and ctx.area and ctx.area.type == 'VIEW_3D':
            before = set(ctx.screen.areas)
            canvas = ctx.area
            bpy.ops.screen.area_split(direction='VERTICAL', factor=.62)
            # The canvas keeps its own area, since a new one starts with Blender's default view settings.
            area = next(iter(set(ctx.screen.areas) - before))
            page = page_of(ctx)
            bpy.app.timers.register(lambda: ops.fit(canvas, [page]), first_interval=.15)
        if area:
            area.type = 'TEXT_EDITOR'
            sp = area.spaces.active
            sp.text = t
            sp.show_syntax_highlight = sp.show_line_numbers = True
            sp.show_word_wrap = True
            sp.top = max(0, row - 6)
        return {'FINISHED'}


class LF_OT_website(Operator):
    """Start from a small working site: three pages, a phone layout, components, a form and hover states"""
    bl_idname = "uxframe.website"
    bl_label = "New website"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        from . import starter
        s = next((x for x in bpy.data.scenes if x.lf.enabled), None)
        if s is None:
            s = bpy.data.scenes.new("Design")
            ops.setup_scene(s)
        old = engine.tree(s).get(None, ())
        x = max((r.lf.x + r.lf.w for r in old), default=-160) + 160
        starter.build(s, x)
        s.lf.tab = 'WEB'
        if ctx.window:
            ops.open_workspace(ctx, s)
        return {'FINISHED'}


classes = (LF_OT_size, LF_OT_preview, LF_OT_preview_stop, LF_OT_site, LF_OT_code, LF_OT_website)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    live.stop()
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
