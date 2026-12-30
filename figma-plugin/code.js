// Writes layers, components, colors and pictures to one file that UXFrame opens in Blender.
// It only reads the design. Nothing is changed and nothing is sent anywhere.

const r = v => Math.round(v * 1e4) / 1e4;
const plain = v => v !== figma.mixed && v !== undefined && v !== null;

async function collect(nodes, tick) {
  const out = { format: 1, app: 'figma', nodes: [], mains: {}, tokens: {}, images: {}, notes: [] };
  const hashes = new Set(), wanted = new Map(), inside = new Set();
  let done = 0;

  async function token(key, get) {
    if (!(key in out.tokens)) {
      let v = null;
      try { v = await get(); } catch (e) { /* a style from a file that is gone */ }
      out.tokens[key] = v;
    }
    return out.tokens[key] ? key : undefined;
  }

  const styleOf = id => token(id, async () => {
    const s = await figma.getStyleByIdAsync(id);
    const p = s && s.type === 'PAINT' && s.paints.length === 1 && s.paints[0];
    return p && p.type === 'SOLID' ? { name: s.name, color: rgba(p) } : null;
  });

  const varOf = (id, p) => token(id, async () => {
    const v = await figma.variables.getVariableByIdAsync(id);
    return v ? { name: v.name, color: rgba(p) } : null;
  });

  const rgba = p => [r(p.color.r), r(p.color.g), r(p.color.b), r(p.color.a !== undefined ? p.color.a : p.opacity === undefined ? 1 : p.opacity)];

  async function paints(list, styleId) {
    if (!plain(list)) return undefined;
    const got = [];
    for (const p of list) {
      if (p.visible === false) continue;
      const d = { t: p.type, o: r(p.opacity === undefined ? 1 : p.opacity) };
      if (p.blendMode && p.blendMode !== 'NORMAL') d.blend = p.blendMode;
      if (p.type === 'SOLID') {
        d.c = [r(p.color.r), r(p.color.g), r(p.color.b)];
        const v = p.boundVariables && p.boundVariables.color;
        if (v) d.token = await varOf(v.id, p);
      } else if (p.gradientStops) {
        d.m = p.gradientTransform.map(a => a.map(r));
        d.stops = p.gradientStops.map(s => [r(s.position), r(s.color.r), r(s.color.g), r(s.color.b), r(s.color.a)]);
      } else if (p.type === 'IMAGE') {
        d.image = p.imageHash; d.fit = p.scaleMode;
        if (p.imageTransform) d.m = p.imageTransform.map(a => a.map(r));
        if (p.imageHash) hashes.add(p.imageHash);
      }
      got.push(d);
    }
    if (got.length === 1 && got[0].t === 'SOLID' && !got[0].token && plain(styleId) && styleId) got[0].token = await styleOf(styleId);
    return got;
  }

  const geometry = g => plain(g) && g.length ? g.map(p => [p.windingRule, p.data]) : undefined;

  async function text(n) {
    const s = n.getStyledTextSegments(['fontName', 'fontSize', 'fills', 'fillStyleId', 'letterSpacing', 'lineHeight', 'textCase', 'textDecoration', 'fontWeight', 'hyperlink']);
    const runs = [];
    for (const q of s) runs.push({
      a: q.start, b: q.end, font: q.fontName.family, style: q.fontName.style, weight: q.fontWeight, size: r(q.fontSize),
      fills: await paints(q.fills, q.fillStyleId), spacing: [q.letterSpacing.unit, r(q.letterSpacing.value)],
      line: q.lineHeight.unit === 'AUTO' ? ['AUTO', 0] : [q.lineHeight.unit, r(q.lineHeight.value)],
      caps: q.textCase, deco: q.textDecoration, link: q.hyperlink && q.hyperlink.type === 'URL' ? q.hyperlink.value : undefined });
    return { text: n.characters, runs, align: n.textAlignHorizontal, valign: n.textAlignVertical, resize: n.textAutoResize,
      para: plain(n.paragraphSpacing) ? n.paragraphSpacing : 0, lines: n.maxLines || undefined };
  }

  async function read(n, ofInstance) {
    if (tick && ++done % 100 === 0) await tick(done);
    if (n.type === 'SLICE' || n.type === 'WIDGET' || n.type === 'STICKY' || n.type === 'CONNECTOR') return null;
    const d = { id: n.id, type: n.type, name: n.name, w: r(n.width), h: r(n.height) };
    if (n.absoluteTransform) d.m = n.absoluteTransform.map(a => a.map(r));
    else d.m = [[1, 0, r(n.x)], [0, 1, r(n.y)]];
    if (n.visible === false) d.hidden = true;
    if (n.locked) d.locked = true;
    if (n.opacity !== undefined && n.opacity !== 1) d.opacity = r(n.opacity);
    if (n.blendMode && n.blendMode !== 'PASS_THROUGH' && n.blendMode !== 'NORMAL') d.blend = n.blendMode;
    if (n.isMask) d.mask = n.maskType || 'ALPHA';
    if ('fills' in n) d.fills = await paints(n.fills, n.fillStyleId);
    if ('strokes' in n && n.strokes.length) {
      d.strokes = await paints(n.strokes, n.strokeStyleId);
      d.sw = plain(n.strokeWeight) ? r(n.strokeWeight) : [n.strokeTopWeight, n.strokeRightWeight, n.strokeBottomWeight, n.strokeLeftWeight].map(r);
      d.at = n.strokeAlign;
      if (plain(n.strokeCap)) d.cap = n.strokeCap;
      if (plain(n.strokeJoin)) d.join = n.strokeJoin;
      if (n.dashPattern && n.dashPattern.length) d.dash = n.dashPattern.map(r);
    }
    if ('cornerRadius' in n) d.radius = plain(n.cornerRadius) ? r(n.cornerRadius) :
      'topLeftRadius' in n ? [n.topLeftRadius, n.topRightRadius, n.bottomRightRadius, n.bottomLeftRadius].map(r) : 'MIXED';
    if (n.effects && n.effects.length) d.effects = n.effects.filter(e => e.visible !== false).map(e => ({
      t: e.type, r: r(e.radius || 0), s: r(e.spread || 0), x: e.offset ? r(e.offset.x) : 0, y: e.offset ? r(e.offset.y) : 0,
      c: e.color ? [r(e.color.r), r(e.color.g), r(e.color.b), r(e.color.a)] : undefined }));
    if (n.constraints) d.con = [n.constraints.horizontal, n.constraints.vertical];
    if ('clipsContent' in n) d.clip = n.clipsContent;
    if (n.overflowDirection && n.overflowDirection !== 'NONE') d.scroll = n.overflowDirection;
    const up = n.parent, held = up && up.numberOfFixedChildren;       // Figma keeps the layers that stay in place last
    if (held && up.children.indexOf(n) >= up.children.length - held) d.stay = true;
    if (n.layoutMode && n.layoutMode !== 'NONE') d.auto = {
      mode: n.layoutMode, wrap: n.layoutWrap === 'WRAP', gap: r(n.itemSpacing), gap2: n.counterAxisSpacing === null || n.counterAxisSpacing === undefined ? undefined : r(n.counterAxisSpacing),
      pad: [n.paddingTop, n.paddingRight, n.paddingBottom, n.paddingLeft].map(r), main: n.primaryAxisAlignItems, cross: n.counterAxisAlignItems,
      lines: n.strokesIncludedInLayout || undefined };
    if ('layoutSizingHorizontal' in n) d.size = [n.layoutSizingHorizontal, n.layoutSizingVertical];
    if (n.layoutPositioning === 'ABSOLUTE') d.free = true;
    for (const k of ['minWidth', 'maxWidth']) if (n[k]) d[k] = r(n[k]);
    if (n.type === 'TEXT') Object.assign(d, await text(n));
    if (n.type === 'ELLIPSE' && n.arcData) d.arc = [r(n.arcData.startingAngle), r(n.arcData.endingAngle), r(n.arcData.innerRadius)];
    if (n.type === 'STAR' || n.type === 'POLYGON') { d.points = n.pointCount; if (n.innerRadius !== undefined) d.inner = r(n.innerRadius); }
    if (n.type === 'BOOLEAN_OPERATION') d.op = n.booleanOperation;
    if (n.type === 'VECTOR') d.paths = geometry(n.vectorPaths);
    if (['VECTOR', 'STAR', 'POLYGON', 'BOOLEAN_OPERATION', 'TEXT_PATH'].includes(n.type)) { d.shape = geometry(n.fillGeometry); d.line = d.strokes && n.type !== 'VECTOR' ? geometry(n.strokeGeometry) : undefined; }
    if (n.type === 'VECTOR' && d.radius === 'MIXED') d.corners = n.vectorNetwork.vertices.map(v => [r(v.x), r(v.y), r(v.cornerRadius || 0)]);
    const refs = n.componentPropertyReferences;
    if (refs && Object.keys(refs).length) d.refs = Object.assign({}, refs);
    if (n.type === 'COMPONENT_SET' || (n.type === 'COMPONENT' && !(n.parent && n.parent.type === 'COMPONENT_SET'))) {
      const p = n.componentPropertyDefinitions; d.props = {};
      for (const k in p) d.props[k] = [p[k].type, p[k].defaultValue];
    }
    if (n.type === 'COMPONENT') { inside.add(n.id); if (n.parent && n.parent.type === 'COMPONENT_SET') d.variant = n.name; }
    if (n.type === 'INSTANCE') {
      const m = await n.getMainComponentAsync();
      if (m) { d.main = m.id; wanted.set(m.id, m); }
    }
    if (n.reactions) for (const e of n.reactions) {
      const a = (e.actions && e.actions[0]) || e.action;
      if (!a || !e.trigger || e.trigger.type !== 'ON_CLICK' || d.click) continue;
      if (a.type === 'URL') d.click = ['URL', a.url];
      else if (a.type === 'NODE' && a.destinationId) d.click = [a.navigation, a.destinationId];
    }
    if (n.children) {
      d.kids = [];
      for (const c of n.children) { const k = await read(c); if (k) d.kids.push(k); }
    }
    return d;
  }

  for (const n of nodes) { const d = await read(n); if (d) out.nodes.push(d); }
  // Components that are used here but sit on another page or in a library.
  const seen = new Set();
  for (;;) {
    const next = [...wanted.values()].find(m => !inside.has(m.id) && !seen.has(m.id));
    if (!next) break;
    seen.add(next.id);
    try {
      const top = next.parent && next.parent.type === 'COMPONENT_SET' ? next.parent : next;
      const d = await read(top);
      if (d) out.mains[top.id] = d;
    } catch (e) { out.notes.push(`The component “${next.name}” couldn't be read`); }
  }
  for (const k in out.tokens) if (!out.tokens[k]) delete out.tokens[k];
  out.hashes = [...hashes];
  return out;
}

// ---- the plugin itself

figma.showUI(__html__, { width: 320, height: 250, themeColors: true });

const picked = () => figma.currentPage.selection;
const tell = () => figma.ui.postMessage({ kind: 'selection', count: picked().length, page: figma.currentPage.name });
figma.on('selectionchange', tell);
figma.on('currentpagechange', tell);

const base64 = b => figma.base64Encode(b);

figma.ui.onmessage = async msg => {
  if (msg.kind === 'ready') return tell();
  if (msg.kind !== 'export') return;
  try {
    const nodes = msg.all ? figma.currentPage.children : picked().filter(n => !picked().some(p => p !== n && inside(p, n)));
    const step = n => { figma.ui.postMessage({ kind: 'progress', text: `Reading layers: ${n}` }); return new Promise(f => setTimeout(f, 0)); };
    const out = await collect(nodes, step);
    for (let i = 0; i < out.hashes.length; i++) {
      figma.ui.postMessage({ kind: 'progress', text: `Reading pictures: ${i + 1} of ${out.hashes.length}` });
      const im = figma.getImageByHash(out.hashes[i]);
      try { if (im) out.images[out.hashes[i]] = base64(await im.getBytesAsync()); } catch (e) { out.notes.push('A picture could not be read'); }
    }
    delete out.hashes;
    out.name = nodes.length === 1 ? nodes[0].name : figma.currentPage.name;
    out.file = figma.root.name;
    figma.ui.postMessage({ kind: 'done', name: out.name, data: JSON.stringify(out) });
  } catch (e) {
    figma.ui.postMessage({ kind: 'error', text: String(e && e.message || e) });
  }
};

function inside(p, n) {
  for (let q = n.parent; q; q = q.parent) if (q === p) return true;
  return false;
}
