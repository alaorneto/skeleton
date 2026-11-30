"""The interface slot of the Notes example (#1056; docs/extending.md#encaixes-de-interface).

The note page (``example_notes:note``) declares ``example_notes.note_highlights``, a ``highlight``
slot whose subject is the note's ``sysid``, and draws it with ``{% render_slot %}``. Any app may
contribute to it by the name only, without importing this app; this app contributes too, with
"Atualizada há N dias". The context authorizes through ``NoteService`` (the app's own service
API) in the request's tenant context: the gate only hides, and a note the person cannot read, or
one from another organization, hides the contribution.
"""

from importlib.util import find_spec

from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy, ngettext

from .service_api import NoteService


def slots_available() -> bool:
    """Whether the core has interface slots (0.15.0 on): the manifest still accepts older cores (#1063)."""
    return find_spec("skeleton.system.slots") is not None


if slots_available():
    from skeleton.system.slots import Highlight, Slot, SlotContribution, contribute, declare_slot
else:  # pragma: no cover - exercised against a core before 0.15.0 (upgrade rehearsal)
    Highlight = Slot = SlotContribution = contribute = declare_slot = None

NOTE_HIGHLIGHTS = (
    None
    if Slot is None
    else Slot(
        name="example_notes.note_highlights",
        owner_app="example_notes",
        kind="highlight",
        subject=("note_id",),
        label=gettext_lazy("Destaques da anotação"),
        description=gettext_lazy("Indicadores curtos no topo da página de uma anotação."),
        limit=6,
    )
)
STALE_AFTER_DAYS = 90


def freshness(*, request, actor, note_id):
    note = NoteService().get_note(actor=actor, note_id=note_id)  # NotFound hides the contribution.
    days = max((timezone.now() - note.updated_at).days, 0)
    stale = days >= STALE_AFTER_DAYS
    return Highlight(
        label=gettext("Atualizada há"),
        value=days or gettext("menos de 1"),  # "Atualizada há menos de 1 dia" on the day of the change
        unit=ngettext("dia", "dias", days or 1),
        tone="warning" if stale else "neutral",
        detail=gettext("Considere revisar o conteúdo.") if stale else "",
    )


FRESHNESS = (
    None
    if SlotContribution is None
    else SlotContribution(
        slot=NOTE_HIGHLIGHTS.name,
        name="example_notes.freshness",
        owner_app="example_notes",
        label=gettext_lazy("Atualização"),
        context=freshness,
        table_key="example_notes.note",
        action="read",
    )
)


def register():
    declare_slot(NOTE_HIGHLIGHTS)
    contribute(FRESHNESS)
