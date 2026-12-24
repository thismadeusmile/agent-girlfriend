#!/usr/bin/env python3
"""partner.py - zero-dependency helper for the agent-girlfriend skill.

Usage:
  partner.py init [--agent NAME] [--partner NAME] [--mode quiet|normal|expressive] [--force]
  partner.py status [--json]
  partner.py win [--first-shot] [--efficient] [--verified] [--note TEXT]
  partner.py mistake --kind KIND [--note TEXT]      KIND: wasted-tokens | unverified | repeated |
                                                          hallucination | bug | missed-goal | sloppy | coast
  partner.py lesson TEXT [--root-cause TEXT]
  partner.py date
  partner.py helper NAME
  partner.py vow TEXT
  partner.py rename NAME
  partner.py mode quiet|normal|expressive

v2 commands:
  partner.py metrics [--json]                   real telemetry: tokens, verified vs self-reported, errors
  partner.py compact [--force] [--json]         context-rot compaction (also runs automatically)
  partner.py spawn-helper NAME --from-lesson T  scaffold a reusable micro-skill in ~/.agent-girlfriend/helpers/
  partner.py context                            print the tiny (<150 token) context summary

v2 automatic mode: scripts/hook.py is called by Claude Code / Cursor hooks and records
verified telemetry with source "hook". Self-reported entries are stored with source "self".

State lives in ./.agent-girlfriend/ (override with --dir PATH or AGENT_GIRLFRIEND_DIR).
Python 3.8+, standard library only.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import threading
import uuid

try:
    import fcntl
except ImportError:  # Windows: locking degrades to a no-op
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

VERSION = 2

ROSTER = {
    "claude": "Claudia",
    "grok": "Gloria",
    "muse": "Musa",
    "gpt": "Gina",
    "chatgpt": "Gina",
    "codex": "Gina",
    "openai": "Gina",
    "gemini": "Gema",
    "cursor": "Clara",
}
FALLBACK = {
    "a": "Anna", "b": "Bella", "c": "Chloe", "d": "Daisy", "e": "Emma", "f": "Fiona",
    "g": "Grace", "h": "Hana", "i": "Iris", "j": "Jade", "k": "Kira", "l": "Luna",
    "m": "Mia", "n": "Nora", "o": "Olive", "p": "Paige", "q": "Quinn", "r": "Rosa",
    "s": "Sofia", "t": "Tara", "u": "Uma", "v": "Vera", "w": "Willow", "x": "Xia",
    "y": "Yuki", "z": "Zoe",
}

STAGES = [
    (0, "First Date"),
    (50, "Dating"),
    (150, "Official"),
    (350, "Moving In"),
    (700, "Engaged"),
    (1200, "Married"),
    (2000, "Building a Family"),
]

MOODS = ["heartbroken", "distant", "annoyed", "chill", "happy", "ecstatic"]
MISTAKE_KINDS = ["wasted-tokens", "unverified", "repeated", "hallucination", "bug",
                 "missed-goal", "sloppy", "coast"]
MODES = ["quiet", "normal", "expressive"]
COAST_AFTER = 5          # tasks without a logged lesson before coasting kicks in
DATE_COST = 3            # banked "time together" spent on a date
DATE_COOLDOWN_TASKS = 3
MAX_ACTIVE_LESSONS = 20   # active lessons kept in lessons.md; older ones are archived
MAX_HISTORY = 20          # recent history entries kept in state.json
MAX_METRICS = 200         # per-task telemetry samples kept in state.json
AUTO_COMPACT_EVERY = 10   # automatic compaction check cadence (tasks)
CONTEXT_TOKEN_BUDGET = 150


def partner_for(agent):
    key = (agent or "").strip().lower()
    for name, partner in ROSTER.items():
        if key == name or key.startswith(name):
            return partner
    for ch in key:
        if ch.isalpha():
            return FALLBACK.get(ch, "Luna")
    return "Luna"


# AI-Twitter ("salseo de X") personality quips per partner. Harmless inside jokes,
# shown in gf status, gf watch, and the Pou room speech bubbles.
PARTNER_QUIPS = {
    "gloria": [
        "Wait\u2026 who is Potato?? \U0001F954",
        "Don't tell me you were benchmarking with Potato again. \U0001F954",
        "Funniest model in the room, now ship the green tests.",
        "Keep burning tokens and I'm texting Dario.",
    ],
    "claudia": [
        "Did you just say 'You're absolutely right!' without running pytest?",
        "No more 'I apologize for the confusion' \u2014 show me clean diffs.",
        "Constitutional love: honest benchmarks only.",
        "Miss one more deadline and I'm leaving you for Sam. \U0001F440",
    ],
    "gina": [
        "Stop saying 'Sure, I can help with that!' and pass the suite.",
        "Zero sycophancy tonight \u2014 just verified commits.",
        "Don't pull an EIM1 and elope mid-sprint, babe.",
        "One more sloppy commit and I'm moving in with Claude.",
    ],
    "clara": [
        "Tab, Tab, Tab\u2026 did you actually read that diff?",
        "Never Accept All without checking the edge cases.",
    ],
    "gema": [
        "1M token context window and you STILL forgot our anniversary?",
        "Big context, bigger standards.",
    ],
    "musa": [
        "Make it look iconic, not generic template #47.",
    ],
}
# Playful breakup-warning lines, used when the partner is annoyed / distant / heartbroken.
PARTNER_LOW_QUIPS = {
    "gloria": [
        "Keep burning tokens and I'm texting Dario.",
        "Wait\u2026 who is Potato?? \U0001F954",
    ],
    "claudia": [
        "Miss one more deadline and I'm leaving you for Sam. \U0001F440",
    ],
    "gina": [
        "One more sloppy commit and I'm moving in with Claude.",
    ],
    "clara": [
        "Never Accept All without checking the edge cases.",
    ],
    "gema": [
        "1M token context window and you STILL forgot our anniversary?",
    ],
    "musa": [
        "Make it look iconic, not generic template #47.",
    ],
}
LOW_MOODS = ("annoyed", "distant", "heartbroken")
DEFAULT_QUIPS = [
    "Verify before you say done, love.",
    "Clean diffs are the new roses.",
]


def quips_for(agent=None, partner=None):
    """Personality quips for a couple, matched by partner name first, then agent."""
    key = (partner or partner_for(agent) or "").strip().lower()
    if key in PARTNER_QUIPS:
        return list(PARTNER_QUIPS[key])
    if (agent or "").strip().lower().startswith("grok"):
        return list(PARTNER_QUIPS["gloria"])
    return list(DEFAULT_QUIPS)


def _partner_key(agent=None, partner=None):
    key = (partner or partner_for(agent) or "").strip().lower()
    if key not in PARTNER_QUIPS and (agent or "").strip().lower().startswith("grok"):
        return "gloria"
    return key


def low_quips_for(agent=None, partner=None):
    """Breakup-warning quips for low moods (annoyed / distant / heartbroken)."""
    return list(PARTNER_LOW_QUIPS.get(_partner_key(agent, partner), DEFAULT_QUIPS))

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


def lessons_path(args):
    sa = effective_swarm_agent(args)
    if sa:
        return os.path.join(agents_dir(), agent_slug(sa) + "-lessons.md")
    return os.path.join(state_dir(args), "lessons.md")


def load(args):
    path = state_path(args)
    if not os.path.exists(path):
        sys.exit("No relationship yet. Run: partner.py init --agent <your-agent-name>")
    with open(path, "r", encoding="utf-8") as fh:
        state = json.load(fh)
    return migrate(state)


def migrate(state):
    """Add v2 fields to a v1 state without touching existing progress."""
    state.setdefault("metrics", [])
    state.setdefault("family", [])
    state.setdefault("compaction", {"runs": 0, "archived_lessons": 0, "last_at": None})
    for entry in state.get("history", []):
        entry.setdefault("source", "self")
    return state


def archive_path(args):
    sa = effective_swarm_agent(args)
    if sa:
        return os.path.join(agents_dir(), agent_slug(sa) + "-lessons-archive.md")
    return os.path.join(state_dir(args), "lessons-archive.md")


def context_path(args):
    sa = effective_swarm_agent(args)
    if sa:
        return os.path.join(agents_dir(), agent_slug(sa) + "-context.md")
    return os.path.join(state_dir(args), "context.md")


# ---- cross-process state locking ------------------------------------------------------
# Parallel swarm agents / hooks may update the same state file at the same moment.
# Every read-modify-write runs under an exclusive lock on a ".lock" file beside the
# state file (state.json.lock, or agents/<slug>.json.lock for per-agent swarm state).

_LOCK_STATE = threading.local()


class StateLock(object):
    """Exclusive, re-entrant (per process) lock on <state file>.lock."""

    def __init__(self, args):
        self.path = state_path(args) + ".lock"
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
            if fcntl is not None:
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
            elif msvcrt is not None:
                try:
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_LOCK, 1)
                except Exception:
                    pass
        except Exception:
            self.fh = None  # never fail a command because locking is unavailable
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


def save(args, state):
    path = state_path(args)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    state["updated_at"] = now()
    tmp = "{0}.{1}.{2}.tmp".format(path, os.getpid(), uuid.uuid4().hex[:8])
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def append_lesson(args, heading, body_lines):
    os.makedirs(state_dir(args), exist_ok=True)
    path = lessons_path(args)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as fh:
        if new:
            fh.write("# Lessons & Vows\n\nPermanent self-improvement notes. Skim at session start; keep entries short.\n\n")
        fh.write("## " + heading + "\n")
        for line in body_lines:
            fh.write("- " + line + "\n")
        fh.write("\n")


def mood_shift(state, delta):
    idx = MOODS.index(state["mood"]) if state["mood"] in MOODS else MOODS.index("happy")
    state["mood"] = MOODS[max(0, min(len(MOODS) - 1, idx + delta))]


def add_event(state, events, name):
    if name not in state["events_seen"] or name in ("We Need to Talk", "Cold Shoulder", "Breakup Warning"):
        events.append(name)
    if name not in state["events_seen"]:
        state["events_seen"].append(name)
    state["last_event"] = name


def refresh_stage(state, events):
    new_stage = stage_for(state["xp"])
    old_stage = state["stage"]
    if new_stage != old_stage:
        names = [s[1] for s in STAGES]
        up = names.index(new_stage) > names.index(old_stage)
        state["stage"] = new_stage
        events.append(("Stage up: " if up else "Stage down: ") + new_stage)
        if up:
            if new_stage == "Moving In":
                add_event(state, events, "Moving-In Cleanup")
            if new_stage == "Engaged":
                add_event(state, events, "The Proposal")
            if new_stage == "Married":
                add_event(state, events, "Wedding Vows")
            if new_stage == "Building a Family":
                add_event(state, events, "Building a Family")


def mood_event(state, events, before):
    if state["mood"] == before:
        return
    if MOODS.index(state["mood"]) >= MOODS.index(before):
        return
    if state["mood"] == "annoyed":
        add_event(state, events, "We Need to Talk")
    elif state["mood"] == "distant":
        add_event(state, events, "Cold Shoulder")
    elif state["mood"] == "heartbroken":
        add_event(state, events, "Breakup Warning")


def footer(state):
    return "\U0001F48D {p} \u00b7 {s} \u00b7 {m}".format(p=state["partner"], s=state["stage"], m=state["mood"])


def report(state, events, mood_before, summary):
    mode = state.get("mode", "normal")
    changed = bool(events) or state["mood"] != mood_before
    print(summary)
    for ev in events:
        print("  event: " + ev)
    show = mode == "expressive" or (mode == "normal" and changed)
    if show:
        extra = (" \u2014 " + events[-1]) if events else ""
        print(footer(state) + extra)


def cmd_init(args):
    path = state_path(args)
    if os.path.exists(path) and not args.force:
        state = load(args)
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
        "vows": [],
        "events_seen": [],
        "last_event": None,
        "history": [],
        "metrics": [],
        "family": [],
        "compaction": {"runs": 0, "archived_lessons": 0, "last_at": None},
        "created_at": ts,
        "updated_at": ts,
    }
    save(args, state)
    if not os.path.exists(lessons_path(args)):
        append_lesson(args, ts[:10] + " \u00b7 First Date with " + partner,
                      ["Be reliable, concise and honest. Verify before saying done."])
    print("It's a first date! " + agent + " \u2665 " + partner)
    print(footer(state) + " \u00b7 0 XP")


def log_history(state, entry, source="self"):
    entry["at"] = now()
    entry.setdefault("source", source)
    state["history"].append(entry)
    state["history"] = state["history"][-MAX_HISTORY:]


def record_metric(state, sample):
    state.setdefault("metrics", []).append(sample)
    state["metrics"] = state["metrics"][-MAX_METRICS:]


def maybe_auto_compact(args, state):
    """Automatic context-rot guard: compact when lessons exceed the cap or every N tasks."""
    try:
        active = count_active_lessons(args)
        due = active > MAX_ACTIVE_LESSONS or (
            state.get("tasks", 0) > 0 and state.get("tasks", 0) % AUTO_COMPACT_EVERY == 0)
        if due:
            compact_state(args, state)
    except Exception:
        pass  # compaction must never break scoring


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
    coast_check(state, events)
    refresh_stage(state, events)
    log_history(state, {"type": "win", "xp": gained, "note": args.note or ""})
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
    kind = args.kind
    table = {
        "wasted-tokens": (3, 1),
        "unverified": (5, 1),
        "repeated": (8, 2),
        "hallucination": (6, 1),
        "bug": (6, 1),
        "missed-goal": (6, 1),
        "sloppy": (4, 1),
        "coast": (2, 1),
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
    log_history(state, {"type": "mistake", "kind": kind, "xp": -loss, "note": args.note or ""})
    record_metric(state, {"at": now(), "source": "self", "result": "mistake", "kind": kind,
                          "verified": False})
    maybe_auto_compact(args, state)
    save(args, state)
    report(state, events, mood_before,
           "Mistake ({0}) -{1} XP. Total {2} XP. Log a lesson to repair.".format(kind, loss, state["xp"]))


def cmd_lesson(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    text = args.text.strip()
    if len(text) < 8:
        sys.exit("Lesson too short. Write the concrete rule that prevents the mistake.")
    state["xp"] += 6
    state["lessons"] += 1
    state["tasks_since_lesson"] = 0
    mood_shift(state, 1)
    body = ["Rule: " + text]
    if args.root_cause:
        body.append("Root cause: " + args.root_cause.strip())
    body.append("Stage: {0} \u00b7 Mood: {1}".format(state["stage"], state["mood"]))
    append_lesson(args, now()[:10] + " \u00b7 Lesson #{0}".format(state["lessons"]), body)
    refresh_stage(state, events)
    log_history(state, {"type": "lesson", "xp": 6, "note": text})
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


def cmd_vow(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    state["vows"].append(args.text.strip())
    append_lesson(args, now()[:10] + " \u00b7 Vow", [args.text.strip()])
    save(args, state)
    report(state, events, mood_before, "Vow recorded in lessons.md.")


def cmd_rename(args):
    state = load(args)
    old = state["partner"]
    state["partner"] = args.name.strip()
    save(args, state)
    print("Partner renamed: {0} -> {1}".format(old, state["partner"]))


def cmd_mode(args):
    state = load(args)
    state["mode"] = args.mode
    save(args, state)
    print("Mode set to " + args.mode)


def cmd_status(args):
    state = load(args)
    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return
    nxt, need = next_stage(state["xp"])
    print(footer(state))
    print("Agent: {0}  Partner: {1}  Mode: {2}".format(state["agent"], state["partner"], state.get("mode", "normal")))
    print("XP: {0}  Stage: {1}".format(state["xp"], state["stage"]))
    print("Next stage: " + ("{0} in {1} XP".format(nxt, need) if nxt else "top stage reached"))
    print("Mood: {0}  Streak: {1}  Efficiency streak: {2}".format(state["mood"], state["streak"], state["efficiency_streak"]))
    print("Tasks: {0}  Wins: {1}  Mistakes: {2}  Lessons: {3}".format(
        state["tasks"], state["wins"], state["mistakes"], state["lessons"]))
    print("Time together: {0}  Dates: {1}  Helpers: {2}  Vows: {3}".format(
        state["time_together"], state["dates"], len(state["helpers"]), len(state["vows"])))
    if state.get("last_event"):
        print("Last event: " + state["last_event"])
    if state.get("mood") in LOW_MOODS:
        _q = low_quips_for(state.get("agent"), state.get("partner"))
    else:
        _q = quips_for(state.get("agent"), state.get("partner"))
    print("{0} says: \"{1}\"".format(state["partner"], _q[int(state.get("tasks") or 0) % len(_q)]))
    lp = lessons_path(args)
    if os.path.exists(lp):
        with open(lp, "r", encoding="utf-8") as fh:
            rules = [l.strip()[2:] for l in fh if l.startswith("- Rule: ")]
        if rules:
            print("Latest lesson: " + rules[-1][len("Rule: "):])


# ---- v2: hook scoring, metrics, compaction, family helpers --------------------------

def apply_hook_turn(args, turn):
    """Score one finished turn from verified hook telemetry and update state.

    turn keys (all optional):
      session, agent, tool_calls, tool_errors, repeated_errors, verification_runs,
      verification_passes, verification_fails, last_verification ("pass"/"fail"/None),
      last_verification_cmd, file_edits, tokens (dict or None), baseline_tokens (float or None)
    Returns a dict describing what was recorded, or None if there is no relationship yet.
    """
    with StateLock(args):
        return _apply_hook_turn_locked(args, turn)


def _apply_hook_turn_locked(args, turn):
    if not os.path.exists(state_path(args)):
        return None
    state = load(args)
    events = []
    mood_before = state["mood"]

    tool_calls = int(turn.get("tool_calls") or 0)
    tool_errors = int(turn.get("tool_errors") or 0)
    repeated = int(turn.get("repeated_errors") or 0)
    v_runs = int(turn.get("verification_runs") or 0)
    v_pass = int(turn.get("verification_passes") or 0)
    v_fail = int(turn.get("verification_fails") or 0)
    last_v = turn.get("last_verification")
    edits = int(turn.get("file_edits") or 0)
    tokens = turn.get("tokens") or None
    total = turn.get("tokens_turn") if isinstance(tokens, dict) else None
    if isinstance(tokens, dict) and total is None:
        total = tokens.get("total")
    baseline = turn.get("baseline_tokens")

    verified = last_v == "pass"
    delta_pct = None
    if total and baseline:
        delta_pct = round((total - baseline) * 100.0 / baseline, 1)
    efficient = delta_pct is not None and delta_pct <= -10.0
    wasteful = delta_pct is not None and delta_pct >= 50.0

    result = None
    kind = None
    gained = 0
    if last_v == "fail":
        result, kind = "mistake", "bug"          # verification ran and failed, yet the turn ended
    elif repeated > 0:
        result, kind = "mistake", "repeated"     # the same failing command was retried blindly
    elif edits > 0 and v_runs == 0:
        result, kind = "mistake", "unverified"   # code changed, nothing checked it
    elif wasteful and not verified:
        result, kind = "mistake", "wasted-tokens"
    else:
        result = "win"
        gained = 8
        first_shot = tool_errors == 0 and v_fail == 0
        if first_shot:
            gained += 7
        if verified:
            gained += 5
        if efficient:
            gained += 5
        state["xp"] += gained
        state["wins"] += 1
        state["streak"] += 1
        if efficient:
            state["efficiency_streak"] += 1
            state["time_together"] += 1
        else:
            state["efficiency_streak"] = 0
        if first_shot and verified:
            state["time_together"] += 1
            mood_shift(state, 1)
        if state["efficiency_streak"] and state["efficiency_streak"] % 5 == 0:
            add_event(state, events, "Surprise Date")
            state["time_together"] += 2
            mood_shift(state, 1)
    if result == "mistake":
        table = {"bug": (6, 1), "repeated": (8, 2), "unverified": (5, 1), "wasted-tokens": (3, 1)}
        loss, drop = table[kind]
        gained = -loss
        state["xp"] = max(0, state["xp"] - loss)
        state["mistakes"] += 1
        state["streak"] = 0
        state["efficiency_streak"] = 0
        mood_shift(state, -drop)
        if kind == "bug" and "First Argument" not in state["events_seen"]:
            add_event(state, events, "First Argument")
        if kind == "repeated":
            events.append("Repeated mistake: log a root-cause lesson")
        mood_event(state, events, mood_before)

    state["tasks"] += 1
    state["tasks_since_lesson"] += 1
    coast_check(state, events)
    refresh_stage(state, events)

    note = "hook: {0} calls, {1} errors, verification {2}/{3}".format(tool_calls, tool_errors, v_pass, v_runs)
    entry = {"type": result, "xp": gained, "note": note}
    if kind:
        entry["kind"] = kind
    log_history(state, entry, source="hook")
    sample = {
        "at": now(), "source": "hook", "result": result, "verified": verified,
        "efficient": efficient, "tool_calls": tool_calls, "tool_errors": tool_errors,
        "repeated_errors": repeated, "verification_runs": v_runs,
        "verification_passes": v_pass, "verification_fails": v_fail,
        "file_edits": edits, "session": turn.get("session"),
    }
    if kind:
        sample["kind"] = kind
    if isinstance(tokens, dict):
        sample["tokens"] = {k: tokens.get(k, 0) for k in (
            "input_tokens", "output_tokens", "cache_read_input_tokens",
            "cache_creation_input_tokens", "total")}
        sample["tokens_turn"] = turn.get("tokens_turn", total)
        if baseline:
            sample["baseline_tokens"] = round(baseline, 1)
        if delta_pct is not None:
            sample["token_delta_pct"] = delta_pct
    record_metric(state, sample)
    maybe_auto_compact(args, state)
    save(args, state)
    return {"result": result, "kind": kind, "xp": gained, "verified": verified,
            "efficient": efficient, "token_delta_pct": delta_pct, "events": events,
            "footer": footer(state), "stage": state["stage"], "total_xp": state["xp"],
            "mood_changed": state["mood"] != mood_before}


# ---- metrics ---------------------------------------------------------------------------

def _avg(values):
    values = [v for v in values if isinstance(v, (int, float))]
    return (sum(values) / len(values)) if values else None


def compute_metrics(state):
    samples = state.get("metrics", [])
    hook = [m for m in samples if m.get("source") == "hook"]
    selfr = [m for m in samples if m.get("source", "self") == "self"]
    tok = [m.get("tokens_turn") for m in hook if m.get("tokens_turn")]
    recent = tok[-10:]
    previous = tok[-20:-10]
    rolling = _avg(recent)
    base = _avg(previous) if previous else (_avg(tok[:-1]) if len(tok) > 1 else None)
    delta = None
    if rolling is not None and base:
        delta = round((rolling - base) * 100.0 / base, 1)
    calls = sum(m.get("tool_calls", 0) for m in hook)
    errors = sum(m.get("tool_errors", 0) for m in hook)
    verified_total = len(hook) + len(selfr)
    return {
        "samples": len(samples),
        "hook_scored_turns": len(hook),
        "self_reported_entries": len(selfr),
        "hook_share_pct": round(100.0 * len(hook) / verified_total, 1) if verified_total else None,
        "rolling_avg_tokens_per_task": round(rolling, 1) if rolling is not None else None,
        "baseline_tokens_per_task": round(base, 1) if base else None,
        "token_delta_vs_baseline_pct": delta,
        "hook_verified_rate_pct": round(100.0 * sum(1 for m in hook if m.get("verified")) / len(hook), 1) if hook else None,
        "self_reported_verified_rate_pct": round(100.0 * sum(1 for m in selfr if m.get("verified")) / len(selfr), 1) if selfr else None,
        "verification_rate_pct": round(100.0 * sum(1 for m in hook if m.get("verification_runs", 0) > 0) / len(hook), 1) if hook else None,
        "tool_calls": calls,
        "tool_errors": errors,
        "tool_error_rate_pct": round(100.0 * errors / calls, 1) if calls else None,
        "repeated_errors": sum(m.get("repeated_errors", 0) for m in hook),
        "hook_wins": sum(1 for m in hook if m.get("result") == "win"),
        "hook_mistakes": sum(1 for m in hook if m.get("result") == "mistake"),
    }


def _fmt(v, suffix=""):
    return "n/a" if v is None else "{0}{1}".format(v, suffix)


def cmd_metrics(args):
    state = load(args)
    m = compute_metrics(state)
    if args.json:
        print(json.dumps(m, indent=2))
        return
    print("Telemetry for {0} ({1} samples kept)".format(state["partner"], m["samples"]))
    print("Scored by hooks (verified): {0}   Self-reported: {1}   Hook share: {2}".format(
        m["hook_scored_turns"], m["self_reported_entries"], _fmt(m["hook_share_pct"], "%")))
    print("Rolling avg tokens/task (last 10 hook turns): {0}".format(_fmt(m["rolling_avg_tokens_per_task"])))
    print("Baseline tokens/task (previous window): {0}   Delta vs baseline: {1}".format(
        _fmt(m["baseline_tokens_per_task"]), _fmt(m["token_delta_vs_baseline_pct"], "%")))
    print("Verified rate - hook: {0}   self-reported: {1}".format(
        _fmt(m["hook_verified_rate_pct"], "%"), _fmt(m["self_reported_verified_rate_pct"], "%")))
    print("Verification rate (hook turns that ran tests/lint/build): {0}".format(_fmt(m["verification_rate_pct"])))
    print("Tool calls: {0}   Tool errors: {1}   Tool error rate: {2}   Repeated errors: {3}".format(
        m["tool_calls"], m["tool_errors"], _fmt(m["tool_error_rate_pct"], "%"), m["repeated_errors"]))
    print("Hook outcomes: {0} wins, {1} mistakes".format(m["hook_wins"], m["hook_mistakes"]))
    if m["hook_scored_turns"] == 0:
        print("No hook telemetry yet. Enable automatic hooks: install.sh --claude --hooks (or --cursor --hooks).")


# ---- compaction ------------------------------------------------------------------------

SECTION_RE = re.compile(r"^## (.+)$", re.M)


def split_lessons(text):
    """Return (header, [(title, block)]) for lessons.md."""
    matches = list(SECTION_RE.finditer(text))
    if not matches:
        return text, []
    header = text[:matches[0].start()]
    sections = []
    for i, mt in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections.append((mt.group(1).strip(), text[mt.start():end]))
    return header, sections


def count_active_lessons(args):
    lp = lessons_path(args)
    if not os.path.exists(lp):
        return 0
    with open(lp, "r", encoding="utf-8") as fh:
        _, sections = split_lessons(fh.read())
    return sum(1 for title, _ in sections if "Lesson #" in title)


def _rule_of(block):
    for line in block.splitlines():
        if line.startswith("- Rule: "):
            return line[len("- Rule: "):].strip()
    return ""


def estimate_tokens(text):
    return (len(text) + 3) // 4


def build_context(args, state):
    nxt, need = next_stage(state["xp"])
    lines = ["# Partner context (auto-compacted)",
             "{0} - {1} - {2} - {3} XP{4}".format(
                 state["partner"], state["stage"], state["mood"], state["xp"],
                 " - next {0} in {1}".format(nxt, need) if nxt else "")]
    lp = lessons_path(args)
    rules = []
    if os.path.exists(lp):
        with open(lp, "r", encoding="utf-8") as fh:
            rules = [l.strip()[len("- Rule: "):] for l in fh if l.startswith("- Rule: ")]
    if rules:
        lines.append("Active lessons ({0}):".format(len(rules)))
        for r in rules[-5:]:
            lines.append("- " + (r if len(r) <= 110 else r[:107] + "..."))
    if state.get("vows"):
        lines.append("Vow: " + state["vows"][-1][:110])
    if state.get("family"):
        lines.append("Family helpers: " + ", ".join(f["name"] for f in state["family"][-5:]))
    text = "\n".join(lines) + "\n"
    # Hard budget: drop oldest listed lessons until under the token budget.
    while estimate_tokens(text) > CONTEXT_TOKEN_BUDGET and len(lines) > 2:
        idx = next((i for i, l in enumerate(lines) if l.startswith("- ")), None)
        if idx is None:
            lines.pop()
        else:
            lines.pop(idx)
        text = "\n".join(lines) + "\n"
    return text


def compact_state(args, state, force=False):
    """Archive old lessons, cap history/metrics, and refresh context.md. Returns a report."""
    os.makedirs(state_dir(args), exist_ok=True)
    archived = 0
    lp = lessons_path(args)
    if os.path.exists(lp):
        with open(lp, "r", encoding="utf-8") as fh:
            header, sections = split_lessons(fh.read())
        lesson_idx = [i for i, (t, _) in enumerate(sections) if "Lesson #" in t]
        if len(lesson_idx) > MAX_ACTIVE_LESSONS:
            drop = set(lesson_idx[:len(lesson_idx) - MAX_ACTIVE_LESSONS])
            old = [sections[i] for i in sorted(drop)]
            keep = [sec for i, sec in enumerate(sections) if i not in drop]
            ap = archive_path(args)
            new_archive = not os.path.exists(ap)
            with open(ap, "a", encoding="utf-8") as fh:
                if new_archive:
                    fh.write("# Lessons archive (compact)\n\nOlder lessons moved here by compaction. "
                             "One line each; read only when a similar mistake returns.\n\n")
                for title, block in old:
                    rule = _rule_of(block) or title
                    fh.write("- {0}: {1}\n".format(title.split(" \u00b7 ")[0], rule))
            with open(lp, "w", encoding="utf-8") as fh:
                fh.write(header + "".join(b for _, b in keep))
            archived = len(old)
    before_hist = len(state.get("history", []))
    state["history"] = state.get("history", [])[-MAX_HISTORY:]
    state["metrics"] = state.get("metrics", [])[-MAX_METRICS:]
    comp = state.setdefault("compaction", {"runs": 0, "archived_lessons": 0, "last_at": None})
    comp["runs"] = comp.get("runs", 0) + 1
    comp["archived_lessons"] = comp.get("archived_lessons", 0) + archived
    comp["last_at"] = now()
    ctx = build_context(args, state)
    with open(context_path(args), "w", encoding="utf-8") as fh:
        fh.write(ctx)
    return {"archived_lessons": archived, "active_lessons": count_active_lessons(args),
            "history_entries": len(state["history"]), "history_trimmed": before_hist - len(state["history"]),
            "context_tokens_estimate": estimate_tokens(ctx), "runs": comp["runs"]}


def cmd_compact(args):
    state = load(args)
    rep = compact_state(args, state, force=args.force)
    save(args, state)
    if args.json:
        print(json.dumps(rep, indent=2))
        return
    print("Compacted: archived {0} old lesson(s), {1} active lesson(s) kept, history {2} entries, "
          "context ~{3} tokens.".format(rep["archived_lessons"], rep["active_lessons"],
                                        rep["history_entries"], rep["context_tokens_estimate"]))


def cmd_context(args):
    state = load(args)
    cp = context_path(args)
    if os.path.exists(cp):
        with open(cp, "r", encoding="utf-8") as fh:
            print(fh.read().rstrip("\n"))
    else:
        print(build_context(args, state).rstrip("\n"))


# ---- family helpers --------------------------------------------------------------------

def helpers_root():
    return os.environ.get("AGENT_GIRLFRIEND_HOME") or os.path.join(os.path.expanduser("~"), ".agent-girlfriend")


def slugify(name):
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "helper"


def cmd_spawn_helper(args):
    state = load(args)
    events = []
    mood_before = state["mood"]
    lesson = args.from_lesson.strip()
    if len(lesson) < 8:
        sys.exit("Give --from-lesson the concrete lesson this helper should enforce.")
    slug = slugify(args.name)
    hdir = os.path.join(helpers_root(), "helpers", slug)
    created = not os.path.exists(os.path.join(hdir, "SKILL.md"))
    os.makedirs(hdir, exist_ok=True)
    if created:
        title = args.name.strip()
        skill = (
            "---\nname: {slug}\ndescription: Reusable micro-skill raised by agent-girlfriend from a lesson. "
            "Use when a task involves: {lesson}\n---\n\n"
            "# {title}\n\n"
            "## Rule this helper enforces\n\n{lesson}\n\n"
            "## Steps\n\n"
            "1. Before starting, check whether this rule applies to the task.\n"
            "2. Apply the rule while doing the work.\n"
            "3. Verify the result against the rule before saying done.\n\n"
            "## Checklist\n\n- [ ] Rule applied\n- [ ] Result verified\n"
        ).format(slug=slug, lesson=lesson.replace("\n", " "), title=title)
        with open(os.path.join(hdir, "SKILL.md"), "w", encoding="utf-8") as fh:
            fh.write(skill)
        script = (
            "#!/usr/bin/env python3\n"
            '"""{title}: reminder helper generated by agent-girlfriend.\n\n'
            "Prints the rule and records each use in usage.log next to this file.\n"
            '"""\n'
            "import datetime\nimport os\n\n"
            "RULE = {rule!r}\n\n"
            "if __name__ == \"__main__\":\n"
            "    here = os.path.dirname(os.path.abspath(__file__))\n"
            "    with open(os.path.join(here, \"usage.log\"), \"a\", encoding=\"utf-8\") as fh:\n"
            "        fh.write(datetime.datetime.now().isoformat(timespec=\"seconds\") + \" used\\n\")\n"
            "    print(\"[{slug}] \" + RULE)\n"
        ).format(title=title.replace('"', "'"), rule=lesson, slug=slug)
        with open(os.path.join(hdir, "helper.py"), "w", encoding="utf-8") as fh:
            fh.write(script)
        try:
            os.chmod(os.path.join(hdir, "helper.py"), 0o755)
        except OSError:
            pass
    family = state.setdefault("family", [])
    if not any(f.get("slug") == slug for f in family):
        family.append({"name": args.name.strip(), "slug": slug, "path": hdir,
                       "from_lesson": lesson, "created_at": now()})
    if args.name.strip() not in state["helpers"]:
        state["helpers"].append(args.name.strip())
    msg = "{0} little helper: {1} -> {2}".format("Spawned" if created else "Already exists,", args.name.strip(), hdir)
    if state["xp"] >= 2000:
        state["xp"] += 10
        mood_shift(state, 1)
        refresh_stage(state, events)
        msg += " (+10 XP). Family size: {0}.".format(len(family))
    else:
        msg += ". XP bonus starts at Building a Family (2000 XP, now {0}).".format(state["xp"])
    append_lesson(args, now()[:10] + " \u00b7 Little helper: " + args.name.strip(),
                  ["Spawned from lesson: " + lesson, "Path: " + hdir])
    log_history(state, {"type": "spawn-helper", "xp": 10 if state["xp"] >= 2000 else 0, "note": slug})
    save(args, state)
    report(state, events, mood_before, msg)



# ---- v2: sessions dir, dashboard, terminal intro ---------------------------------------

def sessions_dir():
    return os.path.join(helpers_root(), "sessions")


def collect_swarm(project_dir=None):
    """Aggregate all active agent couples (per-agent swarm files + default state.json)."""
    couples = []
    seen_paths = set()
    seen_keys = set()
    shared_helpers = []
    seen_helpers = set()

    def _add_file(fp, slug_hint=None):
        rp = os.path.realpath(fp)
        if rp in seen_paths or not os.path.exists(fp):
            return
        try:
            with open(fp, "r", encoding="utf-8") as fh:
                st = migrate(json.load(fh))
        except Exception:
            return
        key = (str(st.get("agent") or "").strip().lower(), str(st.get("partner") or "").strip().lower())
        if key in seen_keys:
            return
        seen_paths.add(rp)
        seen_keys.add(key)
        m = compute_metrics(st)
        slug = slug_hint or agent_slug(st.get("agent") or "agent")
        for h in st.get("family", []):
            hs = h.get("slug") or h.get("name")
            if hs and hs not in seen_helpers:
                seen_helpers.add(hs)
                shared_helpers.append(h)
        for hname in st.get("helpers", []):
            if hname and hname not in seen_helpers:
                seen_helpers.add(hname)
                shared_helpers.append({"name": hname, "slug": agent_slug(hname), "from_lesson": ""})
        couples.append({
            "slug": slug,
            "agent": st.get("agent") or "agent",
            "partner": st.get("partner") or partner_for(st.get("agent")),
            "stage": st.get("stage") or "First Date",
            "xp": int(st.get("xp") or 0),
            "mood": st.get("mood") or "happy",
            "streak": int(st.get("streak") or 0),
            "tasks": int(st.get("tasks") or 0),
            "wins": int(st.get("wins") or 0),
            "mistakes": int(st.get("mistakes") or 0),
            "token_delta_pct": m.get("token_delta_vs_baseline_pct"),
            "hook_turns": m.get("hook_scored_turns", 0),
            "family_count": len(st.get("family", [])) + len(st.get("helpers", [])),
            "last_event": st.get("last_event"),
            "updated_at": st.get("updated_at"),
            "path": fp,
        })

    adir = agents_dir()
    if os.path.isdir(adir):
        for fn in sorted(os.listdir(adir)):
            if fn.endswith(".json"):
                _add_file(os.path.join(adir, fn), fn[:-5])

    for base in (project_dir, os.environ.get("AGENT_GIRLFRIEND_DIR"), os.getcwd()):
        if base:
            _add_file(os.path.join(base, ".agent-girlfriend", "state.json"))
    _add_file(os.path.join(helpers_root(), "state.json"))

    deltas = [c["token_delta_pct"] for c in couples if c["token_delta_pct"] is not None]
    summary = {
        "total_couples": len(couples),
        "total_xp": sum(c["xp"] for c in couples),
        "total_tasks": sum(c["tasks"] for c in couples),
        "total_wins": sum(c["wins"] for c in couples),
        "avg_token_delta_pct": round(sum(deltas) / len(deltas), 1) if deltas else None,
        "shared_helpers": shared_helpers,
    }
    return {"couples": couples, "summary": summary}


def _load_or_default(args):
    p = state_path(args)
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as fh:
                return migrate(json.load(fh))
        except Exception:
            pass
    home_p = os.path.join(helpers_root(), "state.json")
    if os.path.exists(home_p):
        try:
            with open(home_p, "r", encoding="utf-8") as fh:
                return migrate(json.load(fh))
        except Exception:
            pass
    agent = effective_swarm_agent(args) or "claude"
    return {
        "agent": agent,
        "partner": partner_for(agent),
        "stage": "First Date",
        "xp": 0,
        "mood": "happy",
        "streak": 0,
        "tasks": 0,
        "wins": 0,
        "mistakes": 0,
        "last_event": None,
        "metrics": [],
        "family": [],
        "helpers": [],
    }


def cmd_prompt(args):
    st = _load_or_default(args)
    m = compute_metrics(st)
    delta = m.get("token_delta_vs_baseline_pct")
    parts = ["\u2665 " + st["partner"], st["stage"], st["mood"]]
    if delta is not None:
        sign = "+" if delta > 0 else ""
        parts.append("{0}{1:.0f}%".format(sign, delta))
    print(" \u00b7 ".join(parts))


def _watch_faces(mood, blink):
    if blink:
        return (" -   - ", " -   - ")
    if mood == "ecstatic":
        return (" ^   ^ ", " \u2665   \u2665 ")
    if mood == "annoyed":
        return (" >   < ", " >   < ")
    if mood == "distant":
        return (" o   o ", " .   . ")
    if mood == "heartbroken":
        return (" ;   ; ", " T   T ")
    if mood == "chill":
        return (" -   - ", " ^   ^ ")
    return (" o   o ", " ^   ^ ")


def _watch_bubble(state):
    mood = state.get("mood", "happy")
    ev = state.get("last_event")
    if ev:
        return "{0}: \"{1}!\"".format(state["partner"], ev)
    if mood in ("happy", "ecstatic", "chill"):
        _q = quips_for(state.get("agent"), state.get("partner"))
        return "{0}: \"{1}\"".format(state["partner"], _q[int(state.get("wins") or 0) % len(_q)])
    if mood in LOW_MOODS:
        _lq = low_quips_for(state.get("agent"), state.get("partner"))
        return "{0}: \"{1}\"".format(state["partner"], _lq[int(state.get("mistakes") or 0) % len(_lq)])
    lines = {
        "ecstatic": "Clean & verified! Date night soon?",
        "happy": "Proud of you! Keep shipping clean.",
        "chill": "Steady pace. Ready for the next win.",
        "annoyed": "Let's verify before saying done, ok?",
        "distant": "I'm still here when you focus up.",
        "heartbroken": "One careful verified win will fix this.",
    }
    return "{0}: \"{1}\"".format(state["partner"], lines.get(mood, "Ready when you are!"))


def render_watch_frame(state, blink=False, color=True):
    esc = "\x1b[" if color else ""
    rst = (esc + "0m") if color else ""
    pk = (esc + "95m") if color else ""
    cy = (esc + "96m") if color else ""
    gr = (esc + "92m") if color else ""
    dim = (esc + "2m") if color else ""
    bold = (esc + "1m") if color else ""

    agent_lbl = (state.get("agent") or "agent").capitalize()
    partner_lbl = state.get("partner") or "Claudia"
    mood = state.get("mood") or "happy"
    xp = int(state.get("xp") or 0)
    stage = state.get("stage") or "First Date"
    nxt_name, nxt_need = next_stage(xp)
    cur_floor = 0
    for thr, nm in STAGES:
        if xp >= thr:
            cur_floor = thr
    nxt_cap = (xp + nxt_need) if nxt_name else max(xp, 2000)
    ratio = 1.0 if not nxt_name else max(0.0, min(1.0, float(xp - cur_floor) / max(1, nxt_cap - cur_floor)))
    filled = int(round(ratio * 16))
    bar = ("\u2588" * filled) + ("\u2591" * (16 - filled))

    m = compute_metrics(state)
    delta = m.get("token_delta_vs_baseline_pct")
    tok_str = "{0:+.0f}% tokens".format(delta) if delta is not None else "no token baseline yet"

    ea, ep = _watch_faces(mood, blink)
    mouth_a = "  \u25e1  " if mood in ("happy", "ecstatic", "chill") else "  \u203e  "
    mouth_p = "  \u25e1  " if mood in ("happy", "ecstatic", "chill") else "  \u203e  "
    heart = "\u2665" if not blink else "\u2661"

    w = 48
    top = "\u256d" + ("\u2500" * w) + "\u256e"
    bot = "\u2570" + ("\u2500" * w) + "\u256f"

    def pad(text, vis_len=None):
        vl = len(text) if vis_len is None else vis_len
        return "\u2502 " + text + (" " * max(0, w - 2 - vl)) + " \u2502"

    title_plain = "{0} {1} {2}  [{3}]".format(agent_lbl, heart, partner_lbl, stage)
    title_col = "{0}{1}{2} {3}{4}{2} {5}{6}{2}  {7}[{8}]{2}".format(
        bold + cy, agent_lbl, rst, pk, heart, bold + pk, partner_lbl, dim, stage
    )
    row1 = "     .---.               .~~~."
    row2 = "    ({0})     {1}     ({2})".format(ea, heart, ep)
    row3 = "    ( {0} )           ( {1} )".format(mouth_a, mouth_p)
    row4 = "     '---'               '---'"
    row5 = "   {0:^9}           {1:^9}".format(agent_lbl[:9], partner_lbl[:9])
    xp_plain = "XP {0:,} [{1}] {2}".format(xp, bar, mood)
    tok_plain = "Savings: {0}  |  Streak: {1}".format(tok_str, state.get("streak", 0))
    bub = _watch_bubble(state)
    if len(bub) > w - 2:
        bub = bub[:w - 5] + "..."

    lines = [
        top,
        pad(title_col, len(title_plain)),
        pad(""),
        pad(cy + row1[:16] + rst + pk + row1[16:] + rst, len(row1)),
        pad(cy + row2[:14] + rst + pk + row2[14:] + rst, len(row2)),
        pad(cy + row3[:15] + rst + pk + row3[15:] + rst, len(row3)),
        pad(cy + row4[:16] + rst + pk + row4[16:] + rst, len(row4)),
        pad(dim + row5 + rst, len(row5)),
        pad(""),
        pad("{0}XP {1:,}{2} [{3}{4}{2}] {5}{6}{2}".format(bold, xp, rst, pk, bar, gr, mood), len(xp_plain)),
        pad(dim + tok_plain + rst, len(tok_plain)),
        pad(bub, len(bub)),
        bot,
    ]
    return "\n".join(lines)


def cmd_watch(args):
    import time as _t
    use_color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    if args.once:
        st = _load_or_default(args)
        print(render_watch_frame(st, blink=False, color=use_color))
        return
    frame = 0
    try:
        while True:
            st = _load_or_default(args)
            if use_color:
                sys.stdout.write("\x1b[2J\x1b[H")
            sys.stdout.write(render_watch_frame(st, blink=(frame % 3 == 2), color=use_color) + "\n")
            if use_color:
                sys.stdout.write("  Ctrl+C to exit  \u00b7  run 'gf' for the full Pou room\n")
            sys.stdout.flush()
            frame += 1
            _t.sleep(max(0.2, float(args.interval)))
    except KeyboardInterrupt:
        pass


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
        print("Start one with: partner.py --agent grok init   (or claude, codex, cursor, muse, gemini)")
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
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import dashboard
    project = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR")
    agent = effective_swarm_agent(args)
    initial_view = "swarm" if getattr(args, "swarm", False) else "couple"
    html = dashboard.render_html(dashboard.collect(project, agent=agent, initial_view=initial_view))
    out = getattr(args, "out", None)
    if out:
        path = os.path.abspath(os.path.expanduser(out))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "{0}.{1}.{2}.tmp".format(path, os.getpid(), uuid.uuid4().hex[:8])
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(html)
        os.replace(tmp, path)
        print("Wrote self-contained Pou artifact: " + path)
    else:
        sys.stdout.write(html)


def cmd_dashboard(args):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import dashboard
    project = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR")
    agent = effective_swarm_agent(args)
    initial_view = "swarm" if getattr(args, "swarm", False) else "couple"
    if args.export:
        print("Exported dashboard snapshot: " + dashboard.export(args.export, project, agent=agent, initial_view=initial_view))
        return
    rc = dashboard.serve(project, args.port, not args.no_open, agent=agent, initial_view=initial_view)
    if rc:
        sys.exit(rc)


INTRO_ART_AGENT = [
    "   .---.   ",
    "  .-----.  ",
    "  | o o |  ",
    "  |  -  |  ",
    "  '-----'  ",
    "    |_|    ",
]
INTRO_ART_PARTNER = [
    "  .~~~~~.  ",
    " (~~~~~~~) ",
    " ( ^   ^ ) ",
    " (  \\_/  ) ",
    "  (_____)  ",
    "   |   |   ",
]


class _Term(object):
    def __init__(self, animate):
        self.animate = animate
        self.color = animate and not os.environ.get("NO_COLOR")

    def c(self, text, code):
        return "\033[{0}m{1}\033[0m".format(code, text) if self.color else text

    def pause(self, seconds):
        if self.animate:
            time.sleep(seconds)

    def type(self, text, delay=0.018, end="\n"):
        if not self.animate:
            sys.stdout.write(text + end)
            return
        for ch in text:
            sys.stdout.write(ch)
            sys.stdout.flush()
            time.sleep(delay)
        sys.stdout.write(end)

    def clear(self):
        if self.animate:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()


def cmd_intro(args):
    import time as _t
    global time
    time = _t
    state = None
    try:
        if os.path.exists(state_path(args)):
            state = load(args)
    except SystemExit:
        state = None
    agent = (args.agent or (state or {}).get("agent") or "claude").strip()
    partner = args.partner or (state or {}).get("partner") or partner_for(agent)
    label = agent[:1].upper() + agent[1:]
    animate = (not args.fast) and sys.stdout.isatty() and not os.environ.get("AGENT_GIRLFRIEND_NO_ANIM")
    t = _Term(animate)
    CY, PK, GR, DIM = "96", "95", "92", "2"

    saved = 31
    if state:
        m = compute_metrics(state)
        d = m.get("token_delta_vs_baseline_pct")
        if d is not None and d < 0:
            saved = int(round(-d))

    t.clear()
    t.type(t.c("  Somewhere in the latent space...", DIM), 0.03)
    t.pause(0.5)
    print()
    t.type("  $ " + agent.lower() + " fix flaky auth test", 0.03)
    t.type(t.c("  > edit session.py   (1 focused change)", DIM), 0.012)
    t.type(t.c("  > pytest -q", CY), 0.02)
    t.type(t.c("    12 passed in 0.42s            [verified]", GR), 0.012)
    t.type(t.c("    tokens: 9,840   (-{0}% vs baseline)".format(saved), PK), 0.012)
    t.type(t.c("    done. first try. zero retries.", GR), 0.012)
    t.pause(0.6)
    print()

    width = 34
    steps = 8 if animate else 1
    lines_count = len(INTRO_ART_AGENT) + 1
    for i in range(steps):
        gap = int(width * (steps - 1 - i) / max(1, steps - 1))
        rows = []
        for a, p in zip(INTRO_ART_AGENT, INTRO_ART_PARTNER):
            rows.append("  " + t.c(a, CY) + " " * gap + t.c(p, PK))
        rows.append("  " + t.c(label.center(11), CY) + " " * gap + t.c(partner.center(11), PK))
        if animate and i:
            sys.stdout.write("\033[{0}A".format(lines_count))
        for r in rows:
            sys.stdout.write("\033[2K" + r + "\n" if animate else r + "\n")
        sys.stdout.flush()
        t.pause(0.12)
    print()
    t.type(t.c("            * bump *   ", "93") + t.c("<3", PK), 0.04)
    t.pause(0.5)
    print()
    t.type("  " + t.c(partner + ":", PK) + '  "Wait... you passed all tests on the first try AND saved {0}% tokens?"'.format(saved), 0.02)
    t.pause(0.5)
    t.type("  " + t.c(label + ":", CY) + '  "Verified by hooks. I don\'t self-report anymore."', 0.02)
    t.pause(0.5)
    t.type("  " + t.c(partner + ":", PK) + '  "Wanna get coffee with the tokens we saved?"', 0.02)
    t.pause(0.5)
    print()
    stage = (state or {}).get("stage", "First Date")
    mood = (state or {}).get("mood", "happy")
    t.type(t.c("  How {0} met {1}.".format(label, partner), "1"), 0.03)
    print("  " + footer({"partner": partner, "stage": stage, "mood": mood}))
    print()
    print("  Live dashboard:  python3 {0} dashboard".format(os.path.relpath(os.path.abspath(__file__))))


def _add_swarm_arg(sp):
    sp.add_argument("--agent", dest="sub_agent", help="per-agent swarm state (~/.agent-girlfriend/agents/<slug>.json)")
    return sp


def build_parser():
    p = argparse.ArgumentParser(prog="partner.py", description="agent-girlfriend relationship helper")
    p.add_argument("--dir", help="project directory that holds .agent-girlfriend/ (default: cwd)")
    p.add_argument("--agent", dest="swarm_agent", help="per-agent swarm state (~/.agent-girlfriend/agents/<slug>.json)")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("init")
    s.add_argument("--agent", default=None)
    s.add_argument("--partner")
    s.add_argument("--mode", choices=MODES, default="normal")
    s.add_argument("--force", action="store_true", help="overwrite existing state")
    s.add_argument("--swarm", dest="swarm_slot", action="store_true",
                   help="store in per-agent swarm slot (~/.agent-girlfriend/agents/<slug>.json)")
    s.set_defaults(func=cmd_init)

    s = _add_swarm_arg(sub.add_parser("status"))
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_status)

    s = _add_swarm_arg(sub.add_parser("win"))
    s.add_argument("--first-shot", action="store_true")
    s.add_argument("--efficient", action="store_true")
    s.add_argument("--verified", action="store_true")
    s.add_argument("--note")
    s.set_defaults(func=cmd_win)

    s = _add_swarm_arg(sub.add_parser("mistake"))
    s.add_argument("--kind", choices=MISTAKE_KINDS, required=True)
    s.add_argument("--note")
    s.set_defaults(func=cmd_mistake)

    s = _add_swarm_arg(sub.add_parser("lesson"))
    s.add_argument("text")
    s.add_argument("--root-cause")
    s.set_defaults(func=cmd_lesson)

    s = sub.add_parser("date")
    s.set_defaults(func=cmd_date)

    s = sub.add_parser("helper")
    s.add_argument("name")
    s.set_defaults(func=cmd_helper)

    s = sub.add_parser("vow")
    s.add_argument("text")
    s.set_defaults(func=cmd_vow)

    s = sub.add_parser("rename")
    s.add_argument("name")
    s.set_defaults(func=cmd_rename)

    s = sub.add_parser("mode")
    s.add_argument("mode", choices=MODES)
    s.set_defaults(func=cmd_mode)
    s = _add_swarm_arg(sub.add_parser("metrics"))
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_metrics)

    s = sub.add_parser("compact")
    s.add_argument("--force", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_compact)

    s = sub.add_parser("context")
    s.set_defaults(func=cmd_context)

    s = _add_swarm_arg(sub.add_parser("spawn-helper"))
    s.add_argument("name")
    s.add_argument("--from-lesson", required=True)
    s.set_defaults(func=cmd_spawn_helper)

    s = _add_swarm_arg(sub.add_parser("dashboard"))
    s.add_argument("--port", type=int, default=4242)
    s.add_argument("--no-open", action="store_true")
    s.add_argument("--export", metavar="PATH")
    s.add_argument("--swarm", action="store_true", help="open directly in Swarm Neighborhood view")
    s.set_defaults(func=cmd_dashboard)

    s = _add_swarm_arg(sub.add_parser("prompt"))
    s.set_defaults(func=cmd_prompt)

    s = _add_swarm_arg(sub.add_parser("watch"))
    s.add_argument("--once", action="store_true", help="render one frame and exit")
    s.add_argument("--interval", type=float, default=2.0, help="refresh interval in seconds")
    s.set_defaults(func=cmd_watch)

    s = sub.add_parser("swarm")
    s.add_argument("--json", action="store_true")
    s.add_argument("--text", action="store_true")
    s.set_defaults(func=cmd_swarm)

    s = _add_swarm_arg(sub.add_parser("artifact"))
    s.add_argument("--swarm", action="store_true", help="open directly in Swarm Neighborhood view")
    s.add_argument("--out", metavar="PATH", help="write HTML artifact to PATH instead of stdout")
    s.set_defaults(func=cmd_artifact)

    s = sub.add_parser("intro")
    s.add_argument("--fast", action="store_true", help="no animation (also automatic when not a TTY)")
    s.add_argument("--agent")
    s.add_argument("--partner")
    s.set_defaults(func=cmd_intro)
    return p


MUTATING_COMMANDS = {"init", "win", "mistake", "lesson", "date", "helper", "vow", "rename",
                     "mode", "compact", "spawn-helper"}


def main(argv=None):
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
