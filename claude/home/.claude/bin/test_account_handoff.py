import importlib.machinery
import importlib.util
import os
import unittest
from pathlib import Path

_p = str(Path(__file__).resolve().parent / "account-handoff")
_spec = importlib.util.spec_from_loader("account_handoff", importlib.machinery.SourceFileLoader("account_handoff", _p))
ah = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ah)

HOME = os.path.expanduser("~")


class RelaunchLine(unittest.TestCase):
    def test_non_default_sets_dir(self):
        line = ah.relaunch_line("sid1", ["--model", "opus"], "go on", HOME + "/.claude-qt2", False)
        self.assertTrue(line.startswith("CLAUDE_CONFIG_DIR=%s/.claude-qt2 claude --resume sid1 --model opus " % HOME))

    def test_default_unsets_and_uses_wrapper(self):
        line = ah.relaunch_line("sid1", [], "go on", HOME + "/.claude", True)
        self.assertTrue(line.startswith("(unset CLAUDE_CONFIG_DIR; claude --resume sid1 "))
        self.assertTrue(line.endswith(")"))
        self.assertNotIn("env ", line)

    def test_dir_with_space_quoted(self):
        self.assertIn("CLAUDE_CONFIG_DIR='/a b/c' ", ah.relaunch_line("s", [], "p", "/a b/c", False))


class EnvMatches(unittest.TestCase):
    def test_wrong_account_flagged(self):
        env = {"CLAUDE_CONFIG_DIR": HOME + "/.claude-personal"}
        self.assertFalse(ah.env_matches(env, HOME + "/.claude-qt2", False))

    def test_right_account(self):
        env = {"CLAUDE_CONFIG_DIR": HOME + "/.claude-qt2"}
        self.assertTrue(ah.env_matches(env, HOME + "/.claude-qt2", False))

    def test_non_default_but_unset_flagged(self):
        self.assertFalse(ah.env_matches({}, HOME + "/.claude-qt2", False))

    def test_default_requires_unset(self):
        self.assertTrue(ah.env_matches({}, HOME + "/.claude", True))
        self.assertFalse(ah.env_matches({"CLAUDE_CONFIG_DIR": HOME + "/.claude-personal"}, HOME + "/.claude", True))


if __name__ == "__main__":
    unittest.main()
