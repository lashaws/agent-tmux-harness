#!/usr/bin/env python3
"""Stop hook for the main session: nobody skips verification of code or UI work.

Reads retry_state() from the transcript (session-state) and blocks once per stop for, per target T (an implementer agent id,
or the pseudo-target `main` = code/UI the main session or a non-implementer/verifier/reviewer/Explore subagent wrote):
code with no verifier launched after it (not waivable), a verifier FAIL with no retry yet (attempt < 3; `Retry skipped: <why>`
stops the retries and is logged, the FAIL stands), or the same FAILURE twice (stop retrying, once per target).
CANT-RUN never blocks. Subagents are ignored. With stop_hook_active it only logs, never blocks.
Fails open but loud (see session-state ta_run). Base dir: $TRY_AGAIN_HOME or ~/.claude.
"""
import hashlib
import json
import os
import re
import sys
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
MAX_ATTEMPTS = 3


def signature(failure: str) -> str:
    return " ".join(re.sub(r"\d+", "", failure).split())


def digest(path: str) -> str | None:
    try:
        return hashlib.sha256(Path(os.path.expanduser(path)).read_bytes()).hexdigest()
    except OSError:
        return None


def still_unverified(edits: list, last: dict | None) -> list:
    """Edits written after the latest verifier launch (all of them with no verifier) that still need a check. Dropped: (a) a path whose bytes now
    equal those of a path written this session and covered by a verifier launched after it (a verified file copied elsewhere); (b) a path that is
    gone along with its parent directory (a removed worktree; an unresolved `$VAR`, `?` or relative path is kept). A file deleted inside a directory that still exists stays."""
    cut = last["launch"] if last else -1
    covered = {d for o, p in edits if o <= cut and (d := digest(p))}
    out = []
    for o, p in edits:
        if o <= cut:
            continue
        q = os.path.expanduser(p)
        if os.path.isabs(q) and "$" not in p and not os.path.exists(q) and not os.path.isdir(os.path.dirname(q)):
            continue
        if digest(p) in covered:
            continue
        out.append((o, p))
    return out


def run(data: dict) -> None:
    if data.get("agent_id") or data.get("agent_type"):
        return
    ss.ww_recover(data, "main")  # the main session's own interrupted command still has its writes observed before we judge
    path = data.get("transcript_path") or ""
    try:
        state = ss.retry_state(path)
    except OSError:
        return
    reply = data.get("last_assistant_message") or ""
    norm = lambda x: " ".join(x.split())  # noqa: E731
    skip_retry = "Retry skipped:" in reply
    nreply = norm(reply)
    reason = " ".join(reply.split("Retry skipped:", 1)[1].split())[:200] if skip_retry else ""
    problems = []

    def retry_waived(t: str, v: dict, attempt: int) -> bool:
        """`Retry skipped:` in the reply is written down (and logged once), so the same FAIL never asks for a retry again."""
        key = f"rskip-{t}-{v['id']}"
        if ss.ta_marker(key).exists():
            return True
        quote = norm(v["failure"])[:40]
        if skip_retry and quote in nreply:  # honored only if the reply shows what still fails
            ss.ta_once(key)
            ss.ta_log(data, "retry-skipped", agent=t, attempt=attempt, reason=reason)
            return True
        if skip_retry:
            problems.append(f"`Retry skipped:` ignored for `{t}`: quote the failing check's text in the same reply (\"{quote}\") so what still fails stays visible.")
        return False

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
        mainlike = t == "main"
        if mainlike:
            un = still_unverified(s["edits"], last)
            if un:  # code written after the latest check was launched (or with no check at all)
                paths = list(dict.fromkeys(p for _, p in un))
                ss.ta_once(f"main-unverified-{un[-1][0]}") and ss.ta_log(data, "main-unverified", agent=t, attempt=s["attempt"], paths=len(paths))
                shown = ", ".join(paths[:5]) + (f" (+{len(paths) - 5} more)" if len(paths) > 5 else "")
                problems.append(f"You changed code/UI ({shown}) with no independent check. Launch a verifier with `Retry-target: main` covering these files before ending."
                                + ss.ui_note(paths))
                continue
        elif (s["statuses"][-1:] == ["done"] and not (s["sends"] and s["sends"][-1] > s["report_orders"][-1])  # a resume after its report: running again
              and (not last or s["report_orders"][-1] > last["launch"])):
            # the implementer's latest "done" has no verifier launched after it
            k = s["attempt"]
            ss.ta_once(f"verify-missing-{t}-{k}-{len(s['statuses'])}") and ss.ta_log(data, "verify-missing", agent=t, attempt=k)
            ui = ss.ui_note(ss.sub_edits(s["agent_transcript"]) + s["observed"])
            if not last:
                problems.append(f"Implementer `{t}` reported done with no independent check. Launch a verifier whose brief includes `Retry-target: {t}` before ending." + ui)
            else:
                after = "a failed check" if last["verdict"] == "FAIL" else "an earlier check"
                problems.append(f"Implementer `{t}` finished attempt {k} after {after}; re-run the verifier with `Retry-target: {t}` before ending." + ui)
            continue
        if not last or last["verdict"] != "FAIL" or last["sends_after"]:
            continue
        attempt = s["attempt"]
        fails = [v for v in vs if v["verdict"] == "FAIL"]
        ui = "" if mainlike else ss.ui_note(ss.sub_edits(s["agent_transcript"]) + s["observed"])
        if len(fails) > 1 and signature(fails[-1]["failure"]) == signature(fails[-2]["failure"]):
            if not ss.ta_marker("repeat-fail-" + t).exists() and not retry_waived(t, last, attempt):
                ss.ta_once("repeat-fail-" + t)
                ss.ta_log(data, "repeat-fail", agent=t, attempt=attempt)
                problems.append(f"Same failure as attempt {attempt - 1} for " + ("your own change. Stop retrying: report it." if mainlike else f"`{t}`. Stop retrying: take over or report it."))
        elif attempt >= MAX_ATTEMPTS:
            if ss.ta_once("exhausted-" + t):
                ss.ta_log(data, "exhausted", agent=t, attempt=attempt)
        elif not retry_waived(t, last, attempt):
            if mainlike:
                problems.append(f"Verifier failed your own change (attempt {attempt} of {MAX_ATTEMPTS}): {last['failure'] or 'no FAILURE line'}. "
                                "Fix it, then re-run the verifier with `Retry-target: main`. If the brief or spec is at fault, write `Retry skipped: <reason>` and stop.")
            else:
                problems.append(f"Verifier failed `{t}`'s change (attempt {attempt} of {MAX_ATTEMPTS}): {last['failure'] or 'no FAILURE line'}. "
                                f"Resume it with SendMessage to `{t}`: paste the verifier's observed failure and say 'Try-again attempt {attempt + 1} of {MAX_ATTEMPTS}', "
                                f"then re-run the verifier with the same `Retry-target: {t}`. If the brief or spec is at fault, write `Retry skipped: <reason>` and stop." + ui)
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
