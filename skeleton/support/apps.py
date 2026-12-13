from django.apps import AppConfig
from django.utils.translation import gettext_lazy


class SupportConfig(AppConfig):
    name = "skeleton.support"
    label = "sk_support"
    verbose_name = gettext_lazy("Suporte da plataforma")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import checks  # noqa: F401 - registers check E073
        from .notifications import register_support_notifications

        register_support_notifications()
