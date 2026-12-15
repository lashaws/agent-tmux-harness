// Run inside Chrome. All measurements use CSS pixels after viewBox scaling and transforms.
export function auditGeometry() {
  const failures = [], reported = new Set();
  const ignored = 'defs,marker,clipPath,mask,pattern,symbol';
  const visible = e => !e.closest(ignored) && e.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  const inside = (r, p, pad = 0) =>
    p.x >= r.left + pad && p.x <= r.right - pad && p.y >= r.top + pad && p.y <= r.bottom - pad;
  const spills = (r, frame, pad) =>
    r.left < frame.left - pad || r.right > frame.right + pad || r.top < frame.top - pad || r.bottom > frame.bottom + pad;
  const name = e => e.id ? '#' + e.id : e.getAttribute('data-node') || e.tagName;

  // A multiline label can have large empty areas between lines. Use the painted runs,
  // not the union rectangle of the <text>. Ignore rotated boxes for overlap tests.
  function labelsIn(stage, report) {
    const labels = [];
    const frame = stage.getBoundingClientRect();
    const clipped = getComputedStyle(stage).overflow !== 'visible';
    for (const text of stage.querySelectorAll('text')) {
      if (!visible(text)) continue;
      const walker = document.createTreeWalker(text, NodeFilter.SHOW_TEXT);
      for (let node; (node = walker.nextNode());) {
        const word = node.textContent.trim(), el = node.parentElement;
        if (!word || !visible(el)) continue;
        const style = getComputedStyle(el), m = el.getScreenCTM();
        if (!m || ((style.fill === 'none' || +style.fillOpacity === 0) && style.stroke === 'none')) continue;
        const label = '"' + word.slice(0, 40) + '"';
        const range = new Range(), start = node.textContent.indexOf(word);
        range.setStart(node, start);
        range.setEnd(node, start + word.length);
        const font = parseFloat(style.fontSize) * Math.hypot(m.c, m.d);
        for (const r of range.getClientRects()) {
          if (!r.width || !r.height) continue;
          if (Math.min(font, r.height) < 10.99) {
            report('svg-text-' + innerWidth, `${label} renders at ${Math.min(font, r.height).toFixed(1)}px. Use at least 11px`);
          }
          if (clipped && spills(r, frame, 2)) report('svg-clip', `${label} extends outside the SVG. Move it inward or expand the viewBox`);
          if (Math.abs(m.b) > 0.001 || Math.abs(m.c) > 0.001 || el.closest('textPath')) continue;
          for (const other of labels) {
            const b = other.rect;
            // The browser's range includes a font's ascender/descender whitespace.
            if (Math.min(r.right, b.right) - Math.max(r.left, b.left) > 2 &&
                Math.min(r.bottom, b.bottom) - Math.max(r.top, b.top) > 0.3 * Math.min(r.height, b.height)) {
              report('svg-overlap', `${other.label} overlaps ${label}. Separate the labels`);
            }
          }
          labels.push({ label, rect: r, center: { x: r.left + r.width / 2, y: r.top + r.height / 2 } });
        }
      }
    }
    return labels;
  }

  // A grouped node is the union of its shapes. Its bounding rectangle may also
  // contain a perfectly clear route, especially between parts of an icon.
  function nodeShapes(node) {
    const shapes = [];
    for (const el of [node, ...node.querySelectorAll('*')]) {
      if (!(el instanceof SVGGeometryElement) || !visible(el)) continue;
      const m = el.getScreenCTM(), style = getComputedStyle(el);
      const fill = style.fill !== 'none' && +style.fillOpacity > 0;
      const stroke = style.stroke !== 'none' && +style.strokeOpacity > 0 && parseFloat(style.strokeWidth) > 0;
      if (!m || !(fill || stroke) || m.a * m.d === m.b * m.c) continue;
      const inverse = m.inverse();
      // Outlined nodes contain their centers. Stroke-only open paths do not.
      const area = fill || el.matches('rect,circle,ellipse,polygon') || /z\s*$/i.test(el.getAttribute('d'));
      shapes.push(p => {
        const local = new DOMPoint(p.x, p.y).matrixTransform(inverse);
        return (area && el.isPointInFill(local)) || (stroke && el.isPointInStroke(local));
      });
    }
    const rect = node.getBoundingClientRect();
    return { node: name(node), hit: p => inside(rect, p, -1) && shapes.some(test => test(p)) };
  }

  function diagram(stage, labels, report) {
    const selector = '.vz-box,[data-node]';
    const nodes = [...stage.querySelectorAll(selector)]
      .filter(el => !el.parentElement.closest(selector) && visible(el)).map(nodeShapes);
    const boxes = [...stage.querySelectorAll('rect.vz-box,rect[data-node]')].filter(visible)
      .map(e => ({ node: name(e), rect: e.getBoundingClientRect() }));
    for (const { node, rect } of boxes) {
      for (const label of labels) {
        if (inside(rect, label.center) && spills(label.rect, rect, 2)) {
          report('svg-box', `${label.label} does not fit inside ${node}. Wrap the text or enlarge the node`);
        }
      }
    }
    for (const edge of stage.querySelectorAll('path,line,polyline')) {
      if (!visible(edge) || edge.closest('.vz-axis,.vz-box,[data-node]')) continue;
      const style = getComputedStyle(edge);
      if (style.stroke === 'none' || +style.strokeOpacity === 0 || !parseFloat(style.strokeWidth)) continue;
      const m = edge.getScreenCTM(), length = edge.getTotalLength();
      if (!m || !length) continue;
      const first = edge.getPointAtLength(0).matrixTransform(m), last = edge.getPointAtLength(length).matrixTransform(m);
      // Lines often run behind their source/destination nodes. Check only unrelated nodes
      // and labels. Inspect the route itself so an elbow's empty interior is not a crossing.
      const ends = nodes.filter(b => b.hit(first) || b.hit(last));
      const targets = [
        ...nodes.filter(b => !ends.includes(b)),
        ...labels.filter(l => !ends.some(b => b.hit(l.center))).map(l => ({ node: l.label, hit: p => inside(l.rect, p, 2) }))
      ];
      const scale = Math.max(Math.hypot(m.a, m.b), Math.hypot(m.c, m.d));
      const count = Math.min(4096, Math.ceil(length * scale));
      for (let i = 0; i <= count && count && targets.length; i++) {
        const local = edge.getPointAtLength(length * i / count);
        const p = local.matrixTransform(m);
        for (let j = targets.length - 1; j >= 0; j--) {
          if (targets[j].hit(p) && edge.isPointInStroke(local)) {
            report('svg-connector', `${name(edge)} crosses ${targets[j].node}. Reroute the connector`);
            targets.splice(j, 1);
          }
        }
      }
    }
  }

  function sampleTimes(f) {
    const times = new Set([0, f.duration, ...f.steps]);
    for (const track of f.scene.tracks || []) for (const [t] of track.keys) times.add(t);
    for (const op of ['draw', 'flow', 'resize', 'emphasis']) {
      for (const { t0, t1 } of f.scene[op] || []) {
        if (t0 != null) times.add(t0);
        if (t1 != null) times.add(t1);
      }
    }
    const ordered = [...times].sort((a, b) => a - b);
    for (let i = 1; i < ordered.length; i++) times.add((ordered[i - 1] + ordered[i]) / 2);
    return times;
  }

  document.querySelectorAll('figure.vz-figure').forEach((fig, index) => {
    const f = window.visual?.figures?.find(item => item.node === fig);
    const inspect = (time) => {
      const report = (rule, problem) => {
        const key = [index, rule, problem].join('|');
        if (reported.has(key)) return;
        reported.add(key);
        const state = time == null ? '' : ` at ${+time.toFixed(3)}s`;
        failures.push([rule, `Figure ${index + 1} (${innerWidth}px)${state}: ${problem}`]);
      };
      for (const stage of fig.querySelectorAll('svg.vz-stage')) {
        if (!visible(stage)) continue;
        const labels = labelsIn(stage, report);
        if (fig.dataset.form === 'diagram' || (['player', 'stepper'].includes(fig.dataset.form) &&
            stage.querySelector('.vz-box,[data-node],[marker-end]'))) diagram(stage, labels, report);
      }
    };
    inspect();
    if (!f || !f.duration || !['player', 'stepper', 'lab'].includes(f.pattern)) return;
    const start = f.t;
    f.pause();
    for (const t of sampleTimes(f)) {
      f.seek(t);
      inspect(t);
    }
    f.seek(start);
  });
  return failures;
}
