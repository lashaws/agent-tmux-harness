# agent-center menu-bar item

Shows `👤 N` (agents waiting on you), a dim `●` when none, or `⚠` when `snapshot.json` is missing,
unparseable or older than 30 s. Reads `~/.claude/state/agent-center/snapshot.json` every 3 s
(override: `AGENT_CENTER_SNAPSHOT=<path>`). Choosing a row runs `~/.local/bin/agent-center jump <id>`
and brings iTerm forward; a failed jump shows its stderr in an alert.

- Build: `bash bar/build.sh`
- Check logic: `bar/agent-center-bar --selftest`
- Run by hand: `bar/agent-center-bar &`
- There is no LaunchAgent; add one only if Lashaw asks for it.
