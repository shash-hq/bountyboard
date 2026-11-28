"""Shared by the experiment harnesses: the four configurations, the patched copy of the tree they run,
whole-transaction retry, and the description of the machine that goes into every result file.

Nothing here imports Django at module level: the parent processes only prepare trees and collect output.
"""
import os
import platform
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

# name: (isolation level, remove the invariant-protecting row locks, retry serialization failures)
CONFIGS = {
    "rc_locks": ("READ_COMMITTED", False, False),
    "rc_nolocks": ("READ_COMMITTED", True, False),
    "rr_nolocks": ("REPEATABLE_READ", True, True),
    "ser_nolocks": ("SERIALIZABLE", True, True),
}

RETRY_SQLSTATES = {"40001", "40P01"}  # serialization failure, deadlock detected
MAX_ATTEMPTS = 10
BACKOFF_BASE_SECONDS = 0.005
BACKOFF_CAP_SECONDS = 0.2

# A select_for_update call, with one level of nested parentheses in its arguments.
SELECT_FOR_UPDATE = re.compile(r"\.select_for_update\((?P<args>(?:[^()]|\([^()]*\))*)\)")


def strip_locks(tree):
    """Remove every select_for_update in the application code of ``tree``, except the SKIP LOCKED
    ones, which share out queue work and protect no invariant. Constraints, triggers and advisory
    locks stay. Returns {file: calls removed}. ``tree`` must be a copy: never the working tree."""
    tree = Path(tree)
    if tree.resolve() == ROOT:
        raise ValueError("refusing to strip locks from the working tree")
    removed = {}
    for path in sorted((tree / "apps").rglob("*.py")):
        if path.name.startswith("test") or "migrations" in path.parts:
            continue
        count = 0

        def replace(match):
            nonlocal count
            if "skip_locked" in match["args"]:
                return match[0]
            count += 1
            return ""

        source = SELECT_FOR_UPDATE.sub(replace, path.read_text())
        if count:
            path.write_text(source)
            removed[str(path.relative_to(tree))] = count
    # The harness is meaningless if the locks it claims to remove are still there or have moved.
    for required in ("apps/bounties/services.py", "apps/accounts/moderation.py"):
        if not removed.get(required):
            raise RuntimeError(f"no row locks found to remove in {required}")
    return removed


def copy_tree(destination, config):
    """A copy of the working tree set up for ``config``. Returns the lock removals."""
    shutil.copytree(
        ROOT, destination,
        ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "*.sqlite3", ".env", ".claude", "docs"),
    )
    return strip_locks(destination) if CONFIGS[config][1] else {}


def child_env(config):
    isolation = CONFIGS[config][0]
    return {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.settings.harness",
        "HARNESS_ISOLATION": isolation,
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def require_postgres():
    if not os.environ.get("DATABASE_URL", "").lower().startswith(("postgres://", "postgresql://")):
        sys.exit("DATABASE_URL must point at PostgreSQL: the harness is about PostgreSQL's behaviour.")


def sqlstate(exc):
    """The PostgreSQL error code behind a Django database exception, or ''."""
    while exc is not None:
        code = getattr(exc, "sqlstate", None)
        if code:
            return code
        exc = exc.__cause__
    return ""


def constraint_name(exc):
    while exc is not None:
        diag = getattr(exc, "diag", None)
        if diag is not None and diag.constraint_name:
            return diag.constraint_name
        exc = exc.__cause__
    return ""


def with_retry(call, retry, on_failure=None):
    """Run ``call`` (a whole service call, so a whole transaction). With ``retry``, run it again after
    a serialization failure or deadlock, with capped exponential backoff and full jitter, at most
    MAX_ATTEMPTS times. Returns (value, attempts); the last exception carries ``.attempts``."""
    attempt = 1
    while True:
        try:
            return call(), attempt
        except Exception as exc:
            code = sqlstate(exc)
            if on_failure and code in RETRY_SQLSTATES:
                on_failure(code)
            if not (retry and code in RETRY_SQLSTATES and attempt < MAX_ATTEMPTS):
                exc.attempts = attempt
                raise
            time.sleep(random.uniform(0, min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2**attempt)))
            attempt += 1


def _run(*command):
    try:
        return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def git_state():
    """SHA and dirty flag of the code that ran. Result files themselves do not count as dirt."""
    changed = _run("git", "status", "--porcelain", "--", ".", ":(exclude)docs/report/data")
    return {"git_sha": _run("git", "rev-parse", "HEAD") or "unknown", "git_dirty": bool(changed)}


def machine():
    if sys.platform == "darwin":
        cpu = _run("sysctl", "-n", "machdep.cpu.brand_string")
        ram = int(_run("sysctl", "-n", "hw.memsize") or 0)
    else:
        info = Path("/proc/cpuinfo")
        match = re.search(r"model name\s*:\s*(.+)", info.read_text()) if info.exists() else None
        cpu = match[1] if match else platform.processor()
        ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    return {
        "cpu": cpu,
        "cores": os.cpu_count(),
        "ram_gib": round(ram / 2**30, 1),
        "os": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python": platform.python_version(),
    }
