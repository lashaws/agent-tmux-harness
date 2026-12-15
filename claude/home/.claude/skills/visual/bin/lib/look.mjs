// visual look PAGE [--states] [--pdf] [--out DIR]. Only the files from this run go to stdout.
import { existsSync, mkdirSync, mkdtempSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { basename, dirname, extname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { launch } from './cdp.mjs';

// Runs inside the page. Each yield pauses on a real rendered state for a 1x capture.
function* crops(interactive) {
  const toggle = document.querySelector('.vz-theme');
  if (interactive && toggle) {
    const root = document.documentElement, before = root.dataset.theme;
    toggle.click();
    if (root.dataset.theme === before) throw new Error('Theme did not change');
    toggle.click();
    if (root.dataset.theme !== before) throw new Error('Theme did not reset');
  }
  for (const [i, f] of visual.figures.entries()) {
    const { node, pattern, steps, duration } = f;
    const require = (ok, what) => { if (!ok) throw new Error(`Figure ${i + 1}: ${what}`); };
    const find = (sel) => {
      const el = node.querySelector(sel);
      require(el, `missing ${sel}`);
      return el;
    };
    const frame = (suffix = '', el = node) => {
      const r = el.getBoundingClientRect(), x = Math.floor(r.left + scrollX), y = Math.floor(r.top + scrollY);
      require(r.width > 0 && r.height > 0, `empty capture ${suffix}`);
      return { suffix: `-fig${i + 1}${suffix}`, clip: { x, y, width: Math.ceil(r.right + scrollX) - x, height: Math.ceil(r.bottom + scrollY) - y } };
    };
    const input = (el, value, type = 'input') => {
      el.value = value;
      el.dispatchEvent(new Event(type, { bubbles: true }));
    };
    yield frame();
    if (!interactive) continue;
    if (pattern === 'player' || pattern === 'stepper') {
      require(!f.playing, 'guide started without a reader action');
      const play = find('.vz-play'), speed = find('.vz-select');
      if (!play.hidden) {
        play.click(); require(f.playing, 'Play did not start');
        play.click(); require(!f.playing, 'Pause did not stop playback');
        input(speed, 2, 'change'); require(f.speed === 2, 'speed did not change');
        input(speed, 1, 'change');
      }
      find('.vz-restart').click(); require(f.t === 0 && !f.playing, 'restart failed');
      find('.vz-overview').click(); require(f.isOverview, 'overview failed');
      const back = find('.vz-return');
      require(!back.hidden, 'missing return to the paused guide');
      back.click(); require(f.t === 0 && !f.isOverview, 'return lost the previous position');
      find('.vz-overview').click();
      find('.vz-next').click(); require(f.cur === 0, 'next did not select the first step');
      if (steps.length > 1) {
        find('.vz-next').click(); require(f.cur === 1, 'next did not advance');
        find('.vz-prev').click(); require(f.cur === 0, 'previous did not rewind');
      }
      const scrub = find('.vz-scrub'), notes = node.querySelectorAll('.vz-step-btn');
      input(scrub, 500); require(f.t === duration / 2 && !f.playing, 'scrub did not pause at midpoint');
      // Deduplicate authored steps that also fall at the start, midpoint or end.
      const times = [...new Set([0, ...steps, duration / 2, duration])].sort((a, b) => a - b);
      for (const t of times) {
        const k = steps.indexOf(t);
        if (k < 0) input(scrub, 1000 * t / duration);
        else if (notes[k]) notes[k].click();
        else f.goto(k);
        require(f.t === t && !f.playing, `could not inspect ${t}s`);
        const key = t === 0 ? '-start' : t === duration ? '-end' : t === duration / 2 ? '-mid' : '';
        yield frame((k < 0 ? '' : `-step${k + 1}`) + key);
      }
      find('.vz-overview').click();
    } else if (pattern === 'lab') {
      const range = find('.vz-range'), start = range.value, min = +range.min, max = +range.max;
      require(max > min, 'invalid lab range');
      for (const [key, value] of [['min', min], ['mid', (min + max) / 2], ['max', max]]) {
        input(range, value);
        require(Math.abs(f.t / duration - (+range.value - min) / (max - min)) < 1e-6, 'slider did not update the scene');
        yield frame(`-${key}`);
      }
      input(range, start);
    } else if (pattern === 'layers') {
      const layers = node.querySelectorAll('[data-layer]'), pills = node.querySelectorAll('.vz-pill');
      require(pills.length && pills.length === layers.length, 'missing layer controls');
      for (const [j, pill] of pills.entries()) {
        pill.click(); require(getComputedStyle(layers[j]).display === 'none', 'layer did not hide');
        yield frame(`-layer${j + 1}-off`);
        pill.click(); require(getComputedStyle(layers[j]).display !== 'none', 'layer did not return');
      }
    } else if (pattern === 'reveal') {
      const levels = node.querySelectorAll('.vz-lvl-btn');
      require(levels.length, 'missing detail controls');
      for (const b of levels) {
        if (b.getAttribute('aria-expanded') === 'true') b.click();
        b.click();
        require(!document.getElementById(b.getAttribute('aria-controls')).hidden, 'detail did not open');
      }
      yield frame('-expanded');
      for (const [j, chip] of node.querySelectorAll('[data-source]').entries()) {
        const dialog = find('.vz-dialog');
        chip.click(); require(dialog.open, 'source did not open');
        yield frame(`-source${j + 1}`, dialog);
        find('.vz-dialog button.vz-btn').click(); require(!dialog.open, 'source did not close');
      }
    }
  }
}

async function capture(browser, url, dir, states, name, width, theme) {
  const page = await browser.newPage();
  const issues = [];
  page.on('Runtime.exceptionThrown', ({ exceptionDetails: e }) => issues.push(e.exception?.description ?? e.text));
  page.on('Runtime.consoleAPICalled', (p) => { if (p.type === 'error') issues.push(p.args.map((a) => a.value ?? a.description).join(' ')); });
  page.on('Log.entryAdded', ({ entry }) => { if (entry.level === 'error') issues.push(entry.text); });
  for (const domain of ['Network', 'Runtime', 'Log']) await page.send(domain + '.enable');
  await page.send('Network.setBlockedURLs', { urls: ['http://*', 'https://*', 'ws://*', 'wss://*'] });
  await page.send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: false });
  const features = [{ name: 'prefers-color-scheme', value: theme }];
  if (name === 'no-js') await page.send('Emulation.setScriptExecutionDisabled', { value: true });
  if (name === 'reduced-motion') features.push({ name: 'prefers-reduced-motion', value: 'reduce' });
  await page.send('Emulation.setEmulatedMedia', { features });
  await page.goto(url);
  await page.eval(`Promise.race([
    Promise.all([window.visual?.ready, document.fonts.ready]).then(() => { document.documentElement.dataset.theme = '${theme}'; }),
    new Promise((_, reject) => setTimeout(() => reject(new Error('Timed out waiting for page initialization')), 5000))
  ])`);
  const shot = async ({ suffix, clip }) => {
    const { data } = await page.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true, clip: { ...clip, scale: 1 } });
    if (issues.length) throw new Error(`${name}${suffix}: ${issues.join(' / ')}`);
    writeFileSync(join(dir, name + suffix + '.png'), Buffer.from(data, 'base64'));
  };
  const height = await page.eval('Math.ceil(document.documentElement.scrollHeight)');
  await shot({ suffix: '', clip: { x: 0, y: 0, width, height } });
  if (!states || name === 'no-js' || name === 'reduced-motion') return;
  if (!await page.eval('!!window.visual?.figures?.length')) {
    if (name === 'desktop-light') console.error('visual: no kit figures detected. Captured page views only. Exercise custom interactions separately.');
    return;
  }
  await page.eval(`window.__vzReview = (${crops})(${theme === 'light'}); void 0`);
  for (;;) {
    const frame = await page.eval('window.__vzReview.next().value');
    if (!frame) break;
    await shot(frame);
  }
  if (issues.length) throw new Error(`${name}: ${issues.join(' / ')}`);
}

function pdfShots(pdf, dir) {
  const installed = '/opt/homebrew/bin/pdftoppm';
  const r = spawnSync(existsSync(installed) ? installed : 'pdftoppm', ['-png', '-r', '120', pdf, join(dir, 'pdf-p')], { encoding: 'utf8' });
  if (r.error || r.status !== 0) throw new Error(`pdftoppm failed for ${pdf}: ${r.error?.message ?? r.stderr.trim()}`);
  const pages = readdirSync(dir).filter((file) => /^pdf-p-\d+\.png$/.test(file));
  if (!pages.length) throw new Error(`pdftoppm produced no pages for ${pdf}`);
  for (const file of pages) renameSync(join(dir, file), join(dir, `pdf-p${Number(file.match(/\d+/)[0])}.png`));
}

export async function runLook({ pos, flags }) {
  const abs = resolve(pos[0]), url = pathToFileURL(abs).href;
  const source = statSync(abs);
  const pdf = join(dirname(abs), basename(abs, extname(abs)) + '.pdf');
  const sibling = statSync(pdf, { throwIfNoEntry: false });
  const current = sibling && sibling.mtimeMs >= source.mtimeMs;
  if (!current && flags.pdf) throw new Error(`${sibling ? 'stale' : 'missing'} PDF: ${pdf}. Rebuild with --pdf`);
  if (sibling && !current) console.error(`visual: skipped older PDF ${pdf}. Rebuild with --pdf to inspect it.`);

  const out = flags.out && resolve(flags.out);
  if (out) mkdirSync(out, { recursive: true });
  const dir = mkdtempSync(join(out ?? tmpdir(), 'visual-look-'));
  let finished = false;
  try {
    const browser = await launch();
    try {
      const views = [['desktop-light', 1280, 'light'], ['desktop-dark', 1280, 'dark'], ['phone', 390, 'light']];
      if (flags.states) views.push(['no-js', 1280, 'light'], ['reduced-motion', 1280, 'light']);
      for (const shot of views) {
        await capture(browser, url, dir, flags.states, ...shot);
      }
    } finally {
      await browser.close();
    }
    if (current) pdfShots(pdf, dir);
    const files = readdirSync(dir).sort((a, b) => a.localeCompare(b, 'en', { numeric: true }));
    if (out) for (const file of files) renameSync(join(dir, file), join(out, file));
    finished = true;
    for (const file of files) console.log(join(out ?? dir, file));
    return 0;
  } finally {
    if (out || !finished) rmSync(dir, { recursive: true, force: true });
  }
}
