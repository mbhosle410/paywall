"""Billing tables.

plans           what can be bought
subscriptions   one reader's subscription and where it is in its lifecycle
payments        each attempt to take money, first or renewal
entitlements    what a reader may read right now (fast lookup for other services)
webhook_events  provider events already handled, so a replay does nothing
idempotency     responses to checkout requests, so a retried request gets the same answer

Money is stored in paise (integers). Floats can't represent 0.10 exactly.
Users are identified by their Keycloak ID (`sub`), shared with the Newsroom API.
"""

from django.db import models
from django.db.models import Q


class Plan(models.Model):
    class Interval(models.TextChoices):
        MONTH = "month"
        YEAR = "year"

    code = models.SlugField(unique=True)
    name = models.CharField(max_length=100)
    price_paise = models.PositiveIntegerField()
    currency = models.CharField(max_length=3, default="INR")
    interval = models.CharField(max_length=10, choices=Interval.choices)
    active = models.BooleanField(default=True)

    class Meta:
        db_table = "plans"
        constraints = [models.CheckConstraint(condition=Q(price_paise__gt=0), name="plan_price_positive")]

    def __str__(self) -> str:
        return f"{self.name} ({self.price_paise / 100:.2f} {self.currency}/{self.interval})"


class Subscription(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"  # checkout started, first payment not confirmed
        ACTIVE = "active"
        PAST_DUE = "past_due"  # a renewal failed; still readable during the grace period
        CANCELLED = "cancelled"

    LIVE = [Status.PENDING, Status.ACTIVE, Status.PAST_DUE]

    user_sub = models.CharField(max_length=255, db_index=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    current_period_end = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "subscriptions"
        constraints = [
            # The database itself refuses a second live subscription for one reader,
            # even if two checkouts race past the application's own check.
            models.UniqueConstraint(
                fields=["user_sub"], condition=Q(status__in=["pending", "active", "past_due"]), name="one_live_subscription"
            )
        ]
        indexes = [models.Index(fields=["status", "current_period_end"], name="ix_subscriptions_due")]

    def __str__(self) -> str:
        return f"{self.user_sub} {self.plan.code} {self.status}"


class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        SUCCEEDED = "succeeded"
        FAILED = "failed"

    class Kind(models.TextChoices):
        FIRST = "first"
        RENEWAL = "renewal"

    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name="payments")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount_paise = models.PositiveIntegerField()
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    # The same key always means the same payment: a retried checkout or a renewal
    # job that runs twice can't charge twice.
    idempotency_key = models.CharField(max_length=200, unique=True)
    provider_payment_id = models.CharField(max_length=100, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments"
        constraints = [models.CheckConstraint(condition=Q(amount_paise__gt=0), name="payment_amount_positive")]


class Entitlement(models.Model):
    user_sub = models.CharField(max_length=255, unique=True)
    premium_until = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "entitlements"


class WebhookEvent(models.Model):
    provider_event_id = models.CharField(max_length=100, unique=True)
    type = models.CharField(max_length=50)
    payload = models.JSONField()
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "webhook_events"


class IdempotencyRecord(models.Model):
    user_sub = models.CharField(max_length=255)
    key = models.CharField(max_length=200)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField()
    response_body = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "idempotency_records"
        constraints = [models.UniqueConstraint(fields=["user_sub", "key"], name="uq_idempotency_user_key")]
