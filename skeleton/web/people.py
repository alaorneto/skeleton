"""Names of people for the screens: one IdentityService lookup per page (#475).

The screens keep the identifiers they already had (audit actor, comment author, task
assignee) and show the display name of those who are active members of the current
organization; anyone else stays an identifier ("Pessoa indisponível").
"""

from __future__ import annotations

from collections.abc import Iterable

LIMIT = 200


def people_labels(user_ids: Iterable, *, actor) -> dict[str, str]:
    """{str(sysid): display name} for the members the actor may see; missing ids are omitted."""
    from skeleton.service_api.errors import ContextRequired, Forbidden, InvalidInput
    from skeleton.service_api.identity import IdentityService

    identifiers = list(dict.fromkeys(str(item) for item in user_ids if item))[:LIMIT]
    if not identifiers:
        return {}
    try:
        found = IdentityService().people(actor=actor, user_ids=tuple(identifiers))
    except (ContextRequired, Forbidden, InvalidInput):
        return {}
    return {str(person.sysid): person.display_name for person in found}


def display_name(user) -> str:
    """The name the person chose: the profile's display name, else first and last name; "" without one."""
    from django.core.exceptions import ObjectDoesNotExist

    try:
        profile = user.profile
    except ObjectDoesNotExist:
        profile = None
    return (getattr(profile, "display_name", "") or "").strip() or user.get_full_name()


def person_label(user) -> str:
    """An account on the access screens (#1076): "Name (e-mail)", or only the e-mail without a name.

    The name is the profile's display name, else the first and last name. Only for screens of
    people the actor already administers (members, invitations, groups); never logged.
    """
    from django.utils.translation import gettext

    name = display_name(user)
    label = f"{name} ({user.email})" if name else user.email
    if getattr(user, "is_service_account", False):
        label = gettext("%(label)s (conta de serviço)") % {"label": label}  # Marked as in str(user) (#44).
    return label
