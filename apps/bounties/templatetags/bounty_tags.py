from django import template
from django.utils import timezone

register = template.Library()


@register.filter(name="inr_format")
def inr_format(value):
    """Formats an integer or float with Indian Rupee grouping and symbol (e.g. ₹1,500)."""
    try:
        val = int(value)
        # Indian number formatting logic
        s = str(abs(val))
        if len(s) <= 3:
            res = s
        else:
            last3 = s[-3:]
            rest = s[:-3]
            chunks = []
            while len(rest) > 2:
                chunks.append(rest[-2:])
                rest = rest[:-2]
            if rest:
                chunks.append(rest)
            chunks.reverse()
            res = ",".join(chunks) + "," + last3
        prefix = "-" if val < 0 else ""
        return f"₹{prefix}{res}"
    except (ValueError, TypeError):
        return f"₹{value}"


@register.filter(name="time_left")
def time_left(deadline):
    """Computes a concise, humanized time remaining until deadline."""
    if not deadline:
        return ""
    now = timezone.now()
    if deadline <= now:
        return "Expired"
    diff = deadline - now
    days = diff.days
    hours = diff.seconds // 3600
    minutes = (diff.seconds % 3600) // 60

    if days > 1:
        return f"{days} days left"
    elif days == 1:
        return "1 day left"
    elif hours > 0:
        return f"{hours}h {minutes}m left"
    else:
        return f"{minutes}m left"


@register.simple_tag
def category_color(category):
    """The hex colour of a category (see apps/bounties/ui.py)."""
    from apps.bounties.ui import CATEGORY_COLORS

    return CATEGORY_COLORS.get(category, CATEGORY_COLORS["Other"])


@register.filter
def initials(name):
    from apps.bounties.ui import initials as _initials

    return _initials(str(name))


@register.simple_tag
def due_chip(deadline):
    """The deadline chip's text; its urgency is a second call so templates stay plain."""
    from apps.bounties.ui import due_label

    return due_label(deadline)[0]


@register.simple_tag
def due_urgent(deadline):
    from apps.bounties.ui import due_label

    return due_label(deadline)[1]


@register.filter
def avatar_tone(user_id):
    """One of the six category colours, by id, for an avatar's background."""
    return ["Tech", "Design", "Writing", "Academics", "Errands", "Other"][int(user_id or 0) % 6]


@register.filter
def ago(value):
    """'2h ago', '3d ago', 'just now': a short relative time for a past timestamp."""
    if not value:
        return ""
    seconds = int((timezone.now() - value).total_seconds())
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


@register.simple_tag
def own_pitch(base, step, index):
    """Pitch for a data-own-sound attribute: base + step * (index mod 8), like the landing cards."""
    return int(base) + int(step) * (int(index) % 8)


@register.simple_tag
def price_hint(hints, category):
    """'Design tasks like this usually get ₹300–₹600.' or '' when the category has too few finished tasks."""
    span = (hints or {}).get(str(category))
    if not span:
        return ""
    return f"{category} tasks like this usually get ₹{span[0]:,}–₹{span[1]:,}."


@register.filter
def make_list_csv(value):
    """'100,250' -> ['100', '250'] so a template can loop over a literal list."""
    return str(value).split(",")


@register.filter
def inr_plain(value):
    """'1000' -> '1,000' (Indian grouping, no symbol)."""
    return inr_format(value).lstrip("₹")


@register.filter
def due_fact(deadline):
    from apps.bounties.ui import due_fact as _due_fact

    return _due_fact(deadline)
