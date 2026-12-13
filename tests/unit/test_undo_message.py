"""``skeleton.web.undo`` (#1260): only local paths, a few short fields, shown once."""

import pytest
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import RequestFactory

from skeleton.web.undo import pop_undo, undo_message


def _request():
    request = RequestFactory().post("/")
    request.session = SessionStore()
    request._messages = FallbackStorage(request)
    return request


def test_local_path_and_fields_only(subtests):
    for url in (
        "//evil.example/x",
        "https://evil.example/",
        "javascript:alert(1)",
        "/a\\b",
        "/a b",
        "relative/",
        "",
        None,
    ):
        with subtests.test(url=url), pytest.raises(ValueError):
            undo_message(_request(), "x", url)
    with subtests.test("too many fields"), pytest.raises(ValueError):
        undo_message(_request(), "x", "/r/", fields={str(i): i for i in range(5)})
    with subtests.test("value too long"), pytest.raises(ValueError):
        undo_message(_request(), "x", "/r/", fields={"a": "x" * 201})


def test_the_undo_is_read_once():
    request = _request()
    undo_message(request, "Removido.", "/o/1/restore/", fields={"revision": 3})
    message = next(iter(get_messages(request)))
    action = pop_undo(request, message)
    assert action == {"url": "/o/1/restore/", "fields": {"revision": "3"}, "label": "Desfazer"}
    assert pop_undo(request, message) is None


def test_a_message_without_undo_has_none():
    request = _request()
    request._messages.add(20, "Olá")
    assert pop_undo(request, next(iter(get_messages(request)))) is None
