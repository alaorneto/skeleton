from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_integrations.webhookendpoint",
        gettext_lazy("Webhooks"),
        gettext_lazy("URLs HTTPS que recebem eventos da organização, assinadas com segredo cifrado."),
        scope="organization",
        sensitive_fields=("secret_ciphertext", "previous_secret_ciphertext"),
    ),
    CoreTable(
        "sk_integrations.apitoken",
        gettext_lazy("Tokens de API"),
        gettext_lazy(
            "Credenciais Bearer de /api/v1/ com prefixo, escopos e validade; só o digest do segredo é guardado."
        ),
        scope="global",
        sensitive_fields=("digest",),
    ),
    CoreTable(
        "sk_integrations.apitokenactivity",
        "Uso de tokens de API",
        gettext_lazy("Último uso de cada token, gravado no máximo a cada 5 minutos; operacional, sem auditoria."),
        scope="global",
    ),
    CoreTable(
        "sk_integrations.webhookdelivery",
        gettext_lazy("Entregas de webhook"),
        gettext_lazy("Corpo fixo com identificadores, tentativas e último resultado de cada evento por endpoint."),
        scope="organization",
    ),
    CoreTable(
        "sk_integrations.inbounddelivery",
        gettext_lazy("Webhooks recebidos por apps"),
        gettext_lazy(
            "Chamada verificada de um provedor a uma app, uma vez por evento; corpo cifrado por pouco tempo (#1203)."
        ),
        scope="organization",
        sensitive_fields=("body",),
    ),
    CoreTable(
        "sk_integrations.publiclink",
        gettext_lazy("Links públicos de apps"),
        gettext_lazy("Link de uso único para um registro de app, sem conta; só o digest do token é guardado (#1204)."),
        scope="organization",
        sensitive_fields=("token_digest",),
    ),
    CoreTable(
        "sk_integrations.appmail",
        gettext_lazy("Emails de apps"),
        gettext_lazy("Mensagem de uma app até o envio; endereço e conteúdo apagados ao enviar ou desistir (#1205)."),
        scope="organization",
        personal_fields=("recipient", "subject", "text", "html"),
    ),
    CoreTable(
        "sk_integrations.webhookendpointhealth",
        gettext_lazy("Saúde dos webhooks"),
        gettext_lazy("Falhas seguidas por endpoint; o limite desativa o endpoint."),
        scope="organization",
    ),
)
