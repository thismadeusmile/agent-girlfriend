#!/usr/bin/env python3
"""test_v3.py - Comprehensive v3.0 test suite covering:
  1. Security hardening (XSS, DNS rebinding Host, CSRF, Content-Length, 0600/0700, symlinks,
     secret redaction, export path stripping, ANSI stripping, shlex.quote, foreign gf protection)
  2. Real-world multi-runtime & closed-loop hooks (Codex apply_patch, Gemini write_file/replace,
     Grok Build/Gracia, SessionStart/UserPromptSubmit injection, Binding Vows Stop block & loop guard,
     uncached vs cache_read token separation, zero cross-repo transcript contamination, custom verify)
  3. Product v3 (Shared Home SQLite+FTS5 WAL, Modo Reconquista, Switchback A/B Experiment + SHA-256
     chain tamper detection + bootstrap p-value, Showdown, Arena dry-run, privacy-safe X SVG Card,
     real auto-installed Family Helper)
  4. Accessibility & Onboarding (zero stale Cursor/Clara in docs, non-blocking gf/gf swarm,
     gf doctor, WCAG 2.2 AA assertions on dashboard HTML, install.sh / install.ps1 checks)
  5. Massive Scale & Swarm Stress (100+ concurrent/chained agents, multi-million/billion tokens,
     10MB+ incremental transcript parsing <30ms, 200+ couple swarm collection <25ms, bounded cleanup)
"""
import concurrent.futures
import http.client
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(REPO, "scripts")
sys.path.insert(0, SCRIPTS)

import dashboard  # noqa: E402
import hook  # noqa: E402
import hooks_config  # noqa: E402
import partner  # noqa: E402
import statusline  # noqa: E402
from gf_core import card, experiment, memory, security  # noqa: E402


class V3Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ag-v3-")
        self.home = os.path.join(self.tmp, "home")
        self.ag_home = os.path.join(self.tmp, "ag-home")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.home)
        os.makedirs(self.ag_home)
        os.makedirs(self.proj)
        self.env = dict(os.environ)
        self.env["HOME"] = self.home
        self.env["AGENT_GIRLFRIEND_HOME"] = self.ag_home
        self.env.pop("AGENT_GIRLFRIEND_DIR", None)
        self.env.pop("AGENT_GIRLFRIEND_AGENT", None)
        self._old_home = os.environ.get("AGENT_GIRLFRIEND_HOME")
        os.environ["AGENT_GIRLFRIEND_HOME"] = self.ag_home

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("AGENT_GIRLFRIEND_HOME", None)
        else:
            os.environ["AGENT_GIRLFRIEND_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_partner(self, *args, check=True):
        cmd = [sys.executable, os.path.join(SCRIPTS, "partner.py"), "--dir", self.proj] + list(args)
        r = subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=30)
        if check:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def run_hook(self, payload, *args):
        cmd = [sys.executable, os.path.join(SCRIPTS, "hook.py")] + list(args)
        r = subprocess.run(cmd, input=json.dumps(payload), env=self.env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r


class TestSecurityHardening(V3Base):
    def test_xss_escaping_in_dashboard_html(self):
        payload = {"evil": "</script><script>alert(1)</script><!--boom-->\u2028\u2029"}
        html = dashboard.render_html(payload)
        self.assertNotIn("</script><script>alert(1)", html)
        self.assertNotIn("<!--boom-->", html)
        self.assertIn(r"\u003c/script>", html)
        self.assertIn(r"\u003c!--boom-->", html)

    def test_http_server_dns_rebinding_csrf_and_content_length(self):
        self.run_partner("init", "--agent", "claude")
        srv = dashboard.make_server(self.proj, port=0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # 1. DNS rebinding Host rejected on GET
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/state", headers={"Host": "evil.attacker.com"})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 403)
            resp.read()
            conn.close()

            # 2. Valid GET includes security headers
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/healthz", headers={"Host": "127.0.0.1:{0}".format(port)})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
            self.assertIn("frame-ancestors 'none'", resp.getheader("Content-Security-Policy") or "")
            resp.read()
            conn.close()

            # 3. POST without CSRF token -> 403
            body = json.dumps({"action": "compact"}).encode("utf-8")
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/api/action", body=body, headers={
                "Host": "127.0.0.1:{0}".format(port),
                "Content-Type": "application/json",
            })
            resp = conn.getresponse()
            self.assertEqual(resp.status, 403)
            resp.read()
            conn.close()

            # 4. POST with negative Content-Length -> 400
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.putrequest("POST", "/api/action")
            conn.putheader("Host", "127.0.0.1:{0}".format(port))
            conn.putheader("Content-Type", "application/json")
            conn.putheader("X-GF-Token", srv.csrf_token)
            conn.putheader("Content-Length", "-5")
            conn.endheaders()
            resp = conn.getresponse()
            self.assertEqual(resp.status, 400)
            resp.read()
            conn.close()

            # 5. POST with valid CSRF token -> 200
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/api/action", body=body, headers={
                "Host": "127.0.0.1:{0}".format(port),
                "Content-Type": "application/json",
                "X-GF-Token": srv.csrf_token,
            })
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            resp.read()
            conn.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_permissions_0600_symlink_preservation_and_secret_redaction(self):
        self.run_partner("init", "--agent", "claude")
        sp = os.path.join(self.proj, ".agent-girlfriend", "state.json")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(sp).st_mode), 0o600)

        # hooks_config.save preserves 0600 and does not break symlinks
        real_cfg = os.path.join(self.tmp, "real-settings.json")
        link_cfg = os.path.join(self.tmp, "link-settings.json")
        with open(real_cfg, "w", encoding="utf-8") as fh:
            json.dump({"existing": True}, fh)
        os.chmod(real_cfg, 0o600)
        os.symlink(real_cfg, link_cfg)
        hooks_config.save(link_cfg, {"existing": True, "hooks": {}}, True)
        self.assertTrue(os.path.islink(link_cfg))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(real_cfg).st_mode), 0o600)

        # Secret redaction
        red = security.redact_secrets(
            "curl -H 'Authorization: Bearer sk-1234567890abcdef123456' https://admin:superpass@api.local/v1?token=ghp_abcdef1234567890abcd"
        )
        self.assertNotIn("sk-1234567890abcdef123456", red)
        self.assertNotIn("superpass", red)
        self.assertNotIn("ghp_abcdef1234567890abcd", red)

    def test_export_strips_private_paths_and_ansi_sanitized_in_statusline(self):
        self.run_partner("init", "--agent", "claude")
        payload = dashboard.collect(self.proj, live=False, export_safe=True)
        self.assertIsNone(payload["state_path"])
        for c in payload["swarm"]["couples"]:
            self.assertNotIn("path", c)

        dirty_state = {"partner": "Claudia\x1b]2;PWNED\x07\x1b[31m", "stage": "Official", "xp": 200, "mood": "happy"}
        out = statusline.format_statusline(dirty_state, plain=True)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("PWNED", out)

    def test_hooks_config_shlex_quoting_and_foreign_gf_protection(self):
        weird_dir = os.path.join(self.tmp, "dir with 'quotes' | pipe")
        os.makedirs(os.path.join(weird_dir, "scripts"))
        cfg = os.path.join(self.tmp, "settings.json")
        r = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "hooks_config.py"), "install",
             "--agent", "grok-build", "--file", cfg, "--python", sys.executable, "--skill-dir", weird_dir],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.load(open(cfg, "r", encoding="utf-8"))
        cmd = data["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn("hook.py", cmd)

        # Foreign gf binary must NOT be overwritten by install.sh
        bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(bin_dir)
        foreign_gf = os.path.join(bin_dir, "gf")
        with open(foreign_gf, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\necho tomnomnom-gf\n")
        os.chmod(foreign_gf, 0o755)
        env2 = dict(self.env, AGENT_GIRLFRIEND_BIN_DIR=bin_dir)
        r2 = subprocess.run(
            ["bash", os.path.join(SCRIPTS, "install.sh"), "--grok", "--no-path-edit", "--no-init"],
            env=env2, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("tomnomnom-gf", open(foreign_gf).read())
        self.assertTrue(os.path.exists(os.path.join(bin_dir, "agf")))

        # gf wrapper must NOT execute $PWD/scripts/partner.py without --local
        fake_repo = os.path.join(self.tmp, "untrusted")
        os.makedirs(os.path.join(fake_repo, "scripts"))
        with open(os.path.join(fake_repo, "scripts", "partner.py"), "w", encoding="utf-8") as fh:
            fh.write("print('UNTRUSTED_CWD_EXEC')\n")
        gf_copy = os.path.join(self.tmp, "gf_isolated")
        shutil.copy2(os.path.join(SCRIPTS, "gf"), gf_copy)
        os.chmod(gf_copy, 0o755)
        env3 = dict(self.env, HOME=os.path.join(self.tmp, "empty_home"))
        os.makedirs(env3["HOME"])
        r3 = subprocess.run([gf_copy, "status"], cwd=fake_repo, env=env3, capture_output=True, text=True)
        self.assertNotIn("UNTRUSTED_CWD_EXEC", r3.stdout)
        self.assertNotEqual(r3.returncode, 0)


class TestRealWorldMultiRuntimeAndClosedLoop(V3Base):
    def test_codex_apply_patch_and_gemini_write_file_counted_as_edits(self):
        self.run_partner("init", "--agent", "codex")
        self.run_hook({
            "hook_event_name": "PostToolUse", "session_id": "cx1", "cwd": self.proj,
            "tool_name": "apply_patch", "tool_input": {"patch": "*** Update File: app.py\n+x=1"},
        }, "codex")
        self.run_hook({"hook_event_name": "Stop", "session_id": "cx1", "cwd": self.proj}, "codex")
        st = json.load(open(os.path.join(self.proj, ".agent-girlfriend", "state.json")))
        self.assertEqual(st["history"][-1]["kind"], "unverified")

        # Gemini write_file also counted as edit
        self.run_hook({
            "hook_event_name": "AfterTool", "session_id": "gm2", "cwd": self.proj,
            "tool_name": "write_file", "tool_input": {"path": "main.py"},
        }, "gemini")
        self.run_hook({"hook_event_name": "AfterAgent", "session_id": "gm2", "cwd": self.proj}, "gemini")
        st = json.load(open(os.path.join(self.proj, ".agent-girlfriend", "state.json")))
        self.assertEqual(st["history"][-1]["kind"], "unverified")

    def test_closed_loop_session_start_injection_and_binding_vow_stop_block(self):
        self.run_partner("init", "--agent", "grok-build")
        self.assertEqual(partner.partner_for("grok-build"), "Gracia")
        self.run_partner("vow", "no-unverified-edits")
        self.run_partner("memory", "add", "Always run pytest on auth changes", "--kind", "rule", "--files", "auth.py")

        # 1. UserPromptSubmit returns compact Shared Home context (<250 tokens)
        r = self.run_hook({
            "hook_event_name": "UserPromptSubmit", "session_id": "gb1", "cwd": self.proj,
            "prompt": "Fix auth.py login bug",
        }, "grok-build")
        out = json.loads(r.stdout)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Gracia", ctx)
        self.assertIn("Binding Vows", ctx)
        self.assertIn("Always run pytest", ctx)
        self.assertLessEqual(len(ctx), 1000)

        # 2. Edit without verification triggers Binding Vow BLOCK at Stop (once!)
        self.run_hook({
            "hook_event_name": "PostToolUse", "session_id": "gb1", "cwd": self.proj,
            "tool_name": "Edit", "tool_input": {"file_path": "auth.py"},
        }, "grok-build")
        r_block = self.run_hook({"hook_event_name": "Stop", "session_id": "gb1", "cwd": self.proj}, "grok-build")
        blk = json.loads(r_block.stdout)
        self.assertEqual(blk["decision"], "block")
        self.assertIn("Binding Vow", blk["reason"])

        # 3. Second Stop with stop_hook_active=True MUST NOT infinite-loop
        r_second = self.run_hook({
            "hook_event_name": "Stop", "session_id": "gb1", "cwd": self.proj, "stop_hook_active": True
        }, "grok-build")
        self.assertEqual(r_second.stdout.strip(), "")

    def test_uncached_vs_cache_read_separation_and_no_cross_project_pollution(self):
        self.run_partner("init", "--agent", "claude")
        tp = os.path.join(self.tmp, "t1.jsonl")
        with open(tp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"message": {"id": "m1", "usage": {
                "input_tokens": 80, "output_tokens": 30, "cache_read_input_tokens": 20500
            }}}) + "\n")
        self.run_hook({
            "hook_event_name": "PostToolUse", "session_id": "tok1", "cwd": self.proj,
            "tool_name": "Bash", "tool_input": {"command": "./verify.sh"},
            "tool_response": {"exit_code": 0, "stdout": "OK"},
        }, "claude")
        self.run_hook({
            "hook_event_name": "Stop", "session_id": "tok1", "cwd": self.proj, "transcript_path": tp
        }, "claude")
        st = json.load(open(os.path.join(self.proj, ".agent-girlfriend", "state.json")))
        m = st["metrics"][-1]
        self.assertEqual(m["tokens"]["total"], 110)  # NOT 20,610!
        self.assertEqual(m["tokens"]["cache_read_input_tokens"], 20500)

        # Unrelated project transcript in ~/.claude/projects/other/other.jsonl must NEVER pollute
        other_dir = os.path.join(self.home, ".claude", "projects", "other-repo")
        os.makedirs(other_dir)
        with open(os.path.join(other_dir, "unrelated-sid.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"usage": {"input_tokens": 100000, "output_tokens": 5000}}) + "\n")
        self.assertIsNone(hook.find_transcript({"session_id": "brand-new-sid"}, {}, self.proj))

    def test_custom_verification_patterns(self):
        self.assertTrue(hook.is_verification_command("./verify_all.sh", self.proj))
        self.assertTrue(hook.is_verification_command("curl -sf http://127.0.0.1:8080/health", self.proj))
        cfg_dir = os.path.join(self.proj, ".agent-girlfriend")
        os.makedirs(cfg_dir, exist_ok=True)
        with open(os.path.join(cfg_dir, "config.json"), "w", encoding="utf-8") as fh:
            json.dump({"verify_patterns": [r"\bmy_custom_smoke\b"]}, fh)
        hook._CUSTOM_VERIFY_CACHE.clear()
        self.assertTrue(hook.is_verification_command("my_custom_smoke --fast", self.proj))


class TestProductV3ScientificAndViral(V3Base):
    def test_shared_home_memory_experiment_chain_tamper_showdown_arena_card_and_helper(self):
        self.run_partner("init", "--agent", "grok-build")
        self.run_partner("experiment", "start", "--seed", "7")

        # Populate N=22 control & N=22 treatment hook-verified ledger entries
        for i in range(22):
            experiment.append_ledger_entry({
                "agent": "claude", "arm": "control", "source": "hook", "bucket": "micro", "session_key": "c-sess-" + str(i % 11),
                "result": "win" if i < 12 else "unverified", "verified": i < 12,
                "edits": 2, "files_changed": 1, "loc_changed": 20, "git_diff_hash": "a" * 16,
                "verify_exit": 0 if i < 12 else None, "uncached_tokens": 1800, "cache_read_tokens": 500,
                "usd": 0.016, "thrash": i >= 18, "rework": False,
            })
            experiment.append_ledger_entry({
                "agent": "grok-build", "arm": "treatment", "source": "hook", "bucket": "micro", "session_key": "t-sess-" + str(i % 11),
                "result": "win" if i < 20 else "mistake", "verified": i < 20,
                "edits": 2, "files_changed": 1, "loc_changed": 20, "git_diff_hash": "b" * 16,
                "verify_exit": 0 if i < 20 else 1, "uncached_tokens": 1100, "cache_read_tokens": 400,
                "usd": 0.0055, "thrash": False, "rework": False,
            })

        # Verify chain integrity & bootstrap statistical significance
        rep = experiment.compute_experiment_report()
        self.assertTrue(rep["certified_hook_verified"])
        self.assertTrue(rep["fpvr_significance"]["ready"])
        self.assertTrue(rep["fpvr_significance"]["significant"])
        self.assertGreater(rep["treatment"]["fpvr"], rep["control"]["fpvr"])

        # Showdown & privacy-safe 1200x675 SVG card
        sd = self.run_partner("showdown", "--json")
        sd_data = json.loads(sd.stdout)
        self.assertEqual(sd_data["rankings"][0]["agent"], "grok-build")

        card_out = os.path.join(self.tmp, "card.svg")
        self.run_partner("card", "--out", card_out)
        svg = open(card_out, "r", encoding="utf-8").read()
        self.assertIn('width="1200" height="675"', svg)
        self.assertIn("100% HOOK-VERIFIED · CHAIN #", svg)
        self.assertNotIn(self.tmp, svg)  # ZERO local filesystem paths leaked!

        # Arena dry-run
        ar = self.run_partner("arena", "Fix lint", "--models", "claude,grok-build", "--dry-run", "--json")
        ar_data = json.loads(ar.stdout)
        self.assertEqual(len(ar_data["results"]), 2)
        self.assertTrue(all(r["status"] == "dry_run" and r["score"] is None for r in ar_data["results"]))

        # Real auto-installed Family Helper with safe YAML/Python & --prevented counter
        os.makedirs(os.path.join(self.home, ".agents", "skills"), exist_ok=True)
        self.run_partner("spawn-helper", "Quote \"Safe\" Check", "--from-lesson", "Always run pytest before commit")
        slug = partner.slugify("Quote \"Safe\" Check")
        helper_py = os.path.join(self.ag_home, "helpers", slug, "helper.py")
        self.assertTrue(os.path.isfile(helper_py))
        r_h = subprocess.run([sys.executable, helper_py, "--prevented"], capture_output=True, text=True)
        self.assertEqual(r_h.returncode, 0, r_h.stderr)
        self.assertIn("prevented: 1", r_h.stdout)
        self.assertTrue(os.path.islink(os.path.join(self.home, ".agents", "skills", "gf-helper-" + slug)))

        # Tamper detection on SHA-256 ledger
        lp = experiment.ledger_path()
        raw = open(lp, "r", encoding="utf-8").read()
        with open(lp, "w", encoding="utf-8") as fh:
            fh.write(raw.replace('"uncached_tokens":1800', '"uncached_tokens":9999', 1))
        self.assertFalse(experiment.verify_ledger()["valid"])


class TestAccessibilityAndOnboarding(V3Base):
    def test_wcag_aa_dashboard_and_nonblocking_cli_and_doctor(self):
        self.run_partner("init", "--agent", "grok-build")
        html = dashboard.render_html(dashboard.collect(self.proj, export_safe=True))
        self.assertIn(":focus-visible", html)
        self.assertIn('role="progressbar"', html)
        self.assertIn('role="status" aria-live="polite"', html)
        self.assertIn("hidden inert", html)
        self.assertIn("prefers-reduced-motion: reduce", html)
        self.assertIn("--ink-muted:#595368;", html)
        self.assertNotIn("Cursor ♥ Clara", html)

        # gf with no args and gf swarm never hang!
        gf_bin = os.path.join(SCRIPTS, "gf")
        r_noarg = subprocess.run([gf_bin], env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(r_noarg.returncode, 0)
        self.assertIn("gf doctor", r_noarg.stdout)

        r_bad = subprocess.run([gf_bin, "not-a-real-cmd"], env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(r_bad.returncode, 2)
        self.assertIn("unknown command", r_bad.stderr)

        r_doc = self.run_partner("doctor", "--json")
        doc = json.loads(r_doc.stdout)
        self.assertTrue(doc["ledger"]["valid"])
        self.assertEqual(doc["memory"]["journal_mode"].lower(), "wal")

        # Windows PowerShell installer exists
        self.assertTrue(os.path.isfile(os.path.join(SCRIPTS, "install.ps1")))
        self.assertTrue(os.path.isfile(os.path.join(SCRIPTS, "gf.cmd")))


class TestMassiveScaleAndSwarmStress(V3Base):
    def test_100_concurrent_chained_agents_no_deadlock_or_corruption(self):
        """Simulate 100 simultaneous subagents/chained agents writing sessions, home.db, and ledger."""
        self.run_partner("init", "--agent", "claude")

        def worker(i):
            sid = "swarm-agent-{0}".format(i)
            hook.process({
                "hook_event_name": "PostToolUse", "session_id": sid, "parent_session_id": "root-0",
                "cwd": self.proj, "tool_name": "Bash", "tool_input": {"command": "pytest -q"},
                "tool_response": {"exit_code": 0, "stdout": "3 passed"},
            }, ["claude"])
            memory.add_memory("Concurrent fact #{0}".format(i), kind="decision", repo=self.proj, agent="claude")
            return i

        with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
            res = list(pool.map(worker, range(100)))
        self.assertEqual(len(res), 100)
        st = memory.memory_stats()
        self.assertEqual(st["total"], 100)
        self.assertEqual(st["journal_mode"].lower(), "wal")

        # Bounded session & lock cleanup
        hook.cleanup_sessions()
        sfiles = os.listdir(hook.sessions_dir())
        self.assertLessEqual(len([f for f in sfiles if f.endswith(".json")]), hook.MAX_SESSION_FILES)

    def test_multimillion_tokens_and_10mb_incremental_transcript_under_30ms(self):
        self.assertEqual(security.format_tokens(1_400_000), "1.4M")
        self.assertEqual(security.format_tokens(250_800_000), "250.8M")
        self.assertEqual(security.format_tokens(1_200_000_000), "1.2B")

        # Create a 10+ MB JSONL transcript
        big_tp = os.path.join(self.tmp, "giant.jsonl")
        pad = "x" * 900
        with open(big_tp, "w", encoding="utf-8") as fh:
            for i in range(11500):
                fh.write(json.dumps({"type": "log", "i": i, "pad": pad}) + "\n")
            fh.write(json.dumps({"message": {"id": "m1", "usage": {"input_tokens": 500000, "output_tokens": 25000}}}) + "\n")
        self.assertGreater(os.path.getsize(big_tp), 10 * 1024 * 1024)

        sess = {"transcript_offset": 0, "transcript_inode": 0, "tokens_cumulative": 0, "cache_read_cumulative": 0}
        du1, _, _ = hook.read_transcript_delta(big_tp, sess)
        self.assertEqual(du1, 525000)

        # Append one new turn and verify incremental seek(offset) completes in < 30 ms!
        with open(big_tp, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"message": {"id": "m2", "usage": {"input_tokens": 1_200_000, "output_tokens": 50_000}}}) + "\n")
        t0 = time.perf_counter()
        du2, _, _ = hook.read_transcript_delta(big_tp, sess)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(du2, 1_250_000)
        self.assertLess(elapsed_ms, 30.0, "Incremental 10MB+ transcript read took {0:.1f}ms".format(elapsed_ms))

    def test_200_couple_swarm_collection_mtime_cached_and_no_double_count(self):
        adir = partner.agents_dir()
        os.makedirs(adir, exist_ok=True)
        for i in range(200):
            st = {
                "agent": "worker-{0}".format(i), "partner": "Partner{0}".format(i),
                "xp": 100 + i, "stage": "Dating", "mood": "happy", "streak": 2,
                "tasks": 5, "wins": 4, "mistakes": 1, "metrics": [], "history": [],
                "family": [{"name": "Check Links", "slug": "check-links"}],
                "helpers": ["Check Links"],  # same helper name -> MUST NOT double-count!
            }
            with open(os.path.join(adir, "worker-{0}.json".format(i)), "w", encoding="utf-8") as fh:
                json.dump(st, fh)

        partner._SWARM_CACHE.clear()
        s1 = partner.collect_swarm(self.proj)
        self.assertEqual(s1["summary"]["total_couples"], 200)
        self.assertEqual(s1["couples"][0]["family_count"], 1)  # NOT 2!

        # Cached second poll must be blazing fast (< 25 ms)
        t0 = time.perf_counter()
        s2 = partner.collect_swarm(self.proj)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(s2["summary"]["total_couples"], 200)
        self.assertLess(elapsed_ms, 25.0, "Cached 200-couple swarm collect took {0:.1f}ms".format(elapsed_ms))




class TestRound2AndClaudeMemHardening(unittest.TestCase):
    """Comprehensive Round 2 + all 8 documented claude-mem historical regression protections."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gf-r2-test-")
        self.home = os.path.join(self.tmp, "home")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(self.proj, exist_ok=True)
        self.orig_home = os.environ.get("AGENT_GIRLFRIEND_HOME")
        os.environ["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env = os.environ.copy()
        self.env["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env["HOME"] = self.home

    def tearDown(self):
        if self.orig_home is None:
            os.environ.pop("AGENT_GIRLFRIEND_HOME", None)
        else:
            os.environ["AGENT_GIRLFRIEND_HOME"] = self.orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_hook(self, payload, agent="claude"):
        return subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "hook.py"), agent],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            env=self.env,
            cwd=self.proj,
        )

    def test_01_private_tags_expanded_secrets_and_bare_credential_commands(self):
        from gf_core.security import redact_secrets, is_sensitive_command, strip_ansi, atomic_write_text

        # <private>...</private> stripping + fail-closed unclosed tag
        s = "Public note <private>super secret salary 999999</private> end."
        cleaned = redact_secrets(s)
        self.assertNotIn("super secret", cleaned)
        self.assertNotIn("<private>", cleaned)
        self.assertIn("Public note", cleaned)
        unclosed = redact_secrets("Before <private>leaked secret forever")
        self.assertNotIn("leaked secret", unclosed)

        # Expanded secret redaction: Anthropic, AWS, prefixless env, JWT, Bearer, CLI flags
        sample = (
            "sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456 "
            "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY "
            "MY_SECRET=supersecretvalue123 "
            "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123def456 "
            "--password mypass123"
        )
        red = redact_secrets(sample)
        for leak in ("sk-ant-api03", "wJalrXUtnFEMI", "supersecretvalue123", "eyJhbGciOiJIUzI1Ni", "mypass123"):
            self.assertNotIn(leak, red)

        # Bare-credential command exclusion
        self.assertTrue(is_sensitive_command("kubectl get secret prod-db -o yaml"))
        self.assertTrue(is_sensitive_command("printenv"))
        self.assertTrue(is_sensitive_command("gh auth token"))
        self.assertTrue(is_sensitive_command("aws sts get-session-token"))
        self.assertFalse(is_sensitive_command("pytest -q"))

        # C1 control + bidi override stripping
        dirty = "ok\x9b31mred\u202eevil\u2066bidi"
        self.assertEqual(strip_ansi(dirty), "okredevilbidi")

        # Non-empty atomic write guard (#2612)
        with self.assertRaises(ValueError):
            atomic_write_text(os.path.join(self.tmp, "empty.txt"), "", require_non_empty=True)

    def test_02_sqlite_pragmas_bounded_4096_cap_pruning_and_memory_precision(self):
        import sqlite3
        from gf_core import memory

        mid = memory.add_memory("x" * 6000 + " <private>secret</private>", kind="lesson", repo=self.proj, agent="claude")
        self.assertGreater(mid, 0)

        con = sqlite3.connect(memory.db_path())
        try:
            # Verify auto_vacuum = INCREMENTAL (2)
            av = con.execute("PRAGMA auto_vacuum").fetchone()[0]
            self.assertEqual(av, 2)
            row = con.execute("SELECT content, hits, retrievals FROM memories WHERE id = ?", (mid,)).fetchone()
            self.assertLessEqual(len(row[0]), 4096)
            self.assertNotIn("secret", row[0])
        finally:
            con.close()

        # Precision-first search: irrelevant query returns [] (ZERO irrelevant fallback!)
        memory.add_memory("Always run pytest after editing auth.py", kind="lesson", repo=self.proj, agent="claude")
        irrel = memory.search_memories(query="quantum_flux_capacitor_xyz987", repo=self.proj, limit=5)
        self.assertEqual(irrel, [])

        # Relevant search increments retrievals (NOT hits!)
        hits_res = memory.search_memories(query="pytest auth.py", repo=self.proj, limit=5)
        self.assertGreaterEqual(len(hits_res), 1)
        con = sqlite3.connect(memory.db_path())
        try:
            r = con.execute("SELECT hits, retrievals FROM memories WHERE id = ?", (hits_res[0]["id"],)).fetchone()
            self.assertEqual(r[0], 0)
            self.assertGreaterEqual(r[1], 1)
        finally:
            con.close()

        # forget_memory deletes exact row
        deleted = memory.forget_memory(memory_id=mid)
        self.assertEqual(deleted, 1)

        # Pruning cap (#2793)
        for i in range(12):
            memory.add_memory("Bulk observation number {0} for pruning test".format(i), kind="observation", repo=self.proj, agent="claude")
        pruned = memory.prune_old_memories(max_rows=5)
        self.assertGreaterEqual(pruned, 7)

    def test_03_missing_session_id_and_stale_session_finalization(self):
        from gf_core import swarm

        # Missing session_id must exit 0 cleanly (#7270)
        r1 = self._run_hook({"hook_event_name": "PostToolUse", "cwd": self.proj, "tool_name": "Bash",
                             "tool_input": {"command": "echo hi"}, "tool_response": {"stdout": "hi"}})
        self.assertEqual(r1.returncode, 0)
        r2 = self._run_hook({"hook_event_name": "Stop", "cwd": self.proj})
        self.assertEqual(r2.returncode, 0)

        # Stale active session auto-finalization (#7271)
        sdir = os.path.join(self.home, "sessions")
        os.makedirs(sdir, exist_ok=True)
        stale_file = os.path.join(sdir, "claude-stale1.json")
        with open(stale_file, "w", encoding="utf-8") as fh:
            json.dump({"key": "claude-stale1", "agent": "claude", "status": "active",
                       "updated_at": "2020-01-01T00:00:00Z", "turn": {"in_progress": True}}, fh)
        old_ts = time.time() - 7200
        os.utime(stale_file, (old_ts, old_ts))
        finalized = swarm.finalize_stale_sessions(sdir, ttl_s=60)
        self.assertGreaterEqual(finalized, 1)
        with open(stale_file, "r", encoding="utf-8") as fh:
            after = json.load(fh)
        self.assertEqual(after["status"], "idle")
        self.assertFalse(after["turn"]["in_progress"])

    def test_04_dashboard_live_csrf_sec_fetch_site_and_zero_path_leak(self):
        import threading
        import urllib.request
        import urllib.error
        import dashboard

        # Init a couple with a secret in a note and raw proj path
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "--dir", self.proj, "init", "--agent", "claude"],
                       env=self.env, check=True, capture_output=True)
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "--dir", self.proj, "win", "--verified",
                        "--note", "tested with sk-ant-api03-1234567890abcdef1234567890"],
                       env=self.env, check=True, capture_output=True)

        srv = dashboard.make_server(self.proj, port=0)
        port = srv.server_address[1]
        token = srv.csrf_token
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = "http://127.0.0.1:{0}".format(port)
            # 1. GET / serves real CSRF token, NOT placeholder
            html = urllib.request.urlopen(base + "/").read().decode("utf-8")
            self.assertNotIn("__CSRF_TOKEN__", html)
            self.assertIn(token, html)

            # 2. /api/state, /api/status, /api/swarm, /api/export NEVER leak raw tmp/home path or secret
            for ep in ("/api/state", "/api/status", "/api/swarm", "/api/export"):
                body = urllib.request.urlopen(base + ep).read().decode("utf-8")
                self.assertNotIn(self.tmp, body, "Path leaked in " + ep)
                self.assertNotIn("sk-ant-api03", body, "Secret leaked in " + ep)

            # 3. Cross-site Sec-Fetch-Site blocked with 403
            req_bad = urllib.request.Request(
                base + "/api/action",
                data=json.dumps({"action": "date", "note": "hi"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-GF-Token": token, "Sec-Fetch-Site": "cross-site"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_bad)
            self.assertEqual(ctx.exception.code, 403)

            # 4. Same-origin + valid CSRF token succeeds
            req_ok = urllib.request.Request(
                base + "/api/action",
                data=json.dumps({"action": "compact"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-GF-Token": token, "Sec-Fetch-Site": "same-origin"},
                method="POST",
            )
            resp = urllib.request.urlopen(req_ok)
            self.assertEqual(resp.status, 200)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_05_multiprocess_experiment_ledger_hmac_and_large_line(self):
        from gf_core import experiment

        experiment.start_experiment()
        # Spawn 6 real parallel processes calling assign_arm + append_ledger_entry
        worker = (
            "import os, sys; sys.path.insert(0, {0!r}); "
            "from gf_core import experiment; "
            "arm = experiment.assign_arm('shared-sess'); "
            "res = experiment.append_ledger_entry({{'agent':'claude','arm':arm,'source':'hook','session_key':'shared-sess','result':'win','verified':True,'note':'n'*5000}}); "
            "assert res is not None, 'append returned None'"
        ).format(SCRIPTS)
        procs = [subprocess.Popen([sys.executable, "-c", worker], env=self.env) for _ in range(6)]
        for pr in procs:
            self.assertEqual(pr.wait(timeout=15), 0)

        ver = experiment.verify_ledger()
        self.assertTrue(ver["valid"], ver)
        self.assertEqual(ver["count"], 6)
        self.assertTrue(ver.get("hmac_verified"))

        # Tamper with ledger.jsonl -> verify_ledger MUST fail!
        lp = experiment.ledger_path()
        with open(lp, "r", encoding="utf-8") as fh:
            txt = fh.read()
        with open(lp, "w", encoding="utf-8") as fh:
            fh.write(txt.replace('"verified":true', '"verified":false', 1))
        ver_bad = experiment.verify_ledger()
        self.assertFalse(ver_bad["valid"])

    def test_06_hook_transcript_delta_codex_cache_gemini_json_and_last_verify_decides(self):
        import hook

        # 1. Partial trailing line without newline does NOT advance offset + returns 3-tuple
        tr = os.path.join(self.tmp, "t.jsonl")
        line1 = json.dumps({"message": {"id": "m1", "usage": {"input_tokens": 100, "output_tokens": 50}}}) + "\n"
        partial = '{"message":{"id":"m2","usage":{"input_tokens":999'
        with open(tr, "w", encoding="utf-8") as fh:
            fh.write(line1 + partial)
        sess = {}
        du, dc, brk = hook.read_transcript_delta(tr, sess)
        self.assertEqual(du, 150)
        self.assertEqual(sess["transcript_offset"], len(line1.encode("utf-8")))

        # 2. Codex cached_input_tokens subtraction
        di, do, dcc, dcache = hook._usage_from_obj({"usage": {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 100}})
        self.assertEqual(di, 200)
        self.assertEqual(dcache, 800)
        self.assertEqual(do, 100)

        # 3. Gemini .json transcript support
        gj = os.path.join(self.tmp, "gemini_chat.json")
        with open(gj, "w", encoding="utf-8") as fh:
            json.dump({"messages": [{"id": "g1", "tokens": {"input": 400, "output": 100, "cached": 150}}]}, fh)
        gsess = {}
        gdu, gdc, _ = hook.read_transcript_delta(gj, gsess)
        self.assertEqual(gdu, 350)
        self.assertEqual(gdc, 150)

        # 4. curl HTTP 500 is a failed verification
        self.assertEqual(hook.classify_verification("curl -fsS http://localhost:8080/health", "HTTP/1.1 500 Internal Server Error", 22, True), "fail")

        # 5. pass -> edit -> fail MUST be scored as mistake (NOT win!)
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "--dir", self.proj, "init", "--agent", "claude"],
                       env=self.env, check=True, capture_output=True)
        self._run_hook({"session_id": "lv1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                        "tool_input": {"command": "pytest -q"}, "tool_response": {"stdout": "5 passed in 0.1s", "exit_code": 0}})
        self._run_hook({"session_id": "lv1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Write",
                        "tool_input": {"file_path": "a.py", "content": "broken"}, "tool_response": "ok"})
        self._run_hook({"session_id": "lv1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                        "tool_input": {"command": "pytest -q"}, "tool_response": {"stdout": "1 failed, 4 passed", "exit_code": 1}})
        self._run_hook({"session_id": "lv1", "cwd": self.proj, "hook_event_name": "Stop"})
        with open(os.path.join(self.proj, ".agent-girlfriend", "state.json"), "r", encoding="utf-8") as fh:
            st = json.load(fh)
        self.assertEqual(st["history"][-1]["type"], "mistake")

        # 6. fail -> edit -> pass MUST be scored as WIN (not repeated error!)
        self._run_hook({"session_id": "lv2", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                        "tool_input": {"command": "pytest -q"}, "tool_response": {"stdout": "1 failed", "exit_code": 1}})
        self._run_hook({"session_id": "lv2", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Write",
                        "tool_input": {"file_path": "a.py", "content": "fixed"}, "tool_response": "ok"})
        self._run_hook({"session_id": "lv2", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                        "tool_input": {"command": "pytest -q"}, "tool_response": {"stdout": "5 passed", "exit_code": 0}})
        self._run_hook({"session_id": "lv2", "cwd": self.proj, "hook_event_name": "Stop"})
        with open(os.path.join(self.proj, ".agent-girlfriend", "state.json"), "r", encoding="utf-8") as fh:
            st2 = json.load(fh)
        self.assertEqual(st2["history"][-1]["type"], "win")

    def test_07_wcag_template_and_nondestructive_hooks_merge(self):
        import re
        # WCAG 2.2 AA check on dashboard_template.html: ZERO font-size < 12px + real <button> swarm cards + CSRF meta
        with open(os.path.join(SCRIPTS, "dashboard_template.html"), "r", encoding="utf-8") as fh:
            tpl = fh.read()
        small_fonts = [int(m.group(1)) for m in re.finditer(r"font-size:\s*(\d+)px", tpl) if int(m.group(1)) < 12]
        self.assertEqual(small_fonts, [], "Found font-size < 12px: " + str(small_fonts))
        self.assertIn('<meta name="gf-csrf" content="__CSRF_TOKEN__">', tpl)
        self.assertIn('<button class="swarm-card" type="button"', tpl)
        self.assertIn("p.detail || p.label", tpl)

        # Non-destructive hooks_config merge preserves unrelated keys (#7710)
        cfg_file = os.path.join(self.tmp, "settings.json")
        with open(cfg_file, "w", encoding="utf-8") as fh:
            json.dump({"user_custom_key": "keep-me", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}}, fh)
        subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "hooks_config.py"), "install", "--agent", "claude",
             "--file", cfg_file, "--python", sys.executable, "--skill-dir", os.path.dirname(SCRIPTS)],
            check=True, capture_output=True, env=self.env,
        )
        with open(cfg_file, "r", encoding="utf-8") as fh:
            merged = json.load(fh)
        self.assertEqual(merged["user_custom_key"], "keep-me")
        stop_cmds = [h.get("command", "") for g in merged["hooks"]["Stop"] for h in g.get("hooks", [])]
        self.assertTrue(any("echo mine" in c for c in stop_cmds))
        self.assertTrue(any("hook.py" in c for c in stop_cmds))




class TestRound3SurgicalFixesAnd120ProcStress(unittest.TestCase):
    """Explicit regression & live 120-process stress tests for all 22 Round 3 fixes."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gf-r3-test-")
        self.home = os.path.join(self.tmp, "home")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(self.proj, exist_ok=True)
        self.orig_home = os.environ.get("AGENT_GIRLFRIEND_HOME")
        os.environ["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env = os.environ.copy()
        self.env["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env["HOME"] = self.home

    def tearDown(self):
        if self.orig_home is None:
            os.environ.pop("AGENT_GIRLFRIEND_HOME", None)
        else:
            os.environ["AGENT_GIRLFRIEND_HOME"] = self.orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_hook(self, payload, agent="claude"):
        return subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "hook.py"), agent],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            env=self.env,
            cwd=self.proj,
        )

    def test_r3_01_panel1_html_button_contrast_gf_cmd_skill_md(self):
        root = os.path.dirname(SCRIPTS)
        with open(os.path.join(SCRIPTS, "dashboard_template.html"), "r", encoding="utf-8") as fh:
            tpl = fh.read()
        self.assertIn("+ '</button>';", tpl)
        self.assertNotIn("#0B8A60", tpl.upper())

        with open(os.path.join(SCRIPTS, "gf.cmd"), "r", encoding="utf-8") as fh:
            gf_cmd = fh.read()
        self.assertIn("muse\\skills\\agent-girlfriend", gf_cmd)
        self.assertIn("XDG_CONFIG_HOME", gf_cmd)

        with open(os.path.join(root, "SKILL.md"), "r", encoding="utf-8") as fh:
            skill_md = fh.read()
        self.assertIn("gf dashboard", skill_md)
        self.assertIn("gf swarm --web", skill_md)

    def test_r3_02_panel2_hmac_stripping_nondict_extra_keys_and_assign_arm_lock(self):
        from gf_core import experiment
        from gf_core.security import FileLock

        experiment.start_experiment()
        for i in range(2):
            experiment.append_ledger_entry({
                "agent": "claude", "arm": "treatment", "source": "hook",
                "session_key": "s" + str(i), "bucket": "micro", "result": "win", "verified": True,
            })
        self.assertTrue(experiment.verify_ledger()["valid"])

        lp = experiment.ledger_path()
        with open(lp, "r", encoding="utf-8") as fh:
            orig_lines = fh.readlines()

        # 1. HMAC stripping forgery MUST fail verification!
        rec0 = json.loads(orig_lines[0])
        rec0.pop("hmac", None)
        with open(lp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(rec0, sort_keys=True, separators=(",", ":")) + "\n" + "".join(orig_lines[1:]))
        ver_stripped = experiment.verify_ledger()
        self.assertFalse(ver_stripped["valid"])
        self.assertFalse(ver_stripped["hmac_verified"])
        rep = experiment.compute_experiment_report()
        self.assertFalse(rep["certified_hook_verified"])

        # 2. Non-dict JSON line MUST fail verification!
        with open(lp, "w", encoding="utf-8") as fh:
            fh.write("".join(orig_lines) + "[1,2,3]\n")
        self.assertFalse(experiment.verify_ledger()["valid"])

        # 3. Extra non-canonical field MUST fail verification!
        rec_extra = json.loads(orig_lines[0])
        rec_extra["injected_evil"] = True
        with open(lp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(rec_extra, sort_keys=True, separators=(",", ":")) + "\n" + "".join(orig_lines[1:]))
        self.assertFalse(experiment.verify_ledger()["valid"])

        # Restore valid ledger
        with open(lp, "w", encoding="utf-8") as fh:
            fh.write("".join(orig_lines))
        self.assertTrue(experiment.verify_ledger()["valid"])

        # 4. assign_arm when lock is held externally returns valid arm without mutating experiment.json
        ep = experiment.experiment_path()
        with open(ep, "r", encoding="utf-8") as fh:
            before_cfg = fh.read()
        with FileLock(ep + ".lock", timeout_s=1.0) as lk:
            self.assertTrue(lk.acquired)
            # Call assign_arm in a child process so POSIX fcntl lock genuinely blocks it!
            r = subprocess.run(
                [sys.executable, "-c",
                 "import sys; sys.path.insert(0, {0!r}); from gf_core import experiment; print(experiment.assign_arm('contended-sess'))".format(SCRIPTS)],
                capture_output=True, text=True, env=self.env, timeout=10,
            )
            self.assertEqual(r.returncode, 0)
            self.assertIn(r.stdout.strip(), ("control", "treatment"))
        with open(ep, "r", encoding="utf-8") as fh:
            after_cfg = fh.read()
        self.assertEqual(before_cfg, after_cfg)

    def test_r3_03_panel2_simpsons_paradox_session_clusters_and_card_xml_neg_usd(self):
        import xml.etree.ElementTree as ET
        from gf_core import experiment, card

        # Simpson's paradox probe:
        # qa: 100% win in BOTH arms (Control 18 turns across 10 sessions, Treatment 2 turns across 2 sessions)
        # heavy: 0% win in BOTH arms (Control 2 turns across 2 sessions, Treatment 18 turns across 10 sessions)
        ctrl = (
            [{"session_key": "c_qa_" + str(i % 10), "bucket": "qa", "result": "win", "verified": True} for i in range(18)]
            + [{"session_key": "c_hv_" + str(i), "bucket": "heavy", "result": "mistake", "verified": False} for i in range(2)]
        )
        trt = (
            [{"session_key": "t_qa_" + str(i), "bucket": "qa", "result": "win", "verified": True} for i in range(2)]
            + [{"session_key": "t_hv_" + str(i % 10), "bucket": "heavy", "result": "mistake", "verified": False} for i in range(18)]
        )
        st = experiment.bootstrap_compare_clustered(
            ctrl, trt,
            lambda r: 100.0 if (r.get("result") == "win" and r.get("verified")) else 0.0,
            resamples=200,
        )
        self.assertEqual(st["diff"], 0.0)
        self.assertFalse(st["significant"])
        self.assertEqual(st["clusters_control"], 12)
        self.assertEqual(st["clusters_treatment"], 12)
        self.assertTrue(st["ready"])

        # Single session spanning 4 buckets MUST count as 1 cluster (NOT 4), and ready=False (<6 clusters)
        single_c = [{"session_key": "one_c", "bucket": b, "result": "win", "verified": True}
                    for b in ("qa", "micro", "feature", "heavy") for _ in range(6)]
        single_t = [{"session_key": "one_t", "bucket": b, "result": "win", "verified": True}
                    for b in ("qa", "micro", "feature", "heavy") for _ in range(6)]
        st_single = experiment.bootstrap_compare_clustered(
            single_c, single_t, lambda r: 100.0, resamples=50,
        )
        self.assertEqual(st_single["clusters_control"], 1)
        self.assertEqual(st_single["clusters_treatment"], 1)
        self.assertFalse(st_single["ready"])

        # Viral card: tampered seal + XML control char stripping + negative USD formatting
        svg = card.render_svg_card(
            {"agent": "claude\x00\x07", "partner": "Claudia\x1b", "stage": "Married", "xp": 1500, "streak": 9},
            experiment_report={"chain": {"valid": False, "chain_id": "TAMPERED"}, "certified_hook_verified": False,
                               "causal_savings_usd": -1.25},
        )
        self.assertIn("LEDGER TAMPERED", svg)
        self.assertIn("#ef4444", svg)
        self.assertIn("-$1.25", svg)
        self.assertNotIn("$-1.25", svg)
        # Must parse as valid XML 1.0 without ParseError!
        ET.fromstring(svg)

    def test_r3_04_panel3_oversized_17mb_jsonl_transcript_no_stall(self):
        import hook

        tr = os.path.join(self.tmp, "huge_17mb.jsonl")
        # Build ~17.8 MiB file with 2.0, 3.0, 5.0, and 7.8 MiB lines interleaved with normal usage lines!
        normal = lambda mid: json.dumps({"message": {"id": mid, "usage": {"input_tokens": 200, "output_tokens": 50}}}) + "\n"
        with open(tr, "wb") as fh:
            fh.write(normal("m1").encode("utf-8"))
            fh.write((b'{"blob":"' + b"A" * (2 * 1024 * 1024) + b'"}\n'))
            fh.write(normal("m2").encode("utf-8"))
            fh.write((b'{"blob":"' + b"B" * (3 * 1024 * 1024) + b'"}\n'))
            fh.write(normal("m3").encode("utf-8"))
            fh.write((b'{"blob":"' + b"C" * (5 * 1024 * 1024) + b'"}\n'))
            fh.write(normal("m4").encode("utf-8"))
            fh.write((b'{"blob":"' + b"D" * (7 * 1024 * 1024 + 800 * 1024) + b'"}\n'))
        sess = {}
        du, dc, _ = hook.read_transcript_delta(tr, sess)
        self.assertEqual(du, 1000)
        self.assertEqual(sess["transcript_offset"], os.path.getsize(tr))

    def test_r3_05_panel3_120_concurrent_sqlite_writers_zero_errors(self):
        from gf_core import memory

        # Spawn 120 concurrent processes each writing 1 identical (collision) + 1 unique memory
        code = (
            "import sys; sys.path.insert(0, {0!r}); from gf_core import memory; "
            "idx = sys.argv[1]; "
            "assert memory.add_memory('Shared collision lesson for stress test', kind='lesson', repo={1!r}, agent='claude') > 0; "
            "assert memory.add_memory('Unique stress memory #' + idx, kind='observation', repo={1!r}, agent='claude') > 0"
        ).format(SCRIPTS, self.proj)
        procs = [subprocess.Popen([sys.executable, "-c", code, str(i)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env)
                 for i in range(120)]
        errors = []
        for idx, pr in enumerate(procs):
            out, err = pr.communicate(timeout=45)
            if pr.returncode != 0:
                errors.append((idx, pr.returncode, err.strip()[:200]))
        self.assertEqual(errors, [], "SQLite concurrency errors: " + str(errors[:5]))
        st = memory.memory_stats()
        self.assertGreaterEqual(st["total"], 121)

    def test_r3_06_panel3_120_concurrent_hooks_same_session_zero_drops(self):
        # 120 concurrent processes x 5 PostToolUse events = 600 events on ONE shared session!
        worker = (
            "import json, sys\n"
            "sys.path.insert(0, {0!r})\n"
            "import hook\n"
            "for j in range(5):\n"
            "    hook.process({{'session_id':'shared120','cwd':{1!r},'hook_event_name':'PostToolUse',"
            "'tool_name':'Bash','tool_input':{{'command':'echo ok'}},'tool_response':{{'stdout':'ok','exit_code':0}}}}, ['claude'])\n"
        ).format(SCRIPTS, self.proj)
        procs = [subprocess.Popen([sys.executable, "-c", worker],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env)
                 for _ in range(120)]
        errors = []
        for idx, pr in enumerate(procs):
            _, err = pr.communicate(timeout=60)
            if pr.returncode != 0:
                errors.append((idx, pr.returncode, err.strip()[:200]))
        self.assertEqual(errors, [], "Hook concurrency errors: " + str(errors[:5]))
        sess_file = os.path.join(self.home, "sessions", "claude-shared120.json")
        with open(sess_file, "r", encoding="utf-8") as fh:
            sess = json.load(fh)
        self.assertEqual(sess["turn"]["tool_calls"], 600)

    def test_r3_07_panel3_embedded_paths_expanded_secrets_sensitive_cmds_ansi_and_stale_wire(self):
        from gf_core.security import redact_secrets, is_sensitive_command, strip_ansi, sanitize_export_recursive
        from gf_core import swarm
        import partner

        # Embedded absolute paths inside free text -> [PATH]
        dirty = {
            "summary": "Failed in /Users/alice/dev/secret-app/auth.py and /home/bob/.env and ~/notes.txt and C:\\Users\\kev\\app.py",
            "nested": [{"msg": "see /private/var/folders/x/y.log"}],
        }
        clean = sanitize_export_recursive(dirty)
        for leak in ("/Users/alice", "/home/bob", "~/notes.txt", "C:\\Users\\kev", "/private/var"):
            self.assertNotIn(leak, json.dumps(clean))
        self.assertIn("[PATH]", clean["summary"])

        # Expanded secret coverage: ASIA, ghu/ghs/ghr, hf_, glpat-, dckr_pat_, JSON-quoted, & in password
        secrets_str = (
            'ASIAIOSFODNN7EXAMPLE '
            'ghu_1234567890abcdef123456 '
            'ghs_1234567890abcdef123456 '
            'ghr_1234567890abcdef123456 '
            'hf_abcdefghijklmnopqrstuvwxyz1234 '
            'glpat-abcdefghijklmnopqrst1234 '
            'dckr_pat_abcdefghijklmnopqrst1234 '
            '{"api_key": "Zx9Qw8Er7Ty6"} '
            'DATABASE_PASSWORD=abc&3 '
        )
        red = redact_secrets(secrets_str)
        for leak in ("ASIAIOSFODNN7EXAMPLE", "ghu_123456", "ghs_123456", "ghr_123456",
                     "hf_abcdef", "glpat-abcdef", "dckr_pat_abcdef", "Zx9Qw8Er7Ty6", "abc&3"):
            self.assertNotIn(leak, red, "Secret leaked: " + leak)

        # Expanded sensitive commands
        self.assertTrue(is_sensitive_command("kubectl -n prod get secret db -o json"))
        self.assertTrue(is_sensitive_command("aws sts assume-role --role-arn arn:aws:iam::123:role/admin"))

        # Hardened strip_ansi: strips full DCS/APC/PM payloads AND preserves \n, \t, \r
        ansi_in = "line1\n\tline2\x1bPsecret_dcs_payload\x1b\\\x1b_secret_apc\x07\x90c1_dcs\x9c_end"
        ansi_out = strip_ansi(ansi_in)
        self.assertEqual(ansi_out, "line1\n\tline2_end")

        # Stale session finalization wired into collect_swarm()
        sdir = os.path.join(self.home, "sessions")
        os.makedirs(sdir, exist_ok=True)
        sf = os.path.join(sdir, "claude-stale-wire.json")
        with open(sf, "w", encoding="utf-8") as fh:
            json.dump({"key": "claude-stale-wire", "agent": "claude", "status": "active", "turn": {"in_progress": True}}, fh)
        old_t = time.time() - 7200
        os.utime(sf, (old_t, old_t))
        swarm._LAST_FINALIZE_TS = 0.0
        swarm.collect_swarm(partner, project_dir=self.proj)
        with open(sf, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["status"], "idle")

    def test_r3_08_panel4_subagent_stop_isolation_stale_verify_invalidation_helper_timeout_and_opencode(self):
        from gf_core import helpers
        import hooks_config

        # 1. SubagentStop in CLAUDE_EVENTS & GROK_EVENTS
        self.assertIn("SubagentStop", hooks_config.CLAUDE_EVENTS)
        self.assertIn("SubagentStop", hooks_config.GROK_EVENTS)

        # 2. Subagent Stop with failure NEVER pollutes parent state.json!
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "--dir", self.proj, "init", "--agent", "claude"],
                       env=self.env, check=True, capture_output=True)
        self._run_hook({"session_id": "par1", "agent_id": "sub99", "cwd": self.proj, "hook_event_name": "PostToolUse",
                        "tool_name": "Bash", "tool_input": {"command": "pytest -q"},
                        "tool_response": {"stdout": "3 failed", "exit_code": 1}})
        self._run_hook({"session_id": "par1", "agent_id": "sub99", "cwd": self.proj, "hook_event_name": "Stop"})
        with open(os.path.join(self.proj, ".agent-girlfriend", "state.json"), "r", encoding="utf-8") as fh:
            par_st = json.load(fh)
        self.assertEqual(par_st["tasks"], 0)
        self.assertEqual(par_st["mistakes"], 0)

        # 3. Stale verification invalidation: pytest (pass) -> Edit app.py -> Stop MUST be unverified (NOT win!)
        self._run_hook({"session_id": "inv1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                        "tool_input": {"command": "pytest -q"}, "tool_response": {"stdout": "5 passed", "exit_code": 0}})
        self._run_hook({"session_id": "inv1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Edit",
                        "tool_input": {"file_path": "app.py"}, "tool_response": "ok"})
        self._run_hook({"session_id": "inv1", "cwd": self.proj, "hook_event_name": "Stop"})
        with open(os.path.join(self.proj, ".agent-girlfriend", "state.json"), "r", encoding="utf-8") as fh:
            st_inv = json.load(fh)
        self.assertEqual(st_inv["history"][-1]["kind"], "unverified")

        # 4. Generated helper.py enforces timeout=30 and exit 124 on TimeoutExpired
        info = helpers.ensure_helper_files("timeout-guard", "Always set timeouts on subprocesses")
        with open(os.path.join(info["hdir"], "helper.py"), "r", encoding="utf-8") as fh:
            hsrc = fh.read()
        self.assertIn("TIMEOUT_S = 30", hsrc)
        self.assertIn("communicate(timeout=TIMEOUT_S)", hsrc)
        self.assertIn("os.killpg(proc.pid, signal.SIGKILL)", hsrc)
        self.assertIn("# gf-helper-version: 3.1", hsrc)
        self.assertIn("TimeoutExpired", hsrc)
        self.assertIn("124", hsrc)

        # 5. OpenCode / generic runtime emits plain {"additionalContext": ...} (no hookSpecificOutput)
        r_oc = self._run_hook({"session_id": "oc1", "cwd": self.proj, "hook_event_name": "SessionStart"}, agent="opencode")
        self.assertEqual(r_oc.returncode, 0)
        if r_oc.stdout.strip():
            obj = json.loads(r_oc.stdout.strip())
            self.assertIn("additionalContext", obj)
            self.assertNotIn("hookSpecificOutput", obj)




class TestRound4ReauditFixes(unittest.TestCase):
    """Targeted regression tests for all 14 Round 3 re-audit fixes."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gf-r4-test-")
        self.home = os.path.join(self.tmp, "home")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(self.proj, exist_ok=True)
        self.orig_home = os.environ.get("AGENT_GIRLFRIEND_HOME")
        os.environ["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env = os.environ.copy()
        self.env["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env["HOME"] = self.home
        self.root = os.path.dirname(SCRIPTS)

    def tearDown(self):
        if self.orig_home is None:
            os.environ.pop("AGENT_GIRLFRIEND_HOME", None)
        else:
            os.environ["AGENT_GIRLFRIEND_HOME"] = self.orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read(self, *parts):
        with open(os.path.join(self.root, *parts), "r", encoding="utf-8") as fh:
            return fh.read()

    def _install(self, args, homes=()):
        ih = os.path.join(self.tmp, "ih-" + str(abs(hash(tuple(args) + tuple(homes)))))
        os.makedirs(ih, exist_ok=True)
        for h in homes:
            os.makedirs(os.path.join(ih, h), exist_ok=True)
        env = self.env.copy()
        env["HOME"] = ih
        env["AGENT_GIRLFRIEND_HOME"] = os.path.join(ih, ".agent-girlfriend")
        env.pop("XDG_CONFIG_HOME", None)
        env["AGENT_GIRLFRIEND_BIN_DIR"] = os.path.join(ih, ".local", "bin")
        subprocess.run(["bash", os.path.join(SCRIPTS, "install.sh"), "--no-path-edit"] + list(args),
                       env=env, cwd=self.proj, capture_output=True, text=True, timeout=60)
        sp = os.path.join(ih, ".agent-girlfriend", "state.json")
        if not os.path.exists(sp):
            return None
        with open(sp, "r", encoding="utf-8") as fh:
            return json.load(fh).get("agent")

    # ---- Panel 1 ----
    def test_r4_01_first_install_partner_selection(self):
        self.assertEqual(self._install(["--muse"]), "muse")
        self.assertEqual(self._install(["--codex"]), "codex")
        self.assertEqual(self._install(["--gemini"]), "gemini")
        self.assertEqual(self._install(["--grok"]), "grok-build")
        self.assertEqual(self._install(["--claude"]), "claude")
        self.assertEqual(self._install([], homes=[".config/muse"]), "muse")
        self.assertEqual(self._install([], homes=[".codex"]), "codex")
        ps1 = self._read("scripts", "install.ps1")
        for needle in ('$DefAgent = "muse"', '$DefAgent = "codex"', '$DefAgent = "gemini"'):
            self.assertIn(needle, ps1)

    def test_r4_02_fts5_detected_on_existing_db(self):
        from gf_core import memory
        memory.add_memory("fts detection probe lesson", kind="lesson", repo=self.proj, agent="claude")
        code = ("import sys; sys.path.insert(0, {0!r}); from gf_core import memory; "
                "print(memory.memory_stats()['fts5'])").format(SCRIPTS)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.stdout.strip(), "True", r.stderr)
        r2 = subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "memory", "stats"],
                            capture_output=True, text=True, env=self.env, cwd=self.proj)
        self.assertNotIn("FTS5: fallback", r2.stdout)
        self.assertIn("FTS5: on", r2.stdout)

    def test_r4_03_doctor_path_wording(self):
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        gf = os.path.join(bindir, "gf")
        shutil.copy(os.path.join(SCRIPTS, "gf"), gf)
        env = self.env.copy()
        env["PATH"] = "/usr/bin:/bin"
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "doctor"],
                           capture_output=True, text=True, env=env, cwd=self.proj)
        self.assertNotIn("CLI in PATH : " + gf, r.stdout)
        env["PATH"] = bindir + ":/usr/bin:/bin"
        r2 = subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "doctor"],
                            capture_output=True, text=True, env=env, cwd=self.proj)
        self.assertIn("CLI in PATH :", r2.stdout)
        self.assertNotIn("not in PATH", r2.stdout)

    def test_r4_04_windows_reinstall_no_nesting(self):
        ps1 = self._read("scripts", "install.ps1")
        rm_idx = ps1.find('Remove-Item -Recurse -Force $old')
        cp_idx = ps1.find('Copy-Item -Recurse -Force (Join-Path $Src "scripts") $dest')
        self.assertGreater(rm_idx, 0)
        self.assertLess(rm_idx, cp_idx)

    def test_r4_05_docs_alignment(self):
        readme = self._read("README.md")
        self.assertIn("building a family does not happen in 7 days", readme)
        self.assertNotIn("does not happen in 2 or 3 days", readme)
        proj_row = [l for l in readme.splitlines() if l.startswith("| " + chr(96) + "--project")][0]
        self.assertNotIn(".cursor", proj_row)
        for p in ("./.agents/skills", "./.claude/skills", "./.grok/skills"):
            self.assertIn(p, proj_row)
        all_row = [l for l in readme.splitlines() if l.startswith("| " + chr(96) + "--all")][0]
        for p in ("~/.agents/skills", "~/.claude/skills", "~/.grok/skills", "~/.gemini/skills", "~/.config/muse/skills"):
            self.assertIn(p, all_row)
        self.assertIn("~/.agent-girlfriend/state.json", self._read("SKILL.md"))
        self.assertIn("gf memory add|search|list|forget|stats", self._read("scripts", "gf"))

    # ---- Panel 2 ----
    def test_r4_06_fail_closed_hmac_key_present_but_invalid(self):
        from gf_core import experiment
        experiment.start_experiment()
        for i in range(2):
            experiment.append_ledger_entry({"agent": "claude", "arm": "treatment", "source": "hook",
                                            "session_key": "k" + str(i), "result": "win", "verified": True})
        self.assertTrue(experiment.verify_ledger()["valid"])
        kp = experiment.ledger_key_path()
        with open(kp, "r", encoding="utf-8") as fh:
            orig = fh.read()
        lp = experiment.ledger_path()
        with open(lp, "r", encoding="utf-8") as fh:
            lines = [json.loads(x) for x in fh if x.strip()]
        for rec in lines:
            rec.pop("hmac", None)
        unsigned = "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in lines)

        def corrupt(kind):
            if os.path.isdir(kp):
                shutil.rmtree(kp)
            elif os.path.lexists(kp):
                os.chmod(kp, 0o600)
                os.remove(kp)
            if kind == "empty":
                open(kp, "w").close()
            elif kind == "truncated":
                with open(kp, "w") as fh:
                    fh.write(orig.strip()[:20])
            elif kind == "nonhex":
                with open(kp, "w") as fh:
                    fh.write("z" * 64)
            elif kind == "dir":
                os.makedirs(kp)
            elif kind == "unreadable":
                with open(kp, "w") as fh:
                    fh.write(orig)
                os.chmod(kp, 0)

        for kind in ("empty", "truncated", "nonhex", "dir", "unreadable"):
            if kind == "unreadable" and hasattr(os, "geteuid") and os.geteuid() == 0:
                continue
            corrupt(kind)
            v = experiment.verify_ledger()
            self.assertFalse(v["valid"], kind)
            self.assertFalse(v["hmac_verified"], kind)
            with open(lp, "w", encoding="utf-8") as fh:
                fh.write(unsigned)
            self.assertFalse(experiment.verify_ledger()["valid"], "unsigned+" + kind)
            with open(lp, "w", encoding="utf-8") as fh:
                fh.write("")
            # restore ledger content
        if os.path.isdir(kp):
            shutil.rmtree(kp)
        elif os.path.lexists(kp):
            os.chmod(kp, 0o600)
            os.remove(kp)
        with open(kp, "w", encoding="utf-8") as fh:
            fh.write(orig)

    def test_r4_07_card_xml_cleaning_and_negative_zero(self):
        import xml.etree.ElementTree as ET
        from gf_core import card
        bad = "A\x00\x7f\ud800\ufffe\uffff\x0bB\tok"
        svg = card.render_svg_card({"agent": bad, "partner": bad, "stage": bad, "xp": 1, "streak": 0},
                                   experiment_report={"causal_savings_usd": -0.004})
        ET.fromstring(svg)
        svg.encode("utf-8")
        self.assertIn(">$0.00<", svg)
        self.assertNotIn("-$0.00", svg)
        svg2 = card.render_svg_card({"agent": "a", "partner": "b"}, experiment_report={"causal_savings_usd": -1.25})
        self.assertIn("-$1.25", svg2)

    def test_r4_08_legacy_cluster_and_no_overlap(self):
        from gf_core import experiment
        rows_c = [{"bucket": "micro", "result": "win", "verified": True} for _ in range(25)]
        rows_t = [{"bucket": "micro", "result": "win", "verified": True} for _ in range(25)]
        st = experiment.bootstrap_compare_clustered(rows_c, rows_t, lambda r: 100.0, resamples=50)
        self.assertEqual(st["clusters_control"], 1)
        self.assertEqual(st["clusters_treatment"], 1)
        self.assertFalse(st["ready"])
        c = [{"session_key": "c" + str(i % 8), "bucket": "qa", "v": 1.0} for i in range(24)]
        t = [{"session_key": "t" + str(i % 8), "bucket": "heavy", "v": 0.0} for i in range(24)]
        st2 = experiment.bootstrap_compare_clustered(c, t, lambda r: r["v"], resamples=50)
        self.assertFalse(st2["ready"])
        self.assertEqual(st2.get("reason"), "no_overlapping_buckets")

    # ---- Panel 3 ----
    def test_r4_09_oversized_lines_usage_and_large_stdin(self):
        import hook
        M = 1024 * 1024
        tr = os.path.join(self.tmp, "big.jsonl")
        u = lambda i, o: '"usage":{"input_tokens":%d,"output_tokens":%d}' % (i, o)
        with open(tr, "wb") as fh:
            fh.write(('{"message":{"id":"a",' + u(100, 20) + '},"blob":"').encode() + b"A" * (2 * M) + b'"}\n')
            fh.write(b'{"blob":"' + b"B" * (3 * M) + b'",' + u(200, 30).encode() + b'}\n')
            fh.write(b'{"blob":"' + b"C" * (6 * M) + b'",' + u(300, 40).encode() + b'}\n')
            fh.write(('{"message":{"id":"z",' + u(1, 1) + '}}').encode() + b"\n")
        sess = {}
        du, _, _ = hook.read_transcript_delta(tr, sess)
        self.assertEqual(du, 120 + 230 + 340 + 2)
        with open(tr, "ab") as fh:
            fh.write(b'{"blob":"' + b"D" * (3 * M) + b'",' + u(700, 70).encode() + b"}")
        du2, _, _ = hook.read_transcript_delta(tr, sess)
        self.assertEqual(du2, 0)  # incomplete line waits for newline
        with open(tr, "ab") as fh:
            fh.write(b"\n")
        du3, _, _ = hook.read_transcript_delta(tr, sess)
        self.assertEqual(du3, 770)
        self.assertEqual(hook.MAX_STDIN_BYTES >= 8 * 1024 * 1024, True)
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "--dir", self.proj, "init", "--agent", "claude"],
                       env=self.env, check=True, capture_output=True)
        big = {"session_id": "stdin3m", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
               "tool_input": {"command": "echo big"}, "tool_response": {"stdout": "x" * (3 * 1024 * 1024), "exit_code": 0}}
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"], input=json.dumps(big),
                           text=True, capture_output=True, env=self.env, cwd=self.proj, timeout=60)
        self.assertEqual(r.returncode, 0)
        with open(os.path.join(self.home, "sessions", "claude-stdin3m.json"), "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["turn"]["tool_calls"], 1)

    def test_r4_10_spool_trailing_events_applied(self):
        import hook
        key = "claude-spooltrail"
        sp = os.path.join(self.home, "sessions", key + ".json")
        os.makedirs(os.path.dirname(sp), exist_ok=True)
        payload = {"session_id": "spooltrail", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "echo ok"}, "tool_response": {"stdout": "ok", "exit_code": 0}}
        with open(sp + ".spool.jsonl", "w", encoding="utf-8") as fh:
            for _ in range(3):
                fh.write(json.dumps({"event": "PostToolUse", "payload": payload}) + "\n")
        # A later, unrelated hook invocation that acquires the lock must drain the trailing spool.
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"], input=json.dumps(payload),
                       text=True, capture_output=True, env=self.env, cwd=self.proj, timeout=30)
        with open(sp, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["turn"]["tool_calls"], 4)
        self.assertFalse(os.path.exists(sp + ".spool.jsonl"))
        src = self._read("scripts", "hook.py")
        self.assertIn("Drain again right before releasing the lock", src)

    def test_r4_11_finalizer_lock_and_docstring(self):
        from gf_core import swarm
        from gf_core.security import FileLock
        src = self._read("scripts", "hook.py")
        i = src.index("def cleanup_sessions():")
        first = src[i:].split("\n")[1].strip()
        self.assertTrue(first.startswith('"""'), first)
        sdir = os.path.join(self.home, "sessions")
        os.makedirs(sdir, exist_ok=True)
        sf = os.path.join(sdir, "claude-locked.json")
        with open(sf, "w", encoding="utf-8") as fh:
            json.dump({"status": "active", "turn": {"in_progress": True}}, fh)
        old = time.time() - 7200
        os.utime(sf, (old, old))
        with FileLock(sf + ".lock", timeout_s=1.0) as lk:
            self.assertTrue(lk.acquired)
            n = swarm.finalize_stale_sessions(sdir, ttl_s=60)
        self.assertEqual(n, 0)
        with open(sf, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["status"], "active")
        os.utime(sf, (old, old))
        self.assertEqual(swarm.finalize_stale_sessions(sdir, ttl_s=60), 1)
        with open(sf, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["status"], "idle")

    def test_r4_12_quote_aware_secrets_and_paths(self):
        from gf_core.security import redact_secrets, sanitize_export_recursive
        for c, leak in [('{"password": "correct horse battery"}', "horse"),
                        ('{"password": "abc&def ghi"}', "ghi"),
                        ('{"aws_secret_access_key": "abc def"}', "abc def"),
                        ('api_key: "abc def"', "abc def"),
                        ('{"token":"abc def"}', "abc def"),
                        ('{' + chr(92) + '"password' + chr(92) + '": ' + chr(92) + '"hunter2secret' + chr(92) + '"}', "hunter2secret")]:
            self.assertNotIn(leak, redact_secrets(c), c)
            self.assertIn("[REDACTED]", redact_secrets(c), c)
        B = chr(92)
        paths = ["/mnt/c/Users/bob/file.txt", "/media/usb/secret/a.txt", "/srv/app/x.py", "/data/db/y",
                 "/export/home/bob/z", "C:/Users/kev/app.py", "/home/bob/My Documents/file.txt",
                 B * 2 + "server" + B + "share" + B + "dir" + B + "f.txt"]
        for p in paths:
            out = sanitize_export_recursive({"summary": "edited " + p + " ok"})
            self.assertIn("[PATH]", out["summary"], p)
            for frag in ("bob", "secret/a", "app/x", "db/y", "kev", "Documents", "server"):
                if frag in p:
                    self.assertNotIn(frag, out["summary"], p)

    def test_r4_13_strip_ansi_unterminated_and_wired(self):
        from gf_core.security import strip_ansi, sanitize_export_recursive
        self.assertEqual(strip_ansi("a" + chr(27) + "Punterminated dcs"), "a")
        self.assertEqual(strip_ansi("a" + chr(27) + "_unterminated apc"), "a")
        self.assertEqual(strip_ansi("a" + chr(0x9F) + "unterminated pm"), "a")
        self.assertEqual(strip_ansi("l1\nl2\tl3"), "l1\nl2\tl3")
        out = sanitize_export_recursive({"summary": "ok" + chr(27) + "Phidden payload" + chr(27) + chr(92)})
        self.assertNotIn("hidden", out["summary"])
        sl = self._read("scripts", "statusline.py")
        self.assertIn("from gf_core.security import strip_ansi", sl)
        self.assertNotIn("_ANSI_RE = re.compile", sl)

    # ---- Panel 4 ----
    def test_r4_14_helper_process_group_upgrade_and_shell_edits(self):
        import hook
        from gf_core import helpers
        info = helpers.ensure_helper_files("r4-guard", "Always guard")
        hp = os.path.join(info["hdir"], "helper.py")
        with open(hp, "r", encoding="utf-8") as fh:
            self.assertIn("# gf-helper-version: 3.1", fh.read())
        # downgrade to an old template and ensure auto-upgrade on next touch
        with open(hp, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env python3\n# old helper\n")
        helpers.ensure_helper_files("r4-guard", "Always guard")
        with open(hp, "r", encoding="utf-8") as fh:
            self.assertIn("# gf-helper-version: 3.1", fh.read())
        if os.name == "posix":
            t0 = time.time()
            import random
            tok = "45.{0}{1}".format(os.getpid(), random.randint(1000, 9999))
            r = subprocess.run([sys.executable, hp, "--cmd", "sleep {0} & sleep {0}".format(tok)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 124)
            self.assertLess(time.time() - t0, 42)
            time.sleep(0.5)
            import re as _re
            ps = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True)
            exact_pat = _re.compile(r"(?:^|\s)sleep\s+" + _re.escape(tok) + r"(?:\s|$)")
            leaked = [ln for ln in ps.stdout.splitlines() if exact_pat.search(ln)]
            self.assertEqual(leaked, [], "leaked child: " + "\n".join(leaked))
        rx = hook._get_shell_edit_re()
        for c in ("mv a.py b.py", "cp a.ts b.ts", "git apply fix.patch", "patch -p1 < fix.diff",
                  "python3 - <<'PY'"):
            self.assertTrue(rx.search(c), c)
        # pass -> mv -> Stop must be unverified
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "--dir", self.proj, "init", "--agent", "claude"],
                       env=self.env, check=True, capture_output=True)
        run = lambda p: subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"], input=json.dumps(p),
                                       text=True, capture_output=True, env=self.env, cwd=self.proj, timeout=30)
        run({"session_id": "mv1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
             "tool_input": {"command": "pytest -q"}, "tool_response": {"stdout": "5 passed", "exit_code": 0}})
        run({"session_id": "mv1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
             "tool_input": {"command": "mv new.py app.py"}, "tool_response": {"stdout": "", "exit_code": 0}})
        run({"session_id": "mv1", "cwd": self.proj, "hook_event_name": "Stop"})
        with open(os.path.join(self.proj, ".agent-girlfriend", "state.json"), "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["history"][-1]["kind"], "unverified")


class TestRound5FinalFixes(unittest.TestCase):
    """Regression tests for the 6 final fixes (Panels 1, 3, 4)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gf-r5-test-")
        self.home = os.path.join(self.tmp, "home")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(self.proj, exist_ok=True)
        self.orig_home = os.environ.get("AGENT_GIRLFRIEND_HOME")
        os.environ["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env = os.environ.copy()
        self.env["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env["HOME"] = self.home
        self.root = os.path.dirname(SCRIPTS)

    def tearDown(self):
        if self.orig_home is None:
            os.environ.pop("AGENT_GIRLFRIEND_HOME", None)
        else:
            os.environ["AGENT_GIRLFRIEND_HOME"] = self.orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read(self, *parts):
        with open(os.path.join(self.root, *parts), "r", encoding="utf-8") as fh:
            return fh.read()

    def _hook(self, payload, agent="claude"):
        return subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), agent], input=json.dumps(payload),
                              text=True, capture_output=True, env=self.env, cwd=self.proj, timeout=60)

    def _bash(self, sid, cmd, out="ok", code=0):
        return self._hook({"session_id": sid, "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                           "tool_input": {"command": cmd}, "tool_response": {"stdout": out, "exit_code": code}})

    def _turn(self, sid):
        with open(os.path.join(self.home, "sessions", "claude-" + sid + ".json"), "r", encoding="utf-8") as fh:
            return json.load(fh)["turn"]

    # ---- Fix 1 ----
    def test_r5_01_cursor_autodetect_and_cli_ownership(self):
        sh = self._read("scripts", "install.sh")
        self.assertIn('[ -d "$HOME/.cursor" ] && { add "$HOME/.cursor/skills"; WANT_CURSOR=1; }', sh)
        ps1 = self._read("scripts", "install.ps1")
        self.assertIn("[switch]$Cursor", ps1)
        self.assertIn('$DefAgent = "cursor"', ps1)
        self.assertIn('Test-Path (Join-Path $env:USERPROFILE ".cursor")', ps1)
        if os.name == "posix":
            ih = os.path.join(self.tmp, "ih")
            os.makedirs(os.path.join(ih, ".cursor"))
            env = dict(self.env, HOME=ih, AGENT_GIRLFRIEND_HOME=os.path.join(ih, ".agent-girlfriend"),
                       AGENT_GIRLFRIEND_BIN_DIR=os.path.join(ih, ".local", "bin"))
            env.pop("XDG_CONFIG_HOME", None)
            subprocess.run(["bash", os.path.join(SCRIPTS, "install.sh"), "--no-path-edit"], env=env, cwd=self.proj,
                           capture_output=True, text=True, timeout=90)
            self.assertTrue(os.path.isdir(os.path.join(ih, ".cursor", "skills", "agent-girlfriend")))
            with open(os.path.join(ih, ".agent-girlfriend", "state.json"), "r", encoding="utf-8") as fh:
                self.assertEqual(json.load(fh).get("agent"), "cursor")
            # foreign gf (e.g. tomnomnom/gf) on PATH must fall through to agf
            from gf_core import cli_v3
            fb = os.path.join(self.tmp, "fakebin")
            os.makedirs(fb)
            with open(os.path.join(fb, "gf"), "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\n# tomnomnom gf pattern wrapper\nexec grep $@\n")
            with open(os.path.join(fb, "agf"), "w", encoding="utf-8") as fh:
                fh.write("#!/usr/bin/env bash\n# agent-girlfriend CLI\nexec python3 partner.py \"$@\"\n")
            for n in ("gf", "agf"):
                os.chmod(os.path.join(fb, n), 0o755)
            old_path = os.environ.get("PATH", "")
            try:
                os.environ["PATH"] = fb
                found, in_path = cli_v3._find_cli_bin()
                self.assertEqual(os.path.basename(found), "agf")
                self.assertTrue(in_path)
                with open(os.path.join(fb, "gf"), "w", encoding="utf-8") as fh:
                    fh.write("#!/usr/bin/env bash\nexec python3 partner.py \"$@\"\n")
                found, _ = cli_v3._find_cli_bin()
                self.assertEqual(os.path.basename(found), "gf")
            finally:
                os.environ["PATH"] = old_path

    # ---- Fix 2 ----
    def test_r5_02_trailing_spool_replay_reachable_live(self):
        src = self._read("scripts", "hook.py")
        self.assertNotIn("_spool_append()\n            return None", src)
        self.assertIn("spooled = True", src)
        if os.name != "posix":
            self.skipTest("fcntl lock holder is POSIX-only")
        import fcntl
        sd = os.path.join(self.home, "sessions")
        os.makedirs(sd, exist_ok=True)
        sp = os.path.join(sd, "claude-r5burst.json")
        payload = {"session_id": "r5burst", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "echo ok"}, "tool_response": {"stdout": "ok", "exit_code": 0}}
        lk = open(sp + ".lock", "a+")
        fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
        procs = []
        try:
            for _ in range(120):
                p = subprocess.Popen([sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env, cwd=self.proj)
                p.stdin.write(json.dumps(payload))
                p.stdin.close()
                procs.append(p)
            spool = sp + ".spool.jsonl"
            t0 = time.time()
            n = 0
            while time.time() - t0 < 40:
                n = sum(1 for _ in open(spool, encoding="utf-8")) if os.path.exists(spool) else 0
                if n >= 120:
                    break
                time.sleep(0.2)
            self.assertEqual(n, 120)
        finally:
            fcntl.flock(lk.fileno(), fcntl.LOCK_UN)
            lk.close()
        for p in procs:
            p.wait(timeout=120)
        self.assertTrue(os.path.exists(sp), "session file missing: trailing spool never replayed")
        with open(sp, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["turn"]["tool_calls"], 120)
        self.assertFalse(os.path.exists(sp + ".spool.jsonl") and os.path.getsize(sp + ".spool.jsonl") > 0)

    # ---- Fix 3 ----
    def test_r5_03_redaction_edge_cases_and_unterminated_osc(self):
        R, P, A = security.redact_secrets, security.redact_embedded_paths, security.strip_ansi
        BS = chr(92)
        self.assertEqual(R('{"password":"abc' + BS + '"def ghi"}'), '{"password":"[REDACTED]"}')
        self.assertEqual(R('{' + BS + '"password' + BS + '": ' + BS + '"abc' + BS + BS + BS + '"def ghi' + BS + '"}'),
                         '{' + BS + '"password' + BS + '": ' + BS + '"[REDACTED]' + BS + '"}')
        self.assertEqual(R('{"password": "correct horse battery"}'), '{"password": "[REDACTED]"}')
        self.assertEqual(R("AWS_SECRET_ACCESS_KEY=abc def"), "AWS_SECRET_ACCESS_KEY=[REDACTED]")
        self.assertEqual(R("export TOKEN=abc def"), "export TOKEN=[REDACTED]")
        unc = BS + BS + "server" + BS + "share" + BS + "My Docs" + BS + "file.txt"
        self.assertEqual(P(unc), "[PATH]")
        self.assertEqual(P("see " + BS + BS + "server" + BS + "share" + BS + "dir" + BS + "file.txt ok"), "see [PATH] ok")
        self.assertEqual(A("ok" + chr(27) + "]8;;http://evil"), "ok")
        self.assertEqual(A("ok" + chr(0x9d) + "8;;http://evil"), "ok")
        self.assertEqual(A("ok" + chr(27) + "]0;title" + chr(7) + "done"), "okdone")
        self.assertEqual(A("a" + chr(27) + "[31mred" + chr(27) + "[0m"), "ared")

    # ---- Fix 4 ----
    def test_r5_04_same_command_verify_then_edit_ordering(self):
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "--dir", self.proj, "init", "--agent", "claude"],
                       env=self.env, check=True, capture_output=True)
        self._bash("ord1", "pytest -q", "5 passed")
        self.assertEqual(self._turn("ord1")["last_verification"], "pass")
        self._bash("ord2", "pytest -q && mv new.py app.py", "5 passed")
        self.assertIsNone(self._turn("ord2")["last_verification"])
        self._bash("ord3", "pytest -q | tee out.txt && cp a b", "5 passed")
        self.assertIsNone(self._turn("ord3")["last_verification"])
        self._bash("ord4", "mv new.py app.py && pytest -q", "5 passed")
        self.assertEqual(self._turn("ord4")["last_verification"], "pass")
        self._bash("ord2", "pytest -q && mv new.py app.py", "5 passed")
        self._hook({"session_id": "ord2", "cwd": self.proj, "hook_event_name": "Stop"})
        with open(os.path.join(self.proj, ".agent-girlfriend", "state.json"), "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["history"][-1]["kind"], "unverified")
        rx = hook._get_shell_edit_re()
        Q = chr(34)
        for c in ("install -m 644 a b", "rsync -a src/ dst/", "ln -s a b", "ln -sf a b", "perl -pi -e s/a/b/ f.py",
                  "git checkout -- f.py", "git stash pop",
                  "python3 -c " + Q + "open('a.py','w').write('x')" + Q,
                  "python3 -c " + Q + "Path('a').write_text('x')" + Q,
                  "node -e " + Q + "require('fs').writeFileSync('a.js','x')" + Q):
            self.assertTrue(rx.search(c), c)
        for c in ("pytest -q", "echo hi", "ls -la", "git status"):
            self.assertFalse(rx.search(c), c)

    # ---- Fix 5 ----
    def test_r5_05_auto_upgrade_legacy_helpers_on_sessionstart_and_doctor(self):
        from gf_core import helpers
        hbase = os.path.join(self.home, "helpers")
        legacy = "#!/usr/bin/env python3\nTITLE = \"Old\"\nRULE = \"Keep rule\"\nDEFAULT_CMD = \"pytest -q\"\nFORBIDDEN_PATTERN = \"rm -rf\"\n\ndef main():\n    return 0\n"
        paths = []
        for slug in ("legacy-a", "legacy-b"):
            d = os.path.join(hbase, slug)
            os.makedirs(d, exist_ok=True)
            hp = os.path.join(d, "helper.py")
            with open(hp, "w", encoding="utf-8") as fh:
                fh.write(legacy)
            os.chmod(hp, 0o755)
            paths.append(hp)
        # SessionStart upgrades legacy-a
        self._hook({"session_id": "up1", "cwd": self.proj, "hook_event_name": "SessionStart", "source": "startup"})
        with open(paths[0], "r", encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("# gf-helper-version: 3.1", src)
        self.assertIn('RULE = "Keep rule"', src)
        self.assertIn('DEFAULT_CMD = "pytest -q"', src)
        self.assertIn('FORBIDDEN_PATTERN = "rm -rf"', src)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(paths[0]).st_mode), 0o755)
        # downgrade again and let gf doctor upgrade
        with open(paths[1], "w", encoding="utf-8") as fh:
            fh.write(legacy)
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "doctor"], env=self.env, cwd=self.proj,
                       capture_output=True, text=True, timeout=60)
        with open(paths[1], "r", encoding="utf-8") as fh:
            self.assertIn("# gf-helper-version: 3.1", fh.read())
        self.assertEqual(helpers.upgrade_all_helpers(), [])

    # ---- Fix 6 ----
    def test_r5_06_nonflaky_unique_sleep_token(self):
        src = self._read("tests", "test_v3.py")
        self.assertIn('tok = "45.{0}{1}".format(os.getpid(), random.randint(1000, 9999))', src)
        self.assertIn('r"(?:^|\\s)sleep\\s+" + _re.escape(tok) + r"(?:\\s|$)"', src)


class TestRound6FinalCertification(unittest.TestCase):
    """Regression tests for the 8 final certification items."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gf-r6-test-")
        self.home = os.path.join(self.tmp, "home")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(self.proj, exist_ok=True)
        self.orig_home = os.environ.get("AGENT_GIRLFRIEND_HOME")
        os.environ["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env = os.environ.copy()
        self.env["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env["HOME"] = self.home
        self.root = os.path.dirname(SCRIPTS)

    def tearDown(self):
        if self.orig_home is None:
            os.environ.pop("AGENT_GIRLFRIEND_HOME", None)
        else:
            os.environ["AGENT_GIRLFRIEND_HOME"] = self.orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read(self, *parts):
        with open(os.path.join(self.root, *parts), "r", encoding="utf-8") as fh:
            return fh.read()

    def _bash(self, sid, cmd, out="5 passed", code=0):
        return subprocess.run([sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"], text=True, capture_output=True,
                              env=self.env, cwd=self.proj, timeout=60,
                              input=json.dumps({"session_id": sid, "cwd": self.proj, "hook_event_name": "PostToolUse",
                                                "tool_name": "Bash", "tool_input": {"command": cmd},
                                                "tool_response": {"stdout": out, "exit_code": code}}))

    def _turn(self, sid):
        with open(os.path.join(self.home, "sessions", "claude-" + sid + ".json"), "r", encoding="utf-8") as fh:
            return json.load(fh)["turn"]

    def test_r6_01_gf_cmd_cursor_lookup(self):
        src = self._read("scripts", "gf.cmd")
        needle = '%USERPROFILE%\\.cursor\\skills\\agent-girlfriend\\scripts\\partner.py'
        self.assertIn(needle, src)
        self.assertLess(src.index(needle), src.index("agent-girlfriend not found"))

    def test_r6_02_install_ps1_cursor_hooks_and_priority(self):
        ps1 = self._read("scripts", "install.ps1")
        self.assertIn("install --agent cursor --file (Join-Path $env:USERPROFILE \".cursor\\hooks.json\")", ps1)
        self.assertIn("if ($Cursor -or ($All -and (Test-Path (Join-Path $env:USERPROFILE \".cursor\"))))", ps1)
        self.assertIn("$NWant -eq 1", ps1)
        if os.name == "posix":
            for homes, expect in (([".claude", ".cursor"], "claude"), ([".cursor"], "cursor")):
                ih = os.path.join(self.tmp, "ih-" + "-".join(homes))
                for h in homes:
                    os.makedirs(os.path.join(ih, h), exist_ok=True)
                env = dict(self.env, HOME=ih, AGENT_GIRLFRIEND_HOME=os.path.join(ih, ".agent-girlfriend"),
                           AGENT_GIRLFRIEND_BIN_DIR=os.path.join(ih, ".local", "bin"))
                env.pop("XDG_CONFIG_HOME", None)
                subprocess.run(["bash", os.path.join(SCRIPTS, "install.sh"), "--no-path-edit"], env=env, cwd=self.proj,
                               capture_output=True, text=True, timeout=90)
                with open(os.path.join(ih, ".agent-girlfriend", "state.json"), "r", encoding="utf-8") as fh:
                    self.assertEqual(json.load(fh).get("agent"), expect, homes)

    def test_r6_03_reader_side_spool_drain(self):
        from gf_core import spool
        srcs = {n: self._read("scripts", *n.split("/")) for n in ("gf_core/swarm.py", "statusline.py", "partner.py",
                                                       "gf_core/cli_v3.py", "dashboard.py")}
        for n, src in srcs.items():
            self.assertIn("drain_pending_spools", src, n)
        if os.name != "posix":
            self.skipTest("fcntl lock holder is POSIX-only")
        import fcntl
        sd = os.path.join(self.home, "sessions")
        os.makedirs(sd, exist_ok=True)
        sp = os.path.join(sd, "claude-r6read.json")
        payload = {"session_id": "r6read", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "echo ok"}, "tool_response": {"stdout": "ok", "exit_code": 0}}
        lk = open(sp + ".lock", "a+")
        fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
        try:
            procs = []
            for _ in range(12):
                p = subprocess.Popen([sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     env=dict(self.env, GF_SPOOL_WAIT_S="0"), cwd=self.proj)
                p.stdin.write(json.dumps(payload))
                p.stdin.close()
                procs.append(p)
            for p in procs:
                p.wait(timeout=60)
            spool_path = sp + ".spool.jsonl"
            self.assertTrue(os.path.exists(spool_path))
            self.assertEqual(sum(1 for _ in open(spool_path, encoding="utf-8")), 12)
            self.assertFalse(os.path.exists(sp))
            # lock still held by outsider: a reader (gf swarm) must drain anyway
            r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "partner.py"), "swarm", "--json"],
                               env=self.env, cwd=self.proj, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(sp), "reader did not drain stranded spool")
            with open(sp, "r", encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["turn"]["tool_calls"], 12)
            self.assertFalse(os.path.exists(spool_path))
            self.assertEqual(spool.drain_pending_spools(sd), 0)
        finally:
            fcntl.flock(lk.fileno(), fcntl.LOCK_UN)
            lk.close()
        # each reader entry point imports cleanly
        for mod in ("statusline", "dashboard"):
            r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, {0!r}); import {1}; from gf_core.spool import drain_pending_spools; print(drain_pending_spools())".format(SCRIPTS, mod)],
                               env=self.env, cwd=self.proj, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_r6_04_strip_ansi_sos_and_unterminated_csi(self):
        A = security.strip_ansi
        E = chr(27)
        self.assertEqual(A("a" + E + "Xhidden payload"), "a")
        self.assertEqual(A("a" + E + "Xhid" + E + chr(92) + "shown"), "ashown")
        self.assertEqual(A("a" + chr(0x98) + "hidden"), "a")
        self.assertEqual(A("a" + chr(0x98) + "hid" + chr(0x9c) + "shown"), "ashown")
        self.assertEqual(A("a" + E + "[31"), "a")
        self.assertEqual(A("a" + chr(0x9b) + "31"), "a")
        self.assertEqual(A("a" + E + "[31mred" + E + "[0m"), "ared")

    def test_r6_05_complete_secret_redaction(self):
        R = security.redact_secrets
        self.assertEqual(R("postgres://user:p4ssw0rd@host/db"), "postgres://user:[REDACTED]@host/db")
        self.assertEqual(R("PASSWORD=abc"), "PASSWORD=[REDACTED]")
        self.assertEqual(R("password: abc"), "password: [REDACTED]")
        self.assertEqual(R("password: abc def"), "password: [REDACTED]")
        self.assertEqual(R("--password abc def"), "--password [REDACTED]")
        self.assertEqual(R("secret: correct horse battery staple"), "secret: [REDACTED]")
        self.assertEqual(R("password=abc;def"), "password=[REDACTED]")
        self.assertEqual(R('{"password": "abc def\n ghi"}'), '{"password": "[REDACTED]"}')
        self.assertEqual(R('{"password": "correct horse battery"}'), '{"password": "[REDACTED]"}')

    def test_r6_06_dynamic_sleep_token(self):
        src = self._read("tests", "test_v3.py")
        self.assertIn('tok = "45.{0}{1}".format(os.getpid(), random.randint(1000, 9999))', src)
        self.assertIn('r"(?:^|\\s)sleep\\s+" + _re.escape(tok) + r"(?:\\s|$)"', src)

    def test_r6_07_tee_log_not_edit_and_extra_writers(self):
        self._bash("tee1", "pytest -q | tee out.txt")
        self.assertEqual(self._turn("tee1")["last_verification"], "pass")
        self._bash("tee2", "pytest -q 2>&1 | tee /tmp/pytest.log")
        self.assertEqual(self._turn("tee2")["last_verification"], "pass")
        self._bash("tee3", "pytest -q | tee out.txt && cp a b")
        self.assertIsNone(self._turn("tee3")["last_verification"])
        rx = hook._get_shell_edit_re()
        for c in ("truncate -s 0 app.py", "dd if=/dev/zero of=app.py", "curl -o app.py http://x",
                  "wget -O app.py http://x", "unzip patch.zip", "tar -xf patch.tar", "git stash"):
            self.assertTrue(rx.search(c), c)
            sid = "w" + str(abs(hash(c)))
            self._bash(sid, "pytest -q && " + c)
            self.assertIsNone(self._turn(sid)["last_verification"], c)

    def test_r6_08_backup_custom_legacy_helper(self):
        from gf_core import helpers
        hbase = os.path.join(self.home, "helpers")
        custom_dir = os.path.join(hbase, "custom-legacy")
        plain_dir = os.path.join(hbase, "plain-legacy")
        os.makedirs(custom_dir)
        os.makedirs(plain_dir)
        custom = ('#!/usr/bin/env python3\nTITLE = "C"\nRULE = "R"\nDEFAULT_CMD = ""\nFORBIDDEN_PATTERN = ""\n\n'
                  'def my_custom_check():\n    return 42\n\ndef main():\n    return my_custom_check()\n')
        plain = '#!/usr/bin/env python3\nTITLE = "P"\nRULE = "R"\nDEFAULT_CMD = ""\nFORBIDDEN_PATTERN = ""\n\ndef main():\n    return 0\n'
        with open(os.path.join(custom_dir, "helper.py"), "w", encoding="utf-8") as fh:
            fh.write(custom)
        with open(os.path.join(plain_dir, "helper.py"), "w", encoding="utf-8") as fh:
            fh.write(plain)
        upgraded = helpers.upgrade_all_helpers()
        self.assertEqual(len(upgraded), 2)
        bak = os.path.join(custom_dir, "helper.py.bak")
        self.assertTrue(os.path.exists(bak))
        with open(bak, "r", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), custom)
        with open(os.path.join(custom_dir, "helper.py"), "r", encoding="utf-8") as fh:
            self.assertIn("# gf-helper-version: 3.1", fh.read())
        self.assertFalse(os.path.exists(os.path.join(plain_dir, "helper.py.bak")))


class TestRound7Certification(unittest.TestCase):
    """Comprehensive regression tests for all 10 Round 7 certification items."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gf-r7-test-")
        self.home = os.path.join(self.tmp, "home")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(self.proj, exist_ok=True)
        self.orig_home = os.environ.get("AGENT_GIRLFRIEND_HOME")
        os.environ["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env = os.environ.copy()
        self.env["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env["HOME"] = self.home
        self.root = os.path.dirname(SCRIPTS)

    def tearDown(self):
        if self.orig_home is None:
            os.environ.pop("AGENT_GIRLFRIEND_HOME", None)
        else:
            os.environ["AGENT_GIRLFRIEND_HOME"] = self.orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read(self, *parts):
        with open(os.path.join(self.root, *parts), "r", encoding="utf-8") as fh:
            return fh.read()

    def _bash(self, sid, cmd, out="5 passed", code=0):
        return subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"],
            text=True, capture_output=True, env=self.env, cwd=self.proj, timeout=60,
            input=json.dumps({
                "session_id": sid, "cwd": self.proj, "hook_event_name": "PostToolUse",
                "tool_name": "Bash", "tool_input": {"command": cmd},
                "tool_response": {"stdout": out, "exit_code": code},
            }),
        )

    def _turn(self, sid):
        with open(os.path.join(self.home, "sessions", "claude-" + sid + ".json"), "r", encoding="utf-8") as fh:
            return json.load(fh)["turn"]

    # ---- Item 1 ----
    def test_r7_01_install_ps1_uninstall_cursor_hooks(self):
        ps1 = self._read("scripts", "install.ps1")
        self.assertIn('@("cursor",     (Join-Path $env:USERPROFILE ".cursor\\hooks.json"))', ps1)
        pwsh = "/tmp/r5p1/pwsh/pwsh"
        if os.path.isfile(pwsh) and os.access(pwsh, os.X_OK):
            up = os.path.join(self.tmp, "pwsh-up1")
            os.makedirs(up)
            env = dict(self.env, USERPROFILE=up, HOME=up)
            ps1_path = os.path.join(SCRIPTS, "install.ps1")
            r = subprocess.run([pwsh, "-NoProfile", "-File", ps1_path, "-Cursor", "-Hooks", "-NoPathEdit"],
                               env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            ch = os.path.join(up, ".cursor", "hooks.json")
            self.assertTrue(os.path.isfile(ch))
            with open(ch, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            d.setdefault("hooks", {}).setdefault("stop", []).append({"command": "echo keep-user-hook"})
            with open(ch, "w", encoding="utf-8") as fh:
                json.dump(d, fh, indent=2)
            r2 = subprocess.run([pwsh, "-NoProfile", "-File", ps1_path, "-Uninstall", "-NoPathEdit"],
                                env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            with open(ch, "r", encoding="utf-8") as fh:
                raw = fh.read()
            self.assertNotIn("agent-girlfriend", raw)
            self.assertNotIn("hook.py", raw)
            self.assertIn("keep-user-hook", raw)

    # ---- Item 2 ----
    def test_r7_02_install_ps1_strict_cmdletbinding(self):
        ps1 = self._read("scripts", "install.ps1")
        self.assertIn("[CmdletBinding()]", ps1)
        self.assertLess(ps1.index("[CmdletBinding()]"), ps1.index("param("))
        pwsh = "/tmp/r5p1/pwsh/pwsh"
        if os.path.isfile(pwsh) and os.access(pwsh, os.X_OK):
            up = os.path.join(self.tmp, "pwsh-up2")
            os.makedirs(up)
            env = dict(self.env, USERPROFILE=up, HOME=up)
            ps1_path = os.path.join(SCRIPTS, "install.ps1")
            for bad in ("-Bogus", "-DryRun"):
                r = subprocess.run([pwsh, "-NoProfile", "-File", ps1_path, bad, "-NoPathEdit"],
                                   env=env, capture_output=True, text=True, timeout=60)
                self.assertNotEqual(r.returncode, 0, bad + " unexpectedly succeeded")
            self.assertFalse(os.path.exists(os.path.join(up, ".agents")))

    # ---- Item 3 ----
    def test_r7_03_gf_cmd_crlf_and_gitattributes(self):
        ga = self._read(".gitattributes")
        self.assertIn("*.cmd text eol=crlf", ga)
        with open(os.path.join(SCRIPTS, "gf.cmd"), "rb") as fh:
            raw = fh.read()
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))

    # ---- Item 4 ----
    def test_r7_04_installers_skip_pycache(self):
        if os.name == "posix":
            ih = os.path.join(self.tmp, "ih-pyc")
            os.makedirs(ih)
            env = dict(self.env, HOME=ih, AGENT_GIRLFRIEND_HOME=os.path.join(ih, ".agent-girlfriend"),
                       AGENT_GIRLFRIEND_BIN_DIR=os.path.join(ih, ".local", "bin"))
            env.pop("XDG_CONFIG_HOME", None)
            r = subprocess.run(["bash", os.path.join(SCRIPTS, "install.sh"), "--claude", "--no-path-edit"],
                               env=env, cwd=self.proj, capture_output=True, text=True, timeout=90)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            inst = os.path.join(ih, ".claude", "skills", "agent-girlfriend")
            self.assertTrue(os.path.isdir(inst))
            for root, dirs, files in os.walk(inst):
                self.assertNotIn("__pycache__", dirs)
                for fn in files:
                    self.assertFalse(fn.endswith(".pyc"), fn)
        ps1 = self._read("scripts", "install.ps1")
        self.assertIn("__pycache__", ps1)
        self.assertIn(".pyc", ps1)

    # ---- Item 5 ----
    def test_r7_05_spool_sidecar_commit_lock_and_orphan_drain(self):
        sd = os.path.join(self.home, "sessions")
        os.makedirs(sd, exist_ok=True)
        sid = "r7race"
        key = "claude-" + sid
        sp = os.path.join(sd, key + ".json")
        spool_path = sp + ".spool.jsonl"
        payload = {
            "session_id": sid, "cwd": self.proj, "hook_event_name": "PostToolUse",
            "tool_name": "Bash", "tool_input": {"command": "echo ok"},
            "tool_response": {"stdout": "ok", "exit_code": 0},
        }
        # Adversarial race: pause lock-holding hook right after apply_session_event(),
        # then spool 50 events and run reader drain_pending_spools(sd) during that window!
        paused = threading.Event()
        resume = threading.Event()
        orig_apply = hook.apply_session_event

        def hooked_apply(sess_obj, pl_obj, ev_name, ev_low, agent, proj):
            res = orig_apply(sess_obj, pl_obj, ev_name, ev_low, agent, proj)
            if pl_obj.get("_trigger_pause"):
                paused.set()
                resume.wait(timeout=15)
            return res

        hook_pl = dict(payload, _trigger_pause=True)
        err = []

        def run_holder():
            try:
                hook.process(hook_pl, ["claude"])
            except Exception as exc:
                err.append(exc)

        hook.apply_session_event = hooked_apply
        try:
            t = threading.Thread(target=run_holder)
            t.start()
            self.assertTrue(paused.wait(timeout=10), "holder hook did not reach pause point")
            # Write 50 spooled events while holder holds sp.lock
            with open(spool_path, "w", encoding="utf-8") as fh:
                for _ in range(50):
                    fh.write(json.dumps({"event": "PostToolUse", "payload": payload}) + "\n")
            # Reader drains all 50 while holder is paused!
            drained = hook.drain_pending_spools(sd)
            self.assertGreaterEqual(drained, 1)
            resume.set()
            t.join(timeout=15)
            self.assertFalse(err, err)
        finally:
            hook.apply_session_event = orig_apply

        with open(sp, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["turn"]["tool_calls"], 51, "Lost events across sidecar/save race!")
        self.assertFalse(os.path.exists(spool_path))
        self.assertFalse(os.path.exists(sp + ".replay.jsonl"))

        # Orphan .drain.<dead_pid>.* recovery
        orphan = spool_path + ".drain.999999.123456"
        with open(orphan, "w", encoding="utf-8") as fh:
            for _ in range(5):
                fh.write(json.dumps({"event": "PostToolUse", "payload": payload}) + "\n")
        drained2 = hook.drain_pending_spools(sd)
        self.assertGreaterEqual(drained2, 1)
        self.assertFalse(os.path.exists(orphan))
        with open(sp, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["turn"]["tool_calls"], 56)

    # ---- Item 6 ----
    def test_r7_06_secret_redaction_completeness(self):
        R = security.redact_secrets
        self.assertEqual(R("redis://:onlypass@localhost:6379/0"), "redis://:[REDACTED]@localhost:6379/0")
        self.assertEqual(R("mongodb://:onlypass@host/db"), "mongodb://:[REDACTED]@host/db")
        self.assertEqual(R("postgres://admin:pa@ss@db/app"), "postgres://admin:[REDACTED]@db/app")
        self.assertEqual(R("postgres://admin:p/ss@db/app"), "postgres://admin:[REDACTED]@db/app")
        self.assertEqual(R("postgres://admin:p@ss w0rd@db:5432/app"), "postgres://admin:[REDACTED]@db:5432/app")
        self.assertEqual(R("db.password = x y"), "db.password = [REDACTED]")
        self.assertEqual(R("passphrase: correct horse battery"), "passphrase: [REDACTED]")
        self.assertEqual(R("secret_key=mysecret123"), "secret_key=[REDACTED]")
        self.assertEqual(R('password=""'), 'password=""')
        self.assertEqual(R("password=''"), "password=''")

    # ---- Item 7 ----
    def test_r7_07_strip_ansi_sos_bel_and_nested_csi(self):
        A = security.strip_ansi
        E = chr(27)
        self.assertEqual(A("a" + E + "XSECRET" + chr(7) + "b"), "ab")
        self.assertEqual(A("a" + E + "[" + E + "[31mb"), "ab")

    # ---- Item 8 ----
    def test_r7_08_shell_edit_precision(self):
        self._bash("t8a", "pytest -q | tee -a out.txt")
        self.assertEqual(self._turn("t8a")["last_verification"], "pass")
        self._bash("t8b", "pytest -q | tee --append out.log")
        self.assertEqual(self._turn("t8b")["last_verification"], "pass")
        self._bash("t8c", "pytest -q | tee out.txt out.py")
        self.assertIsNone(self._turn("t8c")["last_verification"])
        rx = hook._get_shell_edit_re()
        for c in ("curl -sLo app.py http://x", "curl -so app.py http://x", "git -C . stash", "unzip patch.zip"):
            self.assertTrue(rx.search(c), c)
        for c in ("git -C . stash list", "git -C . stash show", "unzip -l patch.zip", "pytest -q | tee -a out.txt"):
            self.assertFalse(rx.search(c), c)

    # ---- Item 9 ----
    def test_r7_09_v2_helper_upgrade_and_binary_bak_everywhere(self):
        from gf_core import helpers
        hbase = os.path.join(self.home, "helpers")
        # 1. Unmodified real v2 template -> upgrades cleanly with NO .bak
        v2_dir = os.path.join(hbase, "v2-clean")
        os.makedirs(v2_dir)
        v2_src = (
            "#!/usr/bin/env python3\n"
            '"""V2 Clean: reminder helper generated by agent-girlfriend.\n\n'
            "Prints the rule and records each use in usage.log next to this file.\n"
            '"""\n'
            "import datetime\nimport os\n\n"
            "RULE = 'Always run unit tests'\n\n"
            'if __name__ == "__main__":\n'
            "    here = os.path.dirname(os.path.abspath(__file__))\n"
            '    with open(os.path.join(here, "usage.log"), "a", encoding="utf-8") as fh:\n'
            '        fh.write(datetime.datetime.now().isoformat(timespec="seconds") + " used\\n")\n'
            '    print("[v2-clean] " + RULE)\n'
        )
        v2_hp = os.path.join(v2_dir, "helper.py")
        with open(v2_hp, "w", encoding="utf-8") as fh:
            fh.write(v2_src)
        up = helpers.upgrade_all_helpers()
        self.assertIn(v2_hp, up)
        with open(v2_hp, "r", encoding="utf-8") as fh:
            new_v2 = fh.read()
        self.assertIn("# gf-helper-version: 3.1", new_v2)
        self.assertIn('TITLE = "V2 Clean"', new_v2)
        self.assertIn('RULE = "Always run unit tests"', new_v2)
        self.assertFalse(os.path.exists(v2_hp + ".bak"))

        # 2. CRLF customized helper (edited inside main() body) via upgrade_all_helpers() -> byte-exact .bak
        c1_dir = os.path.join(hbase, "cust-main")
        os.makedirs(c1_dir)
        c1_bytes = (
            b"#!/usr/bin/env python3\r\n"
            b'TITLE = "Cust"\r\nRULE = "Keep me"\r\nDEFAULT_CMD = ""\r\nFORBIDDEN_PATTERN = ""\r\n\r\n'
            b'def main():\r\n    print("my custom main logic")\r\n    return 0\r\n'
        )
        c1_hp = os.path.join(c1_dir, "helper.py")
        with open(c1_hp, "wb") as fh:
            fh.write(c1_bytes)
        helpers.upgrade_all_helpers()
        self.assertTrue(os.path.exists(c1_hp + ".bak"))
        with open(c1_hp + ".bak", "rb") as fh:
            self.assertEqual(fh.read(), c1_bytes)

        # 3. Same via ensure_helper_files() -> byte-exact .bak
        info = helpers.ensure_helper_files("cust-ensure", "Keep ensure")
        c2_hp = os.path.join(info["hdir"], "helper.py")
        with open(c2_hp, "wb") as fh:
            fh.write(c1_bytes)
        helpers.ensure_helper_files("cust-ensure", "Keep ensure")
        self.assertTrue(os.path.exists(c2_hp + ".bak"))
        with open(c2_hp + ".bak", "rb") as fh:
            self.assertEqual(fh.read(), c1_bytes)

    # ---- Item 10 ----
    def test_r7_10_exact_token_matching_in_r4_14(self):
        src = self._read("tests", "test_v3.py")
        self.assertIn('ps = subprocess.run(["ps", "-eo", "pid,args"]', src)
        self.assertIn('r"(?:^|\\s)sleep\\s+" + _re.escape(tok) + r"(?:\\s|$)"', src)


def _r8_count_lines(path):
    with open(path, encoding="utf-8") as fh:
        return sum(1 for _ in fh)


class TestRound8ReplayLockTimeout(unittest.TestCase):
    """Regression: commit (.replay.lock) timeout must never let a reader drain into a stale hook save."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gf-r8-test-")
        self.home = os.path.join(self.tmp, "home")
        self.proj = os.path.join(self.tmp, "proj")
        self.pause = os.path.join(self.tmp, "pause")
        for d in (self.home, self.proj, self.pause):
            os.makedirs(d, exist_ok=True)
        self.env = os.environ.copy()
        self.env["AGENT_GIRLFRIEND_HOME"] = self.home
        self.env["HOME"] = self.home

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


    def test_r8_01_reader_skips_when_replay_lock_busy(self):
        sd = os.path.join(self.home, "sessions")
        os.makedirs(sd, exist_ok=True)
        sid = "r8lock"
        sp = os.path.join(sd, "claude-" + sid + ".json")
        spool_path = sp + ".spool.jsonl"
        payload = {
            "session_id": sid, "cwd": self.proj, "hook_event_name": "PostToolUse",
            "tool_name": "Bash", "tool_input": {"command": "echo ok"},
            "tool_response": {"stdout": "ok", "exit_code": 0},
        }
        hook_env = dict(self.env, GF_TEST_PAUSE_BEFORE_SAVE=self.pause)
        holder = subprocess.Popen([sys.executable, os.path.join(SCRIPTS, "hook.py"), "claude"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=hook_env, cwd=self.proj)
        holder.stdin.write(json.dumps(payload))
        holder.stdin.close()
        t0 = time.time()
        while not os.path.exists(os.path.join(self.pause, "paused")) and time.time() - t0 < 20:
            time.sleep(0.02)
        self.assertTrue(os.path.exists(os.path.join(self.pause, "paused")), "hook never reached pre-save pause")
        # 50 events spool while the hook holds .replay.lock (session lock too)
        with open(spool_path, "a", encoding="utf-8") as fh:
            for _ in range(50):
                fh.write(json.dumps({"id": "r8-%d" % _, "event": "PostToolUse", "payload": payload}) + "\n")
        # Reader with a short wait: must time out on .replay.lock and NOT drain.
        reader_env = dict(self.env, GF_READER_REPLAY_LOCK_WAIT_S="0.3")
        code = ("import sys; sys.path.insert(0, {0!r}); import hook; print(hook.drain_pending_spools({1!r}))"
                ).format(SCRIPTS, sd)
        r = subprocess.run([sys.executable, "-c", code], env=reader_env, cwd=self.proj,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "0", "reader drained while commit lock was held")
        self.assertTrue(os.path.exists(spool_path), "reader claimed spool while commit lock was held")
        self.assertEqual(_r8_count_lines(spool_path), 50)
        self.assertFalse(os.path.exists(sp + ".replay.jsonl"))
        # Keep the hook paused beyond the default 5s reader timeout as well, then a default reader.
        time.sleep(5.6)
        r = subprocess.run([sys.executable, "-c", code], env=self.env, cwd=self.proj,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "0", "default reader drained while commit lock was held")
        self.assertTrue(os.path.exists(spool_path), "gf status drained spool while commit lock was held")
        self.assertEqual(_r8_count_lines(spool_path), 50)
        # Release the hook; it saves its own event.
        with open(os.path.join(self.pause, "go"), "w", encoding="utf-8") as fh:
            fh.write("go")
        holder.wait(timeout=60)
        self.assertEqual(holder.returncode, 0)
        # Next read applies the 50 spooled events: zero lost.
        subprocess.run([sys.executable, "-c", code], env=self.env, cwd=self.proj,
                       capture_output=True, text=True, timeout=60)
        with open(sp, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["turn"]["tool_calls"], 51)
        self.assertFalse(os.path.exists(spool_path))
        with open(os.path.join(SCRIPTS, "hook.py"), "r", encoding="utf-8") as _fh:
            src = _fh.read()
        self.assertIn("if not rlock.acquired:", src)


if __name__ == "__main__":




    unittest.main(verbosity=2)
