import requests
from django.conf import settings
from django.core.management.base import BaseCommand

from billing import provider


class Command(BaseCommand):
    help = "Sends a signed payment webhook, as the provider would: simulate_payment pi_xxx [--fail]"

    def add_arguments(self, parser):
        parser.add_argument("provider_payment_id")
        parser.add_argument("--fail", action="store_true")
        parser.add_argument("--url", default=settings.MOCK_PROVIDER_WEBHOOK_URL)

    def handle(self, provider_payment_id, fail, url, **options):
        body, signature = provider.build_webhook(provider_payment_id, succeeded=not fail)
        response = requests.post(url, data=body, headers={provider.SIGNATURE_HEADER: signature}, timeout=5)
        self.stdout.write(f"{response.status_code} {response.text}")
