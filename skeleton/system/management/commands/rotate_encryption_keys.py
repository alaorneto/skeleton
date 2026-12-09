"""Offline re-encryption of a Fernet keyring to its first key (#904): ``--keyring <SETTING>`` or ``--all``."""

from django.core.management.base import BaseCommand, CommandError

from skeleton.system.key_rotation import RotationError, known_keyrings, rotate_keyring


class Command(BaseCommand):
    help = (
        "Reencrypt every secret of a keyring (MFA_, IDENTITY_PROVIDER_, INTEGRATION_, BILLING_, "
        "REMOTE_INSTANCE_, FILES_STORAGE_ or APP_SECRET_ENCRYPTION_KEYS) with its first key. Run with the new key "
        "first and every old key after it; remove an old key only after this succeeds. Prints only "
        "counts and IDs, never a value."
    )

    def add_arguments(self, parser):
        target = parser.add_mutually_exclusive_group(required=True)
        target.add_argument("--keyring", help="The setting of the keyring, such as INTEGRATION_ENCRYPTION_KEYS.")
        target.add_argument("--all", action="store_true", help="Every keyring with stored data.")
        parser.add_argument("--dry-run", action="store_true", help="Decrypt and count; write nothing.")
        parser.add_argument("--database", default="default")

    def handle(self, *args, keyring=None, all=False, dry_run=False, database="default", **options):
        keyrings = known_keyrings() if all else [keyring]
        verb = "would rotate" if dry_run else "rotated"
        total = 0
        for name in keyrings:
            try:
                results = rotate_keyring(name, using=database, dry_run=dry_run)
            except RotationError as exc:
                raise CommandError(f"{name}: {exc}") from exc
            for result in results:
                total += len(result.ids)
                self.stdout.write(
                    f"{name} {result.label}.{result.field}: {verb} {len(result.ids)} ({', '.join(result.ids) or 'none'})."
                )
        self.stdout.write(f"{'Would rotate' if dry_run else 'Rotated'} {total} secrets.")
