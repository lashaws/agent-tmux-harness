/*
 * visual.js: zero-dependency figure kit. Classic script: works from file://, offline.
 *
 * MARKUP
 *   <figure class="vz-figure" id="f1" data-form="<form>" [data-vz="player|stepper|layers|lab|reveal"] [data-illustrative] [data-loop]>
 *     <figcaption>The finding, as a sentence.</figcaption>
 *     <svg class="vz-stage" width="640" height="260" viewBox="0 0 640 260" role="img" aria-label="...">...END STATE...</svg>
 *     [pattern markup, see below]
 *     <p class="vz-source">Source: ...</p>
 *     <script type="application/json" class="vz-scene">{ ...scene... }</script>
 *   </figure>
 *   data-form (required, rule `form`) names the figure type picked for the idea. Forms: table, bar, stacked,
 *   line, dumbbell, diagram, stat, player, stepper, layers, lab, reveal. The markup must fit it: table needs
 *   table.vz-table; stat needs .vz-stats > .vz-stat; bar/stacked/dumbbell need an svg.vz-stage with 2+ rect or
 *   circle data marks (not .vz-box); line needs a path or polyline that is not .vz-axis; diagram needs 2+
 *   connectors (path/line, not .vz-axis) and 2+ .vz-box nodes; the five interactive forms need data-vz equal
 *   to data-form. `visual new <name> --form a,b,c` copies the gallery.html starter for each form.
 *   width and height on every svg.vz-stage are required (set them to the viewBox size; `visual check`
 *   rule stage-width). The stage renders at that size and shrinks proportionally on narrow screens.
 *   STATIC FIGURE: omit data-vz (and the scene script). The kit adds only the "Figure N" badge: no
 *   controls, no errors. A static figure may hold an svg.vz-stage or a table instead.
 *   TABLE FIGURE: <figure class="vz-figure" id="t1"><figcaption>..</figcaption>
 *     <table class="vz-table"><thead><tr><th scope="col">Check</th><th scope="col">Was</th><th scope="col">Now</th></tr></thead>
 *     <tbody><tr><th scope="row">Row</th><td class="vz-was" data-label="Was">..</td><td class="vz-now" data-label="Now">..</td></tr></tbody></table></figure>
 *   data-label feeds the stacked-card layout under 520px. Use this, not SVG text, for text comparisons
 *   (rule svg-table fails 12+ labels with no data marks). Tables may break between rows in print.
 *   STAT FIGURE (HTML, no SVG): <figure class="vz-figure" data-form="stat"><figcaption>..</figcaption>
 *     <div class="vz-stats"><div class="vz-stat [vz-stat-hero]"><div class="vz-stat-num">2 h</div>
 *     <div class="vz-stat-label">Median first reply</div><div class="vz-stat-was">was 9 h</div></div>..</div></figure>
 *   2-4 tiles; .vz-stat-was is optional; mark one tile vz-stat-hero. Wraps to 2 columns at 390px.
 *   Static SVG forms: muted marks use .vz-fill-muted, emphasis uses .vz-fill-1 / .vz-stroke-1, arrowheads use a
 *   <marker> whose path has class vz-arrow (or vz-arrow-1). Size text 14px per 400 viewBox width (11 x width / 324 minimum).
 *   The kit adds a "Figure N" badge (and an "Illustrative" badge for data-illustrative),
 *   the controls, and the theme toggle. The static SVG IS the end state: with no JS, or under
 *   prefers-reduced-motion, the figure shows it unchanged and nothing animates.
 *
 * SCENE (data, applied by seek(t); one requestAnimationFrame clock drives play, scrub and step)
 *   "duration": seconds.
 *   "tracks": [{ "sel": "#dot", "attr": "cx" | "transform" | "text", "keys": [[t, value], ...], "ease": "inout|in|out|lin" }]
 *       Numbers interpolate; strings with the same shape ("translate(0 10)") interpolate their numbers;
 *       other values step. Before the first key / after the last key the value holds.
 *   "resize":   [{ "sel", "attr": "height", "from", "to", "t0", "t1" }]   a two-key track
 *   "draw":     [{ "sel", "t0", "t1" }]                  stroke reveal; the end state is the plain path
 *   "flow":     [{ "sel", "t0", "t1", "speed": 30, "dash": "8 6" }]   dashes moving along a path until t1
 *   "emphasis": [{ "sel", "t0", "t1", "scale": 1.15 }]   a pulse; scale returns to 1
 *   "steps":    [t0, t1, ...]                             stepper only: the time each step shows
 *   "lab":      { "label", "min", "max", "step", "value", "unit", "expr": "x * 12", "formula",
 *                 "readout", "outPrefix", "outSuffix", "bind": "#text-id" }
 *                lab only: the slider maps min..max onto 0..duration; bind shows the readout on that SVG text
 *       (expr is trusted author code, evaluated with x bound to the slider value)
 *   Selectors are scoped to the figure's SVG stage and must match something; avoid ids that look
 *   like hex colors (#add, #fade) because `visual check` scans scripts for raw colors.
 *
 * PATTERNS
 *   player:  Play/Pause, scrub bar, speed. Keys on the figure: Space, Left, Right.
 *   stepper: <ol class="vz-steps"><li>Step text</li>...</ol> (one li per scene step). Prev/Next, #step-n
 *            deep link (#<figure-id>-step-n for the second and later steppers).
 *   layers:  <g data-layer="id" data-label="Name"> groups in the SVG become toggle pills.
 *   lab:     a range slider, a computed readout and the formula, from scene.lab.
 *   reveal:  <section class="vz-level" [data-target="#svg-group"] [data-open]>   (collapsed levels dim their group)<h4>Title</h4>
 *            <div class="vz-body">...<button class="vz-chip" data-source="s1">Name</button></div></section>
 *            and <aside class="vz-sources"><div id="s1"><h5>..</h5><p>..</p></div></aside>.
 *
 * RENDER HOOKS
 *   window.visual = { ready: Promise, figures: [{ id, duration, animated, steps, seek(t), goto(i),
 *     play(), pause() }], expandForPrint() }. Export drives frames through seek(t) only (deterministic).
 */
(function () {
  'use strict';
  var NS = 'http' + '://www.w3.org/2000/svg';
  var doc = document;
  var reduce = false;
  try { reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) { /* no matchMedia */ }
  var visual = window.visual = { figures: [], expandForPrint: expandForPrint };
  var resolveReady;
  visual.ready = new Promise(function (r) { resolveReady = r; });

  function clamp(v, a, b) { return Math.min(b, Math.max(a, v)); }
  function make(tag, props, parent) {
    var e = doc.createElement(tag);
    for (var k in props) {
      if (k === 'text') e.textContent = props[k];
      else if (k === 'cls') e.className = props[k];
      else e.setAttribute(k, props[k]);
    }
    if (parent) parent.appendChild(e);
    return e;
  }
  function btn(label, cls, parent) { return make('button', { type: 'button', cls: cls, title: label, 'aria-label': label, text: label }, parent); }
  function after(ref, e) { ref.parentNode.insertBefore(e, ref.nextSibling); return e; }
  function all(sel, root) { return Array.prototype.slice.call((root || doc).querySelectorAll(sel)); }
  function fmt(n) { return n.toLocaleString('en-US', { maximumFractionDigits: 2 }); }

  // ---- scene engine -------------------------------------------------------
  var EASE = {
    lin: function (u) { return u; },
    'in': function (u) { return u * u; },
    out: function (u) { return u * (2 - u); },
    inout: function (u) { return u < 0.5 ? 2 * u * u : -1 + (4 - 2 * u) * u; }
  };
  var NUM = /-?\d*\.?\d+(?:e[-+]?\d+)?/gi;
  function lerp(a, b, u) {
    if (typeof a === 'number' && typeof b === 'number') return a + (b - a) * u;
    var sa = String(a), sb = String(b), na = sa.match(NUM), nb = sb.match(NUM);
    if (na && nb && na.length === nb.length && sa.replace(NUM, '#') === sb.replace(NUM, '#')) {
      var i = 0;
      return sb.replace(NUM, function () { var r = +na[i] + (+nb[i] - +na[i]) * u; i++; return String(+r.toFixed(3)); });
    }
    return u < 1 ? a : b;
  }
  function valueAt(keys, ease, t) {
    var n = keys.length;
    if (t <= keys[0][0]) return keys[0][1];
    if (t >= keys[n - 1][0]) return keys[n - 1][1];
    for (var i = 1; i < n; i++) {
      if (t <= keys[i][0]) {
        var a = keys[i - 1], b = keys[i];
        return lerp(a[1], b[1], EASE[ease || 'inout']((t - a[0]) / (b[0] - a[0])));
      }
    }
  }
  function compile(scene, svg) {
    var ops = [];
    function pick(sel) {
      var els = all(sel, svg);
      if (!els.length) throw new Error('scene selector matches nothing: ' + sel);
      return els;
    }
    function track(tr) {
      var els = pick(tr.sel), keys = tr.keys;
      if (!keys || !keys.length) throw new Error('track has no keys: ' + tr.sel);
      ops.push(function (t) {
        var v = valueAt(keys, tr.ease, t);
        els.forEach(function (e) { if (tr.attr === 'text') e.textContent = v; else e.setAttribute(tr.attr, v); });
      });
    }
    (scene.tracks || []).forEach(track);
    (scene.resize || []).forEach(function (r) {
      track({ sel: r.sel, attr: r.attr, ease: r.ease, keys: [[r.t0 || 0, r.from], [r.t1, r.to]] });
    });
    (scene.draw || []).forEach(function (d) {
      var els = pick(d.sel), t0 = d.t0 || 0;
      els.forEach(function (e) { e.setAttribute('pathLength', '1'); });
      ops.push(function (t) {
        var u = clamp((t - t0) / (d.t1 - t0), 0, 1);
        els.forEach(function (e) {
          if (u >= 1) { e.removeAttribute('stroke-dasharray'); e.removeAttribute('stroke-dashoffset'); }
          else { e.setAttribute('stroke-dasharray', '1 1'); e.setAttribute('stroke-dashoffset', String(1 - u)); }
        });
      });
    });
    (scene.flow || []).forEach(function (f) {
      var els = pick(f.sel), t0 = f.t0 || 0, t1 = f.t1 == null ? scene.duration : f.t1;
      ops.push(function (t) {
        els.forEach(function (e) {
          if (t >= t0 && t < t1) {
            e.setAttribute('stroke-dasharray', f.dash || '8 6');
            e.setAttribute('stroke-dashoffset', String(-(t - t0) * (f.speed || 30)));
          } else { e.removeAttribute('stroke-dasharray'); e.removeAttribute('stroke-dashoffset'); }
        });
      });
    });
    (scene.emphasis || []).forEach(function (m) {
      var els = pick(m.sel);
      ops.push(function (t) {
        var u = (t - m.t0) / (m.t1 - m.t0), on = u > 0 && u < 1;
        els.forEach(function (e) {
          e.style.transformBox = 'fill-box'; e.style.transformOrigin = 'center';
          e.style.transform = on ? 'scale(' + (1 + ((m.scale || 1.15) - 1) * Math.sin(Math.PI * u)) + ')' : '';
        });
      });
    });
    return function (t) { ops.forEach(function (op) { op(t); }); };
  }

  // ---- the one clock ------------------------------------------------------
  var running = [], raf = 0, last = 0;
  function tick(now) {
    var dt = Math.min((now - last) / 1000, 0.1);
    last = now;
    running.slice().forEach(function (f) { f.advance(dt); });
    raf = running.length ? requestAnimationFrame(tick) : 0;
  }
  function startClock(f) {
    if (running.indexOf(f) < 0) running.push(f);
    if (!raf) { last = performance.now(); raf = requestAnimationFrame(tick); }
  }
  function stopClock(f) { var i = running.indexOf(f); if (i >= 0) running.splice(i, 1); }

  // ---- figure -------------------------------------------------------------
  function Fig(node, n) {
    var f = this, sceneNode = node.querySelector('script.vz-scene');
    f.scene = sceneNode ? JSON.parse(sceneNode.textContent) : {};
    f.node = node; f.n = n; f.id = node.id || 'figure-' + n;
    f.pattern = node.getAttribute('data-vz');
    f.svg = node.querySelector('svg.vz-stage');
    f.duration = f.scene.duration || (f.pattern === 'lab' ? 1 : 0);
    f.steps = f.scene.steps || [];
    f.animated = f.pattern === 'player' && f.duration > 0;
    f.speed = 1; f.t = 0; f.playing = false; f.tw = null; f.views = [];
    var apply = f.svg ? compile(f.scene, f.svg) : function () {};
    f.emit = function () { f.views.forEach(function (v) { v(); }); };
    f.seek = function (t) { f.t = clamp(+t || 0, 0, f.duration); apply(f.t); f.emit(); };
    f.goto = function () {};
    f.print = function () {};
    f.play = function () {
      if (reduce) { f.seek(f.duration); return; }
      if (f.t >= f.duration) f.seek(0);
      f.playing = true; startClock(f); f.emit();
    };
    f.pause = function () { f.playing = false; f.tw = null; stopClock(f); f.emit(); };
    f.tween = function (to, d) {
      if (reduce || !d) { f.pause(); f.seek(to); return; }
      f.tw = { a: f.t, b: to, e: 0, d: d }; f.playing = true; startClock(f);
    };
    f.advance = function (dt) {
      if (f.tw) {
        var w = f.tw; w.e += dt;
        var u = clamp(w.e / w.d, 0, 1);
        f.seek(w.a + (w.b - w.a) * EASE.inout(u));
        if (u >= 1) f.pause();
        return;
      }
      var t = f.t + dt * f.speed;
      if (t >= f.duration) {
        if (node.hasAttribute('data-loop')) t -= f.duration;
        else { f.seek(f.duration); f.pause(); return; }
      }
      f.seek(t);
    };

    var head = make('div', { cls: 'vz-head' });
    if (!node.querySelector('.vz-badge')) make('span', { cls: 'vz-badge', text: 'Figure ' + n }, head);
    if (node.hasAttribute('data-illustrative') && !node.querySelector('.vz-badge-illus')) {
      make('span', { cls: 'vz-badge vz-badge-illus', text: 'Illustrative', title: 'Stand-in numbers, not measured data' }, head);
    }
    node.insertBefore(head, node.firstChild);
    var cap = node.querySelector('figcaption');
    if (!node.hasAttribute('aria-label') && cap) node.setAttribute('aria-label', 'Figure ' + n + ': ' + cap.textContent.trim());
    if (f.svg && !f.svg.hasAttribute('aria-label') && cap) f.svg.setAttribute('aria-label', cap.textContent.trim());
    if (PATTERNS[f.pattern]) PATTERNS[f.pattern](f);
  }

  var PATTERNS = {
    player: function (f) {
      f.node.setAttribute('tabindex', '0');
      var bar = after(f.svg, make('div', { cls: 'vz-bar' }));
      var play = btn('Play', 'vz-btn', bar);
      var scrub = make('input', { type: 'range', cls: 'vz-scrub', min: 0, max: 1000, step: 1, value: 0, 'aria-label': 'Scrub through time' }, bar);
      var time = make('span', { cls: 'vz-time', 'aria-hidden': 'true' }, bar);
      var sp = make('select', { cls: 'vz-select', 'aria-label': 'Playback speed' }, bar);
      [0.5, 1, 2].forEach(function (s) { make('option', { value: s, text: s + 'x' }, sp).selected = s === 1; });
      var toggle = function () { if (f.playing) f.pause(); else f.play(); };
      play.onclick = toggle;
      // Read the target before pause(): pause() re-renders the views, which writes the current time back into scrub.value.
      scrub.oninput = function () { var v = +scrub.value; f.pause(); f.seek(v / 1000 * f.duration); };
      sp.onchange = function () { f.speed = +sp.value; };
      f.views.push(function () {
        var lab = f.playing ? 'Pause' : 'Play';
        play.textContent = lab; play.title = lab; play.setAttribute('aria-label', lab);
        scrub.value = f.duration ? f.t / f.duration * 1000 : 0;
        time.textContent = f.t.toFixed(1) + ' / ' + f.duration.toFixed(1) + ' s';
      });
      f.node.addEventListener('keydown', function (e) {
        var tg = e.target.tagName;
        if (tg === 'SELECT') return;
        if (e.key === ' ') { if (tg === 'BUTTON') return; e.preventDefault(); toggle(); }
        else if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && tg !== 'INPUT') {
          e.preventDefault(); f.pause(); f.seek(f.t + (e.key === 'ArrowRight' ? 0.5 : -0.5));
        }
      });
      f.print = function () { f.pause(); f.seek(f.duration); };
      f.seek(reduce ? f.duration : 0);
      if (!reduce && f.node.getAttribute('data-autoplay') !== 'false') f.play();
    },

    stepper: function (f) {
      var list = f.node.querySelector('.vz-steps'), items = list ? all('li', list) : [], steps = f.steps;
      if (!steps.length || items.length !== steps.length) throw new Error('stepper needs one .vz-steps li per scene step');
      var bar = after(f.svg, make('div', { cls: 'vz-bar' }));
      var prev = btn('Previous step', 'vz-btn', bar);
      var count = make('span', { cls: 'vz-count', 'aria-live': 'polite' }, bar);
      var next = btn('Next step', 'vz-btn', bar);
      var first = all('figure[data-vz="stepper"]')[0] === f.node;
      f.cur = 0;
      items.forEach(function (li, i) {
        var b = make('button', { type: 'button', cls: 'vz-step-btn' });
        while (li.firstChild) b.appendChild(li.firstChild);
        li.appendChild(b);
        b.onclick = function () { f.goto(i); };
      });
      f.goto = function (i) {
        i = clamp(i, 0, steps.length - 1);
        f.tween(steps[i], 0.6);
        try { history.replaceState(null, '', '#' + (first ? '' : f.id + '-') + 'step-' + (i + 1)); } catch (e) { /* no history */ }
      };
      prev.onclick = function () { f.goto(f.cur - 1); };
      next.onclick = function () { f.goto(f.cur + 1); };
      f.views.push(function () {
        f.cur = 0;
        steps.forEach(function (s, i) { if (s <= f.t + 1e-6) f.cur = i; });
        items.forEach(function (li, i) { if (i === f.cur) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current'); });
        count.textContent = 'Step ' + (f.cur + 1) + ' of ' + steps.length;
        prev.disabled = f.cur === 0; next.disabled = f.cur === steps.length - 1;
      });
      f.print = function () {
        var wrap = make('div', { cls: 'vz-print' });
        steps.forEach(function (t, i) {
          f.seek(t);
          var p = make('div', { cls: 'vz-panel' }, wrap);
          make('p', { text: 'Step ' + (i + 1) + ': ' + items[i].textContent.trim() }, p);
          p.appendChild(f.svg.cloneNode(true));
        });
        f.seek(f.duration);
        after(f.svg, wrap);
        f.node.classList.add('vz-printing');
      };
      var m = /^#(?:(.+)-)?step-(\d+)$/.exec(location.hash), idx = null;
      if (m && (m[1] ? m[1] === f.id : first)) idx = clamp(+m[2] - 1, 0, steps.length - 1);
      f.seek(steps[idx !== null ? idx : (reduce ? steps.length - 1 : 0)]);
    },

    layers: function (f) {
      var bar = after(f.svg, make('div', { cls: 'vz-bar', role: 'group', 'aria-label': 'Layers' }));
      var pills = all('[data-layer]', f.svg).map(function (g) {
        var label = g.getAttribute('data-label') || g.getAttribute('data-layer');
        var b = btn(label, 'vz-pill', bar);
        b.setAttribute('aria-pressed', 'true');
        var set = function (on) { b.setAttribute('aria-pressed', String(on)); g.style.display = on ? '' : 'none'; };
        b.onclick = function () { set(b.getAttribute('aria-pressed') !== 'true'); };
        return function () { set(true); };
      });
      f.print = function () { pills.forEach(function (show) { show(); }); };
    },

    lab: function (f) {
      var c = f.scene.lab;
      if (!c) throw new Error('lab figure needs scene.lab');
      var fn = new Function('x', 'return (' + c.expr + ');');
      var box = after(f.svg, make('div', { cls: 'vz-lab' }));
      var row = make('label', { cls: 'vz-lab-row' }, box);
      make('span', { text: c.label }, row);
      var inp = make('input', { type: 'range', cls: 'vz-range', min: c.min, max: c.max, step: c.step || 1, value: c.value, 'aria-label': c.label }, row);
      var val = make('span', { cls: 'vz-lab-val' }, row);
      var out = make('p', { cls: 'vz-readout', 'aria-live': 'polite' }, box);
      make('p', { cls: 'vz-formula', text: c.formula || c.expr }, box);
      var span = c.max - c.min, bound = c.bind ? f.svg.querySelector(c.bind) : null;
      inp.oninput = function () { f.seek((+inp.value - c.min) / span * f.duration); };
      f.views.push(function () {
        if (doc.activeElement !== inp) inp.value = c.min + f.t / f.duration * span;
        var x = +inp.value;
        val.textContent = fmt(x) + (c.unit ? ' ' + c.unit : '');
        var shown = (c.outPrefix || '') + fmt(fn(x)) + (c.outSuffix || '');
        out.textContent = c.readout + ': ' + shown;
        if (bound) bound.textContent = shown;
      });
      f.seek((c.value - c.min) / span * f.duration);
    },

    reveal: function (f) {
      var levels = all('.vz-level', f.node), srcBox = f.node.querySelector('.vz-sources');
      var dlg = make('dialog', { cls: 'vz-dialog', 'aria-label': 'Source' }, f.node);
      var body = make('div', {}, dlg);
      var close = btn('Close', 'vz-btn', dlg);
      close.onclick = function () { if (dlg.close) dlg.close(); else dlg.removeAttribute('open'); };
      var setters = levels.map(function (lv, i) {
        var h = lv.querySelector('h4'), b = lv.querySelector('.vz-body');
        var target = lv.getAttribute('data-target') ? f.svg.querySelector(lv.getAttribute('data-target')) : null;
        var id = f.id + '-lvl-' + (i + 1);
        b.id = id;
        var t = make('button', { type: 'button', cls: 'vz-lvl-btn', 'aria-controls': id, text: h.textContent.trim() });
        h.textContent = ''; h.appendChild(t);
        var set = function (on) {
          t.setAttribute('aria-expanded', String(on)); b.hidden = !on;
          if (target) target.style.opacity = on ? '' : '0.45';
        };
        t.onclick = function () { set(t.getAttribute('aria-expanded') !== 'true'); };
        set(reduce || lv.hasAttribute('data-open') || i === 0);
        return set;
      });
      all('[data-source]', f.node).forEach(function (chip) {
        chip.onclick = function () {
          var src = doc.getElementById(chip.getAttribute('data-source'));
          if (!src) return;
          var copy = src.cloneNode(true); copy.removeAttribute('id');
          body.textContent = ''; body.appendChild(copy);
          if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
        };
      });
      if (srcBox) srcBox.hidden = true;
      f.print = function () { setters.forEach(function (s) { s(true); }); if (srcBox) srcBox.hidden = false; };
    }
  };

  // ---- page ---------------------------------------------------------------
  var printed = false;
  function expandForPrint() {
    if (printed) return;
    printed = true;
    visual.figures.forEach(function (f) { f.print(); });
  }

  function theme() {
    var root = doc.documentElement, saved = null;
    try { saved = localStorage.getItem('vz-theme'); } catch (e) { /* storage blocked */ }
    if (saved === 'light' || saved === 'dark') root.setAttribute('data-theme', saved);
    var b = btn('Toggle theme', 'vz-theme', doc.body);
    b.onclick = function () {
      var dark = root.getAttribute('data-theme') === 'dark' ||
        (!root.getAttribute('data-theme') && window.matchMedia('(prefers-color-scheme: dark)').matches);
      var nxt = dark ? 'light' : 'dark';
      root.setAttribute('data-theme', nxt);
      try { localStorage.setItem('vz-theme', nxt); } catch (e) { /* storage blocked */ }
    };
  }

  function init() {
    theme();
    all('figure.vz-figure').forEach(function (node, i) {
      try { visual.figures.push(new Fig(node, i + 1)); }
      catch (e) { console.error('visual: figure ' + (i + 1) + ': ' + e.message); }
    });
    window.addEventListener('beforeprint', expandForPrint);
    resolveReady();
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', init); else init();
})();
