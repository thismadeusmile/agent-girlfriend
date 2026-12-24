#!/usr/bin/env bash
# agent-girlfriend universal installer (Grok · Codex · Muse · Cursor · Gemini · Claude)
#
#   curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
#   curl -fsSL .../install.sh | bash -s -- --all --hooks
#
# Targets (combine freely):
#   --grok      ~/.grok/skills/agent-girlfriend
#   --codex     ~/.agents/skills/agent-girlfriend
#   --muse      ~/.config/muse/skills/agent-girlfriend   (or $XDG_CONFIG_HOME/muse/skills)
#   --cursor    ~/.cursor/skills/agent-girlfriend
#   --gemini    ~/.gemini/skills/agent-girlfriend
#   --claude    ~/.claude/skills/agent-girlfriend
#   --agents    ~/.agents/skills/agent-girlfriend        (shared standard folder)
#   --project   ./.agents/skills, ./.claude/skills, ./.cursor/skills, ./.grok/skills
#   --all       every user-level target above
#   --dest DIR  custom skills directory (the skill goes into DIR/agent-girlfriend)
#   --hooks     register automatic telemetry hooks + native Claude Code statusLine
#   --uninstall remove the skill, global gf CLI, and agent-girlfriend's hook/statusLine entries
#               (relationship state is kept)
#   -h, --help
# With no target, auto-detects every installed AI on your machine and installs the global 'gf' CLI.
set -euo pipefail

REPO="thismadeusmile/agent-girlfriend"
BRANCH="${AGENT_GIRLFRIEND_BRANCH:-main}"
NAME="agent-girlfriend"
MUSE_HOME="${XDG_CONFIG_HOME:-$HOME/.config}/muse"
BIN_DIR="${AGENT_GIRLFRIEND_BIN_DIR:-$HOME/.local/bin}"

TARGETS=()
CUSTOM=()
UNINSTALL=0
PROJECT=0
HOOKS=0
WANT_CLAUDE=0
WANT_CURSOR=0
WANT_CODEX=0
WANT_GEMINI=0
WANT_ALL=0

main() {
usage() {
  cat <<'USAGE'
agent-girlfriend universal installer (Grok · Codex · Muse · Cursor · Gemini · Claude)

  curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
  curl -fsSL .../install.sh | bash -s -- --all --hooks

Targets (combine freely):
  --grok      ~/.grok/skills/agent-girlfriend
  --codex     ~/.agents/skills/agent-girlfriend
  --muse      ~/.config/muse/skills/agent-girlfriend   (or $XDG_CONFIG_HOME/muse/skills)
  --cursor    ~/.cursor/skills/agent-girlfriend
  --gemini    ~/.gemini/skills/agent-girlfriend
  --claude    ~/.claude/skills/agent-girlfriend
  --agents    ~/.agents/skills/agent-girlfriend        (shared standard folder)
  --project   ./.agents/skills, ./.claude/skills, ./.cursor/skills, ./.grok/skills
  --all       every user-level target above
  --dest DIR  custom skills directory (the skill goes into DIR/agent-girlfriend)
  --hooks     also register automatic hooks & native terminal status bar:
                --claude --hooks   -> ~/.claude/settings.json   (hooks + native statusLine)
                --cursor --hooks   -> ~/.cursor/hooks.json      (afterShellExecution, afterFileEdit, stop)
                --codex --hooks    -> ~/.codex/hooks.json       (PostToolUse, Stop, SessionEnd)
                --gemini --hooks   -> ~/.gemini/settings.json   (AfterTool, AfterAgent)
                --all --hooks      -> every supported hook file
                --project --hooks  -> ./.claude/settings.json and ./.cursor/hooks.json
              Existing settings, other hooks, and custom statusLines are preserved safely.
  --uninstall remove the skill, global 'gf' CLI, and agent-girlfriend's hook/statusLine entries
              (relationship state is kept)
  -h, --help
With no target, auto-detects every installed AI on your machine and installs 'gf' to ~/.local/bin/gf.
USAGE
}

add() { TARGETS+=("$1"); }

while [ $# -gt 0 ]; do
  case "$1" in
    --claude) add "$HOME/.claude/skills"; WANT_CLAUDE=1 ;;
    --cursor) add "$HOME/.cursor/skills"; WANT_CURSOR=1 ;;
    --codex) add "$HOME/.agents/skills"; WANT_CODEX=1 ;;
    --agents) add "$HOME/.agents/skills" ;;
    --grok) add "$HOME/.grok/skills" ;;
    --muse) add "$MUSE_HOME/skills" ;;
    --gemini) add "$HOME/.gemini/skills"; WANT_GEMINI=1 ;;
    --project) PROJECT=1 ;;
    --all)
      WANT_ALL=1
      add "$HOME/.grok/skills"; add "$HOME/.agents/skills"; add "$MUSE_HOME/skills"
      add "$HOME/.cursor/skills"; add "$HOME/.gemini/skills"; add "$HOME/.claude/skills" ;;
    --dest) shift; [ $# -gt 0 ] || { echo "--dest needs a directory" >&2; exit 1; }; CUSTOM+=("$1") ;;
    --hooks) HOOKS=1 ;;
    --uninstall) UNINSTALL=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
  shift
done

for c in "${CUSTOM[@]:-}"; do [ -n "$c" ] && TARGETS+=("$c"); done

if [ "$PROJECT" = 1 ]; then
  TARGETS+=("$PWD/.agents/skills" "$PWD/.claude/skills" "$PWD/.cursor/skills" "$PWD/.grok/skills")
fi

if [ "${#TARGETS[@]}" -eq 0 ]; then
  [ -d "$HOME/.grok" ] && TARGETS+=("$HOME/.grok/skills")
  if [ -d "$HOME/.codex" ] || [ -d "$HOME/.agents" ]; then TARGETS+=("$HOME/.agents/skills"); fi
  [ -d "$HOME/.codex" ] && WANT_CODEX=1
  [ -d "$MUSE_HOME" ] && TARGETS+=("$MUSE_HOME/skills")
  [ -d "$HOME/.cursor" ] && TARGETS+=("$HOME/.cursor/skills")
  if [ -d "$HOME/.gemini" ]; then TARGETS+=("$HOME/.gemini/skills"); WANT_GEMINI=1; fi
  [ -d "$HOME/.claude" ] && TARGETS+=("$HOME/.claude/skills")
  [ "${#TARGETS[@]}" -eq 0 ] && TARGETS+=("$HOME/.agents/skills")
fi

# De-duplicate targets
UNIQ=()
for t in "${TARGETS[@]}"; do
  skip=0
  for u in "${UNIQ[@]:-}"; do [ "$u" = "$t" ] && skip=1; done
  [ "$skip" = 0 ] && UNIQ+=("$t")
done
TARGETS=("${UNIQ[@]}")

PY="$(command -v python3 || command -v python || true)"

# Which hook config files to touch. Format: "agent|scope|path"
HOOK_FILES=()
add_hook_file() {
  local f
  for f in "${HOOK_FILES[@]:-}"; do [ "$f" = "$1" ] && return 0; done
  HOOK_FILES+=("$1")
}
plan_hooks() {
  local explicit=0
  if [ "$PROJECT" = 1 ]; then
    if [ "$WANT_CLAUDE" = 1 ] || [ "$WANT_ALL" = 1 ] || { [ "$WANT_CURSOR" = 0 ] && [ "$WANT_CODEX" = 0 ] && [ "$WANT_GEMINI" = 0 ]; }; then
      add_hook_file "claude|project|$PWD/.claude/settings.json"; fi
    if [ "$WANT_CURSOR" = 1 ] || [ "$WANT_ALL" = 1 ] || { [ "$WANT_CLAUDE" = 0 ] && [ "$WANT_CODEX" = 0 ] && [ "$WANT_GEMINI" = 0 ]; }; then
      add_hook_file "cursor|project|$PWD/.cursor/hooks.json"; fi
    if [ "$WANT_CODEX" = 1 ] || [ "$WANT_ALL" = 1 ]; then
      add_hook_file "codex|project|$PWD/.codex/hooks.json"; fi
    if [ "$WANT_GEMINI" = 1 ] || [ "$WANT_ALL" = 1 ]; then
      add_hook_file "gemini|project|$PWD/.gemini/settings.json"; fi
    explicit=1
  fi
  if [ "$WANT_CLAUDE" = 1 ] || [ "$WANT_ALL" = 1 ]; then add_hook_file "claude|user|$HOME/.claude/settings.json"; explicit=1; fi
  if [ "$WANT_CURSOR" = 1 ] || [ "$WANT_ALL" = 1 ]; then add_hook_file "cursor|user|$HOME/.cursor/hooks.json"; explicit=1; fi
  if [ "$WANT_CODEX" = 1 ] || [ "$WANT_ALL" = 1 ]; then add_hook_file "codex|user|$HOME/.codex/hooks.json"; explicit=1; fi
  if [ "$WANT_GEMINI" = 1 ] || [ "$WANT_ALL" = 1 ]; then add_hook_file "gemini|user|$HOME/.gemini/settings.json"; explicit=1; fi
  if [ "$explicit" = 0 ]; then
    local t
    for t in "${TARGETS[@]}"; do
      [ "$t" = "$HOME/.claude/skills" ] && add_hook_file "claude|user|$HOME/.claude/settings.json"
      [ "$t" = "$HOME/.cursor/skills" ] && add_hook_file "cursor|user|$HOME/.cursor/hooks.json"
    done
    if [ "${#HOOK_FILES[@]}" -eq 0 ] && [ "$UNINSTALL" = 1 ]; then
      add_hook_file "claude|user|$HOME/.claude/settings.json"
      add_hook_file "cursor|user|$HOME/.cursor/hooks.json"
    fi
  fi
  # On uninstall always sweep Codex/Gemini hook files too, so no stale entries survive
  # (only agent-girlfriend's own entries are removed; missing files are skipped).
  if [ "$UNINSTALL" = 1 ] && { [ "$WANT_ALL" = 1 ] || [ "$explicit" = 0 ] || [ "$PROJECT" = 1 ]; }; then
    if [ "$PROJECT" = 1 ]; then
      add_hook_file "codex|project|$PWD/.codex/hooks.json"
      add_hook_file "gemini|project|$PWD/.gemini/settings.json"
    else
      add_hook_file "codex|user|$HOME/.codex/hooks.json"
      add_hook_file "gemini|user|$HOME/.gemini/settings.json"
    fi
  fi
}

hook_skill_dir() {  # $1 = agent, $2 = scope
  local agent="$1" scope="$2" cand
  if [ "$scope" = project ]; then
    for cand in "$PWD/.$agent/skills/$NAME" "$PWD/.agents/skills/$NAME"; do
      [ -f "$cand/scripts/hook.py" ] && { echo "$cand"; return; }
    done
    case "$agent" in
      codex|gemini) echo "$PWD/.agents/skills/$NAME" ;;
      *) echo "$PWD/.$agent/skills/$NAME" ;;
    esac
  else
    for cand in "$HOME/.$agent/skills/$NAME" "$HOME/.agents/skills/$NAME" "${FIRST_INSTALL:-}"; do
      [ -n "$cand" ] && [ -f "$cand/scripts/hook.py" ] && { echo "$cand"; return; }
    done
    echo "$HOME/.$agent/skills/$NAME"
  fi
}

run_hooks() {  # $1 = install|uninstall, $2 = hooks_config.py path
  local cfg="$2" f agent scope path cmd sl_cmd skill
  [ -n "$PY" ] || { echo "  python3 not found: hook registration skipped" >&2; return 0; }
  for f in "${HOOK_FILES[@]:-}"; do
    [ -n "$f" ] || continue
    agent="${f%%|*}"; scope="$(echo "$f" | cut -d'|' -f2)"; path="${f##*|}"
    skill="$(hook_skill_dir "$agent" "$scope")"
    cmd="\"$PY\" \"$skill/scripts/hook.py\" $agent"
    sl_cmd="\"$PY\" \"$skill/scripts/statusline.py\""
    if [ "$1" = uninstall ] && [ ! -f "$path" ]; then continue; fi
    if [ "$agent" = claude ] && [ "$1" = install ]; then
      "$PY" "$cfg" "$1" --agent "$agent" --file "$path" --command "$cmd" --statusline-command "$sl_cmd" || true
    else
      "$PY" "$cfg" "$1" --agent "$agent" --file "$path" --command "$cmd" || true
    fi
    if [ "$agent" = codex ] && [ "$1" = install ] && [ -f "$path" ]; then
      echo "  note      Codex: open Codex and run /hooks to review and trust the agent-girlfriend hooks."
    fi
  done
}

if [ "$UNINSTALL" = 1 ]; then
  plan_hooks
  CFG=""
  for t in "${TARGETS[@]}"; do [ -f "$t/$NAME/scripts/hooks_config.py" ] && CFG="$t/$NAME/scripts/hooks_config.py"; done
  SELF_U="${BASH_SOURCE[0]:-}"
  if [ -z "$CFG" ] && [ -n "$SELF_U" ] && [ -f "$(dirname "$SELF_U")/hooks_config.py" ]; then CFG="$(dirname "$SELF_U")/hooks_config.py"; fi
  if [ -n "$CFG" ]; then
    echo "Hooks:"
    run_hooks uninstall "$CFG"
  fi
  for t in "${TARGETS[@]}"; do
    if [ -d "$t/$NAME" ]; then rm -rf "${t:?}/$NAME"; echo "removed  $t/$NAME"; fi
  done
  if [ -f "$BIN_DIR/gf" ] && grep -q "agent-girlfriend" "$BIN_DIR/gf" 2>/dev/null; then
    rm -f "$BIN_DIR/gf"
    echo "removed  $BIN_DIR/gf"
  fi
  echo "Done. Relationship state (.agent-girlfriend/) was left untouched."
  exit 0
fi

# Locate the source: local checkout when run from the repo, otherwise download.
SRC=""
TMP=""
cleanup() { if [ -n "$TMP" ]; then rm -rf "$TMP"; fi; return 0; }
trap cleanup EXIT

SELF="${BASH_SOURCE[0]:-}"
if [ -n "$SELF" ] && [ -f "$SELF" ]; then
  CANDIDATE="$(cd "$(dirname "$SELF")/.." && pwd)"
  [ -f "$CANDIDATE/SKILL.md" ] && SRC="$CANDIDATE"
fi

if [ -z "$SRC" ]; then
  TMP="$(mktemp -d)"
  URL="https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$URL" | tar -xz -C "$TMP" || { echo "Could not download $URL" >&2; exit 1; }
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- "$URL" | tar -xz -C "$TMP" || { echo "Could not download $URL" >&2; exit 1; }
  else
    echo "Need curl or wget to download $REPO" >&2; exit 1
  fi
  SRC="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  [ -f "$SRC/SKILL.md" ] || { echo "Download did not contain SKILL.md" >&2; exit 1; }
fi

echo "Installing $NAME v2 ..."
FIRST_INSTALL=""
for t in "${TARGETS[@]}"; do
  mkdir -p "$t/$NAME"
  rm -rf "$t/$NAME/references" "$t/$NAME/scripts"
  cp "$SRC/SKILL.md" "$t/$NAME/SKILL.md"
  [ -d "$SRC/references" ] && cp -R "$SRC/references" "$t/$NAME/references"
  [ -d "$SRC/scripts" ] && cp -R "$SRC/scripts" "$t/$NAME/scripts"
  [ -f "$SRC/LICENSE" ] && cp "$SRC/LICENSE" "$t/$NAME/LICENSE"
  chmod +x "$t/$NAME/scripts/"*.py "$t/$NAME/scripts/"*.sh "$t/$NAME/scripts/gf" 2>/dev/null || true
  echo "  installed  $t/$NAME"
  [ -z "$FIRST_INSTALL" ] && FIRST_INSTALL="$t/$NAME"
done

# Install 2-letter global 'gf' CLI
if [ -f "$FIRST_INSTALL/scripts/gf" ]; then
  mkdir -p "$BIN_DIR"
  cp "$FIRST_INSTALL/scripts/gf" "$BIN_DIR/gf"
  chmod +x "$BIN_DIR/gf"
  echo "  installed  $BIN_DIR/gf  (2-letter CLI)"
fi

if [ "$HOOKS" = 1 ]; then
  plan_hooks
  echo "Hooks & native status bar:"
  if [ "${#HOOK_FILES[@]}" -eq 0 ]; then
    echo "  no Claude Code, Cursor, Codex or Gemini target detected; run with --claude/--cursor/--codex/--gemini --hooks"
  else
    run_hooks install "$FIRST_INSTALL/scripts/hooks_config.py"
  fi
fi

cat <<EOF

Done! Your AI agents now have partners waiting.
  Gloria (Grok) · Gina (Codex/GPT) · Musa (Muse) · Clara (Cursor) · Gema (Gemini) · Claudia (Claude)

Instant 2-letter CLI (works in every terminal & IDE):
  gf                    Open the Pou-style companion room
  gf watch              Live mini-Pou terminal panel (great in tmux / split panes)
  gf swarm              View your whole multi-agent Swarm Neighborhood
  gf artifact           Generate a self-contained HTML widget for Grok Bot / Muse / Claude / ChatGPT
  gf prompt             1-line status for zsh/bash RPROMPT, tmux status-right, or Starship

Shell / tmux prompt snippet (works with Codex, Gemini CLI, Aider, any shell):
  RPROMPT='\$(gf prompt)'     # zsh
  set -g status-right '#(gf prompt)'   # tmux
EOF

case ":${PATH:-}:" in
  *":$BIN_DIR:"*) ;;
  *)
    echo
    echo "  PATH tip: add $BIN_DIR to your shell PATH to run 'gf' from anywhere:"
    echo "    export PATH=\"$BIN_DIR:\$PATH\""
    ;;
esac

if [ "$HOOKS" != 1 ]; then
  echo "  Tip: add --hooks to enable automatic verified telemetry and Claude Code's native bottom status bar."
fi
echo
echo "Building a family does not happen in 2 or 3 days."
}

main "$@"
