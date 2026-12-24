// node test/excluded.mjs. The CLI refuses folders listed in ~/.claude/local/visual-excluded.json.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const cli = fileURLToPath(new URL('../bin/visual.mjs', import.meta.url));
const home = mkdtempSync(join(tmpdir(), 'visual-home-'));
try {
  for (const d of ['.claude/local', 'work/app', 'work-notes', 'dev/work']) mkdirSync(join(home, d), { recursive: true });
  symlinkSync(join(home, 'work'), join(home, 'link'));
  const list = join(home, '.claude/local/visual-excluded.json');
  let n = 0;
  const make = (cwd, dir, prefix = '') => {
    const name = `${prefix}p${n++}`;
    const r = spawnSync(process.execPath, [cli, 'new', name, '--form', 'bar', '--dir', dir], { cwd: join(home, cwd), encoding: 'utf8', env: { ...process.env, HOME: home } });
    return { ...r, wrote: existsSync(resolve(home, cwd, dir, name + '.html')) };
  };
  const ok = (...a) => { const r = make(...a); assert.equal(r.status, 0, r.stderr); assert.ok(r.wrote); };
  const refused = (...a) => { const r = make(...a); assert.equal(r.status, 2, a.join(' ')); assert.match(r.stderr, /Use the other one/); assert.ok(!r.wrote); };
  ok('work/app', '.');
  writeFileSync(list, JSON.stringify([{ dir: '~/work', use: 'Use the other one.' }]));
  refused('work', '.'); refused('work/app', '.'); refused('dev', '../work/app'); refused('dev', '../link/app');
  refused('work/app', '../../dev'); refused('dev', '../work/not-yet');
  refused('dev', '.', '../work/'); refused('dev', '.', join(home, 'work/app/'));
  ok('dev', '.'); ok('dev/work', '.'); ok('work-notes', '.'); ok('.', 'dev');
  writeFileSync(list, '{broken');
  const bad = make('dev', '.');
  assert.equal(bad.status, 2); assert.ok(!bad.wrote);
  console.log('PASS excluded folders are refused however they are reached, lookalikes pass, a broken list stops the run');
} finally {
  rmSync(home, { recursive: true, force: true });
}
