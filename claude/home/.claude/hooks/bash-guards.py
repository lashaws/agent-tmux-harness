#!/usr/bin/env python3
"""PreToolUse hook for Bash: refuses a few commands that must not run unattended.

Reads the hook JSON on stdin. The command is tokenized with shlex and split into simple commands,
so each rule judges real command words, not text inside quotes. Heredoc bodies are dropped first.
The tmux rule also looks inside $(...), backticks, `bash -c`, `eval`, `xargs` and `find -exec`. It guards
against mistakes, not evasion: `T=tmux; $T ...`, a heredoc piped to sh and a nested `tmux run-shell` or
`if-shell` are not seen.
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
TMUX_KILLS = ("kill-pane", "kill-window", "kill-session", "kill-server")
TMUX_KILL_ALIASES = {"killp": "kill-pane", "killw": "kill-window"}
# wrappers the tmux rule looks behind: (their options that take a value, operands before the command)
WRAPPERS = {"xargs": ("InLPEsdJRS", 0), "timeout": ("sk", 1), "gtimeout": ("sk", 1), "nice": ("n", 0),
            "sudo": ("ughpCTrtU", 0), "stdbuf": ("ioe", 0)}
# a socket name or path that is only a variable or substitution: empty, it may not be the private server meant
UNSURE_SOCKET = re.compile(r"(\$\{?\w+\}?|\$__sub.*|\$\(.*|`.*)\Z")
PLACEHOLDER = "$__sub"  # stands for a lifted "$(...)"
CASE_START, CASE_END = re.compile(r"""case\s+("[^"]*"|'[^']*'|\S+)\s+in(?=\s)"""), re.compile(r"esac(?![\w-])")
COMMAND_POSITION = re.compile(r"(\A|[;&|(){`\n!]|\b(do|then|else|elif|if|while|until|time))[ \t]*\Z")  # what may stand before a real `case`
REGEX_BEFORE = re.compile(r"=~[ \t]+\S*\Z")  # in [[ a =~ (#) ]] the `(#` is not a comment
ANSI_C = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.S)  # $'...', where \' does not end the string
TMUX_VALUE_OPTS = "LSfcT"  # tmux's own options (before the subcommand) that take a value
# a relative target part (-, +, +2, !, ~), a {token}, or a shell variable / substitution
UNSAFE_TARGET = re.compile(r"[$`{]|(^|[:.])([-+]\d*|!|~)$")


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


def scan_shell(text):
    """(text ready for shlex, the contents of every outermost $(...) and backtick pair).

    shlex cannot parse quotes nested in "$(...)", so each substitution inside double quotes is replaced by a
    placeholder that still reads as a variable (with a space if the original had one, so it stays "free text" to
    the .env rule). Unquoted ones are left in place, where shlex parses them and every rule sees their words.
    Comments are blanked: a `#` starts one only at the start of a word. $(( )) is arithmetic, not a substitution."""
    subs, edits = [], []  # edits: (start, end, replacement), in order, never overlapping

    def code(i, closer):
        depth, cases, quoted = 0, 0, False
        while i < len(text):
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "`" and closer == "`":
                return i
            if text.startswith("$((", i):
                depth += 0 if quoted else 2
                i += 3
                continue
            if c == "`" or text.startswith("$(", i):
                start, mark = i + (1 if c == "`" else 2), len(edits)
                end = code(start, "`" if c == "`" else ")")
                if closer is None:
                    subs.append(text[start:end])
                if quoted and end < len(text):
                    del edits[mark:]
                    edits.append((i, end + 1, PLACEHOLDER + (" _" if re.search(r"\s", text[i:end]) else "")))
                i = end
            elif c == '"':
                quoted = not quoted
            elif not quoted:
                word_start = i == 0 or text[i - 1] in " \t\n;&|()<>`"
                ansi = ANSI_C.match(text, i)
                if ansi and text[i - 1:i] != "$":  # not `$$'...'`, a pid and a plain string; shlex has no $'...': give it a plain '...' with the escaped quotes gone
                    edits.append((i, ansi.end(), "'" + ansi[1].replace("\\'", "_") + "'"))
                    i = ansi.end()
                    continue
                if c == "'":
                    end = text.find("'", i + 1)
                    i = len(text) if end < 0 else end
                elif c == "#" and word_start and not REGEX_BEFORE.search(text[max(0, i - 200):i]):
                    end = text.find("\n", i)
                    end = len(text) if end < 0 else end
                    edits.append((i, end, " " * (end - i)))
                    i = end
                    continue
                elif word_start and CASE_START.match(text, i) and COMMAND_POSITION.search(text[max(0, i - 200):i]):
                    cases += 1  # its `pattern)` does not close the substitution
                elif word_start and cases and CASE_END.match(text, i):
                    cases -= 1
                elif c == "(":
                    depth += 1
                elif c == ")" and depth:
                    depth -= 1
                elif c == ")" and closer == ")" and not cases:
                    return i
            i += 1
        return len(text)

    code(0, None)
    out, at = [], 0
    for a, b, new in edits:
        out += [text[at:a], new]
        at = b
    return "".join(out) + text[at:], subs


def split_commands(cmd):
    """Returns a list of simple commands, each a list of tokens."""
    return split_stripped(strip_heredocs(cmd))


def split_stripped(text):
    """split_commands for text whose heredoc bodies are already gone (stripping twice eats the lines after `<<`)."""
    lex = shlex.shlex(scan_shell(text)[0], posix=True, punctuation_chars=";&|\n")
    lex.commenters = ""  # shlex would cut at a `#` inside a word too; scan_shell has removed the real comments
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
        elif w[:1] in ("(", "{", "`") and len(w) > 1:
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


def unwrap(seg):
    """The command a wrapper such as xargs, timeout or sudo runs; any other command unchanged."""
    while seg and Path(seg[0]).name in WRAPPERS:
        value_opts, operands = WRAPPERS[Path(seg[0]).name]
        i = 1
        while i < len(seg) and seg[i].startswith("-"):
            i += 2 if len(seg[i]) == 2 and seg[i][1] in value_opts else 1
        seg = norm_head(seg[i + operands:])
    return seg


def inner_commands(seg):
    """(command strings `sh -c` or `eval` would run, commands `find -exec` would run) for one unwrapped command."""
    head = Path(seg[0]).name
    if head == "eval":
        return [" ".join(seg[1:])], []
    if head in SHELLS:
        for i, a in enumerate(seg[1:-1], 1):
            if a.startswith("-") and not a.startswith("--") and "c" in a:
                return [seg[i + 1]], []
    if head == "find":
        return [], [unwrap(seg[i + 1:]) for i, a in enumerate(seg) if a in ("-exec", "-execdir", "-ok", "-okdir")]
    return [], []


def tmux_parts(seg):
    """For a `tmux ...` command: (private server?, socket only a variable?, subcommand and args). Else None."""
    if Path(seg[0]).name != "tmux":
        return None
    i, private, unsure = 1, False, False
    while i < len(seg) and len(seg[i]) > 1 and seg[i].startswith("-"):
        for j, ch in enumerate(seg[i][1:], 1):
            if ch in TMUX_VALUE_OPTS:
                value = seg[i][j + 1:]
                if not value:
                    i += 1
                    value = seg[i] if i < len(seg) else ""
                if ch in "LS":
                    private = value != "default" if ch == "L" else not re.search(r"/tmux-[^/]+/default$", value)
                    unsure = bool(UNSURE_SOCKET.match(value))
                break
        i += 1
    return private, unsure, seg[i:]


def tmux_kill_name(word):
    """The kill command a tmux subcommand word runs (alias or unambiguous prefix), or None."""
    if word in TMUX_KILL_ALIASES:
        return TMUX_KILL_ALIASES[word]
    hits = [k for k in TMUX_KILLS if k.startswith(word)] if word.startswith("kill-") else []
    return hits[0] if len(hits) == 1 else None


def tmux_targets(args):
    """The values of every -t; a -t with nothing after it gives ""."""
    out = []
    for i, a in enumerate(args):
        if a.startswith("-") and "t" in a[1:]:
            out.append(a[a.index("t", 1) + 1:] or (args[i + 1] if i + 1 < len(args) else ""))
    return out


def check_tmux_kill(kill, args, private, unsure):
    hint = ("To close a fleet's panes run `fleet close <manifest> [<step>...]`; otherwise list them "
            "(`tmux list-panes -a -F '#{pane_id} #{pane_title}'`) and pass literal %ids.")
    if kill == "kill-server":
        if private and not unsure:
            return
        where = "a socket held only in a variable (empty, it is not the private server you meant)" if unsure else "the default server"
        raise Refuse(f"Refused: `tmux kill-server` on {where} can end every session running on this Mac. {hint}")
    if private:
        return
    if any(a.startswith("-") and "a" in a[1:].split("t")[0] for a in args):
        raise Refuse(f"Refused: `tmux {kill} -a` kills every other one, including sessions that are not yours. {hint}")
    targets = tmux_targets(args)
    bad = [t for t in targets if not t.lstrip("=") or UNSAFE_TARGET.search(t)]
    if bad or not targets:
        what = f"target `{bad[0]}`" if bad and bad[0] else "no target"
        raise Refuse(f"Refused: `tmux {kill}` with {what} can kill a pane you did not mean (tmux reads `-` as "
                     f"the previous one, and a variable may hold anything). {hint}")


def check_inner(text):
    """rule_tmux_kill on text held inside the command (a substitution, `sh -c`, `eval`)."""
    try:
        rule_tmux_kill(text)
    except ValueError:
        pass  # shlex cannot split it: it stays one opaque word, as the outer command (still judged) has it


def rule_tmux_kill(text):
    """`text` is a command with its heredoc bodies already stripped."""
    for inner in scan_shell(text)[1]:
        check_inner(inner)
    server = None  # (private, unsure) of the latest tmux command: `tmux a \; kill-pane` splits into a second segment
    for seg in split_stripped(text):
        seg = unwrap(seg)
        if not seg:
            continue
        strings, found = inner_commands(seg)
        for inner in strings:
            check_inner(inner)
        for command in [seg, *found]:
            parts = tmux_parts(command) if command else None
            if parts:
                server, rest = parts[:2], parts[2]
            elif server is not None and command and (command[0] in TMUX_KILLS or command[0] in TMUX_KILL_ALIASES):
                rest = command
            else:
                continue
            kill = tmux_kill_name(rest[0]) if rest else None
            if kill:
                check_tmux_kill(kill, rest[1:], *server)


def judge(cmd, cwd):
    segs = split_commands(cmd)
    for rule in (rule_env, rule_staging, rule_no_verify):
        rule(segs)
    rule_tmux_kill(strip_heredocs(cmd))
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
