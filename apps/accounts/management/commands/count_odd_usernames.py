"""How many existing usernames would be refused at signup today. Prints a number and nothing else."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from apps.accounts.usernames import follows_the_rule


class Command(BaseCommand):
    help = (
        "Count existing usernames that don't match the signup rule (docs: apps/accounts/usernames.py). "
        "Read-only; no names are printed. Deleted accounts, whose names are placeholders, are skipped."
    )

    def handle(self, *args, **options):
        with transaction.atomic():
            if connection.vendor == "postgresql" and not connection.savepoint_ids:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION READ ONLY")  # the database enforces it
            names = get_user_model().objects.filter(deleted_at__isnull=True).values_list("username", flat=True)
            self.stdout.write(str(sum(not follows_the_rule(name) for name in names.iterator())))
