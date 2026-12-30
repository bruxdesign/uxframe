"""Components with variants, properties and swapping.

- A set is a frame that holds the variants of one component. Each variant is a main component with values such as
  "Style=Primary, Size=Large".
- A property is a name on a layer inside a main component. It puts that layer's visibility, text or nested component
  on every instance's panel. What an instance chooses is stored as an ordinary change on its own layer.
- Switching a variant or swapping a component keeps an instance's changes wherever the new one has a matching layer."""
import json
import bpy
from . import engine

TAGS = {'visible': 'tag_visible', 'text': 'tag_text', 'component': 'tag_swap'}
AXES = 6            # variant properties the sidebar can show
of = engine.component_of


# ---------------------------------------------------------------- variants

def set_of(comp):
    p = engine.parent_of(comp) if comp else None
    return p if p is not None and p.lf.is_set else None


def values(comp):
    """{'Style': 'Primary', ...} in order."""
    out = {}
    for part in comp.lf.variant.split(","):
        k, eq, v = part.partition("=")
        if eq and k.strip():
            out[k.strip()] = v.strip()
    return out


def put_values(comp, v):
    clean = lambda s: " ".join(str(s).replace(",", " ").replace("=", " ").split())
    comp.lf.variant = ", ".join(f"{clean(k)}={clean(x)}" for k, x in v.items())
    comp.lf.label = ", ".join(clean(x) for x in v.values()) or "Variant"


def variants(s, m=None):
    return [k for k in (m or engine.tree(bpy.context.scene)).get(s, ()) if k.lf.is_component]


def axes(s, m=None):
    """{'Style': ['Primary', 'Secondary'], ...}"""
    out = {}
    for c in variants(s, m):
        for k, v in values(c).items():
            if v not in out.setdefault(k, []):
                out[k].append(v)
    return out


def name(comp):
    """What people call the component: a variant goes by the name of its set."""
    return engine.title(set_of(comp) or comp)


def choose(comp, axis, value, m=None):
    """The variant to show when one value changes. Takes the closest one when that exact mix doesn't exist."""
    s = set_of(comp)
    want = {**values(comp), axis: value}
    c = [v for v in variants(s, m) if values(v).get(axis) == value]
    return max(c, key=lambda v: sum(values(v).get(k) == x for k, x in want.items())) if c else comp


def everything(scene, m=None):
    """Components to choose from, by name. A set counts once and stands for its first variant."""
    m = m or engine.tree(scene)
    out = []
    for o in engine.walk(m):
        if o.lf.is_set:
            v = variants(o, m)
            if v:
                out.append((engine.title(o), v[0]))
        elif o.lf.is_component and set_of(o) is None:
            out.append((engine.title(o), o))
    return sorted(out, key=lambda q: q[0].lower())


# ---------------------------------------------------------------- matching layers of two components

def _tags(o):
    return {(k, getattr(o.lf, t)) for k, t in TAGS.items() if getattr(o.lf, t)}


def match(m, a, b):
    """{layer in a: its counterpart in b}. By property first, then by name, then when only one can be meant."""
    out = {}

    def pair(x, y):
        out[x] = y
        left, rest = list(m.get(y, ())), list(m.get(x, ()))
        tests = (lambda p, q: bool(_tags(p) & _tags(q)),
                 lambda p, q: p.lf.kind == q.lf.kind and engine.title(p) == engine.title(q),
                 lambda p, q: p.lf.kind == q.lf.kind == 'TEXT' and sum(k.lf.kind == 'TEXT' for k in rest) == 1 and
                 sum(k.lf.kind == 'TEXT' for k in left) == 1)
        for same in tests:
            for p in list(rest):
                q = next((q for q in left if same(p, q)), None)
                if q is not None:
                    left.remove(q)
                    rest.remove(p)
                    pair(p, q)
    pair(a, b)
    return out


def counterpart(o, m):
    """For a layer in a variant: the same layer in the set's first variant, or None."""
    comp = next((p for p in reversed(engine.chain(o)) if p.lf.is_component), None)
    s = set_of(comp)
    if s is None:
        return None
    first = variants(s, m)[0]
    if comp == first:
        return None
    return next((b for a, b in match(m, comp, first).items() if a == o), None)


# ---------------------------------------------------------------- switching and swapping

def contains(m, comp, target):
    """Would putting target inside comp make a component contain itself?"""
    seen = set()

    def go(c):
        if c in seen:
            return False
        seen.add(c)
        if c == comp:
            return True
        return any(go(of(o)) for o in engine.walk(m, c) if of(o) is not None)
    return go(target)


def _key(o):
    """Where a layer sits in its component, by names."""
    out = []
    for p in reversed(engine.chain(o)):
        if p.lf.is_component:
            break
        out.append(engine.title(p))
    return "/".join(reversed(out))


SIMPLE = (str, int, float, bool)


def _changes(o):
    out = {}
    for k in filter(None, o.lf.overrides.split(",")):
        v = getattr(o.lf, k, None)
        if k in engine.VECTORS:
            out[k] = list(v)
        elif isinstance(v, SIMPLE):
            out[k] = v
    return out


def switch(scene, o, comp):
    """Make an instance follow another component or variant."""
    home = o.lf.src                 # set when the instance is part of another instance
    old = o.lf.component or home
    new = home if home is not None and of(home) == comp else comp
    if old is None or comp is None or old == new:
        return
    m = engine.tree(scene)
    host = next((p for p in reversed(engine.chain(o)[:-1]) if p.lf.is_component), None)
    if host is not None and contains(m, host, comp):
        raise ValueError(f"“{name(comp)}” contains “{name(host)}”, so it can't go inside it")
    pairs = match(m, old, new)
    kept = json.loads(o.get("lf_kept", "{}"))
    same_set = set_of(of(o)) is not None and set_of(of(o)) == set_of(comp)
    with engine.quiet():
        todo = list(m.get(o, ()))
        while todo:
            s = todo.pop()
            src = s.lf.src
            if src is None:
                continue
            if old == home and src.lf.overrides:
                # What the outer component changed on this layer becomes the instance's own from here on.
                s.lf.overrides = ",".join(sorted(set(filter(None, (s.lf.overrides + "," + src.lf.overrides).split(",")))))
            n = pairs.get(src)
            if n is not None:
                s.lf.src = n
            elif s.lf.overrides:
                kept[_key(src)] = _changes(s)       # comes back if you switch back
            if s.lf.component is None:              # layers of a swapped part follow that part
                todo += m.get(s, ())
        o.lf.component = None if new == home else comp
        ov = set(filter(None, o.lf.overrides.split(",")))
        if home is not None:
            ov = ov - {'component'} if new == home else ov | {'component'}
        if not same_set:
            ov -= {'w', 'h', 'sx', 'sy'}
        o.lf.overrides = ",".join(sorted(ov))
        if home is None and engine.title(o) == name(of(old) or old):
            o.lf.label = name(comp)
        o["lf_kept"] = json.dumps(kept)
    engine.refresh(scene)
    back = False
    with engine.quiet():
        for s in engine.walk(engine.tree(scene), o):
            got = kept.get(_key(s.lf.src)) if s != o and s.lf.src else None
            if got and not s.lf.overrides:
                for k, v in got.items():
                    setattr(s.lf, k, v)
                    engine._override(s, k)
                back = True
    if back:
        engine.refresh(scene)


# ---------------------------------------------------------------- properties

def instance_of(o):
    """The nearest instance at or above a layer."""
    return next((p for p in reversed(engine.chain(o)) if of(p) is not None and not p.lf.bp), None)


def main_of(o):
    """The main component a layer belongs to."""
    return next((p for p in reversed(engine.chain(o)) if p.lf.is_component), None)


def origin(o, comp):
    """The layer in the main component that an instance's layer follows."""
    d = o.lf.src
    while d is not None and comp not in engine.chain(d):
        d = d.lf.src
    return d


def options(inst, m):
    """What an instance offers: [(kind, name, [layers])], in the order of the layers."""
    comp = of(inst)
    out = {}
    for s in engine.walk(m, inst):
        d = origin(s, comp) if s != inst else None
        for kind, tag in TAGS.items() if d is not None else ():
            n = getattr(d.lf, tag)
            if n:
                out.setdefault((n, kind), []).append(s)
    return [(kind, n, s) for (n, kind), s in out.items()]


def family(comp, m):
    """All layers that share one list of properties: those of the component, or of every variant in its set."""
    s = set_of(comp)
    return [o for c in (variants(s, m) if s else [comp]) for o in engine.walk(m, c)]


def expose(scene, o, kind, on=True):
    comp, tag, m = main_of(o), TAGS[kind], engine.tree(scene)
    mates = [o]
    if set_of(comp):
        for c in variants(set_of(comp), m):
            if c != comp:
                q = next((b for a, b in match(m, comp, c).items() if a == o), None)
                if q is not None:
                    mates.append(q)
    if on:
        t = engine.title(o)
        n = base = f"Show {t.lower()}" if kind == 'visible' else t
        taken = {getattr(q.lf, tag) for q in family(comp, m)}
        i = 2
        while n in taken:
            n, i = f"{base} {i}", i + 1
    for q in mates:
        setattr(q.lf, tag, n if on else "")


def rename(o, kind, new):
    tag = TAGS[kind]
    old, comp = getattr(o.lf, tag), main_of(o)
    if comp is None or not new.strip():
        return
    for q in family(comp, engine.tree(engine.scene_of(o))):
        if q == o or (old and getattr(q.lf, tag) == old):
            setattr(q.lf, tag, new.strip())


# ---------------------------------------------------------------- building sets

LOOK = dict(mode='COL', gap=24, pt=24, pr=24, pb=24, pl=24, sx='HUG', sy='HUG', fill_on=False, clip=False, radius=10,
            stroke_on=True, stroke=(.59, .28, 1, 1), stroke_w=1.5, dash_on=True, dash=8, dash_gap=6)


def outside(scene, o):
    """Move a main component out of a page, leaving an instance in its place."""
    p = engine.parent_of(o)
    if p is None:
        return
    lf = o.lf
    n = engine.instance(scene, o, p)
    with engine.quiet():
        for k in ('x', 'y', 'cx', 'cy', 'floating', 'order'):
            setattr(n.lf, k, getattr(lf, k))
        for k in ('sx', 'sy') + (('w',) if lf.sx != 'HUG' else ()) + (('h',) if lf.sy != 'HUG' else ()):
            setattr(n.lf, k, getattr(lf, k))
            engine._override(n, k)
        for k in ('sx', 'sy'):
            if getattr(lf, k) == 'FILL':
                setattr(lf, k, 'FIXED')
        roots = engine.tree(scene).get(None, [])
        engine.reparent(o, None)
        lf.x, lf.y = max(r.lf.x + r.lf.w for r in roots) + 120, min(r.lf.y for r in roots)


def make_set(scene, comps, title, vals):
    """Put main components into one set. vals: a dict of values for each."""
    for c in comps:
        outside(scene, c)
    with engine.quiet():
        s = engine.new_layer(scene, 'FRAME', None, title, x=min(c.lf.x for c in comps) - 24, y=min(c.lf.y for c in comps) - 24,
                             is_set=True, **LOOK)
        for i, (c, v) in enumerate(zip(comps, vals)):
            engine.reparent(c, s, i)
            put_values(c, v)
    engine.refresh(scene)
    return s


def add_variant(scene, comp):
    """A copy of a main component as a new variant, with a set around both when there was none."""
    s = set_of(comp)
    if s is None:
        s = make_set(scene, [comp], engine.title(comp), [{"Style": "Default"}])
    v = values(comp) or {"Style": "Default"}
    k = next(iter(v))
    have, i = axes(s).get(k, []), 2
    while f"Variant {i}" in have:
        i += 1
    n = engine.duplicate(scene, comp, s, whole=True)
    with engine.quiet():
        put_values(n, {**v, k: f"Variant {i}"})
        for q in variants(s):
            if q != n and q.lf.order > comp.lf.order:
                q.lf.order += 1
        n.lf.order = comp.lf.order + 1
    engine.refresh(scene)
    return n


def from_names(comps):
    """Set name and values for components that are combined. "Button/Primary/Large" reads as a name and two values."""
    names = [engine.title(c) for c in comps]
    split = [[p.strip() for p in n.split("/")] for n in names]
    if all(len(p) == len(split[0]) > 1 and p[0] == split[0][0] for p in split):
        keys = ["Style", "Size", "State"] + [f"Option {i}" for i in range(4, 20)]
        return split[0][0], [dict(zip(keys, p[1:])) for p in split]
    words = [n.split() for n in names]
    same = 0
    while all(len(w) > same + 1 and w[same] == words[0][same] for w in words):
        same += 1
    title = " ".join(words[0][:same]) or names[0]
    out, seen = [], {}
    for w, n in zip(words, names):
        v = " ".join(w[same:]) if same else n
        seen[v] = seen.get(v, 0) + 1
        out.append({"Style": v if seen[v] == 1 else f"{v} {seen[v]}"})
    return title, out
