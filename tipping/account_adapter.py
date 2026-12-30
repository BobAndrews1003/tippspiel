from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from allauth.account.adapter import DefaultAccountAdapter
from django.contrib.auth import REDIRECT_FIELD_NAME
from django.urls import Resolver404, resolve, reverse


class AccountAdapter(DefaultAccountAdapter):
    def get_email_confirmation_url(self, request, emailconfirmation):
        url = super().get_email_confirmation_url(request, emailconfirmation)
        if request is None:
            return url

        target = request.POST.get(REDIRECT_FIELD_NAME) or request.GET.get(REDIRECT_FIELD_NAME, "")
        invitation = urlsplit(target)
        if invitation.scheme or invitation.netloc:
            return url
        try:
            route = resolve(invitation.path)
        except Resolver404:
            return url
        if route.url_name != "group_invitation":
            return url

        # An email client may open a fresh browser session. Keep the invitation
        # in the confirmation URL and require an explicit join after login.
        destination = reverse("group_invitation", kwargs=route.kwargs)
        login = f"{reverse('account_login')}?{urlencode({REDIRECT_FIELD_NAME: destination})}"
        confirmation = urlsplit(url)
        query = parse_qs(confirmation.query)
        query[REDIRECT_FIELD_NAME] = login
        return urlunsplit(confirmation._replace(query=urlencode(query, doseq=True)))
