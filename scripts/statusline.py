#!/usr/bin/env python3
"""statusline.py - fast, decoupled native terminal status bar for agent-girlfriend v3.

Completely decoupled from partner.py (zero heavy imports; ~25-40 ms cold start in Python 3).
Sanitizes ANSI/OSC/8-bit C1 escape sequences and Unicode bidi overrides from all state fields.
Works with Claude Code's native statusLine, Grok Build, zsh/bash RPROMPT, tmux, Starship.
Standard library only (Python 3.8+).
"""
import argparse
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
from gf_core.security import strip_ansi as _strip_ansi  # noqa: E402

MOOD_ANSI = {
    "thrilled": "95",
    "ecstatic": "95",
    "happy": "92",
    "chill": "96",
    "content": "96",
    "annoyed": "93",
    "distant": "91",
    "heartbroken": "91",
}

def _clean(text, default=""):
    if not isinstance(text, str):
        return default
    val = _strip_ansi(text).strip()
    return val if val else default


def _home_root():
    env = os.environ.get("AGENT_GIRLFRIEND_HOME")
    return os.path.abspath(os.path.expanduser(env)) if env else os.path.join(
        os.path.expanduser("~"), ".agent-girlfriend"
    )


def _slug(name):
    s = re.sub(r"[^a-z0-9_-]+", "-", str(name or "").strip().lower()).strip("-")
    return s[:48] or "agent"


def _read_stdin_json():
    try:
        if sys.stdin.isatty():
            return None
        raw = sys.stdin.read(131072).strip()
        if not raw:
            return None
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _load_json(path):
    try:
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None


def _resolve_state(project_dir=None, agent=None, payload=None):
    eff_agent = agent or os.environ.get("AGENT_GIRLFRIEND_AGENT")
    if eff_agent:
        p = os.path.join(_home_root(), "agents", _slug(eff_agent) + ".json")
        st = _load_json(p)
        if st:
            return st
    candidates = []
    if project_dir:
        candidates.append(project_dir)
    if isinstance(payload, dict):
        ws = payload.get("workspace")
        if isinstance(ws, dict):
            for k in ("current_dir", "project_dir"):
                if ws.get(k):
                    candidates.append(ws[k])
        if payload.get("cwd"):
            candidates.append(payload["cwd"])
    env_dir = os.environ.get("AGENT_GIRLFRIEND_DIR")
    if env_dir:
        candidates.append(env_dir)
    candidates.append(os.getcwd())
    for d in candidates:
        st = _load_json(os.path.join(str(d), ".agent-girlfriend", "state.json"))
        if st:
            return st
    st = _load_json(os.path.join(_home_root(), "state.json"))
    if st:
        return st
    return {"partner": "Claudia", "stage": "First Date", "xp": 0, "mood": "happy", "metrics": []}


def _token_delta(state):
    metrics = state.get("metrics")
    if not isinstance(metrics, list):
        return None
    toks = [
        m.get("uncached_tokens", m.get("tokens_turn"))
        for m in metrics
        if isinstance(m, dict) and m.get("source") == "hook"
        and (m.get("uncached_tokens") or m.get("tokens_turn"))
    ]
    toks = [float(t) for t in toks if isinstance(t, (int, float)) and t > 0]
    if len(toks) < 6:
        return None
    recent = toks[-10:]
    early = toks[: min(10, len(toks) - len(recent))] if len(toks) > len(recent) else toks[: len(toks) // 2]
    if not early:
        return None
    a_r = sum(recent) / len(recent)
    a_e = sum(early) / len(early)
    if a_e <= 0:
        return None
    return ((a_r - a_e) / a_e) * 100.0


def format_statusline(state, plain=False, payload=None):
    partner_name = _clean(state.get("partner"), "Claudia")
    stage = _clean(state.get("stage"), "First Date")
    mood = _clean(state.get("mood"), "happy")
    try:
        xp = int(state.get("xp", 0) or 0)
    except Exception:
        xp = 0
    delta = _token_delta(state)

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
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        ap = argparse.ArgumentParser(add_help=True)
        ap.add_argument("--plain", action="store_true", help="omit ANSI color codes")
        ap.add_argument("--dir", help="project directory holding .agent-girlfriend/")
        ap.add_argument("--agent", help="per-agent swarm state name")
        args, _ = ap.parse_known_args(argv)
        payload = _read_stdin_json()
        try:
            from gf_core.spool import drain_pending_spools
            drain_pending_spools()
        except Exception:
            pass
        state = _resolve_state(args.dir, args.agent, payload)
        sys.stdout.write(format_statusline(state, plain=args.plain, payload=payload) + "\n")
    except Exception:
        sys.stdout.write("\u2665 Claudia \u00b7 First Date (0 XP) \u00b7 happy\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
