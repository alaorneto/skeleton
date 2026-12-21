from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_notifications.notification",
        gettext_lazy("Notificações"),
        gettext_lazy("Fato notificado, alvo e especificação dos destinatários; snapshot só com campos declarados."),
        scope="organization",
    ),
    CoreTable(
        "sk_notifications.notificationrecipient",
        gettext_lazy("Notificações por pessoa"),
        gettext_lazy("Cópia da notificação de cada pessoa, com lida, arquivada e contagem agrupada."),
        scope="organization",
    ),
    CoreTable(
        "sk_notifications.usernotificationpreference",
        gettext_lazy("Preferências de notificação"),
        gettext_lazy(
            "Modo de cada canal (in-app, email, push) por tipo de notificação, escolhido pela própria pessoa."
        ),
        scope="global",
    ),
    CoreTable(
        "sk_notifications.instancenotificationsetting",
        gettext_lazy("Avisos da instância"),
        gettext_lazy("Escolha da plataforma para cada tipo de notificação: ligado e canais padrão."),
        scope="global",
    ),
    CoreTable(
        "sk_notifications.instancenotificationtext",
        gettext_lazy("Textos dos avisos da instância"),
        gettext_lazy("Título e corpo de um tipo de notificação num idioma, escritos pela plataforma."),
        scope="global",
    ),
    CoreTable(
        "sk_notifications.organizationnotificationsetting",
        gettext_lazy("Avisos da organização"),
        gettext_lazy("Escolha da organização para cada tipo de notificação não obrigatório: ligado ou não."),
        scope="organization",
    ),
    CoreTable(
        "sk_notifications.organizationnotificationtext",
        gettext_lazy("Textos dos avisos da organização"),
        gettext_lazy("Título e corpo de um tipo de notificação num idioma, escritos pela organização."),
        scope="organization",
    ),
    CoreTable(
        "sk_notifications.platformnotification",
        gettext_lazy("Avisos da plataforma"),
        gettext_lazy("Aviso da plataforma aos seus administradores, sem organização; só números e códigos."),
        scope="global",
    ),
    CoreTable(
        "sk_notifications.platformnotificationrecipient",
        gettext_lazy("Caixa da plataforma"),
        gettext_lazy("Cópia de um aviso da plataforma para cada administrador, com lida, arquivada e o email."),
        scope="global",
    ),
    CoreTable(
        "sk_notifications.platformannouncement",
        gettext_lazy("Comunicados da plataforma"),
        gettext_lazy("Aviso escrito pelo administrador da plataforma às organizações; enviado, não muda."),
        scope="global",
    ),
    CoreTable(
        "sk_notifications.notificationdelivery",
        gettext_lazy("Entregas de notificação"),
        gettext_lazy("Email, resumo ou push de uma notificação a uma pessoa, com tentativas e último resultado."),
        scope="organization",
    ),
    CoreTable(
        "sk_notifications.webpushsubscription",
        gettext_lazy("Assinaturas de push"),
        gettext_lazy("Assinatura de web push de um navegador da pessoa; endpoint e chaves cifrados."),
        scope="global",
        sensitive_fields=("endpoint", "endpoint_digest", "p256dh", "auth_secret"),
    ),
)
