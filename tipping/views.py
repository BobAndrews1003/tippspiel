from __future__ import annotations

from collections import Counter, defaultdict
from urllib.parse import urlencode, urlsplit

from typing import Optional

from allauth.account.models import EmailAddress

from .bonus_scoring import (
    get_bonus_lock_time,
)

from django.conf import settings
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth import logout
from django.db.models import Case, F, IntegerField, OuterRef, Subquery, When, Window
from django.db.models import CharField, Q, Value
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.db.models.functions import Cast, Coalesce, Concat, Lower, NullIf, Rank
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from django.views.decorators.cache import never_cache
from django.urls import Resolver404, resolve, reverse
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import (
    BonusPredictionForm,
    DeleteAccountForm,
    GroupBrandingForm,
    GroupCreateForm,
    GroupScoringSettingsForm,
    GroupSettingsForm,
    NextSeasonForm,
    TipReminderSettingsForm,
)
from .advanced_stats import build_advanced_group_stats
from .group_branding import (
    branding_style_from_object,
    branding_style_from_query,
    get_visible_group_branding,
    render_group_branding_css,
)
from .group_plans import (
    get_group_plan_catalog,
    group_has_entitlement,
    group_member_limit,
)
from .group_scoring import (
    ensure_group_scoring_settings,
    scoring_values_for_group,
)
from .group_seasons import has_unfinished_fixtures, start_next_season
from .membership_processing import (
    rebuild_group_after_membership_change,
)
from .live_scoring import (
    build_live_matchday_snapshot,
)
from .signal_control import (
    suppress_read_model_delete_signals,
)

from .models import (
    BonusPrediction,
    Group,
    GroupBranding,
    GroupMembership,
    GroupScoringSettings,
    GroupStanding,
    Match,
    MatchdayScore,
    MAX_GOALS,
    Prediction,
    Tournament,
    UserProfile,
)

from .scoring import prediction_score_category
from .tournament_stages import (
    build_matchday_metadata,
    stage_label_for_match,
)

User = get_user_model()

GROUP_PAGE_SIZE = 50

MAX_DATABASE_ID = 9_223_372_036_854_775_807


@require_safe
def public_home(request):
    """Öffentliche Startseite; angemeldete Nutzer gehen zum Dashboard."""

    if request.user.is_authenticated:
        return redirect("dashboard")

    return render(
        request,
        "tipping/public_home.html",
    )


@require_safe
def help_page(request):
    """Öffentliche Hilfe für Interessierte und aktive Teilnehmer."""

    return render(
        request,
        "tipping/help.html",
    )


@require_safe
def group_plans(request):
    """Noch nicht kaufbare Tarifvorschau für die Produktvalidierung."""

    if not settings.GROUP_PLANS_ENABLED:
        raise Http404

    return render(
        request,
        "tipping/group_plans.html",
        {
            "plans": get_group_plan_catalog(),
            "plan_limits_enabled": (
                settings.GROUP_PLAN_LIMITS_ENABLED
            ),
        },
    )


@login_required
@require_safe
def advanced_group_stats(
    request: HttpRequest,
    group_id: int,
):
    membership = get_object_or_404(
        GroupMembership.objects
        .select_related(
            "group__tournament",
            "group__branding",
        ),
        group_id=group_id,
        user=request.user,
    )
    group = membership.group
    group_branding = get_visible_group_branding(group)

    if not group_has_entitlement(
        group,
        "advanced_stats",
    ):
        raise Http404

    active_section = request.GET.get(
        "section",
        "overview",
    )

    if active_section not in {
        "overview",
        "compare",
        "participation",
    }:
        active_section = "overview"

    stats_context = build_advanced_group_stats(
        group=group,
        viewer_user_id=request.user.id,
        requested_player_a_id=(
            _parse_positive_database_id(
                request.GET.get("player_a")
            )
        ),
        requested_player_b_id=(
            _parse_positive_database_id(
                request.GET.get("player_b")
            )
        ),
    )

    return render(
        request,
        "tipping/advanced_group_stats.html",
        {
            "group": group,
            "group_branding": group_branding,
            "advanced_group_stats_available": True,
            "active_section": active_section,
            **stats_context,
        },
    )


def _legal_page_context() -> dict:
    return {
        "legal_pages_have_placeholders": (
            settings.LEGAL_PAGES_HAVE_PLACEHOLDERS
        ),
        "legal_last_updated": (
            settings.LEGAL_PAGES_LAST_UPDATED
        ),
        "legal_operator_name": (
            settings.LEGAL_OPERATOR_NAME
        ),
        "legal_operator_address": (
            settings.LEGAL_OPERATOR_ADDRESS
        ),
        "legal_operator_phone": (
            settings.LEGAL_OPERATOR_PHONE
        ),
        "legal_contact_email": (
            settings.LEGAL_CONTACT_EMAIL
        ),
        "legal_hosting_region": (
            settings.LEGAL_HOSTING_REGION
        ),
        "legal_commercial_model": (
            settings.LEGAL_COMMERCIAL_MODEL
        ),
        "legal_match_exception_rule": (
            settings.LEGAL_MATCH_EXCEPTION_RULE
        ),
    }


def _render_legal_page(
    request,
    template_name: str,
):
    if not settings.LEGAL_PAGES_ENABLED:
        raise Http404

    return render(
        request,
        template_name,
        _legal_page_context(),
    )


@require_safe
def privacy_policy(request):
    return _render_legal_page(
        request,
        "tipping/legal/privacy_policy.html",
    )


@require_safe
def terms_of_use(request):
    return _render_legal_page(
        request,
        "tipping/legal/terms_of_use.html",
    )


@require_safe
def legal_contact(request):
    return _render_legal_page(
        request,
        "tipping/legal/contact.html",
    )


@require_safe
def rules(request):
    """
    Zeigt die aktuell gültigen Spielregeln.

    Die Seite ist bewusst ohne Anmeldung erreichbar, damit
    Interessierte die Regeln vor der Registrierung lesen können.
    """

    scoring_group = None

    if request.user.is_authenticated:
        membership = _require_active_membership(
            request
        )

        if membership is not None:
            scoring_group = membership.group

    return render(
        request,
        "tipping/rules.html",
        {
            "scoring_group": scoring_group,
            "scoring_values": (
                scoring_values_for_group(
                    scoring_group
                )
            ),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def notification_settings(request):
    profile, _ = UserProfile.objects.get_or_create(
        user=request.user,
    )

    if request.method == "POST":
        form = TipReminderSettingsForm(
            request.POST,
            instance=profile,
        )

        if form.is_valid():
            form.save()

            messages.success(
                request,
                (
                    "La configuración de recordatorios "
                    "se guardó correctamente."
                ),
            )

            return redirect(
                "notification_settings"
            )

    else:
        form = TipReminderSettingsForm(
            instance=profile,
        )

    return render(
        request,
        "tipping/notification_settings.html",
        {
            "form": form,
            "profile": profile,
            "reminder_lead_hours": (
                settings.TIP_REMINDER_LEAD_HOURS
            ),
            "verified_email_address": (
                EmailAddress.objects
                .filter(
                    user=request.user,
                    verified=True,
                )
                .order_by(
                    "-primary",
                    "id",
                )
                .first()
            ),
        },
    )


def _parse_positive_database_id(value):
    """
    Akzeptiert ausschließlich positive ASCII-Dezimalzahlen,
    die in ein Django BigAutoField passen.

    Ungültige, extrem lange oder übergroße Werte werden als
    None zurückgegeben, statt später einen 500-Fehler auszulösen.
    """
    if value is None:
        return None

    value = str(value).strip()

    if (
        not value
        or len(value) > 19
        or not value.isascii()
        or not value.isdecimal()
    ):
        return None

    parsed = int(value)

    if (
        parsed <= 0
        or parsed > MAX_DATABASE_ID
    ):
        return None

    return parsed


def _is_group_owner(
    *,
    group: Group,
    membership: GroupMembership | None,
) -> bool:
    """Prüft regulären und älteren, noch owner-losen Gruppenbesitz."""

    if membership is None:
        return False

    return (
        group.owner_id == membership.user_id
        or (
            group.owner_id is None
            and membership.is_creator
        )
    )


def _is_group_co_admin(
    *,
    group: Group,
    membership: GroupMembership | None,
) -> bool:
    """Co-Admin-Rechte gelten nur bei aktivem Plus- oder Club-Plan."""

    return bool(
        membership is not None
        and membership.is_active
        and membership.is_co_admin
        and group_has_entitlement(
            group,
            "co_admins",
        )
    )


def _can_manage_group(
    *,
    group: Group,
    membership: GroupMembership | None,
) -> bool:
    return (
        _is_group_owner(
            group=group,
            membership=membership,
        )
        or _is_group_co_admin(
            group=group,
            membership=membership,
        )
    )


# ---------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------

def _outcome(h: int, a: int) -> int:
    """1=Heimsieg, 0=Remis, -1=Auswärtssieg"""
    return (h > a) - (h < a)


def _prediction_points(
    match,
    prediction,
):
    if prediction is None:
        return None

    if (
        match.home_score is None
        or match.away_score is None
    ):
        return None

    return prediction.points




# ---------------------------------------------------------------------
# Membership / Matchday helpers
# ---------------------------------------------------------------------



def _require_active_membership(request) -> Optional[GroupMembership]:
    """
    Liefert die aktive GroupMembership (aus request.session["active_group_id"]).
    - Wenn active_group_id fehlt: nimmt die erste Membership des Users und setzt die Session.
    - Wenn active_group_id gesetzt aber ungültig/nicht Mitglied: repariert auf erste Membership.
    - Wenn User in keiner Gruppe ist: None zurück (View soll dann redirect join_group).
    """
    if not request.user.is_authenticated:
        return None

    active_group_id = request.session.get("active_group_id")

    # 1) Wenn aktive Gruppe gesetzt ist: Membership dafür holen
    if active_group_id:
        membership = (
            GroupMembership.objects
            .filter(user=request.user, group_id=active_group_id, group__archived_at__isnull=True)
            .select_related("group__tournament")
            .first()
        )
        if membership:
            return membership

    # 2) Fallback: erste Membership nehmen
    membership = (
        GroupMembership.objects
        .filter(user=request.user, group__archived_at__isnull=True)
        .select_related("group__tournament")
        .order_by("id")
        .first()
    )
    if membership:
        request.session["active_group_id"] = membership.group_id
        return membership

    # 3) Keine Gruppe vorhanden
    return None


def _require_group_membership(request, group_id):
    if group_id is None:
        return _require_active_membership(request)
    return get_object_or_404(
        GroupMembership.objects.select_related("group__tournament"),
        user=request.user,
        group_id=group_id,
    )


def _lock_playing_group(group_id):
    return Group.objects.select_for_update().filter(
        pk=group_id,
        archived_at__isnull=True,
    ).first()


def _group_tournament_choices(group: Group) -> list[Tournament]:
    tournaments = [
        selection.tournament
        for selection in (
            group.tournament_selections
            .select_related("tournament", "tournament__season")
            .order_by("sort_order", "id")
        )
    ]

    return tournaments or [group.tournament]


def _selected_group_tournament(
    request: HttpRequest,
    group: Group,
    *,
    prefer_live: bool = False,
) -> tuple[Tournament, list[Tournament]]:
    """Wählt einen gültigen Wettbewerb der aktiven Gruppe aus."""

    tournaments = _group_tournament_choices(group)
    tournaments_by_id = {
        tournament.id: tournament
        for tournament in tournaments
    }
    raw_competition_id = request.GET.get("competition")

    requested_id = _parse_positive_database_id(raw_competition_id)

    if requested_id in tournaments_by_id:
        return tournaments_by_id[requested_id], tournaments

    fixtures = Match.objects.filter(tournament_id__in=tournaments_by_id)
    if prefer_live and len(tournaments) > 1:
        live_tournament_id = (
            fixtures.filter(
                source_status=Match.SourceStatus.LIVE,
                home_score__isnull=True,
                away_score__isnull=True,
                matchday__isnull=False,
            )
            .order_by(F("kickoff").asc(nulls_last=True), "id")
            .values_list("tournament_id", flat=True)
            .first()
        )
        if live_tournament_id is not None:
            return tournaments_by_id[live_tournament_id], tournaments

    next_tournament_id = (
        fixtures.filter(
            kickoff__gte=timezone.now(),
            home_score__isnull=True,
            away_score__isnull=True,
        )
        .exclude(source_status__in=Match.BLOCKED_TIP_STATUSES)
        .order_by("kickoff", "id")
        .values_list("tournament_id", flat=True)
        .first()
    )

    selected = tournaments_by_id.get(
        next_tournament_id,
        tournaments[0],
    )
    return selected, tournaments




def _get_selected_matchday(request, tournament, now, *, prefer_live=False):
    """Bevorzugt einen expliziten, laufenden oder bevorstehenden Spieltag."""
    fixtures = Match.objects.filter(tournament=tournament, matchday__isnull=False)
    selected_md = _parse_positive_database_id(request.GET.get("md"))
    if (
        selected_md is not None
        and selected_md <= 32767
        and fixtures.filter(matchday=selected_md).exists()
    ):
        return selected_md

    unfinished = fixtures.filter(home_score__isnull=True, away_score__isnull=True)
    upcoming = Q(kickoff__gte=now) & ~Q(source_status__in=Match.BLOCKED_TIP_STATUSES)
    if prefer_live:
        live = Q(source_status=Match.SourceStatus.LIVE)
        candidates = (
            unfinished.filter(live | upcoming)
            .order_by(Case(When(live, then=0), default=1), F("kickoff").asc(nulls_last=True), "id")
        )
    else:
        candidates = unfinished.filter(upcoming).order_by("kickoff", "id")

    matchday = candidates.values_list("matchday", flat=True).first()
    if matchday is not None:
        return matchday

    pending_matchday = _next_unscheduled_matchday(tournament)
    if pending_matchday is not None:
        return pending_matchday

    return fixtures.order_by("-matchday").values_list("matchday", flat=True).first()


def _next_unscheduled_matchday(tournament):
    return (
        Match.objects.filter(
            tournament=tournament,
            kickoff__isnull=True,
            home_score__isnull=True,
            matchday__isnull=False,
        )
        .exclude(source_status__in=Match.BLOCKED_TIP_STATUSES)
        .order_by("matchday")
        .values_list("matchday", flat=True)
        .first()
    )


def _prev_next_md(tournament, matchday):
    prev_md = (
        Match.objects.filter(tournament=tournament, matchday__lt=matchday)
        .order_by("-matchday")
        .values_list("matchday", flat=True)
        .first()
    )
    next_md = (
        Match.objects.filter(tournament=tournament, matchday__gt=matchday)
        .order_by("matchday")
        .values_list("matchday", flat=True)
        .first()
    )
    return prev_md, next_md


# ---------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------
@login_required
@require_safe
def dashboard(request):
    membership = _require_active_membership(
        request
    )

    if not membership:
        return redirect("join_group")

    group = membership.group
    tournament, group_tournaments = (
        _selected_group_tournament(request, group)
    )
    now = timezone.now()

    # --------------------------------------------------------------
    # Teilnehmerzahl der aktiven Gruppe
    #
    # Es werden nicht mehr alle Mitgliedschaften und Nutzer
    # für das Dashboard geladen.
    # --------------------------------------------------------------

    participant_count = (
        GroupMembership.objects
        .filter(
            group=group,
        )
        .count()
    )

    # --------------------------------------------------------------
    # Aktuellen beziehungsweise nächsten Spieltag bestimmen
    # --------------------------------------------------------------

    current_matchday = _get_selected_matchday(
        request,
        tournament,
        now,
    )

    current_matches = []

    if current_matchday is not None:
        current_matches = list(
            Match.objects
            .filter(
                tournament=tournament,
                matchday=current_matchday,
            )
            .select_related("stage")
            .order_by(
                "stage__sort_order",
                F("kickoff").asc(nulls_last=True),
                "home_team",
            )
        )

    # --------------------------------------------------------------
    # Bereits vollständig abgegebene eigene Tipps
    #
    # Wir laden keine vollständigen Prediction-Objekte mehr,
    # sondern nur die IDs der Spiele mit einem vollständigen Tipp.
    # --------------------------------------------------------------

    completed_prediction_match_ids = set(
        Prediction.objects
        .filter(
            group=group,
            user=request.user,
            match__in=current_matches,
            pred_home__isnull=False,
            pred_away__isnull=False,
        )
        .values_list(
            "match_id",
            flat=True,
        )
    )

    open_matches = [
        match
        for match in current_matches
        if match.kickoff is not None and not match.is_locked_at(now)
    ]

    locked_matches = [
        match
        for match in current_matches
        if match.is_locked_at(now)
    ]

    has_open_matches = bool(
        open_matches
    )

    missing_predictions = sum(
        1
        for match in open_matches
        if (
            match.id
            not in completed_prediction_match_ids
        )
    )

    completed_open_predictions = (
        len(open_matches)
        - missing_predictions
    )

    next_deadline = min(
        (
            match.kickoff
            for match in open_matches
        ),
        default=None,
    )

    if not current_matches:
        current_matchday_state = "empty"

    elif open_matches and locked_matches:
        current_matchday_state = (
            "in_progress"
        )

    elif open_matches:
        current_matchday_state = (
            "upcoming"
        )

    elif len(locked_matches) < len(current_matches):
        current_matchday_state = "awaiting_kickoff"

    else:
        current_matchday_state = (
            "closed"
        )

    # --------------------------------------------------------------
    # Spieltage mit vollständigen Ergebnissen
    # --------------------------------------------------------------

    result_matchdays = list(
        Match.objects
        .filter(
            tournament=tournament,
            home_score__isnull=False,
            away_score__isnull=False,
        )
        .exclude(
            matchday__isnull=True,
        )
        .values_list(
            "matchday",
            flat=True,
        )
        .distinct()
        .order_by(
            "matchday",
        )
    )

    standings_started = bool(
        result_matchdays
    )

    dashboard_matchdays = list(
        dict.fromkeys(
            [
                *result_matchdays,
                *(
                    [current_matchday]
                    if current_matchday is not None
                    else []
                ),
            ]
        )
    )
    matchday_metadata = build_matchday_metadata(
        tournament,
        dashboard_matchdays,
    )
    current_matchday_label = (
        matchday_metadata[current_matchday].label
        if current_matchday in matchday_metadata
        else None
    )

    # --------------------------------------------------------------
    # Vorbereitete Gesamt- und Spieltagspunkte
    #
    # Die Ranglistenwerte werden nicht mehr bei jedem
    # Seitenaufruf aus allen Tipps neu berechnet.
    # --------------------------------------------------------------

    bonus_lock_time = get_bonus_lock_time(
        group.tournament
    )

    bonus_reveal = bool(
        bonus_lock_time
        and now >= bonus_lock_time
    )

    # Vor der Bonusfreigabe zählt ausschließlich
    # match_points, danach total_points.
    ranking_points_field = (
        "total_points"
        if bonus_reveal
        else "match_points"
    )

    # Für die persönlichen Dashboardwerte wird nur noch
    # die Standing-Zeile des angemeldeten Nutzers geladen.
    current_user_standing = (
        GroupStanding.objects
        .filter(
            group=group,
            user=request.user,
        )
        .select_related(
            "user",
            "user__tip_profile",
        )
        .first()
    )

    user_total_points = (
        getattr(
            current_user_standing,
            ranking_points_field,
        )
        or 0
        if current_user_standing
        else 0
    )

    user_matchday_wins = (
        current_user_standing.matchday_wins
        if current_user_standing
        else 0
    )

    # --------------------------------------------------------------
    # Eigene Punkte nach Spieltag
    # --------------------------------------------------------------

    user_matchday_points = defaultdict(
        int
    )

    if result_matchdays:
        own_matchday_rows = (
            MatchdayScore.objects
            .filter(
                group=group,
                user=request.user,
                matchday__in=result_matchdays,
            )
            .filter(
                Q(tournament=tournament)
                | Q(tournament__isnull=True)
            )
            .values_list(
                "matchday",
                "points",
            )
            .order_by(
                "matchday",
            )
        )

        for matchday, points in own_matchday_rows:
            user_matchday_points[
                matchday
            ] = points or 0

    # --------------------------------------------------------------
    # Anzahl exakter Ergebnisse des aktuellen Nutzers
    # --------------------------------------------------------------

    exact_predictions = (
        current_user_standing.exact_predictions
        if current_user_standing
        else 0
    )

    # --------------------------------------------------------------
    # Persönliche Leistungsentwicklung
    # --------------------------------------------------------------

    evaluated_matchday_points = [
        user_matchday_points.get(
            matchday,
            0,
        )
        for matchday in result_matchdays
    ]

    if evaluated_matchday_points:
        average_matchday_points = round(
            sum(
                evaluated_matchday_points
            )
            / len(
                evaluated_matchday_points
            ),
            1,
        )

    else:
        average_matchday_points = None

    best_matchday = None
    best_matchday_points = None

    if result_matchdays:
        best_matchday = max(
            result_matchdays,
            key=lambda matchday: (
                user_matchday_points.get(
                    matchday,
                    0,
                ),
                matchday,
            ),
        )

        best_matchday_points = (
            user_matchday_points.get(
                best_matchday,
                0,
            )
        )

    # Neuester ausgewerteter Spieltag zuerst.
    recent_matchdays = list(
        reversed(
            result_matchdays[-5:]
        )
    )

    recent_points = [
        user_matchday_points.get(
            matchday,
            0,
        )
        for matchday in recent_matchdays
    ]

    maximum_recent_points = max(
        recent_points,
        default=0,
    )

    performance_rows = []

    for matchday, points in zip(
        recent_matchdays,
        recent_points,
    ):
        if maximum_recent_points > 0:
            bar_percent = round(
                points
                / maximum_recent_points
                * 100
            )

        else:
            bar_percent = 0

        performance_rows.append(
            {
                "matchday": matchday,
                "matchday_label": (
                    matchday_metadata[matchday].label
                ),
                "points": points,
                "bar_percent": bar_percent,
            }
        )

    # --------------------------------------------------------------
    # Kleine Rangliste direkt aus der Datenbank
    #
    # Es werden nur die drei führenden Teilnehmer sowie
    # gegebenenfalls der aktuelle Nutzer geladen.
    # --------------------------------------------------------------

    mini_table_rows = []
    user_position = None

    if standings_started:
        leaderboard_queryset = (
            GroupStanding.objects
            .filter(
                group=group,
            )
            .select_related(
                "user",
                "user__tip_profile",
            )
            .annotate(
                dashboard_sort_name=Lower(
                    Coalesce(
                        NullIf(
                            "user__username",
                            Value(""),
                        ),
                        NullIf(
                            "user__email",
                            Value(""),
                        ),
                        Concat(
                            Value("user-"),
                            Cast(
                                "user_id",
                                output_field=CharField(),
                            ),
                        ),
                        output_field=CharField(),
                    )
                ),
                dashboard_rank=Window(
                    expression=Rank(),
                    order_by=(
                        F(
                            ranking_points_field
                        ).desc(),
                        F(
                            "matchday_wins"
                        ).desc(),
                    ),
                ),
            )
            .order_by(
                f"-{ranking_points_field}",
                "-matchday_wins",
                "dashboard_sort_name",
                "user_id",
            )
        )

        top_standings = list(
            leaderboard_queryset[:3]
        )

        for standing in top_standings:
            visible_total = (
                getattr(
                    standing,
                    ranking_points_field,
                )
                or 0
            )

            mini_table_rows.append(
                {
                    "user": standing.user,
                    "position": (
                        standing.dashboard_rank
                    ),
                    "total": visible_total,
                    "matchday_wins": (
                        standing.matchday_wins
                    ),
                    "bonus": (
                        standing.bonus_points or 0
                        if bonus_reveal
                        else 0
                    ),
                    "is_current_user": (
                        standing.user_id
                        == request.user.id
                    ),
                }
            )

        if current_user_standing:
            # Rang = Anzahl der Nutzer mit mehr Punkten oder
            # bei Punktgleichheit mehr Spieltagssiegen + 1.
            user_position = (
                GroupStanding.objects
                .filter(
                    group=group,
                )
                .filter(
                    Q(
                        **{
                            (
                                f"{ranking_points_field}"
                                "__gt"
                            ): user_total_points,
                        }
                    )
                    | Q(
                        **{
                            ranking_points_field: (
                                user_total_points
                            ),
                            "matchday_wins__gt": (
                                user_matchday_wins
                            ),
                        }
                    )
                )
                .count()
                + 1
            )

            top_user_ids = {
                row["user"].id
                for row in mini_table_rows
            }

            if (
                request.user.id
                not in top_user_ids
            ):
                mini_table_rows.append(
                    {
                        "user": (
                            current_user_standing.user
                        ),
                        "position": user_position,
                        "total": user_total_points,
                        "matchday_wins": (
                            user_matchday_wins
                        ),
                        "bonus": (
                            current_user_standing
                            .bonus_points
                            or 0
                            if bonus_reveal
                            else 0
                        ),
                        "is_current_user": True,
                        "is_extra": True,
                    }
                )

    # --------------------------------------------------------------
    # Letzter ausgewerteter Spieltag
    # --------------------------------------------------------------

    last_result_matchday = (
        result_matchdays[-1]
        if result_matchdays
        else None
    )

    last_matchday_points = None

    if last_result_matchday is not None:
        last_matchday_points = (
            user_matchday_points.get(
                last_result_matchday,
                0,
            )
        )

    # --------------------------------------------------------------
    # Template rendern
    # --------------------------------------------------------------

    return render(
        request,
        "tipping/dashboard.html",
        {
            "group": group,
            "tournament": tournament,
            "group_tournaments": group_tournaments,

            "current_matchday": (
                current_matchday
            ),
            "current_matchday_label": (
                current_matchday_label
            ),
            "current_matchday_state": (
                current_matchday_state
            ),
            "current_matches_count": len(
                current_matches
            ),
            "open_matches_count": len(
                open_matches
            ),
            "has_open_matches": (
                has_open_matches
            ),
            "missing_predictions": (
                missing_predictions
            ),
            "completed_open_predictions": (
                completed_open_predictions
            ),
            "next_deadline": (
                next_deadline
            ),

            "participant_count": (
                participant_count
            ),
            "user_position": (
                user_position
            ),
            "user_total_points": (
                user_total_points
            ),
            "user_matchday_wins": (
                user_matchday_wins
            ),

            "standings_started": (
                standings_started
            ),
            "mini_table_rows": (
                mini_table_rows
            ),

            "last_result_matchday": (
                last_result_matchday
            ),
            "last_result_matchday_label": (
                matchday_metadata[
                    last_result_matchday
                ].label
                if last_result_matchday
                in matchday_metadata
                else None
            ),
            "last_matchday_points": (
                last_matchday_points
            ),

            "bonus_reveal": (
                bonus_reveal
            ),
            "bonus_lock_time": (
                bonus_lock_time
            ),

            "performance_rows": (
                performance_rows
            ),
            "average_matchday_points": (
                average_matchday_points
            ),
            "exact_predictions": (
                exact_predictions
            ),
            "best_matchday": (
                best_matchday
            ),
            "best_matchday_label": (
                matchday_metadata[
                    best_matchday
                ].label
                if best_matchday
                in matchday_metadata
                else None
            ),
            "best_matchday_points": (
                best_matchday_points
            ),
        },
    )

@login_required
@require_http_methods(["GET", "POST"])
def tippen(request, group_id=None):
    if group_id is None and request.method == "POST":
        messages.warning(request, "Vuelve a abrir la página para guardar tus pronósticos en el grupo correcto.")
        return redirect("tippen")
    membership = _require_group_membership(request, group_id)

    if not membership:
        return redirect("join_group")

    group = membership.group
    if group.archived_at is not None:
        if request.method == "POST":
            raise Http404
        return redirect("group_matchday", group_id=group.id)
    tip_url = reverse("group_tip_redirect", args=[group.id])
    if group_id is not None and "competition" in request.GET:
        if not group.includes_tournament(_parse_positive_database_id(request.GET.get("competition"))):
            raise Http404
    tournament, group_tournaments = (
        _selected_group_tournament(request, group)
    )
    now = timezone.now()
    bonus_lock_time = get_bonus_lock_time(
        group.tournament
    )
    bonus_tips_open = bonus_lock_time is None or now < bonus_lock_time

    # --------------------------------------------------------------
    # Verfügbare Spieltage
    # --------------------------------------------------------------

    matchdays = list(
        Match.objects
        .filter(
            tournament=tournament,
        )
        .exclude(
            matchday__isnull=True,
        )
        .values_list(
            "matchday",
            flat=True,
        )
        .distinct()
        .order_by(
            "matchday",
        )
    )
    matchday_metadata = build_matchday_metadata(
        tournament,
        matchdays,
    )

    # --------------------------------------------------------------
    # Gewählten Spieltag bestimmen
    # --------------------------------------------------------------

    matchday = _get_selected_matchday(
        request,
        tournament,
        now,
    )

    if matchday is None:
        return render(
            request,
            "tipping/tippen.html",
            {
                "group": group,
                "tip_url": tip_url,
                "tournament": tournament,
                "group_tournaments": group_tournaments,
                "matchday": None,
                "matchday_label": None,
                "matchdays": matchdays,
                "rows": [],
                "show_stage_labels": False,
                "prev_md": None,
                "next_md": None,
                "now": now,
                "bonus_tips_open": bonus_tips_open,
            },
        )

    def _matches_for_md(md: int):
        return list(
            Match.objects
            .filter(
                tournament=tournament,
                matchday=md,
            )
            .select_related("stage", "tournament")
            .order_by(
                "stage__sort_order",
                F("kickoff").asc(nulls_last=True),
                "home_team",
            )
        )

    matches = _matches_for_md(
        matchday
    )

    # --------------------------------------------------------------
    # Fallback bei ungültigem Spieltag
    # --------------------------------------------------------------

    if not matches:
        if matchdays:
            matchday = matchdays[0]

            matches = _matches_for_md(
                matchday
            )

        else:
            return render(
                request,
                "tipping/tippen.html",
                {
                    "group": group,
                    "tip_url": tip_url,
                    "tournament": tournament,
                    "group_tournaments": group_tournaments,
                    "matchday": None,
                    "matchday_label": None,
                    "matchdays": matchdays,
                    "rows": [],
                    "show_stage_labels": False,
                    "prev_md": None,
                    "next_md": None,
                    "now": now,
                    "bonus_tips_open": bonus_tips_open,
                },
            )

    prev_md, next_md = _prev_next_md(
        tournament,
        matchday,
    )
    selected_matchday_metadata = (
        matchday_metadata[matchday]
    )

    # --------------------------------------------------------------
    # Eigene vorhandene Tipps
    # --------------------------------------------------------------

    predictions = {
        prediction.match_id: prediction
        for prediction in (
            Prediction.objects
            .filter(
                user=request.user,
                group=group,
                match__in=matches,
            )
        )
    }

    rows = [
        {
            "match": match,
            "stage_label": stage_label_for_match(
                match
            ),
            "pred": predictions.get(
                match.id
            ),
            "is_locked": match.is_locked_at(now),
        }
        for match in matches
    ]

    # --------------------------------------------------------------
    # Tipps speichern
    # --------------------------------------------------------------

    if request.method == "POST":
        saved = 0
        skipped_locked = 0
        skipped_invalid = 0
        skipped_unscheduled = 0

        with transaction.atomic():
            locked_group = _lock_playing_group(group.id)
            if locked_group is None or not locked_group.includes_tournament(tournament.id):
                raise Http404

            # Mitgliedschaft unmittelbar vor dem Schreiben
            # erneut kontrollieren und während der Transaktion
            # gegen parallele Änderungen sperren.
            membership_exists = (
                GroupMembership.objects
                .select_for_update()
                .filter(
                    pk=membership.pk,
                    user=request.user,
                    group=group,
                )
                .exists()
            )

            if not membership_exists:
                messages.error(
                    request,
                    (
                        "Ya no perteneces "
                        "a este grupo."
                    ),
                )

                request.session.pop(
                    "active_group_id",
                    None,
                )

                return redirect(
                    "join_group"
                )

            # Spiele erneut aus der Datenbank laden.
            # In PostgreSQL werden die Zeilen bis zum Ende
            # der Transaktion gesperrt.
            locked_matches = {
                match.id: match
                for match in (
                    Match.objects
                    .select_for_update()
                    .filter(
                        id__in=[
                            match.id
                            for match in matches
                        ],
                        tournament=tournament,
                        matchday=matchday,
                    )
                    .order_by("id")
                )
            }

            for original_match in matches:
                match = locked_matches.get(
                    original_match.id
                )

                if match is None:
                    skipped_invalid += 1
                    continue

                home_key = (
                    f"pred_home_{match.id}"
                )

                away_key = (
                    f"pred_away_{match.id}"
                )

                home_value = (
                    request.POST
                    .get(
                        home_key,
                        "",
                    )
                    .strip()
                )

                away_value = (
                    request.POST
                    .get(
                        away_key,
                        "",
                    )
                    .strip()
                )

                # Leere oder unvollständige Eingaben
                # werden nicht verändert.
                if (
                    home_value == ""
                    or away_value == ""
                ):
                    continue

                # Sehr lange manipulierte Zahlenwerte
                # bereits vor int() verwerfen.
                if (
                    len(home_value) > 3
                    or len(away_value) > 3
                ):
                    skipped_invalid += 1
                    continue

                try:
                    pred_home = int(
                        home_value
                    )

                    pred_away = int(
                        away_value
                    )

                except (
                    TypeError,
                    ValueError,
                ):
                    skipped_invalid += 1
                    continue

                if not (
                    0 <= pred_home <= MAX_GOALS
                    and
                    0 <= pred_away <= MAX_GOALS
                ):
                    skipped_invalid += 1
                    continue

                # Die Frist möglichst unmittelbar vor dem
                # tatsächlichen Schreiben prüfen.
                if match.is_locked_at(timezone.now()):
                    skipped_locked += 1
                    continue

                if match.kickoff is None:
                    skipped_unscheduled += 1
                    continue

                Prediction.objects.update_or_create(
                    user=request.user,
                    group=group,
                    match=match,
                    defaults={
                        "pred_home": pred_home,
                        "pred_away": pred_away,
                        "points": None,
                        "score_category": None,
                        "scored_at": None,
                    },
                )

                saved += 1

        # ----------------------------------------------------------
        # Rückmeldungen
        # ----------------------------------------------------------

        if saved > 0:
            messages.success(
                request,
                (
                    f"Se guardaron correctamente "
                    f"{saved} pronóstico(s)."
                ),
            )

        if skipped_locked > 0:
            messages.warning(
                request,
                (
                    f"{skipped_locked} partido(s) "
                    "ya estaban bloqueados y no "
                    "fueron modificados."
                ),
            )

        if skipped_invalid > 0:
            messages.error(
                request,
                (
                    f"{skipped_invalid} pronóstico(s) "
                    "contenían valores no válidos."
                ),
            )

        if skipped_unscheduled > 0:
            messages.warning(
                request,
                "Los pronósticos se habilitan cuando se confirma el horario del partido.",
            )

        if (
            saved == 0
            and skipped_locked == 0
            and skipped_invalid == 0
            and skipped_unscheduled == 0
        ):
            messages.info(
                request,
                (
                    "No se introdujeron nuevos "
                    "pronósticos."
                ),
            )

        return redirect(
            f"{tip_url}?competition={tournament.id}&md={matchday}"
        )

    # --------------------------------------------------------------
    # Seite anzeigen
    # --------------------------------------------------------------

    return render(
        request,
        "tipping/tippen.html",
        {
            "group": group,
            "tip_url": tip_url,
            "tournament": tournament,
            "group_tournaments": group_tournaments,
            "matchday": matchday,
            "matchday_label": (
                selected_matchday_metadata.label
            ),
            "matchdays": matchdays,
            "rows": rows,
            "show_stage_labels": (
                selected_matchday_metadata.is_final
            ),
            "prev_md": prev_md,
            "next_md": next_md,
            "now": now,
            "bonus_tips_open": bonus_tips_open,
        },
    )

@login_required
@require_safe
def spieltag(request, group_id=None):
    membership = _require_group_membership(request, group_id)

    if not membership:
        return redirect("join_group")

    group = membership.group
    tournament, group_tournaments = (
        _selected_group_tournament(request, group, prefer_live=True)
    )
    now = timezone.now()

    # -------------------------------------------------------------
    # Spieltage und ausgewählter Bereich
    # -------------------------------------------------------------

    matchdays = list(
        Match.objects
        .filter(tournament=tournament)
        .exclude(matchday__isnull=True)
        .values_list("matchday", flat=True)
        .distinct()
        .order_by("matchday")
    )
    matchday_metadata = build_matchday_metadata(
        tournament,
        matchdays,
    )
    matchday_options = [
        matchday_metadata[matchday]
        for matchday in matchdays
    ]

    tab = request.GET.get("tab", "matches")

    if tab not in {"matches", "bonus"}:
        tab = "matches"

    bonus_lock_time = get_bonus_lock_time(
        group.tournament
    )

    bonus_reveal = bool(
        bonus_lock_time
        and now >= bonus_lock_time
    )

    # -------------------------------------------------------------
    # Aktiven Spieltag bestimmen
    # -------------------------------------------------------------

    matchday = _get_selected_matchday(
        request,
        tournament,
        now,
        prefer_live=True,
    )

    matches = []
    prev_md = None
    next_md = None

    # Spiele werden nur im normalen Spieltag-Tab benötigt.
    if (
        tab == "matches"
        and matchday is not None
    ):
        matches = list(
            Match.objects
            .filter(
                tournament=tournament,
                matchday=matchday,
            )
            .select_related("stage", "tournament")
            .order_by(
                "stage__sort_order",
                F("kickoff").asc(nulls_last=True),
                "home_team",
            )
        )

        prev_md, next_md = _prev_next_md(
            tournament,
            matchday,
        )

    match_ids = [
        match.id
        for match in matches
    ]

    revealed_match_ids = {
        match.id
        for match in matches
        if match.predictions_visible_at(now)
    }

    has_live_matches = any(
        match.is_live
        for match in matches
    )

    # -------------------------------------------------------------
    # Mitglieder sortieren und direkt in der Datenbank paginieren
    #
    # Grundlage bleibt GroupMembership. Dadurch bleiben auch
    # Mitglieder sichtbar, falls eine vorberechnete Score-Zeile
    # ausnahmsweise noch nicht existiert.
    # -------------------------------------------------------------

    member_queryset = (
        GroupMembership.objects
        .filter(
            group=group,
        )
        .select_related(
            "user",
            "user__tip_profile",
        )
        .annotate(
            page_sort_name=Lower(
                Coalesce(
                    NullIf(
                        "user__username",
                        Value(""),
                    ),
                    NullIf(
                        "user__email",
                        Value(""),
                    ),
                    Concat(
                        Value("user-"),
                        Cast(
                            "user_id",
                            output_field=CharField(),
                        ),
                    ),
                    output_field=CharField(),
                )
            )
        )
    )

    if tab == "matches":
        if has_live_matches:
            # Nur während eines laufenden Spiels wird die komplette
            # Gruppe kurz in Python sortiert. Dadurch kann die Live-
            # Rangfolge korrekt sein, ohne Zwischenstände dauerhaft
            # in die Gesamtwertung zu schreiben.
            member_queryset = (
                member_queryset.order_by(
                    "page_sort_name",
                    "user_id",
                )
            )

        elif matchday is not None:
            selected_score_subquery = (
                MatchdayScore.objects
                .filter(
                    group=group,
                    user_id=OuterRef(
                        "user_id"
                    ),
                    matchday=matchday,
                )
                .filter(
                    Q(tournament=tournament)
                    | Q(tournament__isnull=True)
                )
                .values(
                    "points"
                )[:1]
            )

            member_queryset = (
                member_queryset
                .annotate(
                    page_points=Coalesce(
                        Subquery(
                            selected_score_subquery,
                            output_field=(
                                IntegerField()
                            ),
                        ),
                        Value(0),
                        output_field=(
                            IntegerField()
                        ),
                    )
                )
                .annotate(
                    page_rank=Window(
                        expression=Rank(),
                        order_by=(
                            F("page_points").desc(),
                        ),
                    )
                )
                .order_by(
                    "-page_points",
                    "page_sort_name",
                    "user_id",
                )
            )

        else:
            member_queryset = (
                member_queryset
                .annotate(
                    page_points=Value(
                        0,
                        output_field=(
                            IntegerField()
                        ),
                    )
                )
                .order_by(
                    "page_sort_name",
                    "user_id",
                )
            )

    elif bonus_reveal:
        bonus_points_subquery = (
            GroupStanding.objects
            .filter(
                group=group,
                user_id=OuterRef(
                    "user_id"
                ),
            )
            .values(
                "bonus_points"
            )[:1]
        )

        member_queryset = (
            member_queryset
            .annotate(
                page_bonus_points=Coalesce(
                    Subquery(
                        bonus_points_subquery,
                        output_field=(
                            IntegerField()
                        ),
                    ),
                    Value(0),
                    output_field=(
                        IntegerField()
                    ),
                )
            )
            .annotate(
                page_bonus_rank=Window(
                    expression=Rank(),
                    order_by=(
                        F(
                            "page_bonus_points"
                        ).desc(),
                    ),
                )
            )
            .order_by(
                "-page_bonus_points",
                "page_sort_name",
                "user_id",
            )
        )

    else:
        # Vor der Bonusfreigabe bleibt der aktuelle Nutzer
        # an erster Stelle. Die übrigen Nutzer werden stabil
        # alphabetisch sortiert.
        member_queryset = (
            member_queryset
            .annotate(
                current_user_priority=Case(
                    When(
                        user_id=request.user.id,
                        then=Value(0),
                    ),
                    default=Value(1),
                    output_field=(
                        IntegerField()
                    ),
                )
            )
            .order_by(
                "current_user_priority",
                "page_sort_name",
                "user_id",
            )
        )

    live_snapshot = None

    if tab == "matches" and has_live_matches:
        live_memberships = list(
            member_queryset
        )
        live_snapshot = (
            build_live_matchday_snapshot(
                group=group,
                matches=matches,
                user_ids=[
                    live_membership.user_id
                    for live_membership
                    in live_memberships
                ],
            )
        )

        for live_membership in live_memberships:
            live_membership.page_points = (
                live_snapshot.totals_by_user.get(
                    live_membership.user_id,
                    0,
                )
            )
            live_membership.page_rank = (
                live_snapshot.ranks_by_user.get(
                    live_membership.user_id
                )
            )

        live_memberships.sort(
            key=lambda live_membership: (
                -live_membership.page_points,
                live_membership.page_sort_name,
                live_membership.user_id,
            )
        )
        paginator_source = live_memberships

    else:
        paginator_source = member_queryset

    paginator = Paginator(
        paginator_source,
        GROUP_PAGE_SIZE,
    )

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    page_memberships = list(
        page_obj.object_list
    )

    page_users = [
        page_membership.user
        for page_membership
        in page_memberships
    ]

    page_user_ids = [
        page_membership.user_id
        for page_membership
        in page_memberships
    ]

    # -------------------------------------------------------------
    # Spieltagspunkte nur für die sichtbare Seite
    # -------------------------------------------------------------

    total_points_by_user = {}

    if tab == "matches":
        total_points_by_user = {
            page_membership.user_id: (
                getattr(
                    page_membership,
                    "page_points",
                    0,
                )
                or 0
            )
            for page_membership
            in page_memberships
        }

    # -------------------------------------------------------------
    # Bonustipps nur für die sichtbare Seite
    #
    # Der eigene Tipp wird zusätzlich geladen, damit my_bonus
    # auch bei einem manuellen Aufruf einer späteren Seite
    # weiterhin verfügbar bleibt.
    # -------------------------------------------------------------

    bonus_by_user = defaultdict(
        list
    )

    bonus_points_map = {
        user_id: 0
        for user_id in page_user_ids
    }

    my_bonus = []

    if tab == "bonus":
        bonus_queryset = (
            BonusPrediction.objects
            .filter(
                group=group,
                tournament=group.tournament,
            )
        )

        if bonus_reveal:
            bonus_queryset = (
                bonus_queryset
                .filter(
                    Q(
                        user_id__in=page_user_ids,
                    )
                    | Q(
                        user=request.user,
                    )
                )
            )

            bonus_points_map = {
                page_membership.user_id: (
                    getattr(
                        page_membership,
                        "page_bonus_points",
                        0,
                    )
                    or 0
                )
                for page_membership
                in page_memberships
            }

        else:
            bonus_queryset = (
                bonus_queryset
                .filter(
                    user=request.user,
                )
            )

        all_bonus = list(
            bonus_queryset.order_by(
                "user_id",
                "bonus_type",
                "id",
            )
        )

        for bonus_prediction in all_bonus:
            bonus_by_user[
                bonus_prediction.user_id
            ].append(
                bonus_prediction
            )

        my_bonus = bonus_by_user.get(
            request.user.id,
            [],
        )

    # -------------------------------------------------------------
    # Nur Tipps der aktuell sichtbaren Teilnehmer laden
    #
    # Fremde Tipps werden nur für gesperrte Spiele geladen.
    # Der eigene Tipp bleibt auch vor dem Anstoß sichtbar.
    # -------------------------------------------------------------

    prediction_map = {}

    if (
        tab == "matches"
        and matches
        and page_user_ids
    ):
        page_predictions = (
            Prediction.objects
            .filter(
                group=group,
                user_id__in=page_user_ids,
                match_id__in=match_ids,
            )
            .filter(
                Q(
                    match_id__in=revealed_match_ids,
                )
                | Q(
                    user=request.user,
                )
            )
        )

        prediction_map = {
            (
                prediction.user_id,
                prediction.match_id,
            ): prediction
            for prediction in page_predictions
        }

    # -------------------------------------------------------------
    # Bonustabelle der sichtbaren Teilnehmer
    # -------------------------------------------------------------

    bonus_rows = []

    if tab == "bonus":
        for page_membership, user in zip(
            page_memberships,
            page_users,
        ):
            predictions = bonus_by_user.get(
                user.id,
                [],
            )

            by_type = {
                prediction.bonus_type: prediction.value
                for prediction in predictions
            }

            row_reveal = (
                bonus_reveal
                or user.id == request.user.id
            )

            if row_reveal:
                visible_picks = {
                    "herbstmeister": by_type.get(
                        "herbstmeister",
                        "",
                    ),
                    "meister": by_type.get(
                        "meister",
                        "",
                    ),
                    "trainer_first": by_type.get(
                        "trainer_first",
                        "",
                    ),
                    "topscorer": by_type.get(
                        "topscorer",
                        "",
                    ),
                    "relegation1": by_type.get(
                        "relegation1",
                        "",
                    ),
                    "relegation2": by_type.get(
                        "relegation2",
                        "",
                    ),
                }

            else:
                visible_picks = {}

            bonus_rows.append(
                {
                    "user": user,
                    "reveal": row_reveal,
                    "picks": visible_picks,
                    "points": (
                        bonus_points_map.get(
                            user.id,
                            0,
                        )
                        if bonus_reveal
                        else None
                    ),
                    "position": getattr(
                        page_membership,
                        "page_bonus_rank",
                        None,
                    ),
                }
            )

    # -------------------------------------------------------------
    # Tabellenköpfe der normalen Spiele
    # -------------------------------------------------------------

    match_headers = [
        {
            "match": match,
            "stage_label": stage_label_for_match(
                match
            ),
            "result": (
                match.home_score,
                match.away_score,
            )
            if match.has_result
            else (
                (
                    match.live_home_score,
                    match.live_away_score,
                )
                if match.is_live
                else None
            ),
            "is_live": match.is_live,
        }
        for match in matches
    ]

    # -------------------------------------------------------------
    # Spieltagsmatrix der sichtbaren Teilnehmer
    # -------------------------------------------------------------

    table_rows = []

    if tab == "matches":
        for page_membership, user in zip(
            page_memberships,
            page_users,
        ):
            cells = []

            for match in matches:
                reveal = (
                    match.id in revealed_match_ids
                )

                can_view_prediction = (
                    reveal
                    or user.id == request.user.id
                )

                prediction = prediction_map.get(
                    (
                        user.id,
                        match.id,
                    )
                )

                # Endpunkte kommen aus dem vorberechneten Read Model.
                # Während einer Partie liefert der flüchtige Snapshot
                # die Punkte zum aktuellen Zwischenstand.
                cell_points = None

                if reveal and prediction is not None:
                    if match.has_result:
                        cell_points = prediction.points

                        if (
                            cell_points is None
                            and live_snapshot is not None
                        ):
                            cell_points = (
                                live_snapshot.cell_points.get(
                                    (
                                        user.id,
                                        match.id,
                                    )
                                )
                            )

                    elif (
                        match.is_live
                        and live_snapshot is not None
                    ):
                        cell_points = (
                            live_snapshot.cell_points.get(
                                (
                                    user.id,
                                    match.id,
                                )
                            )
                        )

                cells.append(
                    {
                        "reveal": reveal,
                        "can_view_prediction": (
                            can_view_prediction
                        ),
                        "pred": (
                            prediction
                            if can_view_prediction
                            else None
                        ),
                        "points": cell_points,
                    }
                )

            total_points = (
                total_points_by_user.get(
                    user.id,
                    0,
                )
            )

            table_rows.append(
                {
                    "user": user,
                    "cells": cells,
                    "total_points": total_points,
                    "position": getattr(
                        page_membership,
                        "page_rank",
                        None,
                    ),
                }
            )

    # -------------------------------------------------------------
    # Template rendern
    # -------------------------------------------------------------

    return render(
        request,
        "tipping/spieltag.html",
        {
            "group": group,
            "tournament": tournament,
            "group_tournaments": group_tournaments,
            "tab": tab,
            "matchday": matchday,
            "matchday_label": (
                matchday_metadata[matchday].label
                if matchday in matchday_metadata
                else None
            ),
            "matchdays": matchdays,
            "matchday_options": matchday_options,
            "show_stage_labels": (
                matchday_metadata[matchday].is_final
                if matchday in matchday_metadata
                else False
            ),
            "matches": match_headers,
            "table_rows": table_rows,
            "prev_md": prev_md,
            "next_md": next_md,
            "now": now,
            "bonus_lock_time": bonus_lock_time,
            "bonus_reveal": bonus_reveal,
            "bonus_rows": bonus_rows,
            "my_bonus": my_bonus,
            "page_obj": page_obj,
            "has_live_matches": has_live_matches,
            "refresh_live_matchday": any(
                match.source_status == Match.SourceStatus.LIVE and not match.has_result
                for match in matches
            ),
        },
    )

@login_required
@require_safe
def tabelle(request, group_id=None):
    membership = _require_group_membership(request, group_id)

    if not membership:
        return redirect("join_group")

    group = membership.group
    tournament, group_tournaments = (
        _selected_group_tournament(request, group)
    )
    now = timezone.now()

    # --------------------------------------------------------------
    # Bonusfreigabe
    # --------------------------------------------------------------

    season_start = group.tournament.season_start

    bonus_lock_time = get_bonus_lock_time(
        group.tournament
    )

    bonus_reveal = bool(
        bonus_lock_time
        and now >= bonus_lock_time
    )

    # --------------------------------------------------------------
    # Ausgewählte Ansicht
    # --------------------------------------------------------------

    view = request.GET.get(
        "view",
        "resumen",
    )

    if view not in {
        "resumen",
        "mdpoints",
        "ranks",
        "rankdiff",
    }:
        view = "resumen"

    # --------------------------------------------------------------
    # Anzahl der sichtbaren Spieltagsspalten
    # --------------------------------------------------------------

    try:
        count = int(
            request.GET.get(
                "count",
                "8",
            )
        )

    except (
        TypeError,
        ValueError,
    ):
        count = 8

    count = max(
        4,
        min(
            count,
            15,
        ),
    )

    # --------------------------------------------------------------
    # Alle vorhandenen Spieltage
    # --------------------------------------------------------------

    matchdays = list(
        Match.objects
        .filter(
            tournament=tournament,
        )
        .exclude(
            matchday__isnull=True,
        )
        .values_list(
            "matchday",
            flat=True,
        )
        .distinct()
        .order_by(
            "matchday",
        )
    )
    matchday_metadata = build_matchday_metadata(
        tournament,
        matchdays,
    )

    # --------------------------------------------------------------
    # Leerer Zustand ohne Spieltage
    # --------------------------------------------------------------

    if not matchdays and view != "resumen":
        return render(
            request,
            "tipping/tabelle.html",
            {
                "group": group,
                "tournament": tournament,
                "group_tournaments": group_tournaments,
                "view": view,
                "matchdays": [],
                "shown_matchdays": [],
                "shown_matchday_options": [],
                "shown_first_label": None,
                "shown_last_label": None,
                "table_rows": [],
                "prev_from": None,
                "next_from": None,
                "from_idx": 0,
                "count": count,
                "me_id": request.user.id,
                "bonus_enabled": True,
                "bonus_reveal": bonus_reveal,
                "bonus_lock_time": bonus_lock_time,
                "season_start": season_start,
                "current_matchday": None,
                "page_obj": None,
            },
        )

    # --------------------------------------------------------------
    # Aktuellen beziehungsweise nächsten Spieltag bestimmen
    # --------------------------------------------------------------

    current_matchday = (
        Match.objects
        .filter(
            tournament=tournament,
            kickoff__gte=now,
        )
        .exclude(
            matchday__isnull=True,
        )
        .order_by(
            "kickoff",
            "matchday",
        )
        .values_list(
            "matchday",
            flat=True,
        )
        .first()
    )

    if current_matchday is None:
        current_matchday = _next_unscheduled_matchday(tournament)

    # Falls kein zukünftiges Spiel existiert,
    # wird der zuletzt begonnene Spieltag verwendet.
    if current_matchday is None:
        current_matchday = (
            Match.objects
            .filter(
                tournament=tournament,
                kickoff__lt=now,
            )
            .exclude(
                matchday__isnull=True,
            )
            .order_by(
                "-kickoff",
                "-matchday",
            )
            .values_list(
                "matchday",
                flat=True,
            )
            .first()
        )

    if current_matchday not in matchdays:
        current_matchday = matchdays[-1] if matchdays else None

    # --------------------------------------------------------------
    # Sichtbares Spieltagsfenster bestimmen
    # --------------------------------------------------------------

    current_matchday_index = matchdays.index(current_matchday) if matchdays else 0

    default_from_idx = max(
        0,
        current_matchday_index - count + 1,
    )

    from_parameter = request.GET.get(
        "from"
    )

    if from_parameter is None:
        from_idx = default_from_idx

    else:
        try:
            from_idx = int(
                from_parameter
            )

        except (
            TypeError,
            ValueError,
        ):
            from_idx = default_from_idx

    max_from_idx = max(
        0,
        len(matchdays) - count,
    )

    from_idx = max(
        0,
        min(
            from_idx,
            max_from_idx,
        ),
    )

    shown_matchdays = matchdays[
        from_idx:from_idx + count
    ]
    shown_matchday_options = [
        matchday_metadata[matchday]
        for matchday in shown_matchdays
    ]

    shown_matchday_set = set(
        shown_matchdays
    )

    prev_from = (
        max(
            0,
            from_idx - count,
        )
        if from_idx > 0
        else None
    )

    next_from = (
        min(
            from_idx + count,
            max_from_idx,
        )
        if from_idx < max_from_idx
        else None
    )

    # --------------------------------------------------------------
    # Spieltage mit vollständigen Ergebnissen
    # --------------------------------------------------------------

    result_matchdays = set(
        Match.objects
        .filter(
            tournament=tournament,
            home_score__isnull=False,
            away_score__isnull=False,
        )
        .exclude(
            matchday__isnull=True,
        )
        .values_list(
            "matchday",
            flat=True,
        )
        .distinct()
    )

    visible_result_matchdays = sorted(
        shown_matchday_set.intersection(
            result_matchdays
        )
    )

    # --------------------------------------------------------------
    # Rangfolge und Pagination direkt in der Datenbank
    #
    # Vor der Bonusfreigabe wird nach match_points,
    # danach nach total_points sortiert.
    # --------------------------------------------------------------

    ranking_points_field = (
        "total_points"
        if bonus_reveal
        else "match_points"
    )

    standings_queryset = (
        GroupStanding.objects
        .filter(
            group=group,
        )
        .select_related(
            "user",
            "user__tip_profile",
        )
        .annotate(
            table_sort_name=Lower(
                Coalesce(
                    NullIf(
                        "user__username",
                        Value(""),
                    ),
                    NullIf(
                        "user__email",
                        Value(""),
                    ),
                    Concat(
                        Value("user-"),
                        Cast(
                            "user_id",
                            output_field=CharField(),
                        ),
                    ),
                    output_field=CharField(),
                )
            ),
            table_rank=Window(
                expression=Rank(),
                order_by=(
                    F(
                        ranking_points_field
                    ).desc(),
                    F(
                        "matchday_wins"
                    ).desc(),
                ),
            ),
        )
        .order_by(
            f"-{ranking_points_field}",
            "-matchday_wins",
            "table_sort_name",
            "user_id",
        )
    )

    paginator = Paginator(
        standings_queryset,
        GROUP_PAGE_SIZE,
    )

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    # Erst nach der Datenbank-Pagination werden die
    # Standing-Objekte der aktuellen Seite ausgewertet.
    page_standings = list(
        page_obj.object_list
    )

    page_user_ids = [
        standing.user_id
        for standing in page_standings
    ]

    # --------------------------------------------------------------
    # Spieltagswerte nur für die sichtbaren Nutzer laden
    # --------------------------------------------------------------

    points_by_user_md = defaultdict(
        dict
    )

    rank_by_user_md = defaultdict(
        dict
    )

    rankdiff_by_user_md = defaultdict(
        dict
    )

    if (
        view != "resumen"
        and page_user_ids
        and visible_result_matchdays
    ):
        stored_score_rows = (
            MatchdayScore.objects
            .filter(
                group=group,
                user_id__in=page_user_ids,
                matchday__in=(
                    visible_result_matchdays
                ),
            )
            .filter(
                Q(tournament=tournament)
                | Q(tournament__isnull=True)
            )
            .values_list(
                "user_id",
                "matchday",
                "points",
                "rank",
                "rank_change",
            )
        )

        for (
            user_id,
            matchday,
            points,
            rank,
            rank_change,
        ) in stored_score_rows:
            points_by_user_md[
                user_id
            ][
                matchday
            ] = points or 0

            rank_by_user_md[
                user_id
            ][
                matchday
            ] = rank

            rankdiff_by_user_md[
                user_id
            ][
                matchday
            ] = rank_change

    # --------------------------------------------------------------
    # Tabellenzeilen der aktuellen Teilnehmerseite
    # --------------------------------------------------------------

    table_rows = []

    for standing in page_standings:
        user_id = standing.user_id

        if view == "mdpoints":
            cells = [
                (
                    points_by_user_md[
                        user_id
                    ].get(
                        matchday,
                        0,
                    )
                    if matchday
                    in result_matchdays
                    else None
                )
                for matchday in shown_matchdays
            ]

        elif view == "ranks":
            cells = [
                rank_by_user_md[
                    user_id
                ].get(
                    matchday
                )
                for matchday in shown_matchdays
            ]

        elif view == "rankdiff":
            cells = [
                rankdiff_by_user_md[
                    user_id
                ].get(
                    matchday
                )
                for matchday in shown_matchdays
            ]
        else:
            cells = []

        table_rows.append(
            {
                "user": standing.user,
                "cells": cells,
                "bonus": (
                    standing.bonus_points or 0
                    if bonus_reveal
                    else None
                ),
                "total": (
                    getattr(
                        standing,
                        ranking_points_field,
                    )
                    or 0
                ),
                "matchday_wins": (
                    standing.matchday_wins
                ),
                "position": standing.table_rank,
            }
        )

    # --------------------------------------------------------------
    # Template rendern
    # --------------------------------------------------------------

    return render(
        request,
        "tipping/tabelle.html",
        {
            "group": group,
            "tournament": tournament,
            "group_tournaments": group_tournaments,
            "view": view,
            "matchdays": matchdays,
            "shown_matchdays": shown_matchdays if view != "resumen" else [],
            "shown_matchday_options": shown_matchday_options if view != "resumen" else [],
            "shown_first_label": shown_matchday_options[0].label if shown_matchday_options else None,
            "shown_last_label": shown_matchday_options[-1].label if shown_matchday_options else None,
            "table_rows": table_rows,
            "prev_from": prev_from if view != "resumen" else None,
            "next_from": next_from if view != "resumen" else None,
            "from_idx": from_idx,
            "count": count,
            "current_matchday": (
                current_matchday
            ),
            "me_id": request.user.id,
            "bonus_enabled": True,
            "bonus_reveal": bonus_reveal,
            "bonus_lock_time": (
                bonus_lock_time
            ),
            "season_start": season_start,
            "page_obj": page_obj,
        },
    )
    
@require_safe
@never_cache
def group_invitation(request, code):
    code = code.strip().upper()
    group = get_object_or_404(
        Group.objects.select_related("tournament").prefetch_related("tournament_selections__tournament"),
        join_code=code,
        archived_at__isnull=True,
    )
    is_member = request.user.is_authenticated and GroupMembership.objects.filter(
        user=request.user,
        group=group,
    ).exists()
    target = reverse("group_invitation", args=[code])
    next_query = urlencode({"next": target})
    response = render(request, "tipping/group_invitation.html", {
        "invited_group": group,
        "is_member": is_member,
        "signup_url": f"{reverse('account_signup')}?{next_query}",
        "login_url": f"{reverse('account_login')}?{next_query}",
    })
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@require_http_methods(["GET", "POST"])
def join_group(request):
    if not request.user.is_authenticated:
        code = request.GET.get("code", "").strip().upper()
        if request.method in {"GET", "HEAD"} and code and code.isascii() and code.isalnum() and len(code) <= 24:
            return redirect("group_invitation", code=code)
        next_query = urlencode({"next": request.get_full_path()})
        return redirect(f"{reverse('account_login')}?{next_query}")

    if request.method == "POST":
        code = request.POST.get("code", "").strip().upper()

        group = Group.objects.filter(join_code=code, archived_at__isnull=True).first()
        if not group:
            messages.error(request, "No se encontró el código de acceso.")
            return render(request, "tipping/join.html", {"code": code})

        existing_membership = (
            GroupMembership.objects
            .filter(
                user=request.user,
                group=group,
            )
            .first()
        )

        if (
            not group.join_enabled
            and existing_membership is None
        ):
            messages.error(
                request,
                (
                    "Este grupo no admite nuevos "
                    "participantes en este momento."
                ),
            )
            return render(
                request,
                "tipping/join.html",
                {"code": code},
            )

        restored = False
        created = False

        if existing_membership is not None:
            membership = existing_membership
        else:
            # Die Gruppensperre serialisiert parallele Beitritte in
            # PostgreSQL, damit ein aktives Plan-Limit nicht durch zwei
            # gleichzeitige Anfragen überschritten werden kann.
            with transaction.atomic():
                group = Group.objects.select_for_update().filter(
                    pk=group.pk,
                    join_code=code,
                    archived_at__isnull=True,
                    join_enabled=True,
                ).first()
                if group is None:
                    messages.error(request, "Esta invitación ya no está disponible.")
                    return redirect("join_group")

                # Ein paralleler Request desselben Nutzers könnte die
                # Mitgliedschaft inzwischen bereits angelegt haben.
                membership = (
                    GroupMembership.objects
                    .filter(
                        user=request.user,
                        group=group,
                    )
                    .first()
                )

                if membership is None:
                    member_limit = group_member_limit(group)
                    active_member_count = (
                        GroupMembership.objects
                        .filter(group=group)
                        .count()
                    )

                    if (
                        member_limit is not None
                        and active_member_count >= member_limit
                    ):
                        messages.error(
                            request,
                            (
                                "Este grupo alcanzó el límite de "
                                f"{member_limit} participantes de su "
                                f"plan {group.effective_plan_label}. "
                                "Pide al administrador que revise el plan."
                            ),
                        )
                        return render(
                            request,
                            "tipping/join.html",
                            {"code": code},
                        )

                    membership = (
                        GroupMembership.all_objects
                        .filter(
                            user=request.user,
                            group=group,
                        )
                        .first()
                    )

                if membership is not None:
                    if not membership.is_active:
                        membership.is_active = True
                        membership.removed_at = None
                        membership.save(
                            update_fields=[
                                "is_active",
                                "removed_at",
                            ]
                        )
                        restored = True
                else:
                    membership = GroupMembership.objects.create(
                        user=request.user,
                        group=group,
                    )
                    created = True

        request.session["active_group_id"] = group.id

        if restored:
            messages.success(
                request,
                (
                    f"Volviste al grupo «{group.name}». "
                    "Tus pronósticos anteriores fueron restaurados."
                ),
            )
        elif created:
            messages.success(
                request,
                f"Te uniste al grupo «{group.name}».",
            )
        else:
            messages.success(
                request,
                f"El grupo activo ahora es «{group.name}».",
            )

        if request.POST.get("from_invitation"):
            return redirect("group_tip_redirect", group_id=group.id)
        return redirect("tippen")

    user_groups = (
        GroupMembership.objects
        .filter(user=request.user, group__archived_at__isnull=True)
        .select_related("group__tournament")
        .prefetch_related(
            "group__tournament_selections__tournament",
        )
        .order_by("group__name")
    )

    return render(request, "tipping/join.html", {
        "user_groups": user_groups,
        "active_group_id": request.session.get("active_group_id"),
        "code": request.GET.get("code", "").strip().upper(),
    })


@login_required
@require_safe
def user_stats(request, user_id: int, group_id=None):
    """
    Statistik pro User (sichtbar für alle User derselben aktiven Gruppe):
    - Pie: Tipps (Heim/Remis/Gast)
    - Pie: Treffer (Kein Treffer / Tendenz / Tordifferenz / Ergebnis)
    - Top 3: meistgetippte Ergebnisse
    - Bar: Top 10 Teams (meiste Punkte) & Flop 10 Teams (wenigste Punkte)
    - Getippte Ligatabelle aus seinen Tipps (Vergleich zur echten Tabelle)
    """
    membership = _require_group_membership(request, group_id)
    if not membership:
        return redirect("join_group")

    group = membership.group
    tournaments = _group_tournament_choices(group)
    league = next((tournament for tournament in tournaments if tournament.code == "ligapro"), None)
    if league is None:
        # Vor den Turniercodes gab es nur den Hauptwettbewerb der Gruppe.
        league = next((tournament for tournament in tournaments if not tournament.code), None)

    # Ziel-User muss Mitglied der aktiven Gruppe sein
    target_membership = get_object_or_404(
    GroupMembership.objects
    .select_related("user"),
    group=group,
    user_id=user_id,
)

    target_user = target_membership.user

    # Nur Spiele mit Ergebnis (sonst kann man keine Punkte/Tabellen berechnen)
    matches_with_result = Match.objects.filter(
        tournament_id__in=[tournament.id for tournament in tournaments],
        home_score__isnull=False,
        away_score__isnull=False,
    )

    preds = (
        Prediction.objects
        .filter(group=group, user=target_user, match__in=matches_with_result)
        .select_related("match")
    )

    tip_counts = Counter({"Heim": 0, "Remis": 0, "Gast": 0})
    hit_counts = Counter({"Kein Treffer": 0, "Tendenz": 0, "Tordifferenz": 0, "Ergebnis": 0})
    scoreline_counts = Counter()
    team_points = defaultdict(int)

    predicted_table = defaultdict(lambda: {
        "played": 0,
        "wins": 0,
        "draws": 0,
        "losses": 0,
        "gf": 0,
        "ga": 0,
        "points": 0,
    })

    def points_from_pred(h: int, a: int):
        if h > a:
            return 3, 0
        if h < a:
            return 0, 3
        return 1, 1

    for p in preds:
        m = p.match

        # leere Tipps ignorieren
        if p.pred_home is None or p.pred_away is None:
            continue

        # A) Heim/Remis/Gast
        if p.pred_home > p.pred_away:
            tip_counts["Heim"] += 1
        elif p.pred_home < p.pred_away:
            tip_counts["Gast"] += 1
        else:
            tip_counts["Remis"] += 1

        # B) Trefferkategorie
        pts = _prediction_points(m, p)
        score_category = (
            p.score_category
            or prediction_score_category(
                m,
                p,
            )
        )

        if pts is None or score_category is None:
            continue
        if score_category == Prediction.ScoreCategory.EXACT:
            hit_counts["Ergebnis"] += 1
        elif (
            score_category
            == Prediction.ScoreCategory.GOAL_DIFFERENCE
        ):
            hit_counts["Tordifferenz"] += 1
        elif score_category == Prediction.ScoreCategory.TENDENCY:
            hit_counts["Tendenz"] += 1
        else:
            hit_counts["Kein Treffer"] += 1

        # C) Scorelines
        scoreline_counts[f"{p.pred_home}:{p.pred_away}"] += 1

        # D) Team-Punkte
        team_points[m.home_team] += pts
        team_points[m.away_team] += pts

        # E) Predicted League Table
        if league is None or m.tournament_id != league.id:
            continue

        home = m.home_team
        away = m.away_team
        ph = int(p.pred_home)
        pa = int(p.pred_away)

        predicted_table[home]["played"] += 1
        predicted_table[away]["played"] += 1

        predicted_table[home]["gf"] += ph
        predicted_table[home]["ga"] += pa
        predicted_table[away]["gf"] += pa
        predicted_table[away]["ga"] += ph

        hp, ap = points_from_pred(ph, pa)
        predicted_table[home]["points"] += hp
        predicted_table[away]["points"] += ap

        if ph > pa:
            predicted_table[home]["wins"] += 1
            predicted_table[away]["losses"] += 1
        elif ph < pa:
            predicted_table[away]["wins"] += 1
            predicted_table[home]["losses"] += 1
        else:
            predicted_table[home]["draws"] += 1
            predicted_table[away]["draws"] += 1

    top_scores = scoreline_counts.most_common(3)

    team_points_items = list(team_points.items())
    top_teams = sorted(team_points_items, key=lambda x: (-x[1], x[0].lower()))[:10]
    bottom_teams = sorted(team_points_items, key=lambda x: (x[1], x[0].lower()))[:10]

    predicted_table_rows = []
    for team, st in predicted_table.items():
        gd = st["gf"] - st["ga"]
        predicted_table_rows.append({
            "team": team,
            "played": st["played"],
            "wins": st["wins"],
            "draws": st["draws"],
            "losses": st["losses"],
            "gf": st["gf"],
            "ga": st["ga"],
            "gd": gd,
            "points": st["points"],
        })

    predicted_table_rows.sort(key=lambda r: (-r["points"], -r["gd"], -r["gf"], r["team"].lower()))
    for i, r in enumerate(predicted_table_rows, start=1):
        r["pos"] = i

    return render(request, "tipping/user_stats.html", {
        "group": group,
        "target_user": target_user,

        "tip_counts": dict(tip_counts),
        "hit_counts": dict(hit_counts),

        "top_scores": top_scores,
        "top_teams": top_teams,
        "bottom_teams": bottom_teams,

        "predicted_league": league,
        "predicted_table_rows": predicted_table_rows,
        "total_predictions": sum(tip_counts.values()),
    })

@login_required
@require_http_methods(["GET", "POST"])
def create_group(request: HttpRequest):
    if request.method == "POST":
        form = GroupCreateForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    group = form.save(commit=False)
                    group.owner = request.user
                    group.save()
                    form.save_tournament_selections(
                        group
                    )

                    GroupMembership.objects.create(
                    user=request.user,
                    group=group,
                    is_creator=True,
    )

                request.session["active_group_id"] = group.id

                return redirect(f"{reverse('group_detail', args=[group.id])}#invitacion")

            except IntegrityError:
                messages.error(
                    request,
                    (
                        "No se pudo crear el grupo por un conflicto. "
                        "Inténtalo de nuevo."
                    ),
                )
        else:
            messages.error(request, "Revisa los datos introducidos.")
    else:
        form = GroupCreateForm()

    return render(request, "tipping/create_group.html", {"form": form})

@login_required
@require_safe
def my_groups(request):
    active_membership = _require_active_membership(request)

    active_group_id = (
        active_membership.group_id
        if active_membership
        else None
    )

    memberships = list(
        GroupMembership.objects
        .filter(user=request.user)
        .select_related(
            "group__tournament",
            "group__owner",
        )
        .prefetch_related(
            "group__tournament_selections__tournament",
        )
        .annotate(
            member_count=Count(
                "group__memberships",
                filter=Q(
                    group__memberships__is_active=True,
                ),
                distinct=True,
            )
        )
        .order_by(F("group__archived_at").asc(nulls_first=True), "group__name")
    )

    group_rows = []

    for membership in memberships:
        current_group = membership.group

        # owner ist die Hauptinformation.
        # is_creator bleibt als Fallback für ältere Datensätze.
        is_owner = (
            current_group.owner_id == request.user.id
            or (
                current_group.owner_id is None
                and membership.is_creator
            )
        )

        group_rows.append({
            "membership": membership,
            "group": current_group,
            "is_owner": is_owner,
            "is_co_admin": _is_group_co_admin(
                group=current_group,
                membership=membership,
            ),
            "is_active": (
                current_group.id == active_group_id
            ),
            "member_count": membership.member_count,
        })

    return render(
        request,
        "tipping/my_groups.html",
        {
            "group": (
                active_membership.group
                if active_membership
                else None
            ),
            "group_rows": group_rows,
            "active_group_id": active_group_id,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def start_group_season(request, group_id):
    membership = _require_group_membership(request, group_id)
    if not _is_group_owner(group=membership.group, membership=membership):
        raise Http404

    previous = membership.group
    form = NextSeasonForm(
        request.POST if request.method == "POST" else None,
        previous_group=previous,
        initial={"name": previous.name},
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                previous = Group.objects.select_for_update().get(pk=group_id)
                membership = GroupMembership.objects.filter(group=previous, user=request.user).first()
                if not _is_group_owner(group=previous, membership=membership):
                    raise Http404
                if previous.archived_at is not None:
                    successor = Group.objects.filter(previous_season_group=previous).first()
                    if successor is None:
                        raise Http404
                    return redirect("group_detail", group_id=successor.id)

                draft = form.save(commit=False)
                next_group = start_next_season(
                    previous, draft, list(form.cleaned_data["tournaments"]), owner=request.user,
                )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            request.session["active_group_id"] = next_group.id
            messages.success(request, "La nueva temporada está lista. Los resultados anteriores siguen en el historial.")
            return redirect("group_detail", group_id=next_group.id)

    if previous.archived_at is not None:
        raise Http404
    return render(request, "tipping/start_group_season.html", {
        "group": previous,
        "form": form,
        "has_unfinished_fixtures": has_unfinished_fixtures(previous),
    })


@login_required
@require_http_methods(["GET", "POST"])
def group_detail(
    request: HttpRequest,
    group_id: int,
):
    membership = get_object_or_404(
        GroupMembership.objects
        .select_related(
            "group__tournament",
            "group__owner",
            "group__branding",
            "group__scoring_settings",
        )
        .prefetch_related(
            "group__tournament_selections__tournament",
        ),
        group_id=group_id,
        user=request.user,
    )

    group = membership.group
    if group.archived_at is not None:
        if request.method == "POST":
            raise Http404
        return redirect("group_standings", group_id=group.id)
    is_owner = _is_group_owner(
        group=group,
        membership=membership,
    )
    is_co_admin = _is_group_co_admin(
        group=group,
        membership=membership,
    )
    can_manage_group = is_owner or is_co_admin
    co_admin_feature_available = group_has_entitlement(
        group,
        "co_admins",
    )
    advanced_stats_feature_available = group_has_entitlement(
        group,
        "advanced_stats",
    )
    scoring_feature_available = group_has_entitlement(
        group,
        "custom_scoring",
    )

    branding_feature_available = group_has_entitlement(
        group,
        "branding",
    )
    scoring_settings = ensure_group_scoring_settings(
        group
    )
    group_branding = get_visible_group_branding(group)
    form_action = (
        request.POST.get("form_action", "")
        if request.method == "POST"
        else ""
    )
    branding_submission = form_action == "branding"
    branding_reset_submission = (
        form_action == "branding_reset"
    )
    branding_form_action = (
        branding_submission
        or branding_reset_submission
    )
    scoring_submission = form_action == "scoring"

    settings_form = GroupSettingsForm(
        (
            request.POST
            if request.method == "POST"
            and not branding_form_action
            and not scoring_submission
            else None
        ),
        instance=group,
    )

    branding_form = None
    scoring_form = None

    if branding_feature_available and can_manage_group:
        branding_form = GroupBrandingForm(
            request.POST if branding_submission else None,
            request.FILES if branding_submission else None,
            instance=(
                group_branding
                or GroupBranding(group=group)
            ),
        )

    if (
        is_owner
        and scoring_feature_available
        and not scoring_settings.is_locked
        and not scoring_submission
    ):
        scoring_form = GroupScoringSettingsForm(
            instance=scoring_settings,
        )

    if request.method == "POST":
        if not can_manage_group:
            messages.error(
                request,
                (
                    "No tienes permiso para cambiar "
                    "la configuración de este grupo."
                ),
            )
            return redirect(
                "group_detail",
                group_id=group.id,
            )

        if branding_form_action:
            if not branding_feature_available:
                messages.error(
                    request,
                    (
                        "La personalización requiere un "
                        "plan Club activo."
                    ),
                )
                return redirect(
                    "group_detail",
                    group_id=group.id,
                )

            if branding_reset_submission:
                if group_branding is not None:
                    group_branding.delete()

                messages.success(
                    request,
                    "Se restauró el diseño estándar de Puntero.",
                )
                return redirect(
                    "group_detail",
                    group_id=group.id,
                )

            if branding_form.is_valid():
                branding = branding_form.save(
                    commit=False
                )
                branding.group = group
                branding.save()

                messages.success(
                    request,
                    "La imagen de marca fue guardada.",
                )
                return redirect(
                    "group_detail",
                    group_id=group.id,
                )

            messages.error(
                request,
                "Revisa la imagen de marca del grupo.",
            )
        elif scoring_submission:
            if not is_owner:
                messages.error(
                    request,
                    (
                        "Solo el administrador del grupo puede "
                        "cambiar el sistema de puntuación."
                    ),
                )
                return redirect(
                    "group_detail",
                    group_id=group.id,
                )

            if not scoring_feature_available:
                messages.error(
                    request,
                    (
                        "La puntuación configurable requiere un "
                        "plan Plus o Club activo."
                    ),
                )
                return redirect(
                    "group_detail",
                    group_id=group.id,
                )

            with transaction.atomic():
                locked_settings = (
                    GroupScoringSettings.objects
                    .select_for_update()
                    .get(group=group)
                )

                has_predictions = (
                    Prediction.objects
                    .filter(
                        group=group,
                        pred_home__isnull=False,
                        pred_away__isnull=False,
                    )
                    .exists()
                )

                if (
                    has_predictions
                    and locked_settings.locked_at is None
                ):
                    locked_settings.locked_at = timezone.now()
                    GroupScoringSettings.objects.filter(
                        pk=locked_settings.pk,
                    ).update(
                        locked_at=locked_settings.locked_at,
                        updated_at=timezone.now(),
                    )

                if locked_settings.is_locked:
                    messages.error(
                        request,
                        (
                            "El sistema de puntuación quedó bloqueado "
                            "con el primer pronóstico del grupo."
                        ),
                    )
                    return redirect(
                        "group_detail",
                        group_id=group.id,
                    )

                scoring_form = GroupScoringSettingsForm(
                    request.POST,
                    instance=locked_settings,
                )

                if scoring_form.is_valid():
                    scoring_form.save()

                    messages.success(
                        request,
                        "El sistema de puntuación fue guardado.",
                    )
                    return redirect(
                        "group_detail",
                        group_id=group.id,
                    )

            messages.error(
                request,
                "Revisa el sistema de puntuación.",
            )
        elif settings_form.is_valid():
            settings_form.save()

            messages.success(
                request,
                "La configuración del grupo fue guardada.",
            )
            return redirect(
                "group_detail",
                group_id=group.id,
            )

        else:
            messages.error(
                request,
                "Revisa la configuración del grupo.",
            )

    member_memberships = list(
        GroupMembership.objects
        .filter(group=group)
        .select_related("user")
        .order_by("joined_at", "id")
    )
    standings_by_user_id = {
        standing.user_id: standing
        for standing in (
            GroupStanding.objects
            .filter(group=group)
        )
    }

    bonus_lock_time = get_bonus_lock_time(
        group.tournament
    )
    bonus_reveal = bool(
        bonus_lock_time
        and timezone.now() >= bonus_lock_time
    )

    member_rows = []

    for member_membership in member_memberships:
        standing = standings_by_user_id.get(
            member_membership.user_id
        )
        points = 0
        matchday_wins = 0

        if standing is not None:
            points = (
                standing.total_points
                if bonus_reveal
                else standing.match_points
            ) or 0
            matchday_wins = (
                standing.matchday_wins or 0
            )

        display_name = (
            member_membership.user.username.strip()
            if member_membership.user.username
            else ""
        )

        if not display_name:
            display_name = (
                f"Jugador {member_membership.user_id}"
            )

        member_is_owner = _is_group_owner(
            group=group,
            membership=member_membership,
        )
        member_is_co_admin = _is_group_co_admin(
            group=group,
            membership=member_membership,
        )

        member_rows.append(
            {
                "membership": member_membership,
                "display_name": display_name,
                "points": points,
                "matchday_wins": matchday_wins,
                "is_owner": member_is_owner,
                "is_co_admin": member_is_co_admin,
                "is_co_admin_assigned": (
                    member_membership.is_co_admin
                ),
                "can_remove": (
                    can_manage_group
                    and not member_is_owner
                    and (
                        is_owner
                        or not member_membership.is_co_admin
                    )
                ),
            }
        )

    member_rows.sort(
        key=lambda row: (
            -row["points"],
            -row["matchday_wins"],
            row["display_name"].casefold(),
            row["membership"].user_id,
        )
    )

    previous_ranking_key = None
    current_rank = 0

    for index, row in enumerate(
        member_rows,
        start=1,
    ):
        ranking_key = (
            row["points"],
            row["matchday_wins"],
        )

        if ranking_key != previous_ranking_key:
            current_rank = index
            previous_ranking_key = ranking_key

        row["rank"] = current_rank

    invite_url = request.build_absolute_uri(reverse("group_invitation", args=[group.join_code]))

    return render(
        request,
        "tipping/group_detail.html",
        {
            "group": group,
            "group_branding": group_branding,
            "membership": membership,
            "is_owner": is_owner,
            "is_co_admin": is_co_admin,
            "can_manage_group": can_manage_group,
            "co_admin_feature_available": (
                co_admin_feature_available
            ),
            "advanced_stats_feature_available": (
                advanced_stats_feature_available
            ),
            "branding_feature_available": (
                branding_feature_available
            ),
            "scoring_feature_available": (
                scoring_feature_available
            ),
            "previous_season_visible": bool(
                group.previous_season_group_id
                and GroupMembership.objects.filter(
                    user=request.user, group_id=group.previous_season_group_id,
                ).exists()
            ),
            "is_active": (
                request.session.get("active_group_id")
                == group.id
            ),
            "settings_form": settings_form,
            "branding_form": branding_form,
            "scoring_settings": scoring_settings,
            "scoring_form": scoring_form,
            "member_rows": member_rows,
            "member_count": len(member_rows),
            "invite_url": invite_url,
            "bonus_reveal": bonus_reveal,
            "transfer_candidates": [
                row
                for row in member_rows
                if row["membership"].user_id
                != request.user.id
            ],
        },
    )


@login_required
@require_safe
@never_cache
def group_branding_css(
    request: HttpRequest,
    group_id: int,
):
    """Liefert validierte Gruppenfarben ohne Inline-CSS aus."""

    membership = get_object_or_404(
        GroupMembership.objects.select_related(
            "group__branding",
        ),
        group_id=group_id,
        user=request.user,
    )
    group = membership.group
    preview = request.GET.get("preview") == "1"

    if not group_has_entitlement(group, "branding"):
        raise Http404

    branding = get_visible_group_branding(group)

    if preview and not (
        _is_group_owner(
            group=group,
            membership=membership,
        )
        or _is_group_co_admin(
            group=group,
            membership=membership,
        )
    ):
        raise Http404

    if not preview and branding is None:
        raise Http404

    style = (
        branding_style_from_query(request.GET)
        if preview
        else branding_style_from_object(branding)
    )
    response = HttpResponse(
        render_group_branding_css(
            style,
            preview=preview,
        ),
        content_type="text/css; charset=utf-8",
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@require_POST
def rotate_group_join_code(
    request: HttpRequest,
    group_id: int,
):
    with transaction.atomic():
        group = get_object_or_404(
            Group.objects.select_for_update(),
            pk=group_id,
            archived_at__isnull=True,
        )
        membership = (
            GroupMembership.objects
            .filter(
                group=group,
                user=request.user,
            )
            .first()
        )

        if not _can_manage_group(
            group=group,
            membership=membership,
        ):
            messages.error(
                request,
                (
                    "No tienes permiso para renovar "
                    "el código de este grupo."
                ),
            )
            return redirect("my_groups")

        group.rotate_join_code()

    messages.success(
        request,
        (
            "Se creó un nuevo código de acceso. "
            "El código anterior ya no funciona."
        ),
    )
    return redirect(
        "group_detail",
        group_id=group.id,
    )


@login_required
@require_POST
def remove_group_member(
    request: HttpRequest,
    group_id: int,
    user_id: int,
):
    with transaction.atomic():
        group = get_object_or_404(
            Group.objects.select_for_update(),
            pk=group_id,
            archived_at__isnull=True,
        )
        current_membership = (
            GroupMembership.objects
            .filter(
                group=group,
                user=request.user,
            )
            .first()
        )

        current_is_owner = _is_group_owner(
            group=group,
            membership=current_membership,
        )

        if not _can_manage_group(
            group=group,
            membership=current_membership,
        ):
            messages.error(
                request,
                (
                    "No tienes permiso para eliminar "
                    "participantes de este grupo."
                ),
            )
            return redirect("my_groups")

        target_membership = (
            GroupMembership.objects
            .select_for_update()
            .select_related("user")
            .filter(
                group=group,
                user_id=user_id,
            )
            .first()
        )

        if target_membership is None:
            messages.error(
                request,
                "El participante ya no pertenece al grupo.",
            )
            return redirect(
                "group_detail",
                group_id=group.id,
            )

        if _is_group_owner(
            group=group,
            membership=target_membership,
        ):
            messages.error(
                request,
                (
                    "El administrador no puede eliminarse. "
                    "Primero debe transferir la administración."
                ),
            )
            return redirect(
                "group_detail",
                group_id=group.id,
            )

        if (
            target_membership.is_co_admin
            and not current_is_owner
        ):
            messages.error(
                request,
                (
                    "Solo el administrador principal puede eliminar "
                    "a otro coadministrador."
                ),
            )
            return redirect(
                "group_detail",
                group_id=group.id,
            )

        display_name = (
            target_membership.user.username.strip()
            if target_membership.user.username
            else ""
        ) or f"Jugador {target_membership.user_id}"

        # Die Mitgliedschaft wird deaktiviert. Tipp- und Bonusdaten
        # bleiben für einen späteren, bewussten Wiedereintritt erhalten.
        target_membership.is_active = False
        target_membership.is_co_admin = False
        target_membership.removed_at = timezone.now()
        target_membership.save(
            update_fields=[
                "is_active",
                "is_co_admin",
                "removed_at",
            ]
        )

        # Der entfernte Nutzer soll mit einem zuvor bekannten Code nicht
        # unmittelbar wieder beitreten können.
        group.rotate_join_code()

    messages.success(
        request,
        (
            f"{display_name} fue eliminado del grupo. "
            "Sus pronósticos se conservaron y el código "
            "de acceso fue renovado."
        ),
    )
    return redirect(
        "group_detail",
        group_id=group.id,
    )


@login_required
@require_POST
def set_group_co_admin(
    request: HttpRequest,
    group_id: int,
    user_id: int,
):
    action = request.POST.get("action", "").strip()

    if action not in {"grant", "revoke"}:
        messages.error(
            request,
            "La acción de coadministrador no es válida.",
        )
        return redirect(
            "group_detail",
            group_id=group_id,
        )

    with transaction.atomic():
        group = get_object_or_404(
            Group.objects.select_for_update(),
            pk=group_id,
            archived_at__isnull=True,
        )
        current_membership = (
            GroupMembership.objects
            .filter(
                group=group,
                user=request.user,
            )
            .first()
        )

        if not _is_group_owner(
            group=group,
            membership=current_membership,
        ):
            messages.error(
                request,
                (
                    "Solo el administrador principal puede cambiar "
                    "los coadministradores."
                ),
            )
            return redirect("my_groups")

        target_membership = (
            GroupMembership.objects
            .select_for_update()
            .select_related("user")
            .filter(
                group=group,
                user_id=user_id,
            )
            .first()
        )

        if target_membership is None:
            messages.error(
                request,
                "El participante ya no pertenece al grupo.",
            )
            return redirect(
                "group_detail",
                group_id=group.id,
            )

        if _is_group_owner(
            group=group,
            membership=target_membership,
        ):
            messages.error(
                request,
                (
                    "El administrador principal no necesita el rol "
                    "de coadministrador."
                ),
            )
            return redirect(
                "group_detail",
                group_id=group.id,
            )

        if (
            action == "grant"
            and not group_has_entitlement(
                group,
                "co_admins",
            )
        ):
            messages.error(
                request,
                (
                    "Los coadministradores están disponibles en los "
                    "planes Plus y Club."
                ),
            )
            return redirect(
                "group_detail",
                group_id=group.id,
            )

        should_be_co_admin = action == "grant"
        target_membership.is_co_admin = should_be_co_admin
        target_membership.save(
            update_fields=["is_co_admin"],
        )

        display_name = (
            target_membership.user.username.strip()
            if target_membership.user.username
            else ""
        ) or f"Jugador {target_membership.user_id}"

    if should_be_co_admin:
        messages.success(
            request,
            f"{display_name} ahora es coadministrador del grupo.",
        )
    else:
        messages.success(
            request,
            f"{display_name} ya no es coadministrador del grupo.",
        )

    return redirect(
        "group_detail",
        group_id=group.id,
    )
    
@login_required
@require_POST
def transfer_group_ownership(
    request,
    group_id,
):
    new_owner_id = _parse_positive_database_id(
        request.POST.get("new_owner_id")
    )

    if new_owner_id is None:
        messages.error(
            request,
            (
                "Selecciona un nuevo "
                "administrador válido."
            ),
        )
        return redirect("my_groups")

    with transaction.atomic():
        current_group = get_object_or_404(
            Group.objects.select_for_update(),
            id=group_id,
        )

        current_membership = (
            GroupMembership.objects
            .filter(
                group=current_group,
                user=request.user,
            )
            .first()
        )

        is_owner = (
            current_group.owner_id
            == request.user.id
            or (
                current_group.owner_id is None
                and current_membership is not None
                and current_membership.is_creator
            )
        )

        if not is_owner:
            messages.error(
                request,
                (
                    "No tienes permiso para "
                    "administrar este grupo."
                ),
            )
            return redirect("my_groups")

        if new_owner_id == request.user.id:
            messages.error(
                request,
                (
                    "Ya eres el administrador "
                    "de este grupo."
                ),
            )
            return redirect("my_groups")

        new_owner_membership = (
            GroupMembership.objects
            .select_for_update()
            .select_related("user")
            .filter(
                group=current_group,
                user_id=new_owner_id,
            )
            .first()
        )

        if not new_owner_membership:
            messages.error(
                request,
                (
                    "El nuevo administrador debe "
                    "ser miembro del grupo."
                ),
            )
            return redirect("my_groups")

        # Zuerst den eigentlichen Eigentümer ändern.
        current_group.owner = (
            new_owner_membership.user
        )

        current_group.save(
            update_fields=["owner"],
        )

        # Das aktuelle Gruppenobjekt mit dem
        # neuen Eigentümer verwenden.
        new_owner_membership.group = (
            current_group
        )

        GroupMembership.objects.filter(
            group=current_group,
        ).update(
            is_creator=False,
        )

        new_owner_membership.is_creator = True
        new_owner_membership.is_co_admin = False

        new_owner_membership.save(
            update_fields=[
                "is_creator",
                "is_co_admin",
            ],
        )

        new_owner_name = (
            new_owner_membership.user.username
            or f"Jugador {new_owner_membership.user_id}"
        )

        group_name = current_group.name

    messages.success(
        request,
        (
            f"La administración de «{group_name}» "
            f"fue transferida a {new_owner_name}."
        ),
    )

    return redirect(
        "group_detail",
        group_id=current_group.id,
    )

@login_required
@require_POST
def delete_group(request, group_id):
    confirmation = (
        request.POST
        .get("confirmation", "")
        .strip()
    )

    with transaction.atomic():
        current_group = get_object_or_404(
            Group.objects
            .select_for_update(),
            id=group_id,
        )

        current_membership = (
            GroupMembership.objects
            .filter(
                group=current_group,
                user=request.user,
            )
            .first()
        )

        is_owner = (
            current_group.owner_id == request.user.id
            or (
                current_group.owner_id is None
                and current_membership is not None
                and current_membership.is_creator
            )
        )

        if not is_owner:
            messages.error(
                request,
                "No tienes permiso para eliminar este grupo.",
            )
            return redirect("my_groups")

        if confirmation != current_group.name:
            messages.error(
                request,
                (
                    "El nombre introducido no coincide con "
                    "el nombre del grupo."
                ),
            )
            return redirect("my_groups")

        group_name = current_group.name

        was_active_group = (
            request.session.get("active_group_id")
            == current_group.id
        )

        # Sämtliche abhängigen Daten werden über die
        # CASCADE-Beziehungen gelöscht. Die Signale
        # erkennen den Ursprung Group und starten keine
        # unnötigen Read-Model-Neuberechnungen.
        current_group.delete()

    # Falls die aktive Gruppe gelöscht wurde,
    # eine andere Mitgliedschaft aktivieren.
    if was_active_group:
        next_membership = (
            GroupMembership.objects
            .filter(user=request.user)
            .select_related("group")
            .order_by("id")
            .first()
        )

        if next_membership:
            request.session["active_group_id"] = (
                next_membership.group_id
            )
        else:
            request.session.pop(
                "active_group_id",
                None,
            )

    messages.success(
        request,
        f"El grupo «{group_name}» fue eliminado permanentemente.",
    )

    return redirect("my_groups")

@login_required
@require_POST
def set_active_group(request: HttpRequest):
    group_id = _parse_positive_database_id(
        request.POST.get("group_id")
    )

    if group_id is None:
        messages.error(
            request,
            "El grupo seleccionado no es válido.",
        )
        return redirect("dashboard")

    membership = (
        GroupMembership.objects
        .filter(
            user=request.user,
            group_id=group_id,
            group__archived_at__isnull=True,
        )
        .select_related("group")
        .first()
    )

    if not membership:
        messages.error(
            request,
            "No perteneces a este grupo.",
        )
        return redirect("dashboard")

    request.session["active_group_id"] = (
        membership.group_id
    )

    messages.success(
        request,
        (
            "Grupo activo: "
            f"{membership.group.name}"
        ),
    )

    next_url = request.POST.get("next", "")

    if (
        next_url
        and url_has_allowed_host_and_scheme(
            url=next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        )
    ):
        try:
            route = resolve(urlsplit(next_url).path)
        except Resolver404:
            route = None
        if route and route.kwargs.get("group_id"):
            if route.url_name in {"group_tip_redirect", "group_matchday", "group_standings"}:
                return redirect(route.url_name, group_id=group_id)
            return redirect("dashboard")
        return redirect(next_url)

    return redirect("dashboard")

@login_required
@require_POST
def leave_group(request, group_id):
    with transaction.atomic():
        # Gruppe und Mitgliedschaft separat sperren.
        # So enthält SELECT FOR UPDATE keinen Join auf
        # den optionalen Eigentümer der Gruppe.
        group = get_object_or_404(
            Group.objects.select_for_update(),
            pk=group_id,
            archived_at__isnull=True,
        )

        membership = get_object_or_404(
            GroupMembership.objects.select_for_update(),
            user=request.user,
            group=group,
        )

        is_owner = (
            group.owner_id == request.user.id
            or (
                group.owner_id is None
                and membership.is_creator
            )
        )

        if is_owner:
            messages.error(
                request,
                (
                    "No puedes abandonar un grupo "
                    "que administras. Primero debes "
                    "transferir la administración "
                    "o eliminar el grupo."
                ),
            )
            return redirect("my_groups")

        was_active_group = (
            request.session.get(
                "active_group_id"
            )
            == group.id
        )

        group_name = group.name

        # Einzelne Tipp- und Bonus-Rebuilds wären bei
        # dieser Sammellöschung redundant. Das direkte
        # Löschen der Mitgliedschaft startet anschließend
        # genau einen vollständigen Gruppen-Rebuild.
        with suppress_read_model_delete_signals():
            Prediction.objects.filter(
                user=request.user,
                group=group,
            ).delete()

            BonusPrediction.objects.filter(
                user=request.user,
                group=group,
            ).delete()

        membership.delete()

    if was_active_group:
        next_membership = (
            GroupMembership.objects
            .filter(user=request.user)
            .select_related("group")
            .order_by("id")
            .first()
        )

        if next_membership:
            request.session[
                "active_group_id"
            ] = next_membership.group_id

        else:
            request.session.pop(
                "active_group_id",
                None,
            )

    messages.success(
        request,
        (
            f"Has abandonado el grupo "
            f"«{group_name}»."
        ),
    )

    return redirect("my_groups")

@login_required
@require_http_methods(["GET", "POST"])
def delete_account(request):
    """
    Löscht das Benutzerkonto dauerhaft.

    Die Löschung ist nicht möglich, solange der Benutzer
    Eigentümer oder ursprünglicher Ersteller einer Gruppe ist.
    """

    # Regulär zugeordnete eigene Gruppen sowie ältere Gruppen,
    # bei denen owner noch leer ist, der Nutzer aber is_creator ist.
    owned_groups = (
        Group.objects
        .filter(archived_at__isnull=True)
        .filter(
            Q(owner=request.user)
            | Q(
                owner__isnull=True,
                memberships__user=request.user,
                memberships__is_creator=True,
                memberships__is_active=True,
            )
        )
        .select_related("tournament")
        .distinct()
        .order_by("name")
    )

    account_can_be_deleted = not owned_groups.exists()

    if request.method == "POST":
        # Die Berechtigung serverseitig erneut prüfen.
        if not account_can_be_deleted:
            messages.error(
                request,
                (
                    "No puedes eliminar tu cuenta mientras "
                    "administras uno o varios grupos. "
                    "Primero debes transferir la administración "
                    "o eliminar esos grupos."
                ),
            )

            return redirect("delete_account")

        form = DeleteAccountForm(
            request.POST,
            user=request.user,
        )

        if form.is_valid():
            user = request.user

            affected_group_ids = tuple(
                GroupMembership.objects
                .filter(
                    user=user,
                )
                .values_list(
                    "group_id",
                    flat=True,
                )
                .distinct()
                .order_by(
                    "group_id",
                )
            )

            with transaction.atomic():
                # Persönliche Daten werden über die
                # CASCADE-Beziehungen gelöscht. Die
                # Löschsignale erkennen den Ursprung User
                # und starten keine Einzel-Rebuilds.
                user.delete()

                def rebuild_affected_groups():
                    for group_id in affected_group_ids:
                        rebuild_group_after_membership_change(
                            group_id=group_id,
                        )

                # Nach erfolgreichem Commit jede noch
                # vorhandene Gruppe genau einmal aktualisieren.
                transaction.on_commit(
                    rebuild_affected_groups
                )

            # Sitzung vollständig beenden.
            logout(request)

            # Die Nachricht erst nach logout erzeugen, damit sie in
            # der neuen anonymen Sitzung erhalten bleibt.
            messages.success(
                request,
                "Tu cuenta fue eliminada permanentemente.",
            )

            return redirect("account_login")

    else:
        form = DeleteAccountForm(
            user=request.user,
        )

    active_membership = _require_active_membership(request)

    return render(
        request,
        "tipping/delete_account.html",
        {
            "group": (
                active_membership.group
                if active_membership
                else None
            ),
            "form": form,
            "owned_groups": owned_groups,
            "account_can_be_deleted": account_can_be_deleted,
        },
    )



@login_required
@require_http_methods(["GET", "POST"])
def bonus_tips(request, group_id=None):
    if group_id is None and request.method == "POST":
        messages.warning(request, "Vuelve a abrir la página para guardar tus pronósticos en el grupo correcto.")
        return redirect("bonus_tips")
    membership = _require_group_membership(request, group_id)

    if not membership:
        return redirect("join_group")

    group = membership.group
    tournament = group.tournament

    if group.archived_at is not None:
        return redirect(f"{reverse('group_matchday', args=[group.id])}?tab=bonus")

    bonus_lock_time = get_bonus_lock_time(
        tournament
    )

    # Frühe Prüfung für die normale Seitennavigation.
    if (
        bonus_lock_time
        and timezone.now() >= bonus_lock_time
    ):
        messages.error(
            request,
            (
                "Los pronósticos especiales "
                "ya están cerrados."
            ),
        )

        return redirect(f"{reverse('group_matchday', args=[group.id])}?tab=bonus")

    existing_predictions = (
        BonusPrediction.objects
        .filter(
            user=request.user,
            group=group,
            tournament=tournament,
        )
    )

    initial = {
        prediction.bonus_type: prediction.value
        for prediction in existing_predictions
    }

    if request.method == "POST":
        form = BonusPredictionForm(
            request.POST,
            tournament=tournament,
        )

        if form.is_valid():
            with transaction.atomic():
                locked_group = _lock_playing_group(group.id)
                if locked_group is None or locked_group.tournament_id != tournament.id:
                    raise Http404
                if not GroupMembership.objects.select_for_update().filter(pk=membership.pk).exists():
                    raise Http404

                # Turnier und erstes Spiel während der
                # abschließenden Fristprüfung sperren.
                locked_tournament = (
                    Tournament.objects
                    .select_for_update()
                    .get(pk=tournament.pk)
                )

                first_match = (
                    Match.objects
                    .select_for_update()
                    .filter(
                        tournament=locked_tournament,
                        kickoff__isnull=False,
                    )
                    .order_by("kickoff")
                    .first()
                )

                current_lock_time = (
                    first_match.kickoff
                    if first_match
                    else locked_tournament.season_start
                )

                # Frist unmittelbar vor dem Schreiben
                # erneut serverseitig kontrollieren.
                if (
                    current_lock_time
                    and timezone.now()
                    >= current_lock_time
                ):
                    messages.error(
                        request,
                        (
                            "Los pronósticos especiales "
                            "ya están cerrados."
                        ),
                    )

                    return redirect(
                        (
                            f"{reverse('group_matchday', args=[group.id])}"
                            "?tab=bonus"
                        )
                    )

                allowed_bonus_types = {
                    bonus_type
                    for bonus_type, _label
                    in BonusPrediction.BONUS_TYPES
                }

                for bonus_type in allowed_bonus_types:
                    value = form.cleaned_data.get(
                        bonus_type
                    )

                    if value is None:
                        continue

                    BonusPrediction.objects.update_or_create(
                        user=request.user,
                        group=group,
                        tournament=locked_tournament,
                        bonus_type=bonus_type,
                        defaults={
                            "value": value,
                        },
                    )

            messages.success(
                request,
                (
                    "Los pronósticos especiales "
                    "se guardaron correctamente."
                ),
            )

            return redirect("group_bonus_tips", group_id=group.id)

    else:
        form = BonusPredictionForm(
            initial=initial,
            tournament=tournament,
        )

    return render(
        request,
        "tipping/bonus.html",
        {
            "group": group,
            "form": form,
            "bonus_lock_time": bonus_lock_time,
        },
    )
