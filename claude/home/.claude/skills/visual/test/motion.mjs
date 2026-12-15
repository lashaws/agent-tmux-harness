// Run with node test/motion.mjs. Exercise the shipped kit in a fresh local browser.
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { launch } from '../bin/lib/cdp.mjs';

const kit = new URL('../kit/', import.meta.url).href;
function figure(id, pattern, scene) {
  return `<figure class="vz-figure" id="${id}" data-form="${pattern}" data-vz="${pattern}" data-loop data-autoplay>
    <figcaption>Step three finishes the job.</figcaption>
    <svg class="vz-stage" width="200" height="50" viewBox="0 0 200 50" aria-labelledby="${id}-title ${id}-desc">
      <title id="${id}-title">Progress</title><desc id="${id}-desc">Three steps.</desc>
      <defs>
        <marker id="${id}-tip" markerWidth="6" markerHeight="6"><path d="M0 0L6 3L0 6Z"/></marker>
        <path id="${id}-shape" d="M0 0H200V50H0Z" fill="white"/>
        <mask id="${id}-clip"><use href="#${id}-shape"/></mask>
      </defs>
      <path d="M110 30H170" stroke="black" marker-end="url(#${id}-tip)" style="mask:url('#${id}-clip')"/>
      <rect width="180" height="20"/><text x="0" y="40">Done</text>
    </svg>
    ${pattern === 'stepper' ? '<ol class="vz-steps"><li>Start</li><li>Inspect</li><li>Finish</li></ol>' : ''}
    ${scene ? '<script type="application/json" class="vz-scene">' + JSON.stringify(scene) + '</script>' : ''}
  </figure>`;
}
const scene = {
  duration: 1, steps: [0, 0.5, 1],
  resize: [{ sel: 'rect', attr: 'width', from: 20, to: 180, t0: 0, t1: 1, ease: 'lin' }],
  tracks: [{ sel: 'text', attr: 'text', keys: [[0, 'Step 1'], [0.5, 'Step 2'], [1, 'Done']] }],
};

async function test(browser, dir) {
  function fixture(file, content) {
    const path = join(dir, file + '.html');
    writeFileSync(path, `<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="${kit}visual.css">
      <main class="vz-page">${content}</main><script src="${kit}visual.js"></script>`);
    return pathToFileURL(path).href;
  }
  const url = fixture('guides', figure('path', 'player', scene) + figure('first', 'stepper', scene) + figure('second', 'stepper', scene));
  const page = await browser.newPage();
  const run = (js) => page.eval(js);
  const load = async (href) => {
    await page.goto(href);
    await run('visual.ready');
  };
  const click = (sel) => run(`document.querySelector('${sel}').click()`);
  const pressState = () => run(`[...document.querySelectorAll('#first .vz-step-btn')].map(b => b.ariaPressed)`);
  const returnHidden = () => run(`document.querySelector('#path .vz-return').hidden`);
  const scrub = (...points) => run(`(() => {
    const slider = document.querySelector('#path .vz-scrub');
    for (const p of ${JSON.stringify(points)}) {
      slider.value = p;
      slider.dispatchEvent(new Event('input'));
    }
    slider.dispatchEvent(new Event('change'));
  })()`);
  const state = (n) => run(`(() => {
    const f = visual.figures[${n}];
    return [f.playing, f.t, f.isOverview, +f.svg.querySelector('rect').getAttribute('width'), f.svg.querySelector('text').textContent];
  })()`);
  const overview = [false, 1, true, 180, 'Done'];
  const wait = (ms) => run(`new Promise(r => setTimeout(r, ${ms}))`);
  const media = (value) => page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value }] });
  const resize = width => page.send('Emulation.setDeviceMetricsOverride', { width, height: 844, deviceScaleFactor: 1, mobile: false });
  const long = fixture('long', figure('path', 'player', { ...scene, duration: 123.4, steps: [0, 1, 123.4] }));
  const bounds = () => run(`(() => {
    const { x, y, width, height } = document.querySelector('#path .vz-scrub').getBoundingClientRect();
    return { x, y, width, height };
  })()`);
  for (const width of [320, 390]) {
    await resize(width);
    await load(long + '?width=' + width);
    const start = await bounds();
    await click('#path .vz-next');
    await click('#path .vz-next');
    assert.deepEqual(await bounds(), start, 'elapsed time text must not shift the slider');
    const pointer = (type, fraction) => page.send('Input.dispatchMouseEvent', {
      type, button: 'left', buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1,
      x: start.x + start.width * fraction, y: start.y + start.height / 2
    });
    await pointer('mousePressed', .52);
    assert.equal(await returnHidden(), false);
    assert.deepEqual(await bounds(), start, 'Return must not shrink the slider during a drag');
    await pointer('mouseMoved', .69);
    await pointer('mouseReleased', .69);
    assert.deepEqual(await bounds(), start);
    const progress = (await state(0))[1] / 123.4;
    assert.ok(progress > .65 && progress < .77, 'unexpected scrub position ' + progress);
    assert.equal(await run('document.documentElement.scrollWidth'), width);
    await click('#path .vz-return');
    assert.equal((await state(0))[1], 1);
  }
  console.log('PASS pointer scrubbing keeps the same track through Return and time changes at 320px and 390px');
  await load(url);
  await wait(120);
  for (const n of [0, 1, 2]) assert.deepEqual(await state(n), overview);
  assert.equal(await run('document.querySelectorAll("[aria-current=step]").length'), 0);
  assert.equal(await run(`[...document.querySelectorAll('.vz-scrub')].every(s =>
    s.value === '0' && s.getAttribute('aria-valuetext').includes('Overview'))`), true);
  assert.deepEqual(await pressState(), ['false', 'false', 'false']);
  await scrub(100, 150, 250);
  assert.equal(await returnHidden(), true, 'drag from overview must not capture the first pointer tick');
  await click('#path .vz-overview');
  await click('#path .vz-next');
  assert.deepEqual(await state(0), [false, 0, false, 20, 'Step 1']);
  await click('#path .vz-next');
  assert.deepEqual(await state(0), [false, 0.5, false, 100, 'Step 2']);
  await click('#path .vz-prev');
  assert.equal((await state(0))[1], 0);
  assert.equal(await returnHidden(), true);
  await scrub(250);
  assert.deepEqual(await state(0), [false, 0.25, false, 60, 'Step 1']);
  await click('#path .vz-return');
  assert.equal((await state(0))[1], 0, 'a paused position at zero is a valid bookmark');
  await click('#path .vz-next');
  await scrub(750, 500, 350, 250);
  assert.equal(await returnHidden(), false);
  await click('#path .vz-overview');
  assert.deepEqual(await state(0), overview);
  assert.equal(await run('document.documentElement.scrollWidth'), 390);
  await click('#path .vz-return');
  assert.equal((await state(0))[1], 0.5, 'neither dragging nor opening overview should displace the original position');
  assert.equal(await returnHidden(), true);
  await scrub(700);
  await click('#path .vz-restart');
  assert.equal(await returnHidden(), true);
  await click('#path .vz-overview');
  await click('#path .vz-play');
  assert.equal(await returnHidden(), true, 'playing again must clear a stale return');
  await wait(120);
  await click('#path .vz-play');
  const paused = await state(0);
  assert.ok(!paused[0] && paused[1] > 0 && paused[1] < 1, JSON.stringify(paused));
  await wait(80);
  assert.deepEqual(await state(0), paused);
  await run(`visual.figures[0].play();
    document.querySelector('#path .vz-scrub').dispatchEvent(new PointerEvent('pointerdown'))`);
  await scrub(700, 850);
  await click('#path .vz-return');
  assert.deepEqual(await state(0), paused, 'a scrub during playback must restore the paused frame');
  await run(`const speed = document.querySelector('#path .vz-select');
    speed.value = 2; speed.dispatchEvent(new Event('change'))`);
  assert.equal(await run('visual.figures[0].speed'), 2);
  await click('#path .vz-play');
  assert.ok((await state(0))[1] >= paused[1]);
  await wait(850);
  assert.deepEqual(await state(0), [false, 1, false, 180, 'Done']);
  console.log('PASS overview, manual stepping, label timing, seeking, return, pause, resume, speed and finite playback');

  await click('#path .vz-play');
  await click('#first .vz-play');
  assert.equal((await state(0))[0], false);
  await wait(100);
  assert.deepEqual(await state(1), [true, 0, false, 20, 'Step 1']);
  await click('#first li:nth-child(2) button');
  assert.deepEqual(await state(1), [false, 0.5, false, 100, 'Step 2']);
  assert.deepEqual(await pressState(), ['false', 'true', 'false']);
  assert.equal(await run('location.hash'), '#step-2');
  await click('#first .vz-return');
  assert.equal((await state(1))[1], 0);
  assert.deepEqual(await pressState(), ['true', 'false', 'false']);
  await click('#first .vz-overview');
  assert.deepEqual(await pressState(), ['false', 'false', 'false']);
  assert.equal(await run('location.hash'), '');
  await click('#second li:last-child button');
  assert.equal(await run('location.hash'), '#second-step-3');
  await run(`document.querySelector('#second').dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowLeft'}))`);
  assert.deepEqual(await state(2), [false, 0.5, false, 100, 'Step 2']);
  // Reload the document, not just its hash.
  await load(url + '?link=1#step-2');
  assert.deepEqual(await state(1), [false, 0.5, false, 100, 'Step 2']);
  assert.deepEqual(await state(2), overview);
  await load(url + '?link=2#second-step-1');
  assert.deepEqual(await state(1), overview);
  assert.deepEqual(await state(2), [false, 0, false, 20, 'Step 1']);
  await load(url + '?link=3#step-99');
  assert.deepEqual(await state(1), overview);
  console.log('PASS one clock, reading pause, direct exploration, restore, keyboard and scoped step links');

  await click('#first .vz-play');
  await media('reduce');
  await wait(120);
  assert.deepEqual(await state(1), overview);
  await load(url + '?mode=reduce');
  assert.equal(await run('document.querySelectorAll(".vz-play:not([hidden]),.vz-select:not([hidden])").length'), 0);
  await click('#first .vz-next');
  await click('#first .vz-next');
  await run('visual.figures[1].play()');
  await wait(100);
  assert.deepEqual(await state(1), [false, 0.5, false, 100, 'Step 2']);
  await run('visual.expandForPrint()');
  assert.deepEqual(await run(`[...document.querySelectorAll('#first .vz-panel svg text')].map(t => t.textContent)`), ['Step 1', 'Step 2', 'Done']);
  assert.equal(await run(`(() => {
    const ids = [...document.querySelectorAll('[id]')].map(el => el.id);
    const panels = [...document.querySelectorAll('.vz-panel svg')];
    return new Set(ids).size === ids.length && panels.length === 6 &&
      document.querySelector('#first > svg [marker-end]').getAttribute('marker-end') === 'url(#first-tip)' &&
      panels.every(svg => {
        const line = svg.querySelector('[marker-end]');
        const id = sel => svg.querySelector(sel).id;
        return line.getAttribute('marker-end') === 'url(#' + id('marker') + ')' &&
          line.style.mask.includes('#' + id('mask')) &&
          svg.querySelector('use').getAttribute('href') === '#' + id('defs > path') &&
          svg.getAttribute('aria-labelledby') === id('title') + ' ' + id('desc');
      });
  })()`), true, 'each printed stage must reference its own visible marker, mask and labels');
  console.log('PASS live reduced motion, instant stepping and printed step states with isolated SVG references');

  const dark = (media) => page.send('Emulation.setEmulatedMedia', { media,
    features: [{ name: 'prefers-color-scheme', value: 'dark' }] });
  const contrast = () => run(`(() => {
    const lum = color => color.match(/\\d+/g).reduce((sum, n, i) => {
      const v = n / 255;
      return sum + [0.2126, 0.7152, 0.0722][i] * (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
    }, 0);
    const bg = lum(getComputedStyle(document.body).backgroundColor);
    const fg = lum(getComputedStyle(document.querySelector('figcaption')).color);
    return [(fg < bg), (Math.max(fg, bg) + .05) / (Math.min(fg, bg) + .05)];
  })()`);
  for (const theme of ['', 'dark']) {
    await run(`document.documentElement.dataset.theme = '${theme}'`);
    await dark('screen');
    const [darkText, screenRatio] = await contrast();
    assert.ok(!darkText && screenRatio >= 4.5);
    await dark('print');
    const [ink, printRatio] = await contrast();
    assert.ok(ink && printRatio >= 4.5, 'printing a dark page must use readable dark text');
  }
  console.log('PASS automatic and selected dark themes retain print contrast');

  for (const [name, invalid, expected] of [
    ['missing', null, /figure 1: player needs a positive scene.duration/],
    ['steps', { ...scene, steps: [0, 1, 0.5] }, /figure 1: scene.steps needs increasing times/],
    ['keys', { ...scene, tracks: [{ sel: 'rect', attr: 'width', keys: [[0, 1], [2, 3]] }] }, /figure 1: scene rect needs increasing times/]
  ]) await assert.rejects(load(fixture(name, figure('bad', 'player', invalid))), expected);
  const lab = { label: 'Count', readout: 'Total', min: 0, max: 10, value: 5, expr: 'x' };
  for (const [key, value, expected] of [
    ['step', 0, /positive step/], ['expr', '1 \/ x', /Infinity for x=0/], ['bind', '#missing', /lab.bind matches nothing/]
  ]) await assert.rejects(load(fixture(key, figure('bad', 'lab', { lab: { ...lab, [key]: value } }))), expected);
  const reveal = figure('bad', 'reveal').replace('</figure>',
    '<section class="vz-level" data-target="rect"><h4>Why</h4><div class="vz-body"><button data-source="missing">Study</button></div></section></figure>');
  await assert.rejects(load(fixture('source', reveal)), /data-source matches nothing/);
  await assert.rejects(load(fixture('target', reveal.replace('target="rect"', 'target="circle"'))), /data-target matches nothing/);
  const missingNotes = figure('bad', 'stepper', scene).replace('data-vz="stepper"', 'data-vz="player"').replace('<li>Start</li>', '');
  await assert.rejects(load(fixture('notes', missingNotes)), /player needs one .vz-steps li/);
  console.log('PASS invalid scenes reject readiness with figure and reason');
}

const dir = mkdtempSync(join(tmpdir(), 'visual-motion-'));
try {
  const browser = await launch();
  try { await test(browser, dir); } finally { await browser.close(); }
} finally {
  rmSync(dir, { recursive: true });
}
// cdp.mjs leaves a navigation deadline per page. No browser or fixture survives here.
process.exit(0);
