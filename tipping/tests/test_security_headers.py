import re

from django.template.loader import get_template
from django.test import TestCase
from django.urls import reverse


class SecurityHeaderTests(TestCase):

    def test_csp_is_enforced_with_request_nonce(self):
        response = self.client.get(
            reverse("account_login")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        policy = response.headers.get(
            "Content-Security-Policy",
            "",
        )

        self.assertTrue(
            policy,
            "CSP-Header fehlt.",
        )

        self.assertIn(
            "default-src 'self'",
            policy,
        )

        self.assertIn(
            "object-src 'none'",
            policy,
        )

        self.assertIn(
            "frame-ancestors 'none'",
            policy,
        )

        nonces = re.findall(r'nonce="([^"]+)"', response.content.decode())
        self.assertTrue(nonces)
        self.assertEqual(len(set(nonces)), 1)
        self.assertIn(f"script-src 'self' 'nonce-{nonces[0]}'", policy)
        self.assertNotIn(
            nonces[0],
            self.client.get(reverse("account_login")).headers["Content-Security-Policy"],
        )

    def test_rate_limit_template_exists(self):
        template = get_template("429.html")

        self.assertIsNotNone(template)
