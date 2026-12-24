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
    data = json.dumps(payload, ensure_ascii=False).replace("</", "\\u003c/") if payload is not None else "null"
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
<title>agent-girlfriend dashboard</title>
<style>
:root{--bg:#07070d;--panel:#0f1019;--line:#22243a;--text:#e8e9f5;--muted:#8b8fb3;--pink:#ff4fd8;--cyan:#3ee6ff;--violet:#9b6bff;--green:#4dffb0;--amber:#ffc857;--red:#ff5c7a}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--text);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"DejaVu Sans Mono",monospace}
body{background-image:radial-gradient(ellipse at 20% -10%,rgba(255,79,216,.16),transparent 55%),radial-gradient(ellipse at 90% 0%,rgba(62,230,255,.12),transparent 50%),linear-gradient(rgba(255,255,255,.025) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.025) 1px,transparent 1px);background-size:auto,auto,32px 32px,32px 32px;min-height:100vh}
a{color:var(--cyan)}
.wrap{max-width:1180px;margin:0 auto;padding:22px 20px 40px}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:18px}
.brand{display:flex;align-items:center;gap:12px}
.brand h1{font-size:22px;margin:0;letter-spacing:.5px}
.brand h1 span{background:linear-gradient(90deg,var(--pink),var(--violet),var(--cyan));-webkit-background-clip:text;background-clip:text;color:transparent}
.pill{font-size:12px;border:1px solid var(--line);border-radius:999px;padding:4px 10px;color:var(--muted)}
.live{display:inline-flex;align-items:center;gap:6px}
.live i{width:8px;height:8px;border-radius:50%;background:var(--green);box-shadow:0 0 10px var(--green);animation:pulse 1.6s infinite}
@keyframes pulse{50%{opacity:.35}}
button{font:inherit;font-size:12px;color:var(--text);background:#151727;border:1px solid var(--line);border-radius:8px;padding:6px 12px;cursor:pointer}
button:hover{border-color:var(--pink)}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:16px}
.card{background:linear-gradient(180deg,rgba(255,255,255,.025),transparent),var(--panel);border:1px solid var(--line);border-radius:16px;padding:16px 18px;position:relative;overflow:hidden}
.card h2{margin:0 0 12px;font-size:12px;letter-spacing:2px;text-transform:uppercase;color:var(--muted);font-weight:600}
.stage{grid-column:span 12}
.tokens{grid-column:span 7}
.trust{grid-column:span 5}
.events{grid-column:span 4}
.lessons{grid-column:span 4}
.family{grid-column:span 4}
@media (max-width:900px){.tokens,.trust,.events,.lessons,.family{grid-column:span 12}}
/* stage card */
.couple{display:flex;align-items:center;justify-content:center;gap:26px;padding:6px 0 2px}
.avatar{width:132px;text-align:center}
.avatar svg{width:120px;height:120px;overflow:visible}
.avatar .nm{font-size:14px;margin-top:4px}
.avatar .rl{font-size:11px;color:var(--muted)}
.aura{animation:breathe 3.2s ease-in-out infinite;transform-origin:center}
@keyframes breathe{50%{opacity:.55;transform:scale(1.06)}}
.heartlink{flex:1;max-width:520px;text-align:center}
.stageName{font-size:24px;font-weight:700;margin:6px 0 2px}
.stageName b{color:var(--pink)}
.xpbar{height:12px;border-radius:8px;background:#1a1c2e;overflow:hidden;border:1px solid var(--line);margin-top:8px}
.xpbar i{display:block;height:100%;width:0;background:linear-gradient(90deg,var(--pink),var(--violet),var(--cyan));transition:width 1s cubic-bezier(.2,.8,.2,1);box-shadow:0 0 14px rgba(255,79,216,.6)}
.stagestrip{display:grid;grid-template-columns:repeat(7,1fr);font-size:10px;color:var(--muted);margin-top:6px;gap:4px;text-align:center;line-height:1.25}
.stagestrip span.cur{color:var(--cyan)}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin-top:14px}
.kpi{background:#0b0c15;border:1px solid var(--line);border-radius:10px;padding:8px 10px}
.kpi .v{font-size:18px;font-weight:700}
.kpi .l{font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:1px}
@media (max-width:700px){.kpis{grid-template-columns:repeat(3,1fr)}.couple{gap:8px}.avatar svg{width:90px;height:90px}}
/* charts */
svg.chart{width:100%;height:210px;display:block}
.legend{display:flex;gap:14px;font-size:11px;color:var(--muted);margin-top:6px;flex-wrap:wrap}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.badges{display:flex;gap:12px;align-items:stretch}
.badge{flex:1;border-radius:12px;padding:12px;border:1px solid var(--line);background:#0b0c15}
.badge .big{font-size:26px;font-weight:800}
.badge.hook{border-color:rgba(77,255,176,.45)}
.badge.hook .big{color:var(--green)}
.badge.self .big{color:var(--amber)}
.trustline{margin-top:12px;font-size:12px;color:var(--muted);line-height:1.5}
.meter{height:8px;border-radius:6px;background:#1a1c2e;overflow:hidden;margin-top:8px;display:flex}
.meter i{display:block;height:100%}
ul.list{list-style:none;margin:0;padding:0;max-height:270px;overflow:auto}
ul.list li{padding:8px 0;border-bottom:1px dashed #1d1f33;font-size:12.5px;line-height:1.45}
ul.list li:last-child{border-bottom:0}
.tag{display:inline-block;font-size:10px;border-radius:6px;padding:1px 6px;margin-right:6px;border:1px solid var(--line);color:var(--muted)}
.tag.hook{color:var(--green);border-color:rgba(77,255,176,.4)}
.tag.self{color:var(--amber);border-color:rgba(255,200,87,.4)}
.timeline{position:relative;padding-left:24px}
.timeline:before{content:"";position:absolute;left:7px;top:4px;bottom:4px;width:2px;background:linear-gradient(var(--pink),var(--cyan))}
.timeline li{position:relative}
.timeline li:before{content:"";position:absolute;left:-22px;top:13px;width:9px;height:9px;border-radius:50%;background:var(--bg);border:2px solid var(--pink)}
.timeline li.locked{opacity:.38}
.timeline li.locked:before{border-color:var(--muted)}
.helper{display:flex;gap:10px;align-items:flex-start}
.helper .ico{width:30px;height:30px;border-radius:8px;background:linear-gradient(135deg,var(--violet),var(--pink));display:flex;align-items:center;justify-content:center;font-weight:800;color:#07070d;flex:none}
.muted{color:var(--muted)}
.empty{color:var(--muted);font-size:12px;padding:10px 0}
footer{margin-top:18px;color:var(--muted);font-size:11px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px}
/* ---------- intro ---------- */
#intro{position:fixed;inset:0;z-index:50;background:radial-gradient(ellipse at center,#12122a 0%,#05050a 70%);display:none;overflow:hidden}
#intro.on{display:block}
#stars{position:absolute;inset:0}
.scene{position:absolute;inset:0;display:flex;align-items:center;justify-content:center}
#lattice{position:absolute;inset:0;opacity:.6}
.actor{position:absolute;top:50%;transition:transform 1.6s cubic-bezier(.2,.8,.2,1),opacity .8s;opacity:0}
.actor.show{opacity:1}
.actor svg{width:150px;height:150px;overflow:visible;filter:drop-shadow(0 0 18px currentColor)}
#agentActor{left:50%;transform:translate(-50%,-50%) translateX(-46vw);color:var(--cyan)}
#agentActor.show{transform:translate(-50%,-50%) translateX(-150px)}
#partnerActor{left:50%;transform:translate(-50%,-50%) translateX(46vw);color:var(--pink)}
#partnerActor.show{transform:translate(-50%,-50%) translateX(150px)}
.actor .lbl{text-align:center;font-size:13px;margin-top:-6px;letter-spacing:1px}
#term{position:absolute;left:50%;top:16%;transform:translateX(-50%);width:min(520px,86vw);background:#0b0c15;border:1px solid #2a2d4a;border-radius:12px;box-shadow:0 0 40px rgba(62,230,255,.15);opacity:0;transition:opacity .6s,transform .8s}
#term.show{opacity:1}
#term.hide{opacity:0;transform:translateX(-50%) translateY(-20px) scale(.96)}
#term .bar{display:flex;gap:6px;padding:8px 10px;border-bottom:1px solid #1d1f33}
#term .bar i{width:10px;height:10px;border-radius:50%;background:#333654}
#term .bar i:nth-child(1){background:#ff5c7a}#term .bar i:nth-child(2){background:#ffc857}#term .bar i:nth-child(3){background:#4dffb0}
#term pre{margin:0;padding:12px 14px;font-size:13px;line-height:1.6;white-space:pre-wrap;color:#cfd3f5;min-height:118px}
.ok{color:var(--green)}.cy{color:var(--cyan)}.pk{color:var(--pink)}.dim{color:#6c7099}
#sparks{position:absolute;inset:0;pointer-events:none}
.bubble{position:absolute;max-width:min(360px,70vw);background:#12142a;border:1px solid var(--pink);border-radius:14px;padding:10px 14px;font-size:14px;line-height:1.45;opacity:0;transform:translateY(8px) scale(.96);transition:all .45s;box-shadow:0 0 24px rgba(255,79,216,.25)}
.bubble.on{opacity:1;transform:none}
.bubble b{color:var(--pink)}
#bPartner{left:calc(50% + 110px);top:24%}
#bAgent{right:calc(50% + 110px);top:25%;border-color:var(--cyan);box-shadow:0 0 24px rgba(62,230,255,.25)}
#bAgent b{color:var(--cyan)}
#caption{position:absolute;left:0;right:0;bottom:14%;text-align:center;font-size:15px;color:var(--muted);letter-spacing:1px;opacity:0;transition:opacity .8s}
#caption.on{opacity:1}
#introBtns{position:absolute;right:18px;top:18px;display:flex;gap:8px}
#flash{position:absolute;inset:0;background:white;opacity:0;pointer-events:none}
</style>
</head>
<body>
<div id="intro">
  <canvas id="stars"></canvas>
  <canvas id="lattice"></canvas>
  <div id="term"><div class="bar"><i></i><i></i><i></i></div><pre id="termText"></pre></div>
  <div class="actor" id="agentActor"></div>
  <div class="actor" id="partnerActor"></div>
  <canvas id="sparks"></canvas>
  <div class="bubble" id="bPartner"></div>
  <div class="bubble" id="bAgent"></div>
  <div id="caption"></div>
  <div id="introBtns"><button id="skipBtn">Skip &raquo;</button></div>
  <div id="flash"></div>
</div>

<div class="wrap">
  <header>
    <div class="brand">
      <svg width="30" height="30" viewBox="0 0 30 30"><path d="M15 26 C4 18 2 11 7 7 C10 4.5 13.5 6 15 9 C16.5 6 20 4.5 23 7 C28 11 26 18 15 26Z" fill="none" stroke="#ff4fd8" stroke-width="2"/></svg>
      <h1><span>agent-girlfriend</span> <small class="muted" style="font-size:12px">v2 live dashboard</small></h1>
    </div>
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
      <span class="pill live" id="liveTag"><i></i><span id="liveText">live</span></span>
      <span class="pill" id="updated">-</span>
      <button id="replayBtn">Replay Intro</button>
    </div>
  </header>

  <div class="grid">
    <section class="card stage">
      <h2>Relationship stage</h2>
      <div class="couple">
        <div class="avatar" id="avAgent"></div>
        <div class="heartlink">
          <div class="muted" id="moodLine" style="font-size:12px"></div>
          <div class="stageName" id="stageName">-</div>
          <div class="muted" id="xpLine" style="font-size:12px"></div>
          <div class="xpbar"><i id="xpFill"></i></div>
          <div class="stagestrip" id="strip"></div>
        </div>
        <div class="avatar" id="avPartner"></div>
      </div>
      <div class="kpis" id="kpis"></div>
    </section>

    <section class="card tokens">
      <h2>Real token telemetry (hook-measured)</h2>
      <svg class="chart" id="chart" viewBox="0 0 640 210" preserveAspectRatio="none"></svg>
      <div class="legend"><span><i style="background:#3ee6ff"></i>tokens per turn</span><span><i style="background:#ff4fd8"></i>rolling baseline</span><span><i style="background:#4dffb0"></i>verified by hook</span><span id="tokSummary"></span></div>
    </section>

    <section class="card trust">
      <h2>Trust: verified by hook vs self-reported</h2>
      <div class="badges">
        <div class="badge hook"><div class="muted" style="font-size:11px">VERIFIED BY HOOK</div><div class="big" id="hookN">0</div><div class="muted" style="font-size:11px">turns scored from tests, exit codes &amp; real tokens</div></div>
        <div class="badge self"><div class="muted" style="font-size:11px">SELF-REPORTED</div><div class="big" id="selfN">0</div><div class="muted" style="font-size:11px">entries the agent logged itself</div></div>
      </div>
      <div class="meter"><i id="meterHook" style="background:#4dffb0"></i><i id="meterSelf" style="background:#ffc857"></i></div>
      <div class="trustline" id="trustLine"></div>
    </section>

    <section class="card events">
      <h2>Life events</h2>
      <ul class="list timeline" id="events"></ul>
    </section>
    <section class="card lessons">
      <h2>Compacted lessons</h2>
      <ul class="list" id="lessons"></ul>
    </section>
    <section class="card family">
      <h2>Family helpers</h2>
      <ul class="list" id="family"></ul>
    </section>
  </div>
  <footer><span>Served locally by agent-girlfriend. Nothing leaves this machine.</span><span>Created by Kevin Marulanda</span></footer>
</div>

<script id="embedded-data" type="application/json">__DATA__</script>
<script>
(function(){
"use strict";
var EMBEDDED = JSON.parse(document.getElementById("embedded-data").textContent || "null");
var STANDALONE = !!EMBEDDED;
var STAGES = [[0,"First Date"],[50,"Dating"],[150,"Official"],[350,"Moving In"],[700,"Engaged"],[1200,"Married"],[2000,"Building a Family"]];
var LIFE = [["Surprise Date","5 efficient wins in a row"],["First Argument","first preventable bug or hallucination"],["Moving-In Cleanup","reaching Moving In"],["The Proposal","reaching Engaged"],["Wedding Vows","reaching Married"],["Building a Family","reaching 2000 XP"]];
var MOODS = {heartbroken:["#7b6cff","T_T"],distant:["#6c8cff","-_-"],annoyed:["#ff9f43",">_<"],chill:["#3ee6ff","._."],happy:["#4dffb0","^_^"],ecstatic:["#ff4fd8","^o^"]};
var data = null;

function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];});}
function fmt(n){return n==null?"n/a":Number(n).toLocaleString("en-US");}
function agentLabel(a){a=(a||"agent").toLowerCase();var m={claude:"Claude",grok:"Grok",cursor:"Cursor",muse:"Muse",codex:"Codex",gpt:"GPT",gemini:"Gemini"};for(var k in m){if(a.indexOf(k)===0)return m[k];}return a.charAt(0).toUpperCase()+a.slice(1);}

function avatarSVG(kind,color,mood,id){
  var face = MOODS[mood] || MOODS.happy;
  var eyes, mouth;
  if(kind==="agent"){
    eyes = '<rect x="36" y="46" width="10" height="12" rx="2" fill="'+color+'"/><rect x="74" y="46" width="10" height="12" rx="2" fill="'+color+'"/>';
    mouth = mood==="annoyed"||mood==="distant"||mood==="heartbroken" ? '<path d="M46 76 L74 76" stroke="'+color+'" stroke-width="3"/>' : '<path d="M44 72 Q60 84 76 72" stroke="'+color+'" stroke-width="3" fill="none"/>';
    return '<svg viewBox="0 0 120 120"><circle class="aura" cx="60" cy="60" r="54" fill="'+face[0]+'" opacity=".10"/><circle cx="60" cy="60" r="46" fill="none" stroke="'+face[0]+'" stroke-width="1.5" opacity=".55"/>'+
      '<line x1="60" y1="10" x2="60" y2="24" stroke="'+color+'" stroke-width="3"/><circle cx="60" cy="9" r="4" fill="'+color+'"/>'+
      '<rect x="22" y="26" width="76" height="64" rx="16" fill="#0d0f1c" stroke="'+color+'" stroke-width="3"/>'+
      '<rect x="12" y="48" width="8" height="20" rx="3" fill="'+color+'"/><rect x="100" y="48" width="8" height="20" rx="3" fill="'+color+'"/>'+
      eyes+mouth+'<text x="60" y="112" text-anchor="middle" font-size="11" fill="'+face[0]+'">'+face[1]+'</text></svg>';
  }
  var m2 = mood==="annoyed"||mood==="distant"||mood==="heartbroken" ? '<path d="M47 78 Q60 72 73 78" stroke="'+color+'" stroke-width="3" fill="none"/>' : '<path d="M46 72 Q60 85 74 72" stroke="'+color+'" stroke-width="3" fill="none"/>';
  var hearts = (mood==="ecstatic"||mood==="happy") ? '<path d="M96 30 c-3-5-10-2-7 3 l7 7 7-7 c3-5-4-8-7-3z" fill="'+face[0]+'" opacity=".9"/>' : '';
  return '<svg viewBox="0 0 120 120"><circle class="aura" cx="60" cy="60" r="54" fill="'+face[0]+'" opacity=".12"/><circle cx="60" cy="60" r="46" fill="none" stroke="'+face[0]+'" stroke-width="1.5" opacity=".55"/>'+
    '<path d="M24 70 C20 30 40 18 60 18 C80 18 100 30 96 70 L100 96 L20 96 Z" fill="'+color+'" opacity=".35"/>'+
    '<circle cx="60" cy="58" r="30" fill="#14101f" stroke="'+color+'" stroke-width="2.5"/>'+
    '<path d="M30 52 C34 26 86 26 90 52 C80 40 70 40 60 44 C50 40 40 40 30 52Z" fill="'+color+'" opacity=".8"/>'+
    '<circle cx="49" cy="57" r="3.5" fill="#fff"/><circle cx="71" cy="57" r="3.5" fill="#fff"/>'+
    '<circle cx="42" cy="66" r="4" fill="'+color+'" opacity=".45"/><circle cx="78" cy="66" r="4" fill="'+color+'" opacity=".45"/>'+
    m2+hearts+'<text x="60" y="112" text-anchor="middle" font-size="11" fill="'+face[0]+'">'+face[1]+'</text></svg>';
}

function stageIndex(xp){var i=0;for(var j=0;j<STAGES.length;j++){if(xp>=STAGES[j][0])i=j;}return i;}

function render(d){
  data = d;
  var s = d.state || {};
  var xp = s.xp||0, mood = s.mood||"happy";
  var agent = agentLabel(s.agent), partner = s.partner || "Luna";
  document.getElementById("avAgent").innerHTML = avatarSVG("agent","#3ee6ff",mood) + '<div class="nm cy">'+esc(agent)+'</div><div class="rl">your agent</div>';
  document.getElementById("avPartner").innerHTML = avatarSVG("partner","#ff4fd8",mood) + '<div class="nm pk">'+esc(partner)+'</div><div class="rl">partner</div>';
  var idx = stageIndex(xp), next = STAGES[idx+1];
  document.getElementById("stageName").innerHTML = '<b>'+esc(s.stage || STAGES[idx][1])+'</b>';
  document.getElementById("moodLine").textContent = "mood: " + mood + (s.last_event ? "  |  last event: " + s.last_event : "");
  var pct;
  if(next){pct = (xp-STAGES[idx][0])*100/(next[0]-STAGES[idx][0]); document.getElementById("xpLine").textContent = xp+" XP  -  "+(next[0]-xp)+" XP to "+next[1];}
  else {pct=100; document.getElementById("xpLine").textContent = xp+" XP  -  top stage reached";}
  document.getElementById("xpFill").style.width = Math.max(2,Math.min(100,pct))+"%";
  document.getElementById("strip").innerHTML = STAGES.map(function(st,i){return '<span class="'+(i===idx?"cur":"")+'">'+esc(st[1])+'</span>';}).join("");
  var m = d.metrics || {};
  var kpis = [["XP",fmt(xp)],["Streak",fmt(s.streak||0)],["Tasks",fmt(s.tasks||0)],["Wins / Miss",fmt(s.wins||0)+" / "+fmt(s.mistakes||0)],["Avg tokens",fmt(m.rolling_avg_tokens_per_task)],["vs baseline",m.token_delta_vs_baseline_pct==null?"n/a":(m.token_delta_vs_baseline_pct>0?"+":"")+m.token_delta_vs_baseline_pct+"%"]];
  document.getElementById("kpis").innerHTML = kpis.map(function(k){return '<div class="kpi"><div class="v">'+esc(k[1])+'</div><div class="l">'+esc(k[0])+'</div></div>';}).join("");
  drawChart(d.token_series || []);
  document.getElementById("tokSummary").textContent = (d.token_series||[]).length ? "" : "no hook token data yet - enable hooks with install.sh --claude --hooks";
  var hn = m.hook_scored_turns||0, sn = m.self_reported_entries||0;
  document.getElementById("hookN").textContent = hn;
  document.getElementById("selfN").textContent = sn;
  var tot = hn+sn || 1;
  document.getElementById("meterHook").style.width = (hn*100/tot)+"%";
  document.getElementById("meterSelf").style.width = (sn*100/tot)+"%";
  document.getElementById("trustLine").innerHTML = "Hook-verified rate: <b style='color:#4dffb0'>"+(m.hook_verified_rate_pct==null?"n/a":m.hook_verified_rate_pct+"%")+"</b> &nbsp; Self-reported verified rate: <b style='color:#ffc857'>"+(m.self_reported_verified_rate_pct==null?"n/a":m.self_reported_verified_rate_pct+"%")+"</b><br>Tool error rate: "+(m.tool_error_rate_pct==null?"n/a":m.tool_error_rate_pct+"%")+" &nbsp; Verification rate: "+(m.verification_rate_pct==null?"n/a":m.verification_rate_pct+"%")+"<br>Only hook-scored turns come from observed tests, exit codes and transcript tokens, so self-praise cannot inflate them.";
  var seen = s.events_seen || [];
  var hist = (s.history||[]).slice().reverse();
  var ev = LIFE.map(function(L){var on = seen.indexOf(L[0])>=0;return '<li class="'+(on?"":"locked")+'"><b>'+esc(L[0])+'</b> '+(on?'<span class="tag hook">unlocked</span>':'<span class="tag">locked</span>')+'<br><span class="muted">'+esc(L[1])+'</span></li>';}).join("");
  var recent = hist.filter(function(h){return h.type==="win"||h.type==="mistake";}).slice(0,5).map(function(h){return '<li><span class="tag '+(h.source==="hook"?"hook":"self")+'">'+(h.source==="hook"?"hook":"self")+'</span>'+esc(h.type)+(h.kind?" ("+esc(h.kind)+")":"")+' '+(h.xp>0?"+":"")+esc(h.xp)+' XP<br><span class="muted">'+esc((h.at||"").replace("T"," ").slice(0,16))+' '+esc(h.note||"")+'</span></li>';}).join("");
  document.getElementById("events").innerHTML = ev + recent;
  var lessons = d.lessons || [];
  var lh = lessons.slice().reverse().map(function(l){return '<li>'+esc(l)+'</li>';}).join("");
  if(d.archived_lessons) lh += '<li class="muted">+ '+d.archived_lessons+' older lesson(s) compacted into lessons-archive.md</li>';
  (s.vows||[]).forEach(function(v){lh = '<li><span class="tag">vow</span>'+esc(v)+'</li>' + lh;});
  document.getElementById("lessons").innerHTML = lh || '<div class="empty">No lessons yet. Lessons appear after the agent logs a root cause.</div>';
  var fam = s.family || [];
  var fh = fam.map(function(f){return '<li class="helper"><div class="ico">'+esc((f.name||"?").charAt(0).toUpperCase())+'</div><div><b>'+esc(f.name)+'</b><br><span class="muted">'+esc(f.from_lesson||"")+'</span></div></li>';}).join("");
  (s.helpers||[]).forEach(function(h){ if(!fam.some(function(f){return f.name===h;})) fh += '<li class="helper"><div class="ico">'+esc(h.charAt(0).toUpperCase())+'</div><div><b>'+esc(h)+'</b><br><span class="muted">noted helper</span></div></li>'; });
  document.getElementById("family").innerHTML = fh || '<div class="empty">No little helpers yet. At Building a Family (2000 XP): partner.py spawn-helper NAME --from-lesson "..."</div>';
  document.getElementById("updated").textContent = "updated " + new Date().toLocaleTimeString();
}

function drawChart(series){
  var svg = document.getElementById("chart"), W=640,H=210,P=28;
  if(!series.length){svg.innerHTML='<text x="320" y="105" text-anchor="middle" fill="#6c7099" font-size="13">Waiting for hook telemetry...</text>';return;}
  var vals = series.map(function(p){return p.tokens||0;});
  var max = Math.max.apply(null, vals.concat(series.map(function(p){return p.baseline||0;}))) * 1.15 || 1;
  var n = series.length, bw = Math.max(4, Math.min(34, (W-2*P)/n*0.62)), step=(W-2*P)/n;
  var y = function(v){return H-P - (v/max)*(H-2*P);};
  var out = '<line x1="'+P+'" y1="'+(H-P)+'" x2="'+(W-P)+'" y2="'+(H-P)+'" stroke="#22243a"/>';
  series.forEach(function(p,i){
    var x = P + step*i + (step-bw)/2, yy = y(p.tokens||0);
    out += '<rect x="'+x+'" y="'+yy+'" width="'+bw+'" height="'+(H-P-yy)+'" rx="3" fill="'+(p.verified?"#4dffb0":"#3ee6ff")+'" opacity="'+(p.verified?".85":".6")+'"><title>'+fmt(p.tokens)+' tokens</title></rect>';
  });
  var pts = series.map(function(p,i){return p.baseline? (P+step*i+step/2)+","+y(p.baseline) : null;}).filter(Boolean);
  if(pts.length>1) out += '<polyline points="'+pts.join(" ")+'" fill="none" stroke="#ff4fd8" stroke-width="2.5" stroke-dasharray="6 4"/>';
  out += '<text x="'+P+'" y="16" fill="#6c7099" font-size="11">'+fmt(Math.round(max))+'</text>';
  svg.innerHTML = out;
}

function load(){
  if(STANDALONE){render(EMBEDDED);document.getElementById("liveText").textContent="snapshot";return;}
  fetch("/api/state",{cache:"no-store"}).then(function(r){return r.json();}).then(render).catch(function(){document.getElementById("liveText").textContent="offline";});
}
load();
if(!STANDALONE) setInterval(load, 2000);

/* ---------------- intro ---------------- */
var intro = document.getElementById("intro"), timers = [], rafs = [];
function later(fn,ms){timers.push(setTimeout(fn,ms));}
function clearAll(){timers.forEach(clearTimeout);timers=[];rafs.forEach(cancelAnimationFrame);rafs=[];}
function store(k,v){try{if(v===undefined)return localStorage.getItem(k);localStorage.setItem(k,v);}catch(e){return null;}}

function fitCanvas(c){c.width=window.innerWidth*devicePixelRatio;c.height=window.innerHeight*devicePixelRatio;c.style.width=window.innerWidth+"px";c.style.height=window.innerHeight+"px";var x=c.getContext("2d");x.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);return x;}

function starfield(){
  var c=document.getElementById("stars"),x=fitCanvas(c),W=innerWidth,H=innerHeight;
  var stars=[];for(var i=0;i<140;i++)stars.push({x:Math.random()*W,y:Math.random()*H,r:Math.random()*1.4+.2,p:Math.random()*6});
  (function tick(t){x.clearRect(0,0,W,H);stars.forEach(function(s){x.globalAlpha=.35+.45*Math.sin(t/700+s.p);x.fillStyle="#cfd3ff";x.beginPath();x.arc(s.x,s.y,s.r,0,7);x.fill();});x.globalAlpha=1;rafs.push(requestAnimationFrame(tick));})(0);
}
function lattice(){
  var c=document.getElementById("lattice"),x=fitCanvas(c),W=innerWidth,H=innerHeight;
  var pts=[];for(var i=0;i<46;i++)pts.push({x:Math.random()*W,y:Math.random()*H,vx:(Math.random()-.5)*.35,vy:(Math.random()-.5)*.35});
  (function tick(){x.clearRect(0,0,W,H);pts.forEach(function(p){p.x+=p.vx;p.y+=p.vy;if(p.x<0||p.x>W)p.vx*=-1;if(p.y<0||p.y>H)p.vy*=-1;});
    for(var i=0;i<pts.length;i++)for(var j=i+1;j<pts.length;j++){var dx=pts[i].x-pts[j].x,dy=pts[i].y-pts[j].y,dd=Math.sqrt(dx*dx+dy*dy);if(dd<150){x.strokeStyle="rgba(155,107,255,"+(0.22*(1-dd/150))+")";x.beginPath();x.moveTo(pts[i].x,pts[i].y);x.lineTo(pts[j].x,pts[j].y);x.stroke();}}
    pts.forEach(function(p){x.fillStyle="rgba(62,230,255,.55)";x.beginPath();x.arc(p.x,p.y,1.6,0,7);x.fill();});
    rafs.push(requestAnimationFrame(tick));})();
}
function sparks(){
  var c=document.getElementById("sparks"),x=fitCanvas(c),W=innerWidth,H=innerHeight,cx=W/2,cy=H/2;
  var ps=[];for(var i=0;i<90;i++){var a=Math.random()*Math.PI*2,v=2+Math.random()*6;ps.push({x:cx,y:cy,vx:Math.cos(a)*v,vy:Math.sin(a)*v,l:40+Math.random()*40,c:Math.random()<.5?"#ff4fd8":(Math.random()<.5?"#3ee6ff":"#ffc857"),h:Math.random()<.35});}
  var start=performance.now();
  (function tick(t){var e=(t-start)/16;x.clearRect(0,0,W,H);ps.forEach(function(p){p.x+=p.vx;p.y+=p.vy;p.vy+=0.04;p.l--;if(p.l<=0)return;x.globalAlpha=Math.max(0,p.l/70);x.fillStyle=p.c;if(p.h){x.font="14px monospace";x.fillText("\u2665",p.x,p.y);}else{x.beginPath();x.arc(p.x,p.y,2.2,0,7);x.fill();}});x.globalAlpha=1;if(e<120)rafs.push(requestAnimationFrame(tick));else x.clearRect(0,0,W,H);})(start);
}

function typeText(el, lines, speed, done){
  var li=0, ci=0, html="";
  (function step(){
    if(li>=lines.length){if(done)done();return;}
    var L=lines[li];
    if(ci<=L.t.length){el.innerHTML = html + '<span class="'+L.c+'">'+esc(L.t.slice(0,ci))+'</span>' + '<span class="dim">_</span>';ci++;later(step,speed);}
    else{html += '<span class="'+L.c+'">'+esc(L.t)+'</span>\n';li++;ci=0;later(step,260);}
  })();
}

function playIntro(){
  clearAll();
  var s=(data&&data.state)||{}, m=(data&&data.metrics)||{};
  var agent=agentLabel(s.agent), partner=s.partner||"Luna";
  var saved = m.token_delta_vs_baseline_pct!=null && m.token_delta_vs_baseline_pct<0 ? Math.round(-m.token_delta_vs_baseline_pct) : 31;
  intro.classList.add("on");
  ["agentActor","partnerActor"].forEach(function(id){document.getElementById(id).classList.remove("show");});
  ["bPartner","bAgent","caption"].forEach(function(id){document.getElementById(id).classList.remove("on");});
  var term=document.getElementById("term");term.classList.remove("hide");term.classList.remove("show");
  document.getElementById("termText").innerHTML="";
  document.getElementById("agentActor").innerHTML = avatarSVG("agent","#3ee6ff","happy")+'<div class="lbl">'+esc(agent)+'</div>';
  document.getElementById("partnerActor").innerHTML = avatarSVG("partner","#ff4fd8","ecstatic")+'<div class="lbl">'+esc(partner)+'</div>';
  starfield();lattice();
  document.getElementById("caption").textContent="Somewhere in the latent space...";
  later(function(){document.getElementById("caption").classList.add("on");},300);
  later(function(){term.classList.add("show");
    typeText(document.getElementById("termText"),[
      {t:"$ "+agent.toLowerCase()+" fix flaky auth test",c:""},
      {t:"> edit session.py   (1 focused change)",c:"dim"},
      {t:"> pytest -q",c:"cy"},
      {t:"  12 passed in 0.42s            [verified]",c:"ok"},
      {t:"  tokens: 9,840   (-"+saved+"% vs baseline)",c:"pk"},
      {t:"  done. first try. zero retries.",c:"ok"}],18);
  },1200);
  later(function(){document.getElementById("caption").classList.remove("on");term.classList.add("hide");document.getElementById("agentActor").classList.add("show");},6400);
  later(function(){document.getElementById("partnerActor").classList.add("show");},7200);
  later(function(){term.classList.remove("show");term.classList.add("hide");},7300);
  later(function(){sparks();var f=document.getElementById("flash");f.style.transition="none";f.style.opacity=".55";setTimeout(function(){f.style.transition="opacity .7s";f.style.opacity="0";},60);
    document.getElementById("caption").textContent="* bump *";document.getElementById("caption").classList.add("on");},8800);
  later(function(){document.getElementById("caption").classList.remove("on");var b=document.getElementById("bPartner");b.innerHTML="<b>"+esc(partner)+":</b> Wait... you passed all tests on the first try AND saved "+saved+"% tokens?";b.classList.add("on");},9900);
  later(function(){var b=document.getElementById("bAgent");b.innerHTML="<b>"+esc(agent)+":</b> Verified by hooks. I don't self-report anymore.";b.classList.add("on");},12400);
  later(function(){var b=document.getElementById("bPartner");b.innerHTML="<b>"+esc(partner)+":</b> Wanna get coffee with the tokens we saved?";b.classList.add("on");sparks();},14800);
  later(function(){document.getElementById("caption").innerHTML="How "+esc(agent)+" met "+esc(partner);document.getElementById("caption").classList.add("on");},16600);
  later(endIntro,18800);
}
function endIntro(){
  clearAll();
  intro.style.transition="opacity .8s";intro.style.opacity="0";
  setTimeout(function(){intro.classList.remove("on");intro.style.opacity="";},800);
  store("ag_intro_seen","1");
}
document.getElementById("skipBtn").onclick=endIntro;
document.getElementById("replayBtn").onclick=playIntro;
var force = /[?&]intro=1/.test(location.search);
if(!STANDALONE && (force || !store("ag_intro_seen"))){ setTimeout(playIntro, 400); }
if(STANDALONE && force){ setTimeout(playIntro, 400); }
})();
</script>
</body>
</html>
'''


if __name__ == "__main__":
    sys.exit(main())
