# Lashaw's local notes for Claude (not in any repo)

**Main session only.** A subagent follows its definition and its brief, not this file.

The general defaults (finish the goal, approval stands, plain commands that survive wrapping, when
to stop, end when done) live in `~/.claude/CLAUDE.md`, imported here because this config dir never
loads that file on its own. These are the __WORK_APP__ additions.

@~/.claude/CLAUDE.md

## Walk Lashaw through roadblocks

Lashaw has written "complete this autonomously, spin up a browser to walk me through roadblocks,
otherwise finish on your own" in dozens of prompts. Assume it on every task.

- If a step needs a human (sign-in, MFA, a secret, a console or desktop app), open the headed CDP
  Chrome (the `agent-browser` skill; __WORK_APP__ specifics in memory live-test-walkthrough-recipe). Lashaw does only the sign-in; you drive the rest
  and check it. For a desktop or SaaS tool, get the one sign-in, then drive it through its CLI or API.
- Also stop for a design in Fred's zone that he hasn't approved.
- Live checks and smoke tests go to a background `verifier`, so the browser work stays out of the
  main session's context.
- The hand-over rules in `~/.claude/CLAUDE.md` (Your turn, Why yours, `your-turn wait`, Still
  waiting on you, status line, /sleep, session recap) apply as written; `~/.claude-work/bin/your-turn`
  is the same tool. `~/.zsh/your-turn-watch.zsh` sees Lashaw run a command in tmux and marks it done.
  Clear an item you checked live with `~/.claude-work/bin/your-turn done <id>`; each prompt lists the open ids.
- History: memories walk-through-everything, fix-obvious-followups-dont-ask,
  finish-the-goal-no-followups, cleanup-proactively.

## __WORK_APP__ — merging PRs

The rules (queue every non-draft PR in the build phase, rebasing, the delegated flow, prod
break-glass) are in `docs/guides/WORKING_AGREEMENT.md` ("The delegated flow", "Prod break-glass"). Only
the mechanics of this machine are here.

- Run `gh pr merge <n> --squash --auto` **as its own plain command**. Never chain it (no `cd … &&`
  before it, no `&& gh pr view` after it). The allow rule `Bash(gh pr merge *)` only covers a
  standalone merge; a chained one goes to the auto-mode classifier, which refuses it as
  "Merge Without Review". `--admin` is refused while the merge queue is on.
- The allow rule lives in the primary checkout's gitignored `.claude/settings.local.json`. A session
  that starts in the primary checkout and moves with `EnterWorktree` keeps it (checked live
  2026-10-23). `scripts/worktree-setup.sh` copies the file into a worktree for a session started
  there. If a standalone merge is still refused, give Lashaw the exact command.
- `DELEGATED_FLOW=on` is set in `~/.claude-work/settings.json`. `ship-pr.sh` prints the merge line
  for each unqueued PR and lists the CONFLICTING ones: queue them, and run each conflict through
  `scripts/rebase-pr.sh <n>` in a background implementer. That replaces the end-of-session sweep.
- After a merge, `scripts/in-prod.sh <sha>` says whether prod has it. A red Release is yours to fix.
