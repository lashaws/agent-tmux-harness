// node test/typography.mjs. Exercise kit typography and project styles in Chrome.
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { inline } from '../bin/lib/build.mjs';
import { launch } from '../bin/lib/cdp.mjs';

const kit = new URL('../kit/visual.css', import.meta.url).href;
const fixture = `<!doctype html><meta charset="utf-8"><title>Typography</title>
  <style id="before"></style><link rel="stylesheet" href="${kit}"><style id="after"></style>
  <main class="vz-page">
    <h1>Weekly totals</h1><h2>Summary</h2><h3>By day</h3><p class="vz-lede"><em>Two days</em> are shown.</p>
    <figure class="vz-figure" data-form="bar">
      <figcaption>Monday had the highest total</figcaption>
      <svg class="vz-stage" width="240" height="90" viewBox="0 0 240 90">
        <rect class="vz-fill-1" y="8" width="100" height="10"/>
        <rect class="vz-fill-muted" y="42" width="48" height="10"/>
        <text class="vz-t" x="110" y="18">Monday</text>
        <text class="vz-t-muted" x="58" y="52">Tuesday</text>
        <text class="vz-t vz-mono" y="78">012</text>
      </svg>
      <div class="vz-guide"><button class="vz-btn">Play</button><button class="vz-btn vz-next">Next</button>
        <select class="vz-select" aria-label="Speed"><option>1×</option></select></div>
      <ol class="vz-steps"><li>Read the totals</li></ol>
      <p class="vz-formula">a + b</p>
    </figure>
  </main>`;

const headings = ['h1', 'h2', 'h3', 'figcaption'];
const text = ['body', '.vz-lede', '.vz-btn', '.vz-next', '.vz-select', '.vz-t', '.vz-t-muted'];
const code = ['.vz-mono', '.vz-steps li::before', '.vz-formula'];
const selectors = [...headings, ...text, ...code];

function computedTypography(selectors) {
  return Object.fromEntries(selectors.map((selector) => {
    const [target, pseudo] = selector.split('::');
    const { fontFamily, fontWeight } = getComputedStyle(document.querySelector(target), pseudo && '::' + pseudo);
    return [selector, { family: fontFamily, weight: Number(fontWeight) }];
  }));
}

const read = (page) => page.eval(`(${computedTypography})(${JSON.stringify(selectors)})`);
function families(styles, group, expected, context) {
  for (const selector of group) assert.equal(styles[selector].family, expected, `${context} ${selector}`);
}

const scratch = mkdtempSync(join(tmpdir(), 'visual typography-'));
try {
  const source = join(scratch, 'source.html');
  const offline = join(scratch, 'offline.html');
  writeFileSync(source, fixture);
  writeFileSync(offline, inline(fixture, scratch));
  const browser = await launch();
  try {
    const page = await browser.newPage();
    await page.send('Network.enable');
    await page.send('Network.setBlockedURLs', { urls: ['http://*', 'https://*', 'ws://*', 'wss://*'] });
    await page.goto(pathToFileURL(source).href);
    const setProject = (position, rules) => page.eval(`(() => {
      document.getElementById('before').textContent = '';
      document.getElementById('after').textContent = '';
      document.getElementById(${JSON.stringify(position)}).textContent = ${JSON.stringify(rules)};
    })()`);
    const cases = [
      { rules: '--font: cursive', body: 'cursive', heading: 'cursive' },
      { rules: '--font-heading: fantasy', heading: 'fantasy' },
      { rules: '--serif: serif', heading: 'serif' },
      { rules: '--font: cursive; --font-heading: fantasy; --serif: serif; --mono: Courier, monospace',
        body: 'cursive', heading: 'fantasy', mono: 'Courier, monospace' },
    ];
    const screen = await read(page);
    for (const { media, scheme } of [
      { media: 'screen', scheme: 'light' },
      { media: 'screen', scheme: 'dark' },
      { media: 'print', scheme: 'light' },
    ]) {
      await page.send('Emulation.setEmulatedMedia', {
        media, features: [{ name: 'prefers-color-scheme', value: scheme }],
      });
      await setProject('before', '');
      const defaults = await read(page);
      const native = defaults.body.family;
      assert.match(native, /\b(system-ui|-apple-system|BlinkMacSystemFont)\b/, media);
      families(defaults, [...headings, ...text], native, media);
      for (const selector of ['h1', 'figcaption']) {
        assert.ok(defaults[selector].weight >= 600 && defaults[selector].weight > defaults.body.weight,
          `${media} ${selector} should be semibold or bold and heavier than body text`);
      }
      for (const selector of code) assert.match(defaults[selector].family, /\bmonospace$/, `${media} ${selector}`);

      for (const position of ['before', 'after']) {
        const context = `${media} ${scheme}, ${position} kit`;
        for (const { rules, body = native, heading, mono } of cases) {
          await setProject(position, `:root { ${rules} }`);
          const styles = await read(page);
          const tokenContext = `${context}, ${rules}`;
          families(styles, text, body, tokenContext);
          families(styles, headings, heading, tokenContext);
          for (const selector of code) {
            const expected = mono ?? defaults[selector].family;
            assert.equal(styles[selector].family, expected, `${tokenContext} ${selector}`);
          }
        }

        await setProject(position, `
          :root { --paper: #fff0bd; --accent: #954080; font-family: cursive; }
          h1, h2, h3, figcaption { font-family: fantasy; font-weight: 500; }
          .vz-page { max-width: 640px; }
        `);
        const styles = await read(page);
        families(styles, text, 'cursive', context);
        families(styles, headings, 'fantasy', context);
        for (const selector of headings) assert.equal(styles[selector].weight, 500, `${context} ${selector}`);
        const project = await page.eval(`({
          paper: getComputedStyle(document.querySelector('.vz-btn')).backgroundColor,
          accent: getComputedStyle(document.querySelector('em')).color,
          pageWidth: getComputedStyle(document.querySelector('.vz-page')).maxWidth,
        })`);
        assert.deepEqual(project, {
          paper: 'rgb(255, 240, 189)', accent: 'rgb(149, 64, 128)', pageWidth: '640px',
        }, `${context} project colors and layout`);
      }
    }
    console.log('PASS native sans typography, heading weights and deliberate monospace on screen and in print');
    console.log('PASS font tokens override before or after the kit on screen and in print');
    console.log('PASS project type, colors and layout override before or after the kit in light, dark and print');

    await page.send('Emulation.setEmulatedMedia', { media: 'screen', features: [] });
    await page.goto(pathToFileURL(offline).href);
    assert.equal(await page.eval('document.querySelectorAll("link[rel=stylesheet]").length'), 0);
    assert.deepEqual(await read(page), screen);
    console.log('PASS offline HTML uses the same rendered typography');
  } finally {
    await browser.close();
  }
} finally {
  rmSync(scratch, { recursive: true, force: true });
}
