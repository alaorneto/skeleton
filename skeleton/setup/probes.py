"""Proofs that a service answers before a setup step saves it, and their failures as form errors (#929).

A failure never shows the reply of the server: only the class of the error decides the message.
"""

from __future__ import annotations

import secrets

from django.utils.translation import gettext

from . import forms
from .steps import (
    logger,
)


def _check_error(form, error, *, prefix: str = "db_") -> None:
    """A refusal next to the field it is about; the whole form when the field is not on this form."""
    field = error.field
    if field and prefix != "db_" and field.startswith("db_"):
        field = prefix + field[3:]
    form.add_error(field if field in form.fields else None, str(error))


def _email_failure(error: BaseException) -> tuple[str | None, str]:
    """The field and the message for a failed test email; the server reply is never shown (#465).

    The reply of an SMTP server can repeat the user, so only the class of the error decides.
    """
    import smtplib
    import socket
    import ssl

    table = (
        (
            smtplib.SMTPAuthenticationError,
            "smtp_password",
            gettext(
                "O servidor recusou o usuário ou a senha. Em contas com verificação em duas etapas, use uma senha"
                " de aplicativo."
            ),
        ),
        (
            smtplib.SMTPSenderRefused,
            "default_from_email",
            gettext("O servidor recusou o remetente. Use um endereço que essa conta tem permissão para enviar."),
        ),
        (smtplib.SMTPRecipientsRefused, "test_recipient", gettext("O servidor recusou o destinatário do teste.")),
        (
            smtplib.SMTPNotSupportedError,
            "smtp_security",
            gettext("O servidor não aceita o tipo de segurança escolhido. Tente a outra opção."),
        ),
        (
            ssl.SSLError,
            "smtp_security",
            gettext(
                "Falha ao negociar a criptografia. Confira se a porta combina com o tipo de segurança: 587 usa"
                " STARTTLS e 465 usa SSL/TLS."
            ),
        ),
        (socket.gaierror, "smtp_host", gettext("O servidor não foi encontrado. Confira o endereço.")),
        (
            ConnectionRefusedError,
            "smtp_port",
            gettext("Conexão recusada nessa porta. Confira a porta e se o servidor aceita conexões desta rede."),
        ),
        (
            TimeoutError,
            "smtp_port",
            gettext(
                "O servidor não respondeu em 10 segundos. Muitos provedores de hospedagem bloqueiam a porta 25: use"
                " 587 ou 465."
            ),
        ),
        (
            smtplib.SMTPServerDisconnected,
            "smtp_security",
            gettext("O servidor fechou a conexão. Em geral a porta e o tipo de segurança não combinam."),
        ),
    )
    for kind, field, message in table:
        if isinstance(error, kind):
            return field, message
    if isinstance(error, smtplib.SMTPException):
        return None, gettext("O servidor SMTP recusou o envio (%(error_class)s). Veja o log skeleton.setup.") % {
            "error_class": type(error).__name__
        }
    return None, gettext("O envio de teste falhou (%(__name__)s).") % {"__name__": type(error).__name__}


def _email_connection(url: str):
    """A connection to the URL being configured, outside MAILERS (it is not saved yet)."""
    from skeleton.conf.mailers import connection_for

    return connection_for(url, timeout=10)


REDIS_TIMEOUT = 5
S3_TIMEOUT = 10


def _prove(form, what: str, probe, failure, target) -> None:
    """Run ``probe(target)``; a failure becomes a message on the field ``failure`` names.

    Only the class of the error reaches the log: the target carries a password or the S3 bucket.
    """
    try:
        probe(target)
    except Exception as error:  # noqa: BLE001 - every failure is a refusal of the step
        field, text = failure(error)
        logger.warning("setup.probe_failed probe=%s error_class=%s", what, type(error).__name__)
        form.add_error(field if field in form.fields else None, text)


def _redis_ping(url: str) -> None:
    """``PING`` the Redis of the cache URL being configured, with short timeouts and no retry.

    Never through ``CACHES``: in the setup it is the local memory cache, and the URL is not saved yet.
    """
    import environ  # type: ignore[import-untyped]
    import redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    config = environ.Env.cache_url_config(url)
    if config.get("BACKEND") != forms.REDIS_CACHE:
        return  # A local cache outside production: there is no server to reach.
    locations = config["LOCATION"] if isinstance(config["LOCATION"], list) else [config["LOCATION"]]
    options = {name: value for name, value in (config.get("OPTIONS") or {}).items() if name.startswith("ssl_")}
    for location in locations:
        client = redis.Redis.from_url(
            location,
            socket_connect_timeout=REDIS_TIMEOUT,
            socket_timeout=REDIS_TIMEOUT,
            retry=Retry(NoBackoff(), 0),
            **options,
        )
        try:
            client.ping()
        finally:
            client.close()


def _causes(error: BaseException):
    """The error and the exceptions it was raised from: redis-py wraps the socket error."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def _redis_failure(error: BaseException) -> tuple[str | None, str]:
    """The field and the message for a failed ``PING``; the URL and the server reply are never shown."""
    import socket
    import ssl

    import redis

    if isinstance(error, redis.AuthenticationError):
        return "cache_password", gettext(
            "O Redis recusou a senha, ou pede uma senha que não foi informada. Confira a senha do Redis."
        )
    causes = list(_causes(error))
    if any(isinstance(cause, socket.gaierror) for cause in causes):
        return "cache_location", gettext("O servidor do Redis não foi encontrado. Confira o nome do host no endereço.")
    if any(isinstance(cause, ConnectionRefusedError) for cause in causes):
        return "cache_location", gettext(
            "Conexão recusada. Confira a porta no endereço e se o Redis aceita conexões desta rede."
        )
    if any(isinstance(cause, (redis.TimeoutError, TimeoutError, socket.timeout)) for cause in causes):
        return "cache_location", gettext(
            "O Redis não respondeu em %(seconds)s segundos. Confira o host, a porta e se há um firewall no caminho."
        ) % {"seconds": REDIS_TIMEOUT}
    if any(isinstance(cause, ssl.SSLError) for cause in causes):
        return "cache_location", gettext(
            "Falha ao negociar o TLS com o Redis. Use rediss:// só se o servidor aceita TLS nessa porta."
        )
    if isinstance(error, redis.ResponseError):
        return "cache_location", gettext(
            "O Redis respondeu com um erro (%(error_class)s). Confira o número do banco no fim do endereço."
        ) % {"error_class": type(error).__name__}
    return "cache_location", gettext("Não foi possível falar com o Redis (%(error_class)s).") % {
        "error_class": type(error).__name__
    }


def _s3_options(data) -> dict:
    """The options ``private_files_storage`` gives S3Storage, from the values of this step."""
    return {
        "bucket_name": data["files_s3_bucket"],
        "region_name": data["files_s3_region"] or None,
        "endpoint_url": data["files_s3_endpoint"] or None,
        "default_acl": "private",
        "querystring_auth": True,
        "file_overwrite": False,
    }


def _s3_probe(options: dict) -> None:
    """Write and delete a probe object with the credentials of the environment, as the attachments will."""
    from botocore.config import Config
    from django.core.files.base import ContentFile
    from storages.backends.s3 import S3Storage

    config = Config(connect_timeout=S3_TIMEOUT, read_timeout=S3_TIMEOUT, retries={"max_attempts": 1})
    storage = S3Storage(**options, client_config=config)
    name = storage.save(f".setup-write-test-{secrets.token_hex(8)}", ContentFile(b"ok"))
    storage.delete(name)


def _s3_failure(error: BaseException) -> tuple[str | None, str]:
    """The field and the message for a failed S3 probe, by the class (and the S3 code) of the error.

    botocore is an optional extra: its errors are told apart by class name, never by importing it.
    """
    if isinstance(error, ImportError):
        return "files_backend", gettext(
            "O suporte a S3 não está instalado nesta instância (extra s3: django-storages e boto3). Instale-o ou use"
            " uma pasta neste servidor."
        )
    names = {kind.__name__ for cause in _causes(error) for kind in type(cause).__mro__}
    code = str(getattr(error, "response", {}).get("Error", {}).get("Code", ""))
    if names & {"NoCredentialsError", "PartialCredentialsError"}:
        return None, gettext(
            "Não há credenciais do S3 no ambiente. Defina AWS_ACCESS_KEY_ID e AWS_SECRET_ACCESS_KEY (ou um papel"
            " IAM) nos serviços web e worker."
        )
    if code in {"NoSuchBucket", "404"}:
        return "files_s3_bucket", gettext("O bucket não existe. Confira o nome e a região.")
    if code in {"AccessDenied", "403", "AllAccessDisabled"}:
        return "files_s3_bucket", gettext(
            "Acesso negado ao bucket. As credenciais do ambiente precisam poder gravar e apagar objetos nele."
        )
    if code in {"InvalidAccessKeyId", "SignatureDoesNotMatch"}:
        return None, gettext("O S3 recusou as credenciais do ambiente (%(code)s). Confira a chave e o segredo.") % {
            "code": code
        }
    if code in {"AuthorizationHeaderMalformed", "PermanentRedirect", "IllegalLocationConstraintException"}:
        return "files_s3_region", gettext("O bucket fica em outra região. Confira a região.")
    if names & {"EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError", "ConnectionClosedError"}:
        return "files_s3_endpoint", gettext(
            "O serviço S3 não respondeu. Confira o endpoint (com https://) e se esta rede o alcança."
        )
    if names & {"NoRegionError", "InvalidRegionError"}:
        return "files_s3_region", gettext("Região inválida. Use o código da região, como sa-east-1.")
    if isinstance(error, ValueError) and not code:  # botocore refuses a malformed endpoint URL
        return "files_s3_endpoint", gettext("Endpoint inválido. Use o endereço completo, com https://.")
    detail = code or type(error).__name__
    return None, gettext("O teste de gravação no S3 falhou (%(detail)s).") % {"detail": detail}
