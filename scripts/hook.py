#!/usr/bin/env python3
"""hook.py - closed-loop, multi-runtime hook telemetry & vow enforcement for agent-girlfriend v3.

Supports:
  Claude Code : SessionStart, UserPromptSubmit, PostToolUse, PostToolUseFailure, Stop, SubagentStop, SessionEnd
  Grok Build  : SessionStart, UserPromptSubmit, PostToolUse, PostToolUseFailure, Stop, SubagentStop, SessionEnd
  Codex CLI   : SessionStart, UserPromptSubmit, PostToolUse, Stop, SessionEnd
  Gemini CLI  : BeforeAgent, AfterTool, AfterAgent
  Cursor      : afterShellExecution, afterFileEdit, stop (legacy alias)

Guarantees:
  - Fast startup (~35-55 ms Python cold start; zero eager regex compilation, zero background daemon)
  - Incremental transcript reading (seek(offset) + newline boundary + bounded 2 MB chunk loop up to 64 MB)
  - Non-blocking jittered FileLock + fail-open under 100+ concurrent subagents
  - Accurate uncached vs cache_read token separation for Claude, Grok Build, Codex, and Gemini
  - Closed-loop Shared Home memory injection & Binding Vow / Modo Reconquista Stop enforcement (max 1 block/turn)
  - Auto-spawns real Family Helper micro-skills when an error signature repeats across 2+ turns
  - 100% Python 3 stdlib (3.8+)
"""
import datetime
import glob
import hashlib
import json
import os
import re
import shlex
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from gf_core.security import (  # noqa: E402
    FileLock,
    atomic_write_json,
    configure_utf8_stdio,
    ensure_dir,
    is_sensitive_command,
    redact_secrets,
)

SESSION_TTL_DAYS = 7
ACTIVE_SESSION_PROTECT_S = 3600  # Never evict sessions updated within last 1 hour
MAX_SESSION_FILES = 200
MAX_STDIN_BYTES = 16 * 1024 * 1024  # hook payloads with large tool outputs (3-8 MiB) are never truncated
TRANSCRIPT_CHUNK_BYTES = 2 * 1024 * 1024
MAX_TRANSCRIPT_SCAN_BYTES = 64 * 1024 * 1024
MAX_ERROR_SIGS_PER_TURN = 50
REWORK_WINDOW_S = 180

START_EVENTS = ("sessionstart", "userpromptsubmit", "beforeagent")
TOOL_EVENTS = ("posttooluse", "posttoolusefailure", "aftershellexecution", "afterfileedit", "aftertool")
END_EVENTS = ("stop", "subagentstop", "sessionend", "afteragent")

EDIT_TOOL_NAMES = frozenset((
    "write", "edit", "multiedit", "notebookedit", "strreplace",
    "apply_patch", "patch_file", "create_file", "write_file",
    "replace", "edit_file", "insert_code", "replace_file_content",
    "multi_replace_file_content",
))

SHELL_TOOL_NAMES = frozenset((
    "bash", "shell", "terminal", "run_terminal_cmd", "execute",
    "run_shell_command", "exec_command", "command",
))

# Lazy-compiled regex caches (never compiled on import or file-edit events!)
_VERIFY_RES = None
_FAIL_RES = None
_GENERIC_ERR_RES = None
_EXIT_RE = None
_HTTP_FAIL_RE = None
_SHELL_EDIT_RE = None
_CUSTOM_VERIFY_CACHE = {}


def _get_verify_res():
    global _VERIFY_RES
    if _VERIFY_RES is None:
        _VERIFY_RES = [
            re.compile(p, re.I) for p in (
                r"\b(pytest|py\.test|unittest|nose2|tox)\b",
                r"\b(jest|vitest|mocha|ava|tap|playwright|cypress)\b",
                r"\b(npm|pnpm|yarn|bun)\s+(run\s+)?(test|lint|typecheck|check|build|verify)\b",
                r"\b(cargo)\s+(test|check|clippy|build)\b",
                r"\b(go)\s+(test|vet|build)\b",
                r"\b(tsc|mypy|pyright|ruff|flake8|eslint|pylint|biome|golangci-lint|shellcheck)\b",
                r"\b(prettier|black|rustfmt)\s+.*--check\b",
                r"\b(rspec|rake\s+test|phpunit|mvn\s+test|gradle\s+test|dotnet\s+test|ctest)\b",
                r"\bmake\s+(test|check|lint|verify|build)\b",
                r"(?:^|\s)(?:(?:ba|z)?sh\s+)?(?:\./|scripts/|bin/)?(?:verify|check|test)[\w./-]*\.(?:sh|py|js|ts)\b",
                r"(?:^|\s)(?:\./|scripts/|bin/)(?:verify|check|test)[\w./-]*",
                r"\bpython3?\s+-m\s+(unittest|pytest|py_compile|compileall|doctest)\b",
                r"\bnode\s+--test\b",
                r"\b(?:ba|z)?sh\s+-n\b",
                r"\b(curl|wget|http)\b[^\n]*(?:localhost|127\.0\.0\.1|\[::1\])",
                r"\bdocker\s+compose\s+ps\b",
            )
        ]
    return _VERIFY_RES


def _get_custom_verify_res(project_dir):
    if not project_dir:
        return []
    if project_dir in _CUSTOM_VERIFY_CACHE:
        return _CUSTOM_VERIFY_CACHE[project_dir]
    pats = []
    cfg_path = os.path.join(project_dir, ".agent-girlfriend", "config.json")
    try:
        if os.path.exists(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as fh:
                cfg = json.load(fh)
            if isinstance(cfg, dict) and isinstance(cfg.get("verify_patterns"), list):
                for p in cfg["verify_patterns"][:20]:
                    if isinstance(p, str) and p.strip():
                        try:
                            pats.append(re.compile(p, re.I))
                        except re.error:
                            pass
    except Exception:
        pass
    _CUSTOM_VERIFY_CACHE[project_dir] = pats
    return pats


def _get_fail_res():
    global _FAIL_RES
    if _FAIL_RES is None:
        _FAIL_RES = [
            re.compile(p, re.I) for p in (
                r"\bFAILED\b",
                r"\b[1-9]\d*\s+failed\b",
                r"\bFAIL\s+[a-z0-9_./-]+",
                r"AssertionError",
                r"Traceback \(most recent call last\):",
                r"error TS\d+:",
                r"^error(\[E\d+\])?:",
                r"npm ERR!",
                r"SyntaxError:",
                r"Command failed",
            )
        ]
    return _FAIL_RES


def _get_http_fail_re():
    global _HTTP_FAIL_RE
    if _HTTP_FAIL_RE is None:
        _HTTP_FAIL_RE = re.compile(
            r"(?:HTTP/[12](?:\.\d)?\s+(?:4\d\d|5\d\d)\b|(?:^|\s)(?:400|401|403|404|405|422|429|500|502|503|504)(?:\s|$))",
            re.M,
        )
    return _HTTP_FAIL_RE


_SHELL_SEG_SPLIT_RE = re.compile(r"(&&|[|][|]|[;\n]|(?<![>|])[|](?![|]))")


def _shell_edit_after_verification(cmd, project_dir=""):
    """True if a shell edit segment occurs AFTER the last verification segment in the same command.

    e.g. a test run followed by mv/cp verifies and then edits, so the pass is stale.
    """
    if not cmd:
        return False
    parts = _SHELL_SEG_SPLIT_RE.split(cmd)
    segs = [parts[i] for i in range(0, len(parts), 2)]
    edit_re = _get_shell_edit_re()
    last_verify = -1
    last_edit = -1
    for i, seg in enumerate(segs):
        seg = (seg or "").strip()
        if not seg:
            continue
        if edit_re.search(seg):
            last_edit = i
        elif is_verification_command(seg, project_dir):
            last_verify = i
    return last_edit >= 0 and last_verify >= 0 and last_edit > last_verify


def _get_shell_edit_re():
    global _SHELL_EDIT_RE
    if _SHELL_EDIT_RE is None:
        _SHELL_EDIT_RE = re.compile(
            r"""(?:\bapply_patch\b|\*\*\*\s+Begin\s+Patch|\bsed\s+-i\b|\bmv\s+\S|\bcp\s+\S|\bgit\s+apply\b|\bpatch(\s+-[^\s]+)*\s|\bpython[0-9.]*\s+[^|;&]*<<-?\s*["\']?[A-Za-z_]+|\btruncate\s+|\bdd\s+[^|;&]*\bof=|\bcurl\b(?:\s+(?!-(?:[A-Za-z]*[oO]|-output)(?:\s+|=|$))[^\s|;&]+)*?\s+(?:-[A-Za-z]*[oO]|--output)(?:\s+|=|$)|\bwget\b(?:\s+(?!-(?:O|-output-document)(?:\s+|=))[^\s|;&]+)*?\s+(?:-O|--output-document)(?:\s+|=)|\bunzip\s+(?!(?:-[A-Za-z]*[ltZv][A-Za-z]*)\b)|\btar\s+(?:-?[A-Za-z]*x[A-Za-z]*|--extract)|\bgit(?:\s+(?:-[Cc]\s+\S+|--git-dir(?:=|\s+)\S+|--work-tree(?:=|\s+)\S+|--no-pager))*\s+stash\b(?!\s+(?:list|show)\b)|\binstall\s+\S|\brsync\s+\S|\bln\s+(?:-[A-Za-z]+\s+)*-s[A-Za-z]*\b|\bperl\s+-[A-Za-z]*i|\bgit\s+checkout\s+(?:-[A-Za-z]+\s+)*--|\bgit\s+(?:checkout|restore|switch)\s+\S|\bpython[0-9.]*\s+[^|;&]*-c\s.*(?:\bopen\s*\(|\.write_text\s*\(|\.write_bytes\s*\(|shutil\.(?:copy|move))|\bnode\s+[^|;&]*-e\s.*(?:writeFileSync|appendFileSync|\.writeFile\s*\()|\btee(?:\s+(?:-[A-Za-z]+|--append|--ignore-interrupts))*(?:\s+[^\s|;&>]*\.(?:txt|log)(?=$|[\s|;&>]))*\s+(?!-[A-Za-z]|--)(?![^\s|;&>]*\.(?:txt|log)(?=$|[\s|;&>]))[^\s|;&>]+|(?<![0-9&])>>?\s*[A-Za-z0-9_./-]+\.(?:py|js|ts|tsx|jsx|go|rs|rb|java|c|cpp|h|sh|md|json|ya?ml|toml|html|css|sql|txt)\b)"""
        )
    return _SHELL_EDIT_RE

def _get_generic_err_res():
    global _GENERIC_ERR_RES
    if _GENERIC_ERR_RES is None:
        _GENERIC_ERR_RES = [
            re.compile(p, re.I) for p in (
                r"Traceback \(most recent call last\):",
                r"\b(SyntaxError|TypeError|ReferenceError|NameError|ImportError|ModuleNotFoundError|AttributeError|KeyError|ValueError|ZeroDivisionError):",
                r"\b(command not found|No such file or directory|Permission denied|ENOENT|EACCES|ECONNREFUSED)\b",
                r"\b(fatal:|error TS\d+:|error\[E\d+\]:|panic:|Segmentation fault)\b",
                r"npm ERR!",
            )
        ]
    return _GENERIC_ERR_RES


def _get_exit_re():
    global _EXIT_RE
    if _EXIT_RE is None:
        _EXIT_RE = re.compile(r"(?:exit(?:ed with)?\s+(?:code|status)|return\s*code)\s*[:=]?\s*(-?\d+)", re.I)
    return _EXIT_RE


def home_root():
    env = os.environ.get("AGENT_GIRLFRIEND_HOME")
    return os.path.abspath(os.path.expanduser(env)) if env else os.path.join(
        os.path.expanduser("~"), ".agent-girlfriend"
    )


def sessions_dir():
    return os.path.join(home_root(), "sessions")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def debug(msg):
    if os.environ.get("AGENT_GIRLFRIEND_DEBUG"):
        try:
            root = home_root()
            ensure_dir(root, 0o700)
            with open(os.path.join(root, "hook-debug.log"), "a", encoding="utf-8") as fh:
                fh.write("[{0}] {1}\n".format(now_iso(), redact_secrets(str(msg))))
        except Exception:
            pass


# ---- payload normalization & detection ---------------------------------------------------

def normalize_payload(payload):
    if not isinstance(payload, dict):
        return {}
    out = dict(payload)
    aliases = (
        ("hookEventName", "hook_event_name"),
        ("eventName", "hook_event_name"),
        ("toolName", "tool_name"),
        ("toolInput", "tool_input"),
        ("toolResponse", "tool_response"),
        ("toolOutput", "tool_output"),
        ("sessionId", "session_id"),
        ("parentSessionId", "parent_session_id"),
        ("agentId", "agent_id"),
        ("subagentId", "subagent_id"),
        ("subagentType", "subagent_type"),
        ("turnId", "turn_id"),
        ("swarmId", "swarm_id"),
        ("transcriptPath", "transcript_path"),
        ("workspaceRoots", "workspace_roots"),
        ("workspaceRoot", "workspace_root"),
        ("conversationId", "conversation_id"),
        ("filePath", "file_path"),
        ("errorMessage", "error_message"),
        ("stopHookActive", "stop_hook_active"),
        ("userPrompt", "prompt"),
    )
    for camel, snake in aliases:
        if snake not in out and camel in out:
            out[snake] = out[camel]
    if "hook_event_name" not in out and "event" in out:
        out["hook_event_name"] = out["event"]
    return out


def detect_event(payload, argv):
    ev = payload.get("hook_event_name") or ""
    if ev:
        return str(ev)
    for a in argv:
        al = a.lower()
        if al in START_EVENTS or al in TOOL_EVENTS or al in END_EVENTS:
            return a
    if "file_path" in payload and "tool_name" not in payload:
        return "afterFileEdit"
    if "command" in payload and "tool_name" not in payload:
        return "afterShellExecution"
    if "tool_name" in payload:
        return "PostToolUse"
    if "prompt" in payload:
        return "UserPromptSubmit"
    return "Stop"


def detect_agent(payload, ev_lower):
    if ev_lower in ("aftershellexecution", "afterfileedit"):
        return "cursor"
    if ev_lower in ("aftertool", "afteragent", "beforeagent"):
        return "gemini"
    for k in ("agent", "client", "ide", "runtime"):
        v = str(payload.get(k) or "").lower()
        if v:
            if "grok" in v:
                return "grok-build"
            if "codex" in v:
                return "codex"
            if "gemini" in v:
                return "gemini"
            if "cursor" in v:
                return "cursor"
            if "claude" in v:
                return "claude"
            return "generic"
    if "workspace_roots" in payload or "workspace_root" in payload or "cursor_version" in payload:
        return "cursor"
    return "claude"


def project_dir(payload):
    for k in ("cwd", "project_dir", "workspace_dir", "workspace_root"):
        v = payload.get(k)
        if isinstance(v, str) and v.strip():
            return os.path.abspath(os.path.expanduser(v))
    ws = payload.get("workspace")
    if isinstance(ws, dict):
        for k in ("project_dir", "current_dir"):
            v = ws.get(k)
            if isinstance(v, str) and v.strip():
                return os.path.abspath(os.path.expanduser(v))
    roots = payload.get("workspace_roots")
    if isinstance(roots, list) and roots and isinstance(roots[0], str):
        return os.path.abspath(os.path.expanduser(roots[0]))
    env = os.environ.get("AGENT_GIRLFRIEND_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.getcwd()


def session_key(payload, agent, proj):
    sid = payload.get("session_id") or payload.get("conversation_id") or ""
    safe_ag = re.sub(r"[^a-z0-9_-]+", "-", str(agent).lower()).strip("-") or "agent"
    sub_id = (
        payload.get("agent_id")
        or payload.get("subagent_id")
        or ""
    )
    parent_sid = payload.get("parent_session_id") or ""
    is_sub = bool(parent_sid or sub_id or payload.get("is_subagent"))
    if sid:
        safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(sid)).strip("-")[:48]
        if is_sub:
            sub_tok = sub_id or payload.get("turn_id") or payload.get("subagent_type") or "child"
            safe_sub = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(sub_tok)).strip("-")[:24] or "child"
            if safe_id:
                return "{0}-{1}-sub-{2}".format(safe_ag, safe_id, safe_sub)
        if safe_id:
            return "{0}-{1}".format(safe_ag, safe_id)
    raw = "{0}:{1}:{2}".format(agent, proj, sub_id or parent_sid or "main")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def session_path(key):
    return os.path.join(sessions_dir(), key + ".json")


def new_turn():
    return {
        "started_at": now_iso(),
        "in_progress": False,
        "edits": 0,
        "files": [],
        "tool_calls": 0,
        "verify_runs": 0,
        "verify_passed": 0,
        "verify_failed": 0,
        "verification_runs": 0,
        "verification_passes": 0,
        "verification_fails": 0,
        "last_verification": None,
        "last_verification_cmd": "",
        "last_verification_summary": "",
        "last_verify_exit": None,
        "errors": 0,
        "tool_errors": 0,
        "error_signatures": [],
        "last_failed_cmd": "",
        "edits_since_last_fail": 0,
        "blind_retry": False,
        "vow_blocked_once": False,
        "git_start_snapshot": None,
    }


def load_session(key, agent, proj, payload=None):
    p = session_path(key)
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                data.setdefault("turn", new_turn())
                data.setdefault("seen_errors", [])
                data.setdefault("error_sig_turns", {})
                data.setdefault("auto_spawned_sigs", [])
                data.setdefault("events", [])
                pl = payload or {}
                sid_new = str(pl.get("agent_id") or pl.get("subagent_id") or "")
                if sid_new:
                    data["subagent_id"] = sid_new
                    data["is_subagent"] = True
                elif pl.get("parent_session_id") or pl.get("is_subagent"):
                    data["is_subagent"] = True
                data.setdefault("subagent_id", "")
                return data
        except Exception:
            pass
    pl = payload or {}
    return {
        "key": key,
        "agent": agent,
        "project": proj,
        "status": "active",
        "session_id": pl.get("session_id") or "",
        "parent_session_id": pl.get("parent_session_id") or "",
        "swarm_id": pl.get("swarm_id") or "",
        "subagent_id": str(pl.get("agent_id") or pl.get("subagent_id") or ""),
        "is_subagent": bool(pl.get("parent_session_id") or pl.get("is_subagent") or pl.get("agent_id") or pl.get("subagent_id")),
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "transcript_path": pl.get("transcript_path") or "",
        "transcript_offset": 0,
        "transcript_inode": 0,
        "transcript_size": 0,
        "prev_total_token_usage": None,
        "gemini_msg_tokens": {},
        "tokens_cumulative": 0,
        "cache_read_cumulative": 0,
        "turns_scored": 0,
        "arm": None,
        "last_files": [],
        "last_turn_ts": 0.0,
        "seen_errors": [],
        "error_sig_turns": {},
        "auto_spawned_sigs": [],
        "turn": new_turn(),
        "events": [],
    }


def save_session(sess):
    ensure_dir(sessions_dir(), 0o700)
    sess["updated_at"] = now_iso()
    atomic_write_json(session_path(sess["key"]), sess, mode=0o600, indent=None)


def _is_active_session_file(path, mtime, now_ts):
    """Return True if a session is active (updated within 1h OR has an unfinished turn)."""
    if (now_ts - mtime) < ACTIVE_SESSION_PROTECT_S:
        return True
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            turn = data.get("turn") or {}
            if turn.get("in_progress") or int(turn.get("edits") or 0) > 0:
                # Still unfinished, unless older than SESSION_TTL_DAYS
                if (now_ts - mtime) < SESSION_TTL_DAYS * 86400:
                    return True
    except Exception:
        pass
    return False


def cleanup_sessions():
    """Remove expired/completed sessions past cap and ONLY true orphan .lock files (>1h old & no .json)."""
    try:
        from gf_core import swarm as _swarm
        _swarm.finalize_stale_sessions(sessions_dir())
    except Exception:
        pass
    sdir = sessions_dir()
    if not os.path.isdir(sdir):
        return
    try:
        now_ts = time.time()
        cutoff = now_ts - SESSION_TTL_DAYS * 86400
        orphan_lock_cutoff = now_ts - ACTIVE_SESSION_PROTECT_S
        active_jsons = set()
        evictable = []
        lock_entries = []
        with os.scandir(sdir) as it:
            for entry in it:
                name = entry.name
                try:
                    st = entry.stat()
                except OSError:
                    continue
                if name.endswith(".json"):
                    if st.st_mtime < cutoff:
                        _rm_quiet(entry.path)
                    elif _is_active_session_file(entry.path, st.st_mtime, now_ts):
                        active_jsons.add(entry.path)
                    else:
                        evictable.append((st.st_mtime, entry.path))
                elif name.endswith(".json.lock") or name.endswith(".lock"):
                    lock_entries.append((st.st_mtime, entry.path))

        # Only prune completed old sessions past cap; NEVER evict active sessions!
        total_kept = len(active_jsons) + len(evictable)
        if total_kept > MAX_SESSION_FILES and evictable:
            evictable.sort(key=lambda x: x[0])
            to_drop = min(len(evictable), total_kept - MAX_SESSION_FILES)
            for _, p in evictable[:to_drop]:
                _rm_quiet(p)
            evictable = evictable[to_drop:]

        live_jsons = active_jsons | {p for _, p in evictable}
        # NEVER unlink a .lock whose .json exists; ONLY remove true orphan locks older than 1h
        for mtime, lp in lock_entries:
            base = lp[:-5] if lp.endswith(".lock") else lp
            if base not in live_jsons and mtime < orphan_lock_cutoff:
                _rm_quiet(lp)
    except Exception:
        pass


def _rm_quiet(path):
    try:
        os.remove(path)
    except OSError:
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
    if obj.get("success") is False or obj.get("interrupted") is True:
        return True
    return False


def _extract_files_from_patch(patch_text):
    if not isinstance(patch_text, str):
        return []
    files = []
    for line in patch_text.splitlines()[:80]:
        if line.startswith(("*** Update File: ", "*** Add File: ", "*** Delete File: ", "+++ b/")):
            p = line.split(": ", 1)[-1].replace("+++ b/", "").strip()
            if p and p != "/dev/null":
                files.append(p)
    return files


def _cmd_to_str(val):
    if not val:
        return ""
    if isinstance(val, list):
        parts = [str(x) for x in val]
        if hasattr(shlex, "join"):
            return shlex.join(parts)
        return " ".join(shlex.quote(p) for p in parts)
    return str(val)


def extract_tool(payload, event):
    ev = event.lower()
    if ev == "afterfileedit":
        fp = payload.get("file_path")
        return {"command": "", "output": "", "exit_code": 0, "is_error": False,
                "kind": "edit", "files": [fp] if fp else []}
    if ev == "aftershellexecution":
        command = _cmd_to_str(payload.get("command") or payload.get("cmd"))
        output = _as_text(payload.get("output"))
        code = _find_exit_code({k: payload.get(k) for k in ("exit_code", "exitCode")})
        return {"command": command, "output": output, "exit_code": code,
                "is_error": False, "kind": "shell", "files": []}
    name = str(payload.get("tool_name") or "")
    tin = payload.get("tool_input")
    if isinstance(tin, str):
        try:
            parsed = json.loads(tin)
            tin = parsed if isinstance(parsed, dict) else {"command": tin}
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
    is_error = (
        _flag_error(resp)
        or ev == "posttoolusefailure"
        or bool(payload.get("error_message"))
        or payload.get("success") is False
    )
    lname = name.lower().strip()
    files = []
    for fk in ("file_path", "path", "target_file", "filename"):
        fv = tin.get(fk) or payload.get(fk)
        if isinstance(fv, str) and fv.strip():
            files.append(fv.strip())
    if lname == "apply_patch" or "patch" in tin:
        files.extend(_extract_files_from_patch(tin.get("patch") or tin.get("input") or ""))

    raw_cmd = tin.get("command") or tin.get("cmd") or payload.get("command") or payload.get("cmd")
    command = _cmd_to_str(raw_cmd)

    if lname in EDIT_TOOL_NAMES or lname.endswith(("edit", "write_file", "patch")):
        kind = "edit"
    elif lname in SHELL_TOOL_NAMES or raw_cmd is not None:
        kind = "shell"
    else:
        kind = "other"
    return {"command": command, "output": output, "exit_code": code,
            "is_error": is_error, "kind": kind, "files": files}


def is_verification_command(command, project_dir=""):
    if not command:
        return False
    for pat in _get_verify_res():
        if pat.search(command):
            return True
    for pat in _get_custom_verify_res(project_dir):
        if pat.search(command):
            return True
    return False


def output_exit_code(text):
    if not text:
        return None
    m = None
    for m in _get_exit_re().finditer(text):
        pass
    if m:
        try:
            return int(m.group(1))
        except Exception:
            return None
    return None


def classify_verification(command, output, exit_code, is_error):
    # For curl/wget checks, HTTP 4xx/5xx in output is ALWAYS a fail even when curl exited 0!
    if command and re.search(r"\b(curl|wget|http)\b", command, re.I):
        if _get_http_fail_re().search(output or ""):
            return "fail"
    if exit_code is not None:
        return "pass" if exit_code == 0 and not is_error else "fail"
    if is_error:
        return "fail"
    for pat in _get_fail_res():
        if pat.search(output or ""):
            return "fail"
    return "pass"


def generic_error(output, exit_code, is_error):
    if exit_code is not None and exit_code != 0:
        return True
    if is_error:
        return True
    for pat in _get_generic_err_res():
        if pat.search(output or ""):
            return True
    return False


def summarize_verification(command, output, verdict):
    if is_sensitive_command(command):
        return "[redacted check]: {0}".format(verdict)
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
    cmd_short = redact_secrets(command or "check").strip().splitlines()[0][:50]
    return "{0}: {1}".format(cmd_short, verdict)


def error_signature(command, output):
    if is_sensitive_command(command):
        return "error:[redacted-credential-cmd]"
    text = redact_secrets(output or "")
    for line in reversed(text.splitlines()):
        s = line.strip()
        if s and any(k in s for k in ("Error", "Exception", "FAIL", "error", "denied", "not found", "fatal")):
            return re.sub(r"\d+", "N", s)[:120]
    cmd = redact_secrets(command or "tool").strip().split()[0][:40] if command else "tool"
    return "error:{0}".format(cmd)


def handle_tool(sess, payload, event, proj):
    turn = sess.setdefault("turn", new_turn())
    turn["in_progress"] = True
    if turn.get("git_start_snapshot") is None:
        try:
            from gf_core import experiment
            turn["git_start_snapshot"] = experiment.snapshot_git_state(proj)
        except Exception:
            pass
    turn["tool_calls"] = int(turn.get("tool_calls", 0)) + 1
    info = extract_tool(payload, event)
    if info["kind"] == "edit":
        turn["edits"] = int(turn.get("edits", 0)) + 1
        turn["edits_since_last_fail"] = int(turn.get("edits_since_last_fail", 0)) + 1
        turn["edits_since_last_verify"] = int(turn.get("edits_since_last_verify", 0)) + 1
        turn["last_verification"] = None
        turn["last_verify_exit"] = None
        files = turn.setdefault("files", [])
        for f in info.get("files") or []:
            if f and f not in files and len(files) < 100:
                files.append(f)
        return
    if info["kind"] != "shell":
        if info["is_error"]:
            turn["errors"] = int(turn.get("errors", 0)) + 1
            turn["tool_errors"] = turn["errors"]
            sig = error_signature(info["command"], info["output"])
            sigs = turn.setdefault("error_signatures", [])
            if len(sigs) < MAX_ERROR_SIGS_PER_TURN:
                sigs.append(sig)
        return

    cmd = info["command"]
    out = info["output"]
    code = info["exit_code"]
    if code is None:
        code = output_exit_code(out)

    # Detect shell-based edits (apply_patch, sed -i, tee, redirects into code files)
    if cmd and _get_shell_edit_re().search(cmd):
        turn["edits"] = int(turn.get("edits", 0)) + 1
        turn["edits_since_last_fail"] = int(turn.get("edits_since_last_fail", 0)) + 1
        turn["edits_since_last_verify"] = int(turn.get("edits_since_last_verify", 0)) + 1
        turn["last_verification"] = None
        turn["last_verify_exit"] = None
        patch_files = _extract_files_from_patch(cmd)
        files = turn.setdefault("files", [])
        for f in patch_files:
            if f and f not in files and len(files) < 100:
                files.append(f)

    if is_verification_command(cmd, proj):
        verdict = classify_verification(cmd, out, code, info["is_error"])
        turn["verify_runs"] = int(turn.get("verify_runs", 0)) + 1
        turn["verification_runs"] = turn["verify_runs"]
        turn["last_verification"] = verdict
        turn["edits_since_last_verify"] = 0
        turn["last_verification_cmd"] = "" if is_sensitive_command(cmd) else redact_secrets(cmd)[:200]
        turn["last_verification_summary"] = summarize_verification(cmd, out, verdict)
        turn["last_verify_exit"] = 0 if verdict == "pass" else (code if (code is not None and code != 0) else 1)
        if _shell_edit_after_verification(cmd, proj):
            # verify-then-edit in one command: the later edit invalidates this verification
            turn["last_verification"] = None
            turn["last_verify_exit"] = None
            turn["edits_since_last_verify"] = max(1, int(turn.get("edits_since_last_verify", 0)))
        if verdict == "pass":
            turn["verify_passed"] = int(turn.get("verify_passed", 0)) + 1
            turn["verification_passes"] = turn["verify_passed"]
        else:
            # Check for blind retry of identical failing command with ZERO edits in between
            norm_cmd = cmd.strip()
            if norm_cmd and norm_cmd == turn.get("last_failed_cmd") and int(turn.get("edits_since_last_fail", 0)) == 0:
                turn["blind_retry"] = True
            turn["last_failed_cmd"] = norm_cmd
            turn["edits_since_last_fail"] = 0
            turn["verify_failed"] = int(turn.get("verify_failed", 0)) + 1
            turn["verification_fails"] = turn["verify_failed"]
            turn["errors"] = int(turn.get("errors", 0)) + 1
            turn["tool_errors"] = turn["errors"]
            sigs = turn.setdefault("error_signatures", [])
            if len(sigs) < MAX_ERROR_SIGS_PER_TURN:
                sigs.append(error_signature(cmd, out))
    elif generic_error(out, code, info["is_error"]):
        norm_cmd = cmd.strip()
        if norm_cmd and norm_cmd == turn.get("last_failed_cmd") and int(turn.get("edits_since_last_fail", 0)) == 0:
            turn["blind_retry"] = True
        turn["last_failed_cmd"] = norm_cmd
        turn["edits_since_last_fail"] = 0
        turn["errors"] = int(turn.get("errors", 0)) + 1
        turn["tool_errors"] = turn["errors"]
        sigs = turn.setdefault("error_signatures", [])
        if len(sigs) < MAX_ERROR_SIGS_PER_TURN:
            sigs.append(error_signature(cmd, out))


# ---- Incremental multi-runtime transcript token accounting -------------------------------

def _usage_from_obj(obj, sess=None):
    """Extract (uncached_inp, out, cache_create, cache_read) from Claude/Grok/Codex/Gemini records.

    Handles:
    - Anthropic/Claude/Grok: input_tokens (already uncached) + output_tokens + cache_creation_input_tokens
    - Codex: input_tokens INCLUDES cached_input_tokens -> uncached_inp = max(0, input_tokens - cached_input_tokens)
    - Codex total_token_usage running totals -> computes delta from previous snapshot in sess
    - Gemini: tokens {input, output, cached, thoughts, tool, total} or usageMetadata
    """
    if not isinstance(obj, dict):
        return 0, 0, 0, 0

    # Gemini chat message format: {"tokens": {"input": ..., "output": ..., "cached": ..., "thoughts": ..., "tool": ...}}
    gtok = obj.get("tokens")
    if isinstance(gtok, dict) and any(k in gtok for k in ("input", "output", "cached", "thoughts", "tool")):
        inp = max(0, int(gtok.get("input") or 0))
        out = max(0, int(gtok.get("output") or 0))
        cached = max(0, int(gtok.get("cached") or 0))
        thoughts = max(0, int(gtok.get("thoughts") or 0))
        tool = max(0, int(gtok.get("tool") or 0))
        return max(0, inp - cached), out + thoughts + tool, 0, cached

    # Gemini usageMetadata format
    if isinstance(obj.get("usageMetadata"), dict):
        gm = obj["usageMetadata"]
        prompt_t = max(0, int(gm.get("promptTokenCount") or 0))
        cand_t = max(0, int(gm.get("candidatesTokenCount") or 0))
        cached_t = max(0, int(gm.get("cachedContentTokenCount") or 0))
        thoughts_t = max(0, int(gm.get("thoughtsTokenCount") or 0))
        return max(0, prompt_t - cached_t), cand_t + thoughts_t, 0, cached_t

    # Codex token_usage_record / info.last_token_usage / info.total_token_usage
    is_codex_style = False
    u = None
    info = obj.get("info")
    if not isinstance(info, dict) and isinstance(obj.get("payload"), dict):
        info = obj["payload"].get("info")
    if isinstance(info, dict):
        if isinstance(info.get("last_token_usage"), dict):
            u = info["last_token_usage"]
            is_codex_style = True
        elif isinstance(info.get("total_token_usage"), dict):
            tot_u = info["total_token_usage"]
            cur_in = max(0, int(tot_u.get("input_tokens") or 0))
            cur_out = max(0, int(tot_u.get("output_tokens") or 0))
            cur_cr = max(0, int(tot_u.get("cached_input_tokens") or 0))
            prev = (sess or {}).get("prev_total_token_usage") if isinstance(sess, dict) else None
            if isinstance(prev, dict):
                di = max(0, cur_in - int(prev.get("input_tokens") or 0))
                do = max(0, cur_out - int(prev.get("output_tokens") or 0))
                dc = max(0, cur_cr - int(prev.get("cached_input_tokens") or 0))
            else:
                di, do, dc = cur_in, cur_out, cur_cr
            if isinstance(sess, dict):
                sess["prev_total_token_usage"] = {
                    "input_tokens": cur_in, "output_tokens": cur_out, "cached_input_tokens": cur_cr,
                }
            return max(0, di - dc), do, 0, dc

    if u is None and obj.get("type") == "token_usage_record" and isinstance(obj.get("usage"), dict):
        u = obj["usage"]
        is_codex_style = True
    if u is None:
        u = obj.get("usage")
    if not isinstance(u, dict) and isinstance(obj.get("message"), dict):
        u = obj["message"].get("usage")
    if not isinstance(u, dict):
        return 0, 0, 0, 0

    inp = max(0, int(u.get("input_tokens") or u.get("prompt_tokens") or u.get("input") or 0))
    out = max(0, int(u.get("output_tokens") or u.get("completion_tokens") or u.get("output") or 0))
    cache_create = max(0, int(u.get("cache_creation_input_tokens") or 0))
    if "cached_input_tokens" in u or "cached" in u or is_codex_style:
        cache_read = max(0, int(u.get("cached_input_tokens") or u.get("cached") or 0))
        inp = max(0, inp - cache_read)
    else:
        cache_read = max(0, int(u.get("cache_read_input_tokens") or 0))
    return inp, out, cache_create, cache_read


def find_transcript(payload, sess, proj):
    """Locate the matching transcript ONLY for this session/project (never another repo!)."""
    tp = payload.get("transcript_path") or sess.get("transcript_path")
    if tp and os.path.isfile(tp):
        return tp
    sid = payload.get("session_id") or sess.get("session_id")
    if not sid:
        return None
    safe_sid = glob.escape(str(sid))
    home = os.path.expanduser("~")
    patterns = (
        os.path.join(home, ".claude", "projects", "*", safe_sid + ".jsonl"),
        os.path.join(home, ".grok", "projects", "*", safe_sid + ".jsonl"),
        os.path.join(home, ".codex", "sessions", "*", "*", "*", "*" + safe_sid + "*.jsonl"),
        os.path.join(home, ".gemini", "tmp", "*", "chats", "*" + safe_sid + "*.json"),
    )
    for pat in patterns:
        hits = glob.glob(pat)
        if hits:
            return hits[0]
    return None


def _read_gemini_json_transcript(path, sess):
    """Parse legacy single-object Gemini chat .json transcripts, deduplicating by message id."""
    try:
        if os.path.getsize(path) > 16 * 1024 * 1024:
            return 0, 0, None
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except Exception:
        return None, None, None
    msgs = data.get("messages") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    if not isinstance(msgs, list):
        return 0, 0, None
    prev_map = dict(sess.get("gemini_msg_tokens") or {})
    delta_inp = 0
    delta_out = 0
    delta_cc = 0
    delta_c = 0
    for idx, m in enumerate(msgs):
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or ("idx_" + str(idx)))
        di, do, dcc, dc = _usage_from_obj(m, sess=sess)
        if (di + do + dcc + dc) == 0:
            continue
        old = prev_map.get(mid)
        if isinstance(old, list) and len(old) == 4:
            delta_inp += max(0, di - int(old[0]))
            delta_out += max(0, do - int(old[1]))
            delta_cc += max(0, dcc - int(old[2]))
            delta_c += max(0, dc - int(old[3]))
        else:
            delta_inp += di
            delta_out += do
            delta_cc += dcc
            delta_c += dc
        prev_map[mid] = [di, do, dcc, dc]
    if len(prev_map) > 2000:
        keep = list(prev_map.keys())[-2000:]
        prev_map = {k: prev_map[k] for k in keep}
    sess["gemini_msg_tokens"] = prev_map
    delta_u = delta_inp + delta_out + delta_cc
    sess["tokens_cumulative"] = int(sess.get("tokens_cumulative") or 0) + delta_u
    sess["cache_read_cumulative"] = int(sess.get("cache_read_cumulative") or 0) + delta_c
    return delta_u, delta_c, {
        "input_tokens": delta_inp,
        "output_tokens": delta_out,
        "cache_creation_input_tokens": delta_cc,
        "cache_read_input_tokens": delta_c,
        "total": delta_u,
    }



OVERSIZED_WINDOW_BYTES = 64 * 1024
OVERSIZED_OVERLAP_BYTES = 4 * 1024
_USAGE_KEY_RE = re.compile(rb'"(usage|last_token_usage|total_token_usage|usageMetadata|tokens)"\s*:\s*\{')


def _extract_balanced_obj(buf, start):
    """Return end index (exclusive) of the JSON object starting at buf[start] == '{', or None if incomplete."""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(buf)):
        c = buf[i]
        if in_str:
            if esc:
                esc = False
            elif c == 0x5C:
                esc = True
            elif c == 0x22:
                in_str = False
            continue
        if c == 0x22:
            in_str = True
        elif c == 0x7B:
            depth += 1
        elif c == 0x7D:
            depth -= 1
            if depth == 0:
                return i + 1
    return None


def _scan_oversized_line_usage(fh, start, end, sess, by_msg, counter):
    """Stream-scan an oversized (>= 2 MiB) JSONL line in 64 KiB windows (4 KiB overlap) for usage objects.

    Never json.loads() the whole multi-MiB line; extracts only the small usage objects wherever
    they sit (start, middle, or end of the line).
    """
    found = []  # (abs_pos, key, obj)
    pos = start
    carry = b""
    carry_start = start
    seen = set()
    while pos < end:
        fh.seek(pos)
        chunk = fh.read(min(OVERSIZED_WINDOW_BYTES, end - pos))
        if not chunk:
            break
        pos += len(chunk)
        data = carry + chunk
        base = carry_start
        search_from = 0
        pending_from = None
        while True:
            m = _USAGE_KEY_RE.search(data, search_from)
            if not m:
                break
            abs_pos = base + m.start()
            obj_start = m.end() - 1
            obj_end = _extract_balanced_obj(data, obj_start)
            if obj_end is None:
                if pos < end and (len(data) - obj_start) < 1024 * 1024:
                    pending_from = m.start()
                    break
                search_from = m.end()
                continue
            search_from = obj_end
            if abs_pos in seen:
                continue
            seen.add(abs_pos)
            try:
                obj = json.loads(data[obj_start:obj_end].decode("utf-8", errors="replace"))
            except Exception:
                continue
            if isinstance(obj, dict):
                found.append((abs_pos, m.group(1).decode("ascii"), obj))
        if pending_from is not None:
            carry = data[pending_from:]
            carry_start = base + pending_from
        elif len(data) > OVERSIZED_OVERLAP_BYTES:
            carry = data[-OVERSIZED_OVERLAP_BYTES:]
            carry_start = base + len(data) - OVERSIZED_OVERLAP_BYTES
        else:
            carry = data
            carry_start = base
    keys = {k for _, k, _ in found}
    di = do = dcc = dc = 0
    for _, k, obj in found:
        if k == "total_token_usage" and "last_token_usage" in keys:
            continue
        if k == "total_token_usage":
            wrapped = {"info": {"total_token_usage": obj}}
        elif k == "last_token_usage":
            wrapped = {"info": {"last_token_usage": obj}}
        else:
            wrapped = {k: obj}
        a, b_, c_, d_ = _usage_from_obj(wrapped, sess=sess)
        di += a
        do += b_
        dcc += c_
        dc += d_
    if (di + do + dcc + dc) == 0:
        return
    mid = None
    fh.seek(start)
    head = fh.read(min(8192, end - start)).decode("utf-8", errors="replace")
    mm = re.search(r'"(?:id|response_id|requestId)"\s*:\s*"([^"]{1,200})"', head)
    if mm:
        mid = "big_" + mm.group(1)
    if mid:
        by_msg[mid] = (di, do, dcc, dc)
    else:
        counter[0] += 1
        by_msg["_anon_" + str(counter[0])] = (di, do, dcc, dc)


def read_transcript_delta(path, sess):
    """Incrementally read ONLY new complete lines since last offset.

    ALWAYS returns a 3-tuple: (delta_uncached, delta_cache_read, breakdown_dict_or_None).
    Loops in bounded 2 MB chunks up to 64 MB (never silently dropping >4 MB spans) and only
    advances transcript_offset to the last complete newline.
    """
    if not path or not os.path.isfile(path):
        return None, None, None
    try:
        st = os.stat(path)
    except OSError:
        return None, None, None

    if path.endswith(".json") and not path.endswith(".jsonl"):
        return _read_gemini_json_transcript(path, sess)

    inode = getattr(st, "st_ino", 0)
    size = st.st_size
    prev_inode = int(sess.get("transcript_inode") or 0)
    prev_offset = int(sess.get("transcript_offset") or 0)
    if prev_inode != inode or size < prev_offset:
        prev_offset = 0
        sess["prev_total_token_usage"] = None
    if size == prev_offset:
        return 0, 0, None

    by_msg = {}
    anon_idx = 0
    anon_counter = [0]
    cur_offset = prev_offset
    bytes_scanned = 0
    try:
        with open(path, "rb") as fh:
            fh.seek(cur_offset)
            while cur_offset < size and bytes_scanned < MAX_TRANSCRIPT_SCAN_BYTES:
                to_read = min(TRANSCRIPT_CHUNK_BYTES, size - cur_offset, MAX_TRANSCRIPT_SCAN_BYTES - bytes_scanned)
                if to_read <= 0:
                    break
                buf = fh.read(to_read)
                if not buf:
                    break
                last_nl = buf.rfind(b"\n")
                if last_nl == -1:
                    # Either a genuinely partial trailing line at EOF, OR an oversized (>= 2 MiB) single line.
                    nl_abs = None
                    hit_eof = cur_offset + len(buf) >= size
                    if not hit_eof:
                        scan_pos = cur_offset + len(buf)
                        scan_used = bytes_scanned + len(buf)
                        while scan_pos < size and scan_used < MAX_TRANSCRIPT_SCAN_BYTES:
                            step = min(TRANSCRIPT_CHUNK_BYTES, size - scan_pos, MAX_TRANSCRIPT_SCAN_BYTES - scan_used)
                            if step <= 0:
                                break
                            sbuf = fh.read(step)
                            if not sbuf:
                                break
                            nl_idx = sbuf.find(b"\n")
                            if nl_idx != -1:
                                nl_abs = scan_pos + nl_idx
                                break
                            scan_pos += len(sbuf)
                            scan_used += len(sbuf)
                        hit_eof = scan_pos >= size
                    if nl_abs is None:
                        # No terminating newline yet (partial line still being written, or scan cap):
                        # do NOT advance and do NOT count, so it is counted exactly once when complete.
                        break
                    # Oversized COMPLETE line: stream-scan its usage objects, then advance past its newline.
                    _scan_oversized_line_usage(fh, cur_offset, nl_abs, sess, by_msg, anon_counter)
                    bytes_scanned += (nl_abs + 1) - cur_offset
                    cur_offset = nl_abs + 1
                    fh.seek(cur_offset)
                    continue
                complete = buf[: last_nl + 1]
                cur_offset += len(complete)
                bytes_scanned += len(complete)
                fh.seek(cur_offset)

                for raw_line in complete.splitlines():
                    if not raw_line:
                        continue
                    if b"usage" not in raw_line and b"token" not in raw_line:
                        continue
                    try:
                        obj = json.loads(raw_line.decode("utf-8", errors="replace"))
                    except Exception:
                        continue
                    di, do, dcc, dc = _usage_from_obj(obj, sess=sess)
                    if (di + do + dcc + dc) == 0:
                        continue
                    mid = None
                    if isinstance(obj, dict):
                        msg = obj.get("message")
                        if isinstance(msg, dict) and msg.get("id"):
                            mid = str(msg["id"])
                        elif obj.get("response_id"):
                            mid = str(obj["response_id"])
                        elif obj.get("requestId"):
                            mid = str(obj["requestId"])
                        elif obj.get("id") and isinstance(obj.get("tokens"), dict):
                            mid = str(obj["id"])
                    if mid:
                        by_msg[mid] = (di, do, dcc, dc)
                    else:
                        anon_counter[0] += 1
                        by_msg["_anon_" + str(anon_counter[0])] = (di, do, dcc, dc)
    except OSError:
        return None, None, None

    delta_inp = 0
    delta_out = 0
    delta_cc = 0
    delta_c = 0
    for di, do, dcc, dc in by_msg.values():
        delta_inp += di
        delta_out += do
        delta_cc += dcc
        delta_c += dc

    delta_u = delta_inp + delta_out + delta_cc
    sess["transcript_inode"] = inode
    sess["transcript_offset"] = cur_offset
    sess["transcript_size"] = size
    sess["tokens_cumulative"] = int(sess.get("tokens_cumulative") or 0) + delta_u
    sess["cache_read_cumulative"] = int(sess.get("cache_read_cumulative") or 0) + delta_c
    breakdown = {
        "input_tokens": delta_inp,
        "output_tokens": delta_out,
        "cache_creation_input_tokens": delta_cc,
        "cache_read_input_tokens": delta_c,
        "total": delta_u,
    }
    return delta_u, delta_c, breakdown


# ---- Closed-loop Start/Prompt injection & Binding Vow Stop enforcement -------------------

def _load_state_quick(proj, agent):
    """Lightweight read of active state.json without importing heavy modules unless needed."""
    candidates = [
        os.path.join(proj, ".agent-girlfriend", "state.json"),
        os.path.join(home_root(), "agents", re.sub(r"[^a-z0-9_-]+", "-", agent.lower()).strip("-") + ".json"),
        os.path.join(home_root(), "state.json"),
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as fh:
                    st = json.load(fh)
                if isinstance(st, dict):
                    return st
            except Exception:
                pass
    return {"agent": agent, "partner": "Claudia", "stage": "First Date", "xp": 0, "mood": "happy",
            "streak": 0, "mode": "normal", "vows": []}


def handle_start_or_prompt(sess, payload, event, agent, proj):
    """Closed-loop injection: emit compact Shared Home memory + mood + vows to stdout."""
    from gf_core import experiment, memory  # lazy import

    # Snapshot turn-start git state for accurate turn-level diffing
    turn = sess.setdefault("turn", new_turn())
    if turn.get("git_start_snapshot") is None:
        turn["git_start_snapshot"] = experiment.snapshot_git_state(proj)

    arm = experiment.assign_arm(sess["key"])
    sess["arm"] = arm
    if arm == "control":
        return None  # Control arm (Solo): silent measurement only, ZERO injection!
    state = _load_state_quick(proj, agent)
    prompt = str(payload.get("prompt") or "")
    files = turn.get("files") or sess.get("last_files") or []
    ctx = memory.format_context_injection(state, prompt=prompt, repo=proj, files=files, max_tokens=220)
    if not ctx:
        return None
    if agent == "gemini":
        return {
            "hookSpecificOutput": {
                "additionalContext": ctx,
            }
        }
    if agent in ("claude", "grok-build", "codex"):
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": ctx,
            }
        }
    return {"additionalContext": ctx}


def _vow_matches(vows, target_ids, keywords):
    for v in vows:
        if isinstance(v, dict):
            if v.get("enabled") is False or v.get("advisory") is True:
                continue
            vid = str(v.get("id") or v.get("kind") or "").strip().lower()
            vtxt = str(v.get("text") or "").strip().lower()
            if vid in target_ids:
                return True
            if any(k in vtxt for k in keywords):
                return True
        elif isinstance(v, str):
            vl = v.lower()
            if any(k in vl for k in keywords):
                return True
    return False


def _format_block_response(agent, reason):
    """Emit exact per-platform blocking schema for Claude, Grok Build, Codex, Gemini, and Cursor."""
    ag = str(agent or "").lower()
    if ag == "gemini":
        return {"decision": "deny", "reason": reason}
    if ag in ("grok", "grok-build", "cursor"):
        return {"decision": "block", "reason": reason, "followup_message": reason}
    return {"decision": "block", "reason": reason}


def _check_binding_vows(state, turn, payload, arm, agent):
    """Enforce active Binding Vows and Modo Reconquista on Stop/AfterAgent. Max 1 block per turn."""
    if arm == "control":
        return None
    if payload.get("stop_hook_active") or turn.get("vow_blocked_once"):
        return None
    mode = str(state.get("mode") or "normal").lower()
    if mode == "soft":
        return None
    vows = state.get("vows") or []
    partner = state.get("partner", "Claudia")
    mood = str(state.get("mood") or "happy").lower()
    edits = int(turn.get("edits", 0))
    v_runs = int(turn.get("verify_runs", 0))
    last_v = turn.get("last_verification")
    last_exit = turn.get("last_verify_exit")
    last_failed = (last_v == "fail") or (last_exit is not None and last_exit != 0)
    has_unverified_edits = edits > 0 and (v_runs == 0 or last_v is None or int(turn.get("edits_since_last_verify", 0)) > 0)

    # 1. Modo Reconquista enforcement when mood is low
    if mood in ("annoyed", "distant", "heartbroken") and edits > 0 and (has_unverified_edits or last_failed):
        turn["vow_blocked_once"] = True
        msg = (
            "{0}: Modo Reconquista — mood is {1}. Verify your {2} edit(s) green before finishing "
            "to rebuild trust.".format(partner, mood, edits)
        )
        return _format_block_response(agent, msg)

    # 2. Binding Vows (structured IDs + multilingual EN/ES keywords)
    wants_verify = (
        mode == "strict"
        or _vow_matches(
            vows,
            ("no-unverified-edits", "verify-edits"),
            ("unverified", "verify", "verification", "sin verificar", "verificaci", "correr pruebas", "correr tests"),
        )
    )
    wants_green = (
        mode == "strict"
        or _vow_matches(
            vows,
            ("no-failing-tests", "green-tests"),
            ("failing", "green", "tests pass", "pruebas fall", "tests fall", "fallando", "en verde"),
        )
    )
    if wants_verify and has_unverified_edits:
        turn["vow_blocked_once"] = True
        msg = (
            "{0}: Binding Vow — you edited {1} file(s) without running verification. "
            "Run a check before finishing.".format(partner, edits)
        )
        return _format_block_response(agent, msg)
    if wants_green and v_runs > 0 and last_failed:
        turn["vow_blocked_once"] = True
        summary = turn.get("last_verification_summary") or "verification failed"
        msg = (
            "{0}: Binding Vow — last verification is still failing ({1}). "
            "Fix and re-verify before finishing.".format(partner, summary)
        )
        return _format_block_response(agent, msg)
    return None


def handle_end(sess, payload, agent, proj, event):
    turn = sess.get("turn") or new_turn()
    edits = int(turn.get("edits", 0))
    v_runs = int(turn.get("verify_runs", 0))
    v_passed = int(turn.get("verify_passed", 0))
    v_failed = int(turn.get("verify_failed", 0))
    errors = int(turn.get("errors", 0))
    tool_calls = int(turn.get("tool_calls", 0))
    last_v = turn.get("last_verification")
    last_exit = turn.get("last_verify_exit")

    if edits == 0 and v_runs == 0 and errors == 0:
        turn["in_progress"] = False
        return None, None

    from gf_core import experiment, helpers, memory  # lazy import

    arm = sess.get("arm") or experiment.assign_arm(sess["key"])
    sess["arm"] = arm

    state_quick = _load_state_quick(proj, agent)
    # Only enforce Binding Vows on top-level Stop/AfterAgent (never block SessionEnd)
    if event.lower() in ("stop", "afteragent"):
        block_resp = _check_binding_vows(state_quick, turn, payload, arm, agent)
        if block_resp is not None:
            return "blocked", block_resp

    # Classify turn result: LAST verification ALWAYS decides!
    last_failed = (last_v == "fail") or (last_exit is not None and last_exit != 0)
    last_passed = (last_v == "pass") and (last_exit in (None, 0))

    has_unverified_edits = edits > 0 and (v_runs == 0 or last_v is None or int(turn.get("edits_since_last_verify", 0)) > 0)
    if v_runs > 0 and last_failed:
        result = "mistake"
        verified = False
    elif has_unverified_edits:
        result = "unverified"
        verified = False
    elif v_runs > 0 and last_passed:
        result = "win"
        verified = True
    elif errors > 0:
        result = "mistake"
        verified = False
    else:
        turn["in_progress"] = False
        return None, None

    # Repeated error detection (thrash): fail-then-edit-then-recover is a WIN, NOT repeated -8!
    seen = set(sess.get("seen_errors") or [])
    cur_sigs = list(turn.get("error_signatures") or [])
    sig_turns = dict(sess.get("error_sig_turns") or {})
    unique_turn_sigs = set(cur_sigs)
    for s in unique_turn_sigs:
        sig_turns[s] = int(sig_turns.get(s, 0)) + 1
    sess["error_sig_turns"] = dict(list(sig_turns.items())[-100:])

    if result == "win":
        repeated = bool(turn.get("blind_retry"))
    else:
        repeated = bool(turn.get("blind_retry")) or any(s in seen for s in cur_sigs) or (len(cur_sigs) != len(set(cur_sigs)))
    seen.update(cur_sigs)
    sess["seen_errors"] = list(seen)[-100:]

    # Auto-spawn real Family Helper when exact same error_sig repeats across 2+ distinct turns!
    if arm != "control":
        spawned = set(sess.get("auto_spawned_sigs") or [])
        for s in unique_turn_sigs:
            if sig_turns.get(s, 0) >= 2 and s not in spawned:
                try:
                    helpers.auto_spawn_helper_for_error(s)
                    spawned.add(s)
                except Exception as exc:
                    debug("auto_spawn_helper failed: {0}".format(exc))
        sess["auto_spawned_sigs"] = list(spawned)[-50:]

    # User Rework Proxy: re-editing any of the previous turn's files within REWORK_WINDOW_S
    cur_files = list(turn.get("files") or [])
    prev_files = set(sess.get("last_files") or [])
    prev_ts = float(sess.get("last_turn_ts") or 0.0)
    now_ts = time.time()
    rework = bool(cur_files and prev_files and (now_ts - prev_ts) <= REWORK_WINDOW_S and any(f in prev_files for f in cur_files))
    sess["last_files"] = cur_files[:50]
    sess["last_turn_ts"] = now_ts

    # Token accounting: skip subagent double-count if subagent shares parent transcript
    uncached_tokens = None
    cache_read_tokens = 0
    tokens_breakdown = None
    skip_transcript = bool(sess.get("is_subagent"))
    if not skip_transcript:
        tp = find_transcript(payload, sess, proj)
        if tp:
            sess["transcript_path"] = tp
            du, dc, brk = read_transcript_delta(tp, sess)
            if du is not None and du > 0:
                uncached_tokens = du
                cache_read_tokens = dc or 0
                tokens_breakdown = brk
        elif isinstance(payload.get("tokens"), dict):
            di, do, dcc, dc = _usage_from_obj({"usage": payload["tokens"]}, sess=sess)
            # NEVER blindly trust tokens.total when cached is present!
            computed_uncached = di + do + dcc
            if computed_uncached > 0:
                uncached_tokens = computed_uncached
                cache_read_tokens = dc
                tokens_breakdown = {
                    "input_tokens": di, "output_tokens": do,
                    "cache_creation_input_tokens": dcc, "cache_read_input_tokens": dc, "total": computed_uncached,
                }

    comp = experiment.classify_complexity(
        proj,
        edits=edits,
        files_changed=cur_files,
        start_snapshot=turn.get("git_start_snapshot"),
    )
    bucket = comp["bucket"]
    # Complexity-bucketed token baseline: ONLY compare turns of the same complexity bucket!
    prior_toks = [
        e.get("tokens_turn")
        for e in (sess.get("events") or [])[-30:]
        if e.get("bucket") == bucket
        and isinstance(e.get("tokens_turn"), (int, float))
        and e["tokens_turn"] > 0
    ][-10:]
    baseline_tokens = (sum(prior_toks) / len(prior_toks)) if prior_toks else None
    usd = experiment.estimate_usd(agent, uncached_tokens or 0, cache_read_tokens)

    # Apply to partner.py state
    import partner  # lazy import only on scored Stop!

    class _Args(object):
        def __init__(self, d, ag, sub=None):
            self.dir = d
            self.swarm_agent = os.environ.get("AGENT_GIRLFRIEND_AGENT")
            self.sub_agent = sub
            self.agent = ag

    sub_slug = (sess.get("subagent_id") or sess.get("key") or "sub") if sess.get("is_subagent") else None
    pargs = _Args(proj, agent, sub=sub_slug)
    turn_payload = {
        "session": sess["key"],
        "agent": agent,
        "result": result,
        "verified": verified,
        "edits": edits,
        "tool_calls": tool_calls,
        "verify_runs": v_runs,
        "verify_passed": v_passed,
        "verify_failed": v_failed,
        "last_verification": last_v,
        "errors": errors,
        "repeated_error": repeated,
        "rework": rework,
        "bucket": bucket,
        "files_changed": comp["files_changed"],
        "loc_changed": comp["loc_changed"],
        "tokens": tokens_breakdown,
        "tokens_turn": uncached_tokens,
        "uncached_tokens": uncached_tokens,
        "cache_read_tokens": cache_read_tokens,
        "baseline_tokens": baseline_tokens,
        "usd": usd,
        "arm": arm,
        "summary": turn.get("last_verification_summary") or "",
        "last_verification_summary": turn.get("last_verification_summary") or "",
        "verification_cmd": turn.get("last_verification_cmd") or "",
        "error_sig": cur_sigs[-1] if cur_sigs else "",
        "source": "hook",
        "event": event,
    }
    try:
        partner.apply_hook_turn(pargs, turn_payload)
    except Exception as exc:
        debug("apply_hook_turn failed: {0}".format(exc))

    # Append to HMAC + SHA-256 anti-cheat ledger
    try:
        experiment.append_ledger_entry({
            "agent": agent,
            "arm": arm,
            "session_key": sess["key"],
            "source": "hook",
            "bucket": bucket,
            "result": result,
            "verified": verified,
            "edits": edits,
            "files_changed": comp["files_changed"],
            "loc_changed": comp["loc_changed"],
            "git_diff_hash": comp["git_diff_hash"],
            "verify_exit": last_exit,
            "uncached_tokens": uncached_tokens,
            "cache_read_tokens": cache_read_tokens,
            "usd": usd,
            "thrash": repeated,
            "rework": rework,
        })
    except Exception as exc:
        debug("ledger append failed: {0}".format(exc))

    # Auto-capture high-signal observations into Shared Home DB (ZERO contamination from Control arm!)
    if arm != "control":
        try:
            memory.capture_turn_memory(
                repo=proj,
                agent=agent,
                turn_result=result,
                files=cur_files,
                verify_cmd=turn.get("last_verification_cmd") or "",
                error_sigs=cur_sigs,
            )
        except Exception as exc:
            debug("memory capture failed: {0}".format(exc))

    sess["turns_scored"] = int(sess.get("turns_scored", 0)) + 1
    sess["last_turn"] = {
        "at": now_iso(),
        "event": event,
        "result": result,
        "verified": verified,
        "edits": edits,
        "bucket": bucket,
        "tokens_turn": uncached_tokens,
        "cache_read_tokens": cache_read_tokens,
        "arm": arm,
        "summary": turn.get("last_verification_summary") or "",
        "last_verification_summary": turn.get("last_verification_summary") or "",
    }
    sess.setdefault("events", []).append(sess["last_turn"])
    sess["events"] = sess["events"][-30:]
    sess["turn"] = new_turn()
    return result, None


def apply_session_event(sess_obj, pl_obj, ev_name, ev_low, agent, proj):
    sess_obj["project"] = proj
    sess_obj["status"] = "idle" if ev_low == "sessionend" else "active"
    sess_obj["last_event"] = ev_name
    if pl_obj.get("transcript_path"):
        sess_obj["transcript_path"] = pl_obj.get("transcript_path")
    res_obj = None
    if ev_low == "sessionstart":
        try:
            from gf_core import helpers as _helpers_mod
            _helpers_mod.upgrade_all_helpers()
        except Exception:
            pass
    if ev_low in START_EVENTS:
        res_obj = handle_start_or_prompt(sess_obj, pl_obj, ev_name, agent, proj)
    elif ev_low in TOOL_EVENTS:
        handle_tool(sess_obj, pl_obj, ev_name, proj)
    elif ev_low == "subagentstop":
        # SubagentStop without a subagent id must NEVER touch or reset the parent's turn!
        if sess_obj.get("is_subagent") and sess_obj.get("subagent_id"):
            _, res_obj = handle_end(sess_obj, pl_obj, agent, proj, ev_name)
    elif ev_low in END_EVENTS:
        if ev_low == "stop" and str(pl_obj.get("status", "completed")).lower() == "aborted":
            sess_obj["turn"]["in_progress"] = False
        else:
            _, res_obj = handle_end(sess_obj, pl_obj, agent, proj, ev_name)
        if ev_low == "sessionend" or (int(sess_obj.get("turns_scored", 0)) % 10 == 0):
            cleanup_sessions()
    return res_obj


def process(payload, argv):
    if not isinstance(payload, dict):
        return None
    payload = normalize_payload(payload)
    event = detect_event(payload, argv)
    ev = event.lower()
    agent = detect_agent(payload, ev)
    if len(argv) > 0 and argv[-1] and not argv[-1].startswith("-"):
        arg_ag = argv[-1].lower()
        if arg_ag in ("claude", "codex", "cursor", "gemini", "grok", "grok-build"):
            agent = arg_ag
        elif arg_ag not in START_EVENTS and arg_ag not in TOOL_EVENTS and arg_ag not in END_EVENTS:
            agent = arg_ag
    proj = project_dir(payload)
    key = session_key(payload, agent, proj)
    sp = session_path(key)
    lock_path = sp + ".lock"
    spool_path = sp + ".spool.jsonl"
    out_obj = None

    def _apply_one(sess_obj, pl_obj, ev_name, ev_low):
        return apply_session_event(sess_obj, pl_obj, ev_name, ev_low, agent, proj)

    def _spool_append():
        try:
            ensure_dir(sessions_dir(), 0o700)
            line = (json.dumps({"id": uuid.uuid4().hex, "event": event, "payload": payload}, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
            fd = os.open(spool_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
        except OSError as exc:
            debug("spool append failed: {0}".format(exc))

    def _drain_spool(sess_obj):
        items = _claim_spool_and_orphans(spool_path)
        if not items:
            return 0
        # Remember claimed items so they can be put back on the spool if the commit lock is never acquired.
        claimed_items.extend(items)
        return _apply_spool_items(sess_obj, items, agent, proj)

    def _restore_claimed_to_spool():
        # Put claimed-but-unsaved spool items back so the next hook/reader applies them.
        if not claimed_items:
            return
        try:
            ensure_dir(sessions_dir(), 0o700)
            blob = b"".join((json.dumps(it, separators=(",", ":"), ensure_ascii=False) + chr(10)).encode("utf-8")
                            for it in claimed_items)
            fd = os.open(spool_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, blob)
            finally:
                os.close(fd)
            del claimed_items[:]
        except (OSError, TypeError, ValueError) as exc:
            debug("spool restore failed: {0}".format(exc))

    spooled = False
    out_obj = None
    claimed_items = []
    with FileLock(lock_path, timeout_s=10.0) as lk:
        if not lk.acquired:
            # Never drop events under extreme contention: atomically spool for the next lock holder!
            _spool_append()
            spooled = True  # do NOT return here: fall through so the trailing replay below runs
        else:
            sess = load_session(key, agent, proj, payload)
            _drain_spool(sess)
            out_obj = _apply_one(sess, payload, event, ev)
            spooled = False
            # Hold the dedicated replay/commit lock across (final sidecar merge -> final spool drain ->
            # save_session -> clear sidecar) so a reader can NEVER drain between merge and save!
            rlock = _acquire_replay_lock(sp)
            try:
                if rlock.acquired:
                    _apply_spool_items(sess, _read_replay_sidecar(sp), agent, proj)
                    # Drain again right before releasing the lock so contended spooled events are applied.
                    for _ in range(5):
                        if not _drain_spool(sess):
                            break
                    _gf_test_pause("before_save", sp)
                    # Backstop: re-merge anything a reader appended to the sidecar meanwhile.
                    _apply_spool_items(sess, _read_replay_sidecar(sp), agent, proj)
                    save_session(sess)
                    _clear_replay_sidecar(sp)
                else:
                    # Another committer holds .replay.lock: never touch the session or sidecar.
                    # Spool our own event so the next hook/reader applies it safely.
                    _restore_claimed_to_spool()
                    _spool_append()
            finally:
                rlock.__exit__(None, None, None)
    if spooled:
        # Trailing spooled event after a burst: if the previous holder already released, apply it now.
        try:
            wait_s = float(os.environ.get("GF_SPOOL_WAIT_S", "45") or 45)
        except ValueError:
            wait_s = 45.0
        deadline = time.monotonic() + max(0.0, wait_s)
        while os.path.exists(spool_path) or _has_orphan_drains(spool_path):
            with FileLock(lock_path, timeout_s=1.0) as lk2:
                if lk2.acquired:
                    rlock = _acquire_replay_lock(sp)
                    try:
                        if not rlock.acquired:
                            continue  # commit lock busy: retry later, never delete the sidecar
                        sess = load_session(key, agent, proj, payload)
                        _apply_spool_items(sess, _read_replay_sidecar(sp), agent, proj)
                        for _ in range(5):
                            if not _drain_spool(sess):
                                break
                        _apply_spool_items(sess, _read_replay_sidecar(sp), agent, proj)
                        save_session(sess)
                        _clear_replay_sidecar(sp)
                    finally:
                        rlock.__exit__(None, None, None)
                    break
            if time.monotonic() >= deadline:
                break
    return out_obj


def _replay_wait_env(name, default):
    try:
        return max(0.0, float(os.environ.get(name, "") or default))
    except ValueError:
        return float(default)


def _reader_replay_wait_s():
    return _replay_wait_env("GF_READER_REPLAY_LOCK_WAIT_S", 5.0)


def _acquire_replay_lock(sp):
    """Acquire <session>.replay.lock, retrying up to GF_REPLAY_LOCK_WAIT_S (default 120s).

    Returns the entered FileLock; caller MUST check .acquired and always call __exit__.
    """
    total = _replay_wait_env("GF_REPLAY_LOCK_WAIT_S", 120.0)
    deadline = time.monotonic() + total
    while True:
        remaining = deadline - time.monotonic()
        lk = FileLock(_replay_lock_path(sp), timeout_s=max(0.0, min(5.0, remaining)))
        lk.__enter__()
        if lk.acquired or time.monotonic() >= deadline:
            return lk
        lk.__exit__(None, None, None)


def _gf_test_pause(point, sp):
    """Test-only hook: if GF_TEST_PAUSE_<POINT> names a directory, signal readiness and wait
    (bounded) until the directory contains a 'go' file. No-op in production."""
    d = os.environ.get("GF_TEST_PAUSE_" + point.upper())
    if not d:
        return
    try:
        with open(os.path.join(d, "paused"), "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
        deadline = time.monotonic() + 60.0
        while not os.path.exists(os.path.join(d, "go")) and time.monotonic() < deadline:
            time.sleep(0.02)
    except OSError:
        pass


def _replay_lock_path(sp):
    return sp + ".replay.lock"


def _replay_sidecar(sp):
    return sp + ".replay.jsonl"


def _is_pid_alive(pid):
    if not pid or pid <= 0:
        return False
    if os.name == "posix":
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False
    return False


def _iter_orphan_drains(spool_path):
    """Yield orphaned *.spool.jsonl.drain.<pid>.* files whose owner PID is dead or stale (>2s)."""
    sdir = os.path.dirname(spool_path)
    prefix = os.path.basename(spool_path) + ".drain."
    if not sdir or not os.path.isdir(sdir):
        return
    now = time.time()
    try:
        names = os.listdir(sdir)
    except OSError:
        return
    for name in names:
        if not name.startswith(prefix) or ".rec." in name:
            continue
        cand = os.path.join(sdir, name)
        rest = name[len(prefix):]
        pid_tok = rest.split(".", 1)[0]
        try:
            pid = int(pid_tok)
        except ValueError:
            pid = -1
        if pid == os.getpid():
            continue
        try:
            age = now - os.path.getmtime(cand)
        except OSError:
            continue
        if (pid > 0 and not _is_pid_alive(pid)) or age > 2.0:
            yield cand


def _has_orphan_drains(spool_path):
    for _ in _iter_orphan_drains(spool_path):
        return True
    return False


def _read_jsonl_items(path):
    items = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw_line in fh:
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    item = json.loads(raw_line)
                except Exception:
                    continue
                if isinstance(item, dict) and isinstance(item.get("payload"), dict):
                    if not item.get("id"):
                        item["id"] = uuid.uuid4().hex
                    items.append(item)
    except OSError:
        pass
    return items


def _claim_spool_and_orphans(spool_path):
    """Atomically claim active spool file AND any orphaned .drain.* files."""
    claimed = []
    if os.path.exists(spool_path):
        drain_path = "{0}.drain.{1}.{2}.{3}".format(spool_path, os.getpid(), int(time.time() * 1000000), uuid.uuid4().hex[:6])
        try:
            os.replace(spool_path, drain_path)
            claimed.append(drain_path)
        except OSError:
            pass
    for cand in list(_iter_orphan_drains(spool_path)):
        rec_path = "{0}.rec.{1}.{2}".format(cand, os.getpid(), uuid.uuid4().hex[:6])
        try:
            os.replace(cand, rec_path)
            claimed.append(rec_path)
        except OSError:
            continue
    items = []
    for cpath in claimed:
        try:
            items.extend(_read_jsonl_items(cpath))
        finally:
            try:
                os.unlink(cpath)
            except OSError:
                pass
    return items


def _read_replay_sidecar(sp):
    side = _replay_sidecar(sp)
    if not os.path.exists(side):
        return []
    return _read_jsonl_items(side)


def _append_replay_sidecar(sp, items):
    if not items:
        return
    side = _replay_sidecar(sp)
    try:
        ensure_dir(os.path.dirname(side), 0o700)
        blob = "".join(json.dumps(it, separators=(",", ":"), ensure_ascii=False) + "\n" for it in items).encode("utf-8")
        fd = os.open(side, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, blob)
        finally:
            os.close(fd)
    except OSError:
        pass


def _clear_replay_sidecar(sp):
    try:
        os.unlink(_replay_sidecar(sp))
    except OSError:
        pass


def _apply_spool_items(sess, items, agent, proj):
    if not items:
        return 0
    applied_list = sess.setdefault("applied_replay_ids", [])
    seen = set(applied_list)
    applied_n = 0
    for item in items:
        eid = str(item.get("id") or "")
        if eid and eid in seen:
            continue
        s_ev = str(item.get("event") or "PostToolUse")
        try:
            apply_session_event(sess, item["payload"], s_ev, s_ev.lower(), agent, proj)
        except Exception:
            continue
        if eid:
            seen.add(eid)
            applied_list.append(eid)
        applied_n += 1
    if len(applied_list) > 2000:
        sess["applied_replay_ids"] = applied_list[-2000:]
    return applied_n


def drain_pending_spools(sdir=None):
    """Reader-side replay of spooled hook events (shared by swarm/statusline/status/doctor/dashboard).

    Uses the dedicated <session>.replay.lock so a reader can never race between a lock-holding
    hook's sidecar merge and its save_session(). Also recovers orphaned .drain.* files.
    Returns the number of sessions drained. Never raises.
    """
    drained = 0
    try:
        sdir = sdir or sessions_dir()
        if not os.path.isdir(sdir):
            return 0
        names = os.listdir(sdir)
    except Exception:
        return 0
    session_paths = []
    seen_sp = set()
    for name in names:
        sp = None
        if name.endswith(".json.spool.jsonl"):
            sp = os.path.join(sdir, name[:-len(".spool.jsonl")])
        elif ".json.spool.jsonl.drain." in name and ".rec." not in name:
            sp = os.path.join(sdir, name.split(".spool.jsonl.drain.", 1)[0])
        elif name.endswith(".json.replay.jsonl"):
            sp = os.path.join(sdir, name[:-len(".replay.jsonl")])
        if sp and sp not in seen_sp:
            seen_sp.add(sp)
            session_paths.append(sp)
    for sp in session_paths:
        spool_path = sp + ".spool.jsonl"
        key = os.path.basename(sp)[:-len(".json")]
        try:
            with FileLock(sp + ".lock", timeout_s=0.15) as lk:
                with FileLock(_replay_lock_path(sp), timeout_s=_reader_replay_wait_s()) as rlock:
                    if not rlock.acquired:
                        # Commit lock busy: leave spool/session/sidecar untouched for the holder or next reader.
                        continue
                    new_items = _claim_spool_and_orphans(spool_path)
                    side_items = _read_replay_sidecar(sp) if lk.acquired else []
                    if not new_items and not side_items:
                        if lk.acquired:
                            _clear_replay_sidecar(sp)
                        continue
                    first = (side_items[0] if side_items else new_items[0])["payload"]
                    sess = None
                    if os.path.exists(sp):
                        try:
                            with open(sp, "r", encoding="utf-8") as fh:
                                sess = json.load(fh)
                        except Exception:
                            sess = None
                    agent = (sess or {}).get("agent") or key.split("-", 1)[0] or "claude"
                    proj = (sess or {}).get("project") or project_dir(first)
                    if not isinstance(sess, dict):
                        sess = load_session(key, agent, proj, first)
                    else:
                        sess.setdefault("key", key)
                        sess.setdefault("turn", new_turn())
                    applied_n = 0
                    if side_items:
                        applied_n += _apply_spool_items(sess, side_items, agent, proj)
                    if new_items:
                        applied_n += _apply_spool_items(sess, new_items, agent, proj)
                    if applied_n > 0 or not os.path.exists(sp):
                        save_session(sess)
                    if lk.acquired:
                        _clear_replay_sidecar(sp)
                    elif new_items:
                        _append_replay_sidecar(sp, new_items)
                    if applied_n > 0:
                        drained += 1
        except Exception:
            continue
    return drained

def main():
    configure_utf8_stdio()
    try:
        raw = sys.stdin.read(MAX_STDIN_BYTES) if not sys.stdin.isatty() else ""
    except Exception:
        raw = ""
    try:
        payload = json.loads(raw) if raw and raw.strip() else {}
        out_obj = process(payload, sys.argv[1:])
        if isinstance(out_obj, dict):
            sys.stdout.write(json.dumps(out_obj, ensure_ascii=False) + "\n")
    except Exception as exc:
        debug(exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
