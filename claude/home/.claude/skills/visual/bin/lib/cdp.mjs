// Raw Chrome DevTools Protocol over WebSocket, no dependencies (Node 26 global WebSocket).
// Always launches a fresh headless Chrome with its own temp profile and an OS-chosen debugging
// port; the profile is deleted on close. Never touches any other browser profile or port.
import { spawn, spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const CHROME = process.env.VISUAL_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export async function launch() {
  if (!existsSync(CHROME)) throw new Error(`Chrome not found at ${CHROME} (set VISUAL_CHROME to override)`);
  const dir = mkdtempSync(join(tmpdir(), 'visual-chrome-'));
  const proc = spawn(CHROME, [
    '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${dir}`,
    '--no-first-run', '--no-default-browser-check', '--hide-scrollbars',
    '--force-color-profile=srgb', '--mute-audio', 'about:blank',
  ], { stdio: 'ignore' });
  let exited = false;
  proc.on('exit', () => { exited = true; });
  // Kill every process using this run's unique profile dir, not just the spawned pid: Chrome can
  // outlive a hung Browser.close or re-parent itself, which left orphaned headless browsers.
  const killTree = (sig) => { spawnSync('pkill', [`-${sig}`, '-f', dir]); };
  const backstop = () => killTree('KILL');
  process.on('exit', backstop);
  const cleanup = async () => {
    if (!exited) { proc.kill('SIGTERM'); for (let i = 0; i < 30 && !exited; i++) await sleep(100); }
    if (!exited) proc.kill('SIGKILL');
    killTree('KILL');
    process.off('exit', backstop);
    rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  };

  try {
    let wsUrl = null;
    for (let i = 0; i < 100 && !wsUrl; i++) {
      if (exited) throw new Error('Chrome exited during launch');
      try {
        const [port, path] = readFileSync(join(dir, 'DevToolsActivePort'), 'utf8').trim().split('\n');
        if (port && path) wsUrl = `ws://127.0.0.1:${port}${path}`;
      } catch { /* not written yet */ }
      if (!wsUrl) await sleep(100);
    }
    if (!wsUrl) throw new Error('Chrome did not publish DevToolsActivePort within 10s');

    const ws = new WebSocket(wsUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('CDP WebSocket connect failed')); });
    let nextId = 0;
    const pending = new Map();
    const listeners = new Set();
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.id) {
        const p = pending.get(m.id);
        pending.delete(m.id);
        if (m.error) p.rej(new Error(`${p.method}: ${m.error.message}`)); else p.res(m.result);
      } else listeners.forEach((l) => l(m));
    };
    const send = (method, params = {}, sessionId) => new Promise((res, rej) => {
      const id = ++nextId;
      pending.set(id, { res, rej, method });
      ws.send(JSON.stringify({ id, method, params, sessionId }));
    });

    return {
      async newPage() {
        const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
        const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
        const page = {
          send: (m, p) => send(m, p, sessionId),
          on(method, fn) {
            const l = (m) => { if (m.sessionId === sessionId && m.method === method) fn(m.params); };
            listeners.add(l);
            return () => listeners.delete(l);
          },
          async eval(expression) {
            const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }, sessionId);
            if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
            return r.result.value;
          },
          async goto(url) {
            let off;
            const loaded = new Promise((res, rej) => {
              off = page.on('Page.loadEventFired', res);
              setTimeout(() => rej(new Error(`timed out loading ${url}`)), 20000);
            });
            const r = await page.send('Page.navigate', { url });
            if (r.errorText) throw new Error(`cannot load ${url}: ${r.errorText}`);
            try { await loaded; } finally { off(); }
          },
        };
        await page.send('Page.enable');
        return page;
      },
      async close() {
        try { await Promise.race([send('Browser.close'), sleep(1500)]); } catch { /* already gone */ }
        try { ws.close(); } catch { /* already closed */ }
        await cleanup();
      },
    };
  } catch (err) {
    await cleanup();
    throw err;
  }
}
