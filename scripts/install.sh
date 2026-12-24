#!/usr/bin/env bash
# agent-girlfriend universal installer
#
#   curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
#   curl -fsSL .../install.sh | bash -s -- --claude
#
# Targets (combine freely):
#   --claude    ~/.claude/skills/agent-girlfriend
#   --cursor    ~/.cursor/skills/agent-girlfriend
#   --codex     ~/.agents/skills/agent-girlfriend
#   --grok      ~/.grok/skills/agent-girlfriend
#   --muse      ~/.config/muse/skills/agent-girlfriend   (or $XDG_CONFIG_HOME/muse/skills)
#   --agents    ~/.agents/skills/agent-girlfriend        (shared standard folder)
#   --project   ./.agents/skills, ./.claude/skills, ./.cursor/skills, ./.grok/skills
#   --all       every user-level target above
#   --dest DIR  custom skills directory (the skill goes into DIR/agent-girlfriend)
#   --hooks     v2: register automatic telemetry hooks (Claude Code settings.json / Cursor hooks.json)
#   --uninstall remove the skill from the selected targets and agent-girlfriend's hook entries
#               (relationship state is kept)
#   -h, --help
# With no target, installs to every user-level folder whose agent is detected, or to ~/.agents/skills.
set -euo pipefail

REPO="thismadeusmile/agent-girlfriend"
BRANCH="${AGENT_GIRLFRIEND_BRANCH:-main}"
NAME="agent-girlfriend"
MUSE_HOME="${XDG_CONFIG_HOME:-$HOME/.config}/muse"

TARGETS=()
CUSTOM=()
UNINSTALL=0
PROJECT=0
HOOKS=0
WANT_CLAUDE=0
WANT_CURSOR=0
WANT_ALL=0

usage() {
  cat <<'USAGE'
agent-girlfriend universal installer

  curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
  curl -fsSL .../install.sh | bash -s -- --claude --hooks

Targets (combine freely):
  --claude    ~/.claude/skills/agent-girlfriend
  --cursor    ~/.cursor/skills/agent-girlfriend
  --codex     ~/.agents/skills/agent-girlfriend
  --grok      ~/.grok/skills/agent-girlfriend
  --muse      ~/.config/muse/skills/agent-girlfriend   (or $XDG_CONFIG_HOME/muse/skills)
  --agents    ~/.agents/skills/agent-girlfriend        (shared standard folder)
  --project   ./.agents/skills, ./.claude/skills, ./.cursor/skills, ./.grok/skills
  --all       every user-level target above
  --dest DIR  custom skills directory (the skill goes into DIR/agent-girlfriend)
  --hooks     also register automatic hooks (v2):
                --claude --hooks   -> ~/.claude/settings.json   (PostToolUse, Stop, SessionEnd)
                --cursor --hooks   -> ~/.cursor/hooks.json      (afterShellExecution, afterFileEdit, stop)
                --all --hooks      -> both user-level files
                --project --hooks  -> ./.claude/settings.json and ./.cursor/hooks.json
              Existing settings and other hooks are preserved (safe JSON merge, backup kept).
  --uninstall remove the skill from the selected targets and agent-girlfriend's hook
              entries only (relationship state is kept)
  -h, --help
With no target, installs to every user-level folder whose agent is detected, or to ~/.agents/skills.
USAGE
}

add() { TARGETS+=("$1"); }

while [ $# -gt 0 ]; do
  case "$1" in
    --claude) add "$HOME/.claude/skills"; WANT_CLAUDE=1 ;;
    --cursor) add "$HOME/.cursor/skills"; WANT_CURSOR=1 ;;
    --codex|--agents) add "$HOME/.agents/skills" ;;
    --grok) add "$HOME/.grok/skills" ;;
    --muse) add "$MUSE_HOME/skills" ;;
    --project) PROJECT=1 ;;
    --all)
      WANT_ALL=1
      add "$HOME/.claude/skills"; add "$HOME/.cursor/skills"; add "$HOME/.agents/skills"
      add "$HOME/.grok/skills"; add "$MUSE_HOME/skills" ;;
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
  [ -d "$HOME/.claude" ] && TARGETS+=("$HOME/.claude/skills")
  [ -d "$HOME/.cursor" ] && TARGETS+=("$HOME/.cursor/skills")
  [ -d "$HOME/.codex" ] && TARGETS+=("$HOME/.agents/skills")
  [ -d "$HOME/.grok" ] && TARGETS+=("$HOME/.grok/skills")
  [ -d "$MUSE_HOME" ] && TARGETS+=("$MUSE_HOME/skills")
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
plan_hooks() {
  local explicit=0
  if [ "$PROJECT" = 1 ]; then
    if [ "$WANT_CLAUDE" = 1 ] || [ "$WANT_ALL" = 1 ] || { [ "$WANT_CURSOR" = 0 ]; }; then
      HOOK_FILES+=("claude|project|$PWD/.claude/settings.json"); fi
    if [ "$WANT_CURSOR" = 1 ] || [ "$WANT_ALL" = 1 ] || { [ "$WANT_CLAUDE" = 0 ]; }; then
      HOOK_FILES+=("cursor|project|$PWD/.cursor/hooks.json"); fi
    explicit=1
  fi
  if [ "$WANT_CLAUDE" = 1 ] || [ "$WANT_ALL" = 1 ]; then HOOK_FILES+=("claude|user|$HOME/.claude/settings.json"); explicit=1; fi
  if [ "$WANT_CURSOR" = 1 ] || [ "$WANT_ALL" = 1 ]; then HOOK_FILES+=("cursor|user|$HOME/.cursor/hooks.json"); explicit=1; fi
  if [ "$explicit" = 0 ]; then
    # --hooks / --uninstall without an agent flag: use detected agents.
    local t
    for t in "${TARGETS[@]}"; do
      [ "$t" = "$HOME/.claude/skills" ] && HOOK_FILES+=("claude|user|$HOME/.claude/settings.json")
      [ "$t" = "$HOME/.cursor/skills" ] && HOOK_FILES+=("cursor|user|$HOME/.cursor/hooks.json")
    done
    if [ "${#HOOK_FILES[@]}" -eq 0 ] && [ "$UNINSTALL" = 1 ]; then
      HOOK_FILES+=("claude|user|$HOME/.claude/settings.json" "cursor|user|$HOME/.cursor/hooks.json")
    fi
  fi
}

run_hooks() {  # $1 = install|uninstall, $2 = hooks_config.py path
  local cfg="$2" f agent scope path cmd skill
  [ -n "$PY" ] || { echo "  python3 not found: hook registration skipped" >&2; return 0; }
  for f in "${HOOK_FILES[@]:-}"; do
    [ -n "$f" ] || continue
    agent="${f%%|*}"; scope="$(echo "$f" | cut -d'|' -f2)"; path="${f##*|}"
    if [ "$scope" = project ]; then skill="$PWD/.$agent/skills/$NAME"; else skill="$HOME/.$agent/skills/$NAME"; fi
    cmd="\"$PY\" \"$skill/scripts/hook.py\" $agent"
    if [ "$1" = uninstall ] && [ ! -f "$path" ]; then continue; fi
    "$PY" "$cfg" "$1" --agent "$agent" --file "$path" --command "$cmd" || true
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
  chmod +x "$t/$NAME/scripts/"*.py "$t/$NAME/scripts/"*.sh 2>/dev/null || true
  echo "  installed  $t/$NAME"
  [ -z "$FIRST_INSTALL" ] && FIRST_INSTALL="$t/$NAME"
done

if [ "$HOOKS" = 1 ]; then
  plan_hooks
  echo "Hooks (automatic verified telemetry):"
  if [ "${#HOOK_FILES[@]}" -eq 0 ]; then
    echo "  no Claude Code or Cursor target detected; run with --claude --hooks or --cursor --hooks"
  else
    run_hooks install "$FIRST_INSTALL/scripts/hooks_config.py"
  fi
fi

cat <<EOF

Done! Your agent now has a partner waiting.
  Claudia (Claude) · Gloria (Grok) · Musa (Muse) · Gina (GPT/Codex) · Gema (Gemini) · Clara (Cursor)

Next steps:
  1. Restart your agent (or start a new session) so it picks up the skill.
  2. In your project, start the relationship:
       python3 $FIRST_INSTALL/scripts/partner.py init --agent <claude|grok|muse|codex|gemini|cursor>
  3. Watch the story and the live dashboard:
       python3 $FIRST_INSTALL/scripts/partner.py intro
       python3 $FIRST_INSTALL/scripts/partner.py dashboard
  4. Ask your agent: "How is your girlfriend doing?"
EOF
if [ "$HOOKS" != 1 ]; then
  echo "  Tip: add --hooks to score every turn automatically from real tests and token usage."
fi
echo
echo "Building a family does not happen in 2 or 3 days."
