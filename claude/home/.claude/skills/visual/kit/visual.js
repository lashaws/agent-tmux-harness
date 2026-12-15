/*
 * visual.js: zero-dependency figure kit. Classic script: works from file://, offline.
 *
 * MARKUP
 *   <figure class="vz-figure" id="f1" data-form="<form>" [data-vz="player|stepper|layers|lab|reveal"] [data-illustrative]>
 *     <figcaption>The finding, as a sentence.</figcaption>
 *     <svg class="vz-stage" width="640" height="260" viewBox="0 0 640 260" role="img" aria-label="...">...END STATE...</svg>
 *     [pattern markup, see below]
 *     <p class="vz-source">Source: ...</p>
 *     <script type="application/json" class="vz-scene">{ ...scene... }</script>
 *   </figure>
 *   data-form (required, rule `form`) names the figure type picked for the idea. Forms: table, bar, stacked,
 *   line, dumbbell, timeline, diagram, stat, player, stepper, layers, lab, reveal. The markup must fit it: table needs
 *   table.vz-table; stat needs .vz-stats > .vz-stat; bar/stacked/dumbbell need an svg.vz-stage with 2+ rect or
 *   circle data marks (not .vz-box); line needs a path or polyline that is not .vz-axis; timeline needs 2+
 *   rect marks on a common time axis; diagram needs a connector (path or line other than .vz-axis)
 *   between 2+ .vz-box or [data-node] nodes. The five interactive forms need data-vz equal
 *   to data-form. `visual new <name> --form a,b,c` copies the gallery.html starter for each form.
 *   width and height on every svg.vz-stage are required. Match the viewBox aspect ratio.
 *   The stage renders at the chosen size and shrinks proportionally on narrow screens.
 *   STATIC FIGURE: omit data-vz and the scene script. Static figures have no playback controls.
 *   TABLE FIGURE: <figure class="vz-figure" id="t1" data-form="table"><figcaption>..</figcaption>
 *     <table class="vz-table"><thead><tr><th scope="col">Check</th><th scope="col">Was</th><th scope="col">Now</th></tr></thead>
 *     <tbody><tr><th scope="row">Row</th><td class="vz-was" data-label="Was">..</td><td class="vz-now" data-label="Now">..</td></tr></tbody></table></figure>
 *   data-label feeds the stacked-card layout under 520px. Use this, not SVG text, for text comparisons
 *   (rule svg-table fails 12+ labels with no data marks). Tables may break between rows in print.
 *   STAT FIGURE (HTML, no SVG): <figure class="vz-figure" data-form="stat"><figcaption>..</figcaption>
 *     <div class="vz-stats"><div class="vz-stat [vz-stat-hero]"><div class="vz-stat-num">2 h</div>
 *     <div class="vz-stat-label">Median first reply</div><div class="vz-stat-was">was 9 h</div></div>..</div></figure>
 *   2-4 stats with optional .vz-stat-was. Mark one vz-stat-hero. Uses a single column at 390px.
 *   Static SVG forms: muted marks use .vz-fill-muted, emphasis uses .vz-fill-1 / .vz-stroke-1, arrowheads use a
 *   <marker> whose path has class vz-arrow (or vz-arrow-1). Aim for 15px text per 400 viewBox width.
 *   The kit labels illustrative data, adds controls and a theme toggle. With no JS, provide a
 *   meaningful overview in the markup. For labs, show the initial input and calculated output.
 *
 * SCENE (data, applied by seek(t); one requestAnimationFrame clock drives play, scrub and step)
 *   "duration": positive seconds. Opening a player or stepper shows the full overview, paused.
 *   "tracks": [{ "sel": "#dot", "attr": "cx" | "transform" | "text", "keys": [[t, value], ...], "ease": "inout|in|out|lin" }]
 *       Numbers interpolate; strings with the same shape ("translate(0 10)") interpolate their numbers;
 *       text labels change at the specified keys. Before the first key / after the last key the value holds.
 *   "resize":   [{ "sel", "attr": "height", "from", "to", "t0", "t1" }]   a two-key track
 *   "draw":     [{ "sel", "t0", "t1" }]                  stroke reveal; the end state is the plain path
 *   "flow":     [{ "sel", "t0", "t1", "speed": 30, "dash": "8 6" }]   dashes moving along a path until t1
 *   "emphasis": [{ "sel", "t0", "t1", "scale": 1.15 }]   a pulse; scale returns to 1
 *   "steps":    [t0, t1, ...]  Strictly increasing times in seconds. Required for a stepper.
 *                On a player, optional stops for manual navigation. Otherwise uses keyframe times.
 *   "lab":      { "label", "min", "max", "step", "value", "prefix", "unit", "expr": "x * 12", "formula",
 *                 "readout", "outPrefix", "outSuffix", "bind": "#text-id" }
 *                lab only: the slider maps min..max onto 0..duration; bind shows the readout on that SVG text
 *       (expr is trusted author code, evaluated with x bound to the slider value)
 *   Selectors are scoped to the figure's SVG stage and must match something; avoid ids that look
 *   like hex colors (#add, #fade) because `visual check` scans scripts for raw colors.
 *
 * PATTERNS
 *   player + stepper: Play once, pause/resume, restart, previous/next, overview, seek, speed.
 *            On the focused figure, use Space to play, arrows to step, Home to restart, End for overview.
 *            Reduced motion offers manual navigation only. No autoplay, looping or forced transitions.
 *   stepper: <ol class="vz-steps"><li>What changed and why.</li>...</ol> (one li per scene step).
 *            Pick a step to inspect it. Return restores the previous position. #step-n deep link
 *            (#<figure-id>-step-n for the second and later steppers). Play pauses to read each note.
 *   layers:  <g data-layer="id" data-label="Name"> groups in the SVG become toggle pills.
 *   lab:     a range slider, a computed readout and the formula, from scene.lab.
 *   reveal:  <section class="vz-level" [data-target="#svg-group"] [data-open]><h4>Title</h4>
 *            <div class="vz-body">...<button class="vz-chip" data-source="s1">Name</button></div></section>
 *            and <aside class="vz-sources"><div id="s1"><h5>..</h5><p>..</p></div></aside>.
 *
 * RENDER HOOKS
 *   window.visual = { ready: Promise, figures: [{ id, duration, animated, steps, seek(t), goto(i),
 *     play(), pause(), overview() }], expandForPrint() }. Export drives frames through seek(t) only.
 *   Await visual.ready before capture. It rejects with figure context on invalid scene data.
 */
(function () {
  'use strict';
  var doc = document;
  var motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  var reduce = motion.matches;
  var visual = window.visual = { figures: [], expandForPrint: expandForPrint };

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
  function valueAt(keys, ease, t, label) {
    var n = keys.length;
    if (t <= keys[0][0]) return keys[0][1];
    if (t >= keys[n - 1][0]) return keys[n - 1][1];
    for (var i = 1; i < n; i++) {
      if (t <= keys[i][0]) {
        var a = keys[i - 1], b = keys[i];
        if (label) return t < b[0] ? a[1] : b[1];
        return lerp(a[1], b[1], EASE[ease || 'inout']((t - a[0]) / (b[0] - a[0])));
      }
    }
  }
  function checkTimes(times, duration, where) {
    if (!Array.isArray(times) || !times.length || times.some(function (t, i) {
      return !Number.isFinite(t) || t < 0 || t > duration || (i > 0 && t <= times[i - 1]);
    })) throw new Error(where + ' needs increasing times from 0 to ' + duration + ' seconds');
  }
  function compile(f) {
    var scene = f.scene, svg = f.svg, ops = [], stops = new Set([0, f.duration]);
    function mark(times, sel) {
      checkTimes(times, f.duration, 'scene ' + sel);
      times.forEach(function (t) { stops.add(t); });
    }
    function pick(sel) {
      var els = all(sel, svg);
      if (!els.length) throw new Error('scene selector matches nothing: ' + sel);
      return els;
    }
    function track(tr) {
      var els = pick(tr.sel), keys = tr.keys;
      if (!tr.attr || !Array.isArray(keys) || keys.some(function (k) {
        return !Array.isArray(k) || k.length !== 2 || (typeof k[1] !== 'string' && !Number.isFinite(k[1]));
      })) throw new Error('track needs attr and [time, value] keys for ' + tr.sel);
      mark(keys.map(function (k) { return k[0]; }), tr.sel);
      if (tr.ease != null && !Object.hasOwn(EASE, tr.ease)) throw new Error('unknown ease ' + tr.ease + ' for ' + tr.sel);
      ops.push(function (t) {
        var v = valueAt(keys, tr.ease, t, tr.attr === 'text');
        els.forEach(function (e) { if (tr.attr === 'text') e.textContent = v; else e.setAttribute(tr.attr, v); });
      });
    }
    (scene.tracks || []).forEach(track);
    (scene.resize || []).forEach(function (r) {
      track({ sel: r.sel, attr: r.attr, ease: r.ease, keys: [[r.t0 ?? 0, r.from], [r.t1, r.to]] });
    });
    (scene.draw || []).forEach(function (d) {
      var els = pick(d.sel), t0 = d.t0 ?? 0;
      mark([t0, d.t1], d.sel);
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
      var els = pick(f.sel), t0 = f.t0 ?? 0, t1 = f.t1 ?? scene.duration;
      mark([t0, t1], f.sel);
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
      mark([m.t0, m.t1], m.sel);
      ops.push(function (t) {
        var u = (t - m.t0) / (m.t1 - m.t0), on = u > 0 && u < 1;
        els.forEach(function (e) {
          e.style.transformBox = 'fill-box'; e.style.transformOrigin = 'center';
          e.style.transform = on ? 'scale(' + (1 + ((m.scale || 1.15) - 1) * Math.sin(Math.PI * u)) + ')' : '';
        });
      });
    });
    if (f.pattern === 'player' || f.pattern === 'stepper') {
      if (!ops.length) throw new Error(f.pattern + ' needs a scene with a visible change');
      if (f.pattern === 'player' && scene.steps == null) f.steps = Array.from(stops).sort(function (a, b) { return a - b; });
      checkTimes(f.steps, f.duration, 'scene.steps');
    }
    return function (t) { ops.forEach(function (op) { op(t); }); };
  }

  // Only the guide the reader started can move. Export never starts this clock.
  var active = null, raf = 0, last = 0;
  function tick(now) {
    var dt = clamp((now - last) / 1000, 0, 0.1);
    last = now;
    active.advance(dt);
    if (active) raf = requestAnimationFrame(tick);
  }

  // ---- figure -------------------------------------------------------------
  function Fig(node, n) {
    var f = this, sceneNode = node.querySelector('script.vz-scene');
    f.scene = sceneNode ? JSON.parse(sceneNode.textContent) : {};
    f.node = node; f.n = n; f.id = node.id || 'figure-' + n;
    f.pattern = node.getAttribute('data-vz');
    f.svg = node.querySelector('svg.vz-stage');
    f.duration = f.scene.duration ?? (f.pattern === 'lab' ? 1 : 0);
    f.steps = f.scene.steps ?? [];
    f.animated = f.pattern === 'player';
    f.speed = 1; f.t = 0; f.playing = false; f.views = [];
    if (f.animated || f.pattern === 'stepper' || f.pattern === 'lab') {
      if (!f.svg) throw new Error(f.pattern + ' needs svg.vz-stage');
      if (!Number.isFinite(f.duration) || f.duration <= 0) throw new Error(f.pattern + ' needs a positive scene.duration');
    }
    var apply = f.svg ? compile(f) : function () {};
    f.emit = function () { f.views.forEach(function (view) { view(); }); };
    f.seek = function (t, overview) {
      if (!Number.isFinite(t)) throw new Error(f.id + ' needs a finite seek time');
      f.t = clamp(t, 0, f.duration);
      f.isOverview = !!overview;
      apply(f.t);
      f.emit();
    };
    f.goto = f.print = f.play = function () {};
    f.pause = function () {
      if (f === active) { cancelAnimationFrame(raf); active = null; }
      f.playing = false;
      f.emit();
    };

    if (node.hasAttribute('data-illustrative') && !node.querySelector('.vz-badge-illus')) {
      var source = node.querySelector('.vz-source') || make('p', { cls: 'vz-source' }, node);
      source.prepend(make('span', { cls: 'vz-badge vz-badge-illus', text: 'Illustrative', title: 'Sample data' }));
    }
    var cap = node.querySelector('figcaption');
    if (!node.hasAttribute('aria-label') && cap) node.setAttribute('aria-label', 'Figure ' + n + ': ' + cap.textContent.trim());
    if (f.svg && !f.svg.hasAttribute('aria-label') && cap) f.svg.setAttribute('aria-label', cap.textContent.trim());
    if (PATTERNS[f.pattern]) PATTERNS[f.pattern](f);
  }

  // ---- guided playback and manual exploration -----------------------------
  // The live stage is hidden in print. Each panel needs its own visible markers,
  // masks and labels, with no duplicate IDs competing for the same fragment.
  function printStage(f, index) {
    var svg = f.svg.cloneNode(true), nodes = [svg].concat(all('*', svg));
    var ids = new Map(), prefix = 'vz-print-' + f.n + '-' + index + '-';
    nodes.forEach(function (el) {
      if (!el.id) return;
      if (ids.has(el.id)) throw new Error(f.id + ': duplicate SVG id ' + el.id);
      var id = prefix + ids.size;
      while (doc.getElementById(id)) id += '-';
      ids.set(el.id, id);
      el.id = id;
    });
    function urls(value) {
      return value.replace(/url\(\s*(['"]?)#([^'")\s]+)\1\s*\)/gi, function (match, quote, id) {
        return ids.has(id) ? 'url(#' + ids.get(id) + ')' : match;
      });
    }
    nodes.forEach(function (el) {
      if (el.localName === 'style') el.textContent = urls(el.textContent);
      Array.from(el.attributes).forEach(function (attr) {
        var name = attr.localName, value = attr.value;
        if (name === 'href' && value[0] === '#' && ids.has(value.slice(1))) {
          attr.value = '#' + ids.get(value.slice(1));
        } else if (/^aria-(labelledby|describedby|controls|owns|details|activedescendant|flowto|errormessage)$/.test(name)) {
          attr.value = value.replace(/\S+/g, function (id) { return ids.get(id) || id; });
        } else if (/url\(/i.test(value)) attr.value = urls(value);
      });
    });
    return svg;
  }

  function guide(f) {
    var steps = f.steps, notes = all('.vz-steps > li', f.node), stepper = f.pattern === 'stepper';
    if ((stepper || notes.length) && notes.length !== steps.length) {
      throw new Error(f.pattern + ' needs one .vz-steps li per scene step');
    }
    var first = doc.querySelector('figure[data-vz="stepper"]') === f.node;
    var prefix = '#' + (first ? '' : f.id + '-') + 'step-';
    var saved = null, scrubbing = false, hold = 0;
    var bar = after(f.svg, make('div', { cls: 'vz-bar vz-guide', role: 'group', 'aria-label': 'Walkthrough' }));
    var actions = make('div', { cls: 'vz-actions' }, bar);
    var play = btn('Play', 'vz-btn vz-play', actions);
    var restart = btn('Restart', 'vz-btn vz-restart', actions);
    var prev = btn('Previous step', 'vz-btn vz-prev', actions);
    var next = btn('Next step', 'vz-btn vz-next', actions);
    var overview = btn('Overview', 'vz-btn vz-overview', actions);
    restart.textContent = '↺'; prev.textContent = '←'; next.textContent = '→';
    var track = make('div', { cls: 'vz-progress' }, bar);
    var scrub = make('input', { type: 'range', cls: 'vz-scrub', min: 0, max: 1000, step: 1, 'aria-label': 'Scrub through time' }, track);
    var end = f.duration.toFixed(1);
    var widest = stepper ? 'Step ' + steps.length + ' of ' + steps.length : end + ' / ' + end + ' s';
    var time = make('span', { cls: 'vz-time', 'data-widest': widest }, track);
    var speed = make('select', { cls: 'vz-select', 'aria-label': 'Playback speed' }, track);
    var back = btn('Return', 'vz-btn vz-return', track);
    [0.5, 1, 2].forEach(function (s) { make('option', { value: s, text: s + '×' }, speed).selected = s === 1; });
    if (stepper) time.setAttribute('aria-live', 'polite');

    function link() {
      if (!stepper) return;
      if (f.cur >= 0) history.replaceState(null, '', prefix + (f.cur + 1));
      else if (location.hash.startsWith(prefix)) history.replaceState(null, '', location.href.split('#')[0]);
    }
    function jump(t, remember, full) {
      if (remember && saved === null && !f.isOverview && f.t !== t) saved = f.t;
      scrubbing = false;
      f.pause();
      f.seek(t, full);
      link();
    }
    function commit(t) { saved = null; jump(t); }
    f.goto = function (i) { jump(steps[clamp(i, 0, steps.length - 1)], true, false); };
    f.overview = function () { jump(f.duration, true, true); };
    f.play = function () {
      if (reduce || f.playing) return;
      if (active) active.pause();
      saved = null;
      scrubbing = false;
      if (f.t >= f.duration) f.seek(0);
      active = f;
      last = performance.now();
      f.playing = true;
      f.emit();
      link();
      raf = requestAnimationFrame(tick);
    };
    f.advance = function (dt) {
      var elapsed = dt * f.speed, before = f.cur;
      // Only guided reading gets extra dwell time. Seeking and video retain the authored timing.
      if (hold > 0) { hold -= elapsed; return; }
      var stop = stepper && before + 1 < steps.length ? steps[before + 1] : f.duration;
      f.seek(Math.min(f.t + elapsed, stop));
      if (f.cur !== before) link();
      if (f.t >= f.duration) f.pause();
    };

    var noteButtons = notes.map(function (li, i) {
      var b = make('button', { type: 'button', cls: 'vz-step-btn' });
      while (li.firstChild) b.appendChild(li.firstChild);
      li.appendChild(b);
      b.onclick = function () { f.goto(i); };
      return b;
    });
    play.onclick = function () { if (f.playing) f.pause(); else f.play(); };
    restart.onclick = function () { commit(0); };
    prev.onclick = function () { jump(steps[f.t > steps[f.cur] ? f.cur : f.cur - 1]); };
    next.onclick = function () { if (f.isOverview) commit(steps[0]); else jump(steps[f.cur + 1]); };
    overview.onclick = f.overview;
    back.onclick = function () { if (saved !== null) commit(saved); };
    // A drag can produce many inputs, even crossing the saved time. Bookmark only its origin.
    scrub.onpointerdown = function () { scrubbing = false; if (f.playing) f.pause(); };
    scrub.oninput = function () {
      jump(+scrub.value / 1000 * f.duration, !scrubbing);
      scrubbing = true;
    };
    scrub.onchange = scrub.onpointercancel = scrub.onblur = function () { scrubbing = false; };
    speed.onchange = function () { f.speed = +speed.value; };
    f.node.setAttribute('tabindex', '0');
    f.node.addEventListener('keydown', function (e) {
      if (e.target !== f.node || e.metaKey || e.ctrlKey || e.altKey) return;
      var key = { ' ': play, ArrowLeft: prev, ArrowRight: next, Home: restart, End: overview }[e.key];
      if (key && !key.hidden) { e.preventDefault(); key.click(); }
    });
    f.views.push(function () {
      var before = f.cur;
      f.cur = -1;
      if (!f.isOverview) steps.forEach(function (s, i) { if (s <= f.t) f.cur = i; });
      if (before !== f.cur) {
        notes.forEach(function (li, i) {
          noteButtons[i].setAttribute('aria-pressed', String(i === f.cur));
          if (i === f.cur) li.setAttribute('aria-current', 'step');
          else li.removeAttribute('aria-current');
        });
        hold = stepper && f.cur >= 0 && f.t === steps[f.cur] ?
          Math.max(1.5, notes[f.cur].textContent.trim().split(/\s+/).length / 3) : 0;
      }
      var label = f.playing ? 'Pause' : (f.t > 0 && f.t < f.duration ? 'Resume' : 'Play');
      if (play.textContent !== label) {
        play.textContent = label; play.title = label; play.setAttribute('aria-label', label);
      }
      play.hidden = speed.hidden = reduce;
      prev.disabled = f.isOverview || f.t <= steps[0];
      next.disabled = f.cur >= steps.length - 1;
      overview.disabled = f.isOverview;
      back.hidden = saved === null || (!f.isOverview && f.t === saved);
      if (!back.hidden) {
        back.title = 'Return to ' + saved.toFixed(1) + ' s';
        back.setAttribute('aria-label', back.title);
      }
      // The diagram shows the full route while the guide is queued to start at the beginning.
      scrub.value = f.isOverview ? 0 : f.t / f.duration * 1000;
      var total = stepper ? steps.length + ' steps' : f.duration + ' s total';
      var status = f.isOverview ? total : (stepper && f.cur >= 0 ?
        'Step ' + (f.cur + 1) + ' of ' + steps.length : f.t.toFixed(1) + ' / ' + f.duration.toFixed(1) + ' s');
      if (time.textContent !== status) {
        time.textContent = status;
        scrub.setAttribute('aria-valuetext', f.isOverview ? 'Overview. Guide at start. ' + total : status);
      }
    });

    f.print = function () {
      f.pause();
      if (stepper) {
        var wrap = make('div', { cls: 'vz-print' });
        steps.forEach(function (t, i) {
          f.seek(t);
          var p = make('div', { cls: 'vz-panel' }, wrap);
          make('p', { text: 'Step ' + (i + 1) + '. ' + notes[i].textContent.trim() }, p);
          p.appendChild(printStage(f, i));
        });
        after(f.svg, wrap);
        f.node.classList.add('vz-printing');
      }
      f.seek(f.duration, true);
    };
    var match = stepper && /^#(?:(.+)-)?step-(\d+)$/.exec(location.hash);
    var index = match && (match[1] ? match[1] === f.id : first) ? +match[2] - 1 : -1;
    if (index >= 0 && index < steps.length) f.seek(steps[index]);
    else f.seek(f.duration, true);
  }

  var PATTERNS = {
    player: guide,
    stepper: guide,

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
      var step = c.step ?? 1, span = c.max - c.min;
      if (![c.min, c.max, c.value, step, span].every(Number.isFinite) ||
          step <= 0 || step > span || c.value < c.min || c.value > c.max) {
        throw new Error('scene.lab needs finite min < max, a positive step within the range and an in-range value');
      }
      if (!c.expr || !c.label || !c.readout) throw new Error('scene.lab needs expr, label and readout');
      var bound = c.bind != null ? f.svg.querySelector(c.bind) : null;
      if (c.bind != null && !bound) throw new Error('scene.lab.bind matches nothing: ' + c.bind);
      var fn = new Function('x', 'return (' + c.expr + ');');
      function calculate(x) {
        var y = fn(x);
        if (!Number.isFinite(y)) throw new Error('scene.lab.expr returned ' + y + ' for x=' + x);
        return y;
      }
      calculate(c.min); calculate(c.max);
      var box = after(f.svg, make('div', { cls: 'vz-lab' }));
      var row = make('label', { cls: 'vz-lab-row' }, box);
      make('span', { text: c.label }, row);
      var inp = make('input', { type: 'range', cls: 'vz-range', min: c.min, max: c.max, step: step, value: c.value, 'aria-label': c.label }, row);
      if (+inp.value !== c.value) throw new Error('scene.lab.value must align with scene.lab.step from min');
      var val = make('span', { cls: 'vz-lab-val' }, row);
      var out = make('p', { cls: 'vz-readout', 'aria-live': 'polite' }, box);
      make('p', { cls: 'vz-formula', text: c.formula || c.expr }, box);
      inp.oninput = function () { f.seek((+inp.value - c.min) / span * f.duration); };
      f.views.push(function () {
        inp.value = c.min + f.t / f.duration * span;
        var x = +inp.value;
        val.textContent = (c.prefix || '') + fmt(x) + (c.unit ? ' ' + c.unit : '');
        var shown = (c.outPrefix || '') + fmt(calculate(x)) + (c.outSuffix || '');
        out.textContent = c.readout + ': ' + shown;
        if (bound) bound.textContent = shown;
      });
      f.seek((c.value - c.min) / span * f.duration);
    },

    reveal: function (f) {
      var levels = all('.vz-level', f.node), srcBox = f.node.querySelector('.vz-sources');
      if (!levels.length) throw new Error('reveal needs at least one .vz-level');
      var dlg = make('dialog', { cls: 'vz-dialog', 'aria-label': 'Source' }, f.node);
      var body = make('div', {}, dlg);
      var close = btn('Close', 'vz-btn', dlg);
      close.onclick = function () { if (dlg.close) dlg.close(); else dlg.removeAttribute('open'); };
      var setters = levels.map(function (lv, i) {
        var h = lv.querySelector('h4'), b = lv.querySelector('.vz-body');
        if (!h || !b) throw new Error('reveal level ' + (i + 1) + ' needs h4 and .vz-body');
        var selector = lv.getAttribute('data-target');
        var target = selector && f.svg ? f.svg.querySelector(selector) : null;
        if (selector !== null && !target) throw new Error('reveal data-target matches nothing: ' + selector);
        var id = f.id + '-lvl-' + (i + 1);
        b.id = id;
        var t = make('button', { type: 'button', cls: 'vz-lvl-btn', 'aria-controls': id, text: h.textContent.trim() });
        h.textContent = ''; h.appendChild(t);
        var set = function (on) {
          t.setAttribute('aria-expanded', String(on)); b.hidden = !on;
          if (target) target.setAttribute('data-vz-expanded', String(on));
        };
        t.onclick = function () { set(t.getAttribute('aria-expanded') !== 'true'); };
        set(reduce || lv.hasAttribute('data-open') || i === 0);
        return set;
      });
      all('[data-source]', f.node).forEach(function (chip) {
        var sourceId = chip.getAttribute('data-source'), src = doc.getElementById(sourceId);
        if (!src) throw new Error('reveal data-source matches nothing: ' + sourceId);
        chip.onclick = function () {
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
    var b = btn('Toggle theme', 'vz-theme');
    (doc.querySelector('.vz-page') || doc.body).prepend(b);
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
      catch (e) { throw new Error('visual: figure ' + (i + 1) + ': ' + e.message, { cause: e }); }
    });
    motion.addEventListener('change', function (e) {
      reduce = e.matches;
      if (reduce && active) active.overview();
      visual.figures.forEach(function (f) { if (f.overview) f.emit(); });
    });
    window.addEventListener('beforeprint', expandForPrint);
  }
  visual.ready = new Promise(function (resolve) {
    if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', resolve);
    else resolve();
  }).then(init);
})();
