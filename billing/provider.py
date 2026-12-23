"""A mock payment provider that behaves like Stripe in the ways that matter.

- create_payment() is idempotent by key: the same key returns the same payment ID,
  so retrying after a timeout never charges twice.
- The result arrives later, as a signed webhook, never in the create response.

Webhook signature (Stripe's scheme):
    Paywall-Signature: t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<raw body>">
The timestamp is signed too, so an old captured webhook can't be replayed later.
"""

import hashlib
import hmac
import json
import time
import uuid

from django.conf import settings

SIGNATURE_HEADER = "Paywall-Signature"


class SignatureError(Exception):
    pass


def create_payment(amount_paise: int, currency: str, idempotency_key: str) -> str:
    """Returns the provider's payment ID. A real one would be a network call."""
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()[:24]
    return f"pi_{digest}"


def sign(body: bytes, secret: str | None = None, timestamp: int | None = None) -> str:
    timestamp = timestamp or int(time.time())
    secret = secret or settings.PAYMENT_WEBHOOK_SECRET
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={mac}"


def verify_signature(body: bytes, header: str | None) -> None:
    if not header:
        raise SignatureError("missing signature")
    try:
        parts = dict(item.split("=", 1) for item in header.split(","))
        timestamp = int(parts["t"])
        received = parts["v1"]
    except (ValueError, KeyError):
        raise SignatureError("malformed signature") from None

    age = abs(time.time() - timestamp)
    if age > settings.PAYMENT_WEBHOOK_TOLERANCE.total_seconds():
        raise SignatureError("signature too old")

    expected = sign(body, timestamp=timestamp).split("v1=")[1]
    # compare_digest takes the same time whether the first or last byte differs,
    # so an attacker can't guess the signature one byte at a time.
    if not hmac.compare_digest(expected, received):
        raise SignatureError("signature does not match")


def build_webhook(provider_payment_id: str, succeeded: bool) -> tuple[bytes, str]:
    """The webhook the provider would send for a payment: (body, signature header)."""
    body = json.dumps(
        {
            "id": f"evt_{uuid.uuid4().hex}",
            "type": "payment.succeeded" if succeeded else "payment.failed",
            "data": {"payment_id": provider_payment_id},
        }
    ).encode()
    return body, sign(body)
