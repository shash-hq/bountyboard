from django.core.management.base import BaseCommand, CommandError

from apps.bounties import invariants


class Command(BaseCommand):
    help = "Check the invariants of docs/design.md against the database. Read-only; fails on any violation."

    def add_arguments(self, parser):
        parser.add_argument(
            "--state-only",
            action="store_true",
            help="Skip the history checks (I5, I7, I9 at acceptance): for data not written through the services.",
        )

    def handle(self, *args, **options):
        violations = invariants.check(history=not options["state_only"])
        for violation in violations:
            self.stdout.write(str(violation))
        if violations:
            raise CommandError(f"{len(violations)} invariant violation(s)")
        scope = "state" if options["state_only"] else "state and history"
        self.stdout.write(self.style.SUCCESS(f"No invariant violations ({scope})."))
