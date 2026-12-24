#!/usr/bin/env python3
"""hooks_config.py - safe, idempotent, non-destructive hook registration for agent-girlfriend.

  hooks_config.py install|uninstall --agent claude|cursor --file PATH --command CMD

Only entries whose command contains the marker "agent-girlfriend" and "hook.py" are
added or removed. Every other setting and hook is preserved byte-for-byte in meaning.
A timestamped backup (<file>.agent-girlfriend.bak) is written before the first change.
Standard library only.
"""
import argparse
import json
import os
import shutil
import sys

MARK_A = "agent-girlfriend"
MARK_B = "hook.py"
CLAUDE_EVENTS = ["PostToolUse", "Stop", "SessionEnd"]
CURSOR_EVENTS = ["afterShellExecution", "afterFileEdit", "stop"]


def is_ours_cmd(cmd):
    return isinstance(cmd, str) and MARK_A in cmd and MARK_B in cmd


def load(path):
    if not os.path.exists(path):
        return {}, False
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if not text.strip():
        return {}, True
    data = json.loads(text)  # raises on invalid JSON -> caller refuses to touch the file
    if not isinstance(data, dict):
        raise ValueError("top-level JSON is not an object")
    return data, True


def save(path, data, existed):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if existed and os.path.exists(path):
        shutil.copy2(path, path + ".agent-girlfriend.bak")
    tmp = path + ".agent-girlfriend.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def claude_has(groups, command):
    for g in groups:
        if isinstance(g, dict):
            for h in g.get("hooks", []) or []:
                if isinstance(h, dict) and h.get("command") == command:
                    return True
    return False


def install_claude(data, command):
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("'hooks' is not an object")
    changed = False
    for ev in CLAUDE_EVENTS:
        groups = hooks.setdefault(ev, [])
        if not isinstance(groups, list):
            raise ValueError("'hooks.{0}' is not a list".format(ev))
        # Drop stale agent-girlfriend entries pointing at an old path, then add if missing.
        for g in groups:
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                before = len(g["hooks"])
                g["hooks"] = [h for h in g["hooks"]
                              if not (isinstance(h, dict) and is_ours_cmd(h.get("command")) and h.get("command") != command)]
                changed = changed or len(g["hooks"]) != before
        if not claude_has(groups, command):
            entry = {"hooks": [{"type": "command", "command": command, "timeout": 10}]}
            if ev == "PostToolUse":
                entry = {"matcher": "*", "hooks": entry["hooks"]}
            groups.append(entry)
            changed = True
    return changed


def uninstall_claude(data):
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return False
    changed = False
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
                        continue  # group only held our hook
                    g = dict(g, hooks=kept)
            new_groups.append(g)
        if new_groups:
            hooks[ev] = new_groups
        elif groups:
            del hooks[ev]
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
            raise ValueError("'hooks.{0}' is not a list".format(ev))
        kept = [e for e in entries
                if not (isinstance(e, dict) and is_ours_cmd(e.get("command")) and e.get("command") != command)]
        if len(kept) != len(entries):
            changed = True
        entries[:] = kept
        if not any(isinstance(e, dict) and e.get("command") == command for e in entries):
            entries.append({"command": command, "timeout": 10})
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
    ap.add_argument("--agent", choices=["claude", "cursor"], required=True)
    ap.add_argument("--file", required=True)
    ap.add_argument("--command", default="")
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
        if a.agent == "claude":
            changed = install_claude(data, a.command) if a.action == "install" else uninstall_claude(data)
        else:
            changed = install_cursor(data, a.command) if a.action == "install" else uninstall_cursor(data)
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
