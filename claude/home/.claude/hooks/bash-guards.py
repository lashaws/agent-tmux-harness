#!/usr/bin/env python3
"""PreToolUse hook for Bash: refuses a few commands that must not run unattended.

Reads the hook JSON on stdin. The command is tokenized with shlex and split into simple commands,
so each rule judges real command words, not text inside quotes. Heredoc bodies are dropped first.
Exit 0 = allowed (no output). Exit 2 = refused (one-paragraph reason on stderr).
Exit 1 = this hook crashed or got bad input (reason on stderr).
"""
import json, os, re, shlex, subprocess, sys
from pathlib import Path

SEP_CHARS = set(";&|\n")
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)([A-Za-z_]\w*)\1")
ENV_OK_PARTS = {"example", "sample", "template"}
# git options that consume the next token as their value
GIT_VALUE_OPTS = {"-m", "--message", "-F", "--file", "-C", "--reuse-message", "-c", "--reedit-message", "--author", "--date", "-t", "--template", "--cleanup"}
PUSH_VALUE_OPTS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec", "--force-with-lease-value"}
HEAVY_SEQS = [("npm", "run", "build"), ("pnpm", "run", "build"), ("pnpm", "build"), ("yarn", "build"), ("next", "build"), ("docker", "build")]
SHELLS = {"sh", "bash", "zsh", "dash", "fish"}


class Refuse(Exception):
    pass


def strip_heredocs(cmd):
    out, delims = [], []
    for line in cmd.split("\n"):
        if delims:
            if line.strip() == delims[0]:
                delims.pop(0)
            continue
        out.append(line)
        delims = [m.group(2) for m in HEREDOC.finditer(line)]
    return "\n".join(out)


def split_commands(cmd):
    """Returns a list of simple commands, each a list of tokens."""
    lex = shlex.shlex(strip_heredocs(cmd), posix=True, punctuation_chars=";&|\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    segs, cur = [], []
    for tok in lex:
        if set(tok) <= SEP_CHARS:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(tok.rstrip(")`") if "(" not in tok else tok)
    if cur:
        segs.append(cur)
    return [h for h in (norm_head(s) for s in segs) if h]  # a bare assignment leaves nothing


def norm_head(seg):
    """Drops leading shell syntax and wrappers so seg[0] is the real command word."""
    seg = list(seg)
    while seg:
        w = seg[0]
        if w in ("do", "then", "else", "!", "{", "(", "time", "command", "env", "exec", "nohup") or re.match(r"^[A-Za-z_]\w*=", w):
            seg.pop(0)
        elif w.startswith("$(") and len(w) > 2:
            seg[0] = w[2:]
        elif w[0] in "({`" and len(w) > 1:
            seg[0] = w[1:]
        else:
            break
    return seg


def skip_values(args, value_opts):
    """Yields args with option values removed (so a commit message is never judged as a path or flag)."""
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a in value_opts:
            skip = True
        else:
            yield a


def git_parts(seg):
    """For a `git ...` command: (dir_from_-C or None, subcommand, args after the subcommand). Else None."""
    if not seg or Path(seg[0]).name != "git":
        return None
    i, cdir = 1, None
    while i < len(seg) and seg[i].startswith("-"):
        if seg[i] == "-C" and i + 1 < len(seg):
            cdir = seg[i + 1]
            i += 2
        elif seg[i] in ("-c", "--git-dir", "--work-tree", "--namespace") and i + 1 < len(seg):
            i += 2
        else:
            i += 1
    if i >= len(seg):
        return cdir, "", []
    return cdir, seg[i], seg[i + 1:]


def short_flags(a):
    """The short flags in a cluster like -am, stopping at one that takes a value (-m, -F, ...)."""
    if not a.startswith("-") or a.startswith("--"):
        return ""
    out = ""
    for ch in a[1:]:
        out += ch
        if ch in "mFCctuS":
            break
    return out


# --- rules -----------------------------------------------------------------------------------

def rule_env(segs):
    for seg in segs:
        args = seg[1:] if not git_parts(seg) else list(skip_values(seg[1:], GIT_VALUE_OPTS))
        for t in [seg[0]] + args:
            if re.search(r"\s", t):
                continue
            base = os.path.basename(t)
            if (base == ".env" or base.startswith(".env.")) and not ENV_OK_PARTS & set(base.split(".")[2:]):
                raise Refuse(f"Refused: `{t}` is a .env file, and reading it would put secrets in the transcript. Ask Lashaw to share what you need, or get the key names another way he approves (never the values).")


def rule_staging(segs):
    for seg in segs:
        g = git_parts(seg)
        if not g:
            continue
        _, sub, args = g
        args = list(skip_values(args, GIT_VALUE_OPTS))
        if sub == "add":
            bad = [a for a in args if a in ("-A", "--all", ".", ":/", "*") or ("A" in short_flags(a))]
            if bad:
                raise Refuse(f"Refused: `git add {bad[0]}` stages everything, including files you did not mean to. Stage explicit paths instead, e.g. `git add path/one path/two`.")
        elif sub == "commit":
            bad = [a for a in args if a == "--all" or "a" in short_flags(a)]
            if bad:
                raise Refuse(f"Refused: `git commit {bad[0]}` stages every tracked change. Stage explicit paths with `git add <path>` first, then run a plain `git commit`.")


def rule_no_verify(segs):
    for seg in segs:
        g = git_parts(seg)
        if g and g[1] in ("commit", "push") and "--no-verify" in skip_values(g[2], GIT_VALUE_OPTS):
            raise Refuse(f"Refused: `git {g[1]} --no-verify` skips the repo's hooks. Run the commit or push without it; if a hook fails, fix what it reports.")


def git_out(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=3)
    return r.returncode, r.stdout.strip()


def default_branch(repo):
    rc, out = git_out(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if rc == 0 and out:
        return out.removeprefix("origin/")
    for name in ("main", "master"):
        if git_out(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{name}")[0] == 0 or \
           git_out(repo, "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{name}")[0] == 0:
            return name
    return None


def resolve(base, d):
    return os.path.normpath(os.path.join(base, os.path.expanduser(d)))


def rule_default_branch(segs, cwd):
    cur = cwd
    for seg in segs:
        if seg and seg[0] == "cd" and len(seg) > 1 and seg[1] != "-":
            cur = resolve(cur, seg[1])
        elif seg and seg[0] == "cd":
            cur = os.path.expanduser("~")
        g = git_parts(seg)
        if not g or g[1] not in ("commit", "push"):
            continue
        cdir, sub, args = g
        repo = resolve(cur, cdir) if cdir else cur
        if not os.path.isdir(repo) or git_out(repo, "rev-parse", "--git-dir")[0] != 0:
            continue  # not a repo: nothing to protect
        if not git_out(repo, "remote")[1]:
            continue  # local-only repo: exempt
        default = default_branch(repo)
        rc, head = git_out(repo, "symbolic-ref", "--short", "HEAD")
        if default is None:
            continue
        on_default = rc == 0 and head == default
        hint = f"Create a feature branch (`git switch -c <name>`), commit there, and open a PR; `{default}` is the default branch."
        if sub == "commit":
            if on_default:
                raise Refuse(f"Refused: `git commit` while on `{default}`. {hint}")
            continue
        rest = list(skip_values(args, PUSH_VALUE_OPTS))
        if any(a in ("--delete", "-d") for a in rest):
            continue
        pos = [a for a in rest if not a.startswith("-")]
        refspecs = pos[1:]
        if not refspecs:
            if on_default:
                raise Refuse(f"Refused: `git push` with no refspec while on `{default}`. {hint}")
            continue
        for spec in refspecs:
            if spec.startswith(":"):
                continue  # deletion
            dest = spec.lstrip("+").split(":")[-1].removeprefix("refs/heads/")
            if dest == "HEAD":
                dest = head if rc == 0 else ""
            if dest == default:
                raise Refuse(f"Refused: `git push` to `{default}`. {hint}")


def rule_loops(segs, raw):
    for seg in segs:
        if seg[0] not in ("while", "until"):
            continue
        cond = norm_head(seg[1:])
        if cond and cond[0] == "read":
            continue
        toks = [t for s in segs for t in s]
        if any(Path(t).name in ("timeout", "gtimeout") for t in toks) or "$SECONDS" in raw or "${SECONDS" in raw or re.search(r"date\s+\+%s", raw):
            continue
        raise Refuse("Refused: a `while`/`until` loop with no time limit can run forever. For a background wait use run_in_background or Monitor; if a loop is needed, give it a deadline with `timeout`, `$SECONDS` or a `date +%s` comparison.")


def heavy_kind(tokens):
    """Name of the heavy run these tokens start, or None. A bare vitest (no file argument) counts."""
    for i, t in enumerate(tokens):
        if Path(t).name == "vitest":
            rest = [a for a in tokens[i + 1:] if not a.startswith("-")]
            if not [a for a in rest if a not in ("run", "watch", "dev")]:
                return "vitest"
    for seq in HEAVY_SEQS:
        n = len(seq)
        for i in range(len(tokens) - n + 1):
            if tuple(tokens[i:i + n]) == seq:
                return " ".join(seq)
    return None


def count_heavy(procs, own_pid):
    """procs: (pid, ppid, command) rows. Counts heavy runs, ignoring children of a heavy run
    (one `npm run build` spawns several matching processes) and this hook itself."""
    heavy = {}
    for pid, ppid, command in procs:
        toks = command.split()
        if pid == own_pid or not toks or Path(toks[0]).name in SHELLS or "bash-guards.py" in command:
            continue
        if heavy_kind(toks):
            heavy[pid] = ppid
    return sum(1 for p, pp in heavy.items() if pp not in heavy)


def running_procs():
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, timeout=3, check=True).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            rows.append((int(parts[0]), int(parts[1]), parts[2]))
    return rows


def rule_heavy(segs, procs=None):
    for seg in segs:
        if any(Path(t).name == "heavy" or t in ("$H", "${H}") for t in seg[:3]):
            continue  # heavy queues it itself
        kind = heavy_kind(seg)
        if not kind:
            continue
        n = count_heavy(procs if procs is not None else running_procs(), os.getpid())
        if n >= 2:
            raise Refuse(f"Refused: `{kind}` is a heavy run and {n} heavy runs (vitest, builds) are already going; a third would starve the machine. Wait for one to finish, then run it again.")
        return


def judge(cmd, cwd):
    segs = split_commands(cmd)
    for rule in (rule_env, rule_staging, rule_no_verify):
        rule(segs)
    rule_default_branch(segs, cwd)
    rule_loops(segs, cmd)
    rule_heavy(segs)


def main():
    data = json.load(sys.stdin)
    cmd = data["tool_input"]["command"]
    cwd = data.get("cwd") or os.getcwd()
    if not isinstance(cmd, str):
        raise TypeError("tool_input.command is not a string")
    judge(cmd, cwd)


if __name__ == "__main__":
    try:
        main()
    except Refuse as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    except Exception as e:  # any crash or bad input: exit 1, never 2, never silent
        print(f"bash-guards.py crashed: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
