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
        from django.conf import settings

        from .app_registry import load_suites

        # The suites installed as one unit (#1149), read once from the deployment inventory, and
        # those of the checkouts under development (#1192, development and test profiles only).
        load_suites(
            getattr(settings, "SKELETON_DEPLOYMENT_STATE", None), getattr(settings, "SKELETON_DEV_SUITES", None)
        )
        from . import checks  # noqa: F401 - registra os system checks
        from .jobs import register_package_jobs, register_system_jobs

        register_system_jobs()
        register_package_jobs()  # Scheduled package changes (#1032).
        from skeleton.common.organization_hooks import register_organization_created

        from .product_packages import apply_default_package

        register_organization_created(apply_default_package)  # The default base package (#1034).
        from .default_apps import on_organization_created

        # First-party default-on apps (#1327), after the package so its apps are already decided.
        register_organization_created(on_organization_created)
        from .help_scope import register_help_scope

        register_help_scope()  # The person's Ajuda across organizations (#1328).
        from .recent_access import register_recent_access

        register_recent_access()  # Recent search accesses, retention job and core signal (#1384).
        from .limits import register_limits

        # Organization limits (#695): the core metrics and the resolver, with or without billing.
        register_limits()
        from .setting_locks import register_app_setting_provider

        register_app_setting_provider()  # apps.<label>.* settings the platform may lock (#701).
        from .suites import register_suite_setting_provider

        register_suite_setting_provider()  # suite.<suite_id>.<field> (#1141).
        from .dashboard_widgets import DASHBOARD_SLOT
        from .people_slots import MEMBER_LEAVING_SLOT
        from .shell_slots import HEADER_SLOT, USER_MENU_SLOT
        from .slots import declare_slot

        declare_slot(DASHBOARD_SLOT)  # The organization dashboard is a panel slot of the core (#1055).
        declare_slot(HEADER_SLOT)  # Header icon shortcuts declared by apps (#1289).
        declare_slot(USER_MENU_SLOT)  # Account menu shortcuts declared by apps (#1289).
        declare_slot(MEMBER_LEAVING_SLOT)  # What each app has pending for a person who leaves (#1485).
        from .synchronization import post_migrate_catalog

        post_migrate.connect(post_migrate_catalog, sender=self, dispatch_uid="skeleton.sync.catalog")
