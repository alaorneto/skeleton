from django.utils.translation import gettext_lazy

from ..registry import SealPolicy
from . import CoreTable

TABLES = (
    CoreTable(
        "sk_transfer.transferjob",
        "Exportações e importações",
        "Pedidos de exportação e importação CSV, com o arquivo no storage privado até a retenção.",
        scope="organization",
        sensitive_fields=("file_key", "report_key"),
    ),
    CoreTable(
        "sk_sequences.sequencecounter",
        gettext_lazy("Sequências"),
        gettext_lazy("Último número entregue de cada sequência declarada, por organização e período."),
        scope="organization",
    ),
    CoreTable(
        "sk_flows.flowdefinition",
        gettext_lazy("Definições de fluxo"),
        gettext_lazy("Especificação congelada de uma versão de fluxo de processo na organização."),
        scope="organization",
    ),
    CoreTable(
        "sk_flows.flowstepassignment",
        gettext_lazy("Responsáveis por etapa"),
        gettext_lazy("Grupos e pessoas definidos para as próximas ativações da etapa."),
        scope="organization",
    ),
    CoreTable(
        "sk_flows.flowdraft",
        gettext_lazy("Rascunhos de fluxo"),
        gettext_lazy("Fluxo definido em dados pela organização, com a versão publicada (#414)."),
        scope="organization",
    ),
    CoreTable(
        "sk_flows.flowabsence",
        gettext_lazy("Ausências em fluxos"),
        gettext_lazy("Período em que as tarefas de fluxo de uma pessoa vão para um substituto (#418)."),
        scope="organization",
    ),
    CoreTable(
        "sk_flows.flowinstance",
        gettext_lazy("Instâncias de fluxo"),
        gettext_lazy("Execução de um fluxo sobre um registro de negócio; dados sensíveis de formulário à parte."),
        scope="organization",
        sensitive_fields=("sensitive_data",),
        personal_fields=("data",),
        read_fields=("flow_key", "flow_version", "status", "outcome", "subject_table", "subject_sysid"),
    ),
    CoreTable(
        "sk_flows.flowsteprun",
        gettext_lazy("Etapas de instâncias"),
        gettext_lazy("Ativação de uma etapa numa instância de fluxo, com escopo de bloco e ramo."),
        scope="organization",
    ),
    CoreTable(
        "sk_flows.flowtask",
        gettext_lazy("Tarefas de fluxo"),
        gettext_lazy("Trabalho de uma pessoa ou fila numa etapa de tarefa ou de aprovação, com decisão e prazo."),
        scope="organization",
        sensitive_fields=("comment",),
    ),
    CoreTable(
        "sk_flows.flowsubmission",
        gettext_lazy("Formulários de fluxo"),
        gettext_lazy("Formulário enviado numa etapa ou transição, guardado como foi aceito."),
        scope="organization",
        sensitive_fields=("sensitive_values",),
        personal_fields=("values",),
    ),
    CoreTable(
        "sk_flows.flowactivity",
        gettext_lazy("Histórico de fluxos"),
        gettext_lazy("Narrativa ordenada de uma instância: quem fez o quê e quando, só com identificadores e rótulos."),
        scope="organization",
        sensitive_fields=("comment",),
    ),
    CoreTable(
        "sk_comments.comment",
        "Comentários",
        "Texto simples de uma pessoa sobre um registro; a autorização vem do registro alvo.",
        scope="organization",
    ),
    CoreTable(
        "sk_documents.documenttemplate",
        gettext_lazy("Templates de documento"),
        gettext_lazy("Timbre, página e textos-padrão dos documentos em PDF da organização (#1185)."),
        scope="organization",
        sensitive_fields=("logo_key", "letterhead_key"),
    ),
    CoreTable(
        "sk_documents.documenttemplateimage",
        gettext_lazy("Imagens de template de documento"),
        gettext_lazy("Imagem do corpo, do cabeçalho ou do rodapé de um template de documento (#1392)."),
        scope="organization",
        sensitive_fields=("storage_key",),
    ),
    CoreTable(
        "sk_documents.document",
        gettext_lazy("Documentos emitidos"),
        gettext_lazy("PDF emitido a partir de um registro, selado quando fica pronto (#1186)."),
        scope="organization",
        sensitive_fields=("storage_key",),
        personal_fields=("title", "body_markdown", "values"),
        seal=SealPolicy(attachments="open", comments="open"),
    ),
    CoreTable(
        "sk_documents.documentpreview",
        gettext_lazy("Prévias de template"),
        gettext_lazy("PDF de amostra de um template, guardado no storage privado por um dia (#1185)."),
        scope="organization",
        sensitive_fields=("file_key",),
    ),
)
