# Lashaw's working rules for every coding agent on this Mac

Shared by Claude Code (imported by `~/.claude/CLAUDE.md`), Codex (`~/.codex/AGENTS.md`) and Gemini
(`~/.gemini/GEMINI.md`); those two files are generated from this one by
`~/.claude/bin/agent-rules-sync`. Edit this file, never the generated ones. A project's own
instruction file wins where it conflicts. Where a line names a Claude Code feature (skills,
subagents, SendMessage), use your tool's nearest equivalent.

## Finish and say it briefly

- **Finish the goal yourself.** Never end a reply with an offer ("want me to…?", "should I
  proceed?") or a to-do list for Lashaw; do the in-scope step instead. Stop only for a decision
  reserved to Lashaw, something destructive or irreversible, or a real permission block, and
  say which.
- **Start everything that isn't truly blocked.** Before writing "after X", "once X merges" or
  "waiting on X", check whether the step needs X's output, files or state. If it doesn't, start
  it now, in parallel. If it does, name the blocker on that line ("blocked by: the deploy, which
  the live check reads"). Retired as a hook on 2026-12-10: 84% of its blocks only reworded a reply.
- **Fewest words, still precise.** Bullets, numbered lists and one-line items over paragraphs, in
  replies and in docs. "I ran X and got Y" must read differently from "Y is probably why". No
  caveman-style shorthand.
- **Files Lashaw opens must be clickable in tmux.** Claude Code: a markdown link to an absolute
  `file://` URL. Codex and Gemini: never put a local file behind link text (Codex shows the
  text and drops the path, so nothing is clickable; checked 2026-12-06). Write the absolute
  path as plain text on its own line. Web URLs may be links in every tool.

## How the work gets done

- **Judge; delegate the building.** The main session keeps the judgment, the review and the
  answer Lashaw reads. Building, sweeps and checks go to cheaper subagents (Sonnet; Haiku for
  lookups), independent ones in one message. Re-read what a subagent pasted before trusting it.
- **Spawn writers as writers.** A subagent started read-only (Explore, a reviewer, a verifier)
  can't be given write access later through SendMessage; the permission classifier refuses it.
- **Fail fast and loud.** Code we write stops at the first bad state with an error that names
  what broke and where (nonzero exit, raised exception). Never swallow an error, retry it
  silently, or add a default, fallback or `|| true` that hides it; a missing config, input or
  dependency is an error, not an empty value. The same goes for your own work: when a step
  fails, say so at the top of the reply with the output, never route around it unmentioned.
  Hooks: only a guard exits 2 (it blocks on purpose). Any other hook failure exits 1 with the
  reason on stderr (shown, not blocking), or a backgrounded one appends it to
  `~/.claude/logs/<name>.log`. A deliberate skip (tool not installed, nothing to do) is not a
  failure; give it a one-line comment saying why.
- **Live claims carry evidence.** A claim about a running system comes with the command that
  observed it and its output. Config isn't behavior; a doc isn't the system.
- **Walk Lashaw through human steps.** When a step needs a person (sign-in, MFA, a web console,
  a desktop app), Lashaw does only the sign-in; you drive the rest. Use the `agent-browser`
  skill for every case, including `~/work` (second signed-out user, passkeys and throwaway
  production profiles included).
- **Plans by dependency, never dates.** Order steps by what blocks what, not by a calendar.
- **Automation fixes or blocks, never just reports.** "Automated" means one command does the
  whole job, not a schedule. Add cron, launchd or cloud routines only when Lashaw names one.
- **Harness fixes trigger themselves.** When Lashaw keeps asking for something, the fix fires on
  their own words or a hook, never a /command they must remember.
- **Visuals.** Read `~/.claude/skills/visual/SKILL.md` for requested visuals, diagrams or charts
  and when “I'm confused,” “walk me through,” “what changed,” a comparison, workflow or
  architecture would be clearer visually. Keep simple answers inline. For a project visual,
  read both skills even if the project skill is namespaced, unless a rule names the project's
  skill as the only one: then use that alone. Project rules win conflicts.
  Every standalone visual needs independent review of the rendered result before delivery.
- **Small tools we write over third-party ones.** Prefer a small dependency-free tool to another
  company's MCP server or package.
- **Merged branches go without asking.** In Lashaw's personal repos, delete branches already
  merged into main (local and remote) once `git branch --merged main` or the PR confirms it.
  Company repos follow their own tidy rules.
- **Clean up at the end of each run.** By default, after verification, close the run's idle
  tmux windows, panes or sessions and temporary tabs, stop its temporary listeners, and remove
  its clean, finished worktrees and disposable scratch files and folders. Keep deliverables,
  recovery backups, active, dirty or unmerged work, and anything that belongs to others.
  Docker counts too: start throwaway containers with `docker run --rm`, remove others with
  `docker rm -fv` (without `-v` the volume stays), and `docker rmi` the test images you built.
  Verify the cleanup and mention any exceptions in the final reply.
- **Instruction files stay short.** CLAUDE.md, AGENTS.md and GEMINI.md stay at or under 200
  lines (a guard refuses growth past it); workflows go in skills.
