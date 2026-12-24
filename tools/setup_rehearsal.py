"""The production installation of the CI (#1520, #1521): a person at ``/setup/``, at the login, at the nodes.

The job "Stack de um nó pelo setup" (``.github/workflows/ci.yml``) brings up ``compose.standalone.yaml``
with the proxy of ``compose.proxy.yaml`` and drives the screens with this script, which has nothing but
the standard library and the browser of ``tools/upgrade_rehearsal.py`` (cookies, CSRF, redirects). It
never runs ``manage.py`` nor ``docker exec``: whatever the setup does not do is missing for the operator
too. The commands:

``setup``
    Every step of the setup, from the one-time token to the end, then waits for the login page.
    ``allowed_hosts``, ``public_url`` and the folder of the files are left as the pages suggest them:
    the suggestions are part of what is tested.
``enroll``
    The first login of the administrator and the second factor production demands; prints the secret.
``login``
    The same account later, with its second factor: after a restart, or on the nodes of the cluster the
    instance became, which must read the same keys.
``update``
    A release package sent, approved and followed at ``/platform/updates/``; prints the operation (JSON).
``setting``
    One key of the instance's configuration changed on its page and applied node by node (#1528).
``node-password``
    The password of ``skeleton_agent`` on the Nós page (#1529): a wrong one is refused, the right one is
    kept, neither comes back, and the page then offers to include a node.
``include``
    A new server included from the two screens (#1530): the code, a wrong one refused, the same
    fingerprint on both sides, the approval, and the entry followed to its end.
``rotate-key``
    A new master key on every node (#1531).
``smtp``
    A mail server that accepts and discards, for the test message of the e-mail step.

Secrets come from the environment, never from the command line: ``SETUP_TOKEN``, ``REHEARSAL_PASSWORD``,
``REHEARSAL_TOTP_SECRET``, ``SKELETON_RUNTIME_DB_PASSWORD``, ``REDIS_PASSWORD``, ``SKELETON_AGENT_DB_PASSWORD``
and ``NODE_ENTRY_TOKEN``. Not part of the core: the core never imports ``tools/``.
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import re
import ssl
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

if __package__ in (None, ""):  # Run as a file by the CI, like the other tools.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.upgrade_rehearsal import Browser, operator_update, totp_code, wait_open

OPERATOR = "operator@example.test"
POLL_S = 3.0
SECRET_INPUT = re.compile(r"<input\b[^>]*\bid=\"authenticator_secret\"[^>]*>")
SECRET_VALUE = re.compile(r"\bvalue=\"([A-Z2-7]{16,})\"")
ACTIVATE = "/accounts/2fa/totp/activate/"
ERROR = re.compile(r'class="errorlist" id="error-[^"]*">([^<]*)<')
CODE = re.compile(r'id="node-join-code"[^>]*>([^<]+)<')
ADDRESS = re.compile(r'id="node-join-address"[^>]*>([^<]+)<')
FINGERPRINT = re.compile(r"Impressão deste servidor</p><h1>([^<]+)</h1>")
APPROVE = re.compile(r'href="(/platform/nodes/join/[^"/]+/approve/)"')


def answers(environ: Mapping[str, str]) -> list[tuple[str, dict[str, str]]]:
    """``(step, what the operator types)`` in the order of the setup; the rest stays as suggested."""
    password = environ["REHEARSAL_PASSWORD"]
    return [
        ("instance", {"trust_proxy": "on"}),
        (
            "database",
            {
                "db_host": "postgres",
                "db_port": "5432",
                "db_name": "skeleton",
                "db_user": "skeleton_runtime",
                "db_password": environ["SKELETON_RUNTIME_DB_PASSWORD"],
            },
        ),
        ("schema", {}),  # The agent migrated: this step only confirms, and never asks for the owner.
        (
            "email",
            {
                "smtp_host": "smtp",
                "smtp_port": "2525",
                "smtp_security": "none",
                "default_from_email": "noreply@example.test",
                "test_recipient": OPERATOR,
            },
        ),
        ("storage", {"cache_location": "redis://redis:6379/0", "cache_password": environ["REDIS_PASSWORD"]}),
        (
            "admin",
            {
                "email": OPERATOR,
                "password1": password,
                "password2": password,
                "organization_name": "Primeira organização",
                "organization_slug": "primeira",
            },
        ),
    ]


def said(body: str) -> str:
    """The text of the page's main part, to explain a refusal; the setup never renders a secret."""
    main = body[max(body.find("<main"), 0) :]
    main = re.sub(r"<(script|style|svg|select)\b.*?</\1>", " ", main, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", main)).split())[:1500]


def run_setup(browser: Browser, environ: Mapping[str, str], *, timeout: float) -> None:
    browser.get("/")
    if browser.path != "/setup/":
        raise SystemExit(f"A new instance did not open the setup: {browser.path} (HTTP {browser.status})")
    browser.submit(browser.form(field="token"), {"token": environ["SETUP_TOKEN"]})
    if browser.status != 200:
        raise SystemExit(f"The token was refused (HTTP {browser.status}): {said(browser.body)}")
    steps = answers(environ)
    for index, (name, values) in enumerate(steps):
        path = f"/setup/{name}/"
        following = f"/setup/{steps[index + 1][0]}/" if index + 1 < len(steps) else "/setup/finish/"
        browser.get(path)
        browser.submit(browser.form(action=path), values)
        if browser.path != following:
            raise SystemExit(f"The step {name} did not advance (HTTP {browser.status}): {said(browser.body)}")
        print(f"setup: {name}")
    browser.submit(browser.form(action="/setup/finish/"))
    if browser.status != 200:
        raise SystemExit(f"The setup did not finish (HTTP {browser.status}): {said(browser.body)}")
    print("setup: finish")
    browser.cookies.clear()
    wait_open(browser, timeout=timeout)  # The process leaves and the restart policy brings it back.
    browser.get("/setup/")
    if browser.status != 404:
        raise SystemExit(f"The setup still answers after it finished (HTTP {browser.status})")


def enroll(browser: Browser, email: str, password: str) -> str:
    """Log in for the first time and activate the authenticator; the secret, for the next logins."""
    browser.get("/accounts/login/")
    browser.submit(browser.form(field="password"), {"login": email, "password": password})
    if "/accounts/login/" in browser.path:
        raise SystemExit(f"The login was refused: {said(browser.body)}")
    browser.get(ACTIVATE)
    if "/accounts/reauthenticate/" in browser.path:  # The password once more before a security change.
        browser.submit(browser.form(field="password"), {"password": password})
    field = SECRET_INPUT.search(browser.body)
    secret = SECRET_VALUE.search(field.group(0)) if field else None
    if secret is None:
        raise SystemExit(f"No authenticator secret at {browser.path} (HTTP {browser.status})")
    browser.submit(browser.form(action=ACTIVATE), {"code": totp_code(secret.group(1))})
    if browser.path == ACTIVATE:
        raise SystemExit(f"The authenticator was not activated: {said(browser.body)}")
    return secret.group(1)


def signed_in(browser: Browser) -> None:
    """The administration and the updates open: the session, the account and the second factor are good."""
    for page in ("/platform/", "/platform/updates/"):
        browser.get(page)
        if browser.status != 200 or not browser.path.startswith(page):
            raise SystemExit(f"{page} did not open: {browser.path} (HTTP {browser.status})")


def follow_page(browser: Browser, page: str, judge: Callable[[str], str | None], *, timeout: float) -> str:
    """Load ``page`` until ``judge`` returns something; a closed or restarting site is only waited for."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            browser.get(page)
            if browser.status == 200 and browser.path == page and (answer := judge(browser.body)) is not None:
                return answer
        except OSError:  # The web of this node restarts.
            pass
        time.sleep(POLL_S)
    raise SystemExit(f"{page} did not settle in {timeout:.0f} s: {said(browser.body)}")


def settled(browser: Browser, *, timeout: float) -> None:
    """Every node runs the saved configuration, and with one key: the region of the page has nothing to say."""

    def judge(body: str) -> str | None:
        if "A mudança não foi aplicada" in body:
            raise SystemExit(f"The change was not applied: {said(body)}")
        busy = ("Aplicando nos nós", "Mudança gravada", "Girando a chave mestra", "não respondeu")
        return None if any(text in body for text in busy) else "settled"

    follow_page(browser, "/platform/instance/changes/", judge, timeout=timeout)


def change_setting(browser: Browser, key: str, value: str, *, timeout: float) -> None:
    browser.get("/platform/instance/settings/")  # What the page loads after it opens: the keys come from the agent.
    form = next((form for form in browser.forms() if form["fields"].get("key") == key), None)
    if form is None:
        raise SystemExit(f"{key} cannot be changed on the page: {said(browser.body)}")
    browser.submit({**form, "target": "/platform/instance/setting/"}, {"value": value, "action": "set"})
    if browser.status != 200:
        reason = ERROR.search(browser.body)
        why = " ".join(html.unescape(reason.group(1)).split()) if reason else said(browser.body)
        raise SystemExit(f"{key} was refused (HTTP {browser.status}): {why}")
    browser.get("/platform/instance/restart/")
    browser.submit(browser.form(action="/platform/instance/restart/"))
    settled(browser, timeout=timeout)


def node_password(browser: Browser, password: str) -> None:
    page = "/platform/nodes/credential/"
    for value, accepted in ((password[::-1] + "x", False), (password, True)):
        browser.get(page)
        browser.submit(browser.form(field="password"), {"password": value})
        if (browser.path != page) is not accepted:
            raise SystemExit(
                f"A {'right' if accepted else 'wrong'} password (HTTP {browser.status}): {said(browser.body)}"
            )
        if value in browser.body:
            raise SystemExit("The password came back in the page")
    browser.get("/platform/nodes/panel/")
    if password in browser.body or 'href="/platform/nodes/join/"' not in browser.body:
        raise SystemExit(f"The instance cannot take a node yet: {said(browser.body)}")


def _found(pattern: re.Pattern[str], browser: Browser, what: str) -> str:
    match = pattern.search(browser.body)
    if match is None:
        raise SystemExit(f"No {what} at {browser.path} (HTTP {browser.status}): {said(browser.body)}")
    return html.unescape(match.group(1)).strip()


def include_node(browser: Browser, server: Browser, node_id: str, token: str, *, timeout: float) -> None:
    """``browser`` is at the instance, ``server`` at ``/node-entry/`` of the new one."""
    browser.get("/platform/nodes/join/")
    browser.submit(browser.form(field="node_id"), {"node_id": node_id})
    code, address = _found(CODE, browser, "code"), _found(ADDRESS, browser, "address")
    server.get("/node-entry/")
    server.submit(server.form(field="token"), {"token": token})
    wrong = code[:-1] + ("A" if code[-1] != "A" else "B")
    server.submit(server.form(field="code"), {"address": address, "code": wrong})
    if server.status != 403 or 'role="alert"' not in server.body:
        raise SystemExit(f"A wrong code was not refused (HTTP {server.status}): {said(server.body)}")
    server.submit(server.form(field="code"), {"address": address, "code": code})
    fingerprint = _found(FINGERPRINT, server, "fingerprint")
    print(f"include: {node_id} asked with {fingerprint}")

    def request(body: str) -> str | None:
        match = APPROVE.search(body)
        return match.group(1) if match else None

    approve = follow_page(browser, "/platform/nodes/panel/", request, timeout=60)
    browser.get(approve)
    if fingerprint not in browser.body:
        raise SystemExit(f"The two screens show different fingerprints: {said(browser.body)}")
    browser.submit(browser.form(action=approve))
    print("include: approved")

    def outcome(body: str) -> str | None:
        if f"/platform/nodes/join/?node={node_id}" in body:
            raise SystemExit(f"{node_id} did not join: {said(body)}")
        return "joined" if "Entrou às" in body else None

    follow_page(browser, "/platform/nodes/panel/", outcome, timeout=timeout)
    print(f"include: {node_id} joined")


def rotate_key(browser: Browser, *, timeout: float) -> None:
    browser.get("/platform/instance/key/")
    browser.submit(browser.form(action="/platform/instance/key/"))
    settled(browser, timeout=timeout)


async def _mail(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    async def reply(line: str) -> None:
        writer.write(line.encode("ascii") + b"\r\n")
        await writer.drain()

    await reply("220 rehearsal")
    try:
        while line := await reader.readline():
            verb = line[:4].strip().upper()
            if verb == b"DATA":
                await reply("354 go on")
                while (await reader.readline()) not in (b".\r\n", b""):
                    pass
                await reply("250 discarded")
            elif verb == b"QUIT":
                await reply("221 bye")
                break
            else:
                await reply("250 ok")
    except ConnectionError:
        pass
    finally:
        writer.close()


async def _serve_mail(port: int) -> None:
    server = await asyncio.start_server(_mail, "0.0.0.0", port)  # noqa: S104 - a disposable container of the CI
    async with server:
        await server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="setup_rehearsal")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("setup", "enroll", "login", "update", "setting", "node-password", "include", "rotate-key"):
        command = commands.add_parser(name)
        command.add_argument("--url", required=True)
        command.add_argument("--host", required=True)
        command.add_argument("--cafile", help="The authority of the proxy's certificate")
        command.add_argument("--timeout", type=float, default=300.0)
    commands.choices["login"].add_argument("--also-at", help="Another node, which must take the same session")
    commands.choices["update"].add_argument("package", type=Path)
    commands.choices["setting"].add_argument("key")
    commands.choices["setting"].add_argument("value")
    commands.choices["include"].add_argument("node_id")
    commands.choices["include"].add_argument("--node-url", required=True, help="The new server, at the end of a tunnel")
    commands.add_parser("smtp").add_argument("--port", type=int, default=2525)
    options = parser.parse_args(argv)
    if options.command == "smtp":
        asyncio.run(_serve_mail(options.port))
        return 0
    context = ssl.create_default_context(cafile=options.cafile) if options.cafile else None
    browser = Browser(options.url, host=options.host, context=context)
    if options.command == "setup":
        run_setup(browser, os.environ, timeout=options.timeout)
        return 0
    wait_open(browser, timeout=options.timeout)
    if options.command == "enroll":
        print(enroll(browser, OPERATOR, os.environ["REHEARSAL_PASSWORD"]))
    else:
        browser.login(OPERATOR, os.environ["REHEARSAL_PASSWORD"], os.environ["REHEARSAL_TOTP_SECRET"])
    signed_in(browser)
    if options.command == "login" and options.also_at:
        other = Browser(options.also_at, host=options.host)
        other.cookies.update(browser.cookies)
        signed_in(other)
        print("login: the same session opens on the other node")
    if options.command == "update":
        print(json.dumps(operator_update(browser, options.package, timeout=options.timeout)))
    elif options.command == "setting":
        change_setting(browser, options.key, options.value, timeout=options.timeout)
    elif options.command == "node-password":
        node_password(browser, os.environ["SKELETON_AGENT_DB_PASSWORD"])
    elif options.command == "include":
        local = f"localhost:{urlsplit(options.node_url).port}"
        server = Browser(options.node_url, host=local, forwarded=False)
        include_node(browser, server, options.node_id, os.environ["NODE_ENTRY_TOKEN"], timeout=options.timeout)
    elif options.command == "rotate-key":
        rotate_key(browser, timeout=options.timeout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
