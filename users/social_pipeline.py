"""Custom python-social-auth pipeline steps.

Social sign-in never creates a User. A User must already exist (created by
registration or by a Company admin) and belong to an active Company; social
sign-in only proves who they are. That keeps every User inside a Company, as
the tenancy model requires.
"""

from django.contrib.auth import get_user_model
from social_core.exceptions import AuthException

from users.login_company import apply_login_company, resolve_login_company


class SocialSignInRefused(AuthException):
    """Raised to stop sign-in with a message shown on the login page."""

    def __init__(self, backend, message):
        super().__init__(backend, message)
        self.message = message

    def __str__(self):
        return self.message


def require_verified_email(backend, response, user=None, *args, **kwargs):
    """Refuse a Google account whose email Google has not verified.

    We match accounts by email, so an unverified address could let someone
    claim another person's account.
    """
    if user is not None or backend.name != "google-oauth2":
        return None
    if response.get("email_verified") is not True:
        raise SocialSignInRefused(
            backend, "Your Google account email is not verified."
        )
    return None


def associate_existing_user(backend, details, user=None, *args, **kwargs):
    """Find the existing active User with this email, or refuse sign-in."""
    if user is not None:
        return None

    email = (details.get("email") or "").strip()
    if not email:
        raise SocialSignInRefused(
            backend, "Your account provider did not share an email address."
        )

    existing = (
        get_user_model()
        .objects.filter(email__iexact=email, is_active=True)
        .first()
    )
    if existing is None:
        raise SocialSignInRefused(
            backend,
            f"No active {email} account exists here. Ask your company "
            "administrator to invite you, or sign up first.",
        )
    return {"user": existing, "is_new": False}


def assign_login_company(backend, user=None, *args, **kwargs):
    """Put the user into their workspace, as password login does."""
    if user is None:
        return None
    company = resolve_login_company(user)
    if company is None:
        raise SocialSignInRefused(
            backend,
            "Your account is not assigned to an active company. "
            "Contact your administrator.",
        )
    apply_login_company(user, company)
    return None
