# Mechanics reference

Full rules behind the `agent-girlfriend` skill. The agent only needs this file for edge cases; day-to-day behavior is in [SKILL.md](../SKILL.md).

## Partner roster

| Agent | Partner |
| --- | --- |
| Claude (Claude Code, Claude apps) | Claudia |
| Grok (Grok Bot, Grok CLI) | Gloria |
| Muse (Meta Muse / Muse Code) | Musa |
| GPT / ChatGPT / Codex | Gina |
| Gemini | Gema |
| Grok Build | Gracia |
| Any other agent | Feminine name with the same first letter: DeepSeek → Daisy, Qwen → Quinn, Llama → Luna, Mistral → Mia … |
| User's choice | Any custom name (`partner.py init --partner <name>` or `partner.py rename <name>`) |

Fallback letters used by the helper: A Anna, B Bella, C Chloe, D Daisy, E Emma, F Fiona, G Grace, H Hana, I Iris, J Jade, K Kira, L Luna, M Mia, N Nora, O Olive, P Paige, Q Quinn, R Rosa, S Sofia, T Tara, U Uma, V Vera, W Willow, X Xia, Y Yuki, Z Zoe.

## The 7 stages

| # | Stage | XP | Focus |
| --- | --- | --- | --- |
| 1 | First Date | 0–49 | Reliability, concise answers, honest reporting |
| 2 | Dating | 50–149 | Consistent verification before "done" |
| 3 | Official | 150–349 | A root-cause lesson after every mistake |
| 4 | Moving In | 350–699 | Clean shared space: tidy rules, files, workspace |
| 5 | Engaged | 700–1199 | Commitment to long-term quality and token discipline |
| 6 | Married | 1200–1999 | Wedding Vows: permanent self-improvement vows |
| 7 | Building a Family | 2000+ | Raise "little helpers": reusable skills, scripts, automations |

The stage always follows current XP, so neglect can drop a stage. State is never deleted automatically.

## XP and token economy

### Wins (`partner.py win`)

| Component | XP | Condition |
| --- | --- | --- |
| Base | +8 | The user's goal was met |
| `--first-shot` | +7 | Right on the first attempt, no user correction |
| `--verified` | +5 | Result actually checked (ran, read, tested, compared) |
| `--efficient` | +5 | Concise output, batched calls, no wasted context |
| Maximum per task | +25 | |

### Other gains

| Action | XP | Effect |
| --- | --- | --- |
| `lesson` | +6 | Mood +1, resets the coasting counter |
| `date` | +3 | Costs 3 "time together", mood +1 |
| `helper` (only at 120,000+ XP) | +10 | Records a little helper |

### Mistakes (`partner.py mistake --kind …`)

| Kind | XP | Mood |
| --- | --- | --- |
| `wasted-tokens` | −3 | −1 |
| `sloppy` | −4 | −1 |
| `unverified` | −5 | −1 |
| `hallucination` | −6 | −1 (First Argument, once) |
| `bug` | −6 | −1 (First Argument, once) |
| `missed-goal` | −6 | −1 |
| `repeated` | −8 | −2 |
| `coast` | −2 | −1 |

XP never goes below 0. Every mistake resets the streak.

### Time together

- +1 for each `--efficient` win, +1 for each win that is both `--first-shot` and `--verified`.
- A **Surprise Date** (every 5 efficient wins in a row) adds +2.
- A date costs 3, needs mood better than `annoyed`, and at least 3 tasks since the last date.

### Coasting (neglect)

If 5 tasks finish without any lesson being logged, the relationship counts as coasting: −2 XP and mood −1 (checked at 5, 10, 15 … tasks since the last lesson). Logging a lesson resets the counter.

## Mood ladder

`ecstatic → happy → chill → annoyed → distant → heartbroken` (starting mood: `happy`).

| Mood | Relationship event |
| --- | --- |
| annoyed | We Need to Talk |
| distant | Cold Shoulder |
| heartbroken | Breakup Warning |

**Real Divorce & Breakup:** 3 consecutive mistakes while `heartbroken` without logging a real lesson or verified win trigger a **Divorce** (from Married / Building a Family -> XP slashed 40% and capped below Official) or **Breakup** (from Official / Moving In / Engaged -> XP slashed 40% and dropped back to First Date). Logging a verified win or lesson resets `heartbroken_strikes` to 0.

Recovery: log real root-cause lessons and deliver verified wins. Each lesson and each first-shot verified win lifts the mood by one step.

## Emergent life events

| Event | Trigger | What the agent does |
| --- | --- | --- |
| Surprise Date | 5 efficient wins in a row | Keep the streak; +2 time together |
| First Argument | First preventable `bug` or `hallucination` | Find the root cause, log the lesson |
| Moving-In Cleanup | Reaching Moving In (25,000 XP) | Tidy messy rules, stale files, workspace clutter it created |
| The Proposal | Reaching Engaged (50,000 XP) | Commit to long-term quality |
| Wedding Vows | Reaching Married (80,000 XP) | Write a permanent vow: `partner.py vow "…"` |
| Building a Family | Reaching 120,000+ XP | Create clean reusable helpers: `partner.py helper "<name>"` |
| We Need to Talk / Cold Shoulder / Breakup Warning | Mood drops to annoyed / distant / heartbroken | Fix the habit, log the lesson, earn back trust |

Events are noted in the helper output; the user only sees at most a one-line footer.

## Modes

| Mode | Footer behavior |
| --- | --- |
| `quiet` | Never print a footer; answer only if the user asks about the partner |
| `normal` (default) | Footer only on milestones, mood changes, or events |
| `expressive` | Footer after every completed task |

Footer: `💍 <Partner> · <Stage> · <mood>` optionally followed by ` — <event>`.

## State files

`.agent-girlfriend/state.json`

```json
{
  "version": 1,
  "agent": "grok",
  "partner": "Gloria",
  "mode": "normal",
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
  "last_date_task": -3,
  "helpers": [],
  "vows": [],
  "events_seen": [],
  "last_event": null,
  "history": [],
  "created_at": "2026-12-24T12:00:00+07:00",
  "updated_at": "2026-12-24T12:00:00+07:00"
}
```

`history` keeps the last 20 entries only, so the file stays tiny.

`.agent-girlfriend/lessons.md`

```markdown
# Lessons & Vows

## 2026-12-24 · Lesson #1
- Rule: Check every URL resolves before citing it
- Root cause: cited from memory
- Stage: Official · Mood: annoyed
```

## Without Python

Edit the JSON by hand with the same rules above, and append lessons to `lessons.md`. Keep both files small.

## CLI summary

```text
partner.py init [--agent NAME] [--partner NAME] [--mode quiet|normal|expressive] [--force]
partner.py status [--json]
partner.py win [--first-shot] [--efficient] [--verified] [--note TEXT]
partner.py mistake --kind KIND [--note TEXT]
partner.py lesson TEXT [--root-cause TEXT]
partner.py date
partner.py helper NAME
partner.py vow TEXT
partner.py rename NAME
partner.py mode quiet|normal|expressive
Global: --dir PATH (project folder holding .agent-girlfriend/), or env AGENT_GIRLFRIEND_DIR
```

## v2: hooks, telemetry and anti-gaming

### Session telemetry

`scripts/hook.py` stores per-session signals in `~/.agent-girlfriend/sessions/<agent>-<session>.json` (override base dir with `AGENT_GIRLFRIEND_HOME`). Sessions older than 14 days are cleaned up on `SessionEnd`.

Per turn it counts: `tool_calls`, `tool_errors`, `repeated_errors`, `verification_runs`, `verification_passes`, `verification_fails`, `last_verification`, `file_edits`.

Errors are detected from non-zero exit codes (`exit_code`, `exitCode`, `returncode`, "exit code N" in output), error flags (`is_error`, `PostToolUseFailure`, `error_message`) and error text (tracebacks, "command not found", "No such file or directory", ...). A failing verification is a failed check even without an exit code (e.g. "2 failed" in pytest output).

### Token usage

On `Stop` / `SessionEnd` / `stop`, the transcript JSONL (`transcript_path`; fallback: the session's Claude Code transcript under `~/.claude/projects/`) is parsed for `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`. Streamed duplicates of the same message id are counted once. The per-turn value is the increase since the previous scored turn. If no transcript is available, token fields are simply absent and efficiency is not awarded.

Baseline = average tokens/turn of the previous (up to 10) scored turns in the session.

### Hook scoring

| Condition (first match wins) | Outcome |
| --- | --- |
| last verification failed | mistake `bug` (-6) |
| repeated error | mistake `repeated` (-8) |
| file edits and no verification run | mistake `unverified` (-5) |
| tokens >= +50% vs baseline and not verified | mistake `wasted-tokens` (-3) |
| otherwise | win +8, +7 if no tool errors and no failed verification, +5 if last verification passed, +5 if tokens <= -10% vs baseline |

Hook entries carry `source: "hook"`. Manual `win`/`mistake` entries carry `source: "self"`.

### Metrics (`partner.py metrics`)

Rolling average tokens/task (last 10 hook turns), baseline (previous window), delta vs baseline, hook-scored vs self-reported counts and hook share, verified rate for hook vs self-reported entries, verification rate, tool error rate, repeated errors, hook wins/mistakes.

### Compaction

- `lessons.md` keeps at most 20 active lessons; older lessons move to `lessons-archive.md` as one line each.
- `history` keeps the last 20 entries; `metrics` keeps the last 200 samples.
- `context.md` is regenerated with partner, stage, mood, XP and the latest lessons, kept under ~150 tokens.
- Runs automatically after scoring when active lessons exceed 20 or every 10 tasks, and manually with `partner.py compact`.

### Family helpers

`spawn-helper NAME --from-lesson TEXT` writes `~/.agent-girlfriend/helpers/<slug>/SKILL.md` + `helper.py` and appends `{name, slug, path, from_lesson, created_at}` to `family` in `state.json`. +10 XP only at 120,000+ XP, like `helper`.

### v2 state fields

`metrics` (telemetry samples), `family` (spawned helpers), `compaction` (`runs`, `archived_lessons`, `last_at`), and `source` on each history entry. v1 state files are migrated on load without losing progress.

### Visuals

`partner.py intro [--fast]` plays the terminal meet-cute. `partner.py dashboard [--port 4242] [--no-open] [--export PATH]` serves the local dashboard on 127.0.0.1 with `/api/state` for live polling.
