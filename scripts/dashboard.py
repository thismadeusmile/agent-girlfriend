#!/usr/bin/env python3
"""dashboard.py - cozy Pou-style visual companion for agent-girlfriend v2.

  dashboard.py [--dir PROJECT] [--port 4242] [--no-open]
  dashboard.py --export dashboard.html [--dir PROJECT]

Serves an adorable "How They Met" intro and a live Pou-style companion room on
127.0.0.1 only. The page polls /api/state every 2 seconds, so it updates as hooks
score turns. --export writes one self-contained HTML snapshot instead.
Standard library only (Python 3.8+).
"""
import argparse
import json
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import partner  # noqa: E402

DEFAULT_PORT = 4242


class _Args(object):
    def __init__(self, d, agent=None):
        self.dir = d
        self.swarm_agent = agent
        self.sub_agent = None


def resolve_dir(d=None):
    """Project dir holding .agent-girlfriend/. Falls back to ~/.agent-girlfriend/state.json."""
    if d:
        return d
    env = os.environ.get("AGENT_GIRLFRIEND_DIR")
    if env:
        return env
    if os.path.exists(os.path.join(os.getcwd(), ".agent-girlfriend", "state.json")):
        return os.getcwd()
    home_state = os.path.join(partner.helpers_root(), "state.json")
    if os.path.exists(home_state):
        return os.path.dirname(partner.helpers_root())
    return os.getcwd()


def _read_rules(path):
    rules = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("- Rule: "):
                    rules.append(line[len("- Rule: "):])
                elif line.startswith("- ") and path.endswith("lessons-archive.md"):
                    rules.append(line[2:])
    return rules


def _user_home():
    return os.path.expanduser("~")


def _load_json_quiet(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _ours(cmd):
    return isinstance(cmd, str) and "agent-girlfriend" in cmd and "hook.py" in cmd


def _events_wired(data, events):
    """Return the subset of events whose hook groups contain an agent-girlfriend hook command."""
    found = []
    hooks = (data or {}).get("hooks")
    if not isinstance(hooks, dict):
        return found
    for ev in events:
        groups = hooks.get(ev)
        if not isinstance(groups, list):
            continue
        hit = False
        for g in groups:
            if isinstance(g, dict):
                # Cursor's flat format: {"command": "..."}; Claude/Codex/Gemini nest {"hooks": [...]}.
                if _ours(g.get("command")):
                    hit = True
                for h in g.get("hooks", []) if isinstance(g.get("hooks"), list) else []:
                    if isinstance(h, dict) and _ours(h.get("command")):
                        hit = True
        if hit:
            found.append(ev)
    return found


def _statusline_wired(data):
    sl = (data or {}).get("statusLine")
    cmd = sl.get("command") if isinstance(sl, dict) else None
    return isinstance(cmd, str) and "agent-girlfriend" in cmd and "statusline.py" in cmd


def _skill_present(paths):
    return any(os.path.isdir(p) and os.path.exists(os.path.join(p, "SKILL.md")) for p in paths)


def _tilde(path, home):
    return "~" + path[len(home):] if path.startswith(home) else path


def detect_platforms(project_dir=None, live=False):
    """Detect which AI platforms have agent-girlfriend hooks/skills installed (read-only).

    live=True when served by the local dashboard server (real files are inspected);
    live=False for exported snapshots / artifacts (badges still reflect the files at export time).
    """
    home = _user_home()
    base = resolve_dir(project_dir)
    muse_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    muse_home = os.path.join(muse_home, "muse")

    def hook_platform(pid, name, couple, files, events, statusline=False, skill_dirs=()):
        wired, sl, where = [], False, None
        exists = False
        for f in files:
            data = _load_json_quiet(f)
            if os.path.exists(f):
                exists = True
            if data is None:
                continue
            ev = _events_wired(data, events)
            if ev and where is None:
                where = f
            for e in ev:
                if e not in wired:
                    wired.append(e)
            if statusline and _statusline_wired(data):
                sl = True
                where = where or f
        skill = _skill_present(skill_dirs)
        if wired or sl:
            status, label = "connected", "Connected"
        elif skill:
            status, label = "skill", "Skill installed"
        elif exists:
            status, label = "available", "Not wired"
        else:
            status, label = "available", "Available"
        shown = list(wired)
        if sl:
            shown.append("statusLine")
        return {"id": pid, "name": name, "couple": couple, "status": status, "label": label,
                "events": list(events) + (["statusLine"] if statusline else []), "wired": shown,
                "skill": skill, "config": _tilde(where or files[0], home)}

    platforms = [
        hook_platform("claude", "Claude Code", "Claude \u2665 Claudia",
                      [os.path.join(base, ".claude", "settings.json"), os.path.join(home, ".claude", "settings.json")],
                      ["PostToolUse", "PostToolUseFailure", "Stop", "SessionEnd"], statusline=True,
                      skill_dirs=[os.path.join(home, ".claude", "skills", "agent-girlfriend"),
                                  os.path.join(base, ".claude", "skills", "agent-girlfriend")]),
        hook_platform("codex", "Codex CLI", "Codex \u2665 Gina",
                      [os.path.join(base, ".codex", "hooks.json"), os.path.join(home, ".codex", "hooks.json")],
                      ["PostToolUse", "Stop", "SessionEnd"],
                      skill_dirs=[os.path.join(home, ".agents", "skills", "agent-girlfriend"),
                                  os.path.join(base, ".agents", "skills", "agent-girlfriend")]),
        hook_platform("gemini", "Gemini CLI", "Gemini \u2665 Gema",
                      [os.path.join(base, ".gemini", "settings.json"), os.path.join(home, ".gemini", "settings.json")],
                      ["AfterTool", "AfterAgent"],
                      skill_dirs=[os.path.join(home, ".gemini", "skills", "agent-girlfriend")]),
        hook_platform("cursor", "Cursor", "Cursor \u2665 Clara",
                      [os.path.join(base, ".cursor", "hooks.json"), os.path.join(home, ".cursor", "hooks.json")],
                      ["afterShellExecution", "afterFileEdit", "stop"],
                      skill_dirs=[os.path.join(home, ".cursor", "skills", "agent-girlfriend"),
                                  os.path.join(base, ".cursor", "skills", "agent-girlfriend")]),
    ]
    grok_skill = _skill_present([os.path.join(home, ".grok", "skills", "agent-girlfriend"),
                                 os.path.join(base, ".grok", "skills", "agent-girlfriend")])
    platforms.insert(3, {"id": "grok", "name": "Grok Build", "couple": "Grok \u2665 Gloria",
                         "status": "skill" if grok_skill else "available",
                         "label": "Skill installed" if grok_skill else "Available",
                         "events": ["gf CLI", "gf watch"], "wired": ["gf CLI"] if grok_skill else [],
                         "skill": grok_skill, "config": "~/.grok/skills/agent-girlfriend"})
    platforms.append({"id": "artifact", "name": "Universal Artifact", "couple": "Any AI \u00b7 gf artifact",
                      "status": "builtin", "label": "Built-in", "events": ["gf artifact", "zero network"],
                      "wired": ["gf artifact"], "skill": True, "config": "self-contained HTML"})
    return {"live": bool(live), "platforms": platforms}


def compaction_summary(args, state):
    """Context-compaction facts for the Lessons sheet."""
    comp = state.get("compaction") or {}
    tokens = None
    cp = partner.context_path(args) if hasattr(partner, "context_path") else None
    try:
        if cp and os.path.exists(cp):
            with open(cp, "r", encoding="utf-8") as fh:
                tokens = partner.estimate_tokens(fh.read())
        elif hasattr(partner, "build_context") and not state.get("missing"):
            tokens = partner.estimate_tokens(partner.build_context(args, state))
    except Exception:
        tokens = None
    return {"budget": getattr(partner, "CONTEXT_TOKEN_BUDGET", 150), "context_tokens": tokens,
            "runs": comp.get("runs", 0), "max_active": getattr(partner, "MAX_ACTIVE_LESSONS", 20)}


def collect(project_dir=None, agent=None, initial_view="couple", live=False):
    base = resolve_dir(project_dir)
    args = _Args(base, agent=agent)
    state = None
    sp = partner.state_path(args)
    if os.path.exists(sp):
        try:
            with open(sp, "r", encoding="utf-8") as fh:
                state = partner.migrate(json.load(fh))
        except Exception:
            state = None
    if state is None:
        fallback_agent = agent or "claude"
        state = {"agent": fallback_agent, "partner": partner.partner_for(fallback_agent), "xp": 0,
                 "stage": "First Date", "mood": "happy", "streak": 0, "tasks": 0, "wins": 0,
                 "mistakes": 0, "events_seen": [], "history": [], "metrics": [], "family": [],
                 "helpers": [], "vows": [], "missing": True}
    metrics = partner.compute_metrics(state)
    series = []
    hooks = [m for m in state.get("metrics", []) if m.get("source") == "hook" and m.get("tokens_turn")]
    for i, m in enumerate(hooks[-30:]):
        prior = [x.get("tokens_turn") for x in hooks[max(0, hooks.index(m) - 10):hooks.index(m)] if x.get("tokens_turn")]
        baseline = m.get("baseline_tokens") or (sum(prior) / len(prior) if prior else None)
        series.append({"tokens": m.get("tokens_turn"), "baseline": round(baseline, 1) if baseline else None,
                       "verified": bool(m.get("verified")), "result": m.get("result")})
    lessons = _read_rules(partner.lessons_path(args))
    archived = len(_read_rules(partner.archive_path(args)))
    sessions = []
    sdir = partner.sessions_dir() if hasattr(partner, "sessions_dir") else os.path.join(partner.helpers_root(), "sessions")
    if os.path.isdir(sdir):
        for name in sorted(os.listdir(sdir)):
            if name.endswith(".json"):
                try:
                    with open(os.path.join(sdir, name), "r", encoding="utf-8") as fh:
                        s = json.load(fh)
                    sessions.append({"key": s.get("key"), "agent": s.get("agent"), "updated_at": s.get("updated_at"),
                                     "turns_scored": s.get("turns_scored"), "last_turn": s.get("last_turn")})
                except Exception:
                    pass
    swarm = partner.collect_swarm(base)
    return {"state": state, "metrics": metrics, "token_series": series, "lessons": lessons[-20:],
            "archived_lessons": archived, "sessions": sessions[-5:], "state_path": sp,
            "stages": [{"xp": t, "name": n} for t, n in partner.STAGES],
            "swarm": swarm, "initial_view": initial_view,
            "platforms": detect_platforms(base, live=live), "compaction": compaction_summary(args, state),
            "quips": partner.quips_for(state.get("agent"), state.get("partner")),
            "partner_quips": dict((k, list(v)) for k, v in partner.PARTNER_QUIPS.items()),
            "partner_low_quips": dict((k, list(v)) for k, v in partner.PARTNER_LOW_QUIPS.items())}


def render_html(payload):
    data = json.dumps(payload, ensure_ascii=False).replace("</", "\u003c/") if payload is not None else "null"
    return TEMPLATE.replace("__DATA__", data)


class Handler(BaseHTTPRequestHandler):
    project_dir = None
    agent_name = None
    initial_view = "couple"

    def _send(self, code, body, ctype):
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, render_html(None), "text/html; charset=utf-8")
        elif path == "/api/state":
            payload = collect(self.project_dir, agent=self.agent_name, initial_view=self.initial_view, live=True)
            self._send(200, json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/healthz":
            self._send(200, "ok", "text/plain")
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        """Local-only quick actions from the Tools sheet (compact / spawn-helper)."""
        path = self.path.split("?", 1)[0]
        if path != "/api/action":
            self._send(404, "not found", "text/plain")
            return
        # Only accept JSON posts from this dashboard itself (blocks cross-site form posts).
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if "application/json" not in (self.headers.get("Content-Type") or "") or \
                (origin and origin.split("//", 1)[-1] != host):
            self._send(403, json.dumps({"error": "forbidden"}), "application/json")
            return
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 4096)
            req = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            req = {}
        action = req.get("action")
        argv = None
        if action == "compact":
            argv = ["compact"]
        elif action == "spawn-helper":
            argv = ["spawn-helper", "Check Links", "--from-lesson",
                    "Check every link and command output before saying done"]
        if argv is None:
            self._send(400, json.dumps({"error": "unknown action"}), "application/json")
            return
        import subprocess
        cmd = [sys.executable, os.path.join(HERE, "partner.py")]
        if self.project_dir:
            cmd += ["--dir", self.project_dir]
        if self.agent_name:
            cmd += ["--agent", self.agent_name]
        try:
            r = subprocess.run(cmd + argv, capture_output=True, text=True, timeout=20)
            out = (r.stdout + r.stderr).strip() or "Done."
        except Exception as exc:
            out = "Action failed: {0}".format(exc)
        self._send(200, json.dumps({"action": action, "output": out}, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def log_message(self, fmt, *args):
        return  # quiet


def make_server(project_dir=None, port=DEFAULT_PORT, agent=None, initial_view="couple"):
    handler = type("AGHandler", (Handler,), {
        "project_dir": project_dir,
        "agent_name": agent,
        "initial_view": initial_view,
    })
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def export(path, project_dir=None, agent=None, initial_view="couple"):
    html = render_html(collect(project_dir, agent=agent, initial_view=initial_view))
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return path


def serve(project_dir=None, port=DEFAULT_PORT, open_browser=True, agent=None, initial_view="couple"):
    try:
        httpd = make_server(project_dir, port, agent=agent, initial_view=initial_view)
    except OSError as exc:
        print("Could not bind 127.0.0.1:{0} ({1}). Try --port <other>.".format(port, exc))
        return 1
    suffix = "?view=swarm" if initial_view == "swarm" else ""
    url = "http://127.0.0.1:{0}/{1}".format(httpd.server_address[1], suffix)
    print("agent-girlfriend companion: " + url + "  (Ctrl+C to stop)")
    print("Reading state from: " + partner.state_path(_Args(resolve_dir(project_dir), agent=agent)))
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dashboard.py", description="agent-girlfriend visual companion")
    ap.add_argument("--dir", help="project directory holding .agent-girlfriend/")
    ap.add_argument("--agent", help="per-agent swarm state name")
    ap.add_argument("--swarm", action="store_true", help="open directly in Swarm Neighborhood view")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-open", action="store_true", help="do not open a browser")
    ap.add_argument("--export", metavar="PATH", help="write a standalone HTML snapshot and exit")
    a = ap.parse_args(argv)
    view = "swarm" if a.swarm else "couple"
    if a.export:
        print("Exported dashboard snapshot: " + export(a.export, a.dir, agent=a.agent, initial_view=view))
        return 0
    return serve(a.dir, a.port, not a.no_open, agent=a.agent, initial_view=view)


TEMPLATE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>agent-girlfriend</title>
<!-- Zero external network requests: works offline & inside AI Artifacts/Pages/Canvas -->
<style>
:root{
  --wall-top:#FAFAF9;
  --wall-mid:#F6F5F8;
  --wall-bot:#F3F2F8;
  --floor-top:#EFEEF2;
  --floor-bot:#E7E6EC;
  --ink:#1C1A22;
  --ink-soft:#5B5766;
  --ink-muted:#9A95A6;
  --pill-bg:rgba(255,255,255,0.78);
  --pill-border:rgba(15,23,42,0.08);
  --shadow-soft:0 1px 2px rgba(15,23,42,0.04), 0 12px 32px rgba(28,26,40,0.07);
  --shadow-btn:0 1px 2px rgba(15,23,42,0.05), 0 8px 20px rgba(28,26,40,0.08);
  --hairline:rgba(15,23,42,0.08);
  --pink:#FF5E99;
  --pink-dark:#E03E7B;
  --violet:#8B5CF6;
  --mint:#16B981;
  --amber:#F59E0B;
  --font:"Inter", "SF Pro Rounded", ui-rounded, -apple-system, BlinkMacSystemFont, "Segoe UI", "Nunito", sans-serif;
  font-variant-numeric:tabular-nums;
}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent;}
html,body{
  width:100%;height:100%;overflow:hidden;
  font-family:var(--font);color:var(--ink);
  background:var(--wall-mid);
  user-select:none;
}

/* Full-screen cozy game viewport */
.game-shell{
  position:relative;width:100vw;height:100vh;height:100dvh;overflow:hidden;
  display:flex;flex-direction:column;justify-content:space-between;
  background:
    radial-gradient(ellipse 70% 55% at 50% 30%, rgba(255,255,255,0.95) 0%, rgba(255,255,255,0) 70%),
    linear-gradient(180deg, var(--wall-top) 0%, var(--wall-mid) 58%, var(--wall-bot) 100%);
  transition:background 0.8s ease;
}
.game-shell.mood-warm{
  background:
    radial-gradient(ellipse 70% 55% at 50% 30%, rgba(255,252,250,0.95) 0%, rgba(255,255,255,0) 70%),
    linear-gradient(180deg, #FBF8F7 0%, #F8F3F5 58%, #F5F0F6 100%);
}
.game-shell.mood-blue{
  background:
    radial-gradient(ellipse 70% 55% at 50% 30%, rgba(255,255,255,0.95) 0%, rgba(255,255,255,0) 70%),
    linear-gradient(180deg, #F8F9FB 0%, #F3F5F9 58%, #EEF1F6 100%);
}

/* Cozy room SVG backdrop */
.room-backdrop{
  position:absolute;inset:0;width:100%;height:100%;
  pointer-events:none;z-index:0;
}

/* Ambient floating hearts & sparkles */
.ambient-layer{
  position:absolute;inset:0;pointer-events:none;z-index:1;overflow:hidden;
}
.bokeh{
  position:absolute;border-radius:50%;
  background:radial-gradient(circle, rgba(255,255,255,0.75) 0%, rgba(255,255,255,0) 70%);
  animation:drift 9s ease-in-out infinite;
}
@keyframes drift{
  0%,100%{transform:translateY(0) scale(1);opacity:0.55;}
  50%{transform:translateY(-18px) scale(1.08);opacity:0.85;}
}

/* TOP HUD - ultra-clean 3 floating pills */
.top-hud{
  position:relative;z-index:10;
  display:flex;align-items:center;justify-content:center;gap:10px;
  padding:16px 16px 6px;
  flex-wrap:wrap;
}
.hud-pill{
  display:flex;align-items:center;gap:10px;
  background:var(--pill-bg);
  border:1px solid var(--pill-border);
  border-radius:999px;
  padding:7px 15px 7px 8px;
  box-shadow:var(--shadow-soft), inset 0 1px 0 rgba(255,255,255,0.9);
  backdrop-filter:blur(18px) saturate(1.4);
  -webkit-backdrop-filter:blur(18px) saturate(1.4);
}
.pill-icon{
  width:28px;height:28px;border-radius:50%;
  display:flex;align-items:center;justify-content:center;
  flex-shrink:0;
}
.pill-icon.love{background:linear-gradient(160deg,#FF8FBA,#FF4D8D);color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,0.45), 0 2px 6px rgba(255,77,141,0.22);}
.pill-icon.mood{background:linear-gradient(160deg,#FFD98A,#FFA62B);color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,0.45), 0 2px 6px rgba(255,159,28,0.20);}
.pill-icon.save{background:linear-gradient(160deg,#4ADE9F,#10B981);color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,0.45), 0 2px 6px rgba(16,185,129,0.20);}

.pill-text{display:flex;flex-direction:column;line-height:1.15;}
.pill-label{font-size:10.5px;font-weight:600;text-transform:uppercase;letter-spacing:0.08em;color:var(--ink-muted);}
.pill-val{font-size:14.5px;font-weight:700;letter-spacing:-0.01em;color:var(--ink);display:flex;align-items:center;gap:7px;font-variant-numeric:tabular-nums;}

.xp-track{
  display:inline-block;width:68px;height:9px;border-radius:999px;
  background:rgba(15,23,42,0.07);overflow:hidden;
}
.xp-fill{
  display:block;height:100%;width:40%;border-radius:999px;
  background:linear-gradient(90deg,#FF6FA3,#A855F7);
  transition:width 0.7s cubic-bezier(0.34,1.56,0.64,1);
}
.xp-num{font-size:12px;font-weight:600;color:var(--ink-soft);font-variant-numeric:tabular-nums;}

.hook-dot{
  display:inline-flex;align-items:center;gap:4px;
  font-size:11px;font-weight:650;color:#0B8A60;
  background:#E6FBF3;border-radius:999px;padding:2px 8px;
}
.hook-dot::before{
  content:"";width:6px;height:6px;border-radius:50%;background:#10B981;
}

/* CENTER STAGE - 70% of screen dedicated to the adorable muñequitos */
.stage-area{
  position:relative;z-index:5;flex:1;
  display:flex;flex-direction:column;align-items:center;justify-content:flex-end;
  padding:0 20px 30px;
  min-height:0;
}

/* Floating Speech Bubble */
.speech-wrap{
  position:relative;margin-bottom:26px;
  min-height:54px;display:flex;align-items:center;justify-content:center;
}
.speech-bubble{
  position:relative;
  background:rgba(255,255,255,0.86);
  border:1px solid var(--hairline);
  border-radius:22px;
  padding:13px 26px;
  max-width:min(560px, 88vw);
  font-size:17px;font-weight:600;letter-spacing:-0.012em;color:var(--ink);
  text-align:center;
  backdrop-filter:blur(18px) saturate(1.4);
  -webkit-backdrop-filter:blur(18px) saturate(1.4);
  box-shadow:0 1px 2px rgba(15,23,42,0.04), 0 18px 40px rgba(28,26,40,0.09), inset 0 1px 0 #FFFFFF;
  transition:border-color 0.3s ease;
  animation:bubblePop 0.45s cubic-bezier(0.34,1.56,0.64,1);
}
.speech-bubble::after{
  content:"";position:absolute;left:50%;bottom:-11px;
  width:16px;height:16px;background:#FFFFFF;
  border-right:1px solid var(--hairline);border-bottom:1px solid var(--hairline);
  transform:translateX(-50%) rotate(45deg);
  border-bottom-right-radius:5px;
}
@keyframes bubblePop{
  0%{transform:scale(0.84) translateY(8px);opacity:0;}
  100%{transform:scale(1) translateY(0);opacity:1;}
}

/* Character Stage */
.characters-stage{
  position:relative;
  display:flex;align-items:flex-end;justify-content:center;
  width:100%;max-width:960px;
  padding:12px 24px 0;
}
.couple-group{
  position:relative;
  display:flex;align-items:flex-end;justify-content:center;
  gap:clamp(34px, 5vw, 68px);
}

.char-wrap{
  position:relative;cursor:pointer;
  display:flex;flex-direction:column;align-items:center;
  transition:transform 0.2s ease;
}
.char-wrap:hover{transform:translateY(-4px);}
.char-wrap:active{transform:scale(0.94, 1.04);}

.char-svg{
  width:clamp(175px, 21vw, 240px);
  height:auto;
  overflow:visible;
  filter:drop-shadow(0 16px 22px rgba(72,49,108,0.14));
}

/* Idle squishy Pou bounce */
.char-body-anim{
  transform-origin:110px 186px;
  animation:pouBounce 2.9s ease-in-out infinite;
}
.char-wrap.partner .char-body-anim{
  animation-delay:-1.35s;
}
.char-wrap.jump .char-body-anim{
  animation:pouJump 0.65s cubic-bezier(0.34,1.56,0.64,1) !important;
}
@keyframes pouBounce{
  0%,100%{transform:translateY(0) scale(1, 1);}
  45%{transform:translateY(-9px) scale(0.97, 1.04);}
  55%{transform:translateY(-9px) scale(0.97, 1.04);}
  85%{transform:translateY(1px) scale(1.03, 0.96);}
}
@keyframes pouJump{
  0%{transform:translateY(0) scale(1.08, 0.9);}
  35%{transform:translateY(-36px) scale(0.94, 1.09);}
  65%{transform:translateY(2px) scale(1.06, 0.93);}
  100%{transform:translateY(0) scale(1, 1);}
}

/* Eye blinking */
.eye-blink{
  transform-origin:center;
  transform-box:fill-box;
  animation:blink 4.2s infinite;
}
.char-wrap.partner .eye-blink{
  animation-delay:1.8s;
}
@keyframes blink{
  0%,92%,100%{transform:scaleY(1);}
  96%{transform:scaleY(0.08);}
}

/* Antenna bob */
.antenna-bob{
  transform-origin:110px 44px;
  animation:antBob 2.9s ease-in-out infinite;
}
@keyframes antBob{
  0%,100%{transform:rotate(-3deg);}
  50%{transform:rotate(5deg);}
}

/* Center heart/stage badge between the two */
.between-prop{
  position:absolute;left:50%;top:-10px;
  transform:translateX(-50%);
  pointer-events:none;
  display:flex;flex-direction:column;align-items:center;
  animation:floatHeart 2.6s ease-in-out infinite;
}
@keyframes floatHeart{
  0%,100%{transform:translate(-50%, 0) scale(1);}
  50%{transform:translate(-50%, -10px) scale(1.08);}
}

/* Mini helper baby muñequitos */
.babies-row{
  position:absolute;right:clamp(16px, 4vw, 64px);bottom:10px;
  display:flex;align-items:flex-end;justify-content:center;gap:14px;
}
.baby-wrap{
  display:flex;flex-direction:column;align-items:center;cursor:pointer;
  transition:transform 0.2s ease;
}
.baby-wrap:hover{transform:translateY(-6px);}
.baby-svg{
  width:76px;height:auto;overflow:visible;
  filter:drop-shadow(0 8px 12px rgba(72,49,108,0.12));
}
.baby-body-anim{
  transform-origin:50px 88px;
  animation:babyHop 2.1s ease-in-out infinite;
}
.baby-wrap:nth-child(2) .baby-body-anim{animation-delay:-0.8s;}
.baby-wrap:nth-child(3) .baby-body-anim{animation-delay:-1.4s;}
@keyframes babyHop{
  0%,100%{transform:translateY(0) scale(1,1);}
  50%{transform:translateY(-8px) scale(0.96,1.05);}
}
.baby-tag{
  margin-top:-2px;
  font-size:11px;font-weight:800;color:var(--ink-soft);
  background:rgba(255,255,255,0.82);
  border:1px solid var(--hairline);
  border-radius:999px;padding:2px 9px;
  box-shadow:0 2px 6px rgba(28,26,40,0.06);
  max-width:110px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
}

/* Nameplate pill right under the couple */
.couple-plate{
  margin-top:16px;
  display:inline-flex;align-items:center;gap:9px;
  background:rgba(255,255,255,0.78);
  border:1px solid var(--hairline);
  border-radius:999px;
  padding:6px 16px 6px 18px;
  box-shadow:var(--shadow-soft), inset 0 1px 0 #FFFFFF;
  backdrop-filter:blur(18px) saturate(1.4);
  -webkit-backdrop-filter:blur(18px) saturate(1.4);
  font-size:15px;font-weight:650;letter-spacing:-0.01em;color:var(--ink);
}
.plate-heart{color:var(--pink);font-size:17px;}
.live-badge{
  display:inline-flex;align-items:center;gap:5px;
  margin-left:6px;padding-left:10px;border-left:1px solid var(--hairline);
  font-size:11px;font-weight:600;letter-spacing:0.02em;color:var(--ink-muted);
}
.live-dot{width:7px;height:7px;border-radius:50%;background:#10B981;box-shadow:0 0 0 3px rgba(16,185,129,0.2);}
.live-dot.snap{background:#A855F7;box-shadow:0 0 0 3px rgba(168,85,247,0.18);}

/* Heart particle bursts */
.fx-layer{
  position:fixed;inset:0;pointer-events:none;z-index:40;overflow:hidden;
}
.fx-particle{
  position:absolute;font-size:22px;
  animation:fxRise 1.15s cubic-bezier(0.2,0.8,0.3,1) forwards;
}
@keyframes fxRise{
  0%{transform:translate(-50%,-50%) scale(0.4) rotate(0deg);opacity:1;}
  60%{opacity:1;}
  100%{transform:translate(calc(-50% + var(--dx)), calc(-50% - var(--dy))) scale(1.25) rotate(var(--rot));opacity:0;}
}

/* BOTTOM DOCK - 4 tactile Pou-style squishy game buttons */
.bottom-dock{
  position:relative;z-index:10;
  display:flex;align-items:center;justify-content:center;gap:14px;
  padding:8px 20px 26px;
  flex-wrap:wrap;
}
.dock-btn{
  position:relative;
  display:inline-flex;align-items:center;gap:9px;
  border:none;outline:none;cursor:pointer;
  font-family:var(--font);font-size:14.5px;font-weight:650;letter-spacing:-0.005em;
  border-radius:16px;padding:12px 20px;
  color:var(--ink);
  background:rgba(255,255,255,0.80);
  border:1px solid var(--hairline);
  backdrop-filter:blur(18px) saturate(1.4);
  -webkit-backdrop-filter:blur(18px) saturate(1.4);
  box-shadow:var(--shadow-btn), inset 0 1px 0 #FFFFFF;
  transition:transform 0.12s ease, box-shadow 0.12s ease, background 0.15s ease;
}
.dock-btn:hover{
  transform:translateY(-1px);
  background:rgba(255,255,255,0.95);
  box-shadow:0 1px 2px rgba(15,23,42,0.05), 0 12px 26px rgba(28,26,40,0.11), inset 0 1px 0 #FFFFFF;
}
.dock-btn:active{
  transform:translateY(1px) scale(0.98);
  box-shadow:0 1px 2px rgba(15,23,42,0.05), 0 4px 10px rgba(28,26,40,0.08);
}
.dock-btn.primary{
  background:linear-gradient(180deg, #FF6BA3 0%, #F43F85 100%);
  color:#FFFFFF;border-color:rgba(190,24,93,0.18);
  box-shadow:0 1px 2px rgba(190,24,93,0.18), 0 10px 24px rgba(244,63,133,0.28), inset 0 1px 0 rgba(255,255,255,0.38);
}
.dock-btn.primary:hover{
  background:linear-gradient(180deg, #FF78AB 0%, #F43F85 100%);
  box-shadow:0 1px 2px rgba(190,24,93,0.18), 0 14px 30px rgba(244,63,133,0.34), inset 0 1px 0 rgba(255,255,255,0.38);
}
.dock-btn.primary:active{
  box-shadow:0 1px 2px rgba(190,24,93,0.16), 0 4px 10px rgba(244,63,133,0.22);
}
.dock-btn.violet{
  background:rgba(255,255,255,0.80);
  color:#5B3FA6;border-color:var(--hairline);
}
.dock-badge{
  display:inline-flex;align-items:center;justify-content:center;
  min-width:22px;height:22px;padding:0 6px;border-radius:999px;
  background:rgba(124,58,237,0.10);color:#6D28D9;font-size:12px;font-weight:700;
}

/* SLIDE-UP MODAL SHEETS (Lessons & Stats - hidden by default!) */
.sheet-backdrop{
  position:fixed;inset:0;z-index:50;
  background:rgba(45,36,59,0.32);
  backdrop-filter:blur(6px);
  -webkit-backdrop-filter:blur(6px);
  display:flex;align-items:flex-end;justify-content:center;
  opacity:0;pointer-events:none;
  transition:opacity 0.25s ease;
  padding:20px;
}
.sheet-backdrop.open{opacity:1;pointer-events:auto;}
.sheet-card{
  width:min(640px, 100%);max-height:80vh;
  background:rgba(255,255,255,0.96);
  border:1px solid var(--hairline);
  border-radius:28px;
  box-shadow:0 24px 60px rgba(45,36,59,0.22);
  display:flex;flex-direction:column;overflow:hidden;
  transform:translateY(36px) scale(0.97);
  transition:transform 0.3s cubic-bezier(0.34,1.56,0.64,1);
}
.sheet-backdrop.open .sheet-card{transform:translateY(0) scale(1);}
.sheet-head{
  display:flex;align-items:center;justify-content:space-between;
  padding:20px 24px 14px;border-bottom:1px solid var(--hairline);
}
.sheet-title{font-size:19px;font-weight:700;letter-spacing:-0.015em;color:var(--ink);display:flex;align-items:center;gap:10px;}
.sheet-close{
  width:36px;height:36px;border-radius:50%;border:none;cursor:pointer;
  background:rgba(15,23,42,0.05);color:var(--ink-soft);font-size:18px;font-weight:600;
  display:flex;align-items:center;justify-content:center;
}
.sheet-close:hover{background:#EAE0F5;color:var(--ink);}
.sheet-body{
  padding:18px 24px 24px;overflow-y:auto;
  display:flex;flex-direction:column;gap:14px;
}
.stat-grid{
  display:grid;grid-template-columns:repeat(3,1fr);gap:12px;
}
.stat-tile{
  background:#F7F7F8;border:1px solid var(--hairline);border-radius:18px;
  padding:14px 16px;text-align:center;
}
.stat-k{font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:0.05em;color:var(--ink-muted);}
.stat-v{font-size:22px;font-weight:900;color:var(--ink);margin-top:4px;font-variant-numeric:tabular-nums;}
.stat-s{font-size:11.5px;font-weight:700;color:var(--ink-soft);margin-top:2px;}

.lesson-item{
  background:#FFFFFF;border:1px solid var(--hairline);border-radius:16px;
  padding:12px 16px;font-size:14px;font-weight:550;color:var(--ink);
  display:flex;align-items:flex-start;gap:10px;
  box-shadow:0 4px 10px rgba(72,49,108,0.04);
}
.lesson-num{
  width:24px;height:24px;border-radius:50%;flex-shrink:0;
  background:rgba(124,58,237,0.10);color:#6D28D9;font-size:12px;font-weight:700;
  display:flex;align-items:center;justify-content:center;
}
.event-row{
  display:flex;align-items:center;justify-content:space-between;
  background:#FFFFFF;border:1px solid var(--hairline);border-radius:14px;
  padding:10px 14px;font-size:13.5px;font-weight:550;
}
.event-tag{
  font-size:11px;font-weight:800;border-radius:999px;padding:3px 9px;
  background:#E6FBF3;color:#0E9F6E;
}
.event-tag.self{background:#FEF3C7;color:#B45309;}
.mini-spark{
  background:#F7F7F8;border:1px solid var(--hairline);border-radius:18px;padding:14px 16px;
}
.mini-spark-title{font-size:12px;font-weight:800;color:var(--ink-soft);margin-bottom:8px;display:flex;justify-content:space-between;}

/* HOW THEY MET CUTSCENE OVERLAY */
.intro-overlay{
  position:fixed;inset:0;z-index:80;
  background:radial-gradient(circle at 50% 42%, #FFFFFF 0%, #F8F7F9 55%, #F1F0F5 100%);
  display:flex;flex-direction:column;align-items:center;justify-content:center;
  opacity:0;pointer-events:none;
  transition:opacity 0.5s ease;
  padding:24px;
}
.intro-overlay.active{opacity:1;pointer-events:auto;}
.intro-skip{
  position:absolute;top:24px;right:26px;
  background:rgba(255,255,255,0.78);border:1px solid var(--hairline);
  border-radius:999px;padding:9px 18px;cursor:pointer;
  font-family:var(--font);font-size:14px;font-weight:600;color:var(--ink-soft);
  box-shadow:var(--shadow-soft);
}
.intro-skip:hover{color:var(--ink);transform:translateY(-1px);}

.intro-kicker{
  font-size:13px;font-weight:900;text-transform:uppercase;letter-spacing:0.14em;
  color:#7C5CC4;background:rgba(255,255,255,0.78);
  border:1px solid var(--hairline);border-radius:999px;padding:6px 16px;
  margin-bottom:20px;box-shadow:0 6px 16px rgba(124,58,237,0.10);
  opacity:0;transform:translateY(10px);transition:all 0.5s ease;
}
.intro-overlay.b1 .intro-kicker{opacity:1;transform:translateY(0);}

.intro-stage{
  position:relative;width:min(860px, 94vw);height:360px;
  display:flex;align-items:flex-end;justify-content:center;gap:clamp(32px, 8vw, 110px);
}
.intro-actor{
  position:relative;display:flex;flex-direction:column;align-items:center;
  transition:transform 0.85s cubic-bezier(0.34,1.56,0.64,1), opacity 0.6s ease;
}
.intro-actor.left{transform:translateX(-140px) scale(0.88);opacity:0;}
.intro-actor.right{transform:translateX(140px) scale(0.88);opacity:0;}
.intro-overlay.b1 .intro-actor.left{transform:translateX(0) scale(1);opacity:1;}
.intro-overlay.b2 .intro-actor.right{transform:translateX(0) scale(1);opacity:1;}
.intro-overlay.b3 .intro-actor.left{transform:translateX(22px) scale(1.03);opacity:1;}
.intro-overlay.b3 .intro-actor.right{transform:translateX(-22px) scale(1.03);opacity:1;}

.intro-badge{
  position:absolute;top:-22px;left:50%;transform:translateX(-50%) scale(0.7);
  white-space:nowrap;
  background:#E6FBF3;border:2px solid #A7F3D0;color:#065F46;
  border-radius:999px;padding:6px 14px;font-size:13px;font-weight:900;
  box-shadow:0 8px 18px rgba(16,185,129,0.18);
  opacity:0;transition:all 0.5s cubic-bezier(0.34,1.56,0.64,1);
}
.intro-overlay.b1 .intro-badge{opacity:1;transform:translateX(-50%) scale(1);}
.intro-overlay.b3 .intro-badge{opacity:0;transform:translateX(-50%) translateY(-10px) scale(0.85);}

.intro-bubble{
  position:absolute;top:-74px;left:50%;transform:translateX(-50%) scale(0.8);
  white-space:nowrap;
  background:rgba(255,255,255,0.9);border:1px solid var(--hairline);color:var(--ink);
  border-radius:20px;padding:11px 18px;font-size:15px;font-weight:600;
  box-shadow:0 12px 26px rgba(72,49,108,0.12);
  opacity:0;transition:all 0.55s cubic-bezier(0.34,1.56,0.64,1);
}
.intro-bubble::after{
  content:"";position:absolute;left:50%;bottom:-9px;width:14px;height:14px;
  background:#FFFFFF;border-right:2.5px solid #F2E8FA;border-bottom:2.5px solid #F2E8FA;
  transform:translateX(-50%) rotate(45deg);
}
.intro-overlay.b3 .intro-bubble.right-b{opacity:1;left:64%;transform:translateX(-50%) scale(1);transition-delay:0.05s;}
.intro-overlay.b3 .intro-bubble.left-b{opacity:1;left:36%;transform:translateX(-50%) scale(1);transition-delay:0.45s;}

.intro-center-burst{
  position:absolute;left:50%;top:36%;transform:translate(-50%,-50%) scale(0.4);
  opacity:0;transition:all 0.6s cubic-bezier(0.34,1.56,0.64,1);
  pointer-events:none;
}
.intro-overlay.b3 .intro-center-burst{opacity:1;transform:translate(-50%,-50%) scale(1);}

.intro-title-wrap{
  margin-top:26px;text-align:center;
  opacity:0;transform:translateY(14px);
  transition:all 0.6s cubic-bezier(0.34,1.56,0.64,1) 0.25s;
}
.intro-overlay.b3 .intro-title-wrap{opacity:1;transform:translateY(0);}
.intro-title{
  font-size:clamp(30px, 4.5vw, 44px);font-weight:750;color:var(--ink);
  letter-spacing:-0.02em;
}
.intro-title span{color:var(--pink);}
.intro-sub{
  margin-top:6px;font-size:15px;font-weight:800;color:var(--ink-soft);
}
.intro-enter{
  margin-top:20px;
}

.sr-only{
  position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);border:0;
}

@media (max-width:680px){
  .top-hud{gap:8px;padding:12px 12px 4px;}
  .hud-pill{padding:7px 12px;gap:8px;}
  .xp-track{width:56px;}
  .speech-bubble{font-size:15px;padding:10px 18px;}
  .char-svg{width:140px;}
  .babies-row{display:none;}
  .dock-btn{padding:11px 15px;font-size:13.5px;}
  .stat-grid{grid-template-columns:1fr 1fr;}
  .intro-bubble{white-space:normal;max-width:170px;text-align:center;font-size:13px;}
}

/* Short artifact side-panes (e.g. 480x420): compact HUD/dock, smaller characters, no overlap */
@media (max-height:520px){
  .top-hud{padding:6px 8px 2px;gap:6px;flex-wrap:nowrap;}
  .hud-pill{padding:4px 9px;gap:6px;border-width:1.5px;}
  .pill-icon{transform:scale(0.8);}
  .pill-label{font-size:9px;}
  .pill-val{font-size:12px;}
  .xp-track{width:40px;}
  .xp-num{font-size:10px;}
  .view-switch{padding:2px;}
  .view-tab{padding:4px 9px;font-size:11px;}
  .stage-area{padding:0 10px 4px;justify-content:center;}
  .speech-wrap{margin-bottom:8px;min-height:0;}
  .speech-bubble{font-size:12.5px;padding:6px 12px;border-radius:16px;}
  .speech-wrap{position:relative;z-index:8;}
  .char-svg{width:clamp(64px, 26vh, 112px);}
  .speech-bubble::after{width:12px;height:12px;bottom:-7px;}
  .characters-stage{padding:2px 8px 0;}
  .couple-group{gap:clamp(16px, 4vw, 36px);}
  .char-svg{width:clamp(72px, 30vh, 130px);}
  .babies-row{display:none;}
  .couple-plate{margin-top:2px;font-size:11.5px;padding:3px 10px;}
  .bottom-dock{padding:4px 8px 8px;gap:6px;}
  .dock-btn{padding:7px 11px;font-size:12px;border-radius:12px;gap:5px;box-shadow:var(--shadow-btn);}
  .swarm-area{padding:4px 10px 8px;}
  .swarm-banner{margin-bottom:8px;padding:6px 12px;font-size:12px;}
  .intro-bubble{font-size:12px;padding:6px 10px;}
}

/* View switcher pill (Couple / Swarm) */
.view-switch{
  display:inline-flex;align-items:center;gap:4px;
  background:var(--pill-bg);border:1px solid var(--pill-border);
  border-radius:999px;padding:3px;box-shadow:var(--shadow-soft), inset 0 1px 0 #FFFFFF;
  backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);
}
.view-tab{
  border:none;background:transparent;cursor:pointer;font-family:var(--font);
  font-size:12.5px;font-weight:650;color:var(--ink-soft);
  padding:6px 13px;border-radius:999px;transition:all 0.2s ease;
  display:inline-flex;align-items:center;gap:6px;
}
.view-tab.active{
  background:#1C1A22;color:#fff;
  box-shadow:0 2px 8px rgba(28,26,34,0.22), inset 0 1px 0 rgba(255,255,255,0.12);
}
.view-count{
  font-size:11px;font-weight:900;padding:1px 6px;border-radius:999px;
  background:rgba(255,255,255,0.28);
}
.view-tab:not(.active) .view-count{background:#EFE7F6;color:var(--ink-soft);}

/* SWARM NEIGHBORHOOD VIEW */
.swarm-area{
  position:relative;z-index:6;flex:1;min-height:0;
  display:none;flex-direction:column;align-items:center;
  padding:10px 24px 18px;overflow-y:auto;
}
.swarm-area.active{display:flex;}
.swarm-banner{
  display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:12px;
  background:var(--pill-bg);border:1px solid var(--pill-border);
  border-radius:999px;padding:9px 20px;margin-bottom:18px;
  box-shadow:var(--shadow-soft), inset 0 1px 0 #FFFFFF;font-size:13.5px;font-weight:600;color:var(--ink-soft);
}
.swarm-banner strong{color:var(--ink);font-weight:900;}
.swarm-grid{
  width:min(1080px, 100%);
  display:grid;grid-template-columns:repeat(auto-fit, minmax(175px, 1fr));
  gap:16px;align-content:start;
}
.swarm-card{
  min-width:0;
  background:rgba(255,255,255,0.78);border:1px solid var(--hairline);
  border-radius:24px;padding:16px 14px 14px;cursor:pointer;
  backdrop-filter:blur(18px) saturate(1.3);-webkit-backdrop-filter:blur(18px) saturate(1.3);
  box-shadow:var(--shadow-soft);
  display:flex;flex-direction:column;align-items:center;gap:8px;
  transition:transform 0.22s cubic-bezier(0.34,1.56,0.64,1), box-shadow 0.22s ease;
}
.swarm-card:hover{transform:translateY(-4px) scale(1.015);box-shadow:0 16px 34px rgba(72,49,108,0.16);}
.swarm-duo{
  display:flex;align-items:flex-end;justify-content:center;gap:2px;
  height:92px;position:relative;
}
.swarm-duo .char-svg{width:80px;height:auto;animation:idleBob 3.2s ease-in-out infinite;}
.swarm-duo .char-svg:last-child{animation-delay:-1.4s;}
.swarm-names{font-size:15px;font-weight:700;letter-spacing:-0.01em;color:var(--ink);display:flex;align-items:center;gap:5px;}
.swarm-names .hrt{color:var(--pink);}
.swarm-meta{
  display:flex;flex-wrap:wrap;justify-content:center;gap:6px;
  font-size:11.5px;font-weight:600;color:var(--ink-soft);
}
.swarm-chip{
  background:rgba(15,23,42,0.045);border-radius:999px;padding:3px 9px;
}
.swarm-chip.good{background:#E6FBF3;color:#065F46;}
.swarm-helpers{
  margin-top:16px;display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:8px;
}
.swarm-helper-pill{
  background:rgba(255,255,255,0.82);border:1px solid var(--hairline);border-radius:999px;
  padding:5px 12px;font-size:12px;font-weight:600;color:var(--ink-soft);
  box-shadow:0 4px 10px rgba(72,49,108,0.06);
}

/* ---- Studio immersion layer ---- */
.parallax-light, .ambient-layer{
  transition:transform 0.6s cubic-bezier(0.22,1,0.36,1);
  will-change:transform;
}
.bokeh{
  background:radial-gradient(circle, rgba(255,255,255,0.9) 0%, rgba(255,255,255,0) 70%);
}
.gaze-dot{ transition: transform 0.18s cubic-bezier(0.22,1,0.36,1); }
.char-wrap.tap .char-body-anim{
  animation:pouTap 0.62s cubic-bezier(0.34,1.56,0.64,1) !important;
}
@keyframes pouTap{
  0%{transform:scale(1.10, 0.88);}
  35%{transform:translateY(-30px) scale(0.93, 1.10);}
  62%{transform:translateY(2px) scale(1.07, 0.92);}
  82%{transform:translateY(-6px) scale(0.98, 1.03);}
  100%{transform:translateY(0) scale(1, 1);}
}
/* Jealous Gloria: narrowed playful eyes + deeper blush */
.char-wrap.jealous .eye-blink{ transform-box: fill-box; transform-origin: center 70%; transform: scaleY(0.56); animation: none; }
.char-wrap.partner.jealous{ transform: rotate(-2deg); }
.jealous-brow{ opacity: 0; transition: opacity 0.3s ease; }
.char-wrap.jealous .jealous-brow{ opacity: 1; }
.char-wrap.jealous .blush{ opacity: 0.82 !important; }
.char-wrap .blush{ transition: opacity 0.35s ease; }
.speech-bubble.egg{
  border-color:rgba(212,123,6,0.28);
  box-shadow:0 1px 2px rgba(15,23,42,0.04), 0 18px 40px rgba(212,123,6,0.14), inset 0 1px 0 #FFFFFF;
}
.speech-who{
  display:block;font-size:11px;font-weight:650;letter-spacing:0.08em;text-transform:uppercase;
  color:var(--ink-muted);margin-bottom:3px;
}

/* Grok-only potato easter-egg prop on the studio shelf */
.potato-prop{
  position:absolute;z-index:6;
  left:15.3%;
  top:62.9%;
  width:54px;height:46px;
  border:none;background:transparent;padding:0;cursor:pointer;
  transform:translate(-50%, -100%);
  transition:transform 0.25s cubic-bezier(0.34,1.56,0.64,1), filter 0.25s ease;
  filter:drop-shadow(0 4px 6px rgba(28,26,40,0.14));
}
.potato-prop[hidden]{display:none;}
.game-shell.swarm-mode .potato-prop{display:none;}
.game-shell.swarm-mode #studio-shelf{opacity:0.55;}
.potato-prop:hover{transform:translate(-50%, -108%) rotate(-6deg) scale(1.08);}
.potato-prop:active{transform:translate(-50%, -96%) scale(0.92, 1.06);}
.potato-prop svg{width:100%;height:100%;overflow:visible;display:block;}
.potato-prop.wiggle svg{animation:potatoWiggle 0.6s ease;}
@keyframes potatoWiggle{
  0%,100%{transform:rotate(0);} 25%{transform:rotate(-10deg);} 60%{transform:rotate(8deg);}
}
@media (max-width:680px){
  .potato-prop{width:40px;height:34px;left:9%;top:60%;}
}
@media (max-height:520px){
  .potato-prop{width:30px;height:26px;top:62%;}
  .speech-who{font-size:9px;margin-bottom:1px;}
}
/* ---- Tools / Functions sheet + dock polish ---- */
.dock-btn.active-sheet{
  background:#1C1A22;color:#fff;border-color:#1C1A22;
  box-shadow:0 2px 10px rgba(28,26,34,0.22), inset 0 1px 0 rgba(255,255,255,0.12);
}
.dock-btn.active-sheet .dock-badge{background:rgba(255,255,255,0.18);color:#fff;}
.sheet-backdrop{transition:opacity 0.28s ease;}
.sheet-card{
  background:rgba(255,255,255,0.86);
  backdrop-filter:blur(26px) saturate(1.5);-webkit-backdrop-filter:blur(26px) saturate(1.5);
  border:1px solid rgba(255,255,255,0.9);
  box-shadow:0 1px 0 rgba(255,255,255,0.9) inset, 0 30px 70px rgba(28,26,40,0.20);
  transition:transform 0.42s cubic-bezier(0.22,1,0.36,1);
}
.sheet-card.wide{width:min(780px, 100%);}
.sheet-body{gap:12px;}
.sheet-body > *{animation:sheetItemIn 0.45s cubic-bezier(0.22,1,0.36,1) both;}
.sheet-body > *:nth-child(2){animation-delay:0.04s;}
.sheet-body > *:nth-child(3){animation-delay:0.08s;}
.sheet-body > *:nth-child(4){animation-delay:0.12s;}
.sheet-body > *:nth-child(n+5){animation-delay:0.16s;}
@keyframes sheetItemIn{ from{opacity:0;transform:translateY(10px);} to{opacity:1;transform:translateY(0);} }
.stat-tile, .mini-spark{background:rgba(247,247,248,0.85);}
.lesson-item, .event-row{background:rgba(255,255,255,0.9);}
.lesson-item code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;background:rgba(15,23,42,0.05);padding:1px 6px;border-radius:6px;}
.sheet-section{
  font-size:11.5px;font-weight:750;color:var(--ink-muted);text-transform:uppercase;letter-spacing:0.07em;
  margin-top:6px;display:flex;align-items:center;justify-content:space-between;gap:8px;
}
.sheet-section .sec-note{font-weight:600;text-transform:none;letter-spacing:0;font-size:11.5px;}
.mode-chip{
  font-size:11px;font-weight:700;border-radius:999px;padding:3px 10px;
  background:rgba(15,23,42,0.05);color:var(--ink-soft);letter-spacing:0;
}
.mode-chip.live{background:#E6FBF3;color:#0E9F6E;}

/* Lessons: compaction summary */
.compact-card{
  display:grid;grid-template-columns:repeat(3,1fr);gap:10px;
  background:linear-gradient(180deg, rgba(245,243,255,0.9), rgba(250,249,255,0.8));
  border:1px solid rgba(124,58,237,0.12);border-radius:18px;padding:12px;
}
.compact-tile{text-align:center;padding:4px 6px;}
.compact-k{font-size:10.5px;font-weight:750;text-transform:uppercase;letter-spacing:0.06em;color:#7C6BA8;}
.compact-v{font-size:20px;font-weight:850;color:var(--ink);margin-top:3px;}
.compact-s{font-size:11.5px;font-weight:600;color:var(--ink-soft);margin-top:1px;}

/* Tools: platforms */
.platform-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;}
.platform-card{
  background:rgba(255,255,255,0.9);border:1px solid var(--hairline);border-radius:18px;
  padding:12px 13px 11px;display:flex;flex-direction:column;gap:7px;min-width:0;
  box-shadow:0 4px 12px rgba(28,26,40,0.04);
}
.platform-top{display:flex;align-items:center;justify-content:space-between;gap:6px;}
.platform-name{font-size:14px;font-weight:750;letter-spacing:-0.01em;color:var(--ink);display:flex;align-items:center;gap:7px;min-width:0;}
.platform-dot{width:9px;height:9px;border-radius:50%;flex-shrink:0;background:#C7C3D1;}
.platform-dot.connected{background:#10B981;box-shadow:0 0 0 3px rgba(16,185,129,0.16);}
.platform-dot.skill{background:#8B5CF6;box-shadow:0 0 0 3px rgba(139,92,246,0.14);}
.platform-dot.builtin{background:#FF5E99;box-shadow:0 0 0 3px rgba(255,94,153,0.14);}
.platform-couple{font-size:11.5px;font-weight:600;color:var(--ink-soft);}
.status-pill{
  font-size:10.5px;font-weight:750;border-radius:999px;padding:3px 8px;white-space:nowrap;
  background:rgba(15,23,42,0.05);color:var(--ink-soft);
}
.status-pill.connected{background:#E6FBF3;color:#0B8A60;}
.status-pill.skill{background:#F1EBFF;color:#6D28D9;}
.status-pill.builtin{background:#FFEAF2;color:#D6336C;}
.event-chips{display:flex;flex-wrap:wrap;gap:4px;}
.event-chip{
  font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  font-size:10.5px;font-weight:600;border-radius:6px;padding:2px 6px;
  background:rgba(15,23,42,0.045);color:var(--ink-soft);border:1px solid transparent;
}
.event-chip.on{background:#E6FBF3;color:#0B6E4F;border-color:rgba(16,185,129,0.22);}
.event-chip.on::before{content:"\2713 ";}

/* Tools: commands */
.cmd-list{display:flex;flex-direction:column;gap:8px;}
.cmd-card{
  display:flex;align-items:center;gap:12px;
  background:rgba(255,255,255,0.9);border:1px solid var(--hairline);border-radius:16px;
  padding:10px 12px 10px 14px;min-width:0;
  box-shadow:0 4px 12px rgba(28,26,40,0.04);
}
.cmd-icon{
  width:34px;height:34px;border-radius:11px;flex-shrink:0;display:flex;align-items:center;justify-content:center;
  background:rgba(15,23,42,0.045);color:var(--ink-soft);
}
.cmd-main{flex:1;min-width:0;display:flex;flex-direction:column;gap:3px;}
.cmd-title{font-size:13.5px;font-weight:700;color:var(--ink);display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.cmd-desc{font-size:12px;font-weight:550;color:var(--ink-soft);line-height:1.35;}
.cmd-code{
  font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;font-weight:600;
  color:#3B2F63;background:rgba(124,58,237,0.07);border-radius:7px;padding:2px 7px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%;user-select:text;
}
.cmd-actions{display:flex;gap:6px;flex-shrink:0;}
.cmd-btn{
  border:1px solid var(--hairline);background:rgba(255,255,255,0.95);cursor:pointer;font-family:var(--font);
  font-size:12px;font-weight:700;color:var(--ink);border-radius:10px;padding:7px 11px;
  display:inline-flex;align-items:center;gap:5px;transition:background 0.15s ease, transform 0.12s ease;
}
.cmd-btn:hover{background:#F4F2F8;}
.cmd-btn:active{transform:scale(0.97);}
.cmd-btn.done{background:#E6FBF3;color:#0B8A60;border-color:rgba(16,185,129,0.25);}
.cmd-btn.run{background:#1C1A22;color:#fff;border-color:#1C1A22;}
.cmd-btn.run:hover{background:#2E2B38;}
.cmd-output{
  display:none;margin-top:2px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  font-size:11.5px;line-height:1.45;white-space:pre-wrap;word-break:break-word;
  background:#1C1A22;color:#E8E6F0;border-radius:10px;padding:8px 10px;user-select:text;
}
.cmd-output.show{display:block;animation:sheetItemIn 0.3s ease both;}
.tools-foot{font-size:11.5px;font-weight:550;color:var(--ink-muted);text-align:center;margin-top:2px;}

.swarm-area.active .swarm-card{animation:sheetItemIn 0.5s cubic-bezier(0.22,1,0.36,1) both;}
.swarm-area.active .swarm-card:nth-child(2){animation-delay:0.05s;}
.swarm-area.active .swarm-card:nth-child(3){animation-delay:0.10s;}
.swarm-area.active .swarm-card:nth-child(4){animation-delay:0.15s;}
.swarm-area.active .swarm-card:nth-child(5){animation-delay:0.20s;}
.swarm-area.active .swarm-card:nth-child(6){animation-delay:0.25s;}
@media (prefers-reduced-motion: reduce){
  .sheet-body > *, .swarm-area.active .swarm-card{animation:none;}
}

@media (max-width:680px){
  .platform-grid{grid-template-columns:repeat(2,1fr);}
  .bottom-dock{gap:8px;padding-left:8px;padding-right:8px;}
}
@media (max-width:420px){
  .platform-grid{grid-template-columns:1fr;}
  .dock-btn span.dock-label{display:none;}
  .dock-btn{padding:10px 13px;}
  .cmd-card{flex-wrap:wrap;}
}
@media (max-height:520px){
  .sheet-backdrop{padding:8px;}
  .sheet-card{max-height:calc(100vh - 16px);border-radius:20px;}
  .sheet-head{padding:10px 16px 8px;}
  .sheet-title{font-size:15px;}
  .sheet-close{width:28px;height:28px;font-size:16px;}
  .sheet-body{padding:10px 14px 14px;gap:8px;}
  .platform-grid{grid-template-columns:repeat(3,1fr);gap:7px;}
  .platform-card{padding:8px 9px;gap:4px;border-radius:13px;}
  .platform-name{font-size:12px;}
  .platform-couple{font-size:10.5px;}
  .event-chip{font-size:9.5px;padding:1px 5px;}
  .cmd-card{padding:6px 9px 6px 10px;gap:9px;border-radius:12px;}
  .cmd-icon{width:26px;height:26px;border-radius:8px;}
  .cmd-title{font-size:12px;}
  .cmd-desc{display:none;}
  .cmd-code{font-size:10.5px;}
  .cmd-btn{padding:5px 8px;font-size:11px;}
  .compact-card{padding:7px;}
  .compact-v{font-size:16px;}
  .stat-tile{padding:8px 10px;}
  .stat-v{font-size:18px;}
  .mini-spark svg{height:56px;}
  .dock-btn svg{width:15px;height:15px;}
}
.event-right{display:inline-flex;align-items:center;gap:8px;flex-shrink:0;}
.event-tok{font-size:11.5px;font-weight:650;color:var(--ink-muted);font-variant-numeric:tabular-nums;}
.sheet-card{max-height:calc(100vh - 40px);}
.sheet-card.wide{width:min(860px, 100%);}
@media (min-width:681px) and (min-height:521px){
  .cmd-list{display:grid;grid-template-columns:1fr 1fr;gap:10px;}
  .cmd-card{align-items:flex-start;padding:12px 12px 12px 13px;}
  .cmd-actions{flex-direction:column;align-self:center;}
  .cmd-title{gap:6px;}
  .cmd-code{white-space:normal;word-break:break-word;}
}
.platform-name{white-space:nowrap;}
@media (max-width:760px){
  .platform-top{flex-wrap:wrap;}
}
/* Narrow panes: keep HUD and the 5-button dock on one row, nothing clipped */
@media (max-width:720px){
  .top-hud{flex-wrap:nowrap;gap:6px;padding-left:8px;padding-right:8px;}
  .hud-pill{padding:5px 10px 5px 6px;gap:6px;min-width:0;}
  .pill-icon{width:24px;height:24px;}
  .xp-track{width:40px;}
  .view-tab{padding:5px 10px;}
  .bottom-dock{flex-wrap:nowrap;gap:7px;padding-left:8px;padding-right:8px;}
  .dock-btn{padding:9px 12px;font-size:13px;gap:6px;}
}
@media (max-width:540px){
  .hud-pill .pill-icon{display:none;}
  .hud-pill{padding:5px 9px;}
  .pill-label{font-size:9px;}
  .pill-val{font-size:12px;}
  .xp-track{display:none;}
  .dock-btn{padding:8px 10px;font-size:12px;}
  .dock-btn svg{width:15px;height:15px;}
  .dock-badge{min-width:18px;height:18px;font-size:10.5px;padding:0 5px;}
}
@media (max-height:520px){
  .bottom-dock{flex-wrap:nowrap;}
  .sheet-card{max-height:calc(100vh - 16px);}
}
.swarm-babies{display:inline-flex;align-items:flex-end;margin-left:2px;}
.swarm-babies .baby-svg{width:30px;height:30px;animation:idleBob 2.6s ease-in-out infinite;}
.swarm-babies .baby-svg + .baby-svg{margin-left:-6px;animation-delay:-1.1s;}
@media (min-width:1100px){
  .swarm-grid:has(.swarm-card:nth-child(6):last-child){grid-template-columns:repeat(3, minmax(0, 1fr));width:min(900px,100%);}
}
</style>
</head>
<body>
<script id="ag-data" type="application/json">__DATA__</script>

<div class="game-shell" id="game-shell">
  <!-- Studio backdrop: warm alabaster cyclorama, soft architectural floor, ultra-soft key light -->
  <svg class="room-backdrop" viewBox="0 0 1440 900" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
    <defs>
      <linearGradient id="studioFloor" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#F1F0F4"/>
        <stop offset="100%" stop-color="#E6E5EB"/>
      </linearGradient>
      <linearGradient id="floorFade" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.0"/>
        <stop offset="18%" stop-color="#FFFFFF" stop-opacity="0.55"/>
        <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
      </linearGradient>
      <radialGradient id="keyLight" cx="50%" cy="50%" r="50%">
        <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.95"/>
        <stop offset="55%" stop-color="#FFFDFB" stop-opacity="0.45"/>
        <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>
      </radialGradient>
      <radialGradient id="podium" cx="50%" cy="40%" r="60%">
        <stop offset="0%" stop-color="#FFFFFF"/>
        <stop offset="100%" stop-color="#F4F3F7"/>
      </radialGradient>
      <radialGradient id="contact" cx="50%" cy="50%" r="50%">
        <stop offset="0%" stop-color="#2A2740" stop-opacity="0.16"/>
        <stop offset="70%" stop-color="#2A2740" stop-opacity="0.05"/>
        <stop offset="100%" stop-color="#2A2740" stop-opacity="0"/>
      </radialGradient>
      <linearGradient id="shelfGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#FFFFFF"/>
        <stop offset="100%" stop-color="#ECEBF0"/>
      </linearGradient>
      <filter id="softBlur" x="-20%" y="-50%" width="140%" height="200%">
        <feGaussianBlur stdDeviation="10"/>
      </filter>
    </defs>

    <!-- Architectural floor plane with hairline seam -->
    <rect x="0" y="640" width="1440" height="260" fill="url(#studioFloor)"/>
    <rect x="0" y="640" width="1440" height="90" fill="url(#floorFade)"/>
    <line x1="0" y1="640" x2="1440" y2="640" stroke="#FFFFFF" stroke-width="2" opacity="0.9"/>
    <line x1="0" y1="641.5" x2="1440" y2="641.5" stroke="#1C1A22" stroke-width="1" opacity="0.045"/>

    <!-- Ultra-soft studio key light (parallax target) -->
    <g class="parallax-light"><ellipse cx="720" cy="330" rx="560" ry="380" fill="url(#keyLight)"/></g>

    <!-- Minimal studio podium + architectural floor shadow -->
    <ellipse cx="720" cy="724" rx="470" ry="46" fill="url(#contact)" filter="url(#softBlur)"/>
    <ellipse cx="720" cy="706" rx="420" ry="50" fill="#D9D7E0" opacity="0.55"/>
    <ellipse cx="720" cy="700" rx="420" ry="50" fill="url(#podium)" stroke="#FFFFFF" stroke-width="2"/>
    <ellipse cx="720" cy="700" rx="404" ry="42" fill="none" stroke="#1C1A22" stroke-width="1" opacity="0.05"/>

    <!-- Stage-unlocked hairline arc (Married / Building a Family) -->
    <g id="prop-garland" style="display:none">
      <path d="M470,250 Q720,120 970,250" fill="none" stroke="#D8D5E0" stroke-width="1.5"/>
      <circle cx="560" cy="196" r="4" fill="#FF8BB7"/>
      <circle cx="640" cy="168" r="3.5" fill="#E7C98A"/>
      <circle cx="720" cy="160" r="4.5" fill="#FF6FA3"/>
      <circle cx="800" cy="168" r="3.5" fill="#B9A8EE"/>
      <circle cx="880" cy="196" r="4" fill="#FF8BB7"/>
    </g>

    <!-- Minimal studio shelf (left) -->
    <g id="studio-shelf" opacity="0.95">
      <rect x="176" y="566" width="190" height="7" rx="3.5" fill="url(#shelfGrad)" stroke="#1C1A22" stroke-opacity="0.06"/>
      <rect x="196" y="573" width="3" height="66" fill="#DEDDE4"/>
      <rect x="343" y="573" width="3" height="66" fill="#DEDDE4"/>
      <ellipse cx="271" cy="642" rx="96" ry="7" fill="#2A2740" opacity="0.05" filter="url(#softBlur)"/>
    </g>

    <!-- Studio plant on shelf (Official+) -->
    <g id="prop-plant" style="display:none" transform="translate(214, 486)">
      <path d="M36,52 L74,52 L69,80 Q55,85 41,80 Z" fill="#F4F3F6" stroke="#E2E0E8" stroke-width="1.5"/>
      <rect x="32" y="46" width="46" height="8" rx="4" fill="#FFFFFF" stroke="#E2E0E8" stroke-width="1.2"/>
      <path d="M55,48 C36,34 30,14 46,10 C56,8 60,30 55,48 Z" fill="#7FBF9A"/>
      <path d="M55,48 C74,34 82,16 66,10 C56,7 52,30 55,48 Z" fill="#5FA982"/>
      <path d="M55,48 C47,28 50,4 55,2 C61,4 63,28 55,48 Z" fill="#95CDAA"/>
    </g>

    <!-- Sculptural studio floor lamp (right, Moving In+) -->
    <g id="prop-lamp" style="display:none" transform="translate(1130, 440)">
      <circle cx="56" cy="60" r="78" fill="#FFE9B8" opacity="0.20"/>
      <rect x="53" y="96" width="5" height="168" rx="2.5" fill="#CFCDD6"/>
      <ellipse cx="55.5" cy="266" rx="34" ry="6" fill="#DEDD E4".replace(" ", "")/>
      <path d="M22,98 Q56,34 90,98 Z" fill="#FFFFFF" stroke="#E3E1E9" stroke-width="2"/>
      <ellipse cx="56" cy="98" rx="34" ry="5" fill="#FFF3D6"/>
    </g>

    <!-- Minimal ceramic cup on shelf (First Date / Dating) -->
    <g id="prop-coffee" style="display:none" transform="translate(292, 520)">
      <ellipse cx="26" cy="46" rx="26" ry="4" fill="#2A2740" opacity="0.06"/>
      <rect x="6" y="16" width="34" height="28" rx="8" fill="#FFFFFF" stroke="#E2E0E8" stroke-width="1.5"/>
      <path d="M40,22 Q50,22 50,29 Q50,36 40,36" fill="none" stroke="#E2E0E8" stroke-width="3" stroke-linecap="round"/>
      <path d="M17,10 Q14,4 18,-1" fill="none" stroke="#C9C6D3" stroke-width="2" stroke-linecap="round"/>
      <path d="M29,10 Q26,4 30,-1" fill="none" stroke="#C9C6D3" stroke-width="2" stroke-linecap="round"/>
    </g>
  </svg>

  <!-- Subtle floating pastel bokeh -->
  <div class="ambient-layer" aria-hidden="true">
    <div class="bokeh" style="width:90px;height:90px;top:14%;left:12%;animation-delay:0s"></div>
    <div class="bokeh" style="width:64px;height:64px;top:24%;right:14%;animation-delay:-3s"></div>
    <div class="bokeh" style="width:110px;height:110px;top:46%;left:6%;animation-delay:-5s"></div>
    <div class="bokeh" style="width:78px;height:78px;top:40%;right:8%;animation-delay:-2s"></div>
  </div>

  <!-- Grok ♥ Gloria easter egg: tiny potato on the studio shelf -->
  <button class="potato-prop" id="potato-prop" type="button" hidden aria-label="A tiny potato on the shelf" title="🥔">
    <svg viewBox="0 0 64 54" aria-hidden="true">
      <ellipse cx="32" cy="49" rx="20" ry="3.5" fill="#2A2740" opacity="0.12"/>
      <path d="M11,29 C9,16 21,7 34,8 C49,9 57,18 54,31 C52,43 40,48 27,47 C15,46 12,39 11,29 Z" fill="#C9955A"/>
      <path d="M13,30 C12,19 22,10 34,10.5 C30,12 20,16 18,27 C17,35 19,42 24,45.5 C16,44 13.5,38 13,30 Z" fill="#DDB077" opacity="0.85"/>
      <ellipse cx="27" cy="17" rx="7" ry="3.2" transform="rotate(-18 27 17)" fill="#F0D3A4" opacity="0.75"/>
      <circle cx="24" cy="28" r="1.7" fill="#7A5530"/>
      <circle cx="38" cy="31" r="1.5" fill="#7A5530"/>
      <circle cx="33" cy="22" r="1.3" fill="#7A5530"/>
      <circle cx="44" cy="24" r="1.2" fill="#7A5530"/>
      <circle cx="29" cy="38" r="1.3" fill="#7A5530"/>
    </svg>
  </button>

  <!-- TOP HUD: 3 clean floating pills -->
  <header class="top-hud">
    <div class="hud-pill" title="Relationship Stage & XP">
      <div class="pill-icon love">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
      </div>
      <div class="pill-text">
        <span class="pill-label">Stage</span>
        <span class="pill-val">
          <span id="hud-stage">First Date</span>
          <span class="xp-track"><span class="xp-fill" id="hud-xp-fill"></span></span>
          <span class="xp-num" id="hud-xp">0 XP</span>
        </span>
      </div>
    </div>

    <div class="hud-pill" title="Current Mood">
      <div class="pill-icon mood" id="hud-mood-icon">
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><circle cx="9" cy="10" r="1.2" fill="currentColor"/><circle cx="15" cy="10" r="1.2" fill="currentColor"/><path d="M8.5 14.5c1 1.5 2.2 2.2 3.5 2.2s2.5-.7 3.5-2.2"/></svg>
      </div>
      <div class="pill-text">
        <span class="pill-label">Mood</span>
        <span class="pill-val" id="hud-mood">Happy</span>
      </div>
    </div>

    <div class="hud-pill" title="Verified Token Efficiency">
      <div class="pill-icon save">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M13 2L3 14h7l-1 8 10-12h-7l1-8z"/></svg>
      </div>
      <div class="pill-text">
        <span class="pill-label">Efficiency</span>
        <span class="pill-val">
          <span id="hud-tokens">Ready</span>
          <span class="hook-dot" id="hud-hook-badge">Hook</span>
        </span>
      </div>
    </div>

    <div class="view-switch" id="view-switch" role="tablist" aria-label="Companion View">
      <button class="view-tab active" id="tab-couple" type="button" role="tab" aria-selected="true">Couple</button>
      <button class="view-tab" id="tab-swarm" type="button" role="tab" aria-selected="false">
        <span>Swarm</span>
        <span class="view-count" id="swarm-count">1</span>
      </button>
    </div>
  </header>

  <!-- SWARM NEIGHBORHOOD VIEW -->
  <section class="swarm-area" id="swarm-area" aria-label="Swarm Neighborhood">
    <div class="swarm-banner" id="swarm-banner"></div>
    <div class="swarm-grid" id="swarm-grid"></div>
    <div class="swarm-helpers" id="swarm-helpers"></div>
  </section>

  <!-- CENTER STAGE: The two adorable muñequitos + speech bubble + mini helpers -->
  <main class="stage-area" id="couple-stage">
    <div class="speech-wrap">
      <div class="speech-bubble" id="speech-bubble">Ready to build something great together!</div>
    </div>

    <div class="characters-stage" id="characters-stage">
      <div class="couple-group">
        <!-- Floating center prop (heart / diamond ring / golden rings) -->
        <div class="between-prop" id="between-prop"></div>

        <!-- Agent Character (left) -->
        <div class="char-wrap agent" id="char-agent" role="button" tabindex="0" aria-label="Tap agent character"></div>

        <!-- Partner Character (right) -->
        <div class="char-wrap partner" id="char-partner" role="button" tabindex="0" aria-label="Tap partner character"></div>
      </div>

      <!-- Mini-muñequito baby helpers (Building a Family / helpers) -->
      <div class="babies-row" id="babies-row"></div>
    </div>

    <div class="couple-plate">
      <span id="plate-agent">Claude</span>
      <span class="plate-heart">&#9829;</span>
      <span id="plate-partner">Claudia</span>
      <span class="live-badge"><span class="live-dot" id="live-dot"></span><span id="live-text">Live</span></span>
    </div>
  </main>

  <!-- BOTTOM DOCK: 4 squishy Pou-style game buttons -->
  <footer class="bottom-dock">
    <button class="dock-btn primary" id="btn-pet" type="button">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
      <span class="dock-label">Celebrate</span>
    </button>

    <button class="dock-btn violet" id="btn-replay" type="button" title="Replay Intro">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
      <span class="dock-label">Story</span>
      <span class="sr-only">Replay Intro</span>
    </button>

    <button class="dock-btn" id="btn-lessons" type="button">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
      <span class="dock-label">Lessons</span>
      <span class="dock-badge" id="badge-lessons">0</span>
    </button>

    <button class="dock-btn" id="btn-stats" type="button">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M18 20V10"/><path d="M12 20V4"/><path d="M6 20v-6"/></svg>
      <span class="dock-label">Stats</span>
    </button>

    <button class="dock-btn" id="btn-tools" type="button" title="Tools &amp; Functions" aria-haspopup="dialog" aria-controls="sheet-tools">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>
      <span class="dock-label">Tools</span>
      <span class="dock-badge" id="badge-tools">0</span>
    </button>
  </footer>
</div>

<!-- Heart / Sparkle FX Layer -->
<div class="fx-layer" id="fx-layer" aria-hidden="true"></div>

<!-- LESSONS SLIDE-UP SHEET -->
<div class="sheet-backdrop" id="sheet-lessons" role="dialog" aria-modal="true" aria-label="Active Lessons">
  <div class="sheet-card">
    <div class="sheet-head">
      <div class="sheet-title">
        <span>Active Lessons</span>
        <span class="dock-badge" id="sheet-lessons-count">0</span>
      </div>
      <button class="sheet-close" data-close="sheet-lessons" type="button" aria-label="Close">&times;</button>
    </div>
    <div class="sheet-body" id="lessons-body"></div>
  </div>
</div>

<!-- STATS SLIDE-UP SHEET -->
<div class="sheet-backdrop" id="sheet-stats" role="dialog" aria-modal="true" aria-label="Hook Telemetry and Stats">
  <div class="sheet-card">
    <div class="sheet-head">
      <div class="sheet-title">
        <span>Hook Telemetry &amp; Life Events</span>
      </div>
      <button class="sheet-close" data-close="sheet-stats" type="button" aria-label="Close">&times;</button>
    </div>
    <div class="sheet-body" id="stats-body"></div>
  </div>
</div>

<!-- ADORABLE "HOW THEY MET" INTRO CUTSCENE -->
<!-- TOOLS / FUNCTIONS SLIDE-UP SHEET -->
<div class="sheet-backdrop" id="sheet-tools" role="dialog" aria-modal="true" aria-label="Tools and Functions">
  <div class="sheet-card wide">
    <div class="sheet-head">
      <div class="sheet-title">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#5B5766" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>
        <span>Tools &amp; Functions</span>
        <span class="mode-chip" id="tools-mode">Snapshot</span>
      </div>
      <button class="sheet-close" data-close="sheet-tools" type="button" aria-label="Close">&times;</button>
    </div>
    <div class="sheet-body" id="tools-body"></div>
  </div>
</div>

<div class="intro-overlay" id="intro-overlay" role="dialog" aria-modal="true" aria-label="How They Met">
  <button class="intro-skip" id="btn-skip" type="button">Skip</button>
  <div class="intro-kicker" id="intro-kicker">How they met</div>

  <div class="intro-stage">
    <div class="intro-actor left">
      <div class="intro-badge" id="intro-badge">12/12 tests &#10003; &middot; -31% tokens</div>
      <div class="intro-bubble left-b" id="intro-bubble-left">Saved 31% tokens for our date.</div>
      <div id="intro-char-agent"></div>
    </div>

    <div class="intro-center-burst" id="intro-burst">
      <svg width="78" height="78" viewBox="0 0 80 80" fill="none">
        <path d="M40 66 C40 66 13 48 13 29 C13 19 21 12 30 12 C35 12 38.5 14.8 40 18.2 C41.5 14.8 45 12 50 12 C59 12 67 19 67 29 C67 48 40 66 40 66 Z" fill="#FF5E99"/>
        <path d="M26 22 C22 24 20 29 22 33" stroke="#FFFFFF" stroke-width="4" stroke-linecap="round" opacity="0.7"/>
        <circle cx="10" cy="14" r="4" fill="#FFD166"/>
        <circle cx="70" cy="16" r="3.5" fill="#A855F7"/>
        <circle cx="68" cy="58" r="3" fill="#34D399"/>
        <circle cx="12" cy="56" r="3" fill="#FF8BB7"/>
      </svg>
    </div>

    <div class="intro-actor right">
      <div class="intro-bubble right-b" id="intro-bubble-right">You verified before saying done?</div>
      <div id="intro-char-partner"></div>
    </div>
  </div>

  <div class="intro-title-wrap">
    <div class="intro-title"><em style="font-style:normal" id="intro-agent-name">Claude</em> <span>&#9829;</span> <em style="font-style:normal" id="intro-partner-name">Claudia</em></div>
    <div class="intro-sub" id="intro-sub">A verified love story in the latent space</div>
    <div class="intro-enter">
      <button class="dock-btn primary" id="btn-enter-room" type="button">Enter Room &#9829;</button>
    </div>
  </div>
</div>

<script>
(function(){
  var rawEl = document.getElementById("ag-data");
  var embedded = null;
  try {
    var txt = rawEl ? rawEl.textContent.trim() : "";
    if (txt && txt !== "null" && txt.charAt(0) === "{") embedded = JSON.parse(txt);
  } catch (e) { embedded = null; }

  var PALETTES = {
    codex:  { aTop:"#6EE7B7", aMid:"#10B981", aBot:"#047857", aGlow:"#D1FAE5", pTop:"#FDBA74", pMid:"#F97316", pBot:"#C2410C", pGlow:"#FFEDD5" },
    claude:  { aTop:"#FF9F7A", aMid:"#E57A5C", aBot:"#C4583B", aGlow:"#FFD4C2", pTop:"#D896FF", pMid:"#B06BF5", pBot:"#863FD1", pGlow:"#F2D9FF" },
    grok:    { aTop:"#78A6FF", aMid:"#4478F2", aBot:"#2953BD", aGlow:"#C6DCFF", pTop:"#FFD06B", pMid:"#F5A524", pBot:"#D47B06", pGlow:"#FFEBB8" },
    cursor:  { aTop:"#6EE7F5", aMid:"#0FB5C9", aBot:"#098499", aGlow:"#C7F7FC", pTop:"#FF9BB0", pMid:"#FB6F8C", pBot:"#D64566", pGlow:"#FFD6DF" },
    muse:    { aTop:"#5EEAD4", aMid:"#14B88A", aBot:"#0B8765", aGlow:"#C7FAF0", pTop:"#C4B5FD", pMid:"#8B5CF6", pBot:"#6D28D9", pGlow:"#E9E0FF" },
    gemini:  { aTop:"#93C5FD", aMid:"#3B82F6", aBot:"#1D4ED8", aGlow:"#DBEAFE", pTop:"#F9A8D4", pMid:"#EC4899", pBot:"#BE185D", pGlow:"#FCE7F3" },
    gpt:     { aTop:"#6EE7B7", aMid:"#10B981", aBot:"#047857", aGlow:"#D1FAE5", pTop:"#FDBA74", pMid:"#F97316", pBot:"#C2410C", pGlow:"#FFEDD5" }
  };
  var BABY_COLORS = [
    { top:"#7DD3FC", mid:"#38BDF8", bot:"#0284C7" },
    { top:"#FDE047", mid:"#FACC15", bot:"#CA8A04" },
    { top:"#86EFAC", mid:"#4ADE80", bot:"#16A34A" },
    { top:"#F9A8D4", mid:"#F472B6", bot:"#DB2777" }
  ];

  function esc(s){
    return String(s == null ? "" : s).replace(/[&<>"']/g, function(c){
      return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
    });
  }
  function cap(s){ return s ? s.charAt(0).toUpperCase() + s.slice(1) : ""; }
  function paletteFor(agent){
    var k = String(agent || "claude").toLowerCase();
    for (var key in PALETTES) {
      if (k === key || k.indexOf(key) === 0) return PALETTES[key];
    }
    return PALETTES.claude;
  }

  /* Hand-crafted adorable Pou-style AI companion SVG */
  function buildCharacterSVG(opts){
    var uid = opts.uid;
    var role = opts.role; // "agent" | "partner"
    var mood = opts.mood || "happy";
    var topC = opts.topC, midC = opts.midC, botC = opts.botC, glowC = opts.glowC;
    var lookDir = role === "agent" ? 2.5 : -2.5;
    if (mood === "distant") lookDir = role === "agent" ? -4 : 4;

    /* Eyes by mood */
    var eyes = "";
    if (mood === "ecstatic") {
      eyes = ''
        + '<g class="eye-blink">'
        + '  <ellipse cx="80" cy="112" rx="14.5" ry="17" fill="#231B33"/>'
        + '  <ellipse cx="140" cy="112" rx="14.5" ry="17" fill="#231B33"/>'
        + '  <circle cx="' + (76 + lookDir) + '" cy="105" r="6" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <circle cx="' + (136 + lookDir) + '" cy="105" r="6" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <circle cx="' + (85 + lookDir*0.5) + '" cy="118" r="2.8" fill="#FFFFFF" class="gaze-dot" opacity="0.9"/>'
        + '  <circle cx="' + (145 + lookDir*0.5) + '" cy="118" r="2.8" fill="#FFFFFF" class="gaze-dot" opacity="0.9"/>'
        + '  <path d="M77 100 l2 -5 l2 5 l5 2 l-5 2 l-2 5 l-2 -5 l-5 -2 z" fill="#FFF7C2" opacity="0.9" transform="translate(-4,2) scale(0.55)"/>'
        + '</g>';
    } else if (mood === "annoyed") {
      eyes = ''
        + '<g class="eye-blink">'
        + '  <ellipse cx="80" cy="114" rx="13" ry="14" fill="#231B33"/>'
        + '  <ellipse cx="140" cy="114" rx="13" ry="14" fill="#231B33"/>'
        + '  <circle cx="' + (77 + lookDir) + '" cy="109" r="4.6" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <circle cx="' + (137 + lookDir) + '" cy="109" r="4.6" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <path d="M64 96 L94 103" stroke="#231B33" stroke-width="5" stroke-linecap="round"/>'
        + '  <path d="M156 96 L126 103" stroke="#231B33" stroke-width="5" stroke-linecap="round"/>'
        + '</g>';
    } else if (mood === "heartbroken") {
      eyes = ''
        + '<g class="eye-blink">'
        + '  <ellipse cx="80" cy="115" rx="13.5" ry="15" fill="#231B33"/>'
        + '  <ellipse cx="140" cy="115" rx="13.5" ry="15" fill="#231B33"/>'
        + '  <circle cx="77" cy="110" r="5" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <circle cx="137" cy="110" r="5" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <ellipse cx="80" cy="126" rx="8" ry="3.5" fill="#93C5FD" opacity="0.85"/>'
        + '  <ellipse cx="140" cy="126" rx="8" ry="3.5" fill="#93C5FD" opacity="0.85"/>'
        + '  <path d="M64 132 Q60 144 66 146 Q72 144 68 132 Z" fill="#60A5FA"/>'
        + '</g>';
    } else if (mood === "chill") {
      eyes = ''
        + '<g class="eye-blink">'
        + '  <ellipse cx="80" cy="114" rx="13.5" ry="14.5" fill="#231B33"/>'
        + '  <ellipse cx="140" cy="114" rx="13.5" ry="14.5" fill="#231B33"/>'
        + '  <circle cx="' + (76 + lookDir) + '" cy="109" r="5" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <circle cx="' + (136 + lookDir) + '" cy="109" r="5" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <path d="M65 104 Q80 99 95 104" fill="none" stroke="' + midC + '" stroke-width="6" stroke-linecap="round"/>'
        + '  <path d="M125 104 Q140 99 155 104" fill="none" stroke="' + midC + '" stroke-width="6" stroke-linecap="round"/>'
        + '</g>';
    } else {
      eyes = ''
        + '<g class="eye-blink">'
        + '  <ellipse cx="80" cy="113" rx="14" ry="16" fill="#231B33"/>'
        + '  <ellipse cx="140" cy="113" rx="14" ry="16" fill="#231B33"/>'
        + '  <circle cx="' + (76 + lookDir) + '" cy="106" r="5.5" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <circle cx="' + (136 + lookDir) + '" cy="106" r="5.5" fill="#FFFFFF" class="gaze-dot"/>'
        + '  <circle cx="' + (84 + lookDir*0.5) + '" cy="118" r="2.5" fill="#FFFFFF" class="gaze-dot" opacity="0.85"/>'
        + '  <circle cx="' + (144 + lookDir*0.5) + '" cy="118" r="2.5" fill="#FFFFFF" class="gaze-dot" opacity="0.85"/>'
        + '</g>';
    }

    /* Mouth by mood */
    var mouth = '<path d="M98 134 Q110 146 122 134" fill="none" stroke="#231B33" stroke-width="4.5" stroke-linecap="round"/>';
    if (mood === "ecstatic") {
      mouth = '<path d="M94 132 Q110 152 126 132 Z" fill="#231B33"/>'
            + '<path d="M101 141 Q110 148 119 141" fill="#FF7EA5"/>';
    } else if (mood === "annoyed" || mood === "distant") {
      mouth = '<path d="M100 139 Q110 133 120 139" fill="none" stroke="#231B33" stroke-width="4.5" stroke-linecap="round"/>';
    } else if (mood === "heartbroken") {
      mouth = '<path d="M98 142 Q110 131 122 142" fill="none" stroke="#231B33" stroke-width="4.5" stroke-linecap="round"/>';
    }

    /* Cute agent accessory on top of head */
    var topper = "";
    if (role === "agent") {
      // Cute AI agent antenna with glowing bobble
      topper = ''
        + '<g class="antenna-bob">'
        + '  <path d="M110 50 Q114 26 122 18" fill="none" stroke="' + botC + '" stroke-width="6.5" stroke-linecap="round"/>'
        + '  <circle cx="124" cy="16" r="10.5" fill="' + glowC + '" stroke="' + midC + '" stroke-width="3.5"/>'
        + '  <circle cx="121" cy="13" r="3.2" fill="#FFFFFF"/>'
        + '</g>';
    } else {
      // Cute pastel heart-tuft / bow antenna for partner
      topper = ''
        + '<g class="antenna-bob">'
        + '  <path d="M110 50 Q106 28 98 20" fill="none" stroke="' + botC + '" stroke-width="6.5" stroke-linecap="round"/>'
        + '  <path d="M97 26 C97 26 83 18 83 10 C83 5 87 2 91 2 C94 2 96 4 97 6 C98 4 100 2 103 2 C107 2 111 5 111 10 C111 18 97 26 97 26 Z" fill="#FF6FA3" stroke="#FFFFFF" stroke-width="2.5"/>'
        + '</g>';
    }

    /* Little agent chest badge (tiny sparkle / code heart) */
    var badge = role === "agent"
      ? '<rect x="97" y="154" width="26" height="15" rx="7.5" fill="#FFFFFF" opacity="0.28"/><circle cx="105" cy="161.5" r="2.5" fill="#FFFFFF" opacity="0.85"/><circle cx="115" cy="161.5" r="2.5" fill="#FFFFFF" opacity="0.85"/>'
      : '<path d="M110 168 C110 168 100 161.5 100 156 C100 153 102.5 151 105 151 C107 151 108.8 152.2 110 153.8 C111.2 152.2 113 151 115 151 C117.5 151 120 153 120 156 C120 161.5 110 168 110 168 Z" fill="#FFFFFF" opacity="0.35"/>';

    /* Stubby adorable arms */
    var arms = ''
      + '<ellipse cx="34" cy="134" rx="16" ry="12" transform="rotate(-24 34 134)" fill="url(#body-' + uid + ')"/>'
      + '<ellipse cx="186" cy="134" rx="16" ry="12" transform="rotate(24 186 134)" fill="url(#body-' + uid + ')"/>';

    return ''
      + '<svg class="char-svg" viewBox="0 0 220 210" aria-hidden="true">'
      + '  <defs>'
      + '    <radialGradient id="body-' + uid + '" cx="36%" cy="26%" r="72%">'
      + '      <stop offset="0%" stop-color="' + topC + '"/>'
      + '      <stop offset="56%" stop-color="' + midC + '"/>'
      + '      <stop offset="100%" stop-color="' + botC + '"/>'
      + '    </radialGradient>'
      + '  </defs>'
      + '  <!-- Ground contact shadow -->'
      + '  <ellipse cx="110" cy="194" rx="68" ry="12" fill="#5D4478" opacity="0.16"/>'
      + '  <g class="char-body-anim">'
      +      topper
      +      arms
      + '    <!-- Pou-inspired soft pear/gumdrop plush body -->'
      + '    <path d="M110 44 C156 44 184 86 188 134 C191 170 162 190 110 190 C58 190 29 170 32 134 C36 86 64 44 110 44 Z" fill="url(#body-' + uid + ')"/>'
      + '    <!-- Glossy forehead highlight -->'
      + '    <ellipse cx="82" cy="70" rx="22" ry="10" transform="rotate(-22 82 70)" fill="#FFFFFF" opacity="0.34"/>'
      + '    <circle cx="62" cy="84" r="5" fill="#FFFFFF" opacity="0.28"/>'
      + '    <!-- Rosy blush cheeks -->'
      + '    <ellipse class="blush" cx="59" cy="130" rx="13" ry="8" fill="#FF6B9D" opacity="' + (mood === "ecstatic" ? "0.58" : "0.42") + '"/>'
      + '    <ellipse class="blush" cx="161" cy="130" rx="13" ry="8" fill="#FF6B9D" opacity="' + (mood === "ecstatic" ? "0.58" : "0.42") + '"/>'
      +      eyes
      + (role === "partner" && mood !== "annoyed" ? '<g class="jealous-brow"><path d="M65 98 L95 92" stroke="#231B33" stroke-width="5" stroke-linecap="round"/><path d="M155 98 L125 92" stroke="#231B33" stroke-width="5" stroke-linecap="round"/></g>' : '')
      +      mouth
      +      badge
      + '  </g>'
      + '</svg>';
  }

  /* Tiny mini-muñequito baby helper SVG */
  function buildBabySVG(idx, uid){
    var c = BABY_COLORS[idx % BABY_COLORS.length];
    return ''
      + '<svg class="baby-svg" viewBox="0 0 100 100" aria-hidden="true">'
      + '  <defs>'
      + '    <radialGradient id="baby-' + uid + '" cx="36%" cy="26%" r="72%">'
      + '      <stop offset="0%" stop-color="' + c.top + '"/>'
      + '      <stop offset="60%" stop-color="' + c.mid + '"/>'
      + '      <stop offset="100%" stop-color="' + c.bot + '"/>'
      + '    </radialGradient>'
      + '  </defs>'
      + '  <ellipse cx="50" cy="91" rx="28" ry="6" fill="#5D4478" opacity="0.16"/>'
      + '  <g class="baby-body-anim">'
      + '    <circle cx="50" cy="17" r="5.5" fill="' + c.top + '" stroke="' + c.bot + '" stroke-width="2.5"/>'
      + '    <path d="M50 22 C72 22 84 42 86 64 C87 80 73 88 50 88 C27 88 13 80 14 64 C16 42 28 22 50 22 Z" fill="url(#baby-' + uid + ')"/>'
      + '    <ellipse cx="37" cy="36" rx="10" ry="4.5" transform="rotate(-22 37 36)" fill="#FFFFFF" opacity="0.38"/>'
      + '    <ellipse cx="28" cy="61" rx="6" ry="3.5" fill="#FF6B9D" opacity="0.45"/>'
      + '    <ellipse cx="72" cy="61" rx="6" ry="3.5" fill="#FF6B9D" opacity="0.45"/>'
      + '    <ellipse cx="37" cy="53" rx="6.5" ry="7.5" fill="#231B33"/>'
      + '    <ellipse cx="63" cy="53" rx="6.5" ry="7.5" fill="#231B33"/>'
      + '    <circle cx="35" cy="50" r="2.6" fill="#FFFFFF"/>'
      + '    <circle cx="61" cy="50" r="2.6" fill="#FFFFFF"/>'
      + '    <path d="M44 63 Q50 69 56 63" fill="none" stroke="#231B33" stroke-width="2.8" stroke-linecap="round"/>'
      + '  </g>'
      + '</svg>';
  }

  /* Center floating prop between them based on relationship stage */
  function betweenPropSVG(stage){
    if (stage === "Engaged") {
      return '<svg width="56" height="56" viewBox="0 0 60 60" fill="none">'
        + '<circle cx="30" cy="36" r="14" stroke="#FBBF24" stroke-width="5.5"/>'
        + '<polygon points="30,6 40,18 30,26 20,18" fill="#7DD3FC" stroke="#FFFFFF" stroke-width="2"/>'
        + '<circle cx="14" cy="14" r="3" fill="#FFD166"/>'
        + '<circle cx="46" cy="16" r="2.5" fill="#FF8BB7"/>'
        + '</svg>';
    }
    if (stage === "Married" || stage === "Building a Family") {
      return '<svg width="64" height="54" viewBox="0 0 68 56" fill="none">'
        + '<path d="M34 49 C34 49 14 36 14 23 C14 16 19.5 11 26 11 C29.8 11 32.5 13 34 15.6 C35.5 13 38.2 11 42 11 C48.5 11 54 16 54 23 C54 36 34 49 34 49 Z" fill="#FF6FA3"/>'
        + '<circle cx="24" cy="32" r="9" stroke="#FBBF24" stroke-width="3.6" fill="none"/>'
        + '<circle cx="44" cy="32" r="9" stroke="#F59E0B" stroke-width="3.6" fill="none"/>'
        + '<circle cx="10" cy="14" r="3" fill="#FFD166"/>'
        + '<circle cx="58" cy="14" r="3" fill="#C4B5FD"/>'
        + '</svg>';
    }
    return '<svg width="46" height="46" viewBox="0 0 50 50" fill="none">'
      + '<path d="M25 41 C25 41 9 30 9 19 C9 13 13.8 8.5 19.5 8.5 C22.5 8.5 24.3 10.2 25 12 C25.7 10.2 27.5 8.5 30.5 8.5 C36.2 8.5 41 13 41 19 C41 30 25 41 25 41 Z" fill="#FF6FA3" opacity="0.92"/>'
      + '<path d="M17 15 C15 16.5 14 19 15 21" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" opacity="0.7"/>'
      + '</svg>';
  }

  /* Burst cute hearts & sparkles around an element */
  function spawnHearts(el, count){
    var fx = document.getElementById("fx-layer");
    var rect = el ? el.getBoundingClientRect() : { left: window.innerWidth/2, top: window.innerHeight/2, width: 0, height: 0 };
    var cx = rect.left + rect.width / 2;
    var cy = rect.top + rect.height * 0.35;
    var icons = ["♥", "✨", "♥", "★", "♥"];
    var colors = ["#FF5E99", "#F59E0B", "#A855F7", "#10B981", "#FF85B3"];
    for (var i = 0; i < (count || 8); i++) {
      var p = document.createElement("div");
      p.className = "fx-particle";
      p.textContent = icons[i % icons.length];
      p.style.left = (cx + (Math.random() - 0.5) * 90) + "px";
      p.style.top = (cy + (Math.random() - 0.5) * 40) + "px";
      p.style.color = colors[i % colors.length];
      p.style.setProperty("--dx", ((Math.random() - 0.5) * 140).toFixed(0) + "px");
      p.style.setProperty("--dy", (85 + Math.random() * 90).toFixed(0) + "px");
      p.style.setProperty("--rot", ((Math.random() - 0.5) * 50).toFixed(0) + "deg");
      fx.appendChild(p);
      setTimeout(function(node){ if (node.parentNode) node.parentNode.removeChild(node); }, 1200, p);
    }
  }

  function bounceBoth(target){
    ["char-agent", "char-partner"].forEach(function(id){
      var el = document.getElementById(id);
      if (!el) return;
      el.classList.remove("jump", "tap");
      void el.offsetWidth;
      el.classList.add(el === target ? "tap" : "jump");
    });
  }

  var currentData = null;
  var quipIdx = 0;
  var lastCoupleKey = "";

  function partnerKey(s){
    return String(s.partner || "").toLowerCase();
  }
  function isGrokCouple(s){
    return partnerKey(s) === "gloria" || String(s.agent || "").toLowerCase().indexOf("grok") === 0;
  }
  function personalityQuips(data){
    var s = data.state || {};
    var low = s.mood === "annoyed" || s.mood === "distant" || s.mood === "heartbroken";
    var all = (low && data.partner_low_quips) ? data.partner_low_quips : (data.partner_quips || {});
    var k = partnerKey(s);
    if (all[k]) return all[k].slice();
    if (isGrokCouple(s) && all.gloria) return all.gloria.slice();
    return (data.quips || []).slice();
  }

  function latestWinQuip(data){
    var s = data.state || {};
    var m = data.metrics || {};
    var quips = [];
    var hist = (s.history || []).slice().reverse();
    for (var i = 0; i < hist.length; i++) {
      if (hist[i].note) {
        quips.push(hist[i].note);
        break;
      }
    }
    if (m.token_delta_vs_baseline_pct != null && m.token_delta_vs_baseline_pct < 0) {
      quips.push("Saved " + Math.abs(Math.round(m.token_delta_vs_baseline_pct)) + "% tokens this run! Coffee date?");
    }
    if (s.wins > 0) {
      quips.push(s.wins + " verified wins together & " + (s.streak || 0) + "x streak!");
    }
    if (s.stage === "Building a Family" || (s.family && s.family.length)) {
      quips.push("Look at our tiny helpers bouncing! Best team ever.");
    }
    quips.push(cap(s.agent || "Claude") + " verified before saying done. Instant blush!");
    quips.push("Zero wasted tokens, 100% cozy vibes.");
    // Interleave this partner's AI-Twitter personality quips
    var pq = personalityQuips(data);
    var mixed = [];
    for (var j = 0; j < Math.max(quips.length, pq.length); j++) {
      if (j < pq.length) mixed.push(pq[j]);
      if (j < quips.length) mixed.push(quips[j]);
    }
    return mixed;
  }

  function setBubble(text){
    var b = document.getElementById("speech-bubble");
    if (!b) return;
    b.textContent = text;
    b.style.animation = "none";
    void b.offsetWidth;
    b.style.animation = "";
  }

  function render(data){
    currentData = data;
    var s = data.state || {};
    var m = data.metrics || {};
    var stages = data.stages || [];
    var agentName = cap(s.agent || "claude");
    var partnerName = s.partner || "Claudia";
    var mood = s.mood || "happy";
    var stage = s.stage || "First Date";
    var pal = paletteFor(s.agent);

    /* Mood room warmth */
    var shell = document.getElementById("game-shell");
    shell.classList.remove("mood-warm", "mood-blue");
    if (mood === "ecstatic" || stage === "Married" || stage === "Building a Family") {
      shell.classList.add("mood-warm");
    } else if (mood === "annoyed" || mood === "distant" || mood === "heartbroken") {
      shell.classList.add("mood-blue");
    }

    /* Stage room props */
    var stageNames = stages.map(function(x){ return x.name; });
    var stageIdx = stageNames.indexOf(stage);
    if (stageIdx < 0) stageIdx = 0;
    document.getElementById("prop-coffee").style.display = stageIdx <= 1 ? "" : "none";
    document.getElementById("prop-plant").style.display = stageIdx >= 2 ? "" : "none";
    document.getElementById("prop-lamp").style.display = stageIdx >= 3 ? "" : "none";
    document.getElementById("prop-garland").style.display = stageIdx >= 5 ? "" : "none";

    /* Top HUD: Stage + XP */
    document.getElementById("hud-stage").textContent = stage;
    var xp = s.xp || 0;
    document.getElementById("hud-xp").textContent = xp.toLocaleString() + " XP";
    var curFloor = 0, nextCeil = 50;
    for (var i = 0; i < stages.length; i++) {
      if (xp >= stages[i].xp) {
        curFloor = stages[i].xp;
        nextCeil = stages[i + 1] ? stages[i + 1].xp : stages[i].xp;
      }
    }
    var pct = nextCeil > curFloor ? Math.min(100, Math.max(8, Math.round((xp - curFloor) * 100 / (nextCeil - curFloor)))) : 100;
    document.getElementById("hud-xp-fill").style.width = pct + "%";

    /* Top HUD: Mood */
    document.getElementById("hud-mood").textContent = cap(mood);

    /* Top HUD: Tokens Saved */
    var delta = m.token_delta_vs_baseline_pct;
    var tokText = delta != null ? ((delta > 0 ? "+" : "") + Math.round(delta) + "% tokens") : ((s.wins || 0) + " wins");
    document.getElementById("hud-tokens").textContent = tokText;
    var hookBadge = document.getElementById("hud-hook-badge");
    if (m.hook_scored_turns > 0) {
      hookBadge.style.display = "";
      hookBadge.textContent = "Hook ✓";
    } else {
      hookBadge.style.display = "none";
    }

    /* Characters SVG (only re-render when couple/mood changes to preserve smooth CSS blink) */
    var coupleKey = agentName + "|" + partnerName + "|" + mood + "|" + stage;
    if (coupleKey !== lastCoupleKey) {
      lastCoupleKey = coupleKey;
      document.getElementById("char-agent").innerHTML = buildCharacterSVG({
        uid: "main-a", role: "agent", mood: mood,
        topC: pal.aTop, midC: pal.aMid, botC: pal.aBot, glowC: pal.aGlow
      });
      document.getElementById("char-partner").innerHTML = buildCharacterSVG({
        uid: "main-p", role: "partner", mood: mood,
        topC: pal.pTop, midC: pal.pMid, botC: pal.pBot, glowC: pal.pGlow
      });
      document.getElementById("between-prop").innerHTML = betweenPropSVG(stage);

      /* Populate intro actors with the exact same cute characters */
      document.getElementById("intro-char-agent").innerHTML = buildCharacterSVG({
        uid: "intro-a", role: "agent", mood: "happy",
        topC: pal.aTop, midC: pal.aMid, botC: pal.aBot, glowC: pal.aGlow
      });
      document.getElementById("intro-char-partner").innerHTML = buildCharacterSVG({
        uid: "intro-p", role: "partner", mood: "ecstatic",
        topC: pal.pTop, midC: pal.pMid, botC: pal.pBot, glowC: pal.pGlow
      });
      document.getElementById("intro-agent-name").textContent = agentName;
      document.getElementById("intro-partner-name").textContent = partnerName;
      document.getElementById("intro-kicker").textContent = "How " + agentName + " met " + partnerName;
      var savedNum = (delta != null && delta < 0) ? Math.abs(Math.round(delta)) : 31;
      document.getElementById("intro-badge").innerHTML = "12/12 tests &#10003; &middot; -" + savedNum + "% tokens";
      document.getElementById("intro-bubble-left").textContent = "Saved " + savedNum + "% tokens for our date.";
    }

    /* Nameplate */
    document.getElementById("plate-agent").textContent = agentName;
    document.getElementById("plate-partner").textContent = partnerName;

    /* Initial speech bubble */
    var quips = latestWinQuip(data);
    if (!document.getElementById("speech-bubble").dataset.userClicked) {
      var pq0 = personalityQuips(data);
      var hasNote = (s.history || []).some(function(h){ return !!h.note; });
      document.getElementById("speech-bubble").textContent = (!hasNote && pq0.length) ? pq0[0] : quips[0];
    }

    /* Grok ♥ Gloria potato easter egg */
    var potato = document.getElementById("potato-prop");
    potato.hidden = !isGrokCouple(s);

    /* Baby mini-muñequito helpers */
    var rawHelpers = (s.family || []).concat(s.helpers || []);
    var seen = {}, helpers = [];
    rawHelpers.forEach(function(h){
      var name = typeof h === "string" ? h : (h.name || "helper");
      if (!seen[name]) { seen[name] = true; helpers.push(name); }
    });
    var babiesEl = document.getElementById("babies-row");
    if (helpers.length) {
      babiesEl.style.display = "";
      babiesEl.innerHTML = helpers.slice(0, 3).map(function(name, idx){
        return '<div class="baby-wrap" data-baby="' + esc(name) + '" title="Helper: ' + esc(name) + '">'
          + buildBabySVG(idx, "b" + idx)
          + '<div class="baby-tag">' + esc(name) + '</div>'
          + '</div>';
      }).join("");
      babiesEl.querySelectorAll(".baby-wrap").forEach(function(node){
        node.addEventListener("click", function(){
          spawnHearts(node, 6);
          var bEl = document.getElementById("speech-bubble");
          bEl.dataset.userClicked = "1";
          setBubble('Little helper "' + node.dataset.baby + '" is ready to help!');
        });
      });
    } else {
      babiesEl.style.display = "none";
      babiesEl.innerHTML = "";
    }

    /* Lessons badge & sheet */
    var lessons = data.lessons || [];
    document.getElementById("badge-lessons").textContent = lessons.length;
    document.getElementById("sheet-lessons-count").textContent = lessons.length + (data.archived_lessons ? " (+" + data.archived_lessons + " archived)" : "");
    var lBody = document.getElementById("lessons-body");
    var comp = data.compaction || {};
    var ctxTok = comp.context_tokens != null ? "~" + comp.context_tokens : "<" + (comp.budget || 150);
    var compactHtml = '<div class="compact-card" id="lessons-compaction">'
      + '<div class="compact-tile"><div class="compact-k">Active rules</div><div class="compact-v">' + lessons.length + '</div><div class="compact-s">max ' + (comp.max_active || 20) + ' kept</div></div>'
      + '<div class="compact-tile"><div class="compact-k">Archived</div><div class="compact-v">' + (data.archived_lessons || 0) + '</div><div class="compact-s">older lessons</div></div>'
      + '<div class="compact-tile"><div class="compact-k">Context</div><div class="compact-v">' + esc(ctxTok) + '</div><div class="compact-s">tokens &middot; budget &lt;' + (comp.budget || 150) + '</div></div>'
      + '</div>';
    var lessonItems;
    if (!lessons.length) {
      lessonItems = '<div class="lesson-item"><span class="lesson-num">&#9829;</span><div>No lessons logged yet. Run <code>partner.py lesson "..."</code> to teach your companion a durable rule.</div></div>';
    } else {
      lessonItems = lessons.slice().reverse().map(function(rule, idx){
        return '<div class="lesson-item"><span class="lesson-num">' + (idx + 1) + '</span><div>' + esc(rule) + '</div></div>';
      }).join("");
    }
    var lessonsKey = compactHtml + lessonItems;
    if (lBody.dataset.key !== lessonsKey) {
      lBody.dataset.key = lessonsKey;
      lBody.innerHTML = compactHtml
        + '<div class="sheet-section"><span>Durable self-correction rules</span><span class="sec-note">newest first</span></div>'
        + lessonItems;
    }

    /* Stats sheet */
    var hookShare = m.hook_share_pct != null ? Math.round(m.hook_share_pct) + "%" : "--";
    var verRate = m.hook_verified_rate_pct != null ? Math.round(m.hook_verified_rate_pct) + "%" : "--";
    var avgTok = m.rolling_avg_tokens_per_task != null ? Math.round(m.rolling_avg_tokens_per_task).toLocaleString() : "--";
    var series = data.token_series || [];
    var sparkHtml = "";
    if (series.length > 1) {
      var vals = series.map(function(x){ return x.tokens || 0; });
      var maxV = Math.max.apply(null, vals) || 1;
      var minV = Math.min.apply(null, vals);
      var span = Math.max(1, maxV - minV);
      var pts = series.map(function(x, idx){
        var px = (idx / (series.length - 1)) * 540 + 10;
        var py = 74 - (((x.tokens || 0) - minV) / span) * 58;
        return px.toFixed(1) + "," + py.toFixed(1);
      }).join(" ");
      sparkHtml = '<div class="mini-spark">'
        + '<div class="mini-spark-title"><span>Tokens per turn (last ' + series.length + ' hook turns)</span><span>' + esc(tokText) + '</span></div>'
        + '<svg viewBox="0 0 560 84" width="100%" height="84">'
        + '<polyline fill="none" stroke="#A855F7" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" points="' + pts + '"/>'
        + '</svg></div>';
    }
    function momentLabel(ev){
      if (ev.note) {
        if (ev.type === "spawn-helper") return "Spawned helper \u201c" + String(ev.note).replace(/-/g, " ") + "\u201d";
        if (ev.type === "lesson") return "Lesson: " + ev.note;
        return ev.note;
      }
      var t = ev.type || ev.kind || ev.result || "turn";
      var hook = ev.source === "hook";
      if (t === "win") return hook ? "Hook-verified turn \u00b7 tests passed" : "Verified win";
      if (t === "mistake") return hook ? "Hook-scored turn \u00b7 verification failed" : "Mistake logged";
      return cap(String(t).replace(/[-_]/g, " "));
    }
    var moments = (s.history || []).slice();
    var hookMetrics = (s.metrics || []).filter(function(mm){ return mm.source === "hook"; });
    if (hookMetrics.length && !moments.some(function(ev){ return ev.source === "hook"; })) {
      // Hooks record their scored turns in metrics; lead with the latest hook-verified turns.
      var others = moments.slice(-2);
      moments = hookMetrics.slice(-(6 - others.length)).map(function(mm){
        return { type: mm.result || "win", source: "hook", note: "", at: mm.at, tokens_turn: mm.tokens_turn };
      }).concat(others);
    }
    var recentEvents = moments.slice(-6).reverse().map(function(ev){
      var src = ev.source === "hook" ? '<span class="event-tag">hook</span>' : '<span class="event-tag self">self</span>';
      var tok = ev.tokens_turn ? '<span class="event-tok">' + Number(ev.tokens_turn).toLocaleString() + ' tok</span>' : '';
      return '<div class="event-row"><span>' + esc(momentLabel(ev)) + '</span><span class="event-right">' + tok + src + '</span></div>';
    }).join("");
    document.getElementById("stats-body").innerHTML = ''
      + '<div class="stat-grid">'
      + '  <div class="stat-tile"><div class="stat-k">Hook Verified</div><div class="stat-v">' + esc(hookShare) + '</div><div class="stat-s">' + (m.hook_scored_turns || 0) + ' turns</div></div>'
      + '  <div class="stat-tile"><div class="stat-k">Tests Pass Rate</div><div class="stat-v">' + esc(verRate) + '</div><div class="stat-s">' + (s.wins || 0) + ' wins / ' + (s.mistakes || 0) + ' slips</div></div>'
      + '  <div class="stat-tile"><div class="stat-k">Avg Tokens</div><div class="stat-v">' + esc(avgTok) + '</div><div class="stat-s">streak ' + (s.streak || 0) + 'x</div></div>'
      + '</div>'
      + sparkHtml
      + (recentEvents ? '<div class="sheet-section"><span>Recent Hook Moments</span></div>' + recentEvents : '');
    var sBody = document.getElementById("stats-body");
    var statsHtml = sBody.innerHTML;
    if (sBody.dataset.key === statsHtml) { /* unchanged */ }
    sBody.dataset.key = statsHtml;
    renderTools(data);
    renderSwarm(data);
  }

  /* ---- Tools / Functions sheet ---- */
  var COMMANDS = [
    { id: "gf", title: "Open the Pou room", desc: "Live companion dashboard in your browser.",
      cmd: "gf", icon: "home" },
    { id: "watch", title: "Live terminal status bar", desc: "Blinking mini-Pou panel for a terminal or tmux split pane.",
      cmd: "gf watch", icon: "term" },
    { id: "artifact", title: "Self-contained HTML widget", desc: "Zero-network Swarm artifact for Grok Bot, Claude, ChatGPT or Muse.",
      cmd: "gf artifact --swarm", icon: "box" },
    { id: "lesson", title: "Log a durable lesson", desc: "Turn a mistake into a permanent self-correction rule.",
      cmd: 'partner.py lesson "Run the full test suite before saying done"', icon: "book" },
    { id: "compact", title: "Auto-compact context", desc: "Archive old lessons and keep the partner context under 150 tokens.",
      cmd: "partner.py compact", icon: "zip", run: "compact" },
    { id: "spawn", title: "Spawn a helper", desc: "Building a Family: scaffold a reusable Family Helper micro-skill.",
      cmd: 'partner.py spawn-helper "Check Links"', icon: "baby", run: "spawn-helper" }
  ];
  var CMD_ICONS = {
    home: '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>',
    term: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 9l3 3-3 3"/><path d="M12 15h5"/>',
    box: '<path d="M21 8l-9-5-9 5 9 5 9-5z"/><path d="M3 8v8l9 5 9-5V8"/>',
    book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
    zip: '<path d="M4 7l8-4 8 4v10l-8 4-8-4z"/><path d="M12 3v6"/><path d="M9 12h6"/>',
    baby: '<circle cx="12" cy="12" r="8"/><circle cx="9.5" cy="11" r="1"/><circle cx="14.5" cy="11" r="1"/><path d="M9.5 15c1.5 1.2 3.5 1.2 5 0"/>'
  };
  var isLiveServer = false;
  var toolsBuilt = false;

  function copyText(text, btn){
    function done(ok){
      var old = btn.getAttribute("data-label") || btn.innerHTML;
      btn.setAttribute("data-label", old);
      btn.classList.toggle("done", ok);
      btn.textContent = ok ? "Copied" : "Select & copy";
      setTimeout(function(){ btn.innerHTML = old; btn.classList.remove("done"); }, 1600);
    }
    function fallback(){
      var ok = false;
      try {
        var ta = document.createElement("textarea");
        ta.value = text; ta.setAttribute("readonly", "");
        ta.style.position = "fixed"; ta.style.opacity = "0";
        document.body.appendChild(ta); ta.select();
        ok = document.execCommand("copy");
        document.body.removeChild(ta);
      } catch (e) { ok = false; }
      done(ok);
    }
    if (navigator.clipboard && navigator.clipboard.writeText && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function(){ done(true); }, fallback);
    } else {
      fallback();
    }
  }

  function runAction(action, card){
    var out = card.querySelector(".cmd-output");
    out.classList.add("show");
    if (!isLiveServer) {
      out.textContent = action === "compact"
        ? "Preview (artifact mode): run  partner.py compact  in your terminal to archive old lessons and keep context under 150 tokens."
        : "Preview (artifact mode): run  partner.py spawn-helper \"Check Links\"  in your terminal to scaffold a Family Helper micro-skill.";
      return;
    }
    out.textContent = "Running\u2026";
    fetch("/api/action", { method: "POST", headers: { "Content-Type": "application/json" },
                           body: JSON.stringify({ action: action }) })
      .then(function(r){ return r.json(); })
      .then(function(d){ out.textContent = d.output || d.error || "Done."; })
      .catch(function(){ out.textContent = "Could not reach the local dashboard server."; });
  }

  function renderTools(data){
    var info = data.platforms || {};
    var plats = info.platforms || [];
    isLiveServer = !embedded;
    var connected = plats.filter(function(p){ return p.status === "connected" || p.status === "skill" || p.status === "builtin"; }).length;
    var badge = document.getElementById("badge-tools");
    if (badge) badge.textContent = connected + "/" + (plats.length || 6);
    var mode = document.getElementById("tools-mode");
    if (mode) {
      mode.textContent = isLiveServer ? "Live \u00b7 local detection" : "Snapshot \u00b7 artifact";
      mode.classList.toggle("live", isLiveServer);
    }
    var body = document.getElementById("tools-body");
    if (!body) return;
    var key = JSON.stringify(plats) + "|" + isLiveServer;
    if (body.dataset.key === key) return;
    body.dataset.key = key;

    var platHtml = plats.map(function(p){
      var wired = p.wired || [];
      var chips = (p.events || []).map(function(ev){
        return '<span class="event-chip' + (wired.indexOf(ev) >= 0 ? " on" : "") + '">' + esc(ev) + '</span>';
      }).join("");
      return '<div class="platform-card" data-platform="' + esc(p.id) + '" data-status="' + esc(p.status) + '">'
        + '<div class="platform-top"><span class="platform-name"><span class="platform-dot ' + esc(p.status) + '"></span>' + esc(p.name) + '</span>'
        + '<span class="status-pill ' + esc(p.status) + '">' + esc(p.label) + '</span></div>'
        + '<div class="platform-couple">' + esc(p.couple || "") + '</div>'
        + '<div class="event-chips">' + chips + '</div>'
        + '</div>';
    }).join("");

    var cmdHtml = COMMANDS.map(function(c){
      return '<div class="cmd-card" data-cmd="' + esc(c.id) + '">'
        + '<div class="cmd-icon"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + (CMD_ICONS[c.icon] || "") + '</svg></div>'
        + '<div class="cmd-main">'
        +   '<div class="cmd-title"><span>' + esc(c.title) + '</span><code class="cmd-code">' + esc(c.cmd) + '</code></div>'
        +   '<div class="cmd-desc">' + esc(c.desc) + '</div>'
        +   '<div class="cmd-output" aria-live="polite"></div>'
        + '</div>'
        + '<div class="cmd-actions">'
        +   (c.run && isLiveServer ? '<button class="cmd-btn run" type="button" data-run="' + esc(c.run) + '">Run</button>' : '')
        +   '<button class="cmd-btn copy" type="button" data-copy="' + esc(c.cmd) + '">Copy</button>'
        + '</div>'
        + '</div>';
    }).join("");

    body.innerHTML = '<div class="sheet-section"><span>Connected platforms &amp; hooks</span><span class="sec-note">'
      + (isLiveServer ? "detected from your local hook files" : "status at export time") + '</span></div>'
      + '<div class="platform-grid">' + platHtml + '</div>'
      + '<div class="sheet-section"><span>Core functions &amp; quick commands</span><span class="sec-note">one-click copy</span></div>'
      + '<div class="cmd-list">' + cmdHtml + '</div>'
      + '<div class="tools-foot">Hooks score every turn automatically \u00b7 install them with <code>install.sh --all --hooks</code></div>';

    body.querySelectorAll("[data-copy]").forEach(function(btn){
      btn.addEventListener("click", function(){ copyText(btn.getAttribute("data-copy"), btn); });
    });
    body.querySelectorAll("[data-run]").forEach(function(btn){
      btn.addEventListener("click", function(){ runAction(btn.getAttribute("data-run"), btn.closest(".cmd-card")); });
    });
    toolsBuilt = true;
  }

  /* Interactive handlers */
  function celebrate(targetEl){
    clearJealous();
    bounceBoth(targetEl);
    spawnHearts(targetEl || document.getElementById("characters-stage"), 10);
    if (currentData) {
      var quips = latestWinQuip(currentData);
      quipIdx = (quipIdx + 1) % quips.length;
      var b = document.getElementById("speech-bubble");
      b.dataset.userClicked = "1";
      setBubble(quips[quipIdx]);
    }
  }
  document.getElementById("char-agent").addEventListener("click", function(){ celebrate(this); });
  document.getElementById("char-partner").addEventListener("click", function(){ celebrate(this); });
  document.getElementById("btn-pet").addEventListener("click", function(){ celebrate(document.getElementById("characters-stage")); });


  /* ---- Potato easter egg (Grok ♥ Gloria) ---- */
  var jealousTimer = null;
  function clearJealous(){
    var pEl = document.getElementById("char-partner");
    if (pEl) pEl.classList.remove("jealous");
    var b = document.getElementById("speech-bubble");
    if (b) b.classList.remove("egg");
    if (jealousTimer) { clearTimeout(jealousTimer); jealousTimer = null; }
  }
  function potatoJealous(){
    var s = (currentData && currentData.state) || {};
    if (!isGrokCouple(s)) return;
    var prop = document.getElementById("potato-prop");
    prop.classList.remove("wiggle"); void prop.offsetWidth; prop.classList.add("wiggle");
    var pEl = document.getElementById("char-partner");
    pEl.classList.add("jealous");
    var aEl = document.getElementById("char-agent");
    aEl.classList.remove("jump", "tap"); void aEl.offsetWidth; aEl.classList.add("tap");
    gazeOverride = { until: Date.now() + 4200, ax: -4.5, ay: 3.2, px: -5.2, py: 3.4 };
    spawnHearts(prop, 5);
    var b = document.getElementById("speech-bubble");
    b.dataset.userClicked = "1";
    b.classList.add("egg");
    setBubble("Wait\u2026 who is Potato?? \uD83E\uDD54");
    if (jealousTimer) clearTimeout(jealousTimer);
    jealousTimer = setTimeout(function(){ clearJealous(); }, 4600);
  }
  document.getElementById("potato-prop").addEventListener("click", potatoJealous);

  /* ---- Live cursor eye-tracking + idle affectionate glance + parallax ---- */
  var gazeOverride = null;
  var pointer = { x: null, y: null, last: 0 };
  var gazeCur = { ax: 0, ay: 0, px: 0, py: 0 };
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function onPointer(e){
    pointer.x = e.clientX; pointer.y = e.clientY; pointer.last = Date.now();
  }
  window.addEventListener("mousemove", onPointer, { passive: true });
  window.addEventListener("touchmove", function(e){ if (e.touches && e.touches[0]) onPointer(e.touches[0]); }, { passive: true });
  window.addEventListener("mouseleave", function(){ pointer.last = 0; });

  function eyeTarget(el, towardEl, idle){
    var r = el.getBoundingClientRect();
    var cx = r.left + r.width / 2, cy = r.top + r.height * 0.52;
    if (idle || pointer.x == null) {
      var o = towardEl.getBoundingClientRect();
      var ox = o.left + o.width / 2;
      return { x: ox > cx ? 3.2 : -3.2, y: 0.6 };
    }
    var dx = pointer.x - cx, dy = pointer.y - cy;
    var d = Math.sqrt(dx * dx + dy * dy) || 1;
    var mag = Math.min(5.2, d / 38);
    return { x: dx / d * mag, y: dy / d * mag * 0.8 };
  }
  function applyGaze(el, x, y){
    var dots = el.querySelectorAll(".gaze-dot");
    for (var i = 0; i < dots.length; i++) {
      dots[i].setAttribute("transform", "translate(" + x.toFixed(2) + " " + y.toFixed(2) + ")");
    }
  }
  function immersionTick(){
    var aEl = document.getElementById("char-agent");
    var pEl = document.getElementById("char-partner");
    if (aEl && pEl && aEl.firstChild) {
      var now = Date.now();
      var idle = !pointer.last || (now - pointer.last > 3200);
      var ta, tp;
      if (gazeOverride && now < gazeOverride.until) {
        ta = { x: gazeOverride.ax, y: gazeOverride.ay };
        tp = { x: gazeOverride.px, y: gazeOverride.py };
      } else {
        ta = eyeTarget(aEl, pEl, idle);
        tp = eyeTarget(pEl, aEl, idle);
      }
      var k = 0.16;
      gazeCur.ax += (ta.x - gazeCur.ax) * k; gazeCur.ay += (ta.y - gazeCur.ay) * k;
      gazeCur.px += (tp.x - gazeCur.px) * k; gazeCur.py += (tp.y - gazeCur.py) * k;
      applyGaze(aEl, gazeCur.ax, gazeCur.ay);
      applyGaze(pEl, gazeCur.px, gazeCur.py);

      if (!reduceMotion) {
        var nx = pointer.x == null ? 0 : (pointer.x / window.innerWidth - 0.5);
        var ny = pointer.y == null ? 0 : (pointer.y / window.innerHeight - 0.5);
        var light = document.querySelector(".parallax-light");
        var amb = document.querySelector(".ambient-layer");
        if (light) light.style.transform = "translate(" + (-nx * 26).toFixed(1) + "px," + (-ny * 16).toFixed(1) + "px)";
        if (amb) amb.style.transform = "translate(" + (nx * 14).toFixed(1) + "px," + (ny * 10).toFixed(1) + "px)";
      }
    }
    window.requestAnimationFrame(immersionTick);
  }
  if (window.requestAnimationFrame) window.requestAnimationFrame(immersionTick);

  /* Slide-up modals */
  var SHEET_BUTTONS = { "sheet-lessons": "btn-lessons", "sheet-stats": "btn-stats", "sheet-tools": "btn-tools" };
  function syncSheetButtons(){
    Object.keys(SHEET_BUTTONS).forEach(function(id){
      var open = document.getElementById(id).classList.contains("open");
      document.getElementById(SHEET_BUTTONS[id]).classList.toggle("active-sheet", open);
    });
  }
  function openSheet(id){
    document.querySelectorAll(".sheet-backdrop.open").forEach(function(bg){ if (bg.id !== id) bg.classList.remove("open"); });
    var body = document.querySelector("#" + id + " .sheet-body");
    if (body) { body.style.animation = "none"; void body.offsetWidth; body.style.animation = ""; }
    document.getElementById(id).classList.add("open");
    syncSheetButtons();
  }
  function closeSheet(id){ document.getElementById(id).classList.remove("open"); syncSheetButtons(); }
  document.getElementById("btn-lessons").addEventListener("click", function(){ openSheet("sheet-lessons"); });
  document.getElementById("btn-stats").addEventListener("click", function(){ openSheet("sheet-stats"); });
  document.getElementById("btn-tools").addEventListener("click", function(){ openSheet("sheet-tools"); });
  document.addEventListener("keydown", function(e){
    if (e.key === "Escape") {
      document.querySelectorAll(".sheet-backdrop.open").forEach(function(bg){ bg.classList.remove("open"); });
      syncSheetButtons();
    }
  });
  document.querySelectorAll("[data-close]").forEach(function(btn){
    btn.addEventListener("click", function(){ closeSheet(btn.getAttribute("data-close")); });
  });
  document.querySelectorAll(".sheet-backdrop").forEach(function(bg){
    bg.addEventListener("click", function(e){ if (e.target === bg) { bg.classList.remove("open"); syncSheetButtons(); } });
  });

  /* Cutscene player */
  var introTimers = [];
  function clearIntroTimers(){
    introTimers.forEach(clearTimeout);
    introTimers = [];
  }
  function closeIntro(){
    clearIntroTimers();
    var ov = document.getElementById("intro-overlay");
    ov.classList.remove("active", "b1", "b2", "b3");
  }
  function playIntro(holdPeak){
    clearIntroTimers();
    var ov = document.getElementById("intro-overlay");
    ov.classList.remove("b1", "b2", "b3");
    ov.classList.add("active");
    if (holdPeak) {
      ov.classList.add("b1", "b2", "b3");
      return;
    }
    introTimers.push(setTimeout(function(){ ov.classList.add("b1"); }, 120));
    introTimers.push(setTimeout(function(){ ov.classList.add("b2"); }, 1100));
    introTimers.push(setTimeout(function(){
      ov.classList.add("b3");
      spawnHearts(document.getElementById("intro-burst"), 12);
    }, 2100));
    introTimers.push(setTimeout(closeIntro, 6800));
  }

  document.getElementById("btn-skip").addEventListener("click", closeIntro);
  document.getElementById("btn-enter-room").addEventListener("click", closeIntro);
  document.getElementById("btn-replay").addEventListener("click", function(){ playIntro(false); });

  /* Swarm Neighborhood view switcher */
  var activeView = "couple";
  function setView(mode){
    activeView = mode === "swarm" ? "swarm" : "couple";
    var isSwarm = activeView === "swarm";
    document.getElementById("swarm-area").classList.toggle("active", isSwarm);
    document.getElementById("couple-stage").style.display = isSwarm ? "none" : "";
    document.getElementById("tab-couple").classList.toggle("active", !isSwarm);
    document.getElementById("tab-swarm").classList.toggle("active", isSwarm);
    document.getElementById("tab-couple").setAttribute("aria-selected", String(!isSwarm));
    document.getElementById("tab-swarm").setAttribute("aria-selected", String(isSwarm));
    document.getElementById("game-shell").classList.toggle("swarm-mode", isSwarm);
  }
  document.getElementById("tab-couple").addEventListener("click", function(){ setView("couple"); });
  document.getElementById("tab-swarm").addEventListener("click", function(){ setView("swarm"); });

  function renderSwarm(data){
    var sw = data.swarm || { couples: [], summary: {} };
    var couples = sw.couples || [];
    var s = data.state || {};
    if (!couples.length && s.agent) {
      var m = data.metrics || {};
      couples = [{
        slug: String(s.agent).toLowerCase(),
        agent: s.agent,
        partner: s.partner || "Claudia",
        stage: s.stage || "First Date",
        xp: s.xp || 0,
        mood: s.mood || "happy",
        token_delta_pct: m.token_delta_vs_baseline_pct,
        family_count: (s.family || []).length + (s.helpers || []).length
      }];
    }
    document.getElementById("swarm-count").textContent = couples.length;
    var sum = sw.summary || {};
    var totXp = sum.total_xp != null ? sum.total_xp : couples.reduce(function(a,c){ return a + (c.xp||0); }, 0);
    var avgTok = sum.avg_token_delta_pct != null
      ? (sum.avg_token_delta_pct <= 0 ? Math.abs(Math.round(sum.avg_token_delta_pct)) + "% avg tokens saved" : "+" + Math.round(sum.avg_token_delta_pct) + "% tokens")
      : "ready for telemetry";
    document.getElementById("swarm-banner").innerHTML = ''
      + '<span><strong>' + couples.length + '</strong> active couple' + (couples.length === 1 ? '' : 's') + '</span>'
      + '<span>&middot;</span>'
      + '<span><strong>' + Number(totXp).toLocaleString() + '</strong> combined XP</span>'
      + '<span>&middot;</span>'
      + '<span><strong>' + esc(avgTok) + '</strong></span>';

    var grid = document.getElementById("swarm-grid");
    grid.innerHTML = couples.map(function(c, idx){
      var pal = paletteFor(c.agent);
      var aSvg = buildCharacterSVG({ uid: "swa" + idx, role: "agent", mood: c.mood || "happy", topC: pal.aTop, midC: pal.aMid, botC: pal.aBot, glowC: pal.aGlow });
      var pSvg = buildCharacterSVG({ uid: "swp" + idx, role: "partner", mood: c.mood || "happy", topC: pal.pTop, midC: pal.pMid, botC: pal.pBot, glowC: pal.pGlow });
      var tokChip = c.token_delta_pct != null
        ? '<span class="swarm-chip good">' + (c.token_delta_pct > 0 ? '+' : '') + Math.round(c.token_delta_pct) + '% tok</span>'
        : '';
      var babies = '';
      for (var bi = 0; bi < Math.min(3, c.family_count || 0); bi++) babies += buildBabySVG(bi + idx, "swb" + idx + "_" + bi);
      return '<div class="swarm-card" data-idx="' + idx + '">'
        + '<div class="swarm-duo">' + aSvg + pSvg + (babies ? '<span class="swarm-babies" title="' + c.family_count + ' helper(s)">' + babies + '</span>' : '') + '</div>'
        + '<div class="swarm-names">' + esc(cap(c.agent)) + ' <span class="hrt">&#9829;</span> ' + esc(c.partner) + '</div>'
        + '<div class="swarm-meta">'
        + '  <span class="swarm-chip">' + esc(c.stage) + '</span>'
        + '  <span class="swarm-chip">' + Number(c.xp || 0).toLocaleString() + ' XP</span>'
        + '  <span class="swarm-chip">' + esc(cap(c.mood || "happy")) + '</span>'
        + tokChip
        + '</div>'
        + '</div>';
    }).join("");

    grid.querySelectorAll(".swarm-card").forEach(function(card){
      card.addEventListener("click", function(){
        var c = couples[Number(card.dataset.idx)];
        if (!c || !currentData) return;
        var cloned = JSON.parse(JSON.stringify(currentData));
        cloned.state = Object.assign({}, cloned.state, {
          agent: c.agent, partner: c.partner, stage: c.stage, xp: c.xp, mood: c.mood
        });
        if (c.token_delta_pct != null) {
          cloned.metrics = Object.assign({}, cloned.metrics, { token_delta_vs_baseline_pct: c.token_delta_pct });
        }
        render(cloned);
        setView("couple");
      });
    });

    var helpers = [], seenHelper = {};
    (sum.shared_helpers || []).forEach(function(h){
      var k = String(h.slug || h.name || "helper").toLowerCase();
      if (!seenHelper[k]) { seenHelper[k] = true; helpers.push(h); }
    });
    var hEl = document.getElementById("swarm-helpers");
    if (helpers.length) {
      hEl.innerHTML = '<span style="font-size:12px;font-weight:900;color:var(--ink-muted);text-transform:uppercase;letter-spacing:0.06em;">Shared Family Helpers:</span>'
        + helpers.map(function(h){ return '<span class="swarm-helper-pill">&#10024; ' + esc(h.name || h.slug || "helper") + '</span>'; }).join("");
    } else {
      hEl.innerHTML = "";
    }
  }

  /* Boot: snapshot vs live server */
  var params = new URLSearchParams(window.location.search);
  var forceIntro = params.get("intro");
  var forceView = params.get("view") || (window.location.hash === "#swarm" ? "swarm" : null);
  var forceEgg = params.get("egg");
  var forceSheet = params.get("sheet");
  var forceSay = params.get("say");
  function maybeSheet(){
    if (forceSheet && document.getElementById("sheet-" + forceSheet)) openSheet("sheet-" + forceSheet);
    if (forceSay) {
      var b = document.getElementById("speech-bubble");
      b.dataset.userClicked = "1";
      setBubble(forceSay);
    }
  }
  function maybeEgg(){ if (forceEgg === "potato") setTimeout(potatoJealous, 60); }

  if (embedded) {
    document.getElementById("live-dot").classList.add("snap");
    document.getElementById("live-text").textContent = "Snapshot";
    render(embedded);
    if (forceView === "swarm" || embedded.initial_view === "swarm") setView("swarm");
    maybeEgg();
    maybeSheet();
    if (forceIntro === "1") playIntro(false);
    else if (forceIntro === "hold") playIntro(true);
  } else {
    var first = true;
    function poll(){
      fetch("/api/state", { cache: "no-store" })
        .then(function(r){ return r.json(); })
        .then(function(d){
          render(d);
          if (first) { maybeEgg(); maybeSheet(); }
          if (first) {
            first = false;
            if (forceView === "swarm" || d.initial_view === "swarm") setView("swarm");
            if (forceIntro === "hold") {
              playIntro(true);
            } else if (forceIntro !== "0" && (forceIntro === "1" || !sessionStorage.getItem("ag_intro_seen"))) {
              sessionStorage.setItem("ag_intro_seen", "1");
              playIntro(false);
            }
          }
        })
        .catch(function(){});
    }
    poll();
    setInterval(poll, 2000);
  }
})();
</script>
</body>
</html>
'''


if __name__ == "__main__":
    sys.exit(main())
