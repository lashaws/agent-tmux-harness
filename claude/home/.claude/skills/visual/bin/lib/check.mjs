// visual check <page.html> [--share]: exit 0 clean, 1 on failures (one line each), 2 if it cannot run.
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { launch } from './cdp.mjs';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Functions below are serialized into the page, so they must stay self-contained.
function audit() {
  const out = [];
  const text = (e) => (e && e.textContent || '').trim();
  const d = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
    (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/)[0] : '');
  const named = (e) => {
    if ((e.getAttribute('aria-label') || '').trim()) return true;
    const lb = e.getAttribute('aria-labelledby');
    if (lb && lb.split(/\s+/).some((id) => text(document.getElementById(id)))) return true;
    if (e.labels && [...e.labels].some((l) => text(l))) return true;
    if (/^(button|a|summary)$/i.test(e.tagName) || e.getAttribute('role') === 'button') {
      if (text(e) || [...e.querySelectorAll('img[alt]')].some((i) => i.alt.trim())) return true;
    }
    if (e.tagName === 'INPUT' && /^(button|submit|reset)$/.test(e.type) && e.value) return true;
    return !!(e.getAttribute('title') || '').trim();
  };
  document.querySelectorAll('button,input:not([type=hidden]),select,textarea,summary,[role=button],a[href]').forEach((e) => {
    if (!named(e)) out.push(['control-name', `<${d(e)}> has no accessible name`]);
  });
  const w = innerWidth, sw = document.documentElement.scrollWidth;
  if (sw > w + 1) {
    const off = [...document.body.querySelectorAll('*')].find((e) => !e.ownerSVGElement && e.getBoundingClientRect().right > w + 1);
    out.push(['overflow-390', `page scrolls sideways at ${w}px (scrollWidth ${sw}${off ? ', first offender ' + d(off) : ''})`]);
  }
  const FORMS = ['table', 'bar', 'stacked', 'line', 'dumbbell', 'diagram', 'stat', 'player', 'stepper', 'layers', 'lab', 'reveal'];
  const COLOR = /#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})\b|\b(?:rgba?|hsla?)\s*\(/i;
  document.querySelectorAll('figure.vz-figure').forEach((fig, i) => {
    const n = 'Figure ' + (i + 1);
    if (!text(fig.querySelector('figcaption'))) out.push(['figure-caption', `${n} has no figcaption text`]);
    if (fig.hasAttribute('data-illustrative') && !fig.querySelector('.vz-badge-illus')) {
      out.push(['illustrative-badge', `${n} has data-illustrative but no Illustrative badge`]);
    }
    const form = fig.getAttribute('data-form');
    if (!form) out.push(['form', `${n} has no data-form; pick one of: ${FORMS.join(', ')}`]);
    else if (!FORMS.includes(form)) out.push(['form', `${n}: data-form="${form}" is not a form; pick one of: ${FORMS.join(', ')}`]);
    else {
      const st = fig.querySelector('svg.vz-stage');
      const count = (sel) => (st ? st.querySelectorAll(sel).length : 0);
      const need = (ok, what) => { if (!ok) out.push(['form', `${n}: data-form="${form}" needs ${what}`]); };
      const conn = 'path:not(.vz-axis):not(marker path),line:not(.vz-axis)';
      if (form === 'table') need(fig.querySelector('table.vz-table'), 'a table.vz-table');
      else if (form === 'stat') need(fig.querySelector('.vz-stats .vz-stat'), 'a .vz-stats row with at least one .vz-stat');
      else if (form === 'bar' || form === 'stacked' || form === 'dumbbell') {
        need(st && count('rect:not(.vz-box),circle') >= 2, 'an svg.vz-stage with at least 2 rect or circle data marks (not .vz-box)');
      } else if (form === 'line') {
        need(st && count('path:not(.vz-axis):not(marker path),polyline:not(.vz-axis)') >= 1, 'an svg.vz-stage with a path or polyline that is not .vz-axis');
      } else if (form === 'diagram') {
        need(st && count(conn) >= 2 && count('.vz-box') >= 2, 'an svg.vz-stage with at least 2 connectors (path or line, not .vz-axis) and 2 .vz-box nodes');
      } else if (fig.getAttribute('data-vz') !== form) {
        out.push(['form', `${n}: data-form="${form}" needs data-vz="${form}" (found ${fig.getAttribute('data-vz') ? '"' + fig.getAttribute('data-vz') + '"' : 'none'})`]);
      }
    }
    const labels = [...fig.querySelectorAll('svg text')].filter((t) => t.textContent.trim()).length;
    // Bars and dots drawn with a data fill (vz-fill-*) are data marks too, as the bar/stacked/dumbbell form rule
    // above assumes; plain rects (cell backgrounds) and .vz-box nodes are not.
    if (labels >= 12 && !fig.querySelector('svg path,svg polyline,svg polygon,svg ellipse,svg image,svg use,svg line:not(.vz-axis),svg rect[class*="vz-fill"],svg circle[class*="vz-fill"]')) {
      out.push(['svg-table', `${n} draws a table in SVG (${labels} labels, no data marks); use table.vz-table`]);
    }
    fig.querySelectorAll('svg.vz-stage').forEach((s) => {
      const num = (a) => /^\s*\d+(\.\d+)?\s*$/.test(s.getAttribute(a) || '');
      if (!num('width') || !num('height')) {
        out.push(['stage-width', `${n} svg.vz-stage needs numeric width and height attributes; set them to the viewBox size`]);
      }
    });
    fig.querySelectorAll('svg text').forEach((t) => {
      const h = t.getBoundingClientRect().height;
      if (h > 0 && h < 11 && t.textContent.trim()) {
        out.push(['svg-text-390', `${n} text "${t.textContent.trim().slice(0, 24)}" renders ${h.toFixed(1)}px tall at ${w}px; needs 11px or more`]);
      }
    });
    fig.querySelectorAll('*').forEach((e) => {
      for (const a of ['style', 'fill', 'stroke', 'stop-color', 'flood-color', 'color']) {
        const v = e.getAttribute(a);
        if (v && COLOR.test(v)) out.push(['raw-color', `${n}: <${d(e)}> ${a}="${v}" is a raw color; use a token`]);
      }
    });
  });
  document.querySelectorAll('script:not([src]):not([data-vz-kit])').forEach((s) => {
    const m = s.textContent.match(COLOR);
    if (m) out.push(['raw-color', `page script contains raw color "${m[0]}"; use a token`]);
  });
  return out;
}

function auditPrint() {
  const out = [], max = 11 * 96 - 1.2 * 96;
  document.querySelectorAll('figure.vz-figure').forEach((fig, i) => {
    const s = fig.querySelector('svg.vz-stage');
    if (!s) return;
    // The stage plus the badge row and caption above it must fit one page, since they are kept together.
    const hh = (e) => (e ? e.getBoundingClientRect().height : 0);
    const stage = hh(s), h = stage + hh(fig.querySelector('.vz-head')) + hh(fig.querySelector('figcaption'));
    if (h > max) out.push(['print-fit', `Figure ${i + 1} prints ${Math.round(h)}px tall (stage ${Math.round(stage)}px), over the ${Math.round(max)}px page content height; shrink its viewBox`]);
  });
  return out;
}

function auditNoJs() {
  const out = [];
  document.querySelectorAll('figure.vz-figure').forEach((fig, i) => {
    const s = fig.querySelector('svg');
    let ok = false;
    const tb = fig.querySelector('table.vz-table');
    const sts = fig.querySelector('.vz-stats');
    if (tb && (tb.textContent || '').trim()) ok = true;
    else if (sts && (sts.textContent || '').trim()) ok = true;
    else if (s && s.querySelector('path,rect,circle,ellipse,line,polyline,polygon,text,image,use')) {
      const b = s.getBBox();
      ok = b.width > 0 && b.height > 0;
    }
    if (!ok) out.push(['empty-stage', `Figure ${i + 1} stage is empty with JS off`]);
  });
  return out;
}

async function auditMotion() {
  const snap = () => [...document.querySelectorAll('figure.vz-figure svg')].map((s) => s.outerHTML).join('|');
  const a = snap();
  await new Promise((r) => setTimeout(r, 600));
  const out = [];
  if (a !== snap()) out.push(['reduced-motion', 'SVG changes over time under prefers-reduced-motion']);
  const css = document.getAnimations().filter((x) => x.playState === 'running').length;
  if (css) out.push(['reduced-motion', `${css} CSS animation(s) running under prefers-reduced-motion`]);
  return out;
}

async function load(browser, url, { width = 1280, js = true, reduced = false, block = false, print = false } = {}) {
  const page = await browser.newPage();
  const errors = [], requests = [];
  page.on('Runtime.exceptionThrown', (p) => errors.push(p.exceptionDetails.exception?.description?.split('\n')[0] || p.exceptionDetails.text));
  page.on('Runtime.consoleAPICalled', (p) => {
    if (p.type === 'error') errors.push('console.error: ' + p.args.map((a) => a.value ?? a.description).join(' '));
  });
  page.on('Log.entryAdded', (p) => {
    if (p.entry.level === 'error') errors.push(p.entry.text + (p.entry.url ? ' ' + p.entry.url : ''));
  });
  page.on('Network.requestWillBeSent', (p) => requests.push(p.request.url));
  for (const dom of ['Runtime', 'Log', 'Network']) await page.send(dom + '.enable');
  if (block) await page.send('Network.setBlockedURLs', { urls: ['http://*', 'https://*', 'ws://*', 'wss://*'] });
  await page.send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: false });
  if (!js) await page.send('Emulation.setScriptExecutionDisabled', { value: true });
  if (reduced) await page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  if (print) await page.send('Emulation.setEmulatedMedia', { media: 'print' });
  await page.goto(url);
  if (js) await page.eval('window.visual ? Promise.race([window.visual.ready, new Promise((r) => setTimeout(r, 3000))]) : null');
  await sleep(300);
  return { page, errors, requests };
}

export async function check(file, { share = false } = {}) {
  const abs = resolve(file);
  if (!existsSync(abs)) throw new Error(`no such file: ${file}`);
  const url = pathToFileURL(abs).href;
  const fails = [];
  const add = (rule, msg) => fails.push({ rule, msg: msg.replace(/\s+/g, ' ').trim() });
  const browser = await launch();
  try {
    const main = await load(browser, url, { width: 390, block: share });
    main.errors.forEach((e) => add('console-error', e));
    (await main.page.eval(`(${audit})()`)).forEach(([r, m]) => add(r, m));
    if (share) {
      main.requests
        .filter((u) => !/^(data|blob|about):/.test(u) && u !== url)
        .forEach((u) => add('share-network', `page requested ${u}; --share needs a self-contained file`));
    }
    const prt = await load(browser, url, { width: 701, print: true });
    (await prt.page.eval(`(${auditPrint})()`)).forEach(([r, m]) => add(r, m));
    const nojs = await load(browser, url, { js: false });
    (await nojs.page.eval(`(${auditNoJs})()`)).forEach(([r, m]) => add(r, m));
    const calm = await load(browser, url, { reduced: true });
    (await calm.page.eval(`(${auditMotion})()`)).forEach(([r, m]) => add(r, m));
  } finally {
    await browser.close();
  }
  if (share) {
    const src = readFileSync(abs, 'utf8');
    for (const u of new Set(src.match(/https?:\/\/[^\s"'<>)\\]+/g) || [])) add('share-url', `source contains URL ${u}`);
  }
  const seen = new Set();
  return fails.filter((f) => { const k = f.rule + f.msg; return seen.has(k) ? false : (seen.add(k), true); });
}

export function printFails(fails) {
  for (const f of fails) console.log(`FAIL [${f.rule}] ${f.msg}`);
}

export async function runCheck({ pos, flags }) {
  if (!pos[0]) throw new Error('usage: visual check <page.html> [--share]');
  const fails = await check(pos[0], { share: !!flags.share });
  printFails(fails);
  if (!fails.length) console.log(`OK ${pos[0]}`);
  return fails.length ? 1 : 0;
}
