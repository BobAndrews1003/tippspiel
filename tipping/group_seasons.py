from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .membership_processing import rebuild_group_after_membership_change
from .models import (
    Group,
    GroupMembership,
    GroupTournamentSelection,
    Match,
)


def has_unfinished_fixtures(group):
    return (
        Match.objects.filter(tournament_id__in=group.selected_tournament_ids())
        .exclude(source_status=Match.SourceStatus.CANCELLED)
        .filter(Q(home_score__isnull=True) | Q(kickoff__gt=timezone.now()))
        .exists()
    )


def start_next_season(previous, draft, competitions, *, owner):
    """Create a fresh scoring scope and preserve the previous season for members."""
    if draft.tournament.season_id is None:
        raise ValidationError("Selecciona competiciones de una temporada posterior.")
    previous_year = previous.tournament.season.year if previous.tournament.season_id else None
    next_year = draft.tournament.season.year
    if not next_year or (previous_year is not None and next_year <= previous_year):
        raise ValidationError("Selecciona competiciones de una temporada posterior.")
    if not draft.tournament.season.is_open_for_groups or not all(item.is_selectable for item in competitions):
        raise ValidationError("La temporada o las competiciones ya no están disponibles.")
    if has_unfinished_fixtures(previous):
        raise ValidationError("Quedan partidos sin resultado en la temporada anterior.")

    draft.previous_season_group = previous
    draft.owner = owner
    draft.join_enabled = previous.join_enabled
    # A season change carries the group forward. A paid plan can be
    # assigned independently for the new season in the existing admin.
    draft.save()

    GroupTournamentSelection.objects.bulk_create([
        GroupTournamentSelection(group=draft, tournament=tournament, sort_order=order)
        for order, tournament in enumerate(competitions, start=1)
        if tournament.id != draft.tournament_id
    ])
    GroupMembership.objects.bulk_create([
        GroupMembership(
            group=draft,
            user_id=member.user_id,
            is_creator=member.user_id == owner.id,
        )
        for member in GroupMembership.objects.filter(group=previous, user__is_active=True)
    ])

    Group.objects.filter(pk=previous.id).update(archived_at=timezone.now(), join_enabled=False)
    transaction.on_commit(lambda: rebuild_group_after_membership_change(group_id=draft.id))
    return draft
