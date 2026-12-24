#!/usr/bin/env python3
"""Automated tests for agent-girlfriend v2 (pure stdlib unittest).

Run:  python3 -m unittest discover -s tests -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
PARTNER = os.path.join(SCRIPTS, "partner.py")
HOOK = os.path.join(SCRIPTS, "hook.py")
INSTALL = os.path.join(SCRIPTS, "install.sh")
sys.path.insert(0, SCRIPTS)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ag-test-")
        self.proj = os.path.join(self.tmp, "proj")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.proj)
        os.makedirs(self.home)
        self.env = dict(os.environ, HOME=self.home, AGENT_GIRLFRIEND_HOME=os.path.join(self.home, ".agent-girlfriend"),
                        AGENT_GIRLFRIEND_DEBUG="1")
        self.env.pop("AGENT_GIRLFRIEND_DIR", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def partner(self, *args, cwd=None, check=True):
        r = subprocess.run([sys.executable, PARTNER, "--dir", cwd or self.proj] + list(args),
                           capture_output=True, text=True, env=self.env)
        if check:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def state(self):
        with open(os.path.join(self.proj, ".agent-girlfriend", "state.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def hook(self, payload, *argv):
        data = payload if isinstance(payload, str) else json.dumps(payload)
        r = subprocess.run([sys.executable, HOOK] + list(argv), input=data, capture_output=True,
                           text=True, env=self.env, cwd=self.proj)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def sessions(self):
        d = os.path.join(self.home, ".agent-girlfriend", "sessions")
        out = {}
        if os.path.isdir(d):
            for n in os.listdir(d):
                if n.endswith(".json"):
                    with open(os.path.join(d, n), encoding="utf-8") as fh:
                        out[n] = json.load(fh)
        return out

    def write_transcript(self, name, messages):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n")
            for mid, usage in messages:
                fh.write(json.dumps({"type": "assistant", "message": {"id": mid, "usage": usage}}) + "\n")
        return p


class TestV1Compatibility(Base):
    def test_v1_commands(self):
        r = self.partner("init", "--agent", "claude")
        self.assertIn("Claudia", r.stdout)
        r = self.partner("init", "--agent", "claude")
        self.assertIn("already exists", r.stdout)
        r = self.partner("win", "--first-shot", "--verified", "--efficient")
        self.assertIn("Win +25 XP", r.stdout)
        r = self.partner("mistake", "--kind", "bug")
        self.assertIn("Mistake (bug) -6 XP", r.stdout)
        r = self.partner("lesson", "Run tests before saying done", "--root-cause", "never executed")
        self.assertIn("Lesson logged +6 XP", r.stdout)
        self.partner("win", "--efficient")
        self.partner("win", "--efficient")
        self.partner("win", "--efficient")
        r = self.partner("date")
        self.assertIn("Date night", r.stdout)
        self.partner("helper", "lint-bot")
        self.partner("vow", "Always verify")
        r = self.partner("rename", "Claudette")
        self.assertIn("Claudette", r.stdout)
        r = self.partner("mode", "quiet")
        self.assertIn("quiet", r.stdout)
        r = self.partner("status")
        self.assertIn("XP:", r.stdout)
        st = json.loads(self.partner("status", "--json").stdout)
        self.assertEqual(st["partner"], "Claudette")
        self.assertEqual(st["mode"], "quiet")
        self.assertIn("lint-bot", st["helpers"])
        for h in st["history"]:
            self.assertEqual(h["source"], "self")

    def test_roster(self):
        for agent, name in [("grok", "Gloria"), ("cursor", "Gracia"), ("gemini", "Gema"), ("codex", "Gina"),
                            ("muse", "Musa"), ("deepseek", "Daisy")]:
            d = os.path.join(self.tmp, agent)
            os.makedirs(d)
            r = self.partner("init", "--agent", agent, cwd=d)
            self.assertIn(name, r.stdout)

    def test_v1_state_migrates(self):
        os.makedirs(os.path.join(self.proj, ".agent-girlfriend"))
        v1 = {"version": 1, "agent": "grok", "partner": "Gloria", "mode": "normal", "xp": 120, "stage": "Dating",
              "mood": "happy", "streak": 2, "efficiency_streak": 1, "tasks": 6, "wins": 5, "mistakes": 1,
              "lessons": 1, "tasks_since_lesson": 1, "time_together": 2, "dates": 0, "last_date_task": -3,
              "helpers": [], "vows": [], "events_seen": [], "last_event": None,
              "history": [{"type": "win", "xp": 8, "note": "", "at": "x"}]}
        with open(os.path.join(self.proj, ".agent-girlfriend", "state.json"), "w") as fh:
            json.dump(v1, fh)
        self.partner("win", "--verified")
        st = self.state()
        self.assertEqual(st["xp"], 133)
        self.assertIn("metrics", st)
        self.assertEqual(st["history"][0]["source"], "self")


class TestMetricsCompactionFamily(Base):
    def test_metrics(self):
        self.partner("init", "--agent", "cursor")
        self.partner("win", "--verified")
        self.partner("win")
        r = self.partner("metrics")
        self.assertIn("Self-reported: 2", r.stdout)
        m = json.loads(self.partner("metrics", "--json").stdout)
        self.assertEqual(m["self_reported_entries"], 2)
        self.assertEqual(m["hook_scored_turns"], 0)
        self.assertEqual(m["self_reported_verified_rate_pct"], 50.0)

    def test_compaction_over_100_tasks(self):
        self.partner("init", "--agent", "claude")
        for i in range(110):
            self.partner("win", "--verified", "--note", "task {0}".format(i))
            if i % 3 == 0:
                self.partner("lesson", "Lesson number {0}: always verify outputs carefully".format(i))
        r = self.partner("compact", "--json")
        rep = json.loads(r.stdout)
        self.assertLessEqual(rep["active_lessons"], 20)
        self.assertLess(rep["context_tokens_estimate"], 150)
        st = self.state()
        self.assertLessEqual(len(st["history"]), 20)
        self.assertLessEqual(len(st["metrics"]), 200)
        with open(os.path.join(self.proj, ".agent-girlfriend", "lessons.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertLessEqual(text.count("Lesson #"), 20)
        arch = os.path.join(self.proj, ".agent-girlfriend", "lessons-archive.md")
        self.assertTrue(os.path.exists(arch))
        with open(arch, encoding="utf-8") as fh:
            self.assertIn("Lesson number 0", fh.read())
        ctx = self.partner("context").stdout
        self.assertLess(len(ctx), 600)
        self.assertIn("Claudia", ctx)
        self.assertGreaterEqual(st["lessons"], 37)

    def test_spawn_helper(self):
        self.partner("init", "--agent", "claude")
        r = self.partner("spawn-helper", "Check Links", "--from-lesson", "Check every URL resolves before citing it")
        self.assertIn("Spawned", r.stdout)
        hdir = os.path.join(self.home, ".agent-girlfriend", "helpers", "check-links")
        self.assertTrue(os.path.exists(os.path.join(hdir, "SKILL.md")))
        self.assertTrue(os.path.exists(os.path.join(hdir, "helper.py")))
        with open(os.path.join(hdir, "SKILL.md"), encoding="utf-8") as fh:
            self.assertIn("Check every URL resolves", fh.read())
        out = subprocess.run([sys.executable, os.path.join(hdir, "helper.py")], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        self.assertIn("Check every URL", out.stdout)
        st = self.state()
        self.assertEqual(len(st["family"]), 1)
        self.assertEqual(st["family"][0]["slug"], "check-links")
        # idempotent
        r = self.partner("spawn-helper", "Check Links", "--from-lesson", "Check every URL resolves before citing it")
        self.assertEqual(len(self.state()["family"]), 1)
        r = self.partner("spawn-helper", "x", "--from-lesson", "short", check=False)
        self.assertNotEqual(r.returncode, 0)


class TestClaudeHooks(Base):
    def post(self, command, response, sid="s1", event="PostToolUse", tool="Bash"):
        return self.hook({"session_id": sid, "transcript_path": "", "cwd": self.proj, "hook_event_name": event,
                          "tool_name": tool, "tool_input": {"command": command}, "tool_response": response})

    def stop(self, transcript, sid="s1", event="Stop"):
        return self.hook({"session_id": sid, "transcript_path": transcript, "cwd": self.proj,
                          "hook_event_name": event, "stop_hook_active": False})

    def test_pass_and_tokens(self):
        self.partner("init", "--agent", "claude")
        tr = self.write_transcript("t1.jsonl", [
            ("m1", {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 1000,
                    "cache_creation_input_tokens": 200}),
            ("m1", {"input_tokens": 100, "output_tokens": 80, "cache_read_input_tokens": 1000,
                    "cache_creation_input_tokens": 200}),  # streamed duplicate id
            ("m2", {"input_tokens": 20, "output_tokens": 40, "cache_read_input_tokens": 1300,
                    "cache_creation_input_tokens": 0}),
        ])
        self.hook({"session_id": "s1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Edit",
                   "tool_input": {"file_path": "a.py"}, "tool_response": {"ok": True}})
        self.post("python -m pytest -q", {"stdout": "............\n===== 12 passed in 0.30s =====", "stderr": "",
                                          "interrupted": False})
        self.stop(tr)
        st = self.state()
        self.assertEqual(st["tasks"], 1)
        last = st["history"][-1]
        self.assertEqual(last["source"], "hook")
        self.assertEqual(last["type"], "win")
        self.assertEqual(last["xp"], 20)  # base 8 + first shot 7 + verified 5
        m = st["metrics"][-1]
        self.assertEqual(m["source"], "hook")
        self.assertTrue(m["verified"])
        self.assertEqual(m["tokens"]["input_tokens"], 120)
        self.assertEqual(m["tokens"]["output_tokens"], 120)
        self.assertEqual(m["tokens"]["cache_read_input_tokens"], 2300)
        self.assertEqual(m["tokens"]["cache_creation_input_tokens"], 200)
        self.assertEqual(m["tokens"]["total"], 440)
        self.assertEqual(m["tokens"]["cache_read_input_tokens"], 2300)
        sess = self.sessions()["claude-s1.json"]
        self.assertEqual(sess["last_turn"]["last_verification_summary"], "12/12 passed")
        # SessionEnd right after Stop must not double count
        self.stop(tr, event="SessionEnd")
        self.assertEqual(self.state()["tasks"], 1)

    def test_second_turn_token_delta_and_efficiency(self):
        self.partner("init", "--agent", "claude")
        tr1 = self.write_transcript("a.jsonl", [("m1", {"input_tokens": 1000, "output_tokens": 1000,
                                                        "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0})])
        self.post("pytest", {"stdout": "3 passed in 0.1s"})
        self.stop(tr1)
        tr2 = self.write_transcript("a.jsonl", [("m1", {"input_tokens": 1000, "output_tokens": 1000,
                                                        "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}),
                                                ("m2", {"input_tokens": 500, "output_tokens": 500,
                                                        "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0})])
        self.post("pytest", {"stdout": "3 passed in 0.1s"})
        self.stop(tr2)
        st = self.state()
        self.assertEqual(st["tasks"], 2)
        m = st["metrics"][-1]
        self.assertEqual(m["tokens_turn"], 1000)
        self.assertEqual(m["baseline_tokens"], 2000)
        self.assertEqual(m["token_delta_pct"], -50.0)
        self.assertTrue(m["efficient"])
        self.assertEqual(st["history"][-1]["xp"], 25)
        mm = json.loads(self.partner("metrics", "--json").stdout)
        self.assertEqual(mm["hook_scored_turns"], 2)
        self.assertEqual(mm["hook_share_pct"], 100.0)

    def test_failed_verification(self):
        self.partner("init", "--agent", "claude")
        self.post("pytest -q", {"stdout": "=== 2 failed, 10 passed in 0.4s ==="})
        self.stop("")
        st = self.state()
        self.assertEqual(st["history"][-1]["type"], "mistake")
        self.assertEqual(st["history"][-1]["kind"], "bug")
        self.assertEqual(st["history"][-1]["source"], "hook")

    def test_nonzero_exit_code_and_repeated_error(self):
        self.partner("init", "--agent", "claude")
        for _ in range(2):
            self.post("npm run buld", {"stdout": "", "stderr": "npm ERR! missing script: buld", "exit_code": 1})
        self.stop("")
        st = self.state()
        self.assertEqual(st["history"][-1]["kind"], "repeated")
        m = st["metrics"][-1]
        self.assertEqual(m["tool_errors"], 2)
        self.assertEqual(m["repeated_errors"], 1)

    def test_edit_without_verification_is_unverified(self):
        self.partner("init", "--agent", "claude")
        self.hook({"session_id": "s1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Write",
                   "tool_input": {"file_path": "a.py", "content": "x"}, "tool_response": "ok"})
        self.stop("")
        self.assertEqual(self.state()["history"][-1]["kind"], "unverified")

    def test_no_activity_not_scored_and_no_state(self):
        self.stop("")
        self.assertFalse(os.path.exists(os.path.join(self.proj, ".agent-girlfriend", "state.json")))
        self.partner("init", "--agent", "claude")
        self.stop("")
        self.assertEqual(self.state()["tasks"], 0)

    def test_never_crashes(self):
        for payload in ["", "not json", "[]", "null", "{}", '{"hook_event_name": 5}',
                        '{"hook_event_name":"PostToolUse","tool_input":"str","tool_response":[1,2]}',
                        '{"hook_event_name":"Stop","transcript_path":"/nonexistent/x.jsonl"}']:
            self.hook(payload)
        r = subprocess.run([sys.executable, HOOK], stdin=subprocess.DEVNULL, capture_output=True, env=self.env)
        self.assertEqual(r.returncode, 0)


class TestCursorHooks(Base):
    def base(self, event, **kw):
        p = {"conversation_id": "conv-1", "generation_id": "gen-1", "hook_event_name": event,
             "cursor_version": "2.0", "workspace_roots": [self.proj], "transcript_path": None}
        p.update(kw)
        return p

    def test_cursor_shell_pass(self):
        self.partner("init", "--agent", "cursor")
        tr = self.write_transcript("c.jsonl", [("c1", {"input_tokens": 300, "output_tokens": 100,
                                                       "cache_read_input_tokens": 50, "cache_creation_input_tokens": 0})])
        self.hook(self.base("afterFileEdit", file_path=os.path.join(self.proj, "a.ts"),
                            edits=[{"old_string": "a", "new_string": "b"}]))
        self.hook(self.base("afterShellExecution", command="npx vitest run",
                            output=" Test Files  1 passed (1)\n      Tests  8 passed (8)", duration=900, sandbox=False))
        p = self.base("stop", status="completed", loop_count=0)
        p["transcript_path"] = tr
        self.hook(p)
        st = self.state()
        self.assertEqual(st["tasks"], 1)
        self.assertEqual(st["history"][-1]["source"], "hook")
        self.assertEqual(st["history"][-1]["type"], "win")
        self.assertTrue(st["metrics"][-1]["verified"])
        self.assertEqual(st["metrics"][-1]["tokens"]["total"], 400)
        self.assertEqual(st["metrics"][-1]["tokens"]["cache_read_input_tokens"], 50)
        self.assertIn("cursor-conv-1.json", self.sessions())

    def test_cursor_shell_failure_from_output(self):
        self.partner("init", "--agent", "cursor")
        self.hook(self.base("afterShellExecution", command="cargo test",
                            output="test result: FAILED. 1 failed; 3 passed", duration=10, sandbox=False))
        self.hook(self.base("stop", status="completed", loop_count=0))
        st = self.state()
        self.assertEqual(st["history"][-1]["kind"], "bug")

    def test_cursor_generic_error_and_exit_code(self):
        self.partner("init", "--agent", "cursor")
        self.hook(self.base("afterShellExecution", command="./missing.sh",
                            output="bash: ./missing.sh: No such file or directory", duration=1, sandbox=False))
        self.hook(self.base("afterShellExecution", command="make deploy", output="boom", exit_code=2,
                            duration=1, sandbox=False))
        self.hook(self.base("afterFileEdit", file_path=os.path.join(self.proj, "a.ts"), edits=[]))
        self.hook(self.base("stop", status="completed", loop_count=0))
        m = self.state()["metrics"][-1]
        self.assertEqual(m["tool_errors"], 2)
        self.assertEqual(m["source"], "hook")

    def test_cursor_aborted_stop_not_scored(self):
        self.partner("init", "--agent", "cursor")
        self.hook(self.base("afterShellExecution", command="pytest", output="1 passed", duration=1))
        self.hook(self.base("stop", status="aborted", loop_count=0))
        self.assertEqual(self.state()["tasks"], 0)
        self.hook(self.base("stop", status="completed", loop_count=0))
        self.assertEqual(self.state()["tasks"], 1)


class TestInstallHooks(Base):
    def run_install(self, *args, cwd=None):
        r = subprocess.run(["bash", INSTALL] + list(args), capture_output=True, text=True, env=self.env,
                           cwd=cwd or self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def read(self, p):
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)

    def count_ours(self, data):
        n = 0
        for ev, lst in (data.get("hooks") or {}).items():
            for e in lst:
                if "hooks" in e:
                    n += sum(1 for h in e["hooks"] if "agent-girlfriend" in h.get("command", ""))
                elif "agent-girlfriend" in e.get("command", ""):
                    n += 1
        return n

    def test_claude_hooks_idempotent_preserve_uninstall(self):
        cdir = os.path.join(self.home, ".claude")
        os.makedirs(cdir)
        original = {"model": "opus", "permissions": {"allow": ["Bash(ls)"]},
                    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}],
                              "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}]}}
        sp = os.path.join(cdir, "settings.json")
        with open(sp, "w") as fh:
            json.dump(original, fh)
        self.run_install("--claude", "--hooks")
        d = self.read(sp)
        self.assertEqual(d["model"], "opus")
        self.assertEqual(d["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(d["hooks"]["PreToolUse"], original["hooks"]["PreToolUse"])
        self.assertIn({"hooks": [{"type": "command", "command": "echo mine"}]}, d["hooks"]["Stop"])
        for ev in ("PostToolUse", "Stop", "SessionEnd"):
            self.assertIn(ev, d["hooks"])
        self.assertEqual(self.count_ours(d), 7)
        self.assertTrue(os.path.exists(os.path.join(cdir, "skills", "agent-girlfriend", "scripts", "hook.py")))
        self.assertTrue(os.path.exists(sp + ".agent-girlfriend.bak"))
        self.run_install("--claude", "--hooks")
        self.assertEqual(self.count_ours(self.read(sp)), 7)
        # installed hook command actually runs
        cmd = d["hooks"]["Stop"][-1]["hooks"][0]["command"]
        r = subprocess.run(cmd, shell=True, input="{}", capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.run_install("--claude", "--uninstall")
        d = self.read(sp)
        self.assertEqual(d, original)
        self.assertFalse(os.path.exists(os.path.join(cdir, "skills", "agent-girlfriend")))

    def test_cursor_hooks(self):
        cdir = os.path.join(self.home, ".cursor")
        os.makedirs(cdir)
        hp = os.path.join(cdir, "hooks.json")
        original = {"version": 1, "hooks": {"afterShellExecution": [{"command": "./mine.sh"}],
                                            "beforeReadFile": [{"command": "./guard.sh"}]}}
        with open(hp, "w") as fh:
            json.dump(original, fh)
        self.run_install("--cursor", "--hooks")
        d = self.read(hp)
        self.assertEqual(d["version"], 1)
        self.assertEqual(d["hooks"]["beforeReadFile"], original["hooks"]["beforeReadFile"])
        self.assertIn({"command": "./mine.sh"}, d["hooks"]["afterShellExecution"])
        for ev in ("afterShellExecution", "afterFileEdit", "stop"):
            self.assertTrue(any("agent-girlfriend" in e["command"] for e in d["hooks"][ev]))
        self.assertEqual(self.count_ours(d), 3)
        self.run_install("--cursor", "--hooks")
        self.assertEqual(self.count_ours(self.read(hp)), 3)
        self.run_install("--cursor", "--uninstall")
        self.assertEqual(self.read(hp), original)

    def test_project_and_all_hooks(self):
        proj = os.path.join(self.tmp, "work")
        os.makedirs(proj)
        self.run_install("--project", "--hooks", cwd=proj)
        self.assertEqual(self.count_ours(self.read(os.path.join(proj, ".claude", "settings.json"))), 7)
        self.assertEqual(self.count_ours(self.read(os.path.join(proj, ".grok", "hooks", "agent-girlfriend.json"))), 7)
        self.assertTrue(os.path.exists(os.path.join(proj, ".claude", "skills", "agent-girlfriend", "SKILL.md")))
        self.run_install("--project", "--uninstall", cwd=proj)
        self.assertEqual(self.count_ours(self.read(os.path.join(proj, ".claude", "settings.json"))), 0)
        self.assertEqual(self.count_ours(self.read(os.path.join(proj, ".grok", "hooks", "agent-girlfriend.json"))), 0)
        self.run_install("--all", "--hooks")
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".claude", "settings.json"))), 7)
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".grok", "hooks", "agent-girlfriend.json"))), 7)
        self.run_install("--all", "--uninstall")
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".claude", "settings.json"))), 0)
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".grok", "hooks", "agent-girlfriend.json"))), 0)

    def test_invalid_json_left_untouched(self):
        cdir = os.path.join(self.home, ".claude")
        os.makedirs(cdir)
        sp = os.path.join(cdir, "settings.json")
        with open(sp, "w") as fh:
            fh.write("{ not json")
        self.run_install("--claude", "--hooks")
        with open(sp) as fh:
            self.assertEqual(fh.read(), "{ not json")

    def test_plain_install_without_hooks(self):
        self.run_install("--claude")
        self.assertTrue(os.path.exists(os.path.join(self.home, ".claude", "skills", "agent-girlfriend", "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "settings.json")))


class TestIntroAndDashboard(Base):
    def test_intro_fast(self):
        r = self.partner("intro", "--fast")
        self.assertIn("How Claude met Claudia", r.stdout)
        self.assertIn("saved 31% tokens", r.stdout)
        self.assertNotIn("\033[", r.stdout)
        self.partner("init", "--agent", "cursor")
        r = self.partner("intro", "--fast")
        self.assertIn("How Cursor met Gracia", r.stdout)
        r = self.partner("intro")  # non-TTY -> instant fallback
        self.assertEqual(r.returncode, 0)

    def test_dashboard_export(self):
        self.partner("init", "--agent", "claude")
        self.partner("win", "--verified")
        out = os.path.join(self.tmp, "dash", "test_dash.html")
        r = self.partner("dashboard", "--export", out)
        self.assertIn("Exported", r.stdout)
        with open(out, encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("Replay Intro", html)
        self.assertIn("Skip", html)
        self.assertIn("Claudia", html)
        self.assertIn('"state"', html)
        self.assertNotIn("__DATA__", html)
        self.assertNotIn(r"<\/script>" + "\n<script>\n(function", html.split('application/json">')[1][:20000].replace("<\\/script>", ""))

    def test_api_state_live(self):
        self.partner("init", "--agent", "claude")
        sys.path.insert(0, SCRIPTS)
        import dashboard
        httpd = dashboard.make_server(self.proj, 0)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            with urllib.request.urlopen("http://127.0.0.1:{0}/api/state".format(port), timeout=5) as r:
                self.assertEqual(r.status, 200)
                data = json.loads(r.read().decode("utf-8"))
            self.assertEqual(data["state"]["partner"], "Claudia")
            self.assertIn("metrics", data)
            self.assertIn("token_series", data)
            with urllib.request.urlopen("http://127.0.0.1:{0}/".format(port), timeout=5) as r:
                self.assertEqual(r.status, 200)
                self.assertIn(b"agent-girlfriend", r.read())
            # live update after a hook-scored turn
            self.partner("win", "--verified")
            with urllib.request.urlopen("http://127.0.0.1:{0}/api/state".format(port), timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
            self.assertEqual(data["state"]["wins"], 1)
        finally:
            httpd.shutdown()
            httpd.server_close()




class TestNativeStatuslineAndCLI(Base):
    def test_statusline_modes_and_resilience(self):
        sl = os.path.join(SCRIPTS, "statusline.py")
        self.partner("init", "--agent", "claude")
        self.partner("win", "--first-shot", "--verified", "--efficient")
        # Plain mode without stdin
        r = subprocess.run([sys.executable, sl, "--dir", self.proj, "--plain"],
                           input="", capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0)
        self.assertIn("Claudia", r.stdout)
        self.assertNotIn("\x1b[", r.stdout)
        self.assertEqual(len(r.stdout.strip().splitlines()), 1)
        # With Claude Code style stdin JSON
        payload = json.dumps({"workspace": {"current_dir": self.proj}, "model": {"display_name": "Claude"},
                              "context_window": {"used_percentage": 42.3}})
        r2 = subprocess.run([sys.executable, sl], input=payload, capture_output=True, text=True, env=self.env)
        self.assertEqual(r2.returncode, 0)
        self.assertIn("Claudia", r2.stdout)
        self.assertIn("42% ctx", r2.stdout)
        # Garbage stdin must still exit 0 and print 1 line
        r3 = subprocess.run([sys.executable, sl, "--plain"], input="{not valid json!!!",
                            capture_output=True, text=True, env=self.env)
        self.assertEqual(r3.returncode, 0)
        self.assertEqual(len(r3.stdout.strip().splitlines()), 1)

    def test_hooks_config_statusline_preserve_and_uninstall(self):
        hc = os.path.join(SCRIPTS, "hooks_config.py")
        cfg_path = os.path.join(self.home, ".claude", "settings.json")
        cmd = "python3 /x/agent-girlfriend/scripts/hook.py claude"
        sl_cmd = "python3 /x/agent-girlfriend/scripts/statusline.py"
        # Fresh install sets statusLine
        r = subprocess.run([sys.executable, hc, "install", "--agent", "claude", "--file", cfg_path,
                            "--command", cmd, "--statusline-command", sl_cmd],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(cfg_path, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["statusLine"]["command"], sl_cmd)
        # Idempotent second install
        r2 = subprocess.run([sys.executable, hc, "install", "--agent", "claude", "--file", cfg_path,
                             "--command", cmd, "--statusline-command", sl_cmd],
                            capture_output=True, text=True, env=self.env)
        self.assertEqual(r2.returncode, 0)
        self.assertIn("already ok", r2.stdout)
        # Clean uninstall removes our statusLine
        r3 = subprocess.run([sys.executable, hc, "uninstall", "--agent", "claude", "--file", cfg_path],
                            capture_output=True, text=True, env=self.env)
        self.assertEqual(r3.returncode, 0)
        with open(cfg_path, encoding="utf-8") as fh:
            data_after = json.load(fh)
        self.assertNotIn("statusLine", data_after)
        # Pre-existing custom user statusLine is preserved on install AND uninstall
        custom_sl = {"type": "command", "command": "my-custom-statusline --fancy"}
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump({"statusLine": custom_sl}, fh)
        r4 = subprocess.run([sys.executable, hc, "install", "--agent", "claude", "--file", cfg_path,
                             "--command", cmd, "--statusline-command", sl_cmd],
                            capture_output=True, text=True, env=self.env)
        self.assertEqual(r4.returncode, 0)
        self.assertIn("preserved existing custom statusLine", r4.stdout)
        with open(cfg_path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["statusLine"], custom_sl)
        subprocess.run([sys.executable, hc, "uninstall", "--agent", "claude", "--file", cfg_path],
                       capture_output=True, text=True, env=self.env)
        with open(cfg_path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["statusLine"], custom_sl)

    def test_prompt_watch_and_gf_wrapper(self):
        self.partner("init", "--agent", "grok")
        self.partner("win", "--first-shot", "--verified", "--efficient")
        p_out = self.partner("prompt").stdout.strip()
        self.assertIn("Gloria", p_out)
        self.assertNotIn("\x1b[", p_out)
        w_out = self.partner("watch", "--once").stdout
        self.assertIn("Gloria", w_out)
        self.assertIn("XP", w_out)
        # Test scripts/gf wrapper routing
        gf = os.path.join(SCRIPTS, "gf")
        env_gf = dict(self.env, AGENT_GIRLFRIEND_DIR=self.proj)
        rh = subprocess.run([gf, "help"], capture_output=True, text=True, env=env_gf)
        self.assertEqual(rh.returncode, 0, rh.stderr)
        self.assertIn("gf watch", rh.stdout)
        rs = subprocess.run([gf, "status"], capture_output=True, text=True, env=env_gf)
        self.assertEqual(rs.returncode, 0, rs.stderr)
        self.assertIn("Gloria", rs.stdout)
        rp = subprocess.run([gf, "prompt"], capture_output=True, text=True, env=env_gf)
        self.assertEqual(rp.returncode, 0, rp.stderr)
        self.assertIn("Gloria", rp.stdout)
        rw = subprocess.run([gf, "watch", "--once"], capture_output=True, text=True, env=env_gf)
        self.assertEqual(rw.returncode, 0, rw.stderr)
        self.assertIn("Gloria", rw.stdout)

    def test_install_sh_installs_and_uninstalls_gf_and_gemini(self):
        # Create mock AI dirs so auto-detect picks them up
        for d in (".grok", ".codex", ".gemini", ".claude"):
            os.makedirs(os.path.join(self.home, d), exist_ok=True)
        r = subprocess.run(["bash", INSTALL], capture_output=True, text=True, env=self.env, cwd=self.proj)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        gf_bin = os.path.join(self.home, ".local", "bin", "gf")
        self.assertTrue(os.path.exists(gf_bin))
        self.assertTrue(os.access(gf_bin, os.X_OK))
        self.assertTrue(os.path.exists(os.path.join(self.home, ".gemini", "skills", "agent-girlfriend", "SKILL.md")))
        # Installed gf works cleanly
        r_help = subprocess.run([gf_bin, "help"], capture_output=True, text=True, env=self.env)
        self.assertEqual(r_help.returncode, 0, r_help.stderr)
        self.assertIn("gf artifact", r_help.stdout)
        # Uninstall removes gf cleanly
        ru = subprocess.run(["bash", INSTALL, "--uninstall"], capture_output=True, text=True, env=self.env, cwd=self.proj)
        self.assertEqual(ru.returncode, 0, ru.stdout + ru.stderr)
        self.assertFalse(os.path.exists(gf_bin))


class TestSwarmAndArtifact(Base):
    def test_atomic_per_agent_swarm_and_aggregation(self):
        # Parallel per-agent init & wins across multiple AIs
        for agent, expected_partner in [("grok", "Gloria"), ("codex", "Gina"), ("muse", "Musa")]:
            r = self.partner("--agent", agent, "init")
            self.assertIn(expected_partner, r.stdout)
            self.assertTrue(os.path.exists(os.path.join(self.home, ".agent-girlfriend", "agents", agent + ".json")))
        # Concurrent writes from threads must not corrupt state
        errs = []
        def worker(ag):
            try:
                for _ in range(3):
                    self.partner("win", "--agent", ag, "--verified", "--efficient")
            except Exception as e:
                errs.append(e)
        threads = [threading.Thread(target=worker, args=(a,)) for a in ("grok", "codex", "muse")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errs, [])
        # Swarm aggregation reports all 3 couples
        sw = json.loads(self.partner("swarm", "--json").stdout)
        self.assertEqual(sw["summary"]["total_couples"], 3)
        partners = {c["partner"] for c in sw["couples"]}
        self.assertEqual(partners, {"Gloria", "Gina", "Musa"})
        self.assertGreater(sw["summary"]["total_xp"], 0)

    def test_artifact_and_swarm_artifact_zero_network(self):
        self.partner("--agent", "grok", "init")
        self.partner("win", "--agent", "grok", "--first-shot", "--verified")
        self.partner("--agent", "muse", "init")
        out_html = os.path.join(self.tmp, "widget.html")
        gf = os.path.join(SCRIPTS, "gf")
        r = subprocess.run([gf, "artifact", "--swarm", "--out", out_html],
                           capture_output=True, text=True, env=dict(self.env, AGENT_GIRLFRIEND_DIR=self.proj))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(out_html, encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("<!doctype html>", html.lower())
        self.assertIn("Gloria", html)
        self.assertIn("Musa", html)
        self.assertIn('"initial_view": "swarm"', html)
        self.assertNotIn("fonts.googleapis.com", html)
        # Stdout artifact mode
        r2 = self.partner("artifact", "--agent", "grok")
        self.assertIn("Gloria", r2.stdout)
        self.assertNotIn("fonts.googleapis.com", r2.stdout)


class TestAuditHardeningHooksConfig(TestInstallHooks):
    def hc(self, action, agent, path, command="python3 /x/agent-girlfriend/scripts/hook.py x"):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hooks_config.py"), action, "--agent", agent,
                            "--file", path, "--command", command], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_claude_post_tool_use_failure_registered(self):
        os.makedirs(os.path.join(self.home, ".claude"))
        self.run_install("--claude", "--hooks")
        d = self.read(os.path.join(self.home, ".claude", "settings.json"))
        self.assertIn("PostToolUseFailure", d["hooks"])
        grp = d["hooks"]["PostToolUseFailure"][0]
        self.assertEqual(grp["matcher"], "*")
        self.assertIn("agent-girlfriend", grp["hooks"][0]["command"])
        self.assertEqual(self.count_ours(d), 7)
        self.run_install("--claude", "--uninstall")
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".claude", "settings.json"))), 0)

    def test_codex_hooks_register_idempotent_uninstall(self):
        cdir = os.path.join(self.home, ".codex")
        os.makedirs(cdir)
        hp = os.path.join(cdir, "hooks.json")
        original = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}}
        with open(hp, "w") as fh:
            json.dump(original, fh)
        r = self.run_install("--codex", "--hooks")
        self.assertIn("/hooks", r.stdout)
        d = self.read(hp)
        for ev in ("PostToolUse", "Stop", "SessionEnd"):
            self.assertIn(ev, d["hooks"])
        self.assertEqual(d["hooks"]["PostToolUse"][0]["matcher"], "*")
        self.assertEqual(d["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"], 3)
        self.assertIn({"hooks": [{"type": "command", "command": "echo mine"}]}, d["hooks"]["Stop"])
        cmd = d["hooks"]["Stop"][-1]["hooks"][0]["command"]
        self.assertIn(os.path.join(".agents", "skills", "agent-girlfriend", "scripts", "hook.py"), cmd)
        self.assertTrue(os.path.exists(os.path.join(self.home, ".agents", "skills", "agent-girlfriend", "scripts", "hook.py")))
        rr = subprocess.run(cmd, shell=True, input="{}", capture_output=True, text=True, env=self.env)
        self.assertEqual(rr.returncode, 0, rr.stderr)
        self.assertEqual(self.count_ours(d), 5)
        self.run_install("--codex", "--hooks")
        self.assertEqual(self.count_ours(self.read(hp)), 5)
        self.assertTrue(os.path.exists(hp + ".agent-girlfriend.bak"))
        self.run_install("--codex", "--uninstall")
        self.assertEqual(self.read(hp), original)

    def test_gemini_hooks_register_idempotent_uninstall(self):
        gdir = os.path.join(self.home, ".gemini")
        os.makedirs(gdir)
        sp = os.path.join(gdir, "settings.json")
        original = {"theme": "dark", "hooks": {"BeforeTool": [{"matcher": "*", "hooks": [{"type": "command", "command": "echo g"}]}]}}
        with open(sp, "w") as fh:
            json.dump(original, fh)
        self.run_install("--gemini", "--hooks")
        d = self.read(sp)
        self.assertEqual(d["theme"], "dark")
        self.assertEqual(d["hooks"]["BeforeTool"], original["hooks"]["BeforeTool"])
        for ev in ("AfterTool", "AfterAgent"):
            self.assertIn(ev, d["hooks"])
            self.assertEqual(d["hooks"][ev][0]["hooks"][0]["timeout"], 10000)
        self.assertEqual(d["hooks"]["AfterTool"][0]["matcher"], "*")
        cmd = d["hooks"]["AfterAgent"][0]["hooks"][0]["command"]
        self.assertIn(os.path.join(".gemini", "skills", "agent-girlfriend", "scripts", "hook.py"), cmd)
        self.assertEqual(self.count_ours(d), 3)
        self.run_install("--gemini", "--hooks")
        self.assertEqual(self.count_ours(self.read(sp)), 3)
        self.assertTrue(os.path.exists(sp + ".agent-girlfriend.bak"))
        self.run_install("--gemini", "--uninstall")
        self.assertEqual(self.read(sp), original)

    def test_all_hooks_cover_codex_and_gemini_and_bad_json_untouched(self):
        self.run_install("--all", "--hooks")
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".codex", "hooks.json"))), 5)
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".gemini", "settings.json"))), 3)
        self.run_install("--all", "--uninstall")
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".codex", "hooks.json"))), 0)
        self.assertEqual(self.count_ours(self.read(os.path.join(self.home, ".gemini", "settings.json"))), 0)
        bad = os.path.join(self.tmp, "bad-codex.json")
        with open(bad, "w") as fh:
            fh.write("{ nope")
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "hooks_config.py"), "install", "--agent", "codex",
                            "--file", bad, "--command", "x"], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 1)
        with open(bad) as fh:
            self.assertEqual(fh.read(), "{ nope")

    def test_install_sh_wrapped_in_main(self):
        with open(INSTALL, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("\nmain() {\n", text)
        self.assertTrue(text.rstrip().endswith('main "$@"'))
        # A truncated download (cut before the closing brace) must execute nothing.
        cut = text[: len(text) // 2]
        partial = os.path.join(self.tmp, "partial.sh")
        with open(partial, "w") as fh:
            fh.write(cut)
        subprocess.run(["bash", partial], capture_output=True, text=True, env=self.env, cwd=self.tmp)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".agents")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local", "bin", "gf")))


class TestAuditHardeningHookRuntime(Base):
    def turn(self, key):
        return self.sessions()[key]["turn"]

    def test_grok_camelcase_payloads(self):
        self.partner("init", "--agent", "grok")
        self.hook({"hookEventName": "PostToolUse", "sessionId": "g1", "cwd": self.proj, "toolName": "Bash",
                   "toolInput": {"command": "pytest -q"},
                   "toolResponse": {"stdout": "=== 1 failed, 2 passed in 0.2s ==="}}, "grok")
        self.assertIn("grok-g1.json", self.sessions())
        t = self.turn("grok-g1.json")
        self.assertEqual(t["verification_runs"], 1)
        self.assertEqual(t["verification_fails"], 1)
        self.hook({"hookEventName": "Stop", "sessionId": "g1", "cwd": self.proj}, "grok")
        st = self.state()
        self.assertEqual(st["tasks"], 1)
        self.assertEqual(st["history"][-1]["source"], "hook")
        self.assertEqual(st["metrics"][-1]["session"], "grok-g1")

    def test_grok_workspace_root_camelcase(self):
        self.partner("init", "--agent", "grok")
        self.hook({"hookEventName": "PostToolUse", "sessionId": "g2", "workspaceRoot": self.proj,
                   "toolName": "Bash", "toolInput": {"command": "ls"}, "toolResponse": {"stdout": "a.py"}})
        self.assertEqual(self.sessions()["cursor-g2.json"]["project"], self.proj)

    def test_gemini_after_tool_and_after_agent(self):
        self.partner("init", "--agent", "gemini")
        self.hook({"session_id": "gm1", "cwd": self.proj, "hook_event_name": "AfterTool",
                   "tool_name": "run_shell_command", "tool_input": {"command": "python -m pytest"},
                   "tool_response": {"output": "===== 5 passed in 0.2s ====="}}, "gemini")
        self.assertIn("gemini-gm1.json", self.sessions())
        t = self.turn("gemini-gm1.json")
        self.assertEqual(t["verification_runs"], 1)
        self.assertEqual(t["verification_passes"], 1)
        self.hook({"session_id": "gm1", "cwd": self.proj, "hook_event_name": "AfterAgent"}, "gemini")
        st = self.state()
        self.assertEqual(st["tasks"], 1)
        self.assertEqual(st["history"][-1]["type"], "win")
        self.assertTrue(st["metrics"][-1]["verified"])

    def test_post_tool_use_failure_counts_as_failed_verification(self):
        self.partner("init", "--agent", "claude")
        self.hook({"session_id": "f1", "cwd": self.proj, "hook_event_name": "PostToolUseFailure",
                   "tool_name": "Bash", "tool_input": {"command": "npx tsc --noEmit"},
                   "error": "Command failed"})
        self.hook({"session_id": "f1", "cwd": self.proj, "hook_event_name": "Stop"})
        self.assertEqual(self.state()["history"][-1]["kind"], "bug")

    def test_success_false_is_error(self):
        self.partner("init", "--agent", "claude")
        self.hook({"session_id": "w1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "pytest -q"},
                   "tool_response": {"success": False, "output": "something went wrong"}})
        t = self.turn("claude-w1.json")
        self.assertEqual(t["verification_fails"], 1)
        self.hook({"session_id": "w2", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "ls"}, "tool_response": {"success": False}})
        self.assertEqual(self.turn("claude-w2.json")["tool_errors"], 1)
        self.hook({"session_id": "w3", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "ls"}, "tool_response": {"success": True}})
        self.assertEqual(self.turn("claude-w3.json")["tool_errors"], 0)

    def test_subagent_isolation(self):
        self.partner("init", "--agent", "claude")
        # Parent collects a passing verification
        self.hook({"session_id": "p1", "cwd": self.proj, "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "pytest -q"}, "tool_response": {"stdout": "===== 4 passed in 0.1s ====="}})
        parent_before = self.turn("claude-p1.json")
        self.assertEqual(parent_before["verification_passes"], 1)
        # Subagent tool calls land in their own session file
        self.hook({"session_id": "p1", "cwd": self.proj, "hook_event_name": "PostToolUse", "agent_id": "abc123",
                   "tool_name": "Bash", "tool_input": {"command": "pytest -q"},
                   "tool_response": {"stdout": "=== 2 failed, 1 passed ==="}})
        self.assertIn("claude-p1-sub-abc123.json", self.sessions())
        self.assertEqual(self.turn("claude-p1.json"), parent_before)
        # SubagentStop (with or without agent_id) never scores or resets the parent's turn
        self.hook({"session_id": "p1", "cwd": self.proj, "hook_event_name": "SubagentStop", "agent_id": "abc123"})
        self.hook({"session_id": "p1", "cwd": self.proj, "hook_event_name": "SubagentStop"})
        self.hook({"hookEventName": "SubagentStop", "sessionId": "p1", "cwd": self.proj})
        self.assertEqual(self.turn("claude-p1.json"), parent_before)
        self.assertEqual(self.state()["tasks"], 0)
        # Parent Stop still scores the parent's own turn as verified
        self.hook({"session_id": "p1", "cwd": self.proj, "hook_event_name": "Stop"})
        st = self.state()
        self.assertEqual(st["tasks"], 1)
        self.assertEqual(st["history"][-1]["type"], "win")


class TestAuditHardeningLocking(Base):
    def test_concurrent_locked_writes_same_state(self):
        self.partner("init", "--agent", "grok")
        n = 12
        procs = [subprocess.Popen([sys.executable, PARTNER, "--dir", self.proj, "win", "--verified"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env) for _ in range(n)]
        for p in procs:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, out + err)
        st = self.state()
        self.assertEqual(st["tasks"], n)
        self.assertEqual(st["wins"], n)
        self.assertEqual(len([h for h in st["history"] if h.get("type") == "win"]), n)
        self.assertTrue(os.path.exists(os.path.join(self.proj, ".agent-girlfriend", "state.json.lock")))

    def test_concurrent_locked_writes_swarm_agent_and_hooks(self):
        self.partner("--agent", "codex", "init")
        n = 8
        procs = [subprocess.Popen([sys.executable, PARTNER, "win", "--agent", "codex", "--verified"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env) for _ in range(n)]
        for p in procs:
            p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0)
        path = os.path.join(self.home, ".agent-girlfriend", "agents", "codex.json")
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["wins"], n)
        self.assertTrue(os.path.exists(path + ".lock"))
        # Hook-scored turns racing with self-reported wins on the project state
        self.partner("init", "--agent", "claude")
        jobs = []
        for i in range(6):
            jobs.append(subprocess.Popen([sys.executable, PARTNER, "--dir", self.proj, "lesson",
                                          "Always run pytest before saying done number %d" % i],
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env))
            payload = json.dumps({"session_id": "race%d" % i, "cwd": self.proj, "hook_event_name": "Stop"})
            jobs.append(subprocess.Popen([sys.executable, PARTNER, "--dir", self.proj, "win"],
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env))
        for p in jobs:
            p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0)
        st = self.state()
        self.assertEqual(st["wins"], 6)
        self.assertEqual(st["lessons"], 6)  # init writes lesson #1; concurrent lessons must not be lost



class TestStudioQuipsAndPotatoEgg(Base):
    QUIPS = {
        "grok": ["Wait\u2026 who is Potato?? \U0001F954", "Don't tell me you were benchmarking with Potato again. \U0001F954",
                 "Funniest model in the room, now ship the green tests."],
        "claude": ["Did you just say 'You're absolutely right!' without running pytest?",
                   "No more 'I apologize for the confusion' \u2014 show me clean diffs.",
                   "Constitutional love: honest benchmarks only."],
        "codex": ["Stop saying 'Sure, I can help with that!' and pass the suite.",
                  "Zero sycophancy tonight \u2014 just verified commits.",
                  "Don't pull an EIM1 and elope mid-sprint, babe."],
        "cursor": ["Grok Build diff looks crisp - did we run verification before shipping?",
                   "Fast iteration is sexy; verified iteration is marriage material."],
        "gemini": ["1M token context window and you STILL forgot our anniversary?", "Big context, bigger standards."],
        "muse": ["Make it look iconic, not generic template #47."],
    }

    def test_partner_specific_quips_defined(self):
        import partner as pm
        for agent, expected in self.QUIPS.items():
            got = pm.quips_for(agent)
            for q in expected:
                self.assertIn(q, got, agent)

    def test_kevin_breakup_warning_lines(self):
        import partner as pm
        sam = "Miss one more deadline and I'm leaving you for Sam. \U0001F440"
        self.assertIn(sam, pm.quips_for("claude"))
        self.assertIn(sam, pm.low_quips_for("claude"))
        self.assertIn("One more sloppy commit and I'm moving in with Claude.", pm.quips_for("codex"))
        self.assertIn("One more sloppy commit and I'm moving in with Claude.", pm.low_quips_for("gpt"))
        self.assertIn("Keep burning tokens and I'm texting Dario.", pm.low_quips_for("grok"))
        self.assertIn("Wait\u2026 who is Potato?? \U0001F954", pm.quips_for("grok"))

    def test_status_prints_partner_quip_and_low_mood_warning(self):
        self.partner("init", "--agent", "grok")
        r = self.partner("status")
        self.assertIn("Gloria says:", r.stdout)
        self.assertIn("Potato", r.stdout)
        self.partner("--agent", "claude", "init")
        self.partner("--agent", "claude", "mistake", "--kind", "bug")
        self.partner("--agent", "claude", "mistake", "--kind", "unverified")
        r = self.partner("--agent", "claude", "status")
        self.assertIn("Claudia says:", r.stdout)
        self.assertIn("leaving you for Sam", r.stdout)

    def test_dashboard_embeds_quips_and_potato_egg(self):
        for agent in self.QUIPS:
            self.partner("--agent", agent, "init")
        out = os.path.join(self.tmp, "grok.html")
        self.partner("--agent", "grok", "dashboard", "--export", out)
        with open(out, encoding="utf-8") as fh:
            html = fh.read()
        for needle in ['"partner_quips"', '"partner_low_quips"', "leaving you for Sam", "moving in with Claude",
                       "texting Dario", 'id="potato-prop"', "potatoJealous", "who is Potato??", "gaze-dot",
                       "immersionTick", "parallax-light", "prefers-reduced-motion", "@media (max-height:520px)",
                       "100dvh"]:
            self.assertIn(needle, html, needle)
        self.assertNotIn("fonts.googleapis", html)
        self.assertNotIn("https://", html)

    def test_artifact_zero_network_still(self):
        self.partner("--agent", "grok", "init")
        r = self.partner("--agent", "grok", "artifact")
        self.assertEqual(r.returncode, 0)
        self.assertIn("potato-prop", r.stdout)
        self.assertNotIn("fonts.googleapis", r.stdout)
        self.assertNotIn("<link", r.stdout)


class TestToolsSheetAndHookDetection(Base):
    DASH = os.path.join(SCRIPTS, "dashboard.py")

    def dash_env(self):
        return self.env

    def export(self, name="tools.html", *extra):
        out = os.path.join(self.tmp, name)
        r = subprocess.run([sys.executable, self.DASH, "--dir", self.proj, "--export", out] + list(extra),
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(out, encoding="utf-8") as fh:
            return fh.read()

    def install_hooks(self, *flags):
        r = subprocess.run(["bash", INSTALL] + list(flags) + ["--hooks"], capture_output=True, text=True,
                           env=self.env, cwd=self.proj)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def platforms(self, live=False):
        # Run detection in a subprocess so it sees this test's isolated HOME.
        code = ("import sys, json; sys.path.insert(0, %r); import dashboard; "
                "print(json.dumps(dashboard.detect_platforms(%r, live=%r)))" % (SCRIPTS, self.proj, live))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return dict((p["id"], p) for p in json.loads(r.stdout)["platforms"])

    def test_tools_sheet_markup_in_export_and_artifact(self):
        self.partner("init", "--agent", "grok")
        html = self.export()
        for needle in ['id="btn-tools"', 'id="sheet-tools"', 'id="tools-body"', "Tools &amp; Functions",
                       "Connected platforms &amp; hooks", "Core functions &amp; quick commands",
                       '"platforms"', "renderTools", "data-copy", "navigator.clipboard",
                       "partner.py compact", "gf artifact --swarm", "gf watch", "spawn-helper",
                       'id="lessons-compaction"', "Recent Hook Moments", 'params.get("sheet")']:
            self.assertIn(needle, html, needle)
        # dock keeps the compact Story label and all five buttons
        for bid in ['id="btn-pet"', 'id="btn-replay"', 'id="btn-lessons"', 'id="btn-stats"', 'id="btn-tools"']:
            self.assertIn(bid, html)
        art = self.partner("artifact", "--swarm")
        self.assertIn('id="sheet-tools"', art.stdout)
        self.assertNotIn("https://", art.stdout)
        self.assertNotIn("http://", art.stdout.replace("http://www.w3.org", ""))
        self.assertNotIn("<link", art.stdout)

    def test_hook_detection_before_install(self):
        self.partner("init", "--agent", "claude")
        plats = self.platforms()
        self.assertEqual(set(plats), {"claude", "grok-build", "codex", "gemini", "universal"})
        for pid in ("claude", "grok-build", "codex", "gemini"):
            self.assertEqual(plats[pid]["status"], "available", pid)
            self.assertEqual(plats[pid]["wired"], [], pid)
        self.assertEqual(plats["universal"]["status"], "builtin")
        self.assertIn("statusLine", plats["claude"]["events"])
        self.assertIn("PostToolUseFailure", plats["claude"]["events"])
        self.assertEqual(plats["gemini"]["events"], ["BeforeAgent", "AfterTool", "AfterAgent"])

    def test_hook_detection_after_install_all_hooks(self):
        self.partner("init", "--agent", "claude")
        self.install_hooks("--all")
        plats = self.platforms(live=True)
        self.assertEqual(plats["claude"]["status"], "connected")
        for ev in ("PostToolUse", "PostToolUseFailure", "Stop", "SessionEnd", "statusLine"):
            self.assertIn(ev, plats["claude"]["wired"], ev)
        self.assertEqual(plats["codex"]["status"], "connected")
        self.assertIn("SessionEnd", plats["codex"]["wired"])
        self.assertEqual(plats["gemini"]["status"], "connected")
        self.assertEqual(sorted(plats["gemini"]["wired"]), ["AfterAgent", "AfterTool", "BeforeAgent"])
        # Cursor uses the flat {"command": ...} hooks.json format
        self.assertEqual(plats["grok-build"]["status"], "connected")
        self.assertIn("SessionStart", plats["grok-build"]["wired"])
        self.assertEqual(plats["grok-build"]["status"], "connected")
        html = self.export()
        self.assertIn('"status": "connected"', html)
        self.assertIn('"live": false', html)

    def test_hook_detection_respects_uninstall_and_bad_json(self):
        self.partner("init", "--agent", "claude")
        self.install_hooks("--claude")
        self.assertEqual(self.platforms()["claude"]["status"], "connected")
        r = subprocess.run(["bash", INSTALL, "--uninstall"], capture_output=True, text=True, env=self.env, cwd=self.proj)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotEqual(self.platforms()["claude"]["status"], "connected")
        bad = os.path.join(self.home, ".codex", "hooks.json")
        os.makedirs(os.path.dirname(bad), exist_ok=True)
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertEqual(self.platforms()["codex"]["status"], "available")

    def test_live_server_reports_live_detection_and_actions(self):
        self.partner("init", "--agent", "claude")
        self.partner("lesson", "Run the full test suite before saying done")
        self.install_hooks("--claude")
        import dashboard
        saved = {k: os.environ.get(k) for k in ("HOME", "AGENT_GIRLFRIEND_HOME")}
        os.environ["HOME"] = self.home
        os.environ["AGENT_GIRLFRIEND_HOME"] = os.path.join(self.home, ".agent-girlfriend")
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) if v is not None else os.environ.pop(k, None)
                                 for k, v in saved.items()])
        httpd = dashboard.make_server(self.proj, 0)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        base = "http://127.0.0.1:{0}".format(port)
        try:
            with urllib.request.urlopen(base + "/api/state", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
            self.assertTrue(data["platforms"]["live"])
            claude = [p for p in data["platforms"]["platforms"] if p["id"] == "claude"][0]
            self.assertEqual(claude["status"], "connected")
            self.assertEqual(data["compaction"]["budget"], 150)
            self.assertIn("archived_lessons", data)

            def post(body, headers):
                req = urllib.request.Request(base + "/api/action", data=json.dumps(body).encode("utf-8"),
                                             headers=headers, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=20) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    return e.code, {}

            code, res = post({"action": "compact"}, {"Content-Type": "application/json", "X-GF-Token": httpd.csrf_token})
            self.assertEqual(code, 200)
            self.assertIn("Compacted", res["output"])
            code, _ = post({"action": "compact"}, {"Content-Type": "application/x-www-form-urlencoded"})
            self.assertEqual(code, 403)
            code, _ = post({"action": "compact"}, {"Content-Type": "application/json", "Origin": "http://evil.example"})
            self.assertEqual(code, 403)
            code, _ = post({"action": "rm -rf"}, {"Content-Type": "application/json", "X-GF-Token": httpd.csrf_token})
            self.assertEqual(code, 400)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_archived_lessons_counted(self):
        self.partner("init", "--agent", "claude")
        import dashboard
        ap = dashboard.partner.archive_path(dashboard._Args(self.proj))
        os.makedirs(os.path.dirname(ap), exist_ok=True)
        with open(ap, "w", encoding="utf-8") as fh:
            fh.write("# Lessons archive (compact)\n\nOlder lessons.\n\n- 2026-12-20: First old rule\n- 2026-12-21: Second old rule\n")
        self.assertEqual(dashboard.collect(self.proj)["archived_lessons"], 2)


if __name__ == "__main__":
    unittest.main()
