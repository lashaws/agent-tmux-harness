#!/usr/bin/env python3
"""PreToolUse + PostToolUse + PostToolUseFailure hook (matcher Bash, fires in subagents too; PostToolUse also for Edit|Write|MultiEdit|NotebookEdit): records what a Bash command actually changed.

Pre: unless the command is clearly read-only (session-state is_read_only), snapshot each git repo it touches and the watched non-git roots (session-state watch_roots: ~/.claude hooks, bin, agents, skills, commands, settings.json, CLAUDE.md, agent-rules.md; override with <home>/write-watch-roots): HEAD sha plus
`git status --porcelain=v1 -z --untracked-files=all` with (size, mtime_ns) of every listed path, in
<home>/state/try-again/snap-<session>-<tool_use_id>.json. Post (or PostToolUseFailure, fired when the command exits non-zero): snapshot again, diff, keep code/UI paths (is_code), append
{ts, tool_use_id, agent, agent_type, paths} to <home>/state/try-again/writes-<session>.jsonl and delete the snapshot. retry_state
merges those events, so formatters, scripts, git checkout and anything the Bash parser cannot see still count.
What a command is NOT credited with: (1) when HEAD moved (commit, pull, switch, merge, rebase, reset) git's own rewrites: a path clean before and
after counts only if touched during the command (mtime >= t0, recorded in the snapshot meta) and changed in a commit not on any remote-tracking ref
(a pull brings remote commits, a fresh local commit is not); a dirty->clean path counts only if its mtime moved. Reverts without a HEAD move
(checkout -- f, restore, stash) still count. (2) Paths matching a glob in <repo top>/.write-watch-ignore (generated copies, e.g. capture's claude/home/**).
(3) Paths another session's Edit/Write recorded in <home>/state/try-again/edits.jsonl ({ts, session, path}, shared, bounded) within [t0, now].
A snapshot whose Post never came (interrupt, crash) is finished when its own agent stops: this hook on SubagentStop for a subagent,
retry-guard at the main Stop for "main". Never a sibling's. Snapshots older than 6h are dropped on Pre (`snap-expired`). Not a repo: nothing. The one try-again hook that runs subprocesses (git, 2s timeout each). Fails open but loud (ta_run).
"""
import json
import os
import sys
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path


def _load(name, path):
    """Import a file that has no .py name. Loader.load_module() is gone in Python 3.15."""
    loader = SourceFileLoader(name, path)
    mod = module_from_spec(spec_from_loader(name, loader))
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


ss = _load("ss", str(Path(os.environ.get("TRY_AGAIN_BIN") or Path(__file__).resolve().parent.parent / "bin") / "session-state"))


def run(data: dict) -> None:
    if data.get("hook_event_name") == "SubagentStop":  # the agent has stopped: finish what it left behind (interrupt/crash), never a sibling's
        ss.ww_recover(data, str(data.get("agent_id") or ""))
        return
    if data.get("tool_name") in ss.EDIT_TOOLS:  # another session's Edit/Write must not be credited to a Bash command that overlapped it
        ss.ww_record_edit(data)
        return
    if data.get("tool_name") != "Bash":
        return
    cmd = str((data.get("tool_input") or {}).get("command") or "")
    session, tid, cwd = data.get("session_id") or "", data.get("tool_use_id") or "", data.get("cwd") or os.getcwd()
    if not session or not tid:
        return
    snap = ss.ta_marker(f"snap-{session}-{tid}")
    event = data.get("hook_event_name")
    if event in ("PostToolUse", "PostToolUseFailure"):  # a failed command (non-zero exit) fires the Failure event
        ss.ww_finish(snap)
    if event == "PreToolUse":
        ss.ww_expire(data)
    if event == "PreToolUse" and not ss.is_read_only(cmd):
        t0 = time.time_ns()
        tops = ss.ww_repos(cmd, cwd, data)
        watch, roots = ss.ww_watch(data)  # non-git places (hooks, bin, skills, settings...) that a script may rewrite
        snaps = [x for x in (ss.ww_snapshot(t, data) for t in tops) if x]  # a repo whose git timed out is skipped
        if snaps or roots:
            meta = {"tool_use_id": tid, "agent": data.get("agent_id") or "main", "agent_type": data.get("agent_type") or "main", "cwd": cwd, "session": session, "t0": t0}
            snap.parent.mkdir(parents=True, exist_ok=True)
            snap.write_text(json.dumps({"meta": meta, "repos": snaps, "watch": watch, "watch_roots": roots}))


def main() -> int:
    data: dict = {}

    def go() -> None:
        nonlocal data
        data = json.loads(sys.stdin.read())
        run(data)
    return ss.ta_run(go, data)


if __name__ == "__main__":
    sys.exit(main())
