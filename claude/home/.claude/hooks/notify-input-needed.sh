#!/bin/bash
# Banner + sound when Claude Code is blocked on Lashaw. Reads the hook JSON on stdin. Shared by both
# accounts: your-turn reads the account's list from $CLAUDE_CONFIG_DIR.
#   Notification hook   permission prompts and MCP elicitation dialogs. The idle reminder ("waiting
#                       for your input" after 60 s at the prompt) is skipped on purpose (Lashaw,
#                       2026-12-10): an idle prompt isn't blocked on anything.
#   PreToolUse hook     matcher AskUserQuestion: Claude Code raises no Notification when Claude asks
#                       a question, so it was missed unless the idle reminder fired. The banner
#                       shows the first question. Prints nothing, so the tool runs as normal.
# When commands handed to Lashaw are still open (~/.claude/bin/your-turn), the subtitle counts them.
input=$(cat)
event=$(jq -r '.hook_event_name // empty' <<<"$input")
cwd=$(jq -r '.cwd // empty' <<<"$input")
session=$(jq -r '.session_id // empty' <<<"$input")
project=$(basename "${cwd:-$PWD}")
subtitle="$project"

case "$event" in
  PreToolUse)
    [ "$(jq -r '.tool_name // empty' <<<"$input")" = "AskUserQuestion" ] || exit 0  # deliberate skip: only questions notify here
    message="Question: $(jq -r '.tool_input.questions[0].question // "Claude has a question"' <<<"$input")" ;;
  *)
    type=$(jq -r '.notification_type // empty' <<<"$input")
    message=$(jq -r '.message // "Claude Code needs your input"' <<<"$input")
    # deliberate skip: idle at the prompt (older builds send no notification_type, only this message)
    [ "$type" = "idle_prompt" ] && exit 0
    [ -z "$type" ] && grep -qi 'waiting for your input' <<<"$message" && exit 0 ;;
esac

if [ -n "$session" ]; then
  n=$("$HOME/.claude/bin/your-turn" count "$session") || n=0  # its error still reaches stderr
  [ "${n:-0}" -gt 0 ] && subtitle="$project · $n waiting on you"
fi

# Escape backslashes and double quotes for the AppleScript string literals.
esc() { sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' <<<"$1"; }

osascript -e "display notification \"$(esc "${message:0:200}")\" with title \"Claude Code\" subtitle \"$(esc "$subtitle")\" sound name \"Glass\""
