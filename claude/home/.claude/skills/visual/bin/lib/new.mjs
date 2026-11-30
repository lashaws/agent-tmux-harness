// visual new <name> --pattern <p> [--dir D]: scaffold <name>.html from the gallery's figure for that pattern.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const PATTERNS = ['player', 'stepper', 'layers', 'lab', 'reveal'];
const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

export async function runNew({ pos, flags }) {
  const name = pos[0], pattern = flags.pattern;
  if (!name || !PATTERNS.includes(pattern)) throw new Error(`usage: visual new <name> --pattern ${PATTERNS.join('|')} [--dir D]`);
  const dir = resolve(flags.dir || '.');
  const file = join(dir, `${name}.html`);
  if (existsSync(file)) throw new Error(`${file} already exists; not overwriting`);
  const gallery = readFileSync(join(ROOT, 'gallery.html'), 'utf8');
  const figure = gallery.match(new RegExp(`<figure\\b[^>]*data-vz="${pattern}"[\\s\\S]*?</figure>`));
  if (!figure) throw new Error(`gallery.html has no ${pattern} figure`);
  let kit = relative(dir, join(ROOT, 'kit')) || '.';
  if (!kit.startsWith('.')) kit = `./${kit}`;
  mkdirSync(dir, { recursive: true });
  writeFileSync(file, `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(name)}</title>
<link rel="stylesheet" href="${kit}/visual.css">
</head>
<body>
<main class="vz-page">
<h1>${esc(name)}</h1>
<p class="vz-lede">One sentence on what this page shows.</p>
${figure[0]}
</main>
<script src="${kit}/visual.js"></script>
</body>
</html>
`);
  console.log(file);
  return 0;
}
