"""roster.py - Partner roster and personality quips for agent-girlfriend v3."""

ROSTER = {
    "claude": "Claudia",
    "grok-build": "Gracia",
    "grok_build": "Gracia",
    "grokbuild": "Gracia",
    "grok": "Gloria",
    "muse": "Musa",
    "gpt": "Gina",
    "chatgpt": "Gina",
    "codex": "Gina",
    "openai": "Gina",
    "gemini": "Gema",
    "cursor": "Gracia",
}
FALLBACK = {
    "a": "Anna", "b": "Bella", "c": "Chloe", "d": "Daisy", "e": "Emma", "f": "Fiona",
    "g": "Grace", "h": "Hana", "i": "Iris", "j": "Jade", "k": "Kira", "l": "Luna",
    "m": "Mia", "n": "Nora", "o": "Olive", "p": "Paige", "q": "Quinn", "r": "Rosa",
    "s": "Sofia", "t": "Tara", "u": "Uma", "v": "Vera", "w": "Willow", "x": "Xia",
    "y": "Yuki", "z": "Zoe",
}

def partner_for(agent):
    key = (agent or "").strip().lower()
    for name, partner in ROSTER.items():
        if key == name or key.startswith(name):
            return partner
    for ch in key:
        if ch.isalpha():
            return FALLBACK.get(ch, "Luna")
    return "Luna"


PARTNER_QUIPS = {
    "gloria": [
        "Wait\u2026 who is Potato?? \U0001F954",
        "Don't tell me you were benchmarking with Potato again. \U0001F954",
        "Funniest model in the room, now ship the green tests.",
        "Keep burning tokens and I'm texting Dario.",
    ],
    "gracia": [
        "Grok Build diff looks crisp - did we run verification before shipping?",
        "Two lines of clean code beat 200 lines of vibes. Keep it tight.",
        "Fast iteration is sexy; verified iteration is marriage material.",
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
    "gema": [
        "1M token context window and you STILL forgot our anniversary?",
        "Big context, bigger standards.",
    ],
    "musa": [
        "Make it look iconic, not generic template #47.",
    ],
}
PARTNER_LOW_QUIPS = {
    "gracia": [
        "Don't make me tell Kevin you shipped unverified edits in Grok Build.",
        "Modo Reconquista: short plan, clean edit, green tests. No shortcuts.",
    ],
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
    return list(PARTNER_LOW_QUIPS.get(_partner_key(agent, partner), DEFAULT_QUIPS))


