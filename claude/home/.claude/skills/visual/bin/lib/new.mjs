// visual new <name> --form <f>[,<f>...] [--dir D]: scaffold <name>.html from the gallery's figure(s) for those forms.
// --pattern <p> is an alias for the five interactive forms.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const PATTERNS = ['player', 'stepper', 'layers', 'lab', 'reveal'];
const FORMS = ['table', 'bar', 'stacked', 'line', 'dumbbell', 'diagram', 'stat', ...PATTERNS];
const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

export async function runNew({ pos, flags }) {
  const name = pos[0];
  const usage = `usage: visual new <name> --form <form>[,<form>...] [--dir D]; forms: ${FORMS.join(', ')}`;
  if (flags.pattern && !PATTERNS.includes(flags.pattern)) throw new Error(`--pattern takes one of ${PATTERNS.join(', ')}; ${usage}`);
  const forms = String(flags.form || flags.pattern || '').split(',').filter(Boolean);
  if (!name || !forms.length) throw new Error(usage);
  const bad = forms.filter((f) => !FORMS.includes(f));
  if (bad.length) throw new Error(`unknown form ${bad.join(', ')}; ${usage}`);
  const dir = resolve(flags.dir || '.');
  const file = join(dir, `${name}.html`);
  if (existsSync(file)) throw new Error(`${file} already exists; not overwriting`);
  const gallery = readFileSync(join(ROOT, 'gallery.html'), 'utf8');
  const figures = forms.map((form, i) => {
    const m = gallery.match(new RegExp(`<figure\\b[^>]*data-form="${form}"[\\s\\S]*?</figure>`));
    if (!m) throw new Error(`gallery.html has no ${form} figure`);
    return m[0].replace(/\bgallery-/g, `f${i + 1}-`); // unique ids (figure, markers, sources) per copy
  });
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
${figures.join('\n\n')}
</main>
<script src="${kit}/visual.js"></script>
</body>
</html>
`);
  console.log(file);
  return 0;
}
