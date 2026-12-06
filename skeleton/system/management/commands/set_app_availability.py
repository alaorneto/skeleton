"""Development/CLI counterpart of the platform availability screens (#22).

Apps are closed by default: without an availability row nobody can use them, and
without an ``AppInstallation`` they are disabled. This command opens an app on a
development database or from an operator's shell; HTTP never reaches it.

With ``--suite`` (#1150) the mode and the grants go to every member of an installed suite and
``--enable`` turns its required members on; a member alone is refused, as on the screens.
"""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from skeleton.events.core_events import application_changed
from skeleton.system.app_registry import get_app, validate_configuration
from skeleton.system.applications import require_activation_allowed
from skeleton.tenancy.context import system_context

REASON = "cli:app-availability"


class Command(BaseCommand):
    help = "Set an installed app's availability (all/selected), grant organizations and optionally enable it there."

    def add_arguments(self, parser):
        parser.add_argument("app_label", nargs="?")
        parser.add_argument("--suite", metavar="SUITE_ID", help="An installed suite instead of one app (#1150).")
        parser.add_argument("--mode", choices=("all", "selected"), required=True)
        parser.add_argument("--grant", action="append", default=[], metavar="SLUG", help="Admit an organization.")
        parser.add_argument(
            "--enable",
            action="append",
            default=[],
            metavar="SLUG",
            help="Also activate the app in an organization (dependencies checked; stops at the first organization that cannot enable the app).",
        )
        parser.add_argument("--database", default="default")

    def handle(self, *args, **options):
        from skeleton.system.models import AppAvailability, AppOrganizationGrant
        from skeleton.tenancy.models import Organization

        using, label = options["database"], options["app_label"]
        labels, enabled_labels = self._labels(label, options["suite"])
        slugs = sorted(set(options["grant"]) | set(options["enable"]))
        with transaction.atomic(using=using), system_context(reason=REASON, using=using):
            organizations = {
                org.slug: org for org in Organization.objects.using(using).filter(slug__in=slugs, is_active=True)
            }
            unknown = sorted(set(slugs) - set(organizations))
            if unknown:
                raise CommandError(f"Unknown or inactive organizations: {', '.join(unknown)}.")
            for member in labels:
                row = AppAvailability.all_objects.using(using).select_for_update().filter(app_label=member).first()
                if row is None:
                    row = AppAvailability(
                        app_label=member, mode=options["mode"], upgrade_state=AppAvailability.UPGRADE_DONE
                    )
                    row.save(using=using)
                elif row.mode != options["mode"]:
                    row.mode = options["mode"]
                    row.save(using=using, update_fields={"mode"})
                selected = set(options["enable"]) if row.mode == "selected" else set()
                for slug in sorted(set(options["grant"]) | selected):
                    grant = (
                        AppOrganizationGrant.all_objects.using(using)
                        .filter(availability=row, granted_organization=organizations[slug])
                        .first()
                    )
                    if grant is None:
                        AppOrganizationGrant(availability=row, granted_organization=organizations[slug]).save(
                            using=using
                        )
                    elif grant.deleted_at is not None:
                        grant.restore(using=using)
        for slug in sorted(set(options["enable"])):
            for member in enabled_labels:
                self._enable(member, organizations[slug], slug, using)
        name = options["suite"] or label
        self.stdout.write(
            self.style.SUCCESS(f"{name}: availability {options['mode']}; enabled in {len(options['enable'])}.")
        )

    def _labels(self, label, suite_id):
        """The apps to open and those ``--enable`` turns on: one app, or a suite's members (#1150)."""
        from skeleton.system.app_registry import suite_of
        from skeleton.system.suites import suite_members

        if bool(label) == bool(suite_id):
            raise CommandError("Give one app_label or --suite.")
        if suite_id:
            try:
                members = suite_members(suite_id)
            except KeyError:
                raise CommandError(f"Unknown installed suite: {suite_id}.") from None
            except ValidationError as exc:
                raise CommandError("; ".join(exc.messages)) from None
            return list(members.labels), list(members.required)
        try:
            manifest = get_app(label)
        except KeyError:
            raise CommandError(f"Unknown installed app: {label}.") from None
        if manifest.library:
            raise CommandError(f"{label} is a first-party library: it follows the apps that depend on it.")
        suite = suite_of(label)
        if suite is not None:
            raise CommandError(f"{label} is part of the suite {suite.suite_id}: use --suite {suite.suite_id}.")
        return [label], [label]

    def _enable(self, label, organization, slug, using):
        from skeleton.system.models import AppInstallation

        manifest = get_app(label)
        # One transaction per organization, like every tenant write of a command.
        with (
            transaction.atomic(using=using),
            system_context(reason=REASON, organization_id=organization.pk, using=using),
        ):
            record = AppInstallation.objects.using(using).filter(app_label=label).first()
            if record is not None and record.enabled:
                return
            # The same rule as configure_application, and the same event (#282).
            try:
                require_activation_allowed(label, enabled=True)
            except ValidationError as exc:
                raise CommandError(f"{label} cannot be enabled in {slug}: {'; '.join(exc.messages)}") from None
            if record is None:
                record = AppInstallation(
                    organization=organization,
                    app_label=label,
                    enabled=True,
                    configuration=validate_configuration(manifest, {}),
                )
                record.save(using=using)
            else:
                record.enabled = True
                record.save(using=using, update_fields={"enabled"})
            application_changed(record, was_enabled=False)
