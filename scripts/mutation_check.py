"""Remove each lock, constraint and rate limit in turn and require the tests to go red.

Works on a temporary copy of the tree, so the working copy is never modified. Needs PostgreSQL
(DATABASE_URL), like the race tests. Every pattern must match exactly once, so moving the code
fails this script loudly instead of silently skipping a check.

    DATABASE_URL=postgres://localhost/bountyboard python scripts/mutation_check.py
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.harness.common import git_state  # noqa: E402

SERVICES = "apps/bounties/services.py"
VIEWS = "apps/bounties/views.py"
CONSTRAINTS = "apps/bounties/migrations/0003_accepted_claim_constraints.py"
# I2's latest definition: mutating the superseded one in 0003 changes nothing.
I2_CONSTRAINT = "apps/bounties/migrations/0008_expired_in_accepted_claim_constraint.py"

RACES = ["apps.bounties.tests_race_anomalies", "apps.bounties.tests_races"]
LIMITS = ["apps.bounties.tests_ratelimits"]
DB = ["apps.bounties.tests_db_constraints"]
ADMIN = ["apps.bounties.tests_admin_readonly"]
POLICY = ["apps.bounties.tests_contact_policy"]
REPORTS = ["apps.bounties.tests_party_reports"]
MOVES = ["apps.bounties.tests_race_anomalies", "apps.bounties.tests", "apps.bounties.tests_expire_sweep",
         "apps.bounties.tests_outbox_transitions", "apps.bounties.tests_transition_guards"]
OUTBOX = ["apps.bounties.tests_outbox_transitions", "apps.bounties.tests_expire_sweep",
          "apps.bounties.tests_revocation_cancel"]


def source_check(condition, message):
    """The source-state ``condition`` of the transition that refuses with ``message``."""
    return rf'{condition}(?=\n            raise InvalidTransition\(f?"{message})'


def notification(key):
    """The inbox.notify call that writes the row with this idempotency key."""
    return rf'(?s)inbox\.notify(?=\((?:(?!inbox\.notify).)*?{re.escape(key)})'


SILENT = "(lambda *args, **kwargs: None)"
PENDING_CHECK = r"if claim\.status != ClaimStatus\.PENDING:"


def after(def_name):
    """A regex for the first rate-limit decorator above ``def_name``."""
    return rf"@ratelimit\([^\n]*\)\n(?=(?:@[^\n]*\n)*def {def_name}\()"


# (name, file, regex, replacement, tests that must fail)
MUTATIONS = [
    ("bounty row lock", SERVICES, r"Bounty\.objects\.select_for_update\(no_key=True\)\.get\(", "Bounty.objects.get(", RACES),
    ("poster lock in create_bounty", SERVICES, r"User\.objects\.select_for_update\(\)\.get\(pk=poster\.pk\)",
     "User.objects.get(pk=poster.pk)", RACES),
    ("verifier lock at the desk", "apps/accounts/desk.py",
     r"User\.objects\.select_for_update\(no_key=True\)(?=\.filter\(pk__in=\[verifier_id, subject_id\]\))",
     "User.objects", ["apps.accounts.tests_lock_gaps"]),
    ("user lock in confirm_email", "apps/accounts/services.py",
     r"User\.objects\.select_for_update\(\)(?=\.filter\(pk=uid, is_active=True\))", "User.objects",
     ["apps.accounts.tests_lock_gaps"]),
    ("holder lock in signup", "apps/accounts/services.py",
     r"User\.objects\.select_for_update\(\)(?=\.filter\(email__iexact=email\))", "User.objects",
     ["apps.accounts.tests_lock_gaps"]),
    ("user locks in accept_claim", SERVICES,
     r"User\.objects\.select_for_update\(no_key=True\)(?=\.filter\(pk__in=\{poster_id, claimant_id\})",
     "User.objects", ["apps.bounties.tests_accept_gating"]),
    ("user locks in cancel_after_counterparty_revocation", SERVICES,
     r"User\.objects\.select_for_update\(no_key=True\)(?=\.filter\(\s*pk__in=\{bounty\.poster_id, claim\.claimant_id\})",
     "User.objects", ["apps.bounties.tests_revocation_cancel"]),
    # Strengthening these back to FOR UPDATE reintroduces the revocation deadlocks.
    ("bounty lock strength", SERVICES, r"(?<=Bounty\.objects\.select_for_update\()no_key=True(?=\))", "",
     ["apps.bounties.tests_revocation_deadlocks"]),
    ("user lock strength in accept_claim", SERVICES,
     r"(?<=User\.objects\.select_for_update\()no_key=True(?=\)\.filter\(pk__in=\{poster_id)", "",
     ["apps.bounties.tests_revocation_deadlocks"]),
    ("user lock strength in revoke_verification", "apps/accounts/moderation.py",
     r"(?<=select_for_update\()no_key=True(?=\)\.filter\(pk__in=\{actor_id, subject_id\}\)\.order_by\(\"pk\"\)\}\n    actor, subject = rows\.get\(actor_id\), rows\.get\(subject_id\)\n    # Permission)",
     "", ["apps.bounties.tests_revocation_deadlocks"]),
    ("outbox SKIP LOCKED", "apps/bounties/outbox.py", r"skip_locked=True, ", "", ["apps.bounties.tests_outbox"]),
    # Without of=("self",), select_related also locks the claimants' user rows FOR UPDATE.
    ("claim-only lock in cancel", SERVICES, r'of=\("self",\)(?=\)\.select_related\("claimant"\))', "",
     ["apps.bounties.tests_revocation_deadlocks"]),
    ("purge SKIP LOCKED", "apps/accounts/services.py", r"skip_locked=True(?=\)\.filter\()", "",
     ["apps.accounts.tests_purge_tick"]),
    ("claim state check before emailing", "apps/bounties/emails.py", r"claim\.status != ClaimStatus\.ACCEPTED",
     "False", ["apps.bounties.tests_outbox_safety"]),
    ("daily cap lock", "apps/bounties/outbox.py", r"if not _take_budget_lock\(\):", "if False:",
     ["apps.bounties.tests_outbox_safety"]),
    ("reminder still true before emailing", "apps/bounties/emails.py",
     r"if not campus\.active_verifications\(\)\.filter\(pk=verification, user=user\)\.exists\(\):", "if False:",
     ["apps.accounts.tests_renewal_reminders_safety"]),
    ("block at campus-email verification", "apps/accounts/campus.py", r" or is_blocked\(user\):", ":",
     ["apps.accounts.tests_verification_block"]),
    ("block at the verification desk", "apps/accounts/desk.py", r"if campus\.is_blocked\(subject\):", "if False:",
     ["apps.accounts.tests_verification_block"]),
    ("block on renewal", "apps/accounts/renewal.py", r"if campus\.is_blocked\(user\):", "if False:",
     ["apps.accounts.tests_verification_block"]),
    ("revoking an expired verification", "apps/accounts/moderation.py",
     r"return latest if latest is not None and latest\.revoke_reason == RevokeReason\.EXPIRED else None",
     "return None", ["apps.accounts.tests_lapsed_revocation"]),
    ("block_cleared_at check constraint", "apps/accounts/migrations/0009_verification_block.py",
     r"(?s)        migrations\.AddConstraint\(.*?(?=        migrations\.AlterField\()", "",
     ["apps.accounts.tests_lapsed_revocation"]),
    ("reminder budget lock", "apps/accounts/expiry.py", r"cursor\.execute\(REMINDER_BUDGET_LOCK_SQL\)", "pass",
     ["apps.accounts.tests_renewal_reminders_safety"]),
    ("terms guard once claimed", SERVICES, r"if Claim\.objects\.filter\(bounty=bounty\)\.exists\(\):", "if False:",
     ["apps.bounties.tests_edit_terms"]),
    ("bounty row lock, as the terms guard relies on it", SERVICES,
     r"Bounty\.objects\.select_for_update\(no_key=True\)\.get\(", "Bounty.objects.get(",
     ["apps.bounties.tests_edit_terms"]),
    ("poster lock in update_bounty_details", SERVICES,
     r"User\.objects\.select_for_update\(no_key=True\)\.get\(pk=bounty\.poster_id\)", "pass",
     ["apps.bounties.tests_expiry"]),
    # I5: only the moves in the transition tables, on every path.
    ("bounty status read-only in admin", "apps/bounties/admin.py", r'(?<=service_fields = \()"status", (?="accepted_claim")',
     "", ADMIN),
    ("claim status read-only in admin", "apps/bounties/admin.py", r'(?<=service_fields = \()"status", (?="bounty", "claimant")',
     "", ADMIN),
    ("accept: bounty must be OPEN", SERVICES,
     source_check(r"if bounty\.status != BountyStatus\.OPEN:", "You can't accept pitches on a task"), "if False:", MOVES),
    ("accept: claim must be PENDING", SERVICES, source_check(PENDING_CHECK, "You can't accept a pitch that"), "if False:", MOVES),
    ("reject: claim must be PENDING", SERVICES, source_check(PENDING_CHECK, "You can't reject"), "if False:", MOVES),
    ("withdraw: claim must be PENDING", SERVICES, source_check(PENDING_CHECK, "You can't withdraw"), "if False:", MOVES),
    ("done: bounty must be CLAIMED", SERVICES,
     source_check(r"if bounty\.status != BountyStatus\.CLAIMED:", "Only a task with an accepted pitch can be marked done"), "if False:", MOVES),
    ("cancel: bounty must be OPEN", SERVICES,
     source_check(r"if bounty\.status != BountyStatus\.OPEN:", "Only open tasks can be cancelled"), "if False:", MOVES),
    ("expire: bounty must be OPEN", SERVICES, r"bounty\.status != BountyStatus\.OPEN or (?=bounty\.deadline > now)", "", MOVES),
    # I6: nothing before acceptance, and only between the two parties.
    ("no contact before acceptance", "apps/bounties/policies.py",
     r"(?<=accepted\.status != ClaimStatus\.ACCEPTED:\n        )return False", "return True", POLICY),
    ("contact only between the two parties", "apps/bounties/policies.py",
     r"return viewer\.id in parties and subject\.id in parties", "return True", POLICY),
    # I7: one row per move, committed or rolled back with it.
    ("outbox row refused outside a transaction", "apps/bounties/inbox.py",
     r'if not transaction\.get_connection\(\)\.in_atomic_block:(?=\n        raise RuntimeError\("notify\(\))',
     "if False:", ["apps.bounties.tests_inbox"]),
    ("batched outbox rows refused outside a transaction", "apps/bounties/inbox.py",
     r'if not transaction\.get_connection\(\)\.in_atomic_block:(?=\n        raise RuntimeError\("notify_all\(\))',
     "if False:", ["apps.bounties.tests_inbox"]),
    ("transition and its row in one transaction", SERVICES,
     r'(?<="""Poster explicitly rejects a pending claim."""\n    )with transaction\.atomic\(\):', "if True:", OUTBOX),
    *(
        (f"outbox row: {name}", SERVICES, notification(key), SILENT, OUTBOX)
        for name, key in (
            ("claim received", 'f"claim-received:'),
            ("claim accepted", 'f"claim-accepted:'),
            ("others rejected by an accept", 'f"claim-rejected:{other.pk}"'),
            ("claim rejected", 'f"claim-rejected:{claim.pk}"'),
            ("claim withdrawn", 'f"claim-withdrawn:'),
            ("bounty done", 'f"bounty-done:'),
            ("bounty cancelled", 'f"bounty-cancelled:'),
            ("cancel after revocation", 'f"cancel-after-revocation:'),
        )
    ),
    # Expiry writes its rows in one insert: drop one side of the list.
    ("outbox row: bounty expired, to the poster", SERVICES, r"(?<=inbox\.notify_all\(\[)to_poster, ", "", OUTBOX),
    ("outbox row: bounty expired, to claimants", SERVICES, r"(?<=inbox\.notify_all\(\[to_poster), \*to_claimants", "", OUTBOX),
    ("create rate limit", VIEWS, after("bounty_create_view"), "", LIMITS),
    ("claim rate limit", VIEWS, after("bounty_claim_view"), "", LIMITS),
    ("report rate limit", VIEWS, after("bounty_report_view"), "", LIMITS),
    # Login is limited per account in code, not by a decorator.
    ("login failure limit", "apps/accounts/views.py",
     r"(?<=even the right password is refused\.\n        )if _login_failure_limit\(request, increment=False\):", "if False:",
     ["apps.accounts.tests_ratelimits"]),
    ("signup rate limit", "apps/accounts/views.py", after("signup_view"), "", ["apps.accounts.tests_ratelimits"]),
    # I10: only the two people on an accepted pitch report each other, within the window.
    ("report: only the two parties", "apps/bounties/policies.py",
     r"if user\.id not in \(bounty\.poster_id, claim\.claimant_id\) or bounty\.poster_id == claim\.claimant_id:",
     "if False:", REPORTS),
    ("report: thirty days after closing", "apps/bounties/policies.py",
     r"allowed = \(now or timezone\.now\(\)\) - closed <= timedelta\(days=settings\.REPORT_WINDOW_DAYS\)",
     "allowed = True", REPORTS),
    ("report: moderators decide", "apps/bounties/reports.py",
     r"if moderator is None or not can_moderate\(moderator\):", "if moderator is None:", REPORTS),
    ("report: not by a moderator who is part of it", "apps/bounties/reports.py", r"if moderator_id in peek:", "if False:",
     REPORTS),
    ("report: own ones hidden from the queue", "apps/bounties/reports.py", r"PartyReport\.objects\.exclude\(mine\)",
     "PartyReport.objects", REPORTS),
    ("report: decided once", "apps/bounties/reports.py", r"if report\.status != PartyReportStatus\.OPEN:", "if False:",
     REPORTS),
    ("report mail: not to the people it names", "apps/bounties/reports.py",
     r"\.exclude\(pk__in=\[reporter_id, reported_id\]\)", "", REPORTS),
    ("report mail: harassment is urgent", "apps/bounties/reports.py",
     r'\("Urgent: " if reason == PartyReportReason\.HARASSMENT else ""\)', '""', REPORTS),
    ("party report rate limit", VIEWS, after("party_report_view"), "", REPORTS),
    ("I2 check constraint", I2_CONSTRAINT, r"(?s)        migrations\.AddConstraint\(.*?(?=    \]\n)", "", DB),
    # EXPIRED needs no accepted claim (that is what the sweeper writes) and may not keep one.
    ("EXPIRED in the I2 no-claim group", I2_CONSTRAINT, r'"CANCELLED", "EXPIRED"\]', '"CANCELLED"]',
     ["apps.bounties.tests_expire_sweep"]),
    ("I2 no-claim rule for EXPIRED", I2_CONSTRAINT, r'_connector="OR",',
     '("status", "EXPIRED"),\n                    _connector="OR",', DB),
    ("I1 unique index", CONSTRAINTS,
     r"(?s)        migrations\.AddConstraint\(\n            model_name=\"claim\".*?(?=    \]\n)", "", DB),
    ("I2 accepted-claim triggers", "apps/bounties/migrations/0012_accepted_claim_matches_bounty.py",
     r"run\(FORWARD\), run\(REVERSE\)", "migrations.RunPython.noop", DB),
]


# Database constraints are dropped by an extra migration in the copy rather than by editing the
# migration that created them, so this keeps working however the migrations are reorganised. A name
# that no longer exists makes the migration fail before any test runs, which is reported as SURVIVED.
DROP_BY_NAME = (
    "DO $$ DECLARE t regclass; BEGIN SELECT conrelid::regclass INTO t FROM pg_constraint WHERE conname = '{0}'; "
    "IF t IS NULL THEN EXECUTE 'DROP INDEX {0}'; ELSE EXECUTE format('ALTER TABLE %s DROP CONSTRAINT {0}', t); "
    "END IF; END $$;"
)
DROP_UNIQUE_COLUMN = (
    "DO $$ DECLARE c text; BEGIN SELECT conname INTO STRICT c FROM pg_constraint WHERE conrelid = '{0}'::regclass "
    "AND contype = 'u' AND pg_get_constraintdef(oid) = 'UNIQUE ({1})'; "
    "EXECUTE format('ALTER TABLE {0} DROP CONSTRAINT %I', c); END $$;"
)
MODELS = ["apps.accounts.tests_campus_models"]
# (name, app, sql, tests that must fail)
CONSTRAINT_DROPS = [
    *(
        (name, "accounts", DROP_BY_NAME.format(name), labels)
        for name, labels in (
            ("accounts_user_email_ci_uniq", ["apps.accounts.tests_user_model"]),
            ("accounts_user_username_ci_uniq", ["apps.accounts.tests_user_model"]),
            ("accounts_user_staff_source_iff_since", MODELS),
            ("accounts_user_deleted_is_inactive", MODELS),
            ("accounts_campusverification_one_active_per_user", MODELS),
            ("accounts_campusverification_revoked_iff_reason", MODELS),
            ("accounts_campusverification_in_person_fields", MODELS),
            ("accounts_campusverification_campus_email_fields", MODELS),
            ("accounts_identityreview_one_open_per_claimant", MODELS),
            ("accounts_identityreview_resolved_iff_resolution", MODELS),
        )
    ),
    ("unique_bounty_claimant", "bounties", DROP_BY_NAME.format("unique_bounty_claimant"),
     ["apps.bounties.tests_db_claim_unique"]),
    *(
        (name, "bounties", DROP_BY_NAME.format(name), ["apps.bounties.tests_outbox"])
        for name in ("notification_pending_iff_next_attempt", "notification_sent_has_delivered_at")
    ),
    *(
        (name, "bounties", DROP_BY_NAME.format(name), REPORTS)
        for name in ("one_report_per_claim_and_reporter", "report_not_about_yourself", "report_resolved_has_outcome")
    ),
    ("unique reg_no_hmac", "accounts", DROP_UNIQUE_COLUMN.format("accounts_studentidentity", "reg_no_hmac"),
     ["apps.accounts.tests_campus_email"]),
    ("unique idempotency_key", "bounties", DROP_UNIQUE_COLUMN.format("bounties_notification", "idempotency_key"),
     ["apps.bounties.tests_inbox"]),
]


def add_migration(tree, app, sql):
    """Write a migration that runs ``sql`` after the app's current leaf, and return its path."""
    directory = tree / "apps" / app / "migrations"
    names = {p.stem for p in directory.glob("0*.py")}
    needed = {n for n in names for p in directory.glob("0*.py") if f'("{app}", "{n}")' in p.read_text()}
    leaves = sorted(names - needed)
    if len(leaves) != 1:
        sys.exit(f"{app}: expected one leaf migration, found {leaves}")
    path = directory / "9999_mutation.py"
    path.write_text(
        "from django.db import migrations\n\n\nclass Migration(migrations.Migration):\n"
        f"    dependencies = [({app!r}, {leaves[0]!r})]\n    operations = [migrations.RunSQL({sql!r})]\n"
    )
    return path


def report(name, file, labels, result, seconds, results):
    # Require a test run that finished and failed; an import error would prove nothing.
    killed = bool(result.returncode != 0 and re.search(r"^FAILED \(", result.stderr, re.M))
    print(f"{'caught  ' if killed else 'SURVIVED'} {name}", flush=True)
    record = {"name": name, "file": file, "tests_that_must_fail": labels, "killed": killed, "seconds": round(seconds, 1)}
    if not killed:
        # What the run did instead, so a survivor can be explained and not only seen.
        record["exit_code"], record["output_tail"] = result.returncode, result.stderr[-3000:]
        print(f"         exit {result.returncode}\n{result.stderr[-1500:]}", flush=True)
    results.append(record)


def timed(tree, labels):
    start = time.monotonic()
    result = run_tests(tree, labels)
    return result, time.monotonic() - start


def run_tests(tree, labels):
    return subprocess.run(
        [sys.executable, "manage.py", "test", *labels, "--settings=config.settings.test", "--noinput", "--failfast"],
        cwd=tree, capture_output=True, text=True, timeout=600,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", type=Path, help="write each mutation's result to this file")
    parser.add_argument("--only", action="append", help="run just the named mutation (repeatable)")
    args = parser.parse_args()
    if not os.environ.get("DATABASE_URL", "").startswith("postgres"):
        sys.exit("DATABASE_URL must point at PostgreSQL: SQLite ignores row locks.")
    known = {name for name, *_ in MUTATIONS} | {f"constraint {name}" for name, *_ in CONSTRAINT_DROPS}
    if unknown := set(args.only or []) - known:
        sys.exit(f"no such mutation: {sorted(unknown)}")
    mutations = [m for m in MUTATIONS if not args.only or m[0] in args.only]
    drops = [d for d in CONSTRAINT_DROPS if not args.only or f"constraint {d[0]}" in args.only]
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "tree"
        shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "*.sqlite3", ".env"))

        # A suite that is already red would "kill" every mutation, so require green first.
        every = [*mutations, *drops]
        baseline = run_tests(tree, sorted({label for *_, labels in every for label in labels}))
        if baseline.returncode:
            sys.exit("Unmutated tests fail, so the mutation results would be meaningless:\n" + baseline.stderr[-4000:])

        for name, rel, pattern, replacement, labels in mutations:
            path = tree / rel
            original = path.read_text()
            mutated, count = re.subn(pattern, replacement, original)
            if count != 1:
                sys.exit(f"{name}: pattern matched {count} times in {rel}; update this script.")
            path.write_text(mutated)
            result, seconds = timed(tree, labels)
            path.write_text(original)
            report(name, rel, labels, result, seconds, results)

        for name, app, sql, labels in drops:
            extra = add_migration(tree, app, sql)
            result, seconds = timed(tree, labels)
            report(f"constraint {name}", f"apps/{app} (dropped by an added migration)", labels, result, seconds, results)
            extra.unlink()
    survivors = [r["name"] for r in results if not r["killed"]]
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **git_state(),
            "mutations_run": len(results), "mutations_defined": len(known), "killed": len(results) - len(survivors),
            "survivors": survivors, "results": results,
        }, indent=2) + "\n")
    if survivors:
        sys.exit(f"{len(survivors)} protection(s) can be removed without a test failing: {', '.join(survivors)}")
    print(f"All {len(results)} mutations caught.")


if __name__ == "__main__":
    main()
