"""Every command log of the agent has a plain name on the log page (#1492)."""

import re
from pathlib import Path

from skeleton.web.platform.updates_operation import _log_steps
from skeleton.web.platform.updates_text import LOG_STEP_TEXT

BACKEND = Path(__file__).resolve().parents[2] / "deployment_agent" / "backends.py"


def test_every_command_of_the_backend_has_a_name():
    codes = set(re.findall(r"code=\"([a-z_]+)\"", BACKEND.read_text(encoding="utf-8")))
    assert len(codes) > 10 and codes - set(LOG_STEP_TEXT) == set()


def test_the_steps_mark_the_one_on_the_page_and_an_unknown_code_shows_itself():
    logs = {"steps": [{"name": "01-backup_failed"}, {"name": "02-brand_new"}], "step": {"name": "02-brand_new"}}
    first, second = _log_steps(logs)
    assert (first["number"], first["label"], first["current"]) == ("01", LOG_STEP_TEXT["backup_failed"], False)
    assert (second["number"], second["label"], second["current"]) == ("02", "brand_new", True)
    assert _log_steps(None) == [] and _log_steps({"steps": [{"name": "01-x"}], "step": None})[0]["current"] is False
