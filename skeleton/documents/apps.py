from django.apps import AppConfig


def documents_lock_provider():
    """The lock of the templates (#1185): while set, the organization cannot change any of them."""
    from django.utils.translation import gettext

    from skeleton.tenancy.setting_locks import LockableSetting

    from .templates import LOCK_KEY

    def read():
        from .models import DocumentTemplate

        return DocumentTemplate.objects.count()

    yield LockableSetting(
        LOCK_KEY,
        gettext("Templates de documento"),
        gettext("Documentos"),
        "frozen",
        lambda value: None,
        read,
        lambda value: None,
    )


class DocumentsConfig(AppConfig):
    name = "skeleton.documents"
    label = "sk_documents"
    verbose_name = "Documentos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from skeleton.tenancy.setting_locks import register_setting_provider

        from . import checks  # noqa: F401 - registers E064
        from .jobs import register_document_jobs

        register_document_jobs()
        register_setting_provider("documents", documents_lock_provider)
