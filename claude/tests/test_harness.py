"""Behaviour tests for the Claude Code harness scripts (~/.claude/bin/your-turn, session-state).

Run: python3 -I ~/Dev/agent-tmux-harness/claude/tests/test_harness.py   (harness.sh capture runs it first)
Everything happens in a throwaway config dir; the live ~/.claude and ~/.claude-work are never touched.
"""
import json, os, shutil, subprocess, sys, tempfile, time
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

# --- try-again loop: retry_state, retry-guard.py, try-again stats
H = B.parent / "hooks"
WD = str(Path(__file__).resolve().parent)  # a real, non-temp dir: guard tests need their fake source paths to have an existing parent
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

# retry-guard.py
r, why = guard_blocks(ta_tr("g-fail", IMPL + VER(1) + [FAILN(1)]))
check("guard: FAIL with no resume blocks", (r.returncode, "attempt 1 of 3" in (why or ""), "`impl1`" in (why or ""), "line 12" in (why or "")), (0, True, True, True))
check("guard: FAIL then SendMessage passes", guard_blocks(ta_tr("g-resume", IMPL + VER(1) + [FAILN(1), a_send("s1", "impl1")]))[1], None)
f3 = ta_tr("g-3", IMPL + VER(1) + [FAILN(1, "alpha"), a_send("s1", "impl1"), *VER(2), FAILN(2, "beta"), a_send("s2", "impl1"), *VER(3), FAILN(3, "gamma")])
check("guard: third-attempt FAIL passes and logs exhausted", (guard_blocks(f3)[1], [e["attempt"] for e in ta_events() if e["event"] == "exhausted"]), (None, [3]))
check("guard: exhausted logged once", (guard_blocks(f3)[1], len([e for e in ta_events() if e["event"] == "exhausted"])), (None, 1))
check("guard: Retry skipped passes", guard_blocks(ta_tr("g-skip", [a_agent("ur", "implementer", "x"), agent_res("ur", "implR"), notif("implR", "b\nSTATUS: done", "queue"), *VER(1, "implR"), FAILN(1)]), last_assistant_message="Retry skipped: spec wrong. test_x failed at line 12")[1], None)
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
check("guard: Verify skipped does NOT stop the block (no waiver)", "no independent check" in (guard_blocks(fn, last_assistant_message="Verify skipped: docs only")[1] or ""), True)
RESUMED = IMPL + VER(1) + [FAILN(1), a_send("s1", "impl1"), notif("impl1", "fixed\nSTATUS: done", "queue")]
rw = guard_blocks(ta_tr("g-resumed", RESUMED))[1] or ""
check("guard: done after FAIL+SendMessage with no new verifier blocks", ("finished attempt 2 after a failed check" in rw, "`Retry-target: impl1`" in rw), (True, True))
check("guard: that block logs verify-missing once per attempt", (guard_blocks(ta_tr("g-resumed", RESUMED))[0].returncode, len([e for e in ta_events() if e["event"] == "verify-missing" and e.get("attempt") == 2])), (0, 1))
check("guard: resumed-done Verify skipped does NOT stop the block", "finished attempt 2" in (guard_blocks(ta_tr("g-resumed", RESUMED), last_assistant_message="Verify skipped: x")[1] or ""), True)
check("guard: resumed-done with a new verifier (running or passed) passes", (guard_blocks(ta_tr("g-resumed2", RESUMED + VER(2)))[1], guard_blocks(ta_tr("g-resumed3", RESUMED + VER(2) + [notif("ver2", "VERDICT: PASS\nok")]))[1]), (None, None))
IMPQ = [a_agent("uq", "implementer", "build it"), agent_res("uq", "implQ"), notif("implQ", "built\nSTATUS: done", "queue")]
# generalized verify-missing + persisted skips
PASSED = IMPQ + VER(1, "implQ") + [notif("ver1", "VERDICT: PASS\nok"), a_send("sq1", "implQ"), notif("implQ", "tweaked\nSTATUS: done", "queue")]
check("guard: done after PASS+resume with no new verifier blocks", "finished attempt 1 after an earlier check" in (guard_blocks(ta_tr("g-p2", PASSED))[1] or ""), True)
fv = ta_tr("g-skipv", IMPQ)
guard_blocks(fv, last_assistant_message="Verify skipped: docs only")
check("persist: Verify skipped is not remembered, next plain stop still blocks; second consecutive stop passes",
      ("no independent check" in (guard_blocks(fv)[1] or ""), guard_blocks(fv, stop_hook_active=True)[1]), (True, None))
fr1 = ta_tr("g-skipr", IMPQ + VER(1, "implQ") + [FAILN(1, "alpha")])
guard_blocks(fr1, last_assistant_message="Retry skipped: spec wrong (alpha)")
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

# main-session code/UI edits and the pseudo-target `main`
ED = lambda path: {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "ed" + path, "name": "Edit", "input": {"file_path": path, "old_string": "a", "new_string": "b"}}]}}
WR = lambda path: {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "wr" + path, "name": "Write", "input": {"file_path": path, "content": "x"}}]}}
BS = lambda cmd: {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "bs" + cmd[:9], "name": "Bash", "input": {"command": cmd}}]}}
VM = lambda n: [a_agent(f"vm{n}", "verifier", "Retry-target: main"), agent_res(f"vm{n}", f"verM{n}")]
FM = lambda n, line="boom": hb(f"verM{n}", f"VERDICT: FAIL\nFAILURE: {line}")
PM = lambda n: hb(f"verM{n}", "VERDICT: PASS\nok")
mg = lambda name, entries, **kw: guard_blocks(ta_tr(name, entries), **kw)[1]
why = mg("m-1", [ED(WD + "/main.py"), WR(WD + "/b.py")]) or ""
check("main: Edit/Write of code with no check blocks, names paths and Retry-target: main",
      (WD + "/main.py" in why, WD + "/b.py" in why, "`Retry-target: main`" in why, "UI files" in why), (True, True, True, False))
check("main: UI file adds the rendered-result requirement", "screenshot at desktop and 390px width" in (mg("m-2", [WR(WD + "/index.html")]) or ""), True)
check("main: docs, memory, plans, scratchpad, tmp and CLAUDE.md edits do not trigger",
      mg("m-3", [ED(WD + "/README.md"), ED("/Users/x/.claude/plans/p.md"), ED("/Users/x/.claude/projects/-p/memory/n.md"), WR("/Users/x/.claude/projects/-p/memory/n.json"),
                 WR("/tmp/claude-501/s/scratchpad/t.py"), WR("/private/var/folders/ab/T/tmp.AbCd1234/x.py"), WR(WD + "/notes.txt")]), None)
check("main: sed -i on a .py triggers", "x.py" in (mg("m-4", [BS(f"cd {WD} && sed -i '' 's/a/b/' x.py")]) or ""), True)
check("main: echo > /dev/null, sed -n, redirect to tmp do not trigger", mg("m-5", [BS("echo x > /dev/null"), BS("sed -n '1,3p' a.py"), BS("ls 2>&1 | head > /dev/null"), BS("cat <<'EOF' > /tmp/claude-501/scratchpad/h.py\nx > 3\nEOF")]), None)
check("main: a redirect through a VAR assigned to a tmp dir is resolved and ignored; an unknown $VAR counts", (mg("m-5b", [BS("S=/private/tmp/x/scratchpad; echo hi > $S/a.py")]), "$UNK/a.py" in (mg("m-5c", [BS("echo hi > $UNK/a.py")]) or "")), (None, True))
check("main: unknown Bash write (git apply) fails closed", "?" in (mg("m-6", [BS("git apply fix.diff")]) or ""), True)
check("main: a verifier launched after the edit (running) is quiet", mg("m-7", [ED(WD + "/a.py"), *VM(1)]), None)
check("main: PASS after the edit passes", mg("m-8", [ED(WD + "/a.py"), *VM(2), *PM(2)]), None)
check("main: edit after the check was launched blocks again", "no independent check" in (mg("m-9", [ED(WD + "/a.py"), *VM(3), *PM(3), ED(WD + "/b.py")]) or ""), True)
check("main: FAIL with no edit after blocks (attempt 1 of 3)", (lambda w: ("Verifier failed your own change (attempt 1 of 3): boom" in w, "Retry-target: main" in w))(mg("m-10", [ED(WD + "/a.py"), *VM(4), *FM(4)]) or ""), (True, True))
check("main: FAIL, then a main edit, then a main PASS passes", mg("m-11", [ED(WD + "/a.py"), *VM(5), *FM(5), ED(WD + "/a.py"), *VM(6), *PM(6)]), None)
check("main: FAIL then an edit with no new check blocks as unverified", "no independent check" in (mg("m-12", [ED(WD + "/a.py"), *VM(7), *FM(7), ED(WD + "/a.py")]) or ""), True)
check("main: same FAILURE twice says stop retrying, once", (lambda e, a, b: ("Same failure as attempt 1 for your own change" in (a or ""), b))(0, mg("m-13", [ED(WD + "/a.py"), *VM(8), *FM(8, "x line 3"), ED(WD + "/a.py"), *VM(9), *FM(9, "x line 9")]),
      mg("m-13", [ED(WD + "/a.py"), *VM(8), *FM(8, "x line 3"), ED(WD + "/a.py"), *VM(9), *FM(9, "x line 9")])), (True, None))
check("main: third FAIL is exhausted, no block", mg("m-14", [ED(WD + "/a.py"), *VM(10), *FM(10, "p"), ED(WD + "/a.py"), *VM(11), *FM(11, "q"), ED(WD + "/a.py"), *VM(12), *FM(12, "r")]), None)
check("main: CANT-RUN never blocks", mg("m-15", [ED(WD + "/a.py"), *VM(13), *hb("verM13", "VERDICT: CANT-RUN\nFAILURE: no db")]), None)
fmr = [ED(WD + "/a.py"), *VM(14), *FM(14, "zzz")]
check("main: Retry skipped passes", mg("m-16", fmr, last_assistant_message="Retry skipped: spec is wrong, not the code\nbye zzz"), None)
check("main: Retry skipped logs reason once", [(e["agent"], e["reason"]) for e in ta_events() if e["event"] == "retry-skipped" and e["agent"] == "main"], [("main", "spec is wrong, not the code bye zzz")])
mg("m-16", fmr, last_assistant_message="Retry skipped: again")
check("main: retry-skipped not logged twice", len([e for e in ta_events() if e["event"] == "retry-skipped" and e["agent"] == "main"]), 1)
check("main: Verify skipped does not waive main-unverified", "no independent check" in (mg("m-17", [ED(WD + "/zz.py")], last_assistant_message="Verify skipped: tiny") or ""), True)
check("main: main-unverified and main verdicts are logged", ({e["event"] for e in ta_events() if e.get("agent") == "main"} >= {"main-unverified", "verify-fail", "verify-pass", "cant-run"}), True)

# interpreter writes and relative paths
PYW = "python3 -I - <<'X'\nimport json\np='/w/settings.py'\nd=json.load(open(p))\njson.dump(d,open(p,'w'))\nX"
check("interp: python heredoc json.dump to a literal path counts, with that path", WD + "/settings.py" in (mg("i-1", [BS(PYW.replace("/w/", WD + "/"))]) or ""), True)
check("interp: read-only python -c json.load does not count", mg("i-2", [BS("python3 -I -c \"import json;print(json.load(open('/w/cfg/settings.json')))\"")]), None)
check("interp: json.dump to a scratchpad path does not count", mg("i-3", [BS("python3 - <<'X'\nimport json\njson.dump({}, open('/tmp/claude-501/s/scratchpad/x.json','w'))\nX")]), None)
check("interp: write with no visible path is unknown (?)", "?" in (mg("i-4", [BS("python3 - <<'X'\nfrom pathlib import Path\nPath(sys.argv[1]).write_text('x')\nX")]) or ""), True)
check("interp: sys.argv path on the command line is used", WD + "/out.py" in (mg("i-5", [BS(f"python3 - {WD}/out.py <<'X'\nopen(sys.argv[1],'w').write('x')\nX")]) or ""), True)
check("interp: node writeFileSync counts, node console.log does not", ("a.js" in (mg("i-6", [BS("node -e \"require('fs').writeFileSync('a.js','x')\"")]) or ""), mg("i-7", [BS("node -e \"console.log(1)\"")])), (True, None))
check("interp: a doc written by python is ignored", mg("i-8", [BS("python3 - <<'X'\nopen('/w/NOTES.md','w').write('x')\nX")]), None)
check("interp: the -c body is never taken for a path; $HOME resolves", (mg("i-9", [BS("python3 -c \"import json;open('/w/a/b.json','w')\"")]) or "").count("import"), 0)
CWDED = lambda e, cwd: {**e, "cwd": cwd}
check("relative: Edit/sed -i resolve against the entry's cwd and dedupe with the absolute path",
      (lambda w: (w.count(WD + "/test_harness.py"), "(+" in w))(mg("r-1", [CWDED(BS("sed -i s/a/b/ test_harness.py"), WD + "/proj"), CWDED(ED(WD + "/test_harness.py"), WD + "/proj")]) or ""), (1, False))
check("relative: an earlier cd <abs> in the same command wins over the cwd", WD + "/x.py" in (mg("r-2", [CWDED(BS(f"cd {WD} && sed -i s/a/b/ x.py"), WD + "/proj")]) or ""), True)
check("relative: a relative doc/scratch path stays excluded after resolving", mg("r-3", [CWDED(BS("echo x > notes.md"), WD + "/proj"), CWDED(BS("echo x > out.py"), "/tmp/claude-501/scratchpad")]), None)

# observed-change detection: parser fallbacks, read-only allowlist, exclusions, write-watch.py
W = lambda c, cwd="/w": ss.tool_writes("Bash", {"command": c}, cwd)
for cmd, want in [("cp a.py b.py", "/w/b.py"), ("mv a.py b.py", "/w/a.py"), ("sh -c 'echo x > lib.py'", "/w/lib.py"), ("git checkout -- a.py", "/w/a.py"), ("git restore a.py", "/w/a.py"),
                  ("git stash pop", "?"), ("git merge x", "?"), ("git pull", "?"), ("git reset --hard", "?"), ("git rebase main", "?"), ("git checkout main", "?"), ("curl -o f.js http://x", "/w/f.js"),
                  ("wget -O g.js http://x", "/w/g.js"), ("touch t.py", "/w/t.py"), ("rm r.py", "/w/r.py"), ("black a.py", "/w/a.py"), ("prettier --write x.css", "/w/x.css"),
                  ("bash fix.sh", "?"), ("ruff format x.py", "/w/x.py"), ("dd if=a of=out.bin", "/w/out.bin"), ("gofmt -w m.go", "/w/m.go"), ("clang-format -i k.c", "/w/k.c"),
                  ("ln -s a.py link.py", "/w/link.py"), ("install -m 755 a.sh /w/bin/a.sh", "/w/bin/a.sh"), ("sudo rm -f z.py", "/w/z.py")]:
    check(f"parser: `{cmd}` is a write", want in W(cmd), True)
for cmd in ["git status", "git log -3", "git branch", "prettier --check x.css", "ruff check .", "black --check a.py", "gofmt a.go", "curl http://x", "grep rm file.py", "git checkout -b feature", "git stash list"]:
    check(f"parser: `{cmd}` is not a write", W(cmd), [])
for cmd, want in [("cat a | grep b; git diff | wc -l", True), ("ls -la && pwd", True), ("echo hi > /dev/null", True), ("find . -name '*.py'", True), ("[ -f a.py ] && echo yes", True),
                  ("echo hi > out.txt", False), ("find . -name x -delete", False), ("find . -exec rm {} ;", False), ("cat a | tee b", False), ("git commit -m x", False), ("cp a b", False),
                  ("echo $(rm a)", False), ("ls `touch x`", False), ("python3 -c 'print(1)'", False), ("cd /w && grep -rn x . | head", True)]:
    check(f"read-only: `{cmd}` -> {want}", ss.is_read_only(cmd), want)
check("exclusions: only executable code counts; docs and config/data never do, a .py or .sh under hooks/ does",
      (ss.is_code("/p/SKILL.md"), ss.is_code("/p/CLAUDE.md"), ss.is_code("/p/skills/x/notes.md"), ss.is_code("/p/hooks/n.txt"), ss.is_code("/p/README.md"), ss.is_code("/p/n.txt"),
       ss.is_code("/p/settings.json"), ss.is_code("/p/a.yml"), ss.is_code("/p/a.toml"), ss.is_code("/p/a.PLIST"), ss.is_code("/p/uv.lock"), ss.is_code("/p/x.conf"),
       ss.is_code("/p/hooks/h.py"), ss.is_code("/p/hooks/h.sh"), ss.is_code("/p/bin/session-state")), (False,) * 12 + (True,) * 3)
check("exclusions: temp dirs are excluded unless the cwd lives in temp; scratchpad, memory, plans, /dev/null never count",
      (ss.is_code("/tmp/proj/lib.py"), ss.is_code("/private/var/folders/ab/T/proj/lib.py"), ss.is_code("/tmp/proj/lib.py", "/work"), ss.is_code("/tmp/proj/lib.py", "/tmp/proj"),
       ss.is_code("/private/var/folders/ab/T/proj/lib.py", "/var/folders/ab/T/proj"), ss.is_code("/tmp/c/scratchpad/lib.py", "/tmp/c"), ss.is_code("/dev/null"),
       ss.is_code("/Users/x/.claude/projects/-p/memory/a.py"), ss.is_code("/Users/x/.claude/plans/a.py")), (False, False, False, True, True, False, False, False, False))
check("exclusions: $TMPDIR writes are quiet from a normal cwd and count when the cwd is a TMPDIR project",
      (W("echo x > $TMPDIR/a.py", "/proj"), W("echo x > ${TMPDIR}/a.py", "/proj"), W("echo x > $TMPDIR/a.py", "/var/folders/ab/T/proj")), ([], [], ["$TMPDIR/a.py"]))
check("exclusions: mktemp-style dirs are excluded unless the session cwd is inside them",
      (ss.is_code("/var/folders/ab/T/tmp.AbCd1234/lib.py"), ss.is_code("/var/folders/ab/T/tmp.AbCd1234/lib.py", "/var/folders/ab/T/tmp.AbCd1234/sub"), ss.is_code("/tmp/tmp.XyZ12345/lib.py", "/work")), (False, True, False))
MKD = tmp / "tmp.GuardX99"
MKD.mkdir()
check("exclusions: guard counts a TMPDIR project when the entry cwd is inside it", "lib.py" in (mg("x-1", [CWDED(WR(f"{MKD}/lib.py"), str(MKD))]) or ""), True)
check("exclusions: guard ignores it when the cwd is elsewhere", mg("x-2", [CWDED(WR("/var/folders/ab/T/tmp.AbCd1234/lib.py"), "/work")]), None)

# unchanged copy / vanished tree: main-unverified paths that need no check
RG = Path(WD) / "_rg_scratch"
RG.mkdir()
(RG / "a.py").write_text("print(1)\n")
(RG / "b.py").write_text("print(1)\n")
(RG / "c.py").write_text("print(2)\n")
check("main: a copy with the same bytes as a verified file needs no new check", mg("cp-1", [ED(str(RG / "a.py")), *VM(20), ED(str(RG / "b.py"))]), None)
check("main: a copy with different bytes still blocks", "c.py" in (mg("cp-2", [ED(str(RG / "a.py")), *VM(21), ED(str(RG / "c.py"))]) or ""), True)
check("main: same bytes but the original was never verified still blocks", "b.py" in (mg("cp-3", [ED(str(RG / "a.py")), ED(str(RG / "b.py"))]) or ""), True)
check("main: a path whose directory is gone too (removed worktree) is dropped", mg("cp-4", [ED(str(RG / "gone-tree" / "src" / "x.py"))]), None)
check("main: a deleted file in a directory that still exists still blocks", "deleted.py" in (mg("cp-5", [ED(str(RG / "deleted.py"))]) or ""), True)
shutil.rmtree(RG)

# write-watch.py end to end on a throwaway git repo
repo = tmp / "wwrepo"
repo.mkdir()
G = lambda *a, cwd=None: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=cwd or repo, capture_output=True, text=True)
G("init", "-q")
(repo / "f.py").write_text("a\n")
(repo / "README.md").write_text("r\n")
(repo / "s.py").write_text("open('out.py', 'w').write('x')\n")
(repo / "fmt.py").write_text("open('f.py', 'a').write('# formatted\\n')\n")
G("add", "."); G("commit", "-qm", "init")
ww_n = [0]
ta.mkdir(parents=True, exist_ok=True)
(ta / "write-watch-roots").write_text("/nonexistent-watch-root\n")  # no watched non-git roots unless a test names some


def ww(cmd, cwd=None, agent=None, kind=None, session="wws"):
    """Pre hook, run the command for real, Post hook; return the observed paths (None when no event was written)."""
    ww_n[0] += 1
    base = {"session_id": session, "tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": f"tu{ww_n[0]}", "cwd": str(cwd or repo),
            **({"agent_id": agent, "agent_type": kind} if agent else {})}
    ta_hook("write-watch.py", {**base, "hook_event_name": "PreToolUse"})
    subprocess.run(cmd, shell=True, cwd=cwd or repo, capture_output=True)
    r = ta_hook("write-watch.py", {**base, "hook_event_name": "PostToolUse"})
    f = ta / "state/try-again" / f"writes-{session}.jsonl"
    evs = [json.loads(x) for x in f.read_text().splitlines() if f'"tu{ww_n[0]}"' in x] if f.exists() else []
    return (evs[-1]["paths"], evs[-1]["agent"]) if evs else None


R = str(repo.resolve())  # git reports real paths (/private/var on macOS)
check("write-watch: cp is observed", ww("cp f.py g.py"), ([R + "/g.py"], "main"))
check("write-watch: a script that writes is observed (only the new file)", ww("python3 s.py"), ([R + "/out.py"], "main"))
check("write-watch: a formatter-like script rewriting a tracked file is observed", ww("python3 fmt.py"), ([R + "/f.py"], "main"))
check("write-watch: git checkout -- f.py (change leaves git status) is observed", ww("git checkout -- f.py"), ([R + "/f.py"], "main"))
check("write-watch: a commit moves HEAD; files written in the command are listed, files already dirty before it are not (committing is not authoring)", ww("echo y > g2.py && git add -A && git -c user.email=t@t -c user.name=t commit -qm more"), ([R + "/g2.py"], "main"))
check("write-watch: docs are not code, a script is", ww("echo x >> README.md; echo y > s.sh"), ([R + "/s.sh"], "main"))
check("write-watch: a read-only command writes no event", ww("cat f.py | grep a; git status"), None)
check("write-watch: a command that changes nothing writes an empty event", ww("python3 -c pass"), ([], "main"))
plain = tmp / "plain"
plain.mkdir()
check("write-watch: not a git repo, nothing", ww("touch z.py", cwd=plain), None)
check("write-watch: subagent events carry agent id and type", ww("touch sub.py", agent="agX", kind="general-purpose"), ([R + "/sub.py"], "agX"))
mk = tmp / "tmp.AbCd1234"
mk.mkdir()
G("init", "-q", cwd=mk); (mk / "a.py").write_text("1\n"); G("add", ".", cwd=mk); G("commit", "-qm", "i", cwd=mk)
check("write-watch: a TMPDIR (mktemp-style) project counts when the cwd is inside it", ww("cp a.py b.py", cwd=mk), ([str(mk.resolve()) + "/b.py"], "main"))
check("write-watch: bad stdin fails open and loud", (lambda r: (r.returncode, r.stdout, r.stderr.startswith("try-again hook error:")))(subprocess.run([str(H / "write-watch.py")], input="{nope", capture_output=True, text=True, env=ta_env)), (0, "", True))

# issue #18: writes a command did not author (git moving HEAD, generated copies, another session's Edit)
def ww_repo(name):
    d = tmp / name
    d.mkdir()
    G("init", "-q", "-b", "main", cwd=d)
    (d / "a.py").write_text("a\n"); (d / "b.py").write_text("b\n")
    G("add", ".", cwd=d); G("commit", "-qm", "init", cwd=d)
    return d, str(d.resolve())


up, _ = ww_repo("wwup")
bare = tmp / "wwbare.git"
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
G("remote", "add", "origin", str(bare), cwd=up); G("push", "-q", "origin", "main", cwd=up)
clone2 = tmp / "wwclone2"
subprocess.run(["git", "clone", "-q", str(bare), str(clone2)])
(clone2 / "a.py").write_text("changed upstream\n"); (clone2 / "new.py").write_text("n\n")
G("add", ".", cwd=clone2); G("commit", "-qm", "upstream", cwd=clone2); G("push", "-q", "origin", "main", cwd=clone2)
check("write-watch: git pull (HEAD moves to commits on a remote-tracking ref) credits nothing", ww("git pull -q", cwd=up), ([], "main"))

lc, LC = ww_repo("wwlocal")
(lc / "a.py").write_text("dirty a\n"); (lc / "b.py").write_text("dirty b\n")
check("write-watch: git commit of files already dirty before the command credits nothing", ww("git -c user.email=t@t -c user.name=t commit -qam m", cwd=lc), ([], "main"))
check("write-watch: a local commit of a file edited in the same command is credited", ww("echo x >> a.py && git -c user.email=t@t -c user.name=t commit -qam m2", cwd=lc), ([LC + "/a.py"], "main"))
(lc / "b.py").write_text("dirty again\n")
check("write-watch: git checkout -- f (revert, HEAD unmoved) is still credited", ww("git checkout -- b.py", cwd=lc), ([LC + "/b.py"], "main"))

dl, DL = ww_repo("wwdel")
CM = "git -c user.email=t@t -c user.name=t commit -q"
check("write-watch: rm of a tracked file committed in the same command is credited", ww(f"rm a.py; {CM}am del", cwd=dl), ([DL + "/a.py"], "main"))
(dl / "b.py").unlink()
check("write-watch: a file deleted BEFORE the command and merely committed in it is not credited", ww(f"{CM}am del2", cwd=dl), ([], "main"))
(dl / "c.py").write_text("c\n"); G("add", ".", cwd=dl); G("commit", "-qm", "c", cwd=dl)
check("write-watch: git mv + commit credits the new name and the deleted old name", ww(f"git mv c.py d.py && {CM}m mv", cwd=dl), ([DL + "/c.py", DL + "/d.py"], "main"))

(lc / ".write-watch-ignore").write_text("# generated\ngen/**\n")
check("write-watch: paths matching .write-watch-ignore are dropped", ww("mkdir -p gen src && echo 1 > gen/x.py && echo 2 > src/y.py", cwd=lc), ([LC + "/src/y.py"], "main"))
(lc / ".write-watch-ignore").unlink()


def ww_edit(session, path, ts=None):
    ta_hook("write-watch.py", {"session_id": session, "tool_name": "Edit", "tool_input": {"file_path": str(path)}, "tool_use_id": "e" + session, "cwd": str(lc), "hook_event_name": "PostToolUse"})
    if ts is not None:  # backdate the record just written
        f = ta / "state/try-again/edits.jsonl"
        L = f.read_text().splitlines()
        r = json.loads(L[-1]); r["ts"] = ts
        f.write_text("".join(x + "\n" for x in L[:-1] + [json.dumps(r)]))


def ww_mid(cmd, edits):
    """Like ww, but run `edits` (a callable) between the command's Pre and Post."""
    ww_n[0] += 1
    base = {"session_id": "wsx", "tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": f"tu{ww_n[0]}", "cwd": str(lc)}
    ta_hook("write-watch.py", {**base, "hook_event_name": "PreToolUse"})
    subprocess.run(cmd, shell=True, cwd=lc)
    edits()
    ta_hook("write-watch.py", {**base, "hook_event_name": "PostToolUse"})
    return [json.loads(x) for x in (ta / "state/try-again/writes-wsx.jsonl").read_text().splitlines()][-1]["paths"]


check("write-watch: another session's Edit during the window is dropped",
      ww_mid("echo 1 > o1.py && echo 2 > o2.py", lambda: ww_edit("other-sess", lc / "o1.py")), [LC + "/o2.py"])
check("write-watch: the same session's own Edit is not dropped",
      ww_mid("echo 1 > p1.py", lambda: ww_edit("wsx", lc / "p1.py")), [LC + "/p1.py"])
check("write-watch: another session's Edit from before the command started is not dropped",
      ww_mid("echo 1 > q1.py", lambda: ww_edit("other-sess", lc / "q1.py", ts=time.time() - 3600)), [LC + "/q1.py"])
def upcase_dir(path):
    """The same file spelled with one directory component upper-cased, or None on a case-sensitive filesystem."""
    alt = str(path).replace("/wwlocal/", "/WWLOCAL/")
    return alt if os.path.exists(alt) else None


ALT = upcase_dir(lc / "src" / "y.py") if (lc / "src" / "y.py").exists() else None
if ALT:
    check("write-watch: another session's Edit spelled in a different case is still dropped",
          ww_mid("echo 1 > r1.py && echo 2 > r2.py", lambda: ww_edit("other-sess", upcase_dir(lc / "r1.py"))), [LC + "/r2.py"])
    (lc / ".write-watch-ignore").write_text("src/**\n")
    check("write-watch: .write-watch-ignore matches when the command's cwd uses the other case",
          ww("echo 1 > src/ig.py && echo 2 > ok.py", cwd=Path(upcase_dir(lc))), ([LC + "/ok.py"], "main"))
    (lc / ".write-watch-ignore").unlink()
else:
    print("NOTE: case-sensitive temp filesystem, case-spelling write-watch tests skipped")
ew = ta / "state/try-again/edits.jsonl"
ew.write_text("".join(json.dumps({"ts": time.time() - 7 * 3600, "session": "o", "path": "/x"}) + "\n" for _ in range(2001)))
ww_edit("o", lc / "z.py")
check("write-watch: edits.jsonl past 2000 lines drops lines older than 6h", len(ew.read_text().splitlines()), 1)
# orphan snapshots: recovered only by their own agent's stop; PostToolUseFailure; expiry
def ww_pre(cmd, tid, session, cwd=None, agent=None, kind="general-purpose"):
    base = {"session_id": session, "tool_name": "Bash", "tool_input": {"command": cmd}, "tool_use_id": tid, "cwd": str(cwd or repo), **({"agent_id": agent, "agent_type": kind} if agent else {})}
    ta_hook("write-watch.py", {**base, "hook_event_name": "PreToolUse"})
    return base


def ww_events(session):
    f = ta / "state/try-again" / f"writes-{session}.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def snap_path(session, tid):
    return ta / "state/try-again" / f"snap-{session}-{tid}"


def age(session, tid, secs):
    t = time.time() - secs
    os.utime(snap_path(session, tid), (t, t))


ww_pre("cp f.py h1.py; sleep 120", "longA", "wsf")
subprocess.run("cp f.py h1.py", shell=True, cwd=repo)
age("wsf", "longA", 60)
ww_pre("cp f.py h1b.py", "sibB", "wsf")  # a sibling's Pre, a minute into the long command
ta_hook("write-watch.py", {"session_id": "wsf", "tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_use_id": "sibC", "cwd": str(repo), "hook_event_name": "PostToolUse"})
check("orphan: a long command (no Post for 60s) is not finished by a sibling's Pre or Post", (snap_path("wsf", "longA").exists(), ww_events("wsf")), (True, []))
b2 = ww_pre("cp f.py h2.py; exit 1", "failC", "wsf2")
subprocess.run("cp f.py h2.py", shell=True, cwd=repo)
ta_hook("write-watch.py", {**b2, "hook_event_name": "PostToolUseFailure"})
check("PostToolUseFailure is handled like PostToolUse", ([(e["tool_use_id"], e["paths"]) for e in ww_events("wsf2")], snap_path("wsf2", "failC").exists()), ([("failC", [R + "/h2.py"])], False))
ww_pre("cp f.py h3.py", "oldD", "wsold")
age("wsold", "oldD", 7 * 3600)
ta_hook("write-watch.py", {"session_id": "other", "tool_name": "Bash", "tool_input": {"command": "ls > /dev/null"}, "tool_use_id": "zz", "cwd": str(repo), "hook_event_name": "PreToolUse"})
check("orphan: a snapshot older than 6h (any session) is removed on Pre and logged once", (snap_path("wsold", "oldD").exists(), ww_events("wsold"), len([e for e in ta_events() if e["event"] == "snap-expired"])), (False, [], 1))
ww_pre("cp f.py h4.py; exit 1", "mainE", "wsstop")
ww_pre("cp f.py h6.py", "subG", "wsstop", agent="agG")
subprocess.run("cp f.py h4.py", shell=True, cwd=repo)
fstop = ta_tr("wsstop", [a_agent("ue", "general-purpose", "x")])
guard_blocks(fstop, session_id="wsstop")
check("orphan: main Stop finishes main's snapshot and leaves a running subagent's alone",
      ([(e["tool_use_id"], e["paths"]) for e in ww_events("wsstop")], snap_path("wsstop", "mainE").exists(), snap_path("wsstop", "subG").exists()), ([("mainE", [R + "/h4.py"])], False, True))
ww_pre("cp f.py h7.py", "subH", "wsstop", agent="agH")
ta_hook("write-watch.py", {"hook_event_name": "SubagentStop", "session_id": "wsstop", "agent_id": "agG", "agent_type": "general-purpose", "cwd": str(repo)})
check("orphan: SubagentStop finishes only its own agent's snapshot",
      ([(e["tool_use_id"], e["agent"]) for e in ww_events("wsstop")], snap_path("wsstop", "subG").exists(), snap_path("wsstop", "subH").exists()), ([("mainE", "main"), ("subG", "agG")], False, True))
check("orphan: Stop of a subagent runs no recovery", (ta_hook("retry-guard.py", {"session_id": "wsstop", "agent_id": "agH", "cwd": "/x", "transcript_path": str(fstop)}).returncode, snap_path("wsstop", "subH").exists()), (0, True))

ev_home = ta / "state/try-again"
# `~` and $HOME normalize to one path; observed paths replace the parser's inside a covered repo, parser kept elsewhere
check("tilde: ~/ and $HOME/ writes expand to the same absolute path", (W("cp a ~/.claude/hooks/h.py"), W("cp a $HOME/.claude/hooks/h.py")), ([str(Path.home()) + "/.claude/hooks/h.py"],) * 2)
check("tilde: the same file via ~ and absolute shows once in the block", (mg("t-1", [BS("cp a ~/.claude/x.py"), ED(str(Path.home()) + "/.claude/x.py")]) or "").count("/.claude/x.py"), 1)
INTERPS = "python3 - <<'X'\nimport json\nL = ['%s/hooks/write-watch.py']\nopen('%s/out.py', 'w').write(json.dumps(L))\nX" % (repo.resolve(), WD)
(ev_home / "writes-fp1.jsonl").write_text(json.dumps({"ts": 1, "tool_use_id": "tuFp", "agent": "main", "agent_type": "main", "paths": [], "repos": [str(repo.resolve())]}) + "\n")
BSFP = {"type": "assistant", "cwd": WD, "message": {"content": [{"type": "tool_use", "id": "tuFp", "name": "Bash", "input": {"command": INTERPS}}]}}
wfp = mg("fp1", [BSFP]) or ""
check("interp: a quoted path used only as a value is not a write target", (str(repo.resolve()) + "/hooks" in wfp, WD + "/out.py" in wfp), (False, True))
SETT = "python3 -I - <<'EOF'\nimport json\np='/Users/x/.claude/lib/settings.py'\nd=json.load(open(p))\nd['hooks']['y'] = ['$HOME/.claude/hooks/write-watch.py']\njson.dump(d,open(p,'w'))\nEOF"
check("interp: the settings heredoc flags only settings.json, not the hook path in a string", W(SETT), ["/Users/x/.claude/lib/settings.py"])
check("interp: open('/x/hooks/a.py','w') is flagged next to a string-only path", W("python3 - <<'X'\nL=['/x/hooks/b.py']\nopen('/x/hooks/a.py','w').write('x')\nX"), ["/x/hooks/a.py"])
check("interp: p='/x/a.py'; open(p,'w') resolves the assignment", W("python3 - <<'X'\np='/x/a.py'\nopen(p,'w').write('x')\nX"), ["/x/a.py"])
check("interp: Path('/x/a.py').write_text and shutil.copy destination", (W("python3 - <<'X'\nfrom pathlib import Path\nPath('/x/a.py').write_text('x')\nX"), W("python3 - <<'X'\nimport shutil\nshutil.copy('/x/src.py','/x/dst.py')\nX")), (["/x/a.py"], ["/x/dst.py"]))
check("interp: q = Path('/x/q.py'); q.write_text resolves; an f-string target is unknown", (W("python3 - <<'X'\nfrom pathlib import Path\nq = Path('/x/q.py')\nq.write_text('x')\nX"), W("python3 - <<'X'\nopen(f'/x/{n}.py','w')\nX")), (["/x/q.py"], ["?"]))
ev_fp = {"ts": 1, "tool_use_id": "tuFq", "agent": "main", "agent_type": "main", "paths": [], "repos": [str(repo.resolve())]}
BSFQ = {"type": "assistant", "cwd": str(repo), "message": {"content": [{"type": "tool_use", "id": "tuFq", "name": "Bash", "input": {"command": "python3 - <<'X'\nopen('%s/x.py','w').write('x')\nopen('%s/y.py','w').write('x')\nX" % (repo.resolve(), WD)}}]}}
(ev_home / "writes-fq1.jsonl").write_text(json.dumps(ev_fp) + "\n")
wq1, wq2 = mg("fq1", [BSFQ]) or "", mg("fq2", [BSFQ]) or ""
check("observed: replaces the parser's repo path (nothing changed) and keeps the non-repo one", (str(repo.resolve()) + "/x.py" in wq1, WD + "/y.py" in wq1), (False, True))
check("observed: without an event both parser paths count", (str(repo.resolve()) + "/x.py" in wq2, WD + "/y.py" in wq2), (True, True))

# fail closed in interpreter bodies; watched non-git roots
for cmd in ["python3 -c \"import pathlib;p='a.py';pathlib.Path(p).open('w').write('x')\"", "python3 -c \"from pathlib import Path;Path('a.py').touch()\"", "python3 -c \"import os;os.system('echo x > a.py')\"",
            "python3 -c \"import subprocess;subprocess.run('echo x > a.py', shell=True)\"", "python3 -c \"import os;fd=os.open('a.py', os.O_WRONLY|os.O_CREAT);os.write(fd, b'x')\"",
            "python3 -c \"m='w';open('a.py', m).write('x')\"", "node -e \"require('child_process').execSync('echo x > a.py')\"", "ruby -e 'File.write(\"a.py\", \"x\")'",
            "python3 -c \"import os;os.popen('echo x > a.py')\"", "python3 -c \"exec(open('s.py').read())\""]:
    check(f"interp fail-closed: {cmd[:60]} -> ?", "?" in W(cmd), True)
for cmd in ["python3 -c \"import json;print(json.load(open(p)))\"", "python3 -c \"print(1)\"", "python3 -c \"print(open('a.py', 'r').read())\"", "python3 -c \"from pathlib import Path;print(Path('a').open('rb').read())\"",
            "python3 -c \"import json,sys;print(json.dumps({'a': 1}))\""]:
    check(f"interp read-only stays quiet: {cmd[:60]}", W(cmd), [])
(ev_home / "writes-fc1.jsonl").write_text(json.dumps({"ts": 1, "tool_use_id": "tuFc", "agent": "main", "agent_type": "main", "paths": [WD + "/zz.py"], "repos": ["/w"]}) + "\n")
BSFC = {"type": "assistant", "cwd": WD, "message": {"content": [{"type": "tool_use", "id": "tuFc", "name": "Bash", "input": {"command": "python3 -c \"import os;os.system('echo x > zz.py')\""}}]}}
wfc = mg("fc1", [BSFC]) or ""
check("interp fail-closed: an observed event replaces the ? inside its repo", (WD + "/zz.py" in wfc, "?" in wfc), (True, False))
wroot = tmp / "wroot"
wroot.mkdir()
(wroot / "a.py").write_text("x\n")
(wroot / "s.py").write_text("open('a.py', 'a').write('y')\n")
(wroot / "node_modules").mkdir()
(wroot / "node_modules" / "m.js").write_text("1")
(ta / "write-watch-roots").write_text(str(wroot) + "\n")
check("watch roots: a script rewriting a file under a watched non-git root is observed", ww("python3 s.py", cwd=wroot, session="wwr"), ([str(wroot.resolve()) + "/a.py"], "main") if False else lambda r: r and r[0] == [str(wroot) + "/a.py"])
check("watch roots: a read-only command takes no snapshot", ww("cat a.py | grep x", cwd=wroot, session="wwr"), None)
check("watch roots: node_modules is skipped", ww("echo 2 > node_modules/m.js", cwd=wroot, session="wwr"), lambda r: r and r[0] == [])
os.environ["TRY_AGAIN_HOME"] = str(ta)
(ta / "write-watch-roots").write_text(str(wroot) + "\n")
for i in range(10):
    (wroot / f"f{i}.py").write_text("1")
cap0 = ss.WATCH_FILE_CAP
ss.WATCH_FILE_CAP = 3
files, roots = ss.ww_watch({"session_id": "cap"})
ss.ww_watch({"session_id": "cap"})
ss.WATCH_FILE_CAP = cap0
del os.environ["TRY_AGAIN_HOME"]
check("watch roots: a root over the file cap is skipped and `watch-cap` is logged once", (files, roots, len([e for e in ta_events() if e["event"] == "watch-cap"])), ({}, [], 1))
(ta / "write-watch-roots").write_text("/nonexistent-watch-root\n")

# retry_state merges the events: an unknown write (bash script) is replaced by what was observed
BSID = {"type": "assistant", "cwd": WD, "message": {"content": [{"type": "tool_use", "id": "tuObs", "name": "Bash", "input": {"command": "bash fix.sh"}}]}}
(ev_home / "writes-obs1.jsonl").write_text(json.dumps({"ts": 1, "tool_use_id": "tuObs", "agent": "main", "agent_type": "main", "paths": [WD + "/changed.py"]}) + "\n")
wobs = mg("obs1", [BSID]) or ""
check("retry_state: an observed write replaces the unknown (?) of its Bash command", (WD + "/changed.py" in wobs, "?" in wobs), (True, False))
(ev_home / "writes-obs2.jsonl").write_text(json.dumps({"ts": 1, "tool_use_id": "tuObs", "agent": "main", "agent_type": "main", "paths": []}) + "\n")
check("retry_state: observed nothing changed clears the unknown", mg("obs2", [BSID]), None)
check("retry_state: without an event the unknown still counts", "?" in (mg("obs3", [BSID]) or ""), True)
(ev_home / "writes-obs4.jsonl").write_text("".join(json.dumps(e) + "\n" for e in [
    {"ts": 1, "tool_use_id": "t1", "agent": "ver9", "agent_type": "verifier", "paths": [WD + "/v.py"]}, {"ts": 1, "tool_use_id": "t2", "agent": "impl9", "agent_type": "implementer", "paths": [WD + "/ui.css"]}]))
check("retry_state: verifier writes are ignored, implementer writes feed its UI note", (mg("obs4", [a_agent("uo", "implementer", "x"), agent_res("uo", "impl9"), *hb("impl9", "ok\nSTATUS: done")]) or "").count("390px"), 1)

# Retry skipped needs the failure quote; a pending resume is not "done with no check"
FQ = ta_tr("q-1", [a_agent("uq1", "implementer", "x"), agent_res("uq1", "implQQ"), *hb("implQQ", "ok\nSTATUS: done"), a_agent("vq1", "verifier", "Retry-target: implQQ"), agent_res("vq1", "verQQ"), *hb("verQQ", "VERDICT: FAIL\nFAILURE: widget  count is 3, want 4")])
wq = guard_blocks(FQ, last_assistant_message="Retry skipped: not worth it")[1] or ""
check("Retry skipped without the FAILURE quote keeps the block and says why", ("ignored" in wq, "widget count is" in wq, "Verifier failed `implQQ`" in wq), (True, True, True))
check("Retry skipped quoting the failure (whitespace-normalized) waives it", guard_blocks(FQ, last_assistant_message="Retry skipped: spec wrong. Still failing: widget count is 3, want 4")[1], None)
PEND = [a_agent("up", "implementer", "x"), agent_res("up", "implPP"), *hb("implPP", "ok\nSTATUS: done")]
check("pending resume: done then SendMessage is running, quiet", mg("p-1", PEND + [a_send("sp1", "implPP")]), None)
check("pending resume: reported done again after the resume raises", "no independent check" in (mg("p-2", PEND + [a_send("sp1", "implPP"), *hb("implPP", "again\nSTATUS: done")]) or ""), True)

# subagent edits: only subagents that are not implementer/verifier/reviewer/Explore count as the main session's own work
sd = proj / "sa-1" / "subagents"
sd.mkdir(parents=True)
def sub_agent(aid, kind, entries):
    (sd / f"agent-{aid}.jsonl").write_text("".join(json.dumps(side(x)) + "\n" for x in entries))
    (sd / f"agent-{aid}.meta.json").write_text(json.dumps({"agentType": kind}))
sub_agent("gp1", "general-purpose", [ED(WD + "/gp.py")])
sub_agent("ex1", "Explore", [BS("sed -i s/a/b/ /w/ex.py")])
sub_agent("rv1", "reviewer", [BS("sed -i s/a/b/ /w/rv.py")])
sub_agent("vf1", "verifier", [ED(WD + "/vf.py")])
sub_agent("im1", "implementer", [ED(WD + "/im.py"), ED(WD + "/im.css")])
whys = mg("sa-1", [a_agent("ug", "general-purpose", "x"), agent_res("ug", "gp1"), a_agent("ue", "Explore", "x"), agent_res("ue", "ex1")]) or ""
check("subagents: general-purpose edit counts; Explore, reviewer, verifier and implementer edits do not",
      (WD + "/gp.py" in whys, any(x in whys for x in ("ex.py", "rv.py", "vf.py", "im.py"))), (True, False))
sd2 = proj / "sa-2" / "subagents"
sd2.mkdir(parents=True)
(sd2 / "agent-implU.jsonl").write_text(json.dumps(side(WR(WD + "/ui/app.css"))) + "\n")
(sd2 / "agent-implU.meta.json").write_text(json.dumps({"agentType": "implementer"}))
IU = [a_agent("uu", "implementer", "x"), agent_res("uu", "implU"), *hb("implU", "ok\nSTATUS: done")]
check("implementer UI: done with no verifier adds the rendered-result requirement", "390px" in (mg("sa-2", IU) or ""), True)
check("implementer non-UI: no rendered-result requirement", "390px" in (mg("sa-3", [a_agent("uu", "implementer", "x"), agent_res("uu", "implN"), *hb("implN", "ok\nSTATUS: done")]) or ""), False)
check("implementer UI: FAIL block carries it too", "390px" in (mg("sa-2", IU + [a_agent("vu", "verifier", "Retry-target: implU"), agent_res("vu", "verU"), *hb("verU", "VERDICT: FAIL\nFAILURE: no")]) or ""), True)
# T-side retry-skipped is logged once per (T, verifier)
fsk = ta_tr("g-rs2", [a_agent("uk", "implementer", "x"), agent_res("uk", "implK"), *hb("implK", "ok\nSTATUS: done"), a_agent("vk", "verifier", "Retry-target: implK"), agent_res("vk", "verK"), *hb("verK", "VERDICT: FAIL\nFAILURE: nope")])
guard_blocks(fsk, last_assistant_message="Retry skipped: brief wrong, nope"); guard_blocks(fsk, last_assistant_message="Retry skipped: brief wrong, nope")
check("retry-skipped: logged once per (T, verifier) with the reason", [(e["agent"], e["reason"]) for e in ta_events() if e["event"] == "retry-skipped" and e["agent"] == "implK"], [("implK", "brief wrong, nope")])

# a git that hangs (big repo): the repo is skipped, ww-timeout is logged once, never hook-error
shim = tmp / "slow-git"
shim.mkdir()
(shim / "git").write_text("#!/bin/sh\nsleep 5\n")
(shim / "git").chmod(0o755)
slow_env = {**ta_env, "PATH": f"{shim}:{os.environ['PATH']}"}
n_err = len([e for e in ta_events() if e["event"] == "hook-error"])


def slow_hook(event, tid, session="wst"):
    payload = {"session_id": session, "tool_name": "Bash", "tool_input": {"command": "sed -i s/a/b/ f.py"}, "tool_use_id": tid, "cwd": str(repo), "hook_event_name": event}
    return subprocess.run([str(H / "write-watch.py")], input=json.dumps(payload), capture_output=True, text=True, env=slow_env)


r1, r2 = slow_hook("PreToolUse", "slow1"), slow_hook("PreToolUse", "slow2")
check("git timeout: Pre hook exits 0 quietly and takes no snapshot", (r1.returncode, r1.stderr, (ta / "state/try-again/snap-wst-slow1").exists()), (0, "", False))
check("git timeout: ww-timeout logged once per repo per session, no hook-error",
      ([(e["event"], e["repo"]) for e in ta_events() if e["event"] == "ww-timeout"], len([e for e in ta_events() if e["event"] == "hook-error"]) - n_err), ([("ww-timeout", str(repo))], 0))
(ta / "state/try-again/snap-wst-slow3").write_text(json.dumps({"meta": {"tool_use_id": "slow3", "agent": "main", "agent_type": "main", "cwd": str(repo), "session": "wst", "t0": 0},
                                                              "repos": [{"top": str(repo), "head": "abc", "files": {"gone.py": [1, 1]}}], "watch": {}, "watch_roots": []}))
r3 = slow_hook("PostToolUse", "slow3")
wf = ta / "state/try-again" / "writes-wst.jsonl"
check("git timeout: Post hook diffs nothing and invents no write or deletion", (r3.returncode, r3.stderr, [json.loads(x)["paths"] for x in wf.read_text().splitlines()]), (0, "", [[]]))
rg = subprocess.run([str(H / "retry-guard.py")], input=json.dumps({"session_id": "wst", "cwd": str(repo), "transcript_path": str(ta_tr("slow-g", [ED(WD + "/zz.py")])), "stop_hook_active": False,
                                                                    "last_assistant_message": "done"}), capture_output=True, text=True, env=slow_env)
check("git timeout: the guard still runs and blocks on the transcript's own edit", ("zz.py" in rg.stdout, len([e for e in ta_events() if e["event"] == "hook-error"]) - n_err), (True, 0))

# try-again stats
(ta / "logs" / "try-again.jsonl").write_text("".join(json.dumps(e) + "\n" for e in [
    {"event": "verify-pass", "agent": "A", "attempt": 1}, {"event": "verify-fail", "agent": "B", "attempt": 1}, {"event": "verify-pass", "agent": "B", "attempt": 2},
    {"event": "verify-fail", "agent": "C", "attempt": 1}, {"event": "exhausted", "agent": "C"},
    {"event": "repeat-fail", "agent": "C"},
    {"event": "retry-skipped", "agent": "C", "reason": "r1"}, {"event": "retry-skipped", "agent": "main", "reason": "r2"}, {"event": "main-unverified", "agent": "main"},
    {"event": "verify-fail", "agent": "main", "attempt": 1}, {"event": "verify-pass", "agent": "main", "attempt": 2}]))
stats = subprocess.run([str(B / "try-again"), "stats"], capture_output=True, text=True, env=ta_env)
print(stats.stdout, end="")
check("stats: pass rate by attempt, counters", ("passed by attempt 1: 1/3" in stats.stdout, "passed by attempt 2: 2/3" in stats.stdout, "nudges" not in stats.stdout, "repeat-fail: 1" in stats.stdout, "main (own code/UI) verdicts by attempt: 1: fail=1; 2: pass=1" in stats.stdout, "retry-skipped: 2; last: r1 | r2  main-unverified: 1" in stats.stdout), (True,) * 6)

# --- bash-guards.py and implementer-refuse.py (PreToolUse Bash hooks)
BG, IR = H / "bash-guards.py", H / "implementer-refuse.py"
bgm = SourceFileLoader("bgm", str(BG)).load_module()


def hook(script, cmd, cwd="/tmp"):
    r = subprocess.run([sys.executable, str(script)], input=json.dumps({"tool_input": {"command": cmd}, "cwd": cwd}), capture_output=True, text=True)
    return r.returncode


def guard(name, cmd, want, script=BG, cwd="/tmp"):
    check(f"{script.name}: {name}", hook(script, cmd, cwd), want)


guard(".env read refused", "cat .env", 2)
guard(".env.local with a path refused", "grep KEY ./app/.env.local", 2)
guard(".env.example allowed", "cat .env.example", 0)
guard(".env.example.bak allowed", "cp .env.example .env.example.bak", 0)
guard(".env.local.example allowed", "cat .env.local.example", 0)
guard(".env.bak refused", "cat .env.bak", 2)
guard(".env.production refused", "cat .env.production", 2)
guard(".env.sample / .template allowed", "cat .env.sample .env.template", 0)
guard("commit message mentioning .env allowed", 'git commit -m "stop reading .env"', 0)
guard("quoted git add -A allowed", 'echo "git add -A"', 0)
guard("git add -A refused", "git add -A", 2)
guard("git add --all refused", "git add --all", 2)
guard("git add . refused (after &&)", "ls && git add .", 2)
guard("git add :/ refused", "git add :/", 2)
guard("git add * refused", "git add '*'", 2)
guard("git add explicit paths allowed", "git add a.py dir/b.py", 0)
guard("git commit -am refused", 'git commit -am "x"', 2)
guard("git commit --all refused", "git commit --all -m x", 2)
guard("git commit -m allowed", 'git commit -m "add feature"', 0)
guard("heredoc body mentioning git add -A allowed", "git commit -m \"$(cat <<'EOF'\ngit add -A\nEOF\n)\"", 0)
guard("commit --no-verify refused", "git commit --no-verify -m x", 2)
guard("push --no-verify refused", "git push --no-verify origin x", 2)
guard("unbounded while refused", "while true; do sleep 1; done", 2)
guard("unbounded until refused", "until ls /nope; do sleep 1; done", 2)
guard("while with timeout allowed", "timeout 60 bash -c 'while true; do sleep 1; done'", 0)
guard("while with $SECONDS allowed", "end=$((SECONDS+30)); while [ $SECONDS -lt $end ]; do sleep 1; done", 0)
guard("while with date +%s allowed", "while [ $(date +%s) -lt 5 ]; do sleep 1; done", 0)
guard("while read allowed", "while IFS= read -r l; do echo $l; done < f", 0)
# tmux kill commands: the guard only reads the string, nothing here runs tmux
INCIDENT = """fleet status <manifest> | awk '/running/{print $5}' | while read p; do tmux kill-pane -t "$p"; done"""
guard("the 2027-01-02 incident command refused", INCIDENT, 2)
for cmd in ("tmux kill-pane -t -", "tmux kill-pane -t +", "tmux kill-pane -t '!'", "tmux kill-pane -t {previous}",
            "tmux kill-pane -t '{next}'", "tmux kill-window -t {last}", "tmux kill-window -t home:-", "tmux kill-pane -t home:1.+1",
            "tmux kill-pane", "tmux kill-pane -a", "tmux kill-pane -t", "tmux kill-pane -t ''", "tmux kill-session -t $s",
            'tmux kill-pane -t "$(tmux display -p x)"', "tmux kill-pane -t `cat f`", "tmux killp -t -", "tmux killw", "tmux kill-ses",
            "tmux kill-pane -at-", "cat f | xargs tmux kill-pane -t", "xargs -I{} tmux kill-pane -t {}", "timeout 5 tmux kill-pane -t -",
            "tmux list-panes \\; kill-pane -t -", "tmux kill-pane -t %1 && tmux kill-pane -t -", "/opt/homebrew/bin/tmux -u kill-pane -t -",
            "tmux kill-server", "tmux -L default kill-server", "tmux -S /private/tmp/tmux-501/default kill-server",
            'x=$(tmux kill-server)', 'out=$(tmux kill-pane -t "$p")', 'echo $(tmux kill-server)', 'echo "$(tmux kill-server)"',
            'x=`tmux kill-server`', 'echo `tmux kill-pane`', 'echo "`tmux kill-server`"', 'r=$(tmux kill-pane)',
            'echo a#b; tmux kill-server', 'ls $x#; tmux kill-server', 'bash -c "tmux kill-server"', "sh -c 'tmux kill-pane -t -'",
            "bash -lc 'tmux kill-server'", 'eval "tmux kill-server"', 'xargs -I {} sh -c "tmux kill-pane -t {}"',
            "find . -exec tmux kill-server \\;", "find . -exec tmux kill-pane -t {} +", "stdbuf -oL tmux kill-server",
            "nice -n 5 tmux kill-server", "sudo tmux kill-server", "tmux kill-pane -t=", "tmux kill-pane -a -t %3",
            "tmux kill-window -a -t home:1", "tmux kill-session -a -t work", "tmux -L $SOCK kill-server", 'tmux -S "$TMUX_SOCK" kill-server'):
    guard(f"refused: {cmd}", cmd, 2)
for cmd in ("tmux kill-pane -t %12", "tmux kill-pane -t%12", "tmux kill-window -t @3", "tmux kill-window -t home:2",
            "tmux kill-session -t =my-name", "xargs grep tmux kill-pane < files",
            "echo x | xargs echo tmux kill-server", 'bash -c "tmux kill-pane -t %1"', "x=$(tmux -L t kill-server)",
            "echo 'use $(tmux kill-server)'", "ls # $(tmux kill-server)", "tmux -L acc-$$ kill-server",
            'tmux -L "$SOCK" kill-pane -t %1', "tmux kill-pane -t %12 # old pane", "(tmux kill-pane -t %12)", "tmux list-panes -t $s",
            "tmux -L test kill-server", "tmux -Ltest kill-pane -t -", "tmux -S /tmp/x.sock kill-server", "tmux -L t ls \\; kill-server",
            "grep -n 'tmux kill-pane -t -' f", "echo tmux kill-server", 'git commit -m "guard tmux kill-pane -t -"',
            "grep -E 'kill-pane|kill-server' f"):
    guard(f"allowed: {cmd}", cmd, 0)
guard("a # inside a word hides nothing from the other rules", "echo a#b; git add -A", 2)
guard("a real comment still hides its text", "ls # git add -A", 0)
guard("a commit message from a heredoc may mention a kill", "git commit -m \"$(cat <<'EOF'\nblock tmux kill-server\nEOF\n)\"", 0)
guard("a kill after a heredoc inside $( ) is still seen", "x=$(cat <<EOF\ntext\nEOF\ntmux kill-server)", 2)
# quotes nested inside "$( )" (shlex alone cannot split these)
NESTED = """echo "$(printf '%s' 'item "#1')\""""
guard("nested quotes in a substitution parse", NESTED, 0)
guard("kill before nested quotes still refused", "tmux kill-server; " + NESTED, 2)
guard(".env read before nested quotes still refused", "cat .env; " + NESTED, 2)
guard("pr body built by printf allowed", """gh pr create --title t --body "$(printf '%s\\n' '## Title' 'it says "#2"')\"""", 0)
# shell the scanner must not lose its place in: $'..\'..', a regex `(#`, and the words `case X in` that are not a case
for filler in (r"""echo "$(echo $'don\'t # x')" """, r"""msg="$(printf $'it\'s #1')" """, r"""echo $'a\'b # c'""",
               """echo "$([[ a =~ (#) ]]; date)\"""", """x="$(echo case x in y)\"""",
               """y="$(case "a b" in a) echo 1;; esac)\"""", """y="$(if true; then case $z in (a) echo 1;; b) echo 2;; esac; fi)\""""):
    guard(f"harmless alone: {filler[:30]}", filler, 0)
    guard(f"danger after: {filler[:30]}", filler + "\ncat .env", 2)
    guard(f"danger before: {filler[:30]}", "tmux kill-server; " + filler, 2)
for name, cmd in (("a pid before a plain string", "echo $$'a\\'; cat .env; echo ' ' #'"),
                  ("a comment right after $(", "x=$(# it's\ntmux kill-server)"), ("a comment right after (", "(# don't\ncat .env\n)"),
                  ("words that look like a case, then a comment", 'x="$(echo case x in y)"\n# don\'t\ncat .env'),
                  ("a case on a quoted subject", 'echo "$(case "a b" in a) :;; esac; tmux kill-server)"'),
                  ("a case after if", 'echo "$(if case $x in a) true;; *) false;; esac; then tmux kill-server; fi)"'),
                  ("a case after !", 'echo "$(! case $x in a) :;; esac; tmux kill-server)"'),
                  ("a case after while", 'echo "$(while case $x in a) false;; esac; do :; done; tmux kill-server)"'),
                  ("a case in a case", 'echo "$(case $x in a) case $y in b) :;; esac;; c) :;; esac; tmux kill-server)"')):
    guard(f"danger not hidden by {name}", cmd, 2)
guard("danger between two case look-alikes", 'x="$(echo case x in y)"\ncat .env\ny="$(case "a b" in a) echo 1;; esac)"', 2)
guard("kill inside a quoted substitution with nested quotes refused", """echo "$(printf '%s' 'a "#b'; tmux kill-server)\"""", 2)
guard("case pattern inside a substitution", """echo "$(case $x in a) printf '%s' '"#' ;; esac)\"""", 0)
guard("kill after a case inside a substitution refused", """echo "$(case $x in a) echo 'y';; esac; tmux kill-server)\"""", 2)
guard("arithmetic is not a substitution", 'echo "$((1 + (2 * 3)))" "#x"', 0)
guard("empty words inside sh -c", "sh -c ');'", 0)
guard("unsplittable sh -c text leaves the command parsed", 'bash -c "echo it\'s"', 0)
r = subprocess.run([sys.executable, str(BG)], input=json.dumps({"tool_input": {"command": INCIDENT}}), capture_output=True, text=True)
check("bash-guards.py: tmux refusal says what to do instead", ("fleet close <manifest>" in r.stderr, "%ids" in r.stderr), (True, True))
check("bash-guards.py: bad stdin exits 1", subprocess.run([sys.executable, str(BG)], input="not json", capture_output=True, text=True).returncode, 1)
check("bash-guards.py: unbalanced quote exits 1", hook(BG, 'echo "oops'), 1)

# default-branch rule: real throwaway repos beside this file
gr = Path(WD) / "guard-repos-tmp"
shutil.rmtree(gr, ignore_errors=True)
gr.mkdir()


def git(*a, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)


try:
    (gr / "remote.git").mkdir()
    git("init", "--bare", "-b", "main", cwd=gr / "remote.git")
    with_remote = gr / "withremote"
    with_remote.mkdir()
    git("init", "-b", "main", cwd=with_remote)
    git("remote", "add", "origin", str(gr / "remote.git"), cwd=with_remote)
    git("commit", "--allow-empty", "-m", "init", cwd=with_remote)
    no_remote = gr / "noremote"
    no_remote.mkdir()
    git("init", "-b", "main", cwd=no_remote)
    git("commit", "--allow-empty", "-m", "init", cwd=no_remote)
    wr, nr = str(with_remote), str(no_remote)
    guard("commit on main with a remote refused", "git commit -m x", 2, cwd=wr)
    guard("commit via git -C refused", f"git -C {wr} commit -m x", 2)
    guard("commit via earlier cd refused", f"cd {wr} && git commit -m x", 2)
    guard("push with no refspec on main refused", "git push", 2, cwd=wr)
    guard("push to main refused", "git push origin HEAD:main", 2, cwd=wr)
    guard("push --delete allowed on main", "git push origin --delete x", 0, cwd=wr)
    guard("push :branch allowed on main", "git push origin :x", 0, cwd=wr)
    guard("commit with no remote on main allowed", "git commit -m x", 0, cwd=nr)
    guard("push on main with no remote allowed", "git push", 0, cwd=nr)
    git("switch", "-c", "feature", cwd=with_remote)
    guard("commit on a feature branch allowed", "git commit -m x", 0, cwd=wr)
    guard("push no refspec on a feature branch allowed", "git push", 0, cwd=wr)
    guard("push feature to feature allowed", "git push origin feature", 0, cwd=wr)
    guard("push feature to main refused", "git push origin feature:main", 2, cwd=wr)
finally:
    shutil.rmtree(gr, ignore_errors=True)

# heavy runs: pure functions with a fake process list
fake = [(10, 1, "npm run build"), (11, 10, "sh -c next build"), (12, 11, "node /x/next build"), (20, 1, "node /x/node_modules/.bin/vitest run"), (30, 1, "zsh -c ls"), (31, 1, "vitest run a.test.ts")]
check("heavy: children of one build count once, file-scoped vitest ignored", bgm.count_heavy(fake, 999), 2)
check("heavy: own pid and hook excluded", bgm.count_heavy([(1, 0, "docker build ."), (2, 0, "python3 bash-guards.py docker build")], 1), 0)
check("heavy: bare vitest is heavy, file-scoped is not", (bgm.heavy_kind(["npx", "vitest"]), bgm.heavy_kind(["vitest", "run", "a.test.ts"])), ("vitest", None))
for kind in ("npm run build", "next build", "docker build .", "pnpm build", "yarn build"):
    check(f"heavy: {kind} is heavy", bool(bgm.heavy_kind(kind.split())), True)
for running, want in ((1, "ok"), (2, "refused")):
    try:
        bgm.rule_heavy([["npm", "run", "build"]], [(i, 1, "docker build .") for i in range(100, 100 + running)])
        got = "ok"
    except bgm.Refuse:
        got = "refused"
    check(f"heavy: new build with {running} running -> {want}", got, want)
bgm.rule_heavy([["ls"]], [(i, 1, "docker build .") for i in range(5)])  # raises if a non-heavy command were refused
check("heavy: a non-heavy command is never refused", True, True)
busy = [(i, 1, "docker build .") for i in range(100, 102)]
for seg in (["heavy", "npx", "vitest", "run"], ["/x/bin/heavy", "npm", "run", "build"], ["$H", "npx", "vitest", "run"], ["timeout", "600", "heavy", "next", "build"]):
    bgm.rule_heavy([seg], busy)  # raises if refused: heavy queues it itself
    check(f"heavy: {' '.join(seg)} is not refused while 2 run", True, True)
try:
    bgm.rule_heavy([["heavy", "ls"], ["npm", "run", "build"]], busy)
    got = "ok"
except bgm.Refuse:
    got = "refused"
check("heavy: a raw run after a queued one is still refused", got, "refused")

guard("gh pr merge refused", "gh pr merge 5 --squash", 2, IR)
guard("git push refused", "git push origin x", 2, IR)
guard("git -C push refused", "git -C /tmp/r push", 2, IR)
guard("gh pr checks --watch refused", "gh pr checks 5 --watch", 2, IR)
guard("gh run watch refused", "gh run watch 123", 2, IR)
guard("gh pr checks without --watch allowed", "gh pr checks 5", 0, IR)
guard("gh pr view allowed", "gh pr view 5", 0, IR)
guard("git commit allowed", "git commit -m x", 0, IR)
guard("quoted push text allowed", 'echo "git push"', 0, IR)
check("implementer-refuse.py: bad stdin exits 1", subprocess.run([sys.executable, str(IR)], input="{}", capture_output=True, text=True).returncode, 1)

# --- harness.sh: private names in paths round-trip through the scrub map (throwaway HOME, repo copy and target)
HSH = os.environ.get("HARNESS_SH") or str(Path(__file__).resolve().parent.parent / "harness.sh")
rt = tmp / "pathrt"
(rt / "repo/claude/home").mkdir(parents=True)
(rt / "fakehome/.cfg/hooks").mkdir(parents=True)
shutil.copy(HSH, rt / "repo/claude/harness.sh")
(rt / "repo/claude/manifest.txt").write_text(".cfg/hooks\n")
(rt / "map.tsv").write_text("acmecorp\t__CO__\nacmecorp-extra\t__CO_EXTRA__\n")
(rt / "fakehome/.cfg/hooks/acmecorp-extra-run.sh").write_text(f"echo acmecorp {rt / 'fakehome'}\n")
rt_env = {**os.environ, "HOME": str(rt / "fakehome"), "HARNESS_SCRUB_MAP": str(rt / "map.tsv")}


def hsh(cmd, **extra):
    return subprocess.run(["bash", str(rt / "repo/claude/harness.sh"), cmd], env={**rt_env, **extra}, capture_output=True, text=True)


(rt / "repo/claude/home/.cfg/hooks").mkdir(parents=True)
d = hsh("diff")
check("path scrub: capture stores the placeholder path (longest entry first)", d.returncode == 1 and "__CO_EXTRA__-run.sh" in d.stdout and "acmecorp" not in d.stdout, True)
(rt / "repo/claude/home/.cfg/hooks/__CO_EXTRA__-run.sh").write_text("echo __CO__ __HOME__\n")
check("path scrub: diff is clean through the reverse mapping", hsh("diff").returncode, 0)
(rt / "target").mkdir()
ins = hsh("install", HARNESS_TARGET=str(rt / "target"))
check("path scrub: install restores the real path and contents", (ins.returncode, (rt / "target/.cfg/hooks/acmecorp-extra-run.sh").read_text() if (rt / "target/.cfg/hooks/acmecorp-extra-run.sh").exists() else None), (0, f"echo acmecorp {rt / 'fakehome'}\n"))
check("path scrub: install leaves no placeholder path behind", sorted(p.name for p in (rt / "target/.cfg/hooks").iterdir()), ["acmecorp-extra-run.sh"])

print(f"{'FAILED' if fails else 'OK'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
