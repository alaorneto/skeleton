from django.apps import AppConfig
from django.db.models.signals import post_migrate
from django.utils.translation import gettext_lazy


class SystemConfig(AppConfig):
    name = "skeleton.system"
    label = "sk_system"
    verbose_name = gettext_lazy("Catálogo de sistema")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from .registry import register_core_specs

        register_core_specs()
        from . import checks  # noqa: F401 - registra os system checks
        from .jobs import register_package_jobs, register_system_jobs

        register_system_jobs()
        register_package_jobs()  # Scheduled package changes (#1032).
        from .limits import register_limits

        # Organization limits (#695): the core metrics and the resolver, with or without billing.
        register_limits()
        from .setting_locks import register_app_setting_provider

        register_app_setting_provider()  # apps.<label>.* settings the platform may lock (#701).
        from .synchronization import post_migrate_catalog

        post_migrate.connect(post_migrate_catalog, sender=self, dispatch_uid="skeleton.sync.catalog")
