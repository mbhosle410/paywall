import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from rest_framework.test import APIClient

from .conftest import make_token

pytestmark = pytest.mark.django_db


def call(token, path="/api/subscription"):
    client = APIClient()
    if token:
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client.get(path)


def test_needs_a_token():
    assert call(None).status_code == 401


@pytest.mark.parametrize(
    "options",
    [
        {"audience": "newsroom-api"},  # a token meant for another service
        {"issuer": "http://evil.example/realms/newsroom"},
        {"expires_in": -60},
        {"key": rsa.generate_private_key(public_exponent=65537, key_size=2048)},  # forged
    ],
)
def test_rejects_bad_tokens(options):
    assert call(make_token(**options)).status_code == 401


def test_a_valid_token_creates_the_user_once():
    from django.contrib.auth import get_user_model

    assert call(make_token("reader-9")).status_code == 404  # signed in, just no subscription yet
    call(make_token("reader-9"))
    assert get_user_model().objects.filter(username="reader-9").count() == 1


def test_entitlements_visible_to_the_reader_and_to_services_only(plans):
    assert call(make_token("reader-1"), "/api/entitlements/reader-1").status_code == 200
    assert call(make_token("reader-2"), "/api/entitlements/reader-1").status_code == 403
    service = make_token("service-account-newsroom-service", roles=["entitlements-reader"], client_id="newsroom-service")
    body = call(service, "/api/entitlements/reader-1").json()
    assert body == {"user": "reader-1", "premium": False, "premium_until": None}


def test_plans_are_public(plans):
    response = APIClient().get("/api/plans")
    assert [p["code"] for p in response.json()] == ["monthly", "yearly"]
