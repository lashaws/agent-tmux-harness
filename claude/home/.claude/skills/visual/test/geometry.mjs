// Exercise the checker on rendered pages, including shapes that only collide mid-flight.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const cli = fileURLToPath(new URL('../bin/visual.mjs', import.meta.url));
const kit = new URL('../kit/', import.meta.url);
const tmp = mkdtempSync(join(tmpdir(), 'visual-geometry-'));

function check(name, content, rules, ...flags) {
  const file = join(tmp, name + '.html');
  writeFileSync(file, `<!doctype html><meta charset="utf-8">
    <link rel="stylesheet" href="${kit}visual.css"><main class="vz-page">${content}</main>
    <script src="${kit}visual.js"></script>`);
  const run = spawnSync(process.execPath, [cli, 'check', file, ...flags], { encoding: 'utf8' });
  if (run.error) throw run.error;
  assert.equal(run.status, rules.length ? 1 : 0, name + '\n' + run.stdout + run.stderr);
  const found = new Set([...run.stdout.matchAll(/^FAIL \[([^\]]+)\]/gm)].map(m => m[1]));
  assert.deepEqual(found, new Set(rules), name + '\n' + run.stdout);
  console.log('PASS', name, [...found].join(', '));
  return run.stdout;
}
const figure = (form, marks, scene = '') => `<figure class="vz-figure" data-form="${form}" ${scene ? 'data-vz="player"' : ''}>
  <figcaption>Test the rendered ${form}.</figcaption>
  <svg class="vz-stage" width="300" height="174" viewBox="0 0 300 174">${marks}</svg>
  ${scene ? '<script type="application/json" class="vz-scene">' + scene + '</script>' : ''}
</figure>`;
const boxes = `<rect class="vz-box" x="4" y="14" width="70" height="40"/>
  <rect class="vz-box" x="226" y="14" width="70" height="40"/>
  <text class="vz-t" x="39" y="40" text-anchor="middle">In</text>
  <text class="vz-t" x="261" y="40" text-anchor="middle">Out</text>`;
const timeline = figure('timeline', '<rect width="30" height="40"/><rect x="30" y="48" width="270" height="40"/>');

try {
  check('valid', timeline + figure('diagram', `
    <path d="M39 34 V130 H261 V34" class="vz-line"/>
    ${boxes}
    <rect class="vz-box" x="100" y="13" width="100" height="100"/>
    <text class="vz-t" x="119" y="36">Upper<tspan x="119" y="97">Lower</tspan></text>
    <text class="vz-t" x="121" y="67">Middle</text>
    <g opacity="0"><text x="121" y="67">Hidden</text><text x="-100" y="22">Hidden</text></g>
    <text x="60" y="160">One</text><text x="98" y="160">Two</text>`) +
    figure('diagram', `<g data-node="client"><circle cx="20" cy="30" r="16"/></g>
      <path class="vz-line" d="M36 30H239"/>
      <g data-node="worker"><rect class="vz-box" x="239" y="20" width="50" height="20"/></g>`), []);

  check('nonrectangular-routes',
    figure('diagram', `${boxes}<circle data-node="outside" cx="140" cy="60" r="30"/>
      <path class="vz-line" d="M74 34 H118 V8 H210 V34 H226"/>`) +
    figure('diagram', `${boxes}<path class="vz-line" d="M74 34 H226"/>
      <g data-node="gap" transform="translate(150 34)">
        <circle cy="-20" r="10"/><circle cy="20" r="10"/>
        <circle r="8" opacity="0"/>
      </g>`) +
    figure('diagram', `<path class="vz-line" d="M35 50 H255"/>
      <circle data-node="start" class="vz-line" cx="35" cy="50" r="24"/>
      <text class="vz-t" x="35" y="55" text-anchor="middle">In</text>
      <g data-node="end" transform="translate(255 50)">
        <ellipse class="vz-box" rx="30" ry="20"/>
        <text x="0" y="5" text-anchor="middle">Out</text>
      </g>`), []);
  const crossing = check('nonrectangular-crossings', figure('diagram', `
    <g transform="translate(0 16)">${boxes}</g>
    <path class="vz-line" id="wire" d="M74 50H226"/>
    <circle data-node="unrelated" class="vz-line" cx="150" cy="50" r="20"/>
    <ellipse class="vz-box" id="oval" cx="100" cy="50" rx="18" ry="12"/>
    <g data-node="group" transform="translate(198 20)">
      <g><circle class="vz-box" id="nested" cy="30" r="14"/></g>
      <path class="vz-line" d="M0 18V42"/>
    </g>`), ['svg-connector']);
  for (const target of ['unrelated', '#oval', 'group']) assert.ok(crossing.includes('#wire crosses ' + target), crossing);
  assert.equal(crossing.trim().split('\n').length, 6, crossing); // Three nodes at each width.

  const bad = check('bad-layout', `<style>@media (min-width:1000px){main{min-width:1900px}}</style>` +
    figure('diagram', `<path id="edge" d="M74 34H226" class="vz-line"/>${boxes}
      <rect id="third" class="vz-box" x="97" y="14" width="46" height="40"/>
      <text x="155" y="39">Stop</text>
      <rect class="vz-box" x="8" y="68" width="56" height="42"/>
      <text x="36" y="90" text-anchor="middle">Overlong</text>
      <text x="205" y="76">Alpha</text><text x="220" y="76">Beta</text>
      <text x="288" y="104">Clipped</text>
      <text x="60" y="143" font-size="10">Small type</text>`),
    ['svg-overlap', 'svg-clip', 'svg-box', 'svg-connector', 'svg-text-390', 'svg-text-1280', 'overflow-1280']);
  assert.match(bad, /#edge crosses #third/);
  assert.match(bad, /#edge crosses "Stop"/);
  const middle = check('only-midway', figure('player', `
    <rect x="10" y="5" width="100" height="10"/>
    <text id="moving" x="235" y="45">Move</text>
    <text x="130" y="45">Still</text>`,
    '{"duration":2,"tracks":[{"sel":"#moving","attr":"x","keys":[[0,25],[2,235]]}]}'), ['svg-overlap']);
  assert.match(middle, /at 1s:.*Move.*Still/);
  check('empty-page', '<p>No figure</p>', ['empty-page']);
  check('empty-diagram', figure('diagram', boxes + `
    <defs><marker id="arrow"><path d="M0 0L8 8Z"/></marker></defs>
    <path class="vz-axis" d="M0 60H100"/>`), ['form']);
  const tall = timeline + '<style>svg.vz-stage{height:1300px;max-height:none}</style>';
  check('print-bound', tall, ['print-fit']);
  check('screen-only', tall, [], '--no-print');
} finally {
  rmSync(tmp, { recursive: true });
}
