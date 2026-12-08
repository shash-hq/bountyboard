"""Write docs/report/EVIDENCE.md: for each claim the report will make, where the evidence is.

    python scripts/report_evidence.py

Status and commit are worked out from the data files, never typed: a row is "ready" when every file and
key it names exists, and otherwise "waiting" on the launch step (docs/ops/launch-runbook.md) that
produces it. `config.tests_evidence` regenerates the file and checks every citation.
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "report" / "data"
OUT = ROOT / "docs" / "report" / "EVIDENCE.md"


def row(claim, data, command, backing, step=None):
    """``data``: "file: key" strings, files relative to docs/report/data/ ("repo:path" for source files).
    ``backing``: test modules or classes, and "mutation: name". ``step``: the launch step that produces
    data not there yet."""
    return {"claim": claim, "data": data, "command": command, "backing": backing, "step": step}


def invariant(number, claim, tests, mutations):
    return row(f"I{number}: {claim}", ["mutation.json: results", "stateful.json: invariant_checks"], "make mutation",
               [*tests, *(f"mutation: {m}" for m in mutations)])


RACES = "apps.bounties.tests_races"
SECTIONS = [
    ("1. System model and invariants", [
        invariant(1, "a bounty never has two accepted claims", [RACES, "apps.bounties.tests_db_constraints"],
                  ["bounty row lock", "I1 unique index"]),
        invariant(2, "a bounty's status and its accepted claim always agree", ["apps.bounties.tests_db_constraints"],
                  ["I2 check constraint", "I2 accepted-claim triggers"]),
        invariant(3, "no claim stays pending on a bounty that is not open", [RACES], ["bounty row lock"]),
        invariant(4, "the open-bounty cap holds under concurrent creates", [f"{RACES}.CreateBountyCapRaceTests"],
                  ["poster lock in create_bounty", "poster lock in update_bounty_details"]),
        invariant(5, "state moves only along the transition tables, admin included",
                  ["apps.bounties.tests_admin_readonly", "apps.bounties.tests_transition_guards"],
                  ["bounty status read-only in admin", "accept: claim must be PENDING", "cancel: bounty must be OPEN"]),
        invariant(6, "contact is visible only to the two accepted parties", ["apps.bounties.tests_contact_policy"],
                  ["no contact before acceptance", "contact only between the two parties"]),
        invariant(7, "each move writes its notification in the same transaction",
                  ["apps.bounties.tests_outbox_transitions", "apps.bounties.tests_inbox"],
                  ["outbox row refused outside a transaction", "transition and its row in one transaction"]),
        invariant(8, "no self-claim, one claim per person, double submit is harmless",
                  ["apps.bounties.tests_db_claim_unique"], ["constraint unique_bounty_claimant"]),
        invariant(9, "contact is exchanged only between campus-verified users; duplicates of a registration number "
                  "are flagged", ["apps.bounties.tests_accept_gating", "apps.accounts.tests_campus_email"],
                  ["user locks in accept_claim", "constraint unique reg_no_hmac"]),
        row("The same checker runs on a restored copy of the production database",
            ["ops/restore_drill.json: invariants_hold"], "scripts/restore_drill.sh", ["apps.bounties.tests_invariants"], 7),
    ]),
    ("2. Anomalies found by the audit", [
        row("Every scripted reproduction shows its bug on the audited commit",
            ["repro_before.json: reproductions"], "make repro-before", ["config.tests_audit_doc"]),
        row("Withdraw vs accept was a lost update", ["repro_before.json: reproductions", "anomaly_matrix.json: configs.rc_nolocks.cells"],
            "make repro-before && make anomaly-matrix", [f"{RACES}.TransitionRaceTests", "mutation: bounty row lock"]),
        row("Cancel vs accept was a lost update", ["repro_before.json: reproductions", "anomaly_matrix.json: configs.rr_nolocks.cells"],
            "make repro-before && make anomaly-matrix", [f"{RACES}.TransitionRaceTests", "mutation: bounty row lock"]),
        row("Claim vs accept was a write skew", ["repro_before.json: reproductions", "anomaly_matrix.json: configs.rr_nolocks.cells"],
            "make repro-before && make anomaly-matrix", [f"{RACES}.TransitionRaceTests", "mutation: bounty row lock"]),
        row("Two creates at the cap were a write skew", ["repro_before.json: reproductions", "anomaly_matrix.json: configs.rr_nolocks.cells"],
            "make repro-before && make anomaly-matrix", [f"{RACES}.CreateBountyCapRaceTests", "mutation: poster lock in create_bounty"]),
        row("A double submit surfaced as a server error", ["repro_before.json: reproductions"], "make repro-before",
            ["apps.bounties.tests_db_claim_unique", "mutation: constraint unique_bounty_claimant"]),
        row("Two old tests passed with their protection deleted, and today's mutations of it are caught",
            ["repro_before.json: tests_that_could_not_fail", "repro_before.json: same_mutations_on_current_tree"],
            "make repro-before", ["apps.bounties.tests_ratelimits", "mutation: bounty row lock"]),
        row("The old coverage badge counted tests and migrations",
            ["repro_before.json: coverage_counting_tests_and_migrations", "repro_before.json: coverage_app_code_only"],
            "make repro-before", ["config.tests_postgres_guards"]),
    ]),
    ("3. Design", [
        row("A fixed lock order and FOR NO KEY UPDATE avoid the revocation deadlocks",
            ["mutation.json: results"], "make mutation",
            ["apps.bounties.tests_revocation_deadlocks", "mutation: bounty lock strength",
             "mutation: user lock strength in accept_claim", "mutation: user lock strength in revoke_verification"]),
        row("Constraints and deferred triggers reject states the services should never write",
            ["mutation.json: results"], "make mutation",
            ["apps.bounties.tests_db_constraints", "mutation: I1 unique index", "mutation: I2 accepted-claim triggers"]),
        row("The outbox is delivered at least once, without two workers sending one row",
            ["mutation.json: results"], "make mutation",
            ["apps.bounties.tests_outbox", "apps.bounties.tests_outbox_safety", "mutation: outbox SKIP LOCKED",
             "mutation: daily cap lock"]),
        row("Correctness does not depend on the tick running on time", ["tests.json: tests"], "make test",
            ["apps.bounties.tests_expiry", "apps.accounts.tests_expiry"]),
        row("The expiry sweep makes fewer queries with the same per-bounty locking",
            ["bench_before_sweep_change_1000.json: results", "bench_1000.json: results"], "make bench",
            ["apps.bounties.tests_expire_sweep", "mutation: bounty row lock"]),
        row("How regularly the external scheduler really calls the tick", ["ops/tick_cadence.json: by_source"],
            "python manage.py tick_cadence --days 3", ["apps.bounties.tests_tick_runs"], 8),
        row("Rate limits see the client's address behind the platform's proxy", ["repo:render.yaml: key: TRUSTED_PROXY_COUNT"],
            "see launch step 5", ["apps.accounts.tests_ratelimits.ProxyBucketTests"], 5),
    ]),
    ("4. Evaluation", [
        row("Deterministic race tests run, none skipped", ["tests.json: postgres_only_tests", "tests.json: postgres_only_skipped"],
            "make report-data", [RACES, "apps.bounties.tests_race_anomalies", "config.tests_postgres_guards"]),
        row("Size and coverage of the suite", ["tests.json: tests", "coverage.json: lines_and_branches_percent"],
            "make coverage", ["config.tests_postgres_guards"]),
        row("Removing a lock, constraint, check or limit makes a test fail", ["mutation.json: killed", "mutation.json: mutations_run"],
            "make mutation", ["config.tests_harness"]),
        row("Random operation sequences keep every invariant",
            ["stateful.json: histories_run", "stateful.json: steps_run", "stateful.json: transitions_covered"],
            "make report-data", ["apps.bounties.tests_stateful"]),
        row("Which isolation levels and locks let each interleaving break an invariant",
            ["anomaly_matrix.json: configs", "anomaly_matrix.json: differences"], "make anomaly-matrix", ["config.tests_harness"]),
        row("Throughput of row locks, REPEATABLE READ, SERIALIZABLE and no locks",
            ["stress/summary.csv: committed_per_second", "stress/meta.json: problems"], "make stress", ["config.tests_harness"]),
        row("Latency, retries, deadlocks and give-ups per configuration",
            ["stress/summary.csv: p99_ms", "stress/summary.csv: retry_rate", "stress/summary.csv: deadlocks",
             "stress/summary.csv: gave_up"], "make stress", ["config.tests_harness"]),
        row("One write outside a transaction voids SERIALIZABLE",
            ["ssi_autocommit.json: variants", "stress_first_run/meta.json: problems"],
            "python scripts/ssi_autocommit.py", ["config.tests_harness"]),
        row("The results hold on other hardware and on PostgreSQL 17",
            ["runner_pg17/anomaly_matrix.json: configs", "runner_pg17/stress/summary.csv: committed_per_second"],
            "the report-data workflow", ["config.tests_report_numbers"]),
        row("Query counts and timings of the hot paths on a laptop", ["bench_1000.json: results", "bench_10000.json: results"],
            "make bench", ["config.tests_report_numbers"]),
        row("Cold start and warm response times of the deployed instance", ["instance/*.json: warm", "instance/*.json: cold"],
            "make measure", ["config.tests_measure"], 6),
        row("Where verification mail lands", ["ops/email.json: placement"], "python manage.py send_test_email",
            ["apps.accounts.tests_send_test_email"], 4),
        row("A backup restores and passes the invariant check", ["ops/restore_drill.json: result", "ops/restore_drill.json: restore_seconds"],
            "scripts/restore_drill.sh", ["config.tests_backup"], 7),
    ]),
    ("5. Limitations", [
        row("Pre-launch: production holds next to no data (the counts in a restored copy)", ["ops/restore_drill.json: users", "ops/restore_drill.json: bounties"],
            "scripts/restore_drill.sh", ["config.tests_backup"], 7),
        row("Experiments ran on a laptop and a CI runner, not the production instance",
            ["manifest.json: machine", "runner_pg17/manifest.json: machine"], "make report-data", ["config.tests_report_numbers"]),
        row("Search is a case-insensitive substring match", ["repo:apps/bounties/views.py: title__icontains"], "read the code",
            ["apps.bounties.tests.BountyViewAndFilterTests"]),
        row("One campus", ["repo:config/settings/base.py: ALLOWED_CAMPUS_DOMAINS"], "read the code",
            ["apps.accounts.tests_campus_email"]),
        row("I3, I4 and I6 have no database backstop, and the checker has blind spots",
            ["repo:docs/design.md: What is not seen"], "python manage.py check_invariants", ["apps.bounties.tests_invariants"]),
        row("The stress workload simplifies re-verification, and its two runs mean different things by SERIALIZABLE",
            ["CHANGES.md: reverify"], "read CHANGES.md", ["config.tests_harness"]),
    ]),
]


def resolve(ref, data_dir=DATA):
    """(found, commit or None) for one "file: key" reference."""
    if ref.startswith("repo:"):
        name, _, needle = ref[len("repo:"):].partition(": ")
        path = ROOT / name
        return path.exists() and needle in path.read_text(encoding="utf-8"), None
    name, _, key = ref.partition(": ")
    paths = sorted(data_dir.glob(name))
    if not paths:
        return False, None
    path = paths[-1]
    if path.suffix == ".md":
        return key in path.read_text(encoding="utf-8"), None
    if path.suffix == ".csv":
        with open(path, newline="", encoding="utf-8") as handle:
            found = any(r["metric"] == key for r in csv.DictReader(handle))
        meta = path.parent / "meta.json"
        return found, json.loads(meta.read_text(encoding="utf-8")).get("git_sha") if meta.exists() else None
    if "*" in name:  # a set of dated files: any of them may hold the key
        for path in reversed(paths):
            value = json.loads(path.read_text(encoding="utf-8"))
            if key in value:
                return True, value[key].get("git_sha")
        return False, None
    value = json.loads(path.read_text(encoding="utf-8"))
    commit = value.get("git_sha")
    if commit is None and "sends" in value:  # email.json grows by runs: each send carries its own commit
        commit = " ".join(sorted({send["git_sha"] for send in value["sends"]}))
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return False, None
        value = value[part]
    return True, commit


def status_and_commit(entry, data_dir=DATA):
    results = [resolve(ref, data_dir) for ref in entry["data"]]
    if not all(found for found, _ in results):
        if entry["step"] is None:
            raise ValueError(f"missing evidence for a row with no launch step: {entry['claim']}: {entry['data']}")
        return f"waiting on Part C step {entry['step']}", ""
    commits = sorted({sha[:7] for _, commit in results if commit for sha in commit.split()})
    if not commits:  # a claim about the code itself: the commit its tests were last counted at
        commits = [resolve("tests.json: tests", data_dir)[1][:7]]
    return "ready", ", ".join(commits)


def render(data_dir=DATA):
    lines = [
        "# Evidence",
        "",
        "Generated by `scripts/report_evidence.py`; do not edit. Files are under `docs/report/data/` unless",
        "marked `repo:`. Figures themselves are in [data/numbers.md](data/numbers.md). The commit is the one",
        "the data was produced at. \"Part C step N\" is step N of [the launch runbook](../ops/launch-runbook.md).",
    ]
    for title, rows in SECTIONS:
        lines += ["", f"## {title}", "", "| claim | data file: key | command | backed by | commit | status |",
                  "|---|---|---|---|---|---|"]
        for entry in rows:
            status, commit = status_and_commit(entry, data_dir)
            lines.append("| " + " | ".join([
                entry["claim"], "<br>".join(f"`{d}`" for d in entry["data"]), f"`{entry['command']}`",
                "<br>".join(f"`{b}`" for b in entry["backing"]), commit, status,
            ]) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    OUT.write_text(render(), encoding="utf-8")
    print(f"Wrote {OUT}")
