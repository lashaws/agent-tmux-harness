// node test/look.mjs. Inspect actual captured state differences and failure exits.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, readdirSync, rmSync, utimesSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const cli = fileURLToPath(new URL('../bin/visual.mjs', import.meta.url));
const scratch = mkdtempSync(join(tmpdir(), 'visual-look-test-'));
function run(code, ...args) {
  const r = spawnSync(process.execPath, [cli, ...args], { encoding: 'utf8' });
  assert.equal(r.status, code, `visual ${args.join(' ')}\n${r.error ?? ''}${r.stdout}${r.stderr}`);
  return r;
}

try {
  const source = join(scratch, 'demo.html'), out = join(scratch, 'review');
  run(0, 'new', 'demo', '--form', 'player,stepper,layers,lab,reveal', '--dir', scratch);
  const shots = run(0, 'look', source, '--states', '--out', out).stdout.trim().split('\n');
  const files = shots.map((file) => basename(file));
  assert.deepEqual(files.toSorted(), readdirSync(out).sort());
  const data = (pattern) => {
    const file = files.find((s) => pattern.test(s));
    assert.ok(file, `missing ${pattern}`);
    const png = readFileSync(join(out, file));
    assert.equal(png.subarray(1, 4).toString(), 'PNG');
    return png;
  };
  assert.equal(data(/^desktop-light\.png$/).readUInt32BE(16), 1280);
  assert.equal(data(/^phone\.png$/).readUInt32BE(16), 390);
  assert.notDeepEqual(data(/^no-js\.png$/), data(/^desktop-light\.png$/));
  assert.notDeepEqual(data(/^reduced-motion\.png$/), data(/^desktop-light\.png$/));
  assert.notDeepEqual(data(/^desktop-dark-fig1\.png$/), data(/^desktop-light-fig1\.png$/));
  assert.ok(data(/^phone-fig1\.png$/).readUInt32BE(16) <= 390);
  assert.notDeepEqual(data(/^phone-fig1-.*start\.png/), data(/^phone-fig1-.*mid\.png/));
  assert.notDeepEqual(data(/^desktop-light-fig2-.*start\.png/), data(/^desktop-light-fig2-.*end\.png/));
  assert.notDeepEqual(data(/^phone-fig3-layer1-off/), data(/^phone-fig3\.png/));
  assert.notDeepEqual(data(/^phone-fig4-min/), data(/^phone-fig4-max/));
  assert.notDeepEqual(data(/^phone-fig5-expanded/), data(/^phone-fig5\.png/));
  data(/^desktop-light-fig5-source1/);
  console.log('PASS full views and 1x figure, step, layer, slider, detail and source captures');

  const broken = join(scratch, 'broken.html');
  const html = readFileSync(source, 'utf8').replace('</body>', `<script>visual.ready.then(() => {
    document.querySelector('.vz-next').onclick = null;
  });</script></body>`);
  writeFileSync(broken, html);
  assert.match(run(2, 'look', broken, '--states', '--out', out).stderr, /next did not select/);
  assert.deepEqual(files.toSorted(), readdirSync(out).sort());
  console.log('PASS a broken Next control refuses the state run without leaving new partial captures');

  const page = join(scratch, 'plain.html'), pdf = join(scratch, 'plain.pdf');
  writeFileSync(page, '<!doctype html><h1>Offline figure</h1>');
  assert.match(run(2, 'look', page, '--pdf').stderr, /missing PDF/);
  writeFileSync(pdf, 'old');
  utimesSync(pdf, 1, 1);
  assert.match(run(2, 'look', page, '--pdf').stderr, /stale PDF/);
  const plain = run(0, 'look', page, '--states', '--out', out);
  assert.match(plain.stderr, /no kit figures detected/);
  assert.match(plain.stderr, /skipped older PDF/);
  assert.deepEqual(plain.stdout.trim().split('\n').map((p) => basename(p)).sort(),
    ['desktop-dark.png', 'desktop-light.png', 'no-js.png', 'phone.png', 'reduced-motion.png']);
  console.log('PASS stale and missing PDFs, generic HTML, and fresh-only output lists');
} finally {
  rmSync(scratch, { recursive: true, force: true });
}
