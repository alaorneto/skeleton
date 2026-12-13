"""No page of the core waits for the agent or outbound HTTP (#1170): only fragments, statuses, POST and jobs do.

Every route of the URL configuration is resolved; each view of ``skeleton`` is read with ``ast``
(``skeleton.system.slow_calls``), following the core's own modules, and may reach
``agent_client()`` or ``outbound_http.request`` only when it answers ``POST`` only, a fragment
(``render_fragment``) or an operation's status (``operation_status_response``). Apps are held to
the same rule by ``skeleton.W062``. ``KNOWN_EXCEPTIONS`` may only shrink.
"""

from __future__ import annotations

import textwrap

import pytest

from skeleton.system.checks.slow_calls import CORE, page_problems, source_reader
from skeleton.system.slow_calls import SlowCalls

# Pages that still ask the agent while drawing, each with its reason (#1165). Never add to this
# list: move the call to a deferred region, a POST action or a job instead (docs/ui-design.md).
KNOWN_EXCEPTIONS: dict[str, str] = {
    "skeleton.web.platform.updates_sources:sources": (
        "the source form needs the agent's listing, read from its local file without the network (#1165)"
    ),
    "skeleton.web.platform.updates_sources:publishers": (
        "the publisher form needs the agent's listing, read from its local file without the network (#1165)"
    ),
    "skeleton.web.platform.updates:preview": "a plan being prepared: a flow with its own status route (#1163)",
    "skeleton.web.platform.updates_agent:agent_wait": "waits for the agent's restart: a flow with a status route (#1163)",
    "skeleton.web.platform.updates_operation:operation": "an operation in progress: a flow with its own status route (#1163)",
}


def core_problems() -> dict[str, str]:
    analysis = SlowCalls(source_reader((CORE,)))
    problems = page_problems(lambda module: module == CORE or module.startswith(CORE + "."), analysis)
    return {name: f"{route} line {call.line} ({call.what})" for name, (route, call) in problems.items()}


def test_no_core_page_waits_for_the_agent_or_outbound_http():
    found = core_problems()
    new = {name: where for name, where in found.items() if name not in KNOWN_EXCEPTIONS}
    assert not new, (
        "These views draw a page and ask the agent or an outside service on the way: load what "
        f"they say in a deferred region, a POST action or a job instead (#1170): {new}"
    )
    stale = set(KNOWN_EXCEPTIONS) - set(found)
    assert not stale, f"Fixed exceptions: remove them from KNOWN_EXCEPTIONS: {sorted(stale)}"


VIEWS = textwrap.dedent("""
    from django.views.decorators.http import require_POST, require_http_methods
    from skeleton.common import outbound_http as http
    from skeleton.common.outbound_http import request as fetch
    from skeleton.system.deployment_client import agent_client
    from skeleton.web.fragments import render_fragment
    from sample.services import remote_status, local_count


    def _status():
        return agent_client().update_status()


    def _panel(request, context):
        return render_fragment(request, "x.html", context)


    def page(request):
        return _status()


    def page_with_http(request):
        return http.request("GET", "https://example.test")


    def page_with_imported_request(request):
        return fetch("GET", "https://example.test")


    def page_through_a_service(request):
        return remote_status()


    def page_with_a_local_service(request):
        return local_count()


    @require_POST
    def action(request):
        return agent_client().check_updates()


    @require_http_methods(["POST"])
    def other_action(request):
        return _status()


    @require_http_methods(["GET", "POST"])
    def page_and_action(request):
        return _status()


    @require_http_methods(["GET", "POST"])
    def form_posting_to_the_agent(request):
        if request.method == "POST":
            _status()
            return None
        return "form"


    def upload(request):
        if request.method != "POST":
            return "form"
        return _status()


    def panel(request):
        return render_fragment(request, "x.html", {"status": _status()})


    def panel_through_a_helper(request):
        return _panel(request, {"status": _status()})


    def plain(request):
        return None


    class Page:
        def get(self, request):
            return _status()
""")
SERVICES = textwrap.dedent("""
    from skeleton.system.deployment_client import agent_client


    def remote_status():
        return _read()


    def _read():
        return agent_client().inventory()


    def local_count():
        return 0
""")


def test_the_analysis_finds_slow_calls_and_the_views_allowed_to_make_them(subtests):
    sources = {"sample.views": VIEWS, "sample.services": SERVICES}
    analysis = SlowCalls(lambda module: (sources[module], False) if module in sources else None)
    expected = {
        "page": "agent via _status",
        "page_with_http": "outbound_http",
        "page_with_imported_request": "outbound_http",
        "page_through_a_service": "agent via sample.services.remote_status",
        "page_and_action": "agent via _status",
        "upload": None,
        "Page.get": "agent via _status",
        "page_with_a_local_service": None,
        "action": None,
        "other_action": None,
        "form_posting_to_the_agent": None,
        "panel": None,
        "panel_through_a_helper": None,
        "plain": None,
    }
    for name, what in expected.items():
        with subtests.test(name):
            problem = analysis.page_problem("sample.views", name)
            assert (problem.what if problem else None) == what
    with subtests.test("POST branches still count outside a view's page"):
        assert analysis.slow_call("sample.views", "upload").what == "agent via _status"
        assert analysis.slow_call("sample.views", "action").what == "agent"


@pytest.mark.needs_example_app
def test_w062_points_at_an_app_page_that_asks_an_outside_service(monkeypatch, subtests):
    from skeleton.system.checks import slow_calls

    with subtests.test("the example app as it ships"):
        assert slow_calls.app_page_slow_call_checks() == []

    real = slow_calls.source_reader

    def with_a_slow_home(prefixes):
        read = real(prefixes)

        def patched(module):
            found = read(module)
            if module != "examples.notes.views" or found is None:
                return found
            source, is_package = found
            source = "from skeleton.common import outbound_http\n" + source.replace(
                "    service = NoteService()\n",
                '    service = NoteService()\n    outbound_http.request("GET", "https://example.test")\n',
                1,
            )
            return source, is_package

        return patched

    monkeypatch.setattr(slow_calls, "source_reader", with_a_slow_home)
    with subtests.test("a page that calls outbound HTTP"):
        (warning,) = slow_calls.app_page_slow_call_checks()
        assert warning.id == "skeleton.W062"
        assert warning.obj == "examples.notes.views:home"
        assert "outbound_http" in warning.msg and "render_fragment" in warning.hint
