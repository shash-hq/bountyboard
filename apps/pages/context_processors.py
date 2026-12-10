from django.conf import settings

from django.utils.functional import SimpleLazyObject

from apps.bounties import inbox
from apps.bounties.policies import can_moderate, can_verify_students


def global_ui_context(request):
    """Exposes global layout cookie and theme constants."""
    layout = request.COOKIES.get("bb_layout", "grid")
    if layout not in ("grid", "list"):
        layout = "grid"

    return {
        "bb_layout": layout,
        "can_moderate": can_moderate(request.user) if hasattr(request, "user") else False,
        "can_verify_students": can_verify_students(request.user) if hasattr(request, "user") else False,
        "DEBUG": settings.DEBUG,
        # Link previews need absolute URLs; they come from SITE_URL, never from the Host header.
        "site_url": settings.SITE_URL.rstrip("/"),
        # The Inbox badge in the tab bar and header. Lazy: the query runs only on pages that print it.
        "nav_unread": SimpleLazyObject(lambda: inbox.unread_count(request.user)) if getattr(request, "user", None) and request.user.is_authenticated else 0,
    }
