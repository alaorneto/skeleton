"""The day timeline of the design library (#1279): one row per resource, the day in quarter hours.

An app builds the timeline in its view and passes it to ``components/day-timeline.html``::

    from skeleton.web.day_timeline import Block, Resource, day_timeline

    timeline = day_timeline(
        start_hour=8,
        end_hour=18,
        now=time(9, 20),
        resources=[
            Resource("Sala Azul", detail="térreo", free_label="6 livres", blocks=[
                Block(time(8, 0), time(8, 30), "done"),
                Block(time(12, 0), time(13, 0), "unavailable", label="Almoço"),
            ]),
        ],
    )

Only presentation: the app has already authorized what it shows and decides the labels. Positions
are integers computed here (the column of each block in the quarter-hour grid), written by the
template into a ``<style>`` with the request's CSP nonce, never into a ``style`` attribute. A block
outside the day is cut at its edges; a block that does not reach the day is left out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from typing import Any

from django.utils.translation import gettext_lazy as _

STATES = {
    "done": _("Concluído"),
    "waiting": _("Aguardando"),
    "running": _("Em andamento"),
    "reserved": _("Reservado"),
    "free": _("Livre"),
    "unavailable": _("Indisponível"),
}


@dataclass(frozen=True)
class Block:
    start: time
    end: time
    state: str
    label: Any = ""


@dataclass(frozen=True)
class Resource:
    label: Any
    detail: Any = ""
    free_label: Any = ""
    blocks: list[Block] = field(default_factory=list)


def _quarter(moment: time, start_hour: int) -> int:
    return (moment.hour - start_hour) * 4 + moment.minute // 15


def day_timeline(*, start_hour: int, end_hour: int, resources: list[Resource], now: time | None = None) -> dict:
    """What ``components/day-timeline.html`` reads: rows, hour marks, the now line and the legend."""
    if not 0 <= start_hour < end_hour <= 24:
        raise ValueError("start_hour and end_hour must be hours of one day, start before end")
    columns = (end_hour - start_hour) * 4
    rows, used = [], set()
    for row_index, resource in enumerate(resources):
        blocks = []
        for block_index, block in enumerate(resource.blocks):
            if block.state not in STATES:
                raise ValueError(f"unknown block state: {block.state}")
            first = max(_quarter(block.start, start_hour), 0)
            last = min(_quarter(block.end, start_hour) if block.end.hour or block.end.minute else columns, columns)
            if last <= first:
                continue
            used.add(block.state)
            blocks.append(
                {
                    "css": f"r{row_index}b{block_index}",
                    "column": first + 1,
                    "until": last + 1,
                    "state": block.state,
                    "state_label": STATES[block.state],
                    "label": block.label,
                    "start": block.start,
                    "end": block.end,
                }
            )
        rows.append(
            {"label": resource.label, "detail": resource.detail, "free_label": resource.free_label, "blocks": blocks}
        )
    now_column = None
    if now is not None and start_hour <= now.hour < end_hour:
        now_column = _quarter(now, start_hour) + 1
    return {
        "columns": columns,
        "rows": rows,
        "hours": [
            {"label": f"{hour:02d}h", "column": (hour - start_hour) * 4 + 1} for hour in range(start_hour, end_hour + 1)
        ],
        "now": now,
        "now_column": now_column,
        "legend": [{"state": state, "label": label} for state, label in STATES.items() if state in used],
    }
