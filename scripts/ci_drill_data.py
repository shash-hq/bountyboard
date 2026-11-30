"""A little data made through the services, for the CI backup drill: so the restored copy has history
rows for check_invariants to check. Never run it against a real database."""
import os
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.accounts.testing import create_verified_user  # noqa: E402
from apps.bounties import services  # noqa: E402

# CI is set in many places and DEBUG is always on in dev settings: neither says which database this is.
if os.environ.get("BB_DRILL_DATA") != "1" or settings.DATABASES["default"]["HOST"] not in ("localhost", "127.0.0.1"):
    sys.exit("only for the CI drill database: needs BB_DRILL_DATA=1 and a database on localhost")
poster = create_verified_user("drill_poster", "drill_poster@example.org", campus=True)
worker = create_verified_user("drill_worker", "drill_worker@example.org", campus=True)
bounty = services.create_bounty(poster, title="Backup drill bounty", description="x" * 30, reward=100,
                                deadline=timezone.now() + timedelta(days=2))
claim = services.create_claim(bounty.pk, worker, "I can do this task.")
services.accept_claim(claim.pk, poster)
services.mark_bounty_done(bounty.pk, poster)
