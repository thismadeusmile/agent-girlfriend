"""scoring.py - Hook turn scoring, metrics aggregation, and lessons compaction.

Extracted from partner.py to keep core CLI slim (<950 lines). 100% Python 3 stdlib.
"""
import json
import os
import re
import sys

from .security import atomic_write_text, redact_secrets

SECTION_RE = re.compile(r"^## (.+)$", re.M)


def apply_hook_turn(partner_mod, args, turn):
    with partner_mod.StateLock(args):
        return _apply_hook_turn_locked(partner_mod, args, turn)


def _apply_hook_turn_locked(partner_mod, args, turn):
    sp = partner_mod.resolve_existing_state_path(args)
    if not os.path.exists(sp):
        return None
    with open(sp, "r", encoding="utf-8") as fh:
        state = partner_mod.migrate(json.load(fh))
    events = []
    mood_before = state["mood"]
    stage_before = state.get("stage", partner_mod.stage_for(state.get("xp", 0)))
    arm = str(turn.get("arm") or "none").lower()

    tool_calls = int(turn.get("tool_calls") or 0)
    tool_errors = int(turn.get("tool_errors") if turn.get("tool_errors") is not None else (turn.get("errors") or 0))
    repeated = int(turn.get("repeated_errors") if turn.get("repeated_errors") is not None else (1 if turn.get("repeated_error") else 0))
    v_runs = int(turn.get("verification_runs") if turn.get("verification_runs") is not None else (turn.get("verify_runs") or 0))
    v_pass = int(turn.get("verification_passes") if turn.get("verification_passes") is not None else (turn.get("verify_passed") or 0))
    v_fail = int(turn.get("verification_fails") if turn.get("verification_fails") is not None else (turn.get("verify_failed") or 0))
    explicit_result = turn.get("result")
    last_v = turn.get("last_verification")
    if explicit_result == "unverified":
        last_v = None
    elif last_v is None and v_runs > 0:
        last_v = "pass" if v_pass > 0 and v_fail == 0 else ("fail" if v_fail > 0 else ("pass" if v_pass > 0 else None))
    edits = int(turn.get("file_edits") if turn.get("file_edits") is not None else (turn.get("edits") or 0))
    tokens = turn.get("tokens") or None
    total = turn.get("uncached_tokens")
    if total is None:
        total = turn.get("tokens_turn")
    if total is None and isinstance(tokens, dict):
        total = tokens.get("total")
    cache_read = int(turn.get("cache_read_tokens") or 0)
    baseline = turn.get("baseline_tokens")
    if total and isinstance(total, (int, float)) and total > 0:
        state["uncached_tokens_total"] = int(state.get("uncached_tokens_total") or 0) + int(total)
    if cache_read > 0:
        state["cache_read_tokens_total"] = int(state.get("cache_read_tokens_total") or 0) + cache_read

    verified = (last_v == "pass")
    delta_pct = None
    if total and baseline:
        delta_pct = round((total - baseline) * 100.0 / baseline, 1)
    efficient = delta_pct is not None and delta_pct <= -10.0
    wasteful = delta_pct is not None and delta_pct >= 50.0

    result = None
    kind = None
    gained = 0
    if explicit_result == "unverified":
        result, kind = "mistake", "unverified"
    elif last_v == "fail":
        result, kind = "mistake", "bug"
    elif repeated > 0 and explicit_result != "win":
        result, kind = "mistake", "repeated"
    elif edits > 0 and v_runs == 0:
        result, kind = "mistake", "unverified"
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
        if verified:
            state["heartbroken_strikes"] = 0
            if state.get("relationship_status") in ("divorced", "broken_up"):
                state["relationship_status"] = "rebuilding"
        if efficient:
            state["efficiency_streak"] += 1
            state["time_together"] += 1
        else:
            state["efficiency_streak"] = 0
        if arm != "control" and first_shot and verified:
            state["time_together"] += 1
            partner_mod.mood_shift(state, 1)
            if mood_before in ("annoyed", "distant", "heartbroken"):
                state["reconquista_streak"] = int(state.get("reconquista_streak") or 0) + 1
                if state["reconquista_streak"] >= 3:
                    state["mood"] = "happy"
                    state["reconquista_streak"] = 0
                    partner_mod.add_event(state, events, "Trust Restored")
        if total and baseline and total < baseline:
            saved_tok = int(baseline - total)
            state["tokens_saved_total"] = int(state.get("tokens_saved_total") or 0) + saved_tok
            try:
                from gf_core import experiment as _exp
                state["savings_usd"] = round(
                    float(state.get("savings_usd") or 0.0) + _exp.estimate_usd(state.get("agent"), saved_tok, 0), 4
                )
            except Exception:
                pass
        if arm != "control" and state["efficiency_streak"] and state["efficiency_streak"] % 5 == 0:
            partner_mod.add_event(state, events, "Surprise Date")
            state["time_together"] += 2
            partner_mod.mood_shift(state, 1)
    if result == "mistake":
        table = {"bug": (6, 1), "repeated": (8, 2), "unverified": (5, 1), "wasted-tokens": (3, 1)}
        loss, drop = table[kind]
        gained = -loss
        state["xp"] = max(0, state["xp"] - loss)
        state["mistakes"] += 1
        state["streak"] = 0
        state["efficiency_streak"] = 0
        if arm != "control":
            partner_mod.mood_shift(state, -drop)
            if kind == "bug" and "First Argument" not in state["events_seen"]:
                partner_mod.add_event(state, events, "First Argument")
            if kind == "repeated":
                events.append("Repeated mistake: log a root-cause lesson")
            partner_mod.mood_event(state, events, mood_before)

    state["tasks"] += 1
    state["tasks_since_lesson"] += 1
    if arm != "control":
        partner_mod.coast_check(state, events)
    partner_mod.refresh_stage(state, events)

    note = "hook: {0} calls, {1} errors, verification {2}/{3}".format(tool_calls, tool_errors, v_pass, v_runs)
    entry = {"type": result, "xp": gained, "note": note}
    if kind:
        entry["kind"] = kind
    partner_mod.log_history(state, entry, source="hook")
    if result == "mistake" and arm != "control":
        partner_mod.check_relationship_crisis(state, events, mood_before, stage_before)
    sample = {
        "at": partner_mod.now(), "source": "hook", "result": result, "verified": verified,
        "efficient": efficient, "tool_calls": tool_calls, "tool_errors": tool_errors,
        "repeated_errors": repeated, "verification_runs": v_runs,
        "verification_passes": v_pass, "verification_fails": v_fail,
        "file_edits": edits, "session": turn.get("session"),
        "bucket": turn.get("bucket"), "arm": arm,
        "summary": turn.get("summary") or "",
        "last_verification_summary": turn.get("last_verification_summary") or "",
    }
    if kind:
        sample["kind"] = kind
    if isinstance(tokens, dict):
        sample["tokens"] = {k: tokens.get(k, 0) for k in (
            "input_tokens", "output_tokens", "cache_read_input_tokens",
            "cache_creation_input_tokens", "total")}
        sample["tokens_turn"] = turn.get("tokens_turn", total)
        sample["uncached_tokens"] = total
        if baseline:
            sample["baseline_tokens"] = round(baseline, 1)
        if delta_pct is not None:
            sample["token_delta_pct"] = delta_pct
    partner_mod.record_metric(state, sample)
    partner_mod.maybe_auto_compact(args, state)
    partner_mod.save(args, state, target_path=sp)
    return {"result": result, "kind": kind, "xp": gained, "verified": verified,
            "efficient": efficient, "token_delta_pct": delta_pct, "events": events,
            "footer": partner_mod.footer(state), "stage": state["stage"], "total_xp": state["xp"],
            "mood_changed": state["mood"] != mood_before}


def _avg(values):
    values = [v for v in values if isinstance(v, (int, float))]
    return (sum(values) / len(values)) if values else None


def compute_metrics(state):
    samples = state.get("metrics", [])
    hook = [m for m in samples if m.get("source") == "hook"]
    selfr = [m for m in samples if m.get("source", "self") == "self"]
    tok = [m.get("uncached_tokens", m.get("tokens_turn")) for m in hook if (m.get("uncached_tokens") or m.get("tokens_turn"))]
    recent = tok[-10:]
    previous = tok[-20:-10]
    rolling = _avg(recent)
    base = _avg(previous) if previous else (_avg(tok[:-1]) if len(tok) > 1 else None)
    delta = round((rolling - base) * 100.0 / base, 1) if (rolling is not None and base) else None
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


def cmd_metrics(partner_mod, args):
    state = partner_mod.load(args)
    m = compute_metrics(state)
    if args.json:
        print(json.dumps(m, indent=2))
        return
    print("{0} \u2665 {1} \u00b7 Metrics (hook-verified vs self-reported)".format(state["agent"], state["partner"]))
    print("Samples: {0} total ({1} hook-scored, Self-reported: {2}; hook share {3})".format(
        m["samples"], m["hook_scored_turns"], m["self_reported_entries"], _fmt(m["hook_share_pct"], "%")))
    print("Tokens/task (rolling 10): {0}  (baseline {1}, delta {2})".format(
        _fmt(m["rolling_avg_tokens_per_task"]), _fmt(m["baseline_tokens_per_task"]),
        _fmt(m["token_delta_vs_baseline_pct"], "%")))
    print("Verified rate (hook): {0}  |  (self-reported): {1}".format(
        _fmt(m["hook_verified_rate_pct"], "%"), _fmt(m["self_reported_verified_rate_pct"], "%")))
    print("Tool calls: {0}  |  errors: {1} ({2})  |  repeated: {3}".format(
        m["tool_calls"], m["tool_errors"], _fmt(m["tool_error_rate_pct"], "%"), m["repeated_errors"]))
    if m["hook_scored_turns"] == 0:
        print("Tip: install hooks for automatic verification & token tracking (install.sh --claude --hooks or --grok --hooks).")


def split_lessons(text):
    matches = list(SECTION_RE.finditer(text))
    if not matches:
        return text, []
    header = text[:matches[0].start()]
    sections = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections.append((m.group(1).strip(), text[m.start():end].strip()))
    return header, sections


def count_active_lessons(partner_mod, args):
    p = partner_mod.lessons_path(args)
    if not os.path.exists(p):
        return 0
    with open(p, "r", encoding="utf-8") as fh:
        _, sections = split_lessons(fh.read())
    return len(sections)


def _rule_of(block):
    for line in block.splitlines()[1:]:
        s = line.strip().lstrip("- ").strip()
        if s.lower().startswith("rule:"):
            return s[5:].strip()
    for line in block.splitlines()[1:]:
        s = line.strip().lstrip("- ").strip()
        if s and not s.lower().startswith(("stage:", "root cause:")):
            return s
    return block.splitlines()[0].lstrip("# ").strip()


def estimate_tokens(text):
    return max(1, (len(text) + 3) // 4) if text else 0


def build_context(partner_mod, args, state):
    rules = []
    lp = partner_mod.lessons_path(args)
    if os.path.exists(lp):
        with open(lp, "r", encoding="utf-8") as fh:
            _, sections = split_lessons(fh.read())
        for _, block in sections:
            r = _rule_of(block)
            if r and r not in rules:
                rules.append(r)
    lines = [
        "# {0} \u2665 {1} ({2}, {3} XP, {4})".format(
            state["agent"], state["partner"], state["stage"], state["xp"], state["mood"]),
    ]
    if state.get("vows"):
        lines.append("Vows: " + "; ".join(partner_mod._vow_display(v) for v in state["vows"][:3]))
    if state.get("family"):
        lines.append("Helpers: " + ", ".join(h.get("name", "") for h in state["family"][:5]))
    if rules:
        lines.append("Rules:")
        for r in rules[-10:]:
            cand = "\n".join(lines + ["- " + r[:110]])
            if estimate_tokens(cand) > partner_mod.CONTEXT_TOKEN_BUDGET:
                break
            lines.append("- " + r[:110])
    return "\n".join(lines) + "\n"


def compact_state(partner_mod, args, state, force=False):
    lp = partner_mod.lessons_path(args)
    ap = partner_mod.archive_path(args)
    archived = 0
    if os.path.exists(lp):
        with open(lp, "r", encoding="utf-8") as fh:
            header, sections = split_lessons(fh.read())
        deduped = []
        seen = set()
        for title, block in sections:
            rule = _rule_of(block).lower()
            if rule and rule in seen:
                continue
            seen.add(rule)
            deduped.append((title, block))
        if len(deduped) > partner_mod.MAX_ACTIVE_LESSONS:
            overflow = deduped[:-partner_mod.MAX_ACTIVE_LESSONS]
            kept = deduped[-partner_mod.MAX_ACTIVE_LESSONS:]
            archived = len(overflow)
            arch_lines = []
            if os.path.exists(ap):
                with open(ap, "r", encoding="utf-8") as fh:
                    arch_lines = fh.read().splitlines()
            else:
                arch_lines = ["# Archived Lessons", ""]
            for _, blk in overflow:
                arch_lines.append("- " + _rule_of(blk))
            arch_text = "\n".join(arch_lines) + "\n"
            if len(arch_text.encode("utf-8")) > partner_mod.MAX_ARCHIVE_BYTES:
                arch_text = "\n".join(arch_lines[-500:]) + "\n"
            atomic_write_text(ap, arch_text, mode=0o600)
            body = header.rstrip() + "\n\n" + "\n\n".join(blk for _, blk in kept) + "\n"
            atomic_write_text(lp, body, mode=0o600)
        elif force and len(deduped) < len(sections):
            body = header.rstrip() + "\n\n" + "\n\n".join(blk for _, blk in deduped) + "\n"
            atomic_write_text(lp, body, mode=0o600)
    state["history"] = state.get("history", [])[-partner_mod.MAX_HISTORY:]
    state["metrics"] = state.get("metrics", [])[-partner_mod.MAX_METRICS:]
    ctx = build_context(partner_mod, args, state)
    atomic_write_text(partner_mod.context_path(args), ctx, mode=0o600)
    comp = state.setdefault("compaction", {"runs": 0, "archived_lessons": 0, "last_at": None})
    comp["runs"] = int(comp.get("runs", 0)) + 1
    comp["archived_lessons"] = int(comp.get("archived_lessons", 0)) + archived
    comp["last_at"] = partner_mod.now()
    return {"active_lessons": count_active_lessons(partner_mod, args), "context_tokens_estimate": estimate_tokens(ctx), "archived": archived, "context_tokens": estimate_tokens(ctx), "runs": comp["runs"]}
