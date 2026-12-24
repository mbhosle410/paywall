# Paywall

**Live demo:** [paywall-awwp.onrender.com](https://paywall-awwp.onrender.com).
One click gives you a throwaway reader account. Subscribe and a mock payment turns
premium access on, with no real money. Renewals don't run in the demo. It's on a free
plan, so the first visit after 15 idle minutes takes about a minute to wake it.
[How it's deployed](#deploy-a-free-live-demo).

The subscription service for the Newsroom platform: readers pick a plan, pay, and
get premium access; other services ask it who has access. Built with Django and
Django REST Framework, with Celery for background jobs and Gunicorn behind Nginx.

What it shows:

- **Django and its ORM** on PostgreSQL: models with check and partial unique
  constraints, migrations, the admin.
- **A transaction-heavy workflow:** checkout, payment webhooks and renewals use
  `transaction.atomic`, `select_for_update` and `SKIP LOCKED`, so retries and races
  can't charge twice or create two subscriptions.
- **Idempotency keys** on checkout, and **signed, replay-proof webhooks** from a mock
  payment provider that behaves like Stripe.
- **Background jobs with Celery and Redis:** receipts with retries and backoff,
  renewals and expiry on a Celery Beat schedule.
- **Gunicorn behind Nginx:** worker counts measured with k6, timeouts, static files,
  gzip and rate limits.
- **One sign-in across two apps:** the same Keycloak realm as the Newsroom API. A
  reader's token works on both APIs, the account pages sign in through the browser,
  and another service can check a reader's entitlement with a service token.

## Architecture

```
 reader's browser ──▶ Nginx :8000 ──▶ Gunicorn (Django + DRF) ──▶ PostgreSQL
                       │ static files,          │  ▲
                       │ gzip, rate limits      │  │ signed webhook
                       │                        ▼  │
                       │                  Redis ──▶ Celery worker: receipts, mock provider
                       │                        ▲
                       │                  Celery beat: renewals and expiry every 15 minutes
                       ▼
                 Keycloak (shared realm "newsroom")
                   ├─ newsroom-web  (reader tokens for both APIs, PKCE)
                   ├─ paywall-web   (account pages, code flow + PKCE)
                   └─ newsroom-service (service account, client credentials)
```

## Run it

Put this repo next to newsroom-api (the realm file comes from there), then:

```bash
docker compose up --build
```

Open http://localhost:8000, sign in as `asha` / `asha-demo-pass`, and press Subscribe.
The mock provider "pays" a couple of seconds later and sends the webhook; refresh and
the subscription is active. The receipt email is printed in the worker's log
(`docker compose logs worker`). The admin is at /admin (create a superuser with
`docker compose exec web python manage.py createsuperuser`).

### The API

```bash
# A reader's token (from newsroom-api: npm run token). It works on both APIs.
curl -s localhost:8000/api/plans
curl -s -X POST localhost:8000/api/checkout -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: $(uuidgen)" -H 'content-type: application/json' -d '{"plan": "monthly"}'
curl -s localhost:8000/api/subscription -H "Authorization: Bearer $TOKEN"

# What another service would do: get a service token, then ask about a reader.
SERVICE_TOKEN=$(curl -s -X POST localhost:8080/realms/newsroom/protocol/openid-connect/token \
  -d grant_type=client_credentials -d client_id=newsroom-service \
  -d client_secret=newsroom-service-dev-secret | jq -r .access_token)
curl -s localhost:8000/api/entitlements/<reader's Keycloak ID> -H "Authorization: Bearer $SERVICE_TOKEN"
```

| Method and path | Who | What |
| --- | --- | --- |
| `GET /api/plans` | anyone | the plans |
| `POST /api/checkout` | signed-in reader | start a subscription; needs an `Idempotency-Key` header |
| `GET /api/subscription` | signed-in reader | their latest subscription |
| `POST /api/subscription/cancel` | signed-in reader | cancel at the end of the period (or at once if unpaid) |
| `GET /api/entitlements/:sub` | that reader, or a service with `entitlements-reader` | `{ premium, premium_until }` |
| `POST /webhooks/payments` | the payment provider | signed payment results |
| `GET /health`, `/health/live` | anyone | readiness (database) and liveness |

To play the provider by hand, turn off `MOCK_PROVIDER_AUTO_CONFIRM` and run
`docker compose exec web python manage.py simulate_payment <provider_payment_id> [--fail]`.

### Tests

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest                        # starts a throwaway Postgres with Testcontainers
TEST_DATABASE_URL=postgres://paywall:paywall@localhost:5432/paywall pytest   # or use yours
```

42 tests against real PostgreSQL: the lifecycle rules, tokens (wrong audience,
issuer, expired, forged), entitlement permissions, checkout (idempotent retries, a
reused key with a different body, two checkouts racing in real threads, the same key
twice at once), webhooks (bad, old and tampered signatures, replays, a late second
event, a failed first payment, money arriving for a cancelled checkout), renewals
(once per period however often the job runs, extending from the old end date, the
grace period, cancel at period end).

## Deploy a free live demo

A demo runs at no cost on Render's free plan with Neon's free Postgres. The free plan
has no background workers and Keycloak isn't hosted, so `DEMO_MODE` changes three
things, all set in `render.yaml`:

- **Sign-in:** `/demo/` makes a throwaway reader account in one click, in place of
  the Keycloak sign-in. Keycloak tokens still work on the API if you point it at a
  realm.
- **Background jobs:** `CELERY_TASK_ALWAYS_EAGER=true` runs the receipt task in the
  web process. The receipt shows in Render's logs.
- **Payments:** with `MOCK_PROVIDER_INPROCESS=true` the mock provider hands its
  signed webhook straight to the same handler, which still checks the signature.

Renewals and expiry run on Celery Beat, so the demo doesn't run them.

1. In Neon, add a database named `paywall` and copy its connection string
   (`postgresql://...neon.tech/paywall?sslmode=require`).
2. In Render, choose **New > Blueprint**, pick this repository and paste the
   connection string as `DATABASE_URL`. Render generates the two secrets.

On start the image runs the migrations, adds the plans and serves on Render's port,
with WhiteNoise serving the static files. The free service sleeps after 15 minutes
without traffic, and the next visit takes about a minute to wake it.

## Schema

```
plans              code (unique), name, price_paise (> 0), currency, interval, active
subscriptions      user_sub, plan → plans, status, current_period_end, cancel_at_period_end
                   unique (user_sub) WHERE status IN (pending, active, past_due)
                   index (status, current_period_end) for the renewal job
payments           subscription → subscriptions, kind (first | renewal), amount_paise (> 0),
                   status, idempotency_key (unique), provider_payment_id (unique)
entitlements       user_sub (unique), premium_until
webhook_events     provider_event_id (unique), type, payload
idempotency_records  (user_sub, key) unique, request_hash, response_status, response_body
```

## Subscription lifecycle

```
pending --paid--> active --renewal failed--> past_due --paid--> active
   |                 |                           |
 failed      cancelled, period over       3-day grace over
   v                 v                           v
cancelled        cancelled                   cancelled
```

The rules are in `billing/workflow.py`, with nothing else in that file.

## Gunicorn workers

`k6/entitlements.js`, 30 users for 20 seconds, straight at Gunicorn (the endpoint other
services call: a JWT check and one query), on a 4-CPU VM with k6 running on the same
machine:

| Workers (`WEB_CONCURRENCY`) | p95 latency | Requests per second |
| --- | --- | --- |
| 1 | 131 ms | 243 |
| 3 | 81 ms | 657 |
| 9 (2 × CPUs + 1) | 58 ms | 808 |

Going from 3 to 9 workers helped much less than going from 1 to 3: the CPUs were busy,
shared with k6. Re-run it on the machine you deploy to before picking a number.

Nginx's limits, checked with a burst of 40 requests at once to `/api/plans`: 21 got
through (the rate plus a burst of 20) and 19 got 429.

## Design choices

- **Money in paise, as integers.** Floats can't hold 0.10 exactly.
- **The database enforces one live subscription per reader** with a partial unique
  index. The `select_for_update` check in the code is the polite path; the constraint
  catches the race.
- **Idempotency keys store the first response.** A retry gets the same answer and
  creates nothing. The same key with a different body is a client bug, so it gets 422.
- **The provider is idempotent too:** each payment is created with our key, so retrying
  a provider call after a timeout can't charge twice.
- **Webhooks are signed over the raw body and a timestamp** (Stripe's scheme), checked
  with a constant-time compare, and rejected if older than 5 minutes. Each event ID is
  stored, so a replay does nothing. A second event for an already-final payment is
  ignored.
- **Side effects after commit.** Receipts and the mock provider's callback are queued
  with `transaction.on_commit`, so a rolled-back transaction never sends an email.
- **Renewals can run twice safely:** `SKIP LOCKED` splits rows between workers, and the
  renewal's idempotency key includes the period, so a second run finds the payment it
  already made.
- **Renewals extend from the old end date,** so paying a day early or late neither loses
  nor gains a day.
- **Celery with `acks_late`:** a task that dies half-way is delivered again, which is
  why every task is idempotent.
- **JWTs are verified locally** against Keycloak's cached public keys, the same as the
  Newsroom API's guard. The browser pages use mozilla-django-oidc with PKCE and a
  Django session.
- **Usernames are Keycloak IDs,** so a reader is the same person in both services.

## What I'd change for production

- A real provider (Stripe or Razorpay): call it outside the database transaction (write
  a pending payment, commit, call the provider with our idempotency key, record the
  result) so a slow provider doesn't hold row locks.
- Retry failed renewals a few times during the grace period before ending them.
- Let the Newsroom API call `/api/entitlements` to gate premium articles, caching the
  answer for a minute.
- Refunds, invoices with tax (GST), proration on plan changes.
- Secrets from a secret manager; HTTPS at Nginx; a Celery dead-letter queue and alerts
  on task failures.

## Project layout

```
billing/
  models.py      the tables and their constraints
  workflow.py    subscription lifecycle rules
  services.py    checkout, webhooks, renewals, expiry: all the transactions
  provider.py    mock payment provider and webhook signatures
  auth.py        Keycloak JWT authentication and the browser sign-in backend
  views.py       DRF API, webhook endpoint, account pages
  tasks.py       Celery tasks
  management/commands/  seed_plans, simulate_payment
config/          settings, URLs, Celery app
docker/          Nginx config, entrypoint
gunicorn.conf.py Gunicorn settings
k6/              load test
tests/           pytest suite
```

## What I learned

<!-- Two lines per working day: what you built, what surprised you. -->
