"""The decision records keep the Nygard shape, and what they cite exists."""
import re
from pathlib import Path

from django.test import SimpleTestCase

from config.tests_design_doc import MUTATION_NAMES, resolve

ROOT = Path(__file__).resolve().parent.parent
RECORDS = sorted((ROOT / "docs" / "adr").glob("[0-9]*.md"))


class DecisionRecordTests(SimpleTestCase):
    def test_there_are_nine_numbered_records_of_the_nygard_shape(self):
        self.assertEqual([int(p.name[:4]) for p in RECORDS], list(range(1, 10)))
        for path in RECORDS:
            text = path.read_text()
            with self.subTest(record=path.name):
                self.assertRegex(text, rf"^# {int(path.name[:4])}\. ")
                headings = re.findall(r"^## (.*)$", text, re.M)
                self.assertEqual(headings, ["Status", "Context", "Decision", "Consequences", "Evidence"])

    def test_cited_tests_mutations_and_files_exist(self):
        for path in RECORDS:
            text = path.read_text()
            cited = re.findall(r"`((?:apps\.\w+|config)\.tests[\w.]*)`", text)
            with self.subTest(record=path.name, check="cites a test"):
                self.assertTrue(cited)
            for dotted in cited:
                with self.subTest(record=path.name, test=dotted):
                    resolve(dotted)
            for name in re.findall(r"`mutation: ([^`]+)`", text):
                with self.subTest(record=path.name, mutation=name):
                    self.assertIn(name, MUTATION_NAMES)
            for link in re.findall(r"\]\((?!http)([^)#]+)\)", text):
                with self.subTest(record=path.name, link=link):
                    self.assertTrue((path.parent / link).exists())
