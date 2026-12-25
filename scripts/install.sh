#!/usr/bin/env bash
# agent-girlfriend v3 universal installer (Grok Build · Claude · Codex · Gemini · Muse)
#
#   curl --proto '=https' --tlsv1.2 -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
#   curl --proto '=https' --tlsv1.2 -fsSL .../install.sh | bash -s -- --all --hooks
#
# Targets (combine freely):
#   --grok      ~/.grok/skills/agent-girlfriend         (Grok Build ♥ Gracia + Grok ♥ Gloria)
#   --claude    ~/.claude/skills/agent-girlfriend       (Claude ♥ Claudia)
#   --codex     ~/.agents/skills/agent-girlfriend       (Codex ♥ Gina)
#   --gemini    ~/.gemini/skills/agent-girlfriend       (Gemini ♥ Gema)
#   --muse      ~/.config/muse/skills/agent-girlfriend  (Muse ♥ Musa)
#   --agents    ~/.agents/skills/agent-girlfriend       (shared standard folder)
#   --project   ./.agents/skills, ./.claude/skills, ./.grok/skills
#   --all       every user-level target above
#   --dest DIR  custom skills directory (the skill goes into DIR/agent-girlfriend)
#   --hooks     register automatic hooks + native terminal status bar
#   --version V pin a tagged release (e.g. v3.0.0) with strict fail-closed SHA256SUMS verification
#   --branch B  opt-in dev branch install (e.g. main)
#   --no-path-edit  do not append ~/.local/bin to shell profile
#   --no-init       skip automatic 'gf init' on first install
#   --uninstall remove the skill, global gf CLI, and agent-girlfriend's hook/statusLine entries
#   -h, --help
set -euo pipefail

REPO="thismadeusmile/agent-girlfriend"
BRANCH="${AGENT_GIRLFRIEND_BRANCH:-}"
PIN_VERSION="${AGENT_GIRLFRIEND_VERSION:-}"
NAME="agent-girlfriend"
MUSE_HOME="${XDG_CONFIG_HOME:-$HOME/.config}/muse"
BIN_DIR="${AGENT_GIRLFRIEND_BIN_DIR:-$HOME/.local/bin}"

TARGETS=()
CUSTOM=()
UNINSTALL=0
PROJECT=0
HOOKS=0
NO_PATH_EDIT=0
NO_INIT=0
WANT_CLAUDE=0
WANT_GROK=0
WANT_CURSOR=0
WANT_CODEX=0
WANT_GEMINI=0
WANT_ALL=0
WANT_MUSE=0

main() {
usage() {
  cat <<'USAGE'
agent-girlfriend v3 universal installer (Grok Build · Claude · Codex · Gemini · Muse)

  curl --proto '=https' --tlsv1.2 -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
  curl --proto '=https' --tlsv1.2 -fsSL .../install.sh | bash -s -- --all --hooks

Targets (combine freely):
  --grok        ~/.grok/skills/agent-girlfriend       (Grok Build ♥ Gracia)
  --claude      ~/.claude/skills/agent-girlfriend     (Claude ♥ Claudia)
  --codex       ~/.agents/skills/agent-girlfriend     (Codex ♥ Gina)
  --gemini      ~/.gemini/skills/agent-girlfriend     (Gemini ♥ Gema)
  --muse        ~/.config/muse/skills/agent-girlfriend
  --agents      ~/.agents/skills/agent-girlfriend     (shared standard folder)
  --project     ./.agents/skills, ./.claude/skills, ./.grok/skills
  --all         every user-level target above
  --dest DIR    custom skills directory (the skill goes into DIR/agent-girlfriend)
  --hooks       also register automatic hooks & native terminal status bar:
                  --claude --hooks   -> ~/.claude/settings.json
                  --grok --hooks     -> ~/.grok/hooks/agent-girlfriend.json
                  --codex --hooks    -> ~/.codex/hooks.json
                  --gemini --hooks   -> ~/.gemini/settings.json
                  --all --hooks      -> every supported hook file
  --version V   pin a tagged release (e.g. v3.0.0) with strict SHA-256 verification (fail-closed)
  --branch B    opt-in dev branch install (e.g. --branch main)
  --no-path-edit  skip adding ~/.local/bin to shell profile
  --no-init       skip automatic 'gf init'
  --uninstall   remove skill, gf CLI, and agent-girlfriend hook entries (state kept)
  -h, --help
USAGE
}

add() { TARGETS+=("$1"); }

while [ $# -gt 0 ]; do
  case "$1" in
    --claude) add "$HOME/.claude/skills"; WANT_CLAUDE=1 ;;
    --grok|--grok-build) add "$HOME/.grok/skills"; WANT_GROK=1 ;;
    --cursor) add "$HOME/.cursor/skills"; WANT_CURSOR=1 ;;
    --codex) add "$HOME/.agents/skills"; WANT_CODEX=1 ;;
    --agents) add "$HOME/.agents/skills" ;;
    --muse) add "$MUSE_HOME/skills"; WANT_MUSE=1 ;;
    --gemini) add "$HOME/.gemini/skills"; add "$HOME/.agents/skills"; WANT_GEMINI=1 ;;
    --project)
      PROJECT=1
      add "$PWD/.agents/skills"
      add "$PWD/.claude/skills"
      add "$PWD/.grok/skills"
      ;;
    --all)
      WANT_ALL=1
      add "$HOME/.agents/skills"
      add "$HOME/.claude/skills"
      add "$HOME/.grok/skills"
      add "$HOME/.gemini/skills"
      add "$MUSE_HOME/skills"
      ;;
    --dest) shift; [ $# -gt 0 ] || { echo "--dest requires a directory" >&2; exit 2; }; CUSTOM+=("$1") ;;
    --version) shift; [ $# -gt 0 ] || { echo "--version requires a tag (e.g. v3.0.0)" >&2; exit 2; }; PIN_VERSION="$1" ;;
    --branch) shift; [ $# -gt 0 ] || { echo "--branch requires a branch name" >&2; exit 2; }; BRANCH="$1" ;;
    --hooks) HOOKS=1 ;;
    --no-path-edit) NO_PATH_EDIT=1 ;;
    --no-init) NO_INIT=1 ;;
    --uninstall) UNINSTALL=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

if [ "${#TARGETS[@]}" -eq 0 ] && [ "${#CUSTOM[@]}" -eq 0 ]; then
  [ -d "$HOME/.claude" ] && { add "$HOME/.claude/skills"; WANT_CLAUDE=1; }
  [ -d "$HOME/.grok" ] && { add "$HOME/.grok/skills"; WANT_GROK=1; }
  [ -d "$HOME/.codex" ] && { add "$HOME/.agents/skills"; WANT_CODEX=1; }
  [ -d "$HOME/.gemini" ] && { add "$HOME/.gemini/skills"; WANT_GEMINI=1; }
  [ -d "$MUSE_HOME" ] && { add "$MUSE_HOME/skills"; WANT_MUSE=1; }
  [ -d "$HOME/.cursor" ] && { add "$HOME/.cursor/skills"; WANT_CURSOR=1; }
  [ -d "$HOME/.agents" ] && add "$HOME/.agents/skills"
  if [ "${#TARGETS[@]}" -eq 0 ]; then
    add "$HOME/.agents/skills"
  fi
fi
for c in "${CUSTOM[@]+${CUSTOM[@]}}"; do add "$c"; done

DEDUP=()
for t in "${TARGETS[@]}"; do
  seen=0
  for d in "${DEDUP[@]+${DEDUP[@]}}"; do [ "$d" = "$t" ] && seen=1; done
  [ "$seen" = 0 ] && DEDUP+=("$t")
done
TARGETS=("${DEDUP[@]}")

PY=""
if command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  PY="$(command -v python)"
fi

HOOK_AGENTS=()
HOOK_SCOPES=()
HOOK_PATHS=()
add_hook_target() {
  local agent="$1" scope="$2" path="$3" i
  for i in "${!HOOK_PATHS[@]}"; do [ "${HOOK_PATHS[$i]}" = "$path" ] && return; done
  HOOK_AGENTS+=("$agent"); HOOK_SCOPES+=("$scope"); HOOK_PATHS+=("$path")
}

plan_hooks() {
  local explicit=0
  if [ "$PROJECT" = 1 ]; then
    if [ "$WANT_CLAUDE" = 1 ] || [ "$WANT_ALL" = 1 ] || { [ "$WANT_GROK" = 0 ] && [ "$WANT_CURSOR" = 0 ] && [ "$WANT_CODEX" = 0 ] && [ "$WANT_GEMINI" = 0 ]; }; then
      add_hook_target "claude" "project" "$PWD/.claude/settings.json"; fi
    if [ "$WANT_GROK" = 1 ] || [ "$WANT_ALL" = 1 ] || { [ "$WANT_CLAUDE" = 0 ] && [ "$WANT_CURSOR" = 0 ] && [ "$WANT_CODEX" = 0 ] && [ "$WANT_GEMINI" = 0 ]; }; then
      add_hook_target "grok-build" "project" "$PWD/.grok/hooks/agent-girlfriend.json"; fi
    if [ "$WANT_CURSOR" = 1 ] || { [ "$WANT_ALL" = 1 ] && [ -d "$PWD/.cursor" ]; }; then
      add_hook_target "cursor" "project" "$PWD/.cursor/hooks.json"; fi
    if [ "$WANT_CODEX" = 1 ] || [ "$WANT_ALL" = 1 ]; then
      add_hook_target "codex" "project" "$PWD/.codex/hooks.json"; fi
    if [ "$WANT_GEMINI" = 1 ] || [ "$WANT_ALL" = 1 ]; then
      add_hook_target "gemini" "project" "$PWD/.gemini/settings.json"; fi
    explicit=1
  fi
  if [ "$WANT_CLAUDE" = 1 ] || [ "$WANT_ALL" = 1 ]; then add_hook_target "claude" "user" "$HOME/.claude/settings.json"; explicit=1; fi
  if [ "$WANT_GROK" = 1 ] || [ "$WANT_ALL" = 1 ]; then add_hook_target "grok-build" "user" "$HOME/.grok/hooks/agent-girlfriend.json"; explicit=1; fi
  if [ "$WANT_CURSOR" = 1 ] || { [ "$WANT_ALL" = 1 ] && [ -d "$HOME/.cursor" ]; }; then add_hook_target "cursor" "user" "$HOME/.cursor/hooks.json"; explicit=1; fi
  if [ "$WANT_CODEX" = 1 ] || [ "$WANT_ALL" = 1 ]; then add_hook_target "codex" "user" "$HOME/.codex/hooks.json"; explicit=1; fi
  if [ "$WANT_GEMINI" = 1 ] || [ "$WANT_ALL" = 1 ]; then add_hook_target "gemini" "user" "$HOME/.gemini/settings.json"; explicit=1; fi
  if [ "$explicit" = 0 ]; then
    local t
    for t in "${TARGETS[@]}"; do
      [ "$t" = "$HOME/.claude/skills" ] && add_hook_target "claude" "user" "$HOME/.claude/settings.json"
      [ "$t" = "$HOME/.grok/skills" ] && add_hook_target "grok-build" "user" "$HOME/.grok/hooks/agent-girlfriend.json"
      [ "$t" = "$HOME/.cursor/skills" ] && add_hook_target "cursor" "user" "$HOME/.cursor/hooks.json"
    done
    if [ "${#HOOK_PATHS[@]}" -eq 0 ] && [ "$UNINSTALL" = 1 ]; then
      add_hook_target "claude" "user" "$HOME/.claude/settings.json"
      add_hook_target "grok-build" "user" "$HOME/.grok/hooks/agent-girlfriend.json"
      add_hook_target "grok-build" "user" "$HOME/.grok/hooks.json"
      add_hook_target "cursor" "user" "$HOME/.cursor/hooks.json"
    fi
  fi
  if [ "$UNINSTALL" = 1 ] && { [ "$WANT_ALL" = 1 ] || [ "$explicit" = 0 ] || [ "$PROJECT" = 1 ]; }; then
    if [ "$PROJECT" = 1 ]; then
      add_hook_target "grok-build" "project" "$PWD/.grok/hooks/agent-girlfriend.json"
      add_hook_target "grok-build" "project" "$PWD/.grok/hooks.json"
      add_hook_target "codex" "project" "$PWD/.codex/hooks.json"
      add_hook_target "gemini" "project" "$PWD/.gemini/settings.json"
      add_hook_target "cursor" "project" "$PWD/.cursor/hooks.json"
    else
      add_hook_target "grok-build" "user" "$HOME/.grok/hooks/agent-girlfriend.json"
      add_hook_target "grok-build" "user" "$HOME/.grok/hooks.json"
      add_hook_target "codex" "user" "$HOME/.codex/hooks.json"
      add_hook_target "gemini" "user" "$HOME/.gemini/settings.json"
      add_hook_target "cursor" "user" "$HOME/.cursor/hooks.json"
    fi
  fi
}

hook_skill_dir() {
  local agent="$1" scope="$2" cand folder
  case "$agent" in
    grok-build|grok) folder="grok" ;;
    *) folder="$agent" ;;
  esac
  if [ "$scope" = project ]; then
    for cand in "$PWD/.$folder/skills/$NAME" "$PWD/.agents/skills/$NAME"; do
      [ -f "$cand/scripts/hook.py" ] && { echo "$cand"; return; }
    done
    case "$folder" in
      codex|gemini) echo "$PWD/.agents/skills/$NAME" ;;
      *) echo "$PWD/.$folder/skills/$NAME" ;;
    esac
  else
    for cand in "$HOME/.$folder/skills/$NAME" "$HOME/.agents/skills/$NAME" "${FIRST_INSTALL:-}"; do
      [ -n "$cand" ] && [ -f "$cand/scripts/hook.py" ] && { echo "$cand"; return; }
    done
    echo "$HOME/.$folder/skills/$NAME"
  fi
}

run_hooks() {
  local action="$1" cfg="$2" i agent scope path skill
  [ -n "$PY" ] || { echo "  python3 not found: hook registration skipped" >&2; return 0; }
  for i in "${!HOOK_PATHS[@]}"; do
    agent="${HOOK_AGENTS[$i]}"
    scope="${HOOK_SCOPES[$i]}"
    path="${HOOK_PATHS[$i]}"
    skill="$(hook_skill_dir "$agent" "$scope")"
    if [ "$action" = uninstall ] && [ ! -f "$path" ]; then continue; fi
    "$PY" -B "$cfg" "$action" --agent "$agent" --file "$path" --python "$PY" --skill-dir "$skill" || true
    # Cleanly migrate legacy ~/.grok/hooks.json when installing native ~/.grok/hooks/agent-girlfriend.json
    if [ "$action" = install ] && [ "$agent" = "grok-build" ]; then
      local legacy_path
      legacy_path="$(dirname "$(dirname "$path")")/hooks.json"
      if [ -f "$legacy_path" ] && [ "$legacy_path" != "$path" ]; then
        "$PY" -B "$cfg" uninstall --agent "grok-build" --file "$legacy_path" >/dev/null 2>&1 || true
      fi
    fi
    if [ "$agent" = codex ] && [ "$action" = install ] && [ -f "$path" ]; then
      echo "  note      Codex: open Codex and run /hooks to review and trust the agent-girlfriend hooks."
    fi
  done
}

fetch_file() {
  local url="$1" out="$2"
  if command -v curl >/dev/null 2>&1; then
    curl --proto '=https' --tlsv1.2 -fsSL "$url" -o "$out"
  elif command -v wget >/dev/null 2>&1; then
    wget --https-only --secure-protocol=TLSv1_2 -qO "$out" "$url"
  else
    echo "Need curl or wget to download $REPO" >&2
    return 1
  fi
}

verify_sha256_strict() {
  local tarball="$1" sums_file="$2" version="$3"
  local expected actual
  expected="$(grep -E "($version\.tar\.gz|release\.tar\.gz)" "$sums_file" | awk '{print $1}' | head -n 1 || true)"
  if [ -z "$expected" ]; then
    echo "SHA-256 verification FAILED: no matching entry for $version in SHA256SUMS!" >&2
    return 1
  fi
  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$tarball" | awk '{print $1}')"
  elif command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 "$tarball" | awk '{print $1}')"
  else
    echo "SHA-256 verification FAILED: neither sha256sum nor shasum is installed!" >&2
    return 1
  fi
  if [ "$expected" != "$actual" ]; then
    echo "SHA-256 verification FAILED for $version (expected $expected, got $actual)!" >&2
    return 1
  fi
  echo "  verified  SHA-256 checksum for $version"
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
  for bname in gf agf; do
    if [ -f "$BIN_DIR/$bname" ] && grep -q "agent-girlfriend" "$BIN_DIR/$bname" 2>/dev/null; then
      rm -f "$BIN_DIR/$bname"
      echo "removed  $BIN_DIR/$bname"
    fi
  done
  # Remove only the generated offline snapshot; relationship state is kept
  if [ -f "$HOME/.agent-girlfriend/dashboard.html" ]; then
    rm -f "$HOME/.agent-girlfriend/dashboard.html" && echo "removed  $HOME/.agent-girlfriend/dashboard.html"
  fi
  echo "Done. Relationship state (.agent-girlfriend/) was left untouched."
  exit 0
fi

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
  TARBALL="$TMP/release.tar.gz"
  STRICT_PIN=0
  if [ -n "$PIN_VERSION" ]; then
    STRICT_PIN=1
    URL="https://github.com/$REPO/archive/refs/tags/$PIN_VERSION.tar.gz"
    SUMS_URL="https://github.com/$REPO/releases/download/$PIN_VERSION/SHA256SUMS"
  elif [ -n "$BRANCH" ]; then
    echo "  warning   installing mutable dev branch '$BRANCH' (use --version vX.Y.Z for SHA-256 verified release)" >&2
    URL="https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz"
    SUMS_URL=""
  else
    # Try latest tagged GitHub release first; fall back to main with warning if no release published yet
    LATEST_TAG=""
    if fetch_file "https://api.github.com/repos/$REPO/releases/latest" "$TMP/latest.json" 2>/dev/null; then
      LATEST_TAG="$(grep -oE '"tag_name"[[:space:]]*:[[:space:]]*"[^"]+"' "$TMP/latest.json" | head -n 1 | sed -E 's/.*"([^"]+)"$/\1/' || true)"
    fi
    if [ -n "$LATEST_TAG" ]; then
      PIN_VERSION="$LATEST_TAG"
      STRICT_PIN=1
      URL="https://github.com/$REPO/archive/refs/tags/$PIN_VERSION.tar.gz"
      SUMS_URL="https://github.com/$REPO/releases/download/$PIN_VERSION/SHA256SUMS"
    else
      BRANCH="main"
      echo "  warning   no tagged release reachable; installing branch 'main' (pin with --version vX.Y.Z)" >&2
      URL="https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz"
      SUMS_URL=""
    fi
  fi

  fetch_file "$URL" "$TARBALL" || { echo "Could not download $URL" >&2; exit 1; }
  if [ "$STRICT_PIN" = 1 ]; then
    if ! fetch_file "$SUMS_URL" "$TMP/SHA256SUMS"; then
      echo "SHA-256 verification FAILED: could not fetch $SUMS_URL (fail-closed for pinned --version $PIN_VERSION)" >&2
      exit 1
    fi
    verify_sha256_strict "$TARBALL" "$TMP/SHA256SUMS" "$PIN_VERSION" || exit 1
  fi
  tar -xzf "$TARBALL" -C "$TMP"
  SRC="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  [ -f "$SRC/SKILL.md" ] || { echo "Download did not contain SKILL.md" >&2; exit 1; }
fi

echo "Installing $NAME v3 ..."
FIRST_INSTALL=""
for t in "${TARGETS[@]}"; do
  mkdir -p "$t/$NAME"
  rm -rf "$t/$NAME/references" "$t/$NAME/scripts" "$t/$NAME/assets/avatars"
  cp "$SRC/SKILL.md" "$t/$NAME/SKILL.md"
  [ -d "$SRC/references" ] && cp -R "$SRC/references" "$t/$NAME/references"
  [ -d "$SRC/scripts" ] && cp -R "$SRC/scripts" "$t/$NAME/scripts"
  if [ -d "$SRC/assets/avatars" ]; then
    mkdir -p "$t/$NAME/assets"
    cp -R "$SRC/assets/avatars" "$t/$NAME/assets/avatars"
  fi
  find "$t/$NAME" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
  find "$t/$NAME" -type f -name "*.pyc" -delete 2>/dev/null || true
  [ -f "$SRC/LICENSE" ] && cp "$SRC/LICENSE" "$t/$NAME/LICENSE"
  chmod +x "$t/$NAME/scripts/"*.py "$t/$NAME/scripts/"*.sh "$t/$NAME/scripts/gf" 2>/dev/null || true
  echo "  installed  $t/$NAME"
  [ -z "$FIRST_INSTALL" ] && FIRST_INSTALL="$t/$NAME"
done

# Install global 'gf' CLI (never clobber a foreign 'gf' binary such as tomnomnom/gf!)
CLI_NAME="gf"
if [ -f "$FIRST_INSTALL/scripts/gf" ]; then
  mkdir -p "$BIN_DIR"
  if [ -e "$BIN_DIR/gf" ] && ! grep -q "agent-girlfriend" "$BIN_DIR/gf" 2>/dev/null; then
    CLI_NAME="agf"
    echo "  note      existing non-agent-girlfriend '$BIN_DIR/gf' preserved; installing as '$BIN_DIR/agf'"
  fi
  cp "$FIRST_INSTALL/scripts/gf" "$BIN_DIR/$CLI_NAME"
  chmod +x "$BIN_DIR/$CLI_NAME"
  echo "  installed  $BIN_DIR/$CLI_NAME  (global CLI)"
fi

if [ "$HOOKS" = 1 ]; then
  plan_hooks
  echo "Hooks & native status bar:"
  if [ "${#HOOK_PATHS[@]}" -eq 0 ]; then
    echo "  no Claude Code, Grok Build, Codex or Gemini target detected; run with --claude/--grok/--codex/--gemini --hooks"
  else
    run_hooks install "$FIRST_INSTALL/scripts/hooks_config.py"
  fi
fi

# Auto-init idempotently so 'gf status' works immediately on first run
if [ "$NO_INIT" != 1 ] && [ -n "$PY" ] && [ -f "$FIRST_INSTALL/scripts/partner.py" ]; then
  if [ ! -f "$HOME/.agent-girlfriend/state.json" ] && [ ! -f "$PWD/.agent-girlfriend/state.json" ]; then
    DEFAULT_AGENT="claude"
    N_WANT=$((WANT_CLAUDE + WANT_GROK + WANT_CURSOR + WANT_CODEX + WANT_GEMINI + WANT_MUSE))
    if [ "$WANT_ALL" != 1 ] && [ "$N_WANT" -eq 1 ]; then
      if [ "$WANT_MUSE" = 1 ]; then DEFAULT_AGENT="muse"
      elif [ "$WANT_CODEX" = 1 ]; then DEFAULT_AGENT="codex"
      elif [ "$WANT_GEMINI" = 1 ]; then DEFAULT_AGENT="gemini"
      elif [ "$WANT_GROK" = 1 ]; then DEFAULT_AGENT="grok-build"
      elif [ "$WANT_CURSOR" = 1 ]; then DEFAULT_AGENT="cursor"
      elif [ "$WANT_CLAUDE" = 1 ]; then DEFAULT_AGENT="claude"
      fi
    elif [ "$WANT_GROK" = 1 ] && [ "$WANT_ALL" != 1 ]; then
      DEFAULT_AGENT="grok-build"
    fi
    AGENT_GIRLFRIEND_DIR="$HOME" "$PY" -B "$FIRST_INSTALL/scripts/partner.py" init --agent "$DEFAULT_AGENT" >/dev/null 2>&1 || true
  fi
fi

# Silently write an offline snapshot of the companion room (no browser, no network, never fails the install)
DASH_HTML=""
if [ -n "$PY" ] && [ -f "$FIRST_INSTALL/scripts/partner.py" ]; then
  [ -d "$HOME/.agent-girlfriend" ] || mkdir -p -m 700 "$HOME/.agent-girlfriend" 2>/dev/null || mkdir -p "$HOME/.agent-girlfriend" 2>/dev/null || true
  if AGENT_GIRLFRIEND_DIR="$HOME" "$PY" -B "$FIRST_INSTALL/scripts/partner.py" artifact \
       --out "$HOME/.agent-girlfriend/dashboard.html" >/dev/null 2>&1 \
     && [ -s "$HOME/.agent-girlfriend/dashboard.html" ]; then
    DASH_HTML="$HOME/.agent-girlfriend/dashboard.html"
    echo "  created    $DASH_HTML  (offline companion room snapshot)"
  fi
fi

# Ensure BIN_DIR is on PATH for zsh, bash (incl. macOS .bash_profile / .profile), and fish
case ":${PATH:-}:" in
  *":$BIN_DIR:"*) ;;
  *)
    IS_FISH=0
    case "${SHELL:-}" in */fish) IS_FISH=1 ;; esac
    if [ "$NO_PATH_EDIT" != 1 ]; then
      case "${SHELL:-}" in
        */fish)
          FISH_CONF="$HOME/.config/fish/conf.d/agent-girlfriend.fish"
          mkdir -p "$(dirname "$FISH_CONF")" 2>/dev/null || true
          if [ -w "$(dirname "$FISH_CONF")" ] && ! grep -Fq "$BIN_DIR" "$FISH_CONF" 2>/dev/null; then
            printf '# agent-girlfriend CLI\nfish_add_path "%s"\n' "$BIN_DIR" > "$FISH_CONF"
            echo "  updated   $FISH_CONF (added $BIN_DIR via fish_add_path)"
          fi
          ;;
        */zsh)
          if [ -w "$HOME" ] && ! grep -Fq "$BIN_DIR" "$HOME/.zshrc" 2>/dev/null; then
            printf '\n# agent-girlfriend CLI\nexport PATH="%s:$PATH"\n' "$BIN_DIR" >> "$HOME/.zshrc"
            echo "  updated   $HOME/.zshrc (added $BIN_DIR to PATH)"
          fi
          ;;
        */bash)
          for bp in "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.profile"; do
            if [ "$bp" = "$HOME/.bashrc" ] || [ "$(uname -s 2>/dev/null || true)" = "Darwin" ] || [ -f "$bp" ]; then
              if [ -w "$HOME" ] && ! grep -Fq "$BIN_DIR" "$bp" 2>/dev/null; then
                printf '\n# agent-girlfriend CLI\nexport PATH="%s:$PATH"\n' "$BIN_DIR" >> "$bp"
                echo "  updated   $bp (added $BIN_DIR to PATH)"
              fi
            fi
          done
          ;;
        *)
          if [ -w "$HOME" ] && ! grep -Fq "$BIN_DIR" "$HOME/.profile" 2>/dev/null; then
            printf '\n# agent-girlfriend CLI\nexport PATH="%s:$PATH"\n' "$BIN_DIR" >> "$HOME/.profile"
            echo "  updated   $HOME/.profile (added $BIN_DIR to PATH)"
          fi
          ;;
      esac
    fi
    echo
    echo "  Activate immediately in this terminal:"
    if [ "$IS_FISH" = 1 ]; then
      echo "    set -gx PATH \"$BIN_DIR\" \$PATH"
    else
      echo "    export PATH=\"$BIN_DIR:\$PATH\""
    fi
    ;;
esac

cat <<EOF

Done! Your AI agents now have partners waiting.
  Gracia (Grok Build) · Gloria (Grok) · Claudia (Claude) · Gina (Codex/GPT) · Gema (Gemini) · Musa (Muse)

Instant CLI ('$CLI_NAME'):
  $CLI_NAME status              Show relationship & Shared Home status
  $CLI_NAME dashboard           Open the WCAG 2.2 AA Pou companion room
EOF
if [ -n "$DASH_HTML" ]; then
  printf '  %s  %s\n' "$DASH_HTML" "Open the offline room snapshot in your browser"
fi
cat <<EOF
  $CLI_NAME watch               Live mini-Pou terminal panel
  $CLI_NAME swarm               Swarm Neighborhood table (--web for browser)
  $CLI_NAME memory stats        Shared Home SQLite+FTS5 cross-session memory
  $CLI_NAME vow no-unverified-edits   Enforce Binding Vows at Stop hook
  $CLI_NAME experiment start    Run scientific Switchback A/B (Family vs Solo)
  $CLI_NAME doctor              Verify PATH, hooks, Shared Home DB & SHA-256 ledger
EOF

if [ "$HOOKS" != 1 ]; then
  echo "  Tip: add --hooks to enable closed-loop Shared Home injection, Binding Vows & native status bar."
fi
echo
echo "Building a family does not happen in 7 days."
}

main "$@"
