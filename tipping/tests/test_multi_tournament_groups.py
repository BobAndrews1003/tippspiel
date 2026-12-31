from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from tipping.forms import GroupCreateForm
from tipping.models import (
    Group,
    GroupMembership,
    GroupStanding,
    GroupTournamentSelection,
    Match,
    MatchdayScore,
    Prediction,
    Season,
    Tournament,
)
from tipping.standings import (
    rebuild_group_standing,
    rebuild_group_timeline,
    rebuild_matchday_scores,
)
from tipping.result_processing import process_match_change


class MultiTournamentGroupTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username="multi-owner",
            password="test-password-123",
        )
        self.second_user = User.objects.create_user(
            username="multi-second",
            password="test-password-123",
        )
        self.season = Season.objects.create(
            name="Temporada 2027",
            year=2027,
        )
        self.ligapro = Tournament.objects.create(
            season=self.season,
            name="LigaPro 2027",
            code="ligapro",
        )
        self.copa = Tournament.objects.create(
            season=self.season,
            name="Copa Ecuador 2027",
            code="copa-ecuador",
        )
        self.league_cup = Tournament.objects.create(
            season=self.season,
            name="Copa de la Liga 2027",
            code="copa-de-la-liga",
        )
        self.group = Group.objects.create(
            name="Tres torneos",
            owner=self.user,
            tournament=self.ligapro,
        )
        GroupTournamentSelection.objects.create(
            group=self.group,
            tournament=self.copa,
            sort_order=2,
        )
        GroupMembership.objects.create(
            group=self.group,
            user=self.user,
            is_creator=True,
        )
        GroupMembership.objects.create(
            group=self.group,
            user=self.second_user,
        )

    def _match(self, tournament, *, day, home, away):
        return Match.objects.create(
            tournament=tournament,
            home_team=home,
            away_team=away,
            kickoff=timezone.now() - timedelta(days=day),
            matchday=1,
            home_score=1,
            away_score=0,
        )

    def test_personal_league_table_only_counts_league_fixtures(self):
        for tournament, away in ((self.ligapro, "Rival de liga"), (self.copa, "Rival de copa")):
            match = self._match(tournament, day=2, home="Equipo común", away=away)
            Prediction.objects.create(
                user=self.user,
                group=self.group,
                match=match,
                pred_home=1,
                pred_away=0,
                points=4,
            )
        self.client.force_login(self.user)
        response = self.client.get(reverse("user_stats", args=[self.user.id]))
        self.assertEqual(response.context["total_predictions"], 2)
        rows = {row["team"]: row for row in response.context["predicted_table_rows"]}
        self.assertEqual(set(rows), {"Equipo común", "Rival de liga"})
        self.assertEqual(rows["Equipo común"]["played"], 1)

    def test_prediction_accepts_each_selected_tournament(self):
        selected_match = self._match(
            self.copa,
            day=2,
            home="Copa Local",
            away="Copa Visitante",
        )
        prediction = Prediction.objects.create(
            user=self.user,
            group=self.group,
            match=selected_match,
            pred_home=1,
            pred_away=0,
        )

        selection = GroupTournamentSelection.objects.get(
            group=self.group,
            tournament=self.copa,
        )
        self.assertIsNotNone(selection.locked_at)
        self.assertEqual(prediction.match.tournament, self.copa)

        unselected_match = self._match(
            self.league_cup,
            day=1,
            home="Copa Liga Local",
            away="Copa Liga Visitante",
        )

        with self.assertRaises(ValidationError):
            Prediction.objects.create(
                user=self.user,
                group=self.group,
                match=unselected_match,
                pred_home=1,
                pred_away=0,
            )

    def test_same_matchday_number_is_separated_and_combined(self):
        league_match = self._match(
            self.ligapro,
            day=3,
            home="Liga Local",
            away="Liga Visitante",
        )
        cup_match = self._match(
            self.copa,
            day=2,
            home="Copa Local",
            away="Copa Visitante",
        )

        for user, league_points, cup_points in (
            (self.user, 4, 2),
            (self.second_user, 0, 4),
        ):
            Prediction.objects.create(
                user=user,
                group=self.group,
                match=league_match,
                pred_home=1,
                pred_away=0,
                points=league_points,
            )
            Prediction.objects.create(
                user=user,
                group=self.group,
                match=cup_match,
                pred_home=1,
                pred_away=0,
                points=cup_points,
            )

        rebuild_matchday_scores(
            group_id=self.group.id,
            tournament_id=self.ligapro.id,
            matchday=1,
        )
        rebuild_matchday_scores(
            group_id=self.group.id,
            tournament_id=self.copa.id,
            matchday=1,
        )
        rebuild_group_timeline(group_id=self.group.id)
        rebuild_group_standing(group_id=self.group.id)

        self.assertEqual(
            MatchdayScore.objects.filter(
                group=self.group,
                user=self.user,
                matchday=1,
            ).count(),
            2,
        )
        owner_standing = GroupStanding.objects.get(
            group=self.group,
            user=self.user,
        )
        second_standing = GroupStanding.objects.get(
            group=self.group,
            user=self.second_user,
        )
        self.assertEqual(owner_standing.match_points, 6)
        self.assertEqual(second_standing.match_points, 4)

    def test_result_processing_rebuilds_groups_that_selected_competition(self):
        cup_match = self._match(
            self.copa,
            day=2,
            home="Copa Local",
            away="Copa Visitante",
        )
        Prediction.objects.create(
            user=self.user,
            group=self.group,
            match=cup_match,
            pred_home=1,
            pred_away=0,
        )

        processed_groups = process_match_change(
            match_id=cup_match.id,
            rebuild_bonus=False,
        )

        self.assertEqual(processed_groups, 1)
        score = MatchdayScore.objects.get(
            group=self.group,
            user=self.user,
            tournament=self.copa,
            matchday=1,
        )
        self.assertEqual(score.points, 4)

    def test_dashboard_combines_results_and_prediction_progress(self):
        self._match(self.copa, day=2, home="Finalizado copa", away="Visitante de copa")
        cup_upcoming = Match.objects.create(
            tournament=self.copa, matchday=2, kickoff=timezone.now() + timedelta(days=1),
            home_team="Próximo de copa", away_team="Rival de copa",
        )
        Match.objects.create(
            tournament=self.ligapro, matchday=2, kickoff=timezone.now() + timedelta(days=2),
            home_team="Próximo de liga", away_team="Rival de liga",
        )
        Prediction.objects.create(
            group=self.group, user=self.user, match=cup_upcoming, pred_home=0, pred_away=0,
        )
        for user, points in ((self.user, 7), (self.second_user, 2)):
            GroupStanding.objects.create(
                group=self.group, user=user, match_points=points, total_points=points,
            )
        MatchdayScore.objects.create(
            group=self.group, user=self.user, tournament=self.copa, matchday=1, points=5,
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"), {"competition": self.ligapro.id})
        self.assertTrue(response.context["standings_started"])
        self.assertEqual(response.context["user_position"], 1)
        self.assertEqual(response.context["next_match"], cup_upcoming)
        self.assertEqual(response.context["open_matches_count"], 2)
        self.assertEqual(response.context["completed_open_predictions"], 1)
        self.assertEqual(response.context["missing_predictions"], 1)
        self.assertNotContains(response, 'class="competition-switcher"')

        self._match(self.ligapro, day=4, home="Finalizado liga", away="Visitante de liga")
        MatchdayScore.objects.create(
            group=self.group, user=self.user, tournament=self.ligapro, matchday=1, points=2,
        )
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(
            [(row["competition_name"], row["points"]) for row in response.context["performance_rows"]],
            [(self.copa.name, 5), (self.ligapro.name, 2)],
        )
        self.assertEqual(response.context["last_matchday_points"], 5)
        self.assertEqual(response.context["average_matchday_points"], 3.5)

    def test_dashboard_opens_the_first_missing_tip_in_its_competition(self):
        now = timezone.now()
        already_tipped = Match.objects.create(
            tournament=self.ligapro, matchday=1, kickoff=now + timedelta(hours=2),
            home_team="Liga A", away_team="Liga B",
        )
        missing = Match.objects.create(
            tournament=self.copa, matchday=1, kickoff=now + timedelta(hours=3),
            home_team="Copa A", away_team="Copa B",
        )
        Match.objects.create(
            tournament=self.ligapro, matchday=2, kickoff=now + timedelta(days=7),
            home_team="Liga C", away_team="Liga D",
        )
        Match.objects.create(
            tournament=self.ligapro, matchday=2, kickoff=now + timedelta(hours=1),
            source_status=Match.SourceStatus.POSTPONED, home_team="Aplazado", away_team="Liga E",
        )
        Prediction.objects.create(
            group=self.group, user=self.user, match=already_tipped, pred_home=0, pred_away=0,
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("dashboard"))
        path = reverse(
            "group_tip_redirect", args=[self.group.id], query={"competition": self.copa.pk, "md": 1},
        )
        self.assertEqual(response.context["next_match"], already_tipped)
        self.assertEqual(response.context["featured_match"], missing)
        self.assertEqual(response.context["missing_predictions"], 2)
        self.assertEqual(response.context["pending_predictions_within_24h"], 1)
        self.assertContains(response, "Te falta 1 pronóstico en las próximas 24 h.")
        self.assertEqual(response.context["next_pending_tip_url"], f"{path}#partido-{missing.pk}")

        tip_page = self.client.get(path)
        self.assertContains(tip_page, f'id="partido-{missing.pk}"')
        options = tip_page.context["matchday_options"]
        self.assertEqual(
            [(option["label"], option["selected"]) for option in options],
            [("LigaPro 2027 · Fecha 1", False), ("LigaPro 2027 · Fecha 2", False),
             ("Copa Ecuador 2027 · Fecha 1", True)],
        )
        self.assertEqual(options[-1]["url"], path)

        Prediction.objects.create(
            group=self.group, user=self.user, match=missing, pred_home=1, pred_away=0,
        )
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.context["pending_predictions_within_24h"], 0)
        self.assertNotContains(response, "en las próximas 24 h.")
        self.assertContains(response, "Completar pronósticos")

    def test_pronosticar_uses_earliest_open_round_and_arrows_cross_competitions(self):
        now = timezone.now()
        cup_match = Match.objects.create(
            tournament=self.copa, matchday=1, kickoff=now + timedelta(hours=2),
            home_team="Copa a tiempo", away_team="Visitante de copa",
        )
        league_match = Match.objects.create(
            tournament=self.ligapro, matchday=1, kickoff=now + timedelta(hours=4),
            home_team="Liga después", away_team="Visitante de liga",
        )
        for index, (tournament, round_number, status) in enumerate((
            (self.ligapro, 2, Match.SourceStatus.POSTPONED),
            (self.ligapro, 3, Match.SourceStatus.LIVE),
            (self.ligapro, 4, Match.SourceStatus.CANCELLED),
            (self.ligapro, None, Match.SourceStatus.SCHEDULED),
            (self.league_cup, 1, Match.SourceStatus.SCHEDULED),
        )):
            Match.objects.create(
                tournament=tournament, matchday=round_number, kickoff=now + timedelta(minutes=30),
                home_team=f"Ignorado {index}", away_team="Visitante", source_status=status,
            )
        self.client.force_login(self.user)
        url = reverse("group_tip_redirect", args=[self.group.id])
        response = self.client.get(url)
        self.assertEqual(response.context["rows"][0]["match"], cup_match)
        self.assertNotContains(response, 'class="competition-switcher"')

        next_response = self.client.get(response.context["next_round_url"])
        self.assertEqual(next_response.context["rows"][0]["match"], league_match)
        self.assertEqual(next_response.context["prev_round_url"], response.context["round_url"])

        # Ein bereits geöffnetes Formular behält seine Runde nach einer Terminänderung.
        Match.objects.filter(pk=league_match.pk).update(kickoff=now + timedelta(hours=1))
        self.assertEqual(self.client.get(url).context["rows"][0]["match"], league_match)
        self.client.post(response.context["round_url"], {
            f"pred_home_{cup_match.pk}": 1, f"pred_away_{cup_match.pk}": 0,
            f"pred_home_{league_match.pk}": 2, f"pred_away_{league_match.pk}": 0,
        })
        self.assertEqual(Prediction.objects.get(group=self.group, user=self.user).match, cup_match)

    def test_pronosticar_shows_unscheduled_cup_if_there_are_no_open_rounds(self):
        self._match(self.ligapro, day=3, home="Liga terminada", away="Visitante de liga")
        unscheduled = Match.objects.create(
            tournament=self.copa, matchday=2, home_team="Copa pendiente", away_team="Visitante de copa",
        )
        self.client.force_login(self.user)
        url = reverse("group_tip_redirect", args=[self.group.id])
        response = self.client.get(url)
        self.assertEqual(response.context["rows"][0]["match"], unscheduled)
        self.assertContains(response, "Horario por confirmar")
        previous = self.client.get(response.context["prev_round_url"])
        self.assertEqual(previous.context["tournament"], self.ligapro)
        self.assertContains(self.client.get(reverse("dashboard")), "Horarios por confirmar")

    def test_competition_query_parameter_switches_prediction_page(self):
        self._match(
            self.ligapro,
            day=3,
            home="Liga Local",
            away="Liga Visitante",
        )
        self._match(
            self.copa,
            day=2,
            home="Copa Local",
            away="Copa Visitante",
        )
        self.client.force_login(self.user)
        session = self.client.session
        session["active_group_id"] = self.group.id
        session.save()

        response = self.client.get(
            reverse("tippen"),
            {"competition": self.copa.id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Copa Local")
        self.assertNotContains(response, "Liga Local")
        self.assertContains(response, "Copa Ecuador 2027")


class MultiTournamentGroupCreationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username="group-creator",
            password="test-password-123",
        )
        self.season_2027 = Season.objects.create(
            name="Temporada 2027",
            year=2027,
        )
        self.season_2028 = Season.objects.create(
            name="Temporada 2028",
            year=2028,
        )
        self.ligapro = Tournament.objects.create(
            season=self.season_2027,
            name="LigaPro 2027",
            code="ligapro",
        )
        self.copa = Tournament.objects.create(
            season=self.season_2027,
            name="Copa Ecuador 2027",
            code="copa-ecuador",
        )
        self.future = Tournament.objects.create(
            season=self.season_2028,
            name="LigaPro 2028",
            code="ligapro",
        )

    def test_create_view_saves_all_selected_competitions(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("create_group"),
            {
                "name": "Combinada 2027",
                "tournaments": [
                    self.copa.id,
                    self.ligapro.id,
                ],
            },
        )

        group = Group.objects.get(name="Combinada 2027")
        self.assertRedirects(response, f"{reverse('group_detail', args=[group.id])}#invitacion")
        self.assertEqual(group.tournament, self.ligapro)
        self.assertEqual(
            list(
                group.tournament_selections
                .order_by("sort_order")
                .values_list("tournament_id", flat=True)
            ),
            [self.ligapro.id, self.copa.id],
        )

    def test_form_rejects_competitions_from_different_seasons(self):
        form = GroupCreateForm(
            data={
                "name": "Mezcla inválida",
                "tournaments": [
                    self.ligapro.id,
                    self.future.id,
                ],
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("tournaments", form.errors)
