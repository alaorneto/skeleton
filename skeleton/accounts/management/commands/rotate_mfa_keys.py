"""Offline rotation of allauth MFA secrets: an alias of ``rotate_encryption_keys`` (#904)."""

from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Reencrypt supported allauth MFA secrets using the first MFA_ENCRYPTION_KEYS key "
        "(same as rotate_encryption_keys --keyring MFA_ENCRYPTION_KEYS)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, database="default", dry_run=False, **options):
        call_command(
            "rotate_encryption_keys",
            keyring="MFA_ENCRYPTION_KEYS",
            database=database,
            dry_run=dry_run,
            stdout=self.stdout,
            stderr=self.stderr,
        )
