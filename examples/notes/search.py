"""The search provider of the Notes example (#1245; docs/extending.md#provedores-de-busca).

The table ``example_notes.note`` is marked with ``GlobalSearchPolicy``, so the global search
already finds a note by the words of its title and opens the generic record page. The provider
``example_notes.codes`` adds a group of its own, "Anotações por código": the note whose code is
exactly the term, with the code as the detail, opening the app's own page of the note
(``example_notes:note``). It searches through ``NoteService`` (the app's own service API) in the
request's tenant context, so it only finds what the person may read in this organization; the
core calls it only with the app effective and the read permission on the table (the gate).
"""

from importlib.util import find_spec

from django.urls import reverse
from django.utils.translation import gettext_lazy

from skeleton.tenancy.context import current_context

from .service_api import NoteService


def search_available() -> bool:
    """Whether the core has search providers (0.24.0 on): the manifest still accepts older cores."""
    return find_spec("skeleton.system.search_providers") is not None


if search_available():
    from skeleton.system.search_providers import ProviderHit, ProviderResults, SearchProvider, register_search_provider
else:  # pragma: no cover - exercised against a core before 0.24.0 (upgrade rehearsal)
    ProviderHit = ProviderResults = SearchProvider = register_search_provider = None


def notes_by_code(*, actor, term, limit):
    """The readable note whose code is ``term``; the code is unique among the live notes."""
    page = NoteService().list_notes(actor=actor, code=term, page_size=limit)
    organization_id = current_context().organization_id
    hits = tuple(
        ProviderHit(
            label=note.title,
            url=reverse("example_notes:note", kwargs={"organization_id": organization_id, "note_id": note.sysid}),
            detail=note.code,
        )
        for note in page.items
    )
    return ProviderResults(hits=hits, has_more=page.next_cursor is not None)


CODES = (
    None
    if SearchProvider is None
    else SearchProvider(
        name="example_notes.codes",
        owner_app="example_notes",
        label=gettext_lazy("Anotações por código"),
        search=notes_by_code,
        order=50,  # Before the groups of the marked tables (100 by default).
        table_key="example_notes.note",
        action="read",
    )
)


def register():
    register_search_provider(CODES)
