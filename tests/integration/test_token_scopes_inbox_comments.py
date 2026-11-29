"""Token scopes for the inbox and comments (#875): a token does only what its scopes declare.

A token issued for a table (``example_notes.note:read``) gets 403 on the inbox and on every
comment route; ``notifications:*`` and ``comments:*`` open them, still on top of the person's own
rows and the record's ``read``. The web session needs no scope.
"""

import json
from datetime import timedelta
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from skeleton.system.registry import CommentPolicy
from skeleton.tenancy.context import request_context, system_context
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TABLE = "example_notes.note"
NOTE_READ = f"{TABLE}:read"


def token_of(user, *scopes):
    from skeleton.integrations.tokens.services import issue_personal_token

    with request_context(actor=user, request_id=uuid4(), source="test:token-scopes"):
        return issue_personal_token(
            actor=user, name="CLI", scopes=list(scopes), expires_at=timezone.now() + timedelta(days=7)
        ).text


def bearer(text):
    from django.test import Client

    return Client(HTTP_AUTHORIZATION=f"Bearer {text}")


@pytest.fixture
def scenario():
    from examples.notes.models import Note
    from skeleton.notifications.registry import NotificationType, register_notification_type
    from skeleton.notifications.services import Recipients, notify
    from skeleton.testing.jobs import run_pending_jobs
    from skeleton.testing.registries import isolated_notification_types

    with isolated_notification_types(), table_spec_override(TABLE, comments=CommentPolicy()):
        register_notification_type(NotificationType("system.notice", "Aviso"))
        scenario = build_service_scenario(Note, slug="token-scopes")
        scenario.note = scenario.create(scenario.a, code="S-1", title="Com escopo")
        with scenario.acting(scenario.admin_a, scenario.a):
            notify("system.notice", recipients=Recipients(users=(scenario.member.pk,)))
        run_pending_jobs()
        yield scenario


def comment_url(scenario, suffix=""):
    return f"/api/v1/o/{scenario.a.pk}/tables/{TABLE}/records/{scenario.note.pk}/comments/{suffix}"


def own_comment(scenario):
    from skeleton.service_api.comments import CommentService

    with acting_as(scenario.member, scenario.a) as actor:
        return CommentService().add_comment(actor=actor, table_key=TABLE, record_id=scenario.note.pk, body="Meu")


def inbox_row(scenario):
    from skeleton.notifications.models import NotificationRecipient

    with system_context(reason="test:token-scopes", organization_id=scenario.a.pk):
        return NotificationRecipient.objects.get(user_id=scenario.member.pk)


def calls(scenario):
    """Every route under test, as ``(name, scope it needs, call(client) -> response)``."""
    comment = own_comment(scenario)
    row = inbox_row(scenario)
    actions = reverse("notifications:api-actions", kwargs={"organization_id": scenario.a.pk})
    mark = json.dumps({"action": "read", "ids": [str(row.pk)]})
    edit = json.dumps({"body": "Editado"})
    return (
        ("inbox GET", "notifications:read", lambda client: client.get(reverse("notifications:api-inbox"))),
        (
            "inbox actions POST",
            "notifications:write",
            lambda client: client.post(actions, data=mark, content_type="application/json"),
        ),
        ("comments GET", "comments:read", lambda client: client.get(comment_url(scenario))),
        (
            "mentionable GET",
            "comments:read",
            lambda client: client.get(
                f"/api/v1/o/{scenario.a.pk}/tables/{TABLE}/records/{scenario.note.pk}/comments/mentionable/"
            ),
        ),
        (
            "comments POST",
            "comments:write",
            lambda client: client.post(comment_url(scenario), data=edit, content_type="application/json"),
        ),
        (
            "comment PATCH",
            "comments:write",
            lambda client: client.patch(
                comment_url(scenario, f"{comment.sysid}/"),
                data=edit,
                content_type="application/json",
                HTTP_IF_MATCH=f'"{comment.revision}"',
            ),
        ),
        (
            "comment DELETE",
            "comments:write",
            lambda client: client.delete(comment_url(scenario, f"{comment.sysid}/"), HTTP_IF_MATCH='"999"'),
        ),
        (
            "comment restore POST",
            "comments:write",
            lambda client: client.post(
                comment_url(scenario, f"{comment.sysid}/restore/"),
                data="{}",
                content_type="application/json",
                HTTP_IF_MATCH='"999"',
            ),
        ),
    )


def test_a_table_token_is_refused_on_inbox_and_comments(scenario, subtests):
    client = bearer(token_of(scenario.member, NOTE_READ))
    for name, _scope, call in calls(scenario):
        with subtests.test(name):
            response = call(client)
            assert response.status_code == 403, (name, response.content)
    assert inbox_row(scenario).read_at is None


def test_each_route_opens_with_its_own_scope_only(scenario, subtests):
    scopes = ("notifications:read", "notifications:write", "comments:read", "comments:write")
    for name, needed, call in calls(scenario):
        with subtests.test(name, scope="without"):
            others = [scope for scope in scopes if scope != needed]
            assert call(bearer(token_of(scenario.member, NOTE_READ, *others))).status_code == 403
        with subtests.test(name, scope="with"):
            response = call(bearer(token_of(scenario.member, NOTE_READ, needed)))
            # 412 is the CAS of a stale revision and 404 the restore of a live comment: both come
            # after the scope check, so the route was reached.
            reached = {200, 201, 204, 412} | ({404} if "restore" in name else set())
            assert response.status_code in reached, (name, response.content)


def test_the_new_scopes_never_widen_the_record_or_the_person(scenario):
    # comments:* without the table's read: the record stays unreachable (404, as without access).
    client = bearer(token_of(scenario.member, "comments:read", "comments:write"))
    assert client.get(comment_url(scenario)).status_code in {403, 404}


def test_the_web_session_needs_no_scope(scenario):
    session = support.login(scenario.member, password=FIXTURE_PASSWORD, csrf=False)
    assert session.get(reverse("notifications:api-inbox")).status_code == 200
    assert session.get(comment_url(scenario)).status_code == 200


def test_the_scopes_are_registered_and_hide_operations_in_the_openapi(scenario):
    from skeleton.integrations.tokens.scopes import named_scopes

    names = {scope.name for scope in named_scopes()}
    assert {"notifications:read", "notifications:write", "comments:read", "comments:write"} <= names
    url = reverse("api:openapi")

    def operations(scopes):
        paths = bearer(token_of(scenario.member, NOTE_READ, *scopes)).get(url).json()["paths"]
        return {(path, method) for path, item in paths.items() for method in item if method in {"get", "post"}}

    narrow, wide = operations(()), operations(("notifications:read", "comments:read"))
    inbox = ("/api/v1/notifications/", "get")
    comments = (f"/api/v1/o/{{organization_id}}/tables/{TABLE}/records/{{sysid}}/comments/", "get")
    assert inbox not in narrow and comments not in narrow
    assert inbox in wide and comments in wide
