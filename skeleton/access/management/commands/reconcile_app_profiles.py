"""Reconcile the access profiles of the apps (#1059) in every active organization, one transaction each."""

from django.core.management.base import BaseCommand, CommandError

from skeleton.access.profiles import reconcile_app_profiles


class Command(BaseCommand):
    help = (
        "Cria ou atualiza os papéis e grupos dos perfis de acesso das apps efetivas e ajusta as permissões "
        "de cada um; idempotente."
    )

    def add_arguments(self, parser):
        parser.add_argument("--organization", help="Slug de uma organização; sem ele, todas as ativas.")
        parser.add_argument("--database", default="default")

    def handle(self, *args, organization, database, **options):
        from skeleton.tenancy.models import Organization

        # Materialize IDs first: no global transaction wraps the per-organization loop.
        rows = Organization.all_objects.using(database).filter(is_active=True, deleted_at__isnull=True)
        if organization:
            rows = rows.filter(slug=organization)
        organization_ids = list(rows.order_by("sysid").values_list("sysid", flat=True))
        if organization and not organization_ids:
            raise CommandError(f"Organização ativa não encontrada: {organization}.")
        notes = 0
        for organization_id in organization_ids:
            for note in reconcile_app_profiles(organization_id=organization_id, using=database):
                notes += 1
                self.stderr.write(f"{organization_id}: {note}")
        self.stdout.write(f"Organizações reconciliadas: {len(organization_ids)}; avisos: {notes}.")
