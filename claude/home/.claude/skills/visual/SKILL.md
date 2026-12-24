---
name: visual
description: Choose, create, revise and review charts, diagrams, animations and visual explainers. Use for requested visuals and when a comparison, architecture or walkthrough becomes clearer visually. Keep quick explanations inline. Apply alongside project visual skills.
---

# Visual explanations

**Stop here if the project's own visual skill replaces this one** (that skill or your local
rules say so). Follow only that skill and its kit.

Choose what helps the reader understand the point fastest. Honor the requested format and
scope. Figure out the audience, destination and takeaway from context. Ask only when a missing
answer changes the result. Keep design choices and drafts internal unless requested.

## Decide what to deliver

- **Plain answer.** A definition, one clear fact, a routine status update or a request to
  rewrite a Slack message usually needs text. Email, slides or a team name alone do not
  request a visual.
- **Inline.** Use a small table for “compare these settings” or a short text diagram for
  “which service calls which?” Keep labels legible in narrow chats and terminals with
  a short arrow chain or vertical flow. Show only supplied components and relationships.
  Label arrows with actions unless a separate component is specified. Scope the takeaway
  to the path shown. A missing arrow does not prove two services never communicate.
  Stop there when that answers the question. No file, browser or separate reviewer is needed.
- **Standalone.** For “how does this whole system fit together?” or “walk me through why
  this failed”, build a self-contained HTML page when branching paths, timing, scale or
  exploration would overwhelm an inline answer. “I'm confused” is a cue to consider a
  clearer explanation. A file should earn the extra step of opening it.
- **Sharing.** Choose a still PNG for a single image, PDF for print or a multipage handout,
  GIF for a short inline demonstration, MP4 for a video or slide, HTML for exploration.
  Generate the formats the reader needs. Follow explicit requests for files or text only.

**Project visual requirements.** Follow explicit user requests first, then the project's
brand, design tokens and settings, even when there is no project skill. Read any local or
namespaced visual skill and use the project's kit, tooling, data restrictions, destination,
formats and approvals. Apply the design, interaction and independent review below to the
project output. Keep project data in its approved environment. Do not create a second generic
copy.

## Design for the question

Start with one short headline stating the finding. “Approval took six of ten minutes” tells
the reader what to see. Pair that clarity with precise diagrams for technical work. Match
the form to what the reader needs to do.

| Reader task | Useful choices in the shared kit |
| --- | --- |
| Compare exact details or mixed units | `table` with aligned rows and both sides visible |
| Compare magnitudes, ranks or paired changes | `bar` or `dumbbell` on a shared scale |
| See proportions, a trend or a few independent numbers | `stacked`, `line` or `stat` |
| Locate a wait, dependency or overlap | `timeline` for timing, `diagram` for connections |
| Trace a moving part or walk through an explanation | `player` or `stepper` |
| Inspect details, align views or test an input | `reveal`, `layers` or `lab` |

- Ground every claim in the source. Check totals, units, scale, sequence, direction and
  omitted cases. Distinguish measured values from estimates and invented examples. Keep
  that distinction visible in each exported file.
- Use space, alignment and direct labels to explain the structure. Give one thing priority.
  Give color consistent meaning and reinforce it with text or shape. Route connectors
  clear of unrelated marks, labels and nodes. Keep comparisons visible side by side.
- Replace paragraphs in boxes with a table or short text. Use custom illustration when
  the picture itself explains a concept. Avoid repetitive cards and decorative controls.
- Design around the question. Adapt the starter freely. For a dense flow, try alternate
  layouts and keep the one a reader can trace with the fewest detours.
- Check at real reading size. Aim for labels near body size. Reflow, shorten or split a
  crowded figure before shrinking it. In an SVG, 14px labels in a 400-wide viewBox render
  at about 11px on a 320px stage. Treat 11px as the minimum.

## Guide and explore

- Give the full picture first. For complex topics combine a guided route with clickable
  steps or details. Let readers pause, explore freely and resume where they left off.
- Use motion to show a meaningful change. Highlight what changed and why, keep context
  still, and allow time to read. Start paused. Provide play, pause, rewind, speed,
  manual steps and return to overview. Avoid autoplay and endless looping.
- For a project player that starts automatically, disable autoplay in its supported
  settings or use an overview as the first step and let the reader advance.
- Keep controls keyboard accessible and clearly named. Provide a readable static
  overview with JavaScript off and instant, user-directed steps with reduced motion.

## Build with the shared kit

Use the local CLI for shared figures. See `gallery.html` for starters and the header of
`kit/visual.js` for markup, scene timing and the player API.

```sh
visual_cli="$HOME/.claude/skills/visual/bin/visual"
"$visual_cli" new trace --form timeline,diagram
"$visual_cli" build trace.html
"$visual_cli" look trace.out/trace.html --states
```

- Between `new` and `build`, replace all sample content, captions, source notes, labels,
  accessible descriptions and marks. Keep `data-illustrative` for stand-ins. Give each
  `figure.vz-figure` its matching `data-form` and `figcaption`. Interactive figures also
  use `data-vz`. Give `svg.vz-stage` numeric width and height and a complete static state.
- **Palette.** A project's brand colors always win: set them as tokens on `:root`. Otherwise
  the kit has two palettes. **Slate** is the default for diagrams, flows, tables, stats and
  explainers: neutral grays, blue `--accent` for the one finding, non-blue `--series-2..6` for
  flows. **Clear** (`<html data-palette="clear">`) is a colorblind-safe set for charts with three
  or more series. `new` picks Clear when the first form is line, stacked or dumbbell, otherwise
  Slate. `--palette` or the user naming one overrides it. One page uses one palette.
- Use kit color tokens and local assets. Use the kit clock for motion. Keep identifiers
  distinct from hex colors. Use HTML tables for word comparisons.
- Default to native system sans for headings, captions, prose, SVG labels and controls. Give
  short headings a bold or semibold weight and gently tightened spacing. Keep prose regular
  and use monospace where it helps read code, formulas or aligned labels. The default stack
  works offline without a font download.
- Set project color and font tokens on `:root`. Use project CSS rules for spacing and layout.
  Unlayered project styles override the kit defaults in either stylesheet order. If the project
  uses layers, declare `@layer vz-defaults, project;` before either layer is defined.
  Set `--font` for the main typeface and optionally `--font-heading` and `--mono`. An explicit
  `--serif` still sets heading type when `--font-heading` is unset.
- `build` validates source and output and writes offline HTML in `<name>.out/` or `--out DIR`.
  Add only needed flags from `--png`, `--pdf`, `--gif`, `--mp4`. PDF exports default to Letter
  paper and 0.6-inch margins. Set a project `@page` rule to override either. Native browser
  printing uses the browser’s paper settings unless the project defines its own. Use a player
  for motion exports. The legacy `build --share` bundle includes HTML, PDF and available animation
  formats. Add `--no-anim` to that bundle to omit motion exports. For an HTML audit run
  `check trace.out/trace.html --share --no-print`. Omit `--no-print` for print checks.
- Fix reported failures at the source. Keep builds local. Headless Chrome uses a fresh
  temporary profile and an OS-chosen port, separate from the visible agent browser.
  Report missing dependencies and exact guard refusals. Do not bypass a failed check.
  Test skill changes with `node ~/.claude/skills/visual/test/run.mjs`.

## Verify each standalone file, including revisions

1. **Inspect the finished files privately before opening anything for the user.** Run
   the shared kit's `look` on built kit HTML with `--states`, adding `--pdf` for PDF output. Open the
   renders at actual size, cropping tall images as needed. Check desktop light and dark,
   a 390px phone, JavaScript off and reduced motion. Inspect every figure for overlap,
   clipping, poor spacing, hard-to-read type and unclear connections.
2. **Exercise every control.** Check keyboard use, guided progress, detours, return,
   boundaries and resets. Inspect starts, transitions, midpoints and endings. Check every
   PDF page for spacing, splits and missing content. Inspect each image and play each
   clip. Use `ffprobe` to verify codec, frame rate and duration. Automated checks alone
   cannot establish visual quality.
3. **Require an independent review before delivery.** Use a fresh agent without inherited
   conversation (`fork_turns="none"` where supported). Supply the exact final files and
   renders without the intended finding or your conclusions. Keep data within the
   authorized environment. Ask what they understood at a glance, what confused them and
   what broke. Compare their reading with the source. Fix the causes of confusion and
   defects, rebuild, inspect, retest and repeat the independent review until it passes.
   If inspection or review is blocked, say why and keep the draft clearly unverified.

## Deliver briefly

- For a requested standalone visual, open the verified result for the user. Use the
  `agent-browser` skill for visible HTML and the appropriate local viewer for other files.
  Leave the delivered view open. Close only scratch tabs created for this task.
- On revisions, update the same file. Refresh its tab only if open in the agent browser.
  For a proactive visual, provide the path without opening or publishing the file.
- Keep the reply to the takeaway and relevant files. In Codex and Gemini put each
  absolute path on its own line. In Claude Code use absolute `file://` links with
  spaces encoded as `%20`.
- Creating a shareable file does not authorize sending or publishing it.
