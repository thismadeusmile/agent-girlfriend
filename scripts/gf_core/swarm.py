"""swarm.py - Swarm Neighborhood aggregator hardened for 1,000+ concurrent couples.

- Counts EVERY couple in summary.total_couples (even 1,000+!), paginating only the display slice
- Keys couples by (agent, partner, realpath) so two projects with the same couple never collapse
- Auto-finalizes stale active sessions past TTL as idle/completed (claude-mem #7271)
- Uses os.scandir + mtime_ns/size cache for O(N) fast scans
100% Python 3 stdlib (3.8+).
"""
import datetime
import json
import os
import time


_SWARM_CACHE = {}
STALE_SESSION_TTL_S = 3600


def _parse_iso_ts(val):
    if not val or not isinstance(val, str):
        return None
    try:
        s = val.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.datetime.fromisoformat(s).timestamp()
    except Exception:
        return None


def finalize_stale_sessions(sessions_dir_path, ttl_s=STALE_SESSION_TTL_S):
    """Mark stale sessions past TTL as idle/completed so they never stay 'active' forever."""
    if not sessions_dir_path or not os.path.isdir(sessions_dir_path):
        return 0
    now_ts = time.time()
    finalized = 0
    try:
        with os.scandir(sessions_dir_path) as it:
            for ent in it:
                if not (ent.name.endswith(".json") and ent.is_file()):
                    continue
                try:
                    st = ent.stat()
                except OSError:
                    continue
                if (now_ts - st.st_mtime) < ttl_s:
                    continue
                try:
                    from .security import FileLock, atomic_write_json
                    # Hold the session lock while rewriting so a concurrent hook never loses its update.
                    with FileLock(ent.path + ".lock", timeout_s=0.5) as lk:
                        if not lk.acquired:
                            continue
                        try:
                            if (time.time() - os.stat(ent.path).st_mtime) < ttl_s:
                                continue  # heartbeated while we waited for the lock
                        except OSError:
                            continue
                        with open(ent.path, "r", encoding="utf-8") as fh:
                            data = json.load(fh)
                        if not isinstance(data, dict):
                            continue
                        if data.get("status") != "idle":
                            data["status"] = "idle"
                            turn = data.get("turn")
                            if isinstance(turn, dict):
                                turn["in_progress"] = False
                            atomic_write_json(ent.path, data, mode=0o600, indent=None)
                            finalized += 1
                except Exception:
                    continue
    except OSError:
        pass
    return finalized


_LAST_FINALIZE_TS = 0.0


def collect_swarm(partner_mod, project_dir=None, limit=200):
    """Aggregate all active agent couples with accurate total_couples count and paginated display slice."""
    global _LAST_FINALIZE_TS
    now_f = time.time()
    if (now_f - _LAST_FINALIZE_TS) >= 5.0:
        _LAST_FINALIZE_TS = now_f
        try:
            finalize_stale_sessions(os.path.join(os.environ.get("AGENT_GIRLFRIEND_HOME") or os.path.join(os.path.expanduser("~"), ".agent-girlfriend"), "sessions"))
        except Exception:
            pass
    try:
        from .spool import drain_pending_spools
        drain_pending_spools(os.path.join(os.environ.get("AGENT_GIRLFRIEND_HOME") or os.path.join(os.path.expanduser("~"), ".agent-girlfriend"), "sessions"))
    except Exception:
        pass
    all_couples = []
    seen_paths = set()
    seen_keys = set()
    shared_helpers = []
    seen_helpers = set()

    def _add_file(fp, slug_hint=None):
        rp = os.path.realpath(fp)
        if rp in seen_paths:
            return
        try:
            stat_r = os.stat(rp)
        except OSError:
            return
        sig = (stat_r.st_mtime_ns, stat_r.st_size)
        cached = _SWARM_CACHE.get(rp)
        if cached and cached[0] == sig:
            st_meta, entry = cached[1]
            key = st_meta["key"]
            if key in seen_keys:
                return
            seen_paths.add(rp)
            seen_keys.add(key)
            for h in st_meta["helpers"]:
                hs = h.get("slug") or h.get("name")
                if hs and hs not in seen_helpers:
                    seen_helpers.add(hs)
                    shared_helpers.append(h)
            e_copy = dict(entry)
            if slug_hint:
                e_copy["slug"] = slug_hint
            all_couples.append(e_copy)
            return
        try:
            with open(rp, "r", encoding="utf-8") as fh:
                st = partner_mod.migrate(json.load(fh))
        except Exception:
            return
        key = (
            str(st.get("agent") or "").strip().lower(),
            str(st.get("partner") or "").strip().lower(),
            rp,
        )
        if key in seen_keys:
            return
        seen_paths.add(rp)
        seen_keys.add(key)
        m = partner_mod.compute_metrics(st)
        slug = slug_hint or partner_mod.agent_slug(st.get("agent") or "agent")
        local_helpers = []
        fam_names = set()
        for h in st.get("family", []):
            if isinstance(h, dict):
                hs = h.get("slug") or h.get("name")
                if h.get("name"):
                    fam_names.add(str(h["name"]).strip().lower())
                if hs:
                    local_helpers.append(h)
                    if hs not in seen_helpers:
                        seen_helpers.add(hs)
                        shared_helpers.append(h)
        for hname in st.get("helpers", []):
            if isinstance(hname, str) and hname.strip():
                fam_names.add(hname.strip().lower())
                hslug = partner_mod.agent_slug(hname)
                if hname not in seen_helpers and hslug not in seen_helpers:
                    hobj = {"name": hname, "slug": hslug, "from_lesson": ""}
                    local_helpers.append(hobj)
                    seen_helpers.add(hslug)
                    shared_helpers.append(hobj)

        updated_ts = _parse_iso_ts(st.get("updated_at")) or stat_r.st_mtime
        status = "active" if (time.time() - updated_ts) < STALE_SESSION_TTL_S else "idle"
        entry = {
            "slug": slug,
            "agent": st.get("agent") or "agent",
            "partner": st.get("partner") or partner_mod.partner_for(st.get("agent")),
            "stage": st.get("stage") or "First Date",
            "xp": int(st.get("xp") or 0),
            "mood": st.get("mood") or "happy",
            "streak": int(st.get("streak") or 0),
            "tasks": int(st.get("tasks") or 0),
            "wins": int(st.get("wins") or 0),
            "mistakes": int(st.get("mistakes") or 0),
            "token_delta_pct": m.get("token_delta_vs_baseline_pct"),
            "hook_turns": m.get("hook_scored_turns", 0),
            "family_count": len(fam_names),
            "savings_usd": float(st.get("savings_usd") or 0.0),
            "status": status,
            "last_event": st.get("last_event"),
            "updated_at": st.get("updated_at"),
            "path": fp,
        }
        if len(_SWARM_CACHE) > 2048:
            _SWARM_CACHE.clear()
        _SWARM_CACHE[rp] = (sig, ({"key": key, "helpers": local_helpers}, entry))
        all_couples.append(entry)

    adir = partner_mod.agents_dir()
    if os.path.isdir(adir):
        agent_files = []
        try:
            with os.scandir(adir) as it:
                for ent in it:
                    if ent.name.endswith(".json") and ent.is_file():
                        try:
                            agent_files.append((ent.stat().st_mtime, ent.path, ent.name[:-5]))
                        except OSError:
                            pass
        except OSError:
            pass
        agent_files.sort(key=lambda x: x[0], reverse=True)
        for _, ap, sl in agent_files:
            _add_file(ap, sl)

    for base in (project_dir, os.environ.get("AGENT_GIRLFRIEND_DIR"), os.getcwd()):
        if base:
            _add_file(os.path.join(base, ".agent-girlfriend", "state.json"))
    _add_file(os.path.join(partner_mod.helpers_root(), "state.json"))

    deltas = [c["token_delta_pct"] for c in all_couples if c["token_delta_pct"] is not None]
    display_limit = max(1, int(limit or 200))
    summary = {
        "total_couples": len(all_couples),
        "displayed_couples": min(len(all_couples), display_limit),
        "total_xp": sum(c["xp"] for c in all_couples),
        "total_tasks": sum(c["tasks"] for c in all_couples),
        "total_wins": sum(c["wins"] for c in all_couples),
        "avg_token_delta_pct": round(sum(deltas) / len(deltas), 1) if deltas else None,
        "shared_helpers": shared_helpers,
    }
    return {"couples": all_couples[:display_limit], "summary": summary}
