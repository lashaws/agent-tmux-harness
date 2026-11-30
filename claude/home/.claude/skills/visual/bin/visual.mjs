#!/usr/bin/env node
// visual <new|build|check>: one interactive figure page, shipped as self-contained HTML + PDF + GIF/MP4.
import { runCheck } from './lib/check.mjs';
import { runBuild } from './lib/build.mjs';
import { runNew } from './lib/new.mjs';

const WITH_VALUE = new Set(['pattern', 'dir', 'width', 'out']);
const USAGE = `usage:
  visual new <name> --pattern player|stepper|layers|lab|reveal [--dir D]
  visual check <page.html> [--share]
  visual build <page.html> --share [--gif] [--mp4] [--no-anim] [--width 800] [--out DIR]`;

const [cmd, ...rest] = process.argv.slice(2);
const args = { pos: [], flags: {} };
for (let i = 0; i < rest.length; i++) {
  const a = rest[i];
  if (!a.startsWith('--')) args.pos.push(a);
  else if (WITH_VALUE.has(a.slice(2))) args.flags[a.slice(2)] = rest[++i];
  else args.flags[a.slice(2)] = true;
}

const commands = { new: runNew, check: runCheck, build: runBuild };
let code = 2;
try {
  if (!commands[cmd]) throw new Error(USAGE);
  code = await commands[cmd](args);
} catch (err) {
  console.error(`visual: ${err.message}`);
}
process.exit(code);
