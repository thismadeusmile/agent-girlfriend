"""security.py - atomic I/O, file permissions, secret redaction, <private> stripping,
cross-platform locking, sanitization, and claude-mem battle-tested protections.

100% Python 3 stdlib (3.8+).
"""
import json
import os
import random
import re
import stat
import sys
import time
import uuid

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    import msvcrt
except ImportError:
    msvcrt = None


_SECRET_PATTERNS = None
_PRIVATE_TAG_RE = None
_BARE_CRED_CMD_RE = None
_ANSI_RE = None

PRIVATE_EXPORT_KEYS = frozenset((
    "path",
    "state_path",
    "cwd",
    "transcript_path",
    "last_verification_cmd",
    "verification_cmd",
    "config",
    "home_dir",
    "db_path",
    "project",
))


def _get_secret_patterns():
    global _SECRET_PATTERNS
    if _SECRET_PATTERNS is None:
        _k = r"[\w.-]*(?:password|passwd|pwd|passphrase|secret[_-]?key|secret|token|api[_-]?key|access[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key)"
        _SECRET_PATTERNS = [
            (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
            (re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])"), "[REDACTED_JWT]"),
            (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
            (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{12,}"), r"\1[REDACTED]"),
            (re.compile(r'(?i)(--(?:password|passwd|passphrase|token|api-key|secret-key|secret)[ =])(?:"[^"\n]*"|\x27[^\x27\n]*\x27|\S(?:[^\n]*?\S)?(?=\s+--?[A-Za-z]|\s*$))'), r"\1[REDACTED]"),
            (re.compile('(?ix)((?:\\\\?["\x27])?' + _k + '(?:\\\\?["\x27])?\\s*[:=]\\s*)(\\\\?\\")((?:(?!\\")\\\\.|(?!\\")[^\\"]){1,4096})((?<!\\\\)\\\\?(?:\\\\\\\\\\\\)*\\")'), r"\1\2[REDACTED]\4"),
            (re.compile('(?ix)((?:\\\\?["\x27])?' + _k + '(?:\\\\?["\x27])?\\s*[:=]\\s*)(\\\\?\\\x27)((?:(?!\\\x27)\\\\.|(?!\\\x27)[^\\\x27]){1,4096})((?<!\\\\)\\\\?(?:\\\\\\\\\\\\)*\\\x27)'), r"\1\2[REDACTED]\4"),
            (re.compile(r"(?im)((?:^|(?<=[\s;&|(]))(?:export\s+|set\s+)?" + _k + r"[\w.-]*\s*=\s*)(?![\x27\"]|\[REDACTED\])(\S+\s+[^\n]*?)(?=\s+[A-Za-z_][\w.-]*=|\s*$)"), r"\1[REDACTED]"),
            (re.compile(r"(?im)((?:^|(?<=\s))(?:export\s+)?(?:\"|\x27)?" + _k + r"(?:\"|\x27)?\s*:\s*)(?![\"\x27]|\[REDACTED\])(?!\s*$|//)([^\n]*?\S)[ \t]*(?=\n|$)"), r"\1[REDACTED]"),
            (re.compile(r"(?i)(" + _k + r")([\x27\"]?\s*[:=]\s*)(?![\x27\"]{2}(?=$|[\s,;}\]\)]))([\x27\"]?)((?!\[REDACTED\])(?![\x27\"]?\[REDACTED\])[^\s\x27\"}]{1,})"), r"\1\2\3[REDACTED]"),
            (re.compile(r"(?<![A-Za-z0-9_-])(sk-ant-[A-Za-z0-9_-]{10,}|sk_live_[A-Za-z0-9]{10,}|sk_test_[A-Za-z0-9]{10,}|sk-[A-Za-z0-9_-]{16,}|xai-[A-Za-z0-9_-]{10,}|gh[prsuoPRSUO]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,}|hf_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_-]{20,}|dckr_pat_[A-Za-z0-9_-]{20,}|npm_[A-Za-z0-9]{10,}|xox[bap]-[A-Za-z0-9-]{10,}|(?:AKIA|ASIA)[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,})(?![A-Za-z0-9_-])"), "[REDACTED]"),
            (re.compile(r"(?i)(\b[a-z][a-z0-9+.\-]*://)([^:@\s/]*):((?:(?!://)[^\r\n])+)@(?=[A-Za-z0-9\-\[\]_]+(?:\.[A-Za-z0-9\-]+)*(?::\d+)?(?=/|\?|$|[\s\"'<>),;]))"), r"\1\2:[REDACTED]@"),
        ]
    return _SECRET_PATTERNS

def _get_private_tag_re():
    global _PRIVATE_TAG_RE
    if _PRIVATE_TAG_RE is None:
        _PRIVATE_TAG_RE = re.compile(r"<private>[\s\S]*?</private>", re.I)
    return _PRIVATE_TAG_RE


def _get_bare_cred_cmd_re():
    global _BARE_CRED_CMD_RE
    if _BARE_CRED_CMD_RE is None:
        _BARE_CRED_CMD_RE = re.compile(
            r"(?i)(?:^|[;&|\s])("
            r"kubectl\b[^\n;|&]*\bget\s+secrets?\b"
            r"|printenv\b"
            r"|\benv\b(?:\s*$|\s*[|>;])"
            r"|gh\s+auth\s+token\b"
            r"|aws\s+sts\s+(?:assume-role|get-session-token|get-federation-token)\b"
            r"|aws\s+secretsmanager\s+get-secret-value\b"
            r"|aws\s+configure\s+export-credentials\b"
            r"|vault\s+kv\s+get\b"
            r"|op\s+read\b"
            r"|security\s+find-(?:generic|internet)-password\b"
            r"|cat\s+[^\n]*(?:\.env\b|id_rsa|id_ed25519|\.aws/credentials|\.netrc|\.npmrc)"
            r")"
        )
    return _BARE_CRED_CMD_RE


def is_sensitive_command(cmd):
    """Return True if a shell command dumps bare credentials (claude-mem #7698 protection)."""
    if not cmd or not isinstance(cmd, str):
        return False
    return bool(_get_bare_cred_cmd_re().search(cmd))


def strip_private_tags(text):
    """Strip <private>...</private> blocks completely (claude-mem #7650 protection)."""
    if not text or not isinstance(text, str):
        return text or ""
    out = _get_private_tag_re().sub("", text)
    idx = out.lower().find("<private>")
    if idx != -1:
        out = out[:idx]
    return out.strip()


def redact_secrets(text, max_chars=None):
    """Single sanitization choke-point: strip <private> blocks, redact secrets/JWT/PEM, cap length."""
    if not text or not isinstance(text, str):
        return text or ""
    out = strip_private_tags(text)
    if is_sensitive_command(out):
        return "[REDACTED_CREDENTIAL_COMMAND]"
    for pat, repl in _get_secret_patterns():
        out = pat.sub(repl, out)
    if max_chars is not None and len(out) > int(max_chars):
        out = out[: int(max_chars)]
    return out


def strip_ansi(text):
    """Remove ANSI/OSC/C1 escape sequences, control chars, and Unicode bidi overrides."""
    global _ANSI_RE
    if not text or not isinstance(text, str):
        return ""
    if _ANSI_RE is None:
        _ANSI_RE = re.compile(
            r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
            r"|\x1b[P_^][\s\S]*?(?:\x1b\\|\x07)"
            r"|\x1b[P_^][\s\S]*$"
            r"|[\x90\x9e\x9f][\s\S]*?(?:\x9c|\x1b\\|\x07)"
            r"|[\x90\x9e\x9f][\s\S]*$"
            r"|\x1b\[[0-?]*[ -/]*[@-~]"
            r"|\x1b\][^\x07\x1b]*$"
            r"|\x9d[^\x07\x9c\x1b]*$"
            r"|\x1bX[\s\S]*?(?:\x1b\\|\x9c|\x07)"
            r"|\x98[\s\S]*?(?:\x9c|\x1b\\|\x07)"
            r"|\x1bX[\s\S]*$"
            r"|\x98[\s\S]*$"
            r"|\x1b\[[0-?]*[ -/]*(?=\x1b|$)"
            r"|\x9b[0-?]*[ -/]*(?=\x1b|\x9b|$)"
            r"|\x1b[@-Z\\-_]"
            r"|\x9b[0-?]*[ -/]*[@-~]"
            r"|\x9d[^\x07\x9c\x1b]*(?:\x07|\x9c|\x1b\\)"
            r"|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x80-\x9f]"
            r"|[\u202a-\u202e\u2066-\u2069]"
        )
    return _ANSI_RE.sub("", text)


_PATH_SEG = r"""(?:[^\s"'<>|;,)]| (?=[^\s"'<>|;,)]*[\\/])| (?=[^\s"'<>|;,)]*\.[A-Za-z0-9]{1,8}(?=$|[\s"'<>|;,)\\/])))+"""
_EMBEDDED_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])/(?:mnt/[A-Za-z]/Users|export/home|Users|home|root|tmp|var|private|workspace|opt|media|srv|data|mnt)/" + _PATH_SEG +
    r"|(?<![A-Za-z0-9_])~/" + _PATH_SEG +
    r"|(?<![A-Za-z0-9_])[A-Za-z]:[\\/]" + _PATH_SEG +
    r'''|(?<![A-Za-z0-9_\\])\\\\[^\\\s"'<>|;,]+\\[^\\\s"'<>|;,]+(?:\\(?:[^\s\\"'<>|;,)]| (?=[^\s"'<>|;,)]*\\)| (?=[^\s"'<>|;,)]*\.[A-Za-z0-9]{1,8}(?=$|[\s"'<>|;,)\\])))+)*'''
)

def redact_embedded_paths(text):
    """Replace embedded absolute filesystem paths inside free text with [PATH]."""
    if not text or not isinstance(text, str):
        return text or ""
    return _EMBEDDED_PATH_RE.sub("[PATH]", text)


def _looks_like_abs_path(val):
    if not isinstance(val, str):
        return False
    s = val.strip()
    if len(s) < 3:
        return False
    if s.startswith(("/Users/", "/home/", "/root/", "/var/", "/tmp/", "/private/", "/workspace/", "/opt/", "~/",
                     "/media/", "/srv/", "/data/", "/mnt/", "/export/home/")):
        return True
    if s.startswith("\\\\"):
        return True
    if len(s) >= 3 and s[1:3] in (":\\", ":/") and s[0].isalpha():
        return True
    return False


def sanitize_export_recursive(obj):
    """Recursively strip private filesystem paths, raw commands, <private> blocks, and secrets."""
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in PRIVATE_EXPORT_KEYS:
                if kl == "state_path":
                    cleaned[k] = None
                continue
            if isinstance(v, str) and _looks_like_abs_path(v):
                continue
            cleaned[k] = sanitize_export_recursive(v)
        return cleaned
    if isinstance(obj, list):
        return [sanitize_export_recursive(item) for item in obj]
    if isinstance(obj, str):
        return redact_embedded_paths(redact_secrets(strip_ansi(obj)))
    return obj


def format_tokens(n):
    """Format token counts cleanly at any scale: 850, 12.4K, 1.4M, 250.8M, 1.2B."""
    if n is None:
        return "0"
    try:
        val = float(n)
    except (TypeError, ValueError):
        return "0"
    sign = "-" if val < 0 else ""
    av = abs(val)
    if av >= 1_000_000_000:
        return "{0}{1:.1f}B".format(sign, av / 1_000_000_000.0)
    if av >= 1_000_000:
        return "{0}{1:.1f}M".format(sign, av / 1_000_000.0)
    if av >= 10_000:
        return "{0}{1:.1f}K".format(sign, av / 1_000.0)
    return "{0}{1:,}".format(sign, int(round(av)))


def escape_json_for_html(payload):
    """Serialize payload safely for embedding inside an HTML <script> block."""
    raw = json.dumps(payload, ensure_ascii=False)
    return (
        raw.replace("</", r"\u003c/")
        .replace("<!--", r"\u003c!--")
        .replace("\u2028", r"\u2028")
        .replace("\u2029", r"\u2029")
    )


def ensure_dir(path, mode=0o700):
    if not path:
        return
    os.makedirs(path, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _chmod_quiet(path, mode):
    if os.name == "posix" and mode is not None:
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def atomic_write_text(path, text, mode=0o600, preserve_mode=False, require_non_empty=False):
    """Atomically write UTF-8 text, preserving symlinks and optionally verifying non-empty (claude-mem #2612)."""
    if require_non_empty and (not isinstance(text, str) or not text.strip()):
        raise ValueError("Refusing to write empty file to " + str(path))
    target = os.path.realpath(path) if os.path.islink(path) else os.path.abspath(path)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    existing_mode = None
    if preserve_mode and os.path.exists(target):
        try:
            existing_mode = stat.S_IMODE(os.stat(target).st_mode)
        except OSError:
            existing_mode = None
    final_mode = existing_mode if existing_mode is not None else mode
    tmp = "{0}.{1}.{2}.tmp".format(target, os.getpid(), uuid.uuid4().hex[:8])
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(tmp, flags, final_mode if final_mode is not None else 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        if require_non_empty and os.path.getsize(tmp) == 0:
            raise IOError("Atomic write produced 0-byte temp file for " + target)
        _chmod_quiet(tmp, final_mode)
        os.replace(tmp, target)
        _chmod_quiet(target, final_mode)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise
    return target


def atomic_write_json(path, data, mode=0o600, preserve_mode=False, indent=2):
    text = json.dumps(data, indent=indent, ensure_ascii=False) + "\n"
    return atomic_write_text(path, text, mode=mode, preserve_mode=preserve_mode, require_non_empty=True)


class FileLock(object):
    """Cross-platform advisory file lock with non-blocking jittered backoff (fail-open safe)."""

    def __init__(self, lock_path, timeout_s=0.35):
        self.lock_path = lock_path
        self.timeout_s = float(timeout_s)
        self.fh = None
        self.acquired = False

    def __enter__(self):
        parent = os.path.dirname(os.path.abspath(self.lock_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        try:
            self.fh = open(self.lock_path, "a+")
            _chmod_quiet(self.lock_path, 0o600)
        except OSError:
            self.fh = None
            return self
        deadline = time.monotonic() + self.timeout_s
        step = 0.004
        if fcntl is not None:
            while True:
                try:
                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.acquired = True
                    break
                except (BlockingIOError, OSError):
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(step + random.uniform(0.0, step))
                    step = min(0.025, step * 1.4)
        elif msvcrt is not None:
            while True:
                try:
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                    self.acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(step + random.uniform(0.0, step))
                    step = min(0.025, step * 1.4)
        else:
            self.acquired = True
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.fh is not None:
            try:
                if self.acquired:
                    if fcntl is not None:
                        fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
                    elif msvcrt is not None:
                        self.fh.seek(0)
                        msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            try:
                self.fh.close()
            except OSError:
                pass
            self.fh = None
        return False


def configure_utf8_stdio():
    """Ensure UTF-8 output never crashes on Windows cp1252 or ASCII locales."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
