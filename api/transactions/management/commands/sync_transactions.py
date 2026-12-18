from django.core.management.base import BaseCommand

from transactions import sync, vendor


class Command(BaseCommand):
    help = "Mirror Ledgerly transactions into Postgres. Exits 0 even if the vendor is down."

    def handle(self, *args, **options):
        try:
            self.stdout.write(str(sync.sync_transactions()))
        except vendor.VendorError as e:
            self.stderr.write(f"sync skipped: {e.message}")
