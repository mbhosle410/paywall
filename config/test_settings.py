"""Settings for pytest: run Celery tasks in-process and keep emails in memory."""

import os

os.environ.setdefault("DJANGO_DEBUG", "true")
os.environ.setdefault("DATABASE_URL", "postgres://paywall:paywall@localhost:5432/paywall")

from .settings import *  # noqa: E402,F403

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
MOCK_PROVIDER_AUTO_CONFIRM = False
OIDC_ISSUER = "http://keycloak.test/realms/newsroom"
