"""Public homepage, self-serve signup and provisioning status."""

from __future__ import annotations

import json
import logging
import time
from datetime import timedelta

from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from control import services
from control.forms import SignupForm
from control.models import Plan, Tenant, TenantState
from control.throttle import signup_allowed

logger = logging.getLogger(__name__)

EVENT_CACHE_SECONDS = 60 * 60 * 24


def home(request):
    """Public homepage; authenticated users keep the existing dashboard."""
    if request.user.is_authenticated:
        from payroll import views as payroll_views

        return payroll_views.index(request)

    plans = list(Plan.objects.filter(is_active=True))
    return render(
        request,
        "control/home.html",
        {
            "plans": plans,
            "trial_days": plans[0].trial_days if plans else 14,
            "page_title": "Payroll, HR and compliance for Nigerian teams",
        },
    )


def signup(request):
    if request.method == "POST":
        if not signup_allowed(request):
            return render(
                request,
                "control/signup.html",
                {
                    "form": SignupForm(),
                    "rate_limited": True,
                },
                status=429,
            )

        form = SignupForm(request.POST)
        if form.is_valid():
            try:
                tenant = services.create_signup(
                    company_name=form.cleaned_data["company_name"],
                    owner_email=form.cleaned_data["work_email"],
                    password=form.cleaned_data["password1"],
                    full_name=form.cleaned_data["full_name"],
                    phone=form.cleaned_data.get("phone", ""),
                    industry=form.cleaned_data["industry"],
                    employee_band=form.cleaned_data["employee_band"],
                    plan=form.cleaned_data.get("plan")
                    or Plan.objects.filter(is_active=True).first(),
                )
            except services.SignupError as exc:
                form.add_error(None, str(exc))
            else:
                token = services.verification_token(tenant)
                try:
                    from control.emails import send_verification_email

                    send_verification_email(request, tenant, token)
                except Exception:
                    logger.exception("verification email failed for %s", tenant.slug)
                request.session["signup_email"] = tenant.owner_email
                return redirect("control:signup_sent")
    else:
        form = SignupForm()

    return render(request, "control/signup.html", {"form": form})


@require_GET
def signup_sent(request):
    email = request.session.get("signup_email", "")
    return render(request, "control/signup_sent.html", {"email": email})


@require_GET
def verify(request, token: str):
    try:
        tenant = services.tenant_from_token(token)
        services.verify_email(tenant)
    except services.SignupError as exc:
        return render(
            request,
            "control/signup_error.html",
            {"message": str(exc)},
            status=400,
        )
    return redirect("control:status", token=token)


@require_GET
def status(request, token: str):
    try:
        tenant = services.tenant_from_token(token)
    except services.SignupError as exc:
        return render(
            request,
            "control/signup_error.html",
            {"message": str(exc)},
            status=404,
        )
    events = tenant.events.order_by("created_at")[:40]
    return render(
        request,
        "control/status.html",
        {
            "tenant": tenant,
            "events": events,
            "token": token,
            "is_ready": tenant.state == TenantState.READY,
            "failed": tenant.state == TenantState.FAILED,
        },
    )


@require_GET
def status_json(request, token: str):
    try:
        tenant = services.tenant_from_token(token)
    except services.SignupError:
        return JsonResponse({"error": "not_found"}, status=404)
    payload = {
        "state": tenant.state,
        "ready": tenant.state == TenantState.READY,
        "failed": tenant.state == TenantState.FAILED,
        "url": tenant.base_url if tenant.state == TenantState.READY else "",
        "failure_reason": tenant.failure_reason if tenant.state == TenantState.FAILED else "",
    }
    response = JsonResponse(payload)
    response["Cache-Control"] = "no-store"
    return response


@require_POST
def checkout(request, token: str):
    """Start a Paystack checkout for a workspace that has finished its trial."""
    from control.integrations import paystack

    try:
        tenant = services.tenant_from_token(token)
    except services.SignupError as exc:
        return render(request, "control/signup_error.html", {"message": str(exc)}, status=404)

    plan = tenant.plan or Plan.objects.filter(is_active=True).first()
    if plan is None:
        return redirect("control:status", token=token)

    amount = paystack.amount_for_plan(plan)
    if amount <= 0 or not paystack.is_configured():
        # Trial-first onboarding: nothing to charge yet.
        services.enqueue_provisioning(tenant)
        return redirect("control:status", token=token)

    reference = f"paroll-{tenant.slug}-{int(time.time())}"
    callback = request.build_absolute_uri(reverse("control:status", kwargs={"token": token}))
    try:
        result = paystack.initialize_transaction(
            email=tenant.owner_email,
            amount_kobo=amount,
            reference=reference,
            callback_url=callback,
            metadata={"tenant_id": tenant.pk, "plan": plan.slug},
        )
    except Exception:
        logger.exception("checkout initialization failed for %s", tenant.slug)
        return render(
            request,
            "control/signup_error.html",
            {"message": "We could not reach the payment provider. Please try again."},
            status=502,
        )

    cache.set(f"control:paystack:ref:{reference}", tenant.pk, 60 * 60 * 24)
    return redirect(result["authorization_url"])


@csrf_exempt
@require_POST
def paystack_webhook(request):
    """Idempotent webhook: dedupe on (event, data.id), then act."""
    from control.integrations import paystack

    raw = request.body
    if not paystack.verify_webhook_signature(raw, request.headers):
        return HttpResponse(status=401)

    try:
        event = json.loads(raw.decode())
    except (ValueError, UnicodeDecodeError):
        return HttpResponse(status=400)

    name = event.get("event", "")
    data = event.get("data") or {}
    dedupe_key = f"control:paystack:event:{name}:{data.get('id') or data.get('reference')}"
    if not cache.add(dedupe_key, 1, timeout=EVENT_CACHE_SECONDS):
        return HttpResponse(status=200)

    if name == "charge.success":
        tenant_id = (data.get("metadata") or {}).get("tenant_id")
        if not tenant_id:
            reference = data.get("reference", "")
            tenant_id = cache.get(f"control:paystack:ref:{reference}")
        tenant = Tenant.objects.filter(pk=tenant_id).first() if tenant_id else None
        if tenant is not None:
            _activate_paid_subscription(tenant, data)
            if tenant.state == TenantState.AWAITING_PAYMENT:
                from control.state import transition

                transition(tenant, TenantState.PROVISIONING, reason="payment received")
                services.enqueue_provisioning(tenant)

    return HttpResponse(status=200)


def _activate_paid_subscription(tenant: Tenant, data: dict) -> None:
    subscription = getattr(tenant, "subscription", None)
    if subscription is None:
        return
    now = timezone.now()
    subscription.status = subscription.Status.ACTIVE
    subscription.current_period_start = now
    subscription.current_period_end = now + timedelta(days=30)
    subscription.next_charge_at = subscription.current_period_end
    subscription.last_charge_at = now
    subscription.last_charge_reference = data.get("reference", "")
    subscription.paystack_customer_code = (data.get("customer") or {}).get("customer_code", "")
    authorization = data.get("authorization") or {}
    if authorization.get("authorization_code"):
        subscription.set_authorization_code(authorization["authorization_code"])
    subscription.save()


def start(request):
    """Legacy alias kept so old campaign links keep working."""
    if request.user.is_authenticated:
        return redirect("root")
    return redirect("control:signup")
