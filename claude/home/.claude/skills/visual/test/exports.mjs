// node test/exports.mjs. Exercise the CLI against fresh and revised outputs.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const cli = fileURLToPath(new URL('../bin/visual.mjs', import.meta.url));
const scratch = mkdtempSync(join(tmpdir(), 'visual export-'));
function run(code, ...args) {
  const result = spawnSync(process.execPath, [cli, ...args], { encoding: 'utf8' });
  assert.equal(result.status, code, `visual ${args.join(' ')}\n${result.error ?? ''}${result.stdout}${result.stderr}`);
  return result;
}
function made(result, names) {
  assert.deepEqual(result.stdout.trim().split('\n').map((p) => basename(p)).sort(), names.sort());
}
function pageSize(pdf, width, height, context) {
  const boxes = [...pdf.toString('latin1').matchAll(/\/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]/g)];
  assert.ok(boxes.length > 0, `${context} PDF has no page dimensions`);
  for (const [, w, h] of boxes) {
    assert.deepEqual([Number(w), Number(h)], [width, height], `${context} PDF page size in points`);
  }
}
try {
  const source = join(scratch, 'case.html');
  run(0, 'new', 'case', '--dir', scratch, '--form', 'player,table');
  const original = readFileSync(source);
  const bad = (...args) => run(2, 'build', source, ...args).stderr;
  assert.match(bad('--out', scratch), /overwrite source/);
  assert.match(bad('--no-anim', '--gif'), /conflicts/);
  assert.match(bad('--width', 'wide'), /width/);
  assert.match(bad('--out'), /argument/i);
  assert.match(bad('--pfd'), /unknown option/i);
  assert.match(bad('--pdf', '--pdf'), /duplicate/);
  assert.deepEqual(readFileSync(source), original);
  console.log('PASS invalid flags and source collisions fail without modifying the input');

  const out = join(scratch, 'case.out');
  made(run(0, 'build', source), ['case.html']);
  assert.deepEqual(readdirSync(out), ['case.html']);
  assert.doesNotMatch(readFileSync(join(out, 'case.html'), 'utf8'), /<(?:link\b[^>]*stylesheet|script\b[^>]*\ssrc=)/i);
  console.log('PASS bare build produces only offline HTML');

  made(run(0, 'build', source, '--png', '--pdf'), ['case.html', 'case.pdf', 'case-fig1.png', 'case-fig2.png']);
  for (const image of ['case-fig1.png', 'case-fig2.png']) {
    const png = readFileSync(join(out, image));
    assert.equal(png.subarray(1, 4).toString(), 'PNG');
    assert.ok(png.readUInt32BE(16) >= 1200 && png.readUInt32BE(20) > 200, image);
  }
  const pdf = readFileSync(join(out, 'case.pdf'));
  assert.equal(pdf.subarray(0, 4).toString(), '%PDF');
  pageSize(pdf, 612, 792, 'default Letter');
  const revised = run(0, 'build', source);
  made(revised, ['case.html']);
  assert.match(revised.stderr, /unchanged.*case\.pdf/);
  assert.deepEqual(readFileSync(join(out, 'case.pdf')), pdf);
  console.log('PASS explicit PNG and PDF exports, revised HTML preserves older siblings and excludes them from results');

  const media = join(scratch, 'media');
  made(run(0, 'build', source, '--gif', '--out', media), ['case.html', 'case-fig1.gif', 'case-fig1.png']);
  const gif = readFileSync(join(media, 'case-fig1.gif'));
  assert.equal(gif.subarray(0, 3).toString(), 'GIF');
  assert.equal(gif.includes('NETSCAPE2.0'), false, 'GIF has a looping extension');
  const html = original.toString('utf8');
  const kitLink = html.match(/<link[^>]*\/visual\.css">/)?.[0];
  assert.ok(kitLink, 'generated source is missing its kit stylesheet');
  const projectPage = '<style>@page { size: 8in 10in; margin: 0.5in; }</style>';
  const variants = [
    ['before', projectPage + kitLink, '--mp4', ['case.html', 'case.pdf', 'case-fig1.mp4', 'case-fig1.png']],
    ['after', kitLink + projectPage, '--no-anim', ['case.html', 'case.pdf']],
  ];
  for (const [position, styles, flag, names] of variants) {
    writeFileSync(source, html.replace(kitLink, styles));
    made(run(0, 'build', source, '--share', flag, '--out', media), names);
    pageSize(readFileSync(join(media, 'case.pdf')), 576, 720, `project @page ${position} kit`);
  }
  writeFileSync(source, original);
  console.log('PASS GIF plays once with poster, legacy --share respects --mp4 and --no-anim');
  console.log('PASS default Letter PDF and project page size before or after the kit');

  // A key that changes only at the endpoint must survive frame scheduling and GIF quantization.
  const end = join(scratch, 'end.html'), kit = new URL('../kit/', import.meta.url).href;
  writeFileSync(end, `<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="${kit}visual.css">
    <main class="vz-page"><figure class="vz-figure" data-vz="player" data-form="player">
      <figcaption>The color changes only on the last frame</figcaption>
      <svg class="vz-stage" width="300" height="220" viewBox="0 0 300 220">
        <rect class="vz-fill-1" width="300" height="220"/><rect id="end-state" class="vz-fill-2" width="300" height="220"/>
      </svg><p class="vz-source">Illustrative change.</p>
      <script class="vz-scene" type="application/json">{"duration":0.25,"tracks":[{"sel":"#end-state","attr":"opacity","keys":[[0,0],[0.24999,0],[0.25,1]]}]}</script>
    </figure></main><script src="${kit}visual.js"></script>`);
  run(0, 'build', end, '--gif', '--mp4', '--width', '340', '--out', media);
  const pixels = (ext) => {
    const r = spawnSync('ffmpeg', ['-v', 'error', '-i', join(media, 'end-fig1.' + ext),
      '-vf', 'format=rgb24,crop=1:1:iw/2:ih/2', '-f', 'rawvideo', '-']);
    assert.equal(r.status, 0, r.error?.message ?? r.stderr.toString());
    return r.stdout;
  };
  const poster = pixels('png');
  for (const [ext, frames] of [['gif', 5], ['mp4', 6]]) {
    const values = pixels(ext);
    assert.equal(values.length, frames * 3);
    assert.ok(values.some((v, i) => i < 3 && Math.abs(v - poster[i]) > 40), ext + ' lacks the initial state');
    assert.ok(values.subarray(-3).every((v, i) => Math.abs(v - poster[i]) < 8), ext + ' lost the final state');
  }
  console.log('PASS decoded GIF and MP4 endpoints match the poster even for a last-frame-only change');

  run(0, 'new', 'static', '--dir', scratch, '--form', 'table');
  const prior = join(out, 'static.html');
  writeFileSync(prior, 'previous build');
  const failure = run(2, 'build', join(scratch, 'static.html'), '--mp4', '--out', out);
  assert.match(failure.stderr, /animated player/);
  assert.equal(readFileSync(prior, 'utf8'), 'previous build');
  assert.ok(readdirSync(out).every((p) => !p.startsWith('.visual-build-')));
  symlinkSync(source, join(scratch, 'case.out', 'collision.html'));
  writeFileSync(join(scratch, 'collision.html'), original);
  assert.match(run(2, 'build', join(scratch, 'collision.html'), '--out', out).stderr, /symlink/);
  assert.deepEqual(readFileSync(source), original);
  console.log('PASS no partial replacements or stale staging areas on export failure');
} finally {
  rmSync(scratch, { recursive: true, force: true });
}
