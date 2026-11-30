"""Decrypt a backup, restore it into a throwaway database on THIS machine, and check it.

Called by restore_drill.sh. Never touches a remote server: the restore target must be local. Writes
sizes, times, verdicts and how many users and bounties there are (no row data) to docs/report/data/ops/restore_drill.json.

RESTORE_SERVER_URL (default postgres://localhost/postgres) is the local server; PG_BIN, if set, is the
directory of a pg_restore at least as new as the pg_dump that made the file.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg  # noqa: E402

from scripts.harness import common  # noqa: E402

OUT = common.ROOT / "docs" / "report" / "data" / "ops" / "restore_drill.json"
LOCAL_HOSTS = (None, "localhost", "127.0.0.1", "::1")


def require_local(url):
    parts = urlsplit(url)
    # libpq also takes the host from the query string, which would override the one before the path.
    if parts.scheme not in ("postgres", "postgresql") or parts.hostname not in LOCAL_HOSTS or {"host", "hostaddr", "service"} & set(parse_qs(parts.query)):
        sys.exit("The restore target must be a PostgreSQL server on this machine.")


def restore(file, identity, target, pg_restore):
    """Stream age's output into pg_restore. Returns the size of the plain dump."""
    age = subprocess.Popen(["age", "--decrypt", "--identity", str(identity), str(file)], stdout=subprocess.PIPE)
    load = subprocess.Popen(
        [pg_restore, "--exit-on-error", "--clean", "--if-exists", "--no-owner", "--no-privileges", f"--dbname={target}"],
        stdin=subprocess.PIPE,
    )
    size = 0
    try:
        while chunk := age.stdout.read(1 << 16):
            size += len(chunk)
            load.stdin.write(chunk)
        load.stdin.close()
    except BrokenPipeError:
        pass  # pg_restore stopped; its exit code says so
    age.stdout.close()  # so age cannot block on a pipe nobody reads
    load.wait()
    age.wait()
    if age.returncode or load.returncode:
        raise RuntimeError(f"restore failed (age exit {age.returncode}, pg_restore exit {load.returncode})")
    return size


def check(target, *command):
    env = {**os.environ, "DATABASE_URL": target, "DJANGO_SETTINGS_MODULE": "config.settings.dev"}
    return subprocess.run([sys.executable, "manage.py", *command], cwd=common.ROOT, env=env).returncode == 0


def counts(target):
    """How many users and bounties the restored copy holds: counts only, never rows. A copy without
    those tables (an old or damaged backup) gets no counts and still gets a verdict."""
    try:
        with psycopg.connect(target) as copy:
            return {
                "users": copy.execute("SELECT count(*) FROM accounts_user").fetchone()[0],
                "bounties": copy.execute("SELECT count(*) FROM bounties_bounty").fetchone()[0],
            }
    except psycopg.errors.UndefinedTable:
        return {}


def verdict(restored, migrations, invariants):
    if not restored:
        return "restore failed"
    if not migrations:
        return "unapplied migrations"
    return "ok" if invariants else "invariant violations"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path, help="the encrypted dump")
    parser.add_argument("identity", type=Path, help="the age private key file")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    server = os.environ.get("RESTORE_SERVER_URL", "postgres://localhost/postgres")
    require_local(server)
    pg_restore = str(Path(os.environ["PG_BIN"]) / "pg_restore") if os.environ.get("PG_BIN") else "pg_restore"
    name = f"restore_drill_{os.getpid()}"
    target = urlunsplit(urlsplit(server)._replace(path=f"/{name}"))

    report = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **common.git_state(),
              "encrypted_bytes": args.file.stat().st_size}
    with psycopg.connect(server, autocommit=True) as admin:
        report["restore_server_version"] = admin.execute("SHOW server_version").fetchone()[0]
        admin.execute(f'CREATE DATABASE "{name}"')
        try:
            restored = migrations = invariants = False
            started = time.monotonic()
            try:
                report["dump_bytes"] = restore(args.file, args.identity, target, pg_restore)
                restored = True
            except RuntimeError as exc:
                print(exc, file=sys.stderr)
            report["restore_seconds"] = round(time.monotonic() - started, 1)
            if restored:
                migrations = check(target, "migrate", "--check")
                invariants = check(target, "check_invariants")
                report.update(counts(target))
            report.update(restored=restored, migrations_applied=migrations, invariants_hold=invariants,
                          result=verdict(restored, migrations, invariants))
        finally:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(f"restore drill: {report['result']}. Wrote {args.out}")
    sys.exit(0 if report["result"] == "ok" else 1)


if __name__ == "__main__":
    main()
