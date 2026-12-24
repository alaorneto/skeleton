"""The update rehearsal of the CI (#1004): from the latest published release, with data, to this tree.

Every pull request that touches the agent, a migration or the Compose files proves that an update
from the latest published version works over real data, and that a forced failure ends in the
automatic rollback (#999, #1000) with the data intact. The job (``.github/workflows/ci.yml``,
"Ensaio de atualização") runs, in order:

``packages``
    Four release packages signed by one throwaway key (publisher ``rehearsal``), from git
    worktrees of this repository: ``base`` (the latest ``vX.Y.Z`` tag, built by its own tools, so the
    same code and schema as the published release), ``next`` (this tree with the next minor
    version), and two of the next patch version with a migration that fails: ``fail-atomic`` (in
    the one transaction of ``migrate_atomic``, the way back needs no restore) and ``fail-restore``
    (``atomic = False``, migrated one by one: the way back restores the backup, with the image's
    PostgreSQL 18 client against the server 16).
``seed``
    The Python, run by ``manage.py shell`` of the base release in the web container, that creates
    identities, organizations and memberships through the public provisioning services.
``fingerprint-sql``
    The SQL, run as the superuser of the data server, whose single line is the fingerprint of the
    seeded rows, ``django_migrations`` and the shape of the schema.
``changed``
    ``true`` when the files changed since ``--base`` are ones the rehearsal covers.
``bases``
    The published versions to update from, as a JSON list: the latest one, or the three latest on a
    release pull request (#1244).
``operator``
    A person at the screens (#1244), with nothing but the standard library: it logs in, sends a
    package, prepares and approves the plan and follows the operation through the web's port, the
    way an administrator's browser does (cookies, CSRF, redirects). It never runs ``docker exec``:
    the agent's settings and the rescue codes come from the screens too.

Not part of the core: the core never imports ``tools/``.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import uuid
from collections.abc import Iterable
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
PUBLISHER = "rehearsal"
TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
# What the rehearsal covers (#1004): a change here runs it on a pull request.
RELEVANT = (
    "deployment_agent/",
    "compose.yaml",
    "compose.sandbox.yaml",
    "compose.standalone.yaml",
    "Dockerfile",
    "deploy/",
    "requirements.lock",
    "tools/upgrade_rehearsal.py",
    "tools/upgrade_rehearsal.sh",
    ".github/workflows/ci.yml",
    "skeleton/system/management/commands/migrate_atomic.py",
    "skeleton/common/migration_operations.py",
    # The rescue console at the address of the site (#1229): the gate of the web and its relay.
    "skeleton/deployment.py",
    "skeleton/system/rescue.py",
    # The screens the operator steps drive (#1244).
    "skeleton/web/platform/updates",
    "skeleton/web/templates/skeleton/web/platform/updates/",
)
SEED_PREFIX = "rehearsal"
OPERATOR_EMAIL = "operator@operator.example.test"
SEEDED_TABLES = (
    "sk_accounts_user",
    "account_emailaddress",
    "sk_tenancy_organization",
    "sk_tenancy_membership",
)
FAILURE_TABLE = "rehearsal_failure"


# --------------------------------------------------------------------------- pure helpers


def latest_release_tag(tags: Iterable[str]) -> str:
    """The highest final ``vX.Y.Z`` tag (pre-releases and other tags are ignored)."""
    versions = [(tuple(int(part) for part in match.groups()), tag) for tag in tags if (match := TAG.fullmatch(tag))]
    if not versions:
        raise SystemExit("No vX.Y.Z tag: fetch the tags (actions/checkout with fetch-depth: 0).")
    return max(versions)[1]


def rehearsal_bases(tags: Iterable[str], *, release: bool) -> list[str]:
    """The tags to update from (#1244): the latest one, or the three latest on a release pull request."""
    versions = sorted(
        ((tuple(int(part) for part in match.groups()), tag) for tag in tags if (match := TAG.fullmatch(tag))),
        reverse=True,
    )
    if not versions:
        raise SystemExit("No vX.Y.Z tag: fetch the tags (actions/checkout with fetch-depth: 0).")
    return [tag for _version, tag in versions[: 3 if release else 1]]


def rehearsal_versions(base: str) -> dict[str, str]:
    """``base`` (X.Y.Z), ``next`` (the next minor) and ``failure`` (its next patch)."""
    match = TAG.fullmatch(f"v{base}")
    if match is None:
        raise SystemExit(f"Not a final version: {base}")
    major, minor, _ = (int(part) for part in match.groups())
    return {"base": base, "next": f"{major}.{minor + 1}.0", "failure": f"{major}.{minor + 1}.1"}


def relevant(paths: Iterable[str]) -> bool:
    return any(
        path == prefix or path.startswith(prefix) or "/migrations/" in path for path in paths for prefix in RELEVANT
    )


def failure_migration(leaf: str, *, atomic: bool) -> str:
    """A migration of ``sk_system`` after ``leaf`` that creates a table and then fails."""
    flag = "" if atomic else "    atomic = False  # Migrated one by one: the way back restores the backup.\n"
    return (
        '"""The failure the update rehearsal forces (#1004); never in a published release."""\n\n'
        "from django.db import migrations\n\n\n"
        "class Migration(migrations.Migration):\n"
        f"{flag}"
        f'    dependencies = [("sk_system", "{leaf}")]\n\n'
        "    operations = [\n"
        f'        migrations.RunSQL("CREATE TABLE {FAILURE_TABLE} (id integer)"),\n'
        '        migrations.RunSQL("SELECT 1 / 0"),\n'
        "    ]\n"
    )


def migration_leaf(directory: Path) -> str:
    names = sorted(path.stem for path in directory.glob("[0-9][0-9][0-9][0-9]_*.py"))
    if not names:
        raise SystemExit(f"No migration in {directory}")
    return names[-1]


# The operator's own rows change with each login through the screens (``last_login``), so the
# fingerprint leaves them out (#1244): it proves the data the update must not touch stays the same.
FINGERPRINT_EXCLUDED = {
    "sk_accounts_user": f"t.email <> '{OPERATOR_EMAIL}'",
    "account_emailaddress": f"t.email <> '{OPERATOR_EMAIL}'",
}


def fingerprint_sql() -> str:
    """One line: md5 of the seeded rows, of django_migrations and of the schema's columns."""
    parts = []
    for table in SEEDED_TABLES:
        where = f" WHERE {FINGERPRINT_EXCLUDED[table]}" if table in FINGERPRINT_EXCLUDED else ""
        parts.append(
            f"(SELECT coalesce(md5(string_agg(md5(t::text), ',' ORDER BY md5(t::text))), '') FROM skeleton.{table} t{where})"  # noqa: S608 - fixed table names
        )
    parts.append("(SELECT md5(string_agg(app || '.' || name, ',' ORDER BY app, name)) FROM skeleton.django_migrations)")
    parts.append(
        "(SELECT md5(string_agg(table_name || '.' || column_name || ':' || data_type, ','"
        " ORDER BY table_name, column_name)) FROM information_schema.columns WHERE table_schema = 'skeleton')"
    )
    return "SELECT concat_ws(' ', " + ", ".join(parts) + ");"


SEED = f'''
"""Seeded by tools/upgrade_rehearsal.py (#1004) through the public provisioning services."""
import os

from allauth.account.models import EmailAddress

from skeleton.accounts.services import bootstrap_identity, create_identity, create_organization
from skeleton.tenancy.context import system_context

# The platform administrator the operator steps log in as (#1244); the password comes from the job.
# A platform administrator has a second factor (the production profile requires it), so the operator
# has a TOTP whose secret also comes from the job.
from allauth.mfa.totp.internal.auth import TOTP

operator, _ = bootstrap_identity(
    email="{OPERATOR_EMAIL}", organization="operator", name="Operator", password=os.environ["REHEARSAL_PASSWORD"]
)
with system_context(reason="rehearsal:seed"):
    TOTP.activate(operator, os.environ["REHEARSAL_TOTP_SECRET"])

with system_context(reason="rehearsal:seed"):
    people = []
    for name in ("ana", "bruno", "carla"):
        person = create_identity(email=f"{{name}}@{SEED_PREFIX}.example.test", password="Rehearsal-only-2026!")
        EmailAddress.objects.create(user=person, email=person.email, verified=True, primary=True)
        people.append(person)
for index, owner in enumerate(people[:2]):
    create_organization(owner=owner, slug=f"{SEED_PREFIX}-{{index}}", name=f"Rehearsal {{index}}")
print("seeded", len(people), "people and 2 organizations")
'''


# --------------------------------------------------------------------------- packages


def run(*command: str | Path, cwd: Path) -> None:
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], cwd=cwd, check=True)


def worktree(path: Path, ref: str) -> Path:
    if path.exists():
        run("git", "worktree", "remove", "--force", path, cwd=ROOT)
    run("git", "worktree", "add", "--detach", path, ref, cwd=ROOT)
    return path


PROJECT_VERSION = re.compile(r'(?m)^version = "([^"]+)"')


def tree_version(tree: Path) -> str:
    """The version the tree's ``pyproject.toml`` declares (the core's, which every versioned file follows)."""
    match = PROJECT_VERSION.search((tree / "pyproject.toml").read_text(encoding="utf-8"))
    if match is None:
        raise SystemExit(f"No version in {tree / 'pyproject.toml'}")
    return match.group(1)


def bump(tree: Path, version: str, *, base: str) -> None:
    """Write ``version`` in the tree's versioned files.

    ``release.py bump`` always starts from the latest tag's version (``base``). The release pull
    request (#1045) already carries the next version, above the tag: then the files are rewritten
    from the version the tree has, with the skill's own writer, and nothing is done when the tree
    is already at ``version``.
    """
    current = tree_version(tree)
    if current == version:
        print(f"= {tree.name} already at {version}", flush=True)
        return
    if current == base:
        run(sys.executable, ".claude/skills/dev-workflow/scripts/release.py", "bump", "--to", version, cwd=tree)
        return
    print(f"+ {tree.name}: {current} -> {version} (prepared release)", flush=True)
    rewrite_versions(tree, current, version)


def rewrite_versions(tree: Path, current: str, version: str) -> list[str]:
    scripts = str(tree / ".claude" / "skills" / "dev-workflow" / "scripts")
    sys.path.insert(0, scripts)
    try:
        from devflow.config import load
        from devflow.release import apply_version_files
        from devflow.semver import Version
    finally:
        sys.path.remove(scripts)
    return apply_version_files(load(tree), Version.parse(current), Version.parse(version))


def build(tree: Path, version: str, key: Path, out: Path) -> Path:
    """A release package of ``tree`` at ``version``, signed by ``key``, built by the tree's own tools."""
    wheels = out / f"wheels-{version}-{tree.name}"
    shutil.rmtree(wheels, ignore_errors=True)
    run(
        sys.executable,
        "-m",
        "pip",
        "wheel",
        "--no-deps",
        "--no-build-isolation",
        "--wheel-dir",
        wheels / "core",
        ".",
        cwd=tree,
    )
    agent: list[str | Path] = []
    # A tree before #1154 versions the agent with the core and its tool needs the agent wheel; a
    # later tree's tool stamps the transition agent itself.
    if tree_version(tree / "deployment_agent") == version:
        run(
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            wheels / "agent",
            "./deployment_agent",
            cwd=tree,
        )
        agent = ["--agent-wheel", next((wheels / "agent").glob("*.whl"))]
    target = out / f"build-{tree.name}"
    shutil.rmtree(target, ignore_errors=True)
    run(
        sys.executable,
        "tools/release_artifacts.py",
        "build",
        "--publisher",
        PUBLISHER,
        "--private-key",
        key,
        "--version",
        version,
        "--tag",
        f"v{version}",
        "--core-wheel",
        next((wheels / "core").glob("*.whl")),
        *agent,
        "--out",
        target,
        cwd=tree,
    )
    return next(target.glob("*.release.skapp"))


def packages(out: Path, base_tag: str | None) -> dict[str, str]:
    sys.path.insert(0, str(ROOT))
    from skeleton.system.packages import initialize_keys

    out.mkdir(parents=True, exist_ok=True)
    tags = subprocess.run(["git", "tag", "--list", "v*"], cwd=ROOT, check=True, capture_output=True, text=True)
    tag = base_tag or latest_release_tag(tags.stdout.split())
    versions = rehearsal_versions(tag.removeprefix("v"))
    keys = out / "keys"
    shutil.rmtree(keys, ignore_errors=True)
    private, public = initialize_keys(keys / "private.pem", keys / "public.pem")
    trees = out / "trees"
    trees.mkdir(exist_ok=True)
    built = {"base": build(worktree(trees / "base", tag), versions["base"], private, out)}
    nxt = worktree(trees / "next", "HEAD")
    bump(nxt, versions["next"], base=versions["base"])
    built["next"] = build(nxt, versions["next"], private, out)
    for name, atomic in (("fail-atomic", True), ("fail-restore", False)):
        tree = worktree(trees / name, "HEAD")
        bump(tree, versions["failure"], base=versions["base"])
        migrations = tree / "skeleton" / "system" / "migrations"
        leaf = migration_leaf(migrations)
        (migrations / "9001_rehearsal_failure.py").write_text(failure_migration(leaf, atomic=atomic), encoding="utf-8")
        built[name] = build(tree, versions["failure"], private, out)
    stack = out / "stack"
    stack.mkdir(exist_ok=True)
    for name, path in built.items():
        shutil.copyfile(path, stack / f"{name}.release.skapp")
    shutil.copyfile(public, stack / "publisher.pub.pem")
    (stack / "seed.py").write_text(SEED, encoding="utf-8")
    result = {**versions, "tag": tag, "publisher": PUBLISHER, "next_tree": str(nxt)}
    (stack / "versions.json").write_text(json.dumps(result, sort_keys=True), encoding="utf-8")
    return result


def pair(out: Path) -> dict[str, str]:
    """This tree as ``release.skapp`` and again at the next minor as ``next.release.skapp`` (#1520).

    For a rehearsal that starts empty and only needs an update to exist: no tag is read.
    """
    sys.path.insert(0, str(ROOT))
    from skeleton.system.packages import initialize_keys

    out.mkdir(parents=True, exist_ok=True)
    version = tree_version(ROOT)
    following = rehearsal_versions(version)["next"]
    keys = out / "keys"
    shutil.rmtree(keys, ignore_errors=True)
    private, public = initialize_keys(keys / "private.pem", keys / "public.pem")
    trees = out / "trees"
    trees.mkdir(exist_ok=True)
    first = build(worktree(trees / "base", "HEAD"), version, private, out)
    tree = worktree(trees / "next", "HEAD")
    rewrite_versions(tree, version, following)
    second = build(tree, following, private, out)
    stack = out / "stack"
    stack.mkdir(exist_ok=True)
    shutil.copyfile(first, stack / "release.skapp")
    shutil.copyfile(second, stack / "next.release.skapp")
    shutil.copyfile(public, stack / "publisher.pub.pem")
    return {"version": version, "next": following, "publisher": PUBLISHER}


# --------------------------------------------------------------------------- the operator's screens (#1244)

TOTP_PERIOD = 30


def totp_code(secret: str, at: float | None = None) -> str:
    """The 6-digit TOTP of ``secret`` (base32, RFC 6238 with SHA-1 and 30 s, as allauth uses)."""
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    counter = int((time.time() if at is None else at) // TOTP_PERIOD).to_bytes(8, "big")
    digest = hmac.new(key, counter, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


TERMINAL = frozenset({"succeeded", "failed", "cancelled", "restored", "interrupted", "discarded"})
OPERATION_PATH = re.compile(r"/platform/updates/operations/([0-9a-f-]{36})/")
PLAN_PATH = re.compile(r"/platform/updates/plan/[0-9a-f-]{36}/$")
VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"})
RESCUE_CODE = re.compile(r"\b[A-Z0-9]{5}(?:-[A-Z0-9]{5}){5}\b")


class Forms(HTMLParser):
    """The forms of a page: action, method and the values a browser would send (no script)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict] = []
        self.states: list[str] = []
        self.messages: list[str] = []
        self._select: str | None = None
        self._textarea: str | None = None
        self._flash = 0  # Depth inside a flash message (``data-flash``), 0 outside.

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if "data-operation-state" in values:
            self.states.append(values["data-operation-state"])
        if self._flash and tag not in VOID_TAGS:
            self._flash += 1
        elif "data-flash" in values and tag not in VOID_TAGS:
            self._flash = 1
            self.messages.append("")
        if tag == "form":
            self.forms.append(
                {
                    "action": values.get("action", ""),
                    "method": values.get("method", "get").lower(),
                    "fields": {},
                    "files": [],
                }
            )
            return
        if not self.forms:
            return
        fields = self.forms[-1]["fields"]
        name = values.get("name")
        if tag == "input" and name:
            kind = values.get("type", "text").lower()
            if kind == "file":
                self.forms[-1]["files"].append(name)
            elif kind in ("checkbox", "radio"):
                if "checked" in values:
                    fields[name] = values.get("value", "on")
            elif kind not in ("submit", "button", "image", "reset"):
                fields[name] = values.get("value", "")
        elif tag == "select" and name:
            self._select = name
            fields.setdefault(name, None)
        elif tag == "option" and self._select is not None:
            if fields.get(self._select) is None or "selected" in values:
                fields[self._select] = values.get("value", "")
        elif tag == "textarea" and name:
            self._textarea = name
            fields[name] = ""

    def handle_endtag(self, tag: str) -> None:
        if self._flash and tag not in VOID_TAGS:
            self._flash -= 1
            if not self._flash:
                self.messages[-1] = " ".join(self.messages[-1].split())
        if tag == "select":
            self._select = None
        elif tag == "textarea":
            self._textarea = None

    def handle_data(self, data: str) -> None:
        if self._flash:
            self.messages[-1] += data
        if self._textarea is not None and self.forms:
            self.forms[-1]["fields"][self._textarea] += data


class Browser:
    """A browser at the web's port, over plain HTTP behind a trusted proxy that says https.

    With an ``https://`` address and a ``context`` it goes through the real proxy instead (#1520), and
    then says nothing about the scheme: that is the proxy's part. With ``forwarded=False`` there is no
    proxy at all, as at the end of an SSH tunnel (#1521).

    Cookies are kept by name (the ``Secure`` flag is the proxy's business, as for a browser behind
    TLS), each ``POST`` carries the ``Origin`` of the site, and redirects are followed.
    """

    def __init__(
        self,
        base_url: str,
        *,
        host: str,
        timeout: float = 120.0,
        context: ssl.SSLContext | None = None,
        forwarded: bool = True,
    ) -> None:
        split = urlsplit(base_url)
        self.context = (context or ssl.create_default_context()) if split.scheme == "https" else None
        self.address, self.port = split.hostname or "127.0.0.1", split.port or (443 if self.context else 80)
        self.host, self.timeout, self.forwarded = host, timeout, forwarded
        self.origin = f"https://{host}"
        self.cookies: dict[str, str] = {}
        self.path, self.status, self.body = "/", 0, ""

    def _send(self, method: str, path: str, body: bytes | None, content_type: str | None) -> tuple[int, str, str]:
        connection: http.client.HTTPConnection
        headers = {"Host": self.host, "Accept": "text/html"}
        if self.context is not None:
            connection = http.client.HTTPSConnection(
                self.address, self.port, timeout=self.timeout, context=self.context
            )
        else:
            connection = http.client.HTTPConnection(self.address, self.port, timeout=self.timeout)
            if self.forwarded:
                headers["X-Forwarded-Proto"] = "https"
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        if method == "POST":
            headers["Origin"] = self.origin
            headers["Referer"] = self.origin + self.path
        if content_type:
            headers["Content-Type"] = content_type
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            text = response.read().decode("utf-8", "replace")
            for raw in response.headers.get_all("Set-Cookie") or ():
                pair, *attributes = raw.split(";")
                name, _, value = pair.strip().partition("=")
                expired = any(part.strip().lower() in ("max-age=0", "max-age=-1") for part in attributes)
                if expired or value in ('""', ""):
                    self.cookies.pop(name, None)
                else:
                    self.cookies[name] = value
            return response.status, response.getheader("Location") or "", text
        finally:
            connection.close()

    def request(self, method: str, path: str, *, body: bytes | None = None, content_type: str | None = None) -> str:
        for _ in range(10):
            status, location, text = self._send(method, path, body, content_type)
            if status in (301, 302, 303, 307, 308) and location:
                target = urlsplit(urljoin(self.origin + path, location))
                if target.netloc and target.netloc != self.host:
                    raise SystemExit(f"Redirected off the site: {location}")
                path = target.path + (f"?{target.query}" if target.query else "")
                if status in (301, 302, 303):
                    method, body, content_type = "GET", None, None
                continue
            self.path, self.status, self.body = path, status, text
            return text
        raise SystemExit(f"Too many redirects at {path}")

    def get(self, path: str) -> str:
        return self.request("GET", path)

    def forms(self) -> list[dict]:
        parser = Forms()
        parser.feed(self.body)
        return parser.forms

    def states(self) -> list[str]:
        parser = Forms()
        parser.feed(self.body)
        return parser.states

    def messages(self) -> list[str]:
        """The flash messages of the page (``data-flash``), as their text: what the screen said."""
        parser = Forms()
        parser.feed(self.body)
        return [message for message in parser.messages if message]

    def form(self, *, action: str | None = None, field: str | None = None) -> dict:
        """The first ``POST`` form of the page whose action ends with ``action`` or that has ``field``."""
        for form in self.forms():
            target = urlsplit(urljoin(self.origin + self.path, form["action"] or self.path)).path
            if form["method"] != "post":
                continue
            if (action is None or target.endswith(action)) and (field is None or field in form["fields"]):
                return {**form, "target": target}
        raise SystemExit(f"No form ({action or field}) at {self.path} (HTTP {self.status})")

    def submit(self, form: dict, values: dict[str, str] | None = None, files: dict[str, Path] | None = None) -> str:
        fields = {name: value for name, value in {**form["fields"], **(values or {})}.items() if value is not None}
        if not files:
            body = urlencode(fields).encode()
            return self.request("POST", form["target"], body=body, content_type="application/x-www-form-urlencoded")
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        for name, path in files.items():
            head = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            )
            parts.append(head.encode() + path.read_bytes() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        return self.request(
            "POST", form["target"], body=b"".join(parts), content_type=f"multipart/form-data; boundary={boundary}"
        )

    def login(self, email: str, password: str, totp_secret: str | None = None) -> None:
        """Password, then the TOTP challenge; a code already used in this period waits for the next."""
        self.get("/accounts/login/")
        self.submit(self.form(field="password"), {"login": email, "password": password})
        if "/accounts/login/" in self.path:
            raise SystemExit("The login was refused")
        for _ in range(3):
            if "/accounts/2fa/" not in self.path:
                return
            if totp_secret is None:
                raise SystemExit("The login asks for a second factor and no TOTP secret was given")
            challenge = self.form(field="code")
            self.submit(challenge, {"code": totp_code(totp_secret)})
            if "/accounts/2fa/" in self.path:
                time.sleep(TOTP_PERIOD - time.time() % TOTP_PERIOD + 1)
        raise SystemExit("The TOTP code was refused")


def public_phase(browser: Browser) -> str | None:
    """The phase of ``/deployment-status/`` while the launcher holds the port, or None (#1006)."""
    try:
        status, _location, text = browser._send("GET", "/deployment-status/", None, None)
        value = json.loads(text) if status == 200 else None
    except (OSError, ValueError):
        return None
    return value.get("phase") if isinstance(value, dict) and isinstance(value.get("phase"), str) else None


def follow(browser: Browser, operation_id: str, *, timeout: float, interval: float = 5.0) -> dict:
    """Follow the operation on its page until it ends; ``maintenance`` when the site stays closed.

    While the operation runs the site answers its maintenance page (503). A failure that waits for
    the administrator keeps it so: after two minutes closed with the rescue console offered, the
    operation is reported as ``maintenance`` and the console is the way on.
    """
    deadline, closed_since = time.monotonic() + timeout, None
    while time.monotonic() < deadline:
        try:
            browser.get(f"/platform/updates/operations/{operation_id}/")
        except OSError:  # The web restarts between releases.
            time.sleep(interval)
            continue
        if browser.status == 200:
            closed_since = None
            states = browser.states()
            if states and states[0] in TERMINAL:
                return {"id": operation_id, "state": states[0]}
            never_started(browser, operation_id)  # Not approved, or refused by the agent: never ends.
        elif browser.status == 503 and "/deployment-rescue/" in browser.body:
            phase = public_phase(browser)
            if phase == "attention":  # The launcher says the operation stopped and waits for a decision.
                return {"id": operation_id, "state": "maintenance"}
            if phase is None:  # The web's own maintenance page says no phase: closed for two minutes.
                if closed_since is None:
                    closed_since = time.monotonic()
                if time.monotonic() - closed_since >= 120:
                    return {"id": operation_id, "state": "maintenance"}
        time.sleep(interval)
    raise SystemExit(f"The operation {operation_id} did not end in {timeout:.0f} s")


def wait_open(browser: Browser, *, timeout: float, interval: float = 5.0) -> None:
    """Wait for the site to answer its login page: closed (503) while an operation or a restore runs."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            browser.get("/accounts/login/")
        except OSError:  # The web restarts between releases.
            pass
        else:
            if browser.status == 200:
                return
        time.sleep(interval)
    raise SystemExit(f"The site stayed closed for {timeout:.0f} s")


def operator_update(browser: Browser, package: Path, *, timeout: float) -> dict:
    """Send ``package``, prepare its plan, approve it and follow the operation, from the screens.

    Since #1492 the plan page approves in one click; before it, that page only kept the plan and the
    operation page approved it. The rehearsal starts on a published version, so it drives both. The
    same goes for the upload: with nothing missing it opens the plan page itself, and only otherwise
    (as an agent that must come first) the page in between, whose form asks for the plan (#1507).
    """
    browser.get("/platform/updates/upload/")
    browser.submit(browser.form(action="/platform/updates/upload/"), files={"package": package})
    if not PLAN_PATH.search(browser.path):
        browser.submit(browser.form(action="/platform/updates/plan/"))
    preview, deadline, approved = browser.path, time.monotonic() + timeout, False
    while "/operations/" not in browser.path:  # The plan is prepared in the agent; the page waits for it.
        if time.monotonic() > deadline:
            raise SystemExit(f"The plan at {preview} was never ready")
        forms = [form for form in browser.forms() if form["method"] == "post" and not form["action"]]
        if forms and "plan_digest" in forms[0]["fields"]:
            browser.submit({**forms[0], "target": browser.path}, {"intent": "approve"})
            if "/operations/" not in browser.path:  # Sent back to look at the plan again.
                said = " | ".join(browser.messages()) or "no message on the page"
                raise SystemExit(f"The approval was refused at {browser.path}: {said}")
            approved = True
            continue
        if forms and set(forms[0]["fields"]) <= {"csrfmiddlewaretoken"}:
            browser.submit({**forms[0], "target": browser.path})
            continue
        time.sleep(5)
        browser.get(preview)
    match = OPERATION_PATH.search(browser.path)
    if match is None:
        raise SystemExit(f"No operation page after the preview: {browser.path}")
    operation_id = match.group(1)
    if approved:
        never_started(browser, operation_id)
        return follow(browser, operation_id, timeout=timeout)
    approval = next(
        (
            form
            for form in browser.forms()
            if "plan_digest" in form["fields"] and form["fields"].get("intent") != "retry"
        ),
        None,
    )
    if approval is None:
        raise SystemExit(f"No approval form at {browser.path}")
    browser.submit({**approval, "target": browser.path})
    never_started(browser, operation_id)
    return follow(browser, operation_id, timeout=timeout)


SUPPORT_CODE = re.compile(r"<code>([a-z][a-z0-9_]{0,99})</code>")


def never_started(browser: Browser, operation_id: str) -> None:
    """Stop at once when the page shows an operation that will never start by itself (#1338).

    Still ``preview``: the screen refused the approval and showed the plan again with a message
    (the plan or the installation changed, the confirmation does not match). ``submission_failed``:
    the agent refused the approved plan, and the page shows its code for the support. Waiting for
    either would only time out, with nothing said about why.
    """
    if browser.status != 200:
        return
    state = browser.states()[:1]
    if state == ["preview"]:
        said = " | ".join(browser.messages()) or "no message on the page"
        raise SystemExit(f"The approval of {operation_id} was refused at {browser.path}: {said}")
    if state == ["submission_failed"]:
        codes = SUPPORT_CODE.findall(browser.body)
        said = " | ".join([*browser.messages(), *(f"code {code}" for code in codes)]) or "no code on the page"
        raise SystemExit(f"The agent refused the operation {operation_id}: {said}")


def operator_setting(browser: Browser, key: str, value: str) -> None:
    browser.get("/platform/updates/agent-settings/panel/")
    browser.submit(browser.form(action=f"/platform/updates/agent-settings/{key}/"), {key: value})
    if "ajuste salvo" not in browser.body:
        raise SystemExit(f"The setting {key} was not saved")


def operator_rescue_code(browser: Browser) -> str:
    browser.get("/platform/updates/rescue/panel/")
    browser.submit(browser.form(action="/platform/updates/rescue/code/"))
    match = RESCUE_CODE.search(browser.body)
    if match is None:
        raise SystemExit("The rescue code page showed no code")
    return match.group(0)


# --------------------------------------------------------------------------- command line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="upgrade_rehearsal")
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("packages", help="The four signed release packages and the seed")
    build_parser.add_argument("--out", type=Path, required=True)
    build_parser.add_argument("--base-tag", help="Instead of the latest vX.Y.Z tag")
    build_parser.add_argument("--from-latest-release", action="store_true", help="The default; kept for clarity")
    commands.add_parser("pair", help="This tree and its next version").add_argument("--out", type=Path, required=True)
    changed = commands.add_parser("changed", help="Print true when the rehearsal covers the changed files")
    changed.add_argument("--base", required=True)
    commands.add_parser("fingerprint-sql")
    commands.add_parser("seed")
    bases = commands.add_parser("bases", help="The published versions to update from, as JSON")
    bases.add_argument("--release", choices=("true", "false"), default="false")
    operator = commands.add_parser("operator", help="Drive the screens as the platform administrator")
    operator.add_argument("--url", default="http://127.0.0.1:8000")
    operator.add_argument("--host", default="localhost:8000")
    operator.add_argument("--timeout", type=float, default=1200.0)
    steps = operator.add_subparsers(dest="step", required=True)
    steps.add_parser("update").add_argument("package", type=Path)
    steps.add_parser("follow").add_argument("operation_id")
    setting = steps.add_parser("setting")
    setting.add_argument("key")
    setting.add_argument("value")
    steps.add_parser("rescue-code")
    options = parser.parse_args(argv)
    if options.command == "packages":
        print(json.dumps(packages(options.out, options.base_tag), indent=2, sort_keys=True))
    elif options.command == "pair":
        print(json.dumps(pair(options.out), indent=2, sort_keys=True))
    elif options.command == "changed":
        diff = subprocess.run(
            ["git", "diff", "--name-only", f"{options.base}...HEAD"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        print("true" if relevant(diff.stdout.split()) else "false")
    elif options.command == "fingerprint-sql":
        print(fingerprint_sql())
    elif options.command == "bases":
        tags = subprocess.run(["git", "tag", "--list", "v*"], cwd=ROOT, check=True, capture_output=True, text=True)
        print(json.dumps(rehearsal_bases(tags.stdout.split(), release=options.release == "true")))
    elif options.command == "operator":
        browser = Browser(options.url, host=options.host)
        # Logging in needs the site open: after the rescue console starts a restore, "follow" comes
        # while the site is still closed, and waits for it to come back (#1244).
        wait_open(browser, timeout=options.timeout)
        browser.login(OPERATOR_EMAIL, os.environ["REHEARSAL_PASSWORD"], os.environ.get("REHEARSAL_TOTP_SECRET"))
        if options.step == "update":
            print(json.dumps(operator_update(browser, options.package, timeout=options.timeout)))
        elif options.step == "follow":
            print(json.dumps(follow(browser, options.operation_id, timeout=options.timeout)))
        elif options.step == "setting":
            operator_setting(browser, options.key, options.value)
        else:
            print(operator_rescue_code(browser))
    else:
        print(SEED)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
