from django.apps import AppConfig
from django.utils.translation import gettext_lazy


class NotificationsConfig(AppConfig):
    name = "skeleton.notifications"
    label = "sk_notifications"
    verbose_name = gettext_lazy("Notificações")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import checks  # noqa: F401 - registra os system checks dos tipos de notificação
        from .jobs import register_notification_jobs
        from .organization_settings import register_notification_lock_provider

        register_notification_jobs()
        register_notification_lock_provider()
        from skeleton.integrations.tokens.scopes import register_token_scope

        from .scopes import INBOX_READ, INBOX_WRITE

        # The person's own inbox through a token (#875): never another person's rows.
        register_token_scope(INBOX_READ, gettext_lazy("Ler a própria caixa de notificações"))
        register_token_scope(INBOX_WRITE, gettext_lazy("Marcar as próprias notificações como lidas ou arquivadas"))
