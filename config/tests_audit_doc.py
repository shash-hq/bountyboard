"""docs/audit/findings.md cites lines at the audited commit, tests on this tree and keys of a data
file. All three must exist."""
import json
import re
import shutil
import subprocess
import unittest
from functools import lru_cache
from pathlib import Path

from django.test import SimpleTestCase

from config.tests_design_doc import resolve

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / "docs" / "audit" / "findings.md").read_text()
DATA = json.loads((ROOT / "docs" / "report" / "data" / "repro_before.json").read_text())
AUDITED = "a514467"


def entries():
    return dict(re.findall(r"^### (P\d-\d+)\n(.*?)(?=^##|\Z)", DOC, re.M | re.S))


def field(body, name):
    match = re.search(rf"\*\*{name}:\*\*(.*?)(?=\n- \*\*|\n\n|\Z)", body, re.S)
    return match[1] if match else ""


@lru_cache
def audited_lines(path):
    result = subprocess.run(["git", "show", f"{AUDITED}:{path}"], cwd=ROOT, capture_output=True, text=True)
    return len(result.stdout.splitlines()) if result.returncode == 0 else None


def is_checkout():
    return bool(shutil.which("git")) and (ROOT / ".git").exists()


class FindingsDocTests(SimpleTestCase):
    def test_every_finding_says_how_it_was_reproduced_fixed_and_guarded(self):
        found = entries()
        self.assertGreater(len(found), 20)
        for name, body in found.items():
            with self.subTest(finding=name):
                for part in ("Evidence", "Reproduced by", "Fixed in", "Regression tests"):
                    self.assertTrue(field(body, part).strip(), part)
        for name in ("P1-1", "P1-2", "P1-3", "P1-4"):
            self.assertRegex(field(found[name], "Class"), r"lost update|write skew")

    def test_every_cited_test_exists(self):
        cited = set(re.findall(r"`((?:apps\.\w+|config)\.tests[\w.]*)`", DOC))
        self.assertGreater(len(cited), 25)
        for dotted in sorted(cited):
            with self.subTest(test=dotted):
                target = resolve(dotted)
                if isinstance(target, type):
                    self.assertTrue(issubclass(target, unittest.TestCase))

    def test_every_reproduction_in_the_data_is_cited_and_every_citation_is_in_the_data(self):
        cited_tests = set(re.findall(r"`((?:RaceRepro|LogicRepro)\.test_\w+)`", DOC))
        self.assertEqual(cited_tests, {r["test"] for r in DATA["reproductions"]})
        for name, body in entries().items():
            for key in re.findall(r"`([a-z_][a-z0-9_]*(?:\.[a-z_A-Z0-9 ]+)*)`", field(body, "Reproduced by")):
                if key == "by hand":
                    continue
                with self.subTest(finding=name, key=key):
                    value = DATA
                    for part in key.split("."):
                        value = value[part]

    # A checkout without the commit (a shallow clone) fails rather than skips, so CI cannot pass this
    # by not checking it. Only a tree with no git at all, such as the container image, skips.
    @unittest.skipUnless(is_checkout(), "needs a git checkout")
    def test_every_evidence_line_exists_at_the_audited_commit(self):
        self.assertIsNotNone(audited_lines("manage.py"), f"{AUDITED} is not in this clone: fetch full history")
        cited = re.findall(r"`([\w./-]+\.\w+|Procfile):(\d+)`", DOC)
        self.assertGreater(len(cited), 30)
        for path, line in cited:
            with self.subTest(evidence=f"{path}:{line}"):
                self.assertIsNotNone(audited_lines(path), "no such file at that commit")
                self.assertTrue(1 <= int(line) <= audited_lines(path))
