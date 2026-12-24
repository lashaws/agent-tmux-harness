#!/usr/bin/env node
import { resolve } from 'node:path';
import { parseArgs } from 'node:util';
import { refuseExcluded } from './lib/excluded.mjs';
import { runCheck } from './lib/check.mjs';
import { runBuild } from './lib/build.mjs';
import { runLook } from './lib/look.mjs';
import { runNew } from './lib/new.mjs';

const USAGE = `usage:
  visual new <name> --form table|timeline|bar|stacked|line|dumbbell|diagram|stat|player|stepper|layers|lab|reveal[,more] [--palette slate|clear] [--dir D]
  visual check <page.html> [--share] [--no-print]
  visual look <page.html> [--states] [--pdf] [--out DIR]
  visual build <page.html> [--pdf] [--png] [--gif] [--mp4] [--width 800] [--out DIR]
  visual build <page.html> --share [--gif | --mp4 | --no-anim] [--out DIR]
Build writes offline HTML. --png adds one image per figure. --gif and --mp4 include posters.
--share is the compatibility bundle with PDF and available animation formats.`;

const commands = {
  new: [runNew, ['form', 'pattern', 'palette', 'dir'], []],
  check: [runCheck, [], ['share', 'no-print']],
  look: [runLook, ['out'], ['states', 'pdf']],
  build: [runBuild, ['width', 'out'], ['share', 'no-anim', 'gif', 'mp4', 'pdf', 'png']],
};
const [cmd, ...rest] = process.argv.slice(2);
if (cmd === '--help' || (Object.hasOwn(commands, cmd) && rest.length === 1 && rest[0] === '--help')) {
  console.log(USAGE);
  process.exit(0);
}

let code = 2;
try {
  if (!Object.hasOwn(commands, cmd)) throw new Error(USAGE);
  const [run, strings, switches] = commands[cmd];
  const options = Object.fromEntries([...strings, ...switches].map((k) => [k, { type: strings.includes(k) ? 'string' : 'boolean' }]));
  const { positionals: pos, values: flags, tokens } = parseArgs({ args: rest, options, allowPositionals: true, tokens: true });
  if (pos.length !== 1 || !pos[0].trim()) throw new Error(USAGE);
  const seen = new Set();
  for (const t of tokens) {
    if (t.kind !== 'option') continue;
    if (seen.has(t.name)) throw new Error(`duplicate --${t.name}`);
    if (t.value !== undefined && !t.value.trim()) throw new Error(`empty value for --${t.name}`);
    seen.add(t.name);
  }
  if (flags.pattern && flags.form) throw new Error('choose either --form or --pattern');
  refuseExcluded(['.', resolve(flags.dir ?? '.', pos[0]), flags.dir ?? '.', flags.out ?? '.']);
  code = await run({ pos, flags });
} catch (err) {
  console.error(`visual: ${err.message}`);
}
process.exit(code);
