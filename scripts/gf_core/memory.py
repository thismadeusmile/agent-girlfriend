"""memory.py - Shared Home episodic & semantic memory engine (100% stdlib SQLite + FTS5).

Hardened for massive concurrent swarms (100+ parallel agents, 100k+ turns):
- PRAGMA journal_mode=WAL; synchronous=NORMAL; busy_timeout=5000; temp_store=MEMORY
- Repo identity via stable hash of git root / absolute path (zero basename collisions)
- Precision-first retrieval: zero irrelevant fallback injection on non-matching prompts
- File-path overlap boost + separate retrievals vs hits counters
- Bounded LRU/importance retention (MAX_GLOBAL_MEMORIES / MAX_REPO_MEMORIES)
- Retrieves top-K relevant memories in <250 tokens for SessionStart / UserPromptSubmit.
"""
import datetime
import hashlib
import os
import random
import time
import re
import sqlite3
import subprocess

from .security import ensure_dir, redact_secrets

_FTS_AVAILABLE = None
_REPO_ROOT_CACHE = {}
MAX_GLOBAL_MEMORIES = 5000
MAX_REPO_MEMORIES = 1000

_STOPWORDS = frozenset((
    "the", "and", "for", "with", "this", "that", "from", "into", "not", "about",
    "write", "please", "can", "you", "help", "make", "give", "show", "what",
    "how", "why", "when", "where", "are", "was", "were", "have", "has", "had",
    "will", "would", "could", "should", "just", "some", "any", "all", "our",
    "your", "their", "its", "out", "new", "now", "use", "using", "used",
))


def home_root():
    env = os.environ.get("AGENT_GIRLFRIEND_HOME")
    return os.path.abspath(os.path.expanduser(env)) if env else os.path.join(
        os.path.expanduser("~"), ".agent-girlfriend"
    )


def db_path():
    return os.path.join(home_root(), "home.db")


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


SCHEMA_VERSION = 2


def _connect():
    root = home_root()
    ensure_dir(root, 0o700)
    path = db_path()
    existed = os.path.exists(path)
    conn = sqlite3.connect(path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    if not existed and os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    # Only run WAL/auto_vacuum/DDL when DB is new or schema version is behind (avoids write-lock storms!)
    ver = 0
    if existed:
        try:
            ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.OperationalError:
            ver = 0
    if not existed or ver < SCHEMA_VERSION:
        for attempt in range(8):
            try:
                if not existed:
                    conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
                conn.execute("PRAGMA journal_mode=WAL")
                _init_schema(conn)
                conn.execute("PRAGMA user_version={0}".format(SCHEMA_VERSION))
                conn.commit()
                break
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    time.sleep(0.02 * (attempt + 1) + random.uniform(0.0, 0.03))
                    continue
                raise
    else:
        _detect_fts(conn)
    return conn


def _detect_fts(conn):
    # Detect FTS5 on an existing, already-migrated DB without taking any write lock.
    global _FTS_AVAILABLE
    if _FTS_AVAILABLE is not None:
        return
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'memories_fts'"
        ).fetchone()
        _FTS_AVAILABLE = bool(row)
    except sqlite3.Error:
        _FTS_AVAILABLE = False


def _init_schema(conn):
    global _FTS_AVAILABLE
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT '',
            repo TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'lesson',
            content TEXT NOT NULL,
            files TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            error_sig TEXT NOT NULL DEFAULT '',
            agent TEXT NOT NULL DEFAULT '',
            content_hash TEXT NOT NULL UNIQUE,
            hits INTEGER NOT NULL DEFAULT 0,
            retrievals INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(memories)").fetchall()}
    if "updated_at" not in cols:
        conn.execute("ALTER TABLE memories ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
        conn.execute("UPDATE memories SET updated_at = created_at WHERE updated_at = ''")
    if "retrievals" not in cols:
        conn.execute("ALTER TABLE memories ADD COLUMN retrievals INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_repo ON memories(repo)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_updated ON memories(updated_at)")
    if _FTS_AVAILABLE is not False:
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    content, files, tags, error_sig, repo,
                    content='memories', content_rowid='id'
                )
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, content, files, tags, error_sig, repo)
                    VALUES (new.id, new.content, new.files, new.tags, new.error_sig, new.repo);
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, content, files, tags, error_sig, repo)
                    VALUES ('delete', old.id, old.content, old.files, old.tags, old.error_sig, old.repo);
                END
                """
            )
            _FTS_AVAILABLE = True
        except sqlite3.OperationalError:
            _FTS_AVAILABLE = False
    conn.commit()


def _repo_label(repo_path):
    """Stable repo identifier using git toplevel / realpath hash so identical basenames never collide."""
    if not repo_path:
        return ""
    raw = str(repo_path).strip()
    if not raw:
        return ""
    if re.match(r"^[A-Za-z0-9._-]+#[0-9a-f]{10}$", raw):
        return raw
    norm = os.path.normpath(os.path.abspath(os.path.expanduser(raw)))
    cached = _REPO_ROOT_CACHE.get(norm)
    if cached:
        return cached
    root = os.path.realpath(norm) if os.path.exists(norm) else norm
    if os.path.isdir(root):
        try:
            r = subprocess.run(
                ["git", "-C", root, "rev-parse", "--show-toplevel"],
                capture_output=True, text=True, timeout=0.6,
            )
            if r.returncode == 0 and r.stdout.strip():
                root = os.path.realpath(r.stdout.strip())
        except Exception:
            pass
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(root) or "repo").strip("-")[:48] or "repo"
    h = hashlib.sha256(root.encode("utf-8")).hexdigest()[:10]
    label = "{0}#{1}".format(base, h)
    if len(_REPO_ROOT_CACHE) > 256:
        _REPO_ROOT_CACHE.clear()
    _REPO_ROOT_CACHE[norm] = label
    return label


def _normalize_files(files):
    if not files:
        return ""
    if isinstance(files, str):
        items = [x.strip() for x in files.split(",") if x.strip()]
    else:
        items = [str(x).strip() for x in files if str(x).strip()]
    cleaned = []
    for item in items[:20]:
        item = item.replace("\\", "/")
        parts = [p for p in item.split("/") if p]
        cleaned.append("/".join(parts[-2:]) if len(parts) >= 2 else (parts[0] if parts else ""))
    return ",".join(dict.fromkeys(c for c in cleaned if c))


def _file_set(file_str):
    if not file_str:
        return set()
    out = set()
    for p in str(file_str).split(","):
        p = p.strip().lower()
        if p:
            out.add(p)
            out.add(os.path.basename(p))
    return out


def _prune_bounded(conn, repo=""):
    """Keep home.db fast forever by evicting lowest-value/oldest rows beyond caps."""
    if repo:
        cnt = conn.execute("SELECT COUNT(*) FROM memories WHERE repo = ?", (repo,)).fetchone()[0]
        if cnt > MAX_REPO_MEMORIES:
            excess = cnt - MAX_REPO_MEMORIES
            conn.execute(
                """
                DELETE FROM memories WHERE id IN (
                    SELECT id FROM memories WHERE repo = ?
                    ORDER BY CASE WHEN kind IN ('rule','decision') THEN 1 ELSE 0 END ASC,
                             hits ASC, updated_at ASC, id ASC
                    LIMIT ?
                )
                """,
                (repo, excess),
            )
    total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    if total > MAX_GLOBAL_MEMORIES:
        excess = total - MAX_GLOBAL_MEMORIES
        conn.execute(
            """
            DELETE FROM memories WHERE id IN (
                SELECT id FROM memories
                ORDER BY CASE WHEN kind IN ('rule','decision') THEN 1 ELSE 0 END ASC,
                         hits ASC, updated_at ASC, id ASC
                LIMIT ?
            )
            """,
            (excess,),
        )


def add_memory(content, kind="lesson", repo="", files=None, tags="", error_sig="", agent=""):
    """Insert or deduplicate a memory entry in Shared Home DB. Returns memory id."""
    clean_content = redact_secrets(str(content or "").strip(), max_chars=4096)
    if not clean_content:
        return None
    clean_kind = str(kind or "lesson").strip().lower()[:32]
    clean_repo = _repo_label(repo)
    clean_files = _normalize_files(files)
    clean_tags = redact_secrets(str(tags or "").strip())[:200]
    clean_err = redact_secrets(str(error_sig or "").strip())[:160]
    clean_agent = str(agent or "").strip().lower()[:40]
    h = hashlib.sha256(
        "{0}|{1}|{2}".format(clean_repo.lower(), clean_kind, clean_content.lower()).encode("utf-8")
    ).hexdigest()[:32]
    now = _now_iso()
    conn = _connect()
    try:
        for attempt in range(10):
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT INTO memories (created_at, updated_at, repo, kind, content, files, tags, error_sig, agent, content_hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(content_hash) DO UPDATE SET
                        hits = hits + 1,
                        updated_at = excluded.updated_at,
                        files = CASE WHEN memories.files = '' THEN excluded.files ELSE memories.files END
                    """,
                    (now, now, clean_repo, clean_kind, clean_content, clean_files, clean_tags, clean_err, clean_agent, h),
                )
                row = conn.execute("SELECT id FROM memories WHERE content_hash = ?", (h,)).fetchone()
                mid = int(row["id"]) if row else 0
                if mid > 0 and mid % 50 == 0:
                    _prune_bounded(conn, clean_repo)
                conn.commit()
                return mid
            except sqlite3.OperationalError as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if ("locked" in str(exc).lower() or "busy" in str(exc).lower()) and attempt < 9:
                    time.sleep(0.015 * (attempt + 1) + random.uniform(0.0, 0.03))
                    continue
                raise
    finally:
        conn.close()


def forget_memory(memory_id=None, repo="", clear_repo=False):
    """Delete a specific memory by id, or clear all memories for a repo. Returns deleted count."""
    conn = _connect()
    try:
        if clear_repo and repo:
            clean_repo = _repo_label(repo)
            cur = conn.execute("DELETE FROM memories WHERE repo = ?", (clean_repo,))
            conn.commit()
            return int(cur.rowcount or 0)
        if memory_id is not None:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (int(memory_id),))
            conn.commit()
            return int(cur.rowcount or 0)
        return 0
    finally:
        conn.close()


def _query_tokens(text):
    tokens = re.findall(r"[A-Za-z0-9_.-]{3,}", str(text or ""))
    seen = []
    for t in tokens:
        tl = t.lower().strip(".-_")
        if len(tl) < 3 or tl in _STOPWORDS:
            continue
        if tl not in seen:
            seen.append(tl)
        if len(seen) >= 10:
            break
    return seen


def _fts_query(tokens):
    if not tokens:
        return ""
    return " OR ".join('"{0}"*'.format(t.replace('"', "")) for t in tokens[:8])


def _relevance_score(row_dict, q_tokens, target_files, clean_repo):
    """Score candidate relevance: token overlap + file-path boost + repo match."""
    hay = " ".join(str(row_dict.get(k) or "") for k in ("content", "files", "tags", "error_sig")).lower()
    tok_hits = 0
    for t in q_tokens:
        if t in hay:
            tok_hits += 1
    row_files = _file_set(row_dict.get("files"))
    file_overlap = len(target_files & row_files) if (target_files and row_files) else 0
    repo_match = 1 if (clean_repo and row_dict.get("repo") == clean_repo) else 0
    if (q_tokens or target_files) and tok_hits == 0 and file_overlap == 0:
        return 0.0
    score = (tok_hits * 2.0) + (file_overlap * 4.0) + (repo_match * 1.5)
    if row_dict.get("kind") in ("rule", "decision"):
        score += 0.5
    return score


def search_memories(query="", repo="", files=None, limit=3):
    """Precision-first Shared Home search: FTS5 + file-path boost + repo scoping.

    Never injects irrelevant memories when a query has no match above threshold.
    """
    limit = max(1, min(int(limit or 3), 25))
    clean_repo = _repo_label(repo)
    file_str = _normalize_files(files)
    target_files = _file_set(file_str)
    q_text = str(query or "").strip()
    q_tokens = _query_tokens(q_text)
    file_tokens = _query_tokens(file_str.replace(",", " "))
    all_tokens = list(dict.fromkeys(q_tokens + file_tokens))

    conn = _connect()
    try:
        candidates = []
        if q_text or target_files:
            if not all_tokens:
                return []
            fts_q = _fts_query(all_tokens)
            if fts_q and _FTS_AVAILABLE:
                try:
                    rows = conn.execute(
                        """
                        SELECT m.*, bm25(memories_fts) AS rank
                        FROM memories_fts
                        JOIN memories m ON m.id = memories_fts.rowid
                        WHERE memories_fts MATCH ?
                        ORDER BY rank ASC, m.id DESC
                        LIMIT ?
                        """,
                        (fts_q, max(limit * 5, 15)),
                    ).fetchall()
                    candidates = [dict(r) for r in rows]
                except sqlite3.OperationalError:
                    candidates = []
            if not candidates:
                like_clauses = []
                params = []
                for tok in all_tokens[:4]:
                    like = "%{0}%".format(tok[:40])
                    like_clauses.append("(content LIKE ? OR files LIKE ? OR tags LIKE ? OR error_sig LIKE ?)")
                    params.extend([like, like, like, like])
                sql = "SELECT * FROM memories WHERE " + " OR ".join(like_clauses) + " ORDER BY id DESC LIMIT ?"
                params.append(max(limit * 5, 15))
                candidates = [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

            scored = []
            for r in candidates:
                sc = _relevance_score(r, q_tokens, target_files, clean_repo)
                if sc > 0.0:
                    r["_score"] = round(sc, 3)
                    scored.append((sc, r))
            scored.sort(key=lambda pair: (pair[0], pair[1].get("hits", 0), pair[1].get("id", 0)), reverse=True)
            results = [r for _, r in scored[:limit]]
        else:
            if not clean_repo:
                return []
            rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE repo = ? AND kind IN ('rule', 'decision', 'verify', 'bug')
                ORDER BY CASE WHEN kind IN ('rule', 'decision') THEN 1 ELSE 0 END DESC,
                         hits DESC, updated_at DESC, id DESC
                LIMIT ?
                """,
                (clean_repo, limit),
            ).fetchall()
            results = [dict(r) for r in rows]

        if results:
            now = _now_iso()
            conn.executemany(
                "UPDATE memories SET retrievals = retrievals + 1, updated_at = ? WHERE id = ?",
                [(now, r["id"]) for r in results],
            )
            conn.commit()
        return results
    finally:
        conn.close()


def list_memories(repo="", kind="", limit=20):
    limit = max(1, min(int(limit or 20), 200))
    clean_repo = _repo_label(repo)
    conn = _connect()
    try:
        clauses = []
        params = []
        if clean_repo:
            clauses.append("repo = ?")
            params.append(clean_repo)
        if kind:
            clauses.append("kind = ?")
            params.append(str(kind).strip().lower())
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        rows = conn.execute(
            "SELECT * FROM memories {0} ORDER BY id DESC LIMIT ?".format(where),
            tuple(params),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def memory_stats():
    conn = _connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        by_kind = dict(conn.execute("SELECT kind, COUNT(*) FROM memories GROUP BY kind").fetchall())
        repos = conn.execute("SELECT COUNT(DISTINCT repo) FROM memories WHERE repo != ''").fetchone()[0]
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        return {
            "total": int(total),
            "by_kind": by_kind,
            "repos": int(repos),
            "fts5": bool(_FTS_AVAILABLE),
            "journal_mode": str(mode),
            "db_path": db_path(),
        }
    finally:
        conn.close()


def capture_turn_memory(repo, agent, turn_result, files=None, verify_cmd="", error_sigs=None, decision_note=""):
    """Auto-capture high-signal observations (verify cmds, resolved bugs, decisions) from a hook turn."""
    captured = []
    if turn_result == "win" and verify_cmd:
        redacted_cmd = redact_secrets(verify_cmd).strip()[:180]
        if redacted_cmd:
            mid = add_memory(
                "Working verification command: {0}".format(redacted_cmd),
                kind="verify",
                repo=repo,
                files=files,
                tags="verification,passing",
                agent=agent,
            )
            if mid:
                captured.append(mid)
    if error_sigs and turn_result == "win":
        sig = redact_secrets(str(error_sigs[-1]))[:140]
        if sig:
            mid = add_memory(
                "Resolved error in turn: {0}".format(sig),
                kind="bug",
                repo=repo,
                files=files,
                tags="resolved,bugfix",
                error_sig=sig,
                agent=agent,
            )
            if mid:
                captured.append(mid)
    if decision_note and str(decision_note).strip():
        clean_dec = redact_secrets(str(decision_note).strip())[:300]
        if clean_dec:
            mid = add_memory(
                clean_dec,
                kind="decision",
                repo=repo,
                files=files,
                tags="decision",
                agent=agent,
            )
            if mid:
                captured.append(mid)
    return captured


def _vow_text(v):
    if isinstance(v, dict):
        return str(v.get("text") or v.get("id") or "").strip()
    if isinstance(v, str):
        return v.strip()
    return ""


def format_context_injection(state, prompt="", repo="", files=None, max_tokens=220):
    """Build a compact (<250 token) Shared Home + Vow + Mood context block for hooks."""
    partner = state.get("partner", "Claudia")
    stage = state.get("stage", "First Date")
    mood = state.get("mood", "happy")
    xp = int(state.get("xp", 0) or 0)
    streak = int(state.get("streak", 0) or 0)
    vows = [t for t in (_vow_text(v) for v in (state.get("vows") or [])) if t]
    lines = [
        "[Shared Home · {0} ({1}, {2} XP, mood: {3}, streak: {4})]".format(
            partner, stage, xp, mood, streak
        )
    ]
    if mood in ("annoyed", "distant", "heartbroken"):
        rem = max(1, 3 - int(state.get("reconquista_streak", 0) or 0))
        lines.append(
            "MODO RECONQUISTA ACTIVE ({0} clean verified turn(s) to restore trust): "
            "state a 2-line plan before editing and verify every change.".format(rem)
        )
    if vows:
        lines.append("Binding Vows: " + "; ".join(vows[:3]))
    mems = search_memories(query=prompt, repo=repo, files=files, limit=3)
    if mems:
        lines.append("Relevant Shared Home Memory:")
        for m in mems:
            f_note = " [{0}]".format(m["files"]) if m.get("files") else ""
            lines.append("- ({0}) {1}{2}".format(m.get("kind", "lesson"), m.get("content", "")[:140], f_note))
    text = "\n".join(lines)
    max_chars = int(max_tokens * 4)
    if len(text) > max_chars:
        text = text[: max_chars - 3].rstrip() + "..."
    return text


def prune_old_memories(max_rows=50000):
    """Bounded DB growth + incremental vacuum without full-DB VACUUM lockups (claude-mem #2793/#2849)."""
    conn = _connect()
    try:
        total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        deleted = 0
        if total > int(max_rows):
            excess = total - int(max_rows)
            cur = conn.execute(
                """
                DELETE FROM memories WHERE id IN (
                    SELECT id FROM memories
                    ORDER BY CASE WHEN kind IN ('rule','decision') THEN 1 ELSE 0 END ASC,
                             hits ASC, updated_at ASC, id ASC
                    LIMIT ?
                )
                """,
                (excess,),
            )
            deleted = int(cur.rowcount or 0)
            conn.commit()
            try:
                conn.execute("PRAGMA incremental_vacuum(100)")
            except sqlite3.OperationalError:
                pass
        return deleted
    finally:
        conn.close()
