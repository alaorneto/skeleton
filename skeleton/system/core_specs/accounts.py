from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_accounts.user",
        gettext_lazy("Usuários"),
        gettext_lazy("Identidade global, credenciais locais e estado de acesso à plataforma."),
        scope="global",
        sensitive_fields=("password",),
        personal_fields=("email", "first_name", "last_name"),
    ),
    CoreTable(
        "sk_accounts.userprofile",
        gettext_lazy("Perfis de usuários"),
        gettext_lazy("Preferências e apresentação pessoal da identidade, sem regras de negócio."),
        scope="global",
        personal_fields=("display_name", "phone"),
    ),
    CoreTable(
        "sk_accounts.identityprovider",
        "Provedores de identidade",
        "Provedores OIDC, SAML e LDAP de cada organização, cadastrados pela plataforma; segredos cifrados.",
        scope="global",
        sensitive_fields=("secret", "private_key"),
    ),
    CoreTable(
        "sk_accounts.platformroleassignment",
        "Papéis de plataforma",
        "Auditor e operador de releases: papéis limitados de plataforma, concedidos pelo administrador.",
        scope="global",
    ),
    CoreTable(
        "sk_accounts.nativeclient",
        "Clientes nativos",
        "Aplicativos nativos registrados pelo operador no provedor OIDC: redirects loopback e consentimento.",
        scope="global",
    ),
    CoreTable(
        "sk_accounts.erasurerequest",
        "Pedidos de eliminação",
        "Pedido de uma pessoa para anonimizar a identidade, aprovado pela plataforma (#191).",
        scope="global",
    ),
)
