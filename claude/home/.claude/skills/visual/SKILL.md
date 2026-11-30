---
name: visual
description: Turn a brief into one interactive figure page (animation, diagram, explainer, "walk me through how X works", something to email, a Slack or Teams post, slides) shipped as one self-contained HTML that works offline when double-clicked, plus a PDF, plus GIF/MP4 when a figure animates. If the current repo ships its own visual skill (e.g. `qt:visual`), use that one instead.
---

# visual

Brief in, one figure page out. Zero dependencies: Node built-ins, vanilla JS, headless Chrome, ffmpeg.
CLI: `~/.claude/skills/visual/bin/visual <new|check|build>` (use this exact path so Codex and Gemini can run it too).

## Mode and format

- Mode: Share is the default and only mode in v1 (a file someone else opens, offline).
- Format by destination:
  - email, inline, Slack, Teams: GIF
  - slides, deck, video: MP4
  - animated figure with no format named: both
- Always attach the PDF beside the HTML: some mail filters quarantine `.html`.
- Static figures (layers, lab, reveal) have no GIF/MP4; the PDF is their share format.

## Pick the pattern

| The brief is... | Pattern |
|---|---|
| a process over time | `player` |
| a chain of reasoning | `stepper` |
| a comparison | `layers` |
| a what-if | `lab` |
| a hierarchy with sources | `reveal` |

One figure, one pattern. If the brief needs two ideas, make two figures on one page.

## Figure craft

- One idea per figure.
- The caption states the finding ("Plan A runs over budget from Q3"), not the topic ("Plan costs").
- Motion only for change over time. Never animate to decorate.
- The static SVG in the markup is the end state: with JS off or reduced motion the figure must read correctly.
- Mark stand-in numbers with `data-illustrative`. Never present invented numbers as measured.
- Tokens only (`var(--series-1)`, `.vz-fill-2`, `.vz-line`). No hex, rgb() or hsl() in a figure or page script.
- Plain words. Label things directly; no jargon the reader has to look up.
- Scene ids: avoid names that look like hex colors (`#add`, `#fade`); the check scans scripts.

## Flow

1. **Brief.** Who reads it, where (email, Slack, deck), the one finding. Ask only if the finding is unclear.
2. **Options** (non-trivial asks only): build 3-4 throwaway variants in the scratchpad, look at each in light and dark, let the user pick.
3. **Scaffold:** `~/.claude/skills/visual/bin/visual new <name> --pattern <p> [--dir D]`. It copies the gallery figure for that pattern into `<name>.html`, linking the kit by relative path. Edit the SVG, caption, scene.
4. **Build:** `~/.claude/skills/visual/bin/visual build <name>.html --share [--gif] [--mp4] [--no-anim] [--width 800] [--out DIR]`.
   Build runs `check` first and refuses on a failure. Fix every line check prints (`FAIL [rule] message`); never bypass or loosen a rule.
5. **Look.** Do not skip:
   - copy the output folder somewhere fresh and open the HTML over `file://`
   - both themes (toggle button), 390px wide, and with JS off
   - `ffprobe` the GIF/MP4 (codec, fps, duration match the scene)
6. **Reply** with absolute markdown `file://` links (`%20` for spaces) to the HTML, the PDF, the GIF/MP4, and the output folder.

## Check rules (`visual check <page.html> [--share]`)

Exit 1 prints one line per failure; exit 2 means the check could not run.

- `console-error`, `overflow-390` (sideways scroll at 390px), `control-name` (no accessible name)
- `svg-text-390` (SVG text under 11px tall at 390px: size the viewBox near 400 wide with 14px+ text)
- `figure-caption`, `illustrative-badge`, `empty-stage` (blank SVG with JS off)
- `reduced-motion` (anything still moving under prefers-reduced-motion), `raw-color`
- with `--share`: `share-network` (any request besides the page itself, network blocked), `share-url` (any http(s) URL in the source)

## Output

`build` writes `<name>.out/` next to the page (or `--out`):
- `<name>.html`: kit CSS/JS and local images inlined as data URIs
- `<name>.pdf`: light theme; stepper prints one panel per step, layers all shown, reveal expanded
- per animated figure: `<name>-figN.gif` (loops, warns over 5MB), `-figN.mp4` (H.264, yuv420p, muted), `-figN.png` poster
- frames are headless Chrome at 2x, `seek(t)` at 24fps, so output is deterministic

## Markup in brief

See the header comment of `kit/visual.js` for the full spec; `gallery.html` has a working figure per pattern.

```html
<figure class="vz-figure" data-vz="player" data-illustrative>
  <figcaption>The finding.</figcaption>
  <svg class="vz-stage" viewBox="0 0 640 260" role="img" aria-label="...">END STATE</svg>
  <p class="vz-source">Source: ...</p>
  <script type="application/json" class="vz-scene">{"duration": 4, "tracks": [...]}</script>
</figure>
```

Scene motion: `tracks` (keyframes over SVG attributes or text), `flow`, `draw`, `emphasis`, `resize`.
All motion runs on one requestAnimationFrame clock; never CSS keyframes or timers.

## Rules

- Local only: never create a GitHub Actions workflow for this.
- If Chrome or ffmpeg is missing, say so and stop. No lower-quality fallback (the CLI writes HTML and PDF, then exits 2 with a one-line reason).
- Headless Chrome uses a fresh temp profile and an OS-chosen port; never the agent-browser profile or port 9222.
- If a hook or guard refuses the Chrome launch, report the exact message; do not work around it.
- Test the skill itself: `node ~/.claude/skills/visual/test/run.mjs`.
