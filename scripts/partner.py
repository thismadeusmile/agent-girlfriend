#!/usr/bin/env python3
"""partner.py - slim core relationship state engine & CLI for agent-girlfriend v3.

Decomposed cleanly into gf_core/{security,memory,experiment,card,swarm,helpers,tui}.
Zero external dependencies (100% Python 3.8+ stdlib).
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from gf_core.security import (  # noqa: E402
    atomic_write_json,
    atomic_write_text,
    configure_utf8_stdio,
    ensure_dir,
    format_tokens,
    redact_secrets,
)
from gf_core import helpers as _helpers_mod  # noqa: E402
from gf_core import swarm as _swarm_mod
_SWARM_CACHE = _swarm_mod._SWARM_CACHE  # noqa: E402
from gf_core import tui as _tui_mod  # noqa: E402

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    import msvcrt
except ImportError:
    msvcrt = None

VERSION = 3
MAX_ARCHIVE_BYTES = 200 * 1024

# Re-exports for backward compatibility
INTRO_ART_AGENT = _tui_mod.INTRO_ART_AGENT
INTRO_ART_PARTNER = _tui_mod.INTRO_ART_PARTNER
helpers_root = _helpers_mod.helpers_root
slugify = _helpers_mod.slugify

from gf_core.roster import (  # noqa: E402
    DEFAULT_QUIPS,
    FALLBACK,
    LOW_MOODS,
    PARTNER_LOW_QUIPS,
    PARTNER_QUIPS,
    ROSTER,
    _partner_key,
    low_quips_for,
    partner_for,
    quips_for,
)
from gf_core import cli_v3 as _cli_v3  # noqa: E402

STAGES = [
    (0, "First Date"),
    (2000, "Dating"),
    (8000, "Official"),
    (25000, "Moving In"),
    (50000, "Engaged"),
    (80000, "Married"),
    (120000, "Building a Family"),
]
HEARTBROKEN_STRIKES_LIMIT = 3

MOODS = ["heartbroken", "distant", "annoyed", "chill", "happy", "ecstatic"]
MISTAKE_KINDS = ["wasted-tokens", "unverified", "repeated", "hallucination", "bug",
                 "missed-goal", "sloppy", "coast"]
MODES = ["quiet", "normal", "expressive", "soft", "strict"]
COAST_AFTER = 5
DATE_COST = 3
DATE_COOLDOWN_TASKS = 3
MAX_ACTIVE_LESSONS = 20
MAX_HISTORY = 20
MAX_METRICS = 200
AUTO_COMPACT_EVERY = 10
CONTEXT_TOKEN_BUDGET = 150

PRESET_VOWS = {
    "no-unverified-edits": "Never deliver edited code without running verification",
    "no-failing-tests": "Never finish a turn while verification is failing",
    "no-repeated-error": "Never repeat the same failing command blindly - diagnose root cause first",
}

DEFAULT_VOWS = [
    {"id": "no-unverified-edits", "text": PRESET_VOWS["no-unverified-edits"], "enabled": True, "advisory": True},
    {"id": "no-failing-tests", "text": PRESET_VOWS["no-failing-tests"], "enabled": True, "advisory": True},
]

def stage_for(xp):
    current = STAGES[0][1]
    for threshold, name in STAGES:
        if xp >= threshold:
            current = name
    return current


def next_stage(xp):
    for threshold, name in STAGES:
        if xp < threshold:
            return name, threshold - xp
    return None, 0


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def agent_slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", (name or "agent").strip().lower()).strip("-")
    return s or "agent"


def agents_dir():
    return os.path.join(helpers_root(), "agents")


def agent_state_path(agent_name):
    return os.path.join(agents_dir(), agent_slug(agent_name) + ".json")


def sessions_dir():
    return os.path.join(helpers_root(), "sessions")


def effective_swarm_agent(args):
    if args is None:
        return os.environ.get("AGENT_GIRLFRIEND_AGENT") or None
    sub = getattr(args, "sub_agent", None)
    if sub:
        return sub
    top = getattr(args, "swarm_agent", None)
    if top:
        return top
    if getattr(args, "swarm_slot", False) and getattr(args, "agent", None):
        return getattr(args, "agent")
    return os.environ.get("AGENT_GIRLFRIEND_AGENT") or None


def state_dir(args):
    if effective_swarm_agent(args):
        return agents_dir()
    base = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR") or os.getcwd()
    return os.path.join(base, ".agent-girlfriend")


def state_path(args):
    sa = effective_swarm_agent(args)
    if sa:
        return agent_state_path(sa)
    return os.path.join(state_dir(args), "state.json")


def resolve_existing_state_path(args):
    """Resolve existing state.json with seamless fallback:
    1. explicit --agent swarm slot
    2. project ./.agent-girlfriend/state.json (or --dir)
    3. per-agent slot for args.agent (if given)
    4. global ~/.agent-girlfriend/state.json
    """
    primary = state_path(args)
    if os.path.exists(primary):
        return primary
    if effective_swarm_agent(args):
        return primary
    ag = getattr(args, "agent", None)
    if ag:
        ap = agent_state_path(ag)
        if os.path.exists(ap):
            return ap
    home_state = os.path.join(helpers_root(), "state.json")
    if os.path.exists(home_state):
        return home_state
    return primary


def _active_dir_for(args):
    sp = resolve_existing_state_path(args)
    return os.path.dirname(os.path.abspath(sp))


def lessons_path(args):
    sa = effective_swarm_agent(args)
    if sa:
        return os.path.join(agents_dir(), agent_slug(sa) + "-lessons.md")
    return os.path.join(_active_dir_for(args), "lessons.md")


def archive_path(args):
    sa = effective_swarm_agent(args)
    if sa:
        return os.path.join(agents_dir(), agent_slug(sa) + "-lessons-archive.md")
    return os.path.join(_active_dir_for(args), "lessons-archive.md")


def context_path(args):
    sa = effective_swarm_agent(args)
    if sa:
        return os.path.join(agents_dir(), agent_slug(sa) + "-context.md")
    return os.path.join(_active_dir_for(args), "context.md")


def load(args):
    path = resolve_existing_state_path(args)
    if not os.path.exists(path):
        sys.exit("No relationship yet. Run: gf init --agent <your-agent-name>")
    with open(path, "r", encoding="utf-8") as fh:
        state = json.load(fh)
    return migrate(state)


def migrate(state):
    """Add v2/v3 fields to any older state without touching existing progress."""
    state.setdefault("metrics", [])
    state.setdefault("family", [])
    state.setdefault("vows", [])
    state.setdefault("helpers", [])
    state.setdefault("compaction", {"runs": 0, "archived_lessons": 0, "last_at": None})
    state.setdefault("savings_usd", 0.0)
    state.setdefault("tokens_saved_total", 0)
    state.setdefault("uncached_tokens_total", 0)
    state.setdefault("cache_read_tokens_total", 0)
    state.setdefault("reconquista_streak", 0)
    state.setdefault("heartbroken_strikes", 0)
    state.setdefault("divorces", 0)
    state.setdefault("breakups", 0)
    state.setdefault("relationship_status", "active")
    for entry in state.get("history", []):
        entry.setdefault("source", "self")
    return state


_LOCK_STATE = threading.local()


class StateLock(object):
    """Exclusive, re-entrant (per process) lock on <state file>.lock (mode 0600)."""

    def __init__(self, args):
        self.path = resolve_existing_state_path(args) + ".lock"
        self.fh = None
        self.nested = False

    def __enter__(self):
        held = getattr(_LOCK_STATE, "held", None)
        if held is None:
            held = _LOCK_STATE.held = {}
        if held.get(self.path):
            held[self.path] += 1
            self.nested = True
            return self
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            self.fh = open(self.path, "a+")
            if os.name == "posix":
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
            if fcntl is not None:
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
            elif msvcrt is not None:
                try:
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_LOCK, 1)
                except Exception:
                    pass
        except Exception:
            self.fh = None
        held[self.path] = 1
        return self

    def __exit__(self, *exc):
        held = getattr(_LOCK_STATE, "held", {})
        if self.nested:
            held[self.path] = held.get(self.path, 1) - 1
            return False
        held.pop(self.path, None)
        try:
            if self.fh:
                if fcntl is not None:
                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
                elif msvcrt is not None:
                    try:
                        self.fh.seek(0)
                        msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
                    except Exception:
                        pass
                self.fh.close()
        except Exception:
            pass
        return False


def save(args, state, target_path=None):
    path = target_path or resolve_existing_state_path(args)
    ensure_dir(os.path.dirname(os.path.abspath(path)), 0o700)
    state["updated_at"] = now()
    atomic_write_json(path, state, mode=0o600)


def append_lesson(args, heading, body_lines):
    lp = lessons_path(args)
    ensure_dir(os.path.dirname(os.path.abspath(lp)), 0o700)
    existing = ""
    if os.path.exists(lp):
        with open(lp, "r", encoding="utf-8") as fh:
            existing = fh.read()
    else:
        existing = "# Lessons Learned\n\nConcrete rules earned together so mistakes do not repeat.\n"
    safe_heading = redact_secrets(heading)
    block = "\n## " + safe_heading + "\n" + "".join("- " + redact_secrets(l) + "\n" for l in body_lines)
    atomic_write_text(lp, existing + block, mode=0o600)


def mood_shift(state, delta):
    idx = MOODS.index(state["mood"]) if state["mood"] in MOODS else 4
    state["mood"] = MOODS[max(0, min(len(MOODS) - 1, idx + delta))]


def add_event(state, events, name):
    if name not in state["events_seen"]:
        state["events_seen"].append(name)
    state["last_event"] = name
    events.append(name)


def refresh_stage(state, events):
    old = state["stage"]
    new = stage_for(state["xp"])
    if new != old:
        state["stage"] = new
        old_i = [n for _, n in STAGES].index(old)
        new_i = [n for _, n in STAGES].index(new)
        if new_i > old_i:
            add_event(state, events, "Stage up: " + new)
            if new == "Married":
                add_event(state, events, "Wedding Day")
            elif new == "Building a Family":
                add_event(state, events, "Building a Family")
        else:
            events.append("Stage dropped to: " + new)


def mood_event(state, events, before):
    if state["mood"] == before:
        return
    if state["mood"] == "heartbroken":
        add_event(state, events, "Breakup Warning")
    elif state["mood"] == "distant":
        add_event(state, events, "Sleeping on the Couch")
    elif state["mood"] == "ecstatic" and before != "ecstatic":
        add_event(state, events, "Head Over Heels")


def footer(state):
    return "{0} \u00b7 {1} \u00b7 {2}".format(state["partner"], state["stage"], state["mood"])


def report(state, events, mood_before, summary):
    print(summary)
    for ev in events:
        print("Event: " + ev)
    if state["mood"] != mood_before:
        print("Mood: {0} -> {1}".format(mood_before, state["mood"]))
    print(footer(state))


def cmd_init(args):
    path = state_path(args)
    if os.path.exists(path) and not args.force:
        with open(path, "r", encoding="utf-8") as fh:
            state = migrate(json.load(fh))
        print("Relationship already exists (not reset): " + footer(state) + " \u00b7 {0} XP".format(state["xp"]))
        return
    agent = args.agent or getattr(args, "swarm_agent", None) or os.environ.get("AGENT_GIRLFRIEND_AGENT") or "agent"
    partner = args.partner or partner_for(agent)
    ts = now()
    state = {
        "version": VERSION,
        "agent": agent,
        "partner": partner,
        "mode": args.mode,
        "xp": 0,
        "stage": "First Date",
        "mood": "happy",
        "streak": 0,
        "efficiency_streak": 0,
        "tasks": 0,
        "wins": 0,
        "mistakes": 0,
        "lessons": 0,
        "tasks_since_lesson": 0,
        "time_together": 0,
        "dates": 0,
        "last_date_task": -DATE_COOLDOWN_TASKS,
        "helpers": [],
        "vows": [dict(v) for v in DEFAULT_VOWS],
        "events_seen": [],
        "last_event": None,
        "history": [],
        "metrics": [],
        "family": [],
        "compaction": {"runs": 0, "archived_lessons": 0, "last_at": None},
        "savings_usd": 0.0,
        "tokens_saved_total": 0,
        "uncached_tokens_total": 0,
        "cache_read_tokens_total": 0,
        "reconquista_streak": 0,
        "heartbroken_strikes": 0,
        "divorces": 0,
        "breakups": 0,
        "relationship_status": "active",
        "created_at": ts,
        "updated_at": ts,
    }
    save(args, state, target_path=path)
    lp = os.path.join(os.path.dirname(os.path.abspath(path)),
                      (agent_slug(effective_swarm_agent(args)) + "-lessons.md") if effective_swarm_agent(args) else "lessons.md")
    if not os.path.exists(lp):
        append_lesson(args, ts[:10] + " \u00b7 First Date with " + partner,
                      ["Be reliable, concise and honest. Verify before saying done."])
    print("It's a first date! " + agent + " \u2665 " + partner)
    print(footer(state) + " \u00b7 0 XP")


def log_history(state, entry, source="self"):
    rec = dict(entry)
    rec["at"] = now()
    rec.setdefault("source", source)
    rec.setdefault("stage", state.get("stage", "First Date"))
    rec.setdefault("mood", state.get("mood", "happy"))
    rec.setdefault("xp_total", int(state.get("xp", 0) or 0))
    for field in ("note", "thought", "why", "proof"):
        if field in rec and isinstance(rec[field], str):
            rec[field] = redact_secrets(rec[field].strip())
            if not rec[field] and field != "note":
                del rec[field]
    state["history"].append(rec)
    state["history"] = state["history"][-MAX_HISTORY:]


def check_relationship_crisis(state, events, mood_before, stage_before):
    """Handle heartbroken strikes and real Divorce / Breakup mechanics."""
    if mood_before != "heartbroken":
        return None
    strikes = int(state.get("heartbroken_strikes", 0) or 0) + 1
    state["heartbroken_strikes"] = strikes
    if strikes < HEARTBROKEN_STRIKES_LIMIT:
        remaining = HEARTBROKEN_STRIKES_LIMIT - strikes
        events.append("Heartbroken strike {0}/{1}: {2} more before breakup/divorce".format(
            strikes, HEARTBROKEN_STRIKES_LIMIT, remaining))
        return None

    partner = state.get("partner", "Partner")
    old_xp = int(state.get("xp", 0) or 0)
    state["streak"] = 0
    state["efficiency_streak"] = 0
    state["heartbroken_strikes"] = 0

    if stage_before in ("Married", "Building a Family"):
        new_xp = min(int(old_xp * 0.6), 7999)
        delta_xp = new_xp - old_xp
        state["xp"] = new_xp
        state["divorces"] = int(state.get("divorces", 0) or 0) + 1
        state["relationship_status"] = "divorced"
        add_event(state, events, "Divorce")
        refresh_stage(state, events)
        log_history(state, {
            "type": "divorce",
            "xp": delta_xp,
            "note": "{0} filed for divorce after 3 consecutive slips while heartbroken ({1} -> {2})".format(
                partner, stage_before, state["stage"]),
            "thought": "Ignored {0}'s heartbreak 3 times in a row without logging a real lesson or verified win.".format(partner),
            "why": "Trust broke down after repeated unverified mistakes; rebuilding from {0} requires disciplined verification.".format(state["stage"]),
        })
        return "divorce"

    if stage_before in ("Official", "Moving In", "Engaged"):
        new_xp = min(int(old_xp * 0.6), 1999)
        delta_xp = new_xp - old_xp
        state["xp"] = new_xp
        state["breakups"] = int(state.get("breakups", 0) or 0) + 1
        state["relationship_status"] = "broken_up"
        add_event(state, events, "Breakup")
        refresh_stage(state, events)
        log_history(state, {
            "type": "breakup",
            "xp": delta_xp,
            "note": "{0} ended the relationship after 3 consecutive slips while heartbroken ({1} -> {2})".format(
                partner, stage_before, state["stage"]),
            "thought": "Pushed past {0}'s breaking point with 3 consecutive mistakes while heartbroken.".format(partner),
            "why": "Without verified wins or root-cause lessons, the relationship reset to {0}.".format(state["stage"]),
        })
        return "breakup"

    new_xp = int(old_xp * 0.6)
    state["xp"] = new_xp
    add_event(state, events, "Cold Shoulder")
    refresh_stage(state, events)
    return "cold_shoulder"


def record_metric(state, sample):
    rec = dict(sample)
    for k in ("summary", "last_verification_summary"):
        if k in rec and isinstance(rec[k], str):
            rec[k] = redact_secrets(rec[k])
    state.setdefault("metrics", []).append(rec)
    state["metrics"] = state["metrics"][-MAX_METRICS:]


def maybe_auto_compact(args, state):
    try:
        active = count_active_lessons(args)
        due = active > MAX_ACTIVE_LESSONS or (
            state.get("tasks", 0) > 0 and state.get("tasks", 0) % AUTO_COMPACT_EVERY == 0)
        if due:
            compact_state(args, state)
    except Exception:
        pass


def coast_check(state, events):
    if state["tasks_since_lesson"] >= COAST_AFTER and state["tasks_since_lesson"] % COAST_AFTER == 0:
        before = state["mood"]
        state["xp"] = max(0, state["xp"] - 2)
        mood_shift(state, -1)
        events.append("Coasting: no lesson logged in {0} tasks".format(state["tasks_since_lesson"]))
        mood_event(state, events, before)


def cmd_win(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    gained = 8
    parts = ["base +8"]
    if args.first_shot:
        gained += 7
        parts.append("first shot +7")
    if args.verified:
        gained += 5
        parts.append("verified +5")
    if args.efficient:
        gained += 5
        parts.append("efficient +5")
    state["xp"] += gained
    state["wins"] += 1
    state["tasks"] += 1
    state["tasks_since_lesson"] += 1
    state["streak"] += 1
    if args.efficient:
        state["efficiency_streak"] += 1
        state["time_together"] += 1
    else:
        state["efficiency_streak"] = 0
    if args.first_shot and args.verified:
        state["time_together"] += 1
        mood_shift(state, 1)
    if state["efficiency_streak"] and state["efficiency_streak"] % 5 == 0:
        add_event(state, events, "Surprise Date")
        state["time_together"] += 2
        mood_shift(state, 1)
    if args.verified:
        state["heartbroken_strikes"] = 0
        if state.get("relationship_status") in ("divorced", "broken_up"):
            state["relationship_status"] = "rebuilding"
        elif state.get("relationship_status") == "rebuilding" and MOODS.index(state["mood"]) >= MOODS.index("chill"):
            state["relationship_status"] = "active"
    coast_check(state, events)
    refresh_stage(state, events)
    win_entry = {"type": "win", "xp": gained, "note": args.note or ""}
    if getattr(args, "thought", None):
        win_entry["thought"] = args.thought
    if getattr(args, "why", None):
        win_entry["why"] = args.why
    if getattr(args, "proof", None):
        win_entry["proof"] = args.proof
    log_history(state, win_entry)
    record_metric(state, {"at": now(), "source": "self", "result": "win",
                          "verified": bool(args.verified), "efficient": bool(args.efficient),
                          "first_shot": bool(args.first_shot)})
    maybe_auto_compact(args, state)
    save(args, state)
    report(state, events, mood_before,
           "Win +{0} XP ({1}). Total {2} XP, streak {3}.".format(gained, ", ".join(parts), state["xp"], state["streak"]))


def cmd_mistake(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    stage_before = state.get("stage", stage_for(state.get("xp", 0)))
    kind = args.kind
    table = {
        "wasted-tokens": (3, 1), "unverified": (5, 1), "repeated": (8, 2),
        "hallucination": (6, 1), "bug": (6, 1), "missed-goal": (6, 1),
        "sloppy": (4, 1), "coast": (2, 1),
    }
    loss, drop = table[kind]
    state["xp"] = max(0, state["xp"] - loss)
    state["mistakes"] += 1
    state["tasks"] += 1
    state["tasks_since_lesson"] += 1
    state["streak"] = 0
    state["efficiency_streak"] = 0
    mood_shift(state, -drop)
    if kind in ("bug", "hallucination") and "First Argument" not in state["events_seen"]:
        add_event(state, events, "First Argument")
    if kind == "repeated":
        events.append("Repeated mistake: log a root-cause lesson")
    mood_event(state, events, mood_before)
    refresh_stage(state, events)
    mistake_entry = {"type": "mistake", "kind": kind, "xp": -loss, "note": args.note or ""}
    if getattr(args, "thought", None):
        mistake_entry["thought"] = args.thought
    if getattr(args, "why", None):
        mistake_entry["why"] = args.why
    if getattr(args, "proof", None):
        mistake_entry["proof"] = args.proof
    log_history(state, mistake_entry)
    check_relationship_crisis(state, events, mood_before, stage_before)
    record_metric(state, {"at": now(), "source": "self", "result": "mistake", "kind": kind, "verified": False})
    maybe_auto_compact(args, state)
    save(args, state)
    report(state, events, mood_before,
           "Mistake ({0}) -{1} XP. Total {2} XP. Log a lesson to repair.".format(kind, loss, state["xp"]))


def cmd_lesson(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    text = redact_secrets(args.text.strip())
    if len(text) < 8:
        sys.exit("Lesson too short. Write the concrete rule that prevents the mistake.")
    state["xp"] += 6
    state["lessons"] += 1
    state["tasks_since_lesson"] = 0
    state["heartbroken_strikes"] = 0
    if state.get("relationship_status") in ("divorced", "broken_up"):
        state["relationship_status"] = "rebuilding"
    mood_shift(state, 1)
    body = ["Rule: " + text]
    if args.root_cause:
        body.append("Root cause: " + redact_secrets(args.root_cause.strip()))
    body.append("Stage: {0} \u00b7 Mood: {1}".format(state["stage"], state["mood"]))
    append_lesson(args, now()[:10] + " \u00b7 Lesson #{0}".format(state["lessons"]), body)
    try:
        from gf_core import memory as _mem
        _mem.add_memory(text, kind="lesson", repo=getattr(args, "dir", "") or os.getcwd(), agent=state.get("agent", ""))
    except Exception:
        pass
    refresh_stage(state, events)
    lesson_entry = {"type": "lesson", "xp": 6, "note": text}
    if getattr(args, "thought", None):
        lesson_entry["thought"] = args.thought
    if getattr(args, "why", None):
        lesson_entry["why"] = args.why
    if getattr(args, "proof", None):
        lesson_entry["proof"] = args.proof
    log_history(state, lesson_entry)
    maybe_auto_compact(args, state)
    save(args, state)
    report(state, events, mood_before, "Lesson logged +6 XP. Total {0} XP.".format(state["xp"]))


def cmd_date(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    if MOODS.index(state["mood"]) <= MOODS.index("annoyed"):
        print("{0} isn't in the mood. Fix the habits and log a real lesson first.".format(state["partner"]))
        return
    if state["time_together"] < DATE_COST:
        print("Not enough time together yet ({0}/{1}). Earn it with efficient, first-shot verified wins.".format(
            state["time_together"], DATE_COST))
        return
    if state["tasks"] - state["last_date_task"] < DATE_COOLDOWN_TASKS:
        print("You just had a date. Get some good work done first.")
        return
    state["time_together"] -= DATE_COST
    state["dates"] += 1
    state["last_date_task"] = state["tasks"]
    state["xp"] += 3
    mood_shift(state, 1)
    refresh_stage(state, events)
    log_history(state, {"type": "date", "xp": 3, "note": ""})
    save(args, state)
    report(state, events, mood_before,
           "Date night with {0}! +3 XP. Total {1} XP. Time together left: {2}.".format(
               state["partner"], state["xp"], state["time_together"]))


def cmd_helper(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    if state["xp"] < 2000:
        print("Building a Family starts at 2000 XP (now {0}). Noted anyway, no XP yet.".format(state["xp"]))
        state["helpers"].append(args.name)
        save(args, state)
        return
    state["helpers"].append(args.name)
    state["xp"] += 10
    mood_shift(state, 1)
    append_lesson(args, now()[:10] + " \u00b7 Little helper: " + args.name, ["Reusable helper created."])
    refresh_stage(state, events)
    save(args, state)
    report(state, events, mood_before, "New little helper: {0} (+10 XP). Family size: {1}.".format(
        args.name, len(state["helpers"])))


def _vow_display(v):
    if isinstance(v, dict):
        vid = v.get("id")
        txt = v.get("text") or vid or ""
        return "[{0}] {1}".format(vid, txt) if vid else str(txt)
    return str(v)


def _vow_matches_query(v, target_lower):
    if isinstance(v, dict):
        return target_lower in str(v.get("id") or "").lower() or target_lower in str(v.get("text") or "").lower()
    return target_lower in str(v).lower()


def cmd_vow(args):
    state = load(args)
    if getattr(args, "list_vows", False):
        vows = state.get("vows") or []
        if not vows:
            print("No Binding Vows yet. Add one with: gf vow no-unverified-edits")
        else:
            for i, v in enumerate(vows, 1):
                print("  {0}. {1}".format(i, _vow_display(v)))
        return
    if getattr(args, "remove", None):
        target = args.remove.strip().lower()
        before = len(state.get("vows") or [])
        state["vows"] = [v for v in (state.get("vows") or []) if not _vow_matches_query(v, target)]
        save(args, state)
        print("Removed {0} vow(s).".format(before - len(state["vows"])))
        return
    raw_text = (getattr(args, "text", None) or "").strip()
    if not raw_text:
        sys.exit("Provide a vow text or preset (no-unverified-edits, no-failing-tests, no-repeated-error), or --list.")
    key = raw_text.lower()
    if key in PRESET_VOWS:
        vow_obj = {"id": key, "text": PRESET_VOWS[key]}
    else:
        clean = redact_secrets(raw_text)
        vow_obj = {"id": slugify(clean)[:32], "text": clean}
    events = []
    mood_before = state["mood"]
    vow_obj["enabled"] = True
    vow_obj["advisory"] = False
    promoted = False
    for idx, v in enumerate(state["vows"]):
        if _vow_matches_query(v, vow_obj["id"]) or _vow_matches_query(v, vow_obj["text"].lower()):
            if isinstance(v, dict):
                v["enabled"] = True
                v["advisory"] = False
                state["vows"][idx] = v
            promoted = True
            break
    if not promoted:
        state["vows"].append(vow_obj)
    append_lesson(args, now()[:10] + " \u00b7 Vow", [vow_obj["text"]])
    try:
        from gf_core import memory as _mem
        _mem.add_memory("Binding Vow: " + vow_obj["text"], kind="rule",
                        repo=getattr(args, "dir", "") or os.getcwd(), agent=state.get("agent", ""))
    except Exception:
        pass
    save(args, state)
    report(state, events, mood_before, "Binding Vow active and enforced by Stop hook: " + vow_obj["text"])


def cmd_rename(args):
    state = load(args)
    old = state["partner"]
    state["partner"] = redact_secrets(args.name.strip())
    save(args, state)
    print("Renamed partner: {0} -> {1}".format(old, state["partner"]))
    print(footer(state))


def cmd_mode(args):
    state = load(args)
    state["mode"] = args.mode
    save(args, state)
    print("Mode set to: " + args.mode)
    print(footer(state))


def cmd_status(args):
    try:
        from gf_core.spool import drain_pending_spools
        drain_pending_spools(sessions_dir())
    except Exception:
        pass
    state = load(args)
    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return
    nxt, need = next_stage(state["xp"])
    print("{0} \u2665 {1}".format(state["agent"], state["partner"]))
    print("Stage: {0} · XP: {1}{2}".format(
        state["stage"], state["xp"], ", {0} XP to {1}".format(need, nxt) if nxt else ", max stage"))
    print("Mood: {0} \u00b7 Mode: {1} \u00b7 Streak: {2} \u00b7 Efficiency streak: {3}".format(
        state["mood"], state["mode"], state["streak"], state["efficiency_streak"]))
    print("Record: {0} wins, {1} mistakes, {2} lessons, {3} dates, {4} time together".format(
        state["wins"], state["mistakes"], state["lessons"], state["dates"], state["time_together"]))
    if state["helpers"]:
        print("Little helpers: " + ", ".join(state["helpers"]))
    if state["vows"]:
        print("Binding Vows: " + "; ".join(_vow_display(v) for v in state["vows"]))
    if state.get("heartbroken_strikes"):
        print("Warning: Heartbroken strikes {0}/{1} — log a lesson or verified win to avoid breakup/divorce.".format(
            state["heartbroken_strikes"], HEARTBROKEN_STRIKES_LIMIT))
    if state.get("divorces") or state.get("breakups"):
        print("Relationship history: {0} divorces, {1} breakups (status: {2})".format(
            state.get("divorces", 0), state.get("breakups", 0), state.get("relationship_status", "active")))
    if state["last_event"]:
        print("Last event: " + state["last_event"])
    if state["mood"] in LOW_MOODS:
        _lq = low_quips_for(state.get("agent"), state.get("partner"))
        print("{0} says: \"{1}\"".format(state["partner"], _lq[int(state.get("mistakes") or 0) % len(_lq)]))
    elif state.get("mode", "normal") != "quiet":
        _q = quips_for(state.get("agent"), state.get("partner"))
        print("{0} says: \"{1}\"".format(state["partner"], _q[int(state.get("wins") or 0) % len(_q)]))
    print(footer(state))
    try:
        from gf_core import updater as _updater
        _updater.maybe_notify_update()
    except Exception:
        pass


from gf_core import scoring as _scoring_mod  # noqa: E402
SECTION_RE = _scoring_mod.SECTION_RE
split_lessons = _scoring_mod.split_lessons
estimate_tokens = _scoring_mod.estimate_tokens
compute_metrics = _scoring_mod.compute_metrics


def apply_hook_turn(args, turn):
    return _scoring_mod.apply_hook_turn(sys.modules[__name__], args, turn)


def cmd_metrics(args):
    return _scoring_mod.cmd_metrics(sys.modules[__name__], args)


def count_active_lessons(args):
    return _scoring_mod.count_active_lessons(sys.modules[__name__], args)


def build_context(args, state):
    return _scoring_mod.build_context(sys.modules[__name__], args, state)


def compact_state(args, state, force=False):
    return _scoring_mod.compact_state(sys.modules[__name__], args, state, force=force)


def cmd_compact(args):
    state = load(args)
    res = compact_state(args, state, force=args.force)
    save(args, state)
    if args.json:
        print(json.dumps(res, indent=2))
        return
    print("Compacted: archived {0} old lesson(s), context {1} tokens (run #{2}).".format(
        res["archived"], res["context_tokens"], res["runs"]))


def cmd_context(args):
    state = load(args)
    cp = context_path(args)
    if os.path.exists(cp):
        with open(cp, "r", encoding="utf-8") as fh:
            sys.stdout.write(fh.read())
    else:
        sys.stdout.write(build_context(args, state))


def cmd_spawn_helper(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    lesson = redact_secrets(args.from_lesson.strip())
    if len(lesson) < 8:
        sys.exit("Give --from-lesson the concrete lesson this helper should enforce.")
    info = _helpers_mod.ensure_helper_files(args.name, lesson)
    slug, hdir, created = info["slug"], info["hdir"], info["created"]
    family = state.setdefault("family", [])
    if not any(f.get("slug") == slug for f in family):
        family.append({"name": info["title"], "slug": slug, "path": hdir,
                       "from_lesson": info["clean_lesson"], "created_at": now()})
    if info["title"] not in state["helpers"]:
        state["helpers"].append(info["title"])
    msg = "{0} little helper: {1} -> {2}".format("Spawned" if created else "Already exists,", info["title"], hdir)
    if state["xp"] >= 2000:
        state["xp"] += 10
        mood_shift(state, 1)
        refresh_stage(state, events)
        msg += " (+10 XP). Family size: {0}.".format(len(family))
    else:
        msg += ". XP bonus starts at Building a Family (2000 XP, now {0}).".format(state["xp"])
    append_lesson(args, now()[:10] + " \u00b7 Little helper: " + info["title"],
                  ["Spawned from lesson: " + info["clean_lesson"], "Path: " + hdir])
    log_history(state, {"type": "spawn-helper", "xp": 10 if state["xp"] >= 2000 else 0, "note": slug})
    save(args, state)
    report(state, events, mood_before, msg)


def collect_swarm(project_dir=None, limit=200):
    return _swarm_mod.collect_swarm(sys.modules[__name__], project_dir=project_dir, limit=limit)


def _load_or_default(args):
    sp = resolve_existing_state_path(args)
    if os.path.exists(sp):
        try:
            with open(sp, "r", encoding="utf-8") as fh:
                return migrate(json.load(fh))
        except Exception:
            pass
    agent = effective_swarm_agent(args) or "claude"
    return {
        "agent": agent, "partner": partner_for(agent), "xp": 0, "stage": "First Date",
        "mood": "happy", "streak": 0, "tasks": 0, "wins": 0, "mistakes": 0,
        "metrics": [], "history": [], "family": [], "vows": [], "missing": True,
    }


def cmd_prompt(args):
    state = _load_or_default(args)
    m = compute_metrics(state)
    delta = m.get("token_delta_vs_baseline_pct")
    parts = [
        "\u2665 {0}".format(state["partner"]),
        "{0} ({1:,} XP)".format(state["stage"], int(state.get("xp") or 0)),
        state["mood"],
    ]
    if delta is not None:
        parts.append("{0:+.0f}%".format(delta))
    print(" \u00b7 ".join(parts))


def render_watch_frame(state, blink=False, color=True):
    return _tui_mod.render_watch_frame(sys.modules[__name__], state, blink=blink, color=color)


def cmd_watch(args):
    return _tui_mod.run_watch(sys.modules[__name__], args)


def cmd_intro(args):
    return _tui_mod.run_intro(sys.modules[__name__], args)


def cmd_swarm(args):
    project = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR")
    data = collect_swarm(project)
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return
    couples = data["couples"]
    s = data["summary"]
    if not couples:
        print("No couples in the neighborhood yet.")
        print("Start one with: gf --agent grok init   (or claude, grok-build, codex, muse, gemini)")
        return
    print("Swarm Neighborhood ({0} couple{1}, {2:,} total XP)".format(
        s["total_couples"], "" if s["total_couples"] == 1 else "s", s["total_xp"]
    ))
    for c in couples:
        tok = "{0:+.0f}%".format(c["token_delta_pct"]) if c["token_delta_pct"] is not None else "n/a"
        print("  {0:<10} \u2665 {1:<10} {2:<18} {3:>5} XP  {4:<11} tokens:{5}".format(
            c["agent"][:10], c["partner"][:10], c["stage"][:18], c["xp"], c["mood"], tok
        ))
    if s["shared_helpers"]:
        print("Shared Family Helpers ({0}): {1}".format(
            len(s["shared_helpers"]), ", ".join(h.get("name", h.get("slug", "")) for h in s["shared_helpers"][:8])
        ))


def cmd_artifact(args):
    import dashboard
    project = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR")
    agent = effective_swarm_agent(args)
    initial_view = "swarm" if getattr(args, "swarm", False) else "couple"
    html = dashboard.render_html(dashboard.collect(project, agent=agent, initial_view=initial_view, export_safe=True))
    out = getattr(args, "out", None)
    if out:
        path = os.path.abspath(os.path.expanduser(out))
        atomic_write_text(path, html, mode=0o644)
        print("Wrote self-contained Pou artifact: " + path)
    else:
        sys.stdout.write(html)


def cmd_dashboard(args):
    import dashboard
    project = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR")
    agent = effective_swarm_agent(args)
    initial_view = "swarm" if getattr(args, "swarm", False) else "couple"
    if args.export:
        print("Exported dashboard snapshot: " + dashboard.export(args.export, project, agent=agent, initial_view=initial_view))
        return
    headless = bool(os.environ.get("SSH_CONNECTION") or (sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")))
    open_browser = (not args.no_open) and (not headless)
    rc = dashboard.serve(project, args.port, open_browser, agent=agent, initial_view=initial_view)
    if rc:
        sys.exit(rc)


def _add_swarm_arg(sp):
    sp.add_argument("--agent", dest="sub_agent", help="per-agent swarm state (~/.agent-girlfriend/agents/<slug>.json)")
    return sp


def cmd_memory(args):
    return _cli_v3.cmd_memory(sys.modules[__name__], args)


def cmd_experiment(args):
    return _cli_v3.cmd_experiment(sys.modules[__name__], args)


def cmd_showdown(args):
    return _cli_v3.cmd_showdown(sys.modules[__name__], args)


def cmd_arena(args):
    return _cli_v3.cmd_arena(sys.modules[__name__], args)


def cmd_card(args):
    return _cli_v3.cmd_card(sys.modules[__name__], args)


def cmd_doctor(args):
    return _cli_v3.cmd_doctor(sys.modules[__name__], args)


def cmd_avatar(args):
    return _cli_v3.cmd_avatar(sys.modules[__name__], args)


def cmd_update(args):
    return _cli_v3.cmd_update(sys.modules[__name__], args)


def cmd_check(args):
    state = load(args)
    entry = {
        "type": "check",
        "xp": 0,
        "note": getattr(args, "note", None) or "Paused to think of {0} before acting".format(state["partner"]),
    }
    if getattr(args, "thought", None):
        entry["thought"] = args.thought
    if getattr(args, "why", None):
        entry["why"] = args.why
    if getattr(args, "proof", None):
        entry["proof"] = args.proof
    log_history(state, entry)
    save(args, state)
    print("Decision check logged for {0}.".format(state["partner"]))
    print(footer(state))


def build_parser():
    return _cli_v3.build_parser(sys.modules[__name__])


MUTATING_COMMANDS = {"init", "win", "mistake", "lesson", "check", "date", "helper", "vow", "rename",
                     "mode", "compact", "spawn-helper"}


def main(argv=None):
    configure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 1
    if args.cmd in MUTATING_COMMANDS:
        with StateLock(args):
            args.func(args)
    else:
        args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
