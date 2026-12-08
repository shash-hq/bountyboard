"""EVIDENCE.md is generated, and everything it cites exists."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from django.test import SimpleTestCase

from config.tests_design_doc import MUTATION_NAMES, resolve
from scripts import report_evidence

ROOT = Path(__file__).resolve().parent.parent
ROWS = [entry for _, rows in report_evidence.SECTIONS for entry in rows]


class EvidenceTests(SimpleTestCase):
    def test_the_committed_file_is_what_the_data_generates(self):
        self.assertEqual(report_evidence.OUT.read_text(), report_evidence.render(),
                         "run: python scripts/report_evidence.py")

    def test_there_is_one_table_for_each_report_section(self):
        self.assertEqual([title.split(".")[0] for title, _ in report_evidence.SECTIONS], ["1", "2", "3", "4", "5"])

    def test_every_cited_test_and_mutation_exists(self):
        for entry in ROWS:
            for item in entry["backing"]:
                with self.subTest(claim=entry["claim"], backing=item):
                    if item.startswith("mutation: "):
                        self.assertIn(item.removeprefix("mutation: "), MUTATION_NAMES)
                    else:
                        target = resolve(item)
                        cases = [target] if isinstance(target, type) else vars(target).values()
                        self.assertTrue(
                            any(isinstance(c, type) and issubclass(c, unittest.TestCase) for c in cases),
                            "not a test case or a module of them",
                        )

    def test_every_row_is_ready_or_names_the_step_it_waits_for(self):
        runbook = (ROOT / "docs" / "ops" / "launch-runbook.md").read_text()
        for entry in ROWS:
            with self.subTest(claim=entry["claim"]):
                status, commit = report_evidence.status_and_commit(entry)
                if status == "ready":
                    self.assertRegex(commit, r"^[0-9a-f]{7}")
                else:
                    self.assertRegex(status, r"^waiting on Part C step [4-8]$")
                    self.assertIn(f"\n## {status.rsplit(' ', 1)[1]}. ", runbook)

    def test_a_file_of_sends_is_cited_at_the_commits_that_sent_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "email.json").write_text(json.dumps(
                {"sends": [{"git_sha": "b" * 40}, {"git_sha": "a" * 40}, {"git_sha": "b" * 40}], "placement": {}}))
            entry = report_evidence.row("x", ["email.json: placement"], "c", [])
            self.assertEqual(report_evidence.status_and_commit(entry, Path(tmp)), ("ready", "aaaaaaa, bbbbbbb"))

    def test_a_missing_file_without_a_step_is_an_error_not_a_ready_row(self):
        with self.assertRaisesRegex(ValueError, "missing evidence"):
            report_evidence.status_and_commit(report_evidence.row("x", ["nope.json: key"], "c", []))

    def test_make_targets_in_the_commands_exist(self):
        makefile = (ROOT / "Makefile").read_text()
        for entry in ROWS:
            for target in re.findall(r"make ([a-z-]+)", entry["command"]):
                with self.subTest(command=entry["command"]):
                    self.assertRegex(makefile, rf"(?m)^{target}:")
