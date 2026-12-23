"""Paywall settings. Everything that differs between environments comes from env vars."""

import os
from datetime import timedelta
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"Missing environment variable {name}")
    return value


DEBUG = env("DJANGO_DEBUG", "false") == "true"
SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-key" if DEBUG else None)
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
CSRF_TRUSTED_ORIGINS = env("DJANGO_CSRF_TRUSTED_ORIGINS", "http://localhost:8000").split(",")

# Render gives each service a public hostname; trust it without listing it by hand.
if render_host := os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(render_host)
    CSRF_TRUSTED_ORIGINS.append(f"https://{render_host}")

# Demo mode for a free hosted demo: a one-click demo sign-in instead of Keycloak,
# and the mock provider confirms payments in-process (see the README).
DEMO_MODE = env("DEMO_MODE", "false") == "true"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "mozilla_django_oidc",
    "billing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serves /static/ when there is no Nginx in front (the hosted demo).
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    # conn_max_age keeps connections open between requests in each Gunicorn worker.
    "default": dj_database_url.parse(env("DATABASE_URL", "postgres://paywall:paywall@localhost:5432/paywall"), conn_max_age=60)
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

USE_TZ = True
TIME_ZONE = "UTC"

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"  # collectstatic writes here; Nginx serves it

# Behind Nginx: trust its X-Forwarded-* headers.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True

# ---------- Sign-in: the same Keycloak realm as the Newsroom API ----------

OIDC_ISSUER = env("OIDC_ISSUER", "http://localhost:8080/realms/newsroom")
# Server-to-server calls can use an internal address (keycloak:8080 in Docker).
OIDC_INTERNAL_BASE = env("OIDC_INTERNAL_BASE", OIDC_ISSUER)
OIDC_AUDIENCE = env("OIDC_AUDIENCE", "paywall")

# Browser sign-in for the account pages (mozilla-django-oidc, code flow with PKCE).
# ModelBackend signs in demo readers and superusers for the admin.
AUTHENTICATION_BACKENDS = ["billing.auth.KeycloakOIDCBackend", "django.contrib.auth.backends.ModelBackend"]
OIDC_RP_CLIENT_ID = env("OIDC_RP_CLIENT_ID", "paywall-web")
OIDC_RP_CLIENT_SECRET = env("OIDC_RP_CLIENT_SECRET", "paywall-dev-secret")
OIDC_RP_SIGN_ALGO = "RS256"
OIDC_RP_SCOPES = "openid profile email"
OIDC_USE_PKCE = True
OIDC_OP_AUTHORIZATION_ENDPOINT = f"{OIDC_ISSUER}/protocol/openid-connect/auth"  # the browser goes here
OIDC_OP_TOKEN_ENDPOINT = f"{OIDC_INTERNAL_BASE}/protocol/openid-connect/token"
OIDC_OP_USER_ENDPOINT = f"{OIDC_INTERNAL_BASE}/protocol/openid-connect/userinfo"
OIDC_OP_JWKS_ENDPOINT = f"{OIDC_INTERNAL_BASE}/protocol/openid-connect/certs"
LOGIN_URL = "/demo/" if DEMO_MODE else "/oidc/authenticate/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/"

REST_FRAMEWORK = {
    # API callers send a Keycloak access token; the account pages use the session.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "billing.auth.KeycloakJWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_RATES": {"checkout": "10/minute"},
}

# ---------- Payments (a mock provider that behaves like Stripe) ----------

PAYMENT_WEBHOOK_SECRET = env("PAYMENT_WEBHOOK_SECRET", "whsec_dev_only")
PAYMENT_WEBHOOK_TOLERANCE = timedelta(minutes=5)  # reject older signed webhooks (replays)
# In local runs the mock provider "pays" by itself and sends the webhook here.
MOCK_PROVIDER_AUTO_CONFIRM = env("MOCK_PROVIDER_AUTO_CONFIRM", "false") == "true"
MOCK_PROVIDER_WEBHOOK_URL = env("MOCK_PROVIDER_WEBHOOK_URL", "http://web:8000/webhooks/payments")
# Hand the signed webhook straight to the handler instead of POSTing it, for a
# single-process demo with no Celery worker. The signature is still checked.
MOCK_PROVIDER_INPROCESS = env("MOCK_PROVIDER_INPROCESS", "false") == "true"
PAST_DUE_GRACE = timedelta(days=3)

# ---------- Celery: background jobs through Redis ----------

CELERY_BROKER_URL = env("REDIS_URL", "redis://localhost:6379/2")
CELERY_RESULT_BACKEND = None  # we never read task results
CELERY_TASK_ACKS_LATE = True  # a task that crashes mid-way is redelivered, not lost
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_ALWAYS_EAGER = env("CELERY_TASK_ALWAYS_EAGER", "false") == "true"
CELERY_BEAT_SCHEDULE = {
    "renew-due-subscriptions": {"task": "billing.tasks.renew_due_subscriptions", "schedule": 15 * 60},
    "expire-subscriptions": {"task": "billing.tasks.expire_subscriptions", "schedule": 15 * 60},
}

# Django 6.1 configures mail like caches: one entry per mailer.
MAILERS = {"default": {"BACKEND": env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")}}
DEFAULT_FROM_EMAIL = "billing@newsroom.local"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
