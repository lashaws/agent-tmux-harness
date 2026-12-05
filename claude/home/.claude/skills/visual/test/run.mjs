// node test/run.mjs: broken fixtures fail on their rule, the gallery passes check, and a full
// `build --share` of the gallery yields HTML + PDF + GIF + MP4 that ffprobe agrees with.
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const CLI = join(ROOT, 'bin', 'visual.mjs');
const FIX = join(ROOT, 'test', 'fixtures');
let failed = 0;

function t(name, ok, detail = '') {
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${!ok && detail ? `\n     ${String(detail).trim().split('\n').join('\n     ')}` : ''}`);
  if (!ok) failed++;
}
const run = (...args) => spawnSync('node', [CLI, ...args], { encoding: 'utf8' });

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
  const FORMS = ['table', 'bar', 'stacked', 'line', 'dumbbell', 'diagram', 'stat', 'player', 'stepper', 'layers', 'lab', 'reveal'];
  const tmp = mkdtempSync(join(tmpdir(), 'visual-new-'));
  try {
    for (const f of [...FORMS, 'table,bar,diagram']) {
      const name = f.replace(/,/g, '-');
      const n = run('new', name, '--form', f, '--dir', tmp);
      const page = join(tmp, `${name}.html`);
      const c = n.status === 0 ? run('check', page) : n;
      t(`new --form ${f} passes check`, n.status === 0 && c.status === 0, n.stderr + c.stdout + c.stderr);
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
  if (existsSync(html)) t('built HTML has no http(s) URL', !/https?:\/\//.test(readFileSync(html, 'utf8')));
  if (existsSync(html)) {
    const l = run('look', html);
    const files = l.stdout.trim().split('\n').filter(Boolean);
    const names = files.map((f) => f.split('/').pop());
    const ok = l.status === 0 && ['desktop-light.png', 'desktop-dark.png', 'phone.png'].every((n) => names.includes(n)) &&
      names.some((n) => /^pdf-p\d+\.png$/.test(n)) && files.every((f) => existsSync(f) && statSync(f).size > 1000);
    t('look writes 3 PNGs + pdf-p*.png', ok, l.stdout + l.stderr);
    if (files[0]) rmSync(dirname(files[0]), { recursive: true, force: true });
  }
  if (existsSync(pdf)) t('PDF header', readFileSync(pdf).subarray(0, 4).toString() === '%PDF');
  if (existsSync(gif)) t('GIF under 5MB', statSync(gif).size < 5 * 1024 * 1024, `${statSync(gif).size} bytes`);
  if (existsSync(mp4)) {
    const duration = JSON.parse(readFileSync(join(ROOT, 'gallery.html'), 'utf8').match(/class="vz-scene">\s*([\s\S]*?)<\/script>/)[1]).duration;
    const p = spawnSync('ffprobe', ['-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,pix_fmt,r_frame_rate:format=duration', '-of', 'json', mp4], { encoding: 'utf8' });
    const j = JSON.parse(p.stdout || '{}');
    const s = j.streams?.[0] ?? {};
    t('MP4 is H.264 yuv420p at 24fps', s.codec_name === 'h264' && s.pix_fmt === 'yuv420p' && s.r_frame_rate === '24/1', p.stdout || p.stderr);
    t(`MP4 duration within 0.1s of ${duration}s`, Math.abs(Number(j.format?.duration) - duration) <= 0.1, p.stdout);
  }
} finally {
  rmSync(out, { recursive: true, force: true });
}

console.log(failed ? `\n${failed} failed` : '\nall passed');
process.exit(failed ? 1 : 0);
