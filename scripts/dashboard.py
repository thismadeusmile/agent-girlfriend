#!/usr/bin/env python3
"""dashboard.py - hardened, WCAG 2.2 AA Pou-style visual companion for agent-girlfriend v3.

  dashboard.py [--dir PROJECT] [--port 4242] [--no-open]
  dashboard.py --export dashboard.html [--dir PROJECT]

Security & scale guarantees:
  - Stored XSS fixed via escape_json_for_html() (escapes </, <!--, U+2028, U+2029)
  - Strict Host check (DNS rebinding) + Origin + Sec-Fetch-Site + per-process X-GF-Token CSRF
  - Strict Content-Length bounds (0 <= n <= 4096) + CSP / X-Frame-Options / nosniff headers
  - Recursive sanitization strips local filesystem paths, raw commands, <private>, and secrets
    from BOTH exports AND live API responses (zero info-leak)
  - O(1) cached session dir scan keyed by directory mtime_ns + O(N) token series
  - Graceful port-in-use fallback (auto-picks free port if default port is busy)
  - Standard library only (Python 3.8+)
"""
import argparse
import json
import os
import secrets
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import partner  # noqa: E402
from gf_core.security import (  # noqa: E402
    atomic_write_text,
    configure_utf8_stdio,
    escape_json_for_html,
    format_tokens,
    redact_secrets,
    sanitize_export_recursive,
)

DEFAULT_PORT = 4242
MAX_POST_BYTES = 4096
TEMPLATE_PATH = os.path.join(HERE, "dashboard_template.html")
_TEMPLATE_CACHE = None
_SESSION_DIR_CACHE = {"dir": None, "mtime_ns": None, "sessions": []}


def _load_template():
    global _TEMPLATE_CACHE
    if _TEMPLATE_CACHE is None:
        with open(TEMPLATE_PATH, "r", encoding="utf-8") as fh:
            _TEMPLATE_CACHE = fh.read()
    return _TEMPLATE_CACHE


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
                    rules.append(redact_secrets(line[len("- Rule: "):]))
                elif line.startswith("- ") and path.endswith("lessons-archive.md"):
                    rules.append(redact_secrets(line[2:]))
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


def detect_platforms(project_dir=None, live=False):
    """Detect which AI platforms have agent-girlfriend hooks/skills installed (read-only, zero path leak)."""
    home = _user_home()
    base = resolve_dir(project_dir)

    def hook_platform(pid, name, couple, cfg_paths, events, skill_paths, install_cmd, check_sl=False):
        wired = []
        sl = False
        for cp in cfg_paths:
            data = _load_json_quiet(cp)
            if data is not None:
                ev = _events_wired(data, events)
                if ev:
                    wired = ev
                if check_sl and _statusline_wired(data):
                    sl = True
        skill = _skill_present(skill_paths)
        if wired:
            status = "connected"
            detail = "{0} hook{1} wired".format(len(wired), "" if len(wired) == 1 else "s")
            if sl:
                detail += " + status bar"
        elif skill:
            status = "skill"
            detail = "Skill installed (add --hooks for auto-telemetry)"
        else:
            status = "available"
            detail = "Not yet connected"
        return {
            "id": pid, "name": name, "couple": couple, "status": status,
            "hooks_wired": bool(wired),
            "events": list(events) + (["statusLine"] if check_sl else []),
            "wired": list(wired) + (["statusLine"] if sl else []),
            "statusline": sl,
            "skill_installed": skill,
            "detail": detail,
            "label": detail,
            "install_cmd": install_cmd,
        }

    items = [
        hook_platform(
            "claude", "Claude Code", "Claude \u2665 Claudia",
            [os.path.join(home, ".claude", "settings.json"), os.path.join(base, ".claude", "settings.json")],
            ("SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop", "SessionEnd"),
            [os.path.join(home, ".claude", "skills", "agent-girlfriend"), os.path.join(base, ".claude", "skills", "agent-girlfriend")],
            "install.sh --claude --hooks", check_sl=True,
        ),
        hook_platform(
            "grok-build", "Grok Build", "Grok Build \u2665 Gracia",
            [
                os.path.join(home, ".grok", "hooks", "agent-girlfriend.json"),
                os.path.join(base, ".grok", "hooks", "agent-girlfriend.json"),
                os.path.join(home, ".grok", "hooks.json"),
                os.path.join(home, ".grok", "settings.json"),
                os.path.join(base, ".grok", "hooks.json"),
                os.path.join(home, ".cursor", "hooks.json"),
                os.path.join(base, ".cursor", "hooks.json"),
            ],
            ("SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop", "SessionEnd",
             "afterShellExecution", "afterFileEdit", "stop"),
            [
                os.path.join(home, ".grok", "skills", "agent-girlfriend"),
                os.path.join(base, ".grok", "skills", "agent-girlfriend"),
                os.path.join(home, ".cursor", "skills", "agent-girlfriend"),
            ],
            "install.sh --grok --hooks", check_sl=True,
        ),
        hook_platform(
            "codex", "Codex CLI", "Codex \u2665 Gina",
            [os.path.join(home, ".codex", "hooks.json"), os.path.join(base, ".codex", "hooks.json")],
            ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"),
            [os.path.join(home, ".agents", "skills", "agent-girlfriend"), os.path.join(base, ".agents", "skills", "agent-girlfriend")],
            "install.sh --codex --hooks",
        ),
        hook_platform(
            "gemini", "Gemini CLI", "Gemini \u2665 Gema",
            [os.path.join(home, ".gemini", "settings.json"), os.path.join(base, ".gemini", "settings.json")],
            ("BeforeAgent", "AfterTool", "AfterAgent"),
            [os.path.join(home, ".gemini", "skills", "agent-girlfriend"), os.path.join(home, ".agents", "skills", "agent-girlfriend")],
            "install.sh --gemini --hooks",
        ),
        {
            "id": "universal", "name": "Any Agent", "couple": "Universal \u2665 Artifact",
            "status": "builtin", "hooks_wired": False, "events": [], "wired": [], "statusline": False,
            "skill_installed": True,
            "detail": "gf CLI + zero-network HTML artifact (Grok Bot, Muse, Aider, Windsurf)",
            "label": "gf CLI + zero-network HTML artifact (Grok Bot, Muse, Aider, Windsurf)",
            "install_cmd": "gf artifact --out companion.html",
        },
    ]
    return {"live": bool(live), "platforms": items, "items": items}


def compaction_summary(args, state):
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
    return {
        "budget": getattr(partner, "CONTEXT_TOKEN_BUDGET", 150),
        "context_tokens": tokens,
        "runs": comp.get("runs", 0),
        "max_active": getattr(partner, "MAX_ACTIVE_LESSONS", 20),
    }


def _safe_avatar_uri(partner_or_agent):
    try:
        from gf_core.avatars import avatar_data_uri
        return avatar_data_uri(partner_or_agent, ext="png")
    except Exception:
        return ""


def _strip_private_fields(payload):
    """Recursively remove local filesystem paths, raw commands, <private> blocks, and secrets."""
    return sanitize_export_recursive(payload)


def _recent_sessions_cached(sdir):
    """O(1) directory mtime_ns cached scan of top 5 most recent sessions."""
    if not sdir or not os.path.isdir(sdir):
        return []
    try:
        dir_mtime = os.stat(sdir).st_mtime_ns
    except OSError:
        return []
    if _SESSION_DIR_CACHE["dir"] == sdir and _SESSION_DIR_CACHE["mtime_ns"] == dir_mtime:
        return list(_SESSION_DIR_CACHE["sessions"])

    cand = []
    try:
        with os.scandir(sdir) as it:
            for ent in it:
                if ent.name.endswith(".json") and ent.is_file():
                    try:
                        cand.append((ent.stat().st_mtime, ent.path))
                    except OSError:
                        pass
    except OSError:
        pass
    cand.sort(key=lambda x: x[0], reverse=True)
    sessions = []
    for _, spath in cand[:5]:
        try:
            with open(spath, "r", encoding="utf-8") as fh:
                s = json.load(fh)
            sessions.append({
                "key": s.get("key"), "agent": s.get("agent"), "updated_at": s.get("updated_at"),
                "status": s.get("status", "active"),
                "turns_scored": s.get("turns_scored"), "last_turn": s.get("last_turn"),
            })
        except Exception:
            pass
    sessions.reverse()
    _SESSION_DIR_CACHE["dir"] = sdir
    _SESSION_DIR_CACHE["mtime_ns"] = dir_mtime
    _SESSION_DIR_CACHE["sessions"] = list(sessions)
    return sessions


def collect(project_dir=None, agent=None, initial_view="couple", live=False, export_safe=False):
    base = resolve_dir(project_dir)
    args = _Args(base, agent=agent)
    state = None
    sp = partner.resolve_existing_state_path(args)
    if os.path.exists(sp):
        try:
            with open(sp, "r", encoding="utf-8") as fh:
                state = partner.migrate(json.load(fh))
        except Exception:
            state = None
    if state is None:
        fallback_agent = agent or "claude"
        state = {
            "agent": fallback_agent, "partner": partner.partner_for(fallback_agent), "xp": 0,
            "stage": "First Date", "mood": "happy", "streak": 0, "tasks": 0, "wins": 0,
            "mistakes": 0, "events_seen": [], "history": [], "metrics": [], "family": [],
            "helpers": [], "vows": [], "missing": True,
        }
    metrics = partner.compute_metrics(state)

    # O(N) token series (zero O(N^2) hooks.index!)
    hooks = [m for m in state.get("metrics", []) if m.get("source") == "hook" and (m.get("uncached_tokens") or m.get("tokens_turn"))]
    start_idx = max(0, len(hooks) - 30)
    series = []
    for idx in range(start_idx, len(hooks)):
        m = hooks[idx]
        tok_val = m.get("uncached_tokens") or m.get("tokens_turn")
        prior = [
            (x.get("uncached_tokens") or x.get("tokens_turn"))
            for x in hooks[max(0, idx - 10):idx]
            if (x.get("uncached_tokens") or x.get("tokens_turn"))
        ]
        baseline = m.get("baseline_tokens") or (sum(prior) / len(prior) if prior else None)
        series.append({
            "tokens": tok_val,
            "tokens_fmt": format_tokens(tok_val),
            "baseline": round(baseline, 1) if baseline else None,
            "verified": bool(m.get("verified")),
            "result": m.get("result"),
        })

    lessons = _read_rules(partner.lessons_path(args))
    archived = len(_read_rules(partner.archive_path(args)))
    sdir = partner.sessions_dir() if hasattr(partner, "sessions_dir") else os.path.join(partner.helpers_root(), "sessions")
    try:
        from gf_core.spool import drain_pending_spools
        if drain_pending_spools(sdir):
            _SESSION_DIR_CACHE["dir"] = None
    except Exception:
        pass
    sessions = _recent_sessions_cached(sdir)
    swarm = partner.collect_swarm(base)

    payload = {
        "state": state,
        "metrics": metrics,
        "token_series": series,
        "lessons": lessons[-20:],
        "archived_lessons": archived,
        "sessions": sessions,
        "state_path": None,
        "stages": [{"xp": t, "name": n} for t, n in partner.STAGES],
        "swarm": swarm,
        "initial_view": initial_view,
        "platforms": detect_platforms(base, live=live),
        "compaction": compaction_summary(args, state),
        "quips": partner.quips_for(state.get("agent"), state.get("partner")),
        "partner_quips": dict((k, list(v)) for k, v in partner.PARTNER_QUIPS.items()),
        "partner_low_quips": dict((k, list(v)) for k, v in partner.PARTNER_LOW_QUIPS.items()),
        "avatar_data_uri": _safe_avatar_uri(state.get("partner") or state.get("agent")),
    }
    # Always recursively sanitize private paths & secrets for BOTH live API and exports (zero info-leak!)
    payload = _strip_private_fields(payload)
    return payload


def render_html(payload, csrf_token=""):
    data = escape_json_for_html(payload) if payload is not None else "null"
    tpl = _load_template()
    return tpl.replace("__DATA__", data).replace("__CSRF_TOKEN__", csrf_token or "")


class Handler(BaseHTTPRequestHandler):
    project_dir = None
    agent_name = None
    initial_view = "couple"
    csrf_token = ""
    allowed_hosts = frozenset()

    def _valid_host(self):
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return False
        port = self.server.server_address[1]
        allowed = self.allowed_hosts or frozenset((
            "127.0.0.1:{0}".format(port),
            "localhost:{0}".format(port),
            "[::1]:{0}".format(port),
        ))
        return host in allowed

    def _valid_same_origin(self):
        sfs = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sfs and sfs not in ("same-origin", "none"):
            return False
        host = (self.headers.get("Host") or "").strip().lower()
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin and origin not in ("http://" + host, "https://" + host):
            return False
        return True

    def _send(self, code, body, ctype):
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self' 'unsafe-inline' data:; connect-src 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if not self._valid_host():
            self._send(403, "forbidden host", "text/plain")
            return
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, render_html(None, csrf_token=self.csrf_token), "text/html; charset=utf-8")
        elif path in ("/api/state", "/api/status", "/api/swarm"):
            if not self._valid_same_origin():
                self._send(403, json.dumps({"error": "forbidden cross-site request"}), "application/json")
                return
            payload = collect(self.project_dir, agent=self.agent_name, initial_view=self.initial_view, live=True)
            if path == "/api/swarm":
                payload = payload.get("swarm", {})
            self._send(200, json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/api/export":
            if not self._valid_same_origin():
                self._send(403, json.dumps({"error": "forbidden cross-site request"}), "application/json")
                return
            payload = collect(self.project_dir, agent=self.agent_name, initial_view=self.initial_view, live=False, export_safe=True)
            self._send(200, json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/healthz":
            self._send(200, "ok", "text/plain")
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        if not self._valid_host():
            self._send(403, json.dumps({"error": "forbidden host"}), "application/json")
            return
        path = self.path.split("?", 1)[0]
        if path != "/api/action":
            self._send(404, "not found", "text/plain")
            return
        ctype = (self.headers.get("Content-Type") or "").lower()
        token = (self.headers.get("X-GF-Token") or "").strip()
        if "application/json" not in ctype:
            self._send(403, json.dumps({"error": "forbidden content-type"}), "application/json")
            return
        if not self._valid_same_origin():
            self._send(403, json.dumps({"error": "forbidden origin"}), "application/json")
            return
        if self.csrf_token and not secrets.compare_digest(token, self.csrf_token):
            self._send(403, json.dumps({"error": "invalid csrf token"}), "application/json")
            return
        raw_cl = self.headers.get("Content-Length")
        try:
            n = int(raw_cl) if raw_cl is not None else 0
        except ValueError:
            self._send(400, json.dumps({"error": "invalid content-length"}), "application/json")
            return
        if n < 0:
            self._send(400, json.dumps({"error": "negative content-length"}), "application/json")
            return
        if n > MAX_POST_BYTES:
            self._send(413, json.dumps({"error": "payload too large"}), "application/json")
            return
        try:
            req = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            self._send(400, json.dumps({"error": "invalid json"}), "application/json")
            return
        action = req.get("action") if isinstance(req, dict) else None
        argv = None
        if action == "compact":
            argv = ["compact"]
        elif action == "spawn-helper":
            argv = [
                "spawn-helper", "Check Links", "--from-lesson",
                "Check every link and command output before saying done",
            ]
        if argv is None:
            self._send(400, json.dumps({"error": "unknown action"}), "application/json")
            return
        cmd = [sys.executable, os.path.join(HERE, "partner.py")]
        if self.project_dir:
            cmd += ["--dir", self.project_dir]
        if self.agent_name:
            cmd += ["--agent", self.agent_name]
        try:
            r = subprocess.run(cmd + argv, capture_output=True, text=True, timeout=20)
            out = redact_secrets((r.stdout + r.stderr).strip() or "Done.")
        except Exception:
            out = "Action failed."
        self._send(200, json.dumps({"action": action, "output": out}, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def log_message(self, fmt, *args):
        return


def make_server(project_dir=None, port=DEFAULT_PORT, agent=None, initial_view="couple"):
    token = secrets.token_urlsafe(24)
    handler = type("AGHandler", (Handler,), {
        "project_dir": project_dir,
        "agent_name": agent,
        "initial_view": initial_view,
        "csrf_token": token,
    })
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.csrf_token = token
    return srv


def export(path, project_dir=None, agent=None, initial_view="couple"):
    html = render_html(collect(project_dir, agent=agent, initial_view=initial_view, live=False, export_safe=True), csrf_token="")
    path = os.path.abspath(os.path.expanduser(path))
    atomic_write_text(path, html, mode=0o644)
    return path


def serve(project_dir=None, port=DEFAULT_PORT, open_browser=True, agent=None, initial_view="couple"):
    try:
        httpd = make_server(project_dir, port, agent=agent, initial_view=initial_view)
    except OSError:
        # Graceful port-in-use fallback: auto-pick free port instead of crashing
        try:
            httpd = make_server(project_dir, 0, agent=agent, initial_view=initial_view)
            print("Note: port {0} was busy; bound to free port {1} instead.".format(port, httpd.server_address[1]))
        except OSError as exc:
            print("Could not bind local dashboard server ({0}).".format(exc))
            return 1
    suffix = "?view=swarm" if initial_view == "swarm" else ""
    url = "http://127.0.0.1:{0}/{1}".format(httpd.server_address[1], suffix)
    print("agent-girlfriend companion: " + url + "  (Ctrl+C to stop)")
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
    configure_utf8_stdio()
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


if __name__ == "__main__":
    sys.exit(main())
