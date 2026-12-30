"""End-to-end tests of agent-center on an ISOLATED tmux server (tmux -L acc-e2e-<pid>), never the user's.

Run: python3 -m unittest tests/e2e_isolated.py
Everything interactive (send-keys, attach, kill-server) goes to the private socket only; teardown kills that
server and the processes this file started, nothing else. Tests run in name order and share one server.
"""
import fcntl
import json
import os
import pty
import re
import shlex
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
AC = str(HERE / "agent-center")
SOCK = f"acc-e2e-{os.getpid()}"
COLS, ROWS = 200, 50


def tmux(*args, check=True):
    p = subprocess.run(["tmux", "-L", SOCK, *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise AssertionError(f"tmux {args}: {p.stderr.strip()}")
    return p.stdout


def wait_for(fn, timeout=15, what="condition"):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = fn()
            if last:
                return last
        except AssertionError as e:
            last = e
        time.sleep(0.2)
    raise AssertionError(f"timed out waiting for {what}; last={last!r}")


def panes_table():
    return tmux("list-panes", "-a", "-F", "#{pane_id} #{window_id} #{pane_index}")


class E2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="acc-e2e-"))
        cls.cfgdir = cls.tmp / "claude"
        cls.state = cls.tmp / "state"
        cls.state.mkdir()
        cls.client = None
        cls.env = {**os.environ, "AGENT_CENTER_TMUX_SOCKET": SOCK, "AGENT_CENTER_STATE": str(cls.state),
                   "AGENT_CENTER_CONFIG": str(cls.tmp / "config.json"), "SESSION_STATE_PROC_MATCH": "sleep",
                   "CLAUDE_CONFIG_DIR": str(cls.cfgdir)}
        cls.env.pop("TMUX", None)
        cls.env.pop("TMUX_PANE", None)
        (cls.tmp / "config.json").write_text(json.dumps({
            "accounts": [{"label": "fx", "config": str(cls.cfgdir)}], "fleets": [], "focus_width": "65%", "refresh_seconds": 0.5}))
        (cls.cfgdir / "sessions").mkdir(parents=True)
        # the isolated server: base-index 1 like the real one, a fixed size, no user config
        conf = cls.tmp / "tmux.conf"  # stands in for -f /dev/null: only the options the real server has that matter here
        conf.write_text("set -g exit-empty off\nset -g base-index 1\nset -g pane-base-index 1\nset -g default-size 200x50\nset -g focus-events on\n")
        subprocess.run(["tmux", "-L", SOCK, "-f", str(conf), "start-server"], env=cls.env, check=True)
        tmux("set-environment", "-g", "AGENT_CENTER_TMUX_SOCKET", SOCK)
        for k in ("AGENT_CENTER_STATE", "AGENT_CENTER_CONFIG", "SESSION_STATE_PROC_MATCH", "CLAUDE_CONFIG_DIR"):
            tmux("set-environment", "-g", k, cls.env[k])
        try:
            cls.build_fixture()
            cls.client = cls.attach_client()
        except BaseException:
            cls.tearDownClass()  # a failed setUpClass gets no teardown from unittest: don't leak the server
            raise

    @classmethod
    def tearDownClass(cls):
        if cls.client:
            cls.client[0].terminate()
            cls.client[0].wait()
            os.close(cls.client[1])
        sock = subprocess.run(["tmux", "-L", SOCK, "display-message", "-p", "#{socket_path}"], capture_output=True, text=True).stdout.strip()
        subprocess.run(["tmux", "-L", SOCK, "kill-server"], capture_output=True)  # the private server only
        if sock.endswith("/" + SOCK):
            Path(sock).unlink(missing_ok=True)
        subprocess.run(["rm", "-rf", str(cls.tmp)])

    # ---- fixture
    @classmethod
    def build_fixture(cls):
        sleep = f"exec sleep 600"
        tmux("new-session", "-d", "-s", "home", "-n", "w1", sleep)
        for _ in range(3):
            tmux("split-window", "-d", "-t", "home:w1", sleep)
        tmux("new-window", "-d", "-t", "home:", "-n", "w2", sleep)
        ids = tmux("list-panes", "-s", "-t", "home", "-F", "#{window_id} #{pane_id} #{pane_pid}").split("\n")
        ids = [l.split() for l in ids if l]
        names = ["alpha-wait", "bravo-work", "charlie-ready", "delta-idle", "echo-flip"]
        cls.sessions = {}
        for n, (win, pane, pid) in zip(names, ids):
            cls.sessions[n] = {"id": f"sess-{n}", "pane": pane, "window": win, "pid": int(pid)}
            cls.write_session(n, status={"alpha-wait": "waiting", "bravo-work": "busy", "charlie-ready": "shell",
                                         "delta-idle": "shell", "echo-flip": "busy"}[n], updated=1_000_000 + 1000 * len(cls.sessions))
        tr = {"alpha-wait": [cls.tool_use("Bash", {"command": "rm -rf /tmp/x"})]}
        for n in names:
            cls.write_transcript(n, tr.get(n, []))
        cls.home_table = cls.home_panes()
        (cls.state / "seen.json").write_text(json.dumps({cls.sessions["delta-idle"]["id"]: 10**13}))  # delta is already seen

    @classmethod
    def write_session(cls, name, status, updated, waiting_for=None):
        s = cls.sessions[name]
        e = {"pid": s["pid"], "sessionId": s["id"], "cwd": f"/tmp/{name}", "procStart": f"ps-{s['pid']}", "kind": "interactive",
             "entrypoint": "cli", "tmux": f"home:{s['window']}.{s['pane']}", "name": name, "status": status,
             "statusUpdatedAt": updated, "version": "9.9.9"}
        if status == "waiting":
            e["waitingFor"] = waiting_for or "permission prompt"
        (cls.cfgdir / "sessions" / f"{s['pid']}.json").write_text(json.dumps(e))

    @staticmethod
    def tool_use(name, inp):
        return json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": name, "input": inp}]}})

    @classmethod
    def write_transcript(cls, name, extra_lines):
        d = cls.cfgdir / "projects" / f"-tmp-{name}"
        d.mkdir(parents=True, exist_ok=True)
        base = json.dumps({"type": "user", "message": {"content": "hi"}})
        (d / f"{cls.sessions[name]['id']}.jsonl").write_text("\n".join([base, *extra_lines]) + "\n")

    @classmethod
    def attach_client(cls):
        """A pseudo terminal client attached to `home`, so switch-client has a client to move."""
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        p = subprocess.Popen(["tmux", "-L", SOCK, "attach", "-t", "home"], stdin=slave, stdout=slave, stderr=slave,
                             env={**cls.env, "TERM": "xterm-256color"}, close_fds=True)
        os.close(slave)
        threading.Thread(target=cls.drain, args=(master,), daemon=True).start()
        wait_for(lambda: tmux("list-clients", "-F", "#{client_name}").strip(), what="client attached")
        return p, master

    @staticmethod
    def drain(fd):
        try:
            while os.read(fd, 65536):
                pass
        except OSError:
            pass

    # ---- helpers
    @staticmethod
    def home_panes():
        return sorted(tmux("list-panes", "-s", "-t", "=home", "-F", "#{pane_id} #{window_id} #{pane_index}").splitlines())

    def select_row(self, name):
        for keys in ("j", "k"):
            for _ in range(14):
                if name in self.sel_line():
                    return
                self.keys(keys)
                time.sleep(0.35)
        raise AssertionError(f"could not select {name}: {self.sel_line()!r}")

    def command_widths(self):
        return {l.split()[0]: int(l.split()[1]) for l in tmux("list-panes", "-s", "-t", "=command", "-F", "#{pane_id} #{pane_width}").splitlines()}

    def loan(self):
        p = self.state / "loan.json"
        return json.loads(p.read_text()) if p.exists() else None

    def command_panes(self):
        return sorted(tmux("list-panes", "-s", "-t", "=command", "-F", "#{pane_id}").split())

    def stage_pane(self):
        for line in tmux("list-panes", "-a", "-F", "#{pane_id} #{@agent_center_stage}").splitlines():
            if line.endswith(" 1"):
                return line.split()[0]

    def client_name(self):
        return tmux("list-clients", "-F", "#{client_name}").split()[0]

    def ac(self, *args, check=True):
        p = subprocess.run([AC, *args], capture_output=True, text=True, env=self.env)
        if check and p.returncode != 0:
            raise AssertionError(f"agent-center {args}: {p.stderr.strip()}")
        return p

    @classmethod
    def tui_pane(cls):
        out = tmux("list-panes", "-s", "-t", "=command", "-F", "#{pane_id}\t#{pane_start_command}")
        for line in out.splitlines():
            pid, _, cmd = line.partition("\t")
            if cmd.strip("\"'").endswith("agent-center run"):
                return pid
        return None

    def screen(self):
        return tmux("capture-pane", "-p", "-t", self.tui_pane())

    def keys(self, *k):
        tmux("send-keys", "-t", self.tui_pane(), *k)

    def sel_line(self):
        return next((l for l in self.screen().splitlines() if l.startswith("▸")), "")

    # ---- tests (numbered: they share one server and build on each other)
    def test_01_open_builds_the_command_session(self):
        r = self.ac("open")
        self.assertIn("command", r.stdout)
        wait_for(self.tui_pane, what="TUI pane")
        wait_for(lambda: "WAITING ON YOU" in self.screen(), what="TUI render")
        tui = self.tui_pane()
        self.assertEqual(tmux("show-options", "-t", "=command:", "-v", "detach-on-destroy").strip(), "off")
        self.assertEqual(tmux("show-options", "-p", "-t", tui, "-v", "remain-on-exit").strip(), "on")
        self.assertEqual(tmux("show-options", "-p", "-t", tui, "-v", "@agent_center_tui").strip(), "1")
        self.assertEqual(tmux("display-message", "-p", "-t", tui, "#{pane_at_left}").strip(), "1")  # {left}: the stable target
        stage = wait_for(self.stage_pane, what="stage pane")
        self.assertIn(stage, self.command_panes())
        self.assertEqual(len(self.command_panes()), 2)
        widths = self.command_widths()
        self.assertAlmostEqual(widths[tui] / COLS, 0.35, delta=0.04)  # the list takes list_width (35%)
        self.assertAlmostEqual(widths[stage] / COLS, 0.65, delta=0.04)
        wait_for(lambda: "select an agent" in tmux("capture-pane", "-p", "-t", self.stage_pane()) or self.loan(), what="stage text")

    def test_02_lanes_render(self):
        scr = wait_for(lambda: (s := self.screen()) and "alpha-wait" in s and s, what="rows")
        self.assertIn("approve", scr)  # the list is 35% wide: the ask is cut with an ellipsis
        lines = scr.splitlines()
        pos = {k: next(i for i, l in enumerate(lines) if k in l) for k in ("WAITING ON YOU", "READY FOR YOU", "WORKING", "IDLE")}
        self.assertLess(pos["WAITING ON YOU"], pos["READY FOR YOU"])
        self.assertLess(pos["READY FOR YOU"], pos["WORKING"])
        self.assertLess(pos["WORKING"], pos["IDLE"])
        self.assertIn("charlie-ready", "\n".join(lines[pos["READY FOR YOU"]:pos["WORKING"]]))
        self.assertIn("bravo-work", "\n".join(lines[pos["WORKING"]:pos["IDLE"]]))
        self.assertNotIn("delta-idle", scr)  # Idle is collapsed to its header

    def test_03_selection_stays_on_its_id_while_another_row_flips(self):
        before = self.sel_line()
        self.keys("j", "j")  # move off the first row; whichever row that is, its name is what must stay selected
        wait_for(lambda: (l := self.sel_line()) and l != before, what="selection moved")
        time.sleep(1.0)  # both keypresses are processed
        first = self.sel_line()
        name = next(n for n in self.sessions if n in first)
        for i, status in enumerate(("shell", "busy", "waiting")):
            self.write_session("echo-flip", status=status, updated=2_000_000 + i * 1000)
            self.write_transcript("echo-flip", [self.tool_use("Bash", {"command": "ls"})] if status == "waiting" else [])
            time.sleep(1.2)  # > 2 ticks at 0.5 s
            self.assertIn(name, self.sel_line(), f"selection drifted after echo-flip became {status}")
        self.write_session("echo-flip", status="busy", updated=3_000_000)
        self.write_transcript("echo-flip", [])

    def view_command(self):
        tmux("switch-client", "-c", self.client_name(), "-t", "=command")

    def view_home(self):
        tmux("switch-client", "-c", self.client_name(), "-t", "=home")

    def test_04_loan_puts_the_selected_pane_beside_the_list(self):
        self.assertIsNone(self.loan())  # nobody is looking at `command` yet (the client is on home): nothing lent
        self.assertEqual(self.home_panes(), self.home_table)
        self.view_command()
        self.select_row("bravo-work")
        b = self.sessions["bravo-work"]
        wait_for(lambda: (self.loan() or {}).get("agent") == b["pane"], what="loan of bravo")
        self.assertIn(b["pane"], self.command_panes())  # the agent pane is in command, beside the TUI
        self.assertEqual(len(self.command_panes()), 2)
        size = {l.split()[0]: (int(l.split()[1]), int(l.split()[2])) for l in
                tmux("list-panes", "-s", "-t", "=command", "-F", "#{pane_id} #{pane_width} #{pane_height}").splitlines()}
        self.assertAlmostEqual(size[b["pane"]][0] / COLS, 0.65, delta=0.04)  # big enough to answer a permission prompt or a menu
        self.assertGreaterEqual(size[b["pane"]][1], ROWS - 2)
        stage = self.loan()["stage"]
        self.assertEqual(tmux("display-message", "-p", "-t", stage, "#{window_id}").strip(), b["window"])  # stage sits in its home slot
        wait_for(lambda: "on loan" in tmux("capture-pane", "-p", "-t", stage), what="stage text")
        self.keys("Right")  # type into it
        wait_for(lambda: tmux("display-message", "-p", "-t", "=command:", "#{pane_id}").strip() == b["pane"], what="focus in the loaned pane")
        tmux("select-pane", "-t", self.tui_pane())  # what C-b 0 does
        # moving the selection returns the first loan and lends the next
        self.select_row("charlie-ready")
        c = self.sessions["charlie-ready"]
        wait_for(lambda: (self.loan() or {}).get("agent") == c["pane"], what="loan of charlie")
        self.assertEqual(tmux("display-message", "-p", "-t", b["pane"], "#{window_id}").strip(), b["window"])  # bravo is home again

    def test_05_stale_loan_is_recovered_by_ensure_after_a_hard_kill(self):
        self.assertTrue(self.loan())
        pid = tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_pid}").strip()
        subprocess.run(["kill", "-9", pid])  # a crash: no atexit, loan.json stays
        wait_for(lambda: tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_dead}").strip() == "1", what="TUI dead")
        self.assertTrue(self.loan())
        procs = [subprocess.Popen([AC, "ensure"], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        for pr in procs:  # two ensures at once (C-b 0 pressed twice): the lock serialises them
            out, err = pr.communicate(timeout=60)
            self.assertEqual(pr.returncode, 0, err)
        # ensure itself handed the loaned pane back, before the respawned TUI could lend anything again
        self.assertEqual(self.home_panes(), self.home_table)
        self.assertIsNone(self.loan())
        wait_for(lambda: "WAITING ON YOU" in self.screen(), what="TUI respawned")
        self.assertEqual(tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_dead}").strip(), "0")
        self.assertEqual(self.ac("ensure").returncode, 0)  # idempotent

    def test_06_quit_returns_every_pane_to_its_slot(self):
        self.select_row("charlie-ready")
        c = self.sessions["charlie-ready"]
        wait_for(lambda: (self.loan() or {}).get("agent") == c["pane"], what="loan before quit")
        self.keys("q")
        wait_for(lambda: "quit? y/n" in self.screen(), what="quit prompt")
        self.keys("n")
        wait_for(lambda: "quit? y/n" not in self.screen(), what="prompt cleared")
        self.assertEqual(tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_dead}").strip(), "0")  # n cancels
        self.keys("q")
        wait_for(lambda: "quit? y/n" in self.screen(), what="quit prompt again")
        self.keys("y")
        wait_for(lambda: tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_dead}").strip() == "1", what="TUI exited")
        self.assertEqual(self.home_panes(), self.home_table)  # same pane ids, windows and indexes as before anything was loaned
        self.assertIsNone(self.loan())
        self.assertEqual(self.client_session(), "command")  # the client was not detached or moved

    def test_07_ensure_respawns_the_dead_tui_without_moving_the_client(self):
        self.ac("ensure")
        wait_for(lambda: "WAITING ON YOU" in self.screen(), what="TUI back")
        self.assertEqual(self.client_session(), "command")
        self.assertEqual(len(self.command_panes()), 2)

    def test_08_idle_expands_and_jumps(self):
        for _ in range(30):  # next lane until the Idle header is selected
            if "IDLE" in self.sel_line():
                break
            self.keys("n")
            time.sleep(0.3)
        self.assertIn("IDLE", self.sel_line())
        # leaving an agent for the header (which is no agent) hands it back and says so, without an error in the footer
        wait_for(lambda: self.loan() is None, what="loan returned on the Idle header")
        wait_for(lambda: "select an agent" in tmux("capture-pane", "-p", "-t", self.stage_pane()), what="idle stage text")
        self.assertNotIn("loan:", self.screen())
        self.keys("Enter")
        wait_for(lambda: "delta-idle" in self.screen(), what="idle rows expanded")
        self.keys("j")
        wait_for(lambda: "delta-idle" in self.sel_line(), what="delta-idle selected")
        time.sleep(0.8)  # let the loan settle first: Enter must hand it back before jumping
        self.keys("Enter")
        delta = self.sessions["delta-idle"]
        wait_for(lambda: tmux("list-panes", "-t", delta["window"], "-F", "#{pane_id}").split()[0] == delta["pane"], what="delta first pane")
        self.assertEqual(tmux("show-options", "-w", "-t", delta["window"], "-v", "@agent_center_layout").strip(), "focus")
        w = {l.split()[0]: int(l.split()[1]) for l in tmux("list-panes", "-t", delta["window"], "-F", "#{pane_id} #{pane_width}").splitlines()}
        self.assertEqual(tmux("show-options", "-w", "-t", delta["window"], "-v", "@agent_center_focus").strip(), delta["pane"])
        self.assertAlmostEqual(w[delta["pane"]] / COLS, 0.55, delta=0.05)  # 4 panes in a 50-row window: main-vertical 55%
        wait_for(lambda: self.client_session() == "home", what="client moved to the jumped pane's session")
        self.assertIsNone(self.loan())
        self.assertEqual(len(self.command_panes()), 2)

    def test_09_power_columns(self):
        scr = self.screen()
        self.assertRegex(scr, r"\d+% +\d+(\.\d)?[MG]")
        snap = json.loads((self.state / "snapshot.json").read_text())
        self.assertTrue(all("cpu" in r and "rss_mb" in r for r in snap["rows"]))
        self.assertGreaterEqual(snap["totals"]["rss_mb"], 0)
        self.assertIn("cpu", self.screen().splitlines()[0])

    def test_10_back_leaves_the_command_session(self):
        client = self.client_name()
        tmux("switch-client", "-c", client, "-t", "=command")
        self.assertEqual(self.client_session(), "command")
        self.ac("back", "-c", client)
        self.assertEqual(self.client_session(), "home")

    def test_11_a_crash_between_the_swap_and_the_record_is_repaired_by_ensure(self):
        self.view_home()
        wait_for(lambda: self.loan() is None, what="loan returned when nobody is on command")
        before = self.home_panes()
        self.view_command()
        tmux("set-environment", "-g", "AGENT_CENTER_TEST_DIE_AFTER_SWAP", "1")
        try:
            subprocess.run(["kill", "-9", tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_pid}").strip()])
            wait_for(lambda: tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_dead}").strip() == "1", what="TUI dead")
            self.ac("ensure")  # respawns a TUI that lends once and dies right after the swap
            wait_for(lambda: (self.loan() or {}).get("status") == "lending" and
                     tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_dead}").strip() == "1", what="crash mid-lend")
            self.assertNotEqual(self.home_panes(), before)  # a pane really is stranded in `command`
        finally:
            tmux("set-environment", "-gu", "AGENT_CENTER_TEST_DIE_AFTER_SWAP")
        self.ac("ensure")
        self.assertEqual(self.home_panes(), before)
        self.assertIsNone(self.loan())
        wait_for(lambda: "WAITING ON YOU" in self.screen(), what="TUI alive again")

    def test_12_a_record_from_another_tmux_server_is_dropped_without_swapping(self):
        self.view_home()
        wait_for(lambda: self.loan() is None, what="loan returned")
        before = self.home_panes()
        self.view_command()
        loan = wait_for(self.loan, what="a loan")
        subprocess.run(["kill", "-9", tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_pid}").strip()])
        wait_for(lambda: tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_dead}").strip() == "1", what="TUI dead")
        (self.state / "loan.json").write_text(json.dumps({**loan, "server": "1:1"}))
        r = self.ac("ensure")
        self.assertIn("another tmux server", r.stderr)
        self.assertIsNone(self.loan())
        # nothing was swapped by ensure: the agent is still in `command` until we put it back by hand (this is a test fixture repair)
        self.assertIn(loan["agent"], self.command_panes())
        wait_for(lambda: "WAITING ON YOU" in self.screen(), what="TUI back")
        tmux("swap-pane", "-d", "-s", loan["agent"], "-t", loan["stage"])
        (self.state / "loan.json").unlink(missing_ok=True)
        wait_for(lambda: self.home_panes() == before, what="fixture repaired")

    def test_13_loan_follows_the_client(self):
        self.view_home()
        wait_for(lambda: self.loan() is None, what="loan returned when no client is on command")
        before = self.home_panes()
        self.assertEqual(len(self.command_panes()), 2)
        self.view_command()
        wait_for(lambda: self.loan(), what="re-lent after the client came back")
        self.view_home()
        wait_for(lambda: self.loan() is None and self.home_panes() == before, what="returned again")

    def test_13b_losing_terminal_focus_keeps_the_loan(self):
        self.view_command()
        wait_for(lambda: self.loan(), what="a loan")
        agent = self.loan()["agent"]
        self.assertEqual(tmux("show", "-gv", "focus-events").strip(), "on")
        os.write(self.client[1], b"\x1b[O")  # terminal focus-out, as iTerm sends when another macOS app takes focus
        wait_for(lambda: "focused" not in tmux("list-clients", "-F", "#{client_flags}"), what="client unfocused")
        time.sleep(3)  # several ticks (refresh_seconds 0.5)
        self.assertIn(agent, self.command_panes())
        self.assertEqual((self.loan() or {}).get("agent"), agent)
        os.write(self.client[1], b"\x1b[I")  # focus back in

    # ---- lend must not re-layout the agent's home window; ensure restores the split; `new` keeps panes out of `command`
    def test_21_lend_and_give_back_keep_the_home_window_geometry(self):
        w1 = self.sessions["bravo-work"]["window"]
        self.view_home()
        wait_for(lambda: self.loan() is None, what="loan returned")
        # an earlier test made w1 a focus window (its count layout is re-applied on purpose): this one is a plain window
        saved = tmux("display-message", "-p", "-t", w1, "#{@agent_center_layout}\t#{@agent_center_focus}").rstrip("\n").split("\t")
        tmux("set-option", "-w", "-u", "-t", w1, "@agent_center_layout")
        tmux("set-option", "-w", "-u", "-t", w1, "@agent_center_focus")
        for opt, val in zip(("@agent_center_layout", "@agent_center_focus"), saved):
            if val:
                self.addCleanup(lambda o=opt, v=val: tmux("set-option", "-w", "-t", w1, o, v))
        tmux("select-layout", "-t", w1, "even-vertical")  # panes stacked: a main-vertical 35% would be obvious
        self.addCleanup(lambda: tmux("select-layout", "-t", w1, "tiled"))
        # the geometry, not which pane id sits in a slot: the stage pane takes the lent pane's slot
        layout = lambda: re.sub(r',"I":"%\d+"', "", tmux("display-message", "-p", "-t", w1, "#{window_layout}").strip())
        before = layout()
        self.view_command()
        self.select_row("bravo-work")
        wait_for(lambda: (self.loan() or {}).get("agent") == self.sessions["bravo-work"]["pane"], what="loan of bravo")
        time.sleep(1.5)
        self.assertEqual(layout(), before, "lend re-laid out the home window")
        self.view_home()
        wait_for(lambda: self.loan() is None, what="given back")
        self.assertEqual(layout(), before, "give_back changed the home window")
        self.view_command()

    def test_22_ensure_restores_the_split_after_the_tui_is_respawned(self):
        self.view_home()
        wait_for(lambda: self.loan() is None, what="loan returned")
        self.keys("q")
        wait_for(lambda: "quit? y/n" in self.screen(), what="quit prompt")
        self.keys("y")
        wait_for(lambda: tmux("display-message", "-p", "-t", self.tui_pane(), "#{pane_dead}").strip() == "1", what="TUI dead")
        tmux("resize-pane", "-t", self.tui_pane(), "-x", "119")
        self.ac("ensure")
        self.assert_split(COLS, what="after ensure")
        wait_for(lambda: "WAITING ON YOU" in self.screen(), what="TUI back")

    def active_pane(self):
        return tmux("display-message", "-p", "-t", "=command:", "#{pane_id}").strip()

    def load_tab_keys(self):
        lines = [l for l in (HERE.parent / "tmux.conf").read_text().splitlines() if l.startswith(("bind -n Tab ", "bind Tab "))]
        self.assertEqual(len(lines), 2)
        conf = self.tmp / "tab-keys.conf"
        conf.write_text("\n".join(["setw -g mode-keys vi", *lines]) + "\n")
        tmux("source-file", str(conf))

    def press(self, key):
        """The bytes iTerm sends, through the real client, so tmux's key tables see them."""
        os.write(self.client[1], {"tab": b"\t"}[key])

    def test_24_tab_goes_back_and_forth(self):
        self.load_tab_keys()
        self.view_command()
        tmux("select-pane", "-t", self.tui_pane())  # an earlier test may have left the keyboard in the agent
        self.select_row("bravo-work")
        b = self.sessions["bravo-work"]["pane"]
        wait_for(lambda: (self.loan() or {}).get("agent") == b, what="loan of bravo")
        for _ in range(3):
            self.press("tab")
            wait_for(lambda: self.active_pane() == b, what="keyboard in the agent")
            self.press("tab")
            wait_for(lambda: self.active_pane() == self.tui_pane(), what="keyboard in the list")
        self.assertIn("bravo-work", self.sel_line())
        self.press("tab")
        wait_for(lambda: self.active_pane() == b, what="keyboard in the agent")
        tmux("copy-mode", "-t", b)  # scrolled up in the agent: the key still works
        self.press("tab")
        wait_for(lambda: self.active_pane() == self.tui_pane(), what="back to the list from copy mode")
        tmux("send-keys", "-t", b, "-X", "cancel")

    def test_26_the_agent_still_gets_its_keys(self):
        """(where, what is pressed, the bytes the program must read); the keyboard never leaves the program."""
        self.load_tab_keys()
        paste = b"\x1b[200~a\tb\x1b[201~"
        for where, sent, want in (("command", b"\x1b[Z", b"\x1b[Z"), ("command", b"\x02\t", b"\t"), ("command", paste, paste),
                                  ("home", b"\t", b"\t"), ("home", b"\x1b[Z", b"\x1b[Z")):
            with self.subTest(where=where, sent=sent):
                got = self.tmp / "got"
                got.unlink(missing_ok=True)
                # ?2004h: the program asks for bracketed paste, as Claude and Codex do
                reader = f"printf '\\033[?2004h'; stty raw -echo; exec dd bs=1 count={len(want)} of={got} 2>/dev/null; sleep 60"
                self.view_command() if where == "command" else self.view_home()
                p = tmux(*(("split-window", "-t", "=command:1") if where == "command" else ("new-window", "-t", "home:")),
                         "-P", "-F", "#{pane_id}", f"sh -c {shlex.quote(reader.replace('exec dd', 'dd'))}").strip()
                try:
                    time.sleep(0.5)
                    os.write(self.client[1], sent)
                    wait_for(lambda: got.exists() and got.read_bytes() == want, timeout=5, what=f"{want!r} in the program")
                    self.assertEqual(tmux("display-message", "-p", "-t", f"={where}:", "#{pane_id}").strip(), p)
                finally:
                    tmux("kill-pane", "-t", p, check=False)

    def test_24b_fast_tabs_are_all_counted(self):
        self.load_tab_keys()
        self.view_command()
        tmux("select-pane", "-t", self.tui_pane())
        self.select_row("bravo-work")
        b = self.sessions["bravo-work"]["pane"]
        wait_for(lambda: (self.loan() or {}).get("agent") == b, what="loan of bravo")
        for gap in (0, 0.03, 0.08, 0.15):
            for n in (2, 3, 4, 2, 3, 4):
                tmux("select-pane", "-t", self.tui_pane())
                time.sleep(0.13)  # not in step with the 0.5 s refresh, so some presses land in the middle of one
                for _ in range(n):
                    self.press("tab")
                    time.sleep(gap)
                time.sleep(0.45)
                self.assertEqual(self.active_pane(), b if n % 2 else self.tui_pane(), f"{n} tabs {gap}s apart")
                self.assertEqual((self.loan() or {}).get("agent"), b)

    def test_25_an_agent_that_finishes_in_front_of_you_stays_put(self):
        self.load_tab_keys()
        self.view_command()
        self.select_row("bravo-work")
        b = self.sessions["bravo-work"]["pane"]
        wait_for(lambda: (self.loan() or {}).get("agent") == b, what="loan of bravo")
        self.addCleanup(self.write_session, "bravo-work", status="busy", updated=9_000_000)
        tmux("select-pane", "-t", self.tui_pane())
        os.write(self.client[1], b"\x1b[I")  # the terminal has focus, so the pane you are in is marked seen
        self.press("tab")
        wait_for(lambda: self.active_pane() == b, what="keyboard in the agent")
        self.write_session("bravo-work", status="shell", updated=8_000_000)  # done, and seen at once: Idle (collapsed)
        idle = lambda: (l := self.screen().splitlines()) and next(i for i, x in enumerate(l) if "IDLE" in x) \
            < next((i for i, x in enumerate(l) if "bravo-work" in x), -1)
        wait_for(idle, what="bravo under the Idle header")
        for _ in range(10):  # 3 s: several refreshes and the loan debounce
            self.assertEqual((self.loan() or {}).get("agent"), b, "another agent was swapped in")
            self.assertEqual(self.active_pane(), b)
            self.assertIn("bravo-work", self.sel_line())
            time.sleep(0.3)
        self.press("tab")

    def test_23_new_keys_in_command_create_the_pane_outside_it(self):
        lines = [l for l in (HERE.parent / "tmux.conf").read_text().splitlines()
                 if l.startswith(("bind | ", "bind - ", "bind % ", "bind '\"' ", "bind c "))]
        self.assertEqual(len(lines), 5)
        conf = self.tmp / "keys.conf"
        conf.write_text("\n".join(l.replace("agent-center new", f"{AC} new") for l in lines) + "\n")
        tmux("source-file", str(conf))
        known = {s["pane"] for s in self.sessions.values()}
        extras = lambda: set(tmux("list-panes", "-s", "-t", "=home", "-F", "#{pane_id}").split()) - known
        for case in ("tui", "loaned"):
            for key in ("|", "-", "%", '"', "c"):
                with self.subTest(case=case, key=key):
                    self.view_home()
                    wait_for(lambda: self.loan() is None, what="loan returned")
                    self.view_command()
                    wait_for(lambda: self.loan(), what="a loan")
                    tmux("select-pane", "-t", self.tui_pane() if case == "tui" else self.loan()["agent"])
                    os.write(self.client[1], b"\x02" + key.encode())
                    wait_for(extras, what="a new pane outside command")
                    wait_for(lambda: self.loan() is None, what="no loan.json")
                    self.assertEqual(self.client_session(), "home")
                    self.assertEqual(len(self.command_panes()), 2, self.command_panes())
                    self.assertEqual(len(tmux("list-windows", "-t", "=command", "-F", "#{window_id}").split()), 1)
                    self.assertEqual(self.home_panes_known(known), sorted(known))
                    for pane in extras():
                        tmux("kill-pane", "-t", pane)

    def home_panes_known(self, known):
        return sorted(set(tmux("list-panes", "-s", "-t", "=home", "-F", "#{pane_id}").split()) & known)

    # ---- adaptive layouts: windows of our own in `home`, relaid with `agent-center relayout <window_id>`
    def mkwin(self, n, height=None):
        win = tmux("new-window", "-d", "-P", "-F", "#{window_id}", "-t", "=home:", "exec sleep 600").strip()
        for _ in range(n - 1):
            tmux("split-window", "-d", "-t", win, "exec sleep 600")
            tmux("select-layout", "-t", win, "tiled")  # keep room for the next split
        if height:
            tmux("set-option", "-w", "-t", win, "window-size", "manual")
            tmux("resize-window", "-t", win, "-x", str(COLS), "-y", str(height))
        self.addCleanup(lambda: tmux("kill-window", "-t", win, check=False))
        return win

    def geometry(self, win):
        out = tmux("list-panes", "-t", win, "-F", "#{pane_id} #{pane_width} #{pane_height} #{pane_left} #{pane_top}").splitlines()
        return [(l.split()[0], *map(int, l.split()[1:])) for l in out]

    def focus_on(self, win, pane):
        tmux("set-option", "-w", "-t", win, "@agent_center_focus", pane)
        tmux("set-option", "-w", "-t", win, "@agent_center_layout", "focus")

    def test_14_layout_by_pane_count(self):
        expect = {2: 0.5, 3: 0.6, 4: 0.55, 5: 0.5, 6: 0.5}
        for n in (1, 2, 3, 4, 5, 6, 7, 9):
            win = self.mkwin(n)
            last = self.geometry(win)[-1][0]
            self.focus_on(win, last)
            self.ac("relayout", win)
            g = self.geometry(win)
            if n == 1:
                self.assertEqual(len(g), 1)
                continue
            first = sorted(g, key=lambda r: (r[3], r[4]))[0]
            self.assertEqual(tmux("list-panes", "-t", win, "-F", "#{pane_id}").split()[0], last, f"{n} panes: focus pane first")
            if n in expect:
                self.assertAlmostEqual(dict((r[0], r[1]) for r in g)[last] / COLS, expect[n], delta=0.03, msg=f"{n} panes")
            else:  # 7-9: tiled, the focus pane is top-left
                self.assertEqual(first[0], last)
                self.assertEqual((first[3], first[4]), (0, 0))

    def test_15_four_panes_in_a_short_window_are_a_two_by_two_grid(self):
        win = self.mkwin(4, height=30)
        last = self.geometry(win)[-1][0]
        self.focus_on(win, last)
        self.ac("relayout", win)
        g = self.geometry(win)
        self.assertEqual(sorted({r[3] for r in g}).__len__(), 2)  # two columns
        self.assertEqual(sorted({r[4] for r in g}).__len__(), 2)  # two rows
        self.assertEqual(tmux("list-panes", "-t", win, "-F", "#{pane_id}").split()[0], last)

    def test_16_a_new_split_then_relayout_keeps_the_focus_pane_biggest(self):
        win = self.mkwin(3)
        focus = self.geometry(win)[1][0]
        self.focus_on(win, focus)
        self.ac("relayout", win)
        tmux("split-window", "-d", "-t", win, "exec sleep 600")
        self.ac("relayout", win)
        g = self.geometry(win)
        self.assertEqual(len(g), 4)
        self.assertEqual(tmux("list-panes", "-t", win, "-F", "#{pane_id}").split()[0], focus)
        area = {r[0]: r[1] * r[2] for r in g}
        self.assertEqual(max(area, key=area.get), focus)

    def test_17_killing_the_focus_pane_clears_the_focus_options(self):
        win = self.mkwin(3)
        focus = self.geometry(win)[0][0]
        self.focus_on(win, focus)
        self.ac("relayout", win)
        tmux("kill-pane", "-t", focus)
        self.ac("relayout", win)
        self.assertEqual(tmux("display-message", "-p", "-t", win, "#{@agent_center_layout}|#{@agent_center_focus}").strip(), "|")
        self.assertEqual(len(self.geometry(win)), 2)

    def test_18_a_window_that_is_not_in_focus_is_never_touched(self):
        win = self.mkwin(3)
        tmux("select-layout", "-t", win, "even-vertical")
        before = tmux("display-message", "-p", "-t", win, "#{window_layout}")
        self.ac("relayout", win)
        self.assertEqual(tmux("display-message", "-p", "-t", win, "#{window_layout}"), before)

    def test_19_relayout_of_a_window_that_is_gone_is_a_quiet_success(self):
        r = self.ac("relayout", "@9999")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        # a window id that existed a moment ago (what a hook gets when the last pane closes the window)
        win = tmux("new-window", "-d", "-P", "-F", "#{window_id}", "-t", "=home:", "exec sleep 600").strip()
        self.focus_on(win, tmux("list-panes", "-t", win, "-F", "#{pane_id}").split()[0])
        tmux("kill-window", "-t", win)
        r = self.ac("relayout", win)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    # ---- the list keeps list_width however the window got its size
    def resize_client(self, cols, rows):
        proc, master = self.client
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        proc.send_signal(signal.SIGWINCH)

    def assert_split(self, cols, agent=None, what=""):
        """The TUI pane is list_width (35%) of the command window and the other pane the rest, +-3%."""
        def check():
            ww = int(tmux("display-message", "-p", "-t", "=command:", "#{window_width}").strip())
            w = self.command_widths()
            tui = w[self.tui_pane()]
            other = w[agent] if agent else max(v for k, v in w.items() if k != self.tui_pane())
            if ww != cols or not (abs(tui / ww - 0.35) <= 0.03 and abs(other / ww - 0.65) <= 0.03):
                raise AssertionError(f"{what}: window {ww} (want {cols}), tui {tui} = {tui / ww:.2f}, other {other} = {other / ww:.2f}")
            return True
        wait_for(check, timeout=10, what=what)

    def test_20_split_stays_list_width_after_attach_resize_lend_and_give_back(self):
        self.view_home()
        wait_for(lambda: self.loan() is None, what="loan returned")
        tmux("kill-session", "-t", "=command")
        tmux("set-option", "-g", "default-size", "90x25")  # `command` is made detached at a size no client has
        try:
            self.ac("ensure")
            self.assertEqual(tmux("display-message", "-p", "-t", "=command:", "#{window_width}x#{window_height}").strip(), "90x25")
            self.resize_client(172, 43)  # the client that attaches is a different size again
            wait_for(lambda: tmux("display-message", "-p", "-t", "=home:", "#{window_width}").strip() == "172", what="client resized")
            self.view_command()
            self.assert_split(172, what="after the client switched in")
            wait_for(lambda: self.loan(), what="a loan")
            agent = self.loan()["agent"]
            self.assert_split(172, agent, "after the lend")
            for cols in (300, 172, 250):  # same width class: tmux shares the change out evenly, not in proportion
                self.resize_client(cols, 43)
                self.assert_split(cols, agent, f"after the client resized to {cols}")
            self.select_row("charlie-ready")
            wait_for(lambda: (self.loan() or {}).get("agent") == self.sessions["charlie-ready"]["pane"], what="loan of charlie")
            self.assert_split(250, self.sessions["charlie-ready"]["pane"], "after the next lend")
            self.view_home()
            wait_for(lambda: self.loan() is None, what="given back")
            self.assert_split(250, what="after give_back")
            self.view_command()
            wait_for(lambda: self.loan(), what="lent again")
            self.assert_split(250, what="after lending again")
        finally:
            tmux("set-option", "-gu", "default-size")
            self.resize_client(COLS, ROWS)


    def client_session(self):
        return tmux("list-clients", "-F", "#{client_session}").split()[0]


if __name__ == "__main__":
    unittest.main()
