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

State lives in ./.agent-girlfriend/ (override with --dir PATH or AGENT_GIRLFRIEND_DIR).
Python 3.8+, standard library only.
"""
import argparse
import datetime as dt
import json
import os
import sys

VERSION = 1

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


def partner_for(agent):
    key = (agent or "").strip().lower()
    for name, partner in ROSTER.items():
        if key == name or key.startswith(name):
            return partner
    for ch in key:
        if ch.isalpha():
            return FALLBACK.get(ch, "Luna")
    return "Luna"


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


def state_dir(args):
    base = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR") or os.getcwd()
    return os.path.join(base, ".agent-girlfriend")


def state_path(args):
    return os.path.join(state_dir(args), "state.json")


def lessons_path(args):
    return os.path.join(state_dir(args), "lessons.md")


def load(args):
    path = state_path(args)
    if not os.path.exists(path):
        sys.exit("No relationship yet. Run: partner.py init --agent <your-agent-name>")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save(args, state):
    os.makedirs(state_dir(args), exist_ok=True)
    state["updated_at"] = now()
    path = state_path(args)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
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
    agent = args.agent or "agent"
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
        "created_at": ts,
        "updated_at": ts,
    }
    save(args, state)
    if not os.path.exists(lessons_path(args)):
        append_lesson(args, ts[:10] + " \u00b7 First Date with " + partner,
                      ["Be reliable, concise and honest. Verify before saying done."])
    print("It's a first date! " + agent + " \u2665 " + partner)
    print(footer(state) + " \u00b7 0 XP")


def log_history(state, entry):
    entry["at"] = now()
    state["history"].append(entry)
    state["history"] = state["history"][-20:]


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
    lp = lessons_path(args)
    if os.path.exists(lp):
        with open(lp, "r", encoding="utf-8") as fh:
            rules = [l.strip()[2:] for l in fh if l.startswith("- Rule: ")]
        if rules:
            print("Latest lesson: " + rules[-1][len("Rule: "):])


def build_parser():
    p = argparse.ArgumentParser(prog="partner.py", description="agent-girlfriend relationship helper")
    p.add_argument("--dir", help="project directory that holds .agent-girlfriend/ (default: cwd)")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("init")
    s.add_argument("--agent", default="agent")
    s.add_argument("--partner")
    s.add_argument("--mode", choices=MODES, default="normal")
    s.add_argument("--force", action="store_true", help="overwrite existing state")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("status")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("win")
    s.add_argument("--first-shot", action="store_true")
    s.add_argument("--efficient", action="store_true")
    s.add_argument("--verified", action="store_true")
    s.add_argument("--note")
    s.set_defaults(func=cmd_win)

    s = sub.add_parser("mistake")
    s.add_argument("--kind", choices=MISTAKE_KINDS, required=True)
    s.add_argument("--note")
    s.set_defaults(func=cmd_mistake)

    s = sub.add_parser("lesson")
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
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 1
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
