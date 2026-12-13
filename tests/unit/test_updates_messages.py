"""The level of the agent's messages on /platform/updates/ (#1047): information is not shown as an error."""

import pytest

from skeleton.system.deployment_client import AgentError
from skeleton.web.platform import updates


@pytest.fixture
def shown(monkeypatch):
    calls = []
    monkeypatch.setattr(updates.messages, "info", lambda request, text: calls.append(("info", str(text))))
    monkeypatch.setattr(updates.messages, "error", lambda request, text: calls.append(("error", str(text))))
    return calls


@pytest.mark.parametrize("code", sorted(updates.NOTICE_CODES))
def test_still_working_and_already_current_inform(shown, code):
    updates._error(object(), AgentError(code))
    assert shown == [("info", str(updates.ERROR_TEXT[code]))]


@pytest.mark.parametrize("code", ["agent_unavailable", "agent_build_failed", "unknown_code"])
def test_failures_stay_errors(shown, code):
    updates._error(object(), AgentError(code))
    assert [level for level, _text in shown] == ["error"]


def test_every_notice_has_a_text():
    assert updates.NOTICE_CODES <= set(updates.ERROR_TEXT)


def test_a_failure_links_the_screen_that_fixes_it(shown):
    # #1240: the remedy of the code becomes a link next to the sentence.
    updates._error(object(), AgentError("insufficient_disk_space"))
    assert shown[-1][0] == "error" and updates.reverse("platform:updates-prune") in shown[-1][1]
    updates._error(object(), AgentError("agent_unavailable"))  # "Try again": no link to follow.
    assert "href" not in shown[-1][1]
    updates._error(object(), AgentError("agent_busy"))  # A notice informs, without a remedy.
    assert shown[-1] == ("info", str(updates.ERROR_TEXT["agent_busy"]))
