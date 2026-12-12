"""What /platform/updates/ says about the agent's codes (#822, #937): closed codes to sentences.

Only texts and pure functions: no request, no agent call. ``skeleton.web.platform.updates``
re-exports every name, which stays the import path of the views and the tests (#929).
"""

from django.utils.translation import gettext, gettext_lazy

# Codes of ERROR_TEXT that are not failures (#1047): the page shows them as information, not in red.
NOTICE_CODES = frozenset({"agent_busy", "agent_already_current"})

# Operator-facing text of the agent update codes (#497); any other code is shown as is.
ERROR_TEXT = {
    # The checks before any maintenance (#1007): what would fail the backup or the restore.
    "backup_client_older_than_server": gettext_lazy(
        "O pg_dump do agente é mais antigo que o servidor PostgreSQL: o backup ou o restore falhariam. "
        "Use uma imagem do agente com cliente igual ou mais novo que o servidor."
    ),
    "insufficient_backup_space": gettext_lazy(
        "Não há espaço livre no armazenamento do agente para o backup desta atualização. Libere espaço ou aumente o volume."
    ),
    "restore_lock_capacity": gettext_lazy(
        "O banco não tem travas suficientes para restaurar o backup numa transação só: aumente max_locks_per_transaction."
    ),
    "backup_rehearsal_failed": gettext_lazy(
        "O teste de backup do schema com a credencial do agente falhou (conexão, privilégios ou versões). Veja o log da operação."
    ),
    "database_check_failed": gettext_lazy(
        "O agente não conseguiu conferir o banco antes da atualização. Veja o log da operação."
    ),
    # The agent did not answer on its control socket (#776): say what it means, not the code.
    "agent_unavailable": gettext_lazy(
        "O agente de deployment não respondeu. Confira se o serviço do agente está no ar e tente de novo."
    ),
    # The call passed the web deadline (#921); the agent keeps working on it.
    "agent_busy": gettext_lazy(
        "O agente de deployment ainda está trabalhando neste pedido. Aguarde alguns instantes e tente de novo: "
        "o que ele já baixou ou preparou não se perde."
    ),
    "agent_update_required": gettext_lazy(
        "O agente de deployment não instala o núcleo de destino: atualize o agente primeiro."
    ),
    "agent_self_update_unavailable": gettext_lazy(
        "Este agente não se atualiza sozinho (sem o volume agent_code): atualize a imagem do agente e recrie o serviço."
    ),
    "release_without_agent": gettext_lazy("O pacote de release não traz o agente de deployment."),
    # The deployment document of the release (#1143), checked before any maintenance.
    "deployment_document_invalid": gettext_lazy(
        "O documento de implantação da release está fora do formato aceito; nada foi alterado."
    ),
    "deployment_protocol_unsupported": gettext_lazy(
        "A release exige um protocolo de implantação que este agente não executa: atualize o agente primeiro."
    ),
    "deployment_command_missing": gettext_lazy(
        "O documento de implantação cita um comando que a release não tem; nada foi alterado."
    ),
    "deployment_document_changed": gettext_lazy(
        "As etapas de implantação da release mudaram depois da aprovação do plano: prepare o plano de novo."
    ),
    "agent_publisher_not_allowed": gettext_lazy(
        "O publicador deste pacote não pode fornecer o agente: só o publicador do núcleo instalado ou um de agent_publishers."
    ),
    "agent_already_current": gettext_lazy("O agente de deployment já está nesta versão."),
    "agent_downgrade_forbidden": gettext_lazy("O pacote traz um agente mais antigo que o instalado."),
    "agent_target_unavailable": gettext_lazy("O pacote não traz dependências para a plataforma do agente."),
    "agent_build_failed": gettext_lazy(
        "A montagem do agente novo falhou; o agente atual continua em uso. Veja o diário do agente no servidor."
    ),
    # Sources registered on the page (#499).
    "invalid_source": gettext_lazy("Fonte inválida: confira o identificador, o repositório e o canal."),
    "source_id_reserved": gettext_lazy(
        "Este identificador é de uma fonte do arquivo do agente e não pode ser usado aqui."
    ),
    "publisher_not_approved": gettext_lazy(
        "O publicador desta fonte não está aprovado: nem no arquivo do agente nem entre os publicadores "
        "cadastrados na aba Publicadores."
    ),
    "too_many_sources": gettext_lazy(
        "O limite de fontes cadastradas foi atingido. Remova uma antes de cadastrar outra."
    ),
    "source_not_found": gettext_lazy("A fonte não está cadastrada."),
    "invalid_managed_sources": gettext_lazy(
        "As fontes cadastradas estão inválidas no agente. Corrija o arquivo sources.json do agente no servidor."
    ),
    # App publishers registered on the page (#1042).
    "invalid_publisher": gettext_lazy("Publicador inválido: confira o identificador e a chave."),
    "publisher_id_reserved": gettext_lazy(
        "Este publicador está no arquivo do agente: só o operador do servidor o altera ou retira."
    ),
    "publisher_key_private": gettext_lazy(
        "Esta é uma chave privada. Ela nunca deve sair do publicador: cole só a chave pública."
    ),
    "publisher_key_not_ed25519": gettext_lazy("A chave não é Ed25519, o único tipo que assina pacotes."),
    "invalid_publisher_key": gettext_lazy("Chave pública inválida: cole o PEM completo, de BEGIN a END."),
    "publisher_fingerprint_mismatch": gettext_lazy(
        "A impressão digital confirmada não é a da chave recebida pelo agente. Comece o cadastro de novo."
    ),
    "publisher_exists": gettext_lazy(
        "Este publicador já está cadastrado. Para trocar a chave, retire o publicador e cadastre de novo."
    ),
    "too_many_publishers": gettext_lazy(
        "O limite de publicadores cadastrados foi atingido. Retire um antes de cadastrar outro."
    ),
    "publisher_not_found": gettext_lazy("O publicador não está cadastrado."),
    "platform_publishers_disabled": gettext_lazy(
        "O operador do servidor desligou o cadastro de publicadores pela plataforma (platform_publishers: false)."
    ),
    "invalid_managed_publishers": gettext_lazy(
        "Os publicadores cadastrados estão inválidos no agente e nenhum deles é aceito. "
        "Corrija o arquivo publishers.json do agente no servidor."
    ),
    "publisher_not_allowed_for_kind": gettext_lazy(
        "Um publicador cadastrado na plataforma só assina aplicativos. O núcleo e os pacotes de release "
        "exigem um publicador do arquivo do agente."
    ),
    "github_token_missing": gettext_lazy(
        "Repositório privado sem token: informe o token de leitura desta fonte ou peça ao operador o padrão "
        "do servidor (github.token_file)."
    ),
    # The read token of each private source (#1043).
    "github_token_rejected": gettext_lazy(
        "O GitHub recusou o token desta fonte: ele expirou, foi revogado ou não lê este repositório. Troque o token."
    ),
    "invalid_github_token": gettext_lazy("Token inválido: cole o token do GitHub inteiro, sem espaços."),
    "token_transport_unavailable": gettext_lazy(
        "O agente primário ainda não publicou a chave que protege o token no cluster. Tente de novo em instantes."
    ),
    "token_transport_failed": gettext_lazy(
        "O token não pôde ser entregue ao agente primário com segurança. Informe o token de novo."
    ),
    # Update path and sources (#500).
    "version_jump_forbidden": gettext_lazy(
        "Esta versão está mais de uma linha à frente da instalada. Siga os passos indicados em Atualizações da plataforma."
    ),
    "release_environment_conflict": gettext_lazy(
        "Este núcleo já foi recebido com outro conjunto de dependências. O publicador precisa publicar outra versão."
    ),
    "dependency_version_conflict": gettext_lazy(
        "Uma dependência do projeto (project_requirements_lock) fixa outra versão de uma dependência do núcleo."
    ),
    "github_rate_limited": gettext_lazy(
        "O GitHub limitou as consultas deste servidor. Tente de novo mais tarde ou configure um token no agente."
    ),
    "github_release_not_found": gettext_lazy("O repositório não tem release publicado (ou não está acessível)."),
    "source_index_missing": gettext_lazy(
        "O release mais recente ainda não tem o índice assinado. Logo depois de uma publicação, aguarde alguns minutos."
    ),
    "github_asset_missing": gettext_lazy("O arquivo indicado pelo índice não está no release do GitHub."),
    "github_asset_url_rejected": gettext_lazy(
        "O download do GitHub apontou para um endereço não permitido pelo agente."
    ),
    "catalogue_publisher_mismatch": gettext_lazy(
        "O índice desta fonte foi assinado por outro publicador que não o escolhido para ela."
    ),
    "catalogue_artifact_path_rejected": gettext_lazy("O índice desta fonte aponta para um arquivo fora do permitido."),
    "catalogue_artifact_hash_conflict": gettext_lazy(
        "O pacote baixado não tem o digest declarado no índice assinado da fonte; nada foi instalado."
    ),
    "catalogue_artifact_identity_conflict": gettext_lazy(
        "O pacote baixado não é o componente, a versão ou o publicador que o índice declara; nada foi instalado."
    ),
    "agent_update_digest_not_indexed": gettext_lazy(
        "O agente não se atualiza a partir de um pacote aceito com digest diferente do índice."
    ),
    "catalogue_unavailable": gettext_lazy(
        "A fonte não respondeu ou respondeu em formato inesperado. Tente de novo mais tarde."
    ),
    "catalogue_download_too_large": gettext_lazy("O arquivo da fonte passa do limite de tamanho do agente."),
    "catalogue_redirect_rejected": gettext_lazy("A fonte tentou redirecionar o download, o que o agente não segue."),
    "package_verification_failed": gettext_lazy(
        "O pacote não passou na verificação: assinatura de publicador não aprovado, conteúdo alterado ou formato inválido."
    ),
    "stored_artifact_corrupted": gettext_lazy(
        "O pacote guardado no agente foi alterado. Avise o operador do servidor."
    ),
    # A cluster of agents (#678-#684).
    "no_primary": gettext_lazy(
        "Nenhum agente primário ativo: atualizações e instalação de apps ficam suspensas até um candidato assumir. "
        "O site continua no ar."
    ),
    "primary_upgrading": gettext_lazy(
        "O agente primário ainda está numa versão anterior e está sendo atualizado. Tente de novo em alguns minutos;"
        " o site continua no ar."
    ),
    "primary_unreachable": gettext_lazy(
        "O agente primário não respondeu a tempo pelo banco de dados. Confira se ele está no ar e conectado ao PostgreSQL."
    ),
    "not_primary": gettext_lazy("Este agente deixou de ser o primário; tente de novo em alguns segundos."),
    "cluster_busy": gettext_lazy("Há uma operação em curso no cluster; espere ela terminar."),
    "recovery_or_operation_pending": gettext_lazy(
        "Há uma operação pendente ou interrompida (por exemplo, depois da troca do agente primário). "
        "Conclua a recuperação dela no Histórico ou, com o site em manutenção, no console de resgate, "
        "antes de outra atualização."
    ),
    # The rescue console and the agent's own restart and rollback (#1228, #1231).
    "rescue_code_limit": gettext_lazy(
        "Já existem cinco códigos de resgate válidos. Revogue um deles antes de gerar outro."
    ),
    "rescue_not_on_this_node": gettext_lazy(
        "Este nó não guarda os códigos de resgate: eles ficam nos nós candidatos do cluster. "
        "Recarregue a página para chegar a outro nó."
    ),
    "rescue_ticket_unavailable": gettext_lazy("Esta operação já terminou: não há o que resgatar."),
    "agent_rollback_unavailable": gettext_lazy(
        "O agente não guarda uma versão anterior para voltar: ele ainda não se atualizou neste servidor."
    ),
    "deployment_busy": gettext_lazy(
        "O agente está ocupado com outra tarefa. Aguarde alguns instantes e tente de novo."
    ),
    "rolling_not_eligible": gettext_lazy("Este plano não pode trocar nó a nó: ele precisa da janela de manutenção."),
    "follower_prepare_failed": gettext_lazy("Um nó não conseguiu receber o release; nada mudou."),
    "follower_drain_failed": gettext_lazy("Um nó não parou a tempo; a atualização foi desfeita antes das migrations."),
    "follower_cutover_failed": gettext_lazy(
        "Um nó não trocou o release depois das migrations. A manutenção continua: veja a recuperação no servidor."
    ),
    "rolling_node_failed": gettext_lazy(
        "Um nó falhou na troca nó a nó e voltou ao release anterior. "
        "Para devolver o primário ao release anterior, execute recover <operação> abort no servidor."
    ),
    "active_pointer_conflict": gettext_lazy(
        "O ponteiro do release ativo diverge do estado gravado pelo agente "
        "(por exemplo, após uma troca nó a nó interrompida). "
        "Consulte o journal e execute recover <operação> abort ou reconcile no servidor."
    ),
    "agent_versions_differ": gettext_lazy(
        "Os agentes dos nós estão em versões diferentes. Atualize o agente antes; nos containers, a imagem de cada nó."
    ),
    # One agent per major (#1145): every node must run the deployment protocol of the release.
    "agent_protocol_unsupported": gettext_lazy(
        "Há nó cujo agente não executa o protocolo de implantação desta release. Atualize o agente desse nó antes; "
        "nos containers, a imagem dele."
    ),
    # Problems a node reports in its status (#678, #689).
    "artifact_source_unreachable": gettext_lazy(
        "O nó não conseguiu baixar o pacote da origem. Confira a rede e o acesso dele à fonte de releases."
    ),
    "artifact_source_unknown": gettext_lazy(
        "A origem do pacote não é uma fonte conhecida por este nó. Confira as fontes de releases do cluster."
    ),
    "artifact_unavailable": gettext_lazy(
        "O primário não registrou de onde vem este pacote. Envie o pacote de novo ou busque-o pela fonte."
    ),
    "agent_update_manual": gettext_lazy(
        "Este nó roda o agente da imagem do container e não segue a versão do cluster sozinho: "
        "atualize a imagem dele e rode docker compose up -d."
    ),
    "agent_update_followers_timeout": gettext_lazy(
        "Os nós seguidores não convergiram para a nova versão do agente dentro do prazo; "
        "a atualização do primário foi abortada para evitar versões mistas."
    ),
    "out_of_pool": gettext_lazy(
        "Este nó não conseguiu trocar para a versão do cluster e está fora do pool, com os serviços parados; "
        "ele tenta de novo sozinho a cada minuto. Veja o log do agente deste nó."
    ),
    "previous_primary_holds_operation": gettext_lazy(
        "O primário anterior caiu no meio de uma atualização que já alterou o banco, e o journal dela não está "
        "neste primário: os nós continuam em manutenção até o operador rodar recover no nó que tem o journal."
    ),
    "migration_in_progress": gettext_lazy(
        "Uma migration do primário anterior ainda está aberta no banco; o novo primário decide assim que ela terminar."
    ),
    "cluster_settled_elsewhere": gettext_lazy(
        "Outro primário já concluiu esta operação no cluster; restaurar o backup deste nó apagaria o que foi "
        "gravado depois."
    ),
    "cluster_storage_not_shared": gettext_lazy(
        "Os candidatos não dividem o mesmo storage_root: nenhum deles assume como primário até a montagem "
        "compartilhada ser corrigida."
    ),
}


PROBLEM_TEXT = {
    "missing_dependency": gettext_lazy(
        "{component} exige {dependency} {required}, que não está instalada nem incluída no plano."
    ),
    "incompatible_dependency_version": gettext_lazy(
        "{component} exige {dependency} {required}; a versão resultante seria {found}."
    ),
    "dependency_cycle": gettext_lazy("Dependência circular: {path}."),
    "conflicting_release": gettext_lazy(
        "{component} declara conflito com {dependency} {required}; a versão resultante seria {found}."
    ),
    "incompatible_platform": "{component} exige {dependency} {required}; o ambiente-alvo tem {found}.",
    "identity_collision": gettext_lazy("{component} aparece mais de uma vez no plano."),
    "namespace_collision": gettext_lazy("{component} usa um label ou pacote Python já ocupado por outra app."),
    "wheel_pin_conflict": "{component} fixa {dependency} {required}, em conflito com {found} fixado por outro componente.",
    "installed_dependents": gettext_lazy(
        "{component} depende de {dependency}: retire as duas no mesmo plano ou mantenha {dependency}."
    ),
    "agent_update_required": gettext_lazy(
        "{component} {found} não instala o núcleo {required}: atualize o agente antes do núcleo."
    ),
    # One agent per major (#1145): only a protocol the agent does not run asks for a new agent.
    "agent_protocol_unsupported": gettext_lazy(
        "A release exige o protocolo de implantação {required_protocol}, e {component} executa até o "
        "{supported}: atualize o agente antes do núcleo."
    ),
    "no_compatible_release": gettext_lazy(
        "Nenhuma versão publicada de {component} funciona com o núcleo {required} (instalada: {found})."
    ),
    "project_local_incompatible": gettext_lazy(
        "{component} é uma app do código do projeto e não aceita o núcleo {required}: ajuste o projeto antes."
    ),
    "resolution_too_complex": gettext_lazy(
        "Há combinações demais para escolher as versões das apps; atualize algumas apps antes do núcleo."
    ),
}


class _Missing(dict):
    def __missing__(self, key):
        return "—"


def describe_problems(details):
    """Operator-facing text for the agent's closed problem shape; values stay autoescaped."""
    problems = []
    for detail in details:
        values = _Missing(detail)
        values["path"] = " → ".join(detail.get("path", ())) or "—"
        text = PROBLEM_TEXT.get(detail["code"], gettext("Problema de dependência: {code} em {component}."))
        problems.append(
            {
                "text": text.format_map(values),
                "suggestions": detail.get("suggestions", ()),
                # An out-of-range installed dependency is replaced by an update, not installed.
                # So is an installed app the target core no longer runs (#1091).
                "upgrade": detail["code"] in ("incompatible_dependency_version", "incompatible_platform"),
            }
        )
    return problems


BLOCKED_TEXT = {
    "missing_intermediate_release": gettext_lazy(
        "Falta publicar uma versão intermediária: esta instalação não pode pular direto para {latest}."
    ),
    "incompatible_runtime": gettext_lazy(
        "As versões mais novas não são compatíveis com o Python ou o núcleo desta instalação."
    ),
    "apps_incompatible": gettext_lazy(
        "O núcleo {version} ainda não pode ser instalado: falta uma versão compatível de apps instaladas."
    ),
}


# The recovery the agent promises for a plan, in a sentence (#823); any other value is shown as is.
RECOVERY_TEXT = {
    "restore_database_and_previous_release_before_new_writes; operator_repair_to_complete": gettext_lazy(
        "Se algo falhar antes de o tráfego voltar, o agente restaura o banco e a versão anterior sozinho. "
        "Se ele não conseguir, ou depois que o tráfego volta, você decide a recuperação na página da operação "
        "ou, com o site em manutenção, no console de resgate (veja o guia)."
    ),
}


def problem_sentence(code):
    """A sentence for a closed problem code of an agent, never the bare code (#937, #939)."""
    return ERROR_TEXT.get(code) or gettext(
        "O agente deste nó informou um problema (%(code)s); veja o log dele no servidor."
    ) % {"code": code}


def _text(value, maximum=200):
    return value if isinstance(value, str) and 0 < len(value) <= maximum else None
