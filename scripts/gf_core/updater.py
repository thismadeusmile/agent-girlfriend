"""updater.py - Non-blocking update check and in-place seamless upgrade for agent-girlfriend.

Supports:
  - Lightweight 24h-cached version check against GitHub (<= 1.5s timeout, offline-safe)
  - 'gf update' via git pull (if installed from a git clone) or safe tarball download
  - Automatic non-destructive migration of all existing user state files
  - Safe path-traversal protection on tarball extraction
"""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

from . import __version__ as CURRENT_VERSION
from .helpers import helpers_root
from .security import atomic_write_json, ensure_dir

REPO = "thismadeusmile/agent-girlfriend"
VERSION_CHECK_URL = "https://raw.githubusercontent.com/{0}/main/scripts/gf_core/__init__.py".format(REPO)
UPDATE_CACHE_TTL_S = 24 * 3600
_VER_RE = re.compile(r'__version__\s*=\s*["\']([0-9]+\.[0-9]+\.[0-9]+)["\']')


def parse_version(v):
    """Parse semver string 'X.Y.Z' (optional leading 'v') into a comparable int tuple."""
    raw = str(v or "0.0.0").strip().lstrip("vV")
    parts = []
    for seg in raw.split(".")[:3]:
        m = re.match(r"(\d+)", seg)
        parts.append(int(m.group(1)) if m else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(remote_v, local_v=CURRENT_VERSION):
    return parse_version(remote_v) > parse_version(local_v)


def update_cache_path():
    return os.path.join(helpers_root(), "update_check.json")


def _read_cache():
    path = update_cache_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _write_cache(payload):
    path = update_cache_path()
    try:
        ensure_dir(os.path.dirname(path), 0o700)
        atomic_write_json(path, payload, mode=0o600)
    except Exception:
        pass


def fetch_remote_version(timeout=1.5, url=VERSION_CHECK_URL):
    """Fetch remote __version__ from GitHub raw file. Returns version string or None."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "agent-girlfriend/{0}".format(CURRENT_VERSION)},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read(4096).decode("utf-8", errors="replace")
        m = _VER_RE.search(text)
        return m.group(1) if m else None
    except Exception:
        return None


def check_update(force=False, timeout=1.5, url=VERSION_CHECK_URL):
    """Check whether a newer version is available, using a 24h local cache."""
    now_ts = int(time.time())
    if not force:
        cached = _read_cache()
        if isinstance(cached, dict) and (now_ts - int(cached.get("checked_at", 0))) < UPDATE_CACHE_TTL_S:
            latest = cached.get("latest_version")
            return {
                "current_version": CURRENT_VERSION,
                "latest_version": latest,
                "update_available": bool(latest and is_newer(latest, CURRENT_VERSION)),
                "cached": True,
                "checked_at": cached.get("checked_at"),
                "offline": bool(cached.get("offline")),
            }

    latest = fetch_remote_version(timeout=timeout, url=url)
    payload = {
        "checked_at": now_ts,
        "current_version": CURRENT_VERSION,
        "latest_version": latest,
        "offline": latest is None,
    }
    _write_cache(payload)
    return {
        "current_version": CURRENT_VERSION,
        "latest_version": latest,
        "update_available": bool(latest and is_newer(latest, CURRENT_VERSION)),
        "cached": False,
        "checked_at": now_ts,
        "offline": latest is None,
    }


def maybe_notify_update():
    """Print a concise one-line stderr hint if a newer version is available (cached 24h)."""
    if os.environ.get("AGENT_GIRLFRIEND_NO_UPDATE_CHECK") == "1":
        return
    try:
        info = check_update(force=False, timeout=1.2)
        if info.get("update_available") and info.get("latest_version"):
            sys.stderr.write(
                "Notice: agent-girlfriend v{0} is available (current v{1}). Run: gf update\n".format(
                    info["latest_version"], info["current_version"]
                )
            )
    except Exception:
        pass


def skill_root_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(here))


def discover_installed_targets():
    """Find all installed agent-girlfriend skill directories on this machine."""
    home = os.path.expanduser("~")
    muse_home = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "muse")
    candidates = [
        skill_root_dir(),
        os.path.join(home, ".agents", "skills", "agent-girlfriend"),
        os.path.join(home, ".claude", "skills", "agent-girlfriend"),
        os.path.join(home, ".grok", "skills", "agent-girlfriend"),
        os.path.join(muse_home, "skills", "agent-girlfriend"),
        os.path.join(home, ".gemini", "skills", "agent-girlfriend"),
        os.path.join(home, ".cursor", "skills", "agent-girlfriend"),
    ]
    found = []
    seen = set()
    for c in candidates:
        ab = os.path.abspath(c)
        if ab not in seen and os.path.isfile(os.path.join(ab, "SKILL.md")):
            seen.add(ab)
            found.append(ab)
    return found


def migrate_all_states(partner_mod, project_dir=None):
    """Migrate all user and project state.json files in place without losing any progress."""
    paths = []
    hroot = helpers_root()
    home_state = os.path.join(hroot, "state.json")
    if os.path.isfile(home_state):
        paths.append(home_state)
    adir = os.path.join(hroot, "agents")
    if os.path.isdir(adir):
        for fn in sorted(os.listdir(adir)):
            if fn.endswith(".json"):
                paths.append(os.path.join(adir, fn))
    if project_dir:
        pstate = os.path.join(os.path.abspath(project_dir), ".agent-girlfriend", "state.json")
        if os.path.isfile(pstate) and os.path.abspath(pstate) not in {os.path.abspath(p) for p in paths}:
            paths.append(pstate)

    migrated = []
    for sp in paths:
        try:
            with open(sp, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            before = json.dumps(raw, sort_keys=True)
            updated = partner_mod.migrate(dict(raw))
            updated["stage"] = partner_mod.stage_for(int(updated.get("xp", 0) or 0))
            after = json.dumps(updated, sort_keys=True)
            if after != before:
                atomic_write_json(sp, updated, mode=0o600)
                migrated.append(sp)
        except Exception:
            continue
    return migrated


def _safe_extract_tarball(tar_bytes, dest_dir):
    """Safely extract a gzipped tarball, rejecting path traversal or symlinks."""
    dest_abs = os.path.abspath(dest_dir)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf.getmembers():
            if member.issym() or member.islnk():
                continue
            target = os.path.abspath(os.path.join(dest_abs, member.name))
            if not (target == dest_abs or target.startswith(dest_abs + os.sep)):
                raise RuntimeError("Unsafe tarball path: " + member.name)
            tf.extract(member, dest_abs)
    entries = [os.path.join(dest_abs, d) for d in os.listdir(dest_abs) if os.path.isdir(os.path.join(dest_abs, d))]
    for d in entries:
        if os.path.isfile(os.path.join(d, "SKILL.md")):
            return d
    raise RuntimeError("Downloaded archive did not contain SKILL.md")


def _copy_skill_tree(src_dir, dst_dir):
    """Copy updated skill files cleanly into dst_dir without touching user state."""
    os.makedirs(dst_dir, exist_ok=True)
    for sub in ("references", "scripts"):
        s_sub = os.path.join(src_dir, sub)
        d_sub = os.path.join(dst_dir, sub)
        if os.path.isdir(s_sub):
            if os.path.isdir(d_sub):
                shutil.rmtree(d_sub)
            shutil.copytree(s_sub, d_sub, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    s_avatars = os.path.join(src_dir, "assets", "avatars")
    if os.path.isdir(s_avatars):
        d_avatars = os.path.join(dst_dir, "assets", "avatars")
        os.makedirs(os.path.dirname(d_avatars), exist_ok=True)
        if os.path.isdir(d_avatars):
            shutil.rmtree(d_avatars)
        shutil.copytree(s_avatars, d_avatars)
    for fname in ("SKILL.md", "LICENSE"):
        sf = os.path.join(src_dir, fname)
        if os.path.isfile(sf):
            shutil.copy2(sf, os.path.join(dst_dir, fname))


def perform_update(partner_mod, args):
    """Execute 'gf update' (supports --dry-run, --check, --branch, --version, --migrate-only)."""
    dry_run = bool(getattr(args, "dry_run", False) or getattr(args, "check", False))
    migrate_only = bool(getattr(args, "migrate_only", False))
    branch = getattr(args, "branch", None) or "main"
    pin_version = getattr(args, "version", None)
    project_dir = getattr(args, "dir", None) or os.getcwd()

    root = skill_root_dir()
    is_git = os.path.isdir(os.path.join(root, ".git"))
    targets = discover_installed_targets()

    if migrate_only:
        migrated = migrate_all_states(partner_mod, project_dir=project_dir)
        return {
            "mode": "migrate-only",
            "current_version": CURRENT_VERSION,
            "migrated_states": migrated,
            "updated_targets": [],
            "dry_run": False,
        }

    check_info = check_update(force=True, timeout=3.0)
    result = {
        "mode": "git" if is_git else "tarball",
        "current_version": CURRENT_VERSION,
        "latest_version": check_info.get("latest_version"),
        "update_available": check_info.get("update_available"),
        "targets": targets,
        "dry_run": dry_run,
        "updated_targets": [],
        "migrated_states": [],
    }

    if dry_run:
        return result

    if is_git:
        proc = subprocess.run(
            ["git", "pull", "--ff-only", "origin", branch],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError("git pull failed: " + (proc.stderr or proc.stdout).strip())
        result["git_output"] = (proc.stdout or "").strip()
        result["updated_targets"].append(root)
        for t in targets:
            if os.path.abspath(t) != os.path.abspath(root):
                _copy_skill_tree(root, t)
                result["updated_targets"].append(t)
    else:
        if pin_version:
            url = "https://github.com/{0}/archive/refs/tags/{1}.tar.gz".format(REPO, pin_version)
        else:
            url = "https://github.com/{0}/archive/refs/heads/{1}.tar.gz".format(REPO, branch)
        req = urllib.request.Request(url, headers={"User-Agent": "agent-girlfriend/{0}".format(CURRENT_VERSION)})
        with urllib.request.urlopen(req, timeout=20) as resp:
            tar_bytes = resp.read()
        tmp = tempfile.mkdtemp(prefix="ag-update-")
        try:
            src = _safe_extract_tarball(tar_bytes, tmp)
            for t in targets:
                _copy_skill_tree(src, t)
                result["updated_targets"].append(t)
            bin_dir = os.environ.get("BIN_DIR") or os.path.join(os.path.expanduser("~"), ".local", "bin")
            gf_src = os.path.join(src, "scripts", "gf")
            if os.path.isfile(gf_src):
                for bname in ("gf", "agf"):
                    bpath = os.path.join(bin_dir, bname)
                    if os.path.isfile(bpath):
                        try:
                            with open(bpath, "r", encoding="utf-8", errors="ignore") as fh:
                                if "agent-girlfriend" in fh.read():
                                    shutil.copy2(gf_src, bpath)
                                    os.chmod(bpath, 0o755)
                        except OSError:
                            pass
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    result["migrated_states"] = migrate_all_states(partner_mod, project_dir=project_dir)
    return result
