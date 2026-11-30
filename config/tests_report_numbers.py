"""numbers.md is generated from the data files, so it must be what they generate."""
from django.test import SimpleTestCase

from scripts import report_numbers

NUMBERS = report_numbers.DATA / "numbers.md"


class NumbersTests(SimpleTestCase):
    def test_the_generator_handles_the_committed_data(self):
        text = report_numbers.render()
        self.assertIn("## Anomaly matrix", text)
        self.assertIn("rc_locks", text)

    def test_numbers_md_is_exactly_what_the_data_generates(self):
        self.assertEqual(NUMBERS.read_text(), report_numbers.render(), "run: python scripts/report_numbers.py")

    def test_a_missing_file_is_said_to_be_missing_not_invented(self):
        self.assertIn("Not generated yet.", report_numbers.render(report_numbers.DATA / "does-not-exist"))
