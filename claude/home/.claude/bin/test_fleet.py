import importlib.machinery
import io
import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_p = str(Path(__file__).resolve().parent / "fleet")
_spec = importlib.util.spec_from_loader("fleet", importlib.machinery.SourceFileLoader("fleet", _p))
fleet = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fleet)
fleet.SHARED_RULES = Path(tempfile.mkdtemp()) / "fleet-rules.md"  # never read the real shared rules


def make(steps, max_running=6, gates=None):
    d = Path(tempfile.mkdtemp())
    (d / "prompts").mkdir()
    for n, st in steps.items():
        (d / st["prompt"]).write_text(f"do {n}")
    man = {"repo": str(d), "window": "home:1", "steps": steps}
    if max_running is not None:
        man["max_running"] = max_running
    if gates is not None:
        man["gates"] = gates
    (d / "manifest.json").write_text(json.dumps(man))
    return d / "manifest.json"


def step(n, *blockers, touches=None):
    st = {"prompt": f"prompts/{n}.txt", "blocked_by": list(blockers)}
    if touches is not None:
        st["touches"] = touches
    return st


T0 = 1_800_000_000  # fixed "now" for reset times
OK_USAGE = [("5h", 10.0, T0 + 3600), ("7d", 20.0, T0 + 86400)]


class FleetTest(unittest.TestCase):
    def setUp(self):
        fleet.log = lambda msg: None
        # benign readers; tests override the one under test
        self.patches = {
            "usage_windows": mock.patch.object(fleet, "usage_windows", return_value=OK_USAGE),
            "waiting_names": mock.patch.object(fleet, "waiting_names", return_value=[]),
            "machine_load": mock.patch.object(fleet, "machine_load", return_value=(0.1, 8.0)),
            "ls_files": mock.patch.object(fleet, "ls_files", return_value=[
                "apps/web/a.ts", "apps/web/sub/b.ts", "packages/db/x.sql", "packages/db/sub/y.sql", "README.md"]),
        }
        self.mocks = {k: p.start() for k, p in self.patches.items()}
        mock.patch.object(fleet, "check_pane", return_value=None).start()
        self.addCleanup(mock.patch.stopall)

    def fleet(self, steps, running=(), **kw):
        m = fleet.load_manifest(make(steps, **kw))
        s = fleet.load_state(m)
        for r in running:
            s[r]["state"] = "running"
        return m, s

    def test_blocker_resolution(self):
        m = fleet.load_manifest(make({"a": step("a"), "b": step("b", "a"), "c": step("c", "a", "b")}))
        s = fleet.load_state(m)
        self.assertEqual(fleet.launchable(m, s), ["a"])
        s["a"]["state"] = "done"  # done is not released
        self.assertEqual(fleet.launchable(m, s), [])
        s["a"]["state"] = "released"
        self.assertEqual(fleet.launchable(m, s), ["b"])
        self.assertEqual(fleet.outstanding(m, s, "c"), ["b"])

    def test_unknown_blocker_fails(self):
        with self.assertRaises(fleet.FleetError):
            fleet.load_manifest(make({"a": step("a", "ghost")}))

    def test_max_running_cap(self):
        m = fleet.load_manifest(make({n: step(n) for n in "abcd"}, max_running=2))
        s = fleet.load_state(m)
        s["a"]["state"] = "running"
        self.assertEqual(fleet.launchable(m, s), ["b"])

    def test_dry_run_changes_nothing(self):
        m = fleet.load_manifest(make({"a": step("a")}))
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "open_pane") as op:
            self.assertEqual(fleet.launch(m, s, dry=True), ["a"])
            op.assert_not_called()
        self.assertEqual(s["a"]["state"], "pending")
        self.assertFalse(fleet.state_path(m).exists())

    def test_launch_opens_and_saves(self):
        m = fleet.load_manifest(make({"a": step("a")}))
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "open_pane", return_value="%9"):
            fleet.launch(m, s)
        s2 = fleet.load_state(m)
        self.assertEqual((s2["a"]["state"], s2["a"]["pane"]), ("running", "%9"))

    def test_release_refuses_unmerged_pr(self):
        m = fleet.load_manifest(make({"a": step("a")}))
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "run", return_value=json.dumps({"state": "OPEN", "mergedAt": None})):
            with self.assertRaisesRegex(fleet.FleetError, "not MERGED"):
                fleet.release(m, s, "a", [5])
        self.assertEqual(s["a"]["state"], "pending")

    def test_release_needs_pr_or_flag(self):
        m = fleet.load_manifest(make({"a": step("a")}))
        with self.assertRaises(fleet.FleetError):
            fleet.release(m, fleet.load_state(m), "a", [])

    def test_release_refuses_waiting_on_lashaw(self):
        m = fleet.load_manifest(make({"a": step("a")}))
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "run", return_value=json.dumps({"state": "MERGED"})), \
             mock.patch.object(fleet, "session_file", return_value={"sessionId": "x"}), \
             mock.patch.object(fleet, "session_state", return_value="👤 waiting on you"):
            with self.assertRaisesRegex(fleet.FleetError, "waiting on Lashaw"):
                fleet.release(m, s, "a", [5])
        self.assertEqual(s["a"]["state"], "pending")

    def test_release_unblocks_next(self):
        m = fleet.load_manifest(make({"a": step("a"), "b": step("b", "a")}))
        s = fleet.load_state(m)
        s["a"].update(state="running", pane="%1")

        def fake_run(args, cwd=None, env=None):
            if args[0] == "gh":
                return json.dumps({"state": "MERGED"})
            return ""
        with mock.patch.object(fleet, "run", side_effect=fake_run), \
             mock.patch.object(fleet, "session_file", return_value=None), \
             mock.patch.object(fleet, "pane_alive", return_value=False), \
             mock.patch.object(fleet, "open_pane", return_value="%2"):
            opened = fleet.release(m, s, "a", [5])
        self.assertEqual(opened, ["b"])
        self.assertEqual((s["a"]["state"], s["a"]["prs"]), ("released", [5]))

    def test_old_format_manifest_unchanged(self):
        m, s = self.fleet({n: step(n) for n in "abcd"}, max_running=2, running="a")
        self.assertEqual(fleet.launchable(m, s), ["b"])
        self.assertEqual(m["gates"], fleet.DEFAULT_GATES)

    def test_max_running_defaults_to_8(self):
        m, s = self.fleet({n: step(n) for n in "abcdefghij"}, max_running=None)
        self.assertEqual(m["max_running"], 8)
        self.assertEqual(len(fleet.launchable(m, s)), 8)

    def test_ceiling_holds_with_reason(self):
        m, s = self.fleet({"a": step("a"), "b": step("b")}, max_running=1, running="a")
        adm, held = fleet.evaluate(m, s)
        self.assertEqual(adm, [])
        self.assertRegex(held[0][1], r"^ceiling")

    def test_usage_holds_5h_and_7d_and_passes_below(self):
        m, s = self.fleet({"a": step("a")})
        self.mocks["usage_windows"].return_value = [("5h", 84.0, T0 + 3600), ("7d", 20.0, T0)]
        adm, held = fleet.evaluate(m, s)
        self.assertEqual(adm, [])
        self.assertRegex(held[0][1], r"^usage: 5h 84% used, resets ")
        self.mocks["usage_windows"].return_value = [("5h", 79.0, None), ("7d", 90.0, T0 + 5)]
        self.assertRegex(fleet.evaluate(m, s)[1][0][1], r"^usage: 7d 90% used")
        self.mocks["usage_windows"].return_value = [("5h", 79.0, None), ("7d", 89.0, None)]
        self.assertEqual(fleet.evaluate(m, s)[0], ["a"])

    def test_usage_gate_overrides(self):
        m, s = self.fleet({"a": step("a")}, gates={"usage_5h": 50})
        self.mocks["usage_windows"].return_value = [("5h", 60.0, T0)]
        self.assertEqual(fleet.evaluate(m, s)[0], [])

    def test_blocked_window_holds(self):
        m, s = self.fleet({"a": step("a")})
        self.mocks["usage_windows"].return_value = [("5h", 10.0, None), ("blocked", 100.0, T0)]
        self.assertRegex(fleet.evaluate(m, s)[1][0][1], r"^usage")

    def test_unreadable_usage_is_an_error(self):
        m, s = self.fleet({"a": step("a")})
        self.mocks["usage_windows"].side_effect = fleet.FleetError("no usage record")
        with self.assertRaisesRegex(fleet.FleetError, "no usage record"):
            fleet.launchable(m, s)

    def test_waiting_holds_and_passes(self):
        m, s = self.fleet({"a": step("a"), "b": step("b"), "c": step("c")}, running="ab")
        self.mocks["waiting_names"].return_value = ["a", "b"]
        adm, held = fleet.evaluate(m, s)
        self.assertEqual(adm, [])
        self.assertRegex(held[0][1], r"^waiting: 2 sessions")
        self.mocks["waiting_names"].return_value = ["a"]
        self.assertEqual(fleet.evaluate(m, s)[0], ["c"])

    def test_waiting_count_uses_session_tokens(self):
        m, s = self.fleet({"a": step("a"), "b": step("b"), "c": step("c")}, running="abc")
        self.patches["waiting_names"].stop()
        tokens = {"a": "👤 waiting on you", "b": "⚙ working", "c": "👤 x"}
        with mock.patch.object(fleet, "session_file", side_effect=lambda n: {"sessionId": n} if n != "c" else None), \
             mock.patch.object(fleet, "session_state", side_effect=lambda sid: tokens[sid]):
            self.assertEqual(fleet.waiting_names(m, s), ["a"])

    def test_machine_load_and_memory(self):
        m, s = self.fleet({"a": step("a"), "b": step("b")}, running="a")
        self.mocks["machine_load"].return_value = (0.9, 8.0)
        self.assertRegex(fleet.evaluate(m, s)[1][0][1], r"^machine: load 0.90")
        self.mocks["machine_load"].return_value = (0.8, 1.5)  # load equal to the gate passes
        self.assertRegex(fleet.evaluate(m, s)[1][0][1], r"^machine: 1.5 GB")
        self.mocks["machine_load"].return_value = (0.8, 2.0)
        self.assertEqual(fleet.evaluate(m, s)[0], ["b"])

    def test_anti_stall_skips_waiting_and_machine_when_idle(self):
        m, s = self.fleet({"a": step("a"), "b": step("b")})
        self.mocks["waiting_names"].return_value = ["x", "y", "z"]
        self.mocks["machine_load"].return_value = (5.0, 0.1)
        adm, held = fleet.evaluate(m, s)
        self.assertEqual(adm, ["a"])  # first step starts the fleet
        self.assertRegex(held[0][1], r"^waiting")  # the second now counts as running work

    def test_anti_stall_still_applies_usage_and_touches(self):
        m, s = self.fleet({"a": step("a")})
        self.mocks["usage_windows"].return_value = [("5h", 99.0, T0)]
        self.assertEqual(fleet.evaluate(m, s)[0], [])

    def test_touches_overlap_and_disjoint(self):
        steps = {"r": step("r", touches=["apps/web/**"]), "o": step("o", touches=["apps/web/*"]),
                 "d": step("d", touches=["packages/db/*"])}
        m, s = self.fleet(steps, running="r")
        adm, held = fleet.evaluate(m, s)
        self.assertEqual(adm, ["d"])
        self.assertEqual(held[0][0], "o")
        self.assertRegex(held[0][1], r"^touches: overlaps r on apps/web/a.ts")

    def test_step_without_touches_never_held_by_touches(self):
        steps = {"r": step("r", touches=["apps/web/**"]), "n": step("n")}
        m, s = self.fleet(steps, running="r")
        self.assertEqual(fleet.evaluate(m, s)[0], ["n"])
        steps = {"r": step("r"), "o": step("o", touches=["apps/web/**"])}
        m, s = self.fleet(steps, running="r")
        self.assertEqual(fleet.evaluate(m, s)[0], ["o"])

    def test_touches_between_candidates_in_one_pass(self):
        steps = {"a": step("a", touches=["packages/db/**"]), "b": step("b", touches=["packages/db/x.sql"])}
        m, s = self.fleet(steps)
        adm, held = fleet.evaluate(m, s)
        self.assertEqual((adm, held[0][0]), (["a"], "b"))

    def test_glob_star_does_not_cross_slash(self):
        self.assertEqual(fleet.expand(["packages/db/*"], ["packages/db/x.sql", "packages/db/sub/y.sql"]), {"packages/db/x.sql"})

    def test_unknown_gate_key_is_an_error(self):
        with self.assertRaisesRegex(fleet.FleetError, "unknown key 'max_waitng'"):
            fleet.load_manifest(make({"a": step("a")}, gates={"max_waitng": 3}))

    def test_defer_time_is_later_reset_plus_2min(self):
        held = [("a", "usage", [("5h", 90.0, T0 + 100)]), ("b", "usage", [("7d", 95.0, T0 + 900)]), ("c", "ceiling", None)]
        self.assertEqual(fleet.defer_time(held), T0 + 900 + 120)
        self.assertIsNone(fleet.defer_time([("c", "ceiling", None)]))

    def test_launch_schedules_one_deferred_and_replaces_old(self):
        m, s = self.fleet({"a": step("a")})
        s["deferred"] = {"pid": 4242, "at": T0}
        self.mocks["usage_windows"].return_value = [("5h", 90.0, T0 + 100), ("7d", 95.0, T0 + 900)]
        with mock.patch.object(fleet, "spawn_deferred", return_value={"pid": 777, "cmd": "c", "lstart": "L"}) as sp, \
             mock.patch.object(fleet, "kill_if_ours", return_value=True) as kill, \
             mock.patch.object(fleet, "open_pane") as op:
            self.assertEqual(fleet.launch(m, s), [])
        op.assert_not_called()
        kill.assert_called_once_with({"pid": 4242, "at": T0})
        sp.assert_called_once_with(m, T0 + 900 + 120)
        saved = fleet.load_state(m)
        self.assertEqual(saved["deferred"], {"pid": 777, "cmd": "c", "lstart": "L", "at": T0 + 1020})
        self.assertEqual(saved["a"]["state"], "pending")

    def test_dry_run_schedules_nothing(self):
        m, s = self.fleet({"a": step("a")})
        self.mocks["usage_windows"].return_value = [("5h", 90.0, T0)]
        with mock.patch.object(fleet, "spawn_deferred") as sp:
            fleet.launch(m, s, dry=True)
        sp.assert_not_called()

    def test_no_deferred_when_not_held_by_usage(self):
        m, s = self.fleet({"a": step("a"), "b": step("b")}, max_running=1)
        with mock.patch.object(fleet, "spawn_deferred") as sp, mock.patch.object(fleet, "open_pane", return_value="%1"):
            self.assertEqual(fleet.launch(m, s), ["a"])
        sp.assert_not_called()

    def test_deferred_launch_clears_its_own_record(self):
        m, s = self.fleet({"a": step("a")})
        s["deferred"] = {"pid": os.getpid(), "at": T0}
        with mock.patch.object(fleet, "open_pane", return_value="%1"):
            fleet.launch(m, s)
        self.assertNotIn("deferred", fleet.load_state(m))

    REC = {"pid": 4242, "cmd": "sh -c sleep 5; exec /x/fleet launch /d/manifest.json", "lstart": "Sat Dec 12 09:30:00 2026"}

    def _ps(self, cmd, lstart, rc=0):
        def fake(args, **kw):
            field = args[2][:-1]
            out = {"command": cmd, "lstart": lstart}[field] if rc == 0 else ""
            return mock.Mock(returncode=rc, stdout=out + "\n")
        return mock.patch.object(fleet.subprocess, "run", side_effect=fake)

    def test_kill_if_ours_exact_match_kills(self):
        with self._ps(self.REC["cmd"], self.REC["lstart"]), mock.patch.object(fleet.os, "kill") as k:
            self.assertTrue(fleet.kill_if_ours(self.REC))
        k.assert_called_once_with(4242, fleet.signal.SIGTERM)

    def test_kill_if_ours_refuses_mismatches(self):
        cases = {
            "prefix manifest path": (self.REC["cmd"] + "2", self.REC["lstart"], 0),
            "different command": ("vim notes.txt", self.REC["lstart"], 0),
            "reused pid, other start": (self.REC["cmd"], "Sun Dec 13 01:00:00 2026", 0),
            "dead pid": ("", "", 1),
        }
        for label, (cmd, lstart, rc) in cases.items():
            with self.subTest(label), self._ps(cmd, lstart, rc), mock.patch.object(fleet.os, "kill") as k:
                self.assertFalse(fleet.kill_if_ours(self.REC))
                k.assert_not_called()

    def test_kill_if_ours_refuses_incomplete_record(self):
        with mock.patch.object(fleet.os, "kill") as k:
            self.assertFalse(fleet.kill_if_ours({"pid": 4242, "at": T0}))
        k.assert_not_called()

    def test_spawn_deferred_detaches_and_records(self):
        m, _ = self.fleet({"a": step("a")})
        fleet.LOG = Path(tempfile.mkdtemp()) / "fleet.log"
        with mock.patch.object(fleet.subprocess, "Popen", return_value=mock.Mock(pid=99)) as po, \
             mock.patch.object(fleet, "ps_field", return_value="Sat Dec 12 09:30:00 2026"):
            rec = fleet.spawn_deferred(m, time.time() + 600)
        args, kw = po.call_args
        self.assertEqual(args[0][:2], ["sh", "-c"])
        self.assertRegex(args[0][2], r"^sleep \d+; exec .*fleet launch .*manifest\.json")
        self.assertTrue(kw["start_new_session"])
        self.assertEqual(kw["stdin"], fleet.subprocess.DEVNULL)
        self.assertEqual(rec, {"pid": 99, "cmd": "sh -c " + args[0][2], "lstart": "Sat Dec 12 09:30:00 2026"})

    def test_state_round_trip(self):
        m = fleet.load_manifest(make({"a": step("a")}))
        s = fleet.load_state(m)
        s["a"].update(state="running", pane="%3", prs=[7])
        fleet.save_state(m, s)
        self.assertEqual(fleet.load_state(m), s)


class RelayoutTest(unittest.TestCase):
    def _calls(self, show_rc, show_out, installed=True):
        calls = []

        def fake(args, **kw):
            calls.append(args)
            if args[1] == "show":
                return mock.Mock(returncode=show_rc, stdout=show_out, stderr="")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(fleet.subprocess, "run", side_effect=fake), \
             mock.patch.object(fleet.shutil, "which", return_value="/bin/agent-center" if installed else None):
            fleet.relayout("home:1")
        self.assertEqual(calls[0], ["tmux", "show", "-wv", "-t", "home:1", "@agent_center_layout"])
        return calls[1]

    def test_focus_delegates_to_agent_center(self):
        self.assertEqual(self._calls(0, "focus\n"), ["agent-center", "relayout", "home:1"])

    def test_focus_without_agent_center_keeps_main_vertical(self):
        self.assertEqual(self._calls(0, "focus\n", installed=False), ["tmux", "select-layout", "-t", "home:1", "main-vertical"])

    def test_unset_is_tiled(self):
        self.assertEqual(self._calls(0, ""), ["tmux", "select-layout", "-t", "home:1", "tiled"])


def edge(n, why="needs their code"):
    return {"step": n, "why": why}


def wstep(n, blocked=(), after=()):
    return {"prompt": f"prompts/{n}.txt", "blocked_by": list(blocked), "merge_after": list(after)}


class MergedLintTest(unittest.TestCase):
    def setUp(self):
        fleet.log = lambda msg: None
        for name, rv in (("usage_windows", OK_USAGE), ("waiting_names", []), ("machine_load", (0.1, 8.0)), ("ls_files", [])):
            mock.patch.object(fleet, name, return_value=rv).start()
        mock.patch.object(fleet, "check_pane", return_value=None).start()
        self.addCleanup(mock.patch.stopall)

    def gh(self, state):
        return mock.patch.object(fleet, "run", side_effect=lambda a, cwd=None, env=None: json.dumps({"state": state}) if a[0] == "gh" else "")

    def test_merged_refuses_unmerged_pr(self):
        m = fleet.load_manifest(make({"a": step("a")}))
        s = fleet.load_state(m)
        with self.gh("OPEN"), self.assertRaisesRegex(fleet.FleetError, "not MERGED"):
            fleet.merged(m, s, "a", [5])
        self.assertEqual(s["a"]["state"], "pending")

    def test_merged_unblocks_dependents_and_keeps_pane(self):
        m = fleet.load_manifest(make({"a": step("a"), "b": wstep("b", [edge("a")])}))
        s = fleet.load_state(m)
        s["a"].update(state="running", pane="%1")
        with self.gh("MERGED"), mock.patch.object(fleet, "open_pane", return_value="%2"), \
             mock.patch.object(fleet, "pane_alive") as alive:
            opened = fleet.merged(m, s, "a", [5])
        self.assertEqual(opened, ["b"])
        self.assertEqual((s["a"]["state"], s["a"]["pane"], s["a"]["prs"]), ("merged", "%1", [5]))
        alive.assert_not_called()

    def test_release_after_merged(self):
        m = fleet.load_manifest(make({"a": step("a")}))
        s = fleet.load_state(m)
        s["a"].update(state="merged", pane="%1", prs=[5])
        with self.gh("MERGED"), mock.patch.object(fleet, "session_file", return_value=None), \
             mock.patch.object(fleet, "pane_alive", return_value=False):
            fleet.release(m, s, "a", [5])
        self.assertEqual(s["a"]["state"], "released")

    def test_lint_clean_and_critical_path(self):
        p = make({"a": step("a"), "b": wstep("b", [edge("a")]), "c": wstep("c", [edge("b")]),
                  "d": wstep("d", [edge("a")], [edge("c")])})
        self.assertEqual(fleet.lint(p), ["a", "b", "c"])

    def test_lint_fails_missing_why_unknown_and_cycle(self):
        with self.assertRaisesRegex(fleet.FleetError, "b: blocked_by edge to a has no why"):
            fleet.lint(make({"a": step("a"), "b": step("b", "a")}))
        with self.assertRaisesRegex(fleet.FleetError, "unknown step 'ghost'"):
            fleet.lint(make({"a": wstep("a", [edge("ghost")])}))
        with self.assertRaisesRegex(fleet.FleetError, "cycle in blocked_by"):
            fleet.lint(make({"a": wstep("a", [edge("b")]), "b": wstep("b", [edge("a")])}))

    def test_launch_refuses_on_lint_failure(self):
        p = make({"a": step("a"), "b": step("b", "a")})
        with mock.patch.object(fleet, "launch") as la:
            with self.assertRaises(fleet.FleetError):
                fleet.main(["launch", str(p)])
            la.assert_not_called()
            fleet.main(["launch", str(p), "--legacy-ok"])
            la.assert_called_once()

    def test_rules_and_merge_after_line_appended(self):
        p = make({"a": step("a"), "b": wstep("b", after=[edge("a"), edge("c")]), "c": step("c")})
        (p.parent / "rules.md").write_text("RULE ONE\n")
        m = fleet.load_manifest(p)
        self.assertEqual(fleet.compose_prompt(m, "a"), "do a\n\nRULE ONE\n")
        self.assertEqual(fleet.compose_prompt(m, "b"), "do b\n\nRULE ONE\n\nQueue your PRs only after these steps have merged: "
                         "a, c (check with gh pr list --state merged).\n")
        self.assertEqual(fleet.compose_prompt(m, "a", rules=False), "do a")

    def test_shared_rules_come_before_fleet_rules(self):
        p = make({"a": step("a"), "b": wstep("b", after=[edge("a")])})
        (p.parent / "rules.md").write_text("RULE ONE\n")
        fleet.SHARED_RULES.write_text("SHARED\n")
        try:
            m = fleet.load_manifest(p)
            self.assertEqual(fleet.compose_prompt(m, "a"), "do a\n\nSHARED\n\nRULE ONE\n")
            self.assertTrue(fleet.compose_prompt(m, "b").startswith("do b\n\nSHARED\n\nRULE ONE\n\nQueue your PRs"))
            self.assertEqual(fleet.compose_prompt(m, "a", rules=False), "do a")
            (p.parent / "rules.md").unlink()
            self.assertEqual(fleet.compose_prompt(m, "a"), "do a\n\nSHARED\n")
        finally:
            fleet.SHARED_RULES.unlink()

    def test_no_rules_file_appends_nothing_but_merge_after_line(self):
        m = fleet.load_manifest(make({"a": step("a"), "b": wstep("b", after=[edge("a")])}))
        self.assertEqual(fleet.compose_prompt(m, "a"), "do a")
        self.assertNotIn("RULE", fleet.compose_prompt(m, "b"))
        self.assertIn("only after these steps have merged: a", fleet.compose_prompt(m, "b"))

    def test_launch_writes_composed_prompt_for_pane(self):
        p = make({"a": step("a")})
        (p.parent / "rules.md").write_text("RULE ONE\n")
        m = fleet.load_manifest(p)
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "open_pane", return_value="%1") as op:
            fleet.launch(m, s)
        self.assertEqual(op.call_args[0][2].read_text(), "do a\n\nRULE ONE\n")

    def test_dry_run_prints_prompt_tail(self):
        p = make({"a": step("a")})
        (p.parent / "rules.md").write_text("RULE ONE\n")
        m = fleet.load_manifest(p)
        with mock.patch("builtins.print") as pr:
            fleet.launch(m, fleet.load_state(m), dry=True)
        self.assertIn("RULE ONE", "\n".join(str(c.args[0]) for c in pr.call_args_list))


class GoalTest(unittest.TestCase):
    def setUp(self):
        fleet.log = lambda msg: None
        for name, rv in (("usage_windows", OK_USAGE), ("waiting_names", []), ("machine_load", (0.1, 8.0)), ("ls_files", [])):
            mock.patch.object(fleet, name, return_value=rv).start()
        self.addCleanup(mock.patch.stopall)

    def goal_manifest(self, body="/goal do a\n", extra=None):
        p = make({"a": step("a")})
        (p.parent / "prompts" / "a.txt").write_text(body)
        (p.parent / "rules.md").write_text("RULE " * 2000)
        if extra:
            man = json.loads(p.read_text())
            man.update(extra)
            p.write_text(json.dumps(man))
        return p

    def test_goal_prompt_gets_short_goal_under_limit(self):
        p = self.goal_manifest(body="/goal do a\n" + "x" * 3000, extra={"orchestrator": "Boss"})
        m = fleet.load_manifest(p)
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "open_pane", return_value="%1") as op, \
             mock.patch.object(fleet, "check_pane", return_value=None):
            fleet.launch(m, s)
        composed = p.parent / ".fleet-prompts" / "a.txt"
        self.assertGreater(len(composed.read_text()), 10000)
        goal = op.call_args[0][2].read_text()
        self.assertTrue(goal.startswith("/goal Finish fleet step a exactly as briefed in " + str(composed.resolve())))
        self.assertIn("session 'Boss'", goal)
        self.assertLess(len(goal), 4000)

    def test_orchestrator_defaults(self):
        m = fleet.load_manifest(self.goal_manifest())
        self.assertIn("session '__WORK_FLEET_ORCHESTRATOR__'", fleet.short_goal("a", Path("/x/a.txt"), m))

    def test_non_goal_prompt_keeps_old_path(self):
        m = fleet.load_manifest(self.goal_manifest(body="plain brief\n"))
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "open_pane", return_value="%1") as op, \
             mock.patch.object(fleet, "check_pane", return_value=None):
            fleet.launch(m, s)
        self.assertEqual(op.call_args[0][2], m["_dir"] / ".fleet-prompts" / "a.txt")
        self.assertTrue(op.call_args[0][2].read_text().startswith("plain brief"))

    def test_lint_fails_on_over_long_goal(self):
        p = self.goal_manifest(extra={"orchestrator": "O" * 4000})
        with self.assertRaisesRegex(fleet.FleetError, "a: short goal is .* characters"):
            fleet.lint(p)
        fleet.lint(self.goal_manifest())

    def test_check_pane_finds_errors_and_waits(self):
        waits = []
        for text, want in (("hi\nGoal condition is limited to 4000 characters\n", "Goal condition is limited to 4000 characters"),
                           ("ok\nError: boom\n", "Error: boom"), ("all fine\n", None)):
            with mock.patch.object(fleet, "run", return_value=text):
                self.assertEqual(fleet.check_pane("%1", waits.append), want)
        self.assertEqual(waits, [fleet.LAUNCH_WAIT] * 3)

    def test_launch_marks_failed_on_error_and_exits_loud(self):
        m = fleet.load_manifest(self.goal_manifest())
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "open_pane", return_value="%1"), \
             mock.patch.object(fleet, "run", return_value="Goal condition is limited to 4000 characters\n"):
            with self.assertRaisesRegex(fleet.FleetError, "a: Goal condition is limited"):
                fleet.launch(m, s, wait=lambda n: None)
        s2 = fleet.load_state(m)
        self.assertEqual((s2["a"]["state"], s2["a"]["reason"]), ("failed", "Goal condition is limited to 4000 characters"))
        with mock.patch("builtins.print") as pr:
            fleet.status(m, s2)
        self.assertIn("FAILED: Goal condition is limited", "\n".join(str(c.args[0]) for c in pr.call_args_list))

    def test_launch_stays_running_when_pane_is_clean(self):
        m = fleet.load_manifest(self.goal_manifest())
        s = fleet.load_state(m)
        with mock.patch.object(fleet, "open_pane", return_value="%1"), \
             mock.patch.object(fleet, "run", return_value="Welcome to Claude\n"):
            fleet.launch(m, s, wait=lambda n: None)
        self.assertEqual(fleet.load_state(m)["a"]["state"], "running")



WORKING_PANE = "some output\n✻ Cogitated for 13h 47m 22s\n\n  ⚙ working  esc to interrupt\n"
IDLE_PANE = "done it\n✻ Cogitated for 2m 1s\n\n❯ \n  ✓ done\n"
WAIT_PANE = "question?\n❯ \n  👤 waiting on you\n"
STUCK_PANE = "  ◯ implementer  Running check:quick validation checks   13h 15m 7s\n\n  ⚙ working\n"
SHORT_ROW_PANE = "  ◯ implementer  Running tests   4m 3s\n\n  ⚙ working\n"
DEAD_PANE = "Resume this session with:\n  claude --resume abc\n"


class ClassifyTest(unittest.TestCase):
    def test_classes(self):
        c = fleet.classify_pane
        self.assertEqual(c(WORKING_PANE, "2.1.346")[0], "working")
        self.assertEqual(c("x\nesc to interrupt\n", "node")[0], "working")
        self.assertEqual(c(IDLE_PANE, "2.1.346")[0], "idle")
        self.assertEqual(c(WAIT_PANE, "2.1.346")[0], "waiting")
        self.assertEqual(c(DEAD_PANE, "2.1.346")[0], "dead")
        self.assertEqual(c(IDLE_PANE, "zsh")[0], "dead")
        self.assertEqual(c(IDLE_PANE, "bash")[0], "dead")

    def test_stuck_names_the_subagent_row(self):
        cls, detail = fleet.classify_pane(STUCK_PANE, "2.1.346")
        self.assertEqual(cls, "stuck")
        self.assertIn("Running check:quick", detail)
        self.assertEqual(fleet.classify_pane("  ◯ a  doing   45m 3s\n", "x")[0], "stuck")
        self.assertEqual(fleet.classify_pane("  ◯ a  doing   30m\n", "x")[0], "stuck")

    def test_short_row_and_finished_turn_line_are_not_stuck(self):
        self.assertEqual(fleet.classify_pane(SHORT_ROW_PANE, "x")[0], "working")
        self.assertEqual(fleet.classify_pane("✻ Cogitated for 13h 47m 22s\n❯ \n  ✓ done\n", "x")[0], "idle")


class WatchTest(unittest.TestCase):
    def setUp(self):
        fleet.log = lambda msg: None
        self.addCleanup(mock.patch.stopall)
        self.sent = []
        self.pane_text = IDLE_PANE
        self.cmd = "2.1.346"

    def tmux(self, args, *a, **k):
        if args[:2] == ["tmux", "list-panes"]:
            return "%1 " + self.cmd + "\n"
        if args[:2] == ["tmux", "capture-pane"]:
            return self.pane_text
        if args[:2] == ["tmux", "send-keys"]:
            self.sent.append(args[2:])
            return ""
        raise AssertionError(args)

    def setup_fleet(self, **kw):
        m = fleet.load_manifest(make({"a": step("a")}, **kw))
        s = fleet.load_state(m)
        s["a"].update(state="running", pane="%1")
        mock.patch.object(fleet, "run", side_effect=self.tmux).start()
        mock.patch.object(fleet, "newest_session_id", return_value="sid-1").start()
        return m, s

    def round(self, m, s, t, **kw):
        with mock.patch("sys.stdout", new=io.StringIO()) as out:
            fleet.watch_round(m, s, clock=lambda: t, wait=lambda n: None, **kw)
        return out.getvalue()

    def test_nudge_once_per_idle_period_and_rearms(self):
        m, s = self.setup_fleet()
        self.round(m, s, T0)  # first seen idle
        self.assertEqual(self.sent, [])
        self.round(m, s, T0 + 9 * 60)
        self.assertEqual(self.sent, [])
        out = self.round(m, s, T0 + 10 * 60)
        self.assertIn("NUDGE a", out)
        self.assertEqual(len(self.sent), 2)  # text, then Enter
        self.assertEqual(self.sent[0][:2], ["-l", "-t"])
        self.assertIn("claim <item> a", self.sent[0][3])
        self.assertIn("backlog.md", self.sent[0][3])
        self.assertEqual(self.sent[1], ["-t", "%1", "Enter"])
        self.round(m, s, T0 + 30 * 60)
        self.assertEqual(len(self.sent), 2)  # not again in the same period
        self.pane_text = WORKING_PANE
        self.round(m, s, T0 + 31 * 60)
        self.pane_text = IDLE_PANE
        self.round(m, s, T0 + 32 * 60)
        self.round(m, s, T0 + 43 * 60)
        self.assertEqual(len(self.sent), 4)  # re-armed after working

    def test_threshold_is_a_gate(self):
        m, s = self.setup_fleet(gates={"idle_nudge_min": 3})
        self.round(m, s, T0)
        self.round(m, s, T0 + 3 * 60)
        self.assertEqual(len(self.sent), 2)

    def test_dry_run_sends_nothing(self):
        m, s = self.setup_fleet()
        self.round(m, s, T0, dry=True)
        out = self.round(m, s, T0 + 600, dry=True)
        self.assertIn("[dry-run] would type into %1", out)
        self.assertEqual(self.sent, [])

    def test_waiting_noted_once(self):
        m, s = self.setup_fleet()
        self.pane_text = WAIT_PANE
        self.assertIn("NOTE a", self.round(m, s, T0))
        self.assertNotIn("NOTE a", self.round(m, s, T0 + 300))
        self.assertEqual(self.sent, [])

    def test_stuck_alerts_every_round(self):
        m, s = self.setup_fleet()
        self.pane_text = STUCK_PANE
        out = self.round(m, s, T0)
        self.assertIn("ALERT a: stuck subagent", out)
        self.assertIn("13h 15m 7s", out)
        self.assertEqual(self.sent, [])

    def test_dead_alerts_with_resume_hint_and_does_not_resume_by_default(self):
        m, s = self.setup_fleet()
        self.cmd = "zsh"
        out = self.round(m, s, T0)
        self.assertIn("ALERT a: dead", out)
        self.assertIn("claude --resume sid-1 -n a", out)
        self.assertIn(".claude/worktrees/a", out)
        self.assertEqual(self.sent, [])
        self.assertIn("dead=1", out)

    def test_resume_dead_resumes_then_sends_goal_once(self):
        m, s = self.setup_fleet()
        (m["_dir"] / ".fleet-prompts").mkdir()
        (m["_dir"] / ".fleet-prompts" / "a.txt").write_text("brief")
        self.cmd = "zsh"
        self.round(m, s, T0, resume_dead=True)
        typed = [x[3] for x in self.sent if x[0] == "-l"]
        self.assertEqual(len(typed), 2)
        self.assertIn("claude --resume sid-1 -n a", typed[0])
        self.assertTrue(typed[1].startswith("/goal") and len(typed[1]) < 600)
        self.assertIn(".fleet-prompts/a.txt", typed[1])
        self.assertIn("git state", typed[1])
        self.round(m, s, T0 + 300, resume_dead=True)
        self.assertEqual(len([x for x in self.sent if x[0] == "-l"]), 2)  # not resumed again within the gap

    def test_gone_pane_is_dead_and_pending_steps_are_skipped(self):
        m, s = self.setup_fleet()
        s["a"]["pane"] = "%9"
        out = self.round(m, s, T0)
        self.assertIn("dead (pane is gone)", out)
        s["a"]["state"] = "pending"
        self.assertNotIn("ALERT", self.round(m, s, T0 + 1))


class BacklogTest(unittest.TestCase):
    def setUp(self):
        fleet.log = lambda msg: None
        self.m = fleet.load_manifest(make({"a": step("a")}))
        self.path = self.m["_dir"] / "backlog.md"
        self.path.write_text("# Backlog\n\n- [ ] B1 first thing\n- [~] B2 (claimed by a) second\n- [x] B3 third\n- [ ] B4 fourth\n")

    def test_backlog_lists_open_and_claimed(self):
        with mock.patch("sys.stdout", new=io.StringIO()) as out:
            fleet.backlog(self.m)
        text = out.getvalue()
        self.assertIn("open     B1 first thing", text)
        self.assertIn("claimed  B2 (claimed by a) second", text)
        self.assertIn("B4", text)
        self.assertNotIn("B3", text)

    def test_claim_and_done(self):
        self.assertEqual(fleet.backlog_set(self.m, "B1", "~", "a"), "- [~] B1 (claimed by a) first thing")
        self.assertIn("- [~] B1 (claimed by a) first thing\n", self.path.read_text())
        with self.assertRaises(fleet.FleetError):
            fleet.backlog_set(self.m, "B1", "~", "a")  # no longer open
        with self.assertRaises(fleet.FleetError):
            fleet.backlog_set(self.m, "B3", "~", "a")  # done
        fleet.backlog_set(self.m, "B4", "x")
        self.assertIn("- [x] B4 fourth", self.path.read_text())
        self.assertTrue(self.path.read_text().startswith("# Backlog\n"))
        with self.assertRaises(fleet.FleetError):
            fleet.backlog_set(self.m, "B9", "x")

    def test_missing_backlog_fails_loud(self):
        self.path.unlink()
        with self.assertRaises(fleet.FleetError):
            fleet.backlog(self.m)


if __name__ == "__main__":
    unittest.main()
