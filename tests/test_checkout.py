import threading
import uuid

import pytest
from django.db import connection

from billing.models import IdempotencyRecord, Payment, Subscription

pytestmark = pytest.mark.django_db


def test_starts_a_pending_subscription_and_payment(checkout):
    body = checkout()
    assert body["subscription"]["status"] == "pending"
    assert body["payment"]["amount_paise"] == 19900
    assert body["payment"]["provider_payment_id"].startswith("pi_")
    assert Payment.objects.get().kind == "first"


def test_needs_an_idempotency_key(client_for, plans):
    response = client_for().post("/api/checkout", {"plan": "monthly"}, format="json")
    assert response.status_code == 400


def test_a_retry_with_the_same_key_returns_the_same_answer_and_charges_once(client_for, plans):
    client, key = client_for(), str(uuid.uuid4())
    first = client.post("/api/checkout", {"plan": "monthly"}, format="json", HTTP_IDEMPOTENCY_KEY=key)
    again = client.post("/api/checkout", {"plan": "monthly"}, format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json() == first.json()
    assert Payment.objects.count() == 1


def test_the_same_key_with_a_different_request_is_refused(client_for, plans):
    client, key = client_for(), str(uuid.uuid4())
    client.post("/api/checkout", {"plan": "monthly"}, format="json", HTTP_IDEMPOTENCY_KEY=key)
    response = client.post("/api/checkout", {"plan": "yearly"}, format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert response.status_code == 422


def test_one_live_subscription_per_reader(checkout, client_for):
    checkout()
    response = client_for().post("/api/checkout", {"plan": "yearly"}, format="json", HTTP_IDEMPOTENCY_KEY="another")
    assert response.status_code == 409


def test_unknown_plan(client_for, plans):
    response = client_for().post("/api/checkout", {"plan": "gold"}, format="json", HTTP_IDEMPOTENCY_KEY="k")
    assert response.status_code == 404


def test_cancelling_a_pending_checkout_ends_it(checkout, client_for):
    checkout()
    response = client_for().post("/api/subscription/cancel")
    assert response.json()["status"] == "cancelled"


@pytest.mark.django_db(transaction=True)  # real commits, so the two threads really race
def test_two_checkouts_at_once_create_one_subscription(plans):
    from billing import services

    results = []

    def attempt(key):
        try:
            results.append(services.checkout("racer", "monthly", key).status)
        finally:
            connection.close()

    threads = [threading.Thread(target=attempt, args=(f"key-{n}",)) for n in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results) == [201, 409]
    assert Subscription.objects.filter(user_sub="racer").count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_same_key_twice_at_once_gives_one_payment_and_the_same_answer(plans):
    from billing import services

    results = []

    def attempt():
        try:
            results.append(services.checkout("racer", "monthly", "same-key"))
        finally:
            connection.close()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert [r.status for r in results] == [201, 201]
    assert results[0].body == results[1].body
    assert Payment.objects.count() == 1
    assert IdempotencyRecord.objects.count() == 1
