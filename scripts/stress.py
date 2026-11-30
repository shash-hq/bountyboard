"""Run business operations from many processes at once, with and without row locks, and check what is
left behind.

    DATABASE_URL=postgres://localhost/bountyboard make stress                 # the full grid
    DATABASE_URL=postgres://localhost/bountyboard make stress STRESS=--quick  # about a minute, as in CI

Creates its own throwaway databases on the server DATABASE_URL names (the named database is only used
to create and drop them). The grid is scripts/stress_grid.json. The full grid writes raw operation
logs and CSV summaries to docs/report/data/stress/.
"""
import argparse
import csv
import gzip
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg  # noqa: E402

from scripts.harness import common  # noqa: E402
from scripts.harness.stress_run import FIELDS  # noqa: E402

GRID = common.ROOT / "scripts" / "stress_grid.json"
INVARIANTS = [f"I{n}" for n in range(1, 10)]
# Harness-only operations are not business throughput.
NOT_BUSINESS = {"reverify", "sweep", "choose"}


def database_url(base, name):
    return urlunsplit(urlsplit(base)._replace(path=f"/{name}"))


class Databases:
    """A migrated template, cloned afresh for each run."""

    def __init__(self, url):
        self.url = url
        self.template, self.current = f"bb_stress_tmpl_{os.getpid()}", f"bb_stress_{os.getpid()}"

    def sql(self, *statements):
        with psycopg.connect(self.url, autocommit=True) as connection:
            return [connection.execute(statement).fetchone() if statement.startswith("SHOW") else
                    connection.execute(statement) and None for statement in statements]

    def __enter__(self):
        self.drop()
        self.sql(f'CREATE DATABASE "{self.template}"')
        try:
            subprocess.run(
                [sys.executable, "manage.py", "migrate", "--noinput", "--verbosity", "0", "--settings=config.settings.test"],
                cwd=common.ROOT, env={**os.environ, "DATABASE_URL": database_url(self.url, self.template)}, check=True,
            )
        except BaseException:
            self.drop()  # __exit__ does not run if __enter__ raises
            raise
        return self

    def fresh(self):
        self.sql(f'DROP DATABASE IF EXISTS "{self.current}" WITH (FORCE)',
                 f'CREATE DATABASE "{self.current}" TEMPLATE "{self.template}"')
        return database_url(self.url, self.current)

    def drop(self):
        self.sql(f'DROP DATABASE IF EXISTS "{self.current}" WITH (FORCE)',
                 f'DROP DATABASE IF EXISTS "{self.template}" WITH (FORCE)')

    def __exit__(self, *exc):
        self.drop()

    def server(self):
        names = ("server_version", "max_connections", "shared_buffers", "deadlock_timeout",
                 "synchronous_commit", "fsync")
        return dict(zip(names, (row[0] for row in self.sql(*(f"SHOW {name}" for name in names)))))


def percentile(ordered, q):
    return ordered[max(math.ceil(len(ordered) * q) - 1, 0)]


def summarise(params, result, records):
    rows = [dict(zip(FIELDS, record)) for record in records]
    workers = [r for r in rows if r["op"] != "sweep"]
    business = [r for r in workers if r["op"] not in NOT_BUSINESS]
    outcomes = Counter(r["outcome"] for r in business)
    # Every serialization failure and deadlock a caller saw, retried or not, is listed in its record.
    failed_codes = Counter(code for r in business for code in r["detail"].split(",") if code in common.RETRY_SQLSTATES)
    # An operation started inside the window may finish well after it (a chain of deadlocks), so rates
    # are over the time the work really took.
    elapsed = max([params["duration_seconds"], *((r["t_ms"] + r["latency_ms"]) / 1000 for r in workers)])
    latency = {}
    for op in sorted({r["op"] for r in business}):
        times = sorted(r["latency_ms"] for r in business if r["op"] == op)
        latency[op] = {"count": len(times), "p50_ms": percentile(times, 0.5), "p95_ms": percentile(times, 0.95),
                       "p99_ms": percentile(times, 0.99)}
    times = sorted(r["latency_ms"] for r in business)
    elapsed = round(elapsed, 2)  # as published, so the published rate can be recomputed
    return {
        **{key: params[key] for key in ("config", "processes", "hot_bounties", "repetition", "seed")},
        "operations": len(business),
        "elapsed_seconds": elapsed,
        "committed_per_second": round(outcomes["ok"] / elapsed, 1),
        "ok": outcomes["ok"], "refused": outcomes["refused"], "gave_up": outcomes["gave_up"],
        "retried_operations": sum(1 for r in business if r["attempts"] > 1),
        "retry_rate": round(sum(1 for r in business if r["attempts"] > 1) / max(len(business), 1), 4),
        "serialization_failures": failed_codes["40001"],
        "deadlocks": failed_codes["40P01"],
        "errors": sum(1 for r in rows if r["outcome"] == "error"),
        "error_examples": sorted({r["detail"] for r in rows if r["outcome"] == "error"})[:3],
        "p50_ms": percentile(times, 0.5) if times else None,
        "p95_ms": percentile(times, 0.95) if times else None,
        "p99_ms": percentile(times, 0.99) if times else None,
        "expired_by_sweeper": sum(int(r["detail"]) for r in rows if r["op"] == "sweep" and r["outcome"] == "ok"),
        "violations": result["violations"],
        "violation_examples": result["violation_examples"],
        "log_violations": result["log_violations"],
        "caught_by_db": dict(Counter(r["detail"] for r in rows if r["outcome"] == "caught_by_db")),
        "sweeper_failures": sum(1 for r in rows if r["op"] == "sweep" and r["outcome"] != "ok"),
        "skipped_no_target": result["skipped"],
        "latency": latency,
    }


def run_one(databases, tree, params, work):
    log = Path(work) / "ops.jsonl"
    env = {**common.child_env(params["config"]), "DATABASE_URL": databases.fresh()}
    result = subprocess.run(
        [sys.executable, "scripts/harness/stress_run.py", json.dumps({**params, "log_path": str(log)})],
        cwd=tree, env=env, capture_output=True, text=True, timeout=params["duration_seconds"] + 300,
    )
    if result.returncode:
        sys.exit(f"run failed: {params}\n{result.stderr[-4000:]}")
    records = [json.loads(line) for line in log.read_text().splitlines()]
    return summarise(params, json.loads(result.stdout.strip().splitlines()[-1]), records), records


def plan(grid):
    """Repetition outermost, so that drift over the session (heat, background work) falls on every
    configuration alike."""
    for repetition in range(grid["repetitions"]):
        for processes in grid["processes"]:
            for hot in grid["hot_bounties"]:
                for config in common.CONFIGS:
                    yield {
                        **{k: grid[k] for k in ("duration_seconds", "users", "weights", "short_deadline_fraction",
                                                "pending_claims_seeded_per_bounty", "sweeper_interval_seconds")},
                        "config": config, "processes": processes, "hot_bounties": hot, "repetition": repetition,
                        # The same seed for every configuration of a cell: they get the same choices.
                        "seed": grid["seed"] + repetition * 10000 + processes * 100 + hot,
                    }


def totals(run):
    return sum(run["violations"].values()) + run["log_violations"]


def check_controls(runs):
    """The harness's own checks. Returns the problems."""
    problems = []
    for config in ("rc_locks", "ser_nolocks"):
        bad = [r for r in runs if r["config"] == config and totals(r)]
        if bad:
            problems.append(f"{config} violates invariants in {len(bad)} run(s): {bad[0]['violation_examples']}")
    broken = [r for r in runs if r["config"] == "rc_nolocks"]
    if not sum(totals(r) + sum(r["caught_by_db"].values()) for r in broken):
        problems.append("rc_nolocks shows no violation and nothing caught by the database: the harness is broken")
    errors = [r for r in runs if r["config"] == "rc_locks" and r["errors"]]
    if errors:
        problems.append(f"rc_locks has unexpected errors: {errors[0]['error_examples']}")
    return problems


METRICS = ("committed_per_second", "elapsed_seconds", "sweeper_failures", "operations", "retry_rate", "retried_operations", "serialization_failures",
           "deadlocks", "gave_up", "errors", "p50_ms", "p95_ms", "p99_ms", "log_violations")


def write_results(out, runs, meta):
    constraints = sorted({name for r in runs for name in r["caught_by_db"]})

    def flat(run):
        row = {key: run[key] for key in ("config", "processes", "hot_bounties", "repetition", "seed", "ok", "refused",
                                         "expired_by_sweeper", "skipped_no_target", *METRICS)}
        row.update({f"violations_{i}": run["violations"].get(i, 0) for i in INVARIANTS})
        row.update({f"caught_{name}": run["caught_by_db"].get(name, 0) for name in constraints})
        return row

    def write_csv(name, rows):
        with open(out / name, "w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    rows = [flat(run) for run in runs]
    write_csv("runs.csv", rows)
    cells = defaultdict(list)
    for row in rows:
        cells[row["config"], row["processes"], row["hot_bounties"]].append(row)
    summary = []
    for (config, processes, hot), reps in cells.items():
        for metric in [k for k in reps[0] if k in METRICS or k.startswith(("violations_", "caught_"))]:
            values = [r[metric] for r in reps if r[metric] is not None]
            if values:
                summary.append({
                    "config": config, "processes": processes, "hot_bounties": hot, "metric": metric,
                    "repetitions": len(values), "median": statistics.median(values),
                    "min": min(values), "max": max(values),
                })
    write_csv("summary.csv", summary)
    write_csv("latency.csv", [
        {"config": r["config"], "processes": r["processes"], "hot_bounties": r["hot_bounties"],
         "repetition": r["repetition"], "operation": op, **numbers}
        for r in runs for op, numbers in r["latency"].items()
    ])
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")


def power_source():
    if sys.platform != "darwin":
        return "unknown"
    first = (common._run("pmset", "-g", "batt").splitlines() or [""])[0]
    return "battery" if "Battery Power" in first else "mains" if "AC Power" in first else "unknown"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quick", action="store_true", help="the small grid; fails if the controls fail")
    parser.add_argument("--out", type=Path, help="default docs/report/data/stress; --quick writes nothing unless given")
    args = parser.parse_args()
    common.require_postgres()

    grid = json.loads(GRID.read_text())
    if args.quick:
        grid = {**grid, **grid["quick"]}
    out = args.out or (None if args.quick else common.ROOT / "docs" / "report" / "data" / "stress")
    runs_planned = list(plan(grid))
    meta = {
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **common.git_state(), "machine": common.machine(), "power_source_at_start": power_source(),
        "quick": args.quick, "isolation_applies_to": "every statement of an application call", "grid": {k: v for k, v in grid.items() if k != "quick"}, "op_log_fields": list(FIELDS),
    }
    if out:
        out.mkdir(parents=True, exist_ok=True)
    print(f"{len(runs_planned)} runs of {grid['duration_seconds']} s, power: {meta['power_source_at_start']}", flush=True)

    runs, started = [], time.monotonic()
    with tempfile.TemporaryDirectory() as work, Databases(os.environ["DATABASE_URL"]) as databases:
        meta["postgres"] = databases.server()
        trees, logs = {}, {}
        for config in common.CONFIGS:
            trees[config] = Path(work) / config
            common.copy_tree(trees[config], config)
            if out:
                # mtime=0: the compressed bytes depend only on the content.
                logs[config] = gzip.GzipFile(out / f"ops_{config}.jsonl.gz", "wb", mtime=0)
        for number, params in enumerate(runs_planned, 1):
            run, records = run_one(databases, trees[params["config"]], params, work)
            runs.append(run)
            if out:
                header = {k: params[k] for k in ("config", "processes", "hot_bounties", "repetition", "seed")}
                logs[params["config"]].write((json.dumps({"run": header}) + "\n").encode())
                logs[params["config"]].writelines((json.dumps(r, separators=(",", ":")) + "\n").encode() for r in records)
            print(
                f"{number}/{len(runs_planned)} {run['config']:<11} P={run['processes']} H={run['hot_bounties']:<2} "
                f"committed/s={run['committed_per_second']:<6} violations={totals(run)} "
                f"caught={sum(run['caught_by_db'].values())} retried={run['retried_operations']} "
                f"errors={run['errors']}", flush=True,
            )
        for log in logs.values():
            log.close()

    meta["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta["minutes"] = round((time.monotonic() - started) / 60, 1)
    meta["power_source_at_end"] = power_source()
    meta["problems"] = check_controls(runs)
    if out:
        write_results(out, runs, meta)
        print(f"Wrote {out}")
    print(f"{len(runs)} runs in {meta['minutes']} min")
    if meta["problems"]:
        sys.exit("\n".join(meta["problems"]))


if __name__ == "__main__":
    main()
