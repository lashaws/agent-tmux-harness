#!/usr/bin/env python3
"""SubagentStop hook (matcher ^implementer$): one blind "try again" nudge per implementer agent id.

STATUS: done|blocked on the last line lets the stop through. `not-done`, or no STATUS line, blocks once
(marker state/try-again/nudged-<agent_id>); any later stop of the same agent passes and logs nudge-outcome once.
Fails open but loud (see session-state ta_run). Base dir: $TRY_AGAIN_HOME or ~/.claude.
"""
import json
import os
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

REASON = ("Not quite right. Re-examine the task and your change in this same workspace, find what you missed, "
          "and try again. Check details are unavailable. End with a STATUS line.")
ss = SourceFileLoader("ss", str(Path(os.environ.get("TRY_AGAIN_BIN") or Path(__file__).resolve().parent.parent / "bin") / "session-state")).load_module()


def run(data: dict) -> None:
    if data.get("agent_type") != "implementer":
        return
    aid = str(data.get("agent_id") or "")
    # a hand-back puts the report in the SubagentHandback tool input, not in last_assistant_message
    report = ss.handback_report(data.get("agent_transcript_path") or "") or data.get("last_assistant_message") or ""
    status = ss.last_status(report)
    if ss.ta_marker("nudged-" + aid).exists():
        if ss.ta_once("outcome-" + aid):
            ss.ta_log(data, "nudge-outcome", agent=aid, status=status or "none")
        return
    if status in ("done", "blocked"):
        return
    ss.ta_once("nudged-" + aid)
    ss.ta_log(data, "nudge", agent=aid, status=status or "none")
    print(json.dumps({"decision": "block", "reason": REASON}))


def main() -> int:
    data: dict = {}

    def go() -> None:
        nonlocal data
        data = json.loads(sys.stdin.read())
        run(data)
    return ss.ta_run(go, data)


if __name__ == "__main__":
    sys.exit(main())
