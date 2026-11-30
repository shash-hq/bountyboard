"""numbers.md is generated from the data files, so it must be what they generate."""
from django.test import SimpleTestCase

from scripts import report_numbers

NUMBERS = report_numbers.DATA / "numbers.md"


class NumbersTests(SimpleTestCase):
    def test_the_generator_handles_the_committed_data(self):
        text = report_numbers.render()
        self.assertIn("| scenario | paused first | rc_locks |", text)

    def test_numbers_md_is_exactly_what_the_data_generates(self):
        self.assertEqual(NUMBERS.read_text(), report_numbers.render(), "run: python scripts/report_numbers.py")

    def test_a_missing_file_is_said_to_be_missing_not_invented(self):
        text = report_numbers.render(report_numbers.DATA / "does-not-exist")
        self.assertIn("## Anomaly matrix\n\nNot generated yet.", text)
        self.assertNotIn("|---|", text)

    def test_only_operational_data_may_still_be_missing(self):
        """A measurement that vanished would otherwise become a quiet placeholder."""
        missing = [
            part.split("\n")[0] for part in report_numbers.render().split("\n## ")[1:] if "Not generated yet." in part
        ]
        self.assertLessEqual(set(missing), {"Operations"})
        # Benchmarks are a set of files, so their absence leaves an empty section, not the placeholder.
        text = report_numbers.render()
        for size in ("1000", "10000"):
            self.assertRegex(text, rf"### {size} bounties, current\nSource: `bench_{size}\.json`")
