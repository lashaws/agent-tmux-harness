import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


ADAPTER_PATH = Path(__file__).resolve().parents[1] / "home/.claude/hooks/agent-adapter.py"
SPEC = importlib.util.spec_from_file_location("agent_adapter", ADAPTER_PATH)
adapter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(adapter)


class CodexProjectGuardTests(unittest.TestCase):
    SHELL_EVENT = {"cwd": "/session", "tool_name": "Bash", "tool_input": {"command": "printf synthetic"}}

    def test_command_uses_native_workdir(self):
        payload, = adapter.normalize("codex", "pre-tool", {
            "cwd": "/session", "tool_cwd": "/workspace", "tool_name": "Bash",
            "tool_input": {"command": "printf synthetic"},
        })
        self.assertEqual(payload["cwd"], "/workspace")
        self.assertEqual(payload["codex_session_cwd"], "/session")

    def test_command_uses_relative_workdir(self):
        payload, = adapter.normalize("codex", "pre-tool", {
            **self.SHELL_EVENT, "tool_input": {"cmd": "printf synthetic", "workdir": "relative"},
        })
        self.assertEqual(payload["cwd"], "/session/relative")

    def test_patch_includes_delete_and_both_move_paths(self):
        calls = adapter.normalize("codex", "pre-tool", {
            "cwd": "/session", "tool_cwd": "/workspace", "tool_name": "apply_patch",
            "tool_input": {"command": """*** Begin Patch
*** Update File: before.txt
*** Move to: after.txt
@@
-before
+after
*** Delete File: removed.txt
*** Add File: added.txt
+synthetic
*** End Patch
"""}})
        self.assertEqual([c["tool_input"]["file_path"] for c in calls], [
            "/workspace/before.txt", "/workspace/after.txt",
            "/workspace/removed.txt", "/workspace/added.txt",
        ])

    def test_project_guard_blocks_before_other_guards(self):
        for result in (
            subprocess.CompletedProcess([], 2, "", "fixture deny"),
            subprocess.CompletedProcess([], 1, "", "fixture fail"),
            subprocess.CompletedProcess([], 0, "invalid decision", ""),
            subprocess.CompletedProcess([], 0, '{"hookSpecificOutput": []}', ""),
            subprocess.CompletedProcess([], 0, '{"hookSpecificOutput": {"permissionDecision": "invalid"}}', ""),
            subprocess.CompletedProcess([], 0, '{"hookSpecificOutput": {"permissionDecision": "ask", "permissionDecisionReason": null}}', ""),
            subprocess.CompletedProcess([], 0, '{\n  "decision": "block", "reason": "fixture deny"\n}', ""),
        ):
            with self.subTest(result=result), patch.object(adapter.os.path, "lexists", return_value=True), \
                 patch.object(subprocess, "run", return_value=result) as run:
                output = self.run_adapter(self.SHELL_EVENT)
                self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")
                run.assert_called_once()

    def test_only_marker_present_requires_dispatcher(self):
        with patch.object(adapter.os.path, "lexists", side_effect=[False, True]), \
             patch.object(subprocess, "run", side_effect=FileNotFoundError) as run:
            output = self.run_adapter(self.SHELL_EVENT)
        call, = run.call_args_list
        self.assertEqual(call.args[0], [adapter.CODEX_PROJECT_GUARD])
        self.assertIn("FileNotFoundError", output["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_absent_dispatcher_and_marker_use_existing_guards(self):
        with patch.object(adapter.os.path, "lexists", return_value=False), \
             patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            self.assertIsNone(self.run_adapter(self.SHELL_EVENT))
        self.assertEqual([call.args[0] for call in run.call_args_list], adapter.PRE)

    def test_configured_dispatcher_requires_session_cwd(self):
        event = {key: value for key, value in self.SHELL_EVENT.items() if key != "cwd"}
        event["tool_cwd"] = "/elsewhere"
        with patch.object(adapter.os.path, "lexists", return_value=True), patch.object(subprocess, "run") as run:
            output = self.run_adapter(event)
        self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")
        run.assert_not_called()

    def test_malformed_events_block_before_any_guard(self):
        for event in (
            None, [],
            {**self.SHELL_EVENT, "hook_event_name": "PostToolUse"},
            {**self.SHELL_EVENT, "tool_input": {}},
            {**self.SHELL_EVENT, "tool_input": {"command": " "}},
            {**self.SHELL_EVENT, "tool_input": []},
            {**self.SHELL_EVENT, "tool_cwd": []},
            {**self.SHELL_EVENT, "cwd": "relative"},
            {**self.SHELL_EVENT, "tool_name": "unsupported"},
            {**self.SHELL_EVENT, "tool_name": "apply_patch", "tool_input": {"patch": ""}},
        ):
            with self.subTest(event=event), patch.object(adapter.os.path, "lexists", return_value=True), \
                 patch.object(subprocess, "run") as run:
                output = self.run_adapter(event)
                self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")
                run.assert_not_called()

    @staticmethod
    def run_adapter(event):
        output = io.StringIO()
        with patch.object(sys, "argv", ["agent-adapter.py", "codex", "pre-tool"]), \
             patch.object(sys, "stdin", io.StringIO(json.dumps(event))), contextlib.redirect_stdout(output):
            adapter.main()
        return json.loads(output.getvalue()) if output.getvalue() else None


if __name__ == "__main__":
    unittest.main()
