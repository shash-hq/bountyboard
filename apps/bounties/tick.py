"""POST /internal/tick: the scheduler's single entry point.

A GitHub Actions cron calls it every ~10 minutes (the free web tier has no workers or cron, and
sleeps when idle, so the call also wakes it). Each call, in order: closes overdue bounties, closes lapsed campus
verifications and queues renewal reminders, drains the email outbox, then deletes a batch of abandoned
unverified accounts. All are idempotent and safe to run concurrently, so an overlapping or repeated call
does no harm. Each call is recorded, best effort, in a TickRun row. Running queries also keeps the free database from pausing.

Authentication is a shared secret in ``X-Tick-Secret``, compared in constant time. With no secret
configured the endpoint does not exist (404): it fails closed.
"""
import hmac
import logging
import os
import re
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from apps.accounts import expiry
from apps.accounts.services import purge_stale_unverified

from . import outbox, reports, services
from .models import TickRun

logger = logging.getLogger(__name__)

TICK_BUDGET_SECONDS = 20  # leave headroom under the caller's timeout on a 0.1-CPU instance
PURGE_PER_TICK = 25
PURGE_BUDGET_SECONDS = 5
RUN_RETENTION = timedelta(days=30)
SOURCE = re.compile(r"[a-z0-9_-]{1,32}")


def _record(request, started_at, started, result):
    """Write the TickRun row and prune old ones. Never fails the tick: the work is already done."""
    source = request.headers.get("X-Tick-Source", "").lower()
    try:
        TickRun.objects.create(
            started_at=started_at,
            duration_ms=round((time.monotonic() - started) * 1000),
            source=source if SOURCE.fullmatch(source) else "unknown",
            commit=os.environ.get("RENDER_GIT_COMMIT", "")[:40],
            counts={k: v for k, v in result.items() if not k.endswith("_error")},
            errors=sorted(k.removesuffix("_error") for k in result if k.endswith("_error")),
        )
    except Exception:  # noqa: BLE001
        logger.exception("tick: could not record the run")
    try:
        TickRun.objects.filter(started_at__lt=started_at - RUN_RETENTION).delete()
    except Exception:  # noqa: BLE001
        logger.exception("tick: could not prune old runs")


@login_not_required
@csrf_exempt
@never_cache
@require_POST
@ratelimit(key="ip", rate="30/m", method="POST", block=True)
def tick_view(request):
    secret = settings.TICK_SECRET
    if not secret:
        raise Http404("not found")
    supplied = request.headers.get("X-Tick-Secret", "")
    if not hmac.compare_digest(supplied.encode(), secret.encode()):
        return JsonResponse({"error": "forbidden"}, status=403)

    started_at, started = timezone.now(), time.monotonic()
    result = {}
    try:
        result["expired"] = services.sweep_expired()
    except Exception:  # noqa: BLE001 - one half failing must not skip the other
        logger.exception("tick: expiry sweep failed")
        result["expired_error"] = True
    try:
        result["verifications"] = expiry.sweep_verifications()
    except Exception:  # noqa: BLE001
        logger.exception("tick: verification sweep failed")
        result["verifications_error"] = True
    try:
        result["outbox"] = outbox.drain(max_seconds=TICK_BUDGET_SECONDS)
    except Exception:  # noqa: BLE001
        logger.exception("tick: outbox drain failed")
        result["outbox_error"] = True
    try:  # last: housekeeping must never delay email
        result["purged"] = purge_stale_unverified(limit=PURGE_PER_TICK, max_seconds=PURGE_BUDGET_SECONDS)
    except Exception:  # noqa: BLE001
        logger.exception("tick: unverified-account purge failed")
        result["purged_error"] = True
    try:  # once a day is plenty for a year-long retention
        if not TickRun.objects.filter(started_at__gt=started_at - timedelta(hours=24), counts__has_key="reports_purged").exists():
            result["reports_purged"] = reports.purge_resolved()
    except Exception:  # noqa: BLE001
        logger.exception("tick: report purge failed")
        result["reports_purged_error"] = True
    _record(request, started_at, started, result)
    return JsonResponse(result, status=500 if any(k.endswith("_error") for k in result) else 200)
