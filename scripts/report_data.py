"""Regenerate every number the report uses.

    DATABASE_URL=postgres://localhost/bountyboard make report-data            # about an hour
    DATABASE_URL=postgres://localhost/bountyboard make report-data QUICK=1    # smoke run, a few minutes

The full run writes docs/report/data/ and ends by writing numbers.md. The quick run exercises the
same steps with small settings and writes to .report-data-quick/, so it can never replace measured
data. Operational data (docs/report/data/ops/) comes from the deployed instance and is only read.
Run it from a clean tree: every file records the commit it ran on.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import report_evidence, report_numbers  # noqa: E402
from scripts.harness import common  # noqa: E402

DATA = common.ROOT / "docs" / "report" / "data"
QUICK_OUT = common.ROOT / ".report-data-quick"
BENCH_SIZES = {False: (1000, 10000), True: (200,)}
QUICK_MUTATIONS = ["bounty row lock", "I1 unique index", "contact only between the two parties", "login failure limit"]
COVERAGE_SCOPE = (
    "Branch coverage of apps/ and config/, without tests and their helpers, migrations, the settings modules "
    "and the WSGI/ASGI entry points (.coveragerc). Per-file figures are lines and branches together."
)


def run(command, env=None):
    return subprocess.run(command, cwd=common.ROOT, env={**os.environ, **(env or {})}).returncode


def tests_and_coverage(out, quick, work):
    data = Path(work) / ".coverage"
    env = {"REQUIRE_POSTGRES": "1", "BB_TESTS_JSON": str(out / "tests.json"), "COVERAGE_FILE": str(data)}
    code = run(
        [sys.executable, "-m", "coverage", "run", "manage.py", "test", "--settings=config.settings.test",
         "--testrunner=config.report_runner.ReportRunner", "--noinput"], env,
    )
    if code:
        return code
    raw = Path(work) / "coverage.json"
    code = run([sys.executable, "-m", "coverage", "json", "-o", str(raw)], env)
    if code:
        return code  # below the gate in .coveragerc
    report = json.loads(raw.read_text())
    totals = report["totals"]
    (out / "coverage.json").write_text(json.dumps({
        "generated_at": now(), **common.git_state(), "scope": COVERAGE_SCOPE,
        "line_percent": round(100 * totals["covered_lines"] / totals["num_statements"], 1),
        "branch_percent": round(100 * totals["covered_branches"] / totals["num_branches"], 1),
        "lines_and_branches_percent": round(totals["percent_covered"], 1),
        "statements": totals["num_statements"], "branches": totals["num_branches"],
        "files": {name: round(f["summary"]["percent_covered"], 1) for name, f in sorted(report["files"].items())},
    }, indent=2) + "\n")
    tests = json.loads((out / "tests.json").read_text())
    (out / "tests.json").write_text(json.dumps({"generated_at": now(), **common.git_state(), **tests}, indent=2) + "\n")
    if tests["postgres_only_skipped"]:
        print(f"PostgreSQL-only tests were skipped: {tests['postgres_only_skipped']}")
        return 1
    return 0


def mutation(out, quick, work):
    only = [arg for name in QUICK_MUTATIONS for arg in ("--only", name)] if quick else []
    return run([sys.executable, "scripts/mutation_check.py", "--json", str(out / "mutation.json"), *only])


def stateful(out, quick, work):
    path = out / "stateful.json"
    code = run(
        [sys.executable, "manage.py", "test", "apps.bounties.tests_stateful", "--settings=config.settings.test",
         "--noinput"],
        {"BB_STATEFUL_JSON": str(path), "BB_HYPOTHESIS_PROFILE": "ci" if quick else "report"},
    )
    if not code:
        path.write_text(json.dumps({"generated_at": now(), **common.git_state(), **json.loads(path.read_text())}, indent=2) + "\n")
    return code


def matrix(out, quick, work):
    return run([sys.executable, "scripts/anomaly_matrix.py", "--out", str(out)])


def stress(out, quick, work):
    return run([sys.executable, "scripts/stress.py", "--out", str(out / "stress"), *(["--quick"] if quick else [])])


def autocommit(out, quick, work):
    return run([sys.executable, "scripts/ssi_autocommit.py", "--out", str(out / "ssi_autocommit.json")])


def repro_before(out, quick, work):
    return run([sys.executable, "scripts/repro_before.py", "--out", str(out / "repro_before.json")])


def bench(out, quick, work):
    for size in BENCH_SIZES[quick]:
        extra = ["--repeat", "3"] if quick else []
        code = run([sys.executable, "scripts/bench.py", "--bounties", str(size), "--json", str(out / f"bench_{size}.json"), *extra])
        if code:
            return code
    return 0


STEPS = (tests_and_coverage, mutation, stateful, matrix, autocommit, repro_before, bench, stress)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def postgres_version():
    import psycopg

    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        return connection.execute("SHOW server_version").fetchone()[0]


def versions():
    names = ("django", "psycopg", "hypothesis", "coverage", "django-ratelimit")
    return {name: metadata.version(name) for name in names}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--only", action="append", choices=[step.__name__ for step in STEPS])
    args = parser.parse_args()
    common.require_postgres()
    out = QUICK_OUT if args.quick else DATA
    out.mkdir(parents=True, exist_ok=True)
    state = common.git_state()
    if state["git_dirty"] and not args.quick:
        sys.exit("The tree has uncommitted changes, so the numbers would not belong to any commit.")

    manifest = {
        "started_at": now(), **state, "quick": args.quick, "machine": common.machine(), "versions": versions(),
        "postgres": postgres_version(),
        "power_source_at_start": stress_module_power(), "steps": {},
    }
    with tempfile.TemporaryDirectory() as work:
        for step in STEPS:
            if args.only and step.__name__ not in args.only:
                continue
            print(f"\n=== {step.__name__}", flush=True)
            started = time.monotonic()
            code = step(out, args.quick, work)
            manifest["steps"][step.__name__] = {"exit_code": code, "seconds": round(time.monotonic() - started, 1)}
    manifest["finished_at"] = now()
    manifest["power_source_at_end"] = stress_module_power()
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (out / "numbers.md").write_text(report_numbers.render(out), encoding="utf-8")
    if not args.quick:
        report_evidence.OUT.write_text(report_evidence.render(), encoding="utf-8")

    failed = [name for name, step in manifest["steps"].items() if step["exit_code"]]
    print(f"\nWrote {out}")
    if failed:
        sys.exit(f"failed steps: {', '.join(failed)}")


def stress_module_power():
    from scripts.stress import power_source

    return power_source()


if __name__ == "__main__":
    main()
