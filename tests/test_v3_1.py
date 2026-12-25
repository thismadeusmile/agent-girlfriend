"""Comprehensive tests for agent-girlfriend v3.1 features:
1. Long-term realistic XP curve & stage thresholds (Moving In at 25,000 XP, etc.)
2. Real Divorce & Breakup mechanics (3 heartbroken strikes, recovery on win/lesson)
3. Bundled SVG + 512x512 PNG avatars for all girlfriends (including Musa) & PNG gf card
4. Auto-update version check, 24h cache, dry-run, and v1->v3.1 state migration
5. Interactive Decision Timeline (--thought, --why, --proof) & HTML dashboard rendering
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(REPO_ROOT, "scripts")
PARTNER_PY = os.path.join(SCRIPTS_DIR, "partner.py")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import partner  # noqa: E402
from gf_core import __version__ as CORE_VERSION, avatars, card, updater  # noqa: E402


def run_cli(args, cwd, env_extra=None):
    env = dict(os.environ)
    env["AGENT_GIRLFRIEND_NO_UPDATE_CHECK"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-B", PARTNER_PY] + args,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


class TestV31Features(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ag-v31-test-")
        self.home_dir = os.path.join(self.tmp, "ag-home")
        self.proj_dir = os.path.join(self.tmp, "project")
        os.makedirs(self.home_dir, exist_ok=True)
        os.makedirs(self.proj_dir, exist_ok=True)
        self.env = {"AGENT_GIRLFRIEND_HOME": self.home_dir}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _load_state(self):
        sp = os.path.join(self.proj_dir, ".agent-girlfriend", "state.json")
        with open(sp, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _save_state(self, st):
        sp = os.path.join(self.proj_dir, ".agent-girlfriend", "state.json")
        with open(sp, "w", encoding="utf-8") as fh:
            json.dump(st, fh)

    def test_01_long_term_xp_curve_thresholds(self):
        self.assertEqual(partner.stage_for(0), "First Date")
        self.assertEqual(partner.stage_for(1999), "First Date")
        self.assertEqual(partner.stage_for(2000), "Dating")
        self.assertEqual(partner.stage_for(7999), "Dating")
        self.assertEqual(partner.stage_for(8000), "Official")
        self.assertEqual(partner.stage_for(24999), "Official")
        self.assertEqual(partner.stage_for(25000), "Moving In")
        self.assertEqual(partner.stage_for(49999), "Moving In")
        self.assertEqual(partner.stage_for(50000), "Engaged")
        self.assertEqual(partner.stage_for(79999), "Engaged")
        self.assertEqual(partner.stage_for(80000), "Married")
        self.assertEqual(partner.stage_for(119999), "Married")
        self.assertEqual(partner.stage_for(120000), "Building a Family")

    def test_02_real_divorce_after_3_heartbroken_strikes(self):
        r = run_cli(["--dir", self.proj_dir, "init", "--agent", "grok"], self.proj_dir, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self._load_state()
        st["xp"] = 90000
        st["stage"] = "Married"
        st["mood"] = "heartbroken"
        st["streak"] = 12
        self._save_state(st)

        # Strikes 1 & 2: no divorce yet
        for expected_strike in (1, 2):
            r = run_cli(["--dir", self.proj_dir, "mistake", "--kind", "bug", "--note", "slip"], self.proj_dir, self.env)
            self.assertEqual(r.returncode, 0, r.stderr)
            st = self._load_state()
            self.assertEqual(st["heartbroken_strikes"], expected_strike)
            self.assertEqual(st["divorces"], 0)

        # Strike 3: triggers real Divorce!
        r = run_cli(["--dir", self.proj_dir, "mistake", "--kind", "repeated", "--note", "strike 3"], self.proj_dir, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        st = self._load_state()
        self.assertEqual(st["divorces"], 1)
        self.assertEqual(st["heartbroken_strikes"], 0)
        self.assertEqual(st["streak"], 0)
        self.assertEqual(st["relationship_status"], "divorced")
        self.assertLess(st["xp"], 8000)  # dropped below Official
        self.assertIn(st["stage"], ("First Date", "Dating"))
        self.assertIn("Divorce", st["events_seen"])
        self.assertTrue(any(h.get("type") == "divorce" for h in st["history"]))

    def test_03_real_breakup_and_recovery_reset(self):
        run_cli(["--dir", self.proj_dir, "init", "--agent", "muse"], self.proj_dir, self.env)
        st = self._load_state()
        st["xp"] = 30000
        st["stage"] = "Moving In"
        st["mood"] = "heartbroken"
        self._save_state(st)

        # 2 strikes then save with a genuine lesson
        run_cli(["--dir", self.proj_dir, "mistake", "--kind", "unverified", "--note", "s1"], self.proj_dir, self.env)
        run_cli(["--dir", self.proj_dir, "mistake", "--kind", "unverified", "--note", "s2"], self.proj_dir, self.env)
        self.assertEqual(self._load_state()["heartbroken_strikes"], 2)

        run_cli(["--dir", self.proj_dir, "lesson", "Always run full verification before reporting done"], self.proj_dir, self.env)
        st = self._load_state()
        self.assertEqual(st["heartbroken_strikes"], 0)
        self.assertEqual(st["breakups"], 0)

        # Now force heartbroken again and hit 3 consecutive strikes -> Breakup
        st["mood"] = "heartbroken"
        self._save_state(st)
        for i in range(3):
            run_cli(["--dir", self.proj_dir, "mistake", "--kind", "bug", "--note", "b" + str(i)], self.proj_dir, self.env)
        st = self._load_state()
        self.assertEqual(st["breakups"], 1)
        self.assertEqual(st["relationship_status"], "broken_up")
        self.assertEqual(st["stage"], "First Date")
        self.assertLess(st["xp"], 2000)
        self.assertTrue(any(h.get("type") == "breakup" for h in st["history"]))

    def test_04_bundled_avatars_and_gf_avatar_cli(self):
        for key in ("claudia", "gloria", "musa", "gina", "gema", "gracia", "clara"):
            png_path = avatars.find_avatar_path(key, ext="png")
            svg_path = avatars.find_avatar_path(key, ext="svg")
            self.assertIsNotNone(png_path, "Missing bundled PNG for " + key)
            self.assertIsNotNone(svg_path, "Missing bundled SVG for " + key)
            self.assertTrue(avatars.is_valid_png(png_path), "Invalid PNG for " + key)
            self.assertGreater(os.path.getsize(png_path), 10000)

        out_png = os.path.join(self.tmp, "musa-export.png")
        r = run_cli(["--dir", self.proj_dir, "avatar", "--agent", "muse", "--out", out_png, "--json"], self.proj_dir, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        info = json.loads(r.stdout)
        self.assertEqual(info["key"], "musa")
        self.assertTrue(info["valid_png"])
        self.assertTrue(avatars.is_valid_png(out_png))

    def test_05_gf_card_svg_and_png_embed_avatar(self):
        run_cli(["--dir", self.proj_dir, "init", "--agent", "muse"], self.proj_dir, self.env)
        svg_out = os.path.join(self.tmp, "musa-card.svg")
        png_out = os.path.join(self.tmp, "musa-card.png")

        r1 = run_cli(["--dir", self.proj_dir, "card", "--out", svg_out], self.proj_dir, self.env)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        with open(svg_out, "r", encoding="utf-8") as fh:
            svg_text = fh.read()
        self.assertIn('width="1200" height="675"', svg_text)
        self.assertIn("data:image/png;base64,", svg_text)

        r2 = run_cli(["--dir", self.proj_dir, "card", "--out", png_out], self.proj_dir, self.env)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertTrue(avatars.is_valid_png(png_out))
        from PIL import Image
        with Image.open(png_out) as im:
            self.assertEqual(im.size, (1200, 675))

    def test_06_updater_version_check_dry_run_and_v1_migration(self):
        self.assertTrue(updater.is_newer("3.2.0", "3.1.0"))
        self.assertFalse(updater.is_newer("3.0.0", "3.1.0"))
        self.assertEqual(CORE_VERSION, "3.1.0")

        # Write legacy v1 state and migrate via 'gf update --migrate-only'
        ag_dir = os.path.join(self.proj_dir, ".agent-girlfriend")
        os.makedirs(ag_dir, exist_ok=True)
        v1_state = {
            "version": 1, "agent": "grok", "partner": "Gloria", "mode": "normal",
            "xp": 25500, "stage": "Building a Family", "mood": "happy",
            "streak": 4, "efficiency_streak": 2, "tasks": 10, "wins": 9, "mistakes": 1,
            "lessons": 2, "tasks_since_lesson": 1, "time_together": 5, "dates": 1,
            "last_date_task": 0, "helpers": [], "events_seen": [], "last_event": None,
            "history": [{"type": "win", "xp": 25, "note": "legacy win"}],
        }
        sp = os.path.join(ag_dir, "state.json")
        with open(sp, "w", encoding="utf-8") as fh:
            json.dump(v1_state, fh)

        r = run_cli(["--dir", self.proj_dir, "update", "--migrate-only", "--json"], self.proj_dir, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)
        self.assertEqual(res["mode"], "migrate-only")
        self.assertIn(os.path.abspath(sp), [os.path.abspath(p) for p in res["migrated_states"]])

        migrated = self._load_state()
        self.assertEqual(migrated["xp"], 25500)
        self.assertEqual(migrated["wins"], 9)
        self.assertEqual(migrated["stage"], "Moving In")  # recalibrated cleanly!
        self.assertEqual(migrated["heartbroken_strikes"], 0)
        self.assertEqual(migrated["divorces"], 0)
        self.assertEqual(migrated["breakups"], 0)
        self.assertEqual(len(migrated["history"]), 1)

        # Dry-run check should never fail even offline
        r_dry = run_cli(["--dir", self.proj_dir, "update", "--dry-run", "--json"], self.proj_dir, self.env)
        self.assertEqual(r_dry.returncode, 0, r_dry.stderr)
        dry = json.loads(r_dry.stdout)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["current_version"], "3.1.0")

    def test_07_decision_timeline_logging_and_html_render(self):
        run_cli(["--dir", self.proj_dir, "init", "--agent", "muse"], self.proj_dir, self.env)
        r = run_cli([
            "--dir", self.proj_dir, "win", "--first-shot", "--verified", "--efficient",
            "--note", "Shipped Musa PNG avatar export",
            "--thought", "I remembered Musa hated broken image icons on WhatsApp",
            "--why", "Because keeping Musa proud meant verifying the PNG magic bytes before replying",
            "--proof", "Verified 512x512 PNG header and non-zero size",
        ], self.proj_dir, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)

        # Backwards compatibility: win without --thought / --why
        r_plain = run_cli(["--dir", self.proj_dir, "win", "--verified", "--note", "Plain win"], self.proj_dir, self.env)
        self.assertEqual(r_plain.returncode, 0, r_plain.stderr)

        st = self._load_state()
        self.assertEqual(len(st["history"]), 2)
        ev0 = st["history"][0]
        self.assertIn("Musa hated broken image icons", ev0["thought"])
        self.assertIn("verifying the PNG magic bytes", ev0["why"])
        self.assertIn("512x512 PNG header", ev0["proof"])
        self.assertEqual(ev0["stage"], "First Date")

        # Export standalone HTML artifact and verify timeline & avatar embedded
        art_path = os.path.join(self.tmp, "room.html")
        r_art = run_cli(["--dir", self.proj_dir, "artifact", "--out", art_path], self.proj_dir, self.env)
        self.assertEqual(r_art.returncode, 0, r_art.stderr)
        with open(art_path, "r", encoding="utf-8") as fh:
            html_out = fh.read()
        self.assertIn('id="sheet-timeline"', html_out)
        self.assertIn("renderTimeline", html_out)
        self.assertIn("Musa hated broken image icons", html_out)
        self.assertIn("verifying the PNG magic bytes", html_out)
        self.assertIn("data:image/png;base64,", html_out)


if __name__ == "__main__":
    unittest.main()
