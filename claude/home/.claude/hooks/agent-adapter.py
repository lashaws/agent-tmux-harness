#!/usr/bin/env python3
"""agent-adapter.py — run Lashaw's Claude Code guards from Codex and Gemini hooks.

  agent-adapter.py codex  pre-tool   Codex PreToolUse (tool Bash or apply_patch)
  agent-adapter.py codex  stop       Codex Stop
  agent-adapter.py gemini pre-tool   Gemini BeforeTool (run_shell_command, write_file, replace)
  agent-adapter.py gemini stop       Gemini AfterAgent

Each payload is turned into the Claude Code shape (Bash / Write / Edit / MultiEdit, or
last_assistant_message), the guards run, and their decision is written back in the
caller's format. Codex and Gemini have no permission prompt for hooks, so a guard's "ask"
becomes a refusal whose reason tells the agent to get Lashaw's approval in chat first.

The Mac-local Codex project guard receives the effective tool cwd and session
cwd. Its executable or activation marker opts in. When opted in, an unavailable
or failing guard blocks the call, as does a deny/ask decision. Claude and Gemini
keep their own project routing.
"""
import json, os, re, subprocess, sys

H = os.path.expanduser("~/.claude/hooks")
PRE = [[f"{H}/guard-instruction-size.py"], [f"{H}/local-layer.sh", "pre-tool-use"]]
CODEX_PROJECT_GUARD = os.path.expanduser("~/.claude/local/hooks/codex-project-pre-tool.py")
CODEX_PROJECT_REQUIRED = os.path.expanduser("~/.claude/local/hooks/codex-project-pre-tool.required")
STOP = []  # the handback guard was retired 2026-12-10; Codex and Gemini no longer call `stop`

def patch_to_claude(patch):
    """Codex apply_patch text -> list of Claude-shaped Write/MultiEdit tool calls."""
    calls, cur, hunk = [], None, None
    def flush_hunk():
        if cur is not None and hunk is not None and cur["tool_name"] == "MultiEdit" and (hunk[0] or hunk[1]):
            cur["tool_input"]["edits"].append({"old_string": "\n".join(hunk[0]), "new_string": "\n".join(hunk[1])})
    for line in patch.splitlines():
        m = re.match(r"\*\*\* (Add|Update|Delete) File: (.+)$", line)
        if m:
            flush_hunk(); hunk = None
            kind, path = m.group(1), m.group(2).strip()
            if kind in ("Add", "Delete"):
                cur = {"tool_name": "Write", "tool_input": {"file_path": path, "content": ""}}
            elif kind == "Update":
                cur = {"tool_name": "MultiEdit", "tool_input": {"file_path": path, "edits": []}}; hunk = ([], [])
            if cur: calls.append(cur)
            continue
        if line.startswith("*** Move to: ") and cur and cur["tool_name"] == "MultiEdit":
            calls.append({"tool_name": "Write", "tool_input": {
                "file_path": line.removeprefix("*** Move to: ").strip(), "content": ""}})
            continue
        if cur is None or line.startswith("*** "):
            continue
        if cur["tool_name"] == "Write":
            if line.startswith("+"):
                c = cur["tool_input"]["content"]
                cur["tool_input"]["content"] = c + ("\n" if c else "") + line[1:]
        else:
            if line.startswith("@@"):
                flush_hunk(); hunk = ([], [])
            elif line.startswith("-"):
                hunk[0].append(line[1:])
            elif line.startswith("+"):
                hunk[1].append(line[1:])
            elif line.startswith(" "):
                hunk[0].append(line[1:]); hunk[1].append(line[1:])
    flush_hunk()
    return calls

def normalize(agent, event, data):
    if event == "stop":
        msg = data.get("last_assistant_message") if agent == "codex" else data.get("prompt_response")
        return [{"last_assistant_message": msg or "", "stop_hook_active": bool(data.get("stop_hook_active"))}]
    name, ti = data.get("tool_name"), data.get("tool_input")
    cwd = data["cwd"] if "cwd" in data else os.getcwd()
    base = {"cwd": cwd}
    if agent == "codex":
        if data.get("hook_event_name", "PreToolUse") != "PreToolUse" or not isinstance(ti, dict):
            raise ValueError("invalid Codex pre-tool event")
        if not isinstance(cwd, str) or not os.path.isabs(cwd) or "\0" in cwd:
            raise ValueError("invalid session cwd")
        workdir = data.get("tool_cwd")
        if workdir is None:
            workdir = ti.get("workdir")
        if workdir is not None:
            if not isinstance(workdir, str) or not workdir or "\0" in workdir:
                raise ValueError("invalid tool workdir")
            base["cwd"] = os.path.join(cwd, workdir)
        base["codex_session_cwd"] = cwd
    else:
        ti = ti or {}
        base["cwd"] = cwd or os.getcwd()
    if name in ("Bash", "run_shell_command", "shell", "exec_command"):
        command = ti.get("command", ti.get("cmd"))
        if agent == "codex" and (not isinstance(command, str) or not command.strip() or "\0" in command):
            raise ValueError("invalid shell command")
        return [dict(base, tool_name="Bash", tool_input={"command": command or ""})]
    if name == "apply_patch":
        calls = patch_to_claude(ti.get("command") or ti.get("patch") or ti.get("input") or "")
        if agent == "codex":
            for call in calls:
                path = call["tool_input"]["file_path"]
                if not path or "\0" in path:
                    raise ValueError("invalid file path in patch")
                call["tool_input"]["file_path"] = os.path.join(base["cwd"], path)
        return [dict(base, **c) for c in calls]
    if name == "write_file":
        return [dict(base, tool_name="Write", tool_input={"file_path": ti.get("file_path"), "content": ti.get("content", "")})]
    if name == "replace":
        return [dict(base, tool_name="Edit", tool_input={"file_path": ti.get("file_path"), "old_string": ti.get("old_string", ""),
                                                          "new_string": ti.get("new_string", ""), "replace_all": bool(ti.get("allow_multiple"))})]
    return []

def run_guards(guards, payload, *, fail_closed=False):
    """First guard that objects wins: returns (kind, reason) or None."""
    for g in guards:
        try:
            r = subprocess.run(g, input=json.dumps(payload), capture_output=True, text=True,
                               timeout=30 if fail_closed else None)
        except (OSError, subprocess.TimeoutExpired) as exc:
            if not fail_closed:
                raise
            return ("deny", f"{g[0]} failed ({type(exc).__name__}); blocking the operation.")
        if r.returncode == 2:
            return ("deny", r.stderr.strip() or f"{g[0]} blocked the operation.")
        if fail_closed and r.returncode != 0:
            return ("deny", f"{g[0]} failed with exit {r.returncode}; blocking the operation.")
        out = r.stdout.strip()
        if not out:
            continue
        try:
            d = json.loads(out if fail_closed else out.splitlines()[-1])
            if fail_closed:
                hso = d.get("hookSpecificOutput", {})
                if (d.get("decision") not in (None, "block", "allow") or
                        hso.get("hookEventName", "PreToolUse") != "PreToolUse" or
                        hso.get("permissionDecision") not in (None, "allow", "deny", "ask") or
                        not isinstance(hso.get("permissionDecisionReason", ""), str) or
                        not isinstance(d.get("reason", ""), str)):
                    raise ValueError("invalid guard decision")
        except (AttributeError, ValueError):
            if fail_closed:
                return ("deny", f"{g[0]} returned an invalid decision; blocking the operation.")
            continue
        hso = d.get("hookSpecificOutput") or {}
        if hso.get("permissionDecision") in ("deny", "ask"):
            reason = hso.get("permissionDecisionReason", "")
            if hso["permissionDecision"] == "ask":
                reason = "Needs Lashaw's approval: " + reason + " Ask Lashaw in chat and wait for an explicit yes before retrying."
            return ("deny", reason)
        if d.get("decision") == "block":
            return ("block", d.get("reason", ""))
    return None

def deny(agent, event, reason):
    if agent == "gemini":
        print(json.dumps({"decision": "deny", "reason": reason}))
    elif event == "stop":
        print(json.dumps({"decision": "block", "reason": reason}))
    else:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
              "permissionDecision": "deny", "permissionDecisionReason": reason}}))


def main():
    agent, event = sys.argv[1], sys.argv[2]
    codex_pretool = agent == "codex" and event == "pre-tool"
    try:
        project_guard = codex_pretool and (os.path.lexists(CODEX_PROJECT_GUARD) or
                                           os.path.lexists(CODEX_PROJECT_REQUIRED))
        data = json.load(sys.stdin)
        if project_guard and (not isinstance(data, dict) or "cwd" not in data):
            raise ValueError("missing Codex session cwd")
        payloads = normalize(agent, event, data)
        if codex_pretool and not payloads:
            raise ValueError("unsupported tool or empty patch")
        if project_guard:
            # Validate all paths before later guards can read patch targets.
            for payload in payloads:
                hit = run_guards([[CODEX_PROJECT_GUARD]], payload, fail_closed=True)
                if hit:
                    deny(agent, event, hit[1])
                    return
    except (AttributeError, OSError, RecursionError, TypeError, ValueError) as exc:
        if codex_pretool:
            deny(agent, event, f"Codex pre-tool guard could not evaluate the event ({type(exc).__name__}).")
        return
    guards = STOP if event == "stop" else PRE
    for payload in payloads:
        hit = run_guards(guards, payload)
        if hit:
            deny(agent, event, hit[1])
            return


if __name__ == "__main__":
    main()
