#!/usr/bin/env python3
"""dashboard.py - local visual dashboard for agent-girlfriend v2.

  dashboard.py [--dir PROJECT] [--port 4242] [--no-open]
  dashboard.py --export dashboard.html [--dir PROJECT]

Serves a cinematic "How They Met" intro and a live relationship dashboard on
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
    def __init__(self, d):
        self.dir = d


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
                elif line.startswith("- ") and "lessons-archive" not in path and path.endswith("lessons-archive.md"):
                    rules.append(line[2:])
    return rules


def collect(project_dir=None):
    base = resolve_dir(project_dir)
    args = _Args(base)
    state = None
    sp = partner.state_path(args)
    if os.path.exists(sp):
        try:
            with open(sp, "r", encoding="utf-8") as fh:
                state = partner.migrate(json.load(fh))
        except Exception:
            state = None
    if state is None:
        state = {"agent": "claude", "partner": "Claudia", "xp": 0, "stage": "First Date", "mood": "happy",
                 "streak": 0, "tasks": 0, "wins": 0, "mistakes": 0, "events_seen": [], "history": [],
                 "metrics": [], "family": [], "helpers": [], "vows": [], "missing": True}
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
    return {"state": state, "metrics": metrics, "token_series": series, "lessons": lessons[-20:],
            "archived_lessons": archived, "sessions": sessions[-5:], "state_path": sp,
            "stages": [{"xp": t, "name": n} for t, n in partner.STAGES]}


def render_html(payload):
    data = json.dumps(payload, ensure_ascii=False).replace("</", "\u003c/") if payload is not None else "null"
    return TEMPLATE.replace("__DATA__", data)


class Handler(BaseHTTPRequestHandler):
    project_dir = None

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
            self._send(200, json.dumps(collect(self.project_dir), ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/healthz":
            self._send(200, "ok", "text/plain; charset=utf-8")
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def log_message(self, fmt, *args):
        pass


def make_server(project_dir=None, port=DEFAULT_PORT):
    handler = type("AGHandler", (Handler,), {"project_dir": project_dir})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def export(path, project_dir=None):
    html = render_html(collect(project_dir))
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return path


def serve(project_dir=None, port=DEFAULT_PORT, open_browser=True):
    try:
        httpd = make_server(project_dir, port)
    except OSError as exc:
        print("Could not bind 127.0.0.1:{0} ({1}). Try --port <other>.".format(port, exc))
        return 1
    url = "http://127.0.0.1:{0}/".format(httpd.server_address[1])
    print("agent-girlfriend dashboard: " + url + "  (Ctrl+C to stop)")
    print("Reading state from: " + partner.state_path(_Args(resolve_dir(project_dir))))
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
    ap = argparse.ArgumentParser(prog="dashboard.py", description="agent-girlfriend visual dashboard")
    ap.add_argument("--dir", help="project directory holding .agent-girlfriend/")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-open", action="store_true", help="do not open a browser")
    ap.add_argument("--export", metavar="PATH", help="write a standalone HTML snapshot and exit")
    a = ap.parse_args(argv)
    if a.export:
        print("Exported dashboard snapshot: " + export(a.export, a.dir))
        return 0
    return serve(a.dir, a.port, not a.no_open)


TEMPLATE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>agent-girlfriend</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
:root{
  --bg:#09090B;
  --surface:rgba(255,255,255,0.035);
  --surface-hover:rgba(255,255,255,0.055);
  --border:rgba(255,255,255,0.08);
  --border-strong:rgba(255,255,255,0.14);
  --text:#F5F5F7;
  --muted:#86868B;
  --dim:#515154;
  --blue:#0A84FF;
  --green:#30D158;
  --rose:#FF375F;
  --amber:#FF9F0A;
  --radius:22px;
  --font:-apple-system,BlinkMacSystemFont,"Inter","SF Pro Display","Segoe UI",Roboto,sans-serif;
  --mono:ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace;
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{
  background:var(--bg);
  color:var(--text);
  font-family:var(--font);
  -webkit-font-smoothing:antialiased;
  -moz-osx-font-smoothing:grayscale;
  text-rendering:optimizeLegibility;
  min-height:100vh;
  overflow-x:hidden;
}
body::before{
  content:"";
  position:fixed;
  inset:0;
  pointer-events:none;
  z-index:0;
  background:
    radial-gradient(900px 520px at 18% -10%, rgba(10,132,255,0.11), transparent 62%),
    radial-gradient(760px 460px at 84% -6%, rgba(255,55,95,0.08), transparent 60%),
    radial-gradient(640px 420px at 50% 108%, rgba(48,209,88,0.045), transparent 65%);
}
.tnum{font-variant-numeric:tabular-nums}

/* ── Cinematic Keynote Intro Overlay ── */
#intro{
  position:fixed;
  inset:0;
  z-index:100;
  background:#050507;
  display:flex;
  flex-direction:column;
  align-items:center;
  justify-content:center;
  overflow:hidden;
  clip-path:circle(150% at 50% 50%);
  transition:clip-path 0.85s cubic-bezier(0.76,0,0.24,1), opacity 0.65s ease;
}
#intro.closing{
  clip-path:circle(0% at 50% 50%);
  opacity:0;
  pointer-events:none;
}
#intro.hidden{display:none}
.intro-bg-glow{
  position:absolute;
  width:920px;
  height:520px;
  border-radius:50%;
  background:radial-gradient(ellipse at center, rgba(10,132,255,0.14), rgba(255,55,95,0.08) 45%, transparent 72%);
  filter:blur(60px);
  opacity:0.75;
  pointer-events:none;
}
.intro-skip{
  position:absolute;
  top:28px;
  right:32px;
  z-index:10;
  background:rgba(255,255,255,0.06);
  border:1px solid rgba(255,255,255,0.12);
  color:var(--muted);
  font-family:var(--font);
  font-size:13px;
  font-weight:500;
  padding:8px 18px;
  border-radius:999px;
  cursor:pointer;
  backdrop-filter:blur(16px);
  transition:color 0.2s, background 0.2s, border-color 0.2s;
}
.intro-skip:hover{
  color:var(--text);
  background:rgba(255,255,255,0.11);
  border-color:rgba(255,255,255,0.22);
}
.intro-stage{
  position:relative;
  width:min(760px, 90vw);
  height:220px;
  display:flex;
  align-items:center;
  justify-content:center;
  margin-bottom:28px;
}
.intro-trails{
  position:absolute;
  inset:0;
  width:100%;
  height:100%;
  pointer-events:none;
}
.orb{
  position:absolute;
  width:116px;
  height:116px;
  border-radius:50%;
  transition:transform 1.35s cubic-bezier(0.16,1,0.3,1), opacity 0.8s ease;
}
.orb-agent{
  background:
    radial-gradient(circle at 32% 28%, rgba(255,255,255,0.72), rgba(100,210,255,0.42) 26%, rgba(10,132,255,0.88) 62%, rgba(10,70,180,0.92) 100%);
  box-shadow:
    0 0 64px rgba(10,132,255,0.48),
    0 0 120px rgba(10,132,255,0.22),
    inset 0 2px 10px rgba(255,255,255,0.55),
    inset 0 -10px 22px rgba(0,24,80,0.55);
  transform:translateX(-175px) scale(0.88);
}
.orb-partner{
  background:
    radial-gradient(circle at 34% 28%, rgba(255,255,255,0.72), rgba(255,159,178,0.46) 28%, rgba(255,55,95,0.88) 64%, rgba(158,18,54,0.92) 100%);
  box-shadow:
    0 0 64px rgba(255,55,95,0.44),
    0 0 120px rgba(255,55,95,0.2),
    inset 0 2px 10px rgba(255,255,255,0.55),
    inset 0 -10px 22px rgba(80,0,28,0.55);
  transform:translateX(175px) scale(0.88);
}
#intro.step-1 .orb-agent{transform:translateX(-92px) scale(0.96)}
#intro.step-1 .orb-partner{transform:translateX(92px) scale(0.96)}
#intro.step-2 .orb-agent{transform:translateX(-34px) scale(1.04)}
#intro.step-2 .orb-partner{transform:translateX(34px) scale(1.04)}
#intro.step-3 .orb-agent{transform:translateX(-22px) scale(1.08)}
#intro.step-3 .orb-partner{transform:translateX(22px) scale(1.08)}

.intro-copy{
  position:relative;
  z-index:2;
  text-align:center;
  max-width:720px;
  padding:0 24px;
  min-height:132px;
}
.intro-eyebrow{
  font-size:12px;
  font-weight:600;
  letter-spacing:0.14em;
  text-transform:uppercase;
  color:var(--blue);
  margin-bottom:14px;
  opacity:0;
  filter:blur(8px);
  transform:translateY(8px);
  transition:opacity 0.6s ease, filter 0.6s ease, transform 0.6s cubic-bezier(0.16,1,0.3,1);
}
.intro-headline{
  font-size:clamp(30px, 4.6vw, 52px);
  font-weight:700;
  letter-spacing:-0.038em;
  line-height:1.08;
  color:var(--text);
  margin-bottom:14px;
  opacity:0;
  filter:blur(12px);
  transform:translateY(14px);
  transition:opacity 0.7s ease, filter 0.7s ease, transform 0.7s cubic-bezier(0.16,1,0.3,1);
}
.intro-sub{
  font-size:17px;
  font-weight:400;
  letter-spacing:-0.01em;
  color:var(--muted);
  opacity:0;
  filter:blur(8px);
  transform:translateY(10px);
  transition:opacity 0.7s ease 0.08s, filter 0.7s ease 0.08s, transform 0.7s cubic-bezier(0.16,1,0.3,1) 0.08s;
}
.intro-copy.in .intro-eyebrow,
.intro-copy.in .intro-headline,
.intro-copy.in .intro-sub{
  opacity:1;
  filter:blur(0);
  transform:translateY(0);
}
.intro-dots{
  display:flex;
  gap:8px;
  margin-top:34px;
}
.intro-dot{
  width:6px;
  height:6px;
  border-radius:999px;
  background:rgba(255,255,255,0.18);
  transition:width 0.35s cubic-bezier(0.16,1,0.3,1), background 0.35s ease;
}
.intro-dot.on{
  width:24px;
  background:var(--text);
}

/* ── Main Dashboard Layout ── */
.shell{
  position:relative;
  z-index:1;
  max-width:1240px;
  margin:0 auto;
  padding:28px 32px 64px;
}
.topbar{
  display:flex;
  align-items:center;
  justify-content:space-between;
  margin-bottom:28px;
}
.brand{
  display:flex;
  align-items:center;
  gap:12px;
}
.brand-mark{
  width:28px;
  height:28px;
  position:relative;
  display:flex;
  align-items:center;
  justify-content:center;
}
.brand-mark i{
  position:absolute;
  width:15px;
  height:15px;
  border-radius:50%;
}
.brand-mark i:first-child{
  left:1px;
  background:radial-gradient(circle at 35% 30%, #99D5FF, #0A84FF 65%);
  box-shadow:0 0 14px rgba(10,132,255,0.55);
}
.brand-mark i:last-child{
  right:1px;
  background:radial-gradient(circle at 35% 30%, #FFA3B5, #FF375F 65%);
  box-shadow:0 0 14px rgba(255,55,95,0.5);
  mix-blend-mode:screen;
}
.brand-name{
  font-size:15px;
  font-weight:600;
  letter-spacing:-0.02em;
  color:var(--text);
}
.brand-ver{
  font-size:11px;
  font-weight:500;
  color:var(--muted);
  padding:2px 8px;
  border-radius:999px;
  background:rgba(255,255,255,0.05);
  border:1px solid var(--border);
}
.topbar-right{
  display:flex;
  align-items:center;
  gap:12px;
}
.live-pill{
  display:inline-flex;
  align-items:center;
  gap:7px;
  font-size:12px;
  font-weight:500;
  color:var(--muted);
  padding:7px 13px;
  border-radius:999px;
  background:var(--surface);
  border:1px solid var(--border);
}
.live-dot{
  width:7px;
  height:7px;
  border-radius:50%;
  background:var(--green);
  box-shadow:0 0 10px rgba(48,209,88,0.75);
}
.live-dot.snap{
  background:var(--blue);
  box-shadow:0 0 10px rgba(10,132,255,0.65);
}
.btn-ghost{
  appearance:none;
  background:var(--surface);
  border:1px solid var(--border);
  color:var(--text);
  font-family:var(--font);
  font-size:12.5px;
  font-weight:500;
  padding:7px 15px;
  border-radius:999px;
  cursor:pointer;
  transition:background 0.2s, border-color 0.2s, transform 0.15s;
}
.btn-ghost:hover{
  background:var(--surface-hover);
  border-color:var(--border-strong);
}

/* ── Glass Cards ── */
.card{
  background:var(--surface);
  border:1px solid var(--border);
  border-radius:var(--radius);
  backdrop-filter:blur(24px) saturate(140%);
  -webkit-backdrop-filter:blur(24px) saturate(140%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.06), 0 20px 50px rgba(0,0,0,0.35);
  padding:26px 28px;
}
.card-label{
  font-size:12px;
  font-weight:600;
  letter-spacing:0.06em;
  text-transform:uppercase;
  color:var(--muted);
  margin-bottom:16px;
  display:flex;
  align-items:center;
  justify-content:space-between;
}
.card-label span.sub{
  font-weight:500;
  letter-spacing:0;
  text-transform:none;
  color:var(--dim);
  font-size:12px;
}

/* ── Hero Card ── */
.hero{
  display:grid;
  grid-template-columns:1.15fr 1fr;
  gap:32px;
  align-items:center;
  margin-bottom:18px;
  padding:30px 34px;
}
.couple-row{
  display:flex;
  align-items:center;
  gap:24px;
}
.emblem{
  position:relative;
  width:96px;
  height:68px;
  flex:0 0 auto;
}
.emblem-orb{
  position:absolute;
  top:6px;
  width:56px;
  height:56px;
  border-radius:50%;
  animation:breathe 5.5s ease-in-out infinite;
}
.emblem-orb.a{
  left:2px;
  background:radial-gradient(circle at 32% 28%, rgba(255,255,255,0.75), rgba(100,210,255,0.4) 28%, rgba(10,132,255,0.92) 66%, rgba(8,64,170,0.95));
  box-shadow:0 0 34px rgba(10,132,255,0.42), inset 0 1px 6px rgba(255,255,255,0.5);
}
.emblem-orb.b{
  right:2px;
  background:radial-gradient(circle at 34% 28%, rgba(255,255,255,0.75), rgba(255,158,176,0.42) 28%, rgba(255,55,95,0.92) 66%, rgba(154,18,52,0.95));
  box-shadow:0 0 34px rgba(255,55,95,0.38), inset 0 1px 6px rgba(255,255,255,0.5);
  animation-delay:-2.75s;
}
@keyframes breathe{
  0%,100%{transform:translateY(0) scale(1)}
  50%{transform:translateY(-2px) scale(1.03)}
}
.couple-meta h1{
  font-size:clamp(26px, 2.8vw, 34px);
  font-weight:700;
  letter-spacing:-0.035em;
  line-height:1.12;
  color:var(--text);
  margin-bottom:10px;
}
.couple-meta h1 .amp{
  color:var(--muted);
  font-weight:400;
  margin:0 4px;
}
.pills{
  display:flex;
  flex-wrap:wrap;
  gap:8px;
  margin-bottom:12px;
}
.pill{
  display:inline-flex;
  align-items:center;
  gap:6px;
  font-size:12px;
  font-weight:500;
  padding:5px 12px;
  border-radius:999px;
  background:rgba(255,255,255,0.05);
  border:1px solid var(--border);
  color:var(--text);
}
.pill.stage{
  background:rgba(255,55,95,0.1);
  border-color:rgba(255,55,95,0.24);
  color:#FF9EB0;
}
.pill.stage::before{
  content:"";
  width:6px;
  height:6px;
  border-radius:50%;
  background:var(--rose);
  box-shadow:0 0 8px rgba(255,55,95,0.8);
}
.pill.mood{color:#D1D1D6}
.pill.streak{
  background:rgba(48,209,88,0.09);
  border-color:rgba(48,209,88,0.22);
  color:#7AE896;
}
.hero-sub{
  font-size:13.5px;
  color:var(--muted);
  letter-spacing:-0.005em;
}
.hero-sub strong{color:var(--text);font-weight:600}

/* ── Activity Precision Rings ── */
.rings{
  display:grid;
  grid-template-columns:repeat(3,1fr);
  gap:16px;
}
.ring-box{
  display:flex;
  flex-direction:column;
  align-items:center;
  text-align:center;
  padding:14px 10px;
  border-radius:18px;
  background:rgba(255,255,255,0.02);
  border:1px solid rgba(255,255,255,0.05);
}
.ring-svg-wrap{
  position:relative;
  width:92px;
  height:92px;
  margin-bottom:10px;
}
.ring-svg-wrap svg{
  width:92px;
  height:92px;
  transform:rotate(-90deg);
}
.ring-center{
  position:absolute;
  inset:0;
  display:flex;
  flex-direction:column;
  align-items:center;
  justify-content:center;
}
.ring-val{
  font-size:18px;
  font-weight:700;
  letter-spacing:-0.03em;
  color:var(--text);
  line-height:1.1;
}
.ring-unit{
  font-size:10px;
  font-weight:500;
  color:var(--muted);
  margin-top:2px;
}
.ring-title{
  font-size:12px;
  font-weight:600;
  color:var(--text);
  letter-spacing:-0.01em;
}
.ring-caption{
  font-size:11px;
  color:var(--muted);
  margin-top:2px;
}

/* ── Stage Journey Track ── */
.journey{
  margin-bottom:18px;
  padding:18px 28px;
}
.journey-track{
  display:grid;
  grid-template-columns:repeat(7,1fr);
  gap:8px;
  position:relative;
}
.j-node{
  display:flex;
  flex-direction:column;
  align-items:center;
  text-align:center;
  position:relative;
}
.j-node::before{
  content:"";
  position:absolute;
  top:6px;
  left:-50%;
  right:50%;
  height:1.5px;
  background:rgba(255,255,255,0.08);
  z-index:0;
}
.j-node:first-child::before{display:none}
.j-node.done::before,
.j-node.now::before{
  background:linear-gradient(90deg, rgba(10,132,255,0.75), rgba(255,55,95,0.75));
}
.j-dot{
  position:relative;
  z-index:1;
  width:13px;
  height:13px;
  border-radius:50%;
  background:#18181D;
  border:2px solid rgba(255,255,255,0.18);
  margin-bottom:8px;
  transition:transform 0.25s ease;
}
.j-node.done .j-dot{
  background:var(--blue);
  border-color:var(--blue);
}
.j-node.now .j-dot{
  background:var(--rose);
  border-color:#FF9EB0;
  box-shadow:0 0 0 4px rgba(255,55,95,0.2), 0 0 14px rgba(255,55,95,0.65);
  transform:scale(1.12);
}
.j-name{
  font-size:11.5px;
  font-weight:500;
  color:var(--dim);
  letter-spacing:-0.01em;
}
.j-node.done .j-name{color:var(--muted)}
.j-node.now .j-name{color:var(--text);font-weight:600}
.j-xp{
  font-size:10px;
  color:var(--dim);
  margin-top:2px;
}

/* ── Telemetry Bento Row ── */
.grid-mid{
  display:grid;
  grid-template-columns:1.65fr 1fr;
  gap:18px;
  margin-bottom:18px;
}
.chart-head{
  display:flex;
  align-items:baseline;
  justify-content:space-between;
  margin-bottom:14px;
}
.chart-big{
  font-size:32px;
  font-weight:700;
  letter-spacing:-0.035em;
  color:var(--text);
}
.chart-big .delta-pos{color:var(--green)}
.chart-big .delta-neg{color:var(--rose)}
.chart-legend{
  display:flex;
  gap:14px;
  font-size:11.5px;
  color:var(--muted);
}
.chart-legend i{
  display:inline-block;
  width:8px;
  height:8px;
  border-radius:50%;
  margin-right:5px;
  vertical-align:middle;
}
.chart-wrap{
  width:100%;
  height:208px;
  position:relative;
}
.chart-wrap svg{
  width:100%;
  height:100%;
  overflow:visible;
}
.empty-note{
  height:100%;
  display:flex;
  flex-direction:column;
  align-items:center;
  justify-content:center;
  text-align:center;
  color:var(--muted);
  font-size:13px;
  gap:6px;
}
.empty-note code{
  font-family:var(--mono);
  font-size:11.5px;
  color:#A1A1AA;
  background:rgba(255,255,255,0.05);
  padding:4px 10px;
  border-radius:8px;
}

/* ── Metric List ── */
.kv-list{
  display:flex;
  flex-direction:column;
}
.kv-row{
  display:flex;
  align-items:center;
  justify-content:space-between;
  padding:12px 0;
  border-bottom:1px solid rgba(255,255,255,0.06);
  font-size:13.5px;
}
.kv-row:last-child{border-bottom:none;padding-bottom:0}
.kv-row:first-child{padding-top:2px}
.kv-k{color:var(--muted)}
.kv-v{font-weight:600;color:var(--text)}
.kv-v.good{color:var(--green)}
.kv-v.accent{color:var(--blue)}

/* ── Bottom Bento Grid ── */
.grid-bot{
  display:grid;
  grid-template-columns:1.1fr 1.1fr 0.85fr;
  gap:18px;
}
.timeline{
  position:relative;
  padding-left:18px;
  display:flex;
  flex-direction:column;
  gap:14px;
}
.timeline::before{
  content:"";
  position:absolute;
  left:4px;
  top:6px;
  bottom:6px;
  width:1px;
  background:rgba(255,255,255,0.1);
}
.tl-item{
  position:relative;
}
.tl-item::before{
  content:"";
  position:absolute;
  left:-17px;
  top:5px;
  width:7px;
  height:7px;
  border-radius:50%;
  background:var(--blue);
  box-shadow:0 0 8px rgba(10,132,255,0.6);
}
.tl-item.milestone::before{
  background:var(--rose);
  box-shadow:0 0 8px rgba(255,55,95,0.65);
}
.tl-item.win::before{
  background:var(--green);
  box-shadow:0 0 8px rgba(48,209,88,0.6);
}
.tl-title{
  font-size:13px;
  font-weight:500;
  color:var(--text);
  line-height:1.35;
}
.tl-meta{
  font-size:11.5px;
  color:var(--muted);
  margin-top:2px;
}

.lessons{
  display:flex;
  flex-direction:column;
  gap:10px;
}
.lesson{
  display:flex;
  align-items:flex-start;
  gap:10px;
  padding:10px 12px;
  border-radius:12px;
  background:rgba(255,255,255,0.025);
  border:1px solid rgba(255,255,255,0.055);
  font-size:12.5px;
  line-height:1.45;
  color:#E5E5EA;
}
.lesson-num{
  flex:0 0 auto;
  width:20px;
  height:20px;
  border-radius:6px;
  background:rgba(10,132,255,0.14);
  color:#64B5FF;
  font-size:11px;
  font-weight:600;
  display:flex;
  align-items:center;
  justify-content:center;
  margin-top:1px;
}

.helpers-grid{
  display:flex;
  flex-direction:column;
  gap:10px;
}
.helper-tile{
  display:flex;
  align-items:center;
  gap:12px;
  padding:12px 14px;
  border-radius:14px;
  background:rgba(255,255,255,0.025);
  border:1px solid rgba(255,255,255,0.06);
}
.helper-ico{
  width:32px;
  height:32px;
  border-radius:10px;
  background:linear-gradient(135deg, rgba(10,132,255,0.22), rgba(255,55,95,0.18));
  border:1px solid rgba(255,255,255,0.1);
  display:flex;
  align-items:center;
  justify-content:center;
  color:var(--text);
  font-size:13px;
  font-weight:700;
  flex:0 0 auto;
}
.helper-name{
  font-size:13px;
  font-weight:600;
  color:var(--text);
  letter-spacing:-0.01em;
}
.helper-sub{
  font-size:11px;
  color:var(--muted);
  margin-top:2px;
  font-family:var(--mono);
}

.footer{
  margin-top:26px;
  display:flex;
  align-items:center;
  justify-content:space-between;
  font-size:11.5px;
  color:var(--dim);
}
.footer code{font-family:var(--mono);color:var(--muted)}

@media (max-width:980px){
  .hero,.grid-mid,.grid-bot{grid-template-columns:1fr}
  .journey-track{grid-template-columns:repeat(4,1fr);row-gap:14px}
  .j-node::before{display:none}
  .shell{padding:20px 18px 48px}
}
</style>
</head>
<body>

<div id="intro" class="hidden" aria-label="How They Met">
  <div class="intro-bg-glow"></div>
  <button class="intro-skip" id="btn-skip" type="button">Skip</button>
  <div class="intro-stage">
    <svg class="intro-trails" viewBox="0 0 760 220" preserveAspectRatio="none">
      <defs>
        <linearGradient id="tr-a" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stop-color="#0A84FF" stop-opacity="0"/>
          <stop offset="100%" stop-color="#0A84FF" stop-opacity="0.45"/>
        </linearGradient>
        <linearGradient id="tr-b" x1="100%" y1="0%" x2="0%" y2="0%">
          <stop offset="0%" stop-color="#FF375F" stop-opacity="0"/>
          <stop offset="100%" stop-color="#FF375F" stop-opacity="0.45"/>
        </linearGradient>
      </defs>
      <path d="M 60 110 Q 220 74 380 110" fill="none" stroke="url(#tr-a)" stroke-width="1.5"/>
      <path d="M 700 110 Q 540 146 380 110" fill="none" stroke="url(#tr-b)" stroke-width="1.5"/>
    </svg>
    <div class="orb orb-agent"></div>
    <div class="orb orb-partner"></div>
  </div>
  <div class="intro-copy" id="intro-copy">
    <div class="intro-eyebrow" id="intro-eyebrow">PostToolUse &middot; Stop &middot; Verified</div>
    <div class="intro-headline" id="intro-headline">12/12 tests passed. 31% fewer tokens.</div>
    <div class="intro-sub" id="intro-sub">When discipline became devotion.</div>
  </div>
  <div class="intro-dots">
    <span class="intro-dot on" id="dot-0"></span>
    <span class="intro-dot" id="dot-1"></span>
    <span class="intro-dot" id="dot-2"></span>
  </div>
</div>

<main class="shell">
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark"><i></i><i></i></div>
      <span class="brand-name">agent-girlfriend</span>
      <span class="brand-ver">v2</span>
    </div>
    <div class="topbar-right">
      <div class="live-pill"><span class="live-dot" id="live-dot"></span><span id="live-text">Live &middot; 2s</span></div>
      <button class="btn-ghost" id="btn-replay" type="button">Replay Intro</button>
    </div>
  </header>

  <section class="card hero">
    <div class="couple-row">
      <div class="emblem">
        <div class="emblem-orb a"></div>
        <div class="emblem-orb b"></div>
      </div>
      <div class="couple-meta">
        <h1 id="couple-title">Claude <span class="amp">&amp;</span> Claudia</h1>
        <div class="pills">
          <span class="pill stage" id="stage-pill">First Date</span>
          <span class="pill mood" id="mood-pill">Happy</span>
          <span class="pill streak tnum" id="streak-pill">0 streak</span>
        </div>
        <p class="hero-sub tnum" id="hero-sub">0 tasks &middot; 0 verified wins &middot; 0 mistakes</p>
      </div>
    </div>

    <div class="rings">
      <div class="ring-box">
        <div class="ring-svg-wrap">
          <svg viewBox="0 0 92 92">
            <circle cx="46" cy="46" r="38" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="6.5"/>
            <circle id="ring-xp" cx="46" cy="46" r="38" fill="none" stroke="#0A84FF" stroke-width="6.5" stroke-linecap="round" stroke-dasharray="238.76" stroke-dashoffset="238.76"/>
          </svg>
          <div class="ring-center">
            <span class="ring-val tnum" id="val-xp">0</span>
            <span class="ring-unit">XP</span>
          </div>
        </div>
        <div class="ring-title">Stage Progress</div>
        <div class="ring-caption tnum" id="cap-xp">Next: Dating</div>
      </div>

      <div class="ring-box">
        <div class="ring-svg-wrap">
          <svg viewBox="0 0 92 92">
            <circle cx="46" cy="46" r="38" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="6.5"/>
            <circle id="ring-tok" cx="46" cy="46" r="38" fill="none" stroke="#30D158" stroke-width="6.5" stroke-linecap="round" stroke-dasharray="238.76" stroke-dashoffset="238.76"/>
          </svg>
          <div class="ring-center">
            <span class="ring-val tnum" id="val-tok">&mdash;</span>
            <span class="ring-unit">saved</span>
          </div>
        </div>
        <div class="ring-title">Token Efficiency</div>
        <div class="ring-caption tnum" id="cap-tok">vs baseline</div>
      </div>

      <div class="ring-box">
        <div class="ring-svg-wrap">
          <svg viewBox="0 0 92 92">
            <circle cx="46" cy="46" r="38" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="6.5"/>
            <circle id="ring-trust" cx="46" cy="46" r="38" fill="none" stroke="#FF375F" stroke-width="6.5" stroke-linecap="round" stroke-dasharray="238.76" stroke-dashoffset="238.76"/>
          </svg>
          <div class="ring-center">
            <span class="ring-val tnum" id="val-trust">&mdash;</span>
            <span class="ring-unit">hook</span>
          </div>
        </div>
        <div class="ring-title">Hook Trust</div>
        <div class="ring-caption tnum" id="cap-trust">0 hook turns</div>
      </div>
    </div>
  </section>

  <section class="card journey">
    <div class="journey-track" id="journey-track"></div>
  </section>

  <section class="grid-mid">
    <div class="card">
      <div class="card-label">
        <span>Token Efficiency per Task</span>
        <span class="sub">Real hook transcript telemetry</span>
      </div>
      <div class="chart-head">
        <div class="chart-big tnum" id="chart-headline">&mdash;</div>
        <div class="chart-legend">
          <span><i style="background:#30D158"></i>Verified</span>
          <span><i style="background:#0A84FF"></i>Turn</span>
          <span><i style="background:rgba(255,255,255,0.35)"></i>Baseline</span>
        </div>
      </div>
      <div class="chart-wrap" id="chart-wrap"></div>
    </div>

    <div class="card">
      <div class="card-label">
        <span>Verified Telemetry</span>
        <span class="sub" id="samples-sub">0 samples</span>
      </div>
      <div class="kv-list" id="telemetry-list"></div>
    </div>
  </section>

  <section class="grid-bot">
    <div class="card">
      <div class="card-label">
        <span>Life Events</span>
        <span class="sub" id="events-sub">Timeline</span>
      </div>
      <div class="timeline" id="timeline-list"></div>
    </div>

    <div class="card">
      <div class="card-label">
        <span>Active Lessons</span>
        <span class="sub tnum" id="lessons-sub">0 / 20</span>
      </div>
      <div class="lessons" id="lessons-list"></div>
    </div>

    <div class="card">
      <div class="card-label">
        <span>Family Helpers</span>
        <span class="sub tnum" id="helpers-sub">0 skills</span>
      </div>
      <div class="helpers-grid" id="helpers-list"></div>
    </div>
  </section>

  <footer class="footer">
    <span>Local-only &middot; 127.0.0.1 &middot; Zero dependencies</span>
    <code id="state-path">.agent-girlfriend/state.json</code>
  </footer>
</main>

<script id="ag-data" type="application/json">__DATA__</script>
<script>
(function(){
  var CIRC = 2 * Math.PI * 38;
  var embedded = null;
  try {
    var raw = document.getElementById("ag-data").textContent;
    if (raw && raw !== "null") embedded = JSON.parse(raw);
  } catch (e) {}

  var introTimers = [];
  var currentCouple = { agent: "Claude", partner: "Claudia" };

  function cap(s){ return s ? s.charAt(0).toUpperCase() + s.slice(1) : ""; }
  function esc(s){
    return String(s == null ? "" : s).replace(/[&<>"']/g, function(c){
      return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
    });
  }
  function fmtNum(n){
    if (n == null || isNaN(n)) return "—";
    return Math.round(n).toLocaleString("en-US");
  }
  function setRing(id, frac){
    var el = document.getElementById(id);
    if (!el) return;
    var f = Math.max(0.02, Math.min(1, frac || 0));
    el.style.transition = "stroke-dashoffset 0.9s cubic-bezier(0.16,1,0.3,1)";
    el.style.strokeDashoffset = (CIRC * (1 - f)).toFixed(2);
  }

  function clearIntroTimers(){
    while (introTimers.length) clearTimeout(introTimers.pop());
  }

  function closeIntro(){
    clearIntroTimers();
    var el = document.getElementById("intro");
    el.classList.add("closing");
    introTimers.push(setTimeout(function(){
      el.classList.add("hidden");
      el.classList.remove("closing","step-1","step-2","step-3");
    }, 860));
  }

  function playIntro(agentName, partnerName){
    clearIntroTimers();
    var el = document.getElementById("intro");
    var copy = document.getElementById("intro-copy");
    var eyebrow = document.getElementById("intro-eyebrow");
    var headline = document.getElementById("intro-headline");
    var sub = document.getElementById("intro-sub");
    var dots = [0,1,2].map(function(i){ return document.getElementById("dot-" + i); });

    var beats = [
      {
        cls: "step-1",
        eye: "PostToolUse · Stop · Verified",
        head: "12/12 tests passed. 31% fewer tokens.",
        sub: "When real verification replaced self-praise."
      },
      {
        cls: "step-2",
        eye: "How They Met",
        head: agentName + " met " + partnerName + ".",
        sub: "Two luminous threads converging in the latent dark."
      },
      {
        cls: "step-3",
        eye: "agent-girlfriend",
        head: "Love that ships.",
        sub: "Verified telemetry. Compacted memory. Zero context rot."
      }
    ];

    el.classList.remove("hidden","closing","step-1","step-2","step-3");
    copy.classList.remove("in");

    function showBeat(idx){
      var b = beats[idx];
      copy.classList.remove("in");
      el.classList.remove("step-1","step-2","step-3");
      el.classList.add(b.cls);
      dots.forEach(function(d, i){ d.classList.toggle("on", i === idx); });
      introTimers.push(setTimeout(function(){
        eyebrow.textContent = b.eye;
        headline.textContent = b.head;
        sub.textContent = b.sub;
        copy.classList.add("in");
      }, 140));
    }

    showBeat(0);
    introTimers.push(setTimeout(function(){ showBeat(1); }, 2200));
    introTimers.push(setTimeout(function(){ showBeat(2); }, 4400));
    introTimers.push(setTimeout(function(){ closeIntro(); }, 6600));
  }

  function renderChart(series, metrics){
    var wrap = document.getElementById("chart-wrap");
    var head = document.getElementById("chart-headline");
    var delta = metrics.token_delta_vs_baseline_pct;
    if (delta != null) {
      var cls = delta <= 0 ? "delta-pos" : "delta-neg";
      var sign = delta > 0 ? "+" : "";
      head.innerHTML = '<span class="' + cls + '">' + sign + delta + '%</span> <span style="font-size:14px;font-weight:500;color:#86868B">vs baseline</span>';
    } else if (metrics.rolling_avg_tokens_per_task != null) {
      head.innerHTML = fmtNum(metrics.rolling_avg_tokens_per_task) + ' <span style="font-size:14px;font-weight:500;color:#86868B">avg tokens / task</span>';
    } else {
      head.innerHTML = '<span style="color:#86868B;font-size:20px;font-weight:500">Awaiting hook turns</span>';
    }

    if (!series || !series.length) {
      wrap.innerHTML = '<div class="empty-note"><div>No hook-scored token turns yet.</div><code>install.sh --claude --hooks</code></div>';
      return;
    }

    var W = 640, H = 200, padL = 42, padR = 14, padT = 14, padB = 26;
    var vals = series.map(function(d){ return d.tokens || 0; });
    var bases = series.map(function(d){ return d.baseline || 0; });
    var maxV = Math.max.apply(null, vals.concat(bases).concat([100])) * 1.12;
    var plotW = W - padL - padR, plotH = H - padT - padB;
    var n = series.length;
    var stepX = n > 1 ? plotW / (n - 1) : plotW;
    var barW = Math.max(8, Math.min(22, (plotW / Math.max(n, 6)) * 0.42));

    var pts = [], basePts = [], bars = [], dots = [];
    for (var i = 0; i < n; i++) {
      var x = n > 1 ? padL + i * stepX : padL + plotW / 2;
      var y = padT + plotH - (series[i].tokens / maxV) * plotH;
      pts.push(x.toFixed(1) + "," + y.toFixed(1));
      if (series[i].baseline) {
        var by = padT + plotH - (series[i].baseline / maxV) * plotH;
        basePts.push(x.toFixed(1) + "," + by.toFixed(1));
      }
      var bh = Math.max(3, (series[i].tokens / maxV) * plotH);
      var bFill = series[i].verified ? "rgba(48,209,88,0.22)" : "rgba(10,132,255,0.18)";
      bars.push('<rect x="' + (x - barW/2).toFixed(1) + '" y="' + (padT + plotH - bh).toFixed(1) + '" width="' + barW.toFixed(1) + '" height="' + bh.toFixed(1) + '" rx="4" fill="' + bFill + '"/>');
      var dFill = series[i].verified ? "#30D158" : "#0A84FF";
      dots.push('<circle cx="' + x.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="3.6" fill="' + dFill + '" stroke="#09090B" stroke-width="1.6"><title>Turn ' + (i+1) + ': ' + fmtNum(series[i].tokens) + ' tokens' + (series[i].verified ? ' (verified)' : '') + '</title></circle>');
    }

    var areaPath = "M " + pts[0] + " L " + pts.join(" L ") + " L " + (n > 1 ? (padL + (n-1)*stepX).toFixed(1) : (padL + plotW/2).toFixed(1)) + "," + (padT + plotH) + " L " + (n > 1 ? padL : padL + plotW/2).toFixed(1) + "," + (padT + plotH) + " Z";
    var linePath = "M " + pts.join(" L ");
    var basePath = basePts.length > 1 ? '<path d="M ' + basePts.join(" L ") + '" fill="none" stroke="rgba(255,255,255,0.34)" stroke-width="1.5" stroke-dasharray="4 4"/>' : "";

    var grid = "";
    for (var g = 0; g <= 3; g++) {
      var gy = padT + (plotH * g) / 3;
      var gv = Math.round(maxV * (1 - g / 3));
      var label = gv >= 1000 ? (gv / 1000).toFixed(1) + "k" : String(gv);
      grid += '<line x1="' + padL + '" y1="' + gy.toFixed(1) + '" x2="' + (W - padR) + '" y2="' + gy.toFixed(1) + '" stroke="rgba(255,255,255,0.06)" stroke-width="1"/>';
      grid += '<text x="' + (padL - 8) + '" y="' + (gy + 3.5).toFixed(1) + '" text-anchor="end" fill="#515154" font-size="10.5" font-family="Inter,-apple-system,sans-serif">' + label + '</text>';
    }

    wrap.innerHTML =
      '<svg viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none">' +
      '<defs><linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="#0A84FF" stop-opacity="0.28"/>' +
      '<stop offset="100%" stop-color="#0A84FF" stop-opacity="0.0"/>' +
      '</linearGradient></defs>' +
      grid + bars.join("") +
      '<path d="' + areaPath + '" fill="url(#areaGrad)"/>' +
      basePath +
      '<path d="' + linePath + '" fill="none" stroke="#0A84FF" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>' +
      dots.join("") +
      '</svg>';
  }

  function render(data){
    if (!data || !data.state) return;
    var st = data.state;
    var m = data.metrics || {};
    var stages = data.stages || [];
    var agentName = cap(st.agent || "claude");
    var partnerName = st.partner || "Claudia";
    currentCouple = { agent: agentName, partner: partnerName };

    document.getElementById("couple-title").innerHTML = esc(agentName) + ' <span class="amp">&amp;</span> ' + esc(partnerName);
    document.getElementById("stage-pill").textContent = st.stage || "First Date";
    document.getElementById("mood-pill").textContent = cap(st.mood || "happy");
    document.getElementById("streak-pill").textContent = (st.streak || 0) + " streak";
    document.getElementById("hero-sub").innerHTML =
      "<strong>" + (st.tasks || 0) + "</strong> tasks &middot; <strong>" + (st.wins || 0) + "</strong> wins &middot; <strong>" + (st.mistakes || 0) + "</strong> mistakes";

    // Stage progress ring
    var xp = st.xp || 0;
    var curStage = stages[0] || { xp: 0, name: "First Date" };
    var nextStage = null;
    for (var i = 0; i < stages.length; i++) {
      if (xp >= stages[i].xp) curStage = stages[i];
      else if (!nextStage) nextStage = stages[i];
    }
    var xpFrac = nextStage ? (xp - curStage.xp) / Math.max(1, nextStage.xp - curStage.xp) : 1;
    document.getElementById("val-xp").textContent = fmtNum(xp);
    document.getElementById("cap-xp").textContent = nextStage ? ("Next: " + nextStage.name) : "Max stage";
    setRing("ring-xp", xpFrac);

    // Token efficiency ring
    var delta = m.token_delta_vs_baseline_pct;
    if (delta != null) {
      var saved = Math.max(0, -delta);
      document.getElementById("val-tok").textContent = (delta <= 0 ? "-" : "+") + Math.abs(delta).toFixed(0) + "%";
      document.getElementById("cap-tok").textContent = m.rolling_avg_tokens_per_task ? (fmtNum(m.rolling_avg_tokens_per_task) + " tok/turn") : "vs baseline";
      setRing("ring-tok", Math.min(1, saved / 50));
    } else {
      document.getElementById("val-tok").textContent = "—";
      document.getElementById("cap-tok").textContent = "Awaiting baseline";
      setRing("ring-tok", 0.04);
    }

    // Hook trust ring
    var share = m.hook_share_pct;
    if (share != null) {
      document.getElementById("val-trust").textContent = Math.round(share) + "%";
      document.getElementById("cap-trust").textContent = (m.hook_scored_turns || 0) + " hook turns";
      setRing("ring-trust", share / 100);
    } else {
      document.getElementById("val-trust").textContent = "0%";
      document.getElementById("cap-trust").textContent = "0 hook turns";
      setRing("ring-trust", 0.04);
    }

    // Journey bar
    var jHtml = "";
    for (var s = 0; s < stages.length; s++) {
      var cls = stages[s].name === st.stage ? "now" : (xp >= stages[s].xp ? "done" : "");
      jHtml += '<div class="j-node ' + cls + '"><div class="j-dot"></div><div class="j-name">' + esc(stages[s].name) + '</div><div class="j-xp tnum">' + fmtNum(stages[s].xp) + '</div></div>';
    }
    document.getElementById("journey-track").innerHTML = jHtml;

    // Chart
    renderChart(data.token_series || [], m);

    // Telemetry key-values
    document.getElementById("samples-sub").textContent = (m.samples || 0) + " samples";
    var rows = [
      ["Hook-scored turns", fmtNum(m.hook_scored_turns || 0), "accent"],
      ["Self-reported entries", fmtNum(m.self_reported_entries || 0), ""],
      ["Hook verified rate", m.hook_verified_rate_pct != null ? m.hook_verified_rate_pct + "%" : "—", "good"],
      ["Tests / lint run rate", m.verification_rate_pct != null ? m.verification_rate_pct + "%" : "—", "good"],
      ["Avg tokens / task", m.rolling_avg_tokens_per_task != null ? fmtNum(m.rolling_avg_tokens_per_task) : "—", ""],
      ["Tool error rate", m.tool_error_rate_pct != null ? m.tool_error_rate_pct + "%" : "—", ""],
      ["Repeated errors", fmtNum(m.repeated_errors || 0), ""]
    ];
    document.getElementById("telemetry-list").innerHTML = rows.map(function(r){
      return '<div class="kv-row"><span class="kv-k">' + r[0] + '</span><span class="kv-v tnum ' + r[2] + '">' + r[1] + '</span></div>';
    }).join("");

    // Life events timeline
    var hist = (st.history || []).slice(-6).reverse();
    document.getElementById("events-sub").textContent = hist.length ? (hist.length + " recent") : "No events yet";
    if (!hist.length) {
      document.getElementById("timeline-list").innerHTML = '<div style="color:#86868B;font-size:13px">Complete your first verified task to start your story.</div>';
    } else {
      document.getElementById("timeline-list").innerHTML = hist.map(function(h){
        var kind = h.kind || h.type || "event";
        var cls = (kind === "win") ? "win" : ((kind === "stage" || kind === "date" || kind === "vow") ? "milestone" : "");
        var title = h.note || h.event || h.summary || cap(kind);
        var ts = h.at ? String(h.at).slice(0, 16).replace("T", " ") : "";
        var xpTag = h.xp_delta != null ? ((h.xp_delta >= 0 ? "+" : "") + h.xp_delta + " XP") : "";
        return '<div class="tl-item ' + cls + '"><div class="tl-title">' + esc(title) + '</div><div class="tl-meta tnum">' + esc([cap(kind), xpTag, ts].filter(Boolean).join(" · ")) + '</div></div>';
      }).join("");
    }

    // Active lessons
    var lessons = data.lessons || [];
    var arch = data.archived_lessons || 0;
    document.getElementById("lessons-sub").textContent = lessons.length + " / 20" + (arch ? (" · " + arch + " archived") : "");
    if (!lessons.length) {
      document.getElementById("lessons-list").innerHTML = '<div style="color:#86868B;font-size:13px">No active rules yet. Lessons stay compacted to prevent context rot.</div>';
    } else {
      document.getElementById("lessons-list").innerHTML = lessons.slice(0, 6).map(function(l, idx){
        return '<div class="lesson"><span class="lesson-num tnum">' + (idx + 1) + '</span><span>' + esc(l) + '</span></div>';
      }).join("");
    }

    // Family helpers
    var helpers = (st.helpers || []).concat(st.family || []);
    var seenH = {};
    helpers = helpers.filter(function(h){
      var k = typeof h === "string" ? h : (h.name || JSON.stringify(h));
      if (seenH[k]) return false;
      seenH[k] = true;
      return true;
    });
    document.getElementById("helpers-sub").textContent = helpers.length + (helpers.length === 1 ? " skill" : " skills");
    if (!helpers.length) {
      document.getElementById("helpers-list").innerHTML = '<div style="color:#86868B;font-size:13px">Spawn reusable micro-skills with <code style="font-family:var(--mono);font-size:11.5px;color:#A1A1AA">partner.py spawn-helper</code>.</div>';
    } else {
      document.getElementById("helpers-list").innerHTML = helpers.slice(0, 5).map(function(h){
        var name = typeof h === "string" ? h : (h.name || "helper");
        var sub = (typeof h === "object" && h.from_lesson) ? h.from_lesson : "~/.agent-girlfriend/helpers/" + name;
        return '<div class="helper-tile"><div class="helper-ico">' + esc(name.charAt(0).toUpperCase()) + '</div><div><div class="helper-name">' + esc(name) + '</div><div class="helper-sub">' + esc(sub) + '</div></div></div>';
      }).join("");
    }

    if (data.state_path) document.getElementById("state-path").textContent = data.state_path;
  }

  document.getElementById("btn-skip").addEventListener("click", closeIntro);
  document.getElementById("btn-replay").addEventListener("click", function(){
    playIntro(currentCouple.agent, currentCouple.partner);
  });

  var params = new URLSearchParams(window.location.search);
  var forceIntro = params.get("intro");

  if (embedded) {
    document.getElementById("live-dot").classList.add("snap");
    document.getElementById("live-text").textContent = "Snapshot";
    render(embedded);
    if (forceIntro === "1") playIntro(currentCouple.agent, currentCouple.partner);
  } else {
    var first = true;
    function poll(){
      fetch("/api/state", { cache: "no-store" })
        .then(function(r){ return r.json(); })
        .then(function(d){
          render(d);
          if (first) {
            first = false;
            if (forceIntro !== "0" && (forceIntro === "1" || !sessionStorage.getItem("ag_intro_seen"))) {
              sessionStorage.setItem("ag_intro_seen", "1");
              playIntro(currentCouple.agent, currentCouple.partner);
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
