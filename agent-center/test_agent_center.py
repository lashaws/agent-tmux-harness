"""Tests for agent-center (stdlib unittest). Run: python3 -m unittest -v test_agent_center.py"""
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("agent_center", str(HERE / "agent-center"))
ac = importlib.util.module_from_spec(importlib.util.spec_from_loader("agent_center", loader))
loader.exec_module(ac)
ss = ac.load_session_state()

# ---- no test may reach a live side effect: the real fleet (logs + macOS notification), osascript, the real state dirs
REAL_FLEET = Path.home() / ".claude/bin/fleet"
STUB_DIR = Path(tempfile.mkdtemp(prefix="acc-stubs-"))
os.environ["AGENT_CENTER_TMUX_SOCKET"] = f"acc-unit-guard-{os.getpid()}"  # a server that does not exist: a forgotten patch can never reach the live one
os.environ["AGENT_CENTER_STATE"] = str(STUB_DIR / "state")  # no test may read or write the real ~/.claude/state
STUB_FLEET = STUB_DIR / "fleet"
STUB_FLEET.write_text("""#!/usr/bin/env python3
import json, sys
cmd, manifest = sys.argv[1], sys.argv[2]
try:
    steps = json.load(open(manifest))["steps"]
except (OSError, ValueError) as e:
    print(f"FleetError: cannot read {manifest}: {e}", file=sys.stderr)
    sys.exit(1)
rows = [("step", "state", "blocked by", "held", "pane", "PRs")]
rows += [(n, "pending", ",".join(v.get("blocked_by", [])) or "-", "-", "-", "-") for n, v in steps.items()]
w = [max(len(r[i]) for r in rows) for i in range(6)]
for r in rows:
    print("  ".join(c.ljust(w[i]) for i, c in enumerate(r)).rstrip())
""")
STUB_FLEET.chmod(0o755)
ac.FLEET = STUB_FLEET  # fleet_rows() and Center.fleets() default to this
_real_run = subprocess.run


def _guarded_run(argv, *a, **k):
    first = str(argv[0]) if isinstance(argv, (list, tuple)) and argv else str(argv)
    flat = " ".join(map(str, argv)) if isinstance(argv, (list, tuple)) else str(argv)
    if os.path.basename(first) == "tmux" and "-L" not in list(argv)[:3]:
        raise AssertionError(f"a test tried to run tmux without -L (the live server): {flat}")
    if Path(first).expanduser() == REAL_FLEET or os.path.basename(first) == "osascript" or "osascript" in flat:
        raise AssertionError(f"a test tried to run a live side effect: {flat}")
    return _real_run(argv, *a, **k)


subprocess.run = _guarded_run

SID_LIVE, SID_DEAD, SID_NOSTATUS = "live-0001", "dead-0002", "nostat-0003"


def dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


def session_file(cfg: Path, pid: int, sid: str, **extra) -> None:
    (cfg / "sessions").mkdir(parents=True, exist_ok=True)
    e = {"pid": pid, "sessionId": sid, "cwd": "/tmp/proj", "procStart": f"start-{pid}", "kind": "interactive",
         "entrypoint": "cli", "tmux": "home:@1.%5", "name": f"name-{sid}", "status": "busy",
         "statusUpdatedAt": 1_000_000, **extra}
    e = {k: v for k, v in e.items() if v is not None}
    (cfg / "sessions" / f"{pid}.json").write_text(json.dumps(e))


def tool_line(kind, block):
    role = "assistant" if kind == "tool_use" else "user"
    return json.dumps({"type": role, "message": {"content": [block]}})


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        self.main_cfg = self.tmp / "dotclaude"
        self.alt_cfg = self.tmp / "dotclaude-alt"
        self.main_cfg.mkdir()
        self.alt_cfg.mkdir()
        self.sdir = self.tmp / "state"
        ps = subprocess.run(["ps", "-p", str(os.getpid()), "-o", "command="], capture_output=True, text=True).stdout.strip()
        os.environ["SESSION_STATE_PROC_MATCH"] = ps
        self.addCleanup(os.environ.pop, "SESSION_STATE_PROC_MATCH", None)
        self.cfg = {"accounts": [
            {"label": "main", "config": str(self.main_cfg), "real": str(self.main_cfg.resolve())},
            {"label": "alt", "config": str(self.alt_cfg), "real": str(self.alt_cfg.resolve())}],
            "fleets": [], "list_width": "35%", "layouts": ac.parse_layouts({}, "test"), "refresh_seconds": 2}

    def center(self, badges=None, panes=None, procdirs=None, cfg=None):
        """A Center with state_of, tmux and the ps -E read stubbed."""
        badges = badges or {}

        class FakeSS:
            live_sessions = staticmethod(ss.live_sessions)
            pending_ask = staticmethod(ss.pending_ask)

            @staticmethod
            def state_of(arg):
                return badges[Path(arg).stem], None, ""

        c = ac.Center(cfg or self.cfg, ss=FakeSS, sdir=self.sdir)
        c.list_panes = lambda: panes if panes is not None else {
            "%5": {"window": "@1", "session": "home", "index": "1", "active": False, "window_active": False,
                   "attached": True, "next": "do the thing"}}
        c.focused_windows = lambda: set()
        c.proc_config_dir = lambda pid: (procdirs or {}).get(pid, str(self.main_cfg))
        self.last_calls = []
        return c

    def transcript(self, cfg: Path, sid: str, lines=()):
        d = cfg / "projects" / "-tmp-proj"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{sid}.jsonl").write_text("\n".join(lines) + "\n")


class TestOtherPanes(Fixture):
    def pane(self, **kw):
        return {"window": "@1", "session": "home", "index": "1", "active": False, "window_active": False, "attached": True,
                "dead": False, "stage": False, "next": "", "window_index": "1", "pid": 0, "command": "zsh",
                "path": "/tmp/x", "activity": 100, "title": "", **kw}

    def test_every_non_claude_pane_gets_a_row(self):
        me = os.getpid()
        session_file(self.main_cfg, me, "s1")  # names pane %5
        self.transcript(self.main_cfg, "s1")
        panes = {"%5": self.pane(pid=me),
                 "%7": self.pane(pid=70, command="codex", title="life-wiki", path=str(Path.home() / "life-wiki"), activity=300),
                 "%8": self.pane(pid=80, title=ac.HOST, path="/tmp/proj", activity=200, next="ship it"),
                 "%9": self.pane(pid=90, command="node"),  # its tree holds the live Claude pid: Claude's, not "other"
                 "%10": self.pane(pid=100, stage=True), "%11": self.pane(pid=110, dead=True),
                 "%12": self.pane(pid=120, session="command"), "%13": self.pane(pid=130, session="command")}
        c = self.center({"s1": "⚙ working"}, panes=panes)
        c.ps_table = lambda: {me: (90, 1.0, 1024), 90: (1, 0.0, 0), 70: (1, 5.0, 2048 * 1024), 71: (70, 5.0, 0)}
        self.sdir.mkdir()
        (self.sdir / "loan.json").write_text(json.dumps({"agent": "%13", "stage": "%10", "home_window": "@1", "status": "lent"}))
        rows = c.tick()["rows"]
        self.assertEqual([(r["id"], r["lane"]) for r in rows],
                         [("s1", "working"), ("pane:%7", "other"), ("pane:%8", "other"), ("pane:%13", "other")])  # by name, not activity
        cx = rows[1]
        self.assertEqual((cx["account"], cx["name"], cx["badge"], cx["kind"], cx["pane"], cx["cpu"], cx["rss_mb"]),
                         ("codex", "life-wiki", "home:1 · ~/life-wiki", "tmux", "%7", 10.0, 2048))
        self.assertEqual((rows[2]["name"], rows[2]["next"]), ("proj", "ship it"))  # host-name title: the folder instead
        self.assertTrue(rows[3]["badge"].startswith("home:1 · "), rows[3]["badge"])  # on loan: its own slot, not command:1
        self.assertEqual(ac.count_line(rows), "⚙ 1")  # other panes never count as waiting or working

    def test_list_panes_parses_the_new_fields(self):
        line = "%7\t@1\thome\t2\t1\t1\t1\t0\t\tnext: go\t3\t4242\tcodex\t/tmp/a\t1700\t9:100\t1\ttitle\twith tab"
        self.patch = __import__("unittest.mock").mock.patch.object(ac, "tmux", lambda *a: line + "\n")
        with self.patch:
            p = ac.list_panes()["%7"]
        self.assertEqual((p["pid"], p["command"], p["path"], p["activity"], p["title"], p["next"]),
                         (4242, "codex", "/tmp/a", 1700, "title\twith tab", "go"))
        self.assertEqual((p["server"], p["fleet"]), ("9:100", True))


class TestSessions(Fixture):
    def test_alive_dead_and_missing_status(self):
        me = os.getpid()
        session_file(self.main_cfg, me, SID_LIVE)
        session_file(self.main_cfg, dead_pid(), SID_DEAD)
        session_file(self.main_cfg, me + 1_000_000, SID_NOSTATUS, status=None)  # pid does not exist either
        r = self.center({SID_LIVE: "⚙ working"}).tick()
        self.assertEqual([x["id"] for x in r["rows"]], [SID_LIVE])
        self.transcript(self.main_cfg, SID_LIVE)
        self.assertEqual(r["errors"], [])

    def test_file_without_status_gets_badge_from_state_of(self):
        session_file(self.main_cfg, os.getpid(), SID_NOSTATUS, status=None)
        self.transcript(self.main_cfg, SID_NOSTATUS)
        r = self.center({SID_NOSTATUS: "✓ done"}).tick()
        self.assertEqual(r["rows"][0]["badge"], "✓ done")
        self.assertNotEqual(r["rows"][0]["lane"], "waiting")

    def test_malformed_session_file_is_a_loud_error_naming_the_file(self):
        (self.main_cfg / "sessions").mkdir()
        bad = self.main_cfg / "sessions" / "77.json"
        bad.write_text(json.dumps({"cwd": "/x"}))
        r = self.center().tick()
        self.assertTrue(any(str(bad) in e for e in r["errors"]), r["errors"])

    def test_symlinked_folder_dedupes_and_label_comes_from_process_env(self):
        # alt is a "symlink twin": its sessions/ points at the main folder's
        session_file(self.main_cfg, os.getpid(), SID_LIVE)
        self.transcript(self.main_cfg, SID_LIVE)
        os.symlink(self.main_cfg / "sessions", self.alt_cfg / "sessions")
        cfg = dict(self.cfg)
        cfg["accounts"] = self.cfg["accounts"]
        c = self.center({SID_LIVE: "⚙ working"}, procdirs={os.getpid(): str(self.alt_cfg)}, cfg=cfg)
        self.assertEqual(len(c.real_cfgs), 1)  # one real folder scanned once
        rows = c.tick()["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["account"], "alt")

    def test_unknown_config_dir_gets_visible_question_mark_label(self):
        session_file(self.main_cfg, os.getpid(), SID_LIVE)
        r = self.center(procdirs={os.getpid(): "/somewhere/.claude-mystery"}).tick()
        self.assertEqual(r["rows"][0]["account"], "?.claude-mystery")

    def test_proc_env_parsing(self):
        c = ac.Center(self.cfg, ss=ss, sdir=self.sdir)
        class P:  # stub subprocess.run for ps -E
            returncode, stderr = 0, ""
            def __init__(self, out): self.stdout = out
        real = ac.subprocess.run
        try:
            ac.subprocess.run = lambda *a, **k: P("claude --x FOO=1 CLAUDE_CONFIG_DIR=/a/b HOME=/h")
            self.assertEqual(c.proc_config_dir(1), "/a/b")
            ac.subprocess.run = lambda *a, **k: P("claude --x FOO=1 HOME=/h")
            self.assertEqual(c.proc_config_dir(1), c.default_dir)
        finally:
            ac.subprocess.run = real

    def test_kind(self):
        self.assertEqual(ac.kind_of({"tmux": "h:@1.%5"}, True), "tmux")
        self.assertEqual(ac.kind_of({"tmux": "h:@1.%5"}, False), "pane gone")
        self.assertEqual(ac.kind_of({"kind": "bg"}, None), "bg")
        self.assertEqual(ac.kind_of({"kind": "interactive", "entrypoint": "ide"}, None), "desktop")
        self.assertEqual(ac.kind_of({"kind": "never-seen-before"}, None), "desktop")

    def test_ps_not_forked_twice_for_same_process(self):
        calls = []
        real = ss.subprocess.run
        ss.CLAUDE_PROC.clear()
        session_file(self.main_cfg, os.getpid(), SID_LIVE)
        try:
            ss.subprocess.run = lambda *a, **k: (calls.append(a), real(*a, **k))[1]
            ss.live_sessions([self.main_cfg])
            ss.live_sessions([self.main_cfg])
        finally:
            ss.subprocess.run = real
        self.assertEqual(len(calls), 1)


class TestLanes(Fixture):
    def test_lane_of(self):
        self.assertEqual(ac.lane_of("👤 approve prompt", 5, 9), "waiting")
        self.assertEqual(ac.lane_of("✓ done", 5, 0), "ready")
        self.assertEqual(ac.lane_of("✓ done", 5, 5), "idle")
        self.assertEqual(ac.lane_of("⚙ working", 5, 0), "working")
        self.assertEqual(ac.lane_of("⏳ 2 agents", 5, 0), "working")

    def test_tick_lanes_and_order(self):
        pid = os.getpid()
        for i, (sid, up) in enumerate([("w1", 500), ("w2", 100), ("r1", 300), ("k1", 400), ("i1", 200)]):
            session_file(self.main_cfg, pid + i * 1_000_000, sid, statusUpdatedAt=up * 1000, tmux=None)
            self.transcript(self.main_cfg, sid)
        badges = {"w1": "👤 1 waiting on you", "w2": "👤 1 waiting on you", "r1": "✓ done", "k1": "⚙ working", "i1": "✓ done"}
        c = self.center(badges)
        self.sdir.mkdir()
        (self.sdir / "seen.json").write_text(json.dumps({"i1": 200_000}))
        # only the first pid is alive; fake liveness for the others
        c.ss = type("S", (), {"live_sessions": staticmethod(lambda cfgs: [
            {"cfg": self.main_cfg.resolve(), "session": s, "pid": pid + i * 1_000_000, "cwd": "/tmp/p", "status": "busy", "waitingFor": "",
             "transcript": self.main_cfg.resolve() / "projects" / "-tmp-proj" / f"{s}.jsonl"} for i, s in enumerate(["w1", "w2", "r1", "k1", "i1"])]),
            "state_of": staticmethod(lambda a: (badges[Path(a).stem], None, "")), "pending_ask": staticmethod(ss.pending_ask)})
        rows = c.tick()["rows"]
        self.assertEqual([(r["id"], r["lane"]) for r in rows],
                         [("w2", "waiting"), ("w1", "waiting"), ("r1", "ready"), ("k1", "working"), ("pane:%5", "other"),
                          ("i1", "idle")])  # no session names pane %5 (tmux=None), so it is an "other" pane

    def test_seen_moves_ready_to_idle_and_back(self):
        session_file(self.main_cfg, os.getpid(), "s1", statusUpdatedAt=1000)
        self.transcript(self.main_cfg, "s1")
        c = self.center({"s1": "✓ done"})
        self.assertEqual(c.tick()["rows"][0]["lane"], "ready")
        c.mark_seen("s1", 1000)
        self.assertEqual(c.tick()["rows"][0]["lane"], "idle")
        session_file(self.main_cfg, os.getpid(), "s1", statusUpdatedAt=2000)  # a new turn ended
        self.assertEqual(c.tick()["rows"][0]["lane"], "ready")

    def test_looking_at_the_pane_marks_it_seen(self):
        session_file(self.main_cfg, os.getpid(), "s1", statusUpdatedAt=1000)
        self.transcript(self.main_cfg, "s1")
        looked = {"%5": {"window": "@1", "session": "home", "index": "1", "active": True, "window_active": True,
                         "attached": True, "next": ""}}
        c = self.center({"s1": "✓ done"}, panes=looked)
        self.assertEqual(c.tick(persist=True)["rows"][0]["lane"], "ready")  # attached but iTerm hidden: not focused
        c.focused_windows = lambda: {"@1"}
        self.assertEqual(c.tick(persist=True)["rows"][0]["lane"], "idle")
        self.assertEqual(json.loads((self.sdir / "seen.json").read_text())["s1"], 1000)

    def test_ask_priority(self):
        pend = {"tool": "Bash", "input": "pnpm db:migrate", "question": "Which?"}
        self.assertEqual(ac.ask_for("👤 approve prompt", pend, ["x"]), "approve prompt · Bash(pnpm db:migrate)")
        self.assertEqual(ac.ask_for("👤 1 waiting on you", pend, ["x"]), 'question · "Which?"')
        self.assertEqual(ac.ask_for("👤 1 waiting on you", {}, ["gcloud auth login"]), "your turn · gcloud auth login")
        self.assertEqual(ac.ask_for("👤 1 waiting on you", {}, []), "👤 1 waiting on you")

    def test_open_items_reads_only_open_ones(self):
        (self.main_cfg / "pending").mkdir()
        (self.main_cfg / "pending" / "s1.jsonl").write_text(
            json.dumps({"status": "done", "cmd": "old"}) + "\n" + json.dumps({"status": "open", "cmd": "gcloud auth login"}) + "\n")
        self.assertEqual(ac.open_items(self.main_cfg, "s1"), ["gcloud auth login"])

    def test_waiting_row_carries_pending_ask(self):
        session_file(self.main_cfg, os.getpid(), "s1")
        self.transcript(self.main_cfg, "s1", [tool_line("tool_use", {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "rm -rf x"}})])
        r = self.center({"s1": "👤 approve prompt"}).tick()["rows"][0]
        self.assertEqual(r["ask"], "approve prompt · Bash(rm -rf x)")


class TestConfig(unittest.TestCase):
    def run_cfg(self, content, **env):
        d = Path(tempfile.mkdtemp())
        p = d / "config.json"
        if content is not None:
            p.write_text(content)
        r = subprocess.run([str(HERE / "agent-center"), "--version"], capture_output=True, text=True,
                           env={**os.environ, "AGENT_CENTER_CONFIG": str(p)})
        return r, p

    def test_missing_config(self):
        r, p = self.run_cfg(None)
        self.assertEqual(r.returncode, 1)
        self.assertIn(str(p), r.stderr)

    def test_invalid_config(self):
        r, p = self.run_cfg("{nope")
        self.assertEqual(r.returncode, 1)
        self.assertIn(str(p), r.stderr)

    def test_missing_folder(self):
        r, p = self.run_cfg(json.dumps({"accounts": [{"label": "x", "config": "/nonexistent/.claude-zzz"}]}))
        self.assertEqual(r.returncode, 1)
        self.assertIn("/nonexistent/.claude-zzz", r.stderr)


class TestPendingAsk(Fixture):
    def ask(self, lines):
        self.transcript(self.main_cfg, "t", lines)
        return ss.pending_ask(self.main_cfg / "projects" / "-tmp-proj" / "t.jsonl")

    def use(self, i, name, inp, **extra):
        return json.dumps({"type": "assistant", **extra, "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}})

    def result(self, i):
        return json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": "ok"}]}})

    def test_pending_bash(self):
        r = self.ask([self.use("a", "Read", {"file_path": "/x"}), self.result("a"), self.use("b", "Bash", {"command": "pnpm\n  db:migrate " + "x" * 80})])
        self.assertEqual(r["tool"], "Bash")
        self.assertTrue(r["input"].startswith("pnpm db:migrate x"))
        self.assertLessEqual(len(r["input"]), 60)
        self.assertNotIn("question", r)

    def test_first_string_field_when_no_command(self):
        self.assertEqual(self.ask([self.use("a", "Edit", {"n": 3, "file_path": "/p/f.py"})]), {"tool": "Edit", "input": "/p/f.py"})

    def test_open_question(self):
        r = self.ask([self.use("q", "AskUserQuestion", {"questions": [{"question": "Which palette?"}]})])
        self.assertEqual(r["question"], "Which palette?")
        self.assertEqual(r["tool"], "AskUserQuestion")

    def test_nothing_pending(self):
        self.assertEqual(self.ask([self.use("a", "Bash", {"command": "ls"}), self.result("a")]), {})

    def test_sidechain_ignored_and_partial_first_line_skipped(self):
        r = self.ask([self.use("s", "Bash", {"command": "side"}, isSidechain=True)])
        self.assertEqual(r, {})
        big = ["x" * 300_000, self.use("b", "Bash", {"command": "tail-cmd"})]
        self.assertEqual(self.ask(big)["input"], "tail-cmd")


class TestStatusLine(unittest.TestCase):
    def line(self, snap):
        d = Path(tempfile.mkdtemp())
        if snap is not None:
            (d / "snapshot.json").write_text(json.dumps(snap))
        os.environ["AGENT_CENTER_STATE"] = str(d)
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                ac.cmd_status_line()
            return buf.getvalue().strip()
        finally:
            del os.environ["AGENT_CENTER_STATE"]

    def rows(self):
        mk = lambda lane, badge: {"lane": lane, "badge": badge}
        return [mk("waiting", "👤 x")] * 3 + [mk("ready", "✓ done")] * 2 + [mk("working", "⚙ working")] * 4 + [mk("working", "⏳ 1 shell")] * 2 + [mk("idle", "✓ done")]

    def test_fresh(self):
        self.assertEqual(self.line({"written_at": time.time(), "rows": self.rows()}), "👤 3 · ● 2 · ⚙ 4 · ⏳ 2")

    def test_zero_counts_omitted_and_all_clear(self):
        self.assertEqual(self.line({"written_at": time.time(), "rows": [{"lane": "idle", "badge": "✓ done"}]}), "✓")
        self.assertEqual(self.line({"written_at": time.time(), "rows": [{"lane": "ready", "badge": "✓ done"}]}), "● 1")

    def test_stale(self):
        self.assertEqual(self.line({"written_at": time.time() - 31, "rows": self.rows()}), "⚠ agent-center down")

    def test_missing(self):
        self.assertEqual(self.line(None), "⚠ agent-center down")


class TestFleet(unittest.TestCase):
    def test_fleet_rows_from_fixture_manifest(self):
        d = Path(tempfile.mkdtemp())
        (d / "manifest.json").write_text(json.dumps({
            "steps": {"a": {"prompt": "prompts/a.txt"}, "b": {"prompt": "prompts/b.txt", "blocked_by": ["a"]}}}))
        r = ac.fleet_rows(str(d / "manifest.json"))
        self.assertIsNone(r["error"], r)
        self.assertEqual([s["step"] for s in r["steps"]], ["a", "b"])
        self.assertEqual(r["steps"][1]["blocked_by"], "a")
        self.assertEqual(r["steps"][0]["state"], "pending")

    def test_failing_fleet_status_becomes_the_error_line(self):
        r = ac.fleet_rows("/nonexistent/manifest.json")
        self.assertIn("FleetError", r["error"])
        self.assertEqual(r["steps"], [])


class TestNoLiveSideEffects(unittest.TestCase):
    def test_fleet_default_is_a_stub_never_the_real_one(self):
        self.assertNotEqual(Path(ac.FLEET).resolve(), REAL_FLEET.resolve())
        self.assertEqual(Path(ac.FLEET), STUB_FLEET)

    def test_guard_refuses_the_real_fleet_and_osascript(self):
        for argv in ([str(REAL_FLEET), "status", "/x"], ["osascript", "-e", "x"], ["sh", "-c", "osascript -e x"]):
            with self.assertRaises(AssertionError):
                subprocess.run(argv)

    def test_centers_use_temp_state_dirs(self):
        self.assertNotIn(str(Path.home() / ".claude/state"), str(Fixture.__dict__.get("sdir", "")))
        c = ac.Center({"accounts": [], "fleets": ["/nonexistent/m.json"], "list_width": "35%", "layouts": ac.parse_layouts({}, "test"), "refresh_seconds": 1}, ss=ss, sdir=STUB_DIR)
        self.assertIn("FleetError", c.fleets()[0]["error"])


class TestView(unittest.TestCase):
    def test_selection_survives_refresh_and_tab(self):
        mk = lambda i, lane: {"id": i, "lane": lane, "account": "a", "name": i, "badge": "b", "ask": "a", "since": 0, "next": "", "kind": "tmux"}
        v = ac.View()
        v.set_snapshot({"rows": [mk("1", "waiting"), mk("2", "ready"), mk("3", "working")], "fleets": [], "errors": []})
        v.move(1)
        self.assertEqual(v.sel_id, "2")
        v.set_snapshot({"rows": [mk("0", "waiting"), mk("1", "waiting"), mk("2", "ready"), mk("3", "working")], "fleets": [], "errors": []})
        self.assertEqual(v.sel_id, "2")
        v.next_lane()
        self.assertEqual(v.sel_id, "3")
        self.assertEqual(ac.cut("abcdefghij", 5), "abcd…")


class FakeTmux:
    """Replaces ac.tmux: answers by the first tmux argument; records every call."""
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, *args):
        self.calls.append(args)
        a = self.answers.get(args[0], "")
        if isinstance(a, Exception):
            raise a
        return a(args) if callable(a) else a


def run_quietly(cfg=None):
    """cmd_run with curses, signals, atexit and the loan file stubbed out."""
    import unittest.mock as mock
    with mock.patch("curses.wrapper"), mock.patch.object(ac.signal, "signal"), mock.patch.object(ac.atexit, "register"), \
            mock.patch.object(ac.Loan, "give_back", return_value=None):
        ac.cmd_run(cfg or {"list_width": "35%", "layouts": ac.parse_layouts({}, "test")})


class Patched(unittest.TestCase):
    def patch_tmux(self, answers):
        fake = FakeTmux(answers)
        real = ac.tmux
        ac.tmux = fake
        self.addCleanup(setattr, ac, "tmux", real)
        return fake


class TestCommandSession(Patched):
    def test_run_outside_command_session_refuses(self):
        self.patch_tmux({"display-message": "home\n"})
        with self.assertRaises(SystemExit) as cm:
            ac.guard_run("%9")
        self.assertEqual(cm.exception.code, 1)

    def test_second_tui_refused(self):
        self.patch_tmux({"display-message": "command\n", "list-panes": "%9\t0\tagent-center run\n%4\t0\t/x/agent-center run\n"})
        with self.assertRaises(SystemExit):
            ac.guard_run("%9")

    def test_only_tui_in_command_session_passes(self):
        self.patch_tmux({"display-message": "command\n", "list-panes": "%9\t0\t/x/agent-center run\n%5\t0\tzsh\n%4\t1\t/x/agent-center run\n%3\t0\tvim agent-center-notes\n"})
        ac.guard_run("%9")

    def test_dead_tui_pane_does_not_block_run(self):
        self.patch_tmux({"display-message": "command\n", "list-panes": "%4\t1\t/x/agent-center run\n"})
        ac.guard_run("%9")

    def test_rename_window_targets_own_pane(self):
        import unittest.mock as mock
        fake = self.patch_tmux({"display-message": "command\n", "list-panes": ""})
        with mock.patch.dict(os.environ, {"TMUX": "x", "TMUX_PANE": "%42"}):
            run_quietly()
        self.assertIn(("rename-window", "-t", "%42", "command"), fake.calls)

    def open_with(self, exists, panes, inside):
        import unittest.mock as mock
        fake = self.patch_tmux({"list-panes": panes, "new-session": "%1\n", "new-window": "%2\n"})
        env = {"TMUX": "x"} if inside else {}
        out = io.StringIO()
        with mock.patch.object(ac, "command_session_exists", lambda: exists), mock.patch.dict(os.environ, env), redirect_stdout(out), \
                mock.patch.object(ac, "ensure_stage"), mock.patch.object(ac.Loan, "give_back", return_value=None):
            if not inside:
                os.environ.pop("TMUX", None)
            ac.cmd_open()
        return [c[0] for c in fake.calls], fake.calls, out.getvalue()

    def test_open_no_session(self):
        for inside in (True, False):
            names, calls, out = self.open_with(False, "", inside)
            opts = ["set-option"] * 3  # detach-on-destroy, remain-on-exit, @agent_center_tui
            self.assertEqual(names, ["new-session", *opts, "switch-client"] if inside else ["new-session", *opts])
            self.assertEqual("attach with" in out, not inside)

    def test_open_live_tui_only_switches(self):
        for inside in (True, False):
            names, _, out = self.open_with(True, "%4\t0\t/x/agent-center run\n", inside)
            opts = ["set-option"] * 3
            self.assertEqual(names, ["list-panes", "list-panes", *opts, "switch-client"] if inside else ["list-panes", "list-panes", *opts])

    def test_open_dead_tui_respawns(self):
        for inside in (True, False):
            names, calls, _ = self.open_with(True, "%4\t1\t/x/agent-center run\n", inside)
            self.assertEqual(names[:3], ["list-panes", "list-panes", "respawn-pane"])
            self.assertEqual(calls[2][:4], ("respawn-pane", "-k", "-t", "%4"))
            self.assertEqual(names[-1] == "switch-client", inside)

    def test_open_session_without_tui_creates_window(self):
        names, calls, _ = self.open_with(True, "%5\t0\tzsh\n", True)
        self.assertEqual(names, ["list-panes", "list-panes", "new-window", "set-option", "set-option", "set-option", "switch-client"])



class TestRound2(Fixture, Patched):
    def live(self, sid, **kw):
        return {"cfg": self.main_cfg.resolve(), "session": sid, "pid": os.getpid(), "cwd": "/tmp/p", "status": "busy",
                "waitingFor": "", "transcript": None, **kw}

    # 1
    def test_badge_cache_sees_subagent_transcripts_and_never_serves_running_or_waiting(self):
        session_file(self.main_cfg, os.getpid(), "s1")
        self.transcript(self.main_cfg, "s1")
        calls = []
        c = self.center()
        c.ss = type("S", (), {"live_sessions": staticmethod(ss.live_sessions), "pending_ask": staticmethod(ss.pending_ask),
                              "state_of": staticmethod(lambda a: (calls.append(a), (badge[0], None, ""))[1])})
        badge = ["✓ done"]
        c.tick()
        c.tick()
        self.assertEqual(len(calls), 1)  # cached
        sub = self.main_cfg / "projects" / "-tmp-proj" / "s1" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-a.jsonl").write_text("{}\n")
        c.tick()
        self.assertEqual(len(calls), 2)  # a subagent file appeared
        os.utime(sub, (time.time() + 50, time.time() + 50))
        c.tick()
        self.assertEqual(len(calls), 3)  # and the subagent dir changed
        walks = []
        real_rglob = Path.rglob
        Path.rglob = lambda self_, pat: (walks.append(1), real_rglob(self_, pat))[1]
        try:
            c.tick()
            c.tick()
        finally:
            Path.rglob = real_rglob
        self.assertEqual(walks, [])  # nothing changed: the subagent tree is not walked again
        badge[0] = "⏳ 1 agent"
        len(calls)
        tr = self.main_cfg / "projects" / "-tmp-proj" / "s1.jsonl"
        os.utime(tr, (time.time() + 90, time.time() + 90))
        c.tick()
        n = len(calls)
        c.tick()
        c.tick()
        self.assertEqual(len(calls), n + 2)  # ⏳ is recomputed every tick

    # 2
    def test_no_transcript_waiting(self):
        session_file(self.main_cfg, os.getpid(), "s1", status="waiting", waitingFor="permission prompt")
        r = self.center().tick()["rows"][0]
        self.assertEqual((r["lane"], r["badge"], r["ask"]), ("waiting", "👤 permission prompt", "permission prompt (no transcript)"))
        session_file(self.main_cfg, os.getpid(), "s1", status="waiting")
        self.assertEqual(self.center().tick()["rows"][0]["ask"], "input needed (no transcript)")

    def test_no_transcript_busy(self):
        session_file(self.main_cfg, os.getpid(), "s1", status="busy")
        r = self.center().tick()["rows"][0]
        self.assertEqual((r["lane"], r["badge"]), ("working", "⚙ working (no transcript)"))

    def test_no_transcript_otherwise_is_a_new_session(self):
        session_file(self.main_cfg, os.getpid(), "s1", status="shell")
        r = self.center().tick()["rows"][0]
        self.assertEqual((r["lane"], r["badge"]), ("idle", "new session"))

    # 4
    def test_focused_windows(self):
        c = ac.Center(self.cfg, ss=ss, sdir=self.sdir)
        self.patch_tmux({"show": "off\n"})
        self.assertEqual(c.focused_windows(), set())
        c.focus_events = None  # `r` forgets the cached option
        self.patch_tmux({"show": "on\n", "list-clients": "attached,focused,UTF-8\t@3\nattached,UTF-8\t@4\n"})
        self.assertEqual(c.focused_windows(), {"@3"})

    # 5
    def test_layout_never_overlaps(self):
        for h in range(1, 70):
            top, body_h = ac.layout(h)
            self.assertLessEqual(top + body_h, max(top, h - 1), h)  # the body ends above the footer row

    # 6 + 7
    def row(self, **kw):
        return {"id": "s1", "name": "n", "kind": "tmux", "pane": "%7", "window": "@old", "tmux_session": "home", "config": "/x", **kw}

    def jump_tmux(self, **answers):
        base = {"list-clients": "5\tc1\thome\n9\tc2\tother\n",
                "display-message": "@new\thome\n", "list-panes": "%1\n%7\n%8\n"}
        return self.patch_tmux({**base, **answers})

    def test_jump_uses_current_window_and_most_recent_client(self):
        import unittest.mock as mock
        fake = self.jump_tmux()
        c = ac.Center(self.cfg, ss=ss, sdir=self.sdir)
        c.mark_seen = lambda *a: None
        relaid = []
        with mock.patch.object(ac, "relayout_window", lambda w, table: relaid.append((w, table))):
            c.jump(self.row())
        self.assertIn(("set-option", "-w", "-t", "@new", "@agent_center_focus", "%7"), fake.calls)
        self.assertIn(("set-option", "-w", "-t", "@new", "@agent_center_layout", "focus"), fake.calls)
        self.assertEqual([w for w, _ in relaid], ["@new"])  # the count-based layout code does the swap and the sizing
        self.assertNotIn("@old", [x for call in fake.calls for x in call])
        self.assertIn(("switch-client", "-c", "c2", "-t", "%7"), fake.calls)
        self.assertFalse([x for x in fake.calls if x[0] in ("swap-pane", "select-layout")])

    def test_jump_pane_gone_does_not_swap(self):
        fake = self.jump_tmux(**{"display-message": RuntimeError("can't find pane")})
        c = ac.Center(self.cfg, ss=ss, sdir=self.sdir)
        with self.assertRaises(RuntimeError) as cm:
            c.jump(self.row())
        self.assertIn("gone", str(cm.exception))
        self.assertFalse([x for x in fake.calls if x[0] == "swap-pane"])

    def test_jump_without_client(self):
        fake = self.jump_tmux(**{"list-clients": ""})
        c = ac.Center(self.cfg, ss=ss, sdir=self.sdir)
        for row in (self.row(), self.row(kind="bg")):
            with self.assertRaises(RuntimeError) as cm:
                c.jump(row)
            self.assertEqual(str(cm.exception), "no tmux client attached")
        self.assertFalse([x for x in fake.calls if x[0] in ("swap-pane", "new-window")])

    def test_bg_attach_targets_the_most_recent_other_session(self):
        fake = self.jump_tmux(**{"list-sessions": "5 home\n9 other\n", "new-window": "%70\n"})
        ac.Center(self.cfg, ss=ss, sdir=self.sdir).jump(self.row(kind="bg"))
        nw = [x for x in fake.calls if x[0] == "new-window"][0]
        self.assertEqual(nw[5:7], ("-t", "other:"))

    # 8
    def test_seen_merge_keeps_a_concurrent_jump_mark(self):
        session_file(self.main_cfg, os.getpid(), "s1", statusUpdatedAt=1000)
        self.transcript(self.main_cfg, "s1")
        looked = {"%5": {"window": "@1", "session": "home", "index": "1", "active": True, "window_active": True, "attached": True, "next": ""}}
        c = self.center({"s1": "✓ done"}, panes=looked)
        c.focused_windows = lambda: {"@1"}
        real, n = c.load_seen, []
        def racing():
            n.append(1)
            if len(n) == 2:  # the re-read just before the write: a `jump` landed in between
                return {**real(), "other": 777}
            return real()
        c.load_seen = racing
        c.tick(persist=True)
        saved = json.loads((self.sdir / "seen.json").read_text())
        self.assertEqual(saved, {"s1": 1000, "other": 777})

    # 9
    def test_non_numeric_fields_are_an_error_line_not_a_crash(self):
        session_file(self.main_cfg, os.getpid(), "s1")
        session_file(self.main_cfg, 4242, "s2")
        f = self.main_cfg / "sessions" / "4242.json"
        f.write_text(f.read_text().replace('"pid": 4242', '"pid": "abc"'))
        session_file(self.main_cfg, 4343, "s3", statusUpdatedAt="soon")
        r = self.center().tick()
        self.assertEqual([x["id"] for x in r["rows"]], ["s1"])
        self.assertEqual(len([e for e in r["errors"] if "non-numeric" in e]), 2)

    def test_missing_fleet_binary_is_that_fleets_error(self):
        r = ac.fleet_rows("/m/manifest.json", fleet_bin=Path("/nonexistent/fleet"))
        self.assertIn("/nonexistent/fleet", r["error"])

    def test_tmux_down_still_shows_rows_with_an_error(self):
        session_file(self.main_cfg, os.getpid(), "s1", tmux=None)
        c = self.center()
        def down():
            raise RuntimeError("no server running")
        c.list_panes = down
        r = c.tick()
        self.assertEqual(len(r["rows"]), 1)
        self.assertTrue(any("tmux is down" in e for e in r["errors"]))

    def test_one_bad_session_does_not_hide_the_others(self):
        session_file(self.main_cfg, os.getpid(), "good")
        session_file(self.main_cfg, os.getpid() + 1, "bad")  # pid not alive: not a row; use a stub instead
        c = self.center()
        c.ss = type("S", (), {"live_sessions": staticmethod(lambda cfgs: [
            self.live("good", pid=os.getpid()), self.live("bad", pid=os.getpid() + 1)]),
            "state_of": staticmethod(lambda a: ("✓ done", None, "")), "pending_ask": staticmethod(ss.pending_ask)})
        def boom(pid, ps):
            if pid != os.getpid():
                raise RuntimeError("ps -E failed")
            return "main", str(self.main_cfg)
        c.label_of = boom
        r = c.tick()
        self.assertEqual([x["id"] for x in r["rows"]], ["good"])
        self.assertTrue(any("ps -E failed" in e for e in r["errors"]))

    # 10
    def test_pending_ask_cut_exactly_on_a_line_start_keeps_that_line(self):
        use = json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "kept"}}]}}) + "\n"
        junk = b"j" * (ss.PENDING_TAIL - len(use.encode()) - 1) + b"\n"
        p = self.main_cfg / "t.jsonl"
        p.write_bytes(b"older line\n" + junk + use.encode())
        self.assertEqual(os.path.getsize(p) - ss.PENDING_TAIL, len(b"older line\n") )
        self.assertEqual(ss.pending_ask(p)["input"], "kept")

    def test_memo_is_not_kept_for_misses_and_expires_for_hits(self):
        ss.CLAUDE_PROC.clear()
        calls = []
        real = ss.subprocess.run
        class R:
            def __init__(self, out): self.stdout = out
        out = ["nothing"]
        ss.subprocess.run = lambda *a, **k: (calls.append(1), R(out[0]))[1]
        try:
            self.assertFalse(ss.runs_claude(1, "x", "claude"))
            self.assertFalse(ss.runs_claude(1, "x", "claude"))
            self.assertEqual(len(calls), 2)  # a False is never cached
            out[0] = "claude --foo"
            self.assertTrue(ss.runs_claude(1, "x", "claude"))
            self.assertTrue(ss.runs_claude(1, "x", "claude"))
            self.assertEqual(len(calls), 3)
            ss.CLAUDE_PROC[(1, "x", "claude")] -= 61
            out[0] = "bash"
            self.assertFalse(ss.runs_claude(1, "x", "claude"))  # expired: re-checked
        finally:
            ss.subprocess.run = real


class TestRound3(Fixture, Patched):
    def test_bg_attach_avoids_the_command_session(self):
        fake = self.patch_tmux({"list-clients": "5\tc1\tcommand\n", "list-sessions": "99 command\n50 home\n70 other\n",
                                "new-window": "%77\n"})
        row = {"id": "s1", "name": "n", "kind": "bg", "config": "/x"}
        ac.Center(self.cfg, ss=ss, sdir=self.sdir).jump(row)
        nw = [c for c in fake.calls if c[0] == "new-window"][0]
        self.assertEqual(nw[1:7], ("-d", "-P", "-F", "#{pane_id}", "-t", "other:"))
        self.assertIn(("switch-client", "-c", "c1", "-t", "%77"), fake.calls)

    def test_bg_attach_with_only_the_command_session_fails(self):
        fake = self.patch_tmux({"list-clients": "5\tc1\tcommand\n", "list-sessions": "99 command\n"})
        with self.assertRaises(RuntimeError) as cm:
            ac.Center(self.cfg, ss=ss, sdir=self.sdir).jump({"id": "s1", "name": "n", "kind": "bg", "config": "/x"})
        self.assertIn("no tmux session besides", str(cm.exception))
        self.assertFalse([c for c in fake.calls if c[0] == "new-window"])

    def test_tmux_down_label(self):
        self.assertEqual(ac.kind_of({"tmux": "h:@1.%5"}, False, tmux_down=True), "tmux down")
        session_file(self.main_cfg, os.getpid(), "s1")
        c = Fixture.center(self)
        def down():
            raise RuntimeError("no server running")
        c.list_panes = down
        self.assertEqual(c.tick()["rows"][0]["kind"], "tmux down")

    def test_focus_events_read_once(self):
        c = ac.Center(self.cfg, ss=ss, sdir=self.sdir)
        fake = self.patch_tmux({"show": "on\n", "list-clients": ""})
        c.focused_windows()
        c.focused_windows()
        self.assertEqual(len([x for x in fake.calls if x[0] == "show"]), 1)


class TestIdleLane(unittest.TestCase):
    def snap(self, extra=()):
        mk = lambda i, lane, **kw: {"id": i, "lane": lane, "account": "a", "name": i, "badge": "✓ done", "ask": "", "since": 0,
                                    "next": "", "kind": "tmux", "pane": "%1", **kw}
        return {"rows": [mk("w", "waiting"), mk("k", "working"), mk("i1", "idle"), mk("i2", "idle", badge="new session"), *extra],
                "fleets": [], "errors": []}

    def test_idle_rows_are_always_listed_and_selectable(self):
        v = ac.View()
        v.set_snapshot(self.snap())
        self.assertEqual([r["id"] for r in v.selectable], ["w", "k", "i1", "i2"])
        self.assertIn(("✓ IDLE (2)", "dim", None), v.lines(120, 0))  # a plain title, like the other lanes
        self.assertTrue(all(any(rid == i for _, _, rid in v.lines(120, 0)) for i in ("i1", "i2")))
        v.next_lane()
        v.next_lane()
        self.assertEqual(v.sel_id, "i1")
        v.move(1)
        self.assertEqual((v.sel_id, v.selected()["badge"]), ("i2", "new session"))

    def test_new_session_row_uses_file_name_or_cwd_basename(self):
        class T(Fixture):
            def runTest(self): pass
        f = T()
        f.setUp()
        session_file(f.main_cfg, os.getpid(), "s1", status="shell", name=None)
        r = f.center().tick()["rows"][0]
        self.assertEqual((r["badge"], r["name"]), ("new session", "proj"))


class TestSelectionStability(unittest.TestCase):
    def row(self, i, lane, since=0):
        return {"id": i, "lane": lane, "account": "a", "name": i, "badge": "b", "ask": "", "since": since, "next": "", "kind": "tmux", "pane": f"%{i}"}

    def snap(self, *rows):
        rows = sorted(rows, key=lambda r: (ac.LANES.index(r["lane"]), r["since"]))
        return {"rows": rows, "fleets": [], "errors": []}

    def test_selection_follows_the_id_through_reorders_and_lane_changes(self):
        v = ac.View()
        v.set_snapshot(self.snap(self.row("a", "working", 1), self.row("b", "working", 2), self.row("c", "idle", 3), self.row("d", "idle", 4)))
        v.sel_id = "d"
        v.set_snapshot(v.snap)
        # a flips to ready, c to waiting, b gets an older timestamp: every position changes, d must stay selected
        v.set_snapshot(self.snap(self.row("a", "ready", 9), self.row("b", "working", 0), self.row("c", "waiting", 5), self.row("d", "idle", 4)))
        self.assertEqual(v.sel_id, "d")
        self.assertEqual(v.selected()["id"], "d")

    def test_row_moving_into_the_idle_lane_keeps_the_selection(self):
        v = ac.View()
        v.set_snapshot(self.snap(self.row("a", "working", 1), self.row("b", "working", 2), self.row("c", "working", 3)))
        v.sel_id = "b"
        v.set_snapshot(self.snap(self.row("a", "working", 1), self.row("b", "idle", 2), self.row("c", "working", 3)))
        self.assertEqual(v.sel_id, "b")
        self.assertEqual([r["id"] for r in v.selectable], ["a", "c", "b"])
        self.assertTrue(any(rid == "b" for _, _, rid in v.lines(120, 0)))
        v.move(-1)
        self.assertEqual((v.sel_id, v.sel_idx), ("c", 1))

    def test_first_highlight_keeps_the_selection_before_any_key(self):
        v = ac.View()
        v.set_snapshot(self.snap(self.row("a", "ready", 1), self.row("b", "working", 2)))
        v.set_snapshot(self.snap(self.row("a", "idle", 1), self.row("b", "working", 2), self.row("n", "waiting", 0)))
        self.assertEqual(v.sel_id, "a")

    def test_a_new_session_id_in_the_same_pane_keeps_the_selection(self):
        v = ac.View()
        v.set_snapshot(self.snap(self.row("a", "working", 1), self.row("b", "working", 2)))
        v.sel_id = "b"
        v.set_snapshot(self.snap(self.row("a", "working", 1), {**self.row("b2", "idle", 3), "pane": "%b"}))
        self.assertEqual(v.sel_id, "b2")

    def test_vanished_row_gets_the_selection_back_when_it_returns(self):
        v = ac.View()
        full = self.snap(self.row("a", "working", 1), self.row("b", "working", 2), self.row("c", "ready", 0))
        v.set_snapshot(full)
        v.sel_id = "b"
        v.set_snapshot(self.snap(self.row("a", "working", 1), self.row("c", "ready", 0)))
        self.assertEqual(v.sel_id, "a")  # nearest row of the same lane
        v.set_snapshot(full)
        self.assertEqual(v.sel_id, "b")

    def test_vanished_row_with_no_lane_mates_selects_the_first_row(self):
        v = ac.View()
        v.set_snapshot(self.snap(self.row("a", "working", 1), self.row("z", "ready", 2)))
        v.sel_id = "z"
        v.set_snapshot(self.snap(self.row("a", "working", 1), self.row("y", "waiting", 0)))
        self.assertEqual(v.sel_id, "y")  # first row

    def test_q_needs_confirmation(self):
        v = ac.View()
        self.assertFalse(v.quit_key(ord("q")))
        self.assertTrue(v.confirming)
        self.assertEqual(v.msg, "quit? y/n")
        self.assertFalse(v.quit_key(ord("x")))  # any other key cancels
        self.assertFalse(v.confirming)
        v.quit_key(ord("q"))
        self.assertTrue(v.quit_key(ord("y")))


class TestDetachOnDestroy(Patched):
    def test_open_sets_it_when_creating_the_session(self):
        import unittest.mock as mock
        fake = self.patch_tmux({})
        fake.answers["new-session"] = "%1\n"
        with mock.patch.object(ac, "command_session_exists", lambda: False), mock.patch.dict(os.environ, {"TMUX": "x"}), \
                mock.patch.object(ac, "ensure_stage"), mock.patch.object(ac.Loan, "give_back", return_value=None):
            ac.cmd_open()
        self.assertIn(("set-option", "-t", "=command:", "detach-on-destroy", "off"), fake.calls)

    def test_run_sets_it(self):
        import unittest.mock as mock
        fake = self.patch_tmux({"display-message": "command\n", "list-panes": ""})
        with mock.patch.dict(os.environ, {"TMUX": "x", "TMUX_PANE": "%42"}):
            run_quietly()
        self.assertIn(("set-option", "-t", "=command:", "detach-on-destroy", "off"), fake.calls)
        self.assertIn(("set-option", "-p", "-t", "%42", "remain-on-exit", "on"), fake.calls)
        self.assertIn(("set-option", "-p", "-t", "%42", "@agent_center_tui", "1"), fake.calls)


class TestRelayoutHooks(unittest.TestCase):
    """The shell command of each tmux.conf relayout hook, run with sh (what tmux run-shell does)."""

    def hooks(self):
        found = re.findall(r"run-shell -b '([^']*agent-center relayout[^']*)'", (HERE.parent / "tmux.conf").read_text())
        self.assertEqual(len(found), 5)
        return [re.sub(r"#\{\w+\}", "@0", c) for c in found]  # tmux expands formats before sh sees the command

    def sh(self, cmd, path):
        return subprocess.run(["/bin/sh", "-c", cmd], env={"PATH": path}, capture_output=True, text=True)

    def test_not_installed_is_a_quiet_exit_zero(self):
        empty = tempfile.mkdtemp()
        for cmd in self.hooks():
            p = self.sh(cmd, empty)
            self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""), cmd)

    def test_a_failure_keeps_its_code_and_prints_the_reason_on_stdout(self):
        d = Path(tempfile.mkdtemp())
        (d / "agent-center").write_text("#!/bin/sh\necho why-it-failed >&2\nexit 1\n")
        (d / "agent-center").chmod(0o755)
        for cmd in self.hooks():
            p = self.sh(cmd, str(d))
            self.assertEqual((p.returncode, p.stdout), (1, "why-it-failed\n"), cmd)


class TestSocketOverride(unittest.TestCase):
    def test_argv(self):
        import unittest.mock as mock
        with mock.patch.dict(os.environ, {"AGENT_CENTER_TMUX_SOCKET": "acc-x"}):
            self.assertEqual(ac.tmux_argv("list-panes", "-a"), ["tmux", "-L", "acc-x", "list-panes", "-a"])
        env = {k: v for k, v in os.environ.items() if k != "AGENT_CENTER_TMUX_SOCKET"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(ac.tmux_argv("list-panes"), ["tmux", "list-panes"])

    def test_every_call_site_uses_the_helper(self):
        src = (HERE / "agent-center").read_text()
        self.assertNotIn('["tmux"', src.replace('return ["tmux", *(', ""))


PS_FIXTURE = """    1     0   0.5   100
   10     1  10.0  1000
   11    10  20.0  2000
   12    11   5.0   500
   13     1  99.0 99999
junk line
"""


class TestPower(Fixture):
    def test_parse_and_tree_sum(self):
        table = ac.parse_ps(PS_FIXTURE)
        self.assertEqual(len(table), 5)
        self.assertEqual(ac.tree_sum(table, 10), (35.0, 3500))  # root + children + grandchildren, not the sibling tree
        self.assertEqual(ac.tree_sum(table, 12), (5.0, 500))
        self.assertEqual(ac.tree_sum(table, 999), (0.0, 0))

    def test_fmt_mem(self):
        self.assertEqual((ac.fmt_mem(300), ac.fmt_mem(1229)), ("300M", "1.2G"))

    def test_rows_and_totals_carry_power(self):
        me = os.getpid()
        session_file(self.main_cfg, me, "s1")
        c = self.center()
        c.ps_table = lambda: {me: (1, 10.0, 2048 * 1024), me + 1: (me, 30.0, 1024 * 1024)}
        r = c.tick()
        self.assertEqual((r["rows"][0]["cpu"], r["rows"][0]["rss_mb"]), (40.0, 3072))
        self.assertEqual((r["totals"]["cpu"], r["totals"]["rss_mb"]), (40.0, 3072))
        self.assertGreater(r["totals"]["ncpu"], 0)


class FakeServer(Patched):
    """A tiny tmux: panes with (window, session, stage, dead); swap-pane/kill-pane/join-pane move them; every call recorded."""
    def setUp(self):
        import unittest.mock as mock
        self.sdir = Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.sdir)])
        self.loan = ac.Loan(self.sdir)
        self.pane_state = {"%S": dict(window="@C", session="command", stage=True, dead=False),
                           "%T": dict(window="@C", session="command", stage=False, dead=False),
                           "%A": dict(window="@H", session="home", stage=False, dead=False),
                           "%B": dict(window="@H", session="home", stage=False, dead=False),
                           "%X": dict(window="@Z", session="home", stage=False, dead=False)}
        self.server = "100:200"
        self.made, self.relaid, self.events, self.window_relaid, self.cmd_relaid = [], [], [], [], []

        def swap(args):
            rest = args
            while rest:  # one tmux call may carry several swaps, separated by ";"
                one, rest = (rest[:rest.index(";")], rest[rest.index(";") + 1:]) if ";" in rest else (rest, ())
                s, t = one[one.index("-s") + 1], one[one.index("-t") + 1]
                for k in ("window", "session"):
                    self.pane_state[s][k], self.pane_state[t][k] = self.pane_state[t][k], self.pane_state[s][k]
                self.events.append(("swap", s, t, dict(self.loan_file())))
        self.fake = self.patch_tmux({
            "swap-pane": swap,
            "kill-pane": lambda a: self.pane_state.pop(a[a.index("-t") + 1]),
            "join-pane": lambda a: self.pane_state[a[a.index("-s") + 1]].update(window=a[a.index("-t") + 1], session="home"),
            "display-message": lambda a: self.server,
            "list-clients": ""})
        for target, repl in (("list_panes", lambda: {k: dict(v) for k, v in self.pane_state.items()}),
                             ("make_stage", lambda *a: self.made.append(1) or "%S2"),
                             ("relayout_command_window", lambda w, target=None: self.cmd_relaid.append(target)),
                             ("relayout_home", lambda w, table: self.relaid.append(w)),
                             ("relayout_window", lambda w, table: self.window_relaid.append(w))):
            p = mock.patch.object(ac, target, repl)
            p.start()
            self.addCleanup(p.stop)

    def loan_file(self):
        p = self.sdir / "loan.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def swaps(self):
        return [c for c in self.fake.calls if c[0] == "swap-pane"]

    def agent_home(self, pane="%A", window="@H"):
        return self.pane_state[pane]["window"] == window and self.pane_state[pane]["session"] == "home"


class TestLoan(FakeServer):
    def test_lend_writes_intent_before_the_swap_then_lent(self):
        self.loan.lend("%A")
        self.assertEqual(self.events[0][3]["status"], "lending")  # the record already existed when the swap ran
        self.assertEqual(self.events[0][3]["server"], "100:200")
        rec = self.loan_file()
        self.assertEqual((rec["status"], rec["agent"], rec["stage"], rec["home_window"]), ("lent", "%A", "%S", "@H"))
        self.assertEqual(self.pane_state["%A"]["session"], "command")

    def test_lending_the_same_pane_again_does_nothing(self):
        self.loan.lend("%A")
        self.loan.lend("%A")
        self.assertEqual(len(self.swaps()), 1)

    def test_lending_another_returns_the_first_before_swapping(self):
        self.loan.lend("%A")
        self.loan.lend("%B")
        self.assertTrue(self.agent_home("%A"))
        self.assertEqual(self.pane_state["%B"]["session"], "command")
        self.assertEqual(self.loan_file()["agent"], "%B")
        self.assertEqual(len(self.swaps()), 2)  # lend %A, then both swaps in one call: the stage never shows in between
        self.assertEqual(self.window_relaid, ["@H"])
        self.assertNotIn("prev", self.loan_file())
        self.loan.give_back()
        self.assertTrue(self.agent_home("%B"))

    def test_crash_on_either_side_of_the_double_swap_sends_everyone_home(self):
        before = {k: dict(v) for k, v in self.pane_state.items()}
        for ran in (False, True):
            self.loan.lend("%A")
            real = self.fake.answers["swap-pane"]

            def crash(args):
                if ran:
                    real(args)
                raise KeyboardInterrupt
            self.fake.answers["swap-pane"] = crash
            with self.assertRaises(KeyboardInterrupt):
                self.loan.lend("%B")
            self.fake.answers["swap-pane"] = real
            self.assertEqual(self.loan_file()["status"], "lending")
            self.assertIsNone(self.loan.give_back())
            self.assertEqual(self.pane_state, before, f"swaps ran: {ran}")
            self.assertEqual(self.loan_file(), {})

    def test_give_back_restores_positions_and_deletes_the_file(self):
        before = {k: dict(v) for k, v in self.pane_state.items()}
        self.loan.lend("%A")
        self.loan.give_back()
        self.assertEqual(self.pane_state, before)
        self.assertEqual(self.loan_file(), {})

    def test_two_give_backs_never_double_swap(self):
        before = {k: dict(v) for k, v in self.pane_state.items()}
        self.loan.lend("%A")
        stale = json.dumps(self.loan_file())
        self.loan.give_back()
        (self.sdir / "loan.json").write_text(stale)  # a second process still holding the old record
        self.loan.give_back()
        self.assertEqual(self.pane_state, before)  # position check: the agent is already home, so only the record goes
        self.assertEqual(len(self.swaps()), 2)
        self.assertEqual(self.loan_file(), {})

    def test_lending_record_where_the_swap_never_happened_is_just_dropped(self):
        (self.sdir / "loan.json").write_text(json.dumps({"agent": "%A", "stage": "%S", "home_window": "@H", "server": self.server, "status": "lending"}))
        self.loan.give_back()
        self.assertEqual(self.swaps(), [])
        self.assertEqual(self.loan_file(), {})

    def test_lending_record_where_the_swap_happened_is_swapped_back(self):
        self.pane_state["%A"].update(window="@C", session="command")
        self.pane_state["%S"].update(window="@H", session="home")
        (self.sdir / "loan.json").write_text(json.dumps({"agent": "%A", "stage": "%S", "home_window": "@H", "server": self.server, "status": "lending"}))
        self.loan.give_back()
        self.assertTrue(self.agent_home())
        self.assertEqual(self.pane_state["%S"]["session"], "command")

    def test_other_server_record_is_dropped_without_swapping_and_warns(self):
        self.loan.lend("%A")
        self.server = "999:1"  # tmux was restarted: pane ids are recycled
        warn = self.loan.give_back()
        self.assertIn("another tmux server", warn)
        self.assertEqual(len(self.swaps()), 1)
        self.assertEqual(self.loan_file(), {})

    def test_agent_died_kills_our_stage_remakes_it_and_relayouts_home(self):
        self.loan.lend("%A")
        del self.pane_state["%A"]
        self.loan.give_back()
        self.assertIn(("kill-pane", "-t", "%S"), self.fake.calls)
        self.assertEqual(self.made, [1])
        self.assertEqual(self.relaid, ["@H"])  # %B is still in the home window
        self.assertEqual(self.loan_file(), {})

    def test_agent_died_and_it_was_alone_in_its_window_does_not_relayout(self):
        self.loan.lend("%X")
        del self.pane_state["%X"]
        self.loan.give_back()
        self.assertEqual(self.relaid, [])

    def test_stage_vanished_sends_the_agent_home(self):
        self.loan.lend("%A")
        del self.pane_state["%S"]
        self.loan.give_back()
        self.assertIn(("join-pane", "-d", "-s", "%A", "-t", "@H"), self.fake.calls)
        self.assertEqual(self.made, [1])

    def test_record_is_deleted_before_make_stage_runs(self):
        self.loan.lend("%A")
        del self.pane_state["%S"]
        seen = []
        import unittest.mock as mock
        with mock.patch.object(ac, "make_stage", lambda *a: seen.append(self.loan_file()) or "%S2"):
            self.loan.give_back()
        self.assertEqual(seen, [{}])  # a failing or TUI-dependent make_stage can never leave a record behind

    def test_reap_only_acts_when_the_agent_is_gone(self):
        self.loan.lend("%A")
        self.loan.reap(self.pane_state)
        self.assertEqual(self.loan_file()["agent"], "%A")
        del self.pane_state["%A"]
        self.loan.reap(self.pane_state)
        self.assertEqual(self.loan_file(), {})

    def test_no_stage_is_an_error_and_writes_nothing(self):
        del self.pane_state["%S"]
        with self.assertRaises(RuntimeError):
            self.loan.lend("%A")
        self.assertEqual(self.loan_file(), {})

    def test_failed_intent_write_means_no_swap(self):
        import unittest.mock as mock
        with mock.patch.object(ac, "write_json_atomic", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.loan.lend("%A")
        self.assertEqual(self.swaps(), [])

    def test_state_lock_is_exclusive_across_processes_and_reentrant(self):
        import fcntl
        with ac.state_lock(self.sdir):
            with ac.state_lock(self.sdir):  # same process: no deadlock
                pass
            fd = os.open(self.sdir / "loan.lock", os.O_RDWR)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # a second process would have to wait
            finally:
                os.close(fd)
        fd = os.open(self.sdir / "loan.lock", os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # released afterwards
        os.close(fd)


class TestEnsureRecovery(FakeServer):
    def test_dead_tui_killed_stage_and_stale_loan_recover_in_one_call(self):
        import unittest.mock as mock
        self.loan.lend("%A")
        del self.pane_state["%S"]  # the stage vanished too
        self.pane_state["%T"]["dead"] = True
        tui = {"alive": False}
        panes = lambda: [("%T", not tui["alive"])]
        stage_made = []
        with mock.patch.object(ac, "tui_panes", panes), mock.patch.object(ac, "command_session_exists", lambda: True), \
                mock.patch.object(ac, "ensure_stage", lambda *a: stage_made.append(1)), \
                mock.patch.object(ac, "ensure_command_session", lambda: tui.update(alive=True) or "%T"), \
                mock.patch.dict(os.environ, {"AGENT_CENTER_STATE": str(self.sdir)}):
            self.assertEqual(ac.cmd_ensure(), 0)
            self.assertTrue(self.agent_home())  # the loaned pane is back where it lives
            self.assertEqual(self.loan_file(), {})
            calls = len(self.fake.calls)
            self.assertEqual(ac.cmd_ensure(), 0)  # second call: nothing left to do, and the TUI (now live) keeps any loan
            self.assertEqual([c for c in self.fake.calls[calls:] if c[0] in ("swap-pane", "kill-pane", "join-pane")], [])

    def test_ensure_leaves_the_loan_alone_while_a_live_tui_owns_it(self):
        import unittest.mock as mock
        self.loan.lend("%A")
        before = len(self.swaps())
        with mock.patch.object(ac, "tui_panes", lambda: [("%T", False)]), mock.patch.object(ac, "command_session_exists", lambda: True), \
                mock.patch.object(ac, "ensure_stage"), mock.patch.object(ac, "ensure_command_session", lambda: "%T"), \
                mock.patch.dict(os.environ, {"AGENT_CENTER_STATE": str(self.sdir)}):
            ac.cmd_ensure()
        self.assertEqual(len(self.swaps()), before)
        self.assertEqual(self.loan_file()["agent"], "%A")

    def test_duplicate_session_is_tolerated(self):
        import unittest.mock as mock
        def boom(a):
            raise RuntimeError("tmux new-session: duplicate session: command")
        fake = self.patch_tmux({"new-session": boom})
        with mock.patch.object(ac, "command_session_exists", lambda: False), mock.patch.object(ac, "tui_panes", lambda: [("%T", False)]):
            self.assertEqual(ac.ensure_command_session(), "%T")


class TestMakeStage(Patched):
    def test_make_stage_does_not_need_a_live_tui(self):
        import unittest.mock as mock
        fake = self.patch_tmux({"display-message": "200\n", "split-window": "%9\n"})
        with mock.patch.object(ac, "tui_panes", lambda: [("%T", True)]):
            self.assertEqual(ac.make_stage(), "%9")
        with mock.patch.object(ac, "tui_panes", lambda: []):
            self.assertIsNone(ac.make_stage())


class TestTuiDetection(unittest.TestCase):
    def test_is_tui_command(self):
        yes = ["agent-center run", "/x/agent-center run", "'/opt/a b/dev/agent-center' run", "\"/opt/a b/agent-center run\"",
               "\"'/opt/a b/agent-center' run\""]
        no = ["agent-center stage", "vim agent-center-notes", "zsh", "/x/other run", "agent-center run extra", "'unterminated"]
        for c in yes:
            self.assertTrue(ac.is_tui_command(c), c)
        for c in no:
            self.assertFalse(ac.is_tui_command(c), c)


class TestViewedAndBack(Patched):
    def test_command_viewed(self):
        import unittest.mock as mock
        with mock.patch.object(ac, "tui_pane_id", lambda: "%T"):
            def viewed(clients, home="@home"):
                self.patch_tmux({"display-message": "@cmd\n", "list-clients": clients})
                return ac.command_viewed(home)
            self.assertTrue(viewed("5\tcommand\t@cmd\n"))  # attached, unfocused: still viewed
            self.assertTrue(viewed("5\tother\t@x\n5\tcommand\t@cmd\n"))
            self.assertFalse(viewed(""))  # no client at all
            self.assertFalse(viewed("5\tother\t@x\n"))  # nobody on command
            self.assertFalse(viewed("5\tcommand\t@other\n"))  # on command but not showing the command window
            self.assertFalse(viewed("5\tcommand\t@cmd\n9\tother\t@home\n"))  # a terminal on the home window, used later
            self.assertTrue(viewed("9\tcommand\t@cmd\n5\tother\t@home\n"))  # a stale terminal on the home window
            self.assertTrue(viewed("5\tcommand\t@cmd\n5\tother\t@home\n"))  # same second: command wins
            self.assertTrue(viewed("5\tcommand\t@cmd\n9\tother\t@x\n"))
            self.assertTrue(viewed("5\tcommand\t@cmd\n", home=None))

    def test_command_view_state_reasons(self):
        import unittest.mock as mock
        with mock.patch.object(ac, "tui_pane_id", lambda: "%T"):
            def state(clients):
                self.patch_tmux({"display-message": "@cmd\n", "list-clients": clients})
                return ac.command_view_state("@home")
            self.assertEqual(state("5\tcommand\t@cmd\n"), "ok")
            self.assertEqual(state(""), "no command client")
            self.assertEqual(state("9\tother\t@home\n"), "no command client")  # nobody on command wins
            self.assertEqual(state("5\tcommand\t@cmd\n9\tother\t@home\n"), "home shown elsewhere")
            self.assertEqual(state("9\tcommand\t@cmd\n5\tother\t@home\n"), "ok")
            # the newest of several clients counts on each side
            self.assertEqual(state("3\tcommand\t@cmd\n9\tcommand\t@cmd\n5\tother\t@home\n7\tother\t@home\n"), "ok")
            self.assertEqual(state("9\tcommand\t@cmd\n5\tother\t@home\n12\tother\t@home\n"), "home shown elsewhere")

    def test_refused_stage_text(self):
        row = {"kind": "tmux", "name": "bot", "pane": "%1"}
        pane = {"session": "work", "window_index": "3", "dead": False}
        text = ac.refused_stage_text(row, pane, ac.VIEW_ELSEWHERE)
        self.assertEqual(text, "bot: open in another terminal (work:3)\n⏎ jumps there")
        self.assertIsNone(ac.refused_stage_text(row, pane, ac.VIEW_NO_CLIENT))
        self.assertIsNone(ac.refused_stage_text(row, pane, ac.VIEW_OK))
        self.assertIsNone(ac.refused_stage_text(None, pane, ac.VIEW_ELSEWHERE))
        self.assertIsNone(ac.refused_stage_text(row, dict(pane, dead=True), ac.VIEW_ELSEWHERE))
        self.assertIsNone(ac.refused_stage_text(row, None, ac.VIEW_ELSEWHERE))

    def test_back_uses_the_previous_session_first(self):
        fake = self.patch_tmux({"list-clients": "c1\thome\n"})
        ac.cmd_back("c1")
        self.assertEqual([c for c in fake.calls if c[0] == "switch-client"], [("switch-client", "-l", "-c", "c1")])

    def test_back_falls_back_when_previous_fails_or_is_command(self):
        fake = self.patch_tmux({"switch-client": lambda a: (_ for _ in ()).throw(RuntimeError("no last session")) if "-l" in a else "",
                                "list-sessions": "99 command\n50 home\n70 other\n"})
        ac.cmd_back("c1")
        self.assertIn(("switch-client", "-c", "c1", "-t", "=other"), fake.calls)
        fake = self.patch_tmux({"list-clients": "c1\tcommand\n", "list-sessions": "99 command\n70 other\n"})  # -l landed on command
        ac.cmd_back("c1")
        self.assertIn(("switch-client", "-c", "c1", "-t", "=other"), fake.calls)

    def test_back_with_only_command_fails(self):
        fake = self.patch_tmux({"switch-client": lambda a: (_ for _ in ()).throw(RuntimeError("no last")) if "-l" in a else "",
                                "list-sessions": "99 command\n"})
        with self.assertRaises(SystemExit) as cm:
            ac.cmd_back("c")
        self.assertEqual(cm.exception.code, 1)

    def test_ensure_never_switches_a_client(self):
        import unittest.mock as mock
        fake = self.patch_tmux({"new-session": "%1\n"})
        with mock.patch.object(ac, "command_session_exists", lambda: False), mock.patch.object(ac, "ensure_stage"), \
                mock.patch.object(ac.Loan, "give_back", return_value=None):
            self.assertEqual(ac.cmd_ensure(), 0)
        self.assertFalse([c for c in fake.calls if c[0] == "switch-client"])
        self.assertIn(("set-option", "-p", "-t", "%1", "remain-on-exit", "on"), fake.calls)
        self.assertIn(("set-option", "-p", "-t", "%1", "@agent_center_tui", "1"), fake.calls)


class TestUnitGuard(unittest.TestCase):
    def test_unit_tests_point_tmux_at_a_server_that_does_not_exist(self):
        self.assertTrue(os.environ["AGENT_CENTER_TMUX_SOCKET"].startswith("acc-unit-guard-"))
        self.assertEqual(ac.tmux_argv("ls")[:3], ["tmux", "-L", os.environ["AGENT_CENTER_TMUX_SOCKET"]])

    def test_guard_refuses_tmux_without_L(self):
        with self.assertRaises(AssertionError):
            subprocess.run(["tmux", "list-panes", "-a"])


class TestLayouts(Patched):
    T = ac.parse_layouts({}, "defaults")

    def test_defaults_by_pane_count_and_height(self):
        pick = lambda n, rows=50: ac.pick_layout(self.T, n, rows)
        self.assertIsNone(pick(1))
        self.assertEqual(pick(2), ("even-horizontal", None))
        self.assertEqual(pick(3), ("main-vertical", "60%"))
        self.assertEqual(pick(4, 40), ("main-vertical", "55%"))  # 40 rows is enough
        self.assertEqual(pick(4, 39), ("tiled", None))  # too short for three stacked: 2x2
        self.assertEqual(pick(5), ("main-vertical", "50%"))
        self.assertEqual(pick(6, 20), ("main-vertical", "50%"))  # height only matters for 4
        for n in (7, 8, 9, 10, 20):
            self.assertEqual(pick(n), ("tiled", None))

    def test_user_entries_override_by_count_and_range(self):
        t = ac.parse_layouts({"2": "even-vertical", "5-6": {"layout": "main-horizontal", "main": "40%"}, "12": "tiled"}, "x")
        self.assertEqual(ac.pick_layout(t, 2, 50), ("even-vertical", None))
        self.assertEqual(ac.pick_layout(t, 6, 50), ("main-horizontal", "40%"))
        self.assertEqual(ac.pick_layout(t, 3, 50), ("main-vertical", "60%"))  # default kept
        self.assertIsNone(ac.pick_layout(ac.parse_layouts({"3": "none"}, "x"), 3, 50))

    def test_bad_shapes_fail_loud(self):
        bad = [{"2": {"layout": "main-vertical", "main": "0%"}}, {"2": {"layout": "main-vertical", "main": "100%"}},
               {"2": {"layout": "main-vertical", "main": 60}}, {"2": {"layout": "main-vertical", "main": "60"}},
               [], {"x": "tiled"}, {"0": "tiled"}, {"5-3": "tiled"}, {"2": "diagonal"}, {"2": 7}, {"2": {"layout": "tiled", "main": "50%"}},
               {"2": {"layout": "main-vertical", "main": "wide"}}, {"2": {"layout": "main-vertical", "min_rows": 40}},
               {"2": {"layout": "main-vertical", "else": "tiled"}}, {"2": {"layout": "main-vertical", "min_rows": 0, "else": "tiled"}},
               {"2": {"layout": "main-vertical", "min_rows": 40, "else": "nope"}}, {"2": {"layout": "tiled", "bogus": 1}}, {"2": {}}]
        for raw in bad:
            with self.assertRaises(SystemExit, msg=repr(raw)) as cm:
                ac.parse_layouts(raw, "cfg")
            self.assertEqual(cm.exception.code, 1)

    def test_main_layouts_without_a_size_get_the_default_not_the_windows_last(self):
        t = ac.parse_layouts({"2": "main-horizontal", "3": {"layout": "main-vertical"}, "4": {"layout": "main-vertical", "main": "70%", "min_rows": 40, "else": "main-horizontal"}}, "x")
        self.assertEqual(ac.pick_layout(t, 2, 50), ("main-horizontal", "50%"))
        self.assertEqual(ac.pick_layout(t, 3, 50), ("main-vertical", "50%"))
        fake = self.patch_tmux({})
        ac.apply_layout("@1", ac.pick_layout(t, 4, 20))  # the `else` layout carries no size: still gets one
        self.assertEqual(fake.calls, [("set-option", "-w", "-t", "@1", "main-pane-height", "50%"), ("select-layout", "-t", "@1", "main-horizontal")])
        fake = self.patch_tmux({})
        ac.apply_layout("@1", ("tiled", None))
        self.assertEqual(fake.calls, [("select-layout", "-t", "@1", "tiled")])

    def test_list_width_validation(self):
        self.assertEqual(ac.parse_list_width("35%", "p"), "35%")
        for bad in ("35", "0%", "100%", 35, "wide"):
            with self.assertRaises(SystemExit):
                ac.parse_list_width(bad, "p")

    def window(self, layout="focus", focus="%2", rows=50, panes=("%1", "%2", "%3")):
        def info(a):
            return f"{layout}\t{focus}\t{rows}\n"
        return self.patch_tmux({"display-message": info, "list-panes": "\n".join(panes) + "\n"})

    def test_non_focus_window_is_never_touched(self):
        fake = self.window(layout="")
        self.assertEqual(ac.relayout_window("@1", self.T), "not a focus window")
        self.assertEqual([c[0] for c in fake.calls], ["display-message"])

    def test_focus_pane_is_swapped_first_then_the_count_layout_applies(self):
        fake = self.window()
        ac.relayout_window("@1", self.T)
        self.assertIn(("swap-pane", "-d", "-s", "%2", "-t", "%1"), fake.calls)
        self.assertEqual(fake.calls[-2:], [("set-option", "-w", "-t", "@1", "main-pane-width", "60%"), ("select-layout", "-t", "@1", "main-vertical")])

    def test_focus_pane_already_first_is_not_swapped(self):
        fake = self.window(focus="%1")
        ac.relayout_window("@1", self.T)
        self.assertFalse([c for c in fake.calls if c[0] == "swap-pane"])

    def test_single_pane_window_is_left_alone(self):
        fake = self.window(focus="%1", panes=("%1",))
        self.assertEqual(ac.relayout_window("@1", self.T), "nothing to do")
        self.assertFalse([c for c in fake.calls if c[0] in ("select-layout", "set-option")])

    def test_tall_and_short_windows_with_four_panes(self):
        fake = self.window(focus="%1", panes=("%1", "%2", "%3", "%4"), rows=50)
        ac.relayout_window("@1", self.T)
        self.assertEqual(fake.calls[-1], ("select-layout", "-t", "@1", "main-vertical"))
        fake = self.window(focus="%1", panes=("%1", "%2", "%3", "%4"), rows=30)
        ac.relayout_window("@1", self.T)
        self.assertEqual(fake.calls[-1], ("select-layout", "-t", "@1", "tiled"))
        self.assertFalse([c for c in fake.calls if c[0] == "set-option"])

    def test_vanished_focus_pane_clears_both_options_and_tiles(self):
        fake = self.window(focus="%9")
        self.assertIn("gone", ac.relayout_window("@1", self.T))
        self.assertIn(("set-option", "-w", "-u", "-t", "@1", "@agent_center_layout"), fake.calls)
        self.assertIn(("set-option", "-w", "-u", "-t", "@1", "@agent_center_focus"), fake.calls)
        self.assertEqual(fake.calls[-1], ("select-layout", "-t", "@1", "tiled"))

    def test_focus_pane_on_loan_is_not_forgotten(self):
        d = Path(os.environ["AGENT_CENTER_STATE"])
        d.mkdir(parents=True, exist_ok=True)
        (d / "loan.json").write_text(json.dumps({"agent": "%9", "stage": "%S", "home_window": "@1"}))
        self.addCleanup((d / "loan.json").unlink)
        fake = self.window(focus="%9")
        self.assertEqual(ac.relayout_window("@1", self.T), "focus pane is on loan")
        self.assertFalse([c for c in fake.calls if c[0] in ("set-option", "select-layout")])

    def test_cmd_relayout_exits_zero_for_a_window_that_is_gone(self):
        import unittest.mock as mock
        # real tmux: `display -p -t @404` exits 0 for a missing window, so the check is list-windows -a
        fake = self.patch_tmux({"list-windows": "@1\n@2\n"})
        with mock.patch.object(ac, "relayout_window") as rw:
            self.assertEqual(ac.cmd_relayout("@404"), 0)
        rw.assert_not_called()
        self.assertEqual([c[0] for c in fake.calls], ["list-windows"])

    def relayout_with_panes(self, sessions, tui_list, exists=False):
        """cmd_relayout("@0") against a fake server with one pane per session; `list-panes -s` answers `tui_list`."""
        import unittest.mock as mock
        d = Path(tempfile.mkdtemp())
        (d / "c.json").write_text("{}")
        lines = "".join(f"%{i}\t@{i}\t{name}\n" for i, name in enumerate(sessions))

        def list_panes(a):
            if "-s" not in a:
                return lines
            if isinstance(tui_list, Exception):
                raise tui_list
            return tui_list
        fake = self.patch_tmux({"list-windows": "@0\n", "list-panes": list_panes, "display-message": "\t\t50\n"})
        with mock.patch.dict(os.environ, {"AGENT_CENTER_CONFIG": str(d / "c.json")}), \
                mock.patch.object(ac, "command_session_exists", lambda: exists):
            return ac.cmd_relayout("@0"), fake.calls

    GONE = RuntimeError("tmux list-panes -s -t =command: can't find window: command")

    def test_cmd_relayout_on_a_fresh_server_without_a_command_session_exits_zero(self):
        rc, calls = self.relayout_with_panes(["home"], self.GONE)
        self.assertEqual(rc, 0)
        self.assertFalse([c for c in calls if "-s" in c])  # no command session: never asked for its panes

    def test_cmd_relayout_exits_zero_when_the_command_session_goes_away_mid_run(self):
        self.assertEqual(self.relayout_with_panes(["command"], self.GONE, exists=False)[0], 0)

    def test_cmd_relayout_still_fails_on_a_real_tmux_error(self):
        with self.assertRaisesRegex(RuntimeError, "boom"):
            self.relayout_with_panes(["command"], RuntimeError("boom"), exists=True)

    def test_cmd_relayout_reads_only_the_layouts_of_the_config(self):
        import unittest.mock as mock
        d = Path(tempfile.mkdtemp())
        (d / "c.json").write_text(json.dumps({"layouts": {"2": "even-vertical"}}))  # no accounts: the full loader would die
        fake = self.window(focus="%1", panes=("%1", "%2"))
        fake.answers["list-windows"] = "@1\n"
        with mock.patch.dict(os.environ, {"AGENT_CENTER_CONFIG": str(d / "c.json")}):
            self.assertEqual(ac.cmd_relayout("@1"), 0)
        self.assertEqual(fake.calls[-1], ("select-layout", "-t", "@1", "even-vertical"))

    def test_load_config_carries_layouts_and_list_width(self):
        d = Path(tempfile.mkdtemp())
        (d / "home").mkdir()
        (d / "c.json").write_text(json.dumps({"accounts": [{"label": "a", "config": str(d / "home")}], "list_width": "40%", "layouts": {"3": "tiled"}}))
        cfg = ac.load_config(d / "c.json")
        self.assertEqual(cfg["list_width"], "40%")
        self.assertEqual(ac.pick_layout(cfg["layouts"], 3, 50), ("tiled", None))
        (d / "bad.json").write_text(json.dumps({"accounts": [{"label": "a", "config": str(d / "home")}], "layouts": {"2": "zigzag"}}))
        with self.assertRaises(SystemExit):
            ac.load_config(d / "bad.json")

    def test_command_window_split_uses_list_width(self):
        import unittest.mock as mock
        fake = self.patch_tmux({"display-message": "200\n", "split-window": "%9\n"})
        with mock.patch.object(ac, "tui_panes", lambda: [("%T", False)]):
            ac.make_stage("35%")
        split = [c for c in fake.calls if c[0] == "split-window"][0]
        self.assertEqual(split[split.index("-l") + 1], "65%")  # the agent pane gets the rest
        self.assertIn("-h", split)
        fake = self.patch_tmux({"display-message": "120\n", "split-window": "%9\n"})
        with mock.patch.object(ac, "tui_panes", lambda: [("%T", False)]):
            ac.make_stage("40%")
        split = [c for c in fake.calls if c[0] == "split-window"][0]
        self.assertIn("-v", split)
        self.assertEqual(split[split.index("-l") + 1], "60%")


class TestRound4(FakeServer):
    def test_old_format_record_without_server_is_position_checked_not_dropped(self):
        self.pane_state["%A"].update(window="@C", session="command")
        self.pane_state["%S"].update(window="@H", session="home")
        (self.sdir / "loan.json").write_text(json.dumps({"agent": "%A", "stage": "%S", "home_window": "@H"}))
        self.assertIsNone(self.loan.give_back())
        self.assertTrue(self.agent_home())
        self.assertEqual(len(self.swaps()), 1)
        self.assertEqual(self.loan_file(), {})

    def test_old_format_record_with_the_agent_already_home_is_just_deleted(self):
        (self.sdir / "loan.json").write_text(json.dumps({"agent": "%A", "stage": "%S", "home_window": "@H"}))
        self.assertIsNone(self.loan.give_back())
        self.assertEqual(self.swaps(), [])
        self.assertEqual(self.loan_file(), {})

    def test_lend_of_a_vanished_pane_moves_nothing(self):
        del self.pane_state["%A"]
        before = len(self.fake.calls)
        with self.assertRaises(RuntimeError) as cm:
            self.loan.lend("%A")
        self.assertIn("vanished", str(cm.exception))
        self.assertEqual(self.swaps(), [])
        self.assertEqual(self.loan_file(), {})

    def test_swap_back_relayouts_the_home_window(self):
        self.loan.lend("%A")
        self.assertEqual(self.window_relaid, [])
        self.loan.give_back()
        self.assertEqual(self.window_relaid, ["@H"])

    def test_lend_and_give_back_re_assert_the_list_width_of_the_command_window(self):
        self.loan.lend("%A")
        self.assertEqual(self.cmd_relaid, ["%A"])  # the agent pane is now in the command window (the stage is in its home)
        self.loan.give_back()
        self.assertEqual(self.cmd_relaid, ["%A", "%S"])  # and the stage pane is back there

    def test_a_failing_relayout_after_the_swap_back_is_reported_not_hidden(self):
        import unittest.mock as mock
        self.loan.lend("%A")
        with mock.patch.object(ac, "relayout_window", side_effect=RuntimeError("boom")):
            warn = self.loan.give_back()
        self.assertIn("boom", warn)
        self.assertTrue(self.agent_home())  # the swap still happened and the record is gone
        self.assertEqual(self.loan_file(), {})

    def lock_spans(self):
        """Patch state_lock with a recorder of (first call index, last call index) of every hold."""
        import contextlib
        import unittest.mock as mock
        spans = []

        @contextlib.contextmanager
        def rec(sdir):
            span = [len(self.fake.calls), None]
            spans.append(span)
            try:
                yield
            finally:
                span[1] = len(self.fake.calls)
        p = mock.patch.object(ac, "state_lock", rec)
        p.start()
        self.addCleanup(p.stop)
        return spans

    def inside(self, spans, idx):
        return any(a <= idx < b for a, b in spans)

    def test_lend_holds_the_lock_around_the_swap(self):
        spans = self.lock_spans()
        self.loan.lend("%A")
        idx = [i for i, c in enumerate(self.fake.calls) if c[0] == "swap-pane"]
        self.assertTrue(idx and all(self.inside(spans, i) for i in idx))

    def test_give_back_holds_the_lock_around_the_swap_back(self):
        self.loan.lend("%A")
        spans = self.lock_spans()
        n = len(self.fake.calls)
        self.loan.give_back()
        idx = [i for i, c in enumerate(self.fake.calls) if i >= n and c[0] == "swap-pane"]
        self.assertTrue(idx and all(self.inside(spans, i) for i in idx))

    def test_ensure_holds_the_lock_around_everything_it_changes(self):
        import unittest.mock as mock
        spans = self.lock_spans()
        self.fake.answers["new-session"] = "%1\n"
        with mock.patch.object(ac, "command_session_exists", lambda: False), mock.patch.object(ac, "ensure_stage"), \
                mock.patch.dict(os.environ, {"AGENT_CENTER_STATE": str(self.sdir)}):
            ac.cmd_ensure()
        mutating = [i for i, c in enumerate(self.fake.calls) if c[0] in ("new-session", "set-option")]
        self.assertTrue(mutating)
        self.assertTrue(all(self.inside(spans, i) for i in mutating), (spans, mutating))


class TestRestore(Fixture):
    S1, S2 = "111:1000", "222:2000"

    def info(self, sid, **kw):
        cwd = self.tmp / sid
        cwd.mkdir(exist_ok=True)
        self.transcript(self.main_cfg, sid)
        return {"id": sid, "kind": "claude", "name": f"name-{sid}", "cwd": str(cwd), "config": str(self.main_cfg), "step": False,
                "transcript": str(self.main_cfg / "projects" / "-tmp-proj" / f"{sid}.jsonl"), "pid": 0, **kw}

    def refresh(self, infos, now, server=S1, alive=(), started=None):
        present = {i["id"]: i for i in infos}
        return ac.update_record(self.sdir, present, set(present) | set(alive), dict(started or {}), server, now)

    def setUp(self):
        super().setUp()
        self.now = int(time.time())

    def lost(self, entries):
        return sorted(k for k, e in entries.items() if ac.unrestored(e))

    def run_restore(self, *args, alive=(), panes=None):
        """cmd_restore with the collect and tmux stubbed; returns (exit code, stdout, stderr, opened [(cmd, cwd)])."""
        import unittest.mock as mock
        opened = []
        sdir = self.sdir

        class C:
            def __init__(c):
                c.sdir, c.cfg, c.default_dir, c.codex_unknown = sdir, self.cfg, str(self.main_cfg), []

            def tick(c, persist):
                c.record = ac.read_record(sdir)[0]
                return {"errors": []}

            def running(c):
                return set(alive)

            def list_panes(c):
                return panes if panes is not None else {f"%{i}": {"server": self.S2} for i in range(len(opened))}

        def open_pane(cmd, cwd, layouts, overflow):
            opened.append((cmd, cwd))
            return f"%{len(opened) - 1}"

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(ac, "open_in_home", open_pane), mock.patch.object(ac, "server_up", lambda: True), \
                mock.patch.object(ac, "server_id", lambda: self.S2), redirect_stdout(out), redirect_stderr(err):
            rc = ac.cmd_restore(self.cfg, list(args), C())
        return rc, out.getvalue(), err.getvalue(), opened

    def test_server_gone_with_the_refresher_is_a_loss_at_last_seen(self):
        self.refresh([self.info("a")], self.now - 5000)
        self.refresh([self.info("a")], self.now - 3000)  # nothing changed: only the mtime moves
        entries = self.refresh([], self.now, server=self.S2)  # the next TUI, on a new server
        self.assertEqual(self.lost(entries), ["a"])
        self.assertEqual(entries["a"]["lost"], self.now - 3000)

    def test_tmux_down_is_a_server_loss_but_a_survivor_is_left_alone(self):
        self.refresh([self.info("a"), self.info("b")], self.now - 10)
        entries = self.refresh([], self.now, server=None, alive={"b"})
        self.assertEqual(self.lost(entries), ["a"])
        self.assertIsNone(entries["b"]["vanished"])

    def test_unchanged_refresh_does_not_rewrite(self):
        self.refresh([self.info("a")], self.now - 100)
        path = ac.record_path(self.sdir)
        inode = path.stat().st_ino
        self.refresh([self.info("a")], self.now)
        self.assertEqual((path.stat().st_ino, int(path.stat().st_mtime)), (inode, self.now))

    def test_mass_vanish_on_the_same_server(self):
        all_three = [self.info("a"), self.info("b"), self.info("c")]
        self.refresh(all_three, self.now - 100)
        self.assertEqual(self.lost(self.refresh([all_three[2]], self.now)), ["a", "b"])

    def test_two_within_ten_seconds_but_not_further_apart(self):
        a, b, c = self.info("a"), self.info("b"), self.info("c")
        self.refresh([a, b, c], self.now - 500)
        self.assertEqual(self.lost(self.refresh([b, c], self.now - 498)), [])
        self.refresh([b, c], self.now - 492)
        self.assertEqual(self.lost(self.refresh([c], self.now - 490)), ["a", "b"])  # the earlier one joins
        self.refresh([c], self.now - 100)
        self.assertEqual(self.lost(self.refresh([], self.now - 98)), ["a", "b"])

    def test_a_single_normal_exit_is_not_a_loss(self):
        self.refresh([self.info("a"), self.info("b")], self.now - 10)
        entries = self.refresh([self.info("b")], self.now)
        self.assertEqual(self.lost(entries), [])
        self.assertIsNotNone(entries["a"]["vanished"])
        self.assertIsNone(ac.loss_line(entries, self.now))

    def test_slash_exit_and_replaced_sessions_are_never_lost(self):
        a, b, c = self.info("a"), self.info("b"), self.info("c", pid=77)
        self.refresh([a, b, c], self.now - 10)
        stamp = datetime.fromtimestamp(self.now - 5, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.transcript(self.main_cfg, "a", [json.dumps({"type": "user", "timestamp": stamp, "message": {"content": x}}) for x in
                                             ("<command-name>/exit</command-name>", "<local-command-stdout>Bye!</local-command-stdout>")])
        entries = self.refresh([], self.now, started={77: self.now - 999})
        self.assertEqual(self.lost(entries), [])  # b vanished alone once a (/exit) and c (/clear) are out

    def test_an_old_slash_exit_does_not_count(self):
        a = self.info("a")
        self.transcript(self.main_cfg, "a", [json.dumps({"type": "user", "timestamp": "2020-01-01T00:00:00.000Z",
                                                         "message": {"content": "<command-name>/exit</command-name>"}})])
        self.assertFalse(ac.user_exited(a["transcript"], self.now))

    def test_seven_day_cutoff(self):
        self.refresh([self.info("old")], self.now - 8 * 86400)
        self.refresh([self.info("new")], self.now - 6 * 86400, server=self.S2)
        self.assertEqual(sorted(self.refresh([], self.now, server="3:3")), ["new"])

    def test_corrupt_record_is_a_loud_error_and_is_kept(self):
        self.sdir.mkdir()
        for bad in ("{not json", '{"sessions": {"a": {}}}', "[]"):
            ac.record_path(self.sdir).write_text(bad)
            with self.assertRaisesRegex(RuntimeError, "sessions.json"):
                self.refresh([self.info("a")], self.now)
            self.assertEqual(ac.record_path(self.sdir).read_text(), bad)
        errors = self.center().tick(persist=True)["errors"]
        self.assertTrue(any("sessions.json" in e for e in errors), errors)

    def test_restore_refuses_a_corrupt_record(self):
        self.sdir.mkdir()
        ac.record_path(self.sdir).write_text("nope")
        c = self.center()
        with self.assertRaisesRegex(RuntimeError, "sessions.json"):
            ac.cmd_restore(self.cfg, ["--list"], c)

    def test_tick_records_claude_and_codex_and_counts_unknown_codex(self):
        me = os.getpid()
        session_file(self.main_cfg, me, "s1")
        self.transcript(self.main_cfg, "s1")
        tid = "0199aaaa-bbbb-cccc-dddd-eeeeffff0000"
        pane = {"window": "@1", "session": "home", "index": "1", "active": False, "window_active": False, "next": "",
                "server": self.S1, "pid": me, "fleet": True, "command": "x", "path": "/tmp", "title": "t", "window_index": "1"}
        c = self.center({"s1": "⚙ working"}, panes={"%5": pane, "%7": {**pane, "pid": 70, "fleet": False},
                                                     "%8": {**pane, "pid": 80}})
        c.ps_table = lambda: {me: (1, 0.0, 0, "claude"), 70: (1, 0.0, 0, "zsh -lic x"), 71: (70, 0.0, 0, f"codex resume {tid}"),
                              80: (1, 0.0, 0, "/opt/bin/codex --full-auto")}
        c.tick(persist=True)
        self.assertEqual({k: (e["kind"], e["step"], e["server"]) for k, e in c.record.items()},
                         {"s1": ("claude", True, self.S1), tid: ("codex", False, self.S1)})
        self.assertEqual(c.codex_unknown, ['%8 (t)'])

    def test_parse_ps_keeps_the_command_and_skips_junk(self):
        self.assertEqual(ac.parse_ps("  5  1  0.5  10 1-02:03:04 codex resume x\nstray continuation\n6 1 0 1 03:04 zsh\n"),
                         {5: (1, 0.5, 10, "codex resume x", 93784), 6: (1, 0.0, 1, "zsh", 184)})

    def two_lost(self, **kw):
        self.refresh([self.info("a", **kw), self.info("b", config=str(self.alt_cfg))], self.now - 100)
        self.transcript(self.alt_cfg, "b")
        entries = ac.read_record(self.sdir)[0]
        entries["b"]["transcript"] = ""  # found under its own config folder
        ac.write_record(self.sdir, entries, self.now - 100)
        self.refresh([], self.now, server=self.S2)

    def test_restore_commands_default_and_other_config_dir(self):
        self.two_lost()
        rc, out, err, opened = self.run_restore()
        self.assertEqual((rc, err), (0, ""), out)
        self.assertEqual([c for c, _ in opened],
                         [ac.pane_command({"kind": "claude", "id": "a", "config": str(self.main_cfg)}, str(self.main_cfg)),
                          f"zsh -lic 'export CLAUDE_CONFIG_DIR={self.alt_cfg}; claude --resume b; exec zsh -l'"])
        self.assertEqual([d for _, d in opened], [str(self.tmp / "a"), str(self.tmp / "b")])

    def test_codex_command(self):
        self.assertEqual(ac.pane_command({"kind": "codex", "id": "abc"}, "/d"), "zsh -lic 'codex resume abc; exec zsh -l'")

    def test_list_prints_name_folder_and_command_and_opens_nothing(self):
        self.two_lost()
        rc, out, _, opened = self.run_restore("--list")
        self.assertEqual((rc, opened), (0, []))
        self.assertIn(f"name-a  {self.tmp / 'a'}  lost ", out)
        self.assertIn('command claude "${reply[@]}" --resume a', out)

    def test_restore_twice_opens_nothing_more(self):
        self.two_lost()
        self.assertEqual(len(self.run_restore()[3]), 2)
        panes = {"%0": {"server": self.S2}, "%1": {"server": self.S2}}
        rc, out, _, opened = self.run_restore(panes=panes)
        self.assertEqual((rc, opened), (0, []))
        self.assertEqual(out.count("already reopened in pane"), 2, out)
        self.assertEqual(int(ac.record_path(self.sdir).stat().st_mtime), self.now)  # restore keeps the last-seen stamp

    def test_already_running_is_skipped(self):
        self.two_lost()
        rc, out, _, opened = self.run_restore(alive={"a"})
        self.assertEqual((rc, len(opened)), (0, 1))
        self.assertIn("name-a (a): already running", out)

    def test_missing_folder_is_skipped_and_the_rest_open(self):
        self.two_lost()
        (self.tmp / "a").rmdir()
        rc, out, _, opened = self.run_restore()
        self.assertEqual((rc, [d for _, d in opened]), (0, [str(self.tmp / "b")]))
        self.assertIn("name-a (a): its folder is missing", out)

    def test_missing_transcript_is_skipped(self):
        self.two_lost()
        (self.main_cfg / "projects" / "-tmp-proj" / "a.jsonl").unlink()
        self.assertIn("name-a (a): its transcript is missing", self.run_restore()[1])

    def test_a_failure_names_the_session_and_the_others_still_open(self):
        import unittest.mock as mock
        self.two_lost()
        real = ac.pane_command

        def boom(e, d):
            if e["id"] == "a":
                raise RuntimeError("tmux split-window: boom")
            return real(e, d)

        with mock.patch.object(ac, "pane_command", boom):
            rc, _, err, opened = self.run_restore()
        self.assertEqual((rc, len(opened)), (1, 1))
        self.assertIn("restore failed for name-a (a): RuntimeError: tmux split-window: boom", err)

    def test_fleet_step_is_skipped_unless_named(self):
        self.two_lost(step=True)
        rc, out, _, opened = self.run_restore()
        self.assertEqual((rc, len(opened)), (0, 1))
        self.assertIn("name-a (a): fleet step", out)
        self.assertEqual(len(self.run_restore("name-a")[3]), 1)

    def test_unknown_name_fails(self):
        self.two_lost()
        rc, _, err, opened = self.run_restore("zzz", "b")
        self.assertEqual((rc, len(opened)), (1, 1))
        self.assertIn("zzz: no recorded session matches", err)

    def test_one_restore_reopens_a_two_part_loss_and_since_looks_further(self):
        old, a, b, c = (self.info(x) for x in ("old", "a", "b", "c"))
        self.refresh([old, a, b, c], self.now - 90100)
        self.refresh([a, b, c], self.now - 90000, server=self.S1)
        self.refresh([], self.now - 89999, server=None, alive={"a", "b", "c"})
        self.refresh([a, b, c], self.now - 400)
        self.refresh([c], self.now - 390)  # two panes killed
        self.refresh([c], self.now - 210)
        entries = self.refresh([], self.now, server=self.S2)  # three minutes later the server goes
        entries["old"]["lost"] = entries["old"]["vanished"] = self.now - 90000
        ac.write_record(self.sdir, entries, self.now)
        at = datetime.fromtimestamp(self.now - 210).strftime("%H:%M")
        self.assertEqual(ac.loss_line(entries, self.now), f"3 sessions lost at {at} · R reopen · x dismiss")
        rc, out, _, opened = self.run_restore()
        self.assertEqual((rc, len(opened)), (0, 3), out)
        self.assertIn("1 more lost over 24 hours ago", self.run_restore("--list")[1])
        self.assertIn("--resume old", self.run_restore("--list", "--since", "3d")[1])
        ac.dismiss_losses(self.sdir)
        self.assertIsNone(ac.loss_line(ac.read_record(self.sdir)[0], self.now))
        self.assertEqual(self.run_restore()[3], [])
        with self.assertRaisesRegex(RuntimeError, "--since"):
            self.run_restore("--since", "soon")

    def test_a_reused_pid_after_a_restart_is_still_a_loss(self):
        self.refresh([self.info("a", pid=77)], self.now - 100)
        entries = self.refresh([], self.now, server=self.S2, started={77: self.now - 5000})
        self.assertEqual(self.lost(entries), ["a"])

    def test_a_pid_started_after_the_vanish_is_another_process(self):
        a, b = self.info("a", pid=77), self.info("b")
        self.refresh([a, b], self.now - 100)
        self.assertEqual(self.lost(self.refresh([], self.now, started={77: self.now - 5})), ["a", "b"])

    def test_tui_line_and_dismiss(self):
        self.refresh([self.info("a"), self.info("b"), self.info("c"), self.info("s", step=True)], self.now - 100)
        entries = self.refresh([], self.now, server=self.S2)
        at = datetime.fromtimestamp(self.now - 100).strftime("%H:%M")
        self.assertEqual(ac.loss_line(entries, self.now), f"3 sessions lost at {at} · R reopen · x dismiss")
        self.assertIsNone(ac.loss_line(entries, self.now + 86400))
        ac.dismiss_losses(self.sdir)
        self.assertIsNone(ac.loss_line(ac.read_record(self.sdir)[0], self.now))

    def test_open_in_home_uses_window_1_then_a_new_window_when_full(self):
        import unittest.mock as mock
        calls = []

        def run(counts, overflow):
            def fake(*a):
                calls.append(a)
                return {"list-windows": "".join(f"{i}\t@{i}\t{n}\n" for i, n in counts), "split-window": "%9\n",
                        "new-window": "%10\t@7\n"}[a[0]]
            with mock.patch.object(ac, "tmux", fake), mock.patch.object(ac, "relayout_home", lambda *a: None), \
                    mock.patch.object(ac.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0)):
                return ac.open_in_home("cmd", "/tmp/a#b", {}, overflow)

        self.assertEqual(run([(1, 8), (2, 1)], []), "%9")
        self.assertEqual(calls[-1][calls[-1].index("-t") + 1], "@1")
        self.assertIn("/tmp/a##b", calls[-1])
        overflow = []
        self.assertEqual(run([(1, 9)], overflow), "%10")
        self.assertEqual(overflow, ["@7"])
        self.assertEqual(run([(1, 9), (2, 1)], ["@2"]), "%9")
        self.assertEqual(calls[-1][calls[-1].index("-t") + 1], "@2")

class TestCodexThread(Fixture):
    """Plain `codex`: the thread comes from the pane title, Codex's index and the rollout's folder."""
    T1, T2 = "0199aaaa-0000-0000-0000-000000000001", "0199aaaa-0000-0000-0000-000000000002"

    def setUp(self):
        super().setUp()
        import unittest.mock as mock
        self.home = self.tmp / "codex"
        self.cwd = str(self.tmp / "budget")
        p = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
        p.start()
        self.addCleanup(p.stop)

    def thread(self, tid, name, cwd=None):
        d = self.home / "sessions" / "2027" / "01" / "01"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"rollout-2027-01-01T00-00-00-{tid}.jsonl").write_text(
            json.dumps({"type": "session_meta", "payload": {"id": tid, "cwd": cwd or self.cwd}}) + "\n")
        with open(self.home / "session_index.jsonl", "a") as f:
            f.write(json.dumps({"id": tid, "thread_name": name}) + "\n")

    def look(self, title, command="codex", cache=None, pid=70):
        panes = {"%7": {"pid": pid, "path": self.cwd, "title": title}}
        return ac.codex_sessions(panes, {pid: (1, 0.0, 0, command, 5)}, {} if cache is None else cache)[:2]

    def test_plain_codex_is_found_by_name_and_folder(self):
        self.thread(self.T1, "Plan the budget")
        self.thread(self.T2, "Plan the budget", cwd="/elsewhere")
        for title in ("Plan the budget | budget", "\u280b Plan the budget | budget"):
            found, unknown = self.look(title)
            self.assertEqual((list(found), unknown), ([self.T1], []))
        self.assertEqual((found[self.T1]["kind"], found[self.T1]["cwd"], found[self.T1]["pid"]), ("codex", self.cwd, 70))

    def test_ambiguous_or_unnamed_codex_is_reported_not_guessed(self):
        self.thread(self.T1, "Same name")
        self.thread(self.T2, "Same name")
        for title in ("Same name | budget", "budget", "Unheard of | budget"):
            self.assertEqual(self.look(title), ({}, [f"%7 ({title})"]))
        self.assertEqual(list(self.look("Same name | budget", f"codex resume {self.T2}")[0]), [self.T2])

    def test_a_stale_command_line_id_loses_to_the_title(self):
        self.thread(self.T1, "First")
        self.thread(self.T2, "After new")
        self.assertEqual(list(self.look("After new | budget", f"codex resume {self.T1}")[0]), [self.T2])
        self.assertEqual(self.look("budget", f"codex resume {self.T1}")[0], {})  # /new, not named yet
        self.assertEqual(list(self.look("First | budget", f"codex resume {self.T1}")[0]), [self.T1])

    def test_looked_up_only_when_pid_title_or_a_failed_lookups_index_changes(self):
        import unittest.mock as mock
        cache, calls = {}, []
        real = ac.codex_thread
        with mock.patch.object(ac, "codex_thread", lambda *a: calls.append(a) or real(*a)):
            self.look("New one | budget", cache=cache)
            self.look("New one | budget", cache=cache)
            self.assertEqual(len(calls), 1)
            self.thread(self.T1, "New one")  # the index caught up
            self.assertEqual(list(self.look("New one | budget", cache=cache)[0]), [self.T1])
            self.look("\u2819 New one | budget", cache=cache)
            self.thread(self.T2, "Other")
            self.look("New one | budget", cache=cache)
            self.assertEqual(len(calls), 2)
            self.look("New one | budget", cache=cache, pid=71)
            self.look("Other | budget", cache=cache, pid=71)
            self.assertEqual(len(calls), 4)

    def test_subcommands_are_not_sessions(self):
        for cmd in ("codex exec do it", "codex app-server --listen unix://", "claude"):
            self.assertIsNone(ac.codex_resume_id(cmd))


class TestRestoreAccount(Fixture):
    """A restored pane runs through the real tracked claude.zsh, whose `claude` function picks an account when
    CLAUDE_CONFIG_DIR is unset. The recorded account must win."""
    CLAUDE_ZSH = HERE.parent / "claude/home/.zsh/claude.zsh"

    def setUp(self):
        super().setUp()
        self.home = (self.tmp / "home").resolve()
        bin_, zdot = self.tmp / "bin", self.tmp / "zdot"
        for d in (self.home / ".claude/bin", self.home / ".claude/local/account-settings", self.home / "work/proj",
                  self.home / "play", bin_, zdot):
            d.mkdir(parents=True)
        self.log, self.settings = self.tmp / "launch.log", self.home / ".claude/local/account-settings/main.json"
        self.settings.write_text("{}")
        (self.home / ".claude/bin/claude-account").write_text(
            '#!/bin/sh\n[ "$1" = pick ] && { echo "$HOME/.claude-other"; exit 0; }\n'
            'case "$CLAUDE_CONFIG_DIR" in "$HOME/.claude") echo main ;; *) echo another ;; esac\n')
        (bin_ / "claude").write_text(f'#!/bin/sh\necho "${{CLAUDE_CONFIG_DIR-unset}}|$*" >> {self.log}\n')
        for f in (self.home / ".claude/bin/claude-account", bin_ / "claude"):
            f.chmod(0o755)
        self.zshrc, self.path_line = zdot / ".zshrc", f"export PATH={bin_}:$PATH\n"
        self.env = {"HOME": str(self.home), "ZDOTDIR": str(zdot), "PATH": f"{bin_}:/usr/bin:/bin", "TERM": "dumb",
                    "CLAUDE_CONFIG_DIR": str(self.home / ".claude-inherited")}  # the tmux server may carry one

    def launch(self, config, cwd, wiring=True):
        self.zshrc.write_text(self.path_line + (f"source {self.CLAUDE_ZSH}\n" if wiring else ""))
        self.log.unlink(missing_ok=True)
        e = {"kind": "claude", "id": "abc", "config": str(self.home / config)}
        argv = shlex.split(ac.pane_command(e, str(self.home / ".claude")))
        p = subprocess.run(argv, cwd=self.home / cwd, env=self.env, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=60)
        self.assertTrue(self.log.exists(), p.stderr)
        return self.log.read_text().strip()

    def test_the_default_account_stays_the_default_everywhere(self):
        want = f"unset|--settings {self.settings} --resume abc"
        self.assertEqual(self.launch(".claude", "work/proj"), want)
        self.assertEqual(self.launch(".claude", "play"), want)

    def test_another_account_stays_that_account_under_work(self):
        self.assertEqual(self.launch(".claude-qt", "work/proj"), f"{self.home}/.claude-qt|--resume abc")

    def test_without_the_wiring_it_is_plain_claude(self):
        self.assertEqual(self.launch(".claude", "work/proj", wiring=False), "unset|--resume abc")


class TestRestoreRaces(Fixture):
    def setUp(self):
        super().setUp()
        self.now = int(time.time())
        self.server = f"{os.getpid()}:1"  # a tmux server process that is still running

    def entry(self, sid, **kw):
        self.transcript(self.main_cfg, sid)
        return {"id": sid, "kind": "claude", "name": sid, "cwd": str(self.tmp), "config": str(self.main_cfg), "step": False,
                "transcript": "", "pid": 0, "server": "1:1", "first_seen": self.now - 100, "last_seen": self.now - 100,
                "vanished": self.now - 100, "lost": self.now - 100, "dismissed": False, "reopened": None, **kw}

    def write(self, entries):
        self.sdir.mkdir(exist_ok=True)
        (self.sdir / "sessions.json").write_text(json.dumps({"sessions": entries}))

    def test_a_session_back_since_the_restore_began_is_not_opened_again(self):
        import unittest.mock as mock
        stale = {"a": self.entry("a"), "b": self.entry("b")}
        c = self.center()
        c.ps_table = lambda: {}
        self.write({"a": self.entry("a", vanished=None), "b": self.entry("b")})  # the TUI saw a come back
        session_file(self.main_cfg, os.getpid(), "b")  # b was resumed by hand, not yet in the record
        opened = []
        with mock.patch.object(ac, "open_in_home", lambda *a: opened.append(a) or "%9"), \
                mock.patch.object(ac, "server_up", lambda: True), mock.patch.object(ac, "server_id", lambda: "2:2"):
            done = ac.reopen(c, list(stale.values()), False)
        self.assertEqual((opened, done[0], done[2]), ([], [], []), done)
        self.assertEqual([line.split(": ", 1)[1] for line in done[1]], ["already running"] * 2)

    def codex_center(self):
        tid = "0199aaaa-bbbb-cccc-dddd-eeeeffff0000"
        panes = {"%7": {"window": "@1", "session": "home", "index": "1", "active": False, "window_active": False,
                        "next": "", "server": self.server, "pid": 70, "path": str(self.tmp), "title": "t",
                        "window_index": "1", "command": "codex"}}
        c = self.center(panes=panes)
        c.ps_table = lambda: {70: (1, 0.0, 0, f"codex resume {tid}", 500)}
        c.tick(persist=True)
        self.assertEqual(list(c.record), [tid])
        return c, tid

    def test_a_failed_or_empty_listing_with_the_server_up_changes_nothing(self):
        c, tid = self.codex_center()
        before = (self.sdir / "sessions.json").read_bytes()

        def fail():
            raise RuntimeError("tmux list-panes: lost server")

        c.ps_table = lambda: {}
        for listing in (fail, dict):
            c.list_panes = listing
            c.tick(persist=True)
            self.assertEqual((self.sdir / "sessions.json").read_bytes(), before)
            self.assertIsNone(c.record[tid]["vanished"])

    def test_a_failed_listing_with_the_server_gone_is_a_loss(self):
        self.server = f"{dead_pid()}:1"
        c, tid = self.codex_center()
        c.list_panes, c.ps_table = dict, lambda: {}
        c.tick(persist=True)
        self.assertIsNotNone(c.record[tid]["lost"])

    def test_two_closed_by_hand_half_a_minute_apart_are_not_a_loss(self):
        def refresh(ids, at):
            present = {i: {k: v for k, v in self.entry(i).items() if k in ("id", "kind", "name", "cwd", "config", "step",
                                                                           "transcript", "pid")} for i in ids}
            return ac.update_record(self.sdir, present, set(ids), {}, self.server, at)

        refresh("abc", self.now - 100)
        refresh("bc", self.now - 98)
        refresh("bc", self.now - 70)
        entries = refresh("c", self.now - 68)
        self.assertEqual([e["lost"] for e in entries.values()], [None, None, None])
        refresh("cde", self.now - 40)
        refresh("de", self.now - 38)
        refresh("de", self.now - 35)
        entries = refresh("e", self.now - 33)  # five seconds after c: a mass kill
        self.assertEqual(sorted(k for k, e in entries.items() if e["lost"]), ["c", "d"])

    def test_wrongly_typed_record_is_reported_and_the_snapshot_still_written(self):
        good = self.entry("a")
        for bad in ({"last_seen": "x"}, {"vanished": "x"}, {"lost": []}, {"name": 5}, {"step": "no"}, {"pid": []},
                    {"reopened": 3}, {"last_seen": 1e999}, {"kind": "other"}):
            self.write({"a": {**good, **bad}})
            text = (self.sdir / "sessions.json").read_text()
            (self.sdir / "snapshot.json").unlink(missing_ok=True)
            errors = self.center().tick(persist=True)["errors"]
            self.assertTrue(any("sessions.json" in e for e in errors), (bad, errors))
            self.assertTrue((self.sdir / "snapshot.json").exists())
            self.assertEqual((self.sdir / "sessions.json").read_text(), text)


if __name__ == "__main__":
    unittest.main()
