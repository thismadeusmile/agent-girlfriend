#!/usr/bin/env python3
"""hooks_config.py - safe, atomic, non-destructive JSON merge/unmerge for Claude Code,
Grok Build, Codex CLI, Gemini CLI, and legacy Cursor hooks + statusLine.

Protections:
- Resolves absolute Python path so GUI-launched IDEs with minimal PATH never hit ENOENT
- Uses subprocess.list2cmdline() on Windows (os.name == 'nt' or --platform windows) and shlex.quote() on POSIX
- Atomic write + non-empty verification (prevents 0-byte hook files)
- Preserves all existing user settings, permissions (st_mode), symlinks, and unrelated hooks
- Creates a .bak backup on first write; refuses to touch malformed JSON
Standard library only (Python 3.8+).
"""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from gf_core.security import atomic_write_json  # noqa: E402

CLAUDE_EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop", "SubagentStop", "SessionEnd")
GROK_EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop", "SubagentStop", "SessionEnd")
CODEX_EVENTS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd")
GEMINI_EVENTS = ("BeforeAgent", "AfterTool", "AfterAgent")
CURSOR_EVENTS = ("afterShellExecution", "afterFileEdit", "stop")
GEMINI_TIMEOUT_MS = 10000
NESTED_MATCHER_EVENTS = ("PostToolUse", "PostToolUseFailure", "AfterTool")


def is_ours_cmd(cmd):
    if not isinstance(cmd, str):
        return False
    return "agent-girlfriend" in cmd and ("hook.py" in cmd or "statusline.py" in cmd)


def is_ours_statusline(sl):
    return isinstance(sl, dict) and is_ours_cmd(sl.get("command"))


def _resolve_abs_python(python_bin):
    pb = str(python_bin or "").strip()
    if not pb:
        return sys.executable or "python3"
    if os.path.isabs(pb):
        return pb
    found = shutil.which(pb)
    return os.path.abspath(found) if found else pb


def build_safe_command(python_bin, script_path, extra_args=None, platform_name=None):
    abs_py = _resolve_abs_python(python_bin)
    parts = [abs_py, str(script_path)] + [str(a) for a in (extra_args or [])]
    is_win = (platform_name == "windows") if platform_name else (os.name == "nt")
    if is_win:
        return subprocess.list2cmdline(parts)
    return " ".join(shlex.quote(p) for p in parts)


def load(path):
    if not os.path.exists(path):
        return {}, False
    with open(path, "r", encoding="utf-8") as fh:
        raw = fh.read().strip()
    if not raw:
        return {}, True
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("top-level JSON is not an object")
    return data, True


def save(path, data, existed):
    target = os.path.realpath(path) if os.path.islink(path) else os.path.abspath(path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    bak = target + ".agent-girlfriend.bak"
    if existed and not os.path.exists(bak) and os.path.exists(target):
        shutil.copy2(target, bak)
    atomic_write_json(path, data, mode=0o600, preserve_mode=True)


def claude_has(groups, command):
    for g in groups:
        if isinstance(g, dict):
            for h in g.get("hooks", []):
                if isinstance(h, dict) and h.get("command") == command:
                    return True
    return False


def install_claude(data, command, statusline_command=None, path_label="", events=None, timeouts=None):
    events = events or CLAUDE_EVENTS
    timeouts = timeouts or {}
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("'hooks' is not an object")
    changed = False
    for ev in events:
        groups = hooks.setdefault(ev, [])
        if not isinstance(groups, list):
            raise ValueError("hooks.{0} is not a list".format(ev))
        for g in groups:
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                before = len(g["hooks"])
                g["hooks"] = [
                    h for h in g["hooks"]
                    if not (isinstance(h, dict) and is_ours_cmd(h.get("command")) and h.get("command") != command)
                ]
                changed = changed or len(g["hooks"]) != before
        if not claude_has(groups, command):
            entry = {"hooks": [{"type": "command", "command": command, "timeout": timeouts.get(ev, 10)}]}
            if ev in NESTED_MATCHER_EVENTS:
                entry = {"matcher": "*", "hooks": entry["hooks"]}
            groups.append(entry)
            changed = True
        else:
            want = timeouts.get(ev)
            if want is not None:
                for g in groups:
                    if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                        for h in g["hooks"]:
                            if isinstance(h, dict) and h.get("command") == command and h.get("timeout") != want:
                                h["timeout"] = want
                                changed = True
    if statusline_command:
        existing_sl = data.get("statusLine")
        if existing_sl is None or is_ours_statusline(existing_sl):
            desired = {"type": "command", "command": statusline_command}
            if existing_sl != desired:
                data["statusLine"] = desired
                changed = True
        else:
            print("  note      {0}: preserved existing custom statusLine (not overwritten)".format(
                path_label or "settings.json"
            ))
    return changed


def uninstall_claude(data, events=None):
    events = events or tuple(dict.fromkeys(CLAUDE_EVENTS + GROK_EVENTS + CODEX_EVENTS + GEMINI_EVENTS))
    changed = False
    hooks = data.get("hooks")
    if isinstance(hooks, dict):
        for ev in events:
            groups = hooks.get(ev)
            if not isinstance(groups, list):
                continue
            new_groups = []
            for g in groups:
                if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                    kept = [h for h in g["hooks"] if not (isinstance(h, dict) and is_ours_cmd(h.get("command")))]
                    if len(kept) != len(g["hooks"]):
                        changed = True
                    if kept:
                        ng = dict(g)
                        ng["hooks"] = kept
                        new_groups.append(ng)
                else:
                    new_groups.append(g)
            if new_groups:
                hooks[ev] = new_groups
            elif ev in hooks:
                del hooks[ev]
                changed = True
        if not hooks and "hooks" in data:
            del data["hooks"]
    if is_ours_statusline(data.get("statusLine")):
        del data["statusLine"]
        changed = True
    return changed


def install_cursor(data, command):
    data.setdefault("version", 1)
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("'hooks' is not an object")
    changed = False
    for ev in CURSOR_EVENTS:
        items = hooks.setdefault(ev, [])
        if not isinstance(items, list):
            raise ValueError("hooks.{0} is not a list".format(ev))
        kept = [h for h in items if not (isinstance(h, dict) and is_ours_cmd(h.get("command")) and h.get("command") != command)]
        if len(kept) != len(items):
            hooks[ev] = kept
            items = kept
            changed = True
        if not any(isinstance(h, dict) and h.get("command") == command for h in items):
            items.append({"command": command})
            changed = True
    return changed


def uninstall_cursor(data):
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return False
    changed = False
    for ev in CURSOR_EVENTS:
        items = hooks.get(ev)
        if not isinstance(items, list):
            continue
        kept = [h for h in items if not (isinstance(h, dict) and is_ours_cmd(h.get("command")))]
        if len(kept) != len(items):
            changed = True
        if kept:
            hooks[ev] = kept
        elif ev in hooks:
            del hooks[ev]
    return changed


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hooks_config.py")
    ap.add_argument("action", choices=("install", "uninstall"))
    ap.add_argument("--agent", required=True, choices=("claude", "grok", "grok-build", "cursor", "codex", "gemini"))
    ap.add_argument("--file", required=True)
    ap.add_argument("--command", default="")
    ap.add_argument("--statusline-command", default="")
    ap.add_argument("--python", dest="python_bin", default="")
    ap.add_argument("--skill-dir", default="")
    ap.add_argument("--platform", choices=("posix", "windows"), default=None)
    a = ap.parse_args(argv)

    path = os.path.abspath(os.path.expanduser(a.file))
    agent_label = "grok-build" if a.agent in ("grok", "grok-build") else a.agent
    cmd = a.command
    sl_cmd = a.statusline_command
    if a.python_bin and a.skill_dir:
        hook_script = os.path.join(a.skill_dir, "scripts", "hook.py")
        cmd = build_safe_command(a.python_bin, hook_script, [agent_label], platform_name=a.platform)
        if a.agent in ("claude", "grok", "grok-build") and not sl_cmd:
            sl_script = os.path.join(a.skill_dir, "scripts", "statusline.py")
            sl_cmd = build_safe_command(a.python_bin, sl_script, platform_name=a.platform)

    try:
        data, existed = load(path)
    except Exception as exc:
        sys.stderr.write("  skipped   {0} (invalid JSON: {1})\n".format(path, exc))
        return 1

    try:
        if a.action == "install":
            if not cmd:
                sys.stderr.write("--command (or --python + --skill-dir) is required for install\n")
                return 2
            if a.agent == "claude":
                changed = install_claude(data, cmd, sl_cmd or None, path_label=path, events=CLAUDE_EVENTS)
            elif a.agent in ("grok", "grok-build"):
                # Native Grok Build hook file (~/.grok/hooks/agent-girlfriend.json)
                changed = install_claude(data, cmd, sl_cmd or None, path_label=path, events=GROK_EVENTS)
            elif a.agent == "codex":
                changed = install_claude(data, cmd, None, path_label=path,
                                         events=CODEX_EVENTS, timeouts={"SessionEnd": 3})
            elif a.agent == "gemini":
                changed = install_claude(data, cmd, None, path_label=path, events=GEMINI_EVENTS,
                                         timeouts={ev: GEMINI_TIMEOUT_MS for ev in GEMINI_EVENTS})
            else:
                changed = install_cursor(data, cmd)
            if changed or not existed:
                save(path, data, existed)
                print("  hooks     {0} ({1})".format(path, "updated" if existed else "created"))
            else:
                print("  hooks     {0} (already ok)".format(path))
        else:
            if not existed:
                return 0
            if a.agent == "cursor":
                changed = uninstall_cursor(data)
            else:
                changed = uninstall_claude(data)
            if changed:
                save(path, data, existed)
                print("  unhooked  {0}".format(path))
    except Exception as exc:
        sys.stderr.write("  skipped   {0} ({1})\n".format(path, exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
