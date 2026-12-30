#!/usr/bin/env python3
"""PreToolUse Bash hook wired into the implementer agent: it never pushes, merges or waits on CI.

Exit 0 = allowed (no output). Exit 2 = refused (reason on stderr). Exit 1 = crash or bad input.
"""
import json, sys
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


bg = _load("bash_guards", str(Path(__file__).resolve().with_name("bash-guards.py")))


def gh_words(seg):
    """Positional words of a `gh ...` command (options and -R's value removed), else None."""
    if not seg or Path(seg[0]).name != "gh":
        return None
    return [a for a in bg.skip_values(seg[1:], {"-R", "--repo"}) if not a.startswith("-")]


def judge(cmd):
    for seg in bg.split_commands(cmd):
        g = bg.git_parts(seg)
        if g and g[1] == "push":
            raise bg.Refuse("Refused: an implementer never pushes. Finish the change, report the diff and the check output to the main session, and let it push.")
        w = gh_words(seg)
        if w and w[:2] == ["pr", "merge"]:
            raise bg.Refuse("Refused: an implementer never merges. Report back to the main session, which decides and merges.")
        if w and ((w[:2] == ["pr", "checks"] and "--watch" in seg) or w[:2] == ["run", "watch"]):
            raise bg.Refuse("Refused: an implementer never waits on CI. Report what you have to the main session, which watches anything slow.")


if __name__ == "__main__":
    try:
        data = json.load(sys.stdin)
        cmd = data["tool_input"]["command"]
        if not isinstance(cmd, str):
            raise TypeError("tool_input.command is not a string")
        judge(cmd)
    except bg.Refuse as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"implementer-refuse.py crashed: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
