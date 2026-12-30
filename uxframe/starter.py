"""A working three-page site for booking swim lanes. Sample content, meant to be replaced."""
from . import engine, shaders, webops


def hx(s, a=1.0):
    return tuple(int(s[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (a,)


TOKENS = (("Ink", "0A2A33"), ("Soft ink", "4B676E"), ("Paper", "FFFFFF"), ("Tile", "E6F4F4"), ("Deep", "06404C"),
          ("Buoy", "D23C1A"), ("Buoy dark", "B02F12"), ("Line", "CFE3E4"))


def build(s, x0=0.0):
    for name, c in TOKENS:
        if name not in s.lf.tokens:
            with engine.quiet():
                t = s.lf.tokens.add()
                t.name, t.color = name, hx(c)
    s.lf.site_name = "Lanes"
    q = engine.quiet()
    q.__enter__()
    order = {}

    def N(kind, parent, name, **k):
        order[parent] = order.get(parent, -1) + 1
        return engine.new_layer(s, kind, parent, name, order=order[parent] + (0 if parent else 500), **k)

    def frame(parent, name, mode='COL', pad=0, **k):
        p = (pad,) * 4 if isinstance(pad, (int, float)) else pad
        k.setdefault('clip', False), k.setdefault('sx', 'HUG'), k.setdefault('sy', 'HUG'), k.setdefault('gap', 0)
        if not {'fill', 'fill_token'} & set(k):
            k['fill_on'] = False
        return N('FRAME', parent, name, mode=mode, pt=p[0], pr=p[1], pb=p[2], pl=p[3], **k)

    def text(parent, name, t, size=16, weight='400', token="Ink", **k):
        return N('TEXT', parent, name, text=t, size=size, weight=weight, fill_token=token, **k)

    def button(parent, name, label, dark=False, **k):
        b = frame(parent, name, 'ROW', (14, 22, 14, 22), radius=12, main='CENTER', cross='CENTER',
                  fill_token="Deep" if dark else "Buoy", role='BUTTON', h_on=True, h_fill_on=True,
                  h_fill=hx("0A2A33" if dark else "B02F12"), p_on=True, p_fill_on=True,
                  p_fill=hx("0A2A33" if dark else "B02F12"), **k)
        text(b, "Label", label, 16, '600', "Paper")
        return b

    def page(name, x, **k):
        return frame(None, name, 'COL', w=1440, h=900, x=x, y=0, sx='FIXED', fill_token="Paper", clip=True, cross='CENTER',
                     **k)

    # ---- the pool card, a component
    card = frame(None, "Pool card", 'COL', 0, w=380, x=x0, y=-620, sx='FIXED', fill_token="Paper", radius=20, clip=True,
                 stroke_on=True, stroke_token="Line", stroke_w=1, h_on=True, h_y=-6)
    pic = N('RECT', card, "Water", w=380, h=200, sx='FILL', fill=hx("3CC4D6"))
    body = frame(card, "Details", 'COL', 22, gap=6, sx='FILL')
    text(body, "Name", "Harbor Baths", 21, '700', sx='FILL')
    text(body, "Facts", "25 m, outdoor, heated", 16, '400', "Soft ink", sx='FILL')
    foot = frame(body, "Booking", 'ROW', (14, 0, 0, 0), sx='FILL', main='BETWEEN', cross='CENTER')
    text(foot, "Next slot", "Next lane 6:30 pm", 16, '600')
    book = frame(foot, "Book button", 'ROW', (9, 16, 9, 16), radius=10, fill_token="Tile", h_on=True, h_fill_on=True,
                 h_fill=hx("CFE3E4"))
    text(book, "Label", "Book", 15, '600')
    card.lf.is_component = True

    home, join, done = page("Home", x0), page("Sign up", x0 + 1600), page("Welcome", x0 + 3200)

    def header(p, full=True):
        h = frame(p, "Header", 'ROW', (16, 40, 16, 40), sx='FILL', main='BETWEEN', cross='CENTER', fill_token="Paper",
                  stick='STICKY' if full else 'NONE')
        bar = frame(h, "Bar", 'ROW', 0, main='BETWEEN', cross='CENTER')
        logo = frame(bar, "Logo", 'ROW', 0, role='LINK', act='PAGE', act_to=home)
        text(logo, "Lanes", "Lanes", 24, '700', spacing=-2)
        return h, bar

    # ---- home
    top, bar = header(home)
    links = frame(top, "Links", 'ROW', 0, gap=32, cross='CENTER')
    menu = frame(bar, "Menu", 'ROW', (10, 16, 10, 16), radius=10, fill_token="Tile", visible=False, role='BUTTON',
                 act='TOGGLE', act_to=links)
    text(menu, "Label", "Menu", 16, '600')

    hero = frame(home, "Hero", 'COL', (0, 40, 72, 40), h=600, gap=20, sx='FILL', sy='FIXED', main='END', cross='CENTER',
                 fill_token="Deep")
    inner = frame(hero, "Hero text", 'COL', 0, gap=18, sx='FILL', max_w=1200)
    text(inner, "Headline", "Book a swim lane near you", 84, '700', "Paper", sx='FILL', max_w=760, spacing=-4,
         line_height=86)
    text(inner, "Intro", "See which pools have a free lane right now, and hold one for an hour.", 20, '500', "Paper",
         sx='FILL', max_w=520, line_height=30)
    calls = frame(inner, "Actions", 'ROW', (10, 0, 0, 0), gap=12, wrap=True, sx='FILL')

    pools = frame(home, "Pools section", 'COL', (88, 40, 88, 40), sx='FILL', cross='CENTER', fill_token="Tile")
    box = frame(pools, "Pools", 'COL', 0, gap=32, sx='FILL', max_w=1200)
    text(box, "Pools title", "Open this evening", 40, '700', sx='FILL', spacing=-2)
    grid = frame(box, "Pool list", 'ROW', 0, gap=24, sx='FILL')

    how = frame(home, "How section", 'COL', (88, 40, 88, 40), sx='FILL', cross='CENTER')
    two = frame(how, "How it works", 'ROW', 0, gap=64, sx='FILL', max_w=1200)
    text(two, "How title", "How booking works", 40, '700', sx='FILL', spacing=-2, line_height=46)
    facts = frame(two, "Answers", 'COL', 0, gap=0, sx='FILL')

    def answer(q, a, last=False):
        b = frame(facts, q, 'COL', 0, sx='FILL')
        r = frame(b, "Question", 'ROW', (18, 0, 18, 0), sx='FILL', main='BETWEEN', cross='CENTER', role='BUTTON')
        text(r, "Label", q, 19, '600')
        text(r, "Sign", "+", 24, '400', "Soft ink")
        t = frame(b, "Answer", 'COL', (0, 0, 20, 0), sx='FILL', shut=True)
        text(t, "Words", a, 17, '400', "Soft ink", sx='FILL', line_height=27)
        r.lf.act, r.lf.act_to = 'TOGGLE', t
        if not last:
            N('RECT', b, "Rule", h=1, sx='FILL', fill_token="Line")
    answer("How long is a booking?", "One hour in a lane shared with up to three people at your pace.")
    answer("What should I bring?", "A towel, a lock and your booking code. Most pools lend floats and fins.")
    answer("Can I cancel?", "Yes, up to two hours before your swim, at no cost.", True)

    def footer(p):
        f = frame(p, "Footer", 'ROW', (28, 40, 28, 40), gap=16, sx='FILL', main='BETWEEN', cross='CENTER',
                  fill_token="Deep")
        text(f, "Note", "Lanes is a sample site made with UXFrame.", 15, '400', "Paper")
        a = frame(f, "Email", 'ROW', 0, role='LINK', act='URL', act_url="mailto:hello@example.com")
        text(a, "Label", "hello@example.com", 15, '600', "Paper")
    footer(home)

    def nav(name, label, **k):
        a = frame(links, name, 'ROW', (6, 0, 6, 0), role='LINK', h_on=True, h_opacity=60, **k)
        text(a, "Label", label, 16, '500')
    nav("Pools link", "Pools", act='SCROLL', act_to=pools)
    nav("How link", "How it works", act='SCROLL', act_to=how)
    button(links, "Sign up button", "Sign up", True, act='PAGE', act_to=join)
    button(calls, "Find a lane", "Find a lane", act='SCROLL', act_to=pools)

    # ---- sign up
    header(join, False)
    mid = frame(join, "Sign up section", 'COL', (72, 20, 120, 20), sx='FILL', sy='FILL', cross='CENTER', main='CENTER',
                fill_token="Tile")
    form = frame(mid, "Sign up form", 'COL', 32, gap=18, sx='FILL', max_w=440, radius=24, fill_token="Paper", role='FORM',
                 act='PAGE', act_to=done)
    text(form, "Form title", "Create your account", 30, '700', sx='FILL', spacing=-2)
    text(form, "Form intro", "We send your booking codes to this address.", 16, '400', "Soft ink", sx='FILL')

    def field(name, hint, kind):
        f = frame(form, f"{name} field", 'ROW', (15, 16, 15, 16), sx='FILL', radius=12, stroke_on=True,
                  stroke_token="Line", stroke_w=1.5, fill_token="Paper", cross='CENTER')
        text(f, "Hint", hint, 17, '400', "Soft ink", sx='FILL', role='INPUT', field=kind, required=True, alt=name)
    field("Name", "Your name", 'text')
    field("Email", "you@example.com", 'email')
    button(form, "Create account button", "Create account").lf.sx = 'FILL'

    # ---- welcome
    header(done, False)
    hi = frame(done, "Welcome section", 'COL', (72, 20, 120, 20), gap=20, sx='FILL', sy='FILL', cross='CENTER', main='CENTER',
               fill_token="Tile")
    text(hi, "Welcome title", "You're in", 56, '700', spacing=-3)
    text(hi, "Welcome intro", "Pick a pool and your first lane is on us.", 19, '400', "Soft ink", align='CENTER')
    button(hi, "Back to pools", "See open pools", act='PAGE', act_to=home)
    for p in (join, done):
        p.lf.sy = 'FIXED'

    # ---- copies of the card, each with its own words
    names = (("Harbor Baths", "25 m, outdoor, heated", "Next lane 6:30 pm"),
             ("Mill Street Pool", "50 m, indoor", "Next lane 7:00 pm"),
             ("Cedar Lido", "33 m, outdoor", "Next lane 7:45 pm"))
    cards = [engine.instance(s, card, grid) for _ in names]
    for i, c in enumerate(cards):
        c.lf.order = i
        c.lf.sx = 'FILL'
        c.lf.overrides = "sx"
    home.lf.page_title, home.lf.page_desc = "Lanes: book a swim lane near you", \
        "See which pools have a free lane right now, and hold one for an hour."
    q.__exit__(None, None, None)

    def water(o, deep, shallow, **vals):
        o.lf.shader = shaders.make(s, 'WATER')
        for c in shaders.controls(o.lf.shader):
            c.default_value = shaders.hx(deep) if c.name == "Deep" else shaders.hx(shallow) if c.name == "Shallow" \
                else vals.get(c.name, c.default_value)
    water(pic, "0B5FA5", "3CC4D6")
    water(hero, "05323D", "0B7C8C", Scale=4.2, Light=.22)
    engine.refresh(s)
    for c, tones in zip(cards[1:], (("0A6B62", "5FD0B4"), ("173F8A", "6FA8F0"))):
        water(next(o for o in engine.subtree(c) if engine.title(o) == "Water"), *tones)
    for c, words in zip(cards, names):
        by = {engine.title(o): o for o in engine.subtree(c)}
        for k, w in zip(("Name", "Facts", "Next slot"), words):
            by[k].lf.text = w
        by["Book button"].lf.act, by["Book button"].lf.act_to = 'PAGE', join
        by["Book button"].lf.alt = f"Book a lane at {words[0]}"

    # ---- phones
    small = webops.add_size(s, home, 390, 767, "Phone")
    twin = {o.lf.src: o for o in engine.subtree(small)}
    with engine.quiet():
        def put(o, **k):
            for n, v in k.items():
                setattr(twin[o].lf, n, v)
                engine._override(twin[o], n)
        put(menu, visible=True)
        # The menu opens underneath the bar.
        put(top, mode='COL', wrap=False, cross='START', pl=20, pr=20)
        put(bar, sx='FILL')
        put(links, shut=True, mode='COL', wrap=False, cross='START', sx='FILL', gap=8, pt=14)
        put(hero, h=520, pb=40)
        put(two, gap=24)
    webops.add_size(s, join, 390, 767, "Phone")
    webops.add_size(s, done, 390, 767, "Phone")
    engine.refresh(s)
    return home
