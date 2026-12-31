from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from tipping.bonus_scoring import get_bonus_lock_time
from tipping.models import (
    BonusPrediction,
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

    def test_partial_tip_keeps_the_entered_score_and_saves_other_matches(self):
        other_match = Match.objects.create(
            tournament=self.tournament, matchday=1,
            home_team="Equipo C", away_team="Equipo D", kickoff=self.match.kickoff,
        )
        original_tip = Prediction.objects.create(
            user=self.user, group=self.group, match=self.match, pred_home=1, pred_away=2,
        )
        url = reverse("group_tip_redirect", args=[self.group.id], query={"md": 1})
        response = self.client.post(url, {
            f"pred_home_{self.match.pk}": "4",
            f"pred_away_{self.match.pk}": "",
            f"pred_home_{other_match.pk}": "0",
            f"pred_away_{other_match.pk}": "0",
        })

        self.assertContains(response, "Ingresa los goles de Equipo B.")
        self.assertContains(response, f'aria-describedby="pred_away_error_{self.match.pk}"')
        self.assertContains(response, "Cambios sin guardar")
        self.assertContains(response, "Guardaste 1 pronóstico.")
        self.assertNotContains(response, 'id="appMessageBackdrop"')
        first, second = response.context["rows"]
        self.assertEqual(first["values"], {"home": "4", "away": ""})
        self.assertEqual(first["saved_values"], {"home": 1, "away": 2})
        self.assertTrue(second["saved"])
        self.assertEqual(second["values"], {"home": 0, "away": 0})
        original_tip.refresh_from_db()
        self.assertEqual((original_tip.pred_home, original_tip.pred_away), (1, 2))

        correction = self.client.post(url, {
            f"pred_home_{self.match.pk}": "4",
            f"pred_away_{self.match.pk}": "0",
        }, follow=True)
        self.assertContains(correction, 'data-tip-state="saved"', count=2)
        self.assertNotContains(correction, 'data-tip-state="changed"')
        self.assertNotContains(correction, 'id="appMessageBackdrop"')
        original_tip.refresh_from_db()
        self.assertEqual((original_tip.pred_home, original_tip.pred_away), (4, 0))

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

    def test_dashboard_and_bonus_submission_close_at_first_kickoff(self):
        dashboard_url = reverse("dashboard")
        bonus_url = reverse("group_bonus_tips", args=[self.group.id])
        payload = {
            "herbstmeister": "Equipo A",
            "meister": "Equipo A",
            "trainer_first": "Equipo A",
            "topscorer": "Equipo B",
            "relegation1": "Equipo A",
            "relegation2": "Equipo B",
        }
        kickoff = self.match.kickoff
        before_kickoff = kickoff - timedelta(seconds=1)

        with patch("tipping.views.timezone.now", return_value=before_kickoff):
            response = self.client.get(dashboard_url)
            self.assertContains(response, "Pronósticos especiales abiertos")
            self.assertContains(response, f'href="{bonus_url}"')
            self.assertEqual(response.context["bonus_lock_time"], kickoff)
            self.assertRedirects(self.client.post(bonus_url, payload), bonus_url)

        payload["meister"] = "Equipo B"
        with patch("tipping.views.timezone.now", return_value=kickoff):
            self.assertNotContains(self.client.get(dashboard_url), f'href="{bonus_url}"')
            self.assertRedirects(
                self.client.post(bonus_url, payload),
                f"{reverse('group_matchday', args=[self.group.id])}?tab=bonus",
                fetch_redirect_response=False,
            )

        self.assertEqual(
            BonusPrediction.objects.get(
                user=self.user, group=self.group, bonus_type="meister",
            ).value,
            "Equipo A",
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

    def test_provisional_deadline_accepts_early_tips_and_keeps_other_tips_hidden(self):
        Match.objects.filter(pk=self.match.pk).update(kickoff_is_provisional=True)
        opponent = get_user_model().objects.create_user("provisional-opponent")
        GroupMembership.objects.create(user=opponent, group=self.group)
        Prediction.objects.create(
            group=self.group, user=opponent, match=self.match, pred_home=10, pred_away=0,
        )
        tip_url = reverse("group_tip_redirect", args=[self.group.id], query={"md": 1})
        live_url = reverse("group_matchday", args=[self.group.id], query={"md": 1})
        payload = {f"pred_home_{self.match.pk}": "1", f"pred_away_{self.match.pk}": "0"}

        with patch("tipping.views.timezone.now", return_value=self.match.kickoff - timedelta(seconds=1)):
            self.assertContains(self.client.get(tip_url), "Cierre provisional")
            self.assertContains(self.client.get(reverse("dashboard")), "Cierre provisional")
            self.assertEqual(self.client.post(tip_url, payload).status_code, 302)

        with patch("tipping.views.timezone.now", return_value=self.match.kickoff):
            rejected = self.client.post(tip_url, {**payload, f"pred_home_{self.match.pk}": "2"})
            self.assertContains(rejected, "El partido está cerrado para pronósticos.")
            live = self.client.get(live_url)
            self.assertContains(live, "Horario por confirmar")
            self.assertContains(live, "oculto")

        prediction = Prediction.objects.get(user=self.user, group=self.group, match=self.match)
        self.assertEqual((prediction.pred_home, prediction.pred_away), (1, 0))

        confirmed_kickoff = self.match.kickoff + timedelta(hours=15)
        Match.objects.filter(pk=self.match.pk).update(
            kickoff=confirmed_kickoff, kickoff_is_provisional=False,
        )
        with patch("tipping.views.timezone.now", return_value=self.match.kickoff + timedelta(hours=1)):
            self.assertNotContains(self.client.get(tip_url), "Cierre provisional")
            self.assertEqual(self.client.post(tip_url, {**payload, f"pred_home_{self.match.pk}": "2"}).status_code, 302)
        prediction.refresh_from_db()
        self.assertEqual(prediction.pred_home, 2)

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
