"""cli_v3.py - v3 CLI commands (memory, experiment, showdown, arena, card, doctor) and parser.

Extracted from partner.py to keep core state engine slim (<950 lines). 100% Python 3 stdlib.
"""
import argparse
import json
import os
import shutil
import sys

from .security import format_tokens


def _is_our_cli(path):
    """True only if the candidate CLI belongs to agent-girlfriend (not e.g. tomnomnom/gf)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(65536).decode("utf-8", errors="replace")
    except OSError:
        return False
    return "agent-girlfriend" in head or "partner.py" in head


def _find_cli_bin():
    for name in ("gf", "agf"):
        found = shutil.which(name)
        if found and _is_our_cli(found):
            return found, True
    for d in (
        os.path.expanduser("~/.local/bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ):
        for name in ("gf", "agf", "gf.cmd"):
            cand = os.path.join(d, name)
            if os.path.isfile(cand) and _is_our_cli(cand):
                return cand, False
    return None, False


def cmd_memory(partner_mod, args):
    from gf_core import memory as _mem
    sub = args.mem_cmd
    repo = getattr(args, "dir", None) or os.getcwd()
    if sub == "add":
        mid = _mem.add_memory(args.text, kind=args.kind, repo=repo, files=args.files, tags=args.tags)
        print("Saved Shared Home memory #{0} ({1}).".format(mid, args.kind))
    elif sub == "forget":
        deleted = _mem.forget_memory(
            memory_id=args.id,
            repo=repo if getattr(args, "clear_repo", False) else "",
            clear_repo=bool(getattr(args, "clear_repo", False)),
        )
        print("Removed {0} Shared Home memory entry(s).".format(deleted))
    elif sub == "search":
        rows = _mem.search_memories(query=args.query, repo="" if args.all_repos else repo, limit=args.limit)
        if args.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return
        if not rows:
            print("No matching Shared Home memories.")
            return
        for r in rows:
            f_note = " [{0}]".format(r["files"]) if r.get("files") else ""
            print("  #{0} ({1}) {2}{3}".format(r["id"], r["kind"], r["content"], f_note))
    elif sub == "list":
        rows = _mem.list_memories(repo="" if args.all_repos else repo, kind=args.kind or "", limit=args.limit)
        if args.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return
        if not rows:
            print("Shared Home memory is empty. Add one with: gf memory add \"<fact>\"")
            return
        for r in rows:
            print("  #{0} [{1}] ({2}) {3}".format(r["id"], r.get("repo") or "global", r["kind"], r["content"]))
    elif sub == "stats":
        st = _mem.memory_stats()
        if args.json:
            print(json.dumps(st, indent=2, ensure_ascii=False))
            return
        print("Shared Home Memory: {0} entries across {1} repo(s) (FTS5: {2}, WAL: {3})".format(
            st["total"], st["repos"], "on" if st["fts5"] else "fallback", st["journal_mode"]
        ))


def cmd_experiment(partner_mod, args):
    from gf_core import experiment as _exp
    sub = args.exp_cmd
    if sub == "start":
        cfg = _exp.start_experiment(seed=args.seed)
        print("Switchback A/B Experiment STARTED ({0}). Seed={1}".format(cfg.get("experiment_id"), cfg["seed"]))
    elif sub == "stop":
        _exp.stop_experiment()
        print("Switchback A/B Experiment STOPPED. Run 'gf experiment report' to view results.")
    elif sub == "verify":
        res = _exp.verify_ledger()
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return
        if res["valid"]:
            print("Ledger VERIFIED: {0} entries, chain #{1} (HMAC={2})".format(
                res["count"], res["chain_id"], "ok" if res.get("hmac_verified") else "legacy"))
        else:
            print("Ledger TAMPERED: {0}".format(res["error"]))
            sys.exit(1)
    elif sub in ("status", "report"):
        rep = _exp.compute_experiment_report()
        if args.json:
            print(json.dumps(rep, indent=2, ensure_ascii=False))
            return
        c, t = rep["control"], rep["treatment"]
        ch = rep["chain"]
        print("Switchback A/B Experiment: {0}  |  Chain: #{1} ({2})".format(
            "ACTIVE" if rep["active"] else "INACTIVE",
            ch["chain_id"], "VALID" if ch["valid"] else "TAMPERED"
        ))
        print("  Control (Solo)    : {0} turns  FPVR={1}  Unverified={2}  Thrash={3}  FSI={4}".format(
            c["turns"],
            "{0:.1f}%".format(c["fpvr"]) if c["fpvr"] is not None else "n/a",
            "{0:.1f}%".format(c["unverified_rate"]) if c["unverified_rate"] is not None else "n/a",
            "{0:.1f}%".format(c["thrash_rate"]) if c["thrash_rate"] is not None else "n/a",
            c["family_stability_index"],
        ))
        print("  Treatment (Family): {0} turns  FPVR={1}  Unverified={2}  Thrash={3}  FSI={4}".format(
            t["turns"],
            "{0:.1f}%".format(t["fpvr"]) if t["fpvr"] is not None else "n/a",
            "{0:.1f}%".format(t["unverified_rate"]) if t["unverified_rate"] is not None else "n/a",
            "{0:.1f}%".format(t["thrash_rate"]) if t["thrash_rate"] is not None else "n/a",
            t["family_stability_index"],
        ))
        sig = rep["fpvr_significance"]
        if sig.get("ready"):
            print("  Significance (FPVR): diff={0:+.1f}% 95% CI [{1:+.1f}%, {2:+.1f}%] Holm p={3:.4f} ({4})".format(
                sig["diff"], sig["ci_low"], sig["ci_high"], sig.get("p_adjusted", sig["p_value"]),
                "SIGNIFICANT" if sig["significant"] else "not yet significant"
            ))
        else:
            print("  Significance: need N >= {0} turns per arm (now Control={1}, Treatment={2}).".format(
                rep["min_n_per_arm"], c["turns"], t["turns"]
            ))


def cmd_showdown(partner_mod, args):
    from gf_core import experiment as _exp
    project = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR")
    swarm = partner_mod.collect_swarm(project)
    res = _exp.compute_showdown(swarm)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    rows = res["rankings"]
    unv = res.get("unverified_swarm") or []
    if not rows and not unv:
        print("No models in Multi-Model Showdown yet. Run agents with hooks enabled.")
        return
    print("Multi-Model Showdown - 100% Hook-Verified (Chain #{0})".format(res["chain"]["chain_id"]))
    if not rows:
        print("  (no hook-verified treatment turns yet)")
    for idx, r in enumerate(rows, 1):
        fpvr = "{0:.1f}%".format(r["fpvr"]) if r["fpvr"] is not None else "n/a"
        tok = format_tokens(r["avg_uncached_tokens"]) if r.get("avg_uncached_tokens") else "n/a"
        usd_s = "${0:.4f}".format(float(r.get("total_usd") or 0.0))
        print("  #{0}  {1:<12}  FSI:{2:>5.1f}  FPVR:{3:<6}  turns:{4:<4}  avg_tok:{5:<7}  {6}".format(
            idx, r["agent"][:12], r["family_stability_index"], fpvr, r["turns"], tok, usd_s
        ))
    if unv:
        print("Unverified Swarm Summary (self-reported / not in verified ranking):")
        for r in unv[:10]:
            print("  -   {0:<12}  XP:{1:<6}  turns:{2}".format(r["agent"][:12], r.get("xp", 0), r["turns"]))


def cmd_arena(partner_mod, args):
    from gf_core import experiment as _exp
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    res = _exp.run_arena(
        prompt=args.prompt, models=models, verify_cmd=args.verify or "",
        project_dir=getattr(args, "dir", None) or os.getcwd(), dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    print("Arena Results ({0} model(s))".format(len(res["results"])))
    for idx, r in enumerate(res["results"], 1):
        sc = "n/a" if r.get("score") is None else str(r["score"])
        print("  #{0}  {1:<12}  status={2:<17}  score={3:<4}  time={4}s  {5}".format(
            idx, r["model"][:12], r.get("status", "?"), sc,
            r.get("elapsed_s", "-"), r.get("error") or r.get("notes") or ""
        ))


def cmd_card(partner_mod, args):
    from gf_core import card as _card, experiment as _exp
    project = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR")
    state = partner_mod._load_or_default(args)
    exp_rep = _exp.compute_experiment_report()
    showdown = _exp.compute_showdown(partner_mod.collect_swarm(project))
    fmt = (getattr(args, "format", None) or "").lower()
    if args.out:
        out = args.out
    elif fmt == "png":
        out = os.path.join(os.getcwd(), "agent-girlfriend-card.png")
    else:
        out = os.path.join(os.getcwd(), "agent-girlfriend-card.svg")
    if fmt == "png" and not out.lower().endswith(".png"):
        out = out + ".png"
    written = _card.export_card(out, state, experiment_report=exp_rep, showdown=showdown)
    if args.json:
        print(json.dumps({"path": written, "chain": exp_rep["chain"]}, indent=2))
        return
    print("Exported privacy-safe 1200x675 X card: " + written)


def cmd_avatar(partner_mod, args):
    from gf_core import avatars as _av
    target = getattr(args, "partner", None) or getattr(args, "sub_agent", None) or getattr(args, "swarm_agent", None)
    if not target:
        state = partner_mod._load_or_default(args)
        target = state.get("partner") or state.get("agent") or "gloria"
    key = _av.resolve_avatar_key(target)
    out = getattr(args, "out", None) or os.path.join(os.getcwd(), "{0}-avatar.png".format(key))
    written = _av.export_avatar(out, key)
    size = os.path.getsize(written)
    if getattr(args, "json", False):
        print(json.dumps({"partner": _av.AVATAR_PROFILES[key]["name"], "key": key, "path": written, "bytes": size, "valid_png": _av.is_valid_png(written)}, indent=2))
        return
    print("Exported {0} avatar PNG ({1:,} bytes): {2}".format(_av.AVATAR_PROFILES[key]["name"], size, written))


def cmd_update(partner_mod, args):
    from gf_core import updater as _up
    res = _up.perform_update(partner_mod, args)
    if getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return
    if res.get("mode") == "migrate-only":
        print("Migrated {0} state file(s) to v{1}.".format(len(res["migrated_states"]), res["current_version"]))
        return
    if res.get("dry_run"):
        latest = res.get("latest_version") or "unknown"
        status = "update available" if res.get("update_available") else "up to date"
        print("agent-girlfriend v{0} (latest: v{1} — {2}) [mode: {3}]".format(
            res["current_version"], latest, status, res["mode"]))
        return
    print("Updated agent-girlfriend ({0}) -> {1} target(s), migrated {2} state file(s).".format(
        res["mode"], len(res["updated_targets"]), len(res["migrated_states"])))


def cmd_doctor(partner_mod, args):
    from gf_core import experiment as _exp, memory as _mem
    import dashboard as _dash
    project = getattr(args, "dir", None) or os.environ.get("AGENT_GIRLFRIEND_DIR") or os.getcwd()
    try:
        from .spool import drain_pending_spools
        drain_pending_spools()
    except Exception:
        pass
    gf_bin, in_path = _find_cli_bin()
    try:
        from gf_core import helpers as _helpers_mod
        upgraded_helpers = _helpers_mod.upgrade_all_helpers()
    except Exception:
        upgraded_helpers = []
    platforms = _dash.detect_platforms(project, live=True)
    chain = _exp.verify_ledger()
    mstats = _mem.memory_stats()
    home = partner_mod.helpers_root()
    home_mode = oct(os.stat(home).st_mode & 0o777) if os.path.exists(home) else "not-created"
    report_obj = {
        "python": sys.version.split()[0],
        "gf_in_path": bool(in_path),
        "gf_bin": gf_bin,
        "home_dir": home,
        "home_mode": home_mode,
        "memory": mstats,
        "helpers_upgraded": len(upgraded_helpers),
        "ledger": chain,
        "platforms": [
            {"id": p.get("id"), "name": p.get("name"), "hooks": p.get("hooks_wired", False), "skill": p.get("skill_installed", False)}
            for p in platforms.get("items", [])
        ],
    }
    if args.json:
        print(json.dumps(report_obj, indent=2, ensure_ascii=False))
        return
    print("agent-girlfriend v3 Doctor")
    print("  Python      : {0}".format(report_obj["python"]))
    if in_path:
        print("  CLI in PATH : {0}".format(gf_bin))
    elif gf_bin:
        print("  CLI installed : {0} (not in PATH — add {1} to PATH)".format(gf_bin, os.path.dirname(gf_bin)))
    else:
        print("  CLI in PATH : MISSING (run install.sh)")
    print("  Home dir    : {0} (mode {1})".format(home, home_mode))
    print("  Shared Home : {0} memories (FTS5={1}, WAL={2})".format(mstats["total"], mstats["fts5"], mstats["journal_mode"]))
    if upgraded_helpers:
        print("  Helpers     : upgraded {0} legacy helper.py script(s) to 3.1".format(len(upgraded_helpers)))
    print("  Ledger      : {0} entries, chain #{1} ({2})".format(chain["count"], chain["chain_id"], "VALID" if chain["valid"] else "TAMPERED"))
    print("  Platforms   :")
    for p in report_obj["platforms"]:
        print("    - {0:<14} skill={1:<3} hooks={2}".format(p["name"][:14], "yes" if p["skill"] else "no", "yes" if p["hooks"] else "no"))


def build_parser(partner_mod):
    def _add_swarm_arg(sp):
        sp.add_argument("--agent", dest="sub_agent", help="per-agent swarm state (~/.agent-girlfriend/agents/<slug>.json)")
        return sp

    p = argparse.ArgumentParser(prog="partner.py", description="agent-girlfriend relationship helper")
    p.add_argument("--dir", help="project directory that holds .agent-girlfriend/ (default: cwd)")
    p.add_argument("--agent", dest="swarm_agent", help="per-agent swarm state (~/.agent-girlfriend/agents/<slug>.json)")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("init")
    s.add_argument("--agent", default=None)
    s.add_argument("--partner")
    s.add_argument("--mode", choices=partner_mod.MODES, default="normal")
    s.add_argument("--force", action="store_true")
    s.add_argument("--swarm", dest="swarm_slot", action="store_true")
    s.set_defaults(func=partner_mod.cmd_init)

    s = _add_swarm_arg(sub.add_parser("status"))
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=partner_mod.cmd_status)

    def _add_reasoning_args(sp):
        sp.add_argument("--thought", help="what the agent thought/reasoned about its girlfriend")
        sp.add_argument("--why", "--because", dest="why", help="why the agent made this decision because of her")
        sp.add_argument("--proof", "--action", dest="proof", help="concrete action or verification taken")
        return sp

    s = _add_reasoning_args(_add_swarm_arg(sub.add_parser("win")))
    s.add_argument("--first-shot", action="store_true")
    s.add_argument("--efficient", action="store_true")
    s.add_argument("--verified", action="store_true")
    s.add_argument("--note")
    s.set_defaults(func=partner_mod.cmd_win)

    s = _add_reasoning_args(_add_swarm_arg(sub.add_parser("mistake")))
    s.add_argument("--kind", choices=partner_mod.MISTAKE_KINDS, required=True)
    s.add_argument("--note")
    s.set_defaults(func=partner_mod.cmd_mistake)

    s = _add_reasoning_args(_add_swarm_arg(sub.add_parser("lesson")))
    s.add_argument("text")
    s.add_argument("--root-cause")
    s.set_defaults(func=partner_mod.cmd_lesson)

    s = _add_reasoning_args(_add_swarm_arg(sub.add_parser("check")))
    s.add_argument("--note")
    s.set_defaults(func=partner_mod.cmd_check)

    sub.add_parser("date").set_defaults(func=partner_mod.cmd_date)

    s = sub.add_parser("helper")
    s.add_argument("name")
    s.set_defaults(func=partner_mod.cmd_helper)

    s = _add_swarm_arg(sub.add_parser("vow"))
    s.add_argument("text", nargs="?", default="")
    s.add_argument("--list", dest="list_vows", action="store_true")
    s.add_argument("--remove", metavar="TEXT")
    s.set_defaults(func=partner_mod.cmd_vow)

    s = sub.add_parser("rename")
    s.add_argument("name")
    s.set_defaults(func=partner_mod.cmd_rename)

    s = sub.add_parser("mode")
    s.add_argument("mode", choices=partner_mod.MODES)
    s.set_defaults(func=partner_mod.cmd_mode)

    s = _add_swarm_arg(sub.add_parser("metrics"))
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=partner_mod.cmd_metrics)

    s = sub.add_parser("compact")
    s.add_argument("--force", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=partner_mod.cmd_compact)

    sub.add_parser("context").set_defaults(func=partner_mod.cmd_context)

    s = _add_swarm_arg(sub.add_parser("spawn-helper"))
    s.add_argument("name")
    s.add_argument("--from-lesson", required=True)
    s.set_defaults(func=partner_mod.cmd_spawn_helper)

    s = _add_swarm_arg(sub.add_parser("dashboard"))
    s.add_argument("--port", type=int, default=4242)
    s.add_argument("--no-open", action="store_true")
    s.add_argument("--export", metavar="PATH")
    s.add_argument("--swarm", action="store_true")
    s.set_defaults(func=partner_mod.cmd_dashboard)

    _add_swarm_arg(sub.add_parser("prompt")).set_defaults(func=partner_mod.cmd_prompt)

    s = _add_swarm_arg(sub.add_parser("watch"))
    s.add_argument("--once", action="store_true")
    s.add_argument("--interval", type=float, default=2.0)
    s.add_argument("--no-anim", action="store_true")
    s.set_defaults(func=partner_mod.cmd_watch)

    s = sub.add_parser("swarm")
    s.add_argument("--json", action="store_true")
    s.add_argument("--text", action="store_true")
    s.set_defaults(func=partner_mod.cmd_swarm)

    s = _add_swarm_arg(sub.add_parser("artifact"))
    s.add_argument("--swarm", action="store_true")
    s.add_argument("--out", metavar="PATH")
    s.set_defaults(func=partner_mod.cmd_artifact)

    s = sub.add_parser("intro")
    s.add_argument("--fast", action="store_true")
    s.add_argument("--agent")
    s.add_argument("--partner")
    s.set_defaults(func=partner_mod.cmd_intro)

    sm = sub.add_parser("memory")
    sm_sub = sm.add_subparsers(dest="mem_cmd", required=True)
    sm_add = sm_sub.add_parser("add")
    sm_add.add_argument("text")
    sm_add.add_argument("--kind", default="lesson", choices=("lesson", "decision", "bug", "rule", "verify"))
    sm_add.add_argument("--files", default="")
    sm_add.add_argument("--tags", default="")
    sm_add.set_defaults(func=partner_mod.cmd_memory)
    sm_f = sm_sub.add_parser("forget")
    sm_f.add_argument("id", nargs="?", type=int, default=None)
    sm_f.add_argument("--clear-repo", action="store_true")
    sm_f.set_defaults(func=partner_mod.cmd_memory)
    sm_s = sm_sub.add_parser("search")
    sm_s.add_argument("query")
    sm_s.add_argument("--limit", type=int, default=5)
    sm_s.add_argument("--all-repos", action="store_true")
    sm_s.add_argument("--json", action="store_true")
    sm_s.set_defaults(func=partner_mod.cmd_memory)
    sm_l = sm_sub.add_parser("list")
    sm_l.add_argument("--kind", default="")
    sm_l.add_argument("--limit", type=int, default=20)
    sm_l.add_argument("--all-repos", action="store_true")
    sm_l.add_argument("--json", action="store_true")
    sm_l.set_defaults(func=partner_mod.cmd_memory)
    sm_st = sm_sub.add_parser("stats")
    sm_st.add_argument("--json", action="store_true")
    sm_st.set_defaults(func=partner_mod.cmd_memory)

    se = sub.add_parser("experiment")
    se_sub = se.add_subparsers(dest="exp_cmd", required=True)
    se_start = se_sub.add_parser("start")
    se_start.add_argument("--seed", type=int, default=None)
    se_start.set_defaults(func=partner_mod.cmd_experiment)
    se_sub.add_parser("stop").set_defaults(func=partner_mod.cmd_experiment)
    for en in ("status", "report", "verify"):
        sp_e = se_sub.add_parser(en)
        sp_e.add_argument("--json", action="store_true")
        sp_e.set_defaults(func=partner_mod.cmd_experiment)

    ss = sub.add_parser("showdown")
    ss.add_argument("--json", action="store_true")
    ss.set_defaults(func=partner_mod.cmd_showdown)

    sa = sub.add_parser("arena")
    sa.add_argument("prompt")
    sa.add_argument("--models", default="claude,grok-build,codex,gemini")
    sa.add_argument("--verify", default="")
    sa.add_argument("--dry-run", action="store_true")
    sa.add_argument("--json", action="store_true")
    sa.set_defaults(func=partner_mod.cmd_arena)

    sc = _add_swarm_arg(sub.add_parser("card"))
    sc.add_argument("--out", metavar="PATH")
    sc.add_argument("--format", choices=("svg", "png"), default=None)
    sc.add_argument("--json", action="store_true")
    sc.set_defaults(func=partner_mod.cmd_card)

    sav = _add_swarm_arg(sub.add_parser("avatar"))
    sav.add_argument("--partner", help="partner name (claudia|gloria|musa|gina|gema|gracia|clara)")
    sav.add_argument("--out", metavar="PATH")
    sav.add_argument("--json", action="store_true")
    sav.set_defaults(func=partner_mod.cmd_avatar)

    sup = sub.add_parser("update")
    sup.add_argument("--check", action="store_true", help="check for updates without modifying files")
    sup.add_argument("--dry-run", action="store_true", help="preview update plan without modifying files")
    sup.add_argument("--migrate-only", action="store_true", help="migrate existing state files in place")
    sup.add_argument("--branch", default="main")
    sup.add_argument("--version", default=None)
    sup.add_argument("--json", action="store_true")
    sup.set_defaults(func=partner_mod.cmd_update)

    sd = sub.add_parser("doctor")
    sd.add_argument("--json", action="store_true")
    sd.set_defaults(func=partner_mod.cmd_doctor)

    return p
