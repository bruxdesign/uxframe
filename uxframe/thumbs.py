"""Small pictures of components for the picker."""
import base64
import os
import time
import zlib
import bpy
import gpu
import numpy as np
from bpy.utils import previews
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix
from . import engine, grad, view

SIZE = 128
_icons = None
_known = {}         # object name: [signature, icon key, engine version it was last checked at]
_wanted = set()
BACK = (.118, .118, .125)


def _signature(scene, comp, m):
    out = []
    for o in engine.walk(m, comp):
        t = o.lf.fill_token, o.lf.stroke_token
        out.append((o.data.get("lf_sig"), tuple(o.color), o.hide_viewport, [m_ and m_.name for m_ in o.data.materials],
                    tuple(round(v, 4) for v in o.location) if o != comp else None, round(o.rotation_euler.z, 4), t))
    return hash(repr(out))


def icon(comp):
    """The icon for a component. A missing or outdated one is drawn shortly after."""
    if _icons is None:
        return 0
    k = _known.get(comp.name)
    if k is None or k[2] != engine.version:
        _wanted.add(comp.name)
        if not bpy.app.timers.is_registered(_draw_wanted):
            bpy.app.timers.register(_draw_wanted, first_interval=.4)
    return _icons[k[1]].icon_id if k and k[1] in _icons else 0


def shelf_icon(item):
    """The icon for a component in a library, from the picture published with it."""
    if _icons is None or not item.get('picture'):
        return 0
    key = f"{item['id']}/{item['print']}"
    if key not in _icons:
        rgb = np.frombuffer(zlib.decompress(base64.b85decode(item['picture'])), np.uint8).reshape(-1, 3)
        px = np.ones((SIZE * SIZE, 4), np.float32)
        px[:, :3] = rgb / 255
        p = _icons.new(key)
        p.image_size = (SIZE, SIZE)
        p.image_pixels_float.foreach_set(px.ravel())
    return _icons[key].icon_id


def _draw_wanted():
    ctx = bpy.context
    scene = ctx.window.scene if ctx.window else ctx.scene
    if scene is None or scene.lf.lit:       # lit scenes hold other color values
        _wanted.clear()
        return None
    if view.state['path'] or view.state['grad'] or view.state['edit'] or view.state['busy']:
        return .6           # stay out of the way while something is being dragged or edited
    changed, tree = False, engine.tree(scene)
    end = time.monotonic() + .03
    while _wanted and time.monotonic() < end:
        n = _wanted.pop()
        o = scene.objects.get(n)
        if o is None or not o.lf.is_component:
            continue
        sig = _signature(scene, o, tree)
        old = _known.get(n)
        if old and old[0] == sig:
            old[2] = engine.version
            continue
        px = picture(scene, o, tree)
        if px is None:
            continue
        key = f"{n}:{sig}"
        if old and old[1] in _icons:
            del _icons[old[1]]
        p = _icons.new(key)
        p.image_size = (SIZE, SIZE)
        p.image_pixels_float.foreach_set(px)
        _known[n] = [sig, key, engine.version]
        changed = True
    if changed:
        view.redraw()
    return .05 if _wanted else None


def _paint_of(o):
    """A texture for fills that aren't a plain color, or None."""
    lf = o.lf
    if lf.shader is not None:
        p = os.path.join(os.path.dirname(__file__), "previews", str(lf.shader.get("lf_preset", "")) + ".png")
        if not os.path.isfile(p):
            return None
        im = bpy.data.images.load(p, check_existing=True)
        n = im.size[0]
        px = np.empty(n * im.size[1] * 4, np.float32)
        im.pixels.foreach_get(px)
        size = tuple(im.size)
        bpy.data.images.remove(im)
    elif lf.image is not None:
        return gpu.texture.from_image(lf.image) if lf.image.size[0] else None
    elif engine.own_surface(lf):
        n = 48
        st = grad.stops(lf, engine.color(engine.scene_of(o), lf, 'fill'))
        px = np.array([grad.color_at(st, grad.along(lf, (x + .5) / n * lf.w, (1 - (y + .5) / n) * lf.h)) for y in range(n)
                       for x in range(n)], np.float32).ravel()
        size = (n, n)
    else:
        return None
    return gpu.types.GPUTexture(size, format='RGBA16F', data=gpu.types.Buffer('FLOAT', len(px), px))


def picture(scene, comp, tree):
    """Draws the component's shapes one over the other. The canvas's own renderer would take far too long to start."""
    n = SIZE * 3
    half = max(comp.lf.w, comp.lf.h) * .58 * engine.U
    proj = Matrix.Diagonal((1 / half, 1 / half, .001, 1))
    dg = bpy.context.evaluated_depsgraph_get()
    home = comp.matrix_world.inverted()
    flat, pic = gpu.shader.from_builtin('SMOOTH_COLOR'), gpu.shader.from_builtin('IMAGE_COLOR')
    try:
        off = gpu.types.GPUOffScreen(n, n, format='RGBA8')
    except Exception:
        return None

    def draw(o, alpha):
        alpha *= o.lf.opacity / 100
        if not o.lf.visible or o.lf.shut:
            return
        text = o.type == 'FONT'
        ev = o.evaluated_get(dg)
        me = ev.to_mesh() if text else o.data
        nv = len(me.vertices)
        if nv:
            co = np.empty(nv * 3, np.float32)
            me.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            me.calc_loop_triangles()
            tri = np.empty(len(me.loop_triangles) * 3, np.int32)
            me.loop_triangles.foreach_get("vertices", tri)
            tri = tri.reshape(-1, 3)
            kind = np.zeros(len(tri), np.int32)
            me.loop_triangles.foreach_get("material_index", kind)
            order = np.argsort(co[tri][:, :, 2].mean(1), kind='stable')      # shadow, fill, line
            tri, kind = tri[order], kind[order]
            if text:
                col = np.tile(np.array(tuple(o.color), np.float32), (nv, 1))
            else:
                col = np.empty(nv * 4, np.float32)
                me.attributes["lf_color"].data.foreach_get("color", col)
                col = col.reshape(-1, 4)
            tex = _paint_of(o)
            gpu.matrix.push()
            gpu.matrix.multiply_matrix(home @ o.matrix_world)
            for k in dict.fromkeys(kind.tolist()):
                t = tri[kind == k]
                if tex is not None and (text or k == 2):
                    uv = np.stack([co[:, 0] / engine.U / o.lf.w + .5, co[:, 1] / engine.U / o.lf.h + .5], 1)
                    b = batch_for_shader(pic, 'TRIS', {"pos": co, "texCoord": uv.astype(np.float32)}, indices=t)
                    pic.bind()
                    pic.uniform_sampler("image", tex)
                    pic.uniform_float("color", (1, 1, 1, alpha))
                    b.draw(pic)
                else:
                    batch_for_shader(flat, 'TRIS', {"pos": co, "color": col}, indices=t).draw(flat)
            gpu.matrix.pop()
        if text:
            ev.to_mesh_clear()
        if not engine.is_mix(o):
            for c in tree.get(o, ()):
                draw(c, alpha)
    try:
        with off.bind():
            fb = gpu.state.active_framebuffer_get()
            fb.clear(color=(*BACK, 1))
            gpu.state.depth_test_set('NONE')
            gpu.state.blend_set('ALPHA')
            with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                gpu.matrix.load_matrix(Matrix.Identity(4))
                gpu.matrix.load_projection_matrix(proj)
                draw(comp, 1.0)
            gpu.state.blend_set('NONE')
            b = fb.read_color(0, 0, n, n, 4, 0, 'UBYTE')
        a = np.array(b, dtype=np.uint8).reshape(n, n, 4).astype(np.float32) / 255
    finally:
        off.free()
    a = a.reshape(SIZE, 3, SIZE, 3, 4).mean((1, 3))
    a[..., 3] = 1
    return a.ravel()


def forget(*_):
    _known.clear()
    _wanted.clear()
    if _icons is not None:
        _icons.clear()


def register():
    global _icons
    if not bpy.app.background:
        _icons = previews.new()


def unregister():
    global _icons
    if bpy.app.timers.is_registered(_draw_wanted):
        bpy.app.timers.unregister(_draw_wanted)
    if _icons is not None:
        previews.remove(_icons)
        _icons = None
    _known.clear()
