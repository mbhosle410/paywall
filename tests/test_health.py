import pytest
from django.test import Client


@pytest.mark.django_db
def test_health():
    assert Client().get("/health").json() == {"status": "ok"}
    assert Client().get("/health/live").status_code == 200
