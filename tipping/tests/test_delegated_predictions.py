from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from tipping.models import (
    DelegatedPredictionChange,
    Group,
    GroupMembership,
    GroupStanding,
    GroupTournamentSelection,
    Match,
    MatchdayScore,
    Prediction,
    StandingRebuildJob,
    Tournament,
)


class DelegatedPredictionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user(username="tips-owner")
        cls.player = users.create_user(username="tips-player", email="player@example.invalid")
        cls.co_admin = users.create_user(username="tips-coadmin")
        cls.other_user = users.create_user(username="tips-outsider")
        cls.league = Tournament.objects.create(name="Liga de prueba")
        cls.cup = Tournament.objects.create(name="Copa de prueba", code="copa-ecuador")
        cls.group = Group.objects.create(
            name="Grupo de prueba", tournament=cls.league, owner=cls.owner, plan=Group.Plan.PLUS,
        )
        GroupTournamentSelection.objects.create(group=cls.group, tournament=cls.cup, sort_order=2)
        cls.owner_membership = GroupMembership.objects.create(
            group=cls.group, user=cls.owner, is_creator=True,
        )
        cls.player_membership = GroupMembership.objects.create(group=cls.group, user=cls.player)
        cls.co_membership = GroupMembership.objects.create(
            group=cls.group, user=cls.co_admin, is_co_admin=True,
        )
        cls.match = Match.objects.create(
            tournament=cls.cup, matchday=1, home_team="Equipo de Copa", away_team="Visitante",
            kickoff=timezone.now() + timedelta(days=1),
        )

    def setUp(self):
        self.editor = reverse("group_delegate_prediction", args=[self.group.id])
        self.history = reverse("group_prediction_history", args=[self.group.id])
        self.client.force_login(self.owner)
        self.data = {
            "participant": self.player_membership.id,
            "match": self.match.id,
            "pred_home": 2,
            "pred_away": 1,
        }

    def test_owner_can_create_a_tip_and_the_player_can_edit_it_normally(self):
        page = self.client.get(reverse("group_detail", args=[self.group.id]))
        self.assertContains(page, f'href="{self.editor}"')
        self.assertContains(self.client.get(self.editor), "Equipo de Copa")
        self.assertNotContains(self.client.get(self.editor), self.player.email)

        self.assertRedirects(self.client.post(self.editor, self.data), self.history)
        tip = Prediction.objects.get(group=self.group, user=self.player, match=self.match)
        self.assertEqual((tip.pred_home, tip.pred_away), (2, 1))
        self.assertIsNone(tip.points)
        change = DelegatedPredictionChange.objects.get()
        self.assertEqual(change.actor, self.owner_membership)
        self.assertEqual(change.participant, self.player_membership)
        self.assertEqual(change.match, self.match)
        self.assertIsNotNone(change.created_at)
        self.assertFalse(change.entered_after_deadline)
        self.assertEqual((change.previous_score, change.new_score), ("—", "2:1"))

        self.client.force_login(self.player)
        self.assertContains(self.client.get(self.history), self.owner.username)
        tip_url = reverse(
            "group_tip_redirect", args=[self.group.id],
            query={"competition": self.cup.id, "md": self.match.matchday},
        )
        self.client.post(tip_url, {
            f"pred_home_{self.match.id}": 1, f"pred_away_{self.match.id}": 0,
        })
        tip.refresh_from_db()
        self.assertEqual((tip.pred_home, tip.pred_away), (1, 0))
        self.assertEqual(DelegatedPredictionChange.objects.count(), 1)

    def test_confirmed_submissions_are_logged_without_revealing_existing_scores(self):
        tip = Prediction.objects.create(
            group=self.group, user=self.player, match=self.match, pred_home=1, pred_away=0,
        )
        for home, away in ((2, 1), (1, 0)):
            self.assertContains(
                self.client.post(self.editor, {**self.data, "pred_home": home, "pred_away": away}),
                "ya tiene un pronóstico",
            )
        tip.refresh_from_db()
        self.assertEqual((tip.pred_home, tip.pred_away), (1, 0))
        self.assertFalse(DelegatedPredictionChange.objects.exists())

        data = {**self.data, "replace_existing": "on"}
        self.assertRedirects(self.client.post(self.editor, data), self.history)
        self.assertRedirects(self.client.post(self.editor, data), self.history)
        changes = DelegatedPredictionChange.objects.order_by("pk")
        self.assertEqual(
            [(change.previous_score, change.new_score) for change in changes],
            [("1:0", "2:1"), ("2:1", "2:1")],
        )
        response = self.client.get(self.history)
        self.assertContains(response, "Equipo de Copa")
        self.assertNotContains(response, ">2:1</td>")

    def test_history_shows_each_entry_to_members_and_reveals_scores_at_kickoff(self):
        self.client.post(self.editor, self.data)
        member = get_user_model().objects.create_user(username="tips-observer")
        GroupMembership.objects.create(group=self.group, user=member)
        self.client.force_login(member)
        groups = self.client.get(reverse("my_groups"))
        self.assertContains(groups, f'href="{self.history}"')
        response = self.client.get(self.history)
        self.assertContains(response, '<h1>Log</h1>', html=True)
        self.assertContains(response, self.owner.username)
        self.assertContains(response, self.player.username)
        self.assertNotContains(response, f'href="{self.editor}"')
        self.assertContains(response, "Equipo de Copa")
        self.assertContains(response, "Oculto hasta que se revele")
        self.assertNotContains(response, ">2:1</td>")

        Match.objects.filter(pk=self.match.pk).update(
            kickoff=timezone.now() - timedelta(minutes=1),
            source_status=Match.SourceStatus.POSTPONED,
        )
        response = self.client.get(self.history)
        self.assertContains(response, "Equipo de Copa")
        self.assertNotContains(response, ">2:1</td>")
        Match.objects.filter(pk=self.match.pk).update(source_status=Match.SourceStatus.LIVE)
        response = self.client.get(self.history)
        self.assertContains(response, "Equipo de Copa")
        self.assertContains(response, self.owner.username)
        self.assertContains(response, self.player.username)
        self.assertContains(response, "2:1")
        self.assertNotContains(response, self.player.email)
        self.assertIn("no-store", response.headers["Cache-Control"])

        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(self.history).status_code, 404)
        self.assertEqual(self.client.get(self.editor).status_code, 404)

    def test_only_an_active_admin_with_entitlement_can_delegate(self):
        self.client.force_login(self.player)
        self.assertEqual(self.client.get(self.editor).status_code, 404)
        self.assertEqual(self.client.post(self.editor, self.data).status_code, 404)

        self.client.force_login(self.co_admin)
        Group.objects.filter(pk=self.group.pk).update(plan_expires_at=timezone.now())
        self.assertEqual(self.client.post(self.editor, self.data).status_code, 404)
        Group.objects.filter(pk=self.group.pk).update(
            plan_expires_at=timezone.now() + timedelta(days=2),
        )
        self.assertRedirects(self.client.post(self.editor, self.data), self.history)
        self.assertEqual(DelegatedPredictionChange.objects.get().actor, self.co_membership)

        Group.objects.filter(pk=self.group.pk).update(archived_at=timezone.now())
        self.assertEqual(self.client.post(self.editor, self.data).status_code, 404)
        self.assertEqual(self.client.get(self.history).status_code, 200)

    def test_late_tip_on_finished_match_is_scored_and_marked_in_the_log(self):
        Match.objects.filter(pk=self.match.pk).update(
            kickoff=timezone.now() - timedelta(days=1),
            source_status=Match.SourceStatus.FINISHED,
            home_score=2, away_score=1,
        )
        self.assertContains(self.client.get(self.editor), "En juego o ya disputados")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.editor, self.data)
        self.assertRedirects(response, self.history)
        prediction = Prediction.objects.get(group=self.group, user=self.player, match=self.match)
        self.assertEqual(prediction.points, 4)
        self.assertEqual(GroupStanding.objects.get(group=self.group, user=self.player).match_points, 4)
        self.assertEqual(
            MatchdayScore.objects.get(group=self.group, user=self.player, tournament=self.cup, matchday=1).points,
            4,
        )
        self.assertTrue(DelegatedPredictionChange.objects.get().entered_after_deadline)
        self.client.force_login(self.co_admin)
        history = self.client.get(self.history)
        self.assertContains(history, "Fuera de plazo")
        self.assertContains(history, ">2:1</td>")

        self.client.force_login(self.player)
        tip_url = reverse(
            "group_tip_redirect", args=[self.group.id],
            query={"competition": self.cup.id, "md": self.match.matchday},
        )
        self.client.post(tip_url, {
            f"pred_home_{self.match.id}": 0, f"pred_away_{self.match.id}": 0,
        })
        prediction.refresh_from_db()
        self.assertEqual((prediction.pred_home, prediction.pred_away), (2, 1))

    def test_replacing_a_historical_tip_updates_the_table_through_the_worker(self):
        past = timezone.now() - timedelta(days=2)
        Match.objects.filter(pk=self.match.pk).update(
            kickoff=past, source_status=Match.SourceStatus.FINISHED, home_score=2, away_score=1,
        )
        Match.objects.create(
            tournament=self.cup, matchday=2, home_team="Siguiente ronda", away_team="Otro equipo",
            kickoff=past + timedelta(days=1), home_score=1, away_score=0,
        )
        Prediction.objects.create(
            group=self.group, user=self.player, match=self.match, pred_home=0, pred_away=0, points=0,
        )
        self.client.force_login(self.co_admin)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.editor, {**self.data, "replace_existing": "on"})
        self.assertRedirects(response, self.history)
        change = DelegatedPredictionChange.objects.get()
        self.assertTrue(change.entered_after_deadline)
        self.assertEqual((change.previous_score, change.new_score), ("0:0", "2:1"))
        self.assertEqual(StandingRebuildJob.objects.get().group_ids, [self.group.id])
        call_command("process_standing_jobs", limit=10, stdout=StringIO(), stderr=StringIO())
        self.assertEqual(GroupStanding.objects.get(group=self.group, user=self.player).match_points, 4)

    def test_late_tip_can_be_entered_after_kickoff_before_a_result_exists(self):
        Match.objects.filter(pk=self.match.pk).update(
            kickoff=timezone.now() - timedelta(minutes=1), source_status=Match.SourceStatus.LIVE,
        )
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.editor, self.data)
        self.assertRedirects(response, self.history)
        self.assertTrue(DelegatedPredictionChange.objects.get().entered_after_deadline)
        self.assertIsNone(Prediction.objects.get(group=self.group, user=self.player, match=self.match).points)
        self.assertContains(self.client.get(self.history), "Fuera de plazo")

    def test_invalid_targets_and_unavailable_matches_are_rejected(self):
        other_group = Group.objects.create(name="Otro grupo", tournament=self.league)
        other_membership = GroupMembership.objects.create(group=other_group, user=self.other_user)
        other_tournament = Tournament.objects.create(name="Torneo no seleccionado")
        other_match = Match.objects.create(
            tournament=other_tournament, matchday=1, home_team="No seleccionado", away_team="Rival",
            kickoff=self.match.kickoff,
        )
        for invalid_data in (
            {"participant": other_membership.id},
            {"participant": self.owner_membership.id},
            {"match": other_match.id},
            {"pred_home": -1},
            {"pred_away": ""},
        ):
            with self.subTest(invalid_data=invalid_data):
                self.assertEqual(self.client.post(self.editor, {**self.data, **invalid_data}).status_code, 200)

        for values in (
            {"source_status": Match.SourceStatus.CANCELLED},
            {"source_status": Match.SourceStatus.POSTPONED},
            {"kickoff": None, "source_status": Match.SourceStatus.SCHEDULED},
        ):
            with self.subTest(values=values):
                Match.objects.filter(pk=self.match.pk).update(**values)
                self.assertEqual(self.client.post(self.editor, self.data).status_code, 200)

        GroupMembership.objects.filter(pk=self.player_membership.pk).update(is_active=False)
        Match.objects.filter(pk=self.match.pk).update(kickoff=timezone.now() + timedelta(days=1))
        self.assertEqual(self.client.post(self.editor, self.data).status_code, 200)
        self.assertFalse(Prediction.objects.filter(match=self.match).exists())
        self.assertFalse(DelegatedPredictionChange.objects.exists())

    def test_a_tip_is_rolled_back_if_logging_fails(self):
        with patch("tipping.views.DelegatedPredictionChange.objects.create", side_effect=RuntimeError("log failed")):
            with self.assertRaisesMessage(RuntimeError, "log failed"):
                self.client.post(self.editor, self.data)
        self.assertFalse(Prediction.objects.filter(match=self.match).exists())
        self.assertFalse(DelegatedPredictionChange.objects.exists())

    def test_deleting_memberships_removes_personal_log_data(self):
        self.client.force_login(self.co_admin)
        self.client.post(self.editor, self.data)
        change = DelegatedPredictionChange.objects.get()
        self.co_membership.delete()
        change.refresh_from_db()
        self.assertIsNone(change.actor_id)
        self.player_membership.delete()
        self.assertFalse(DelegatedPredictionChange.objects.filter(pk=change.pk).exists())

    def test_delegated_write_requires_csrf_token(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.owner)
        self.assertEqual(browser.post(self.editor, self.data).status_code, 403)
        self.assertFalse(DelegatedPredictionChange.objects.exists())
