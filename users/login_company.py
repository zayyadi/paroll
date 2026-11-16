"""Pick the Company a User lands in at sign-in.

Shared by password login (users.views.MyLoginView) and social sign-in
(users.social_pipeline) so both paths put the user in the same workspace.
"""

from django.conf import settings


def resolve_login_company(user):
    """Return the active Company this user should be signed into, or None."""
    if settings.MULTI_COMPANY_MEMBERSHIP_ENABLED:
        memberships = user.company_memberships.select_related("company").filter(
            company__is_active=True
        )
        if memberships.exists():
            active_company = getattr(user, "active_company", None)
            if active_company and memberships.filter(company=active_company).exists():
                return active_company

            default_membership = memberships.filter(is_default=True).first()
            if default_membership:
                return default_membership.company

            if user.company_id and memberships.filter(company=user.company).exists():
                return user.company

            return memberships.first().company

        if user.company and user.company.is_active:
            return user.company

        if user.active_company and user.active_company.is_active:
            return user.active_company

        return None

    company = user.company or user.active_company
    if company and getattr(company, "is_active", True):
        return company
    return None


def apply_login_company(user, company):
    """Make ``company`` the user's active workspace (and home, if unset)."""
    update_fields = []
    if not user.company_id:
        user.company = company
        update_fields.append("company")
    if user.active_company_id != company.id:
        user.active_company = company
        update_fields.append("active_company")
    if update_fields:
        user.save(update_fields=update_fields)
