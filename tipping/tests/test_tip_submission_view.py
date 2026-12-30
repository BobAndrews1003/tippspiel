from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from tipping.bonus_scoring import get_bonus_lock_time
from tipping.models import (
    Group,
    GroupMembership,
    Match,
    Prediction,
    Tournament,
)


class TipSubmissionViewTests(TestCase):
    def setUp(self):
        User = get_user_model()

        self.user = User.objects.create_user(
            username="tip-submission-user",
            password="test-password-123",
        )

        self.tournament = Tournament.objects.create(
            name="Tip-Submission-Turnier",
        )

        self.group = Group.objects.create(
            name="Tip-Submission-Gruppe",
            tournament=self.tournament,
            owner=self.user,
        )

        GroupMembership.objects.create(
            user=self.user,
            group=self.group,
            is_creator=True,
        )

        self.match = Match.objects.create(
            tournament=self.tournament,
            home_team="Equipo A",
            away_team="Equipo B",
            kickoff=(
                timezone.now()
                + timedelta(days=1)
            ),
            matchday=1,
        )

        self.client.force_login(self.user)

        session = self.client.session
        session["active_group_id"] = self.group.id
        session.save()

    def test_valid_prediction_is_saved_via_post(self):
        response = self.client.post(
            f"{reverse('group_tip_redirect', args=[self.group.id])}?md=1",
            {
                f"pred_home_{self.match.id}": "2",
                f"pred_away_{self.match.id}": "1",
            },
        )

        self.assertEqual(response.status_code, 302)

        prediction = Prediction.objects.get(
            user=self.user,
            group=self.group,
            match=self.match,
        )

        self.assertEqual(prediction.pred_home, 2)
        self.assertEqual(prediction.pred_away, 1)
        self.assertIsNone(prediction.points)

    def test_inactive_and_live_without_score_block_tips_before_kickoff(self):
        for status in (
            Match.SourceStatus.CANCELLED,
            Match.SourceStatus.POSTPONED,
            Match.SourceStatus.LIVE,
            Match.SourceStatus.FINISHED,
        ):
            with self.subTest(status=status):
                Match.objects.filter(pk=self.match.pk).update(source_status=status)
                self.client.post(
                    f"{reverse('group_tip_redirect', args=[self.group.id])}?md=1",
                    {f"pred_home_{self.match.pk}": "2", f"pred_away_{self.match.pk}": "1"},
                )
                self.assertFalse(Prediction.objects.filter(match=self.match).exists())

    def test_bonus_tips_are_linked_from_tip_page_before_lock(self):
        response = self.client.get(
            f"{reverse('tippen')}?md=1"
        )
        bonus_url = reverse("group_bonus_tips", args=[self.group.id])

        self.assertContains(
            response,
            "Pronósticos especiales",
        )
        self.assertEqual(
            response.content.decode().count(
                f'href="{bonus_url}"'
            ),
            1,
        )

    def test_bonus_tips_move_to_matchday_view_after_lock(self):
        Match.objects.filter(pk=self.match.pk).update(
            kickoff=(
                timezone.now()
                - timedelta(minutes=1)
            )
        )

        tip_response = self.client.get(
            f"{reverse('tippen')}?md=1"
        )
        bonus_response = self.client.get(
            reverse("bonus_tips")
        )

        self.assertNotContains(
            tip_response,
            f'href="{reverse("group_bonus_tips", args=[self.group.id])}"',
        )
        self.assertRedirects(
            bonus_response,
            f"{reverse('group_matchday', args=[self.group.id])}?tab=bonus",
            fetch_redirect_response=False,
        )

    def test_unscheduled_round_is_visible_without_opening_predictions(self):
        kickoff = timezone.now() - timedelta(days=1)
        Match.objects.filter(pk=self.match.pk).update(kickoff=kickoff)
        pending = Match.objects.create(
            tournament=self.tournament,
            home_team="Equipo C",
            away_team="Equipo D",
            matchday=2,
        )
        Match.objects.create(
            tournament=self.tournament,
            home_team="Equipo E",
            away_team="Equipo F",
            matchday=3,
        )
        self.assertEqual(get_bonus_lock_time(self.tournament), kickoff)
        self.assertContains(self.client.get(reverse("dashboard")), "Horarios por confirmar")
        for view in ("tippen", "spieltag"):
            with self.subTest(view=view):
                response = self.client.get(reverse(view))
                self.assertEqual(response.context["matchday"], 2)
                self.assertContains(response, "Horario por confirmar")

        response = self.client.post(
            f"{reverse('group_tip_redirect', args=[self.group.id])}?md=2",
            {f"pred_home_{pending.pk}": "2", f"pred_away_{pending.pk}": "1"},
            follow=True,
        )
        self.assertContains(response, "cuando se confirma el horario")
        self.assertFalse(Prediction.objects.filter(match=pending).exists())

        Match.objects.filter(pk=pending.pk).update(kickoff=timezone.now() + timedelta(days=1))
        response = self.client.post(
            f"{reverse('group_tip_redirect', args=[self.group.id])}?md=2",
            {f"pred_home_{pending.pk}": "2", f"pred_away_{pending.pk}": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Prediction.objects.filter(match=pending).exists())
