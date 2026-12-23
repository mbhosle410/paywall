from django.core.management.base import BaseCommand

from billing.models import Plan

PLANS = [
    ("monthly", "Digital monthly", 19900, "month"),
    ("yearly", "Digital yearly", 199900, "year"),
]


class Command(BaseCommand):
    help = "Creates the two subscription plans (safe to run again)."

    def handle(self, *args, **options):
        for code, name, price, interval in PLANS:
            Plan.objects.update_or_create(code=code, defaults={"name": name, "price_paise": price, "interval": interval})
        self.stdout.write(f"{len(PLANS)} plans ready")
