# agent-center

One terminal screen for every live Claude session, "waiting on you" first. Every other live tmux pane (Codex, shells,
scripts) is listed too, in the "OTHER PANES" lane, named by its pane title (or its folder when the title is only the
host name) and shown with its tmux position; Enter jumps to it and selecting it puts it on the stage like any agent.
A pane counts as Claude's when a session file names it or its process tree holds a live Claude session. Python 3, stdlib only.
Copy `config.example.json` to `~/.claude/local/agent-center.json` and edit it (that folder is machine-only and never
captured by the harness; `AGENT_CENTER_CONFIG` overrides the path). Installed by `terminal-setup.sh` as `~/.local/bin/agent-center`.

## Config

- `accounts`: `[{label, config}]`, one per Claude config folder.
- `fleets`: fleet manifests to show (view only).
- `refresh_seconds`: tick length (default 2).
- `list_width` (default `"35%"`): how much of the `command` window the list takes; the loaned agent pane gets the
  rest. Under 160 columns the list sits on top and `list_width` is its share of the height.
- `layouts`: what a window gets after you jump to one of its panes (a "focus" window), by how many panes it has.
  Keys are a pane count `"N"` or a range `"N-M"`; your entries override the defaults count by count. A value is
  `"none"` (leave the window alone), a tmux layout name, or `{layout, main?, min_rows?, else?}`:
  - `main` sizes the focus pane for `main-vertical` (width) or `main-horizontal` (height);
  - `min_rows` + `else`: use `layout` only when the window is at least that many rows tall, otherwise `else`.

  Defaults: 1 pane: nothing; 2: `even-horizontal`; 3: `main-vertical` 60%; 4: `main-vertical` 55% when the window is
  40+ rows tall (the focus pane plus three stacked on the right), else `tiled` (2x2); 5-6: `main-vertical` 50%;
  7-9: `tiled` (the focus pane is first, so it is top-left). More than 9 panes: `tiled`. A bad shape stops
  agent-center at start with the key that is wrong.

## The stage (loaned pane)

The selected row's live pane is swapped into the `command` window beside the list while a terminal shows that
window. A pane can only be in one place, so if another terminal shows the agent's own window, the terminal used most
recently (tmux `client_activity`) gets it; the stage then says "open in another terminal". A forgotten terminal left
on that window does not block the stage.

`Tab` moves the keyboard from the list to the loaned pane and back (the way back is bound in `tmux.conf`); `prefix Tab`
sends the agent a real Tab. `Shift-Tab` always reaches the agent: Claude and Codex switch modes with it. The row you chose
stays chosen: an agent that finishes in front of you keeps its row under the collapsed Idle header, and a pane whose
session id changes (`/clear`, Claude exited) keeps the highlight, so no other agent is swapped into the pane you type in.
Moving from one agent to the next is one tmux call (both swaps), so the stage text does not flash in between.

## Focus windows and `relayout`

Enter on a row sets the window options `@agent_center_focus` (the pane) and `@agent_center_layout focus`, moves the
pane to the first slot and applies the layout above. `agent-center relayout <window_id>` re-applies it, for tmux hooks
(pane exited, killed, client resized) and fleet. A split or layout pick you make yourself (`prefix |`, `-`, `%`, `"`,
`Space`, `M-1`..`M-5`) clears both options instead, so the window is yours again and later hooks leave it alone:

- a window that is not in `focus` is never touched;
- if the focus pane is gone, both options are cleared and the window goes `tiled`;
- if the focus pane is on loan to the command window, nothing happens (it comes back to its slot);
- a window that no longer exists is not an error (exit 0).
- the command window (the one holding the TUI) gets `list_width` again. tmux shares a window resize out evenly
  between the panes, not in proportion (observed: a 35% list grew to 41% when the window went from 172 to 300 columns),
  so the TUI re-applies it on every resize, lend and give_back. To also cover a resize while the TUI is busy or dead,
  hook it: `set-hook -g client-resized 'run-shell -b "agent-center relayout #{window_id}"'` (likewise
  `client-session-changed`, `window-resized`).

## Tests

    python3 -m unittest test_agent_center.py     # unit tests, no tmux server needed
    python3 -m unittest tests/e2e_isolated.py    # drives a private `tmux -L acc-e2e-<pid>` server only
