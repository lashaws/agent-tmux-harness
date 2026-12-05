#!/usr/bin/env python3
"""Stop hook for the main session: keeps the verify-and-retry loop on implementer subagents honest.

Reads retry_state() from the transcript (session-state) and blocks once per stop for: an implementer that reported
done with no verifier (`Verify skipped: <why>` waives it), a verifier FAIL with no resume yet (attempt < 3;
`Retry skipped: <why>` waives it), or the same FAILURE twice (stop retrying, blocked once per agent).
CANT-RUN never blocks. Subagents are ignored. With stop_hook_active it only logs, never blocks.
Fails open but loud (see session-state ta_run). Base dir: $TRY_AGAIN_HOME or ~/.claude.
"""
import json
import os
import re
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

ss = SourceFileLoader("ss", str(Path(os.environ.get("TRY_AGAIN_BIN") or Path(__file__).resolve().parent.parent / "bin") / "session-state")).load_module()
MAX_ATTEMPTS = 3


def signature(failure: str) -> str:
    return " ".join(re.sub(r"\d+", "", failure).split())


def run(data: dict) -> None:
    if data.get("agent_id") or data.get("agent_type"):
        return
    path = data.get("transcript_path") or ""
    try:
        state = ss.retry_state(path)
    except OSError:
        return
    reply = data.get("last_assistant_message") or ""
    skip_retry, skip_verify = "Retry skipped:" in reply, "Verify skipped:" in reply
    problems = []

    def waived(key: str, skip: bool) -> bool:
        """A skip in the reply is written down, so the same item never raises again."""
        if ss.ta_marker(key).exists():
            return True
        if skip:
            ss.ta_once(key)
        return skip

    for t, s in state.items():
        vs = s["verifiers"]
        for v in vs:  # every verdict is logged once, even when an earlier verifier is not the latest
            attempt = v["attempt"]
            if v["verdict"] == "PASS" and ss.ta_once("pass-" + v["id"]):
                ss.ta_log(data, "verify-pass", agent=t, attempt=attempt)
            elif v["verdict"] == "FAIL" and ss.ta_once("fail-" + v["id"]):
                ss.ta_log(data, "verify-fail", agent=t, attempt=attempt)
            elif v["verdict"] == "CANT-RUN" and ss.ta_once("cant-run-" + v["id"]):
                ss.ta_log(data, "cant-run", agent=t, attempt=attempt)
        last = vs[-1] if vs else None
        if s["statuses"][-1:] == ["done"] and (not last or s["report_orders"][-1] > last["launch"]):
            # the implementer's latest "done" has no verifier launched after it
            k = s["attempt"]
            ss.ta_once(f"verify-missing-{t}-{k}-{len(s['statuses'])}") and ss.ta_log(data, "verify-missing", agent=t, attempt=k)
            if not waived(f"vskip-{t}-{k}-{len(s['statuses'])}", skip_verify):
                if not last:
                    problems.append(f"Implementer `{t}` reported done with no independent check. Launch a verifier whose brief includes `Retry-target: {t}` before ending.")
                else:
                    after = "a failed check" if last["verdict"] == "FAIL" else "an earlier check"
                    problems.append(f"Implementer `{t}` finished attempt {k} after {after}; re-run the verifier with `Retry-target: {t}` before ending.")
            continue
        if not last or last["verdict"] != "FAIL" or last["sends_after"]:
            continue
        attempt = s["attempt"]
        fails = [v for v in vs if v["verdict"] == "FAIL"]
        if len(fails) > 1 and signature(fails[-1]["failure"]) == signature(fails[-2]["failure"]):
            if not ss.ta_marker("repeat-fail-" + t).exists() and not waived(f"rskip-{t}-{last['id']}", skip_retry):
                ss.ta_once("repeat-fail-" + t)
                ss.ta_log(data, "repeat-fail", agent=t, attempt=attempt)
                problems.append(f"Same failure as attempt {attempt - 1} for `{t}`. Stop retrying: take over or report it.")
        elif attempt >= MAX_ATTEMPTS:
            if ss.ta_once("exhausted-" + t):
                ss.ta_log(data, "exhausted", agent=t, attempt=attempt)
        else:
            if not waived(f"rskip-{t}-{last['id']}", skip_retry):
                problems.append(f"Verifier failed `{t}`'s change (attempt {attempt} of {MAX_ATTEMPTS}): {last['failure'] or 'no FAILURE line'}. "
                                f"Resume it with SendMessage to `{t}`: paste the verifier's observed failure and say 'Try-again attempt {attempt + 1} of {MAX_ATTEMPTS}', "
                                f"then re-run the verifier with the same `Retry-target: {t}`. If the brief or spec is at fault, write `Retry skipped: <reason>` and stop.")
    if problems and not data.get("stop_hook_active"):
        print(json.dumps({"decision": "block", "reason": "\n".join(problems)}))


def main() -> int:
    data: dict = {}

    def go() -> None:
        nonlocal data
        data = json.loads(sys.stdin.read())
        run(data)
    return ss.ta_run(go, data)


if __name__ == "__main__":
    sys.exit(main())
