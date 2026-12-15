---
name: visual
description: Turn a brief into one figure page and pick the right figure type for it (chart, graph, table, diagram, animation, explainer, "walk me through how X works", something to email, a Slack or Teams post, slides) shipped as one self-contained HTML that works offline when double-clicked, plus a PDF, plus GIF/MP4 when a figure animates. If the current repo ships its own visual skill (e.g. `qt:visual`), use that one instead.
---

# visual

Brief in, one figure page out. Zero dependencies: Node built-ins, vanilla JS, headless Chrome, ffmpeg.
CLI: `~/.claude/skills/visual/bin/visual <new|check|build|look>` (use this exact path so Codex and Gemini can run it too).

The page is judged by one question: does a reader understand the point faster than from the
text alone? A passing `check` only means the plumbing works. It says nothing about whether the
page is good.

## Mode and format

- Mode: Share is the default and only mode in v1 (a file someone else opens, offline).
- Format by destination:
  - email, inline, Slack, Teams: GIF
  - slides, deck, video: MP4
  - animated figure with no format named: both
- Always attach the PDF beside the HTML: some mail filters quarantine `.html`.
- Static figures (tables, layers, lab, reveal) have no GIF/MP4; the PDF is their share format.

## 1. Pick the form: you decide, never the user

Choosing the form is this skill's job. Don't ask the user which chart they want, and don't default
to a favorite. Decide each figure from the **shape of its data**, by this procedure:

1. Split the brief into ideas. Write each one's finding as a sentence.
2. For each finding, answer the questions in order. The first "yes" picks the form.

| # | Question about the finding | Form (`--form`) |
|---|---|---|
| 1 | Is it one to four headline numbers, each understood on its own? | `stat` (or just a sentence, if there is one number) |
| 2 | Does the reader set an input and watch a computed result? | `lab` |
| 3 | Is it one number changing over time (5+ points), or a few such series? | `line` |
| 4 | Is it how a whole splits into 2-5 parts? | `stacked` |
| 5 | Is it the same measure before and after, for several items? | `dumbbell` |
| 6 | Is it one measure compared across categories or ranked? | `bar` (sorted, horizontal) |
| 7 | Is the point which things connect to which (feeds, calls, links), not what each one is? | `diagram`, or `player` if the movement over time is the point |
| 8 | Is it an argument where each step needs its own explanation? | `stepper` |
| 9 | Is it a hierarchy whose parts need sources or detail on demand? | `reveal` |
| 10 | Is it two states of the same picture that overlay (same space)? | `layers` |
| 11 | Is it attributes of items in words (before/after, A vs B, problem → fix)? | `table` |
| 12 | None of the above | no figure: a sentence or a list in the text |

Tie-breakers:
- Numbers beat words, but only for one shared measure: if every item has a number in the same
  unit, rows 3-6 win. Mixed measures per row (pages, GB, pairs) stay a `table`.
- Worked example (the life-wiki explainer): the steps today vs after → `table` (row 11; the point
  is who does each step, not what connects); the links a page gains → `diagram` (row 7); the
  problems and their fixes → `table` (mixed measures); token spend by kind → `stacked` (row 4).
- Static beats interactive: pick `player`, `stepper`, `lab`, `reveal` or `layers` only when their
  row is the first yes. Never pick one to make a page feel richer.
- Over 12 categories in `bar` or `dumbbell`: show the top 8 and say what was left out.
- Never hide half a comparison behind a toggle; both sides stay visible at once.
- A page with two strong figures beats one with five weak ones. Drop any idea that lands on row 12.

3. Write the **figure plan** before building, one line per figure:
   `Fig N · <finding sentence> · data: <shape> · form: <form> (row #)`, and put it in the reply.
4. Every figure carries `data-form="<form>"`. `check` fails `form` when it is missing or the
   markup doesn't fit it (a `bar` with no bars, a `table` with no table), and `svg-table` when an
   SVG holds 12+ labels and no data marks.

## 2. Figure craft

- One idea per figure. The caption states the finding ("Plan A runs over budget from Q3"), not
  the topic ("Plan costs").
- **Size.** A stage renders at its `width`/`height` attributes (set them to the viewBox size) and
  shrinks on narrow screens. Text must stay 11px or taller at 390px, so text size ≥ 11 × viewBox
  width ÷ 330. A 400-wide viewBox can use 14px text; a 640-wide one needs 22px. Prefer wide, short
  figures. Keep the height under 1.3 × the width. A narrow viewBox (under ~560) renders small on
  desktop: set `width`/`height` to 1.2 × the viewBox (e.g. 576 for 480) so desktop text is ~19px (1.35× read as too large);
  the stage still shrinks on phones. Add a print rule (`.vz-stage { max-height: 6.5in }`) if the
  bigger first figure pushes it off page 1.
- **Hierarchy.** One thing is emphasized (accent color or weight); everything else is muted. Color
  carries meaning (was = series-6, now = series-3, and so on), never decoration. Say what each
  color means once, in the caption or a direct label, not in a legend box.
- **Label directly** on the marks. Plain words; no jargon the reader has to look up.
- Motion only for change over time. Never animate to decorate. The static SVG in the markup is
  the end state: with JS off or reduced motion the figure must read correctly.
- Mark stand-in numbers with `data-illustrative`. Never present invented numbers as measured.
- Tokens only (`var(--series-1)`, `.vz-fill-2`, `.vz-line`). No hex, rgb() or hsl() in a figure or page script.
- Scene ids: avoid names that look like hex colors (`#add`, `#fade`); the check scans scripts.

## 3. Flow

1. **Brief.** Who reads it, where (email, Slack, deck), and the one finding. Write the finding as a
   sentence before drawing anything. Ask only if the finding is unclear.
2. **Figure plan.** Run section 1 and write the plan lines.
3. **Options** (when the main figure is a `diagram` or an interactive form): sketch 2-3 layouts of
   it in the scratchpad, run `look` on each, and keep the one that reads fastest.
4. **Scaffold:** `~/.claude/skills/visual/bin/visual new <name> --form <f>[,<f>...] [--dir D]` copies
   the gallery starter for each form, in plan order, with the kit linked by relative path. Replace
   the stand-in data and drop `data-illustrative` once the numbers are real.
5. **Build:** `~/.claude/skills/visual/bin/visual build <name>.html --share [--gif] [--mp4] [--no-anim] [--width 800] [--out DIR]`.
   Build runs `check` first and refuses on a failure. Fix every line check prints
   (`FAIL [rule] message`); never bypass or loosen a rule.
6. **Look and critique. Required; never skip.**
   - `~/.claude/skills/visual/bin/visual look <out>/<name>.html` writes desktop light, desktop
     dark and phone PNGs plus every PDF page as a PNG. Open each one with the Read tool.
   - Read shrinks tall page PNGs, so text looks fine when it isn't. Judge text size only from
     real-pixel crops of each figure (`sips -c 1000 1280 --cropOffset <y> 0 <copy>.png`; 390 wide
     for phone), never from the full-page PNG. Give a fresh-eyes subagent the same rule.
   - Grade it as a critic seeing it for the first time, and write the answers down:
     1. In 5 seconds, can you state each figure's finding from the picture alone?
     2. Is any figure text arranged in boxes that should be a table, or a picture that adds nothing to the text beside it?
     3. Any line crossing a box or a label, any text overlap, clipping, or crowding?
     4. Is the text the same size as the body text (not blown up, not tiny) at desktop and phone?
     5. Any PDF page mostly empty, a caption split from its figure, or a figure cut in half?
     6. Does the eye land on the one emphasized thing first?
   - Fix every "no" and every defect, rebuild, and look again. Stop only when all six pass.
   - For an important page, also have a subagent with fresh eyes grade the PNGs on the same six
     questions, without your notes.
7. **Media:** `ffprobe` the GIF/MP4 (codec, fps and duration match the scene).
8. **Reply** with absolute markdown `file://` links (`%20` for spaces) to the HTML, the PDF, the
   GIF/MP4 and the output folder, the figure plan, and one line on what the critique changed.

## Check rules (`visual check <page.html> [--share]`)

Exit 1 prints one line per failure; exit 2 means the check could not run.

- `console-error`, `overflow-390` (sideways scroll at 390px), `control-name` (no accessible name)
- `svg-text-390` (SVG text under 11px tall at 390px), `stage-width` (stage lacks width/height attributes)
- `form` (no `data-form`, or markup that doesn't fit the declared form)
- `svg-table` (12+ labels, no data marks: use `table.vz-table`)
- `print-fit` (a figure taller than a letter page in print)
- `figure-caption`, `illustrative-badge`, `empty-stage` (blank figure with JS off)
- `reduced-motion` (anything still moving under prefers-reduced-motion), `raw-color`
- with `--share`: `share-network` (any request besides the page itself, network blocked), `share-url` (any http(s) URL in the source)

## Output

`build` writes `<name>.out/` next to the page (or `--out`):
- `<name>.html`: kit CSS/JS and local images inlined as data URIs
- `<name>.pdf`: light theme; stepper prints one panel per step, layers all shown, reveal expanded
- per animated figure: `<name>-figN.gif` (loops, warns over 5MB), `-figN.mp4` (H.264, yuv420p, muted), `-figN.png` poster
- frames are headless Chrome at 2x, `seek(t)` at 24fps, so output is deterministic

`look` writes its PNGs to a temp folder (or `--out DIR`) and prints their paths.

## Markup in brief

The header comment of `kit/visual.js` has the full spec; `gallery.html` has a working starter per form.

```html
<figure class="vz-figure" data-form="player" data-vz="player" data-illustrative>
  <figcaption>The finding.</figcaption>
  <svg class="vz-stage" viewBox="0 0 640 260" width="640" height="260" role="img" aria-label="...">END STATE</svg>
  <p class="vz-source">Source: ...</p>
  <script type="application/json" class="vz-scene">{"duration": 4, "tracks": [...]}</script>
</figure>

<figure class="vz-figure" data-form="table">  <!-- static figure: no data-vz -->
  <figcaption>The finding.</figcaption>
  <table class="vz-table"><thead><tr><th></th><th>Today</th><th>After</th></tr></thead>
    <tbody><tr><th scope="row">Order</th><td class="vz-was" data-label="Today">Oldest first</td>
    <td class="vz-now" data-label="After">Newest first</td></tr></tbody></table>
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
