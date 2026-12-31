import csv
from collections import defaultdict
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from tipping.models import Match, Season, Tournament, TournamentStage
from tipping.team_names import canonical_team_name
from tipping.tournament_stages import ensure_default_stages


MATCHDAYS = range(1, 31)
ECUADOR_TIMEZONE = ZoneInfo("America/Guayaquil")


def read_fixtures(path):
    fixtures = {}
    teams_by_matchday = defaultdict(set)
    pairs = set()

    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != ["matchday", "home_team", "away_team", "kickoff"]:
            raise CommandError("Der LigaPro-Spielplan hat eine ungültige Kopfzeile.")

        for row in reader:
            line_error = f"Ungültige Spielplan-Zeile {reader.line_num}."
            try:
                matchday = int(row["matchday"])
                home = canonical_team_name(row["home_team"].strip())
                away = canonical_team_name(row["away_team"].strip())
                kickoff = datetime.fromisoformat(row["kickoff"]) if row["kickoff"] else None
            except (AttributeError, ValueError, TypeError) as exc:
                raise CommandError(line_error) from exc

            round_teams = teams_by_matchday[matchday]
            if (
                None in row
                or row["kickoff"] is None
                or matchday not in MATCHDAYS
                or not (0 < len(home) <= 80 and 0 < len(away) <= 80)
                or home == away
                or home in round_teams
                or away in round_teams
                or (home, away) in pairs
                or (kickoff and (kickoff.year != 2027 or timezone.is_naive(kickoff)))
            ):
                raise CommandError(line_error)

            round_teams.update((home, away))
            pairs.add((home, away))
            fixtures[(matchday, home, away)] = kickoff

    teams = teams_by_matchday[1]
    if len(teams) != 16 or any(teams_by_matchday[day] != teams for day in MATCHDAYS):
        raise CommandError("Erwartet werden 30 Spieltage mit denselben 16 Teams.")

    return fixtures


def read_round_starts(path):
    starts = {}
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != ["matchday", "first_date"]:
            raise CommandError("Die LigaPro-Spieltagsdaten haben eine ungültige Kopfzeile.")
        for row in reader:
            line_error = f"Ungültiges LigaPro-Spieltagsdatum in Zeile {reader.line_num}."
            try:
                matchday = int(row["matchday"])
                first_date = date.fromisoformat(row["first_date"])
            except (TypeError, ValueError) as exc:
                raise CommandError(line_error) from exc
            if None in row or matchday not in MATCHDAYS or matchday in starts or first_date.year != 2027:
                raise CommandError(line_error)
            starts[matchday] = datetime.combine(first_date, time.min, ECUADOR_TIMEZONE)

    if set(starts) != set(MATCHDAYS) or any(
        starts[day] >= starts[day + 1] for day in MATCHDAYS[:-1]
    ):
        raise CommandError("Erwartet wird je ein aufsteigendes Startdatum für alle 30 Spieltage.")
    return starts


class Command(BaseCommand):
    help = "Prüft oder importiert den regulären Spielplan der LigaPro 2027."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Prüfergebnis speichern.")

    @transaction.atomic
    def handle(self, *args, **options):
        base_dir = Path(settings.BASE_DIR)
        try:
            fixtures = read_fixtures(base_dir / "ligapro_2027.csv")
            round_starts = read_round_starts(base_dir / "ligapro_2027_matchdays.csv")
        except (OSError, csv.Error) as exc:
            raise CommandError(f"Spielplan konnte nicht gelesen werden: {exc}") from exc

        apply = options["apply"]
        season = Season.objects.select_for_update().filter(year=2027).first()
        if apply and season is None:
            season, _ = Season.objects.get_or_create(
                year=2027,
                defaults={"name": "Temporada 2027", "is_open_for_groups": False},
            )

        tournament = None
        if season is not None:
            tournaments = Tournament.objects.select_for_update().filter(
                season=season, code="ligapro",
            )
            try:
                tournament = tournaments.get()
            except Tournament.MultipleObjectsReturned as exc:
                raise CommandError("Für 2027 existiert mehr als ein LigaPro-Turnier.") from exc
            except Tournament.DoesNotExist:
                if apply:
                    tournament = Tournament.objects.create(
                        season=season, code="ligapro", name="LigaPro 2027", is_selectable=False,
                    )

        stage = None
        existing = {}
        if tournament is not None:
            if apply:
                ensure_default_stages(tournament)
            stage = tournament.stages.filter(code=TournamentStage.Code.REGULAR).first()
            if stage is not None and stage.round_count != len(MATCHDAYS):
                raise CommandError("Die reguläre Phase muss 30 Spieltage haben.")

            matches = tournament.matches.select_for_update().filter(
                Q(matchday__in=MATCHDAYS) | Q(matchday__isnull=True),
            )
            for match in matches:
                key = (
                    match.matchday,
                    canonical_team_name(match.home_team),
                    canonical_team_name(match.away_team),
                )
                if (
                    key not in fixtures
                    or key in existing
                    or match.stage_id != getattr(stage, "pk", None)
                    or match.stage_round != match.matchday
                ):
                    raise CommandError(f"Abweichende bestehende Partie: {match} (Fecha {match.matchday}).")
                existing[key] = match

        new_matches = []
        scheduled_matches = []
        for (matchday, home, away), kickoff in fixtures.items():
            provisional = kickoff is None
            planned_kickoff = kickoff or round_starts[matchday]
            match = existing.get((matchday, home, away))

            if match is None:
                new_matches.append(Match(
                    tournament=tournament,
                    stage=stage,
                    matchday=matchday,
                    stage_round=matchday,
                    home_team=home,
                    away_team=away,
                    kickoff=planned_kickoff,
                    kickoff_is_provisional=provisional,
                ))
                continue

            # Termine aus dem Admin oder vom Feed haben Vorrang vor dem CSV.
            if (
                match.has_result
                or match.source_status in Match.BLOCKED_TIP_STATUSES
                or (match.kickoff is not None and not match.kickoff_is_provisional)
                or (match.external_source and (match.kickoff is None or provisional))
            ):
                continue

            if (match.kickoff, match.kickoff_is_provisional) != (planned_kickoff, provisional):
                match.kickoff = planned_kickoff
                match.kickoff_is_provisional = provisional
                scheduled_matches.append(match)

        if apply:
            Match.objects.bulk_create(new_matches)
            Match.objects.bulk_update(scheduled_matches, ["kickoff", "kickoff_is_provisional"])

        mode = "Import" if apply else "Prüfmodus"
        confirmed = sum(kickoff is not None for kickoff in fixtures.values())
        new = len(new_matches)
        updated = len(scheduled_matches)
        provisional_updates = sum(match.kickoff_is_provisional for match in new_matches + scheduled_matches)
        self.stdout.write(self.style.SUCCESS(
            f"{mode}: {len(fixtures)} Partien, davon {confirmed} mit Anstoß im CSV. "
            f"Neu: {new}, Anstoß ergänzt: {updated}, davon vorläufig: {provisional_updates}."
        ))
