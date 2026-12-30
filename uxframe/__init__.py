"""UXFrame: a flat design canvas inside Blender."""
from . import renamed, props, engine, motion, view, thumbs, library, ops, pen, figma, shaders, export, web, webops, ui, nodes, templates, align, scroll, brief, ai

_mods = (renamed, props, engine, motion, thumbs, library, ops, pen, figma, shaders, export, webops, ui, nodes, templates, align, scroll, view)


def register():
    renamed.replace()
    for m in _mods:
        m.register()
    ops.register_tool()


def unregister():
    ops.unregister_tool()
    for m in reversed(_mods):
        m.unregister()
    from . import typeset
    typeset._blf.clear()
