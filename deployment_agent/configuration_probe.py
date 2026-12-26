"""Executed only in a verified prepared release, never in the agent/web process (#1545).

The checks of ``manage.py check --deploy`` over the configuration of the instance, as data: the same
command decides after the migrations, too late for an error anyone could have fixed before. The checks
of the database are not here (Django runs them only when a database is named), so the answer does not
depend on what the migrations will change.

Given names, it says instead which of those settings have a value (#1546): a project may give one in its
own settings module, which the agent never reads. Names only, never what they hold.
"""

import json
import sys
from pathlib import Path

MAX_ERRORS = 16
MAX_TEXT = 20_000  # The agent cuts it for the screen, after taking the secrets out.


def one_line(value: object) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= MAX_TEXT else ""  # A cut could split a secret and hide it from the redaction.


def main() -> None:
    import django

    if len(sys.argv) > 2:
        from django.conf import settings

        configured = [name for name in sys.argv[2:] if getattr(settings, name, None)]
        Path(sys.argv[1]).write_text(json.dumps({"configured": configured}))
        return
    django.setup()
    from django.core.checks import ERROR, run_checks

    found = [item for item in run_checks(include_deployment_checks=True) if item.level >= ERROR]
    errors = [
        {"id": one_line(item.id)[:100], "message": one_line(item.msg), "hint": one_line(item.hint)}
        for item in found
        if not item.is_silenced()
    ]
    # Output file, not stdout: imports/checks may emit unrelated diagnostics.
    Path(sys.argv[1]).write_text(json.dumps({"errors": errors[:MAX_ERRORS]}, sort_keys=True))


if __name__ == "__main__":
    main()
