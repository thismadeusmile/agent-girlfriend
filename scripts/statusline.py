#!/usr/bin/env python3
"""statusline.py - native terminal status bar for agent-girlfriend.

Conforms to Claude Code's native statusLine command contract and also works in
any shell prompt, tmux status-right, or Starship custom module (--plain).

Reads optional JSON from stdin (model / workspace / cost / context_window),
never crashes, always exits 0, and outputs a single clean line in <30ms.
Standard library only (Python 3.8+).
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import partner  # noqa: E402

MOOD_ANSI = {
    "ecstatic": "95",     # bright pink/magenta
    "happy": "92",        # bright green
    "chill": "96",        # bright cyan
    "annoyed": "93",      # yellow
    "distant": "94",      # blue
    "heartbroken": "91",  # red
}


def _read_stdin_json():
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        raw = sys.stdin.read()
        if not raw or not raw.strip():
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _infer_agent(payload):
    model = payload.get("model")
    if isinstance(model, dict):
        name = model.get("display_name") or model.get("id") or ""
    elif isinstance(model, str):
        name = model
    else:
        name = ""
    low = str(name).lower()
    for key in ("claude", "grok", "codex", "gpt", "gemini", "cursor", "muse"):
        if key in low:
            return key
    return "claude"


def _resolve_state(project_dir=None, agent=None, payload=None):
    payload = payload or {}
    if agent:
        p = partner.agent_state_path(agent)
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as fh:
                    return partner.migrate(json.load(fh))
            except Exception:
                pass
    candidates = []
    if project_dir:
        candidates.append(os.path.join(project_dir, ".agent-girlfriend", "state.json"))
    ws = payload.get("workspace")
    if isinstance(ws, dict):
        for k in ("current_dir", "project_dir"):
            if ws.get(k):
                candidates.append(os.path.join(ws[k], ".agent-girlfriend", "state.json"))
    if payload.get("cwd"):
        candidates.append(os.path.join(payload["cwd"], ".agent-girlfriend", "state.json"))
    env_dir = os.environ.get("AGENT_GIRLFRIEND_DIR")
    if env_dir:
        candidates.append(os.path.join(env_dir, ".agent-girlfriend", "state.json"))
    candidates.append(os.path.join(os.getcwd(), ".agent-girlfriend", "state.json"))
    candidates.append(os.path.join(partner.helpers_root(), "state.json"))

    for path in candidates:
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    return partner.migrate(json.load(fh))
            except Exception:
                continue

    adir = partner.agents_dir()
    if os.path.isdir(adir):
        best = None
        best_mtime = -1
        for fn in os.listdir(adir):
            if fn.endswith(".json"):
                fp = os.path.join(adir, fn)
                try:
                    mt = os.path.getmtime(fp)
                    if mt > best_mtime:
                        with open(fp, "r", encoding="utf-8") as fh:
                            best = partner.migrate(json.load(fh))
                            best_mtime = mt
                except Exception:
                    continue
        if best:
            return best

    inferred = agent or _infer_agent(payload)
    return {
        "agent": inferred,
        "partner": partner.partner_for(inferred),
        "stage": "First Date",
        "xp": 0,
        "mood": "happy",
        "metrics": [],
    }


def format_statusline(state, plain=False, payload=None):
    partner_name = state.get("partner") or "Claudia"
    stage = state.get("stage") or "First Date"
    xp = int(state.get("xp") or 0)
    mood = state.get("mood") or "happy"
    metrics = partner.compute_metrics(state)
    delta = metrics.get("token_delta_vs_baseline_pct")

    parts = [
        "\u2665 {0}".format(partner_name),
        "{0} ({1:,} XP)".format(stage, xp),
        mood,
    ]
    if delta is not None:
        sign = "+" if delta > 0 else ""
        parts.append("{0}{1:.0f}% tokens".format(sign, delta))
    elif isinstance(payload, dict):
        cw = payload.get("context_window")
        if isinstance(cw, dict) and cw.get("used_percentage") is not None:
            try:
                parts.append("{0:.0f}% ctx".format(float(cw["used_percentage"])))
            except Exception:
                pass

    if plain or os.environ.get("NO_COLOR"):
        return " \u00b7 ".join(parts)

    esc = "\x1b["
    rst = esc + "0m"
    code = MOOD_ANSI.get(mood, "92")
    heart = esc + "95m\u2665" + rst
    pname = esc + "1m{0}".format(partner_name) + rst
    stage_str = "{0} {1}2m({2:,} XP){3}".format(stage, esc, xp, rst)
    mood_str = "{0}{1}m{2}{3}".format(esc, code, mood, rst)
    styled = ["{0} {1}".format(heart, pname), stage_str, mood_str]
    if len(parts) > 3:
        tok_color = "92" if (delta is not None and delta <= 0) else "2"
        styled.append("{0}{1}m{2}{3}".format(esc, tok_color, parts[3], rst))
    sep = " " + esc + "2m\u00b7" + rst + " "
    return sep.join(styled)


def main(argv=None):
    try:
        ap = argparse.ArgumentParser(add_help=True)
        ap.add_argument("--plain", action="store_true", help="omit ANSI color codes")
        ap.add_argument("--dir", help="project directory holding .agent-girlfriend/")
        ap.add_argument("--agent", help="per-agent swarm state name")
        args, _ = ap.parse_known_args(argv)
        payload = _read_stdin_json()
        state = _resolve_state(args.dir, args.agent, payload)
        sys.stdout.write(format_statusline(state, plain=args.plain, payload=payload) + "\n")
    except Exception:
        sys.stdout.write("\u2665 Claudia \u00b7 First Date (0 XP) \u00b7 happy\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
