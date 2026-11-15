"""Test helpers shared across apps."""

from __future__ import annotations

import uuid

from django.contrib.auth import get_user_model

from payroll.models import PayrollRun


def approve_and_lock(run: PayrollRun) -> PayrollRun:
    """Walk ``run`` through Submit → Approve → Lock with two distinct users."""
    from payroll.services import pay_run_approval as approval

    User = get_user_model()
    tag = uuid.uuid4().hex[:8]
    maker = User.objects.create_user(email=f"maker-{tag}@test.local", password="x")
    checker = User.objects.create_user(email=f"checker-{tag}@test.local", password="x")
    approval.submit_for_approval(run, maker)
    approval.approve(run, checker)
    approval.lock_and_post(run, checker)
    return run
