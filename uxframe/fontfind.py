"""Finds fonts installed on this computer by family and style. Reads only the names inside the files."""
import os
import struct
import sys
import bpy

WEIGHTS = {'thin': 100, 'hairline': 100, 'extralight': 200, 'ultralight': 200, 'light': 300, 'regular': 400, 'normal': 400,
           'book': 400, 'roman': 400, 'medium': 500, 'semibold': 600, 'demibold': 600, 'bold': 700, 'extrabold': 800,
           'ultrabold': 800, 'black': 900, 'heavy': 900}
_found = {}         # folder: {(family, weight, italic): path}


def folders():
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        out = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
               os.path.join(os.environ.get("LOCALAPPDATA", home), "Microsoft", "Windows", "Fonts")]
    elif sys.platform == "darwin":
        out = ["/System/Library/Fonts", "/Library/Fonts", os.path.join(home, "Library", "Fonts")]
    else:
        out = ["/usr/share/fonts", "/usr/local/share/fonts", os.path.join(home, ".local", "share", "fonts"),
               os.path.join(home, ".fonts")]
    mine = bpy.context.preferences.filepaths.font_directory
    return ([bpy.path.abspath(mine)] if mine and mine != "//" else []) + out


def style(name):
    """(weight, italic) from a style name such as 'Semi Bold Italic'."""
    s = name.lower().replace("-", "").replace(" ", "").replace("_", "")
    it = "italic" in s or "oblique" in s
    s = s.replace("italic", "").replace("oblique", "")
    return WEIGHTS.get(s, 400 if not s else next((WEIGHTS[k] for k in sorted(WEIGHTS, key=len, reverse=True) if k in s), 400)), it


def read(path):
    """[(family, weight, italic)] for the names a font file goes by."""
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] == b"ttcf":     # a collection: Blender opens the first font in it
            f.seek(12)
            f.seek(struct.unpack(">I", f.read(4))[0])
            head = f.read(12)
        if head[:4] not in (b"\0\1\0\0", b"OTTO", b"true"):
            return []
        n = struct.unpack(">H", head[4:6])[0]
        at = {}
        for _ in range(min(n, 64)):
            tag, _, off, size = struct.unpack(">4sIII", f.read(16))
            at[tag] = off, size
        if b"name" not in at:
            return []
        f.seek(at[b"name"][0])
        t = f.read(min(at[b"name"][1], 1 << 20))
    count, start = struct.unpack(">HH", t[2:6])
    names = {}
    for i in range(count):
        plat, _, lang, what, size, off = struct.unpack(">6H", t[6 + i * 12:18 + i * 12])
        if what not in {1, 2, 16, 17} or (plat == 3 and lang != 0x409 and what in names):
            continue
        raw = t[start + off:start + off + size]
        try:
            names[what] = raw.decode("utf-16-be" if plat in {0, 3} else "mac_roman")
        except UnicodeDecodeError:
            pass
    out = []
    for a, b in ((16, 17), (1, 2)):
        if a in names and b in names:
            out.append((names[a].strip().lower(), *style(names[b])))
    return out


def scan(folder):
    if folder not in _found:
        out = _found[folder] = {}
        for base, dirs, files in os.walk(folder):
            for n in sorted(files):
                if n.lower().endswith((".ttf", ".otf", ".ttc")):
                    try:
                        for k in read(os.path.join(base, n)):
                            out.setdefault(k, os.path.join(base, n))
                    except (OSError, struct.error, IndexError):
                        pass
    return _found[folder]


def find(family, name, beside=""):
    """(path, exact). Looks next to the imported file first."""
    w, it = style(name)
    fam, near = family.strip().lower(), None
    for d in ([beside] if beside else []) + folders():
        if not os.path.isdir(d):
            continue
        have = scan(d)
        if (fam, w, it) in have:
            return have[fam, w, it], True
        for (f, q, i), p in have.items():
            if f == fam:
                far = abs(q - w) + (1000 if i != it else 0)
                if near is None or far < near[0]:
                    near = far, p
    return (near[1], False) if near else ("", False)


def forget():
    _found.clear()
