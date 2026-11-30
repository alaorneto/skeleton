"""List the interface slots and who contributes to each one (#1053).

``manage.py skeleton_slots [--app <label>] [--json]`` prints every declared slot (owner, kind,
audience, subject, limit) with its contributions in drawing order, plus the contributions to slots
no installed app declares, marked inert. ``--app`` keeps the slots the app declares (with every
contribution) and the app's own contributions to other slots. Diagnosis only: it reads the
registry of this process, never the database, and never runs ``context`` or ``visible``.
"""

from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from skeleton.system.slots import CORE_OWNER, Slot, SlotContribution, contributions, declared_slots


def _contribution(item: SlotContribution, *, inert: bool) -> dict[str, Any]:
    return {"inert": inert, "name": item.name, "order": item.order, "owner_app": item.owner_app}


def _slot(slot: Slot, items: list[SlotContribution]) -> dict[str, Any]:
    subject = slot.subject if isinstance(slot.subject, tuple) else (slot.subject,)
    return {
        "audience": slot.audience,
        "contributions": [_contribution(item, inert=False) for item in items],
        "declared": True,
        "kind": slot.kind,
        "label": str(slot.label),
        "limit": slot.limit,
        "name": slot.name,
        "owner_app": slot.owner_app,
        "subject": [str(name) for name in subject],
    }


def _undeclared(name: str, items: list[SlotContribution]) -> dict[str, Any]:
    return {
        "audience": None,
        "contributions": [_contribution(item, inert=True) for item in items],
        "declared": False,
        "kind": None,
        "label": None,
        "limit": None,
        "name": name,
        "owner_app": None,
        "subject": [],
    }


def slot_listing(app_label: str | None = None) -> list[dict[str, Any]]:
    """Every slot by name, each with its contributions by ``order`` then ``name``.

    Slots that no installed app declares appear with ``declared`` false and their contributions
    ``inert``. With ``app_label``: the slots it declares (every contribution) and, in other slots,
    only its own contributions.
    """
    grouped: dict[str, list[SlotContribution]] = {}
    for item in contributions():
        grouped.setdefault(item.slot, []).append(item)
    slots = {slot.name: slot for slot in declared_slots()}
    result = []
    for name in sorted(set(slots) | set(grouped)):
        items = sorted(grouped.get(name, []), key=lambda item: (item.order, item.name))
        slot = slots.get(name)
        if app_label is not None and (slot is None or slot.owner_app != app_label):
            items = [item for item in items if item.owner_app == app_label]
            if not items:
                continue
        result.append(_slot(slot, items) if slot is not None else _undeclared(name, items))
    return result


class Command(BaseCommand):
    help = "List the interface slots, their owner, kind and subject, and the contributions to each one."
    requires_system_checks: list[str] = []  # A listing helps precisely when the slot checks fail.

    def add_arguments(self, parser):
        parser.add_argument("--app", metavar="LABEL", help="Only the slots of this app and its own contributions.")
        parser.add_argument("--json", action="store_true", help="Print stable JSON instead of text.")

    def handle(self, *args, **options):
        from django.apps import apps

        app_label = options["app"]
        if (
            app_label is not None
            and app_label != CORE_OWNER
            and app_label not in {config.label for config in apps.get_app_configs()}
        ):
            raise CommandError(f"Unknown installed app: {app_label}.")
        listing = slot_listing(app_label)
        if options["json"]:
            self.stdout.write(json.dumps({"slots": listing}, ensure_ascii=False, indent=2, sort_keys=True))
            return
        if not listing:
            self.stdout.write("No slots or contributions.")
            return
        for entry in listing:
            if entry["declared"]:
                subject = ", ".join(entry["subject"]) or "-"
                self.stdout.write(
                    f"{entry['name']}  owner {entry['owner_app']}, {entry['kind']}, {entry['audience']}, "
                    f"subject {subject}, limit {entry['limit']}"
                )
            else:
                self.stdout.write(f"{entry['name']}  not declared by any installed app: contributions are inert")
            if not entry["contributions"]:
                self.stdout.write("  (no contributions)")
            for item in entry["contributions"]:
                state = ", inert" if item["inert"] else ""
                self.stdout.write(f"  {item['order']:>5}  {item['name']}  ({item['owner_app']}{state})")
