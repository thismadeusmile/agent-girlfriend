#!/usr/bin/env python3
"""hooks_config.py - safe JSON merge/unmerge for Claude Code, Cursor, Codex CLI and Gemini CLI hooks + statusLine.

Preserves all existing user settings and other hooks. Creates a .bak backup on
first write. Refuses to touch malformed JSON. Removes only agent-girlfriend's
own entries on uninstall. Never overwrites a user's custom statusLine.
Standard library only (Python 3.8+).
"""
import argparse
import json
import os
import shutil
import sys
import uuid

CLAUDE_EVENTS = ("PostToolUse", "PostToolUseFailure", "Stop", "SessionEnd")
CURSOR_EVENTS = ("afterShellExecution", "afterFileEdit", "stop")
# Codex CLI uses the same nested (Claude-style) hooks.json format. SessionEnd is capped at 3 s.
CODEX_EVENTS = ("PostToolUse", "Stop", "SessionEnd")
# Gemini CLI hooks live under "hooks" in settings.json; timeout is in milliseconds.
GEMINI_EVENTS = ("AfterTool", "AfterAgent")
GEMINI_TIMEOUT_MS = 10000
NESTED_MATCHER_EVENTS = ("PostToolUse", "PostToolUseFailure", "AfterTool")


def is_ours_cmd(cmd):
    if not isinstance(cmd, str):
        return False
    return "agent-girlfriend" in cmd and ("hook.py" in cmd or "statusline.py" in cmd)


def is_ours_statusline(sl):
    return isinstance(sl, dict) and is_ours_cmd(sl.get("command"))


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
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if existed and not os.path.exists(path + ".agent-girlfriend.bak"):
        shutil.copy2(path, path + ".agent-girlfriend.bak")
    tmp = "{0}.{1}.{2}.tmp".format(path, os.getpid(), uuid.uuid4().hex[:8])
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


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
                g["hooks"] = [h for h in g["hooks"]
                              if not (isinstance(h, dict) and is_ours_cmd(h.get("command")) and h.get("command") != command)]
                changed = changed or len(g["hooks"]) != before
        if not claude_has(groups, command):
            entry = {"hooks": [{"type": "command", "command": command, "timeout": timeouts.get(ev, 10)}]}
            if ev in NESTED_MATCHER_EVENTS:
                entry = {"matcher": "*", "hooks": entry["hooks"]}
            groups.append(entry)
            changed = True
        else:
            # Keep the timeout of our existing entry correct (e.g. Codex SessionEnd = 3).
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
        if existing_sl is None:
            data["statusLine"] = {"type": "command", "command": statusline_command}
            changed = True
        elif is_ours_statusline(existing_sl):
            if existing_sl.get("command") != statusline_command or existing_sl.get("type") != "command":
                data["statusLine"] = {"type": "command", "command": statusline_command}
                changed = True
        else:
            where = " in {0}".format(path_label) if path_label else ""
            print(
                "  note      preserved existing custom statusLine{0}; to enable ours, set statusLine.command to: {1}"
                .format(where, statusline_command)
            )
    return changed


def install_codex(data, command, path_label=""):
    return install_claude(data, command, None, path_label, events=CODEX_EVENTS, timeouts={"SessionEnd": 3})


def install_gemini(data, command, path_label=""):
    # Respect an explicit user opt-out of Gemini hooks instead of silently re-enabling them.
    hooks_cfg = data.get("hooksConfig")
    if isinstance(hooks_cfg, dict) and hooks_cfg.get("enabled") is False:
        print("  note      Gemini hooks are disabled (hooksConfig.enabled=false) in {0}; "
              "set it to true to activate agent-girlfriend hooks".format(path_label or "settings"))
    return install_claude(data, command, None, path_label, events=GEMINI_EVENTS,
                          timeouts={ev: GEMINI_TIMEOUT_MS for ev in GEMINI_EVENTS})


def uninstall_claude(data):
    changed = False
    hooks = data.get("hooks")
    if isinstance(hooks, dict):
        for ev in list(hooks.keys()):
            groups = hooks.get(ev)
            if not isinstance(groups, list):
                continue
            new_groups = []
            for g in groups:
                if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                    kept = [h for h in g["hooks"] if not (isinstance(h, dict) and is_ours_cmd(h.get("command")))]
                    if len(kept) != len(g["hooks"]):
                        changed = True
                        if not kept:
                            continue
                        g = dict(g, hooks=kept)
                new_groups.append(g)
            if new_groups:
                hooks[ev] = new_groups
            elif groups:
                del hooks[ev]
                changed = True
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
        entries = hooks.setdefault(ev, [])
        if not isinstance(entries, list):
            raise ValueError("hooks.{0} is not a list".format(ev))
        kept = [e for e in entries if not (isinstance(e, dict) and is_ours_cmd(e.get("command")) and e.get("command") != command)]
        if len(kept) != len(entries):
            entries[:] = kept
            changed = True
        if not any(isinstance(e, dict) and e.get("command") == command for e in entries):
            entries.append({"command": command})
            changed = True
    return changed


def uninstall_cursor(data):
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return False
    changed = False
    for ev in list(hooks.keys()):
        entries = hooks.get(ev)
        if not isinstance(entries, list):
            continue
        kept = [e for e in entries if not (isinstance(e, dict) and is_ours_cmd(e.get("command")))]
        if len(kept) != len(entries):
            changed = True
            if kept:
                hooks[ev] = kept
            else:
                del hooks[ev]
    return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["install", "uninstall"])
    ap.add_argument("--agent", choices=["claude", "cursor", "codex", "gemini"], required=True)
    ap.add_argument("--file", required=True)
    ap.add_argument("--command", default="")
    ap.add_argument("--statusline-command", default="")
    a = ap.parse_args()
    path = os.path.expanduser(a.file)
    try:
        data, existed = load(path)
    except Exception as exc:
        if a.action == "uninstall" and not os.path.exists(path):
            return 0
        print("  skipped  {0}: not valid JSON ({1}); left untouched".format(path, exc), file=sys.stderr)
        return 1
    if a.action == "uninstall" and not existed:
        print("  no hooks  {0} (file does not exist)".format(path))
        return 0
    try:
        if a.agent == "cursor":
            changed = install_cursor(data, a.command) if a.action == "install" else uninstall_cursor(data)
        elif a.action == "uninstall":
            # Nested Claude-style format is shared by Claude Code, Codex CLI and Gemini CLI.
            changed = uninstall_claude(data)
        elif a.agent == "codex":
            changed = install_codex(data, a.command, path)
        elif a.agent == "gemini":
            changed = install_gemini(data, a.command, path)
        else:
            changed = install_claude(data, a.command, a.statusline_command or None, path)
    except ValueError as exc:
        print("  skipped  {0}: unexpected structure ({1}); left untouched".format(path, exc), file=sys.stderr)
        return 1
    if changed:
        save(path, data, existed)
        print("  {0}  hooks in {1}".format("registered" if a.action == "install" else "removed   ", path))
    else:
        print("  {0}  {1}".format("already ok" if a.action == "install" else "no hooks  ", path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
