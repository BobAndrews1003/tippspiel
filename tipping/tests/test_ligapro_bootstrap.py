from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import Q
from django.test import TestCase, override_settings
from django.utils import timezone

from tipping.models import (
    Match,
    Tournament,
)


@override_settings(
    LIGAPRO_SYNC_TOURNAMENT="LigaPro Ecuador",
)
class LigaProBootstrapTests(TestCase):
    def test_empty_database_is_imported_and_second_run_is_idempotent(self):
        first_output = StringIO()

        call_command(
            "bootstrap_ligapro",
            stdout=first_output,
        )

        tournament = Tournament.objects.get(
            name="LigaPro Ecuador",
        )
        self.assertEqual(
            tournament.matches.count(),
            312,
        )
        club_matches = tournament.matches.filter(
            Q(home_team="Universidad Catolica") | Q(away_team="Universidad Catolica"),
        )
        self.assertEqual(club_matches.count(), 40)
        self.assertIn(
            "LigaPro-Erstimport erfolgreich",
            first_output.getvalue(),
        )

        second_output = StringIO()
        call_command(
            "bootstrap_ligapro",
            stdout=second_output,
        )

        self.assertEqual(
            tournament.matches.count(),
            312,
        )
        self.assertIn(
            "bereits vollständig",
            second_output.getvalue(),
        )

        first_match = tournament.matches.order_by(
            "id"
        ).first()
        tournament.matches.filter(
            pk=first_match.pk,
        ).update(
            home_team="Unbekannte Testmannschaft",
        )

        with self.assertRaisesMessage(
            CommandError,
            "weicht von den versionierten",
        ):
            call_command("bootstrap_ligapro")

    def test_2027_import_matches_legacy_club_name_without_duplicating_fixtures(self):
        call_command("import_ligapro_2027", apply=True, stdout=StringIO())
        tournament = Tournament.objects.get(season__year=2027, code="ligapro")
        club_matches = tournament.matches.filter(
            Q(home_team="Universidad Catolica") | Q(away_team="Universidad Catolica"),
        )
        self.assertEqual(club_matches.count(), 30)
        club_matches.filter(home_team="Universidad Catolica").update(
            home_team="Universidad Católica del Ecuador",
        )
        output = StringIO()
        call_command("import_ligapro_2027", apply=True, stdout=output)

        self.assertEqual(tournament.matches.count(), 240)
        self.assertIn("Neu: 0", output.getvalue())

    def test_2027_import_adds_provisional_dates_and_preserves_confirmed_dates(self):
        call_command("import_ligapro_2027", apply=True, stdout=StringIO())
        tournament = Tournament.objects.get(season__year=2027, code="ligapro")
        self.assertEqual(tournament.matches.filter(kickoff_is_provisional=False).count(), 8)
        self.assertEqual(tournament.matches.filter(kickoff_is_provisional=True).count(), 232)
        self.assertFalse(tournament.matches.filter(kickoff__isnull=True).exists())

        second_round = tournament.matches.filter(matchday=2)
        deadlines = set(second_round.values_list("kickoff", flat=True))
        self.assertEqual(len(deadlines), 1)
        provisional = deadlines.pop()
        self.assertEqual(timezone.localtime(provisional).isoformat(), "2027-02-05T00:00:00-05:00")
        confirmed_match = second_round.first()
        source_time = timezone.localtime(provisional).replace(hour=19, minute=30)
        second_round.filter(pk=confirmed_match.pk).update(
            kickoff=source_time, kickoff_is_provisional=False,
        )
        unscheduled = second_round.exclude(pk=confirmed_match.pk).first()
        second_round.filter(pk=unscheduled.pk).update(kickoff=None, kickoff_is_provisional=False)

        call_command("import_ligapro_2027", apply=True, stdout=StringIO())
        confirmed_match.refresh_from_db()
        unscheduled.refresh_from_db()
        self.assertEqual(confirmed_match.kickoff, source_time)
        self.assertFalse(confirmed_match.kickoff_is_provisional)
        self.assertEqual(unscheduled.kickoff, provisional)
        self.assertTrue(unscheduled.kickoff_is_provisional)
        self.assertEqual(tournament.matches.count(), 240)

    def test_partial_schedule_stops_without_importing_more_matches(self):
        tournament = Tournament.objects.create(
            name="LigaPro Ecuador",
        )
        Match.objects.create(
            tournament=tournament,
            home_team="Aucas",
            away_team="Macará",
            kickoff=timezone.now(),
            matchday=1,
        )

        with self.assertRaisesMessage(
            CommandError,
            "unvollständig",
        ):
            call_command("bootstrap_ligapro")

        self.assertEqual(
            tournament.matches.count(),
            1,
        )
