from collections import defaultdict
from urllib.parse import urlencode

from django.db.models import Q
from django.urls import reverse

from .models import GroupMembership, Match, Prediction


def open_matches(start, end):
    return Match.objects.filter(
        kickoff__gt=start,
        kickoff__lte=end,
        home_score__isnull=True,
        away_score__isnull=True,
        matchday__isnull=False,
    ).exclude(source_status__in=Match.BLOCKED_TIP_STATUSES)


def pending_predictions_by_user(matches, user_ids, *, exclude_deliveries=()):
    matches_by_tournament = defaultdict(list)
    for match in matches:
        matches_by_tournament[match.tournament_id].append(match)
    if not matches_by_tournament or not user_ids:
        return {}

    memberships = list(
        GroupMembership.objects.filter(user_id__in=user_ids, group__archived_at__isnull=True)
        .filter(
            Q(group__tournament_id__in=matches_by_tournament)
            | Q(group__tournament_selections__tournament_id__in=matches_by_tournament)
        )
        .select_related("group", "group__tournament")
        .prefetch_related("group__tournament_selections")
        .order_by("user_id", "group_id")
        .distinct()
    )
    complete = set(
        Prediction.objects.filter(
            user_id__in=user_ids,
            group_id__in={membership.group_id for membership in memberships},
            match_id__in=[match.id for match in matches],
            pred_home__isnull=False,
            pred_away__isnull=False,
        ).values_list("user_id", "group_id", "match_id")
    )
    complete.update(exclude_deliveries)

    pending = defaultdict(list)
    for membership in memberships:
        for tournament_id in membership.group.selected_tournament_ids():
            for match in matches_by_tournament.get(tournament_id, ()):
                if (membership.user_id, membership.group_id, match.id) not in complete:
                    pending[membership.user_id].append((membership, match))
    return pending


def match_tip_url(group_id, match):
    path = reverse("group_tip_redirect", args=[group_id])
    query = urlencode({"competition": match.tournament_id, "md": match.matchday})
    return f"{path}?{query}"
