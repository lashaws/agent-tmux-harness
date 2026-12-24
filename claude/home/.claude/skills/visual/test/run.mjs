// node test/run.mjs. Run the regressions, scaffold checks and a complete legacy bundle.
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { launch } from '../bin/lib/cdp.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const CLI = join(ROOT, 'bin', 'visual.mjs');
const FIX = join(ROOT, 'test', 'fixtures');
function t(name, ok, detail = '') {
  if (!ok) throw new Error(`FAIL ${name}\n${String(detail).trim()}`);
  console.log('PASS', name);
}
function invoke(bin, args, options = {}) {
  const result = spawnSync(bin, args, { encoding: 'utf8', ...options });
  if (result.error) throw result.error;
  if (result.signal) throw new Error(`${bin} ${args.join(' ')} terminated by ${result.signal}`);
  return result;
}
const run = (...args) => invoke(process.execPath, [CLI, ...args]);

{
  const tmp = mkdtempSync(join(tmpdir(), 'visual launcher-'));
  try {
    const link = join(tmp, 'visual');
    symlinkSync(join(ROOT, 'bin', 'visual'), link);
    const good = invoke(link, ['new', 'linked page', '--form', 'bar', '--dir', tmp]);
    t('symlinked launcher forwards paths and names with spaces',
      good.status === 0 && existsSync(join(tmp, 'linked page.html')), good.stdout + good.stderr);
    const bad = invoke(link, ['new', 'bad', '--form', 'pie', '--dir', tmp]);
    t('symlinked launcher preserves CLI errors', bad.status === 2 && bad.stderr.includes('unknown form pie'), bad.stderr);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}

async function testIds(path) {
  const browser = await launch();
  try {
    const page = await browser.newPage();
    await page.goto(pathToFileURL(path).href);
    await page.eval('visual.ready');
    const issues = await page.eval(`(() => {
      const broken = [];
      for (const node of document.querySelectorAll('[id]')) {
        if (document.getElementById(node.id) !== node) broken.push('duplicate #' + node.id);
      }
      for (const fig of visual.figures) {
        const refs = [...fig.node.querySelectorAll('[data-source]')].map(n => n.dataset.source);
        for (const target of fig.node.querySelectorAll('[data-target]')) refs.push(target.dataset.target.slice(1));
        for (const edge of fig.node.querySelectorAll('[marker-end]')) {
          const id = edge.getAttribute('marker-end').match(/^url\\(#(.+)\\)$/);
          if (id) refs.push(id[1]);
        }
        for (const id of refs) if (!fig.node.contains(document.getElementById(id))) broken.push(fig.id + ' references #' + id);
      }
      return broken;
    })()`);
    t('repeated player, diagram and reveal IDs are unique and references stay local', !issues.length, issues.join('\n'));
  } finally {
    await browser.close();
  }
}

// One broken fixture per check rule.
const rules = [
  ['console-error'], ['overflow-390'], ['svg-text-390'], ['control-name'], ['figure-caption'], ['illustrative-badge'],
  ['empty-stage'], ['reduced-motion'], ['raw-color'], ['stage-width'], ['form'], ['print-fit'], ['svg-table'], ['share-network', true], ['share-url', true],
];
for (const [rule, share] of rules) {
  const r = run('check', join(FIX, `${rule}.html`), ...(share ? ['--share'] : []));
  t(`fixture ${rule} fails [${rule}]`, r.status === 1 && r.stdout.includes(`FAIL [${rule}]`), r.stdout + r.stderr);
}
{
  const FORMS = ['table', 'timeline', 'bar', 'stacked', 'line', 'dumbbell', 'diagram', 'stat', 'player', 'stepper', 'layers', 'lab', 'reveal'];
  const repeated = 'player,diagram,reveal,player,diagram,reveal';
  const tmp = mkdtempSync(join(tmpdir(), 'visual-new-'));
  try {
    for (const f of [...FORMS, 'table,bar,diagram', repeated]) {
      const name = f.replace(/,/g, '-');
      const n = run('new', name, '--form', f, '--dir', tmp);
      const page = join(tmp, `${name}.html`);
      const c = n.status === 0 ? run('check', page) : n;
      t(`new --form ${f} passes check`, n.status === 0 && c.status === 0, n.stderr + c.stdout + c.stderr);
      if (f === repeated) await testIds(page);
    }
    const bad = run('new', 'x', '--form', 'pie', '--dir', tmp);
    t('new --form pie lists forms', bad.status === 2 && FORMS.every((f) => bad.stderr.includes(f)), bad.stderr);
    const alias = run('new', 'alias', '--pattern', 'lab', '--dir', tmp);
    t('new --pattern lab still works', alias.status === 0, alias.stderr);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}
{
  const r = run('check', join(FIX, 'ok.html'));
  t('fixture ok passes check', r.status === 0, r.stdout + r.stderr);
}
{
  const r = run('check', join(ROOT, 'gallery.html'));
  t('gallery.html passes check', r.status === 0, r.stdout + r.stderr);
}
{
  const r = run('check', join(FIX, 'missing.html'));
  t('missing file exits 2', r.status === 2, r.stdout + r.stderr);
}

// Full build of the gallery.
const out = mkdtempSync(join(tmpdir(), 'visual-test-'));
try {
  const b = run('build', join(ROOT, 'gallery.html'), '--share', '--out', out);
  t('build --share exits 0', b.status === 0, b.stdout + b.stderr);
  const html = join(out, 'gallery.html'), pdf = join(out, 'gallery.pdf');
  const gif = join(out, 'gallery-fig1.gif'), mp4 = join(out, 'gallery-fig1.mp4');
  for (const f of [html, pdf, gif, mp4, join(out, 'gallery-fig1.png')]) t(`wrote ${f.replace(out + '/', '')}`, existsSync(f));
  t('built HTML has no http(s) URL', !/https?:\/\//.test(readFileSync(html, 'utf8')));
  const shots = join(out, 'look');
  const l = run('look', html, '--pdf', '--out', shots);
  t('look --pdf exits 0', l.status === 0, l.stdout + l.stderr);
  const files = l.stdout.trim().split('\n').filter(Boolean);
  const names = files.map(f => basename(f));
  const ok = ['desktop-light.png', 'desktop-dark.png', 'phone.png'].every(n => names.includes(n)) &&
    names.some(n => /^pdf-p\d+\.png$/.test(n)) &&
    files.every(f => dirname(resolve(f)) === shots && existsSync(f) && statSync(f).size > 1000);
  t('look writes 3 PNGs + pdf-p*.png in the requested directory', ok, l.stdout + l.stderr);
  t('PDF header', readFileSync(pdf).subarray(0, 4).toString() === '%PDF');
  t('GIF under 5MB', statSync(gif).size < 5 * 1024 * 1024, `${statSync(gif).size} bytes`);
  const duration = JSON.parse(readFileSync(join(ROOT, 'gallery.html'), 'utf8').match(/class="vz-scene">\s*([\s\S]*?)<\/script>/)[1]).duration;
  const p = invoke('ffprobe', ['-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,pix_fmt,r_frame_rate:format=duration', '-of', 'json', mp4]);
  t('ffprobe reads the MP4', p.status === 0, p.stderr);
  const j = JSON.parse(p.stdout);
  const s = j.streams[0];
  t('MP4 is H.264 yuv420p at 24fps', s.codec_name === 'h264' && s.pix_fmt === 'yuv420p' && s.r_frame_rate === '24/1', p.stdout);
  t(`MP4 duration within 0.1s of ${duration}s`, Math.abs(Number(j.format.duration) - duration) <= 0.1, p.stdout);
} finally {
  rmSync(out, { recursive: true, force: true });
}

for (const suite of ['excluded', 'geometry', 'motion', 'typography', 'exports', 'look']) {
  const file = join(ROOT, 'test', suite + '.mjs');
  const child = invoke(process.execPath, [file], { stdio: 'inherit' });
  if (child.status !== 0) throw new Error(`FAIL ${file} exited ${child.status}`);
}
console.log('\nall passed');
