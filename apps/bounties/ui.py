"""Presentation constants shared by templates and tests. No behaviour."""
from .models import Category

# The one place the category colours are defined for Python. static/css/tokens.css repeats them as
# --cat-* custom properties (CSS cannot import Python); a test fails if the two ever differ.
CATEGORY_COLORS = {
    Category.TECH: "#B9C7E4",
    Category.DESIGN: "#D9C6E8",
    Category.WRITING: "#EBCB7E",
    Category.ACADEMICS: "#BFD6BC",
    Category.ERRANDS: "#F0C9A6",
    Category.OTHER: "#DCDCD8",
}


# ---- Read-only helpers for the app screens (no state is written here) ----------------------------------

import math  # noqa: E402
from datetime import timedelta  # noqa: E402

from django.core.cache import cache  # noqa: E402
from django.utils import timezone  # noqa: E402

PRICE_HINT_MIN_DONE = 10     # a hint needs at least this many finished tasks in the category
PRICE_HINT_CACHE = 600


def due_label(deadline, now=None):
    """(label, urgent) for a deadline chip: '3 hours left', 'Today, 6 pm', 'Tomorrow', 'Sat, 9 am', '12 Dec'.

    Urgent (under six hours) chips are drawn black, as in the reference board.
    """
    now = now or timezone.now()
    delta = deadline - now
    if delta <= timedelta(0):
        return "Overdue", True
    if delta <= timedelta(hours=1):
        return "Under an hour", True
    if delta <= timedelta(hours=6):
        return f"{math.ceil(delta.total_seconds() / 3600)} hours left", True
    local_now, local = timezone.localtime(now), timezone.localtime(deadline)
    days = (local.date() - local_now.date()).days
    clock = local.strftime("%-I %p").lower() if local.minute == 0 else local.strftime("%-I:%M %p").lower()
    if days <= 0:
        return f"Today, {clock}", False
    if days == 1:
        return "Tomorrow", False
    if days < 7:
        return f"{local.strftime('%a')}, {clock}", False
    return local.strftime("%-d %b"), False


def _percentile(values, q):
    """Linear-interpolated percentile of a sorted list (the same definition as SQL percentile_cont)."""
    k = (len(values) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def price_hints():
    """{category: (low, high)}: the 25th to 75th percentile of rewards on DONE tasks, rounded to ₹10.

    Only for categories with at least PRICE_HINT_MIN_DONE finished tasks; the rest are absent, so the form
    leaves the hint out. Read-only, cached for ten minutes.
    """
    hints = cache.get("price-hints:v1")
    if hints is None:
        from .models import Bounty, BountyStatus

        by_cat = {}
        for category, reward in Bounty.objects.filter(status=BountyStatus.DONE).values_list("category", "reward"):
            by_cat.setdefault(category, []).append(reward)
        hints = {}
        for category, rewards in by_cat.items():
            if len(rewards) >= PRICE_HINT_MIN_DONE:
                rewards.sort()
                lo, hi = (int(round(_percentile(rewards, q) / 10.0)) * 10 for q in (0.25, 0.75))
                hints[category] = (lo, hi)
        cache.set("price-hints:v1", hints, PRICE_HINT_CACHE)
    return hints


def initials(name: str) -> str:
    """Up to two letters for an avatar: 'meera_biotech' -> 'MB', 'Aman Kumar' -> 'AK', 'dev' -> 'DE'."""
    import re

    parts = [p for p in re.split(r"[\s._\-]+", name or "") if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return (parts[0][:2] if parts else "?").upper()


def due_fact(deadline, now=None):
    """'Tomorrow 6 pm', 'Today 5:30 pm', 'Sat 9 am', '12 Dec, 9 am': the Due line on the task page."""
    now = now or timezone.now()
    local_now, local = timezone.localtime(now), timezone.localtime(deadline)
    clock = local.strftime("%-I %p").lower() if local.minute == 0 else local.strftime("%-I:%M %p").lower()
    days = (local.date() - local_now.date()).days
    if days <= 0:
        return f"Today {clock}"
    if days == 1:
        return f"Tomorrow {clock}"
    if days < 7:
        return f"{local.strftime('%a')} {clock}"
    return f"{local.strftime('%-d %b')}, {clock}"
