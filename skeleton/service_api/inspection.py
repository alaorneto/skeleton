"""The inspector of check E018, registered in ``skeleton.system`` (#976).

``skeleton.system`` cannot import the service API (rule R2), so the check receives from here how
to resolve a declaration (``registry.resolve_classes``) and how to inspect a class
(``contract.structural_problems``). ``skeleton.jobs`` calls ``register_inspector`` in ``ready()``:
it is the first core app above the domain packages and is always installed.
"""

from __future__ import annotations

from skeleton.system.checks.service_api import ServiceAPIInspector, register_service_api_inspector

from .contract import structural_problems
from .registry import DeclaredService, ServiceDeclarationError, resolve_classes


def resolve(app_label: str, app_id: str, module: str, classes: tuple[str, ...]) -> dict[str, object]:
    return resolve_classes(DeclaredService(app_label, app_id, module, classes))


INSPECTOR = ServiceAPIInspector(
    resolve=resolve, problems=structural_problems, declaration_error=ServiceDeclarationError
)


def register_inspector() -> None:
    register_service_api_inspector(INSPECTOR)
