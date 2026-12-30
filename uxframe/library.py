"""Shared libraries: components and color styles from another file.

- A library is an ordinary .blend. Publishing writes a description of its components and styles into a text block of that
  file, so work in progress never reaches anyone, however often the file is saved.
- A file that uses a library keeps its own hidden copy of every component it uses. It opens and renders without the library,
  and nothing changes in it until someone accepts an update.
- Every component, layer and style has an ID that stays the same when it is renamed. Updates change the hidden copies in
  place, so instances keep what was changed on them."""
import base64
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
import zlib
from contextlib import contextmanager
import bpy
from bpy.props import EnumProperty, IntProperty, StringProperty
from bpy.types import Operator
from . import engine, motion, parts, typeset, view, proc

TEXT = "UXFrame library"
OLD = "Layerform library"        # published before the add-on was renamed
FORMAT = 1
LISTS = {'materials': "shader", 'images': "image"}
_known = {}         # path: {'stamp', 'man', 'error'}
_seen = {}          # path: stamp, or None when the file isn't there. Filled by a thread, as shared drives can be slow
_looking = None
_own = {'stamp': None}   # this file as it was last opened or saved here


class Trouble(Exception):
    """Something to tell the user."""


def _hash(x):
    return hashlib.sha1(x if isinstance(x, bytes) else json.dumps(x, sort_keys=True).encode()).hexdigest()[:16]


def new_id():
    return uuid.uuid4().hex[:12]


def _round(v):
    if isinstance(v, float):
        return round(v, 4) + 0.0
    if isinstance(v, (str, int, bool)) or v is None:
        return v
    return [_round(float(x)) for x in v]


# ---------------------------------------------------------------- what belongs to a library

def roots(scene):
    """The hidden copies of library components in this file."""
    return engine.tree(scene).get(engine.SHELF, [])


def mains(m, root):
    """The main components in a hidden copy, or in one of this file's own."""
    return parts.variants(root, m) if root.lf.is_set else [root]


def used(scene):
    """Hidden copies that something on the canvas shows, directly or inside another component."""
    m = engine.tree(scene)
    out, todo = [], list(engine.walk(m))
    while todo:
        c = todo.pop().lf.component
        r = engine.chain(c)[0] if c is not None else None
        if r is not None and r.lf.lib and r not in out:
            out.append(r)
            todo += list(engine.walk(m, r))
    return out


def shelf_of(scene, sid):
    return next((s for s in scene.lf.shelves if s.sid == sid), None)


def origin(scene, comp):
    """The name of the library a component comes from, or ''."""
    sid = engine.chain(comp)[0].lf.lib if comp is not None else ""
    s = shelf_of(scene, sid) if sid else None
    return s.name if s else "another file" if sid else ""


def _collection(scene):
    c = next((c for c in scene.collection.children if c.get("lf_shelf")), None)
    if c is None:
        c = bpy.data.collections.new("UXFrame library")
        c["lf_shelf"] = True
        scene.collection.children.link(c)
    c.hide_viewport = c.hide_render = True
    return c


# ---------------------------------------------------------------- describing a component

def _nodes(t, seen=()):
    """The contents of a node tree as plain data, to notice changes."""
    skip = {'name', 'label', 'location', 'location_absolute', 'width', 'height', 'dimensions', 'select', 'parent', 'color',
            'use_custom_color', 'hide', 'show_options', 'show_preview', 'show_texture', 'warning_propagation', 'rna_type'}
    order = {n.name: i for i, n in enumerate(t.nodes)}
    out = []
    for n in t.nodes:
        d = [n.bl_idname]
        for p in n.bl_rna.properties:
            if p.identifier in skip or p.identifier.startswith("bl_"):
                continue
            v = getattr(n, p.identifier, None)
            if p.type in {'BOOLEAN', 'INT', 'FLOAT', 'STRING', 'ENUM'} and not p.is_readonly:
                d.append([p.identifier, sorted(v) if isinstance(v, set) else _round(v)])
            elif p.identifier == 'color_ramp' and v:
                d.append([v.interpolation, [[_round(e.position), _round(e.color)] for e in v.elements]])
            elif p.identifier == 'mapping' and hasattr(v, "curves"):
                d.append([[_round(q.location) for q in c.points] for c in v.curves])
            elif isinstance(v, bpy.types.Image):
                d.append(_image_key(v))
            elif isinstance(v, bpy.types.NodeTree):
                base = v.name.split(".")[0]
                d.append(base if base.startswith("LF ") or v in seen else _nodes(v, (*seen, v)))
        for k in (*n.inputs, *n.outputs):
            v = getattr(k, "default_value", None)
            if v is not None and not isinstance(v, bpy.types.ID):
                d.append(_round(v))
        out.append(d)
    links = sorted([order[l.from_node.name], list(l.from_node.outputs).index(l.from_socket), order[l.to_node.name],
                    list(l.to_node.inputs).index(l.to_socket)] for l in t.links)
    return [out, links]


def _image_key(im):
    if im.packed_file:
        return _hash(im.packed_file.data)
    p = bpy.path.abspath(im.filepath, library=im.library) if im.filepath else ""
    if os.path.isfile(p):
        with open(p, "rb") as f:
            return _hash(f.read())
    return _hash([im.name, *im.size])


def _images_in(t, seen=None):
    seen = set() if seen is None else seen
    for n in t.nodes:
        if getattr(n, "image", None):
            yield n.image
        g = getattr(n, "node_tree", None)
        if g and g.name not in seen:
            seen.add(g.name)
            yield from _images_in(g, seen)


class Packer:
    """Collects what components need besides layers: shaders, pictures and font files."""

    def __init__(self, scene, folder):
        self.scene, self.folder = scene, folder
        self.materials, self.images, self.notes, self.fonts = {}, {}, [], {}

    def image(self, im):
        if im.packed_file is None and im.source == 'FILE':
            try:
                im.pack()
            except RuntimeError:
                pass
            if im.packed_file is None:
                self.notes.append(f"The picture “{im.name}” is missing, so others won't see it")
        k = _image_key(im)
        self.images[k] = im.name
        im["lf_key"] = k
        return k

    def material(self, mat):
        for im in list(_images_in(mat.node_tree)) if mat.node_tree else ():
            if im.packed_file is None and im.source == 'FILE':
                try:
                    im.pack()
                except RuntimeError:
                    self.notes.append(f"The picture “{im.name}” is missing, so others won't see it")
        k = _hash([_nodes(mat.node_tree) if mat.node_tree else None, mat.surface_render_method, mat.get("lf_preset", ""),
                   mat.use_raytrace_refraction, mat.name])
        self.materials[k] = mat.name
        mat["lf_key"] = k
        return k

    def font(self, p):
        src = bpy.path.abspath(p)
        if not os.path.isfile(src):
            self.notes.append(f"The font file {os.path.basename(p)} is missing, so its text will show in Inter")
            return ""
        self.fonts[os.path.basename(src)] = src
        return os.path.basename(src)


def _curves(o):
    out = []
    for f in motion._list(o) or ():
        cyc = next((m for m in f.modifiers if m.type == 'CYCLES'), None)
        out.append([f.data_path, f.array_index, [[
            _round(p.co), p.interpolation, p.easing, p.handle_left_type, p.handle_right_type, _round(p.handle_left),
            _round(p.handle_right), _round(p.back), _round(p.amplitude), _round(p.period)] for p in f.keyframe_points],
            cyc.mode_after if cyc else ""])
    return sorted(out, key=lambda c: (c[0], c[1]))


def _uid(o):
    """The ID of a layer, or of the layer it follows."""
    while o.lf.src is not None:
        o = o.lf.src
    return o.lf.uid


def _look(o, keys, pack, home):
    """Settings that differ from the usual ones."""
    lf, out = o.lf, {}
    for k in keys:
        v = getattr(lf, k)
        if k in {'fill_token', 'stroke_token'}:
            t = pack.scene.lf.tokens.get(v) if v else None
            v = t.uid if t else ""
        elif k in {'fx_nodes', 'wob_nodes'}:        # somebody's own version of an effect stays in their file
            v = None
        elif k == 'image':
            v = pack.image(v) if v else None
        elif k == 'shader':
            v = pack.material(v) if v else None
        elif k in {'act_to', 'fx_path'}:
            v = _uid(v) if v is not None and v in home else None
        elif k == 'font_file':
            v = pack.font(v) if v else ""
        else:
            v = _round(v)
        if v != _usual(k):
            out[k] = v
    return out


def _usual(k):
    p = bpy.types.Object.bl_rna.properties['lf'].fixed_type.properties[k]
    if p.type == 'POINTER':
        return None
    return _round(tuple(p.default_array)) if getattr(p, "is_array", False) else _round(p.default)


def _essence(d, flow=False):
    """The description without places and sizes that follow from others. A button getting wider doesn't change the card."""
    look = dict(d['look'])
    if flow and not look.get('floating'):
        look.pop('x', None), look.pop('y', None)
    for k, s in (('w', 'sx'), ('h', 'sy')):
        if look.get(s, _usual(s)) != 'FIXED':
            look.pop(k, None)
    flow = look.get('mode', 'NONE') != 'NONE'
    return {**{k: v for k, v in d.items() if k != 'size'}, 'look': look, 'kids': [_essence(k, flow) for k in d.get('kids', ())]}


def _split(s):
    return sorted(filter(None, s.split(",")))


def _moved(o):
    """What an instance's layer changes. Playing an animation marks what moves, so that always counts."""
    return sorted(set(_split(o.lf.overrides)) | {n for n in motion.curves(o) if n in engine.STYLE})


def _describe(o, m, pack, home, needs, top=True):
    lf = o.lf
    d = {'id': lf.uid, 'kind': lf.kind, 'name': engine.title(o)}
    for k in ('is_set', 'is_component', 'variant', 'tag_visible', 'tag_text', 'tag_swap'):
        if getattr(lf, k):
            d[k] = getattr(lf, k)
    if abs(o.rotation_euler.z) > 1e-6:
        d['turn'] = _round(o.rotation_euler.z)
    c = _curves(o)
    if c:
        d['curves'] = c
    if lf.component is not None:
        ov = _moved(o)
        d['shows'], d['own'] = lf.component.lf.uid, ov
        needs.add(engine.chain(lf.component)[0].lf.uid)
        d['look'] = _look(o, sorted(engine.PLACE | set(ov) & set(engine.STYLE)), pack, home)
        d['size'] = [_round(lf.w), _round(lf.h)]
        d['inside'] = []

        def go(p, path):
            for s in m.get(p, ()):
                at, own = path + [_uid(s)], _moved(s)
                e = {}
                if own:
                    e['own'], e['look'] = own, _look(s, sorted(set(own) & set(engine.STYLE)), pack, home)
                if s.lf.component is not None:
                    e['shows'] = s.lf.component.lf.uid
                    needs.add(engine.chain(s.lf.component)[0].lf.uid)
                if _curves(s):
                    e['curves'] = _curves(s)
                if e:
                    d['inside'].append({'at': at, **e})
                go(s, at)
        go(o, [])
        return d
    d['look'] = _look(o, [k for k in engine.STYLE if not (top and k in {'x', 'y'})], pack, home)
    kids = []
    for k in m.get(o, ()):
        if k.lf.is_component and not lf.is_set:         # a main component inside another one counts as an instance here
            needs.add(k.lf.uid)
            kids.append({'id': _hash([k.lf.uid, lf.uid]), 'kind': 'FRAME', 'name': engine.title(k), 'shows': k.lf.uid, 'own': [],
                         'look': _look(k, sorted(engine.PLACE), pack, home), 'size': [_round(k.lf.w), _round(k.lf.h)], 'inside': []})
        else:
            kids.append(_describe(k, m, pack, home, needs, False))
    if kids:
        d['kids'] = kids
    return d


def _give_ids(scene, comps, m):
    seen, done = set(), set()
    for c in comps:
        for o in [c, *engine.walk(m, c)]:
            if o.lf.src is None and o not in done:
                done.add(o)
                # Blender's own Duplicate copies IDs along with everything else.
                if not o.lf.uid or o.lf.uid in seen:
                    o.lf.uid = new_id()
                seen.add(o.lf.uid)
    seen = set()
    for t in scene.lf.tokens:
        if not t.uid or t.uid in seen:
            t.uid = new_id()
        seen.add(t.uid)


def _tops(m):
    """This file's own components. A set counts as one."""
    return [o for o in engine.walk(m) if (o.lf.is_set and parts.variants(o, m)) or
            (o.lf.is_component and parts.set_of(o) is None)]


def describe(scene, folder="", pictures=True):
    """Everything this file would publish."""
    with motion.resting(scene):
        m = engine.tree(scene)
        own = _tops(m)
        need = [r for r in used(scene)]
        _give_ids(scene, own + need, m)
        pack = Packer(scene, folder)
        items, by, todo, inner = [], {engine.chain(o)[0].lf.uid if o in need else o.lf.uid: o for o in own + need}, \
            [o.lf.uid for o in own], {o.lf.uid for o in own}
        done = set()
        # A component that sits inside a page counts by its own ID.
        for o in own:
            for c in [o] + parts.variants(o, m):
                by.setdefault(c.lf.uid, o)
        fps = scene.render.fps
        while todo:
            u = todo.pop(0)
            if u in done or u not in by:
                continue
            done.add(u)
            o, needs = by[u], set()
            home = set(engine.subtree(o))
            before = set(pack.materials), set(pack.images), set(pack.fonts)
            spec = _describe(o, m, pack, home, needs)
            spec['fps'] = fps
            needs = {by[n].lf.uid if n in by else n for n in _homes(scene, needs, m)} - {u}
            blob = json.dumps(spec)
            items.append({
                'id': u, 'name': engine.title(o), 'spec': spec, 'print': _hash(_essence(spec)), 'needs': sorted(needs),
                'mains': [c.lf.uid for c in mains(m, o)], 'inner': u not in inner,
                'materials': [k for k in pack.materials if k in blob], 'images': [k for k in pack.images if k in blob],
                'tokens': [t.uid for t in scene.lf.tokens if t.uid in blob]})
            todo += sorted(needs)
        wanted = {t for i in items for t in i['tokens']}
        tokens = [{'id': t.uid, 'name': t.name, 'color': _round(t.color), 'inner': bool(t.lib)} for t in scene.lf.tokens
                  if not t.lib or t.uid in wanted]
        if pictures and not bpy.app.background:
            from . import thumbs
            for i in items:
                if not i['inner']:
                    o = by[i['id']]
                    px = thumbs.picture(scene, parts.variants(o, m)[0] if o.lf.is_set else o, m)
                    if px is not None:
                        rgb = (px.reshape(-1, 4)[:, :3] * 255 + .5).astype("uint8").tobytes()
                        i['picture'] = base64.b85encode(zlib.compress(rgb, 9)).decode()
    return {'format': FORMAT, 'items': items, 'tokens': tokens, 'materials': pack.materials, 'images': pack.images,
            'fonts': sorted(pack.fonts)}, pack


def _homes(scene, needs, m):
    """IDs of the outermost library copy, or of the component or set itself when it is this file's own."""
    out = set()
    find = {o.lf.uid: o for o in scene.objects if engine.is_layer(o) and o.lf.uid and o.lf.src is None and
            (o.lf.is_component or o.lf.is_set or o.lf.lib)}
    for u in needs:
        o = find.get(u)
        if o is None:       # the root of the page a component sits in
            continue
        out.add(u if engine.borrowed(o) else (parts.set_of(o) or o).lf.uid)
    return out


# ---------------------------------------------------------------- publishing

def own_manifest():
    t = bpy.data.texts.get(TEXT)
    try:
        return json.loads(t.as_string()) if t else None
    except ValueError:
        return None


def differences(old, new):
    """[(what, name)] between two published versions."""
    out = []
    a = {i['id']: i for i in (old or {}).get('items', ()) if not i['inner']}
    now = {c: i['id'] for i in new['items'] if not i['inner'] for c in i['mains']}
    # A component that got its first variant is still the same one to the people who use it.
    a = {u if u in now.values() else next((now[c] for c in i['mains'] if c in now), u): i for u, i in a.items()}
    b = {i['id']: i for i in new['items'] if not i['inner']}
    ta = {t['id']: t for t in (old or {}).get('tokens', ()) if not t['inner']}
    tb = {t['id']: t for t in new['tokens'] if not t['inner']}
    for x, y, kind, same in ((a, b, "", lambda p, q: p['print'] == q['print']),
                             (ta, tb, " (color)", lambda p, q: (p['name'], p['color']) == (q['name'], q['color']))):
        out += [("New", i['name'] + kind) for u, i in y.items() if u not in x]
        out += [("Changed", i['name'] + kind) for u, i in y.items() if u in x and not same(x[u], i)]
        out += [("Removed", i['name'] + kind) for u, i in x.items() if u not in y]
    return out


def _on_disk(path):
    """What this file has published, if someone else has saved it since it was opened."""
    now = _stamp(path)
    if now is None or now == _own['stamp']:
        return None
    with tempfile.TemporaryDirectory() as d:        # Blender can't load from the file that is open
        p = shutil.copy(path, os.path.join(d, "copy.blend"))
        try:
            return read(p)
        except Trouble:
            return None


def publish(scene, name, note=""):
    path = bpy.data.filepath
    if not path:
        raise Trouble("Save this file first, in a folder your team can open")
    old = own_manifest()
    disk = _on_disk(path)
    if disk and disk['rev'] > (old or {'rev': 0})['rev']:
        raise Trouble("Someone else published from this file since you opened it. Reopen it first, so their changes aren't lost")
    new, pack = describe(scene, os.path.dirname(path))
    m = engine.tree(scene)
    for c in _tops(m):
        if any(proc.yours(o) or o.lf.fx_nodes or o.lf.wob_nodes for o in engine.subtree(c)):
            pack.notes.append(f"“{engine.title(c)}” uses nodes or modifiers you added yourself. Those stay in this file")
    changed = differences(old, new)
    if old and not changed and old['name'] == name and [i['print'] for i in old['items']] == [i['print'] for i in new['items']]:
        return [], pack.notes
    pics = {i['id']: i['picture'] for i in (old or {'items': []})['items'] if i.get('picture')}
    for i in new['items']:
        if 'picture' not in i and i['id'] in pics:      # Blender can't draw pictures when it runs without a window
            i['picture'] = pics[i['id']]
    if pack.fonts:
        to = _fonts(path)
        os.makedirs(to, exist_ok=True)
        for n, src in pack.fonts.items():
            if not os.path.exists(os.path.join(to, n)):
                shutil.copy2(src, os.path.join(to, n))
    rev = (old or {'rev': 0})['rev'] + 1
    log = [{'rev': rev, 'when': time.strftime("%Y-%m-%d"), 'note': note.strip()}] + (old or {'log': []})['log'][:19]
    new = {'sid': (old or {}).get('sid') or new_id(), 'name': name.strip() or "Library", 'rev': rev, 'log': log, **new}
    t = bpy.data.texts.get(TEXT) or bpy.data.texts.new(TEXT)
    t.use_fake_user = True
    t.from_string(json.dumps(new, separators=(",", ":")).replace('{"id"', '\n{"id"'))
    for kind in LISTS:
        for n in new[kind].values():
            getattr(bpy.data, kind)[n].use_fake_user = True
    bpy.ops.wm.save_mainfile()
    return changed, pack.notes


def _fonts(path):
    return os.path.splitext(path)[0] + " fonts"


# ---------------------------------------------------------------- reading a library

@contextmanager
def _open(path):
    """Take things from another .blend without leaving a trace of the file itself."""
    before = set(bpy.data.libraries.keys())
    with bpy.data.libraries.load(path, link=False) as x:
        yield x
    for lib in [v for v in bpy.data.libraries if v.name not in before]:
        if not lib.users_id:
            bpy.data.libraries.remove(lib)


def read(path):
    """What a library file has published. Only its text block is loaded, not the design in it."""
    try:
        with _open(path) as (src, dst):
            found = next((n for n in (TEXT, OLD) if n in src.texts), None)
            if found:
                dst.texts = [found]
    except OSError:
        raise Trouble(f"Couldn't read {os.path.basename(path)}. It may come from a newer Blender") from None
    if not found or dst.texts[0] is None:
        raise Trouble(f"{os.path.basename(path)} isn't a library yet. Open it and press Publish under Libraries")
    t = dst.texts[0]
    try:
        man = json.loads(t.as_string())
    except ValueError:
        raise Trouble(f"{os.path.basename(path)} is damaged. Publish it again") from None
    finally:
        bpy.data.texts.remove(t)
    if man.get('format', 0) > FORMAT:
        raise Trouble(f"“{man.get('name')}” was published with a newer UXFrame. Update the add-on to use it")
    return man


def _stamp(path):
    try:
        s = os.stat(path)
        return s.st_mtime_ns, s.st_size
    except OSError:
        return None


def places(shelf):
    """Where a library may be: its full path, or next to this file as it was when this file was last saved."""
    out = [bpy.path.abspath(shelf.path)]
    if shelf.near and bpy.data.filepath:
        out.append(os.path.normpath(os.path.join(os.path.dirname(bpy.data.filepath), shelf.near)))
    return out


def where(shelf):
    ps = places(shelf)
    return next((p for p in ps if _seen.get(p)), ps[0])


def manifest(shelf):
    return _known.get(where(shelf), {}).get('man')


def shown(shelf):
    """The components to choose from, by name."""
    man = manifest(shelf)
    return sorted((i for i in man['items'] if not i['inner']), key=lambda i: i['name'].lower()) if man else []


def error(shelf):
    p = where(shelf)
    if p in _seen and _seen[p] is None:
        return "Can't find this library's file"
    return _known.get(p, {}).get('error', "")


def _take(p):
    """Read a library again when its file has changed."""
    k = _known.get(p)
    if _seen.get(p) is None or (k and k['stamp'] == _seen[p]):
        return False
    try:
        man, err = read(p), ""
    except Trouble as e:
        man, err = (k or {}).get('man'), str(e)
    _known[p] = {'stamp': _seen[p], 'man': man, 'error': err}
    return True


def check(scene):
    """Look at all libraries right now."""
    for s in scene.lf.shelves:
        for p in places(s):
            _seen[p] = _stamp(p)
        _take(where(s))
        man = manifest(s)
        if man and man['sid'] == s.sid and s.name != man['name']:
            s.name = man['name']


# ---------------------------------------------------------------- bringing components in

def _fetch(path, kind, wanted, names):
    """{key: material or image}, loading only those this file doesn't have."""
    lib = getattr(bpy.data, kind)
    out = {}
    for x in lib:
        if x.get("lf_key") in wanted and x.library is None:
            out.setdefault(x["lf_key"], x)
    miss = [k for k in wanted if k not in out and k in names]
    if miss:
        groups = {g.name for g in bpy.data.node_groups}
        with _open(path) as (src, dst):
            have = [k for k in miss if names[k] in getattr(src, kind)]
            setattr(dst, kind, [names[k] for k in have])
        for k, x in zip(have, getattr(dst, kind)):
            if x is not None:
                x["lf_key"] = k
                out[k] = x
        # The shared building blocks of shaders exist once per file.
        for g in [g for g in bpy.data.node_groups if g.name not in groups]:
            base = g.name.rsplit(".", 1)[0]
            if base.startswith("LF ") and base in groups:
                g.user_remap(bpy.data.node_groups[base])
                bpy.data.node_groups.remove(g)
    return out


def _put_curves(o, curves, scale):
    if o.animation_data:
        o.animation_data_clear()
    for path, i, points, cyc in curves:
        holder = o.path_resolve(path)
        many = hasattr(holder, "__len__") and not isinstance(holder, str)
        o.keyframe_insert(path, frame=points[0][0][0] * scale, **({'index': i} if many else {}))
        f = next(f for f in motion._list(o) if f.data_path == path and f.array_index == i)
        f.keyframe_points.add(len(points) - 1)
        for p, (co, kind, way, lt, rt, lh, rh, back, amp, per) in zip(f.keyframe_points, points):
            p.co = co[0] * scale, co[1]
            p.interpolation, p.easing = kind, way
            p.handle_left_type, p.handle_right_type = lt, rt
            p.handle_left, p.handle_right = (lh[0] * scale, lh[1]), (rh[0] * scale, rh[1])
            p.back, p.amplitude, p.period = back, amp, per
        f.update()
        if cyc:
            m = f.modifiers.new('CYCLES')
            m.mode_before, m.mode_after = 'NONE', cyc


class Builder:
    """Makes hidden copies match a published version."""

    def __init__(self, scene, man, path):
        self.scene, self.man, self.path = scene, man, path
        self.items = {i['id']: i for i in man['items']}
        self.coll = _collection(scene)
        self.m = engine.tree(scene)
        self.all = {o.lf.uid: o for r in self.m.get(engine.SHELF, ()) for o in [r] + list(engine.walk(self.m, r))
                    if o.lf.src is None and o.lf.uid}
        self.touched, self.old, self.later, self.links, self.done = set(), [], [], [], []

    def order(self, ids, have=()):
        """The components with everything they contain, inner ones first."""
        out, busy = [], set()

        def go(u):
            if u in busy or u not in self.items:
                return
            busy.add(u)
            for n in self.items[u]['needs']:
                if n not in self.all or n in ids:
                    go(n)
            out.append(self.items[u])
        for u in ids:
            go(u)
        return out

    def run(self, ids):
        items = self.order(ids)
        get = lambda k: _fetch(self.path, k, {x for i in items for x in i[k]}, self.man[k])
        self.shaders, self.images = get('materials'), get('images')
        add_tokens(self.scene, self.man, {t for i in items for t in i['tokens']})
        self.tokens = {t.uid: t.name for t in self.scene.lf.tokens if t.uid}
        with engine.quiet():
            for i in items:
                self.item(i)
            for o, k, u in self.links:
                setattr(o.lf, k, self.all.get(u))
            self.clean()
            self.inside()
            for r in self.done:
                engine.arrange(self.scene, r)
        return self.done

    def item(self, i):
        old = {engine.chain(self.all[u])[0] for u in [i['id'], *i['mains']] if u in self.all}
        self.old += [o for o in old if o not in self.old]
        self.here = {o for r in old for o in engine.subtree(r)}
        self.scale = self.scene.render.fps / i['spec'].get('fps', 30)
        r = self.build(i['spec'], None, 0)
        r.lf.lib, r.lf.rev = self.man['sid'], i['print']
        self.done.append(r)

    def build(self, d, parent, order):
        o = self.all.get(d['id'])
        fresh = o is None or (o.type == 'FONT') != (d['kind'] == 'TEXT') or (o not in self.here and not o.lf.is_component)
        if fresh:
            o = engine.new_layer(self.scene, d['kind'], None, d['name'])
            self.scene.collection.objects.unlink(o)
            self.coll.objects.link(o)
            o.hide_viewport = o.hide_render = True
            self.all[d['id']] = o
        self.touched.add(o)
        lf = o.lf
        if lf.component is not None:        # what it generated goes, in case it isn't an instance any more
            if not d.get('shows'):
                engine.remove([c for c in o.children if engine.is_layer(c)])
        o.parent = parent
        o.matrix_parent_inverse.identity()
        lf.uid, lf.kind, lf.label, lf.order, lf.src, lf.lib = d['id'], d['kind'], d['name'], order, None, ""
        for k in ('is_set', 'is_component'):
            setattr(lf, k, bool(d.get(k)))
        for k in ('variant', 'tag_visible', 'tag_text', 'tag_swap'):
            setattr(lf, k, d.get(k, ""))
        o.rotation_euler = (0, 0, d.get('turn', 0))
        self.look(o, d['look'], [k for k in engine.STYLE if parent is not None or k not in {'x', 'y'}])
        if d.get('curves') or o.animation_data:
            _put_curves(o, d.get('curves', ()), self.scale)
        if d.get('shows'):
            lf.component, lf.overrides = self.all.get(d['shows']), ",".join(d['own'])
            lf.w, lf.h = d['size']
            self.later.append((o, d['inside'], self.scale))
        else:
            lf.component, lf.overrides = None, ""
            for n, k in enumerate(d.get('kids', ())):
                self.build(k, o, n)
        lf.lw, lf.lh = lf.w, lf.h
        return o

    def look(self, o, got, keys):
        lf = o.lf
        for k in keys:
            v = got[k] if k in got else _usual(k)
            if k in {'fill_token', 'stroke_token'}:
                v = self.tokens.get(v, "")
            elif k in {'image', 'shader'}:
                v = (self.images if k == 'image' else self.shaders).get(v)
            elif k in {'act_to', 'fx_path'}:
                if v:
                    self.links.append((o, k, v))
                v = None
            elif k == 'font_file' and v:
                v = os.path.join(_fonts(self.path), v)
            if _round(getattr(lf, k)) != v if not isinstance(v, bpy.types.ID) and v is not None else getattr(lf, k) != v:
                setattr(lf, k, v)

    def clean(self):
        """Take away layers the new version no longer has. Instances of a missing variant move to the closest one."""
        gone = [o for r in self.old for o in engine.subtree(r) if o not in self.touched and o.lf.src is None and
                not any(p.lf.src is not None or p.lf.component is not None for p in engine.chain(o)[:-1])]
        lost = [o for o in gone if o.lf.is_component]
        if lost:
            m = engine.tree(self.scene)
            for c in lost:
                want = parts.values(c)
                left = [v for r in self.done for v in mains(m, r) if v not in lost]
                sib = [v for v in left if set(parts.values(v)) & set(want)] or left
                if not sib:
                    continue
                to = max(sib, key=lambda v: sum(parts.values(v).get(k) == x for k, x in want.items()))
                for i in [i for i in self.scene.objects if i.lf.component == c]:
                    try:
                        parts.switch(self.scene, i, to)
                    except ValueError:
                        pass
        engine.remove([o for o in gone if not any(p in gone for p in engine.chain(o)[:-1])])

    def inside(self):
        """Changes that components make to the instances in them. The outer ones must exist before the inner ones."""
        sync = lambda: engine.sync_components(self.scene, [c for r in self.done for c in mains(engine.tree(self.scene), r)])
        sync()
        for o, _, _ in self.later:
            for s in engine.subtree(o)[1:]:
                if s.lf.overrides:
                    s.lf.overrides = ""
                if s.lf.component is not None and s.lf.src is not None:
                    s.lf.component = None
                if s.animation_data:
                    s.animation_data_clear()
        sync()
        depth = max((len(e['at']) for _, es, _ in self.later for e in es), default=0)
        for n in range(1, depth + 1):
            for o, es, scale in self.later:
                for e in es:
                    if len(e['at']) != n:
                        continue
                    s = o
                    for u in e['at']:
                        s = next((c for c in s.children if engine.is_layer(c) and _uid(c) == u), None)
                        if s is None:
                            break
                    if s is None:
                        continue
                    self.look(s, e.get('look', {}), [k for k in e.get('own', ()) if k in engine.STYLE])
                    s.lf.overrides = ",".join(e.get('own', ()))
                    if e.get('shows'):
                        s.lf.component = self.all.get(e['shows'])
                    if e.get('curves'):
                        _put_curves(s, e['curves'], scale)
            for o, k, u in self.links:
                if getattr(o.lf, k) is None:
                    setattr(o.lf, k, self.all.get(u))
            sync()


def add_tokens(scene, man, only=None):
    """Add or update color styles. only: IDs, or None for all."""
    ts = scene.lf.tokens
    label = man['name']
    with engine.quiet():
        for d in man['tokens']:
            if only is not None and d['id'] not in only:
                continue
            t = next((t for t in ts if t.uid == d['id']), None)
            if t is not None and only is not None and t.lib:
                continue        # a component arriving doesn't update styles that are there already
            if t is not None and not t.lib:
                continue
            if t is None:
                t = ts.add()
                t.uid = d['id']
            t.lib = man['sid']
            n, i = d['name'], 2
            taken = {x.name for x in ts if x != t}
            if n in taken:
                n = f"{d['name']} ({label})"
                while n in taken:
                    n, i = f"{d['name']} ({label} {i})", i + 1
            if t.name != n:
                t.name = n
            t.color = d['color']


def bring(scene, sid, uid):
    """The main component to place for something picked from a library. Gets a hidden copy if there is none yet."""
    s = shelf_of(scene, sid)
    man = manifest(s) if s else None
    if man is None:
        raise Trouble(error(s) if s else "That library isn't connected")
    item = next((i for i in man['items'] if i['id'] == uid), None)
    if item is None:
        raise Trouble("That component is no longer in the library")
    m = engine.tree(scene)
    r = next((r for r in roots(scene) if {r.lf.uid, *(c.lf.uid for c in mains(m, r))} & {uid, *item['mains']}), None)
    # A copy in use stays at its version until its update is accepted.
    if r is None or (r.lf.rev != item['print'] and r not in used(scene)):
        r = Builder(scene, man, where(s)).run([uid])[-1]
    return mains(engine.tree(scene), r)[0]


# ---------------------------------------------------------------- updates

def _item_for(man, root, m):
    ids = {root.lf.uid, *(c.lf.uid for c in mains(m, root))}
    return next((i for i in man['items'] if i['id'] == root.lf.uid), None) or \
        next((i for i in man['items'] if ids & set(i['mains'])), None)


def updates(scene):
    """[(library ID, kind, ID, name, what)] waiting to be accepted."""
    out = []
    if not len(scene.lf.shelves):
        return out
    m, use = engine.tree(scene), used(scene)
    for s in scene.lf.shelves:
        man = manifest(s)
        if man is None:
            continue
        for r in use:
            if r.lf.lib == s.sid:
                i = _item_for(man, r, m)
                if i and i['print'] != r.lf.rev:
                    out.append((s.sid, 'ITEM', i['id'], i['name'], "changed"))
        have = {t.uid: t for t in scene.lf.tokens if t.uid}
        for d in man['tokens']:
            t = have.get(d['id'])
            if t is None and not d['inner']:
                out.append((s.sid, 'TOKEN', d['id'], d['name'], "new color"))
            elif t is not None and t.lib == s.sid and (_round(t.color) != d['color'] or (
                    t.name != d['name'] and not t.name.startswith(d['name'] + " ("))):
                out.append((s.sid, 'TOKEN', d['id'], d['name'], "color"))
    return out


def news(scene, sid):
    """What the publisher wrote about versions this file hasn't taken yet, newest first."""
    s = shelf_of(scene, sid)
    man = manifest(s) if s else None
    return list(dict.fromkeys(e['note'] for e in man['log'] if e['rev'] > s.rev and e['note'])) if man else []


def update(scene, sid="", uid=""):
    """Accept updates: one, those of one library, or all."""
    todo = [u for u in updates(scene) if (not sid or u[0] == sid) and (not uid or u[2] == uid)]
    for s in scene.lf.shelves:
        mine = [u for u in todo if u[0] == s.sid]
        man = manifest(s)
        if not man:
            continue
        ids = [u[2] for u in mine if u[1] == 'ITEM']
        for u in mine:
            if u[1] == 'TOKEN':
                t = next((t for t in scene.lf.tokens if t.uid == u[2]), None)
                add_tokens(scene, {**man, 'tokens': [d for d in man['tokens'] if d['id'] == u[2]]})
        if ids:
            Builder(scene, man, where(s)).run(ids)
    tidy(scene)
    left = {u[0] for u in updates(scene)}
    for s in scene.lf.shelves:
        if s.sid not in left and manifest(s):
            s.rev = manifest(s)['rev']
    if todo:
        engine.refresh(scene)
    return todo


def tidy(scene):
    """Remove hidden copies nothing uses any more."""
    use = used(scene)
    engine.remove([r for r in roots(scene) if r not in use])
    _sweep(scene)


def _sweep(scene):
    c = next((c for c in scene.collection.children if c.get("lf_shelf")), None)
    if c is not None and not len(c.objects):
        bpy.data.collections.remove(c)


# ---------------------------------------------------------------- connecting and disconnecting

def connect(scene, path):
    path = os.path.abspath(bpy.path.abspath(path))
    if bpy.data.filepath and os.path.exists(path) and os.path.samefile(path, bpy.data.filepath):
        raise Trouble("That is the file you have open. Its components are here already")
    if not os.path.isfile(path):
        raise Trouble("Pick the library's .blend file")
    man = read(path)
    mine = own_manifest()
    if mine and mine['sid'] == man['sid']:
        raise Trouble("This file is a copy of that library, so it has the same components already")
    _seen[path] = _stamp(path)
    _known[path] = {'stamp': _seen[path], 'man': man, 'error': ""}
    s = shelf_of(scene, man['sid'])
    if s is None:
        s = scene.lf.shelves.add()
        s.sid, s.rev = man['sid'], man['rev']
        add_tokens(scene, man)
    s.name, s.path = man['name'], path
    _remember(s)
    engine.refresh(scene)
    return s


def _remember(s):
    s.near = ""
    if bpy.data.filepath:
        try:
            s.near = os.path.relpath(where(s), os.path.dirname(bpy.data.filepath))
        except ValueError:      # on another drive
            pass


def disconnect(scene, sid):
    """Stop using a library. What this file uses becomes its own, on the canvas and free to edit."""
    m = engine.tree(scene)
    keep = [r for r in used(scene) if r.lf.lib == sid]
    engine.remove([r for r in roots(scene) if r.lf.lib == sid and r not in keep])
    with engine.quiet():
        on = m.get(None, [])
        x = max((r.lf.x + r.lf.w for r in on), default=-120) + 120
        y = min((r.lf.y for r in on), default=0)
        for r in keep:
            r.lf.lib = r.lf.rev = ""
            r.lf.x, r.lf.y = x, y
            y += r.lf.h + 60
            for o in engine.subtree(r):
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                scene.collection.objects.link(o)
        inuse = {n for o in scene.objects if engine.is_layer(o) for n in (o.lf.fill_token, o.lf.stroke_token) if n}
        for i in reversed(range(len(scene.lf.tokens))):
            t = scene.lf.tokens[i]
            if t.lib == sid:
                if t.name in inuse:
                    t.lib = ""
                else:
                    scene.lf.tokens.remove(i)
        i = next((i for i, s in enumerate(scene.lf.shelves) if s.sid == sid), None)
        if i is not None:
            scene.lf.shelves.remove(i)
        scene.lf.token_index = min(scene.lf.token_index, max(0, len(scene.lf.tokens) - 1))
    _sweep(scene)
    engine.refresh(scene)
    return keep


# ---------------------------------------------------------------- operators

class LF_OT_library(Operator):
    """Use components and color styles from another file"""
    bl_idname = "uxframe.library"
    bl_label = "Use library"
    bl_options = {'REGISTER', 'UNDO'}
    act: EnumProperty(items=[(k, k, "") for k in ('ADD', 'FIND', 'REMOVE', 'CHECK', 'OPEN')],
                      options={'SKIP_SAVE', 'HIDDEN'})
    sid: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})
    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    filter_glob: StringProperty(default="*.blend", options={'HIDDEN'})

    @classmethod
    def description(cls, ctx, p):
        return {'ADD': "Use the components and color styles another file has published", 'FIND': "Show where the library is now",
                'REMOVE': "Stop using this library. Components and styles in use stay, as this file's own",
                'CHECK': "Look for new versions now", 'OPEN': "Open the library in a second Blender window, to edit it"}[p.act]

    def invoke(self, ctx, ev):
        if self.act in {'ADD', 'FIND'}:
            self.filepath = os.path.join(os.path.dirname(bpy.data.filepath), "") if bpy.data.filepath else ""
            ctx.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}
        if self.act == 'REMOVE':
            return ctx.window_manager.invoke_confirm(
                self, ev, title="Stop using this library?", message="What this file uses stays, as its own", confirm_text="Disconnect")
        return self.execute(ctx)

    def execute(self, ctx):
        s = shelf_of(ctx.scene, self.sid)
        try:
            if self.act == 'ADD':
                s = connect(ctx.scene, self.filepath)
                n = sum(not i['inner'] for i in manifest(s)['items'])
                self.report({'INFO'}, f"“{s.name}” connected: {n} component{'s' if n != 1 else ''}. Press Shift I to place one")
            elif s is None:
                return {'CANCELLED'}
            elif self.act == 'FIND':
                man = read(self.filepath)
                if man['sid'] != self.sid:
                    raise Trouble(f"That is a different library, “{man['name']}”")
                connect(ctx.scene, self.filepath)
            elif self.act == 'REMOVE':
                name, n = s.name, len(disconnect(ctx.scene, self.sid))
                self.report({'INFO'}, f"“{name}” disconnected." + (f" {n} component{'s' if n != 1 else ''} moved onto the canvas" if n else ""))
            elif self.act == 'OPEN':
                import subprocess
                if not os.path.isfile(where(s)):
                    raise Trouble(error(s))
                subprocess.Popen([bpy.app.binary_path, where(s)])
            else:
                for p in places(s):
                    _known.pop(p, None)
                check(ctx.scene)
                n = len(updates(ctx.scene))
                self.report({'INFO'}, error(s) or (f"{n} update{'s' if n != 1 else ''} available" if n else "Everything is up to date"))
        except Trouble as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        view.redraw()
        return {'FINISHED'}


class LF_OT_update(Operator):
    """Bring this in line with the library. What you changed on instances stays"""
    bl_idname = "uxframe.update"
    bl_label = "Update from library"
    bl_options = {'REGISTER', 'UNDO'}
    sid: StringProperty(options={'SKIP_SAVE'})
    uid: StringProperty(options={'SKIP_SAVE'})

    def execute(self, ctx):
        try:
            n = len(update(ctx.scene, self.sid, self.uid))
        except Trouble as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        view.redraw()
        self.report({'INFO'}, f"{n} update{'s' if n != 1 else ''} applied" if n else "Everything is up to date")
        return {'FINISHED'}


class LF_OT_publish(Operator):
    """Share this file's components and color styles with other files. Saves the file"""
    bl_idname = "uxframe.publish"
    bl_label = "Publish library"
    name: StringProperty(name="Name", description="What others see")
    note: StringProperty(name="What changed", description="A short message for the people who use the library. You can leave it empty")
    list = []

    def invoke(self, ctx, ev):
        if not bpy.data.filepath:
            self.report({'WARNING'}, "Save this file in a folder your team can open, then press Publish again")
            bpy.ops.wm.save_as_mainfile('INVOKE_DEFAULT')
            return {'CANCELLED'}
        old = own_manifest()
        new, _ = describe(ctx.scene, pictures=False)
        if not new['items'] and not new['tokens']:
            self.report({'WARNING'}, "There are no components or color styles to publish yet")
            return {'CANCELLED'}
        LF_OT_publish.list = differences(old, new)
        if old and not LF_OT_publish.list:
            self.report({'INFO'}, "Nothing has changed since the last time you published")
            return {'CANCELLED'}
        self.name = old['name'] if old else os.path.splitext(os.path.basename(bpy.data.filepath))[0]
        self.note = ""
        return ctx.window_manager.invoke_props_dialog(self, width=380, confirm_text="Publish and save")

    def draw(self, ctx):
        l = self.layout
        l.use_property_split, l.use_property_decorate = True, False
        l.prop(self, "name")
        l.prop(self, "note")
        c = l.box().column(align=True)
        c.scale_y = .85
        for what, n in self.list[:12]:
            c.label(text=f"{what}: {n}", icon={'New': 'ADD', 'Changed': 'GREASEPENCIL', 'Removed': 'REMOVE'}[what])
        if len(self.list) > 12:
            c.label(text=f"and {len(self.list) - 12} more", icon='BLANK1')

    def execute(self, ctx):
        try:
            done, notes = publish(ctx.scene, self.name, self.note)
        except Trouble as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        except RuntimeError as e:
            self.report({'ERROR'}, f"Couldn't save the file: {e}")
            return {'CANCELLED'}
        for n in notes:
            self.report({'WARNING'}, n)
        self.report({'INFO'}, f"Published {len(done)} change{'s' if len(done) != 1 else ''}" if done else "Nothing new to publish")
        view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- watching

def _look_for(paths):
    for p in paths:
        _seen[p] = _stamp(p)


def _watch():
    """Notice new versions while working. The drive is asked in the background, so a slow one never holds up the canvas."""
    global _looking
    ctx = bpy.context
    scene = ctx.window.scene if ctx.window else ctx.scene
    if scene is None or not len(scene.lf.shelves) or view.state['busy'] or view.state['path'] or view.state['edit']:
        return 3.0
    hit = False
    for s in scene.lf.shelves:
        p = where(s)
        if p in _seen:
            hit = _take(p) or hit
    if hit:
        view.redraw()
    if _looking is None or not _looking.is_alive():
        _looking = threading.Thread(target=_look_for, args=([p for s in scene.lf.shelves for p in places(s)],), daemon=True)
        _looking.start()
    return 3.0


@bpy.app.handlers.persistent
def _on_save(*_):
    for scene in bpy.data.scenes:
        for s in scene.lf.shelves:
            _remember(s)


@bpy.app.handlers.persistent
def _on_load(*_):
    _known.clear()
    _seen.clear()
    _after_save()


@bpy.app.handlers.persistent
def _after_save(*_):
    _own['stamp'] = _stamp(bpy.data.filepath) if bpy.data.filepath else None


classes = (LF_OT_library, LF_OT_update, LF_OT_publish)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.app.handlers.save_pre.append(_on_save)
    bpy.app.handlers.save_post.append(_after_save)
    bpy.app.handlers.load_post.append(_on_load)
    if not bpy.app.background:
        bpy.app.timers.register(_watch, first_interval=1, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_watch):
        bpy.app.timers.unregister(_watch)
    for h, f in ((bpy.app.handlers.save_pre, _on_save), (bpy.app.handlers.save_post, _after_save), (bpy.app.handlers.load_post, _on_load)):
        if f in h:
            h.remove(f)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
