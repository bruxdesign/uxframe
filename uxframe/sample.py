"""A small travel app that uses every feature: auto layout, components, styles, gradients, shadows."""
from . import engine


def hx(s, a=1.0):
    return tuple(int(s[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (a,)


INK, MUTE, CORAL, PINE, SAND = "17211E", "6F7A76", "F2603C", "0F4C45", "F4EFE6"


def build(s):
    with engine.quiet():
        for name, c in (("Ink", INK), ("Muted", MUTE), ("Coral", CORAL), ("Pine", PINE), ("Sand", SAND),
                        ("Surface", "FFFFFF")):
            if name not in s.lf.tokens:
                t = s.lf.tokens.add()
                t.name, t.color = name, hx(c)
        N = lambda kind, parent, name, **k: engine.new_layer(s, kind, parent, name, order=len(parent.children) if parent
                                                             else 50 + len(engine.tree(s).get(None, [])), **k)

        def frame(parent, name, mode='NONE', pad=0, **k):
            p = (pad,) * 4 if isinstance(pad, (int, float)) else pad
            k.setdefault('clip', False)
            if mode != 'NONE':
                k.setdefault('sx', 'HUG'), k.setdefault('sy', 'HUG')
            if not {'fill', 'fill_token'} & set(k):
                k['fill_on'] = False
            return N('FRAME', parent, name, mode=mode, pt=p[0], pr=p[1], pb=p[2], pl=p[3], **k)

        def text(parent, name, t, size=15, weight='400', token="Ink", **k):
            return N('TEXT', parent, name, text=t, size=size, weight=weight, fill_token=token, **k)

        def card(parent, name, x=0, y=0, title="Azenhas do Mar", place="Sintra, Portugal", price="$148",
                 a="F7B267", b="D1495B"):
            c = frame(parent, name, 'COL', 10, gap=12, sx='FIXED', w=236, x=x, y=y, fill_token="Surface", radius=24,
                      shadow_on=True, shadow=hx("17211E", .14), shadow_y=10, shadow_blur=28)
            pic = frame(c, "Photo", sx='FILL', w=216, h=168, fill=hx(a), grad_on=True, fill2=hx(b), grad_angle=20,
                        radius=16, clip=True)
            N('ELLIPSE', pic, "Sun", x=136, y=28, w=46, h=46, fill=hx("FFF3D6"))
            N('ELLIPSE', pic, "Hill back", x=-60, y=104, w=240, h=150, fill=hx("0F4C45", .55))
            N('ELLIPSE', pic, "Hill front", x=70, y=122, w=250, h=150, fill_token="Pine")
            body = frame(c, "Details", 'COL', (0, 6, 6, 6), gap=4, sx='FILL')
            text(body, "Title", title, 17, '600')
            text(body, "Place", place, 13, '400', "Muted")
            foot = frame(body, "Footer", 'ROW', (8, 0, 0, 0), sx='FILL', main='BETWEEN', cross='CENTER')
            text(foot, "Price", price, 17, '700')
            btn = frame(foot, "Button", 'ROW', (8, 14, 8, 14), fill_token="Coral", radius=99)
            text(btn, "Label", "Book", 13, '600', "Surface")
            return c

        main = card(None, "Stay card", -330, 120)
        main.lf.is_component = True

        phone = frame(None, "Home", 'COL', (64, 24, 0, 24), gap=22, w=393, h=852, sx='FIXED', sy='FIXED',
                      fill_token="Sand", radius=44, clip=True)
        top = frame(phone, "Header", 'ROW', sx='FILL', main='BETWEEN', cross='CENTER')
        hello = frame(top, "Greeting", 'COL', gap=2)
        text(hello, "Hi", "Friday, June 12", 13, '500', "Muted")
        text(hello, "Question", "Where to next?", 28, '700', spacing=-2)
        N('ELLIPSE', top, "Avatar", w=44, h=44, fill=hx("F7B267"), grad_on=True, fill2=hx(CORAL), stroke_on=True,
          stroke=hx("FFFFFF"), stroke_w=3)
        find = frame(phone, "Search", 'ROW', (14, 16, 14, 16), gap=10, sx='FILL', cross='CENTER', fill_token="Surface",
                     radius=16, stroke_on=True, stroke=hx("17211E", .08))
        N('ELLIPSE', find, "Lens", w=14, h=14, fill_on=False, stroke_on=True, stroke_token="Muted", stroke_w=2)
        text(find, "Hint", "Search cliffs, cabins, islands", 15, '400', "Muted", sx='FILL')
        chips = frame(phone, "Filters", 'ROW', gap=8, sx='FILL')
        for i, t in enumerate(("Coast", "Forest", "Desert", "City")):
            c = frame(chips, t, 'ROW', (9, 15, 9, 15), radius=99, fill_token="Pine" if i == 0 else "Surface")
            text(c, "Label", t, 13, '600', "Surface" if i == 0 else "Ink")
        row = frame(phone, "Section title", 'ROW', sx='FILL', main='BETWEEN', cross='CENTER')
        text(row, "Title", "Stays with a view", 18, '600')
        text(row, "All", "See all", 13, '600', "Coral")
        deck = frame(phone, "Cards", 'ROW', gap=14)
        cards = [engine.instance(s, main, deck) for _ in range(2)]
        for i, c in enumerate(cards):
            c.lf.order = i

        trip = frame(phone, "Next trip", 'ROW', 14, gap=14, sx='FILL', cross='CENTER', fill_token="Pine", radius=22)
        d = frame(trip, "Date", 'COL', (9, 13, 9, 13), cross='CENTER', fill=hx("FFFFFF", .14), radius=14)
        text(d, "Month", "JUN", 11, '600', "Surface", spacing=6)
        text(d, "Day", "21", 22, '700', "Surface")
        info = frame(trip, "Info", 'COL', gap=3, sx='FILL')
        text(info, "Name", "Lofoten cabin", 16, '600', "Surface")
        N('TEXT', info, "When", text="In 9 days, 4 nights", size=13, fill=hx("FFFFFF", .72))

        bar = frame(phone, "Tab bar", 'ROW', 8, gap=4, floating=True, x=96, y=768, fill_token="Ink", radius=99,
                    cy='END', cx='CENTER', shadow_on=True, shadow=hx("17211E", .3), shadow_y=12, shadow_blur=24)
        for i, t in enumerate(("Explore", "Trips", "You")):
            c = frame(bar, t + " tab", 'ROW', (10, 14, 10, 14), radius=99, **({'fill_token': "Coral"} if i == 0 else {}))
            text(c, "Label", t, 13, '600', "Surface")

    engine.refresh(s)
    # The second card shows what an instance can change without leaving its main component.
    by = {engine.title(o): o for o in engine.subtree(cards[1]) if o.lf.src}
    for name, t in (("Title", "Isola Bella"), ("Place", "Taormina, Italy"), ("Price", "$212")):
        by[name].lf.text = t
    by["Photo"].lf.fill, by["Photo"].lf.fill2 = hx("9AD1D4"), hx("2A7F9E")
    with engine.quiet():
        bar.lf.x = (phone.lf.w - bar.lf.w) / 2
    engine.refresh(s)
    return phone
