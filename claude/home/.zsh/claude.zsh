# claude.zsh — Claude Code shell wiring (tracked in ~/Dev/agent-tmux-harness/claude/home/.zsh/claude.zsh).

# --- Claude Code accounts ---
# Sessions started anywhere under ~/work use their own config dir (~/.claude-work), which
# gives them their own macOS Keychain credential item. Everywhere else,
# account rotation applies: `claude-account pick` (accounts in ~/.claude/local/accounts.tsv)
# chooses the account, pinned or auto-rotated when usage nears the threshold. The default
# account must run with CLAUDE_CONFIG_DIR UNSET (its login lives in the default Keychain
# item); other accounts share ~/.claude's harness through symlinks. Launchd/cron automation
# never sources .zshrc and keeps using ~/.claude.
# Per-account settings: if ~/.claude/local/account-settings/<account>.json exists (account name
# from accounts.tsv), sessions on that account load it with --settings, on top of the shared
# settings.json. Management subcommands (auth, plugin, mcp, ...) don't take it.
_claude_account_settings() {  # $1 = config dir ("" = default); sets reply=(--settings file) or ()
  reply=()
  case "$2" in
    accept-program|agents|attach|auth|auto-mode|doctor|gateway|import|install|kill|logs|mcp|plugin|plugins|purge|respawn|rm|setup-token|stop|ultrareview|update|upgrade) return 0 ;;
  esac
  local name
  name=$(CLAUDE_CONFIG_DIR="${1:-$HOME/.claude}" "$HOME/.claude/bin/claude-account" current) || {
    print -u2 "claude: account lookup failed for config dir ${1:-$HOME/.claude}"; return 1; }
  local file="$HOME/.claude/local/account-settings/$name.json"
  [[ -n "$name" && -f "$file" ]] && reply=(--settings "$file")
  return 0
}
claude() {
  local -a reply
  if [[ -n "$CLAUDE_CONFIG_DIR" ]]; then
    _claude_account_settings "$CLAUDE_CONFIG_DIR" "$1" || return 1
    command claude "${reply[@]}" "$@"
  elif [[ "$PWD" == "$HOME/work"(|/*) ]]; then
    _claude_account_settings "$HOME/.claude-work" "$1" || return 1
    CLAUDE_CONFIG_DIR="$HOME/.claude-work" command claude "${reply[@]}" "$@"
  else
    local dir
    dir=$("$HOME/.claude/bin/claude-account" pick)
    _claude_account_settings "$dir" "$1" || return 1
    if [[ -n "$dir" ]]; then
      CLAUDE_CONFIG_DIR="$dir" command claude "${reply[@]}" "$@"
    else
      command claude "${reply[@]}" "$@"
    fi
  fi
}
alias ca="$HOME/.claude/bin/claude-account"

# Attach-or-create one tmux session per Claude account. Starting each session
# with -c pins its base dir, so every pane (prefix c / | / - / % / ") inherits a
# cwd on the correct side of the ~/work boundary.
# Nesting-aware: .zshrc auto-attaches every terminal to the "home" session, so
# these usually run from INSIDE tmux, where `new-session -A` refuses to nest.
_tsess() {  # $1=session name  $2=base dir
  tmux has-session -t "$1" 2>/dev/null || tmux new-session -d -s "$1" -c "$2"
  if [ -n "$TMUX" ]; then tmux switch-client -t "$1"; else tmux attach-session -t "$1"; fi
}
twork() { _tsess work "$HOME/work/__WORK_REPO__"; }

# your-turn: mark handed-over commands done when Lashaw runs them in tmux.
[ -f ~/.zsh/your-turn-watch.zsh ] && source ~/.zsh/your-turn-watch.zsh
