#!/usr/bin/env python3
"""hook.py - automatic, zero-dependency telemetry hooks for agent-girlfriend v2.

Reads one hook event as JSON on stdin and ALWAYS exits 0, so it can never block
or break an agent session.

Supported events
  Claude Code : PostToolUse, PostToolUseFailure, Stop, SessionEnd, SubagentStop
  Codex CLI   : PostToolUse, Stop, SessionEnd (Claude-style payloads)
  Cursor      : afterShellExecution, afterFileEdit, postToolUse, postToolUseFailure, stop
  Gemini CLI  : AfterTool, AfterAgent
  Grok Build  : camelCase stdin keys (hookEventName, sessionId, toolName, ...) are accepted too

Subagents are isolated: when agent_id is present, it becomes part of the session key, and
SubagentStop never scores or resets the parent session's active turn.

Tool events append verified signals (tool errors, repeated errors, verification runs
such as pytest / jest / cargo test / tsc / ruff ..., file edits) to a lightweight
per-session file in ~/.agent-girlfriend/sessions/.

End-of-turn events (Stop / SessionEnd / stop) parse REAL token usage from the session
transcript JSONL, score the turn from those verified signals, and update the
relationship state with source "hook" (self-reported entries are source "self").

Environment:
  AGENT_GIRLFRIEND_HOME   base dir for sessions/helpers (default ~/.agent-girlfriend)
  AGENT_GIRLFRIEND_DIR    project dir holding .agent-girlfriend/ (default: hook cwd)
  AGENT_GIRLFRIEND_DEBUG  if set, write internal errors to <home>/hook-errors.log

Python 3.8+, standard library only.
"""
import datetime as dt
import glob
import hashlib
import json
import os
import re
import sys
import time

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

TOOL_EVENTS = {"posttooluse", "posttoolusefailure", "aftershellexecution", "afterfileedit",
               "aftermcpexecution", "aftertool"}
END_EVENTS = {"stop", "sessionend", "subagentstop", "afteragent"}

# camelCase keys used by Grok Build (and some other hosts) -> canonical snake_case keys.
CAMEL_KEYS = {
    "hookEventName": "hook_event_name",
    "sessionId": "session_id",
    "conversationId": "conversation_id",
    "toolName": "tool_name",
    "toolInput": "tool_input",
    "toolResponse": "tool_response",
    "toolOutput": "tool_output",
    "transcriptPath": "transcript_path",
    "workspaceRoot": "workspace_root",
    "workspaceRoots": "workspace_roots",
    "agentId": "agent_id",
    "agentType": "agent_type",
    "errorMessage": "error_message",
    "filePath": "file_path",
    "stopHookActive": "stop_hook_active",
    "cursorVersion": "cursor_version",
}
SESSION_TTL_DAYS = 14
MAX_TRANSCRIPT_BYTES = 64 * 1024 * 1024

VERIFY_RE = re.compile(
    r"(?:^|[\s;&|(/])(?:"
    r"(?:python[\d.]*\s+-m\s+)?(?:pytest|py\.test|unittest|nose2?)"
    r"|jest|vitest|mocha|ava"
    r"|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test|build|lint|typecheck|type-check|check)(?::[\w-]+)?"
    r"|cargo\s+(?:test|build|check|clippy)"
    r"|go\s+(?:test|build|vet)"
    r"|(?:npx\s+)?tsc|ruff(?:\s+check)?|eslint|mypy|pyright|flake8|biome\s+check"
    r"|make\s+(?:test|check|build)"
    r"|(?:mvn|gradle|\./gradlew)\s+(?:test|build|verify)"
    r"|dotnet\s+(?:test|build)"
    r")(?=$|[\s;&|)])",
    re.IGNORECASE)

FAIL_PATTERNS = [
    re.compile(r"=+ [^\n=]*\b[1-9]\d* (?:failed|errors?)\b"),           # pytest summary
    re.compile(r"\bFAILED\b"),
    re.compile(r"^FAIL(?:ED)?\b", re.M),                                   # go test / unittest
    re.compile(r"\bTests?:\s+.*\b[1-9]\d* failed", re.I),                  # jest/vitest
    re.compile(r"\b[1-9]\d* (?:failing|failures?)\b", re.I),
    re.compile(r"\berror\[E\d+\]"),                                        # rustc
    re.compile(r"\berror TS\d+"),                                         # tsc
    re.compile(r"\b[1-9]\d* errors?\b", re.I),                             # mypy/eslint
    re.compile(r"\bFound [1-9]\d* errors?\b", re.I),
    re.compile(r"\b\d+ problems? \([1-9]\d* errors?", re.I),
    re.compile(r"Traceback \(most recent call last\)"),
    re.compile(r"^(?:panic|fatal):", re.M),
    re.compile(r"\bcommand not found\b"),
    re.compile(r"\b(?:npm ERR!|ERR_PNPM)"),
]
PASS_PATTERNS = [
    re.compile(r"^=+ .*\b\d+ passed\b", re.M),
    re.compile(r"^OK\b", re.M),
    re.compile(r"^ok\s", re.M),
    re.compile(r"\bTests?:\s+.*\bpassed", re.I),
    re.compile(r"\bAll checks passed\b", re.I),
    re.compile(r"\bFinished\b.*\b(?:dev|release|test)?", re.I),
    re.compile(r"\b[1-9]\d* pass(?:ed|ing)?\b", re.I),
    re.compile(r"\b0 (?:errors|problems|failures)\b", re.I),
    re.compile(r"\bbuild success", re.I),
    re.compile(r"\bcompiled successfully\b", re.I),
]
GENERIC_ERROR_PATTERNS = [
    re.compile(r"Traceback \(most recent call last\)"),
    re.compile(r"\bcommand not found\b"),
    re.compile(r"\bNo such file or directory\b"),
    re.compile(r"\bPermission denied\b"),
    re.compile(r"^(?:error|fatal|panic)(?:\[E\d+\])?:", re.M | re.I),
    re.compile(r"\b(?:npm ERR!|ERR_PNPM)"),
    re.compile(r"\bexit (?:code|status) [1-9]\d*", re.I),
    re.compile(r"\bSegmentation fault\b"),
]
EXIT_RE = re.compile(r"\b(?:exit(?:ed with)?(?: code| status)?|exit_code|exitCode|returncode)\W{1,4}(\d{1,3})\b", re.I)


def home():
    return os.environ.get("AGENT_GIRLFRIEND_HOME") or os.path.join(os.path.expanduser("~"), ".agent-girlfriend")


def sessions_dir():
    return os.path.join(home(), "sessions")


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def debug(exc):
    if not os.environ.get("AGENT_GIRLFRIEND_DEBUG"):
        return
    try:
        os.makedirs(home(), exist_ok=True)
        with open(os.path.join(home(), "hook-errors.log"), "a", encoding="utf-8") as fh:
            import traceback
            fh.write(now() + " " + "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)) + "\n")
    except Exception:
        pass


# ---- payload helpers -------------------------------------------------------------------

def normalize_payload(payload):
    """Accept camelCase stdin keys alongside snake_case (snake_case wins if both exist)."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    for camel, snake in CAMEL_KEYS.items():
        if camel in out and snake not in out:
            out[snake] = out[camel]
    root = out.get("workspace_root")
    if root and not out.get("workspace_roots"):
        out["workspace_roots"] = [root] if isinstance(root, str) else root
    return out

def detect_event(payload, argv):
    name = str(payload.get("hook_event_name") or "").strip()
    if not name:
        for a in argv:
            if a.lower() in TOOL_EVENTS or a.lower() in END_EVENTS:
                name = a
                break
    if not name:
        if "command" in payload and "output" in payload:
            name = "afterShellExecution"
        elif "file_path" in payload and "edits" in payload:
            name = "afterFileEdit"
        elif "tool_name" in payload:
            name = "PostToolUse"
        elif "status" in payload or "stop_hook_active" in payload:
            name = "stop"
    return name


def detect_agent(payload, event):
    if event in ("aftertool", "afteragent"):
        return "gemini"
    if payload.get("conversation_id") or payload.get("cursor_version") or "workspace_roots" in payload:
        return "cursor"
    if payload.get("session_id") and (payload.get("transcript_path") or "cwd" in payload):
        return "claude"
    if event in ("aftershellexecution", "afterfileedit"):
        return "cursor"
    return "claude"


def project_dir(payload):
    env = os.environ.get("AGENT_GIRLFRIEND_DIR")
    if env:
        return env
    cwd = payload.get("cwd")
    roots = payload.get("workspace_roots")
    if not cwd and isinstance(roots, list) and roots:
        cwd = roots[0]
    if not cwd and payload.get("file_path"):
        cwd = os.path.dirname(str(payload.get("file_path")))
    cwd = cwd or os.getcwd()
    # Walk up to find an existing relationship so hooks fired in subfolders still count.
    probe = os.path.abspath(cwd)
    for _ in range(12):
        if os.path.isdir(os.path.join(probe, ".agent-girlfriend")):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return cwd


def session_key(payload, agent, proj):
    sid = payload.get("session_id") or payload.get("conversation_id")
    if not sid:
        sid = "proj-" + hashlib.sha1(os.path.abspath(proj).encode("utf-8")).hexdigest()[:12]
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(sid))[:80]
    key = agent + "-" + safe
    sub = payload.get("agent_id")
    if sub:
        # Subagent events get their own session file so they never touch the parent's turn.
        key += "-sub-" + re.sub(r"[^A-Za-z0-9_.-]", "_", str(sub))[:60]
    return key


def session_path(key):
    return os.path.join(sessions_dir(), key + ".json")


def load_session(key, agent, proj):
    try:
        with open(session_path(key), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {"key": key, "agent": agent, "project": proj, "created_at": now(),
                "turn": new_turn(), "turns_scored": 0, "token_turns": [],
                "last_tokens_total": 0, "events": []}


def new_turn():
    return {"tool_calls": 0, "tool_errors": 0, "error_signatures": {}, "repeated_errors": 0,
            "verification_runs": 0, "verification_passes": 0, "verification_fails": 0,
            "last_verification": None, "last_verification_cmd": None, "last_verification_summary": None,
            "file_edits": 0, "verifications": []}


def save_session(sess):
    os.makedirs(sessions_dir(), exist_ok=True)
    sess["updated_at"] = now()
    path = session_path(sess["key"])
    tmp = path + ".{0}.tmp".format(os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(sess, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


class SessionLock(object):
    def __init__(self, key):
        self.path = session_path(key) + ".lock"
        self.fh = None

    def __enter__(self):
        try:
            os.makedirs(sessions_dir(), exist_ok=True)
            self.fh = open(self.path, "a+")
            if fcntl:
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        except Exception:
            self.fh = None
        return self

    def __exit__(self, *exc):
        try:
            if self.fh:
                if fcntl:
                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
                self.fh.close()
        except Exception:
            pass
        return False


def cleanup_sessions():
    try:
        cutoff = time.time() - SESSION_TTL_DAYS * 86400
        for p in glob.glob(os.path.join(sessions_dir(), "*.json")):
            if os.path.getmtime(p) < cutoff:
                os.remove(p)
    except Exception:
        pass


# ---- tool event analysis -----------------------------------------------------------------

def _as_text(value, limit=20000):
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False)
        except Exception:
            text = str(value)
    return text[:limit]


def _find_exit_code(obj, depth=0):
    if depth > 4:
        return None
    if isinstance(obj, dict):
        for k in ("exit_code", "exitCode", "returncode", "return_code", "code", "status_code"):
            v = obj.get(k)
            if isinstance(v, bool):
                continue
            if isinstance(v, int):
                return v
            if isinstance(v, str) and v.strip().lstrip("-").isdigit():
                return int(v)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                r = _find_exit_code(v, depth + 1)
                if r is not None:
                    return r
    elif isinstance(obj, list):
        for v in obj[:20]:
            r = _find_exit_code(v, depth + 1)
            if r is not None:
                return r
    elif isinstance(obj, str) and obj.strip().startswith("{"):
        try:
            return _find_exit_code(json.loads(obj), depth + 1)
        except Exception:
            return None
    return None


def _flag_error(obj, depth=0):
    if depth > 3 or not isinstance(obj, dict):
        return False
    for k in ("is_error", "isError", "error", "failed"):
        v = obj.get(k)
        if v is True or (k == "error" and isinstance(v, str) and v.strip()):
            return True
    if obj.get("success") is False:  # Devin / Windsurf style failure payloads
        return True
    if obj.get("interrupted") is True:
        return True
    return False


def extract_tool(payload, event):
    """Return dict(command, output, exit_code, is_error, kind)."""
    ev = event.lower()
    if ev == "afterfileedit":
        return {"command": "", "output": "", "exit_code": 0, "is_error": False, "kind": "edit",
                "file": payload.get("file_path")}
    if ev == "aftershellexecution":
        command = str(payload.get("command") or "")
        output = _as_text(payload.get("output"))
        code = _find_exit_code({k: payload.get(k) for k in ("exit_code", "exitCode")})
        return {"command": command, "output": output, "exit_code": code, "is_error": False, "kind": "shell"}
    name = str(payload.get("tool_name") or "")
    tin = payload.get("tool_input")
    if isinstance(tin, str):
        try:
            tin = json.loads(tin)
        except Exception:
            tin = {"command": tin}
    tin = tin if isinstance(tin, dict) else {}
    resp = payload.get("tool_response", payload.get("tool_output"))
    if isinstance(resp, str) and resp.strip().startswith(("{", "[")):
        try:
            resp = json.loads(resp)
        except Exception:
            pass
    output = _as_text(resp)
    if payload.get("error_message"):
        output += "\n" + _as_text(payload.get("error_message"))
    code = _find_exit_code(resp)
    if code is None:
        code = _find_exit_code({k: payload.get(k) for k in ("exit_code", "exitCode")})
    is_error = (_flag_error(resp) or ev == "posttoolusefailure" or bool(payload.get("error_message"))
                or payload.get("success") is False)
    lname = name.lower()
    if lname in ("write", "edit", "multiedit", "notebookedit") or lname.endswith("edit"):
        kind = "edit"
    elif lname in ("bash", "shell", "terminal", "run_terminal_cmd", "execute") or "command" in tin:
        kind = "shell"
    else:
        kind = "other"
    command = str(tin.get("command") or payload.get("command") or "")
    return {"command": command, "output": output, "exit_code": code, "is_error": is_error,
            "kind": kind, "file": tin.get("file_path") or tin.get("path")}


def output_exit_code(text):
    m = None
    for m in EXIT_RE.finditer(text or ""):
        pass
    if m:
        try:
            return int(m.group(1))
        except Exception:
            return None
    return None


def classify_verification(command, output, exit_code, is_error):
    """Return 'pass' / 'fail' for a verification command."""
    if exit_code is not None:
        return "pass" if exit_code == 0 and not is_error else "fail"
    if is_error:
        return "fail"
    for pat in FAIL_PATTERNS:
        if pat.search(output or ""):
            # "0 failed" style lines are not failures; FAIL_PATTERNS already require >=1.
            return "fail"
    return "pass"


def generic_error(output, exit_code, is_error):
    if exit_code is not None and exit_code != 0:
        return True
    if is_error:
        return True
    for pat in GENERIC_ERROR_PATTERNS:
        if pat.search(output or ""):
            return True
    return False


def summarize_verification(command, output, verdict):
    text = output or ""
    m = re.search(r"(\d+)\s+passed", text)
    mf = re.search(r"(\d+)\s+failed", text)
    if m:
        failed = int(mf.group(1)) if mf else 0
        return "{0}/{1} passed".format(m.group(1), int(m.group(1)) + failed)
    m = re.search(r"Ran (\d+) tests?", text)
    if m:
        return "{0} tests {1}".format(m.group(1), "OK" if verdict == "pass" else "FAILED")
    m = re.search(r"Tests?:?\s+(\d+) passed(?:,?\s*(\d+) total)?", text)
    if m:
        return "{0}/{1} passed".format(m.group(1), m.group(2) or m.group(1))
    return "passed" if verdict == "pass" else "failed"


def signature(command, output):
    cmd = re.sub(r"\s+", " ", (command or "").strip())[:120]
    first_err = ""
    for line in (output or "").splitlines():
        if re.search(r"error|fail|traceback|not found|denied", line, re.I):
            first_err = re.sub(r"\d+", "N", line.strip())[:120]
            break
    return cmd + " | " + first_err


def handle_tool(sess, payload, event):
    turn = sess.setdefault("turn", new_turn())
    info = extract_tool(payload, event)
    if info["kind"] == "edit":
        turn["file_edits"] = turn.get("file_edits", 0) + 1
        turn["tool_calls"] += 1
        if info["is_error"]:
            turn["tool_errors"] += 1
        return
    turn["tool_calls"] += 1
    command, output = info["command"], info["output"]
    code = info["exit_code"]
    if code is None:
        code = output_exit_code(output)
    if command and VERIFY_RE.search(command):
        verdict = classify_verification(command, output, code, info["is_error"])
        turn["verification_runs"] += 1
        turn["verification_passes" if verdict == "pass" else "verification_fails"] += 1
        turn["last_verification"] = verdict
        turn["last_verification_cmd"] = re.sub(r"\s+", " ", command.strip())[:120]
        turn["last_verification_summary"] = summarize_verification(command, output, verdict)
        turn.setdefault("verifications", []).append(
            {"cmd": turn["last_verification_cmd"], "verdict": verdict,
             "summary": turn["last_verification_summary"], "at": now()})
        turn["verifications"] = turn["verifications"][-10:]
        if verdict == "fail":
            turn["tool_errors"] += 1
            sig = signature(command, output)
            sigs = turn.setdefault("error_signatures", {})
            sigs[sig] = sigs.get(sig, 0) + 1
            if sigs[sig] > 1:
                turn["repeated_errors"] += 1
        return
    if generic_error(output, code, info["is_error"]):
        turn["tool_errors"] += 1
        sig = signature(command or str(payload.get("tool_name") or ""), output)
        sigs = turn.setdefault("error_signatures", {})
        sigs[sig] = sigs.get(sig, 0) + 1
        if sigs[sig] > 1:
            turn["repeated_errors"] += 1


# ---- transcript token parsing --------------------------------------------------------------

TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def _usage_from(obj):
    if not isinstance(obj, dict):
        return None
    for path in (("message", "usage"), ("usage",), ("response", "usage"), ("data", "usage")):
        cur = obj
        for k in path:
            cur = cur.get(k) if isinstance(cur, dict) else None
        if isinstance(cur, dict) and any(k in cur for k in TOKEN_KEYS):
            return cur
    return None


def parse_transcript_tokens(path):
    """Sum real usage across a JSONL transcript, de-duplicating streamed message ids."""
    totals = {k: 0 for k in TOKEN_KEYS}
    seen = {}
    order = []
    try:
        if not path or not os.path.isfile(path) or os.path.getsize(path) > MAX_TRANSCRIPT_BYTES:
            return None
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                line = line.strip()
                if not line or "tokens" not in line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                usage = _usage_from(obj)
                if not usage:
                    continue
                msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                mid = msg.get("id") or obj.get("requestId") or obj.get("uuid") or "line-{0}".format(i)
                if mid not in seen:
                    order.append(mid)
                seen[mid] = usage
    except Exception:
        return None
    if not seen:
        return None
    for mid in order:
        u = seen[mid]
        for k in TOKEN_KEYS:
            v = u.get(k, 0)
            if isinstance(v, (int, float)):
                totals[k] += int(v)
    totals["total"] = sum(totals[k] for k in TOKEN_KEYS)
    totals["messages"] = len(order)
    return totals


def find_transcript(payload, agent):
    tp = payload.get("transcript_path")
    if tp:
        tp = os.path.expanduser(str(tp))
        if os.path.isfile(tp):
            return tp
    sid = payload.get("session_id") or payload.get("conversation_id")
    roots = []
    if agent == "claude":
        roots.append(os.path.join(os.path.expanduser("~"), ".claude", "projects"))
    else:
        roots.append(os.path.join(os.path.expanduser("~"), ".cursor", "projects"))
    candidates = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        if sid:
            candidates += glob.glob(os.path.join(root, "*", str(sid) + ".jsonl"))
            candidates += glob.glob(os.path.join(root, "*", "*", str(sid) + "*.jsonl"))
        if not candidates and agent == "claude":
            candidates += glob.glob(os.path.join(root, "*", "*.jsonl"))
    candidates = [c for c in candidates if os.path.isfile(c)]
    if not candidates:
        return None
    return max(candidates, key=os.path.getmtime)


# ---- end of turn scoring -------------------------------------------------------------------

def baseline_for(sess, proj_state_metrics):
    turns = [t for t in sess.get("token_turns", []) if t]
    if turns:
        window = turns[-10:]
        return sum(window) / len(window)
    vals = [m.get("tokens_turn") for m in proj_state_metrics if m.get("source") == "hook" and m.get("tokens_turn")]
    if vals:
        window = vals[-10:]
        return sum(window) / len(window)
    return None


def handle_end(sess, payload, agent, proj, event):
    turn = sess.get("turn") or new_turn()
    transcript = find_transcript(payload, agent)
    tokens = parse_transcript_tokens(transcript) if transcript else None
    tokens_turn = None
    if tokens:
        prev = int(sess.get("last_tokens_total") or 0)
        tokens_turn = tokens["total"] - prev if tokens["total"] >= prev else tokens["total"]
        sess["last_tokens_total"] = tokens["total"]
        sess["tokens_cumulative"] = tokens

    activity = (turn.get("tool_calls", 0) or turn.get("file_edits", 0))
    if not activity:
        # Nothing observable happened in this turn (e.g. pure Q&A, or SessionEnd right after Stop).
        sess["turn"] = new_turn()
        return None

    import partner  # local import so a broken install still exits 0

    class A(object):
        dir = proj

    args = A()
    metrics = []
    try:
        with open(partner.state_path(args), "r", encoding="utf-8") as fh:
            metrics = json.load(fh).get("metrics", [])
    except Exception:
        metrics = []
    baseline = baseline_for(sess, metrics)
    data = dict(turn)
    data.update({"session": sess["key"], "agent": agent, "tokens": tokens,
                 "tokens_turn": tokens_turn, "baseline_tokens": baseline,
                 "transcript": transcript})
    result = partner.apply_hook_turn(args, data)
    if tokens_turn:
        sess.setdefault("token_turns", []).append(tokens_turn)
        sess["token_turns"] = sess["token_turns"][-50:]
    sess["turns_scored"] = sess.get("turns_scored", 0) + 1
    sess["last_turn"] = {"at": now(), "event": event, "tool_calls": turn.get("tool_calls", 0),
                         "tool_errors": turn.get("tool_errors", 0),
                         "repeated_errors": turn.get("repeated_errors", 0),
                         "verification_runs": turn.get("verification_runs", 0),
                         "last_verification": turn.get("last_verification"),
                         "last_verification_cmd": turn.get("last_verification_cmd"),
                         "last_verification_summary": turn.get("last_verification_summary"),
                         "file_edits": turn.get("file_edits", 0),
                         "tokens_turn": tokens_turn, "baseline_tokens": baseline,
                         "result": result}
    sess.setdefault("events", []).append(sess["last_turn"])
    sess["events"] = sess["events"][-30:]
    sess["turn"] = new_turn()
    return result


def process(payload, argv):
    if not isinstance(payload, dict):
        return
    payload = normalize_payload(payload)
    event = detect_event(payload, argv)
    ev = event.lower()
    agent = detect_agent(payload, ev)
    if len(argv) > 0 and argv[-1].lower() in ("claude", "codex", "cursor", "gemini", "grok"):
        agent = argv[-1].lower()  # explicit host label added by the installer
    proj = project_dir(payload)
    key = session_key(payload, agent, proj)
    with SessionLock(key):
        sess = load_session(key, agent, proj)
        sess["project"] = proj
        sess["last_event"] = event
        if payload.get("transcript_path"):
            sess["transcript_path"] = payload.get("transcript_path")
        if ev == "subagentstop":
            pass  # SubagentStop never scores, and never resets the parent's active turn
        elif ev in TOOL_EVENTS:
            handle_tool(sess, payload, event)
        elif ev in END_EVENTS:
            if ev == "stop" and str(payload.get("status", "completed")).lower() == "aborted":
                pass  # user aborted: keep collecting, score on the next completed stop
            else:
                handle_end(sess, payload, agent, proj, event)
            if ev == "sessionend":
                cleanup_sessions()
        save_session(sess)


def main():
    try:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    except Exception:
        raw = ""
    try:
        payload = json.loads(raw) if raw and raw.strip() else {}
        process(payload, sys.argv[1:])
    except Exception as exc:  # never block the agent
        debug(exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
