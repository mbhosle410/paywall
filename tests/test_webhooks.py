import time
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone

from billing import provider
from billing.models import Payment, Subscription

from .helpers import send_webhook

pytestmark = pytest.mark.django_db


def test_a_successful_payment_activates_the_subscription_and_sends_a_receipt(
    checkout, client_for, django_capture_on_commit_callbacks
):
    body = checkout()
    with django_capture_on_commit_callbacks(execute=True):
        response = send_webhook(body["payment"]["provider_payment_id"])
    assert response.status_code == 200

    sub = Subscription.objects.get()
    assert sub.status == "active"
    assert timedelta(days=27) < sub.current_period_end - timezone.now() <= timedelta(days=31)
    assert client_for().get("/api/entitlements/reader-1").json()["premium"] is True
    assert len(mail.outbox) == 1 and "Digital monthly" in mail.outbox[0].subject


def test_a_replayed_webhook_changes_nothing(checkout, django_capture_on_commit_callbacks):
    payment_id = checkout()["payment"]["provider_payment_id"]
    body, signature = provider.build_webhook(payment_id, True)
    with django_capture_on_commit_callbacks(execute=True):
        send_webhook(payment_id, body=body, signature=signature)
        again = send_webhook(payment_id, body=body, signature=signature)
    assert again.json()["detail"] == "already processed"
    assert len(mail.outbox) == 1


def test_a_second_event_for_a_finished_payment_is_ignored(checkout):
    payment_id = checkout()["payment"]["provider_payment_id"]
    send_webhook(payment_id, succeeded=True)
    late_failure = send_webhook(payment_id, succeeded=False)  # different event ID, same payment
    assert "already succeeded" in late_failure.json()["detail"]
    assert Subscription.objects.get().status == "active"


def test_a_failed_first_payment_cancels_and_gives_no_access(checkout, client_for):
    payment_id = checkout()["payment"]["provider_payment_id"]
    send_webhook(payment_id, succeeded=False)
    assert Subscription.objects.get().status == "cancelled"
    assert Payment.objects.get().status == "failed"
    assert client_for().get("/api/entitlements/reader-1").json()["premium"] is False


@pytest.mark.parametrize(
    "signature",
    [
        "",  # missing
        "t=1,v1=abc",  # far too old
        "nonsense",
        f"t={int(time.time())},v1={'0' * 64}",  # fresh but wrong
    ],
)
def test_rejects_unsigned_or_badly_signed_webhooks(checkout, signature):
    payment_id = checkout()["payment"]["provider_payment_id"]
    body, _ = provider.build_webhook(payment_id, True)
    assert send_webhook(payment_id, body=body, signature=signature).status_code == 400
    assert Subscription.objects.get().status == "pending"


def test_a_tampered_body_fails_the_signature(checkout):
    payment_id = checkout()["payment"]["provider_payment_id"]
    body, signature = provider.build_webhook(payment_id, False)
    tampered = body.replace(b"payment.failed", b"payment.succeeded")
    assert send_webhook(payment_id, body=tampered, signature=signature).status_code == 400


def test_money_for_a_cancelled_checkout_is_flagged_for_refund(checkout, client_for):
    payment_id = checkout()["payment"]["provider_payment_id"]
    client_for().post("/api/subscription/cancel")
    response = send_webhook(payment_id)
    assert "refund" in response.json()["detail"]
    assert Subscription.objects.get().status == "cancelled"
