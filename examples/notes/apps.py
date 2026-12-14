from django.apps import AppConfig
from django.utils.translation import gettext_lazy


class NotesConfig(AppConfig):
    name = __package__
    label = "example_notes"
    verbose_name = gettext_lazy("Anotações de demonstração")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from pathlib import Path

        from skeleton.system.app_registry import AppManifest, register_app
        from skeleton.system.registry import GlobalSearchPolicy, TableSpec, register

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        from .models import Note

        register(
            TableSpec(
                **_documents(),
                model=Note,
                description=gettext_lazy("Anotações de demonstração do contrato de registros"),
                label=gettext_lazy("Anotações"),
                scope="organization",
                read_fields=("code", "title", "body", "owner", "visibility", "owning_group"),
                write_fields=("code", "title", "body"),
                sensitive_fields=("body", "provider_token"),
                expose_api=True,
                search_fields=("code", "title"),
                global_search=GlobalSearchPolicy(),
            )
        )
        from .models import NoteCategory

        register(
            TableSpec(
                model=NoteCategory,
                description=gettext_lazy("Catálogo global de categorias, carregado por comando do operador"),
                label=gettext_lazy("Categorias de anotação"),
                scope="global",
                read_fields=("code", "title"),
                write_fields=("code", "title"),
                sensitive_fields=(),
            )
        )
        from .flows import register as register_flows

        register_flows()
        from .widgets import register as register_widgets

        register_widgets()  # The dashboard widget example_notes.recent (#620).
        from .integrations import register as register_integrations

        register_integrations()  # Webhook, secret, public link, email and outbound HTTP (#1200).
        from .slots import register as register_slots
        from .slots import slots_available

        if slots_available():  # A core before 0.15.0 has no interface slots: the example still loads (#1063).
            register_slots()  # The slot example_notes.note_highlights and its contribution (#1056).
        from .search import register as register_search
        from .search import search_available

        if search_available():  # A core before 0.24.0 has no search providers: the example still loads.
            register_search()  # The provider example_notes.codes of the global search (#1245).


def _note_values(note):
    return {"codigo": note.code, "anotacao": note.title}


def _documents():
    """Printable documents of a note (#1186), on a core that has them (0.22.0)."""
    try:
        from skeleton.system.registry import DocumentPolicy
    except ImportError:
        return {}
    return {"documents": DocumentPolicy(fields=("codigo", "anotacao"), values=_note_values)}
