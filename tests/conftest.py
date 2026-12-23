"""Test setup: a real PostgreSQL, and tokens signed by a test key in place of Keycloak's.

- TEST_DATABASE_URL set (GitHub Actions): use it.
- Otherwise: start a throwaway Postgres container with Testcontainers.
"""

import os
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from rest_framework.test import APIClient

from billing import auth
from billing.models import Plan

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def django_db_modify_db_settings(request):
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        import dj_database_url

        settings.DATABASES["default"].update(dj_database_url.parse(url))
        return
    try:
        from testcontainers.community.postgres import PostgresContainer
    except ImportError:  # older testcontainers
        from testcontainers.postgres import PostgresContainer

    pg = PostgresContainer("postgres:16-alpine").start()
    request.addfinalizer(pg.stop)
    settings.DATABASES["default"].update(
        HOST=pg.get_container_host_ip(),
        PORT=int(pg.get_exposed_port(5432)),
        USER=pg.username,
        PASSWORD=pg.password,
        NAME=pg.dbname,
    )


class _TestKeys:
    """Stands in for PyJWKClient: always returns the test public key."""

    def get_signing_key_from_jwt(self, token):
        return type("Key", (), {"key": PRIVATE_KEY.public_key()})()


@pytest.fixture(autouse=True)
def test_keys(monkeypatch):
    monkeypatch.setattr(auth, "jwks_client", lambda: _TestKeys())


def make_token(sub="reader-1", roles=(), audience="paywall", issuer=None, expires_in=300, key=PRIVATE_KEY, **extra):
    now = int(time.time())
    claims = {
        "sub": sub,
        "iss": issuer or settings.OIDC_ISSUER,
        "aud": audience,
        "iat": now,
        "exp": now + expires_in,
        "email": f"{sub}@example.com",
        "realm_access": {"roles": list(roles)},
        **extra,
    }
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})


@pytest.fixture
def client_for():
    """client_for('reader-1') -> an API client sending that reader's token."""

    def build(sub="reader-1", **token_options):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(sub, **token_options)}")
        return client

    return build


@pytest.fixture
def plans(db):
    monthly = Plan.objects.create(code="monthly", name="Digital monthly", price_paise=19900, interval="month")
    yearly = Plan.objects.create(code="yearly", name="Digital yearly", price_paise=199900, interval="year")
    return {"monthly": monthly, "yearly": yearly}


@pytest.fixture
def checkout(client_for, plans):
    """Starts a checkout and returns the response body."""

    def run(sub="reader-1", plan="monthly", key=None):
        response = client_for(sub).post(
            "/api/checkout", {"plan": plan}, format="json", HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4())
        )
        assert response.status_code == 201, response.content
        return response.json()

    return run
