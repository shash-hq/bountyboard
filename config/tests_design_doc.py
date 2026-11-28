"""Keeps docs/design.md honest: what it cites must exist, and its transition tables must be the ones
the stateful test enforces."""
import importlib
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from django.test import SimpleTestCase

from apps.bounties.tests_stateful import ALLOWED_BOUNTY_MOVES, ALLOWED_CLAIM_MOVES
from scripts.mutation_check import CONSTRAINT_DROPS, MUTATIONS

ROOT = Path(__file__).resolve().parent.parent
DESIGN = (ROOT / "docs" / "design.md").read_text()
MUTATION_NAMES = {name for name, *_ in MUTATIONS} | {f"constraint {name}" for name, *_ in CONSTRAINT_DROPS}


def section(title):
    """The text under ``### title``, up to the next heading."""
    match = re.search(rf"^### {title}\n(.*?)(?=^#{{2,3}} |\Z)", DESIGN, re.M | re.S)
    assert match, f"docs/design.md has no '### {title}' section"
    return match.group(1)


def resolve(dotted):
    """Import a cited test module, or a class inside one."""
    try:
        return importlib.import_module(dotted)
    except ModuleNotFoundError:
        module, _, name = dotted.rpartition(".")
        return getattr(importlib.import_module(module), name)


class DesignDocTests(SimpleTestCase):
    def test_every_cited_test_exists(self):
        cited = set(re.findall(r"`((?:apps\.\w+|config)\.tests[\w.]*)`", DESIGN))
        self.assertGreater(len(cited), 20, "the citation pattern no longer matches the document")
        for dotted in sorted(cited):
            with self.subTest(test=dotted):
                target = resolve(dotted)
                if isinstance(target, type):
                    self.assertTrue(issubclass(target, unittest.TestCase))

    def test_every_cited_mutation_exists(self):
        cited = set(re.findall(r"`mutation: ([^`]+)`", DESIGN))
        self.assertGreater(len(cited), 20, "the citation pattern no longer matches the document")
        self.assertEqual(sorted(cited - MUTATION_NAMES), [])

    def test_every_invariant_cites_tests_and_says_which_mutations_kill_it(self):
        for number in range(1, 10):
            with self.subTest(invariant=f"I{number}"):
                body = section(f"I{number}")
                self.assertRegex(body, r"\*\*Tests:\*\*\s+`apps\.")
                self.assertRegex(body, r"\*\*Mutations:\*\*\s+(`mutation: |none)")

    def test_transition_tables_match_the_stateful_test(self):
        for title, allowed in (("Bounty", ALLOWED_BOUNTY_MOVES), ("Claim", ALLOWED_CLAIM_MOVES)):
            with self.subTest(model=title):
                table = [line for line in section(title).splitlines() if line.startswith("|")][2:]  # no header
                rows = re.findall(r"^\| ([A-Z]+) \| ([A-Z]+) \|", "\n".join(table), re.M)
                self.assertEqual(len(rows), len(table), "a table row is not in the | STATE | STATE | form")
                self.assertEqual(set(rows), {(str(a), str(b)) for a, b in allowed})

    @unittest.skipUnless(shutil.which("git") and (ROOT / ".git").exists(), "not a git checkout")
    def test_no_tracked_file_points_readers_at_a_private_one(self):
        private = "CLAUDE" + ".local.md"
        listing = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
        allowed = {".gitignore", ".dockerignore"}
        offenders = [
            name for name in listing.stdout.splitlines()
            if name not in allowed and (ROOT / name).is_file() and private.encode() in (ROOT / name).read_bytes()
        ]
        self.assertEqual(offenders, [])
