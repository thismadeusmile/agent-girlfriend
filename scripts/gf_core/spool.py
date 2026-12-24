"""spool.py - reader-side replay of hook events spooled under lock contention.

Importable from swarm/statusline/cli/dashboard without circular imports: hook.py is loaded
lazily by file path (it never imports this module at import time). 100% Python 3 stdlib.
"""
import importlib.util
import os
import sys

_HOOK_MOD = None


def _load_hook():
    global _HOOK_MOD
    if _HOOK_MOD is not None:
        return _HOOK_MOD
    mod = sys.modules.get("hook")
    if mod is not None and hasattr(mod, "drain_pending_spools"):
        _HOOK_MOD = mod
        return mod
    hook_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hook.py")
    spec = importlib.util.spec_from_file_location("_gf_hook_reader", hook_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _HOOK_MOD = mod
    return mod


def drain_pending_spools(sessions_dir=None):
    """Apply any spooled hook events left behind under lock contention. Never raises."""
    try:
        return _load_hook().drain_pending_spools(sessions_dir)
    except Exception:
        return 0
