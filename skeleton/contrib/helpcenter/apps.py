from django.apps import AppConfig
from django.utils.translation import gettext_lazy


class HelpCenterConfig(AppConfig):
    name = "skeleton.contrib.helpcenter"
    label = "skeleton_helpcenter"
    verbose_name = gettext_lazy("Central de Ajuda")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from skeleton.system.app_registry import AppManifest, register_app

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        from .registration import register

        register()
