"""experiment.py - Scientific Switchback A/B Experiment, HMAC + SHA-256 Anti-Cheat Ledger
(with multi-segment checkpoint rotation), Session-Clustered Stratified Bootstrap +
Holm-Bonferroni Correction, Honest Multi-Model Showdown, and Parallel Git Worktree Arena.

100% Python 3 stdlib (3.8+).
"""
import concurrent.futures
import datetime
import glob
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import tempfile
import time

from .security import FileLock, atomic_write_json, atomic_write_text, ensure_dir


MODEL_PRICING_PER_1M = {
    "claude": (9.0, 0.30),
    "grok": (5.0, 0.25),
    "grok-build": (5.0, 0.25),
    "codex": (6.0, 0.30),
    "gemini": (3.5, 0.15),
    "muse": (4.0, 0.20),
    "cursor": (6.0, 0.30),
    "default": (5.0, 0.25),
}

MIN_N_PER_ARM = 20
LEDGER_ROTATE_BYTES = 10 * 1024 * 1024  # 10 MB per active ledger segment
MAX_LEDGER_ARCHIVES = 20

HOME_MILESTONES = [
    (0.0, "Studio Corner"),
    (1.0, "Cozy Apartment"),
    (5.0, "Sunny House"),
    (15.0, "House + Garden"),
    (40.0, "Family Estate"),
    (100.0, "Generational Legacy"),
]


def home_root():
    env = os.environ.get("AGENT_GIRLFRIEND_HOME")
    return os.path.abspath(os.path.expanduser(env)) if env else os.path.join(
        os.path.expanduser("~"), ".agent-girlfriend"
    )


def experiment_path():
    return os.path.join(home_root(), "experiment.json")


def ledger_path():
    return os.path.join(home_root(), "ledger.jsonl")


def ledger_key_path():
    return os.path.join(home_root(), ".ledger.key")


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def estimate_usd(agent, uncached_tokens, cache_read_tokens=0):
    """Estimate turn cost in USD from uncached + cache_read tokens."""
    key = str(agent or "default").strip().lower()
    if key not in MODEL_PRICING_PER_1M:
        key = "default"
    uncached_rate, cache_rate = MODEL_PRICING_PER_1M[key]
    u = max(0, int(uncached_tokens or 0))
    c = max(0, int(cache_read_tokens or 0))
    return round((u / 1_000_000.0) * uncached_rate + (c / 1_000_000.0) * cache_rate, 6)


def home_milestone_for(savings_usd):
    val = float(savings_usd or 0.0)
    cur = HOME_MILESTONES[0][1]
    nxt = None
    for thresh, name in HOME_MILESTONES:
        if val >= thresh:
            cur = name
        elif nxt is None:
            nxt = (thresh, name)
    return cur, nxt


def snapshot_git_state(project_dir):
    """Capture turn-start git HEAD + working-tree status/diff digest for accurate turn-level diffing."""
    if not project_dir or not os.path.isdir(project_dir):
        return None
    try:
        r_head = subprocess.run(
            ["git", "-C", project_dir, "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=1.0,
        )
        head = r_head.stdout.strip() if r_head.returncode == 0 else ""
        r_st = subprocess.run(
            ["git", "-C", project_dir, "status", "--porcelain"],
            capture_output=True, text=True, timeout=1.0,
        )
        porcelain = r_st.stdout if r_st.returncode == 0 else ""
        return {"head": head, "porcelain": porcelain[:4000]}
    except Exception:
        return None


def classify_complexity(project_dir=None, edits=0, files_changed=None, start_snapshot=None):
    """Normalize turn complexity into qa / micro / medium / heavy using actual git diff + untracked files."""
    files_n = len(set(files_changed or []))
    loc_n = 0
    hasher = hashlib.sha256()
    used_git = False
    if project_dir and os.path.isdir(project_dir):
        try:
            base_ref = (start_snapshot or {}).get("head") or "HEAD"
            # Try diff against turn-start HEAD (captures both committed and uncommitted edits since turn start)
            r_stat = subprocess.run(
                ["git", "-C", project_dir, "diff", "--shortstat", base_ref],
                capture_output=True, text=True, timeout=1.5,
            )
            if r_stat.returncode != 0:
                r_stat = subprocess.run(
                    ["git", "-C", project_dir, "diff", "--shortstat"],
                    capture_output=True, text=True, timeout=1.5,
                )
            if r_stat.returncode == 0 and r_stat.stdout.strip():
                stat_line = r_stat.stdout.strip()
                m_f = re.search(r"(\d+)\s+files?\s+changed", stat_line)
                m_i = re.search(r"(\d+)\s+insertions?", stat_line)
                m_d = re.search(r"(\d+)\s+deletions?", stat_line)
                if m_f:
                    files_n = max(files_n, int(m_f.group(1)))
                loc_n = (int(m_i.group(1)) if m_i else 0) + (int(m_d.group(1)) if m_d else 0)
                used_git = True
            r_diff = subprocess.run(
                ["git", "-C", project_dir, "diff", base_ref],
                capture_output=True, text=True, timeout=1.5,
            )
            if r_diff.returncode == 0 and r_diff.stdout:
                hasher.update(r_diff.stdout[:65536].encode("utf-8", errors="replace"))
                used_git = True
            # Include untracked files in diff hash and file/LOC count
            r_un = subprocess.run(
                ["git", "-C", project_dir, "ls-files", "--others", "--exclude-standard"],
                capture_output=True, text=True, timeout=1.0,
            )
            if r_un.returncode == 0 and r_un.stdout.strip():
                untracked = [ln.strip() for ln in r_un.stdout.splitlines() if ln.strip()][:50]
                files_n = max(files_n, len(untracked))
                for rel in untracked:
                    hasher.update(("U:" + rel + "\n").encode("utf-8", errors="replace"))
                    fp = os.path.join(project_dir, rel)
                    try:
                        if os.path.isfile(fp) and os.path.getsize(fp) <= 65536:
                            with open(fp, "rb") as fh:
                                data = fh.read(32768)
                            hasher.update(data)
                            loc_n += data.count(b"\n") + (1 if data else 0)
                    except OSError:
                        pass
                used_git = True
        except Exception:
            pass
    if not used_git:
        hasher.update("no-git|edits={0}|files={1}".format(int(edits or 0), files_n).encode("utf-8"))
    diff_hash = hasher.hexdigest()[:16]

    if int(edits or 0) == 0 and files_n == 0 and loc_n == 0:
        bucket = "qa"
    elif files_n <= 2 and loc_n < 40 and int(edits or 0) <= 3:
        bucket = "micro"
    elif files_n <= 5 and loc_n <= 200:
        bucket = "medium"
    else:
        bucket = "heavy"
    return {
        "bucket": bucket,
        "files_changed": int(files_n),
        "loc_changed": int(loc_n),
        "git_diff_hash": diff_hash,
    }


def load_experiment():
    p = experiment_path()
    if not os.path.exists(p):
        return {
            "active": False, "experiment_id": None, "started_at": None,
            "stopped_at": None, "seed": 42, "assignments": {},
        }
    try:
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            data.setdefault("assignments", {})
            data.setdefault("experiment_id", None)
            return data
    except Exception:
        pass
    return {
        "active": False, "experiment_id": None, "started_at": None,
        "stopped_at": None, "seed": 42, "assignments": {},
    }


def save_experiment(cfg):
    ensure_dir(home_root(), 0o700)
    atomic_write_json(experiment_path(), cfg, mode=0o600)


def start_experiment(seed=None):
    ensure_dir(home_root(), 0o700)
    lock_p = experiment_path() + ".lock"
    with FileLock(lock_p, timeout_s=1.0):
        cfg = load_experiment()
        cfg["active"] = True
        cfg["experiment_id"] = "exp-{0}-{1}".format(
            datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S"),
            secrets.token_hex(3),
        )
        cfg["started_at"] = _now_iso()
        cfg["stopped_at"] = None
        cfg["assignments"] = {}
        if seed is not None:
            cfg["seed"] = int(seed)
        save_experiment(cfg)
        return cfg


def stop_experiment():
    ensure_dir(home_root(), 0o700)
    lock_p = experiment_path() + ".lock"
    with FileLock(lock_p, timeout_s=1.0):
        cfg = load_experiment()
        cfg["active"] = False
        cfg["stopped_at"] = _now_iso()
        save_experiment(cfg)
        return cfg


def assign_arm(session_key):
    """Race-safe stratified switchback assignment: returns 'none' when experiment is inactive."""
    ensure_dir(home_root(), 0o700)
    lock_p = experiment_path() + ".lock"
    key = str(session_key or "default")
    for attempt in range(3):
        with FileLock(lock_p, timeout_s=1.0) as lk:
            if not lk.acquired:
                time.sleep(0.02 * (attempt + 1) + random.uniform(0.0, 0.02))
                continue
            cfg = load_experiment()
            if not cfg.get("active"):
                return "none"
            assignments = cfg.setdefault("assignments", {})
            if key in assignments:
                return assignments[key]
            c_count = sum(1 for v in assignments.values() if v == "control")
            t_count = sum(1 for v in assignments.values() if v == "treatment")
            if c_count < t_count:
                arm = "control"
            elif t_count < c_count:
                arm = "treatment"
            else:
                digest = hashlib.sha256("{0}:{1}".format(cfg.get("seed", 42), key).encode("utf-8")).digest()
                arm = "control" if (digest[0] % 2 == 0) else "treatment"
            assignments[key] = arm
            if len(assignments) > 5000:
                keep_keys = list(assignments.keys())[-5000:]
                cfg["assignments"] = {k: assignments[k] for k in keep_keys}
            save_experiment(cfg)
            return arm
    # Contended fallback: deterministic read-only hash assignment WITHOUT writing while unacquired
    cfg = load_experiment()
    if not cfg.get("active"):
        return "none"
    existing = (cfg.get("assignments") or {}).get(key)
    if existing in ("control", "treatment"):
        return existing
    digest = hashlib.sha256("{0}:{1}".format(cfg.get("seed", 42), key).encode("utf-8")).digest()
    return "control" if (digest[0] % 2 == 0) else "treatment"


# ---- HMAC-SHA256 + SHA-256 Hash-Chained Anti-Cheat Ledger with Multi-Segment Rotation ----

GENESIS_HASH = "0" * 64


def _get_or_create_ledger_key():
    """Return 32-byte HMAC key stored 0600 at ~/.agent-girlfriend/.ledger.key."""
    ensure_dir(home_root(), 0o700)
    kp = ledger_key_path()
    if os.path.exists(kp):
        try:
            with open(kp, "r", encoding="utf-8") as fh:
                raw = fh.read().strip()
            if len(raw) >= 32:
                return bytes.fromhex(raw) if len(raw) == 64 else raw.encode("utf-8")
        except Exception:
            pass
    key_bytes = secrets.token_bytes(32)
    atomic_write_text(kp, key_bytes.hex() + "\n", mode=0o600)
    return key_bytes


CANONICAL_LEDGER_KEYS = frozenset([
    "ts", "agent", "arm", "source", "bucket", "result", "verified",
    "edits", "files_changed", "loc_changed", "git_diff_hash",
    "verify_exit", "uncached_tokens", "cache_read_tokens", "usd",
    "thrash", "rework", "experiment_id", "session_key",
    "checkpoint_root", "note", "prev_hash",
])
_ALLOWED_LEDGER_KEYS = CANONICAL_LEDGER_KEYS | frozenset(["entry_hash", "hmac"])


def _canonical_entry_payload(entry):
    keys = [
        "ts", "agent", "arm", "source", "bucket", "result", "verified",
        "edits", "files_changed", "loc_changed", "git_diff_hash",
        "verify_exit", "uncached_tokens", "cache_read_tokens", "usd",
        "thrash", "rework", "experiment_id", "session_key",
        "checkpoint_root", "note", "prev_hash",
    ]
    clean = {}
    for k in keys:
        if k in entry:
            clean[k] = entry.get(k)
        elif k not in ("checkpoint_root", "experiment_id", "session_key", "note"):
            clean[k] = None
    return json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _compute_entry_hmac(payload_str, entry_hash, key_bytes):
    msg = (payload_str + "|" + entry_hash).encode("utf-8")
    return hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()


def _read_last_hash(lp):
    """Read only the last complete line of ledger.jsonl, scanning backwards in chunks (handles >4KB lines)."""
    if not os.path.exists(lp):
        return GENESIS_HASH
    try:
        size = os.path.getsize(lp)
        if size == 0:
            return GENESIS_HASH
        with open(lp, "rb") as fh:
            chunk_size = 4096
            while True:
                seek_pos = max(0, size - chunk_size)
                fh.seek(seek_pos)
                data = fh.read(size - seek_pos)
                stripped = data.rstrip(b"\r\n")
                if not stripped:
                    return GENESIS_HASH
                nl = stripped.rfind(b"\n")
                if nl != -1:
                    last_line = stripped[nl + 1:]
                    break
                if seek_pos == 0:
                    last_line = stripped
                    break
                chunk_size = min(size, chunk_size * 2)
            obj = json.loads(last_line.decode("utf-8", errors="replace"))
            return str(obj.get("entry_hash") or GENESIS_HASH)
    except Exception:
        pass
    return GENESIS_HASH


def _archived_ledger_segments():
    """Return archived ledger segments sorted chronologically."""
    root = home_root()
    if not os.path.isdir(root):
        return []
    pats = [
        os.path.join(root, "ledger.jsonl.*.bak"),
        os.path.join(root, "ledger.*.bak"),
    ]
    found = set()
    for p in pats:
        for fp in glob.glob(p):
            if os.path.isfile(fp):
                found.add(fp)
    return sorted(found)


def _maybe_rotate_ledger(lp, tip_hash, key_bytes):
    """If ledger exceeds LEDGER_ROTATE_BYTES, archive with nanosecond name & atomic signed checkpoint."""
    try:
        if not os.path.exists(lp) or os.path.getsize(lp) < LEDGER_ROTATE_BYTES:
            return tip_hash
    except OSError:
        return tip_hash
    root = os.path.dirname(os.path.abspath(lp))
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    ns = time.time_ns()
    archived = os.path.join(root, "ledger.{0}-{1}.bak".format(stamp, ns))
    try:
        os.replace(lp, archived)
        # Prune archives beyond MAX_LEDGER_ARCHIVES
        segs = _archived_ledger_segments()
        if len(segs) > MAX_LEDGER_ARCHIVES:
            for old in segs[: len(segs) - MAX_LEDGER_ARCHIVES]:
                try:
                    os.remove(old)
                except OSError:
                    pass
        ckpt = {
            "ts": _now_iso(),
            "agent": "system",
            "arm": "checkpoint",
            "source": "checkpoint",
            "bucket": "checkpoint",
            "result": "checkpoint",
            "verified": True,
            "checkpoint_root": tip_hash,
            "prev_hash": tip_hash,
        }
        payload_str = _canonical_entry_payload(ckpt)
        ckpt["entry_hash"] = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
        ckpt["hmac"] = _compute_entry_hmac(payload_str, ckpt["entry_hash"], key_bytes)
        line = json.dumps(ckpt, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
        atomic_write_text(lp, line, mode=0o600)
        return ckpt["entry_hash"]
    except OSError:
        return tip_hash


def append_ledger_entry(entry):
    """Append a hook-verified entry to the HMAC + SHA-256 hash-chained ledger with retry backoff."""
    if entry.get("source") != "hook":
        return None
    root = home_root()
    ensure_dir(root, 0o700)
    lp = ledger_path()
    lock_p = lp + ".lock"
    cfg = load_experiment()
    exp_id = entry.get("experiment_id")
    if exp_id is None and cfg.get("active"):
        exp_id = cfg.get("experiment_id")

    for attempt in range(5):
        with FileLock(lock_p, timeout_s=0.6) as lk:
            if not lk.acquired:
                time.sleep(0.015 * (attempt + 1) + random.uniform(0.0, 0.015))
                continue
            key_bytes = _get_or_create_ledger_key()
            prev_hash = _read_last_hash(lp)
            prev_hash = _maybe_rotate_ledger(lp, prev_hash, key_bytes)
            rec = dict(entry)
            rec.setdefault("ts", _now_iso())
            if exp_id:
                rec["experiment_id"] = exp_id
            if "session_key" in entry and entry["session_key"]:
                rec["session_key"] = str(entry["session_key"])
            rec["prev_hash"] = prev_hash
            payload_str = _canonical_entry_payload(rec)
            rec["entry_hash"] = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
            rec["hmac"] = _compute_entry_hmac(payload_str, rec["entry_hash"], key_bytes)
            line = json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
            existed = os.path.exists(lp)
            with open(lp, "a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            if not existed and os.name == "posix":
                try:
                    os.chmod(lp, 0o600)
                except OSError:
                    pass
            return rec
    return None


def _read_segment_file(path):
    entries = []
    if not os.path.exists(path):
        return entries
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    entries.append(obj)
                else:
                    entries.append({"_corrupt": True, "_raw": line[:80]})
            except Exception:
                entries.append({"_corrupt": True, "_raw": line[:80]})
    return entries


def read_ledger():
    """Read ALL archived ledger segments in chronological order followed by active ledger.jsonl."""
    entries = []
    for seg in _archived_ledger_segments():
        entries.extend(_read_segment_file(seg))
    entries.extend(_read_segment_file(ledger_path()))
    return entries


def verify_ledger():
    """Verify SHA-256 hash chain + HMAC-SHA256 across ALL archived and active ledger segments."""
    entries = read_ledger()
    kp = ledger_key_path()
    key_bytes = None
    key_present = os.path.lexists(kp)  # fail-closed: empty/unreadable/dir key paths still count as present
    key_error = None
    if key_present:
        try:
            if os.path.islink(kp) or not os.path.isfile(kp):
                key_error = ".ledger.key is not a regular file"
            else:
                with open(kp, "r", encoding="utf-8") as fh:
                    raw = fh.read().strip()
                if len(raw) == 64 and all(c in "0123456789abcdefABCDEF" for c in raw):
                    key_bytes = bytes.fromhex(raw)
                else:
                    key_error = ".ledger.key is empty, truncated, or not hex"
        except Exception as exc:
            key_error = "Unreadable .ledger.key ({0})".format(type(exc).__name__)
    if key_present and key_bytes is None:
        return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                "hmac_verified": False, "error": key_error or "Invalid .ledger.key"}
    if not entries:
        return {"valid": True, "count": 0, "chain_id": "00000000", "hmac_verified": True, "error": None}

    expected_prev = GENESIS_HASH
    tip = GENESIS_HASH
    hmac_ok = True
    for idx, rec in enumerate(entries):
        if rec.get("_corrupt"):
            return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                    "hmac_verified": False, "error": "Corrupt JSON at entry {0}".format(idx + 1)}
        extra_keys = set(rec.keys()) - _ALLOWED_LEDGER_KEYS
        if extra_keys:
            return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                    "hmac_verified": False, "error": "Unexpected non-canonical keys at entry {0}: {1}".format(idx + 1, sorted(extra_keys))}
        if idx == 0 and rec.get("source") == "checkpoint" and rec.get("checkpoint_root"):
            expected_prev = rec.get("checkpoint_root")
        elif rec.get("source") == "checkpoint":
            # Subsequent checkpoint MUST link directly to the previous segment's tip!
            if rec.get("checkpoint_root") != expected_prev:
                return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                        "hmac_verified": False, "error": "Checkpoint root mismatch at entry {0}".format(idx + 1)}
        if rec.get("prev_hash") != expected_prev:
            return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                    "hmac_verified": False, "error": "Broken prev_hash at entry {0}".format(idx + 1)}
        payload_str = _canonical_entry_payload(rec)
        recomputed = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()
        if rec.get("entry_hash") != recomputed:
            return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                    "hmac_verified": False, "error": "Hash mismatch at entry {0}".format(idx + 1)}
        if "hmac" in rec:
            if key_bytes is None:
                return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                        "hmac_verified": False, "error": "Missing .ledger.key for HMAC entry {0}".format(idx + 1)}
            expected_hmac = _compute_entry_hmac(payload_str, recomputed, key_bytes)
            if not hmac.compare_digest(str(rec.get("hmac") or ""), expected_hmac):
                return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                        "hmac_verified": False, "error": "HMAC mismatch at entry {0}".format(idx + 1)}
        elif key_bytes is not None:
            return {"valid": False, "count": len(entries), "chain_id": "TAMPERED",
                    "hmac_verified": False, "error": "Missing HMAC at entry {0}".format(idx + 1)}
        expected_prev = recomputed
        tip = recomputed
    return {"valid": True, "count": len(entries), "chain_id": tip[:8], "hmac_verified": hmac_ok, "error": None}


# ---- Session-Clustered Stratified Bootstrap & Holm-Bonferroni Correction -----------------

def bootstrap_compare(control_vals, treatment_vals, resamples=1000, seed=42):
    """Basic scalar bootstrap (retained for backward compatibility)."""
    c = [float(x) for x in control_vals if x is not None]
    t = [float(x) for x in treatment_vals if x is not None]
    if not c or not t:
        return {"ready": False, "n_control": len(c), "n_treatment": len(t),
                "diff": None, "ci_low": None, "ci_high": None, "p_value": None, "p_adjusted": None, "significant": False}
    mean_c = sum(c) / len(c)
    mean_t = sum(t) / len(t)
    obs_diff = mean_t - mean_c
    rng = random.Random(seed)
    nc, nt = len(c), len(t)
    diffs = []
    pooled = c + t
    ge_count = 0
    for _ in range(resamples):
        bc = [c[rng.randrange(nc)] for _ in range(nc)]
        bt = [t[rng.randrange(nt)] for _ in range(nt)]
        diffs.append((sum(bt) / nt) - (sum(bc) / nc))
        rng.shuffle(pooled)
        p_diff = (sum(pooled[nc:]) / nt) - (sum(pooled[:nc]) / nc)
        if abs(p_diff) >= abs(obs_diff) - 1e-12:
            ge_count += 1
    diffs.sort()
    lo_idx = max(0, int(0.025 * resamples))
    hi_idx = min(resamples - 1, int(0.975 * resamples))
    p_val = (ge_count + 1.0) / (resamples + 1.0)
    ready = nc >= MIN_N_PER_ARM and nt >= MIN_N_PER_ARM
    return {
        "ready": ready,
        "n_control": nc,
        "n_treatment": nt,
        "control_mean": round(mean_c, 4),
        "treatment_mean": round(mean_t, 4),
        "diff": round(obs_diff, 4),
        "ci_low": round(diffs[lo_idx], 4),
        "ci_high": round(diffs[hi_idx], 4),
        "p_value": round(p_val, 4),
        "p_adjusted": round(p_val, 4),
        "significant": bool(ready and p_val < 0.05),
    }


MIN_CLUSTERS_PER_ARM = 6


def _post_stratified_compare(c_clusters, t_clusters):
    """Post-stratified difference across overlapping complexity buckets using shared pooled weights.

    Prevents Simpson's paradox: when Treatment and Control have identical within-bucket means
    but different complexity mixes, diff is strictly 0.0.
    """
    c_by_b = {}
    t_by_b = {}
    for cl in c_clusters:
        for b, vs in cl["by_bucket"].items():
            c_by_b.setdefault(b, []).extend(vs)
    for cl in t_clusters:
        for b, vs in cl["by_bucket"].items():
            t_by_b.setdefault(b, []).extend(vs)
    overlap = [b for b in c_by_b if b in t_by_b and c_by_b[b] and t_by_b[b]]
    if overlap:
        n_ov = float(sum(len(c_by_b[b]) + len(t_by_b[b]) for b in overlap))
        mean_c = 0.0
        mean_t = 0.0
        diff = 0.0
        for b in overlap:
            w_b = (len(c_by_b[b]) + len(t_by_b[b])) / n_ov
            mc_b = sum(c_by_b[b]) / len(c_by_b[b])
            mt_b = sum(t_by_b[b]) / len(t_by_b[b])
            mean_c += w_b * mc_b
            mean_t += w_b * mt_b
            diff += w_b * (mt_b - mc_b)
        return mean_c, mean_t, diff
    c_all = [v for vs in c_by_b.values() for v in vs]
    t_all = [v for vs in t_by_b.values() for v in vs]
    mc = (sum(c_all) / len(c_all)) if c_all else 0.0
    mt = (sum(t_all) / len(t_all)) if t_all else 0.0
    return mc, mt, None  # zero overlapping buckets: unstratified diff is NOT valid


def bootstrap_compare_clustered(ctrl_rows, trt_rows, value_fn, resamples=1000, seed=42):
    """Session-clustered, post-stratified bootstrap CI & cluster permutation p-value."""
    def _build_clusters(rows):
        grouped = {}
        n_vals = 0
        for idx, r in enumerate(rows):
            v = value_fn(r)
            if v is None:
                continue
            n_vals += 1
            sk = str(r.get("session_key") or "__legacy__")
            b = str(r.get("bucket") or "micro")
            grouped.setdefault(sk, {}).setdefault(b, []).append(float(v))
        clusters = [{"session": sk, "by_bucket": by_b} for sk, by_b in grouped.items()]
        return clusters, n_vals

    c_cl, nc = _build_clusters(ctrl_rows)
    t_cl, nt = _build_clusters(trt_rows)
    if not c_cl or not t_cl:
        return {
            "ready": False, "n_control": nc, "n_treatment": nt,
            "clusters_control": len(c_cl), "clusters_treatment": len(t_cl),
            "diff": None, "ci_low": None, "ci_high": None,
            "p_value": None, "p_adjusted": None, "significant": False,
        }
    mean_c, mean_t, obs_diff = _post_stratified_compare(c_cl, t_cl)
    if obs_diff is None:
        return {
            "ready": False, "n_control": nc, "n_treatment": nt,
            "clusters_control": len(c_cl), "clusters_treatment": len(t_cl),
            "reason": "no_overlapping_buckets",
            "diff": None, "ci_low": None, "ci_high": None,
            "p_value": None, "p_adjusted": None, "significant": False,
        }
    rng = random.Random(seed)
    diffs = []
    pooled = list(c_cl) + list(t_cl)
    n_c_cl = len(c_cl)
    n_t_cl = len(t_cl)
    ge_count = 0
    for _ in range(resamples):
        bc = [c_cl[rng.randrange(n_c_cl)] for _ in range(n_c_cl)]
        bt = [t_cl[rng.randrange(n_t_cl)] for _ in range(n_t_cl)]
        _, _, b_diff = _post_stratified_compare(bc, bt)
        diffs.append(b_diff if b_diff is not None else obs_diff)
        rng.shuffle(pooled)
        _, _, p_diff = _post_stratified_compare(pooled[:n_c_cl], pooled[n_c_cl:])
        if p_diff is None or abs(p_diff) >= abs(obs_diff) - 1e-12:
            ge_count += 1
    diffs.sort()
    lo_idx = max(0, int(0.025 * resamples))
    hi_idx = min(resamples - 1, int(0.975 * resamples))
    p_val = (ge_count + 1.0) / (resamples + 1.0)
    ready = (
        nc >= MIN_N_PER_ARM
        and nt >= MIN_N_PER_ARM
        and len(c_cl) >= MIN_CLUSTERS_PER_ARM
        and len(t_cl) >= MIN_CLUSTERS_PER_ARM
    )
    return {
        "ready": ready,
        "n_control": nc,
        "n_treatment": nt,
        "clusters_control": len(c_cl),
        "clusters_treatment": len(t_cl),
        "control_mean": round(mean_c, 4),
        "treatment_mean": round(mean_t, 4),
        "diff": round(obs_diff, 4),
        "ci_low": round(diffs[lo_idx], 4),
        "ci_high": round(diffs[hi_idx], 4),
        "p_value": round(p_val, 4),
        "p_adjusted": round(p_val, 4),
        "significant": bool(ready and p_val < 0.05),
    }


def _apply_holm_bonferroni(stats_list):
    """Apply Holm-Bonferroni multiple-testing correction across primary hypothesis tests."""
    indexed = [(i, s) for i, s in enumerate(stats_list) if s.get("p_value") is not None]
    m = len(indexed)
    if m == 0:
        return
    indexed.sort(key=lambda pair: pair[1]["p_value"])
    running_max = 0.0
    for rank, (_, st) in enumerate(indexed):
        mult = m - rank
        adj = min(1.0, max(running_max, float(st["p_value"]) * mult))
        running_max = adj
        st["p_adjusted"] = round(adj, 4)
        st["significant"] = bool(st.get("ready") and adj < 0.05)


def _arm_summary(rows):
    n = len(rows)
    if n == 0:
        return {
            "turns": 0, "fpvr": None, "unverified_rate": None, "thrash_rate": None,
            "rework_rate": None, "avg_uncached_tokens": None, "total_usd": 0.0,
            "usd_per_verified_loc": None, "family_stability_index": 0.0, "by_bucket": {},
        }
    verified_wins = sum(1 for r in rows if r.get("result") == "win" and r.get("verified"))
    unverified = sum(1 for r in rows if r.get("result") == "unverified")
    thrash = sum(1 for r in rows if r.get("thrash"))
    rework = sum(1 for r in rows if r.get("rework"))
    fpvr = (verified_wins / n) * 100.0
    unv_rate = (unverified / n) * 100.0
    thr_rate = (thrash / n) * 100.0
    rew_rate = (rework / n) * 100.0
    toks = [r["uncached_tokens"] for r in rows if isinstance(r.get("uncached_tokens"), (int, float)) and r["uncached_tokens"] > 0]
    avg_tok = round(sum(toks) / len(toks), 1) if toks else None
    total_usd = sum(float(r.get("usd") or 0.0) for r in rows)
    verified_loc = sum(max(1, int(r.get("loc_changed") or 0)) for r in rows if r.get("result") == "win" and r.get("verified"))
    usd_per_loc = round(total_usd / verified_loc, 6) if verified_loc > 0 else None
    fsi = max(0.0, min(100.0, 0.45 * fpvr + 0.25 * (100.0 - unv_rate) + 0.15 * (100.0 - thr_rate) + 0.15 * (100.0 - rew_rate)))
    by_bucket = {}
    for b in ("qa", "micro", "medium", "heavy"):
        brows = [r for r in rows if r.get("bucket") == b]
        if brows:
            bw = sum(1 for r in brows if r.get("result") == "win" and r.get("verified"))
            bt = [r["uncached_tokens"] for r in brows if isinstance(r.get("uncached_tokens"), (int, float)) and r["uncached_tokens"] > 0]
            busd = [float(r.get("usd") or 0.0) for r in brows]
            by_bucket[b] = {
                "turns": len(brows),
                "fpvr": round((bw / len(brows)) * 100.0, 1),
                "avg_uncached_tokens": round(sum(bt) / len(bt), 1) if bt else None,
                "avg_usd": round(sum(busd) / len(busd), 6) if busd else 0.0,
            }
    return {
        "turns": n,
        "fpvr": round(fpvr, 1),
        "unverified_rate": round(unv_rate, 1),
        "thrash_rate": round(thr_rate, 1),
        "rework_rate": round(rew_rate, 1),
        "avg_uncached_tokens": avg_tok,
        "total_usd": round(total_usd, 4),
        "usd_per_verified_loc": usd_per_loc,
        "family_stability_index": round(fsi, 1),
        "by_bucket": by_bucket,
    }


def _compute_causal_savings(c_sum, t_sum):
    """Compute causal USD savings from Control vs Treatment delta per complexity bucket."""
    c_buckets = c_sum.get("by_bucket") or {}
    t_buckets = t_sum.get("by_bucket") or {}
    overlap = set(c_buckets.keys()) & set(t_buckets.keys())
    if not overlap:
        return None
    saved = 0.0
    for b in overlap:
        c_avg = float(c_buckets[b].get("avg_usd") or 0.0)
        t_avg = float(t_buckets[b].get("avg_usd") or 0.0)
        t_n = int(t_buckets[b].get("turns") or 0)
        saved += (c_avg - t_avg) * t_n
    return round(saved, 4)


def compute_experiment_report():
    cfg = load_experiment()
    chain = verify_ledger()
    exp_id = cfg.get("experiment_id")
    all_entries = [e for e in read_ledger() if not e.get("_corrupt") and e.get("source") == "hook"]
    # Scope strictly to active/latest experiment_id when present; ignore pre-experiment arm=='none' turns!
    if exp_id:
        scoped = [e for e in all_entries if e.get("experiment_id") == exp_id and e.get("arm") in ("control", "treatment")]
        if not scoped:
            # Fallback for legacy test entries with explicit control/treatment and no experiment_id
            scoped = [e for e in all_entries if not e.get("experiment_id") and e.get("arm") in ("control", "treatment")]
    else:
        scoped = [e for e in all_entries if e.get("arm") in ("control", "treatment")]
    ctrl = [e for e in scoped if e.get("arm") == "control"]
    trt = [e for e in scoped if e.get("arm") == "treatment"]
    c_sum = _arm_summary(ctrl)
    t_sum = _arm_summary(trt)
    fpvr_stats = bootstrap_compare_clustered(
        ctrl, trt,
        lambda r: 100.0 if (r.get("result") == "win" and r.get("verified")) else 0.0,
    )
    tok_stats = bootstrap_compare_clustered(
        ctrl, trt,
        lambda r: r["uncached_tokens"] if isinstance(r.get("uncached_tokens"), (int, float)) and r["uncached_tokens"] > 0 else None,
    )
    _apply_holm_bonferroni([fpvr_stats, tok_stats])
    causal_savings = _compute_causal_savings(c_sum, t_sum)
    key_exists = os.path.exists(ledger_key_path())
    hmac_req = bool(chain.get("hmac_verified")) if key_exists else True
    certified = bool(
        chain["valid"]
        and hmac_req
        and (cfg.get("active") or bool(exp_id))
        and c_sum["turns"] >= MIN_N_PER_ARM
        and t_sum["turns"] >= MIN_N_PER_ARM
    )
    return {
        "active": bool(cfg.get("active")),
        "experiment_id": exp_id,
        "started_at": cfg.get("started_at"),
        "stopped_at": cfg.get("stopped_at"),
        "chain": chain,
        "certified_hook_verified": certified,
        "min_n_per_arm": MIN_N_PER_ARM,
        "control": c_sum,
        "treatment": t_sum,
        "causal_savings_usd": causal_savings,
        "fpvr_significance": fpvr_stats,
        "token_significance": tok_stats,
    }


def compute_showdown(swarm_data=None):
    """Honest Multi-Model Showdown: strictly separates 100% Hook-Verified ledger rows (excluding Control arm)
    from unverified Swarm summary rows."""
    entries = [
        e for e in read_ledger()
        if not e.get("_corrupt")
        and e.get("source") == "hook"
        and e.get("arm") != "control"
    ]
    by_agent = {}
    for e in entries:
        ag = str(e.get("agent") or "unknown").lower()
        by_agent.setdefault(ag, []).append(e)
    verified_rows = []
    seen = set()
    for ag, arows in by_agent.items():
        seen.add(ag)
        s = _arm_summary(arows)
        verified_rows.append({
            "agent": ag,
            "turns": s["turns"],
            "fpvr": s["fpvr"],
            "unverified_rate": s["unverified_rate"],
            "thrash_rate": s["thrash_rate"],
            "avg_uncached_tokens": s["avg_uncached_tokens"],
            "total_usd": s["total_usd"],
            "family_stability_index": s["family_stability_index"],
            "source": "ledger",
            "verified": True,
        })
    verified_rows.sort(key=lambda r: (r["family_stability_index"], r["turns"]), reverse=True)

    unverified_swarm = []
    if swarm_data and isinstance(swarm_data.get("couples"), list):
        for c in swarm_data["couples"]:
            ag = str(c.get("agent") or "").lower()
            if ag and ag not in seen:
                wins = int(c.get("wins", 0) or 0)
                mistakes = int(c.get("mistakes", 0) or 0)
                tot = wins + mistakes
                fpvr = round((wins / tot) * 100.0, 1) if tot > 0 else None
                fsi = round(fpvr * 0.85, 1) if fpvr is not None else 0.0
                unverified_swarm.append({
                    "agent": ag,
                    "partner": c.get("partner"),
                    "turns": tot,
                    "fpvr": fpvr,
                    "unverified_rate": None,
                    "thrash_rate": None,
                    "avg_uncached_tokens": None,
                    "total_usd": 0.0,
                    "family_stability_index": fsi,
                    "xp": int(c.get("xp", 0) or 0),
                    "streak": int(c.get("streak", 0) or 0),
                    "source": "swarm",
                    "verified": False,
                })
    unverified_swarm.sort(key=lambda r: (r["family_stability_index"], r["turns"]), reverse=True)
    return {
        "rankings": verified_rows,
        "unverified_swarm": unverified_swarm,
        "chain": verify_ledger(),
    }


CLI_BUILDERS = {
    "claude": lambda prompt: ["claude", "-p", prompt],
    "grok": lambda prompt: ["grok", "-p", prompt],
    "grok-build": lambda prompt: ["grok", "-p", prompt],
    "codex": lambda prompt: ["codex", "exec", prompt],
    "gemini": lambda prompt: ["gemini", "-p", prompt],
}


def _copy_dirty_state_to_worktree(repo, wt_dir):
    """Apply uncommitted tracked modifications and untracked non-ignored files so every model starts identically."""
    try:
        r_diff = subprocess.run(["git", "-C", repo, "diff", "HEAD"], capture_output=True, text=True, timeout=3.0)
        if r_diff.returncode == 0 and r_diff.stdout:
            subprocess.run(["git", "-C", wt_dir, "apply", "--whitespace=nowarn"],
                           input=r_diff.stdout, text=True, capture_output=True, timeout=3.0)
        r_un = subprocess.run(
            ["git", "-C", repo, "ls-files", "--others", "--exclude-standard"],
            capture_output=True, text=True, timeout=2.0,
        )
        if r_un.returncode == 0 and r_un.stdout.strip():
            for rel in r_un.stdout.splitlines():
                rel = rel.strip()
                if not rel:
                    continue
                src = os.path.join(repo, rel)
                dst = os.path.join(wt_dir, rel)
                if os.path.isfile(src):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
    except Exception:
        pass


def run_arena(prompt, models, verify_cmd="", project_dir=None, dry_run=False, runner=None, timeout_s=120):
    """Run multiple models in PARALLEL on identical isolated git worktrees (with dirty state copied) and score honestly."""
    repo = os.path.abspath(project_dir or os.getcwd())
    is_git = os.path.isdir(os.path.join(repo, ".git")) or (
        subprocess.run(["git", "-C", repo, "rev-parse", "--is-inside-work-tree"],
                       capture_output=True, text=True).returncode == 0
    )
    clean_models = [str(m).strip().lower() for m in models if str(m).strip()]
    tmp_root = tempfile.mkdtemp(prefix="gf-arena-")
    created_worktrees = []
    work_items = []
    results = []
    try:
        # Prepare all worktrees sequentially (git worktree metadata lock is repo-wide)
        for model in clean_models:
            wt_dir = os.path.join(tmp_root, re.sub(r"[^a-z0-9_-]+", "-", model) + "-" + secrets.token_hex(2))
            if is_git:
                add_r = subprocess.run(
                    ["git", "-C", repo, "worktree", "add", "--detach", wt_dir, "HEAD"],
                    capture_output=True, text=True,
                )
                if add_r.returncode != 0:
                    results.append({"model": model, "status": "worktree_error",
                                    "error": add_r.stderr.strip()[:200], "score": None})
                    continue
                created_worktrees.append(wt_dir)
                _copy_dirty_state_to_worktree(repo, wt_dir)
            else:
                os.makedirs(wt_dir, exist_ok=True)
                # Copy non-hidden files for non-git dir
                for ent in os.listdir(repo):
                    if ent.startswith("."):
                        continue
                    sp = os.path.join(repo, ent)
                    dp = os.path.join(wt_dir, ent)
                    try:
                        if os.path.isdir(sp):
                            shutil.copytree(sp, dp)
                        elif os.path.isfile(sp):
                            shutil.copy2(sp, dp)
                    except OSError:
                        pass
            work_items.append((model, wt_dir))

        def _exec_one(item):
            model, wt_dir = item
            t0 = time.monotonic()
            agent_exit = 0
            verify_exit = None
            notes = ""
            if runner is not None:
                res = runner(model, prompt, wt_dir, verify_cmd)
                agent_exit = int(res.get("agent_exit", 0))
                if verify_cmd or "verify_exit" in res:
                    verify_exit = int(res.get("verify_exit", 0))
                notes = str(res.get("notes", ""))
            elif dry_run:
                notes = "dry-run (isolated worktree ready; agent not executed)"
                if verify_cmd:
                    vr = subprocess.run(verify_cmd, shell=True, cwd=wt_dir,
                                        capture_output=True, text=True, timeout=timeout_s)
                    verify_exit = vr.returncode
                elapsed = round(time.monotonic() - t0, 2)
                return {
                    "model": model,
                    "status": "dry_run",
                    "agent_exit": None,
                    "verify_exit": verify_exit,
                    "elapsed_s": elapsed,
                    "files_changed": 0,
                    "loc_changed": 0,
                    "score": None,
                    "notes": notes,
                }
            else:
                builder = CLI_BUILDERS.get(model)
                cmd = builder(prompt) if builder else [model, prompt]
                if not shutil.which(cmd[0]):
                    return {"model": model, "status": "cli_not_installed",
                            "error": "CLI '{0}' not found in PATH".format(cmd[0]), "score": None}
                ar = subprocess.run(cmd, cwd=wt_dir, capture_output=True, text=True, timeout=timeout_s)
                agent_exit = ar.returncode
                if verify_cmd:
                    vr = subprocess.run(verify_cmd, shell=True, cwd=wt_dir,
                                        capture_output=True, text=True, timeout=timeout_s)
                    verify_exit = vr.returncode

            elapsed = round(time.monotonic() - t0, 2)
            diff_info = classify_complexity(wt_dir, edits=1) if is_git else {"loc_changed": 0, "files_changed": 0, "bucket": "micro", "git_diff_hash": "arena"}

            if not verify_cmd and verify_exit is None:
                status = "unverified" if agent_exit == 0 else "fail"
                score = None if status == "unverified" else 0
            else:
                passed = (agent_exit == 0 and verify_exit == 0)
                status = "pass" if passed else "fail"
                score = max(0, (100 if passed else 25 if agent_exit == 0 else 0) - min(20, int(elapsed / 5.0)))
                # Record verified arena result into the tamper-evident ledger
                try:
                    append_ledger_entry({
                        "agent": model,
                        "arm": "none",
                        "source": "hook",
                        "bucket": diff_info.get("bucket", "micro"),
                        "result": "win" if passed else "mistake",
                        "verified": bool(passed),
                        "edits": max(1, int(diff_info.get("files_changed", 0))),
                        "files_changed": int(diff_info.get("files_changed", 0)),
                        "loc_changed": int(diff_info.get("loc_changed", 0)),
                        "git_diff_hash": diff_info.get("git_diff_hash", "arena"),
                        "verify_exit": verify_exit,
                        "uncached_tokens": None,
                        "cache_read_tokens": 0,
                        "usd": 0.0,
                        "thrash": False,
                        "rework": False,
                    })
                except Exception:
                    pass

            return {
                "model": model,
                "status": status,
                "agent_exit": agent_exit,
                "verify_exit": verify_exit,
                "elapsed_s": elapsed,
                "files_changed": diff_info.get("files_changed", 0),
                "loc_changed": diff_info.get("loc_changed", 0),
                "score": score,
                "notes": notes,
            }

        if work_items:
            max_workers = min(len(work_items), 8)
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = [pool.submit(_exec_one, wi) for wi in work_items]
                for fut in futs:
                    results.append(fut.result())
    finally:
        for wt in created_worktrees:
            subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", wt],
                           capture_output=True, text=True)
        shutil.rmtree(tmp_root, ignore_errors=True)
    results.sort(key=lambda r: (r.get("score") is not None, r.get("score") or -1, -(r.get("elapsed_s") or 9999)), reverse=True)
    return {"prompt": prompt[:120], "verify_cmd": verify_cmd[:120], "results": results}
