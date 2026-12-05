"""Behaviour tests for the Claude Code harness scripts (~/.claude/bin/your-turn, session-state).

Run: python3 -I ~/Dev/agent-tmux-harness/claude/tests/test_harness.py   (harness.sh capture runs it first)
Everything happens in a throwaway config dir; the live ~/.claude and ~/.claude-work are never touched.
"""
import json, os, subprocess, sys, tempfile, time
from importlib.machinery import SourceFileLoader
from pathlib import Path

B = Path(os.environ.get("HARNESS_BIN") or Path.home() / ".claude/bin")
tmp = Path(tempfile.mkdtemp(prefix="harness-test-"))
os.environ.update(CLAUDE_CONFIG_DIR=str(tmp), SESSION_STATE_CONFIGS=str(tmp), YOUR_TURN_CONFIGS=str(tmp), SESSION_STATE_DRY_RUN="1")
yt = SourceFileLoader("yt", str(B / "your-turn")).load_module()
ss = SourceFileLoader("ss", str(B / "session-state")).load_module()
fails = 0


def check(name, got, want):
    global fails
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"\n   got: {got!r}\n  want: {want!r}"))
    fails += not ok


def item(iid, cmd, status="open", note=""):
    return {"id": iid, "status": status, "cmd": cmd, "note": note, "at": "x"}


def write_items(session, items):
    (tmp / "pending").mkdir(exist_ok=True)
    (tmp / "pending" / f"{session}.jsonl").write_text("".join(json.dumps(i, separators=(",", ":")) + "\n" for i in items))


# --- status token: 👤 leads, waiter shells never count
st = {"tasks": {}, "questions": []}
check("token: done", ss.token(st, 0), "✓ done")
check("token: waiting", ss.token(st, 2), "👤 2 waiting on you")
check("token: waiting + working", ss.token(st, 1, True), "👤 1 waiting on you · ⚙ working")
st2 = {"tasks": {"a": {"kind": "shell", "running": True}, "w": {"kind": "waiter", "running": True}}, "questions": []}
check("token: waiter not counted", ss.token(st2, 0), "⏳ 1 shell")
check("token: waiting leads running", ss.token(st2, 1), "👤 1 waiting on you · ⏳ 1 shell")
check("token: lone waiter is done", ss.token({"tasks": {"w": {"kind": "waiter", "running": True}}, "questions": []}, 0), "✓ done")

# --- transcript parse: both wait forms are waiters, other shells are shells
proj = tmp / "projects" / "p"
proj.mkdir(parents=True)
sid = "sess-1"
tr = proj / f"{sid}.jsonl"


def a_tool(tid, cmd):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": cmd, "run_in_background": True}}]}}


def u_res(tid, bgid):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": f"Command running in background with ID: {bgid}"}]},
            "toolUseResult": {"backgroundTaskId": bgid}}


lines = [{"type": "user", "message": {"content": "Stop hook feedback: Stop blocked once"}},
         {"type": "user", "message": {"content": "please fix the status line for me"}},
         a_tool("t1", "~/.claude/bin/your-turn wait abc123"), u_res("t1", "bg1"),
         a_tool("t3", "~/.claude/bin/your-turn wait --session"), u_res("t3", "bg3"),
         a_tool("t2", "npm run build"), u_res("t2", "bg2")]
tr.write_text("".join(json.dumps(x) + "\n" for x in lines))
write_items(sid, [item("abc123", "gcloud auth login")])
check("parse: waiters apart from shells", ss.state_of(str(tr), idle=True)[0], "👤 1 waiting on you · ⏳ 1 shell")
sf = tmp / "session-state" / f"{sid}.json"
stj = json.loads(sf.read_text())
check("parse: first prompt skips hook feedback", stj["first"], "please fix the status line for me")
stj.pop("v"); stj["tasks"] = {"bg1": {"kind": "shell", "running": True}}
sf.write_text(json.dumps(stj))
check("parse: pre-v2 cache is reparsed", ss.state_of(str(tr), idle=True)[0], "👤 1 waiting on you · ⏳ 1 shell")

# --- defect 1: live permission prompt / input needed
st0 = {"tasks": {}, "questions": []}
check("token: permission prompt leads", ss.token(st0, 0, False, "permission prompt"), "👤 approve prompt")
check("token: permission prompt + running", ss.token(st2, 0, False, "permission prompt"), "👤 approve prompt · ⏳ 1 shell")
check("token: permission prompt + items", ss.token(st0, 1, False, "permission prompt"), "👤 approve prompt · 1 waiting on you")
check("token: input needed is one ask", ss.token(st0, 0, False, "input needed"), "👤 1 waiting on you")
check("token: input needed not doubled with a question", ss.token({"tasks": {}, "questions": ["q"]}, 0, False, "input needed"), "👤 1 waiting on you")
check("token: waiting is not working", ss.token(st0, 0, True, "input needed"), "👤 1 waiting on you")
(tmp / "sessions").mkdir(exist_ok=True)
sess_file = tmp / "sessions" / f"{os.getpid()}.json"
sess_file.write_text(json.dumps({"pid": os.getpid(), "sessionId": "perm-1", "status": "waiting", "waitingFor": "permission prompt"}))
os.environ["SESSION_STATE_PROC_MATCH"] = ""
ptr = proj / "perm-1.jsonl"
ptr.write_text(json.dumps({"type": "user", "message": {"content": "do the thing please"}}) + "\n")
check("live: permission prompt", ss.state_of(str(ptr))[0], "👤 approve prompt")
check("live: stop ignores the prompt", ss.state_of(str(ptr), idle=True)[0], "✓ done")
sess_file.write_text(json.dumps({"pid": os.getpid(), "sessionId": "perm-1", "status": "waiting", "waitingFor": "input needed"}))
check("live: input needed", ss.state_of(str(ptr))[0], "👤 1 waiting on you")
sess_file.unlink()
del os.environ["SESSION_STATE_PROC_MATCH"]

# --- defects 2 and 3: human and browser shells
hl = [{"type": "user", "message": {"content": "sign me in to google please"}},
      a_tool("h1", "~/.claude/bin/agent-browser wait '^https://myaccount\\.google\\.com/' 900"), u_res("h1", "bgh1"),
      a_tool("h2", "while ! ok; do sleep 5; done  # Waits on Lashaw"), u_res("h2", "bgh2"),
      a_tool("h3", "node ~/.claude/skills/walkthrough/cdp-driver.mjs --port 9400"), u_res("h3", "bgh3"),
      a_tool("h4", "npm run build"), u_res("h4", "bgh4")]
htr = proj / "human-1.jsonl"
htr.write_text("".join(json.dumps(x) + "\n" for x in hl))
check("parse: human waits count in 👤, browser server counts nowhere", ss.state_of(str(htr), idle=True)[0], "👤 2 waiting on you · ⏳ 1 shell")
check("open-tasks: human blocks a stop, browser does not", ss.open_tasks(htr), ["bgh1", "bgh2", "bgh4"])

# --- defect 4: nested work in subagent transcripts
def agent_res(tid, aid):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": "Async agent launched"}]},
            "toolUseResult": {"isAsync": True, "agentId": aid}}


def side(e):
    return {**e, "isSidechain": True}


ntr = proj / "nest-1.jsonl"
ntr.write_text("".join(json.dumps(x) + "\n" for x in [{"type": "user", "message": {"content": "run the whole fleet please"}}, agent_res("n1", "aaa"), agent_res("n2", "ddd")]))
sub = proj / "nest-1" / "subagents"
sub.mkdir(parents=True)
(sub / "agent-aaa.jsonl").write_text("".join(json.dumps(side(x)) + "\n" for x in [
    agent_res("m1", "bbb"), a_tool("m2", "sleep 99"), u_res("m2", "bgm2"),
    a_tool("m3", "~/.claude/bin/agent-browser wait x 900"), u_res("m3", "bgm3")]))
(sub / "agent-bbb.jsonl").write_text("".join(json.dumps(side(x)) + "\n" for x in [agent_res("k1", "ccc")]))
(sub / "agent-ccc.jsonl").write_text("")
(sub / "agent-ddd.jsonl").write_text(json.dumps(side(a_tool("d1", "sleep 5"))) + "\n" + json.dumps(side(u_res("d1", "bgd1"))) + "\n")
check("nested: agents and shells counted recursively", ss.state_of(str(ntr), idle=True)[0], "👤 1 waiting on you · ⏳ 4 agents · 2 shells")
end_note = {"type": "queue-operation", "operation": "enqueue", "content": "<task-notification><task-id>aaa</task-id><status>completed</status></task-notification>"}
with open(ntr, "a") as fh:
    fh.write(json.dumps(end_note) + "\n")
check("nested: a finished agent's subtree is not counted", ss.state_of(str(ntr), idle=True)[0], "⏳ 1 agent · 1 shell")
(sub / "agent-ddd.jsonl").write_text(json.dumps(side(a_tool("d1", "sleep 5"))) + "\n" + json.dumps(side(u_res("d1", "bgd1"))) + "\n" + json.dumps(side(agent_res("d2", "eee"))) + "\n")
check("nested: cache picks up appended lines", ss.state_of(str(ntr), idle=True)[0], "⏳ 2 agents · 1 shell")

# --- subagent-background-tasks.sh: one rule at both exits (SubagentStop and the SubagentHandback tool)
hb_env = {**os.environ, "SESSION_STATE": str(B / "session-state"), "TMPDIR": str(tmp) + "/"}
def guard(payload):
    p = subprocess.run([str(B.parent / "hooks/subagent-background-tasks.sh")], input=json.dumps(payload), capture_output=True, text=True, env=hb_env)
    if not p.stdout.strip():
        return "allow"
    j = json.loads(p.stdout)
    return j.get("reason") or j["hookSpecificOutput"]["permissionDecisionReason"]
hb = {"hook_event_name": "PreToolUse", "tool_name": "SubagentHandback", "session_id": "nest-1", "transcript_path": str(ntr), "agent_id": "ddd"}
check("handback: open task denies, path derived from main transcript", "bgd1" in guard(hb), True)
check("handback: same ids again is allowed", guard(hb), "allow")
check("handback: main thread is allowed", guard({k: v for k, v in hb.items() if k != "agent_id"}), "allow")
check("handback: missing transcript fails open", guard({**hb, "agent_id": "nope"}), "allow")
st_ = {"hook_event_name": "SubagentStop", "agent_id": "ddd", "agent_transcript_path": str(sub / "agent-ddd.jsonl"), "stop_hook_active": False}
check("stop: open task blocks", "bgd1" in guard(st_), True)
check("stop: stop_hook_active passes", guard({**st_, "stop_hook_active": True}), "allow")
check("stop: no open tasks passes", guard({**st_, "agent_transcript_path": str(sub / "agent-ccc.jsonl")}), "allow")

# --- Stop gates
it = item("abc123", "gcloud auth login", note="signs in")
d = {"session_id": "s"}
reprinted = "Done.\n\n**Still waiting on you**\n1. signs in\n```bash\ngcloud auth login\n```"
check("gate: open command missing blocks", "Still waiting on you" in yt.gate_reason(d, "All done.", [], [it]), True)
check("gate: open command shown passes", yt.gate_reason(d, reprinted, [], [it]), "")
check("gate: nothing open passes", yt.gate_reason(d, "All done.", [], []), "")
check("gate: stop_hook_active passes", yt.gate_reason({**d, "stop_hook_active": True}, "All done.", [], [it]), "")
check("gate: subagent passes", yt.gate_reason({**d, "agent_id": "x"}, "All done.", [], [it]), "")
check("gate: pointer phrases no longer block", yt.gate_reason(d, "Run the command in my last reply. See above.", [], []), "")
handover = "**Your turn** — x\nWhy yours: sign-in\n```bash\ngcloud auth login\n```"
r = yt.gate_reason(d, handover, [it], [it])
check("gate: new item without watcher asks for wait --session", "wait --session" in r and "no watcher" in r, True)
check("gate: missing Why yours blocks", "Why yours" in yt.gate_reason(d, "**Your turn** — x\n```bash\nls\n```", [], []), True)
(tmp / "pending").mkdir(exist_ok=True)
yt.waiter_path("s").write_text(str(os.getpid()))
check("gate: new item with live watcher passes", yt.gate_reason(d, handover, [it], [it]), "")
yt.waiter_path("s").write_text("999999")
check("gate: dead watcher pid does not count", "no watcher" in yt.gate_reason(d, handover, [it], [it]), True)
yt.waiter_path("s").unlink()
check("extract: Why yours stays out of the note",
      yt.extract("**Your turn** — x\nWhy yours: no push asked.\n\nPushes it.\n\n```bash\ngit push\n```"),
      [{"cmd": "git push", "note": "Pushes it.", "unblocks": "x"}])

# --- prompt hook is the item list only
write_items("p1", [item("aa11bb", "gcloud auth login", note="signs you in")])
out = subprocess.run([str(B / "your-turn"), "prompt"], input='{"session_id":"p1"}', capture_output=True, text=True).stdout.strip().splitlines()
check("prompt hook: header + one line per item", len(out), 2)
check("prompt hook: item line", out[-1] if out else "", "- [aa11bb] gcloud auth login — signs you in")

# --- wait --session: picks up an item recorded after it starts, returns once it is ran
write_items("w1", [])
p = subprocess.Popen([str(B / "your-turn"), "wait", "--session", "w1", "--timeout", "20"], stdout=subprocess.PIPE, text=True)
time.sleep(1.5)
check("wait --session: marker written", yt.waiter_alive("w1"), True)
write_items("w1", [item("cc22dd", "make deploy")])
time.sleep(1.5)
subprocess.run([str(B / "your-turn"), "ran", "cc22dd", "0", "--out", "-"], input="deployed ok\n", capture_output=True, text=True)
o, _ = p.communicate(timeout=10)
check("wait --session: exit 0", p.returncode, 0)
check("wait --session: reports the run", "[cc22dd] ran" in o and "deployed ok" in o, True)
check("wait --session: marker removed", yt.waiter_path("w1").exists(), False)
r = subprocess.run([str(B / "your-turn"), "wait", "--session", "w2", "--timeout", "1"], capture_output=True, text=True)
check("wait --session: times out when nothing comes", r.returncode, 2)
if os.environ.get("CLAUDECODE"):  # only inside a Claude Code session is there a parent session to find
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "YOUR_TURN_CONFIGS")}
    r = subprocess.run([sys.executable, "-I", "-c", f"from importlib.machinery import SourceFileLoader as L; print(L('y','{B}/your-turn').load_module().own_session())"],
                       capture_output=True, text=True, env=env)
    check("own_session: found from the parent claude process", yt.valid_session(r.stdout.strip()), True)

# --- session-start recap
cwd = tmp / "proj"
cwd.mkdir()
now = time.time()
rows = [
    {"session": "s-done", "updated": now - 3600, "goal": "Finished thing", "state": "✓ done", "next": "All merged.", "handoff": "", "cwd": str(cwd)},
    {"session": "s-dead", "updated": now - 1800, "goal": "Died running", "state": "⏳ 2 shells", "next": "", "handoff": "", "cwd": str(cwd)},
    {"session": "s-wait", "updated": now - 600, "goal": "Needs Lashaw", "state": "⏳ 1 shell", "next": "run login", "handoff": "", "cwd": str(cwd)},
    {"session": "s-old", "updated": now - 10 * 86400, "goal": "Ancient", "state": "✓ done", "next": "", "handoff": "", "cwd": str(cwd)},
]
tf = ss.thread_file(tmp, cwd)
tf.parent.mkdir(parents=True, exist_ok=True)
tf.write_text(json.dumps(rows))
write_items("s-wait", [item("zz", "x")])
out = ss.thread_lines(tmp, str(cwd), "me", now=now, live={"s-wait"})
check("recap: header", out[0].startswith("Recent sessions in proj (2 unfinished"), True)
check("recap: waiting first", "Needs Lashaw · 👤 1 waiting on you — next: run login" in out[1], True)
check("recap: closed mid-run", "closed mid-run (⏳ 2 shells)" in out[2], True)
check("recap: finished listed", "Finished thing · ✓ done — last: All merged." in out[3], True)
check("recap: older than 7 days dropped", any("Ancient" in x for x in out), False)
hook = subprocess.run([str(B / "session-state"), "threads"], capture_output=True, text=True,
                      input=json.dumps({"source": "startup", "cwd": str(cwd), "transcript_path": str(proj / "new.jsonl"), "session_id": "new"}))
j = json.loads(hook.stdout or "{}")
check("recap hook: shown to Lashaw and to the model", bool(j.get("systemMessage")) and "Open one only" in j["hookSpecificOutput"]["additionalContext"], True)

# --- try-again loop: retry_state, implementer-try-again.py, retry-guard.py, try-again stats
H = B.parent / "hooks"
ta = tmp / "try-again-home"
ta_env = {**os.environ, "TRY_AGAIN_HOME": str(ta), "TRY_AGAIN_BIN": str(B)}


def a_agent(tid, stype, prompt):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": "Agent", "input": {"subagent_type": stype, "prompt": prompt}}]}}


def a_send(tid, to):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tid, "name": "SendMessage", "input": {"to": to, "message": "try again"}}]}}


def sync_res(tid, aid, text):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": [{"type": "text", "text": text}]}]}, "toolUseResult": {"agentId": aid}}


def notif(aid, text, how="user"):
    body = f"<task-notification>\n<task-id>{aid}</task-id>\n<status>completed</status>\n<result>{text}</result>\n</task-notification>"
    if how == "queue":
        return {"type": "queue-operation", "operation": "enqueue", "content": body}
    return {"type": "user", "message": {"role": "user", "content": body}}


def ta_hook(script, payload, name="x"):
    r = subprocess.run([str(H / script)], input=json.dumps(payload), capture_output=True, text=True, env=ta_env)
    return r


def ta_tr(name, entries, raw_tail=""):
    f = proj / f"{name}.jsonl"
    f.write_text("".join(json.dumps(x) + "\n" for x in entries) + raw_tail)
    return f


def guard_blocks(f, **extra):
    r = ta_hook("retry-guard.py", {"session_id": "s1", "cwd": "/x/proj", "transcript_path": str(f), "last_assistant_message": "done", **extra})
    return r, (json.loads(r.stdout)["reason"] if r.stdout.strip() else None)


def ta_events():
    f = ta / "logs" / "try-again.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


IMPL = [a_agent("u1", "implementer", "build it"), agent_res("u1", "impl1"), notif("impl1", "built\nSTATUS: done", "queue")]
VER = lambda n, tid="impl1": [a_agent(f"v{n}", "verifier", f"check it\nRetry-target: {tid}"), agent_res(f"v{n}", f"ver{n}")]
FAILN = lambda n, line="test_x failed at line 12": notif(f"ver{n}", f"VERDICT: FAIL\nFAILURE: {line}\nmore")

rs = ss.retry_state(ta_tr("rs-1", IMPL + VER(1) + [FAILN(1), a_send("s1", "impl1"), *VER(2), notif("ver2", "VERDICT: PASS\nok")] + [a_agent("v9", "verifier", "unrelated")]))
check("retry_state: statuses, attempt, sends", (rs["impl1"]["statuses"], rs["impl1"]["attempt"], len(rs["impl1"]["sends"])), (["done"], 2, 1))
check("retry_state: verifier verdicts and position", [(v["id"], v["verdict"], v["failure"], v["sends_after"]) for v in rs["impl1"]["verifiers"]],
      [("ver1", "FAIL", "test_x failed at line 12", 1), ("ver2", "PASS", "", 0)])
check("retry_state: unrelated verifier ignored, non-implementer not a key", list(rs), ["impl1"])
rs = ss.retry_state(ta_tr("rs-2", IMPL + VER(1) + [notif("ver1", "VERDICT: FAIL\nFAILURE: a", "user"), notif("ver1", "VERDICT: FAIL\nFAILURE: a", "queue")]))
check("retry_state: same notification via two carriers counts once", len(rs["impl1"]["verifiers"]), 1)
rs = ss.retry_state(ta_tr("rs-3", IMPL + VER(1)))
check("retry_state: running verifier has no verdict", rs["impl1"]["verifiers"][0]["verdict"], None)
rs = ss.retry_state(ta_tr("rs-4", [a_agent("u1", "implementer", "x"), sync_res("u1", "implS", "ok\nSTATUS: not-done"), a_agent("v1", "verifier", "Retry-target: implS"), sync_res("v1", "verS", "VERDICT: CANT-RUN\nno db")]))
check("retry_state: synchronous results", (rs["implS"]["statuses"], rs["implS"]["verifiers"][0]["verdict"]), (["not-done"], "CANT-RUN"))

# implementer-try-again.py
def sub_stop(msg, aid="impl-a", typ="implementer"):
    return ta_hook("implementer-try-again.py", {"agent_id": aid, "agent_type": typ, "last_assistant_message": msg, "stop_hook_active": False, "session_id": "s1", "cwd": "/x/proj"})


r1 = sub_stop("tried\nSTATUS: not-done")
check("nudge: not-done blocks once", ("Not quite right" in json.loads(r1.stdout)["reason"], (ta / "state/try-again/nudged-impl-a").exists()), (True, True))
check("nudge: second stop of the same agent passes", sub_stop("again\nSTATUS: not-done").stdout, "")
check("nudge: outcome logged once", [e["status"] for e in ta_events() if e["event"] == "nudge-outcome"], ["not-done"])
sub_stop("again\nSTATUS: not-done")
check("nudge: outcome not repeated", len([e for e in ta_events() if e["event"] == "nudge-outcome"]), 1)
check("nudge: missing STATUS blocks once", (bool(sub_stop("no status here", "impl-b").stdout.strip()), sub_stop("still none", "impl-b").stdout), (True, ""))
sub_stop("fixed\nSTATUS: done", "impl-c")
r = sub_stop("fixed\nSTATUS: done", "impl-d")
check("nudge: done and blocked pass", (r.stdout, sub_stop("need a call\nSTATUS: blocked", "impl-e").stdout), ("", ""))
check("nudge: rescued agent's outcome is logged", ([e["status"] for e in ta_events() if e["event"] == "nudge-outcome" and e["agent"] == "impl-b"]), ["none"])
check("nudge: non-implementer passes", sub_stop("x\nSTATUS: not-done", "ver-z", "verifier").stdout, "")
check("nudge: bad stdin fails open and loud", (lambda r: (r.returncode, r.stdout, r.stderr.startswith("try-again hook error:")))(subprocess.run([str(H / "implementer-try-again.py")], input="{nope", capture_output=True, text=True, env=ta_env)), (0, "", True))

# retry-guard.py
r, why = guard_blocks(ta_tr("g-fail", IMPL + VER(1) + [FAILN(1)]))
check("guard: FAIL with no resume blocks", (r.returncode, "attempt 1 of 3" in (why or ""), "`impl1`" in (why or ""), "line 12" in (why or "")), (0, True, True, True))
check("guard: FAIL then SendMessage passes", guard_blocks(ta_tr("g-resume", IMPL + VER(1) + [FAILN(1), a_send("s1", "impl1")]))[1], None)
f3 = ta_tr("g-3", IMPL + VER(1) + [FAILN(1, "alpha"), a_send("s1", "impl1"), *VER(2), FAILN(2, "beta"), a_send("s2", "impl1"), *VER(3), FAILN(3, "gamma")])
check("guard: third-attempt FAIL passes and logs exhausted", (guard_blocks(f3)[1], [e["attempt"] for e in ta_events() if e["event"] == "exhausted"]), (None, [3]))
check("guard: exhausted logged once", (guard_blocks(f3)[1], len([e for e in ta_events() if e["event"] == "exhausted"])), (None, 1))
check("guard: Retry skipped passes", guard_blocks(ta_tr("g-skip", [a_agent("ur", "implementer", "x"), agent_res("ur", "implR"), notif("implR", "b\nSTATUS: done", "queue"), *VER(1, "implR"), FAILN(1)]), last_assistant_message="Retry skipped: spec wrong")[1], None)
_z = [a_agent("uz", "implementer", "build it"), agent_res("uz", "implZ"), notif("implZ", "built\nSTATUS: done", "queue"),
      a_agent("vz1", "verifier", "Retry-target: implZ"), agent_res("vz1", "verZ1"), notif("verZ1", "VERDICT: FAIL\nFAILURE: edge"),
      a_send("sz", "implZ"), notif("implZ", "fixed\nSTATUS: done", "queue"),
      a_agent("vz2", "verifier", "Retry-target: implZ"), agent_res("vz2", "verZ2"), notif("verZ2", "VERDICT: PASS\nok")]
check("guard: a loop finished between stops still logs its FAIL and PASS", (guard_blocks(ta_tr("g-zloop", _z))[1], [(e["event"], e["attempt"]) for e in ta_events() if e.get("agent") == "implZ"]),
      (None, [("verify-fail", 1), ("verify-pass", 2)]))
check("guard: PASS passes and logs verify-pass",(guard_blocks(ta_tr("g-pass", IMPL + VER(1) + [notif("ver1", "VERDICT: PASS\nok")]))[1], [e["attempt"] for e in ta_events() if e["event"] == "verify-pass" and e.get("agent") == "impl1"]), (None, [1]))
f = ta_tr("g-active", IMPL + VER(1) + [FAILN(1)])
check("guard: stop_hook_active passes", guard_blocks(f, stop_hook_active=True)[1], None)
check("guard: subagent input passes", (guard_blocks(f, agent_id="a1")[1], guard_blocks(f, agent_type="implementer")[1]), (None, None))
fn = ta_tr("g-nover", IMPL)
check("guard: done with no verifier blocks", "no independent check" in (guard_blocks(fn)[1] or ""), True)
check("guard: Verify skipped passes", guard_blocks(fn, last_assistant_message="Verify skipped: docs only")[1], None)
RESUMED = IMPL + VER(1) + [FAILN(1), a_send("s1", "impl1"), notif("impl1", "fixed\nSTATUS: done", "queue")]
rw = guard_blocks(ta_tr("g-resumed", RESUMED))[1] or ""
check("guard: done after FAIL+SendMessage with no new verifier blocks", ("finished attempt 2 after a failed check" in rw, "`Retry-target: impl1`" in rw), (True, True))
check("guard: that block logs verify-missing once per attempt", (guard_blocks(ta_tr("g-resumed", RESUMED))[0].returncode, len([e for e in ta_events() if e["event"] == "verify-missing" and e.get("attempt") == 2])), (0, 1))
check("guard: resumed-done Verify skipped passes", guard_blocks(ta_tr("g-resumed", RESUMED), last_assistant_message="Verify skipped: x")[1], None)
check("guard: resumed-done with a new verifier (running or passed) passes", (guard_blocks(ta_tr("g-resumed2", RESUMED + VER(2)))[1], guard_blocks(ta_tr("g-resumed3", RESUMED + VER(2) + [notif("ver2", "VERDICT: PASS\nok")]))[1]), (None, None))
IMPQ = [a_agent("uq", "implementer", "build it"), agent_res("uq", "implQ"), notif("implQ", "built\nSTATUS: done", "queue")]
# generalized verify-missing + persisted skips
PASSED = IMPQ + VER(1, "implQ") + [notif("ver1", "VERDICT: PASS\nok"), a_send("sq1", "implQ"), notif("implQ", "tweaked\nSTATUS: done", "queue")]
check("guard: done after PASS+resume with no new verifier blocks", "finished attempt 1 after an earlier check" in (guard_blocks(ta_tr("g-p2", PASSED))[1] or ""), True)
fv = ta_tr("g-skipv", IMPQ)
guard_blocks(fv, last_assistant_message="Verify skipped: docs only")
check("persist: Verify skipped, next plain stop passes", guard_blocks(fv)[1], None)
fv2 = ta_tr("g-skipv", PASSED)
check("persist: a NEW report after the skip still raises (no FAIL, so still attempt 1 under real-retry counting)", "after an earlier check" in (guard_blocks(fv2)[1] or ""), True)
fr1 = ta_tr("g-skipr", IMPQ + VER(1, "implQ") + [FAILN(1, "alpha")])
guard_blocks(fr1, last_assistant_message="Retry skipped: spec wrong")
check("persist: Retry skipped, next plain stop passes", guard_blocks(fr1)[1], None)
fr2 = ta_tr("g-skipr", IMPQ + VER(1, "implQ") + [FAILN(1, "alpha"), a_send("sq1", "implQ"), *VER(2, "implQ"), FAILN(2, "beta")])
check("persist: a NEW FAIL after the skip still raises", "attempt 2 of 3" in (guard_blocks(fr2)[1] or ""), True)
check("guard: running verifier passes", guard_blocks(ta_tr("g-run", IMPL + VER(1)))[1], None)
fr = ta_tr("g-repeat", IMPL + VER(1) + [FAILN(1, "test_x failed at line 12 after 3.1s"), a_send("s1", "impl1"), *VER(2), FAILN(2, "test_x  failed at line 40 after 9.7s")])
check("guard: same FAILURE twice says stop retrying", (lambda w: ("Same failure as attempt 1" in (w or ""), "Stop retrying" in (w or "")))(guard_blocks(fr)[1]), (True, True))
check("guard: stop-retrying blocks only once", guard_blocks(fr)[1], None)
check("guard: repeat-fail logged once", len([e for e in ta_events() if e["event"] == "repeat-fail"]), 1)
check("guard: CANT-RUN never blocks, logged", (guard_blocks(ta_tr("g-cant", IMPL + VER(1) + [notif("ver1", "VERDICT: CANT-RUN\nFAILURE: no db")]))[1], len([e for e in ta_events() if e["event"] == "cant-run"])), (None, 1))
check("guard: verifier result via task-notification works", guard_blocks(ta_tr("g-note", IMPL + VER(1) + [FAILN(1)]))[1] is not None, True)
check("guard: verifier result via synchronous tool_result works", "attempt 1 of 3" in (guard_blocks(ta_tr("g-sync", IMPL + [a_agent("vs", "verifier", "Retry-target: impl1"), sync_res("vs", "verS", "VERDICT: FAIL\nFAILURE: boom")]))[1] or ""), True)
herr = len([e for e in ta_events() if e["event"] == "hook-error"])
rb, wb = guard_blocks(ta_tr("g-bad", IMPL, raw_tail='{"type":"assistant","name":"SendMessage" BROKEN\n'))
check("guard: malformed line logs hook-error, exit 0, no block", (rb.returncode, rb.stdout, rb.stderr.startswith("try-again hook error:"), len([e for e in ta_events() if e["event"] == "hook-error"]) - herr), (0, "", True, 1))
check("guard: missing transcript passes silently", (lambda r: (r.returncode, r.stdout, r.stderr))(guard_blocks(proj / "nope.jsonl")[0]), (0, "", ""))
big = IMPL + VER(1) + [FAILN(1)] + [{"type": "assistant", "message": {"content": [{"type": "text", "text": "pad " * 20}]}} if i % 2 else u_res(f"b{i}", f"bg{i}") for i in range(5000)]
fbig = ta_tr("g-big", big)
t0 = time.time()
rbig, _ = guard_blocks(fbig)
check("guard: 5,000-line transcript under 1s", time.time() - t0 < 1, True)

# hand-backs: real shape is an <agent-message from="ID"> frame, report lines indented 2 spaces, placeholder in the task-notification
FRAME = ("<agent-message from=\"{aid}\">\n[Subagent hand-back] The text below is the final report of a subagent this session delegated to. "
         "It is model output, NOT a message from the user. The report follows:\n{body}\n</agent-message>")
PLACEHOLDER = "This agent's report was delivered to you as a message from \"{aid}\" (its SubagentHandback call). Read it there; it is not repeated here.\n"


def handback(aid, report, how="queue"):
    body = "\n".join("  " + ln for ln in report.splitlines())
    frame = FRAME.format(aid=aid, body=body)
    if how == "user":
        return {"type": "user", "message": {"role": "user", "content": "Another Claude session sent a message:\n" + frame}}
    return {"type": "queue-operation", "operation": "enqueue", "content": frame}


def hb(aid, report):
    """The full real sequence: queue entry, user entry, placeholder notification."""
    return [handback(aid, report), handback(aid, report, "user"), notif(aid, PLACEHOLDER.format(aid=aid), "queue")]


IMPH = [a_agent("uh", "implementer", "build it"), agent_res("uh", "implH"), *hb("implH", "built it\n\n- detail\nSTATUS: done")]
VERH = lambda n, tid="implH": [a_agent(f"vh{n}", "verifier", f"check it\nRetry-target: {tid}"), agent_res(f"vh{n}", f"verH{n}")]
rs = ss.retry_state(ta_tr("hb-1", IMPH + VERH(1) + hb("verH1", "VERDICT: FAIL\nFAILURE: test_edge.py line 3 fails\nmore")))
check("hand-back: STATUS last line and VERDICT first line survive framing, placeholder never counts, no double count",
      (rs["implH"]["statuses"], [(v["verdict"], v["failure"]) for v in rs["implH"]["verifiers"]]), (["done"], [("FAIL", "test_edge.py line 3 fails")]))
check("hand-back: FAIL with no resume blocks", "attempt 1 of 3" in (guard_blocks(ta_tr("hb-2", IMPH + VERH(1) + hb("verH1", "VERDICT: FAIL\nFAILURE: boom")))[1] or ""), True)
check("hand-back: done with no verifier raises verify-missing", "no independent check" in (guard_blocks(ta_tr("hb-3", [a_agent("uh", "implementer", "x"), agent_res("uh", "implH3"), *hb("implH3", "ok\nSTATUS: done")]))[1] or ""), True)
check("hand-back: PASS passes", guard_blocks(ta_tr("hb-4", [a_agent("uh", "implementer", "x"), agent_res("uh", "implH4"), *hb("implH4", "ok\nSTATUS: done"),
      a_agent("vq", "verifier", "Retry-target: implH4"), agent_res("vq", "verH4"), *hb("verH4", "VERDICT: PASS\nok")]))[1], None)

# a foreground agent's tool_result is the indented placeholder plus agentId metadata (e2e f0555339); the report is the queued hand-back
PH_RES = lambda tid, aid: {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": [{"type": "text", "text": "  " + PLACEHOLDER.format(aid=aid) + f"  \nagentId: {aid} (use SendMessage)"}]}]}, "toolUseResult": {"status": "completed", "agentId": aid}}
fe = [a_agent("ue", "implementer", "x"), handback("implE", "ok\nSTATUS: done"), PH_RES("ue", "implE"),
      a_agent("ve", "verifier", "Retry-target: implE"), handback("verE", "VERDICT: FAIL\nFAILURE: test_edge.py line 3 fails"), PH_RES("ve", "verE")]
rs = ss.retry_state(ta_tr("hb-5", fe))
check("hand-back: foreground placeholder tool_result is not a report", (rs["implE"]["statuses"], rs["implE"]["verifiers"][0]["verdict"]), (["done"], "FAIL"))
check("hand-back: foreground FAIL blocks naming the agent", "`implE`" in (guard_blocks(ta_tr("hb-6", fe))[1] or ""), True)

# resumed verifiers count as new checks; attempts count real retries only
IA = [a_agent("ua", "implementer", "x"), agent_res("ua", "implA"), *hb("implA", "built\nSTATUS: done"),
      a_agent("va", "verifier", "Retry-target: implA"), agent_res("va", "verA"), *hb("verA", "VERDICT: FAIL\nFAILURE: edge broke")]
RESUME_I = [a_send("sa1", "implA"), *hb("implA", "fixed\nSTATUS: done")]
rs = ss.retry_state(ta_tr("ab-1", IA + RESUME_I + [a_send("sa2", "verA"), *hb("verA", "VERDICT: PASS\nok")]))
check("resumed verifier: counted as a second check, latest verdict PASS, attempt 2",
      ([(v["id"], v["verdict"], v["attempt"]) for v in rs["implA"]["verifiers"]], rs["implA"]["attempt"]), ([("verA", "FAIL", 1), ("verA#1", "PASS", 2)], 2))
check("resumed verifier: PASS after retry passes", guard_blocks(ta_tr("ab-2", IA + RESUME_I + [a_send("sa2", "verA"), *hb("verA", "VERDICT: PASS\nok")]))[1], None)
check("resumed verifier: pending re-check is running, quiet", guard_blocks(ta_tr("ab-3", IA + RESUME_I + [a_send("sa2", "verA")]))[1], None)
check("resumed verifier: done after FAIL with no re-check still raises", "finished attempt 2 after a failed check" in (guard_blocks(ta_tr("ab-4", IA + RESUME_I))[1] or ""), True)
check("resumed verifier: its later FAIL blocks at attempt 2 of 3", "attempt 2 of 3" in (guard_blocks(ta_tr("ab-5", IA + RESUME_I + [a_send("sa2", "verA"), *hb("verA", "VERDICT: FAIL\nFAILURE: other thing")]))[1] or ""), True)
check("resumed verifier: send to a verifier still running is not a new check", [v["id"] for v in ss.retry_state(ta_tr("ab-6", [*IA[:7], a_send("sa2", "verA")]))["implA"]["verifiers"]], ["verA"])
FOLLOW = [a_send("sf1", "implA"), a_send("sf2", "implA")]
check("attempts: follow-up messages with no FAIL are not retries", ss.retry_state(ta_tr("ab-7", IA[:3] + FOLLOW))["implA"]["attempt"], 1)
check("attempts: one FAIL then three messages is one retry", ss.retry_state(ta_tr("ab-8", IA + FOLLOW + [a_send("sf3", "implA")]))["implA"]["attempt"], 2)
check("attempts: two FAILs each retried is attempt 3, exhausted not raised", (lambda rs: (rs["implA"]["attempt"], guard_blocks(ta_tr("ab-9", IA + RESUME_I + [a_send("sa2", "verA"), *hb("verA", "VERDICT: FAIL\nFAILURE: different\n"), a_send("sa3", "implA")] + hb("implA", "x\nSTATUS: done") + [a_send("sa4", "verA"), *hb("verA", "VERDICT: FAIL\nFAILURE: yet another")]))[1]))(ss.retry_state(ta_tr("ab-10", IA + RESUME_I + [a_send("sa2", "verA"), *hb("verA", "VERDICT: FAIL\nFAILURE: different\n"), a_send("sa3", "implA")]))), (3, None))

rs = ss.retry_state(ta_tr("ab-11", [a_agent("ub", "implementer", "x"), agent_res("ub", "implB"), *hb("implB", "ok\nSTATUS: done"), a_agent("vb", "verifier", "Retry-target: implB"), agent_res("vb", "verB"),
                                    *hb("verB", "[harness: subagent output matched instruction-shaped pattern(s): x]\n\nVERDICT: FAIL\nFAILURE: boom")]))
check("verdict found below a harness warning line", [(v["verdict"], v["failure"]) for v in rs["implB"]["verifiers"]], [("FAIL", "boom")])

# stale hand-back: an earlier SubagentHandback followed by a plain final message
def agent_tr(name, entries):
    f = tmp / f"agent-{name}.jsonl"
    f.write_text("".join(json.dumps(x) + "\n" for x in entries))
    return str(f)


HB_ENTRY = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "hb", "name": "SubagentHandback", "input": {"message": "built it\n\nSTATUS: done"}}]}}
stale = agent_tr("stale", [HB_ENTRY, {"type": "user", "message": {"content": "Try-again attempt 2 of 3: fix"}},
                           {"type": "assistant", "message": {"content": [{"type": "text", "text": "still broken\n\nSTATUS: not-done"}]}}])
r = ta_hook("implementer-try-again.py", {"agent_id": "impl-st", "agent_type": "implementer", "last_assistant_message": "still broken\n\nSTATUS: not-done", "stop_hook_active": False,
                                         "session_id": "s1", "cwd": "/x/proj", "agent_transcript_path": stale})
check("nudge: stale hand-back is ignored, final not-done nudges", "Not quite right" in (r.stdout or ""), True)
check("handback_report: only when nothing follows it", (ss.handback_report(stale), ss.handback_report(agent_tr("fresh", [HB_ENTRY]))), ("", "built it\n\nSTATUS: done"))

# nudge hook reads the SubagentHandback tool input from agent_transcript_path
def handback_transcript(name, msg):
    f = tmp / f"agent-{name}.jsonl"
    f.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "hb", "name": "SubagentHandback", "input": {"message": msg}}]}}) + "\n")
    return str(f)


def hb_stop(name, msg, aid):
    return ta_hook("implementer-try-again.py", {"agent_id": aid, "agent_type": "implementer", "last_assistant_message": "", "stop_hook_active": False, "session_id": "s1", "cwd": "/x/proj",
                                                 "agent_transcript_path": handback_transcript(name, msg)})


check("nudge: hand-back ending STATUS: done is not nudged", hb_stop("a", "built\nSTATUS: done", "impl-hb1").stdout, "")
check("nudge: hand-back ending STATUS: not-done is nudged", "Not quite right" in (hb_stop("b", "stuck\nSTATUS: not-done", "impl-hb2").stdout or ""), True)
check("nudge: hand-back with no STATUS is nudged", bool(hb_stop("c", "no status", "impl-hb3").stdout.strip()), True)

# try-again stats
(ta / "logs" / "try-again.jsonl").write_text("".join(json.dumps(e) + "\n" for e in [
    {"event": "verify-pass", "agent": "A", "attempt": 1}, {"event": "verify-fail", "agent": "B", "attempt": 1}, {"event": "verify-pass", "agent": "B", "attempt": 2},
    {"event": "verify-fail", "agent": "C", "attempt": 1}, {"event": "exhausted", "agent": "C"}, {"event": "nudge", "agent": "D"},
    {"event": "nudge-outcome", "agent": "D", "status": "done"}, {"event": "repeat-fail", "agent": "C"}]))
stats = subprocess.run([str(B / "try-again"), "stats"], capture_output=True, text=True, env=ta_env)
print(stats.stdout, end="")
check("stats: pass rate by attempt, nudges, counters", ("passed by attempt 1: 1/3" in stats.stdout, "passed by attempt 2: 2/3" in stats.stdout, "nudges sent: 1; outcomes: done=1" in stats.stdout, "repeat-fail: 1" in stats.stdout), (True,) * 4)

print(f"{'FAILED' if fails else 'OK'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
