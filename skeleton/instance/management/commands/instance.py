"""``manage.py instance status|show|set|unset|import-env|export-env|export-template|rotate-key|setup-token``.

(#143, #342, #466, #673.) Secrets are written encrypted, read back only by the settings, and never
printed: ``show`` masks them and every subcommand reports keys and origins, not values. In cluster
mode (#673) the subcommands that write configuration refuse; ``export-env`` moves a standalone
instance's configuration to a private environment file for the nodes of a cluster.
"""

import os
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from skeleton.common.logging import security_event
from skeleton.instance import crypto
from skeleton.instance.resolve import (
    instance_mode,
    instance_paths,
    is_replicated,
    missing_for_setup,
    resolve_instance_settings,
)
from skeleton.instance.schema import BOOTSTRAP_ENV, CATALOG, spec_for
from skeleton.instance.store import InstanceStore
from skeleton.instance.writer import (
    InstanceClusterMode,
    InstanceReplicatedSetup,
    export_environment,
    refuse_in_cluster,
    write_replicated,
    write_setting,
)

MASK = "****** (definido)"
# With a copy on every node (#1528), a change waits for the rolling restart that applies it.
APPLY_HINT = "Aplique nos nós em Plataforma > Configuração, ou com o comando cluster restart do agente."
# Write configuration: refused in cluster mode, where the environment is the only source (#673).
WRITING = {"set", "unset", "import-env", "rotate-key", "setup-token"}


class Command(BaseCommand):
    help = "Inspect and change the instance configuration stored in its own SQLite (secrets encrypted)."

    def add_arguments(self, parser):
        actions = parser.add_subparsers(dest="action", required=True)
        actions.add_parser("status", help="Paths, schema version and keys still missing for the setup.")
        actions.add_parser("show", help="Every catalog key with its effective origin; secrets masked.")
        put = actions.add_parser("set", help="Store a catalog key (validated; secrets encrypted).")
        put.add_argument("key", help="Catalog key or its environment variable name.")
        put.add_argument("value", nargs="?", help="Omit with --stdin to keep the value out of the shell history.")
        put.add_argument("--stdin", action="store_true", help="Read the value from standard input.")
        unset = actions.add_parser("unset", help="Remove a stored key (the default or the environment applies).")
        unset.add_argument("key")
        unset.add_argument(
            "--force", action="store_true", help="Remove even a key the instance needs to start (recovery only)."
        )
        imported = actions.add_parser("import-env", help="Store the catalog keys present in the current environment.")
        imported.add_argument("--keep-existing", action="store_true", help="Do not replace keys already stored.")
        actions.add_parser("export-template", help="Print a commented .env template with no values.")
        exported = actions.add_parser(
            "export-env", help="Write every effective value, secrets decrypted, to a new private file (cluster, #673)."
        )
        exported.add_argument("--output", required=True, help="New file (created 0600, never overwritten).")
        rotate = actions.add_parser("rotate-key", help="Generate a new master key and re-encrypt every stored secret.")
        rotate.add_argument("--drop-old", action="store_true", help="Remove the previous keys from the key file.")
        actions.add_parser("setup-token", help="Issue a new single-use setup token, replacing any open one.")

    def handle(self, *args, **options):
        database, key = instance_paths(settings.BASE_DIR)
        store = InstanceStore(database)
        handler = getattr(self, "_" + options["action"].replace("-", "_"))
        try:
            if options["action"] in WRITING:
                refuse_in_cluster()
            handler(store, key, options)
        except (InstanceClusterMode, InstanceReplicatedSetup) as exc:
            raise CommandError(str(exc)) from None
        except (crypto.InstanceKeyError, InvalidToken, KeyError, ValueError) as exc:
            raise CommandError(str(exc.args[0] if exc.args else exc)) from None

    # ----------------------------------------------------------------- subcommands

    def _status(self, store, key, options):
        self.stdout.write(f"Modo: {instance_mode()}")
        if is_replicated():
            self.stdout.write(f"Revisão da cópia deste nó: {store.replica_revision()}")
        self.stdout.write(f"SQLite da instância: {store.path} ({'existe' if store.exists() else 'ausente'})")
        self.stdout.write(f"Chave mestra: {key} ({'existe' if key.is_file() else 'ausente'})")
        self.stdout.write(f"Versão do schema: {store.schema_version() or '-'}")
        self.stdout.write(f"Chaves gravadas: {len(store.settings())} de {len(CATALOG)}")
        missing = missing_for_setup(settings.BASE_DIR)
        self.stdout.write("Faltam para o setup: " + (", ".join(missing) if missing else "nenhuma"))

    def _show(self, store, key, options):
        for item in resolve_instance_settings(settings.BASE_DIR):
            if item.origin == "default":
                shown = "(padrão)"
            elif item.secret:
                shown = MASK
            else:
                shown = item.value
            self.stdout.write(f"{item.key} [{item.env}] = {shown}  <{item.origin}>")

    def _set(self, store, key, options):
        spec = spec_for(options["key"])
        if options["stdin"] == (options["value"] is not None):
            raise CommandError("Informe o valor como argumento ou com --stdin, não os dois.")
        raw = sys.stdin.readline().rstrip("\r\n") if options["stdin"] else options["value"]
        write_setting(settings.BASE_DIR, spec.key, raw, source="cli:set")
        if is_replicated():
            self.stdout.write(self.style.SUCCESS(f"{spec.key} gravada. {APPLY_HINT}"))
            return
        overridden = " (o ambiente ainda vence: " + spec.env + ")" if spec.env in os.environ else ""
        self.stdout.write(self.style.SUCCESS(f"{spec.key} gravada{overridden}."))

    def _unset(self, store, key, options):
        from skeleton.instance.writer import REQUIRED_KEY_MESSAGE, can_clear, clear_setting

        spec = spec_for(options["key"])
        if not options["force"] and not can_clear(spec):
            raise CommandError(REQUIRED_KEY_MESSAGE + " Use --force para remover assim mesmo.")
        if is_replicated():
            clear_setting(settings.BASE_DIR, spec.key, source="cli:unset")
            self.stdout.write(f"{spec.key} removida. {APPLY_HINT}")
            return
        removed = store.delete(spec.key, source="cli:unset")
        self.stdout.write(f"{spec.key} {'removida' if removed else 'não estava gravada'}.")

    def _import_env(self, store, key, options):
        stored = store.settings()
        if is_replicated():
            # One revision with every key, so one ``cluster restart`` applies them together (#1528).
            changes = {
                spec.key: os.environ[spec.env]
                for spec in CATALOG.values()
                if spec.env in os.environ and not (options["keep_existing"] and spec.key in stored)
            }
            if changes:
                write_replicated(settings.BASE_DIR, changes, source="cli:import-env")
            self.stdout.write(
                self.style.SUCCESS(
                    f"Importadas: {', '.join(changes)}. {APPLY_HINT}" if changes else "Importadas: nenhuma."
                )
            )
            return
        imported = []
        for spec in CATALOG.values():
            if spec.env not in os.environ or (options["keep_existing"] and spec.key in stored):
                continue
            try:
                write_setting(settings.BASE_DIR, spec.key, os.environ[spec.env], source="cli:import-env")
            except ValueError as exc:
                raise CommandError(f"{spec.env}: {exc}") from None
            imported.append(spec.key)
        self.stdout.write(self.style.SUCCESS("Importadas: " + (", ".join(imported) if imported else "nenhuma") + "."))

    def _rotate_key(self, store, key, options):
        """Two steps (#342), which the agents take on every node by themselves with several nodes (#1531): add a new first key and re-encrypt; later, ``--drop-old`` forgets the others."""
        if is_replicated():
            from skeleton.instance.writer import agent_client

            if options["drop_old"]:
                raise CommandError("Com vários nós, a chave antiga sai sozinha quando todos usam a nova.")
            agent_client().rotate_instance_key(actor_id="cli:rotate-key")
            self.stdout.write(self.style.SUCCESS("A chave nova está sendo entregue aos nós."))
            self.stdout.write("Acompanhe em Plataforma > Configuração e faça backup do arquivo de chave ao terminar.")
            return
        if not key.is_file():
            raise CommandError("Não há chave mestra para rotacionar.")
        old = crypto.read_keys(key)
        if options["drop_old"]:
            # Every secret must already be under the first key; checked before the file changes.
            current = MultiFernet([Fernet(old[0])])
            for value, secret in store.settings().values():
                if secret:
                    try:
                        current.decrypt(value.encode())
                    except InvalidToken:
                        raise CommandError(
                            "Ainda há segredos cifrados com uma chave antiga; rode rotate-key sem --drop-old primeiro."
                        ) from None
            crypto.write_keys(key, old[:1])
            self.stdout.write(self.style.SUCCESS("Chaves antigas removidas do arquivo."))
            return
        new = Fernet.generate_key()
        crypto.write_keys(key, [new, *old])  # 1) The file knows both keys: every reader keeps working.
        keyring = MultiFernet([Fernet(item) for item in (new, *old)])
        count = store.reencrypt_secrets(
            lambda token: keyring.rotate(token.encode()).decode(), source="cli:rotate-key"
        )  # 2) Every secret under the new key, in one SQLite transaction.
        self.stdout.write(self.style.SUCCESS(f"Chave mestra rotacionada; {count} segredos recifrados."))
        self.stdout.write(
            "Faça backup do novo arquivo de chave, reinicie a instância e depois rode: instance rotate-key --drop-old"
        )

    def _setup_token(self, store, key, options):
        """A new first-access token when the session or the token was lost (#466); prints it once."""
        if is_replicated():
            raise InstanceReplicatedSetup
        from skeleton.setup.mode import setup_completed
        from skeleton.setup.tokens import issue_token

        if store.exists() and setup_completed(store):
            raise CommandError("O setup já foi concluído; não há token a emitir.")
        issue_token(store, force=True, stream=self.stdout)

    def _export_env(self, store, key, options):
        if options["output"] == "-":
            raise CommandError("export_requires_file: o arquivo leva segredos; informe um caminho, não o terminal.")
        names = export_environment(settings.BASE_DIR, Path(options["output"]), source="cli:export-env")
        security_event("instance.exported", reason_code=f"keys:{len(names)}", source="cli:export-env")
        self.stdout.write(self.style.SUCCESS(f"{len(names)} chaves exportadas para {options['output']} (0600)."))
        self.stdout.write("Guarde o arquivo no cofre de segredos e apague esta cópia depois de distribuí-lo.")

    def _export_template(self, store, key, options):
        self.stdout.write("# Variáveis de bootstrap (somente no ambiente):")
        for name in BOOTSTRAP_ENV:
            self.stdout.write(f"# {name}=")
        self.stdout.write("")
        self.stdout.write("# Sobrescritas opcionais; sem elas vale o SQLite da instância (`manage.py instance show`).")
        for spec in CATALOG.values():
            marker = " (segredo)" if spec.secret else ""
            self.stdout.write(f"# {spec.description}{marker}")
            self.stdout.write(f"# {spec.env}=")
