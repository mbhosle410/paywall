import pytest
from django.test import Client

from billing.models import Subscription

pytestmark = pytest.mark.django_db


def test_demo_pages_are_off_unless_demo_mode(settings):
    settings.DEMO_MODE = False
    assert Client().get("/demo/").status_code == 404
    assert Client().post("/demo/").status_code == 404


def test_demo_sign_in_makes_a_reader_and_opens_the_account_page(settings, plans):
    settings.DEMO_MODE = True
    client = Client()
    assert client.get("/demo/").status_code == 200
    response = client.post("/demo/")
    assert response.status_code == 302 and response.url == "/"
    page = client.get("/")
    assert page.status_code == 200
    assert b"Demo reader" in page.content
    assert b"/demo/logout" in page.content


def test_demo_subscribe_is_confirmed_in_process(settings, plans, django_capture_on_commit_callbacks):
    settings.DEMO_MODE = True
    settings.MOCK_PROVIDER_AUTO_CONFIRM = True
    settings.MOCK_PROVIDER_INPROCESS = True
    client = Client()
    client.post("/demo/")
    plan = client.get("/").context["plans"][0]
    with django_capture_on_commit_callbacks(execute=True):
        client.post("/subscribe", {"plan": plan.code, "idempotency_key": "demo-key-1"})
    sub = Subscription.objects.get()
    assert sub.status == Subscription.Status.ACTIVE
    assert client.get("/").context["entitlement"]["premium"] is True


def test_demo_logout(settings):
    settings.DEMO_MODE = True
    client = Client()
    client.post("/demo/")
    assert client.post("/demo/logout").status_code == 302
    assert client.get("/").status_code == 302  # back to the demo sign-in
