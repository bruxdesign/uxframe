"""Ask an AI to make or change a design. People bring their own account: a key for a service, or a model on their computer.

What is sent: the prompt, the color styles, component names and the layers it is about, and a picture only when asked to.
What comes back is a description of layers, which brief.py turns into a design. The key is kept in a file of its own that only
this user can read. It never goes into a .blend file."""
import base64
import json
import os
import ssl
import tempfile
import textwrap
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import Operator
from . import brief, engine, export, ui, view

#          name, address, how it talks, key from the system, where to get a key, where to pick a model first
SERVICES = {
    'CLAUDE': ("Claude", "https://api.anthropic.com/v1", 'CLAUDE', "ANTHROPIC_API_KEY", "https://platform.claude.com/settings/keys"),
    'OPENAI': ("OpenAI", "https://api.openai.com/v1", 'OPENAI', "OPENAI_API_KEY", "https://platform.openai.com/api-keys"),
    'GEMINI': ("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", 'OPENAI', "GEMINI_API_KEY", "https://aistudio.google.com/apikey"),
    'ROUTER': ("OpenRouter", "https://openrouter.ai/api/v1", 'OPENAI', "OPENROUTER_API_KEY", "https://openrouter.ai/keys"),
    'LOCAL': ("Ollama, on this computer", "http://localhost:11434/v1", 'OPENAI', "", "https://ollama.com/download"),
    'OTHER': ("Another address", "", 'OPENAI', "", ""),
}
IDEAS = ("A sign-up screen for a phone, with email and password", "A checkout screen with a short order summary",
         "A landing page with a headline, three benefits and a footer", "A settings screen with grouped switches",
         "Three versions of this, each with another layout", "A dark version of this", "Tidy up the spacing and the hierarchy",
         "Make this work on a phone", "Write better text for this, short and friendly", "An empty state for this screen")
PING = 300              # seconds without a word before giving up
LONGEST = 4_000_000     # letters in one answer

state = {'job': None, 'models': {}, 'last': None, 'error': "", 'busy': ""}
_saved = None


# ---------------------------------------------------------------- the key and choices, kept on this computer

def _folder():
    try:
        return bpy.utils.extension_path_user(__package__, create=True)
    except ValueError:              # not installed as an extension
        return os.path.join(bpy.utils.user_resource('CONFIG'), "uxframe")


def saved():
    global _saved
    if _saved is None:
        try:
            mine = os.path.join(_folder(), "ai.json")
            old = os.path.join(os.path.dirname(os.path.dirname(mine)), "layerform", "ai.json")      # from before the add-on was renamed
            moved = not os.path.exists(mine) and os.path.exists(old)
            with open(old if moved else mine, encoding="utf-8") as f:
                _saved = json.load(f)
        except (OSError, ValueError):
            _saved, moved = {}, False
        if not isinstance(_saved, dict):
            _saved = {}
        for k in ('keys', 'model'):
            if not isinstance(_saved.get(k), dict):
                _saved[k] = {}
        if moved:
            try:
                save()
            except OSError:
                pass
    return _saved


def save():
    d = _folder()
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "ai.json")
    fd, tmp = tempfile.mkstemp(dir=d, prefix="ai-")         # made readable for this user only
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(saved(), f)
        os.replace(tmp, p)
    except OSError:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def service():
    s = saved().get('service')
    return s if s in SERVICES else 'CLAUDE'


def key_of(s):
    return saved()['keys'].get(s, "") or os.environ.get(SERVICES[s][3] or "-", "")


def address(s):
    if s != 'OTHER':
        return SERVICES[s][1]
    return saved().get('url', "").strip().rstrip("/")


def nearby(url):
    """Is this address on this computer or the network at home? Only then may the connection be unprotected."""
    h = (urllib.parse.urlsplit(url).hostname or "").lower()
    p = h.split(".")
    return h in {"localhost", "::1"} or h.endswith((".local", ".localhost")) or len(p) == 4 and all(q.isdigit() for q in p) and (
        p[0] in {"10", "127"} or p[:2] == ["192", "168"] or p[0] == "172" and 16 <= int(p[1]) <= 31)


def why_not(s):
    """What still has to be set up, or None."""
    u = address(s)
    if not u:
        return "Fill in the address of the service"
    if urllib.parse.urlsplit(u).scheme not in {"http", "https"}:
        return "The address has to start with https://"
    if u.startswith("http:") and not nearby(u):
        return "The address has to start with https://, or your key could be read along the way"
    if s in {'CLAUDE', 'OPENAI', 'GEMINI', 'ROUTER'} and not key_of(s):
        return "Paste a key first"
    host = urllib.parse.urlsplit(u).hostname
    if not bpy.app.online_access and host not in {"localhost", "127.0.0.1", "::1"}:
        return "OFFLINE"
    return None


# ---------------------------------------------------------------- talking to a service

class Trouble(Exception):
    pass


class _Stay(urllib.request.HTTPRedirectHandler):
    """Following a redirect would hand the key to whoever it points to."""
    def redirect_request(self, *a):
        return None


def _opener():
    try:
        import certifi
        c = ssl.create_default_context(cafile=certifi.where())
    except (ImportError, OSError):
        c = ssl.create_default_context()
    return urllib.request.build_opener(_Stay, urllib.request.HTTPSHandler(context=c))


def _headers(s, key):
    h = {'Content-Type': "application/json", 'User-Agent': "UXFrame"}
    if key:
        h['Authorization'] = "Bearer " + key
    if SERVICES[s][2] == 'CLAUDE':
        h['anthropic-version'] = "2026-10-21"
    return h


def _reason(e, name):
    """An error from a service in plain words."""
    said = ""
    try:
        d = json.loads(e.read(20000))
        d = d[0] if isinstance(d, list) and d else d
        d = d.get('error', d) if isinstance(d, dict) else {}
        said = str(d.get('message', "") if isinstance(d, dict) else d)[:240]
    except Exception:
        pass
    low = said.lower()
    if e.code in {401, 403}:
        return f"{name} didn't accept the key. Check it, or make a new one", said
    if e.code == 402 or any(w in low for w in ("credit", "quota", "billing", "balance")):
        return f"The {name} account has no credit left, or reached its limit", said
    if e.code == 404:
        return f"{name} doesn't know this model. Choose another one", said
    if e.code == 413 or "context" in low or "too long" in low:
        return "The design is too large for this model. Select a smaller part of it", said
    if e.code == 429:
        return f"{name} asks to slow down. Wait a minute and try again", said
    if e.code >= 500:
        return f"{name} is busy or has a problem. Try again in a moment", said
    if 300 <= e.code < 400:
        return "This address sends you somewhere else. Fill in the final address", said
    return f"{name} refused the request ({e.code})", said


def _wrap(e, name, url):
    if isinstance(e, urllib.error.HTTPError):
        return Trouble(*_reason(e, name))
    r = getattr(e, "reason", e)
    if isinstance(r, ssl.SSLError):
        return Trouble(f"Couldn't make a secure connection to {name}", str(r)[:200])
    if isinstance(r, (TimeoutError,)):
        return Trouble(f"{name} took too long to answer", "")
    host = urllib.parse.urlsplit(url).hostname
    if nearby(url):
        return Trouble(f"Nothing answers at {host}. Is the program running?", str(r)[:200])
    return Trouble(f"Couldn't reach {name}. Check your internet connection", str(r)[:200])


def fetch_models(s, key, url):
    """[(id, name, longest answer or 0)], newest first."""
    name = SERVICES[s][0].split(",")[0]
    u = url + "/models" + ("?limit=200" if SERVICES[s][2] == 'CLAUDE' else "")
    try:
        with _opener().open(urllib.request.Request(u, headers=_headers(s, key)), timeout=30) as r:
            d = json.loads(r.read(20_000_000))
    except (OSError, ValueError) as e:
        raise (_wrap(e, name, url) if isinstance(e, OSError) else Trouble(f"{name} gave an answer that couldn't be read", "")) from None
    rows = d.get('data') if isinstance(d, dict) else None
    out = []
    for m in rows if isinstance(rows, list) else ():
        i = str(m.get('id', "")) if isinstance(m, dict) else ""
        low = i.lower()
        if not i or s in {'OPENAI', 'GEMINI'} and any(w in low for w in (
                "embed", "tts", "audio", "image", "realtime", "transcribe", "whisper", "moderation", "dall", "sora", "veo", "imagen", "instruct", "live", "babbage", "davinci", "aqa")):
            continue
        i = i.removeprefix("models/")
        t = m.get('created_at') or m.get('created') or 0
        n = m.get('max_tokens') if SERVICES[s][2] == 'CLAUDE' else 0
        out.append((i, str(m.get('display_name') or m.get('name') or i)[:80], n if isinstance(n, int) else 0, str(t)))
    if not out:
        raise Trouble(f"{name} has no models to choose from", "Download one first, for example with: ollama pull" if s == 'LOCAL' else "")
    if s in {'CLAUDE', 'OPENAI', 'ROUTER'}:
        out.sort(key=lambda m: m[3], reverse=True)
    return [m[:3] for m in out]


def first_choice(s, models):
    """A sensible model to begin with. People can pick any other."""
    likes = {'CLAUDE': ("sonnet", "opus"), 'GEMINI': ("flash",), 'ROUTER': ("sonnet", "gpt", "gemini")}.get(s, ())
    dull = ("mini", "nano", "lite", "pro", "free", "preview", "-exp", "chat-latest", "codex", "search")
    for w in likes:
        for m in reversed(models) if s == 'GEMINI' else models:
            if w in m[0].lower() and not any(q in m[0].lower() for q in dull):
                return m[0]
    if s == 'OPENAI':
        return next((m[0] for m in models if m[0].startswith("gpt") and not any(q in m[0] for q in dull)), models[0][0])
    return models[0][0]


class Job:
    """One question to a service, asked from a thread of its own so Blender keeps working."""

    def __init__(self, s, model, key, url, system, turns, longest=0):
        self.s, self.model, self.key, self.url, self.system, self.turns = s, model, key, url, system, turns
        self.name = SERVICES[s][0].split(",")[0] if s != 'OTHER' else "The service"
        self.longest = min(longest or 32000, 64000)
        self.text, self.said, self.more = [], "", ""
        self.done = self.stop = self.cut = False
        self.used, self.began, self.size, self.reply = [0, 0], time.time(), 0, None

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def cancel(self):
        self.stop = True
        r = self.reply
        if r is not None:
            try:
                r.fp.raw._sock.shutdown(2)      # wakes the thread up at once
            except (AttributeError, OSError):
                pass

    def body(self, plain=False):
        if SERVICES[self.s][2] == 'CLAUDE':
            return {'model': self.model, 'max_tokens': self.longest, 'system': self.system, 'stream': True, 'messages': [
                {'role': r, 'content': ([{'type': 'image', 'source': {'type': 'base64', 'media_type': m, 'data': d}} for m, d in pics] +
                                        [{'type': 'text', 'text': t}]) if pics else t} for r, t, pics in self.turns]}
        b = {'model': self.model, 'stream': True, 'messages': [{'role': 'system', 'content': self.system}] + [
            {'role': r, 'content': ([{'type': 'text', 'text': t}] + [{'type': 'image_url', 'image_url': {'url': f"data:{m};base64,{d}"}} for m, d in pics])
             if pics else t} for r, t, pics in self.turns]}
        if not plain:
            b['stream_options'] = {'include_usage': True}
        return b

    def run(self):
        try:
            for i in range(3):
                try:
                    self.ask(plain=i > 0 and self.plain)
                    break
                except urllib.error.HTTPError as e:
                    if i < 2 and e.code in {502, 503, 529} and not self.stop:
                        time.sleep(2 + 3 * i)
                        continue
                    if i == 0 and e.code in {400, 422} and SERVICES[self.s][2] == 'OPENAI':     # some don't know every setting
                        t = _reason(e, self.name)
                        if "stream_options" in t[1] or "include_usage" in t[1] or self.s in {'LOCAL', 'OTHER'}:
                            self.plain = True
                            continue
                        raise Trouble(*t)
                    raise
        except Trouble as e:
            self.said, self.more = e.args[0], e.args[1] if len(e.args) > 1 else ""
        except (OSError, ValueError) as e:
            if not self.stop:
                w = _wrap(e, self.name, self.url) if isinstance(e, OSError) else Trouble(f"{self.name} gave an answer that couldn't be read", "")
                self.said, self.more = w.args[0], w.args[1] if len(w.args) > 1 else ""
        except Exception as e:          # a thread must never end without saying so
            self.said, self.more = "Something went wrong while asking", f"{type(e).__name__}: {e}"[:200]
        finally:
            self.key = ""
            self.done = True

    plain = False

    def ask(self, plain):
        path = "/messages" if SERVICES[self.s][2] == 'CLAUDE' else "/chat/completions"
        q = urllib.request.Request(self.url + path, json.dumps(self.body(plain)).encode(), {**_headers(self.s, self.key), 'Accept': "text/event-stream"})
        with _opener().open(q, timeout=PING) as r:
            self.reply = r
            if "json" in r.headers.get('Content-Type', ""):         # it answered in one piece
                self.whole(json.loads(r.read(LONGEST)))
                return
            for line in r:
                if self.stop:
                    return
                if line.startswith(b"data:"):
                    d = line[5:].strip()
                    if d == b"[DONE]":
                        return
                    if d:
                        self.piece(json.loads(d))
                if self.size > LONGEST:
                    raise Trouble("The answer never ended, so it was stopped", "")
        if not self.text and not self.stop:
            raise Trouble(f"{self.name} gave an empty answer. Try again, or choose another model", "")

    def add(self, t):
        if isinstance(t, str) and t:
            self.text.append(t)
            self.size += len(t)

    def whole(self, d):
        if isinstance(d.get('error'), dict):
            raise Trouble(f"{self.name} reported a problem", str(d['error'].get('message', ""))[:240])
        if SERVICES[self.s][2] == 'CLAUDE':
            for c in d.get('content') or ():
                self.add(c.get('text'))
            self.ended(d.get('stop_reason'))
        else:
            c = (d.get('choices') or [{}])[0]
            self.add((c.get('message') or {}).get('content'))
            self.ended(c.get('finish_reason'))
        self.count(d.get('usage'))

    def piece(self, d):
        if not isinstance(d, dict):
            return
        if d.get('type') == 'error' or isinstance(d.get('error'), dict):
            e = d.get('error') or {}
            busy = "overload" in str(e.get('type', "")).lower()
            raise Trouble(f"{self.name} is busy. Try again in a moment" if busy else f"{self.name} reported a problem", str(e.get('message', ""))[:240])
        if SERVICES[self.s][2] == 'CLAUDE':
            t = d.get('type')
            if t == 'content_block_delta':
                self.add((d.get('delta') or {}).get('text'))
            elif t == 'message_start':
                self.count((d.get('message') or {}).get('usage'))
            elif t == 'message_delta':
                self.count(d.get('usage'))
                self.ended((d.get('delta') or {}).get('stop_reason'))
        else:
            for c in d.get('choices') or ():
                self.add((c.get('delta') or {}).get('content'))
                self.ended(c.get('finish_reason'))
            self.count(d.get('usage'))

    def ended(self, why):
        if why in {'max_tokens', 'length', 'model_context_window_exceeded'}:
            self.cut = True
        elif why in {'refusal', 'content_filter'}:
            raise Trouble(f"{self.name} declined this request. Try wording it differently", "")

    def count(self, u):
        if isinstance(u, dict):
            a = [u.get('input_tokens', u.get('prompt_tokens')), u.get('output_tokens', u.get('completion_tokens'))]
            self.used = [v if isinstance(v, int) and v else w for v, w in zip(a, self.used)]


# ---------------------------------------------------------------- asking about a design

def about(ctx):
    """The layers a prompt is about."""
    return engine.selected(ctx)


def _picture(scene, o):
    f = tempfile.mkdtemp(prefix="lf_ai")
    p = os.path.join(f, "a.png")
    try:
        export.render_png(scene, o, p, max(.1, min(2, 1200 / max(o.lf.w, o.lf.h, 1))))
        with open(p, "rb") as h:
            return "image/png", base64.b64encode(h.read()).decode()
    finally:
        if os.path.exists(p):
            os.remove(p)
        os.rmdir(f)


def _attached(path):
    path = bpy.path.abspath(path)
    kind = {'.png': "image/png", '.jpg': "image/jpeg", '.jpeg': "image/jpeg", '.webp': "image/webp"}.get(os.path.splitext(path)[1].lower())
    if not kind:
        raise Trouble("Attach a PNG, JPG or WebP picture", "")
    try:
        if os.path.getsize(path) > 4_500_000:
            raise Trouble("The attached picture is too large. Keep it under 4.5 MB", "")
        with open(path, "rb") as f:
            return kind, base64.b64encode(f.read()).decode()
    except OSError:
        raise Trouble("The attached picture can't be found", "") from None


def ask(ctx, prompt, objs, fixing=False):
    """Start asking. The answer is carried out when it is complete."""
    s, sc = service(), ctx.scene
    design, ids, left = brief.describe(sc, objs)
    w = ctx.window_manager
    pics, extra = [], ""
    if w.lf_ai_file and not fixing:
        pics.append(_attached(w.lf_ai_file))
        extra += "\nThe attached picture is a reference from the person, such as a sketch or a screenshot. Follow its structure."
    if w.lf_ai_look and objs:
        pics += [_picture(sc, o) for o in objs[:3]]
        extra += f"\nThe last {min(3, len(objs))} attached picture(s) show how the selected layers look now." if pics else ""
    if objs:
        extra += "\nThe request is about the selected layers. Change them in place, unless the request asks for something beside them, such as versions."
    else:
        extra += "\nNothing is selected. Unless the request says otherwise, make a new artboard."
    if left:
        extra += "\nPart of the design was too large to show. Don't remove or rebuild what you can't see."
    talk = [t for t in (state.get('talk') or []) if t[0] == sc.name][-3:]
    before = "".join(f"\n- They asked: {a}\n  You answered: {b}" for _, a, b in talk)
    text = f"CURRENT DESIGN\n{design}\n" + (f"\nEARLIER IN THIS CONVERSATION{before}\n" if before else "") + f"\nREQUEST\n{prompt}\n{extra}"
    models = state['models'].get(s) or []
    model = saved()['model'].get(s, "")
    job = Job(s, model, key_of(s), address(s), brief.guide(), [('user', text, pics)], next((m[2] for m in models if m[0] == model), 0))
    job.prompt, job.ids, job.scene, job.objs, job.fixing = prompt, ids, sc.name, [o.name for o in objs], fixing
    state.update(job=job, error="", more="", last=None if not fixing else state['last'])
    job.start()
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=.2)
    return job


def _redraw():
    for w in bpy.context.window_manager.windows if bpy.context.window_manager else ():
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                a.tag_redraw()


def _tick():
    job = state['job']
    if job is None:
        return None
    if not job.done:
        _redraw()
        return .25
    w = next((w for w in bpy.context.window_manager.windows if w.scene.name == job.scene), None)
    busy = view.state['busy'] or view.state['edit'] or view.state['path'] or view.state['grad']
    if not job.stop and not job.said and (busy or w and w.view_layer.objects.active and w.view_layer.objects.active.mode != 'OBJECT'):
        return .25                          # never change a design under someone's hands
    state['job'] = None
    if not job.stop:
        finish(job, w)
    _redraw()
    return None


def finish(job, window=None):
    """Carry out an answer that is complete."""
    if job.said:
        state.update(error=job.said, more=job.more)
        return
    sc = bpy.data.scenes.get(job.scene)
    if sc is None or not sc.lf.enabled:
        state.update(error="The design this was for isn't open anymore", more="")
        return
    try:
        answer = brief.parse("".join(job.text))
    except ValueError:
        state.update(error="The answer was cut off because it got too long. Ask for less at once" if job.cut else
                     "The answer wasn't a usable design. Try again, or choose a stronger model", more="")
        return
    b = brief.apply(sc, answer, job.ids)
    said = brief.words(answer.get('say') or "", 400).strip()
    new = [sc.objects[n] for n in b.made if n in sc.objects]
    old = [sc.objects[n] for n in dict.fromkeys(b.changed) if n in sc.objects]
    if not new and not old and not b.gone:
        state.update(error=said or "The answer changed nothing. Try wording it differently", more="")
        return
    asked = [sc.objects[n] for n in job.objs if n in sc.objects]
    show = [o for o in new if not any(p.name in b.made for p in engine.chain(o)[:-1])] or asked or old
    roots = list(dict.fromkeys([*new, *(asked or old)]))
    state['last'] = {'say': said or "Done", 'made': [o.name for o in show], 'notes': b.notes, 'bad': brief.problems(sc, roots)[:12], 'used': job.used,
                     'scene': sc.name, 'cut': job.cut}
    state.setdefault('talk', []).append((sc.name, job.prompt[:600], said[:300]))
    del state['talk'][:-12]
    w = bpy.context.window_manager
    if w.lf_ai_prompt.strip() == job.prompt.strip():     # used up. It can be brought back from the ideas
        state['asked'], w.lf_ai_prompt = job.prompt, ""
        w.lf_ai_file = ""
    if window is None:
        return
    area = next((a for a in window.screen.areas if a.type == 'VIEW_3D'), None)
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    with bpy.context.temp_override(window=window, **({'area': area, 'region': region} if region else {})):
        c = bpy.context
        c.view_layer.update()
        engine.select(c, show)
        bpy.ops.ed.undo_push(message="AI: " + job.prompt[:40])
        boards = [o for o in new if engine.is_page(o)]
        if area and boards:
            from . import ops
            ops.fit(area, boards)


# ---------------------------------------------------------------- operators

def _service_items(self, ctx):
    return _items


_items = [(k, v[0], {'LOCAL': "Free and private, with models you downloaded. Quality depends on the model",
                     'OTHER': "Anything that works like OpenAI's chat completions, such as LM Studio or a server at work"}.get(k, f"Uses your own {v[0]} account"))
          for k, v in SERVICES.items()]


def _set_service(self, v):
    saved()['service'] = _items[v][0]
    state.update(error="", more="")
    save()


def _set_key(self, v):
    s = service()
    if v and not v.strip("•"):         # only looked at
        return
    v = "".join(v.replace("•", "").split())
    if v:
        saved()['keys'][s] = v
    else:
        saved()['keys'].pop(s, None)
    state['models'].pop(s, None)
    save()


def _set_url(self, v):
    saved()['url'] = v.strip()
    state['models'].pop('OTHER', None)
    save()


class LF_OT_ai_connect(Operator):
    """Check the connection and get the list of models"""
    bl_idname = "uxframe.ai_connect"
    bl_label = "Connect"
    bl_options = {'INTERNAL'}

    def execute(self, ctx):
        s = service()
        w = why_not(s)
        if w:
            state.update(error="" if w == 'OFFLINE' else w, more="")
            return {'CANCELLED'}
        key, url = key_of(s), address(s)
        state.update(busy="Connecting", error="", more="")
        got = []

        def run():
            try:
                got.append(fetch_models(s, key, url))
            except Trouble as e:
                got.append(e)
            except Exception as e:
                got.append(Trouble("Something went wrong while connecting", f"{type(e).__name__}: {e}"[:200]))

        def wait():
            if not got:
                return .2
            state['busy'] = ""
            if isinstance(got[0], Trouble):
                state.update(error=got[0].args[0], more=got[0].args[1])
            else:
                state['models'][s] = got[0]
                if saved()['model'].get(s) not in {m[0] for m in got[0]}:
                    saved()['model'][s] = first_choice(s, got[0])
                saved()['ready'] = sorted({*saved().get('ready', ()), s})
                save()
            _redraw()
            return None
        threading.Thread(target=run, daemon=True).start()
        bpy.app.timers.register(wait, first_interval=.1)
        return {'FINISHED'}


_list = []


class LF_OT_ai_model(Operator):
    """Choose which model answers. Larger ones design better and cost more"""
    bl_idname = "uxframe.ai_model"
    bl_label = "Choose a model"
    bl_property = "model"
    bl_options = {'INTERNAL'}

    def items(self, ctx):
        _list[:] = [(m[0], m[1], m[0]) for m in state['models'].get(service(), ())] or [('-', "Connect first", "")]
        return _list
    model: EnumProperty(items=items)

    def invoke(self, ctx, ev):
        if not state['models'].get(service()):
            bpy.ops.uxframe.ai_connect()
            self.report({'INFO'}, "Getting the list of models. Click again in a moment")
            return {'CANCELLED'}
        ctx.window_manager.invoke_search_popup(self)
        return {'FINISHED'}

    def execute(self, ctx):
        if self.model != '-':
            saved()['model'][service()] = self.model
            save()
            _redraw()
        return {'FINISHED'}


class LF_OT_ai_forget(Operator):
    """Remove the saved key from this computer"""
    bl_idname = "uxframe.ai_forget"
    bl_label = "Forget key"
    bl_options = {'INTERNAL'}

    def execute(self, ctx):
        s = service()
        saved()['keys'].pop(s, None)
        saved()['ready'] = [q for q in saved().get('ready', ()) if q != s]
        state['models'].pop(s, None)
        save()
        _redraw()
        return {'FINISHED'}


class LF_OT_ai_idea(Operator):
    """Use this as the prompt"""
    bl_idname = "uxframe.ai_idea"
    bl_label = "Idea"
    bl_options = {'INTERNAL'}
    n: IntProperty()

    def execute(self, ctx):
        ctx.window_manager.lf_ai_prompt = state.get('asked', "") if self.n < 0 else IDEAS[self.n % len(IDEAS)]
        return {'FINISHED'}


class LF_MT_ai_ideas(bpy.types.Menu):
    bl_label = "Ideas"

    def draw(self, ctx):
        if state.get('asked'):
            self.layout.operator("uxframe.ai_idea", text="Last prompt: " + textwrap.shorten(state['asked'], 50, placeholder="…"), icon='RECOVER_LAST').n = -1
            self.layout.separator()
        for i, t in enumerate(IDEAS):
            if i == 4:
                self.layout.separator()
                self.layout.label(text="With something selected")
            self.layout.operator("uxframe.ai_idea", text=t).n = i


class LF_OT_ai_ask(Operator):
    """Send the prompt, your color styles, component names and the layers it is about to the service you chose"""
    bl_idname = "uxframe.ai_ask"
    bl_label = "Ask AI"
    bl_options = {'INTERNAL'}
    fix: BoolProperty(options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled and state['job'] is None and ctx.mode == 'OBJECT'

    def execute(self, ctx):
        s = service()
        w = why_not(s) or (None if saved()['model'].get(s) else "Choose a model first")
        if w:
            state.update(error="Blender's internet access is off" if w == 'OFFLINE' else w, more="")
            return {'CANCELLED'}
        objs, last = about(ctx), state['last']
        if self.fix and last and last['bad']:
            objs = []
            for n in last['made'] or [q[0] for q in last['bad']]:
                o = ctx.scene.objects.get(n)
                if o is not None and engine.is_layer(o):
                    objs.append(o)
            prompt = "Fix these problems and change nothing else:\n" + "\n".join("- " + t for _, t in last['bad'])
        else:
            prompt = ctx.window_manager.lf_ai_prompt.strip()
        if not prompt:
            state.update(error="Write what you would like first", more="")
            return {'CANCELLED'}
        try:
            ask(ctx, prompt, objs, self.fix)
        except Trouble as e:
            state.update(error=e.args[0], more=e.args[1])
            return {'CANCELLED'}
        return {'FINISHED'}


class LF_OT_ai_stop(Operator):
    """Stop waiting. Nothing changes in the design"""
    bl_idname = "uxframe.ai_stop"
    bl_label = "Cancel"
    bl_options = {'INTERNAL'}

    def execute(self, ctx):
        if state['job']:
            state['job'].cancel()
            state['job'] = None
        _redraw()
        return {'FINISHED'}


class LF_OT_ai_write(Operator):
    """Write a longer prompt in a wide window"""
    bl_idname = "uxframe.ai_write"
    bl_label = "Ask AI"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, ctx):
        return LF_OT_ai_ask.poll(ctx)

    def invoke(self, ctx, ev):
        return ctx.window_manager.invoke_props_dialog(self, width=720, confirm_text="Ask")

    def draw(self, ctx):
        l, w = self.layout, ctx.window_manager
        l.label(text=target(ctx), icon='RESTRICT_SELECT_OFF')
        r = l.row()
        r.scale_y = 1.3
        r.activate_init = True
        r.prop(w, "lf_ai_prompt", text="", placeholder="What would you like to make or change?")
        for t in textwrap.wrap(w.lf_ai_prompt, 100)[:8] if len(w.lf_ai_prompt) > 120 else ():
            l.label(text=t)
        extras(l, w, bool(about(ctx)))

    def execute(self, ctx):
        return bpy.ops.uxframe.ai_ask()


class LF_OT_ai_show(Operator):
    """Select this layer"""
    bl_idname = "uxframe.ai_show"
    bl_label = "Show layer"
    bl_options = {'INTERNAL'}
    name: StringProperty()
    say: StringProperty()

    @classmethod
    def description(cls, ctx, p):
        return p.say + "\n\nClick to select this layer"

    def execute(self, ctx):
        o = ctx.scene.objects.get(self.name)
        if o is not None and engine.is_layer(o):
            engine.select(ctx, [o])
            view.redraw()
        return {'FINISHED'}


# ---------------------------------------------------------------- panels

def target(ctx):
    objs = about(ctx)
    if not objs:
        return "Makes a new artboard"
    return f"About “{engine.title(objs[0])[:24]}”" if len(objs) == 1 else f"About {len(objs)} layers"


def extras(l, w, some=True):
    r = l.row(align=True)
    r.prop(w, "lf_ai_file", text="", placeholder="Attach a sketch or screenshot")
    if w.lf_ai_file:
        r.operator("wm.context_set_string", text="", icon='X').data_path = "window_manager.lf_ai_file"
    if some:
        l.prop(w, "lf_ai_look")


def lines(l, t, width, icon='NONE', most=6):
    c = l.column(align=True)
    c.scale_y = .85
    for i, q in enumerate(textwrap.wrap(t, width)[:most]):
        c.label(text=q, icon=icon if i == 0 else 'BLANK1' if icon != 'NONE' else 'NONE')


def _wide(ctx):
    r = next((r for r in ctx.area.regions if r.type == 'UI'), None) if ctx.area else None
    return max(20, int((r.width if r else 280) / (7.6 * ctx.preferences.system.ui_scale)) - 4)


def setup(l, ctx, wide):
    """Choosing a service and connecting to it."""
    w, s = ctx.window_manager, service()
    l.prop(w, "lf_ai_service", text="")
    if s == 'OTHER':
        l.prop(w, "lf_ai_url", text="", placeholder="https://…/v1")
    if s != 'LOCAL':
        r = l.row(align=True)
        r.prop(w, "lf_ai_key", text="", placeholder="Paste your key" if s != 'OTHER' else "Key, if it needs one")
        if saved()['keys'].get(s):
            r.operator("uxframe.ai_forget", text="", icon='TRASH')
        if SERVICES[s][3] and not saved()['keys'].get(s) and key_of(s):
            lines(l, f"Uses the key your system has in {SERVICES[s][3]}.", wide, 'CHECKMARK')
    if why_not(s) == 'OFFLINE':
        lines(l, "Blender's internet access is off. Turn on “Allow Online Access” under System.", wide, 'INTERNET_OFFLINE')
        l.operator("screen.userpref_show", text="Open Preferences", icon='PREFERENCES').section = 'SYSTEM'
        return
    c = l.column(align=True)
    c.scale_y = 1.25
    c.enabled = not state['busy']
    c.operator("uxframe.ai_connect", text=state['busy'] or "Connect", icon='LINKED')
    if SERVICES[s][4] and not key_of(s):
        l.operator("wm.url_open", text="Get Ollama" if s == 'LOCAL' else "Get a key", icon='URL').url = SERVICES[s][4]


class LF_PT_ai(ui.Panel, bpy.types.Panel):
    bl_label = "Ask AI"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, ctx):
        return ctx.scene.lf.enabled and ctx.scene.lf.tab in {'DESIGN', 'WEB'}

    def draw_header_preset(self, ctx):
        if service() in saved().get('ready', ()):
            self.layout.popover("LF_PT_ai_settings", text="", icon='PREFERENCES')

    def draw(self, ctx):
        l, w, wide = self.layout, ctx.window_manager, _wide(ctx)
        s, job, last = service(), state['job'], state['last']
        if s not in saved().get('ready', ()):
            lines(l, "Design with your own AI account. Use a key from the service, or a model on this computer.", wide, most=4)
            setup(l, ctx, wide)
            self.trouble(l, wide)
            lines(l, "Nothing leaves this computer, and it's free. No key needed." if s == 'LOCAL' else
                  "Your key stays on this computer. Prompts go to the service with the layers they're about, and it bills you for them, apart from any chat subscription.",
                  wide, 'LOCKED', 7)
            return
        if job:
            t = int(time.time() - job.began)
            n = "".join(job.text).count('"type"')
            c = l.column(align=True)
            c.label(text=job.prompt[:wide] + ("…" if len(job.prompt) > wide else ""), icon='SMALL_CAPS')
            c.progress(text=f"{n} layers so far, {t} s" if n else f"{job.name} is thinking, {t} s", factor=(t % 8) / 8, type='BAR')
            c.operator("uxframe.ai_stop", icon='X')
            return
        c = l.column(align=True)
        r = c.row(align=True)
        r.scale_y = 1.25
        r.prop(w, "lf_ai_prompt", text="", placeholder="What would you like?")
        r.menu("LF_MT_ai_ideas", text="", icon='LIGHT')
        r.operator("uxframe.ai_write", text="", icon='FULLSCREEN_ENTER')
        r = c.row(align=True)
        r.scale_y = 1.35
        r.operator("uxframe.ai_ask", text="Change it" if about(ctx) else "Make it", icon='SHADERFX')
        l.label(text=target(ctx), icon='RESTRICT_SELECT_OFF' if about(ctx) else 'ADD')
        extras(l, w, bool(about(ctx)))
        self.trouble(l, wide)
        if last and last['scene'] == ctx.scene.name and any(n in ctx.scene.objects for n in last['made']):       # not after an undo
            b = l.box().column()
            lines(b, last['say'], wide - 4, 'CHECKMARK')
            for t in last['notes'][:4]:
                lines(b, t, wide - 4, 'INFO', 3)
            if last['bad']:
                b.label(text=f"{len(last['bad'])} thing{'s' * (len(last['bad']) != 1)} to look at", icon='ERROR')
                for n, t in last['bad'][:5]:
                    r = b.row(align=True)
                    r.scale_y = .85
                    r.alignment = 'LEFT'
                    q = r.operator("uxframe.ai_show", text=t if len(t) < wide else t[:wide - 2].rstrip(" ,:") + "…", emboss=False)
                    q.name, q.say = n, t
                b.operator("uxframe.ai_ask", text="Ask AI to fix these", icon='MODIFIER').fix = True
            if last['used'][1]:
                r = b.row()
                r.enabled = False
                r.label(text=f"Used {last['used'][0]:,} tokens in, {last['used'][1]:,} out")

    def trouble(self, l, wide):
        if state['error']:
            lines(l, state['error'], wide, 'ERROR')
            if state.get('more'):
                c = l.column()
                c.enabled = False
                lines(c, state['more'], wide, most=4)


class LF_PT_ai_settings(bpy.types.Panel):
    bl_label = "AI service"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'WINDOW'
    bl_options = {'INSTANCED'}
    bl_ui_units_x = 15

    def draw(self, ctx):
        l = self.layout
        l.label(text="AI service")
        setup(l, ctx, 40)
        m = saved()['model'].get(service())
        if m:
            names = {q[0]: q[1] for q in state['models'].get(service(), ())}
            l.label(text="Model")
            l.operator("uxframe.ai_model", text=names.get(m, m), icon='DOWNARROW_HLT')
        if state['error']:
            lines(l, state['error'], 40, 'ERROR')


classes = (LF_OT_ai_connect, LF_OT_ai_model, LF_OT_ai_forget, LF_OT_ai_idea, LF_MT_ai_ideas, LF_OT_ai_ask, LF_OT_ai_stop, LF_OT_ai_write, LF_OT_ai_show,
           LF_PT_ai_settings, LF_PT_ai)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    W, no = bpy.types.WindowManager, {'SKIP_SAVE'}
    W.lf_ai_prompt = StringProperty(name="Prompt", description="Say what to make or change. Select layers first to change them", options=no)
    W.lf_ai_file = StringProperty(name="Reference", subtype='FILE_PATH', description="A sketch or screenshot to go by", options=no)
    W.lf_ai_look = BoolProperty(name="Show it a picture of the selection", options=no,
                                description="Send a picture of the selected layers too. Helps with looks, costs a little more, and needs a model that can see")
    # These read and write the file with choices. Blender itself never stores them, so a key can't end up in a design.
    W.lf_ai_service = EnumProperty(name="Service", items=_items, get=lambda self: list(SERVICES).index(service()), set=_set_service, options=no)
    W.lf_ai_key = StringProperty(name="Key", subtype='PASSWORD', description="From your account with the service. Kept on this computer, never in a design",
                                 get=lambda self: "•" * 12 if saved()['keys'].get(service()) else "", set=_set_key, options=no)
    W.lf_ai_url = StringProperty(name="Address", description="For example http://localhost:1234/v1 for LM Studio", get=lambda self: saved().get('url', ""), set=_set_url,
                                 options=no)


def unregister():
    if state['job']:
        state['job'].cancel()
        state['job'] = None
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    for k in ("prompt", "file", "look", "service", "key", "url"):
        delattr(bpy.types.WindowManager, "lf_ai_" + k)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
