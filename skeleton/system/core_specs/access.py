from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_access.role",
        gettext_lazy("Papéis"),
        gettext_lazy("Perfis empresariais que agregam permissões positivas de tabelas."),
        scope="organization",
    ),
    CoreTable(
        "sk_access.memberrole",
        gettext_lazy("Papéis de membros"),
        gettext_lazy("Atribuição direta e revogável de um papel a um membro."),
        scope="organization",
    ),
    CoreTable(
        "sk_access.accessgroup",
        gettext_lazy("Grupos"),
        gettext_lazy("Agrupamento empresarial usado para visibilidade e atribuição de papéis."),
        scope="organization",
    ),
    CoreTable(
        "sk_access.groupmember",
        gettext_lazy("Membros de grupos"),
        gettext_lazy("Associação revogável de um membro a um grupo da mesma organização."),
        scope="organization",
    ),
    CoreTable(
        "sk_access.grouprole",
        gettext_lazy("Papéis de grupos"),
        gettext_lazy("Papéis herdados pelos membros ativos de um grupo."),
        scope="organization",
    ),
    CoreTable(
        "sk_access.tablepermission",
        gettext_lazy("Permissões de tabelas"),
        gettext_lazy("Concessão positiva de uma ação de tabela a um papel; ausência significa negação."),
        scope="organization",
    ),
    CoreTable(
        "sk_access.recordgrant",
        gettext_lazy("Concessões de registros"),
        gettext_lazy("Compartilhamento explícito de leitura, edição ou remoção de um registro com um sujeito."),
        scope="organization",
    ),
)
