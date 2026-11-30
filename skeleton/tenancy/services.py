"""Organization lifecycle: creation with builtin roles and the first administrator, and platform-side edits."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext

from skeleton.common.exceptions import ConcurrentUpdate


class NoActiveAdministrator(ValidationError):
    """Reactivating an organization requires at least one active administrator."""

    def __init__(self) -> None:
        super().__init__(
            gettext("A organização precisa ter ao menos um administrador ativo para ser reativada."),
            code="no_active_administrator",
        )


def slug_messages():
    """The refusal of a slug that cannot be a host label (#478), shared by the service and the forms."""
    return {
        "format": gettext(
            "Use de 1 a 63 caracteres: letras minúsculas, números e hífen, sem começar nem terminar com hífen."
        ),
        "reserved": gettext("Este identificador é reservado. Escolha outro."),
    }


def validate_new_slug(slug):
    """Raise ``ValidationError({"slug": ...})`` when a new organization's slug is not a usable DNS label."""
    from skeleton.common.hostnames import slug_problem

    problem = slug_problem(slug)
    if problem is not None:
        raise ValidationError({"slug": slug_messages()[problem]})


def update_organization(organization, *, actor, data, expected_revision, using="default"):
    """Platform-side organization edit with CAS; a new slug follows ``skeleton.tenancy.slugs`` (#765)."""
    from skeleton.accounts.platform import require_platform_actor
    from skeleton.tenancy.models import Organization

    from .slugs import prepare_slug, save_with_slug

    require_platform_actor(actor)
    unknown = set(data) - {"name", "is_active", "slug"}
    if unknown:
        raise ValidationError(gettext("Campo não permitido."))
    with transaction.atomic(using=using):
        previous = Organization.objects.using(using).select_for_update(no_key=True).get(pk=organization.pk)
        if expected_revision != previous.revision:
            raise ConcurrentUpdate("The organization form is stale.")
        changed = {key for key, value in data.items() if key != "slug" and getattr(previous, key) != value}
        if "slug" in data and prepare_slug(previous, data["slug"], using=using):
            changed.add("slug")
        if not changed:
            return previous
        if not previous.is_active and data.get("is_active") is True:
            from skeleton.access.services import administrator_memberships
            from skeleton.tenancy.context import system_context

            with system_context(reason="platform:organization-inspect", organization_id=previous.pk, using=using):
                if not administrator_memberships().using(using).exists():
                    raise NoActiveAdministrator()
        for key in changed - {"slug"}:
            setattr(previous, key, data[key])
        save_with_slug(previous, using=using, update_fields=changed)
        return previous


def create_organization(*, owner, slug, name, settings=None, storage_location="default", using="default"):
    """Runs under system_context(reason="organization:create"), which HTTP opens only for the platform.

    ``settings`` carries the values of the platform's ``required`` provisioning rules (#703);
    every rule is applied before ``organization_created``, in the same transaction.
    ``storage_location`` is the platform's storage location for its files (#706): a
    ``StorageLocation``, ``None`` for the instance's storage, or ``"default"`` (the active
    default location, else the instance's storage).
    """
    from skeleton.access.capabilities import BUILTIN_ROLES
    from skeleton.access.models import Role
    from skeleton.access.services import provision_membership, reconcile_builtin_roles
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Organization

    # New organizations only: older slugs outside the rule keep working under /o/<uuid>/.
    validate_new_slug(slug)
    with transaction.atomic(using=using):
        with system_context(reason="organization:create", using=using):
            if not owner.is_active or owner.deleted_at:
                raise ValidationError(gettext("O responsável pela organização precisa estar ativo."))
            from .slugs import TAKEN, save_with_slug, slug_availability, taken_message

            if slug_availability(slug, using=using) == TAKEN:
                raise ValidationError({"slug": taken_message()})
            organization = Organization(name=name, slug=slug)
            save_with_slug(organization, using=using)
        with system_context(reason="organization:bootstrap", organization_id=organization.pk, using=using):
            roles = {}
            for code, builtin in BUILTIN_ROLES.items():
                roles[code] = Role(organization=organization, code=code, name=str(builtin.name), is_builtin=True)
                roles[code].save(using=using)
            provision_membership(organization=organization, user=owner, role=roles["organization_admin"])
        reconcile_builtin_roles(organization_id=organization.pk, using=using)
        from .provisioning import apply_provisioning

        apply_provisioning(organization, provided=settings)
        from skeleton.files.locations import assign_at_creation

        assign_at_creation(organization, storage_location)
        from skeleton.common.organization_hooks import organization_created

        with system_context(reason="organization:bootstrap", organization_id=organization.pk, using=using):
            # Subsystems react in the same transaction (the default package and its subscription, #1034).
            organization_created(organization)
    return organization
