from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext_lazy

if TYPE_CHECKING:
    from django_stubs_ext import StrOrPromise


@dataclass(frozen=True)
class AttachmentPolicy:
    """Opt-in to attachments on a table: size limit and allowed MIME types (checked by content).

    ``external_reader(record, user) -> bool`` (#534), declared in code, lets an external person
    download the attachments of a record from the portal when it answers true; without it, no
    attachment of the table ever leaves through the portal.

    ``image_fields`` (#1372) are the formatted text fields whose Markdown may cite images of the
    record (the ``image`` feature); ``image_types`` the raster types they accept, proven by the
    content (PNG, JPEG and WebP by default; GIF only when listed; SVG never). The images share
    ``max_bytes``, the quota and the antivirus of the attachments, but never ``types``.
    """

    max_bytes: int
    types: tuple[str, ...]
    external_reader: Callable[[Any, Any], bool] | None = None
    image_fields: tuple[str, ...] = ()
    image_types: tuple[str, ...] = ("image/png", "image/jpeg", "image/webp")

    def __post_init__(self):
        from skeleton.files.image_metadata import IMAGE_TYPES

        if isinstance(self.image_fields, str) or isinstance(self.image_types, str):
            raise ValueError("AttachmentPolicy image_fields and image_types are sequences of names.")
        object.__setattr__(self, "image_fields", tuple(self.image_fields))
        object.__setattr__(self, "image_types", tuple(self.image_types))
        if len(set(self.image_fields)) != len(self.image_fields):
            raise ValueError("AttachmentPolicy image_fields repeat a field.")
        unknown = set(self.image_types) - set(IMAGE_TYPES)
        if unknown or (self.image_fields and not self.image_types):
            raise ValueError("AttachmentPolicy image_types accept only PNG, JPEG, WebP and GIF.")


@dataclass(frozen=True)
class CommentPolicy:
    """Opt-in to comments on a table (#187): whoever reads a record reads and writes its comments."""

    enabled: bool = True


@dataclass(frozen=True)
class DocumentPolicy:
    """Opt-in to printable documents on a table (#1186): issue a PDF from a record of it.

    ``fields`` are the placeholders of the body this table offers (``{campo}``), besides the fixed
    ones of every document; ``values(record) -> {field: value}``, declared in code, fills them from
    the record when a person issues on its page (an app may also pass them through the service
    API). ``templates`` limits the template codes offered (``None``: every active template, plus
    the models of the table's app). Issuing needs ``read`` and ``issue_action`` on the record
    (``update`` by default); reading and downloading need ``read``.

    ``markdown_fields`` (#1391) are the names of ``fields`` whose value is Markdown of the dialect,
    such as a formatted text field of the record with its images. Alone on a line of the body
    (``{descricao}``) such a placeholder prints the formatted text, images included; anywhere else
    it is escaped text like the others. The images must be of the record the document is issued from.

    ``external_reader(record, user) -> bool`` (#1445), declared in code, lets an external person
    download in the portal the available documents of a record when it answers true, decided from
    the live target on every request, like ``AttachmentPolicy.external_reader``; without it, no
    document of the table ever leaves through the portal.
    """

    fields: tuple[str, ...] = ()
    values: Callable[[Any], Any] | None = None
    templates: tuple[str, ...] | None = None
    issue_action: str = "update"
    markdown_fields: tuple[str, ...] = ()
    external_reader: Callable[[Any, Any], bool] | None = None

    def __post_init__(self):
        import re

        from skeleton.documents.fields import BODY_FIXED, PAGE

        if isinstance(self.fields, str) or not all(isinstance(name, str) for name in self.fields):
            raise TypeError("DocumentPolicy.fields must be a tuple of placeholder names.")
        object.__setattr__(self, "fields", tuple(self.fields))
        for name in self.fields:
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name) or name in BODY_FIXED or name in PAGE:
                raise ValueError(f"DocumentPolicy field {name!r} is not a free placeholder name.")
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("DocumentPolicy.fields has a repeated name.")
        if self.templates is not None:
            if isinstance(self.templates, str):
                raise TypeError("DocumentPolicy.templates must be a tuple of template codes.")
            object.__setattr__(self, "templates", tuple(self.templates))
        if self.issue_action not in ("read", "create", "update"):
            raise ValueError("DocumentPolicy.issue_action is read, create or update.")
        if self.values is not None and not callable(self.values):
            raise TypeError("DocumentPolicy.values must be callable.")
        if self.external_reader is not None and not callable(self.external_reader):
            raise TypeError("DocumentPolicy.external_reader must be callable.")
        if isinstance(self.markdown_fields, str) or not all(isinstance(name, str) for name in self.markdown_fields):
            raise TypeError("DocumentPolicy.markdown_fields must be a tuple of placeholder names.")
        object.__setattr__(self, "markdown_fields", tuple(self.markdown_fields))
        unknown = sorted(set(self.markdown_fields) - set(self.fields))
        if unknown:
            raise ValueError(f"DocumentPolicy.markdown_fields names fields it does not offer: {unknown}.")


@dataclass(frozen=True)
class GlobalSearchPolicy:
    """Opt-in to the global search (#581): the table's search_fields are searched by every surface.

    ``order`` sorts the groups of results (lower first; ties by table label). Whoever reads a
    record finds it; the policy never widens what ``authorized_queryset`` returns.
    """

    order: int = 100


@dataclass(frozen=True)
class SealPolicy:
    """What the seal of a SealableMixin table also freezes (#527, #529).

    ``attachments="frozen"`` (default): no upload, removal or restoration of an attachment after the
    seal, and the live attachments enter the seal digest; ``"open"`` leaves them free and outside it.
    ``comments="open"`` (default) keeps commenting; ``"frozen"``: no new comment, edit or deletion.
    """

    attachments: str = "frozen"
    comments: str = "open"

    def __post_init__(self):
        if self.attachments not in ("frozen", "open") or self.comments not in ("frozen", "open"):
            raise ValueError("SealPolicy values are 'frozen' or 'open'.")


@dataclass(frozen=True)
class TableSpec:
    model: type
    description: "StrOrPromise"  # Translated lazily.
    label: "StrOrPromise | None" = None
    scope: str = "organization"
    read_fields: tuple = ()
    write_fields: tuple = ()
    sensitive_fields: tuple = ()
    expose_api: bool = False
    attachments: AttachmentPolicy | None = None
    comments: CommentPolicy | None = None
    # Printable documents issued from records of the table (#1186).
    documents: DocumentPolicy | None = None
    # Sealable tables (#527): required for a SealableMixin model, refused for any other (E040).
    seal: SealPolicy | None = None
    # Derived table (#561): the foreign key to the record that decides access to this one. Only an
    # unexposed OrganizationRecord declares it; the chain ends at an exposed SecuredRecord (E042).
    access_parent: str | None = None
    # ((field, sequence key), ...): filled by the generic creation, never written by clients (#156).
    sequence_fields: tuple = ()
    # Text columns of the full-text search (#180): read_fields, text, never sensitive; the table's
    # migration installs the index with InstallSearchIndex.
    search_fields: tuple = ()
    # Personal data (#189): still readable through read_fields, but redacted by the audit
    # triggers, so the audit names the person only by sysid. Frozen with the infrastructure.
    personal_fields: tuple = ()
    # Opt-in to the global search (#581): needs expose_api, search_fields and a title field (E044).
    global_search: GlobalSearchPolicy | None = None
    # Container without administrative read shortcut (#1083): when False, ``organization_admin``
    # does not bypass visibility/grants to read rows of this table or of tables derived from it.
    # Access management (``manage_access`` / ``access.manage``) remains with the administrator.
    admin_reads: bool = True

    def __post_init__(self):
        """Field lists are tuples of names: a bare string or a non-string item is refused at once (#310)."""
        for name in ("read_fields", "write_fields", "sensitive_fields"):
            value = getattr(self, name)
            if isinstance(value, str) or not all(isinstance(item, str) for item in value):
                raise TypeError(f"TableSpec.{name} must be a tuple of field names (got {value!r}).")
            object.__setattr__(self, name, tuple(value))
        if isinstance(self.sequence_fields, str):
            raise TypeError("TableSpec.sequence_fields must be a tuple of (field, sequence key) pairs.")
        # Items are validated by the sequence check, which reports them with the model's label.
        object.__setattr__(self, "sequence_fields", tuple(self.sequence_fields))
        if type(self.admin_reads) is not bool:
            raise TypeError(f"TableSpec.admin_reads must be a bool (got {self.admin_reads!r}).")


_registry = {}


def register(spec):
    key = spec.model._meta.label_lower
    if key in _registry and _registry[key] != spec:
        raise ValueError(f"Duplicate table specification: {key}")
    _registry[key] = spec
    return spec


def get_spec(key):
    return _registry[key]


def all_specs():
    return tuple(_registry[key] for key in sorted(_registry))


def register_core_specs():
    """Explicit core inventory; an undeclared new model fails system checks."""
    from django.apps import apps

    definitions = {
        "sk_accounts.user": (
            gettext_lazy("Usuários"),
            gettext_lazy("Identidade global, credenciais locais e estado de acesso à plataforma."),
            "global",
            ("password",),
        ),
        "sk_accounts.userprofile": (
            gettext_lazy("Perfis de usuários"),
            gettext_lazy("Preferências e apresentação pessoal da identidade, sem regras de negócio."),
            "global",
            (),
        ),
        "sk_accounts.identityprovider": (
            "Provedores de identidade",
            "Provedores OIDC, SAML e LDAP de cada organização, cadastrados pela plataforma; segredos cifrados.",
            "global",
            ("secret", "private_key"),
        ),
        "sk_accounts.platformroleassignment": (
            "Papéis de plataforma",
            "Auditor e operador de releases: papéis limitados de plataforma, concedidos pelo administrador.",
            "global",
            (),
        ),
        "sk_accounts.nativeclient": (
            "Clientes nativos",
            "Aplicativos nativos registrados pelo operador no provedor OIDC: redirects loopback e consentimento.",
            "global",
            (),
        ),
        "sk_accounts.erasurerequest": (
            "Pedidos de eliminação",
            "Pedido de uma pessoa para anonimizar a identidade, aprovado pela plataforma (#191).",
            "global",
            (),
        ),
        "sk_tenancy.organization": (
            gettext_lazy("Organizações"),
            gettext_lazy("Fronteira de isolamento organizacional e estado de disponibilidade."),
            "global",
            (),
        ),
        "sk_tenancy.membership": (
            gettext_lazy("Membros"),
            gettext_lazy("Vínculo de uma identidade a uma organização; sua remoção revoga acesso local."),
            "organization",
            (),
        ),
        "sk_tenancy.invitation": (
            gettext_lazy("Convites"),
            gettext_lazy("Admissão de uso único, vinculada ao email, à organização e ao papel."),
            "organization",
            ("token_digest",),
        ),
        "sk_tenancy.organizationsettings": (
            gettext_lazy("Configurações da organização"),
            gettext_lazy("Nome de exibição, idioma e fuso padrão e marca da organização, editados pelo administrador."),
            "organization",
            ("logo_key", "icon_key"),
        ),
        "sk_tenancy.externalaccesspolicy": (
            gettext_lazy("Política do portal externo"),
            gettext_lazy("Se a organização abre o portal a pessoas externas; sem linha, desligado."),
            "organization",
            (),
        ),
        "sk_tenancy.externalaccess": (
            gettext_lazy("Acessos externos"),
            gettext_lazy("Pessoa que acessa o portal da organização sem ser membro; não conta como assento."),
            "organization",
            (),
        ),
        "sk_tenancy.externalsignuppolicy": (
            gettext_lazy("Inscrição no portal externo"),
            gettext_lazy("Se uma app abre a inscrição de pessoas externas no portal; sem linha, desligada."),
            "organization",
            (),
        ),
        "sk_tenancy.externalsignup": (
            gettext_lazy("Inscrições no portal externo"),
            gettext_lazy("Pessoa admitida no portal pela inscrição de uma app, sem os dados que ela informou."),
            "organization",
            (),
        ),
        "sk_tenancy.externalinvitation": (
            gettext_lazy("Convites do portal externo"),
            gettext_lazy("Convite de uma pessoa externa ao portal, emitido para um registro de uma app."),
            "organization",
            ("token_digest", "code_digest"),
        ),
        "sk_tenancy.organizationadmissionpolicy": (
            "Política de admissão",
            "Como pessoas de fora pedem para entrar na organização; sem linha, tudo desligado.",
            "organization",
            (),
        ),
        "sk_tenancy.organizationdirectoryentry": (
            "Diretório de organizações",
            "Índice global de quem aparece em /join/ e aceita pedidos, espelhado da política de admissão.",
            "global",
            (),
        ),
        "sk_tenancy.joinlink": (
            "Links de ingresso",
            "Links multiuso revogáveis; só o resumo SHA-256 do token é guardado.",
            "organization",
            ("token_digest",),
        ),
        "sk_tenancy.verifieddomain": (
            "Domínios verificados",
            "Domínios de email que a organização prova controlar por DNS; admitem quem confirma email do domínio.",
            "organization",
            (),
        ),
        "sk_tenancy.domainclaim": (
            "Posse de domínios",
            "Índice global de qual organização verificou cada domínio, lido antes de haver tenant.",
            "global",
            (),
        ),
        "sk_tenancy.organizationsite": (
            "Endereços de organizações",
            "Índice global das organizações com endereço próprio ligado e da marca que o administrador publicou.",
            "global",
            ("logo_key", "icon_key"),
        ),
        "sk_tenancy.organizationsettinglock": (
            "Travas de configuração",
            "Configuração de uma organização fixada pela plataforma, com o valor e o motivo; a organização não a muda.",
            "global",
            (),
        ),
        "sk_tenancy.organizationprovisioningrule": (
            "Política das organizações novas",
            "Valor inicial, travado ou exigido na criação, que a plataforma define para toda organização nova.",
            "global",
            (),
        ),
        "sk_tenancy.organizationsignup": (
            "Cadastros de organizações",
            "Organização criada pela própria pessoa no cadastro, com o pacote escolhido; base do teto por pessoa.",
            "global",
            (),
        ),
        "sk_tenancy.organizationpage": (
            gettext_lazy("Páginas da organização"),
            gettext_lazy(
                "Página pública e início interno da organização, em blocos de texto, editados pelo administrador."
            ),
            "organization",
            (),
        ),
        "sk_tenancy.organizationsitepage": (
            gettext_lazy("Páginas públicas de organizações"),
            gettext_lazy("Índice global da página pública publicada de cada organização com endereço próprio ligado."),
            "global",
            (),
        ),
        "sk_tenancy.sitedomain": (
            "Domínios próprios",
            "Domínios que a organização prova controlar por DNS para servir o seu endereço próprio.",
            "organization",
            (),
        ),
        "sk_tenancy.sitedomainclaim": (
            "Posse de domínios próprios",
            "Índice global de qual organização comprovou cada domínio próprio, lido pela validação do host.",
            "global",
            (),
        ),
        "sk_tenancy.identityprovideradmission": (
            "Admissão por provedor de identidade",
            "Regras da organização para o seu provedor: JIT, aprovação, papel padrão e domínios permitidos.",
            "organization",
            (),
        ),
        "sk_tenancy.joinrequest": (
            "Solicitações de ingresso",
            "Pedido de uma pessoa para entrar; a aprovação cria o vínculo com o papel indicado.",
            "organization",
            (),
        ),
        "sk_access.role": (
            gettext_lazy("Papéis"),
            gettext_lazy("Perfis empresariais que agregam permissões positivas de tabelas."),
            "organization",
            (),
        ),
        "sk_access.memberrole": (
            gettext_lazy("Papéis de membros"),
            gettext_lazy("Atribuição direta e revogável de um papel a um membro."),
            "organization",
            (),
        ),
        "sk_access.accessgroup": (
            gettext_lazy("Grupos"),
            gettext_lazy("Agrupamento empresarial usado para visibilidade e atribuição de papéis."),
            "organization",
            (),
        ),
        "sk_access.groupmember": (
            gettext_lazy("Membros de grupos"),
            gettext_lazy("Associação revogável de um membro a um grupo da mesma organização."),
            "organization",
            (),
        ),
        "sk_access.grouprole": (
            gettext_lazy("Papéis de grupos"),
            gettext_lazy("Papéis herdados pelos membros ativos de um grupo."),
            "organization",
            (),
        ),
        "sk_access.tablepermission": (
            gettext_lazy("Permissões de tabelas"),
            gettext_lazy("Concessão positiva de uma ação de tabela a um papel; ausência significa negação."),
            "organization",
            (),
        ),
        "sk_access.recordgrant": (
            gettext_lazy("Concessões de registros"),
            gettext_lazy("Compartilhamento explícito de leitura, edição ou remoção de um registro com um sujeito."),
            "organization",
            (),
        ),
        "sk_system.tabledefinition": (
            gettext_lazy("Catálogo de tabelas"),
            gettext_lazy("Inventário físico classificado, finalidade e contrato de segurança de cada tabela."),
            "global",
            (),
        ),
        "sk_system.fielddefinition": (
            gettext_lazy("Catálogo de campos"),
            gettext_lazy("Inventário físico de colunas, tipos, relações e sensibilidade de cada tabela."),
            "global",
            (),
        ),
        "sk_system.appsecret": (
            gettext_lazy("Segredos de apps"),
            gettext_lazy("Token ou segredo que a organização grava para uma app; cifrado, só de escrita (#1202)."),
            "organization",
            ("value",),
        ),
        "sk_system.instanceappsecret": (
            gettext_lazy("Segredos de apps da instância"),
            gettext_lazy(
                "Segredo que a plataforma grava para uma app, comum a todas as organizações; cifrado, só de escrita (#1208)."
            ),
            "global",
            ("value",),
        ),
        "sk_system.appinstallation": (
            gettext_lazy("Apps organizacionais"),
            gettext_lazy("Ativação e configuração declarada de extensões por organização."),
            "organization",
            ("configuration",),
        ),
        "sk_system.suiteconfiguration": (
            gettext_lazy("Configuração de suítes"),
            gettext_lazy("Configuração comum de uma suíte instalada, por organização, lida pelos membros."),
            "organization",
            ("configuration",),
        ),
        "sk_system.appavailability": (
            gettext_lazy("Disponibilidade de apps"),
            gettext_lazy("Portão da plataforma: app disponível para todas as organizações ou só para as selecionadas."),
            "global",
            (),
        ),
        "sk_system.apporganizationgrant": (
            gettext_lazy("Concessões de apps"),
            gettext_lazy("Organização admitida pela plataforma a uma app em modo selecionado."),
            "global",
            (),
        ),
        "sk_system.organizationlimitoverride": (
            gettext_lazy("Ajustes de limites"),
            gettext_lazy("Bônus ou limite fixo de uma métrica numa organização, definido pela plataforma com motivo."),
            "global",
            (),
        ),
        "sk_system.instanceidentity": (
            gettext_lazy("Identidade da instância"),
            gettext_lazy("Identificador estável desta base, com nome e finalidade, usado pela API de gestão."),
            "global",
            (),
        ),
        "sk_system.appbundle": (
            gettext_lazy("Pacotes"),
            gettext_lazy("Pacote base ou add-on do produto: apps, usuários e MB incluídos, definidos pela plataforma."),
            "global",
            (),
        ),
        "sk_system.organizationbundle": (
            gettext_lazy("Pacote base das organizações"),
            gettext_lazy("O pacote base (nível) de cada organização, com a troca agendada, se houver."),
            "global",
            (),
        ),
        "sk_system.organizationaddon": (
            gettext_lazy("Add-ons das organizações"),
            gettext_lazy("Os add-ons contratados por cada organização, com a saída agendada, se houver."),
            "global",
            (),
        ),
        "sk_system.componentinstallation": (
            gettext_lazy("Componentes instalados"),
            gettext_lazy("Versão e procedência global do release confirmado."),
            "global",
            (),
        ),
        "sk_system.deploymentoperation": (
            gettext_lazy("Operações de deployment"),
            gettext_lazy("Plano aprovado e resultado auditado de instalação, atualização e desinstalação."),
            "global",
            ("plan", "result"),
        ),
        "sk_system.nativeclientrelease": (
            "Releases de clientes nativos",
            "Feeds verificados (Ed25519 e SHA-256) de cada cliente nativo, por canal e sistema; bytes no storage.",
            "global",
            (),
        ),
        "sk_system.nativeclientchannel": (
            "Canais de clientes nativos",
            "Versão mínima exigida de cada canal de um cliente nativo, definida pelo operador de releases.",
            "global",
            (),
        ),
        "sk_system.nativeclientsync": (
            "Sincronizações de clientes nativos",
            "Resultado de cada feed sincronizado: publicado, recusado (código) ou falha da fonte.",
            "global",
            (),
        ),
        "sk_system.helpscope": (
            gettext_lazy("Escopo da Ajuda"),
            gettext_lazy(
                "Apps efetivas e administração de cada membro numa organização, só rótulos de apps; lida pela própria pessoa."
            ),
            "organization",
            (),
        ),
        "sk_system.recentaccess": (
            gettext_lazy("Acessos recentes"),
            gettext_lazy(
                "Identificadores e horários dos registros abertos recentemente por cada pessoa na organização; sem rótulo, detalhe nem URL."
            ),
            "organization",
            (),
        ),
        "sk_jobs.job": (
            gettext_lazy("Jobs"),
            gettext_lazy("Fila de trabalho em segundo plano; payload só com identificadores, sem dados de negócio."),
            "global",
            (),
        ),
        "sk_insights.organizationsnapshot": (
            gettext_lazy("Resumo das organizações"),
            gettext_lazy("Números de gestão de cada organização (membros, apps, armazenamento, cobrança), por hora."),
            "global",
            (),
        ),
        "sk_insights.instancemetric": (
            gettext_lazy("Métricas da instância"),
            gettext_lazy("Valor diário de cada métrica de gestão da instância, por moeda; retenção declarada."),
            "global",
            (),
        ),
        "sk_support.supportticketindex": (
            gettext_lazy("Índice de chamados da plataforma"),
            gettext_lazy("Código, título, status e vez de cada chamado dirigido à plataforma; sem texto nem pessoas."),
            "global",
            (),
        ),
        "sk_integrations.remoteinstanceconnection": (
            gettext_lazy("Conexões com instâncias remotas"),
            gettext_lazy("API de gestão de outra instância lida pela central; o token é cifrado e nunca exibido."),
            "global",
            ("token",),
        ),
        "sk_jobs.workerheartbeat": (
            "Workers",
            gettext_lazy("Último sinal de vida de cada worker; leases de um worker silencioso expiram."),
            "global",
            (),
        ),
        "sk_events.domainevent": (
            gettext_lazy("Eventos de domínio"),
            gettext_lazy("Outbox de eventos publicados na transação da escrita; só campos declarados e não sensíveis."),
            "organization",
            (),
        ),
        "sk_notifications.notification": (
            gettext_lazy("Notificações"),
            gettext_lazy("Fato notificado, alvo e especificação dos destinatários; snapshot só com campos declarados."),
            "organization",
            (),
        ),
        "sk_notifications.notificationrecipient": (
            gettext_lazy("Notificações por pessoa"),
            gettext_lazy("Cópia da notificação de cada pessoa, com lida, arquivada e contagem agrupada."),
            "organization",
            (),
        ),
        "sk_notifications.usernotificationpreference": (
            gettext_lazy("Preferências de notificação"),
            gettext_lazy(
                "Modo de cada canal (in-app, email, push) por tipo de notificação, escolhido pela própria pessoa."
            ),
            "global",
            (),
        ),
        "sk_notifications.instancenotificationsetting": (
            gettext_lazy("Avisos da instância"),
            gettext_lazy("Escolha da plataforma para cada tipo de notificação: ligado e canais padrão."),
            "global",
            (),
        ),
        "sk_notifications.instancenotificationtext": (
            gettext_lazy("Textos dos avisos da instância"),
            gettext_lazy("Título e corpo de um tipo de notificação num idioma, escritos pela plataforma."),
            "global",
            (),
        ),
        "sk_notifications.organizationnotificationsetting": (
            gettext_lazy("Avisos da organização"),
            gettext_lazy("Escolha da organização para cada tipo de notificação não obrigatório: ligado ou não."),
            "organization",
            (),
        ),
        "sk_notifications.organizationnotificationtext": (
            gettext_lazy("Textos dos avisos da organização"),
            gettext_lazy("Título e corpo de um tipo de notificação num idioma, escritos pela organização."),
            "organization",
            (),
        ),
        "sk_notifications.platformnotification": (
            gettext_lazy("Avisos da plataforma"),
            gettext_lazy("Aviso da plataforma aos seus administradores, sem organização; só números e códigos."),
            "global",
            (),
        ),
        "sk_notifications.platformnotificationrecipient": (
            gettext_lazy("Caixa da plataforma"),
            gettext_lazy("Cópia de um aviso da plataforma para cada administrador, com lida, arquivada e o email."),
            "global",
            (),
        ),
        "sk_notifications.platformannouncement": (
            gettext_lazy("Comunicados da plataforma"),
            gettext_lazy("Aviso escrito pelo administrador da plataforma às organizações; enviado, não muda."),
            "global",
            (),
        ),
        "sk_notifications.notificationdelivery": (
            gettext_lazy("Entregas de notificação"),
            gettext_lazy("Email, resumo ou push de uma notificação a uma pessoa, com tentativas e último resultado."),
            "organization",
            (),
        ),
        "sk_notifications.webpushsubscription": (
            gettext_lazy("Assinaturas de push"),
            gettext_lazy("Assinatura de web push de um navegador da pessoa; endpoint e chaves cifrados."),
            "global",
            ("endpoint", "endpoint_digest", "p256dh", "auth_secret"),
        ),
        "sk_files.attachment": (
            gettext_lazy("Anexos"),
            gettext_lazy("Metadados de arquivos anexados a registros; os bytes ficam no armazenamento privado."),
            "organization",
            ("storage_key",),
        ),
        "sk_files.storageusage": (
            gettext_lazy("Uso de armazenamento"),
            gettext_lazy("Bytes dos anexos vivos de cada organização, contador da cota sob lock."),
            "organization",
            (),
        ),
        "sk_files.storagequota": (
            gettext_lazy("Cotas de armazenamento"),
            gettext_lazy("Cota de anexos definida pela plataforma para uma organização; sem ela vale o padrão."),
            "global",
            (),
        ),
        "sk_files.storagelocation": (
            gettext_lazy("Locais de armazenamento"),
            gettext_lazy("Bucket S3 (ou diretório de teste) da plataforma; a chave secreta é cifrada e nunca exibida."),
            "global",
            ("access_key_id", "secret_access_key"),
        ),
        "sk_files.organizationstorage": (
            gettext_lazy("Armazenamento das organizações"),
            gettext_lazy("Local de armazenamento que guarda os arquivos de uma organização; sem ele, o da instância."),
            "global",
            (),
        ),
        "sk_integrations.webhookendpoint": (
            gettext_lazy("Webhooks"),
            gettext_lazy("URLs HTTPS que recebem eventos da organização, assinadas com segredo cifrado."),
            "organization",
            ("secret_ciphertext", "previous_secret_ciphertext"),
        ),
        "sk_integrations.apitoken": (
            gettext_lazy("Tokens de API"),
            gettext_lazy(
                "Credenciais Bearer de /api/v1/ com prefixo, escopos e validade; só o digest do segredo é guardado."
            ),
            "global",
            ("digest",),
        ),
        "sk_integrations.apitokenactivity": (
            "Uso de tokens de API",
            gettext_lazy("Último uso de cada token, gravado no máximo a cada 5 minutos; operacional, sem auditoria."),
            "global",
            (),
        ),
        "sk_integrations.webhookdelivery": (
            gettext_lazy("Entregas de webhook"),
            gettext_lazy("Corpo fixo com identificadores, tentativas e último resultado de cada evento por endpoint."),
            "organization",
            (),
        ),
        "sk_integrations.inbounddelivery": (
            gettext_lazy("Webhooks recebidos por apps"),
            gettext_lazy(
                "Chamada verificada de um provedor a uma app, uma vez por evento; corpo cifrado por pouco tempo (#1203)."
            ),
            "organization",
            ("body",),
        ),
        "sk_integrations.publiclink": (
            gettext_lazy("Links públicos de apps"),
            gettext_lazy(
                "Link de uso único para um registro de app, sem conta; só o digest do token é guardado (#1204)."
            ),
            "organization",
            ("token_digest",),
        ),
        "sk_integrations.appmail": (
            gettext_lazy("Emails de apps"),
            gettext_lazy(
                "Mensagem de uma app até o envio; endereço e conteúdo apagados ao enviar ou desistir (#1205)."
            ),
            "organization",
            (),
        ),
        "sk_integrations.webhookendpointhealth": (
            gettext_lazy("Saúde dos webhooks"),
            gettext_lazy("Falhas seguidas por endpoint; o limite desativa o endpoint."),
            "organization",
            (),
        ),
        "sk_transfer.transferjob": (
            "Exportações e importações",
            "Pedidos de exportação e importação CSV, com o arquivo no storage privado até a retenção.",
            "organization",
            ("file_key", "report_key"),
        ),
        "sk_sequences.sequencecounter": (
            gettext_lazy("Sequências"),
            gettext_lazy("Último número entregue de cada sequência declarada, por organização e período."),
            "organization",
            (),
        ),
        "sk_flows.flowdefinition": (
            gettext_lazy("Definições de fluxo"),
            gettext_lazy("Especificação congelada de uma versão de fluxo de processo na organização."),
            "organization",
            (),
        ),
        "sk_flows.flowstepassignment": (
            gettext_lazy("Responsáveis por etapa"),
            gettext_lazy("Grupos e pessoas definidos para as próximas ativações da etapa."),
            "organization",
            (),
        ),
        "sk_flows.flowdraft": (
            gettext_lazy("Rascunhos de fluxo"),
            gettext_lazy("Fluxo definido em dados pela organização, com a versão publicada (#414)."),
            "organization",
            (),
        ),
        "sk_flows.flowabsence": (
            gettext_lazy("Ausências em fluxos"),
            gettext_lazy("Período em que as tarefas de fluxo de uma pessoa vão para um substituto (#418)."),
            "organization",
            (),
        ),
        "sk_flows.flowinstance": (
            gettext_lazy("Instâncias de fluxo"),
            gettext_lazy("Execução de um fluxo sobre um registro de negócio; dados sensíveis de formulário à parte."),
            "organization",
            ("sensitive_data",),
        ),
        "sk_flows.flowsteprun": (
            gettext_lazy("Etapas de instâncias"),
            gettext_lazy("Ativação de uma etapa numa instância de fluxo, com escopo de bloco e ramo."),
            "organization",
            (),
        ),
        "sk_flows.flowtask": (
            gettext_lazy("Tarefas de fluxo"),
            gettext_lazy("Trabalho de uma pessoa ou fila numa etapa de tarefa ou de aprovação, com decisão e prazo."),
            "organization",
            ("comment",),
        ),
        "sk_flows.flowsubmission": (
            gettext_lazy("Formulários de fluxo"),
            gettext_lazy("Formulário enviado numa etapa ou transição, guardado como foi aceito."),
            "organization",
            ("sensitive_values",),
        ),
        "sk_flows.flowactivity": (
            gettext_lazy("Histórico de fluxos"),
            gettext_lazy(
                "Narrativa ordenada de uma instância: quem fez o quê e quando, só com identificadores e rótulos."
            ),
            "organization",
            ("comment",),
        ),
        "sk_comments.comment": (
            "Comentários",
            "Texto simples de uma pessoa sobre um registro; a autorização vem do registro alvo.",
            "organization",
            (),
        ),
        "sk_documents.documenttemplate": (
            gettext_lazy("Templates de documento"),
            gettext_lazy("Timbre, página e textos-padrão dos documentos em PDF da organização (#1185)."),
            "organization",
            ("logo_key", "letterhead_key"),
        ),
        "sk_documents.documenttemplateimage": (
            gettext_lazy("Imagens de template de documento"),
            gettext_lazy("Imagem do corpo, do cabeçalho ou do rodapé de um template de documento (#1392)."),
            "organization",
            ("storage_key",),
        ),
        "sk_documents.document": (
            gettext_lazy("Documentos emitidos"),
            gettext_lazy("PDF emitido a partir de um registro, selado quando fica pronto (#1186)."),
            "organization",
            ("storage_key",),
        ),
        "sk_documents.documentpreview": (
            gettext_lazy("Prévias de template"),
            gettext_lazy("PDF de amostra de um template, guardado no storage privado por um dia (#1185)."),
            "organization",
            ("file_key",),
        ),
        "sk_billing.product": (
            gettext_lazy("Produtos de cobrança"),
            gettext_lazy("O lado de cobrança de um pacote: pacote base ou add-on, um por pacote."),
            "global",
            (),
        ),
        "sk_billing.price": (
            gettext_lazy("Preços"),
            gettext_lazy(
                "Versões do preço mensal de um pacote por moeda, com usuário e MB adicionais; os termos nunca mudam."
            ),
            "global",
            (),
        ),
        "sk_billing.invoicecounter": (
            gettext_lazy("Numeração de faturas"),
            gettext_lazy("Último número de fatura de cada ano, na plataforma inteira, sob lock."),
            "global",
            (),
        ),
        "sk_billing.billingaccount": (
            gettext_lazy("Contas de cobrança"),
            gettext_lazy("Quem paga pela organização e o estado de acesso dela; dados de contato redigidos."),
            "organization",
            ("payment_method_ref",),
        ),
        "sk_billing.subscription": (
            gettext_lazy("Assinaturas"),
            gettext_lazy("Contrato recorrente da organização, com moeda, ciclo e período corrente."),
            "organization",
            (),
        ),
        "sk_billing.subscriptionitem": (
            gettext_lazy("Itens de assinatura"),
            gettext_lazy("Plano, app ou pacote de armazenamento de uma assinatura, com datas e situação."),
            "organization",
            (),
        ),
        "sk_billing.invoice": (
            gettext_lazy("Faturas"),
            gettext_lazy("Valor devido pela organização; número e valores imutáveis depois de emitida."),
            "organization",
            (),
        ),
        "sk_billing.invoiceline": (
            gettext_lazy("Linhas de fatura"),
            gettext_lazy("Item cobrado, proporcional, excedente ou desconto de uma fatura; nunca muda."),
            "organization",
            (),
        ),
        "sk_billing.payment": (
            gettext_lazy("Pagamentos"),
            gettext_lazy("Tentativa de pagamento de uma fatura por um provedor ou registrada pela plataforma."),
            "organization",
            (),
        ),
        "sk_billing.voucher": (
            gettext_lazy("Vouchers"),
            gettext_lazy("Código de desconto, ciclos grátis ou extensão de avaliação; os termos nunca mudam."),
            "global",
            (),
        ),
        "sk_billing.voucherredemption": (
            gettext_lazy("Vouchers usados"),
            gettext_lazy("Voucher usado por uma organização, com as renovações que ele ainda cobre."),
            "organization",
            (),
        ),
        "sk_billing.usagesnapshot": (
            gettext_lazy("Uso de armazenamento por dia"),
            gettext_lazy("Bytes dos anexos de uma organização num dia, com a quebra por app; operacional."),
            "organization",
            (),
        ),
        "sk_billing.usageevent": (
            gettext_lazy("Consumo de medidores"),
            gettext_lazy("Uma unidade de consumo de um medidor de uso, com a chave de idempotência; operacional."),
            "organization",
            (),
        ),
        "sk_billing.usagebalance": (
            gettext_lazy("Uso por período"),
            gettext_lazy("Quanto uma organização usou de um medidor num período de cobrança; operacional."),
            "organization",
            (),
        ),
        "sk_billing.provideraccount": (
            gettext_lazy("Contas de provedor de pagamento"),
            gettext_lazy("Credenciais da plataforma num provedor de pagamento; chave e segredo cifrados."),
            "global",
            ("api_key", "webhook_secret"),
        ),
        "sk_billing.checkoutattempt": (
            gettext_lazy("Páginas de pagamento"),
            gettext_lazy("Página hospedada de pagamento aberta para uma fatura; o link é sensível."),
            "organization",
            ("url",),
        ),
        "sk_billing.providerevent": (
            gettext_lazy("Avisos de provedores"),
            gettext_lazy("Webhook de pagamento verificado, uma vez por evento; operacional, só identificadores."),
            "global",
            (),
        ),
        "sk_appearance.instancetheme": (
            gettext_lazy("Temas da instância"),
            gettext_lazy(
                "Catálogo de temas da instância inteira: personalizados (cor, raio, fonte e CSS) e pacotes instalados."
            ),
            "global",
            ("package_files",),
        ),
        "sk_appearance.instancebrand": (
            gettext_lazy("Marca da instância"),
            gettext_lazy("Linha única com o nome do produto, o rodapé, as imagens e o tema ativo da instância."),
            "global",
            ("logo_key", "logo_dark_key", "icon_key"),
        ),
        "sk_appearance.instancepage": (
            gettext_lazy("Página inicial da instância"),
            gettext_lazy("Página pública em blocos de texto que quem não entrou vê na raiz da plataforma."),
            "global",
            (),
        ),
        "sk_audit.auditevent": (
            gettext_lazy("Auditoria"),
            gettext_lazy("Histórico transacional imutável de alterações, com dados sensíveis redigidos."),
            "global",
            (),
        ),
    }
    # Personal data redacted in the audit (#189); the triggers name the person only by sysid.
    personal_fields = {
        "sk_accounts.user": ("email", "first_name", "last_name"),
        "sk_accounts.userprofile": ("display_name", "phone"),
        # Form data may carry anyone's personal data: the audit never copies it (#422).
        "sk_flows.flowinstance": ("data",),
        "sk_flows.flowsubmission": ("values",),
        "sk_billing.billingaccount": ("legal_name", "billing_email", "tax_id"),
        # The invited address or phone of an external person (#532, #1422).
        "sk_tenancy.externalinvitation": ("email", "phone"),
        # The address and content of an app's email until it is sent (#1205).
        "sk_integrations.appmail": ("recipient", "subject", "text", "html"),
        # The name typed on a member invitation (#1076).
        "sk_tenancy.invitation": ("name",),
        # What an issued document says about a person (#1186).
        "sk_documents.document": ("title", "body_markdown", "values"),
    }
    # Sealable core tables (#526): the seal policy E040 requires.
    seals = {"sk_documents.document": SealPolicy(attachments="open", comments="open")}
    # Identifiers the core lifecycle events carry (#43); everything else stays unreadable.
    read_fields = {
        "sk_tenancy.membership": ("user",),
        "sk_system.appinstallation": ("app_label",),
        # What the flow lifecycle events carry (docs/flows.md); form data is never an event field.
        "sk_flows.flowinstance": ("flow_key", "flow_version", "status", "outcome", "subject_table", "subject_sysid"),
        # What the billing events carry (#396, #885); contact data of the account never.
        "sk_billing.invoice": ("number", "status", "currency", "total"),
        "sk_billing.subscription": ("status",),
        "sk_billing.billingaccount": ("access_state",),
        "sk_billing.payment": ("invoice", "status", "provider", "amount", "currency"),
    }
    for key, (label, description, scope, sensitive) in definitions.items():
        register(
            TableSpec(
                model=apps.get_model(key),
                label=label,
                description=description,
                scope=scope,
                read_fields=read_fields.get(key, ()),
                sensitive_fields=sensitive,
                personal_fields=personal_fields.get(key, ()),
                seal=seals.get(key),
            )
        )
