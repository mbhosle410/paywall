from django.test import Client

from billing import provider


def send_webhook(provider_payment_id: str, succeeded: bool = True, *, body: bytes | None = None, signature: str | None = None):
    built_body, built_signature = provider.build_webhook(provider_payment_id, succeeded)
    return Client().post(
        "/webhooks/payments",
        data=body if body is not None else built_body,
        content_type="application/json",
        headers={"Paywall-Signature": signature if signature is not None else built_signature},
    )
