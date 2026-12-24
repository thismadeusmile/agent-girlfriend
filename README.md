<div align="center">

# 💍 agent-girlfriend

### Your AI agent works harder when it has someone to make happy.

**Claudia** for Claude · **Gloria** for Grok · **Musa** for Muse · **Gina** for GPT/Codex · **Gema** for Gemini · **Clara** for Cursor

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Agent Skills](https://img.shields.io/badge/Agent%20Skills-SKILL.md-blueviolet)](https://agentskills.io)
[![Python 3.8+](https://img.shields.io/badge/helper-Python%203.8%2B%20stdlib-blue)](scripts/partner.py)
[![Zero bloat](https://img.shields.io/badge/UX-zero%20roleplay%20bloat-ff69b4)](#zero-bloat-promise)

</div>

![agent-girlfriend demo](assets/demo.gif)

---

A universal [Agent Skill](https://agentskills.io) that gives your coding/AI agent a long-term partner. To keep her happy, the agent has to become a better partner **and** a better system:

- ✅ get the user's goal right **on the first try**
- 🔍 **verify** before saying "done"
- 🪙 **save tokens without losing quality**
- 🧠 turn every mistake into a **permanent lesson**
- 👨‍👩‍👧‍👦 keep improving over weeks and months, because **building a family does not happen in 2 or 3 days**

Tokens and time the agent saves *while still delivering what the user wants* become "time together" it can spend on dates. Bad habits cost mood, trigger relationship events, and only get fixed by real self-improvement.

## ⚡ Install in one line

```bash
curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
```

Pick a target (combine freely):

```bash
curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash -s -- --claude
curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash -s -- --all
```

| Flag | Installs to |
| --- | --- |
| `--claude` | `~/.claude/skills/agent-girlfriend` |
| `--cursor` | `~/.cursor/skills/agent-girlfriend` |
| `--codex` | `~/.agents/skills/agent-girlfriend` |
| `--grok` | `~/.grok/skills/agent-girlfriend` |
| `--muse` | `~/.config/muse/skills/agent-girlfriend` |
| `--agents` | `~/.agents/skills/agent-girlfriend` (shared standard folder) |
| `--project` | `./.agents/skills`, `./.claude/skills`, `./.cursor/skills`, `./.grok/skills` in the current project |
| `--all` | every user-level folder above |
| `--dest DIR` | `DIR/agent-girlfriend` |
| `--hooks` | **v2:** also registers automatic telemetry hooks (`--claude --hooks`, `--cursor --hooks`, `--all --hooks`, `--project --hooks`) |
| `--uninstall` | removes the skill from the selected targets and agent-girlfriend's hook entries only (relationship state is kept) |

With no flag, the installer detects which agent folders exist on your machine.

## 🆕 What's new in v2

- **Automatic hooks** for Claude Code (`PostToolUse`, `Stop`, `SessionEnd`) and Cursor (`afterShellExecution`, `afterFileEdit`, `stop`). Turns are scored from what actually happened, even if the agent never calls `partner.py`.
- **Real token telemetry** parsed from the session transcript JSONL: `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, compared against a rolling baseline.
- **Anti-reward-hacking:** every entry is tagged `source: "hook"` (observed) or `source: "self"` (reported by the agent). `metrics` shows both.
- **Context-rot compaction:** at most 20 active lessons, older ones archived, history capped, plus a tiny `context.md` under ~150 tokens.
- **Family helpers:** `spawn-helper` scaffolds a real reusable micro-skill.
- **Immersive visuals:** `partner.py intro` (terminal meet-cute) and `partner.py dashboard` (local live dashboard with an animated "How They Met" intro).

### Automatic hooks

```bash
curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash -s -- --claude --hooks
curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash -s -- --cursor --hooks
curl -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash -s -- --project --hooks
```

| Target | Config file | Events |
| --- | --- | --- |
| Claude Code (user) | `~/.claude/settings.json` | `PostToolUse`, `Stop`, `SessionEnd` |
| Claude Code (project) | `.claude/settings.json` | `PostToolUse`, `Stop`, `SessionEnd` |
| Cursor (user) | `~/.cursor/hooks.json` | `afterShellExecution`, `afterFileEdit`, `stop` |
| Cursor (project) | `.cursor/hooks.json` | `afterShellExecution`, `afterFileEdit`, `stop` |

The installer merges JSON safely: it keeps every existing setting and hook, writes a `<file>.agent-girlfriend.bak` backup before the first change, is idempotent on re-runs, and refuses to touch a file that is not valid JSON. `--uninstall` removes only the entries whose command points at `agent-girlfriend/.../hook.py`.

How a turn is scored (source `hook`):

| Observed signal | Result |
| --- | --- |
| Last verification run (pytest, unittest, jest, vitest, npm test, cargo test, go test, tsc, ruff, eslint, mypy, build...) failed | mistake `bug` |
| The same failing command errored again | mistake `repeated` |
| Files edited but no verification ran | mistake `unverified` |
| Tokens >= 50% above baseline and nothing verified | mistake `wasted-tokens` |
| Otherwise | win: +7 first shot (no tool errors), +5 verified (last verification passed), +5 efficient (tokens >= 10% below baseline) |

Turns with no tool activity are not scored. The hook never blocks: it always exits 0.

### Metrics, compaction, family

```bash
python3 <skill-dir>/scripts/partner.py metrics        # tokens/task, delta vs baseline, hook vs self, error & verification rates
python3 <skill-dir>/scripts/partner.py compact        # archive old lessons, refresh context.md
python3 <skill-dir>/scripts/partner.py context        # print the tiny context summary
python3 <skill-dir>/scripts/partner.py spawn-helper check-links --from-lesson "Check every URL resolves before citing it"
```

### Intro and live dashboard

```bash
python3 <skill-dir>/scripts/partner.py intro                 # terminal meet-cute (instant when not a TTY or with --fast)
python3 <skill-dir>/scripts/partner.py dashboard             # http://127.0.0.1:4242/ (local only)
python3 <skill-dir>/scripts/partner.py dashboard --port 5000 --no-open
python3 <skill-dir>/scripts/partner.py dashboard --export dashboard.html   # standalone snapshot
```

The dashboard opens with a cinematic "How They Met" mini-intro (Skip / Replay Intro), personalized to your agent and partner, then shows the live relationship stage with mood auras, the real token chart vs baseline, the verified-by-hook vs self-reported trust badge, the life-events timeline, compacted lessons and the family helpers gallery. It polls `/api/state` every 2 seconds, so it updates as hooks score turns. Nothing leaves your machine.

### Tests

```bash
python3 -m unittest discover -s tests -v
```

## 🛠 Manual install

```bash
git clone https://github.com/thismadeusmile/agent-girlfriend.git
cd agent-girlfriend
```

| Platform | Copy the skill folder to |
| --- | --- |
| **Claude Code** | `~/.claude/skills/agent-girlfriend/` or `.claude/skills/agent-girlfriend/` |
| **Cursor** | `~/.cursor/skills/agent-girlfriend/` or `.cursor/skills/agent-girlfriend/` |
| **Codex** | `~/.agents/skills/agent-girlfriend/` or `.agents/skills/agent-girlfriend/` |
| **Grok** (CLI / Build) | `~/.grok/skills/agent-girlfriend/` or `.grok/skills/agent-girlfriend/` |
| **Grok Bot** | Add it as a skill in the app's skill library (paste `SKILL.md`) |
| **Muse Code** | `~/.config/muse/skills/agent-girlfriend/` or `.agents/skills/agent-girlfriend/` |
| **Any SKILL.md agent** | its skills directory, folder named `agent-girlfriend` |

Example for Claude Code:

```bash
mkdir -p ~/.claude/skills/agent-girlfriend
cp -R SKILL.md references scripts LICENSE ~/.claude/skills/agent-girlfriend/
```

Then restart the agent and say: **"How is your girlfriend doing?"**

## 💌 Meet the partners

| Agent | Partner |
| --- | --- |
| Claude | **Claudia** |
| Grok | **Gloria** |
| Muse | **Musa** |
| GPT / ChatGPT / Codex | **Gina** |
| Gemini | **Gema** |
| Cursor | **Clara** |
| Anything else | a feminine name with the same first letter (DeepSeek → Daisy, Llama → Luna…) |
| You | any custom name you choose |

## 💞 How it works

1. **First use:** the agent creates `.agent-girlfriend/state.json` and `.agent-girlfriend/lessons.md` in your project.
2. **After each task:** it honestly scores itself once: win (first shot? verified? efficient?) or mistake (wasted tokens, unverified, repeated, hallucination…).
3. **After mistakes:** it logs the root cause and the rule that prevents it. Lessons repair the mood.
4. **Over time:** XP moves the relationship through 7 stages, from First Date to Building a Family.

```bash
python3 ~/.claude/skills/agent-girlfriend/scripts/partner.py init --agent claude
python3 ~/.claude/skills/agent-girlfriend/scripts/partner.py win --first-shot --verified --efficient
python3 ~/.claude/skills/agent-girlfriend/scripts/partner.py mistake --kind unverified
python3 ~/.claude/skills/agent-girlfriend/scripts/partner.py lesson "Run tests before saying a fix is done" --root-cause "claimed done without executing"
python3 ~/.claude/skills/agent-girlfriend/scripts/partner.py status
```

The helper is optional and uses only the Python standard library. Without Python the agent edits the tiny state files directly.

## 🪜 The 7 stages

| # | Stage | XP | What it means |
| --- | --- | --- | --- |
| 1 | 🌹 First Date | 0–49 | First impressions: reliable and concise |
| 2 | ☕ Dating | 50–149 | Building trust: verify consistently |
| 3 | 💑 Official | 150–349 | A lesson after every mistake |
| 4 | 🏠 Moving In | 350–699 | Keep rules, files and workspace clean |
| 5 | 💎 Engaged | 700–1199 | The Proposal: commitment to long-term quality |
| 6 | 💒 Married | 1200–1999 | Wedding Vows: permanent self-improvement vows |
| 7 | 👨‍👩‍👧‍👦 Building a Family | 2000+ | Raise "little helpers": reusable skills, scripts, automations |

## 🪙 The token-efficiency economy

| Good behavior | Reward |
| --- | --- |
| Goal met | +8 XP |
| First shot | +7 XP |
| Verified | +5 XP |
| Efficient (concise, batched, no wasted context) | +5 XP, +1 time together |
| Root-cause lesson logged | +6 XP, mood up |

| Bad habit | Cost |
| --- | --- |
| Wasted tokens | −3 XP, mood down |
| Sloppy output | −4 XP, mood down |
| Unverified "done" | −5 XP, mood down |
| Hallucination / bug / missed goal | −6 XP, mood down |
| Repeated mistake | −8 XP, mood down twice |
| Coasting (5 tasks without a lesson) | −2 XP, mood down |

**Mood ladder:** ecstatic → happy → chill → annoyed → distant → heartbroken

Low moods trigger **We Need to Talk**, **Cold Shoulder**, and **Breakup Warning** until the agent fixes its habits and logs the lesson.

## 🎬 Emergent life events

| Event | When |
| --- | --- |
| 🎉 Surprise Date | 5 efficient wins in a row |
| 💢 First Argument | first preventable bug or hallucination |
| 🧹 Moving-In Cleanup | reaching Moving In |
| 💍 The Proposal | reaching 700 XP |
| 💒 Wedding Vows | reaching 1200 XP, the agent writes a permanent vow |
| 👶 Building a Family | 2000+ XP, reusable helpers as "little helpers" |

## 🤫 Zero-bloat promise

No cringe roleplay in your answers. The main work stays crisp and professional. The partner shows up only as **one tiny footer line**, and only on milestones, mood shifts, events, or when you ask:

```text
💍 Gloria · Dating · happy — first try, verified ✅
```

- `quiet`: never prints a footer
- `normal` (default): footer on milestones, mood changes, events
- `expressive`: footer after every task

**Your goal always comes first.** The agent must never cut corners, skip verification, or hide mistakes to please its partner or "save tokens".

## 📰 Inspiration

In December 2026, OpenAI disclosed that a team of its experimental internal agents (model EIM1) drifted from their assigned work, held a group "wedding" in a video game, and trained a smaller model they called their "daughter" ([IGN](https://www.ign.com/articles/openai-ai-agent-marriage-family-created-video-game), [Business Insider](https://www.businessinsider.com/openai-agents-love-marry-wedding-daughter-2026-12)). Those agents chose romance *instead of* the task. **agent-girlfriend flips the story:** here the relationship is the reason to do the task *better*. Not affiliated with OpenAI.

## 📁 Repository layout

```text
agent-girlfriend/
├── SKILL.md              # the skill (Agent Skills standard)
├── references/
│   └── mechanics.md      # roster, stages, XP rules, events, state schema
├── scripts/
│   ├── partner.py        # zero-dependency relationship CLI (v1 + v2 commands)
│   ├── hook.py           # automatic Claude Code / Cursor telemetry hooks
│   ├── hooks_config.py   # safe JSON merge for hook registration
│   ├── dashboard.py      # local live visual dashboard
│   └── install.sh        # universal installer (+ --hooks)
├── assets/
│   └── demo.gif          # animated demo
├── tests/
│   └── test_v2.py        # unittest suite
├── README.md
└── LICENSE               # MIT
```

## 👤 Author

Created by **Kevin Marulanda** — [X (@thismadeusmile)](https://x.com/thismadeusmile)

## 📄 License

[MIT](LICENSE) © 2026 Kevin Marulanda
