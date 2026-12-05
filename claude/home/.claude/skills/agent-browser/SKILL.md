---
name: agent-browser
description: The one browser skill, for personal and work sessions. Drive a visible Chrome window while Lashaw does only the human steps (sign-in, MFA, QR code, typing a secret), then drive and check everything else yourself. Use whenever a task needs a website or web console with no usable CLI/API, a smoke test of a page in a real browser, "open a browser and walk me through it", "spin up a browser", or "walk me through". Also covers a second signed-out user, passkeys, and a throwaway profile for production or admin sign-ins.
---

# Agent browser: Claude drives, Lashaw signs in

Lashaw does ONLY the sign-in. You click, fill, read, screenshot and verify. For a SaaS or desktop
tool, get the one sign-in, then drive it through its CLI or API instead of its screens.

One dedicated Google Chrome, driven by our own zero-dependency tool `~/.claude/bin/agent-browser`
(page commands in `agent-browser-cdp.mjs`, stateful features in `agent-browser-driver.mjs`, both
next to it). No MCP, no npm packages. Personal sessions: profile `~/Library/Application
Support/agent-browser/profile`, port 9222. Work sessions (`~/work`, `CLAUDE_CONFIG_DIR` has
`claude-work`): `work-profile`, port 9223. They never share either; sign-ins persist per profile.

## Steps

1. `agent-browser start <url>` (reuses the window; add `--headless` when nobody needs to see it).
   Work in your own tab: `agent-browser new <url>`; other sessions may share the window.
2. One Bash call per step (`agent-browser help` lists all):
   - `snapshot`: page text with numbered controls like `[4 button "Next"]`; ids hold until the
     page changes. Then `click <id>`, `type <id> <text> [--submit]`, `select <id> <option>`,
     `press Enter`, `goto <url>`, `scroll down`, `wait-text <text>`, `tabs`, `use <sel>`, `close`.
   - `screenshot` prints a PNG path; Read it to check the result.
   - `eval <js>` for anything else. iframes aren't read: open the iframe's URL in a tab.
3. **Roadblock** (sign-in, MFA, QR, CAPTCHA, password or secret field): snapshot first, the
   profile may already be signed in. `type` refuses password and one-time-code fields (exit 3).
   Hand over:
   - `**Your turn** — <what it unblocks>` and a `Why yours:` line, then one sentence on what to do
     in the **agent Chrome window** (the Chrome with no bookmarks; focus-guard keeps it behind, so
     name it, or run `~/.claude/bin/focus-guard pause 600` first). No command block.
   - Start `agent-browser wait '<regex of the URL after the step>' 900` with `run_in_background`;
     its completion wakes you. Never ask whether it's done.
   - Then keep driving and check the result yourself.
4. Finish (see below).

## Second user, passkeys, production

- **Second signed-out user:** `agent-browser context <name> [url]` opens a tab in an in-memory
  browser context (own cookies, own window, gone with Chrome) and prints its tab id. Target it
  with `use <id>` (or `--tab <id>`); tab ids are also accepted by `use`.
- **Passkeys:** `agent-browser passkey on` adds a virtual authenticator to the current tab; `list`
  shows authenticators and credential counts; `off` removes it. It lives in the driver's CDP
  session, which `agent-browser` starts in the background on first `context`/`passkey` (127.0.0.1:
  9400 + port offset) and `stop` ends.
- **Production or admin sessions:** never use the persistent profile. `agent-browser start
  --throwaway [url]` launches a separate Chrome on port 9224 with a temp profile; target it with
  `AGENT_BROWSER_PORT=9224` on every command. Sign out through the app's logout URL, confirm an
  authenticated endpoint now returns 401, then `AGENT_BROWSER_PORT=9224 agent-browser stop
  --throwaway` (quits it and deletes the profile). Never leave a prod admin session on disk.

## Hard-won details

- **React clicks that don't land:** `click` sends real mouse events, which sometimes never reach
  React. Try `eval` with `document.querySelector(...).click()`; for Radix menus and selects
  (open on `pointerdown`) dispatch `new PointerEvent('pointerdown',{button:0,pointerType:'mouse',
  bubbles:true})`, then `pointerup` plus `click()` on the option. `select` uses the prototype
  setter so React-controlled selects register. Still dead? Wrap the element's `__reactProps$...`
  `onClick` to log before concluding the app is broken; a stale navigation or state seeded
  before an async fetch often looks like a dropped query string.
- Responsive pages render both a table and a hidden card list; labels appear twice. `snapshot`
  only lists visible controls.
- Probe a change with a page load (`goto`), not only `fetch`: server layouts run on page loads.
- Check for errors after each action: `eval` a `fetch` status, or watch the page for failures; an
  HTTP 4xx/5xx or thrown exception is a finding.
- Always `127.0.0.1`, never `localhost` (it can reach a different listener).

## Secrets and rules

- Never type, read back, screenshot or repeat a password, MFA code, recovery code or client
  secret; don't quote one that shows on a page. A credential you must handle (a throwaway user's)
  goes in a 0600 file and is never echoed; print a length or fingerprint at most. Never print an
  invite or reset preview (it can hold a temporary password). Where a value must be copied
  somewhere, have Lashaw paste it.
- If a site refuses sign-in ("browser may not be secure") or shows a bot check, hand that step to
  Lashaw in their own Chrome. Never remove automation flags, spoof the user agent, use
  Puppeteer/`chromium.launch()` for a sign-in, or attach to Lashaw's default profile.
- No third-party browser MCP servers or packages (Lashaw, 2026-11-19). Extend the `.mjs` files,
  dependency-free.
- While Chrome is open any local program can control it through the debug port.
- The project's own rules still apply on top (life-wiki egress and curator gates).
- Smoke tests can go to a `verifier`: brief it to load this skill, use `new` for its own tab and
  `close` it when done.

## Finish

- `close` each tab you opened. `agent-browser stop` quits Chrome and the driver (closing only the
  tabs and contexts the driver opened); the persistent profile keeps sign-ins. Leave the window
  open unless Lashaw wants it gone or the session held sensitive sign-ins.
- `~/.claude/bin/cdp-tab-sweep` (Stop and SubagentStop hooks) closes tabs idle 2 h as a backstop.
- Confirm nothing of yours still listens: `lsof -nP -iTCP:9222 -iTCP:9400 -sTCP:LISTEN`.
