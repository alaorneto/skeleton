"""The status of a long operation (#1163): the closed JSON and the tag that follows it."""

import json

import pytest
from django.template import Context, Template, TemplateSyntaxError
from django.test import RequestFactory

from skeleton.web.fragments import local_path, operation_status_response


def test_the_answer_is_closed_private_and_plain_text(subtests):
    for state in ("pending", "running", "done", "failed"):
        with subtests.test(state):
            response = operation_status_response(state, "Em <b>andamento</b>", "/platform/updates/")
            assert response["Content-Type"] == "application/json"
            assert json.loads(response.content) == {
                "state": state,
                "message": "Em <b>andamento</b>",  # site.js sets textContent: the markup is shown, never run.
                "next_url": "/platform/updates/",
            }
            assert "no-store" in response["Cache-Control"] and "private" in response["Cache-Control"]
    with subtests.test("without next_url the page reloads itself"):
        assert json.loads(operation_status_response("done").content)["next_url"] is None
    with subtests.test("a long message is cut"):
        assert len(json.loads(operation_status_response("running", "x" * 900).content)["message"]) == 500


@pytest.mark.parametrize(
    "value",
    ["https://evil.example/", "//evil.example/", r"/\evil.example", "javascript:alert(1)", "relative/", "/a\nb", ""],
)
def test_next_url_is_only_a_local_path(value):
    assert local_path(value) is None
    with pytest.raises(ValueError):
        operation_status_response("done", "", value)


def test_unknown_states_and_non_text_messages_are_programming_errors():
    with pytest.raises(ValueError):
        operation_status_response("finished")
    with pytest.raises(ValueError):
        operation_status_response("running", 3)
    assert local_path("/platform/updates/?area=apps") == "/platform/updates/?area=apps"


def render(source, **values):
    request = RequestFactory().get("/platform/updates/plan/x/")
    return Template("{% load skeleton_deferred %}" + source).render(Context({"request": request, **values}))


def test_tag_draws_the_box_with_the_route_and_the_message(subtests):
    html = render('{% operation_status "platform:updates-agent-wait-status" message=text %}', text="Esperando <x>")
    with subtests.test("route reversed on the server"):
        assert 'data-operation-url="/platform/updates/agent/wait/status/"' in html
    with subtests.test("message escaped, in the slot site.js writes"):
        assert "<span data-operation-message>Esperando &lt;x&gt;</span>" in html
    with subtests.test("status box, failure block and the way without JavaScript"):
        assert 'role="status"' in html and 'aria-live="polite"' in html
        assert "<template data-operation-failure>" in html and "data-operation-retry" in html
        assert '<noscript> <a href="/platform/updates/plan/x/">' in html
    with subtests.test("default message"):
        assert "Em andamento…" in render('{% operation_status "platform:updates-agent-wait-status" %}')


def test_tag_refuses_urls_and_unknown_routes():
    with pytest.raises(TemplateSyntaxError, match="never a URL"):
        render('{% operation_status "/platform/updates/agent/wait/status/" %}')
    with pytest.raises(TemplateSyntaxError, match="unknown route"):
        render('{% operation_status "platform:nothing-here" %}')
