"""Signup form. One page, four groups, Nigerian defaults."""

from __future__ import annotations

from django import forms
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from control.models import Plan

INPUT = (
    "w-full rounded-xl border border-outline-variant bg-white px-4 py-2.5 "
    "text-sm text-on-surface focus:border-primary focus:outline-none "
    "focus:ring-2 focus:ring-primary/20"
)
LABEL = "mb-1.5 block text-xs font-bold uppercase tracking-[0.12em] text-on-secondary"

INDUSTRIES = [
    ("technology", "Technology / software"),
    ("financial-services", "Financial services"),
    ("manufacturing", "Manufacturing"),
    ("retail", "Retail and distribution"),
    ("healthcare", "Healthcare"),
    ("education", "Education"),
    ("hospitality", "Hospitality"),
    ("logistics", "Logistics and transport"),
    ("construction", "Construction and real estate"),
    ("oil-gas", "Oil, gas and energy"),
    ("professional-services", "Professional services"),
    ("ngo", "NGO / non-profit"),
    ("public-sector", "Public sector"),
    ("other", "Other"),
]

EMPLOYEE_BANDS = [
    ("1-10", "1-10"),
    ("11-50", "11-50"),
    ("51-200", "51-200"),
    ("201-500", "201-500"),
    ("500+", "500+"),
]

BLOCKED_EMAIL_DOMAINS = {
    "mailinator.com",
    "guerrillamail.com",
    "10minutemail.com",
    "tempmail.com",
    "temp-mail.org",
    "yopmail.com",
    "sharklasers.com",
    "trashmail.com",
}


class SignupForm(forms.Form):
    company_name = forms.CharField(
        max_length=120,
        label="Company name",
        widget=forms.TextInput(
            attrs={"class": INPUT, "placeholder": "Acme Manufacturing Ltd", "autofocus": True}
        ),
    )
    industry = forms.ChoiceField(
        choices=INDUSTRIES,
        initial="technology",
        widget=forms.Select(attrs={"class": INPUT}),
    )
    employee_band = forms.ChoiceField(
        choices=EMPLOYEE_BANDS,
        initial="11-50",
        label="Employees",
        widget=forms.Select(attrs={"class": INPUT}),
    )
    full_name = forms.CharField(
        max_length=150,
        label="Your name",
        widget=forms.TextInput(attrs={"class": INPUT, "placeholder": "Ada Okafor"}),
    )
    work_email = forms.EmailField(
        label="Work email",
        widget=forms.EmailInput(
            attrs={"class": INPUT, "placeholder": "ada@acme.ng", "autocomplete": "email"}
        ),
    )
    phone = forms.CharField(
        max_length=30,
        required=False,
        label="Phone (optional)",
        widget=forms.TextInput(
            attrs={"class": INPUT, "placeholder": "+234 801 234 5678", "inputmode": "tel"}
        ),
    )
    password1 = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(
            attrs={"class": INPUT, "autocomplete": "new-password"}
        ),
    )
    password2 = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput(
            attrs={"class": INPUT, "autocomplete": "new-password"}
        ),
    )
    plan = forms.ModelChoiceField(
        queryset=Plan.objects.none(),
        required=False,
        label="Plan",
        widget=forms.Select(attrs={"class": INPUT}),
    )
    terms = forms.BooleanField(
        label="I agree to the terms of service and privacy policy",
        widget=forms.CheckboxInput(attrs={"class": "h-4 w-4 rounded border-outline-variant"}),
    )
    # Honeypot: bots fill hidden fields, humans never see them.
    website = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plan"].queryset = Plan.objects.filter(is_active=True)
        self.fields["plan"].empty_label = "Choose a plan"

    def clean_work_email(self):
        email = (self.cleaned_data["work_email"] or "").strip().lower()
        domain = email.rsplit("@", 1)[-1]
        blocked = set(getattr(settings, "TENANT_BLOCKED_EMAIL_DOMAINS", BLOCKED_EMAIL_DOMAINS))
        if domain in blocked:
            raise ValidationError(
                "Disposable email domains are not accepted. Use your work email."
            )
        return email

    def clean_company_name(self):
        return " ".join((self.cleaned_data["company_name"] or "").split())

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("website"):
            raise ValidationError("Signup could not be completed. Please try again.")
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "Passwords do not match.")
        if password1:
            try:
                validate_password(password1, self.instance if hasattr(self, "instance") else None)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned
