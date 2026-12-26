"""What an app needs from the instance (``runtime.requirements``, #1546): the shape and the verdict.

An app declares, and the deployment agent checks before it starts an operation, what no package
can bring: a setting of the instance, an environment variable of its own or a credential the
operator types. Each entry has exactly one of three keys, which is its kind:

- ``setting``: one of :data:`SETTINGS`, a closed part of the catalog of the instance
  (``APP_SECRET_ENCRYPTION_KEYS``, ``EMAIL_URL``), read as the web reads it and validated by the
  catalog. A yes/no setting is met only when it is on.
- ``environment``: a variable of the app itself. The names of Django, of Skeleton, of Python and
  of the system are refused: an app never asks for one of those.
- ``secret``: one of the app's own ``secret_fields`` of scope ``instance``. It can only be written
  after the app is installed, so it never blocks: it is work left for afterwards.

``level`` says what a missing one does: ``required`` (the default) refuses the operation and
``recommended`` only warns. ``reason`` tells the operator, in a sentence, what it is for.

An app that stores credentials needs the keyring that ciphers them, whether it says so or not: the
one implied requirement, which also covers the packages published before this field.

The core validates a manifest with this module and the agent judges an instance with it. Never a
value: only names, levels, states and the app's own sentences leave it. Standard library only.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from .instance.schema import BOOL_TRUE, BOOTSTRAP_ENV, BY_ENV

KINDS = ("setting", "environment", "secret")
LEVELS = ("required", "recommended")
MAX_REQUIREMENTS = 16
MAX_REASON = 300
APP_KEYRING = "APP_SECRET_ENCRYPTION_KEYS"
# Only settings that are off or empty until somebody configures them. One the core gives a value by
# itself (the language, the limits, the second factor in production) would read as missing while it works.
SETTINGS = frozenset(
    {
        APP_KEYRING,
        "BILLING_ENCRYPTION_KEYS",
        "EMAIL_URL",
        "FILES_STORAGE_ENCRYPTION_KEYS",
        "IDENTITY_PROVIDER_ENCRYPTION_KEYS",
        "INTEGRATION_ENCRYPTION_KEYS",
        "SKELETON_BILLING_ENABLED",
        "SKELETON_FILES_CLAMAV_ADDRESS",
        "SKELETON_INSIGHTS_ENABLED",
        "SKELETON_ORGANIZATION_BASE_DOMAIN",
        "SKELETON_ORGANIZATION_CUSTOM_DOMAINS",
        "SKELETON_PUBLIC_URL",
        "WEBPUSH_VAPID_PRIVATE_KEY_FILE",
        "WEBPUSH_VAPID_SUBJECT",
    }
)
IMPLIED_REASON = "Cifra as credenciais que esta app guarda e os webhooks que ela recebe."

_VARIABLE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\Z")
_RESERVED = re.compile(
    r"(?:DJANGO|SKELETON|PYTHON|PIP|LD|DYLD|PG|POSTGRES|GUNICORN|OTEL|SENTRY|COOLIFY|DOCKER)_|"
    r".*(?:PASSWORD|SECRET|TOKEN|PRIVATE_KEY|CREDENTIALS)(?:_|\Z)"
)


def _kind(entry: Mapping[str, Any]) -> str | None:
    kinds = [kind for kind in KINDS if kind in entry]
    return kinds[0] if len(kinds) == 1 else None


def problem(entries: Any, secret_fields: Iterable[Mapping[str, Any]] = ()) -> str | None:
    """Why ``entries`` is not a valid ``runtime.requirements``, or None."""
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_REQUIREMENTS:
        return f"runtime.requirements requires 1 to {MAX_REQUIREMENTS} entries."
    secrets = {field.get("name") for field in secret_fields if field.get("scope") == "instance"}
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {*KINDS, "level", "reason"}:
            return "runtime.requirements entries have one of setting, environment or secret, a level and a reason."
        kind = _kind(entry)
        if kind is None:
            return "Each entry of runtime.requirements has exactly one of setting, environment or secret."
        name = entry[kind]
        if not isinstance(name, str) or len(name) > 100:
            return f"runtime.requirements {kind} is a name."
        if kind == "setting" and name not in SETTINGS:
            return f"runtime.requirements setting {name} is not one an app can require: {', '.join(sorted(SETTINGS))}."
        if kind == "environment" and (not _VARIABLE.match(name) or name in BY_ENV or name in BOOTSTRAP_ENV):
            return "runtime.requirements environment names a variable of the app, such as MED_LAB_REGION."
        if kind == "environment" and _RESERVED.match(name):
            return "runtime.requirements environment cannot name a reserved variable nor a credential: use secret."
        if kind == "secret" and name not in secrets:
            return "runtime.requirements secret names a secret_fields entry of the app with scope instance."
        if (kind, name) in seen:
            return "Duplicate entry in runtime.requirements."
        seen.add((kind, name))
        if entry.get("level", "required") not in LEVELS:
            return "runtime.requirements level is required or recommended."
        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > MAX_REASON or not reason.isprintable():
            return f"runtime.requirements reason is one line of 1 to {MAX_REASON} characters."
    return None


def uses_app_keyring(runtime: Mapping[str, Any]) -> bool:
    return bool(runtime.get("secret_fields") or runtime.get("inbound_webhooks"))


def declared(manifest: Mapping[str, Any]) -> list[dict[str, str]]:
    """``[{kind, setting, level, reason}]`` of an app, with the implied keyring; ``[]`` for a core.

    An entry this version does not understand is left out: a package made for a later core is
    judged by the release that installs it, never refused here for what it says.
    """
    runtime = manifest.get("runtime")
    if not isinstance(runtime, Mapping):
        return []
    entries = runtime.get("requirements")
    found = []
    for entry in entries if isinstance(entries, list) else ():
        kind = _kind(entry) if isinstance(entry, Mapping) else None
        if kind is None or not isinstance(entry[kind], str) or not isinstance(entry.get("reason"), str):
            continue
        level = "recommended" if entry.get("level") == "recommended" else "required"
        found.append({"kind": kind, "setting": entry[kind], "level": level, "reason": entry["reason"][:MAX_REASON]})
    if uses_app_keyring(runtime):
        same = next((item for item in found if (item["kind"], item["setting"]) == ("setting", APP_KEYRING)), None)
        if same is None:
            found.append({"kind": "setting", "setting": APP_KEYRING, "level": "required", "reason": IMPLIED_REASON})
        else:
            same["level"] = "required"  # An app cannot make optional what storing a credential takes.
    return found


def setting_state(name: str, value: str | None) -> str:
    """``met``, ``missing`` or ``invalid`` for the value of a setting; ``unknown`` outside :data:`SETTINGS`."""
    spec = BY_ENV.get(name) if name in SETTINGS else None
    if spec is None:
        return "unknown"  # A setting only a later core lets an app require: never refused here.
    if value is None or not value.strip():
        return "missing"
    try:
        cleaned = spec.clean(value)
    except ValueError:
        return "invalid"
    except ImportError:
        return "met"  # The validator of the addresses needs a library the agent does not carry.
    if spec.kind == "bool":
        return "met" if cleaned.lower() in BOOL_TRUE else "missing"
    return "met"


def evaluate(
    manifests: Iterable[Mapping[str, Any]],
    setting: Callable[[str], str | None],
    variable: Callable[[str], str | None],
) -> list[dict[str, Any]]:
    """The verdict on every requirement of ``manifests``: one row per name, with the apps that ask for it.

    ``setting`` and ``variable`` read the instance; what they return never leaves this function. The
    strictest level wins, with the reason of the first app of that level. A ``secret`` row is
    ``pending``: only the application itself, once installed, can say whether it is written.
    """
    rows: dict[tuple[str, ...], dict[str, Any]] = {}
    for manifest in manifests:
        app = {"app_id": manifest.get("app_id"), "name": manifest.get("name") or manifest.get("app_id")}
        for entry in declared(manifest):
            # A secret belongs to one app; two apps may name theirs alike.
            scope = (str(manifest.get("app_id")),) if entry["kind"] == "secret" else ()
            key = (entry["kind"], entry["setting"], *scope)
            row = rows.get(key)
            if row is None:
                row = rows[key] = {**entry, "apps": []}
            elif row["level"] != "required" and entry["level"] == "required":
                row.update(level="required", reason=entry["reason"])
            row["apps"].append(app)
    for row in rows.values():
        if row["kind"] == "setting":
            row["state"] = setting_state(row["setting"], setting(row["setting"]))
        elif row["kind"] == "environment":
            row["state"] = "met" if (variable(row["setting"]) or "").strip() else "missing"
        else:
            row["state"] = "pending"
    return [rows[key] for key in sorted(rows)]


def unmet(rows: Iterable[dict[str, Any]], level: str = "required") -> list[dict[str, Any]]:
    """The rows of ``level`` that are missing or invalid."""
    return [row for row in rows if row["level"] == level and row["state"] in ("missing", "invalid")]
