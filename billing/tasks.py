"""Celery tasks. Each one is safe to run more than once (acks_late can redeliver)."""

import logging
import smtplib

import requests
from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail

from . import provider, services
from .models import Payment

log = logging.getLogger(__name__)


@shared_task(
    autoretry_for=(smtplib.SMTPException, ConnectionError),
    retry_backoff=True,  # 1s, 2s, 4s, ... between tries
    retry_backoff_max=300,
    retry_jitter=True,  # spread retries out so they don't all hit the mail server at once
    max_retries=5,
)
def send_receipt(payment_id: int) -> None:
    payment = Payment.objects.select_related("subscription__plan").get(pk=payment_id)
    plan = payment.subscription.plan
    send_mail(
        subject=f"Your receipt for {plan.name}",
        message=(
            f"We received {payment.amount_paise / 100:.2f} {payment.currency} for {plan.name}. "
            f"Payment {payment.provider_payment_id}."
        ),
        from_email=None,
        recipient_list=[f"{payment.subscription.user_sub}@newsroom.local"],
    )
    log.info("receipt sent for payment %s", payment_id)


@shared_task
def renew_due_subscriptions() -> int:
    return services.renew_due_subscriptions()


@shared_task
def expire_subscriptions() -> int:
    return services.expire_subscriptions()


@shared_task(autoretry_for=(requests.RequestException,), retry_backoff=True, max_retries=5)
def deliver_mock_webhook(provider_payment_id: str, succeeded: bool) -> None:
    """Plays the payment provider: 'pays', then calls our webhook, signed."""
    body, signature = provider.build_webhook(provider_payment_id, succeeded)
    if settings.MOCK_PROVIDER_INPROCESS:
        result = services.handle_webhook(body, signature)
        if result.status >= 400:
            raise RuntimeError(f"webhook refused: {result.body}")
        return
    response = requests.post(
        settings.MOCK_PROVIDER_WEBHOOK_URL,
        data=body,
        headers={"Content-Type": "application/json", provider.SIGNATURE_HEADER: signature},
        timeout=5,
    )
    response.raise_for_status()
