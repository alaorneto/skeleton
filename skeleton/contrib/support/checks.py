"""System checks of the support tickets (#1285)."""

from typing import Any

from django.core.checks import Error, register


@register()
def queue_checks(app_configs: Any = None, **kwargs: Any) -> list[Error]:
    """E001: every queue other apps registered is valid; an invalid one stays out of the app."""
    from django.apps import apps

    from .queues import all_queues, rejected_queues

    errors = [Error(f"Support queue refused: {problem}", id="skeleton_support.E001") for problem in rejected_queues()]
    labels = {config.label for config in apps.get_app_configs()}
    errors.extend(
        Error(f"Support queue {queue.key}: {queue.owner_app} is not an installed app.", id="skeleton_support.E001")
        for queue in all_queues()
        if queue.owner_app not in labels
    )
    return errors
