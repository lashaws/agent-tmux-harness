import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

_p = str(Path(__file__).resolve().parent / "pr-wait")
_spec = importlib.util.spec_from_loader("pr_wait", importlib.machinery.SourceFileLoader("pr_wait", _p))
w = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(w)


def pr(state="OPEN", mergeable="MERGEABLE", queue=True, auto=None, checks="PENDING"):
    return {"state": state, "mergeable": mergeable, "isInMergeQueue": queue, "autoMergeRequest": auto,
            "mergeCommit": {"oid": "abcdef1234567"} if state == "MERGED" else None,
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": checks} if checks else None}}]}}


class Listener:
    """A listener that attached and then ended with `code`."""
    def __init__(self, code):
        self.code, self.returncode, self.stopped = code, None, False

    def poll(self):
        return self.returncode

    def wait(self):
        self.returncode = self.code
        return self.code

    def terminate(self):
        self.stopped = True


class PrWait(unittest.TestCase):
    def run_wait(self, reads, codes=(8,) * 20, max_min=30, **kw):
        self.t = 0.0
        self.listeners = [Listener(c) for c in codes]
        it = iter(self.listeners)

        def listen(url, seconds, log):
            self.t += seconds if self.t else 0.1
            log.write("Listening for events.\n")
            log.flush()
            return next(it)
        with mock.patch.object(w, "listen", side_effect=listen), \
             mock.patch.object(w, "read_pr", side_effect=reads) as self.reads:
            return w.wait("o/r", 1, max_min, clock=lambda: self.t, sleep=lambda s: None, **kw)

    def test_verdicts(self):
        for p, code in ((pr("MERGED"), 0), (pr("CLOSED"), 2), (pr(mergeable="CONFLICTING"), 3), (pr(queue=False), 4),
                        (pr(checks="FAILURE"), 5), (pr("MERGED", checks="FAILURE"), 0)):
            self.assertEqual(w.verdict(p)[0], code)
        self.assertIsNone(w.verdict(pr()))
        self.assertIsNone(w.verdict(pr(checks=None)))
        self.assertIsNone(w.verdict(pr(queue=False, auto={"enabledAt": "x"})))
        self.assertIsNone(w.verdict(pr(checks="FAILURE"), ignore_checks=True))

    def test_already_merged_returns_at_once_and_stops_the_listener(self):
        self.assertEqual(self.run_wait([pr("MERGED")])[0], 0)
        self.assertTrue(self.listeners[0].stopped)

    def test_event_then_merged(self):
        self.assertEqual(self.run_wait([pr(), pr("MERGED")], codes=(0, 8))[0], 0)

    def test_missed_event_is_caught_by_the_reread(self):
        self.assertEqual(self.run_wait([pr(), pr(), pr("MERGED")])[0], 0)

    def test_queue_drop_needs_two_reads(self):
        self.assertEqual(self.run_wait([pr(queue=False), pr(queue=False)])[0], 4)
        self.assertEqual(self.run_wait([pr(queue=False), pr(), pr("MERGED")])[0], 0)

    def test_gives_up_at_the_limit(self):
        self.assertEqual(self.run_wait([pr()] * 20)[0], 8)

    def test_listener_failure_is_loud(self):
        with self.assertRaisesRegex(w.WaitError, "exited 4"):
            self.run_wait([pr()], codes=(4,))

    def test_bad_arguments_exit_1(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(w.main(["nope"]), 1)


if __name__ == "__main__":
    unittest.main()
