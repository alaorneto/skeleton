"""Templates that apps ship in their package (#1189): filled by the app models of the manifest."""

from __future__ import annotations

from typing import Any


def offered_app_templates(spec: Any, *, exclude: set[str]) -> list[Any]:
    """The models of the table's app that the organization has not copied; none before #1189."""
    return []


def app_template_for(spec: Any, code: str) -> Any:
    """The model ``<app_id>.<slug>`` for this table, or None."""
    return None
