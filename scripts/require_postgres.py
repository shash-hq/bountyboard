"""Refuse to go on unless DATABASE_URL names a PostgreSQL server.

SQLite serialises writers and ignores select_for_update, so the race tests skip and the suite goes
green without having checked any of them. The make targets call this first. ALLOW_SQLITE=1 overrides,
for quick local runs.
"""
import os
import sys


def check(environ):
    """(exit code, message) for this environment."""
    if environ.get("DATABASE_URL", "").lower().startswith(("postgres://", "postgresql://")):
        return 0, ""
    if environ.get("ALLOW_SQLITE") == "1":
        return 0, "WARNING: ALLOW_SQLITE=1 and DATABASE_URL is not PostgreSQL: the race tests will not run."
    return 1, (
        "DATABASE_URL must be a PostgreSQL URL, e.g. export DATABASE_URL=postgres://localhost/bountyboard\n"
        "(or use: docker compose run --rm app make test). SQLite ignores row locks, so the race tests\n"
        "would skip and the run would prove nothing about them. ALLOW_SQLITE=1 overrides. A DATABASE_URL\n"
        "that is only in .env does not count: export it."
    )


if __name__ == "__main__":
    code, message = check(os.environ)
    if message:
        print(message, file=sys.stderr)
    sys.exit(code)
