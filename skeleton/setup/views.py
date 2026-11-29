"""Setup steps (#146): plain forms with CSRF, no JavaScript, one step at a time.

Every step after the token requires the signed setup session. Values go to the instance
SQLite through the catalog (secrets encrypted); the owner credential of the schema step only
exists while that request runs. ``/setup/`` answers 404 once the setup is complete.

The steps, the progress and the stored state live in ``steps``; the proofs that a service
answers before a step saves it, and the translation of their failures, in ``probes`` (#929).
Both are imported here by name, so ``views.<name>`` keeps resolving for the URLs and tests.
"""

from __future__ import annotations

import logging
import secrets

from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.http.request import split_domain_port
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from skeleton.common.logging import security_event
from skeleton.instance.writer import write_setting

from . import database, forms, restart, tokens
from .mode import COMPLETED, PRODUCTION_SETTINGS
from .probes import REDIS_TIMEOUT as REDIS_TIMEOUT
from .probes import S3_TIMEOUT as S3_TIMEOUT
from .probes import _causes as _causes
from .probes import _check_error as _check_error
from .probes import _email_connection as _email_connection
from .probes import _email_failure as _email_failure
from .probes import _prove as _prove
from .probes import _redis_failure as _redis_failure
from .probes import _redis_ping as _redis_ping
from .probes import _s3_failure as _s3_failure
from .probes import _s3_options as _s3_options
from .probes import _s3_probe as _s3_probe
from .steps import BY_NAME as BY_NAME
from .steps import FAILURE_WINDOW as FAILURE_WINDOW
from .steps import KEYRINGS as KEYRINGS
from .steps import MAX_FAILURES as MAX_FAILURES
from .steps import PREREQUISITES as PREREQUISITES
from .steps import SESSION_KEY as SESSION_KEY
from .steps import SKIPPED as SKIPPED
from .steps import STEPS as STEPS
from .steps import Progress as Progress
from .steps import Step as Step
from .steps import _go_to_prerequisite as _go_to_prerequisite
from .steps import _mark as _mark
from .steps import _missing_prerequisite as _missing_prerequisite
from .steps import _not_completed as _not_completed
from .steps import _progress as _progress
from .steps import _saved as _saved
from .steps import _state as _state
from .steps import _store as _store
from .steps import _stored as _stored
from .steps import _strict as _strict
from .steps import cache_prefix_suggestion as cache_prefix_suggestion
from .steps import logger as logger
from .steps import setup_page as setup_page


def _secret_of(key: str) -> str | None:
    """The password inside a stored URL, for a blank password field to keep it; never rendered."""
    from urllib.parse import unquote, urlsplit

    try:
        value = _stored(key)
        password = urlsplit(value).password if value else None
    except Exception:  # noqa: BLE001 - an unreadable value only means nothing to keep
        return None
    return unquote(password) if password is not None else None


def _initial(step: str) -> dict:
    """Stored values of a step without any secret, to correct one field without retyping (#466).

    Any failure to read or decrypt a stored value means no initial value: the page never fails
    because of it.
    """
    from urllib.parse import unquote, urlsplit

    try:
        if step == "instance":
            names = ("allowed_hosts", "csrf_trusted_origins", "public_url", "default_timezone")
            values = {name: _stored(name) for name in names}
            trust = _stored("trust_proxy")
            if trust is not None:
                values["trust_proxy"] = trust.lower() in {"1", "true", "yes", "on"}
            return {key: value for key, value in values.items() if value is not None}
        if step == "database":
            url = _stored("database_url")
            if not url:
                return {}
            config = database.parse(url)
            return {
                "db_host": config.get("HOST") or "",
                "db_port": config.get("PORT") or database.DEFAULT_PORT,
                "db_name": config.get("NAME") or "",
                "db_user": config.get("USER") or "",
            }
        if step == "email":
            values = {}
            url = _stored("email_url")
            if url:
                parts = urlsplit(url)
                security = {"smtp+tls": "starttls", "smtp+ssl": "ssl", "smtps": "ssl", "smtp": "none"}
                if parts.scheme in security:
                    values = {
                        "smtp_host": parts.hostname or "",
                        "smtp_port": parts.port or 587,
                        "smtp_user": unquote(parts.username or ""),
                        "smtp_security": security[parts.scheme],
                    }
            sender = _stored("default_from_email")
            if sender:
                values["default_from_email"] = sender
            return values
        if step == "storage":
            values = {}
            url = _stored("cache_url")
            if url:
                parts = urlsplit(url)
                host = parts.netloc.rsplit("@", 1)[-1]  # Without user:password@.
                values["cache_location"] = parts._replace(netloc=host).geturl()
            values["cache_key_prefix"] = _stored("cache_key_prefix") or cache_prefix_suggestion(
                _stored("allowed_hosts") or ""
            )
            for name in ("files_backend", "files_root", "files_s3_bucket", "files_s3_region", "files_s3_endpoint"):
                value = _stored(name)
                if value is not None:
                    values[name] = value
            return values
    except Exception:  # noqa: BLE001 - see the docstring; the class alone goes to the log
        logger.warning("setup.initial_unreadable step=%s", step)
    return {}


class _Refused(Exception):
    """A value of the step was refused and its message is already on the form."""


def _cleaned(form, values) -> list[tuple[str, str]] | None:
    """Every ``(key, value, field)`` of a step through the catalog before any is written (#732).

    A refusal goes next to its field and the step writes nothing, so it is never left half saved.
    """
    from skeleton.instance.schema import spec_for

    cleaned, refused = [], False
    for key, value, field in values:
        try:
            cleaned.append((key, spec_for(key).clean(value)))
        except ValueError as error:
            refused = True
            form.add_error(field if field in form.fields else None, str(error))
    return None if refused else cleaned


def _write_all(form, cleaned) -> bool:
    """Write the values ``_cleaned`` accepted; a store refusal (master key, cluster) stays on the form."""
    try:
        for key, value in cleaned:
            write_setting(settings.BASE_DIR, key, value, source="setup")
    except (ValueError, RuntimeError) as error:
        logger.error("setup.write_failed error_class=%s", type(error).__name__)
        form.add_error(None, str(error) if isinstance(error, ValueError) else type(error).__name__)
        return False
    return True


def _render(request, template, context, status=200):
    base = {"steps": _progress(), "strict": _strict(), "total": len(STEPS)}
    return render(request, f"skeleton/setup/{template}", {**base, **context}, status=status)


def _client(request) -> str:
    return request.META.get("REMOTE_ADDR", "unknown")


@require_http_methods(["GET", "POST"])
def start(request):
    """Token form; with a valid setup session, the overview of the steps."""
    _not_completed()
    if request.session.get(SESSION_KEY):
        steps = _progress()
        pending = next((step for step in steps if not step.done), None)
        context = {
            "title": gettext("Configuração da instância"),
            "steps": steps,
            "next_step": pending,
            "started": any(step.done for step in steps),
        }
        return _render(request, "overview.html", context)
    form = forms.TokenForm(request.POST or None)
    status = 200
    if request.method == "POST":
        key = f"setup-token-failures:{_client(request)}"
        # The token is checked before the limit (#290): behind a proxy every client shares one
        # address, and wrong guesses from anyone would otherwise lock out the operator who has
        # the right token. The token has 192 random bits; the limit is a signal, not the defence.
        if form.is_valid() and tokens.consume_token(_store()[0], form.cleaned_data["token"]):
            cache.delete(key)
            request.session.cycle_key()
            request.session[SESSION_KEY] = True
            return redirect("setup:start")
        failures = cache.get(key, 0)
        limited = failures >= MAX_FAILURES
        if not limited:
            cache.set(key, failures + 1, FAILURE_WINDOW)
        status = 429 if limited else 403
        security_event(
            "setup.token_rejected",
            level=logging.WARNING,
            status=status,
            outcome="denied",
            reason_code="rate_limited" if limited else "invalid_token",
            source="setup",
        )
        return _render(
            request,
            "token.html",
            {
                "form": forms.TokenForm(),
                "error": gettext("Muitas tentativas. Aguarde 15 minutos.")
                if limited
                else gettext("Token inválido, já usado ou expirado. Veja abaixo como gerar um novo."),
                "title": gettext("Primeiro acesso"),
                "steps": (),
            },
            status=status,
        )
    # No step list before the token: every link would lead back here.
    return _render(request, "token.html", {"form": form, "title": gettext("Primeiro acesso"), "steps": ()})


def _step(request, name, form, *, status=200, **context):
    index = [step.name for step in STEPS].index(name)
    previous = f"setup:{STEPS[index - 1].name}" if index else "setup:start"
    following = f"setup:{STEPS[index + 1].name}" if index + 1 < len(STEPS) else "setup:finish"
    page = {
        "form": form,
        "step": name,
        "title": BY_NAME[name].label,
        "intro": BY_NAME[name].intro,
        "number": index + 1,
        "previous": previous,
        "following": following,
        "already_done": _state().get(f"step:{name}") == "done",
    }
    return _render(request, "step.html", {**page, **context}, status)


@setup_page
@require_http_methods(["GET", "POST"])
def instance(request):
    host = request.get_host()
    domain, _ = split_domain_port(host)
    initial = {
        # The address the operator is using right now, without the port (preserves IPv6 literals, #913).
        "allowed_hosts": domain or host,
        # Never pre-check trust_proxy from an untrusted request header (#913): the operator enables it explicitly.
        "trust_proxy": False,
        # Its origin, as the public URL that links and payment providers need (W037, #654).
        "public_url": f"{request.scheme}://{host}",
    }
    initial.update(_initial("instance"))  # A stored value wins over the suggestion.
    form = forms.InstanceForm(request.POST or None, initial=initial, strict=_strict())
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        # Without explicit origins the public URL is the origin of the forms: the most common CSRF
        # failure after the setup is a proxy origin nobody listed (#463).
        origins = data["csrf_trusted_origins"] or data.get("public_url") or ""
        values = [("allowed_hosts", data["allowed_hosts"], "allowed_hosts")]
        if origins:
            values.append(("csrf_trusted_origins", origins, "csrf_trusted_origins"))
        if data.get("public_url"):
            values.append(("public_url", data["public_url"], "public_url"))
        values.append(("trust_proxy", "true" if data["trust_proxy"] else "false", "trust_proxy"))
        values.append(("default_timezone", data["default_timezone"], "default_timezone"))
        cleaned = _cleaned(form, values)
        if cleaned is not None and _write_all(form, cleaned):
            # Secrets generated here are written once and never shown.
            if _stored("secret_key") is None:
                write_setting(settings.BASE_DIR, "secret_key", secrets.token_urlsafe(50), source="setup:generated")
            for keyring in KEYRINGS:
                if _stored(keyring) is None:
                    write_setting(settings.BASE_DIR, keyring, Fernet.generate_key().decode(), source="setup:generated")
            _mark("instance")
            _saved(request, "instance")
            return redirect("setup:database")
    return _step(request, "instance", form, status=400 if request.method == "POST" else 200)


@setup_page
@require_http_methods(["GET", "POST"])
def database_step(request):
    form = forms.DatabaseForm(
        request.POST or None, initial=_initial("database"), kept_password=_secret_of("database_url")
    )
    if request.method == "POST" and form.is_valid():
        dsn = form.cleaned_data["dsn"]
        try:
            role = database.validate_runtime(dsn)
            write_setting(settings.BASE_DIR, "database_url", dsn, source="setup")
        except database.DatabaseCheckError as error:
            _check_error(form, error)
        except ValueError as error:
            form.add_error(None, str(error))
        else:
            store, _ = _store()
            store.put_setup_state("database_role", role.name)
            _mark("database")
            _saved(request, "database")
            return redirect("setup:schema")
    connected = None
    if _state().get("step:database") == "done":
        connected = {"role": _state().get("database_role", ""), "name": _initial("database").get("db_name", "")}
    return _step(request, "database", form, connected=connected, status=400 if request.method == "POST" else 200)


def _runtime_role(dsn: str):
    """The stored runtime role; its refusals belong to the previous step, not to the owner fields."""
    try:
        return database.validate_runtime(dsn)
    except database.DatabaseCheckError as error:
        raise database.DatabaseCheckError(str(error), code=error.code) from None


@setup_page
@require_http_methods(["GET", "POST"])
def schema(request):
    runtime_dsn = _stored("database_url")
    waiting = _go_to_prerequisite(request, "schema")
    if waiting is not None or runtime_dsn is None:
        return waiting or redirect("setup:database")
    form = forms.SchemaForm(request.POST or None)
    problems = []
    try:
        runtime = database.parse(runtime_dsn)
    except database.DatabaseCheckError:
        runtime = {}
    target = {"name": runtime.get("NAME", ""), "host": runtime.get("HOST", ""), "port": runtime.get("PORT") or 5432}
    if database.agent_manages_schema():
        return _agent_schema(request, runtime_dsn, target)
    if request.method == "POST" and form.is_valid():
        owner_password = form.cleaned_data.pop("owner_password", "")
        owner_dsn = form.cleaned_data.pop("owner_url") or database.build_dsn(
            host=target["host"],
            port=target["port"],
            name=target["name"],
            user=form.cleaned_data["owner_user"],
            password=owner_password,
        )
        try:
            database.validate_owner(owner_dsn, _runtime_role(runtime_dsn))
            problems = database.migrate_schema(owner_dsn)
        except database.DatabaseCheckError as error:
            _check_error(form, error, prefix="owner_")
        except Exception as error:  # noqa: BLE001 - shown without detail; the DSN never reaches a message
            # No exc_info here: owner_dsn and owner_password are live locals in this frame (#913).
            logger.error("setup.step_failed step=%s error_class=%s", "schema", type(error).__name__)
            form.add_error(
                None,
                gettext("A migração falhou (%(__name__)s). Corrija e tente de novo.")
                % {"__name__": type(error).__name__},
            )
        finally:
            # Kept only in this request's memory; never stored, logged or in the session.
            del owner_dsn, owner_password
        if not form.errors and not problems:
            _mark("schema")
            _saved(request, "schema")
            return redirect("setup:email")
    status = 400 if request.method == "POST" else 200
    return _step(request, "schema", form, problems=problems, target=target, status=status)


def _agent_schema(request, runtime_dsn, target):
    """The schema step of an agent-managed instance (#652): confirm with the runtime role, no owner."""
    form = forms.AgentSchemaForm(request.POST or None)
    problems = []
    if request.method == "POST" and form.is_valid():
        try:
            problems = database.confirm_schema(runtime_dsn)
        except Exception as error:  # noqa: BLE001 - shown without detail; the DSN never reaches a message
            logger.error("setup.step_failed step=%s error_class=%s", "schema", type(error).__name__, exc_info=True)
            form.add_error(
                None,
                gettext("A conferência das tabelas falhou (%(__name__)s). Corrija e tente de novo.")
                % {"__name__": type(error).__name__},
            )
        if not form.errors and not problems:
            _mark("schema")
            _saved(request, "schema")
            return redirect("setup:email")
    status = 400 if request.method == "POST" else 200
    return _step(request, "schema", form, problems=problems, target=target, agent_schema=True, status=status)


@setup_page
@require_http_methods(["GET", "POST"])
def email(request):
    strict = _strict()
    form = forms.EmailForm(
        request.POST or None, initial=_initial("email"), strict=strict, kept_password=_secret_of("email_url")
    )
    if request.method == "POST" and form.is_valid():
        import smtplib

        from django.core.exceptions import ImproperlyConfigured
        from django.core.mail import EmailMessage

        data = form.cleaned_data
        if data["email_mode"] == "later":
            store, _ = _store()
            store.put_setup_state("step:email", SKIPPED)
            messages.warning(
                request,
                gettext(
                    "E-mail ficou para depois. Convites, recuperação de senha e notificações por e-mail não serão"
                    " enviados até você configurar."
                ),
            )
            return redirect("setup:storage")
        url = data["url"]
        # Both values pass the catalog before the test email, so a sent test is always saved (#732).
        sender = _cleaned(form, [("default_from_email", data["default_from_email"], "default_from_email")])
        try:
            from skeleton.instance.schema import spec_for

            if sender is None:
                raise _Refused
            spec_for("email_url").clean(url)
            message = EmailMessage(
                subject=gettext("Teste do Skeleton"),
                body=gettext("O servidor de email da instância está configurado."),
                from_email=data["default_from_email"],
                to=[data["test_recipient"]],
            )
            # The URL is not in MAILERS yet: send through its own backend instance (#127).
            if _email_connection(url).send_messages([message]) != 1:
                raise RuntimeError("not accepted")
        except _Refused:
            pass  # Already next to its field.
        except (ValueError, ImproperlyConfigured) as error:
            # Scheme or parameter names only, never the password.
            form.add_error("email_url" if data.get("email_url") else None, str(error))
        except Exception as error:  # noqa: BLE001 - class only: the URL carries a password
            field, text = _email_failure(error)
            # A classified failure keeps no traceback: the SMTP reply in it can repeat the user (#465).
            classified = isinstance(error, (smtplib.SMTPException, OSError))
            logger.error(
                "setup.step_failed step=%s error_class=%s", "email", type(error).__name__, exc_info=not classified
            )
            if data.get("email_url") and field is not None:
                field = None  # The separate fields were ignored: the message belongs to the whole form.
            form.add_error(field, text)
        else:
            if _write_all(form, [("email_url", url), *sender]):
                _mark("email")
                messages.success(
                    request,
                    gettext("Mensagem de teste enviada para %(email)s. Confira a caixa de entrada (e o spam).")
                    % {"email": data["test_recipient"]},
                )
                return redirect("setup:storage")
    intro = (
        gettext(
            "O sistema envia convites, recuperação de senha e notificações por e-mail. Em produção o servidor SMTP é"
            " obrigatório. Uma mensagem de teste é enviada agora; a etapa só é salva se o servidor aceitar."
        )
        if strict
        else gettext(
            "O sistema envia convites, recuperação de senha e notificações por e-mail. Neste modo você pode deixar"
            " para depois. Uma mensagem de teste é enviada agora; a etapa só é salva se o servidor aceitar."
        )
    )
    return _step(request, "email", form, intro=intro, status=400 if request.method == "POST" else 200)


def _configured_files_root() -> str:
    """The attachments folder the instance is configured with, offered before any stored value (#737).

    The location of ``STORAGES["skeleton_files"]`` already resolves ``SKELETON_FILES_ROOT``
    (``/files``, a persistent volume, in the Compose files). Under the deployment agent
    ``BASE_DIR`` is the frozen, read-only release: ``BASE_DIR/var/files`` is only the fallback
    of a plain local checkout.
    """
    config = settings.STORAGES.get("skeleton_files") or {}
    location = (config.get("OPTIONS") or {}).get("location")
    if config.get("BACKEND") == "django.core.files.storage.FileSystemStorage" and location:
        return str(location)
    return str(settings.BASE_DIR / "var" / "files")


@setup_page
@require_http_methods(["GET", "POST"])
def storage(request):
    initial = {"files_root": _configured_files_root(), "files_backend": "local"}
    initial.update(_initial("storage"))
    form = forms.StorageForm(
        request.POST or None, initial=initial, strict=_strict(), kept_password=_secret_of("cache_url")
    )
    if request.method == "POST" and form.is_valid():
        from pathlib import Path

        from skeleton.files.storage import storage_problems

        data = form.cleaned_data
        if data["files_backend"] == "local":
            config = {
                "BACKEND": "django.core.files.storage.FileSystemStorage",
                "OPTIONS": {"location": data["files_root"], "base_url": None},
            }
        else:
            config = {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": {"default_acl": "private"}}
        problems = storage_problems(config, static_root=settings.STATIC_ROOT)
        if data["files_backend"] == "local" and not problems:
            root = Path(data["files_root"])
            try:
                root.mkdir(parents=True, exist_ok=True)
                probe = root / ".setup-write-test"
                probe.write_bytes(b"ok")
                probe.unlink()
            except OSError as error:
                problems.append(gettext("A pasta não é gravável (%(__name__)s).") % {"__name__": type(error).__name__})
        for problem in problems:
            form.add_error("files_root" if data["files_backend"] == "local" else None, problem)
        values = []
        if data["cache_url"]:
            values.append(("cache_url", data["cache_url"], "cache_location"))
        if data["cache_key_prefix"]:
            values.append(("cache_key_prefix", data["cache_key_prefix"], "cache_key_prefix"))
        values.append(("files_backend", data["files_backend"], "files_backend"))
        names = (
            ("files_root",)
            if data["files_backend"] == "local"
            else ("files_s3_bucket", "files_s3_region", "files_s3_endpoint")
        )
        values.extend((name, data[name], name) for name in names if data[name])
        cleaned = _cleaned(form, values)
        # The services are only reached once every value is well formed; each proof that fails
        # stays next to its field, and nothing of the step is written (#731, #732).
        if cleaned is not None:
            if data["cache_url"]:
                _prove(form, "cache", _redis_ping, _redis_failure, data["cache_url"])
            if data["files_backend"] == "s3":
                _prove(form, "files", _s3_probe, _s3_failure, _s3_options(data))
            if not form.errors and _write_all(form, cleaned):
                _mark("storage")
                _saved(request, "storage")
                return redirect("setup:admin")
    return _step(request, "storage", form, status=400 if request.method == "POST" else 200)


@setup_page
@require_http_methods(["GET", "POST"])
def admin(request):
    runtime_dsn = _stored("database_url")
    waiting = _go_to_prerequisite(request, "admin")
    if waiting is not None or runtime_dsn is None:
        return waiting or redirect("setup:database")
    form = forms.AdminForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        from django.core.exceptions import ValidationError

        from skeleton.accounts.services import bootstrap_identity

        data = form.cleaned_data
        try:
            with database.django_alias("default", runtime_dsn) as alias:
                bootstrap_identity(
                    email=data["email"],
                    organization=data["organization_slug"],
                    name=data["organization_name"],
                    password=data["password1"],
                    using=alias,
                )
        except ValidationError as error:
            for message in error.messages:
                form.add_error(None, message)
        except Exception as error:  # noqa: BLE001 - class only on the page; the traceback goes to the log
            logger.error("setup.step_failed step=%s error_class=%s", "admin", type(error).__name__, exc_info=True)
            form.add_error(
                None,
                gettext("Não foi possível criar o administrador (%(__name__)s).") % {"__name__": type(error).__name__},
            )
        else:
            _mark("admin")
            messages.success(request, gettext("Administrador e organização criados."))
            return redirect("setup:finish")
    return _step(request, "admin", form, status=400 if request.method == "POST" else 200)


def _review(email_skipped: bool) -> list[dict]:
    """What each step saved, for the review before finishing (#956): never a secret.

    The values come from ``_initial``, the same reading that fills the forms again, which leaves
    every password out; the database step shows the address and the role, the schema and the
    administrator steps only that they are done.
    """
    instance, database, email, storage = (_initial(name) for name in ("instance", "database", "email", "storage"))
    yes, no = gettext("Sim"), gettext("Não")
    items = {
        "instance": [
            (gettext("Endereços aceitos"), instance.get("allowed_hosts")),
            (gettext("Endereço público"), instance.get("public_url")),
            (gettext("Proxy reverso na frente"), yes if instance.get("trust_proxy") else no),
            (gettext("Fuso horário padrão"), instance.get("default_timezone")),
        ],
        "database": [
            (
                gettext("Servidor"),
                f"{database['db_host']}:{database.get('db_port') or ''}" if database.get("db_host") else "",
            ),
            (gettext("Banco"), database.get("db_name")),
            (gettext("Role de aplicação"), database.get("db_user")),
        ],
        "schema": [(gettext("Tabelas"), gettext("Criadas e conferidas"))],
        "email": (
            [(gettext("Envio"), gettext("Configurar depois"))]
            if email_skipped
            else [
                (gettext("Servidor SMTP"), email.get("smtp_host")),
                (gettext("Usuário"), email.get("smtp_user")),
                (gettext("Remetente padrão"), email.get("default_from_email")),
            ]
        ),
        "storage": [
            (gettext("Cache"), storage.get("cache_location") or gettext("Em memória, em cada processo")),
            (gettext("Prefixo das chaves"), storage.get("cache_key_prefix")),
            (
                gettext("Anexos"),
                storage.get("files_s3_bucket") if storage.get("files_backend") == "s3" else storage.get("files_root"),
            ),
        ],
        "admin": [(gettext("Administrador e organização"), gettext("Criados"))],
    }
    return [{"name": step.name, "label": step.label, "items": items.get(step.name, [])} for step in STEPS]


@setup_page
@require_http_methods(["GET", "POST"])
def finish(request):
    pending = [step for step in _progress() if not step.done]
    email_skipped = _state().get("step:email") == SKIPPED
    context = {
        "title": gettext("Concluir"),
        "pending": pending,
        "finishing": True,
        "email_skipped": email_skipped,
        "review": [] if pending else _review(email_skipped),
    }
    if request.method == "POST" and not pending:
        from . import preflight

        target = getattr(settings, "SKELETON_SETUP_TARGET", "") or PRODUCTION_SETTINGS
        try:
            problems = preflight.start_problems(target, settings.BASE_DIR)
        except preflight.PreflightUnavailable:
            # No child process here: completing is still allowed, with the risk said out loud (#467).
            problems = []
            messages.warning(
                request, gettext("Não foi possível conferir a partida; se o serviço não subir, veja os logs.")
            )
        if problems:
            return _render(request, "finish.html", {**context, "problems": problems}, status=400)
        store, _ = _store()
        store.put_setup_state("status", COMPLETED)
        request.session.flush()
        how = restart.request_restart()
        return _render(request, "done.html", {"title": gettext("Configuração concluída"), "restart": how, "steps": ()})
    return _render(request, "finish.html", context)
