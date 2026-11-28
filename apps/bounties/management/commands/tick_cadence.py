"""How often /internal/tick really ran, from the TickRun rows. Reads only."""
import json
import math
from datetime import timedelta
from itertools import pairwise
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.bounties.models import TickRun
from apps.bounties.tick import RUN_RETENTION
from scripts.harness.common import git_state

DEFAULT_OUT = Path("docs/report/data/ops/tick_cadence.json")


def spread(values):
    """p50, p95 (nearest rank) and max, or None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = lambda q: ordered[max(math.ceil(len(ordered) * q) - 1, 0)]  # noqa: E731
    return {"p50": rank(0.5), "p95": rank(0.95), "max": ordered[-1]}


def summarise(runs):
    """``runs`` are (started_at, duration_ms, errors) in time order."""
    starts = [started for started, _, _ in runs]
    return {
        "runs": len(runs),
        "runs_with_errors": sum(1 for _, _, errors in runs if errors),
        "first": starts[0].isoformat(),
        "last": starts[-1].isoformat(),
        "hours_covered": round((starts[-1] - starts[0]).total_seconds() / 3600, 2),
        "gap_seconds": spread([round((b - a).total_seconds(), 1) for a, b in pairwise(starts)]),
        "duration_ms": spread([duration for _, duration, _ in runs]),
    }


class Command(BaseCommand):
    help = "Write the gaps between ticks and their durations, overall and per source, as JSON. Read-only."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=3)
        parser.add_argument("--out", type=Path, default=settings.BASE_DIR / DEFAULT_OUT)

    def handle(self, *args, days, out, **options):
        if not 1 <= days <= RUN_RETENTION.days:
            raise CommandError(f"--days must be between 1 and {RUN_RETENTION.days}, how long runs are kept")
        now = timezone.now()
        rows = list(
            TickRun.objects.filter(started_at__gte=now - timedelta(days=days))
            .order_by("started_at", "pk")
            .values_list("started_at", "duration_ms", "errors", "source", "commit")
        )
        if not rows:
            raise CommandError(f"No tick has been recorded in the last {days} day(s).")
        by_source = {}
        for started, duration, errors, source, _ in rows:
            by_source.setdefault(source, []).append((started, duration, errors))
        report = {
            "generated_at": now.isoformat(timespec="seconds"),
            **git_state(),
            "deployed_commits": sorted({commit for *_, commit in rows if commit}),
            "window_days": days,
            "all_sources": summarise([row[:3] for row in rows]),
            "by_source": {source: summarise(runs) for source, runs in sorted(by_source.items())},
        }
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n")
        self.stdout.write(json.dumps(report["by_source"], indent=2))
        self.stdout.write(self.style.SUCCESS(f"Wrote {out}"))
