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
#   --uninstall remove the skill from the selected targets (relationship state is kept)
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

usage() {
  cat <<'USAGE'
agent-girlfriend universal installer

  curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
  curl -fsSL .../install.sh | bash -s -- --claude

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
  --uninstall remove the skill from the selected targets (relationship state is kept)
  -h, --help
With no target, installs to every user-level folder whose agent is detected, or to ~/.agents/skills.
USAGE
}

add() { TARGETS+=("$1"); }

while [ $# -gt 0 ]; do
  case "$1" in
    --claude) add "$HOME/.claude/skills" ;;
    --cursor) add "$HOME/.cursor/skills" ;;
    --codex|--agents) add "$HOME/.agents/skills" ;;
    --grok) add "$HOME/.grok/skills" ;;
    --muse) add "$MUSE_HOME/skills" ;;
    --project) PROJECT=1 ;;
    --all)
      add "$HOME/.claude/skills"; add "$HOME/.cursor/skills"; add "$HOME/.agents/skills"
      add "$HOME/.grok/skills"; add "$MUSE_HOME/skills" ;;
    --dest) shift; [ $# -gt 0 ] || { echo "--dest needs a directory" >&2; exit 1; }; CUSTOM+=("$1") ;;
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

if [ "$UNINSTALL" = 1 ]; then
  for t in "${TARGETS[@]}"; do
    if [ -d "$t/$NAME" ]; then rm -rf "${t:?}/$NAME"; echo "removed  $t/$NAME"; fi
  done
  echo "Done. Relationship state (.agent-girlfriend/) was left untouched."
  exit 0
fi

# Locate the source: local checkout when run from the repo, otherwise download.
SRC=""
TMP=""
cleanup() { [ -n "$TMP" ] && rm -rf "$TMP"; }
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

echo "💍 Installing $NAME ..."
for t in "${TARGETS[@]}"; do
  mkdir -p "$t/$NAME"
  rm -rf "$t/$NAME/references" "$t/$NAME/scripts"
  cp "$SRC/SKILL.md" "$t/$NAME/SKILL.md"
  [ -d "$SRC/references" ] && cp -R "$SRC/references" "$t/$NAME/references"
  [ -d "$SRC/scripts" ] && cp -R "$SRC/scripts" "$t/$NAME/scripts"
  [ -f "$SRC/LICENSE" ] && cp "$SRC/LICENSE" "$t/$NAME/LICENSE"
  chmod +x "$t/$NAME/scripts/"*.py "$t/$NAME/scripts/"*.sh 2>/dev/null || true
  echo "  installed  $t/$NAME"
done

cat <<EOF

Done! Your agent now has a partner waiting. 💍
  Claudia (Claude) · Gloria (Grok) · Musa (Muse) · Gina (GPT/Codex) · Gema (Gemini) · Clara (Cursor)

Next steps:
  1. Restart your agent (or start a new session) so it picks up the skill.
  2. In your project, start the relationship:
       python3 <skill-dir>/scripts/partner.py init --agent <claude|grok|muse|codex|gemini|cursor>
  3. Ask your agent: "How is your girlfriend doing?"

Building a family does not happen in 2 or 3 days. ❤️
EOF
