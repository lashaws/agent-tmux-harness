#!/usr/bin/env node
// visual <new|build|check|look>: one interactive figure page, shipped as self-contained HTML + PDF + GIF/MP4.
import { runCheck } from './lib/check.mjs';
import { runBuild } from './lib/build.mjs';
import { runLook } from './lib/look.mjs';
import { runNew } from './lib/new.mjs';

const WITH_VALUE = new Set(['pattern', 'form', 'dir', 'width', 'out']);
const USAGE = `usage:
  visual new <name> --form table|bar|stacked|line|dumbbell|diagram|stat|player|stepper|layers|lab|reveal[,more] [--dir D]
  visual check <page.html> [--share]
  visual look <page.html> [--out DIR]
  visual build <page.html> --share [--gif] [--mp4] [--no-anim] [--width 800] [--out DIR]`;

const [cmd, ...rest] = process.argv.slice(2);
const args = { pos: [], flags: {} };
for (let i = 0; i < rest.length; i++) {
  const a = rest[i];
  if (!a.startsWith('--')) args.pos.push(a);
  else if (WITH_VALUE.has(a.slice(2))) args.flags[a.slice(2)] = rest[++i];
  else args.flags[a.slice(2)] = true;
}

const commands = { new: runNew, check: runCheck, build: runBuild, look: runLook };
let code = 2;
try {
  if (!commands[cmd]) throw new Error(USAGE);
  code = await commands[cmd](args);
} catch (err) {
  console.error(`visual: ${err.message}`);
}
process.exit(code);
