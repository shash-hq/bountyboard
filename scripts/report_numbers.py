"""Write numbers.md from the files in docs/report/data/. It is the only place the report copies
numbers from, and nothing in it is typed by hand: `config.tests_report_numbers` regenerates it and
compares.

    python scripts/report_numbers.py [data directory]
"""
import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "docs" / "report" / "data"
CONFIG_ORDER = ["rc_locks", "rc_nolocks", "rr_nolocks", "ser_nolocks"]


def load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return lines


def source(name, data):  # name: the file's path under docs/report/data/
    dirty = " with uncommitted changes" if data.get("git_dirty") else ""
    return f"Source: `{name}`, commit `{data.get('git_sha', 'unknown')[:7]}`{dirty}."


def manifest(data, d, name="manifest.json"):
    m = d["machine"]
    yield source(name, d)
    yield f"{m['cpu']}, {m['cores']} cores, {m['ram_gib']} GiB, {m['os']}, Python {m['python']}."
    yield "Versions: " + ", ".join(f"{k} {v}" for k, v in d["versions"].items()) + "."
    yield f"Power: {d['power_source_at_start']} at start, {d['power_source_at_end']} at end."
    yield ""
    yield from table(["step", "exit code", "seconds"], [[k, v["exit_code"], v["seconds"]] for k, v in d["steps"].items()])


def tests(data, d):
    yield source("tests.json", d)
    yield from table(
        ["tests", "seconds", "failures", "errors", "skipped", "PostgreSQL-only tests", "of those skipped"],
        [[d["tests"], d["seconds"], d["failures"], d["errors"], len(d["skipped"]), d["postgres_only_tests"],
          len(d["postgres_only_skipped"])]],
    )
    for skip in d["skipped"]:
        yield f"- skipped `{skip['test']}`: {skip['reason']}"


def coverage(data, d):
    yield source("coverage.json", d)
    yield d["scope"]
    yield from table(
        ["line %", "branch %", "lines and branches %", "statements", "branches"],
        [[d["line_percent"], d["branch_percent"], d["lines_and_branches_percent"], d["statements"], d["branches"]]],
    )


def mutation(data, d):
    yield source("mutation.json", d)
    yield f"{d['killed']} of {d['mutations_run']} mutations killed ({d['mutations_defined']} defined)."
    yield ""
    yield from table(
        ["mutation", "file", "killed", "seconds"],
        [[r["name"], r["file"], "yes" if r["killed"] else "**no**", r["seconds"]] for r in d["results"]],
    )


def stateful(data, d):
    yield source("stateful.json", d)
    yield from table(
        ["profile", "histories run", "max steps", "rule calls", "invariant checks", "transitions covered", "seconds"],
        [[d["profile"], d["histories_run"], d["max_steps"], d["steps_run"], d["invariant_checks"],
          len(d["transitions_covered"]), d["seconds"]]],
    )
    yield ""
    yield from table(
        ["rule", "calls", "service calls", "refused"],
        [[name, r["calls"], r["service_calls"], r["refused"]] for name, r in d["rules"].items()],
    )


def matrix(data, d, name="anomaly_matrix.json"):
    yield source(name, d)
    yield f"PostgreSQL {d['server_version']}. Cells differing from the predictions: {len(d['differences'])}."
    yield ""
    configs = list(d["configs"])
    rows = defaultdict(dict)
    for config in configs:
        for cell in d["configs"][config]["cells"]:
            broken = sorted({v.split(":")[0] for v in cell["violations"]})
            rows[cell["scenario"], cell["paused_first"]][config] = cell["outcome"] + (f" ({', '.join(broken)})" if broken else "")
    yield from table(["scenario", "paused first", *configs], [[*key, *(row[c] for c in configs)] for key, row in rows.items()])


def _rows(path):
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def _spread(values, digits=1):
    return f"{round(statistics.median(values), digits)} [{round(min(values), digits)} to {round(max(values), digits)}]"


def stress_run(data, directory):
    meta = load(data / directory / "meta.json")
    yield source(f"{directory}/meta.json", meta)
    grid = meta["grid"]
    yield (
        f"{grid['repetitions']} repetitions of {grid['duration_seconds']} s per cell, {meta['minutes']} min in all, "
        f"power {meta.get('power_source_at_start')}. PostgreSQL {meta['postgres']['server_version']}, "
        f"deadlock_timeout {meta['postgres']['deadlock_timeout']}, shared_buffers {meta['postgres']['shared_buffers']}, "
        f"max_connections {meta['postgres']['max_connections']}."
    )
    yield f"Control checks that failed: {meta['problems'] or 'none'}."
    cells = defaultdict(list)
    for row in _rows(data / directory / "runs.csv"):
        cells[CONFIG_ORDER.index(row["config"]), int(row["processes"]), int(row["hot_bounties"])].append(row)

    def numbers(rows, key):
        return [float(r[key]) for r in rows]

    def total(rows, prefix):
        return int(sum(float(v) for r in rows for k, v in r.items() if k.startswith(prefix)))

    body, broken = [], []
    for key in sorted(cells):
        rows, (config, processes, hot) = cells[key], (CONFIG_ORDER[key[0]], key[1], key[2])
        body.append([
            config, processes, hot,
            _spread(numbers(rows, "committed_per_second")), _spread(numbers(rows, "p50_ms")),
            _spread(numbers(rows, "p95_ms")), _spread(numbers(rows, "p99_ms")), _spread(numbers(rows, "retry_rate"), 3),
            int(sum(numbers(rows, "serialization_failures"))), int(sum(numbers(rows, "deadlocks"))),
            int(sum(numbers(rows, "gave_up"))), int(sum(numbers(rows, "errors"))),
        ])
        per_invariant = [int(sum(numbers(rows, f"violations_I{i}"))) for i in range(1, 10)]
        broken.append([config, processes, hot, *per_invariant, int(sum(numbers(rows, "log_violations"))), total(rows, "caught_")])
    yield ""
    yield "Median [min to max] across repetitions; the last four columns are totals over them."
    yield ""
    yield from table(
        ["config", "P", "H", "committed/s", "p50 ms", "p95 ms", "p99 ms", "retry rate", "serialization failures",
         "deadlocks", "gave up", "errors"], body,
    )
    yield ""
    yield "Violations, totals over the repetitions of each cell:"
    yield ""
    yield from table(["config", "P", "H", *(f"I{i}" for i in range(1, 10)), "operation log", "caught by database"], broken)
    caught = defaultdict(int)
    for rows in cells.values():
        for row in rows:
            for column, value in row.items():
                if column.startswith("caught_"):
                    caught[row["config"], column.removeprefix("caught_")] += int(float(value))
    yield ""
    yield from table(["config", "constraint", "times it rejected a write"], [[c, n, v] for (c, n), v in sorted(caught.items()) if v])
    latency = defaultdict(list)
    for row in _rows(data / directory / "latency.csv"):
        latency[CONFIG_ORDER.index(row["config"]), int(row["processes"]), int(row["hot_bounties"]), row["operation"]].append(row)
    yield ""
    yield "Latency per operation, median across repetitions:"
    yield ""
    yield from table(
        ["config", "P", "H", "operation", "p50 ms", "p95 ms", "p99 ms"],
        [[CONFIG_ORDER[c], p, h, op, *(round(statistics.median(float(r[k]) for r in rows), 1) for k in ("p50_ms", "p95_ms", "p99_ms"))]
         for (c, p, h, op), rows in sorted(latency.items())],
    )


def autocommit(data, d):
    yield source("ssi_autocommit.json", d)
    yield from table(
        ["variant", "outcomes", "violations"],
        [[v["variant"], ", ".join(f"{k}: {a['status']} after {a['attempts']}" for k, a in v["actors"].items()),
          "; ".join(v["violations"]) or "none"] for v in d["variants"]],
    )


def repro(data, d):
    yield source("repro_before.json", d)
    yield f"Audited commit `{d['audited_commit'][:7]}`."
    yield ""
    yield from table(["reproduction", "bug present"], [[r["test"], "yes" if r["bug_present"] else "no"] for r in d["reproductions"]])
    yield ""
    for name, t in d["tests_that_could_not_fail"].items():
        removed = t.get("decorators_removed", t.get("locks_removed"))
        yield f"- `{name}`: passed unmodified: {t['passed_unmodified']}; with {removed} protections removed: {t['passed_with_them_removed']}."
    check = d["deploy_check_without_secret_key"]
    yield f"- Deploy check without SECRET_KEY: {check['issues']} issues, exit code {check['exit_code']}."
    yield ""
    yield from table(
        ["coverage then", "line %", "branch %", "lines and branches %"],
        [[label, *(d[key][k] for k in ("line_percent", "branch_percent", "lines_and_branches_percent"))]
         for label, key in (("counting tests and migrations", "coverage_counting_tests_and_migrations"),
                            ("application code only", "coverage_app_code_only"))],
    )
    yield ""
    yield from table(
        ["suite then", "tests", "seconds"],
        [[label, d[key]["tests"], d[key]["seconds"]]
         for label, key in (("default password hasher", "suite_default_hasher"), ("MD5 hasher", "suite_md5_hasher"))],
    )
    yield ""
    yield from table(
        ["same mutations on the current tree", "mutation", "killed"],
        [[group, m["mutation"], "yes" if m["killed"] else "**no**"]
         for group, items in d["same_mutations_on_current_tree"].items() for m in items],
    )


def bench(data, directory, prefix=""):
    for path in sorted(data.glob("bench_*.json"), key=lambda p: (len(p.stem), p.stem)):
        d = load(path)
        label = "before the sweep change" if "before" in path.stem else "current"
        yield f"### {d['bounties']} bounties, {label}"
        yield source(prefix + path.name, d)
        major, minor = divmod(d["postgres_version_num"], 10000)
        yield (f"{d['machine']['cpu']}, PostgreSQL {major}.{minor}, {d['repeat']} runs per path, except the sweep: "
               "one pass.")
        yield ""
        yield from table(["path", "median ms", "p95 ms", "queries"],
                         [[r["path"], r["median_ms"], r["p95_ms"], r["queries"]] for r in d["results"]])
        yield ""


def operations(data, directory):
    # ops/: scheduler, backups, email. instance/: timings of the deployed instance.
    found = sorted([*(data / "ops").rglob("*.json"), *(data / "instance").glob("*.json")])
    if not found:
        yield "Not generated yet."
    for path in found:
        name = path.relative_to(data)
        yield f"### {name}"
        yield "```json"
        yield json.dumps(load(path), indent=2)
        yield "```"


# (heading, file or directory that must exist, writer)
SECTIONS = (
    ("This run", "manifest.json", manifest),
    ("Tests", "tests.json", tests),
    ("Coverage", "coverage.json", coverage),
    ("Mutation check", "mutation.json", mutation),
    ("Model-based test", "stateful.json", stateful),
    ("Anomaly matrix", "anomaly_matrix.json", matrix),
    ("Stress harness", "stress/meta.json", lambda data, d: stress_run(data, "stress")),
    ("Stress harness, first run (transactions only at the configured level)", "stress_first_run/meta.json",
     lambda data, d: stress_run(data, "stress_first_run")),
    ("Autocommit under SERIALIZABLE", "ssi_autocommit.json", autocommit),
    ("Audit, before", "repro_before.json", repro),
    ("Benchmarks (laptop, not the production instance)", ".", bench),
    # The same pipeline on other hardware and the production major version, from the report-data workflow.
    # A shared runner is not the production instance either, and these are one run.
    ("GitHub runner, PostgreSQL 17: this run", "runner_pg17/manifest.json",
     lambda data, d: manifest(data, d, "runner_pg17/manifest.json")),
    ("GitHub runner, PostgreSQL 17: anomaly matrix", "runner_pg17/anomaly_matrix.json",
     lambda data, d: matrix(data, d, "runner_pg17/anomaly_matrix.json")),
    ("GitHub runner, PostgreSQL 17: stress harness (shared runner, one run, not production)",
     "runner_pg17/stress/meta.json", lambda data, d: stress_run(data, "runner_pg17/stress")),
    ("GitHub runner, PostgreSQL 17: benchmarks (shared runner, one run, not production)", "runner_pg17",
     lambda data, d: bench(data / "runner_pg17", d, "runner_pg17/")),
    ("Operations", ".", operations),
)


def render(data=DATA):
    data = Path(data)
    lines = [
        "# Numbers",
        "",
        "Generated by `scripts/report_numbers.py`; do not edit. Measurements are from the machine each file names:",
        "laptop figures are laptop figures, not production figures.",
    ]
    for heading, needed, write in SECTIONS:
        lines += ["", f"## {heading}", ""]
        path = data / needed
        if not path.exists():
            lines.append("Not generated yet.")
            continue
        lines += list(write(data, load(path) if path.is_file() else None))
    return "\n".join(lines).rstrip() + "\n"


if __name__ == "__main__":
    directory = Path(sys.argv[1]) if len(sys.argv) > 1 else DATA
    (directory / "numbers.md").write_text(render(directory), encoding="utf-8")
    print(f"Wrote {directory / 'numbers.md'}")
