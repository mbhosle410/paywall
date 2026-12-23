"""Business logic: checkout, webhooks, renewals and expiry. Views and tasks stay thin."""

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import provider
from .models import Entitlement, IdempotencyRecord, Payment, Plan, Subscription, WebhookEvent
from .workflow import next_status

log = logging.getLogger(__name__)
S = Subscription.Status

RENEW_AHEAD = timedelta(hours=24)  # charge a day before the period ends


@dataclass
class Result:
    status: int
    body: dict


def period_after(start: datetime, plan: Plan) -> datetime:
    # relativedelta handles month lengths: Jan 31 + 1 month = Feb 28 (or 29).
    return start + (relativedelta(months=1) if plan.interval == Plan.Interval.MONTH else relativedelta(years=1))


def subscription_view(sub: Subscription) -> dict:
    return {
        "id": sub.id,
        "plan": sub.plan.code,
        "status": sub.status,
        "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None,
        "cancel_at_period_end": sub.cancel_at_period_end,
    }


def set_entitlement(user_sub: str, premium_until: datetime | None) -> None:
    Entitlement.objects.update_or_create(user_sub=user_sub, defaults={"premium_until": premium_until})


def _after_commit_auto_confirm(provider_payment_id: str) -> None:
    if settings.MOCK_PROVIDER_AUTO_CONFIRM:
        from .tasks import deliver_mock_webhook

        transaction.on_commit(lambda: deliver_mock_webhook.apply_async((provider_payment_id, True), countdown=2))


# ---------- checkout ----------


def checkout(user_sub: str, plan_code: str, idempotency_key: str) -> Result:
    """Starts a subscription and its first payment.

    Retrying with the same Idempotency-Key returns the first answer and creates
    nothing new. The same key with a different body is refused.
    """
    request_hash = hashlib.sha256(json.dumps({"plan": plan_code}).encode()).hexdigest()

    def replay() -> Result | None:
        record = IdempotencyRecord.objects.filter(user_sub=user_sub, key=idempotency_key).first()
        if record is None:
            return None
        if record.request_hash != request_hash:
            return Result(422, {"detail": "Idempotency-Key was already used with a different request"})
        return Result(record.response_status, record.response_body)

    if (earlier := replay()) is not None:
        return earlier

    try:
        with transaction.atomic():
            plan = Plan.objects.filter(code=plan_code, active=True).first()
            if plan is None:
                return Result(404, {"detail": "No such plan"})

            # Lock this reader's live subscriptions so two checkouts queue up here.
            live = Subscription.objects.select_for_update().filter(user_sub=user_sub, status__in=Subscription.LIVE)
            if live.exists():
                return Result(409, {"detail": "You already have a subscription"})

            sub = Subscription.objects.create(user_sub=user_sub, plan=plan)
            payment = Payment.objects.create(
                subscription=sub,
                kind=Payment.Kind.FIRST,
                amount_paise=plan.price_paise,
                currency=plan.currency,
                idempotency_key=f"checkout:{user_sub}:{idempotency_key}",
            )
            # With a real provider this is a network call. Passing our key makes the
            # provider idempotent too, so retrying it can't charge twice.
            payment.provider_payment_id = provider.create_payment(plan.price_paise, plan.currency, payment.idempotency_key)
            payment.save(update_fields=["provider_payment_id"])

            body = {
                "subscription": subscription_view(sub),
                "payment": {
                    "id": payment.id,
                    "status": payment.status,
                    "amount_paise": payment.amount_paise,
                    "currency": payment.currency,
                    "provider_payment_id": payment.provider_payment_id,
                },
            }
            IdempotencyRecord.objects.create(
                user_sub=user_sub, key=idempotency_key, request_hash=request_hash, response_status=201, response_body=body
            )
            _after_commit_auto_confirm(payment.provider_payment_id)
            return Result(201, body)
    except IntegrityError:
        # Lost a race: the same key, or a second checkout, committed first.
        # The constraints stopped a duplicate; now answer as if we'd been second in line.
        return replay() or Result(409, {"detail": "You already have a subscription"})


def cancel(user_sub: str) -> Result:
    with transaction.atomic():
        sub = (
            Subscription.objects.select_for_update()
            .select_related("plan")
            .filter(user_sub=user_sub, status__in=Subscription.LIVE)
            .first()
        )
        if sub is None:
            return Result(404, {"detail": "No subscription"})
        if sub.status == S.PENDING:
            sub.status = S.CANCELLED  # nothing was paid yet
        else:
            sub.cancel_at_period_end = True  # keep access until the end of what they paid for
        sub.save(update_fields=["status", "cancel_at_period_end", "updated_at"])
        return Result(200, subscription_view(sub))


# ---------- webhooks ----------


def handle_webhook(body: bytes, signature: str | None) -> Result:
    try:
        provider.verify_signature(body, signature)
    except provider.SignatureError as exc:
        log.warning("webhook rejected: %s", exc)
        return Result(400, {"detail": str(exc)})

    event = json.loads(body)
    if event.get("type") not in ("payment.succeeded", "payment.failed"):
        return Result(200, {"detail": "ignored"})

    with transaction.atomic():
        try:
            with transaction.atomic():  # a savepoint, so a duplicate doesn't abort the outer transaction
                WebhookEvent.objects.create(provider_event_id=event["id"], type=event["type"], payload=event)
        except IntegrityError:
            return Result(200, {"detail": "already processed"})

        payment = (
            Payment.objects.select_for_update()
            .filter(provider_payment_id=event["data"]["payment_id"])
            .select_related("subscription__plan")
            .first()
        )
        if payment is None:
            return Result(404, {"detail": "unknown payment"})
        if payment.status != Payment.Status.PENDING:
            # A different event for a payment that's already final (providers do send these).
            return Result(200, {"detail": f"payment already {payment.status}"})

        sub = Subscription.objects.select_for_update().select_related("plan").get(pk=payment.subscription_id)
        now = timezone.now()

        if sub.status == S.CANCELLED:
            # The reader cancelled before the money arrived. Record the payment,
            # don't reactivate, and flag it: this needs a refund.
            payment.status = Payment.Status.SUCCEEDED if event["type"] == "payment.succeeded" else Payment.Status.FAILED
            payment.save(update_fields=["status", "updated_at"])
            log.warning("payment %s arrived for cancelled subscription %s: refund needed", payment.id, sub.id)
            return Result(200, {"detail": "subscription already cancelled; refund needed"})

        if event["type"] == "payment.succeeded":
            payment.status = Payment.Status.SUCCEEDED
            sub.status = next_status(sub.status, "payment_succeeded")
            # A renewal extends from the old end date, so paying early or late
            # neither loses nor gains days. A first payment starts today.
            start = sub.current_period_end if payment.kind == Payment.Kind.RENEWAL and sub.current_period_end else now
            sub.current_period_end = period_after(start, sub.plan)
            set_entitlement(sub.user_sub, sub.current_period_end)
            from .tasks import send_receipt

            transaction.on_commit(lambda: send_receipt.delay(payment.id))
        else:
            payment.status = Payment.Status.FAILED
            sub.status = next_status(sub.status, "payment_failed")
            if sub.status == S.PAST_DUE:
                set_entitlement(sub.user_sub, sub.current_period_end + settings.PAST_DUE_GRACE)
            else:
                set_entitlement(sub.user_sub, None)

        payment.save(update_fields=["status", "updated_at"])
        sub.save(update_fields=["status", "current_period_end", "updated_at"])
        log.info("payment %s %s, subscription %s now %s", payment.id, payment.status, sub.id, sub.status)
        return Result(200, {"detail": "processed", "subscription": subscription_view(sub)})


# ---------- scheduled jobs ----------


def renew_due_subscriptions(now: datetime | None = None, batch: int = 100) -> int:
    """Creates the renewal payment for subscriptions ending within a day.

    Safe to run twice, or on two workers at once:
    - SKIP LOCKED: each worker takes different rows
    - the idempotency key is unique per subscription *and* period, so a second
      run finds the existing payment instead of making another
    """
    now = now or timezone.now()
    created = 0
    with transaction.atomic():
        due = (
            Subscription.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("plan")
            .filter(status=S.ACTIVE, cancel_at_period_end=False, current_period_end__lte=now + RENEW_AHEAD)
            .order_by("current_period_end")[:batch]
        )
        for sub in due:
            key = f"renewal:{sub.id}:{sub.current_period_end.isoformat()}"
            payment, is_new = Payment.objects.get_or_create(
                idempotency_key=key,
                defaults={
                    "subscription": sub,
                    "kind": Payment.Kind.RENEWAL,
                    "amount_paise": sub.plan.price_paise,
                    "currency": sub.plan.currency,
                },
            )
            if is_new:
                payment.provider_payment_id = provider.create_payment(payment.amount_paise, payment.currency, key)
                payment.save(update_fields=["provider_payment_id"])
                _after_commit_auto_confirm(payment.provider_payment_id)
                created += 1
    return created


def expire_subscriptions(now: datetime | None = None) -> int:
    """Ends subscriptions that were cancelled and have run out, or stayed unpaid past the grace period."""
    now = now or timezone.now()
    ended = 0
    with transaction.atomic():
        cancelled = Subscription.objects.select_for_update(skip_locked=True).filter(
            status=S.ACTIVE, cancel_at_period_end=True, current_period_end__lte=now
        )
        unpaid = Subscription.objects.select_for_update(skip_locked=True).filter(
            status=S.PAST_DUE, current_period_end__lte=now - settings.PAST_DUE_GRACE
        )
        for sub, event in [*((s, "period_ended") for s in cancelled), *((s, "grace_ended") for s in unpaid)]:
            sub.status = next_status(sub.status, event)
            sub.save(update_fields=["status", "updated_at"])
            set_entitlement(sub.user_sub, None)
            ended += 1
    return ended


def entitlement_for(user_sub: str) -> dict:
    ent = Entitlement.objects.filter(user_sub=user_sub).first()
    until = ent.premium_until if ent else None
    return {
        "user": user_sub,
        "premium": bool(until and until > timezone.now()),
        "premium_until": until.isoformat() if until else None,
    }
