from django.apps import AppConfig


class CommentsConfig(AppConfig):
    name = "skeleton.comments"
    label = "sk_comments"
    verbose_name = "Comentários"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.utils.translation import gettext_lazy

        from skeleton.integrations.tokens.scopes import register_token_scope
        from skeleton.records.timeline import register_timeline_source

        from .scopes import COMMENTS_READ, COMMENTS_WRITE

        # A token reaches comments only with these scopes (#875), always on top of the record's own.
        register_token_scope(COMMENTS_READ, gettext_lazy("Ler os comentários dos registros e quem pode ser mencionado"))
        register_token_scope(COMMENTS_WRITE, gettext_lazy("Comentar, editar, excluir e restaurar comentários"))

        from .timeline import comment_items

        # Each comment is read through the target's authorization, like every other source.
        register_timeline_source("comments", comment_items)
        from .mentions import register_mention_type

        register_mention_type()
