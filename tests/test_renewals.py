from datetime import timedelta

import pytest
from django.utils import timezone

from billing import services
from billing.models import Payment, Subscription

from .helpers import send_webhook

pytestmark = pytest.mark.django_db


@pytest.fixture
def active(checkout):
    """An active monthly subscription for reader-1."""
    send_webhook(checkout()["payment"]["provider_payment_id"])
    return Subscription.objects.get()


def ends_in(sub, delta):
    sub.current_period_end = timezone.now() + delta
    sub.save()
    return sub.current_period_end


def test_charges_a_subscription_ending_within_a_day_once_however_often_the_job_runs(active):
    ends_in(active, timedelta(hours=12))
    assert services.renew_due_subscriptions() == 1
    assert services.renew_due_subscriptions() == 0  # same period: finds the payment it already made
    assert Payment.objects.filter(kind="renewal").count() == 1


def test_leaves_subscriptions_that_are_not_due(active):
    ends_in(active, timedelta(days=10))
    assert services.renew_due_subscriptions() == 0


def test_a_paid_renewal_extends_from_the_old_end_date(active):
    old_end = ends_in(active, timedelta(hours=12))
    services.renew_due_subscriptions()
    renewal = Payment.objects.get(kind="renewal")
    send_webhook(renewal.provider_payment_id)
    active.refresh_from_db()
    assert active.status == "active"
    assert active.current_period_end.date() == services.period_after(old_end, active.plan).date()


def test_a_failed_renewal_keeps_access_for_the_grace_period_then_ends(active, client_for, settings):
    end = ends_in(active, timedelta(hours=1))
    services.renew_due_subscriptions()
    send_webhook(Payment.objects.get(kind="renewal").provider_payment_id, succeeded=False)
    active.refresh_from_db()
    assert active.status == "past_due"
    assert client_for().get("/api/entitlements/reader-1").json()["premium"] is True

    assert services.expire_subscriptions(now=end + settings.PAST_DUE_GRACE - timedelta(minutes=1)) == 0
    assert services.expire_subscriptions(now=end + settings.PAST_DUE_GRACE + timedelta(minutes=1)) == 1
    active.refresh_from_db()
    assert active.status == "cancelled"
    assert client_for().get("/api/entitlements/reader-1").json()["premium"] is False


def test_a_cancelled_subscription_runs_to_the_end_of_its_period_without_renewing(active, client_for):
    client_for().post("/api/subscription/cancel")
    active.refresh_from_db()  # pick up cancel_at_period_end before saving the new end date
    end = ends_in(active, timedelta(hours=2))
    assert services.renew_due_subscriptions() == 0
    assert services.expire_subscriptions(now=end - timedelta(minutes=1)) == 0
    assert services.expire_subscriptions(now=end + timedelta(minutes=1)) == 1
    active.refresh_from_db()
    assert active.status == "cancelled"
