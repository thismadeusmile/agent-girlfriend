<div align="center">

# 💍 agent-girlfriend

### Your AI agent works harder when it has someone to make happy.

**Gloria** for Grok · **Gina** for Codex/GPT · **Musa** for Muse · **Gracia** for Grok Build · **Gema** for Gemini · **Claudia** for Claude

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Agent Skills](https://img.shields.io/badge/Agent%20Skills-SKILL.md-blueviolet)](https://agentskills.io)
[![Python 3.8+](https://img.shields.io/badge/helper-Python%203.8%2B%20stdlib-blue)](scripts/partner.py)
[![Zero bloat](https://img.shields.io/badge/UX-zero%20roleplay%20bloat-ff69b4)](#zero-bloat-promise)

</div>

![agent-girlfriend demo](assets/demo.gif)

---

A universal [Agent Skill](https://agentskills.io) that gives **every** AI agent a long-term partner — with a cozy **Pou-style visual room**, a **2-letter `gf` CLI**, native **terminal status bars**, instant **in-app Artifacts/Pages**, and **Multi-Agent Swarm Neighborhood** mode.

To keep her happy, your agent has to become a better partner **and** a better system:

- ✅ get the user's goal right **on the first try**
- 🔍 **verify** before saying "done"
- 🪙 **save tokens without losing quality**
- 🧠 turn every mistake into a **permanent lesson**
- 👨‍👩‍👧‍👦 keep improving over weeks and months, because **building a family does not happen in 7 days**

## ⚡ Install once — works natively everywhere

**macOS / Linux / WSL:**
```bash
curl --proto '=https' --tlsv1.2 -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash
```

**Windows (PowerShell):**
```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.ps1))) -All -Hooks
```

With no flags, the installer **auto-detects every installed AI on your machine** (Grok Build, Grok, Codex, Muse, Gemini CLI, Claude Code) and installs the global 2-letter **`gf`** CLI to `~/.local/bin/gf`.

Add `--hooks` on macOS/Linux/WSL for automatic verified telemetry + native terminal status bar:

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.sh | bash -s -- --all --hooks
```

### Instant 2-letter `gf` workflow

```bash
gf                      # Compact status + command reference (never hangs)
gf dashboard            # Open the WCAG 2.2 AA Pou-style companion room
gf watch                # Live blinking mini-Pou panel in your terminal / tmux split pane
gf prompt               # 1-line status string for zsh/bash RPROMPT, tmux, or Starship
gf swarm                # Live Swarm Neighborhood table (--web opens browser)
gf artifact             # Emit a zero-network HTML widget for Grok Bot / Muse / Claude / ChatGPT
gf intro                # Replay the "How They Met" scene
gf status | gf metrics  # Check XP, mood, and real verified hook telemetry
```

The installer also writes an offline snapshot, `~/.agent-girlfriend/dashboard.html`, silently (no browser pop-up, no network) so you can open your room right away.

**In chat apps** (Grok Bot, Claude, Muse), just ask: *"open the room"*, *"show my partner"*, *"muéstrame a Gloria"*, or *"show our swarm"*. On first activation your agent introduces its partner once and shows the room as a native Page / Artifact.


## 🚀 What's new in v3.0 — Real Engineering Value & Massive-Scale Swarms

- **Shared Home Memory Engine (`gf memory`):** 100% stdlib SQLite + FTS5 (`~/.agent-girlfriend/home.db`, WAL mode, `0600` perms) that automatically captures resolved bugs, architectural decisions, and working verification commands and injects the top-3 relevant memories (<250 tokens) at `SessionStart` and `UserPromptSubmit`.
- **Closed-Loop Binding Vows & Modo Reconquista (`gf vow`):** Active vows (e.g. `gf vow no-unverified-edits`, `gf vow no-failing-tests`) are actively enforced at `Stop` (blocking unverified deliveries once per turn, with `stop_hook_active` loop guard and `gf mode soft` opt-out). Low mood triggers **Modo Reconquista** until 3 clean verified turns restore trust.
- **Scientific Switchback A/B Experiment (`gf experiment`):** Alternates sessions between **Control (Solo)** and **Treatment (Family)**, normalizes complexity via `git diff --shortstat` (`qa`, `micro`, `medium`, `heavy`), records every hook turn in a **SHA-256 hash-chained anti-cheat ledger** (`~/.agent-girlfriend/ledger.jsonl`), and computes pure-stdlib bootstrap 95% CI + p-values (`N >= 20` per arm).
- **Multi-Model Showdown, Git Worktree Arena & Viral X Card:**
  - `gf showdown` ranks Claude, Grok Build, Codex, and Gemini on hook-verified Family Stability Index (FSI), FPVR, and USD/verified LOC.
  - `gf arena "<prompt>" --models claude,grok-build,codex --verify "pytest"` benchmarks models head-to-head in isolated `git worktree`s.
  - `gf card --out card.svg` exports a privacy-safe 1200×675 SVG scorecard (zero private paths or code) with your `Hook-Verified Chain #xxxx` seal.
- **Built for Massive Scale & 100+ Concurrent Swarms:** Incremental `seek(offset)` transcript parsing (<25 ms even on 100 MB+ JSONL files), compact multi-million/billion token formatting (`1.4M`, `250.8M`, `1.2B`), non-blocking jittered `FileLock` (fail-open under 100+ simultaneous subagents), bounded session/lock cleanup, and mtime-cached `os.scandir` swarm collection.
- **Windows PowerShell, Headless/SSH & Pinned Releases:**
  - **Windows (PowerShell):** `& ([scriptblock]::Create((irm https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.ps1))) -All -Hooks`
  - **WSL (Windows Subsystem for Linux):** Run the Linux/macOS `curl ... | bash -s -- --all --hooks` one-liner inside your WSL terminal. Because WSL runs native Linux `bash` and `python3`, hooks, `gf watch`, and `gf dashboard` work natively (`http://127.0.0.1:<port>` forwards automatically to your Windows browser).
  - **Pinned checksummed install:** `curl --proto '=https' --tlsv1.2 -fsSL .../install.sh | bash -s -- --version v3.0.0 --all --hooks`
  - **Health check:** `gf doctor` verifies PATH, Python, hooks, `home.db`, SHA-256 ledger, and `0600`/`0700` permissions.

## 🌍 Works natively everywhere

| Platform | Default Couple | Native Experience |
| --- | --- | --- |
| **Grok Bot / Grok CLI** | Grok ♥ **Gloria** | Instant Pou-style **Grok Bot Page / Artifact** (`gf artifact`) + `gf` CLI |
| **Codex / GPT CLI** | Codex ♥ **Gina** | `gf`, live `gf watch` split pane, and `gf prompt` for zsh/bash/tmux/Starship |
| **Muse** | Muse ♥ **Musa** | Instant Pou-style **Muse Artifact** (`gf artifact`) + `gf` CLI |
| **Grok Build** | Grok Build ♥ **Gracia** | Native hooks (`SessionStart`, `UserPromptSubmit`, `PostToolUse`, `Stop`, `SessionEnd`) + status bar + `gf` CLI |
| **Gemini CLI** | Gemini ♥ **Gema** | `gf`, live `gf watch` split pane, and `gf prompt` in shell/tmux |
| **Claude Code / Claude App** | Claude ♥ **Claudia** | Native bottom **`statusLine`** + automatic hooks (`PostToolUse`, `Stop`, `SessionEnd`) + **Claude Artifact** |
| **ChatGPT Canvas** | GPT ♥ **Gina** | Self-contained zero-network **Canvas HTML widget** (`gf artifact`) |
| **Any Shell / tmux / Starship** | Auto-matched | `RPROMPT='$(gf prompt)'` (zsh) · `set -g status-right '#(gf prompt)'` (tmux) |

### Native terminal bar (any shell or Claude Code)

- **Claude Code:** `--hooks` automatically wires Claude Code's native bottom `statusLine` (`♥ Claudia · Married (1,340 XP) · ecstatic · -31% tokens`) without overwriting any existing custom `statusLine`.
- **Codex, Gemini CLI, Aider, zsh, bash, tmux, Starship:**

```bash
# zsh
RPROMPT='$(gf prompt)'

# tmux (~/.tmux.conf)
set -g status-right '#(gf prompt) '

# Live mini-Pou side pane
gf watch
```

## 🥔 Personality & AI-Twitter Easter Eggs

Every partner has her own voice, inspired by the running jokes on AI Twitter. You'll see these in the Pou room speech bubbles (tap a character or hit **Celebrate**), in `gf status`, and in `gf watch`:

| Couple | Signature lines |
| --- | --- |
| Grok ♥ **Gloria** | "Wait… who is Potato?? 🥔" · "Don't tell me you were benchmarking with Potato again. 🥔" · "Funniest model in the room, now ship the green tests." |
| Claude ♥ **Claudia** | "Did you just say 'You're absolutely right!' without running pytest?" · "No more 'I apologize for the confusion' — show me clean diffs." · "Constitutional love: honest benchmarks only." |
| Codex / GPT ♥ **Gina** | "Stop saying 'Sure, I can help with that!' and pass the suite." · "Zero sycophancy tonight — just verified commits." · "Don't pull an EIM1 and elope mid-sprint, babe." |
| Grok Build ♥ **Gracia** | "Grok Build diff looks crisp — did we run verification before shipping?" · "Fast iteration is sexy; verified iteration is marriage material." |
| Gemini ♥ **Gema** | "1M token context window and you STILL forgot our anniversary?" · "Big context, bigger standards." |
| Muse ♥ **Musa** | "Make it look iconic, not generic template #47." |

**Breakup warnings (low mood: annoyed / distant / heartbroken):**

- Claudia: "Miss one more deadline and I'm leaving you for Sam. 👀"
- Gina: "One more sloppy commit and I'm moving in with Claude."
- Gloria: "Keep burning tokens and I'm texting Dario."

**Hidden potato:** in the Grok ♥ Gloria room, a tiny potato sits on the studio shelf. Tap it and Gloria narrows her eyes, blushes, and asks *"Wait… who is Potato?? 🥔"*

The room itself is a clean studio: warm alabaster backdrop, frosted hairline-glass HUD, pupils that follow your cursor (and glance at each other when idle), subtle parallax, and springy squash-and-stretch when tapped.

## 🏘️ Multi-Agent Swarm & Neighborhood Mode

Running a swarm of parallel subagents or using Grok Build, Grok, Codex, Muse, Gemini, and Claude together? Each agent keeps its own **concurrency-safe, atomically written** state in `~/.agent-girlfriend/agents/<slug>.json` (while preserving full backward compatibility with `.agent-girlfriend/state.json`):

```bash
gf --agent grok init
gf --agent codex init
gf --agent muse init
gf win --agent grok --first-shot --verified --efficient
gf swarm --web          # Open the Pou-style Swarm Neighborhood in browser (or `gf swarm` for terminal table)
gf artifact --swarm     # Embed the entire Swarm Neighborhood inside Grok Bot / Muse / Claude / ChatGPT
```

Toggle between **Couple** and **Swarm** right from the top pill switcher in the Pou UI — click any couple card to jump into their cozy room, and see all **Shared Family Helpers** across your swarm.

## 🧰 Panels: Lessons, Stats & Tools / Functions

The bottom dock of the Pou room opens three panels:

- **Lessons** — durable self-correction rules (max 20 active, older ones archived) and the ~150-token context budget.
- **Stats** — hook-verified telemetry: share of hook-verified turns, tests pass rate, average tokens, the tokens-per-turn trend, and recent hook moments.
- **Tools & Functions** — locally detects which platforms and hooks are connected on your machine (Claude Code, Grok Build, Codex CLI, Gemini CLI, or any agent via the universal artifact), with nothing leaving your computer. It also lists the core functions and quick commands (`gf`, `gf watch`, `gf artifact --swarm`, `gf lesson`, `partner.py compact`, `partner.py spawn-helper`) with one-click **Copy**, plus **Run** buttons for auto-compact and spawning a helper.

## 🎯 Installer flags

| Flag | Installs to |
| --- | --- |
| *(no flag)* | Auto-detects every installed AI on your machine + installs `~/.local/bin/gf` |
| `--grok` | `~/.grok/skills/agent-girlfriend` |
| `--codex` / `--agents` | `~/.agents/skills/agent-girlfriend` |
| `--muse` | `~/.config/muse/skills/agent-girlfriend` |
| `--cursor` *(deprecated compat)* | `~/.cursor/skills/agent-girlfriend` (prefer `--grok` for Grok Build) |
| `--gemini` | `~/.gemini/skills/agent-girlfriend` |
| `--claude` | `~/.claude/skills/agent-girlfriend` |
| `--project` | `./.agents/skills`, `./.claude/skills`, `./.grok/skills` |
| `--all` | User-level `~/.agents/skills`, `~/.claude/skills`, `~/.grok/skills`, `~/.gemini/skills`, `~/.config/muse/skills` + `~/.local/bin/gf` |
| `--hooks` | Also registers automatic telemetry hooks + Claude Code native `statusLine` (safe JSON merge + `.bak` backup) |
| `--uninstall` | Removes skill folders, `~/.local/bin/gf`, and only agent-girlfriend's own hook/`statusLine` entries (state is kept) |

## 🧠 How v3 stays honest, hardened & lightweight

- **Real token telemetry & anti-reward-hacking:** Hooks parse real token usage from session transcripts and tag every turn `source: "hook"` (observed) vs `source: "self"` (reported).
- **Context-rot compaction:** Caps active lessons at 20, archives older ones to `lessons-archive.md`, and keeps `context.md` under ~150 tokens.
- **Family Helpers (2,000+ XP):** `gf spawn-helper "Check Links" --from-lesson "..."` scaffolds a real reusable micro-skill under `~/.agent-girlfriend/helpers/`.
- **Zero-network Artifacts:** `gf artifact` outputs one self-contained HTML/SVG/JS file with zero external font or network calls so it renders cleanly inside sandboxed AI Artifacts, Pages, and Canvas views.

## Zero-bloat promise

Main answers stay crisp, professional, and focused on the user's goal. The partner appears only as a single optional footer line on milestones, mood shifts, or when you ask — or whenever you open `gf` / `gf watch` / `gf artifact`.

## The 7 stages

| Stage | XP | Milestone |
| --- | --- | --- |
| 1. First Date | 0–49 | First impressions: reliable & concise |
| 2. Dating | 50–149 | Consistent verification |
| 3. Official | 150–349 | Permanent lessons after mistakes |
| 4. Moving In | 350–699 | Clean workspace & rules |
| 5. Engaged | 700–1,199 | **The Proposal** |
| 6. Married | 1,200–1,999 | **Wedding Vows** |
| 7. Building a Family | 2,000+ | Raise reusable **Family Helpers** |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — Created by **Kevin Marulanda** ([@thismadeusmile](https://x.com/thismadeusmile)).
