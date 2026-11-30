// visual build <page.html> --share [--gif] [--mp4] [--no-anim] [--width 800] [--out DIR]
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { tmpdir } from 'node:os';
import { basename, dirname, extname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { launch } from './cdp.mjs';
import { check, printFails } from './check.mjs';

const FPS = 24, GIF_FPS = 20, GIF_LIMIT = 5 * 1024 * 1024;
const MIME = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.svg': 'image/svg+xml', '.webp': 'image/webp' };

const local = (ref) => ref && !/^(data:|https?:|\/\/|#)/i.test(ref);
const toPath = (dir, ref) => resolve(dir, ref.replace(/^file:\/\//, '').split(/[?#]/)[0]);

// Inline kit CSS/JS and local images as data URIs so the HTML works alone.
export function inline(src, dir) {
  const attr = (tag, name) => (tag.match(new RegExp(`\\b${name}=["']([^"']+)["']`, 'i')) || [])[1];
  return src
    .replace(/<link\b[^>]*>/gi, (tag) => {
      const href = attr(tag, 'href');
      if (!/rel=["']?stylesheet/i.test(tag) || !local(href)) return tag;
      return `<style data-vz-kit>\n${readFileSync(toPath(dir, href), 'utf8')}</style>`;
    })
    .replace(/<script\b[^>]*\bsrc=["']([^"']+)["'][^>]*>\s*<\/script>/gi, (tag, ref) => {
      if (!local(ref)) return tag;
      const js = readFileSync(toPath(dir, ref), 'utf8').replace(/<\/script/gi, '<\\/script');
      return `<script${basename(ref) === 'visual.js' ? ' data-vz-kit' : ''}>\n${js}</script>`;
    })
    .replace(/(<img\b[^>]*\bsrc=|<image\b[^>]*\bhref=)(["'])([^"']+)\2/gi, (m, pre, q, ref) => {
      if (!local(ref)) return m;
      const p = toPath(dir, ref);
      const mime = MIME[extname(p).toLowerCase()];
      if (!mime) throw new Error(`unsupported image type: ${ref}`);
      return `${pre}${q}data:${mime};base64,${readFileSync(p).toString('base64')}${q}`;
    });
}

function findFfmpeg() {
  if (existsSync('/opt/homebrew/bin/ffmpeg')) return '/opt/homebrew/bin/ffmpeg';
  const r = spawnSync('which', ['ffmpeg'], { encoding: 'utf8' });
  return r.status === 0 ? r.stdout.trim() : null;
}

function ff(bin, args) {
  const r = spawnSync(bin, ['-y', '-loglevel', 'error', ...args], { encoding: 'utf8' });
  if (r.status !== 0) throw new Error(`ffmpeg failed: ${(r.stderr || '').trim().split('\n').pop()}`);
}

async function shoot(page, clip) {
  const { data } = await page.send('Page.captureScreenshot', { format: 'png', clip: { ...clip, scale: 1 } });
  return Buffer.from(data, 'base64');
}

export async function runBuild({ pos, flags }) {
  if (!pos[0]) throw new Error('usage: visual build <page.html> --share [--gif] [--mp4] [--no-anim] [--width 800] [--out DIR]');
  const abs = resolve(pos[0]);
  const name = basename(abs, extname(abs));
  const outDir = resolve(flags.out || join(dirname(abs), `${name}.out`));
  const width = Number(flags.width || 800);
  const wantGif = !!flags.gif || !flags.mp4, wantMp4 = !!flags.mp4 || !flags.gif;

  const pre = await check(abs, { share: false });
  if (pre.length) { printFails(pre); console.error('visual: build refused, fix the failures above'); return 1; }

  mkdirSync(outDir, { recursive: true });
  const outHtml = join(outDir, `${name}.html`);
  writeFileSync(outHtml, inline(readFileSync(abs, 'utf8'), dirname(abs)));

  const ffmpeg = flags['no-anim'] ? null : findFfmpeg();
  const made = [outHtml];
  const browser = await launch();
  let animated = [];
  try {
    const page = await browser.newPage();
    const light = [{ name: 'prefers-color-scheme', value: 'light' }];
    await page.send('Emulation.setEmulatedMedia', { features: light });
    await page.send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 2, mobile: false });
    await page.goto(pathToFileURL(outHtml).href);
    await page.eval('window.visual.ready');
    await page.eval(`document.documentElement.setAttribute('data-theme', 'light'); visual.figures.forEach((f) => f.pause());`);
    const figs = await page.eval('visual.figures.map((f, i) => ({ i, n: i + 1, animated: f.animated, duration: f.duration }))');
    animated = flags['no-anim'] ? [] : figs.filter((f) => f.animated);

    if (ffmpeg && animated.length) {
      const h = await page.eval('Math.ceil(document.documentElement.scrollHeight)');
      await page.send('Emulation.setDeviceMetricsOverride', { width, height: h, deviceScaleFactor: 2, mobile: false });
      for (const f of animated) {
        const r = await page.eval(`(() => { const b = document.querySelectorAll('figure.vz-figure')[${f.i}].querySelector('svg.vz-stage').getBoundingClientRect(); return { x: b.x + scrollX, y: b.y + scrollY, width: b.width, height: b.height }; })()`);
        const base = join(outDir, `${name}-fig${f.n}`);
        const tmp = mkdtempSync(join(tmpdir(), 'visual-frames-'));
        try {
          const total = Math.round(f.duration * FPS);
          for (let k = 0; k < total; k++) {
            await page.eval(`visual.figures[${f.i}].seek(${k / FPS})`);
            writeFileSync(join(tmp, `${String(k).padStart(5, '0')}.png`), await shoot(page, r));
          }
          await page.eval(`visual.figures[${f.i}].seek(${f.duration})`);
          writeFileSync(`${base}.png`, await shoot(page, r));
          made.push(`${base}.png`);
          const input = ['-framerate', String(FPS), '-i', join(tmp, '%05d.png')];
          if (wantGif) {
            ff(ffmpeg, [...input, '-vf',
              `fps=${GIF_FPS},scale=trunc(iw/4)*2:-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle`,
              '-loop', '0', `${base}.gif`]);
            made.push(`${base}.gif`);
            const size = statSync(`${base}.gif`).size;
            if (size > GIF_LIMIT) console.error(`warning: ${basename(base)}.gif is ${(size / 1048576).toFixed(1)} MB (over 5 MB); shorten the scene or use --mp4`);
          }
          if (wantMp4) {
            ff(ffmpeg, [...input, '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p', '-c:v', 'libx264', '-crf', '18',
              '-pix_fmt', 'yuv420p', '-r', String(FPS), '-an', '-movflags', '+faststart', `${base}.mp4`]);
            made.push(`${base}.mp4`);
          }
        } finally { rmSync(tmp, { recursive: true, force: true }); }
      }
    }

    await page.send('Emulation.clearDeviceMetricsOverride');
    await page.send('Emulation.setEmulatedMedia', { media: 'print', features: light });
    await page.eval('visual.expandForPrint()');
    const { data } = await page.send('Page.printToPDF', { printBackground: true, preferCSSPageSize: true });
    const pdf = join(outDir, `${name}.pdf`);
    writeFileSync(pdf, Buffer.from(data, 'base64'));
    made.push(pdf);
  } finally {
    await browser.close();
  }

  if (!ffmpeg && !flags['no-anim'] && animated.length) {
    console.error(`visual: ffmpeg not found (looked at /opt/homebrew/bin/ffmpeg and PATH); wrote HTML and PDF only in ${outDir}`);
    return 2;
  }
  const post = await check(outHtml, { share: true });
  if (post.length) { printFails(post); console.error('visual: built HTML failed the --share check'); return 1; }
  made.forEach((p) => console.log(p));
  return 0;
}
