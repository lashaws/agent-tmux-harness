// visual build PAGE writes verified offline HTML, plus the requested exports.
import { copyFileSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { basename, dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { launch } from './cdp.mjs';
import { check, printFails } from './check.mjs';

const FPS = 24, GIF_FPS = 20, GIF_LIMIT = 5 * 1024 * 1024;
const MIME = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.svg': 'image/svg+xml', '.webp': 'image/webp' };
const local = (ref) => ref && !/^(data:|https?:|\/\/|#)/i.test(ref);
const toPath = (dir, ref) => fileURLToPath(new URL(ref, pathToFileURL(join(dir, 'index.html'))));

// Inline kit CSS/JS and local images so the HTML can move independently of every other file.
export function inline(src, dir) {
  const attr = (tag, name) => tag.match(new RegExp(`\\s${name}\\s*=\\s*["']([^"']+)["']`, 'i'))?.[1];
  return src
    .replace(/<link\b[^>]*>/gi, (tag) => {
      const href = attr(tag, 'href');
      if (!/rel\s*=\s*["']?stylesheet/i.test(tag) || !local(href)) return tag;
      return `<style data-vz-kit>\n${readFileSync(toPath(dir, href), 'utf8')}</style>`;
    })
    .replace(/<script\b[^>]*\ssrc\s*=\s*["']([^"']+)["'][^>]*>\s*<\/script>/gi, (tag, ref) => {
      if (!local(ref)) return tag;
      const path = toPath(dir, ref);
      const js = readFileSync(path, 'utf8').replace(/<\/script/gi, '<\\/script');
      return `<script${basename(path) === 'visual.js' ? ' data-vz-kit' : ''}>\n${js}</script>`;
    })
    .replace(/(<img\b[^>]*\ssrc\s*=\s*|<image\b[^>]*\b(?:xlink:)?href\s*=\s*)(["'])([^"']+)\2/gi, (m, pre, q, ref) => {
      if (!local(ref)) return m;
      const p = toPath(dir, ref);
      const mime = MIME[extname(p).toLowerCase()];
      if (!mime) throw new Error(`unsupported image type: ${ref}`);
      return `${pre}${q}data:${mime};base64,${readFileSync(p).toString('base64')}${q}`;
    });
}

function mediaTool(name, args) {
  const installed = `/opt/homebrew/bin/${name}`;
  const r = spawnSync(existsSync(installed) ? installed : name, args, { encoding: 'utf8' });
  if (r.error) throw new Error(`${name} required for animation exports: ${r.error.message}`);
  if (r.status !== 0) throw new Error(`${name} failed (${r.status ?? r.signal}): ${r.stderr.trim()}`);
  return r.stdout;
}

function encode(sequence, file, duration, fps) {
  const gif = file.endsWith('.gif');
  const filter = gif
    ? 'scale=trunc(iw/4)*2:-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=full[p];[b][p]paletteuse=dither=bayer:bayer_scale=5'
    : 'scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p';
  const codec = gif ? ['-loop', '-1'] : ['-c:v', 'libx264', '-crf', '18', '-r', String(FPS), '-an', '-movflags', '+faststart'];
  mediaTool('ffmpeg', ['-nostdin', '-loglevel', 'error', '-framerate', String(fps), '-i', sequence, '-vf', filter, ...codec, file]);
  const info = JSON.parse(mediaTool('ffprobe', ['-v', 'error', '-select_streams', 'v:0', '-show_entries',
    'stream=codec_name,pix_fmt,r_frame_rate:format=duration', '-of', 'json', file]));
  const video = info.streams?.[0], seconds = Number(info.format?.duration);
  const [n, d] = String(video?.r_frame_rate).split('/').map(Number);
  if (!Number.isFinite(seconds) || Math.abs(seconds - duration) > 1 / GIF_FPS ||
      n / d !== fps || (gif ? video.codec_name !== 'gif' : video.codec_name !== 'h264' || video.pix_fmt !== 'yuv420p')) {
    throw new Error(`unexpected media for ${basename(file)}, expected ${duration}s: ${JSON.stringify(info)}`);
  }
  if (gif && statSync(file).size > GIF_LIMIT) console.error(`warning: ${basename(file)} is over 5 MB, shorten the scene or use --mp4`);
}

async function load(browser, html, width) {
  const page = await browser.newPage();
  await page.send('Network.enable');
  await page.send('Network.setBlockedURLs', { urls: ['http://*', 'https://*', 'ws://*', 'wss://*'] });
  await page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await page.send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 2, mobile: false });
  await page.goto(pathToFileURL(html).href);
  await page.eval(`(async () => {
    if (!window.visual) throw new Error('exports require kit/visual.js');
    await visual.ready;
    document.documentElement.setAttribute('data-theme', 'light');
    await document.fonts.ready;
    visual.figures.forEach((f) => f.pause());
  })()`);
  return page;
}

// Capture the whole figure. An SVG alone loses its finding, units, source and illustrative disclosure.
function prepareImages() {
  for (const f of visual.figures) {
    if (f.pattern === 'reveal') f.print();
    if (f.pattern === 'player' || f.pattern === 'stepper') f.seek(f.duration, true);
  }
  document.querySelectorAll('.vz-bar,.vz-theme,.vz-chip,.vz-lab-row input').forEach((e) => e.remove());
  document.querySelectorAll('.vz-step-btn,.vz-lvl-btn').forEach((b) => b.replaceWith(...b.childNodes));
  return visual.figures.map((f, i) => {
    const r = f.node.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0 || f.node.scrollWidth > f.node.clientWidth + 1) {
      throw new Error(`Figure ${i + 1} does not fit the image at ${innerWidth}px`);
    }
    const x = Math.floor(r.left + scrollX), y = Math.floor(r.top + scrollY);
    const clip = { x, y, width: Math.ceil(r.right + scrollX) - x, height: Math.ceil(r.bottom + scrollY) - y, scale: 1 };
    return { i, clip, animated: f.animated, duration: f.duration };
  });
}

async function shoot(page, file, clip) {
  const { data } = await page.send('Page.captureScreenshot', { format: 'png', clip, captureBeyondViewport: true });
  writeFileSync(file, Buffer.from(data, 'base64'));
}

async function render(browser, html, opts) {
  const base = join(dirname(html), basename(html, '.html'));
  if (opts.pdf) {
    const page = await load(browser, html, 701);
    await page.send('Emulation.setEmulatedMedia', { media: 'print' });
    await page.eval('visual.expandForPrint()');
    const { data } = await page.send('Page.printToPDF', {
      printBackground: true,
      preferCSSPageSize: true,
      paperWidth: 8.5,
      paperHeight: 11,
      marginTop: 0.6,
      marginRight: 0.6,
      marginBottom: 0.6,
      marginLeft: 0.6,
    });
    writeFileSync(`${base}.pdf`, Buffer.from(data, 'base64'));
  }
  if (!opts.png && !opts.gif && !opts.mp4) return;
  const page = await load(browser, html, opts.width);
  const figures = await page.eval(`(${prepareImages})()`);
  if (opts.explicitAnimation && !figures.some((f) => f.animated)) throw new Error('requested animation needs at least one animated player figure');
  if (opts.png && !figures.length) throw new Error('--png needs at least one figure');
  for (const { i, clip, animated, duration } of figures) {
    const prefix = `${base}-fig${i + 1}`;
    const animate = animated && (opts.gif || opts.mp4);
    if (opts.png || animate) await shoot(page, `${prefix}.png`, clip);
    if (!animate) continue;
    const dir = mkdtempSync(join(dirname(html), 'frames-'));
    try {
      // Each encoder receives both endpoints at its native rate. Reuse the exact poster
      // for the final key and any common frames instead of resampling a 24 fps stream.
      const samples = new Map([[duration, `${prefix}.png`]]);
      for (const [format, fps] of [['gif', GIF_FPS], ['mp4', FPS]]) {
        if (!opts[format]) continue;
        const total = Math.round(duration * fps);
        if (!Number.isSafeInteger(total) || total < 2) throw new Error(`Figure ${i + 1} needs at least two frames at ${fps} fps`);
        for (let k = 0; k < total; k++) {
          const t = duration * (k / (total - 1));
          const file = join(dir, `${format}-${String(k).padStart(5, '0')}.png`);
          if (samples.has(t)) copyFileSync(samples.get(t), file);
          else {
            await page.eval(`visual.figures[${i}].seek(${t})`);
            await shoot(page, file, clip);
            samples.set(t, file);
          }
        }
        encode(join(dir, `${format}-%05d.png`), `${prefix}.${format}`, duration, fps);
      }
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
}

function checkTarget(file, source) {
  const previous = lstatSync(file, { throwIfNoEntry: false });
  if (!previous) return;
  if (!previous.isFile()) throw new Error(`refusing to replace non-file or symlink: ${file}`);
  if (source.dev === previous.dev && source.ino === previous.ino) throw new Error(`refusing to overwrite source: ${file}. Use a separate --out directory`);
}

export async function runBuild({ pos, flags }) {
  const abs = resolve(pos[0]);
  if (!/\.html?$/i.test(abs) || !statSync(abs).isFile()) throw new Error(`expected an HTML file: ${abs}`);
  const name = basename(abs, extname(abs));
  const outDir = resolve(flags.out ?? join(dirname(abs), `${name}.out`));
  const width = Number(flags.width ?? 800);
  if (!Number.isSafeInteger(width) || width <= 0 || width > 8192) throw new Error('--width must be a positive integer up to 8192 CSS pixels for 2x capture');
  const explicitAnimation = flags.gif || flags.mp4;
  if (explicitAnimation && flags['no-anim']) throw new Error('--no-anim conflicts with --gif or --mp4');
  const bundle = flags.share && !flags['no-anim'] && !explicitAnimation;
  const opts = { width, explicitAnimation, pdf: flags.pdf || flags.share, png: flags.png, gif: flags.gif || bundle, mp4: flags.mp4 || bundle };
  const source = statSync(abs);
  checkTarget(join(outDir, `${name}.html`), source);

  const pre = await check(abs, { print: !!opts.pdf });
  if (pre.length) { printFails(pre); console.error('visual: build refused, fix the failures above'); return 1; }
  const content = inline(readFileSync(abs, 'utf8'), dirname(abs));
  mkdirSync(outDir, { recursive: true });
  const stage = mkdtempSync(join(outDir, '.visual-build-'));
  try {
    const html = join(stage, `${name}.html`);
    writeFileSync(html, content);
    const post = await check(html, { share: true, print: !!opts.pdf });
    if (post.length) { printFails(post); console.error('visual: built HTML failed the offline check'); return 1; }
    if (opts.pdf || opts.png || opts.gif || opts.mp4) {
      const browser = await launch();
      try { await render(browser, html, opts); } finally { await browser.close(); }
    }
    // Never publish a half-rendered build or remove older, unrequested files on revision.
    const made = readdirSync(stage);
    for (const file of made) checkTarget(join(outDir, file), source);
    for (const file of made) renameSync(join(stage, file), join(outDir, file));
    for (const file of readdirSync(outDir)) {
      if (!made.includes(file) && file.startsWith(name) && /^(?:\.pdf|-fig\d+\.(?:png|gif|mp4))$/.test(file.slice(name.length))) {
        console.error(`warning: left previous export unchanged, not part of this build: ${join(outDir, file)}`);
      }
    }
    made.forEach((file) => console.log(join(outDir, file)));
    return 0;
  } finally {
    rmSync(stage, { recursive: true, force: true });
  }
}
