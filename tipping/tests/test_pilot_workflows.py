import re
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from tipping.admin_fixtures import FixtureUpdateForm
from tipping.models import (
    Group,
    GroupMembership,
    GroupStanding,
    GroupTournamentSelection,
    Match,
    Prediction,
    Season,
    Tournament,
)


class PilotWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="pilot-owner")
        cls.member = user_model.objects.create_user(username="pilot-member")
        cls.season = Season.objects.create(name="Liga 2027", year=2027)
        cls.league = Tournament.objects.create(name="LigaPro", code="ligapro", season=cls.season)
        cls.cup = Tournament.objects.create(name="Copa Ecuador", code="copa-ecuador", season=cls.season)
        cls.group = Group.objects.create(name="Amigos Quito", owner=cls.owner, tournament=cls.league)
        cls.other_group = Group.objects.create(name="Amigos Cuenca", owner=cls.member, tournament=cls.league)
        GroupMembership.objects.create(user=cls.owner, group=cls.group, is_creator=True)
        GroupMembership.objects.create(user=cls.member, group=cls.group)
        GroupMembership.objects.create(user=cls.member, group=cls.other_group, is_creator=True)
        GroupTournamentSelection.objects.create(group=cls.group, tournament=cls.cup, sort_order=2)
        cls.match = Match.objects.create(
            home_team="Local liga",
            away_team="Visitante liga",
            tournament=cls.league,
            kickoff=timezone.now() + timedelta(days=2),
            matchday=1,
        )
        cls.cup_match = Match.objects.create(
            home_team="Local copa",
            away_team="Visitante copa",
            tournament=cls.cup,
            kickoff=timezone.now() + timedelta(days=1),
            matchday=1,
            result_basis=Match.ResultBasis.PENALTIES,
        )

    def test_saving_from_an_older_tab_keeps_the_group_and_competition(self):
        self.client.force_login(self.member)
        route = reverse("group_tip_redirect", args=[self.group.id])
        params = urlencode({"competition": self.league.id, "md": 1})
        page = self.client.get(f"{route}?{params}")
        self.assertContains(page, f'action="{route}?competition={self.league.id}&amp;md=1"')
        self.client.post(reverse("set_active_group"), {"group_id": self.other_group.id})

        self.client.post(f"{route}?{params}", {
            f"pred_home_{self.match.id}": 1, f"pred_away_{self.match.id}": 0,
        })

        saved = Prediction.objects.get(user=self.member, match=self.match)
        self.assertEqual(saved.group, self.group)
        self.assertEqual(self.client.session["active_group_id"], self.other_group.id)
        legacy = self.client.post(f"{reverse('tippen')}?{params}", {
            f"pred_home_{self.match.id}": 2, f"pred_away_{self.match.id}": 0,
        })
        self.assertRedirects(legacy, reverse("tippen"))
        self.assertFalse(Prediction.objects.filter(group=self.other_group, match=self.match).exists())
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse("group_tip_redirect", args=[self.other_group.id])).status_code, 404)

    def test_group_switch_from_the_scoped_page_opens_the_selected_group(self):
        self.client.force_login(self.member)
        route = reverse("group_matchday", args=[self.group.id])
        response = self.client.post(reverse("set_active_group"), {
            "group_id": self.other_group.id, "next": f"{route}?competition={self.cup.id}&md=1",
        })
        self.assertRedirects(response, reverse("group_matchday", args=[self.other_group.id]))

    def test_cup_tip_page_shows_the_scoring_basis(self):
        self.client.force_login(self.member)
        route = reverse("group_tip_redirect", args=[self.group.id])
        page = self.client.get(route, {"competition": self.cup.id, "md": 1})
        self.assertContains(page, self.cup_match.home_team)
        self.assertContains(page, "Incluye prórroga y tanda de penales")

    @override_settings(ACCOUNT_EMAIL_VERIFICATION="mandatory")
    def test_invitation_survives_verification_and_login_in_another_browser(self):
        invite = reverse("group_invitation", args=[self.group.join_code])
        encoded_next = urlencode({"next": invite})
        self.assertContains(self.client.get(invite), "Amigos Quito")
        self.assertRedirects(
            self.client.get(reverse("join_group"), {"code": self.group.join_code}), invite
        )
        password = "Pilot-invitation-2027-pass"
        self.client.post(reverse("account_signup"), {
            "username": "invited-pilot",
            "email": "invited-pilot@example.invalid",
            "password1": password,
            "password2": password,
            "is_adult": "on",
            "next": invite,
        })
        email = mail.outbox[0].body
        confirmation = urlsplit(re.search(r"https?://\S+/accounts/confirm-email/\S+", email).group())
        next_after_confirmation = parse_qs(confirmation.query)["next"][0]
        self.assertEqual(next_after_confirmation, f"{reverse('account_login')}?{encoded_next}")

        browser = Client()
        page = browser.get(f"{confirmation.path}?{confirmation.query}")
        self.assertContains(page, 'name="next"')
        browser.post(confirmation.path, {"next": next_after_confirmation})
        login = browser.post(reverse("account_login"), {
            "login": "invited-pilot", "password": password, "next": invite,
        }, follow=True)
        self.assertContains(login, "Unirme a Amigos Quito")
        with self.captureOnCommitCallbacks(execute=True):
            joined = browser.post(reverse("join_group"), {
                "code": self.group.join_code, "from_invitation": "1",
            })
        self.assertRedirects(joined, reverse("group_tip_redirect", args=[self.group.id]))
        self.assertTrue(GroupMembership.objects.filter(
            group=self.group, user__username="invited-pilot",
        ).exists())

    def test_season_rollover_preserves_history_and_resets_the_new_table(self):
        self.client.force_login(self.owner)
        next_season = Season.objects.create(name="Liga 2028", year=2028)
        next_league = Tournament.objects.create(name="LigaPro 2028", code="ligapro", season=next_season)
        route = reverse("start_group_season", args=[self.group.id])
        data = {"name": self.group.name, "tournaments": [next_league.id]}
        self.assertContains(self.client.post(route, data), "Quedan partidos sin resultado")
        Match.objects.filter(pk__in=[self.match.id, self.cup_match.id]).update(
            kickoff=timezone.now() - timedelta(days=1), home_score=1, away_score=0,
        )
        original = Prediction.objects.create(
            user=self.member, group=self.group, match=self.match, pred_home=1, pred_away=0,
        )
        with self.captureOnCommitCallbacks(execute=True):
            result = self.client.post(route, data)
        successor = Group.objects.get(previous_season_group=self.group)
        self.assertRedirects(result, reverse("group_detail", args=[successor.id]))
        self.group.refresh_from_db()
        self.assertIsNotNone(self.group.archived_at)
        self.assertEqual(GroupMembership.objects.filter(group=successor).count(), 2)
        self.assertTrue(Prediction.objects.filter(pk=original.id, group=self.group).exists())
        self.assertFalse(Prediction.objects.filter(group=successor).exists())
        self.assertEqual(successor.plan, Group.Plan.FREE)
        self.assertTrue(GroupStanding.objects.filter(group=successor, total_points=0).exists())
        self.assertEqual(self.client.get(reverse("group_invitation", args=[self.group.join_code])).status_code, 404)
        self.assertContains(self.client.get(reverse("group_standings", args=[self.group.id])), "Temporada archivada")
        self.assertEqual(self.client.post(route, data).status_code, 302)
        self.assertEqual(Group.objects.filter(previous_season_group=self.group).count(), 1)

    def test_archived_group_cannot_receive_new_tips_or_become_active(self):
        Group.objects.filter(pk=self.group.pk).update(archived_at=timezone.now(), join_enabled=False)
        self.client.force_login(self.member)
        route = reverse("group_tip_redirect", args=[self.group.id])
        self.assertEqual(self.client.post(f"{route}?competition={self.league.id}&md=1", {
            f"pred_home_{self.match.id}": 1, f"pred_away_{self.match.id}": 0,
        }).status_code, 404)
        self.assertRedirects(self.client.get(route), reverse("group_matchday", args=[self.group.id]))
        self.client.get(reverse("dashboard"))
        self.assertEqual(self.client.session["active_group_id"], self.other_group.id)

    def test_admin_edits_a_round_and_records_the_score_change(self):
        user_model = get_user_model()
        admin = user_model.objects.create_superuser(username="fixture-editor", email="staff@example.invalid")
        self.client.force_login(admin)
        route = reverse("admin:tipping_match_round")
        selection = {"tournament": self.cup.id, "matchday": 1}
        page = self.client.get(route, selection)
        self.assertContains(page, self.cup_match.home_team)
        initial = FixtureUpdateForm(instance=self.cup_match).initial
        fields = {
            "form-TOTAL_FORMS": 1,
            "form-INITIAL_FORMS": 1,
            "form-0-id": self.cup_match.id,
            "form-0-version": initial["version"],
            "form-0-kickoff": timezone.localtime(timezone.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
            "form-0-source_status": Match.SourceStatus.FINISHED,
            "form-0-result_basis": Match.ResultBasis.PENALTIES,
            "form-0-home_score": 5,
            "form-0-away_score": 4,
        }
        with self.captureOnCommitCallbacks(execute=True):
            result = self.client.post(route, {**selection, **fields})
        self.assertEqual(result.status_code, 302)
        self.cup_match.refresh_from_db()
        self.assertEqual((self.cup_match.home_score, self.cup_match.away_score), (5, 4))
        self.assertIn("Ergebnis: – → 5:4", LogEntry.objects.get(object_id=self.cup_match.pk).change_message)
        self.assertContains(self.client.post(route, {**selection, **fields}), "inzwischen geändert")

        updated_fields = dict(fields)
        updated_fields["form-0-version"] = FixtureUpdateForm(instance=self.cup_match).initial["version"]
        updated_fields["form-0-home_score"] = 6
        with self.captureOnCommitCallbacks(execute=True):
            correction = self.client.post(route, {**selection, **updated_fields})
        self.assertEqual(correction.status_code, 302)
        self.assertIn("Ergebnis: 5:4 → 6:4", LogEntry.objects.latest("pk").change_message)
        self.cup_match.refresh_from_db()
        self.cup_match.result_basis = Match.ResultBasis.REGULATION
        with self.assertRaises(ValidationError):
            self.cup_match.save()
