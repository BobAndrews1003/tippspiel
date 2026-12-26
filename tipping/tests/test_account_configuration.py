from django.apps import apps
from django.test import SimpleTestCase
from django.urls import NoReverseMatch, reverse


class AccountConfigurationTests(SimpleTestCase):
    def test_account_urls_remain_available_without_socialaccount(self):
        self.assertFalse(
            apps.is_installed("allauth.socialaccount")
        )

        for url_name in (
            "account_login",
            "account_signup",
            "account_reset_password",
            "account_email",
            "account_change_password",
        ):
            with self.subTest(url_name=url_name):
                self.assertTrue(
                    reverse(url_name).startswith("/accounts/")
                )

        with self.assertRaises(NoReverseMatch):
            reverse("socialaccount_connections")
