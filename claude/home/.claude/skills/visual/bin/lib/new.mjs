// visual new <name> --form <f>[,<f>...] [--palette slate|clear] [--dir D]: scaffold <name>.html from the gallery's figure(s) for those forms.
// The palette follows the first (main) form: multi-series charts get Clear, everything else Slate (the kit default).
// --pattern <p> is an alias for the five interactive forms.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { basename, dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const PATTERNS = ['player', 'stepper', 'layers', 'lab', 'reveal'];
const PALETTES = ['slate', 'clear'];
const MULTI_SERIES = ['line', 'stacked', 'dumbbell'];
const FORMS = ['table', 'timeline', 'bar', 'stacked', 'line', 'dumbbell', 'diagram', 'stat', ...PATTERNS];
const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

export async function runNew({ pos, flags }) {
  const name = pos[0];
  const usage = `usage: visual new <name> --form <form>[,<form>...] [--palette ${PALETTES.join('|')}] [--dir D]; forms: ${FORMS.join(', ')}`;
  if (flags.pattern && !PATTERNS.includes(flags.pattern)) throw new Error(`--pattern takes one of ${PATTERNS.join(', ')}; ${usage}`);
  const forms = String(flags.form || flags.pattern || '').split(',').map(f => f.trim());
  if (!name || forms.some(f => !f)) throw new Error(usage);
  const title = basename(name).replace(/[-_\s]+/g, ' ').trim().replace(/^./u, c => c.toUpperCase());
  if (!title) throw new Error('<name> needs a readable title');
  const bad = forms.filter((f) => !FORMS.includes(f));
  if (bad.length) throw new Error(`unknown form ${bad.join(', ')}; ${usage}`);
  if (flags.palette !== undefined && !PALETTES.includes(flags.palette)) throw new Error(`--palette takes one of ${PALETTES.join(', ')}; ${usage}`);
  const palette = flags.palette || (MULTI_SERIES.includes(forms[0]) ? 'clear' : 'slate');
  const file = resolve(flags.dir || '.', `${name}.html`);
  const dir = dirname(file);
  if (existsSync(file)) throw new Error(`${file} already exists; not overwriting`);
  const gallery = readFileSync(join(ROOT, 'gallery.html'), 'utf8');
  const figures = forms.map((form, i) => {
    const m = gallery.match(new RegExp(`<figure\\b[^>]*data-form="${form}"[\\s\\S]*?</figure>`));
    if (!m) throw new Error(`gallery.html has no ${form} figure`);
    // Prefix all local IDs and references together, including scene selectors, markers and source chips.
    const ids = [...m[0].matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);
    const names = new Map(ids.map(id => [id, `fig${i + 1}-${id.replace(/^gallery-/, '')}`]));
    return m[0].replace(/(#|\b(?:id|data-source)=")([\w.-]+)/g, (whole, prefix, id) =>
      names.has(id) ? prefix + names.get(id) : whole);
  });
  let kit = relative(dir, join(ROOT, 'kit')) || '.';
  kit = kit.split('/').map(encodeURIComponent).join('/');
  if (!kit.startsWith('.')) kit = `./${kit}`;
  mkdirSync(dir, { recursive: true });
  writeFileSync(file, `<!doctype html>
<html lang="en"${palette === 'slate' ? '' : ` data-palette="${palette}"`}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(title)}</title>
<link rel="stylesheet" href="${kit}/visual.css">
</head>
<body>
<main class="vz-page">
<h1>${esc(title)}</h1>
<!-- Lead with your finding. Replace the sample data and sources together, then remove data-illustrative on measured figures. -->
${figures.join('\n\n')}
</main>
<script src="${kit}/visual.js"></script>
</body>
</html>
`, { flag: 'wx' });
  console.log(file);
  console.error(`palette: ${palette}`);
  return 0;
}
