from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from django_ratelimit.decorators import ratelimit

from apps.accounts import campus
from apps.accounts.ratelimits import rate
from config.http import safe_referer

from .forms import BountyForm, ClaimForm, PartyReportForm, ReportForm
from .models import Bounty, BountyStatus, Category, Claim, ClaimStatus, PartyReport, Report
from .exceptions import DomainError
from . import reports
from .ui import price_hints
from .policies import (
    can_moderate,
    can_cancel_after_counterparty_revocation,
    can_view_contact,
    has_staff_badge,
    is_campus_verified,
    can_view_claims,
    can_view_hidden_bounty,
    open_bounty_cap,
)
from .services import (
    SCOPE_FIELDS,
    accept_claim,
    cancel_after_counterparty_revocation,
    cancel_bounty,
    count_live_open_bounties,
    create_bounty,
    create_claim,
    hide_bounty,
    mark_bounty_done,
    open_limit_message,
    reject_claim,
    resolve_report,
    update_bounty_details,
    withdraw_claim,
)


def _hints_json() -> dict:
    """{category: [low, high]} for the post form's price hint (categories with enough finished tasks only)."""
    return {category: list(span) for category, span in price_hints().items()}


def _error_text(e) -> str:
    """Human-readable text for a service error. ``str(ValidationError)`` renders as
    "['...']", so read ``.messages`` instead."""
    messages_ = getattr(e, "messages", None)
    return " ".join(messages_) if messages_ else str(e)


SORT_OPTIONS = [
    ("deadline_soon", "Ending soon"),
    ("newest", "Newest"),
    ("reward_high", "Highest reward"),
    ("reward_low", "Lowest reward"),
]


def _board_url(params, **overrides):
    """The board's query string with some parameters replaced (a value of None drops it)."""
    merged = {k: v for k, v in params.items() if v not in ("", None)}
    for key, value in overrides.items():
        if value in ("", None):
            merged.pop(key, None)
        else:
            merged[key] = value
    merged.pop("page", None)
    return "?" + urlencode(merged) if merged else "?"


def board_view(request):
    """The board: open tasks by default, ending soonest first. Search, category, sort and an open-only switch."""
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    status = request.GET.get("status", "").strip()
    sort = request.GET.get("sort", "").strip()
    if sort not in dict(SORT_OPTIONS):
        sort = "deadline_soon"
    page_number = request.GET.get("page", 1)

    queryset = (
        Bounty.objects.filter(is_hidden=False)
        .select_related("poster")
        .annotate(claim_count=Count("claims"))
    )

    if q:
        queryset = queryset.filter(
            Q(title__icontains=q) | Q(description__icontains=q)
        )

    if category and category in Category.values:
        queryset = queryset.filter(category=category)

    now = timezone.now()
    # "Open only" is the default. status=all lifts it; a single status can still be asked for by URL.
    show_all = status.lower() == "all"
    if status in BountyStatus.values and status != "OPEN":
        queryset = queryset.filter(status=status) if status != "EXPIRED" else queryset.filter(
            Q(status=BountyStatus.EXPIRED) | Q(status=BountyStatus.OPEN, deadline__lte=now)
        )
    elif not show_all:
        # An OPEN row past its deadline is expired, not open: it can't be claimed, so the board must not offer it.
        queryset = queryset.filter(status=BountyStatus.OPEN, deadline__gt=now)

    if sort == "reward_high":
        queryset = queryset.order_by("-reward", "-created_at")
    elif sort == "reward_low":
        queryset = queryset.order_by("reward", "-created_at")
    elif sort == "newest":
        queryset = queryset.order_by("-created_at")
    else:
        # Bounties you can still act on come first, soonest deadline first. Everything else (expired,
        # claimed, done, cancelled) follows: an expired deadline is the *earliest* date, so a plain
        # "ORDER BY deadline" would put dead bounties at the top.
        queryset = queryset.annotate(
            _past=Case(
                When(status=BountyStatus.OPEN, deadline__gt=now, then=Value(0)),
                default=Value(1), output_field=IntegerField(),
            )
        ).order_by("_past", "deadline", "pk")

    paginator = Paginator(queryset, 12)
    page_obj = paginator.get_page(page_number)

    # Who among these posters is campus-verified, and who of those holds the staff role: one query. Display
    # only (the staff badge needs both, as policies.has_staff_badge says).
    verified = set(
        campus.active_verifications().filter(user_id__in={b.poster_id for b in page_obj.object_list}).values_list("user_id", flat=True)
    )
    for b in page_obj.object_list:
        b.poster_verified = b.poster_id in verified
        b.poster_staff = b.poster_verified and b.poster.staff_source is not None

    # Session: last 5 recently viewed bounties
    recent_ids = request.session.get("recently_viewed_bounties", [])
    recent_bounties = []
    if recent_ids:
        bounties_map = {
            b.id: b
            for b in Bounty.objects.filter(id__in=recent_ids, is_hidden=False)
        }
        recent_bounties = [bounties_map[bid] for bid in recent_ids if bid in bounties_map]

    # "38 open, 6 end today" in the header
    tomorrow = (timezone.localtime(now) + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    counts = Bounty.objects.filter(is_hidden=False, status=BountyStatus.OPEN, deadline__gt=now).aggregate(
        total=Count("id"), today=Count("id", filter=Q(deadline__lt=tomorrow)),
    )

    params = {"q": q, "category": category if category in Category.values else "", "status": "all" if show_all else (status if status in BountyStatus.values else ""), "sort": sort if sort != "deadline_soon" else ""}
    chips = [{"label": "All", "value": "", "active": not params["category"], "url": _board_url(params, category=None)}] + [
        {"label": label, "value": value, "active": params["category"] == value, "url": _board_url(params, category=value)}
        for value, label in Category.choices
    ]
    sorts = [{"label": label, "value": value, "active": sort == value, "url": _board_url(params, sort=None if value == "deadline_soon" else value)} for value, label in SORT_OPTIONS]
    context = {
        "page_obj": page_obj,
        "bounties": page_obj.object_list,
        "recent_bounties": recent_bounties,
        "q": q,
        "category": category,
        "status": status,
        "sort": sort,
        "sort_label": dict(SORT_OPTIONS)[sort],
        "open_total": counts["total"],
        "ending_today": counts["today"],
        "show_all": show_all,
        "chips": chips,
        "sorts": sorts,
        "status_switch_url": _board_url(params, status=None if show_all else "all"),
        "hidden_params": [(k, v) for k, v in (("category", params["category"]), ("sort", params["sort"]), ("status", params["status"])) if v],
        "categories": Category.choices,
        "statuses": BountyStatus.choices,
    }
    return render(request, "bounties/board.html", context)


def bounty_detail_view(request, pk, slug):
    """Bounty detail page showing description, deadline, reward, claims, and actions."""
    bounty = get_object_or_404(
        Bounty.objects.select_related("poster", "accepted_claim__claimant"),
        pk=pk,
    )

    # Hidden bounty check: only poster and moderators can view
    if bounty.is_hidden:
        if not can_view_hidden_bounty(request.user, bounty):
            raise Http404("This task has been hidden by moderators.")

    # Track recently viewed in session (last 5, distinct, most recent first)
    recent = request.session.get("recently_viewed_bounties", [])
    if pk in recent:
        recent.remove(pk)
    recent.insert(0, pk)
    request.session["recently_viewed_bounties"] = recent[:5]
    request.session.modified = True

    user_claim = None
    if request.user.is_authenticated:
        user_claim = bounty.claims.filter(claimant=request.user).first()

    # Claims list: poster sees all claims; other users do not see others' claims
    claims = []
    if can_view_claims(request.user, bounty):
        claims = list(bounty.claims.select_related("claimant", "bounty").order_by("-created_at"))
        # One query for who among the claimants is campus-verified (display only: accept_claim
        # re-checks under the locks).
        verified_ids = set(
            campus.active_verifications().filter(user_id__in=[c.claimant_id for c in claims]).values_list("user_id", flat=True)
        )
        for c in claims:
            c.contact_visible = can_view_contact(request.user, c.claimant, bounty)
            c.claimant_verified = c.claimant_id in verified_ids

    claim_form = ClaimForm() if bounty.can_claim(request.user) else None
    report_form = ReportForm() if request.user.is_authenticated and request.user != bounty.poster else None

    # Report the other person: for the two on an accepted pitch only (policies.report_target).
    party = None
    accepted_once = bounty.claims.filter(status__in=[ClaimStatus.ACCEPTED, ClaimStatus.CANCELLED]).select_related("claimant")
    for claim in accepted_once:
        claim.bounty = bounty
    found = reports.reportable_for(request.user, accepted_once)
    if found:
        claim, target = found[bounty.pk]
        party = _party_context(request.user, claim, target)

    context = {
        "party": party,
        "bounty": bounty,
        "claims": claims,
        "pending_count": sum(c.status == ClaimStatus.PENDING for c in claims),
        "user_claim": user_claim,
        "claim_form": claim_form,
        "report_form": report_form,
        "can_edit": bounty.can_edit(request.user),
        "is_poster": request.user == bounty.poster,
        "poster_verified": is_campus_verified(request.user) if request.user == bounty.poster else False,
        "show_poster_contact": can_view_contact(request.user, bounty.poster, bounty),
        "can_cancel_revoked": can_cancel_after_counterparty_revocation(request.user, bounty),
        "poster_staff_badge": has_staff_badge(bounty.poster),
        "poster_is_verified": is_campus_verified(bounty.poster),
        "poster_task_count": Bounty.objects.filter(poster=bounty.poster, is_hidden=False).count(),
        "pitch_count": bounty.claims.count(),
    }
    return render(request, "bounties/detail.html", context)


@login_required
@ratelimit(key="user", rate="10/h", method="POST", block=True)
@require_http_methods(["GET", "POST"])
def bounty_create_view(request):
    """Post a new bounty. Enforces maximum 5 OPEN bounties per user."""
    # Early, non-authoritative check so a user at the cap sees why before filling in the form.
    # create_bounty re-checks under the user lock; this is only for the message.
    cap = open_bounty_cap(request.user)
    if count_live_open_bounties(request.user) >= cap:
        messages.error(request, open_limit_message(request.user, cap))
        return redirect("me")

    if request.method == "POST":
        form = BountyForm(request.POST)
        if form.is_valid():
            try:
                bounty = create_bounty(request.user, **form.cleaned_data)
                messages.success(request, f"“{bounty.title}” is now on the board.")
                return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")
            except DomainError as e:
                form.add_error(None, e.messages[0])
            except ValidationError as e:
                for field, errs in e.message_dict.items():
                    for err in errs:
                        form.add_error(field if field != "__all__" else None, err)
    else:
        form = BountyForm()

    return render(request, "bounties/form.html", {"form": form, "action": "create", "price_hints": _hints_json()})


@login_required
@require_http_methods(["GET", "POST"])
def bounty_edit_view(request, pk):
    """Edit an existing bounty. Allowed only for the poster while OPEN."""
    bounty = get_object_or_404(Bounty, pk=pk)

    if request.user != bounty.poster:
        raise PermissionDenied("You do not have permission to edit this task.")

    if bounty.status != BountyStatus.OPEN or bounty.is_expired:
        messages.error(request, "Only open tasks can be edited.")
        return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")

    has_claims = bounty.claims.exists()
    if request.method == "POST":
        form = BountyForm(request.POST, instance=bounty)
    else:
        form = BountyForm(instance=bounty)
    if has_claims:
        # A disabled input isn't submitted, so Django takes the stored value. A scope field that *was*
        # submitted (the claim arrived after the page loaded) stays enabled, so the service refuses the
        # change out loud instead of the form silently dropping it.
        for name in SCOPE_FIELDS:
            form.fields[name].disabled = request.method != "POST" or name not in request.POST

    if request.method == "POST":
        if form.is_valid():
            # Do not form.save(): that writes the whole (possibly stale) row back.
            # The service locks the bounty, re-checks it is still OPEN and writes only these fields.
            try:
                bounty = update_bounty_details(bounty.pk, request.user, **form.cleaned_data)
            except (DomainError, ValidationError) as e:
                messages.error(request, _error_text(e))
                return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")
            messages.success(request, f"“{bounty.title}” was updated.")
            return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")

    return render(
        request,
        "bounties/form.html",
        {"form": form, "bounty": bounty, "action": "edit", "has_claims": has_claims, "price_hints": _hints_json()},
    )


@require_POST
@login_required
def bounty_done_view(request, pk):
    """Poster marks an in-progress claimed bounty as DONE."""
    try:
        bounty = mark_bounty_done(pk, request.user)
        messages.success(request, f"“{bounty.title}” is marked done. Offline settlement confirmed.")
    except (DomainError, ValidationError) as e:
        messages.error(request, _error_text(e))
    
    bounty = get_object_or_404(Bounty, pk=pk)
    return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")


@require_POST
@login_required
def bounty_cancel_view(request, pk):
    """Poster cancels an OPEN bounty."""
    try:
        bounty = cancel_bounty(pk, request.user)
        messages.info(request, f"“{bounty.title}” has been cancelled.")
    except (DomainError, ValidationError) as e:
        messages.error(request, _error_text(e))

    bounty = get_object_or_404(Bounty, pk=pk)
    return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")


@require_POST
@login_required
def bounty_cancel_revoked_view(request, pk):
    """A party cancels a CLAIMED bounty after the other's verification was revoked."""
    bounty = get_object_or_404(Bounty, pk=pk)
    try:
        cancel_after_counterparty_revocation(pk, request.user)
        messages.info(request, f"“{bounty.title}” has been cancelled.")
    except (DomainError, ValidationError) as e:
        messages.error(request, _error_text(e))
    return redirect(bounty)


@require_POST
@login_required
@ratelimit(key="user", rate="20/h", method="POST", block=True)
def bounty_claim_view(request, pk):
    """Submit a claim on a bounty."""
    bounty = get_object_or_404(Bounty, pk=pk)

    if not bounty.can_claim(request.user):
        messages.error(request, "You can't pitch for this task.")
        return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")

    form = ClaimForm(request.POST)
    if form.is_valid():
        try:
            claim = create_claim(
                bounty.pk,
                request.user,
                message=form.cleaned_data["message"],
            )
            messages.success(
                request,
                f"Your pitch for “{bounty.title}” was sent. If they accept, you'll both see each other's contact details.",
            )
        except (DomainError, ValidationError) as e:
            messages.error(request, _error_text(e))
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)

    return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")


@require_POST
@login_required
def claim_accept_view(request, pk):
    """Accept a pending claim."""
    claim = get_object_or_404(Claim.objects.select_related("bounty"), pk=pk)
    try:
        accept_claim(claim.pk, request.user)
        messages.success(
            request,
            f"You accepted {claim.claimant.display_name}'s pitch. Their contact details are now shown below.",
        )
    except (DomainError, ValidationError) as e:
        messages.error(request, _error_text(e))

    return redirect(f"/bounties/{claim.bounty.pk}/{claim.bounty.slug}/")


@require_POST
@login_required
def claim_reject_view(request, pk):
    """Reject a pending claim."""
    claim = get_object_or_404(Claim.objects.select_related("bounty"), pk=pk)
    try:
        reject_claim(claim.pk, request.user)
        messages.info(request, f"You rejected {claim.claimant.display_name}'s pitch.")
    except (DomainError, ValidationError) as e:
        messages.error(request, _error_text(e))

    return redirect(f"/bounties/{claim.bounty.pk}/{claim.bounty.slug}/")


@require_POST
@login_required
def claim_withdraw_view(request, pk):
    """Claimant withdraws their own pending claim."""
    claim = get_object_or_404(Claim.objects.select_related("bounty"), pk=pk)
    try:
        withdraw_claim(claim.pk, request.user)
        messages.info(request, "Your pitch was withdrawn.")
    except (DomainError, ValidationError) as e:
        messages.error(request, _error_text(e))

    return redirect("/me/")


@require_POST
@login_required
@ratelimit(key="user", rate="10/h", method="POST", block=True)
def bounty_report_view(request, pk):
    """File a report against a bounty."""
    bounty = get_object_or_404(Bounty, pk=pk)
    form = ReportForm(request.POST)
    if form.is_valid():
        report = form.save(commit=False)
        report.bounty = bounty
        report.reporter = request.user
        report.save()
        messages.success(request, "Report filed. Campus moderators will review this listing.")
    else:
        messages.error(request, "Unable to file report. Check the form.")

    return redirect(f"/bounties/{bounty.pk}/{bounty.slug}/")


@login_required
def mod_queue_view(request):
    """Moderator dashboard listing open abuse reports and hidden listings."""
    if not can_moderate(request.user):
        raise PermissionDenied("You do not have moderator permissions.")

    unresolved_reports = (
        Report.objects.filter(resolved=False)
        .select_related("bounty", "reporter", "bounty__poster")
        .order_by("-created_at")
    )
    hidden_bounties = (
        Bounty.objects.filter(is_hidden=True)
        .select_related("poster")
        .annotate(claim_count=Count("claims"))
        .order_by("-updated_at")
    )

    context = {
        "party_reports": reports.queue_for(request.user),
        "unresolved_reports": unresolved_reports,
        "hidden_bounties": hidden_bounties,
    }
    return render(request, "bounties/mod_queue.html", context)


@require_POST
@login_required
def bounty_toggle_hide_view(request, pk):
    """Toggle whether a bounty is hidden from the public board."""
    if not can_moderate(request.user):
        raise PermissionDenied("You do not have moderator permissions.")

    bounty = get_object_or_404(Bounty, pk=pk)
    new_hidden_state = not bounty.is_hidden
    hide_bounty(bounty.pk, request.user, is_hidden=new_hidden_state)

    if new_hidden_state:
        messages.warning(request, f"“{bounty.title}” is hidden from the board.")
    else:
        messages.success(request, f"“{bounty.title}” is back on the board.")

    # Back to the page the moderator came from (mod queue or a bounty page), never off-site.
    return redirect(safe_referer(request, fallback=bounty.get_absolute_url(), path_prefix="/bounties/"))


@require_POST
@login_required
def report_resolve_view(request, pk):
    """Moderator resolves an abuse report, optionally hiding the bounty."""
    if not can_moderate(request.user):
        raise PermissionDenied("You do not have moderator permissions.")

    report = get_object_or_404(Report, pk=pk)
    action = request.POST.get("action", "resolve")
    hide_flag = (action == "hide_and_resolve")

    resolve_report(report.pk, request.user, hide_bounty_flag=hide_flag)

    if hide_flag:
        messages.success(request, f"Report resolved and “{report.bounty.title}” hidden.")
    else:
        messages.success(request, "Report marked as resolved.")

    return redirect("bounties:mod_queue")


def _party_context(user, claim, target, form=None):
    return {
        "claim": claim,
        "target": target,
        "report": PartyReport.objects.filter(claim=claim, reporter=user).first(),
        "form": form or PartyReportForm(),
    }


@login_required
@require_http_methods(["GET", "POST"])
@ratelimit(key="user", rate=rate("party_report_per_user"), method="POST", block=True)
def party_report_view(request, pk):
    """Report the other person on a task. 404 for anyone who may not, exactly as for no such pitch."""
    try:
        claim, target = reports.reportable(request.user, pk)
        form = PartyReportForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            try:
                reports.file_report(claim.pk, request.user, form.cleaned_data["reason"], form.cleaned_data["note"])
                messages.success(request, "Your report was sent. A moderator will review it.")
            except DomainError as e:
                messages.error(request, _error_text(e))
            return redirect(claim.bounty.get_absolute_url())
    except reports.NotReportable:
        raise Http404("Not found.")
    return render(request, "bounties/party_report.html", {"party": _party_context(request.user, claim, target, form), "bounty": claim.bounty})


@require_POST
@login_required
def party_report_resolve_view(request, pk):
    """A moderator's decision on a report about a person."""
    if not can_moderate(request.user):
        raise PermissionDenied("You do not have moderator permissions.")
    outcome = request.POST.get("outcome", "")
    try:
        reports.resolve_report(pk, request.user.pk, outcome, request.POST.get("note", ""))
    except DomainError as e:  # accounts errors (nothing to revoke) share this base
        messages.error(request, _error_text(e))
    else:
        done = {"DISMISSED": "Report dismissed.", "WARNED": "Warning sent.", "REVOKED": "Campus verification revoked."}
        messages.success(request, done[outcome])
    return redirect("bounties:mod_queue")
