#!/usr/bin/env bash
# Daily __WORK_APP__ doc-steward run (epic #4345). Started by
# ~/Library/LaunchAgents/com.lashaw.__WORK_APP__-doc-steward.plist on weekdays at 06:00 local time.
# Runs a headless Claude session in the primary checkout; the session works in its own worktree.
# Log: ~/.claude-work/scheduled/logs/doc-steward-<date>.json
set -uo pipefail
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# The interactive `claude` shell function sets this for ~/work; launchd doesn't run that function,
# so set it here, or the run uses the default ~/.claude config (no CPP_GATE=off, no DELEGATED_FLOW).
export CLAUDE_CONFIG_DIR="$HOME/.claude-work"
repo="$HOME/work/__WORK_REPO__"
logdir="$HOME/.claude-work/scheduled/logs"
mkdir -p "$logdir"
log="$logdir/doc-steward-$(date +%F).json"

# One run per day, even if launchd fires again after a wake.
[ -s "$log" ] && exit 0

cd "$repo" || exit 1
git pull -q --ff-only >/dev/null 2>&1 || true

prompt='You are the daily doc-steward for __WORK_APP__. Lashaw approved this run on 2026-10-23 (epic #4345): it may open ONE docs pull request per run without a further go-ahead.
1. Find the merges since the last run: `git fetch origin main`, then `git log origin/main --since="30 hours ago" --format="%h %s"`. Squash subjects end in (#<pr>); `gh pr view <n>` shows the body.
2. Follow `.claude/agents/doc-steward.md`. Check the docs that must track reality (AGENTS.md, docs/WORKING_AGREEMENT.md, docs/README.md, infra/README.md, docs/architecture/, docs/handoff/README.md) against what each merge actually changed in code. Docs are not evidence; read the code.
3. If no doc drifted, skip step 4.
4. If something drifted:
   - Open an issue titled `Sync docs with <date> merges` (`gh issue create --label "type: documentation" --type Documentation --project __WORK_APP_NAME__ --assignee @me`).
   - Use EnterWorktree, then `scripts/worktree-setup.sh`, and fix the drift on branch `docs/doc-steward-<YYYY-MM-DD>`.
   - Write `docs/handoff/docs-doc-steward-<YYYY-MM-DD>.md` per docs/handoff/README.md, with an `- **Issue:** #<n>` line and every box ticked.
   - Run `npm run check:agent-docs`.
   - Commit explicit paths, publish with `scripts/ship-pr.sh`, then queue it with the standalone command `gh pr merge <n> --squash --auto`.
5. The wiki: follow step 3 of `.claude/agents/doc-steward.md` for the same merges (from both developers), and also read the sessions of Lashaw from the last day for decisions he stated (`node scripts/transcripts.mjs search <topic> --days 2`). Wiki changes go in the same PR; `npm run check:wiki` must pass.
6. The private memory notes of Lashaw in __HOME__/.claude-work/projects/-Users-__MAC_USER__-work-__WORK_REPO__/memory/ (outside the repo, never committed). Check every note created in the last 2 days (`find . -name \*.md -Btime -2d`) plus the 10 with the oldest modification time (`ls -tr`) against the repo and gh:
   - wrong or stale: fix it, or delete it and its MEMORY.md line;
   - a dated snapshot of a topic another note covers: fold it into that note and delete it;
   - a shared decision or trap (not a personal preference or a fact about this Mac): put it on a wiki page in the PR of this run and delete the note once the PR is queued;
   - still true: `touch` it so the oldest-first rotation moves on.
   Limits: work only on that set of notes, never the whole folder. Delete at most 5 notes per run, and only a note whose every claim you found on a wiki page in origin/main or found contradicted by the repo; name the page line or the file for each deletion in your report. A note that says its shared parts are in wiki/ is a deliberate remainder: never delete it for being covered. Copy the folder to /tmp/memory-backup-<date> before the first change.
   Keep MEMORY.md one complete line per note, each line 150 characters or fewer. Never copy session output, query results or personal data anywhere.
7. Docs, wiki and memory only, under ~400 lines. Never touch prod, Terraform, workflows, hooks, migrations or other PRs.
End with under 20 lines: the merges checked, the drift found, the wiki pages changed, the memory notes fixed, folded, moved or deleted, and the PR number or none.'

claude -p "$prompt" --model sonnet --output-format json < /dev/null > "$log" 2>&1

# A headless EnterWorktree leaves its worktree locked after the session exits, and `npm run tidy`
# won't remove a locked worktree. Unlock this run's worktree so tidy clears it once the PR merges.
for wt in "$repo"/.claude/worktrees/doc-steward-*; do
  [ -d "$wt" ] && git -C "$repo" worktree unlock "$wt" 2>/dev/null
done
exit 0
