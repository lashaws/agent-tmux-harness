// Folders whose projects bring their own visual skill. ~/.claude/local/visual-excluded.json holds
// [{ "dir": "~/some/folder", "use": "what to use instead" }]. Paths are resolved, so it doesn't matter
// how the CLI was launched or how the path was written.
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import { basename, dirname, join, relative, resolve, sep } from 'node:path';

// The real path, with links and letter case resolved. A path that doesn't exist yet hangs off its nearest real folder.
function real(path) {
  const abs = resolve(path);
  return existsSync(abs) || dirname(abs) === abs ? realpathSync.native(abs) : join(real(dirname(abs)), basename(abs));
}

export function refuseExcluded(paths) {
  const file = join(homedir(), '.claude', 'local', 'visual-excluded.json');
  if (!existsSync(file)) return; // no exclusions on this machine
  const list = JSON.parse(readFileSync(file, 'utf8'));
  if (!Array.isArray(list)) throw new Error(`${file} must hold a list`);
  for (const { dir, use } of list) {
    if (!dir || !use) throw new Error(`${file}: every entry needs "dir" and "use"`);
    const root = real(dir.replace(/^~(?=\/|$)/, homedir()));
    for (const path of paths) {
      const rel = relative(root, real(path));
      if (rel !== '..' && !rel.startsWith('..' + sep)) throw new Error(`refused under ${dir}. ${use}`);
    }
  }
}
