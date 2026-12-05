// visual look <page.html> [--out DIR]: full-page PNGs (desktop light/dark, phone) plus one PNG per PDF page.
import { existsSync, mkdirSync, mkdtempSync, readdirSync, renameSync, writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { basename, dirname, extname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { launch } from './cdp.mjs';

function findPdftoppm() {
  if (existsSync('/opt/homebrew/bin/pdftoppm')) return '/opt/homebrew/bin/pdftoppm';
  const r = spawnSync('which', ['pdftoppm'], { encoding: 'utf8' });
  return r.status === 0 ? r.stdout.trim() : null;
}

export async function runLook({ pos, flags }) {
  if (!pos[0]) throw new Error('usage: visual look <page.html> [--out DIR]');
  const abs = resolve(pos[0]);
  if (!existsSync(abs)) throw new Error(`no such file: ${pos[0]}`);
  const outDir = resolve(typeof flags.out === 'string' ? flags.out : mkdtempSync(join(tmpdir(), 'visual-look-')));
  mkdirSync(outDir, { recursive: true });
  const written = [];

  const browser = await launch();
  try {
    const shots = [['desktop-light', 1280, 'light'], ['desktop-dark', 1280, 'dark'], ['phone', 390, 'light']];
    for (const [name, width, theme] of shots) {
      const page = await browser.newPage();
      await page.send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: false });
      await page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: theme }] });
      await page.goto(pathToFileURL(abs).href);
      await page.eval('window.visual ? Promise.race([window.visual.ready, new Promise((r) => setTimeout(r, 3000))]) : null');
      await page.eval(`document.documentElement.setAttribute('data-theme', '${theme}')`);
      await new Promise((r) => setTimeout(r, 300));
      const height = await page.eval('Math.ceil(document.documentElement.scrollHeight)');
      await page.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
      const { data } = await page.send('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: 0, width, height, scale: 1 } });
      const file = join(outDir, `${name}.png`);
      writeFileSync(file, Buffer.from(data, 'base64'));
      written.push(file);
    }
  } finally {
    await browser.close();
  }

  const pdf = join(dirname(abs), `${basename(abs, extname(abs))}.pdf`);
  if (existsSync(pdf)) {
    const bin = findPdftoppm();
    if (!bin) console.log('pdftoppm not found (looked at /opt/homebrew/bin/pdftoppm and PATH); skipped PDF pages');
    else {
      const r = spawnSync(bin, ['-png', '-r', '60', pdf, join(outDir, 'pdf-p')], { encoding: 'utf8' });
      if (r.status !== 0) throw new Error(`pdftoppm failed: ${(r.stderr || '').trim()}`);
      const pages = readdirSync(outDir).filter((f) => /^pdf-p-?\d+\.png$/.test(f));
      const num = (f) => Number(f.match(/(\d+)\.png$/)[1]);
      for (const f of pages.sort((a, b) => num(a) - num(b))) {
        const dest = join(outDir, `pdf-p${num(f)}.png`);
        if (dest !== join(outDir, f)) renameSync(join(outDir, f), dest);
        written.push(dest);
      }
    }
  }
  written.forEach((p) => console.log(p));
  return 0;
}
