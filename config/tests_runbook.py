"""The runbook's commands must exist: a launch is a bad time to find a renamed script."""
import re
from pathlib import Path

from django.core.management import get_commands
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parent.parent
RUNBOOK = ROOT / "docs" / "ops" / "launch-runbook.md"
TEXT = RUNBOOK.read_text()


class RunbookTests(SimpleTestCase):
    def test_every_linked_document_exists(self):
        links = re.findall(r"\]\((?!http)([^)#]+)\)", TEXT)
        self.assertGreater(len(links), 2)
        for link in links:
            with self.subTest(link=link):
                self.assertTrue((RUNBOOK.parent / link).exists())

    def test_every_script_make_target_workflow_and_command_exists(self):
        makefile = (ROOT / "Makefile").read_text()
        for script in re.findall(r"scripts/[\w.]+", TEXT):
            with self.subTest(script=script):
                self.assertTrue((ROOT / script).exists())
        for target in re.findall(r"^\s*make ([a-z-]+)", TEXT, re.M):
            with self.subTest(target=target):
                self.assertRegex(makefile, rf"(?m)^{target}:")
        for workflow in re.findall(r"[\w-]+\.yml", TEXT):
            with self.subTest(workflow=workflow):
                self.assertTrue((ROOT / ".github" / "workflows" / workflow).exists())
        for command in re.findall(r"manage\.py (\w+)", TEXT):
            with self.subTest(command=command):
                self.assertIn(command, get_commands())

    def test_every_step_but_the_unbuilt_one_says_how_to_confirm_it(self):
        steps = re.findall(r"^## (\d+)\. .*?(?=^## |\Z)", TEXT, re.M | re.S)
        self.assertEqual(steps, [str(n) for n in range(1, 10)])
        for section in re.findall(r"^(## [1-8]\. .*?)(?=^## |\Z)", TEXT, re.M | re.S):
            with self.subTest(step=section.splitlines()[0]):
                self.assertIn("*Confirm", section)
