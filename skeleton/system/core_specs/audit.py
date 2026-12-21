from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_audit.auditevent",
        gettext_lazy("Auditoria"),
        gettext_lazy("Histórico transacional imutável de alterações, com dados sensíveis redigidos."),
        scope="global",
    ),
)
