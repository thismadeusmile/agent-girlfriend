"""tui.py - Live terminal watch panel & 'How They Met' intro scene for agent-girlfriend v3.

Extracted from partner.py to keep core CLI slim. 100% Python 3 stdlib (3.8+).
"""
import os
import sys
import time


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


def _watch_bubble(partner_mod, state):
    mood = state.get("mood", "happy")
    ev = state.get("last_event")
    if ev:
        return "{0}: \"{1}!\"".format(state["partner"], ev)
    if mood in ("happy", "ecstatic", "chill"):
        _q = partner_mod.quips_for(state.get("agent"), state.get("partner"))
        return "{0}: \"{1}\"".format(state["partner"], _q[int(state.get("wins") or 0) % len(_q)])
    if mood in partner_mod.LOW_MOODS:
        _lq = partner_mod.low_quips_for(state.get("agent"), state.get("partner"))
        return "{0}: \"{1}\"".format(state["partner"], _lq[int(state.get("mistakes") or 0) % len(_lq)])
    return "{0}: \"Ready when you are!\"".format(state["partner"])


def render_watch_frame(partner_mod, state, blink=False, color=True):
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
    nxt_name, nxt_need = partner_mod.next_stage(xp)
    cur_floor = 0
    for thr, nm in partner_mod.STAGES:
        if xp >= thr:
            cur_floor = thr
    nxt_cap = (xp + nxt_need) if nxt_name else max(xp, 2000)
    ratio = 1.0 if not nxt_name else max(0.0, min(1.0, float(xp - cur_floor) / max(1, nxt_cap - cur_floor)))
    filled = int(round(ratio * 16))
    bar = ("\u2588" * filled) + ("\u2591" * (16 - filled))

    m = partner_mod.compute_metrics(state)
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
    bub = _watch_bubble(partner_mod, state)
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


def run_watch(partner_mod, args):
    no_anim = bool(getattr(args, "no_anim", False))
    use_color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    if args.once:
        st = partner_mod._load_or_default(args)
        print(render_watch_frame(partner_mod, st, blink=False, color=use_color))
        return
    frame = 0
    try:
        while True:
            st = partner_mod._load_or_default(args)
            if use_color:
                sys.stdout.write("\x1b[2J\x1b[H")
            sys.stdout.write(render_watch_frame(partner_mod, st, blink=(False if no_anim else (frame % 3 == 2)), color=use_color) + "\n")
            if use_color:
                sys.stdout.write("  Ctrl+C to exit  \u00b7  run 'gf dashboard' for the full Pou room\n")
            sys.stdout.flush()
            frame += 1
            time.sleep(max(0.2, float(args.interval)))
    except KeyboardInterrupt:
        pass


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


def run_intro(partner_mod, args):
    state = None
    try:
        sp = partner_mod.resolve_existing_state_path(args)
        if sp and os.path.exists(sp):
            state = partner_mod.load(args)
    except SystemExit:
        state = None
    agent = (args.agent or (state or {}).get("agent") or "claude").strip()
    partner = args.partner or (state or {}).get("partner") or partner_mod.partner_for(agent)
    label = agent[:1].upper() + agent[1:]
    animate = (not args.fast) and sys.stdout.isatty() and not os.environ.get("AGENT_GIRLFRIEND_NO_ANIM")
    t = _Term(animate)
    CY, PK, GR, DIM = "96", "95", "92", "2"

    saved = 31
    if state:
        m = partner_mod.compute_metrics(state)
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
    print("  " + partner_mod.footer({"partner": partner, "stage": stage, "mood": mood}))
    print()
    print("  Live dashboard:  gf dashboard")
