"""helpers.py - Real, runnable Family Helper micro-skills with auto-install symlinks and auto-spawn.

- Generated helper.py supports '--check' (NO required arg!) running real repo/diff/command checks
- Auto-increments prevented_count atomically under FileLock on violations
- Auto-symlinks into ALL agent skill dirs (~/.agents/skills, ~/.claude/skills, ~/.grok/skills, ~/.codex/skills, ~/.gemini/skills)
- Repairs symlinks on re-run even if helper already exists
- Ensures ~/.agent-girlfriend/helpers/ is mode 0700
100% Python 3 stdlib (3.8+).
"""
import hashlib
import json
import os
import re

from .security import atomic_write_text, ensure_dir, redact_secrets


def helpers_root():
    return os.environ.get("AGENT_GIRLFRIEND_HOME") or os.path.join(os.path.expanduser("~"), ".agent-girlfriend")


def slugify(name):
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower()).strip("-")
    return slug[:48] or "helper"


def _skill_roots():
    home = os.path.expanduser("~")
    roots = [os.path.join(home, ".agents", "skills")]
    for base_dot in (".claude", ".grok", ".codex", ".gemini"):
        parent = os.path.join(home, base_dot)
        sdir = os.path.join(parent, "skills")
        if os.path.isdir(sdir) or os.path.isdir(parent):
            roots.append(sdir)
    return roots


def _link_helper_to_skills(hdir, slug):
    linked = []
    for sroot in _skill_roots():
        try:
            os.makedirs(sroot, exist_ok=True)
            dst = os.path.join(sroot, "gf-helper-" + slug)
            if os.path.islink(dst):
                if os.path.realpath(dst) != os.path.realpath(hdir):
                    os.unlink(dst)
                    os.symlink(hdir, dst)
                linked.append(dst)
            elif not os.path.exists(dst):
                os.symlink(hdir, dst)
                linked.append(dst)
        except OSError:
            pass
    return linked


HELPER_VERSION = "3.1"
HELPER_VERSION_MARKER = "# gf-helper-version: 3.1"


def _build_helper_script(title, slug, clean_lesson, check_cmd="", forbidden_pattern=""):
    return (
        "#!/usr/bin/env python3\n"
        + HELPER_VERSION_MARKER + "\n"
        "import argparse, datetime, json, os, re, signal, subprocess, sys, uuid\n"
        "try:\n    import fcntl\nexcept ImportError:\n    fcntl = None\n\n"
        "TITLE = " + json.dumps(title, ensure_ascii=False) + "\n"
        "SLUG = " + json.dumps(slug, ensure_ascii=False) + "\n"
        "RULE = " + json.dumps(clean_lesson, ensure_ascii=False) + "\n"
        "DEFAULT_CMD = " + json.dumps(check_cmd or "", ensure_ascii=False) + "\n"
        "FORBIDDEN_PATTERN = " + json.dumps(forbidden_pattern or "", ensure_ascii=False) + "\n"
        "TIMEOUT_S = 30\n\n"
        "def _stats_path():\n"
        "    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stats.json')\n\n"
        "def _atomic_json(path, data):\n"
        "    tmp = '{0}.{1}.{2}.tmp'.format(path, os.getpid(), uuid.uuid4().hex[:8])\n"
        "    with open(tmp, 'w', encoding='utf-8') as fh:\n"
        "        json.dump(data, fh, indent=2)\n"
        "        fh.flush()\n"
        "    os.replace(tmp, path)\n"
        "    if os.name == 'posix':\n"
        "        try: os.chmod(path, 0o600)\n"
        "        except OSError: pass\n\n"
        "def _bump(prevented=False):\n"
        "    p = _stats_path()\n"
        "    lp = p + '.lock'\n"
        "    lf = None\n"
        "    try:\n"
        "        lf = open(lp, 'a+')\n"
        "        if fcntl is not None:\n            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)\n"
        "        st = {'uses': 0, 'prevented_count': 0}\n"
        "        if os.path.exists(p):\n"
        "            try:\n                st.update(json.load(open(p, 'r', encoding='utf-8')))\n"
        "            except Exception:\n                pass\n"
        "        st['uses'] = int(st.get('uses', 0)) + 1\n"
        "        if prevented:\n"
        "            st['prevented_count'] = int(st.get('prevented_count', 0)) + 1\n"
        "        st['last_used'] = datetime.datetime.now().isoformat(timespec='seconds')\n"
        "        _atomic_json(p, st)\n"
        "        return st\n"
        "    finally:\n"
        "        if lf is not None:\n"
        "            try:\n"
        "                if fcntl is not None:\n                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)\n"
        "                lf.close()\n"
        "            except OSError:\n                pass\n\n"
        "def _kill_tree(proc):\n"
        "    try:\n"
        "        if os.name == 'posix':\n"
        "            os.killpg(proc.pid, signal.SIGKILL)\n"
        "        else:\n"
        "            subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True, timeout=5)\n"
        "    except Exception:\n"
        "        try:\n            proc.kill()\n"
        "        except Exception:\n            pass\n"
        "    try:\n        proc.communicate(timeout=5)\n"
        "    except Exception:\n        pass\n\n"
        "def _run_guarded(cmd, cwd, capture):\n"
        "    kw = {'shell': True, 'cwd': cwd}\n"
        "    if os.name == 'posix':\n        kw['start_new_session'] = True\n"
        "    else:\n        kw['creationflags'] = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)\n"
        "    if capture:\n        kw.update({'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE})\n"
        "    proc = subprocess.Popen(cmd, **kw)\n"
        "    try:\n"
        "        out, err = proc.communicate(timeout=TIMEOUT_S)\n"
        "    except subprocess.TimeoutExpired:\n"
        "        _kill_tree(proc)\n"
        "        return 124, '', 'timeout after {0}s'.format(TIMEOUT_S)\n"
        "    dec = lambda b: b.decode('utf-8', 'replace') if isinstance(b, bytes) else (b or '')\n"
        "    return proc.returncode, dec(out), dec(err)\n\n"
        "def _run_repo_check(cwd):\n"
        "    if DEFAULT_CMD:\n"
        "        rc, out, err = _run_guarded(DEFAULT_CMD, cwd, True)\n"
        "        if rc == 124:\n"
        "            return False, 'check command timed out after {0}s'.format(TIMEOUT_S)\n"
        "        if rc != 0:\n"
        "            return False, (err or out or 'check command failed').strip()[:200]\n"
        "    if FORBIDDEN_PATTERN:\n"
        "        rx = re.compile(FORBIDDEN_PATTERN, re.I)\n"
        "        files = []\n"
        "        try:\n"
        "            gr = subprocess.run(['git', '-C', cwd, 'status', '--porcelain'], capture_output=True, text=True, timeout=2.0)\n"
        "            if gr.returncode == 0:\n"
        "                for ln in gr.stdout.splitlines():\n"
        "                    if len(ln) > 3:\n"
        "                        files.append(os.path.join(cwd, ln[3:].strip()))\n"
        "        except Exception:\n"
        "            pass\n"
        "        for fp in files[:50]:\n"
        "            if os.path.isfile(fp) and os.path.getsize(fp) <= 262144:\n"
        "                try:\n"
        "                    txt = open(fp, 'r', encoding='utf-8', errors='replace').read()\n"
        "                    if rx.search(txt):\n"
        "                        return False, 'Rule violation in ' + os.path.basename(fp)\n"
        "                except OSError:\n"
        "                    pass\n"
        "    return True, 'clean'\n\n"
        "def main():\n"
        "    ap = argparse.ArgumentParser()\n"
        "    ap.add_argument('--check', action='store_true', help='run automated repo/diff rule check')\n"
        "    ap.add_argument('--cmd', default='', help='optional explicit verification shell command')\n"
        "    ap.add_argument('--dir', default='.', help='target project directory')\n"
        "    ap.add_argument('--prevented', action='store_true', help='record a prevented regression')\n"
        "    a = ap.parse_args()\n"
        "    here = os.path.dirname(os.path.abspath(__file__))\n"
        "    try:\n"
        "        with open(os.path.join(here, 'usage.log'), 'a', encoding='utf-8') as fh:\n"
        "            fh.write(datetime.datetime.now().isoformat(timespec='seconds') + ' used\\n')\n"
        "    except OSError:\n"
        "        pass\n"
        "    if a.cmd:\n"
        "        rc, _o, _e = _run_guarded(a.cmd, a.dir, False)\n"
        "        if rc == 124:\n"
        "            print('[' + SLUG + '] TIMEOUT after 30s running --cmd (process group killed)', file=sys.stderr)\n"
        "        st = _bump(prevented=(rc != 0 or a.prevented))\n"
        "        print('[' + SLUG + '] ' + RULE + ' (uses: ' + str(st['uses']) + ', prevented: ' + str(st['prevented_count']) + ')')\n"
        "        return rc\n"
        "    if a.check:\n"
        "        ok, detail = _run_repo_check(os.path.abspath(a.dir))\n"
        "        st = _bump(prevented=(not ok or a.prevented))\n"
        "        print('[' + SLUG + '] ' + ('PASS: ' if ok else 'VIOLATION: ') + detail + ' (uses: ' + str(st['uses']) + ', prevented: ' + str(st['prevented_count']) + ')')\n"
        "        return 0 if ok else 1\n"
        "    st = _bump(prevented=a.prevented)\n"
        "    print('[' + SLUG + '] ' + RULE + ' (uses: ' + str(st['uses']) + ', prevented: ' + str(st['prevented_count']) + ')')\n"
        "    return 0\n\n"
        "if __name__ == '__main__':\n"
        "    sys.exit(main())\n"
    )


def ensure_helper_files(name, lesson, check_cmd="", forbidden_pattern=""):
    """Create helper files if needed, enforce 0700 perms, and ALWAYS ensure skill symlinks exist."""
    slug = slugify(name)
    helpers_base = os.path.join(helpers_root(), "helpers")
    ensure_dir(helpers_base, 0o700)
    hdir = os.path.join(helpers_base, slug)
    ensure_dir(hdir, 0o700)
    created = not os.path.exists(os.path.join(hdir, "SKILL.md"))
    title = redact_secrets(str(name).strip())
    clean_lesson = redact_secrets(str(lesson).replace("\n", " ").strip())
    if created:
        yaml_desc = json.dumps(
            "Reusable micro-skill raised by agent-girlfriend from a lesson. Use when a task involves: " + clean_lesson,
            ensure_ascii=False,
        )
        yaml_name = json.dumps(slug, ensure_ascii=False)
        skill = (
            "---\nname: {yname}\ndescription: {ydesc}\n---\n\n"
            "# {title}\n\n"
            "## Rule this helper enforces\n\n{lesson}\n\n"
            "## Steps\n\n"
            "1. Before starting, check whether this rule applies to the task.\n"
            "2. Run python3 helper.py --check to enforce this rule.\n"
            "3. Verify the result against the rule before saying done.\n\n"
            "## Checklist\n\n- [ ] Rule applied\n- [ ] Result verified\n"
        ).format(yname=yaml_name, ydesc=yaml_desc, lesson=clean_lesson, title=title)
        atomic_write_text(os.path.join(hdir, "SKILL.md"), skill, mode=0o600)
        script = _build_helper_script(title, slug, clean_lesson, check_cmd=check_cmd, forbidden_pattern=forbidden_pattern)
        atomic_write_text(os.path.join(hdir, "helper.py"), script, mode=0o755)
    hp = os.path.join(hdir, "helper.py")
    if not created and os.path.exists(hp):
        _upgrade_helper_file(
            hp, slug,
            default_title=title,
            default_lesson=clean_lesson,
            default_cmd=check_cmd,
            default_forbidden=forbidden_pattern,
            force_recognize=True,
        )
    linked = _link_helper_to_skills(hdir, slug)
    return {"slug": slug, "hdir": hdir, "created": created, "title": title, "clean_lesson": clean_lesson, "linked": linked}


def _norm_src(text):
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").strip().splitlines())


def _build_v2_template(title, slug, rule, use_json=False):
    rule_lit = json.dumps(rule, ensure_ascii=False) if use_json else repr(rule)
    return (
        "#!/usr/bin/env python3\n"
        '"""{title}: reminder helper generated by agent-girlfriend.\n\n'
        "Prints the rule and records each use in usage.log next to this file.\n"
        '"""\n'
        "import datetime\nimport os\n\n"
        "RULE = {rule}\n\n"
        'if __name__ == "__main__":\n'
        "    here = os.path.dirname(os.path.abspath(__file__))\n"
        '    with open(os.path.join(here, "usage.log"), "a", encoding="utf-8") as fh:\n'
        '        fh.write(datetime.datetime.now().isoformat(timespec="seconds") + " used\\n")\n'
        '    print("[{slug}] " + RULE)\n'
    ).format(title=title.replace('"', "'"), rule=rule_lit, slug=slug)


def _is_standard_unmodified_helper(old_src, title, slug, rule, default_cmd="", forbidden_pattern=""):
    """True only when old_src matches a known unmodified agent-girlfriend helper template."""
    norm = _norm_src(old_src)
    # Minimal placeholder with no code statements (e.g. "#!/usr/bin/env python3\n# old helper")
    code_lines = [l for l in norm.splitlines() if l.strip() and not l.strip().startswith("#")]
    if not code_lines:
        return True
    # Known unmodified templates:
    candidates = [
        _build_v2_template(title, slug, rule, use_json=False),
        _build_v2_template(title, slug, rule, use_json=True),
        (
            "#!/usr/bin/env python3\n"
            "TITLE = " + json.dumps(title, ensure_ascii=False) + "\n"
            "RULE = " + json.dumps(rule, ensure_ascii=False) + "\n"
            "DEFAULT_CMD = " + json.dumps(default_cmd or "", ensure_ascii=False) + "\n"
            "FORBIDDEN_PATTERN = " + json.dumps(forbidden_pattern or "", ensure_ascii=False) + "\n\n"
            "def main():\n    return 0\n"
        ),
        _build_helper_script(title, slug, rule, check_cmd=default_cmd, forbidden_pattern=forbidden_pattern).replace(HELPER_VERSION_MARKER + "\n", ""),
    ]
    for cand in candidates:
        if norm == _norm_src(cand):
            return True
    return False


def _upgrade_helper_file(hp, slug, default_title=None, default_lesson="", default_cmd="", default_forbidden="", force_recognize=False):
    """Unified backup-and-upgrade helper for BOTH upgrade_all_helpers() and ensure_helper_files().

    Recognizes real v2 templates, v3.0 templates, and synthetic legacy templates.
    If customized (including edits inside main()), saves a byte-exact binary helper.py.bak first.
    Returns True if upgraded.
    """
    try:
        if os.path.islink(hp) or not os.path.isfile(hp):
            return False
        with open(hp, "rb") as fh:
            raw_bytes = fh.read()
        old_src = raw_bytes.decode("utf-8", errors="replace")
    except OSError:
        return False
    if HELPER_VERSION_MARKER in old_src or ("agent-girlfriend" in old_src and "gf-helper-version" in old_src):
        return False
    is_v2 = "reminder helper generated by agent-girlfriend" in old_src or bool(re.search(r"^RULE\s*=", old_src, re.M))
    is_legacy_v3 = "def main" in old_src or bool(re.search(r"^TITLE\s*=", old_src, re.M))
    if not (force_recognize or is_v2 or is_legacy_v3):
        return False

    def _const(name, default):
        m = re.search(r"^" + name + r"\s*=\s*(.*)$", old_src, re.M)
        if not m:
            return default
        raw_val = m.group(1).strip()
        try:
            val = json.loads(raw_val)
            return val if isinstance(val, str) else default
        except Exception:
            try:
                import ast
                val = ast.literal_eval(raw_val)
                return val if isinstance(val, str) else default
            except Exception:
                return default

    v2_title = None
    m_v2 = re.search(r'"""([^"\n]+?): reminder helper generated by agent-girlfriend\.', old_src)
    if m_v2:
        v2_title = m_v2.group(1).strip()
    title = _const("TITLE", v2_title or default_title or slug)
    rule = _const("RULE", default_lesson or "")
    cmd = _const("DEFAULT_CMD", default_cmd or "")
    forb = _const("FORBIDDEN_PATTERN", default_forbidden or "")

    new_script = _build_helper_script(title, slug, rule, check_cmd=cmd, forbidden_pattern=forb)
    if not _is_standard_unmodified_helper(old_src, title, slug, rule, default_cmd=cmd, forbidden_pattern=forb):
        # Never silently lose user customizations: preserve original bytes (including CRLF) verbatim.
        try:
            bak = hp + ".bak"
            if not os.path.exists(bak):
                with open(bak, "wb") as fh:
                    fh.write(raw_bytes)
                try:
                    os.chmod(bak, 0o600)
                except OSError:
                    pass
        except OSError:
            pass
    atomic_write_text(hp, new_script, mode=0o755)
    try:
        os.chmod(hp, 0o755)
    except OSError:
        pass
    return True


def upgrade_all_helpers(root=None):
    """Scan existing helper scripts (home helpers dir and skill roots) and upgrade outdated helper.py files.

    Lightweight and best-effort: never raises. Returns the list of upgraded paths.
    """
    upgraded = []
    try:
        base_root = root or helpers_root()
        candidates = []
        hbase = os.path.join(base_root, "helpers")
        if os.path.isdir(hbase):
            for name in sorted(os.listdir(hbase)):
                candidates.append((os.path.join(hbase, name, "helper.py"), name))
        try:
            roots = _skill_roots()
        except Exception:
            roots = []
        for sroot in roots:
            if not os.path.isdir(sroot):
                continue
            for name in sorted(os.listdir(sroot)):
                if name == "agent-girlfriend":
                    continue
                hp = os.path.join(sroot, name, "helper.py")
                if os.path.isfile(hp) and not os.path.islink(hp):
                    candidates.append((hp, name))
        seen = set()
        for hp, slug in candidates:
            real = os.path.realpath(hp)
            if real in seen:
                continue
            seen.add(real)
            try:
                if _upgrade_helper_file(hp, slug):
                    upgraded.append(hp)
            except Exception:
                continue
    except Exception:
        pass
    return upgraded


def auto_spawn_helper_for_error(error_sig):
    """Automatically spawn a real Family Helper micro-skill once when an error repeats across 2+ turns."""
    sig = redact_secrets(str(error_sig or "").strip())
    if not sig:
        return None
    h = hashlib.sha256(sig.lower().encode("utf-8")).hexdigest()[:8]
    name = "guard-" + h
    lesson = "Prevent repeated error: " + sig[:160]
    return ensure_helper_files(name=name, lesson=lesson)
