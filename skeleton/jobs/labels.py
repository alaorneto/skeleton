"""What a job does and what stopped it, in the operator's words (#1492).

The screens name a job by its effect ("Enviar avisos por email") beside its code. An app names its
own types with ``JobType(label=...)``; the core's are here, in one table, so a missing name shows in
one place. A type or an error without a name shows its code: nothing is guessed.
"""

from __future__ import annotations

from django.utils.translation import gettext, gettext_lazy

from .registry import all_job_types

CORE_JOB_LABELS = {
    "accounts.clear_sessions": gettext_lazy("Limpar sessões vencidas"),
    "accounts.forget_in_organization": gettext_lazy("Apagar os dados de uma pessoa numa organização"),
    "appearance.orphans": gettext_lazy("Limpar imagens de temas sem uso"),
    "billing.collect": gettext_lazy("Cobrar uma fatura"),
    "billing.cycle": gettext_lazy("Renovar assinaturas e gerar faturas"),
    "billing.process_event": gettext_lazy("Registrar um aviso do provedor de pagamento"),
    "billing.reconcile": gettext_lazy("Conferir pagamentos com o provedor"),
    "billing.reconcile_page": gettext_lazy("Conferir pagamentos com o provedor (continuação)"),
    "billing.reconcile_payment": gettext_lazy("Conferir um pagamento com o provedor"),
    "billing.usage_snapshot": gettext_lazy("Medir o uso para a cobrança"),
    "documents.notify": gettext_lazy("Avisar que um documento ficou pronto"),
    "documents.preview": gettext_lazy("Gerar a prévia de um modelo de documento"),
    "documents.preview_retention": gettext_lazy("Limpar prévias antigas de documentos"),
    "documents.render": gettext_lazy("Gerar o PDF de um documento"),
    "events.consume": gettext_lazy("Repassar um acontecimento aos aplicativos"),
    "events.retention": gettext_lazy("Limpar acontecimentos antigos"),
    "files.orphans": gettext_lazy("Limpar arquivos sem registro"),
    "files.purge": gettext_lazy("Apagar arquivos excluídos fora do prazo"),
    "files.quota_recount": gettext_lazy("Recontar o espaço usado por arquivos"),
    "files.rescan_pending": gettext_lazy("Retomar a verificação de arquivos pendentes"),
    "files.scan": gettext_lazy("Verificar um arquivo contra vírus"),
    "flows.migrate_instances": gettext_lazy("Levar processos para a versão nova do fluxo"),
    "flows.purge_form_data": gettext_lazy("Limpar formulários de processos encerrados"),
    "flows.service": gettext_lazy("Executar uma etapa automática de um processo"),
    "flows.subflow_finished": gettext_lazy("Continuar um processo depois do subprocesso"),
    "flows.task_due": gettext_lazy("Tratar o vencimento de uma tarefa"),
    "flows.task_reminder": gettext_lazy("Lembrar uma tarefa"),
    "flows.timer": gettext_lazy("Continuar um processo na hora marcada"),
    "flows.wait_timeout": gettext_lazy("Encerrar uma espera vencida de um processo"),
    "insights.daily": gettext_lazy("Atualizar os indicadores do dia"),
    "insights.metrics": gettext_lazy("Calcular as métricas da instância"),
    "insights.refresh_organization": gettext_lazy("Atualizar os indicadores de uma organização"),
    "integrations.app_mail": gettext_lazy("Enviar um email de aplicativo"),
    "integrations.app_mail_retention": gettext_lazy("Limpar emails antigos de aplicativos"),
    "integrations.inbound_retention": gettext_lazy("Limpar chamadas recebidas antigas"),
    "jobs.retention": gettext_lazy("Limpar jobs antigos"),
    "native_clients.sync": gettext_lazy("Buscar versões dos aplicativos nativos"),
    "notifications.announce": gettext_lazy("Enviar um comunicado"),
    "notifications.announce_batch": gettext_lazy("Entregar um comunicado a parte das pessoas"),
    "notifications.digest": gettext_lazy("Enviar o resumo de avisos por email"),
    "notifications.email": gettext_lazy("Enviar um aviso por email"),
    "notifications.fanout": gettext_lazy("Distribuir um aviso às pessoas"),
    "notifications.platform_email": gettext_lazy("Enviar um aviso da plataforma por email"),
    "notifications.platform_fanout": gettext_lazy("Distribuir um aviso da plataforma"),
    "notifications.platform_retention": gettext_lazy("Limpar avisos antigos da plataforma"),
    "notifications.platform_watch": gettext_lazy("Vigiar a saúde da plataforma"),
    "notifications.push": gettext_lazy("Enviar um aviso ao dispositivo"),
    "notifications.retention": gettext_lazy("Limpar avisos antigos"),
    "observability.flow_snapshot": gettext_lazy("Medir os processos"),
    "observability.flow_snapshot_org": gettext_lazy("Medir os processos de uma organização"),
    "system.default_apps": gettext_lazy("Ligar aplicativos padrão"),
    "system.help_scope": gettext_lazy("Atualizar o que cada pessoa vê na Ajuda"),
    "system.packages_due": gettext_lazy("Aplicar mudanças agendadas de pacotes"),
    "system.recent_access_retention": gettext_lazy("Limpar acessos recentes antigos"),
    "system.suite_composition": gettext_lazy("Ajustar as organizações a uma suíte que mudou"),
    "system.update_check": gettext_lazy("Verificar versões novas"),
    "system.update_notice": gettext_lazy("Avisar sobre versões novas"),
    "tenancy.apply_provisioning_rule": gettext_lazy("Aplicar uma política às organizações"),
    "transfer.export": gettext_lazy("Exportar dados"),
    "transfer.import_apply": gettext_lazy("Importar dados"),
    "transfer.import_preview": gettext_lazy("Conferir um arquivo de importação"),
    "transfer.notify": gettext_lazy("Avisar que uma transferência terminou"),
    "transfer.reconcile": gettext_lazy("Conferir transferências paradas"),
    "transfer.retention": gettext_lazy("Limpar arquivos de transferências antigas"),
    "webhooks.deliver": gettext_lazy("Entregar um webhook"),
    "webhooks.retention": gettext_lazy("Limpar entregas antigas de webhooks"),
}

# Why a job stopped: the codes the worker records and the failures many handlers share.
ERROR_CODE_LABELS = {
    "actor_unauthorized": gettext_lazy("Quem pediu perdeu o acesso"),
    "application_disabled": gettext_lazy("O aplicativo foi desligado na organização"),
    "discarded": gettext_lazy("Descartado pela plataforma"),
    "lease_expired": gettext_lazy("O worker parou no meio"),
    "organization_inactive": gettext_lazy("A organização está inativa"),
    "organization_suspended": gettext_lazy("A organização está suspensa"),
    "timeout": gettext_lazy("Passou do tempo limite"),
    "unknown_job_type": gettext_lazy("O aplicativo que fazia isto saiu da instância"),
}
ERROR_CLASS_LABELS = {
    "ConcurrentUpdate": gettext_lazy("O registro mudou enquanto o job rodava"),
    "ConnectionError": gettext_lazy("O serviço externo não respondeu"),
    "ConnectionRefusedError": gettext_lazy("O serviço externo recusou a conexão"),
    "DoesNotExist": gettext_lazy("O registro não existe mais"),
    "ImproperlyConfigured": gettext_lazy("Falta uma configuração da instância"),
    "IntegrityError": gettext_lazy("O banco recusou a gravação"),
    "OperationalError": gettext_lazy("O banco não respondeu a tempo"),
    "PermissionDenied": gettext_lazy("Sem permissão para fazer isto"),
    "SMTPAuthenticationError": gettext_lazy("O servidor de email recusou a senha"),
    "SMTPConnectError": gettext_lazy("O servidor de email não respondeu"),
    "SMTPRecipientsRefused": gettext_lazy("O servidor de email recusou o destinatário"),
    "SMTPSenderRefused": gettext_lazy("O servidor de email recusou o remetente"),
    "SMTPServerDisconnected": gettext_lazy("O servidor de email encerrou a conexão"),
    "ScannerUnavailable": gettext_lazy("O antivírus não respondeu"),
    "TimeoutError": gettext_lazy("O serviço externo não respondeu a tempo"),
    "ValidationError": gettext_lazy("Os dados não passaram na conferência"),
}


def job_labels() -> dict[str, str]:
    """The name of every registered type that has one, by code."""
    names = {
        job_type.code: str(job_type.label or CORE_JOB_LABELS.get(job_type.code, "")) for job_type in all_job_types()
    }
    return {code: name for code, name in names.items() if name}


def error_label(error_class: str, error_code: str) -> str:
    """What stopped a job; ``""`` when nothing did."""
    if not error_class and not error_code:
        return ""
    known = ERROR_CODE_LABELS.get(error_code) or ERROR_CLASS_LABELS.get(error_class)
    return str(known) if known else gettext("Erro inesperado")
