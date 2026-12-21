from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_jobs.job",
        gettext_lazy("Jobs"),
        gettext_lazy("Fila de trabalho em segundo plano; payload só com identificadores, sem dados de negócio."),
        scope="global",
    ),
    CoreTable(
        "sk_insights.organizationsnapshot",
        gettext_lazy("Resumo das organizações"),
        gettext_lazy("Números de gestão de cada organização (membros, apps, armazenamento, cobrança), por hora."),
        scope="global",
    ),
    CoreTable(
        "sk_insights.instancemetric",
        gettext_lazy("Métricas da instância"),
        gettext_lazy("Valor diário de cada métrica de gestão da instância, por moeda; retenção declarada."),
        scope="global",
    ),
    CoreTable(
        "sk_support.supportticketindex",
        gettext_lazy("Índice de chamados da plataforma"),
        gettext_lazy("Código, título, status e vez de cada chamado dirigido à plataforma; sem texto nem pessoas."),
        scope="global",
    ),
    CoreTable(
        "sk_integrations.remoteinstanceconnection",
        gettext_lazy("Conexões com instâncias remotas"),
        gettext_lazy("API de gestão de outra instância lida pela central; o token é cifrado e nunca exibido."),
        scope="global",
        sensitive_fields=("token",),
    ),
    CoreTable(
        "sk_jobs.workerheartbeat",
        "Workers",
        gettext_lazy("Último sinal de vida de cada worker; leases de um worker silencioso expiram."),
        scope="global",
    ),
    CoreTable(
        "sk_events.domainevent",
        gettext_lazy("Eventos de domínio"),
        gettext_lazy("Outbox de eventos publicados na transação da escrita; só campos declarados e não sensíveis."),
        scope="organization",
    ),
)
