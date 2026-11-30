"""Reproduce the audit's findings on the code it audited (commit a514467), and measure what it said.

    DATABASE_URL=postgres://localhost/bountyboard make repro-before

Creates a temporary git worktree at that commit and a temporary virtualenv from the current lockfile,
runs against PostgreSQL with config.settings.dev, writes docs/report/data/repro_before.json and
removes both. Then shows that the two tests which could not fail at that commit have successors that
do: it runs the matching mutations on the current tree.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import mutation_check  # noqa: E402
from scripts.harness import common  # noqa: E402

AUDITED = "a514467"
OUT = common.ROOT / "docs" / "report" / "data" / "repro_before.json"
DEV = "--settings=config.settings.dev"
APP_OMIT = "*/tests*.py,*/migrations/*,manage.py,config/*"
RATE_LIMIT_TEST = "apps.bounties.tests.RateLimitingVerificationTests.test_rate_limited_views_have_ratelimit_decorators"
RACE_TEST_NAME = "test_double_accept_race_prevented"
# The same two protections on the current tree (names from scripts/mutation_check.py).
CURRENT_MUTATIONS = {
    "rate limits": ["create rate limit", "claim rate limit", "report rate limit", "signup rate limit",
                    "login failure limit"],
    "row lock accept_claim takes first": ["bounty row lock"],
}


class Audited:
    def __init__(self, tree, python, env):
        self.tree, self.python, self.env = tree, python, env

    def run(self, *args, env=None):
        return subprocess.run([str(self.python), *args], cwd=self.tree, env={**self.env, **(env or {})},
                              capture_output=True, text=True, timeout=900)

    def test(self, *labels, settings=DEV):
        result = self.run("manage.py", "test", *labels, settings, "--noinput")
        output = result.stdout + result.stderr
        ran = re.search(r"^Ran (\d+) tests? in ([\d.]+)s", output, re.M)
        if not ran:
            sys.exit(f"no test run for {labels}:\n{output[-3000:]}")
        return {
            "tests": int(ran[1]), "seconds": float(ran[2]),
            # "passed" is unittest's verdict on the tests; the exit code can also reflect a teardown error.
            "passed": bool(re.search(r"^OK\b", output, re.M)),
            "errored": bool(re.search(r"^FAILED \(.*errors=", output, re.M)),
            "exit_code": result.returncode,
            "teardown_could_not_drop_database": "being accessed by other users" in output,
        }

    def edit(self, path, pattern, replacement, flags=0):
        file = self.tree / path
        text, count = re.subn(pattern, replacement, file.read_text(), flags=flags)
        file.write_text(text)
        return count

    def restore(self):
        subprocess.run(["git", "checkout", "--quiet", "--", "."], cwd=self.tree, check=True)


def reproductions(audited):
    source = (common.ROOT / "docs" / "audit" / "test_audit_repro.py").read_text()
    (audited.tree / "apps" / "bounties" / "test_audit_repro.py").write_text(source)
    found, owner = [], None
    for line in source.splitlines():
        if match := re.match(r"class (\w+)\(", line):
            owner = match[1]
        elif match := re.match(r"    def (test_\w+)\(", line):
            result = audited.test(f"apps.bounties.test_audit_repro.{owner}.{match[1]}")
            if result["errored"]:  # an error is neither "bug present" nor "bug absent"
                sys.exit(f"{owner}.{match[1]} raised instead of passing or failing")
            # Each test asserts that its bug exists, so a pass means the bug is there.
            found.append({"test": f"{owner}.{match[1]}", "bug_present": result["passed"]})
    return found


def verdict(audited, label):
    """A test result that is a pass or a failure. An error is neither, and says nothing about whether
    the test can notice the missing protection."""
    result = audited.test(label)
    if result["errored"]:
        sys.exit(f"{label} raised instead of passing or failing")
    return result


def cannot_fail(audited):
    """The two tests that stayed green with the thing they were named for removed."""
    results = {}

    original = verdict(audited, RATE_LIMIT_TEST)
    removed = sum(audited.edit(f"apps/{app}/views.py", r"^@ratelimit\(.*\)\n", "", re.M) for app in ("accounts", "bounties"))
    results["rate_limit_test"] = {
        "test": RATE_LIMIT_TEST, "passed_unmodified": original["passed"], "decorators_removed": removed,
        "passed_with_them_removed": verdict(audited, RATE_LIMIT_TEST)["passed"],
        "exit_code_unmodified": original["exit_code"],
    }
    audited.restore()

    tests = (audited.tree / "apps" / "bounties" / "tests.py").read_text()
    owner = re.findall(r"^class (\w+)\(", tests[: tests.index(f"def {RACE_TEST_NAME}")], re.M)[-1]
    label = f"apps.bounties.tests.{owner}.{RACE_TEST_NAME}"
    original = verdict(audited, label)
    services = audited.tree / "apps" / "bounties" / "services.py"
    text = services.read_text()
    start, end = text.index("def accept_claim("), text.index("def reject_claim(")
    body, removed = re.subn(r"\.select_for_update\(\)", "", text[start:end])
    services.write_text(text[:start] + body + text[end:])
    mutated = verdict(audited, label)
    results["double_accept_test"] = {
        "test": label, "passed_unmodified": original["passed"], "locks_removed": removed,
        "passed_with_them_removed": mutated["passed"],
        "teardown_could_not_drop_database": original["teardown_could_not_drop_database"],
        "exit_code_unmodified": original["exit_code"],
        "exit_code_with_them_removed": mutated["exit_code"],
    }
    audited.restore()
    return results


def coverage_and_speed(audited):
    run = audited.run("-m", "coverage", "run", "--branch", "manage.py", "test", DEV, "--noinput")
    if not re.search(r"^OK\b", run.stderr, re.M):  # exit code aside: teardown fails at this commit
        sys.exit(f"the suite did not pass, so its coverage would be partial:\n{run.stderr[-3000:]}")

    def totals(*omit):
        target = audited.tree / "coverage.json"
        result = audited.run("-m", "coverage", "json", "-o", str(target), *omit)
        if result.returncode:
            sys.exit(result.stdout + result.stderr)
        t = json.loads(target.read_text())["totals"]
        return {
            "line_percent": round(100 * t["covered_lines"] / t["num_statements"], 1),
            "branch_percent": round(100 * t["covered_branches"] / t["num_branches"], 1),
            "lines_and_branches_percent": round(t["percent_covered"], 1),
        }

    everything, app_only = totals(), totals(f"--omit={APP_OMIT}")
    (audited.tree / "config" / "settings" / "repro_md5.py").write_text(
        'from .dev import *  # noqa\nPASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]\n'
    )
    default = audited.test()
    md5 = audited.test(settings="--settings=config.settings.repro_md5")
    keys = ("tests", "seconds", "passed")
    return {
        "coverage_counting_tests_and_migrations": everything,
        "coverage_app_code_only": app_only,
        "coverage_omit_for_app_only": APP_OMIT,
        "suite_default_hasher": {k: default[k] for k in keys},
        "suite_md5_hasher": {k: md5[k] for k in keys},
    }


def deploy_check_without_secret_key(audited):
    result = audited.run(
        "manage.py", "check", "--deploy", "--settings=config.settings.prod",
        env={"ALLOWED_HOSTS": "example.org", "DEBUG": "False"},
    )
    output = result.stdout + result.stderr
    issues = re.search(r"System check identified (no issues|(\d+) issues?)", output)
    return {
        "secret_key_set": False, "exit_code": result.returncode,
        "issues": 0 if issues and issues[1] == "no issues" else int(issues[2]) if issues else None,
    }


def current_mutations():
    """Run the matching mutations on the current tree: each must make its tests fail."""
    known = {name: rest for name, *rest in mutation_check.MUTATIONS}
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "tree"
        common.copy_tree(tree, "rc_locks")
        for group, names in CURRENT_MUTATIONS.items():
            for name in names:
                path, pattern, replacement, labels = known[name]
                if mutation_check.run_tests(tree, labels).returncode:
                    sys.exit(f"{name}: its tests fail before the mutation")
                file = tree / path
                original = file.read_text()
                mutated, count = re.subn(pattern, replacement, original)
                if count != 1:
                    sys.exit(f"{name}: pattern matched {count} times")
                file.write_text(mutated)
                result = mutation_check.run_tests(tree, labels)
                file.write_text(original)
                killed = result.returncode != 0 and bool(re.search(r"^FAILED \(", result.stderr, re.M))
                results.setdefault(group, []).append({"mutation": name, "killed": killed})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=OUT)
    out = parser.parse_args().out
    common.require_postgres()
    state = common.git_state()
    url = urlunsplit(urlsplit(os.environ["DATABASE_URL"])._replace(path=f"/bb_repro_before_{os.getpid()}"))
    env = {k: v for k, v in os.environ.items() if k not in ("DJANGO_SETTINGS_MODULE", "SECRET_KEY")}
    env.update(DATABASE_URL=url, PYTHONDONTWRITEBYTECODE="1")
    with tempfile.TemporaryDirectory() as tmp:
        tree, venv = Path(tmp) / "audited", Path(tmp) / "venv"
        subprocess.run(["git", "worktree", "add", "--quiet", "--detach", str(tree), AUDITED], cwd=common.ROOT, check=True)
        try:
            print("installing the current lockfile into a temporary virtualenv...", flush=True)
            subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
            subprocess.run(
                [str(venv / "bin" / "python"), "-m", "pip", "install", "--quiet", "--require-hashes",
                 "-r", str(common.ROOT / "requirements-dev.lock")], check=True,
            )
            audited = Audited(tree, venv / "bin" / "python", env)
            commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tree, capture_output=True, text=True).stdout.strip()
            report = {
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                **state, "audited_commit": commit, "machine": common.machine(),
                "reproductions": reproductions(audited),
            }
            (tree / "apps" / "bounties" / "test_audit_repro.py").unlink()  # keep it out of the counts below
            report["tests_that_could_not_fail"] = cannot_fail(audited)
            report["deploy_check_without_secret_key"] = deploy_check_without_secret_key(audited)
            report.update(coverage_and_speed(audited))
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=common.ROOT, check=True)
    print("running the matching mutations on the current tree...", flush=True)
    report["same_mutations_on_current_tree"] = current_mutations()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")
    present = sum(r["bug_present"] for r in report["reproductions"])
    print(f"{present} of {len(report['reproductions'])} reproductions show their bug. Wrote {out}")


if __name__ == "__main__":
    main()
