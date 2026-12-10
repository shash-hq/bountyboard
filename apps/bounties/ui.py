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


# Sentence-case words for stored choice values whose model labels are Title Case or jargon. The labels
# live in migrations, so they are replaced where they are shown instead.
REPORT_REASON_LABELS = {
    "ACADEMIC_DISHONESTY": "Academic dishonesty",
    "SCAM": "Scam or fake task",
    "HARASSMENT": "Harassment or offensive",
    "COMMERCIAL_SPAM": "Commercial spam",
    "OTHER": "Other",
}
LABELS = REPORT_REASON_LABELS | {
    "ALLOWLIST": "On the staff address list",
    "MODERATOR": "Granted by a moderator",
    "VERIFIED": "Verified",
    "REVOKED": "Revoked",
    "IDENTITY_RELEASED": "Identity released",
    "STAFF_GRANTED": "Staff role granted",
    "STAFF_REVOKED": "Staff role removed",
    "CONTACT_VIEWED": "Contact viewed",
    "CARD_NAME_VIEWED": "Card name viewed",
    "REG_NO_LOOKUP": "Registration number lookup",
}


# ---- Read-only helpers for the app screens (no state is written here) ----------------------------------

import math  # noqa: E402
from datetime import timedelta  # noqa: E402

from django.core.cache import cache  # noqa: E402
from django.utils import timezone  # noqa: E402

PRICE_HINT_MIN_DONE = 10     # a hint needs at least this many finished tasks in the category
PRICE_HINT_CACHE = 600


# ---- Dates and times: the one format, used through the `when` template filter -------------------------

def clock(value):
    """'4:59 pm', '6 pm': lowercase, no dots, ':00' dropped."""
    local = timezone.localtime(value)
    return local.strftime("%-I %p" if local.minute == 0 else "%-I:%M %p").lower()


def day(value, now=None):
    """'13 Dec'; the year is added only when it is not this year ('13 Dec 2027')."""
    local = timezone.localtime(value)
    this_year = timezone.localtime(now or timezone.now()).year
    return local.strftime("%-d %b" if local.year == this_year else "%-d %b %Y")


def month(value):
    """'Dec 2026'."""
    return timezone.localtime(value).strftime("%b %Y")


def day_time(value, now=None):
    """'13 Dec, 4:59 pm': for records and emails, which are read later."""
    return f"{day(value, now)}, {clock(value)}"


def when(value, now=None):
    """Relative to now.

    Ahead: 'Today 3 pm', 'Tonight 9 pm' (from 5 pm), 'Tomorrow 4:59 pm', 'Fri, 2:59 pm', '13 Dec'.
    Past: 'just now', '5m ago', '2h ago', '3d ago', then the date.
    """
    now = now or timezone.now()
    seconds = int((now - value).total_seconds())
    if seconds >= 0:
        if seconds < 90:
            return "just now"
        if seconds < 3600:
            return f"{seconds // 60}m ago"
        if seconds < 86400:
            return f"{seconds // 3600}h ago"
        if seconds < 7 * 86400:
            return f"{seconds // 86400}d ago"
        return day(value, now)
    local = timezone.localtime(value)
    days = (local.date() - timezone.localtime(now).date()).days
    if days <= 0:
        return f"{'Tonight' if local.hour >= 17 else 'Today'} {clock(value)}"
    if days == 1:
        return f"Tomorrow {clock(value)}"
    if days < 7:
        return f"{local.strftime('%a')}, {clock(value)}"
    return day(value, now)


def due_label(deadline, now=None):
    """(label, urgent) for a card's deadline chip.

    Under 12 hours it counts down ('3 hours left', '40 min left') and is drawn black. Later it reads as
    `when` does: 'Tonight 9 pm', 'Tomorrow 4:59 pm', 'Fri, 2:59 pm', '20 Dec'. The countdown rounds
    down, so it never promises more time than there is.
    """
    now = now or timezone.now()
    seconds = (deadline - now).total_seconds()
    if seconds <= 0:
        return when(deadline, now), True
    if seconds >= 12 * 3600:
        return when(deadline, now), False
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))} min left", True
    hours = int(seconds // 3600)
    return f"{hours} hour{'s' if hours > 1 else ''} left", True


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
