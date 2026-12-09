"""What the public landing page may know about the board, and nothing more.

The board is for signed-in users only, so this module reads three columns of open tasks (category,
reward, deadline) and turns the deadline into a coarse label. It never selects a title, description,
poster, claimant or id: they are not in the query, so they cannot reach the template, the JSON
payload or the cache.
"""
import math
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils import timezone

from apps.bounties.models import Bounty, BountyStatus

CACHE_KEY = "landing:context:v1"
CACHE_SECONDS = 60
BLOCK_LIMIT = 60      # the 10 by 6 grid
NOTICE_LIMIT = 8      # floating background notices
NOTICE_MIN_OPEN = 3   # below this the background shows none

WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine"}


def apnumber(n: int) -> str:
    """Associated Press style: one to nine are words, the rest stay digits."""
    return WORDS.get(n, str(n))


def inr(n: int) -> str:
    """Indian digit grouping: 10,000 and 1,50,000."""
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def reward_range():
    """The ₹ range, read from the model's own validators so the page can never disagree with the form."""
    field = Bounty._meta.get_field("reward")
    lo = next(v.limit_value for v in field._validators if isinstance(v, MinValueValidator))
    hi = next(v.limit_value for v in field._validators if isinstance(v, MaxValueValidator))
    return lo, hi


def coarse_deadline(deadline, now) -> str:
    """"3 hours left", "today", "tonight", "tomorrow", "in 2 days", "this week" or "over a week".

    Deliberately blunt: enough to feel the board is alive, too little to find the task.
    """
    delta = deadline - now
    if delta <= timedelta(hours=1):
        return "under an hour left"
    if delta <= timedelta(hours=6):
        return f"{math.ceil(delta.total_seconds() / 3600)} hours left"
    local_now, local_dl = timezone.localtime(now), timezone.localtime(deadline)
    days = (local_dl.date() - local_now.date()).days
    if days <= 0:
        return "tonight" if local_dl.hour >= 17 else "today"
    if days == 1:
        return "tomorrow"
    if days == 2:
        return "in 2 days"
    if days <= 7:
        return "this week"
    return "over a week"


def open_tasks(now):
    """Open means: status OPEN, not hidden, deadline in the future."""
    return Bounty.objects.filter(status=BountyStatus.OPEN, is_hidden=False, deadline__gt=now)


def build_context(now=None):
    now = now or timezone.now()
    qs = open_tasks(now)
    open_count = qs.count()
    rows = list(qs.order_by("-created_at").values_list("category", "reward", "deadline")[:BLOCK_LIMIT])
    show_board = open_count >= settings.LANDING_BOARD_MIN_OPEN
    lo, hi = reward_range()
    payload = {
        "tasks": [{"c": c, "r": r, "d": coarse_deadline(d, now)} for c, r, d in rows] if show_board else [],
        "notices": [{"c": c, "r": r} for c, r, _ in rows[:NOTICE_LIMIT]] if open_count >= NOTICE_MIN_OPEN else [],
    }
    cap = settings.OPEN_BOUNTY_CAP_CAMPUS_VERIFIED
    return {
        "open_count": open_count,
        "show_board": show_board,
        "reward_min": inr(lo),
        "reward_max": inr(hi),
        "cap_word": apnumber(cap),
        "cap_chips": range(min(cap, 9)),
        "payload": payload,
    }


def landing_context():
    """The whole context, cached for 60 seconds so a busy front page costs two queries a minute."""
    ctx = cache.get(CACHE_KEY)
    if ctx is None:
        ctx = build_context()
        cache.set(CACHE_KEY, ctx, CACHE_SECONDS)
    return ctx
