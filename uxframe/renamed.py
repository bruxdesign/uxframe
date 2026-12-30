"""UXFrame was called Layerform up to version 0.15. Files and settings from then keep working: the names saved in them
are brought up to date when they open."""
import bpy

OLD, NEW = "Layerform", "UXFrame"


def _rename(items, old, new):
    x, n = items.get(old), items.get(new)
    if x is None or x.library is not None:
        return
    if n is None:
        x.name = new
    else:
        x.user_remap(n)
        items.remove(x)


def _after():
    """Redraw the layers once with this version. The sidebar remembers its tab by name, so show the tab under its new one."""
    from . import engine
    for s in bpy.data.scenes:
        if s.lf.enabled and s.library is None:
            engine.refresh(s)
    for w in bpy.context.window_manager.windows:
        if w.workspace.get("uxframe"):
            for r in (r for a in w.screen.areas if a.type == 'VIEW_3D' for r in a.regions if r.type == 'UI'):
                try:
                    r.active_panel_category = NEW
                except (AttributeError, TypeError):
                    pass


def update():
    """Bring the open file up to date."""
    old = [ws for ws in bpy.data.workspaces if ws.get("layerform")]
    for ws in old:
        ws["uxframe"] = True
        del ws["layerform"]
    if old and not bpy.app.background:
        bpy.app.timers.register(_after, first_interval=.3)
    for t in [t for t in bpy.data.node_groups if t.name.startswith(OLD + " ") and t.library is None]:
        _rename(bpy.data.node_groups, t.name, NEW + t.name[len(OLD):])
    for t in bpy.data.node_groups:
        if t.library is None and t.bl_idname == 'GeometryNodeTree':
            for p in t.interface.items_tree:
                if p.item_type == 'PANEL' and p.name == f"Filled in by {OLD}":
                    p.name = f"Filled in by {NEW}"
    for o in bpy.data.objects:
        if o.library is None:
            for m in o.modifiers:
                if m.name.startswith(OLD + " "):
                    m.name = NEW + m.name[len(OLD):]
    _rename(bpy.data.texts, f"{OLD} library", f"{NEW} library")
    _rename(bpy.data.collections, f"{OLD} library", f"{NEW} library")


def replace():
    """Both versions can't run side by side, so turn the old one off if it is on. It stays installed."""
    import addon_utils
    for k in [k for k in bpy.context.preferences.addons.keys() if k.rpartition(".")[2] == "layerform"]:
        addon_utils.disable(k, default_set=True)


@bpy.app.handlers.persistent
def _on_load(*_):
    update()


def _first():
    from . import ai
    update()
    ai.saved()          # copies the settings while the old ones are still there


def register():
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.timers.register(_first, first_interval=0)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    if bpy.app.timers.is_registered(_first):
        bpy.app.timers.unregister(_first)
