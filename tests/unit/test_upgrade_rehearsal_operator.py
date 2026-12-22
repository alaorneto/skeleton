"""The operator of the CI rehearsal (#1244): a browser of the standard library that drives the screens.

A small HTTP server stands for the web: it sets a CSRF cookie, checks the ``Origin`` and the token of
each ``POST``, redirects like Django, prepares the plan in two reads and closes the site with the
maintenance page while the operation runs. The login asks for the TOTP of the platform administrator.
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from tools import upgrade_rehearsal as rehearsal

OPERATION = "0b6f5f0e-1111-4222-8333-444455556666"
PLAN = "9a6f5f0e-1111-4222-8333-444455556666"
TOKEN = "csrf-token-value"
CODE = "ABCDE-FGHIJ-KLMNO-PQRST-UVWXY-Z2345"
SECRET = "JBSWY3DPEHPK3PXP"
CHALLENGE = "/accounts/2fa/authenticate/"
DIGEST_FIELD = '<input type="hidden" name="plan_digest" value="d">'
# As the screen does (#1338): the plan again, with what went wrong.
REFUSAL = (
    '<div data-flash-messages><div role="status" class="message error" data-flash>'
    '<svg><use href="#error"></use></svg><div class="min-w-0 flex-1">O plano mudou ou a\n'
    '  instalação mudou desde a prévia.</div><button type="button" data-flash-close>'
    '<svg></svg></button><input type="hidden" name="x"></div></div>'
)


def page(*forms, state=None):
    states = f'<span data-operation-state="{state}">badge</span>' if state else ""
    logout = '<form method="post" action="/accounts/logout/"><input name="csrfmiddlewaretoken" value="x"></form>'
    return f"<html><body>{logout}{states}{''.join(forms)}</body></html>"


def form(action, *fields, enctype=""):
    inputs = "".join(fields)
    action_attr = f' action="{action}"' if action is not None else ""
    return f'<form method="post"{action_attr}{enctype}><input type="hidden" name="csrfmiddlewaretoken" value="{TOKEN}">{inputs}</form>'


class Web(BaseHTTPRequestHandler):
    log = []
    state = {}

    def log_message(self, *args):  # noqa: D102 - quiet
        pass

    def reply(self, status, body="", location=None, cookie=None):
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        payload = body.encode()
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):  # noqa: N802
        self.log.append(("GET", self.path, self.headers.get("Cookie", "")))
        path, state = self.path, self.state
        if path == "/accounts/login/" and state.get("closed", 0) > 0:
            state["closed"] -= 1  # The site is still closed by a restore: the maintenance page.
            return self.reply(503, '<a href="/deployment-rescue/">Sou administrador</a>')
        if path == "/accounts/login/":
            fields = '<input name="login"><input type="password" name="password">'
            return self.reply(200, page(form("", fields)), cookie=f"csrftoken={TOKEN}; Secure; HttpOnly")
        if path == CHALLENGE and "mfa=pending" in self.headers.get("Cookie", ""):
            return self.reply(200, page(form("", '<input name="code" autocomplete="one-time-code">')))
        if "sessionid=ok" not in self.headers.get("Cookie", ""):
            return self.reply(302, location="/accounts/login/")
        if path == "/platform/updates/upload/":
            fields = '<input type="file" name="package">'
            return self.reply(
                200, page(form("/platform/updates/upload/", fields, enctype=' enctype="multipart/form-data"'))
            )
        if path == f"/platform/updates/plan/{PLAN}/":
            state["preview_reads"] = state.get("preview_reads", 0) + 1
            if state["preview_reads"] < 2:
                return self.reply(200, page())  # Still preparing: only the status region.
            if not state.get("one_click"):
                return self.reply(200, page(form(None)))  # Up to v0.41.0 the page only keeps the plan.
            return self.reply(200, state.get("refusal", "") + page(form(None, DIGEST_FIELD)))
        if path == f"/platform/updates/operations/{OPERATION}/":
            if state.get("approved") and state.get("refused_by_agent"):
                code = '<div class="message error"><span>Código para o suporte: <code>recovery_or_operation_pending</code></span></div>'
                return self.reply(200, page(state="submission_failed") + code)
            if state.get("approved"):
                state["reads"] = state.get("reads", 0) + 1
                if state["reads"] < 3:
                    return self.reply(503, '<a href="/deployment-rescue/">Sou administrador</a>')
                return self.reply(200, page(state="succeeded"))
            fields = '<input type="hidden" name="revision" value="1"><input type="hidden" name="plan_digest" value="d">'
            retry = '<input type="hidden" name="intent" value="retry">'
            flash = state.get("refusal", "")
            return self.reply(200, flash + page(form("", fields + retry), form("", fields), state="preview"))
        if path == "/deployment-status/":
            phase = state.get("phase")
            return self.reply(200, f'{{"phase": "{phase}"}}') if phase else self.reply(404, "")
        if path == "/platform/updates/agent-settings/panel/":
            select = '<select name="auto_rollback"><option value="true" selected>on</option><option value="false">off</option></select>'
            fields = '<input type="hidden" name="revision" value="4">' + select
            return self.reply(200, page(form("/platform/updates/agent-settings/auto_rollback/", fields)))
        if path == "/platform/updates/agent-settings/":
            return self.reply(200, page() + "<p>Rollback automático: ajuste salvo.</p>")
        if path == "/platform/updates/rescue/panel/":
            return self.reply(200, page(form("/platform/updates/rescue/code/")))
        return self.reply(404, "")

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        kind = self.headers.get("Content-Type", "")
        self.log.append(("POST", self.path, kind))
        if self.headers.get("Origin") != "https://localhost:8000" or f"csrftoken={TOKEN}" not in self.headers.get(
            "Cookie", ""
        ):
            return self.reply(403, "CSRF")
        if kind.startswith("multipart/"):
            if TOKEN.encode() not in raw or b"PACKAGE-BYTES" not in raw:
                return self.reply(400, "bad upload")
            if self.state.get("refuse_upload"):
                return self.reply(400, page(form("/platform/updates/upload/", '<input type="file" name="package">')))
            if self.state.get("straight"):  # Nothing missing: the upload opens the plan itself (#1492).
                return self.reply(302, location=f"/platform/updates/plan/{PLAN}/")
            fields = '<select name="action"><option value="core_update" selected>c</option></select><textarea name="artifacts">abc</textarea>'
            return self.reply(
                200,
                page(
                    form("/platform/updates/agent/", '<input name="release" value="x">'),
                    form("/platform/updates/plan/", fields),
                ),
            )
        values = {key: value[0] for key, value in parse_qs(raw.decode()).items()}
        if values.get("csrfmiddlewaretoken") != TOKEN:
            return self.reply(403, "CSRF token")
        if self.path == "/accounts/login/":
            if (values.get("login"), values.get("password")) != (rehearsal.OPERATOR_EMAIL, "secret"):
                return self.reply(200, page(form("", '<input type="password" name="password">')))
            return self.reply(302, location=CHALLENGE, cookie="mfa=pending; Secure; HttpOnly")
        if self.path == CHALLENGE:
            self.state["codes"] = self.state.get("codes", 0) + 1
            if values.get("code") != rehearsal.totp_code(SECRET) or self.state.get("refuse_codes"):
                return self.reply(200, page(form("", '<input name="code">')))
            return self.reply(302, location="/platform/", cookie="sessionid=ok; Secure; HttpOnly; SameSite=Lax")
        if self.path == "/platform/":
            return self.reply(200, "home")
        if self.path == "/platform/updates/plan/":
            self.state["plan"] = values
            return self.reply(302, location=f"/platform/updates/plan/{PLAN}/")
        if self.path == f"/platform/updates/plan/{PLAN}/":
            if self.state.get("one_click"):
                if values.get("intent") != "approve" or values.get("plan_digest") != "d":
                    return self.reply(400, "the one-click approval says so and carries the digest")
                if self.state.get("refuse_approval"):
                    self.state["refusal"] = REFUSAL
                    return self.reply(302, location=f"/platform/updates/plan/{PLAN}/")
                self.state["approved"] = values
            return self.reply(302, location=f"https://localhost:8000/platform/updates/operations/{OPERATION}/")
        if self.path == f"/platform/updates/operations/{OPERATION}/":
            if "intent" in values:
                return self.reply(400, "retry is not approval")
            if self.state.get("refuse_approval"):
                self.state["refusal"] = REFUSAL
                return self.reply(302, location=f"/platform/updates/operations/{OPERATION}/")
            self.state["approved"] = values
            return self.reply(302, location=f"/platform/updates/operations/{OPERATION}/")
        if self.path == "/platform/updates/agent-settings/auto_rollback/":
            self.state["setting"] = values
            return self.reply(302, location="/platform/updates/agent-settings/")
        if self.path == "/platform/updates/rescue/code/":
            return self.reply(200, page() + f'<code class="uuid">{CODE}</code>')
        return self.reply(404, "")


@pytest.fixture
def web(monkeypatch):
    Web.log, Web.state = [], {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), Web)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(rehearsal.time, "sleep", lambda seconds: None)
    browser = rehearsal.Browser(f"http://127.0.0.1:{server.server_address[1]}", host="localhost:8000", timeout=5)
    yield browser
    server.shutdown()


def test_the_operator_updates_through_the_screens(web, tmp_path, subtests):
    package = tmp_path / "next.release.skapp"
    package.write_bytes(b"PACKAGE-BYTES")
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    result = rehearsal.operator_update(web, package, timeout=60)
    with subtests.test("the operation ends as its page says"):
        assert result == {"id": OPERATION, "state": "succeeded"}
    with subtests.test("the plan form went with its own values"):
        assert Web.state["plan"] == {"csrfmiddlewaretoken": TOKEN, "action": "core_update", "artifacts": "abc"}
    with subtests.test("the approval, never the retry form"):
        assert Web.state["approved"] == {"csrfmiddlewaretoken": TOKEN, "revision": "1", "plan_digest": "d"}
    with subtests.test("the agent form of the plan page was not sent"):
        assert not any(entry[:2] == ("POST", "/platform/updates/agent/") for entry in Web.log)


def test_the_operator_approves_on_the_plan_page_when_it_offers_that(web, tmp_path):
    """One click since #1492: the approval goes from the plan page, and nothing is approved twice."""
    package = tmp_path / "next.release.skapp"
    package.write_bytes(b"PACKAGE-BYTES")
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    Web.state["one_click"] = True
    assert rehearsal.operator_update(web, package, timeout=60) == {"id": OPERATION, "state": "succeeded"}
    assert Web.state["approved"] == {"csrfmiddlewaretoken": TOKEN, "plan_digest": "d", "intent": "approve"}
    assert not any(entry[:2] == ("POST", f"/platform/updates/operations/{OPERATION}/") for entry in Web.log)


def test_the_operator_follows_an_upload_that_opens_the_plan_itself(web, tmp_path):
    """Nothing missing in the package: there is no page in between, and no form of it to send (#1507)."""
    package = tmp_path / "next.release.skapp"
    package.write_bytes(b"PACKAGE-BYTES")
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    Web.state.update(straight=True, one_click=True)
    assert rehearsal.operator_update(web, package, timeout=60) == {"id": OPERATION, "state": "succeeded"}
    assert Web.state["approved"] == {"csrfmiddlewaretoken": TOKEN, "plan_digest": "d", "intent": "approve"}
    assert "plan" not in Web.state


def test_a_refused_upload_stops_the_rehearsal(web, tmp_path):
    package = tmp_path / "next.release.skapp"
    package.write_bytes(b"PACKAGE-BYTES")
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    Web.state["refuse_upload"] = True
    with pytest.raises(SystemExit, match=r"No form .* at /platform/updates/upload/ \(HTTP 400\)$"):
        rehearsal.operator_update(web, package, timeout=60)


@pytest.mark.parametrize("one_click", (False, True))
def test_a_refused_approval_stops_at_once_with_what_the_screen_said(web, tmp_path, one_click):
    """The plan still awaiting approval after the POST never starts: say why instead of waiting (#1338)."""
    package = tmp_path / "next.release.skapp"
    package.write_bytes(b"PACKAGE-BYTES")
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    Web.state.update(refuse_approval=True, one_click=one_click)
    with pytest.raises(SystemExit, match="refused.*O plano mudou ou a instalação mudou desde a prévia[.]$"):
        rehearsal.operator_update(web, package, timeout=60)
    assert "approved" not in Web.state


def test_following_a_plan_nobody_approved_stops_at_once(web):
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    with pytest.raises(SystemExit, match="no message on the page"):
        rehearsal.follow(web, OPERATION, timeout=60)


def test_a_submission_the_agent_refused_stops_with_its_code(web, tmp_path):
    package = tmp_path / "next.release.skapp"
    package.write_bytes(b"PACKAGE-BYTES")
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    Web.state["refused_by_agent"] = True
    with pytest.raises(SystemExit, match="agent refused the operation .*: code recovery_or_operation_pending$"):
        rehearsal.operator_update(web, package, timeout=60)


def test_a_refused_login_stops_the_rehearsal(web):
    with pytest.raises(SystemExit, match="refused"):
        web.login(rehearsal.OPERATOR_EMAIL, "wrong")


def test_settings_and_rescue_codes_come_from_the_screens(web):
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    rehearsal.operator_setting(web, "auto_rollback", "false")
    assert Web.state["setting"] == {"csrfmiddlewaretoken": TOKEN, "revision": "4", "auto_rollback": "false"}
    assert rehearsal.operator_rescue_code(web) == CODE


def test_a_site_left_closed_is_reported_as_maintenance(web, monkeypatch):
    clock = iter(range(0, 10_000, 30))
    monkeypatch.setattr(rehearsal.time, "monotonic", lambda: next(clock))
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    Web.state.update(approved={"plan_digest": "d"}, reads=-100)
    assert rehearsal.follow(web, OPERATION, timeout=5000) == {"id": OPERATION, "state": "maintenance"}


def test_the_launchers_phase_ends_the_wait_at_once(web):
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    Web.state.update(approved={"plan_digest": "d"}, reads=-100, phase="attention")
    assert rehearsal.follow(web, OPERATION, timeout=60) == {"id": OPERATION, "state": "maintenance"}


def test_a_redirect_off_the_site_is_refused(web):
    web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    web.host = "elsewhere.example"  # The site answers with its own address: never followed elsewhere.
    body = f"csrfmiddlewaretoken={TOKEN}".encode()
    with pytest.raises(SystemExit, match="off the site"):
        web.request(
            "POST", f"/platform/updates/plan/{PLAN}/", body=body, content_type="application/x-www-form-urlencoded"
        )


def test_the_bases_are_the_latest_or_the_three_latest_on_a_release():
    tags = ["v0.22.0", "v0.24.0", "v0.23.1", "v0.23.0", "v0.25.0-rc.1", "nightly"]
    assert rehearsal.rehearsal_bases(tags, release=False) == ["v0.24.0"]
    assert rehearsal.rehearsal_bases(tags, release=True) == ["v0.24.0", "v0.23.1", "v0.23.0"]
    with pytest.raises(SystemExit):
        rehearsal.rehearsal_bases([], release=True)


def test_the_seed_creates_the_operator_with_the_jobs_password():
    assert rehearsal.OPERATOR_EMAIL in rehearsal.SEED
    assert 'os.environ["REHEARSAL_PASSWORD"]' in rehearsal.SEED
    assert 'TOTP.activate(operator, os.environ["REHEARSAL_TOTP_SECRET"])' in rehearsal.SEED
    assert not re.search(r"password=\"[^\"]*\"\)\n\)", rehearsal.SEED)


def test_the_totp_code_is_the_one_of_rfc_6238_and_allauth():
    # RFC 6238, appendix B (SHA-1), last 6 of the 8 digits.
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32 of "12345678901234567890"
    assert rehearsal.totp_code(secret, at=59) == "287082"
    assert rehearsal.totp_code(secret, at=1111111109) == "081804"
    assert rehearsal.totp_code(secret, at=2000000000) == "279037"
    from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value

    assert rehearsal.totp_code(SECRET, at=1_800_000_000) == format_hotp_value(hotp_value(SECRET, 1_800_000_000 // 30))


def test_the_login_answers_the_second_factor(web):
    with pytest.raises(SystemExit, match="no TOTP secret"):
        web.login(rehearsal.OPERATOR_EMAIL, "secret")
    Web.state["refuse_codes"] = True
    with pytest.raises(SystemExit, match="TOTP code was refused"):
        web.login(rehearsal.OPERATOR_EMAIL, "secret", SECRET)
    assert Web.state["codes"] == 3  # A refused code waits for the next period, three times at most.


def test_follow_waits_for_the_site_to_open_before_logging_in(web, monkeypatch, capsys):
    # The rescue console started a restore: the site answers 503 for a while, then the operation's page.
    Web.state.update(closed=2, approved={"plan_digest": "d"}, reads=5)
    monkeypatch.setenv("REHEARSAL_PASSWORD", "secret")
    monkeypatch.setenv("REHEARSAL_TOTP_SECRET", SECRET)
    url = f"http://127.0.0.1:{web.port}"
    assert rehearsal.main(["operator", "--url", url, "--timeout", "30", "follow", OPERATION]) == 0
    assert json.loads(capsys.readouterr().out) == {"id": OPERATION, "state": "succeeded"}
    assert Web.state["closed"] == 0


def test_a_site_that_never_opens_stops_the_wait(web):
    Web.state["closed"] = 10**6
    with pytest.raises(SystemExit, match="stayed closed"):
        rehearsal.wait_open(web, timeout=0.2, interval=0)
