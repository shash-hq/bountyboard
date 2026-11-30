"""The pieces of the backup and restore drill that can be checked without a server or a key."""
from django.test import SimpleTestCase

from scripts.backup_prune import KEEP, to_delete
from scripts.restore_drill import require_local, verdict


class PruneTests(SimpleTestCase):
    def tags(self, count):
        return [f"backup-202612{day:02d}T201700Z" for day in range(1, count + 1)]

    def test_only_the_oldest_beyond_the_retention_are_deleted(self):
        self.assertEqual(KEEP, 14)
        self.assertEqual(to_delete(self.tags(14)), [])
        self.assertEqual(sorted(to_delete(self.tags(16))), self.tags(2))

    def test_other_releases_are_left_alone(self):
        # A hand-made tag neither takes a retention slot nor gets deleted.
        self.assertEqual(to_delete(["v1.0", "backup-manual", "backup-zzz", *self.tags(15)]), self.tags(1))


class RestoreTargetTests(SimpleTestCase):
    def test_only_a_server_on_this_machine_is_accepted(self):
        for url in ("postgres://localhost/postgres", "postgres://u:p@127.0.0.1:5434/x", "postgres:///postgres"):
            require_local(url)
        for url in (
            "postgres://db.example.com/postgres",
            "postgres://u:p@aws-0-x.pooler.supabase.com:5432/postgres",
            "postgres://localhost/postgres?host=db.example.com",
            "postgres://localhost/postgres?hostaddr=203.0.113.5",
            "host=db.example.com dbname=postgres",
            "dbname=postgres",
        ):
            with self.subTest(url=url), self.assertRaises(SystemExit):
                require_local(url)

    def test_the_verdict_names_the_first_thing_that_failed(self):
        self.assertEqual(verdict(True, True, True), "ok")
        self.assertEqual(verdict(False, False, False), "restore failed")
        self.assertEqual(verdict(True, False, True), "unapplied migrations")
        self.assertEqual(verdict(True, True, False), "invariant violations")
