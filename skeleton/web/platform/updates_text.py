"""What /platform/updates/ says about the agent's codes (#822, #937): closed codes to sentences.

Only texts and pure functions: no request, no agent call. ``skeleton.web.platform.updates``
re-exports every name, which stays the import path of the views and the tests (#929).
"""

from django.utils.translation import gettext, gettext_lazy

from .updates_nodes_text import NODES_ERROR_TEXT

# Codes of ERROR_TEXT that are not failures (#1047): the page shows them as information, not in red.
NOTICE_CODES = frozenset({"agent_busy", "agent_already_current"})

# Operator-facing text of the agent update codes (#497); any other code is shown as is.
ERROR_TEXT = {
    **NODES_ERROR_TEXT,
    # The checks before any maintenance (#1007): what would fail the backup or the restore.
    "backup_client_older_than_server": gettext_lazy(
        "O pg_dump do agente é mais antigo que o servidor PostgreSQL: o backup ou o restore falhariam. "
        "Use uma imagem do agente com cliente igual ou mais novo que o servidor."
    ),
    "insufficient_backup_space": gettext_lazy(
        "Não há espaço livre no armazenamento do agente para o backup desta atualização. Libere espaço ou aumente o volume."
    ),
    "restore_lock_capacity": gettext_lazy(
        "Se esta operação falhasse, o banco não teria travas suficientes para restaurar o backup. Nada foi alterado: "
        "aumente max_locks_per_transaction no PostgreSQL, reinicie-o e confira de novo."
    ),
    # What the instance lacks, said before anything starts (#1545, #1546).
    "instance_requirements_unmet": gettext_lazy(
        "Falta na instância algo que os aplicativos deste plano exigem. Nada foi alterado: resolva o que falta e "
        "confira de novo."
    ),
    "configuration_checks_failed": gettext_lazy(
        "A versão nova recusa a configuração atual da instância. Nada foi alterado: corrija os itens e confira de novo."
    ),
    "configuration_check_failed": gettext_lazy(
        "A versão nova não conseguiu ler a configuração da instância. Nada foi alterado: o log mostra onde parou."
    ),
    "deployment_checks_failed": gettext_lazy(
        "A versão nova recusou a configuração da instância depois das mudanças no banco. O log diz qual conferência "
        "falhou; corrija-a antes de preparar de novo."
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
        "A montagem do agente novo falhou; o agente atual continua em uso. O log da montagem mostra o motivo."
    ),
    # The container's variables, reconciled on every start (#1237).
    "missing_bootstrap_variable": gettext_lazy("Falta uma variável obrigatória no ambiente do agente."),
    "invalid_bootstrap_value": gettext_lazy("Uma variável do ambiente do agente tem um valor que não pode ser usado."),
    "invalid_bootstrap_path": gettext_lazy("Um caminho no ambiente do agente não é absoluto."),
    "follower_has_owner": gettext_lazy("Um nó seguidor recebeu a credencial owner, que ele nunca usa."),
    "shared_database_credentials": gettext_lazy(
        "A credencial de runtime e a owner são a mesma; o agente exige duas credenciais diferentes."
    ),
    "agent_selfcheck_failed": gettext_lazy(
        "O agente novo foi montado, mas não conseguiu ler o estado desta instalação e não foi instalado; o agente "
        "atual continua em uso."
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
        "A lista de fontes cadastradas no agente está ilegível. As fontes do arquivo do agente continuam "
        "valendo; use Restaurar a última versão válida para recuperar as cadastradas aqui."
    ),
    "managed_sources_valid": gettext_lazy("A lista de fontes está íntegra: não há o que restaurar."),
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
        "A lista de publicadores cadastrados no agente está ilegível e nenhum deles é aceito. Os do arquivo "
        "do agente continuam valendo; use Restaurar a última versão válida para recuperar os cadastrados aqui."
    ),
    "managed_publishers_valid": gettext_lazy("A lista de publicadores está íntegra: não há o que restaurar."),
    "publisher_not_allowed_for_kind": gettext_lazy(
        "Um publicador cadastrado na plataforma só assina aplicativos. O núcleo e os pacotes de release "
        "exigem um publicador do arquivo do agente."
    ),
    "github_token_missing": gettext_lazy(
        "Repositório privado sem token: informe o token de leitura desta fonte em Fontes."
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
        "O GitHub limitou as consultas desta instalação. Tente de novo mais tarde ou informe um token de leitura "
        "na fonte, em Fontes."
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
        "Um pacote guardado no agente não confere mais com o digest dele. Envie o pacote de novo em Enviar pacote "
        "ou busque-o de novo pela fonte."
    ),
    # Repairs from the screen (#1234).
    "preparation_cancelled": gettext_lazy("A preparação foi cancelada. Prepare a prévia de novo quando quiser."),
    "plan_not_preparing": gettext_lazy("Não há prévia em preparação para cancelar."),
    "release_intact": gettext_lazy(
        "Os arquivos da versão em uso conferem com o registro do agente: não há o que reconstruir."
    ),
    "repair_release_cluster": gettext_lazy(
        "Num cluster, cada nó tem a própria cópia da versão: reconstruir pela tela só vale numa instalação de um nó. "
        "Publique a mesma versão de novo pelo caminho de atualização."
    ),
    "repair_release_unavailable": gettext_lazy(
        "O agente não tem mais o plano ou a versão de origem que montaram a versão em uso. Atualize para uma nova "
        "versão ou restaure o backup pela recuperação."
    ),
    "repair_release_mismatch": gettext_lazy(
        "A versão montada de novo não ficou idêntica à registrada, e nada foi trocado. Atualize para uma nova "
        "versão ou restaure o backup pela recuperação."
    ),
    "repair_failed": gettext_lazy("O reparo falhou por um erro interno do agente. Tente de novo."),
    # Settings from the screen (#1238).
    "settings_conflict": gettext_lazy(
        "Os ajustes do agente mudaram desde que esta página foi aberta. Confira os valores atuais e salve de novo."
    ),
    "setting_not_editable": gettext_lazy("Este ajuste só pode ser mudado no arquivo do agente, no servidor."),
    "setting_not_overridden": gettext_lazy("Este ajuste já vem do arquivo do agente."),
    "invalid_settings_revision": gettext_lazy("A página enviou uma revisão inválida. Recarregue e tente de novo."),
    "invalid_settings_file": gettext_lazy(
        "O arquivo de ajustes do agente está ilegível; valem os valores do arquivo do agente. Salve um ajuste para "
        "gravá-lo de novo."
    ),
    "invalid_update_check_interval": gettext_lazy(
        "A verificação de atualizações vai de 15 minutos a 7 dias, ou fica desligada."
    ),
    "invalid_rehearsal_max_bytes": gettext_lazy("O limite do ensaio vai de 1 MB a 1 TB."),
    # Nodes of a cluster from the screen (#1239).
    "node_recently_seen": gettext_lazy(
        "Este nó deu sinal há menos de 5 minutos e não pode ser esquecido. Se ele saiu, espere e tente de novo."
    ),
    "node_not_found": gettext_lazy("Este nó não está mais na lista do cluster."),
    "invalid_node_id": gettext_lazy("Identificador de nó inválido."),
    "cannot_forget_primary": gettext_lazy("O nó primário não pode ser esquecido. Transfira o primário antes."),
    "handover_target_invalid": gettext_lazy(
        "Este nó não pode assumir como primário: precisa estar vivo, ser candidato e não ter problema informado."
    ),
    "handover_target_behind": gettext_lazy(
        "Este nó está em outra versão que o primário. Espere ele alcançar a mesma versão para transferir o primário."
    ),
    "stale_epoch": gettext_lazy("O primário mudou enquanto o pedido era feito. Recarregue a página e tente de novo."),
    "cluster_not_configured": gettext_lazy("Esta instalação tem um nó só."),
    "invalid_auto_rollback": gettext_lazy("O rollback automático só pode ser ligado ou desligado."),
    "invalid_backup_config": gettext_lazy("O modo de backup é interno ou externo; confira os campos enviados."),
    "external_backup_not_acknowledged": gettext_lazy(
        "O backup externo exige confirmar que o banco tem backup contínuo com recuperação a um ponto no tempo."
    ),
    "invalid_recovery_path": gettext_lazy(
        "Cada pasta recuperável precisa do caminho completo (começando por /), sem .. e sem repetir; no máximo 16."
    ),
    "recovery_path_forbidden": gettext_lazy(
        "Uma das pastas é do sistema, do agente ou das versões instaladas: o backup não pode restaurá-la."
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
        "O agente não guarda uma versão anterior para voltar: ele ainda não se atualizou nesta instalação."
    ),
    "deployment_busy": gettext_lazy(
        "O agente está ocupado com outra tarefa. Aguarde alguns instantes e tente de novo."
    ),
    "rolling_not_eligible": gettext_lazy("Este plano não pode trocar nó a nó: ele precisa da janela de manutenção."),
    "follower_prepare_failed": gettext_lazy("Um nó não conseguiu receber o release; nada mudou."),
    "follower_drain_failed": gettext_lazy("Um nó não parou a tempo; a atualização foi desfeita antes das migrations."),
    "follower_cutover_failed": gettext_lazy(
        "Um nó não trocou o release depois das migrations. A manutenção continua: recupere a operação na página "
        "dela ou no console de resgate."
    ),
    "rolling_node_failed": gettext_lazy(
        "Um nó falhou na troca nó a nó e voltou ao release anterior. "
        "Para devolver o primário ao release anterior, recupere a operação na página dela (voltar sem restaurar)."
    ),
    "active_pointer_conflict": gettext_lazy(
        "Os serviços apontam para uma versão diferente da registrada pelo agente (por exemplo, depois de uma troca "
        "nó a nó interrompida). Com o site em manutenção, o console de resgate repõe a versão registrada."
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
        "O primário anterior caiu no meio de uma atualização que já alterou o banco, e o registro dela não está "
        "neste primário: os nós continuam em manutenção. Recupere a operação pelo console de resgate do nó que tem "
        "o registro, ou devolva o papel de primário a ele na página Nós."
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
    # Every other code that reaches the screen (#1240); the remedy of each is in updates_codes.py.
    "locked_wheel_unavailable": gettext_lazy(
        "O pacote não traz uma dependência para a plataforma desta instalação. Peça ao publicador um pacote com "
        "esse alvo."
    ),
    "not_found": gettext_lazy("O item pedido não existe mais ou já foi removido. Recarregue a página."),
    "invalid_agent_response": gettext_lazy(
        "O agente respondeu fora do formato esperado. Tente de novo; se repetir, confira o agente em Diagnóstico."
    ),
    "agent_response_too_large": gettext_lazy(
        "A resposta do agente passou do tamanho que a tela aceita. Tente de novo; se repetir, confira o agente em "
        "Diagnóstico."
    ),
    "invalid_status_ticket": gettext_lazy("O acompanhamento desta página expirou. Recarregue a página."),
    "too_many_forwarded_requests": gettext_lazy(
        "O agente primário está recebendo pedidos demais deste nó. Tente de novo em instantes."
    ),
    "deployment_lock_unavailable": gettext_lazy(
        "Outra tarefa do agente está com a trava de implantação. Aguarde alguns instantes e tente de novo."
    ),
    "idempotency_conflict": gettext_lazy(
        "Este pedido já foi enviado com outro conteúdo. Recarregue a página e confira a operação no Histórico."
    ),
    "stale_execution": gettext_lazy("A operação mudou enquanto o pedido era processado. Recarregue a página."),
    "plan_not_ready": gettext_lazy("O plano ainda não está pronto. Aguarde a prévia terminar e tente de novo."),
    "command_output_too_large": gettext_lazy(
        "Um comando da operação escreveu mais do que o agente guarda e foi interrompido. O log da operação mostra o "
        "começo da saída; tente de novo."
    ),
    "generation_changed": gettext_lazy("A instalação mudou desde a prévia. Prepare a prévia de novo."),
    "migration_plan_changed": gettext_lazy(
        "As migrations da versão mudaram desde a aprovação; nada foi alterado. Prepare a prévia de novo."
    ),
    "stale_approval": gettext_lazy("A aprovação venceu ou é de outra versão do plano. Prepare e aprove de novo."),
    "invalid_preview": gettext_lazy("A prévia guardada está fora do formato deste agente. Prepare a prévia de novo."),
    "already_installed_or_wrong_action": gettext_lazy(
        "A app já está instalada ou a ação pedida não vale para ela. Recarregue a página e escolha de novo."
    ),
    "set_step_not_first": gettext_lazy(
        "O passo pedido não é mais o primeiro do caminho (as fontes ou a instalação mudaram). Recarregue "
        "Atualizações da plataforma."
    ),
    "set_unavailable": gettext_lazy(
        "Não há conjunto com as versões mais novas das apps para este passo. Use Atualizar só o necessário."
    ),
    "set_unsatisfiable": gettext_lazy(
        "Não há, nas fontes, versões das apps que funcionem juntas neste passo. Peça ao publicador da app citada "
        "uma versão compatível."
    ),
    "nothing_to_update": gettext_lazy("O conjunto pedido não muda nenhuma app."),
    "release_inputs_missing": gettext_lazy(
        "O primário não tem mais os pacotes desta versão para entregar ao nó. Prepare a atualização de novo."
    ),
    "unsupported_core_upgrade": gettext_lazy(
        "Não há uma linhagem assinada contínua do núcleo instalado até esta versão. Siga os passos indicados em "
        "Atualizações da plataforma."
    ),
    "dependency_unsatisfied": gettext_lazy(
        "Uma app de que esta depende não está instalada na versão exigida. Instale ou atualize a dependência antes."
    ),
    "application_smoke_failed": gettext_lazy(
        "A versão nova subiu, mas a verificação da aplicação falhou. O log da operação mostra o que falhou; se a "
        "volta automática não aconteceu, recupere a operação na página dela."
    ),
    "database_restore_required": gettext_lazy(
        "Esta operação já alterou o banco: voltar à versão anterior exige restaurar o backup. Escolha restaurar na "
        "recuperação da operação."
    ),
    "external_backup_required": gettext_lazy(
        "Esta operação usou backup externo: restaure o banco pela ferramenta de backup ao ponto indicado e depois "
        "conclua a recuperação na página da operação."
    ),
    "external_restore_incomplete": gettext_lazy(
        "O banco ainda não está no ponto de restauração desta operação. Termine a restauração externa e tente de novo."
    ),
    "new_writes_require_explicit_reconciliation": gettext_lazy(
        "Houve gravações no banco depois da atualização: restaurar o backup as apagaria. Para seguir, confirme por "
        "escrito na recuperação da operação."
    ),
    "recovery_migration_plan_changed": gettext_lazy(
        "As migrations aplicadas não são as aprovadas: concluir a operação não é seguro. Volte à versão anterior "
        "restaurando o backup."
    ),
    "backup_not_available": gettext_lazy(
        "Esta operação não tem backup do agente para restaurar. Volte sem restaurar ou restaure de um backup externo."
    ),
    "backup_invalid": gettext_lazy(
        "O backup desta operação está incompleto ou ilegível e não pode ser restaurado. Volte sem restaurar ou "
        "restaure de um backup externo."
    ),
    "backup_hash_conflict": gettext_lazy(
        "O backup desta operação não confere mais com o registrado e não pode ser restaurado. Volte sem restaurar "
        "ou restaure de um backup externo."
    ),
    "active_release_missing": gettext_lazy(
        "A versão registrada como ativa não está mais nesta instalação. Confira em Diagnóstico; com o site em "
        "manutenção, use o console de resgate."
    ),
    "invalid_state": gettext_lazy(
        "Um registro do agente está ilegível. Confira em Diagnóstico: o agente separa o arquivo e segue no ar."
    ),
    "insufficient_disk_space": gettext_lazy(
        "Não há espaço em disco para esta operação. Libere espaço em Diagnóstico e tente de novo."
    ),
    "local_file_drift": gettext_lazy(
        "Arquivos da versão em uso mudaram fora do agente. Reconstrua a versão em Diagnóstico."
    ),
    "worker_release_mismatch": gettext_lazy(
        "Um serviço respondeu com outra versão que a instalada. Reinicie os serviços em Diagnóstico e tente de novo."
    ),
    "unknown_bundled_app": gettext_lazy(
        "A versão cita uma app first-party que este agente não conhece. Atualize o agente primeiro."
    ),
    "unapproved_catalogue_url": gettext_lazy(
        "O endereço do índice não pertence a uma fonte aprovada. Confira a fonte em Fontes."
    ),
    "invalid_catalogue_source": gettext_lazy("A fonte está fora do formato aceito. Confira-a em Fontes."),
    "suite_package_unavailable": gettext_lazy(
        "O pacote da suíte não está nas fontes verificadas. Confira as fontes ou envie o pacote."
    ),
    "follower_release_mismatch": gettext_lazy(
        "Um nó tem uma cópia desta versão diferente da do primário. Confira o nó na página Nós."
    ),
    "follower_base_mismatch": gettext_lazy(
        "Um nó partiu de outra versão que o primário. Confira o nó na página Nós e espere ele alcançar o primário."
    ),
    "invalid_upload_size": gettext_lazy(
        "O arquivo enviado passa do limite de tamanho do agente ou chegou incompleto. Envie de novo."
    ),
    "unidentified_core_base": gettext_lazy(
        "O núcleo em uso não foi reconhecido nas fontes verificadas. Envie o pacote dele em Enviar pacote."
    ),
    "catalogue_artifact_digest_mismatch": gettext_lazy(
        "O índice aponta para um pacote com outro digest; nada foi instalado. Avise o publicador."
    ),
    "catalogue_artifact_off_origin": gettext_lazy(
        "O índice aponta para um pacote fora da origem da fonte; nada foi instalado. Avise o publicador."
    ),
    "catalogue_artifact_signature_conflict": gettext_lazy(
        "O índice declara assinaturas diferentes para o mesmo pacote; nada foi instalado. Avise o publicador."
    ),
    "catalogue_release_not_unique": gettext_lazy(
        "O índice tem mais de uma entrada para a mesma versão. Avise o publicador."
    ),
    "catalogue_verification_failed": gettext_lazy(
        "O índice da fonte não passou na verificação de assinatura, formato ou validade. Um índice vencido bloqueia "
        "a fonte até o publicador publicá-lo de novo."
    ),
    "catalogue_generation_content_changed": gettext_lazy(
        "O conteúdo do índice mudou sem mudar a geração, e o agente recusa de propósito. Avise o publicador."
    ),
    "component_identity_changed": gettext_lazy(
        "O pacote mudou de identidade em relação ao instalado (nome ou publicador); nada foi instalado."
    ),
    "core_migration_history_modified": gettext_lazy(
        "A versão altera migrations do núcleo já aplicadas; o agente não a instala. Avise o publicador."
    ),
    "migration_history_modified": gettext_lazy(
        "A versão altera migrations já aplicadas; o agente não a instala. Avise o publicador."
    ),
    "retained_schema_hash_conflict": gettext_lazy(
        "Uma biblioteca retida voltou com tabelas diferentes das guardadas; nada foi instalado. Avise o publicador."
    ),
    "unsafe_release_archive": gettext_lazy(
        "O pacote traz caminhos fora do permitido; nada foi instalado. Avise o publicador."
    ),
    "plan_check_invalid": gettext_lazy(
        "A versão respondeu à conferência do plano fora do formato aceito; nada foi instalado. Avise o publicador."
    ),
    "bundled_map_unavailable": gettext_lazy(
        "A versão não informou as apps first-party que traz; nada foi instalado. Avise o publicador."
    ),
    "target_runtime_incompatible": gettext_lazy(
        "A versão não tem pacote para o Python desta instalação. Peça o alvo ao publicador."
    ),
    "unsupported_app_upgrade": gettext_lazy(
        "A app não vai da versão instalada para esta diretamente. Peça ao publicador o caminho entre as duas."
    ),
    "suite_member_dropped": gettext_lazy(
        "A nova versão da suíte deixa de trazer uma app instalada. Remova essa app antes ou fale com o publicador."
    ),
    "suite_member_missing": gettext_lazy("Falta, nas fontes, uma app que a suíte exige. Avise o publicador."),
    "downgrade_forbidden": gettext_lazy("Esta versão é mais antiga que a instalada: o agente não volta versões."),
    "installed_dependents": gettext_lazy("Outras apps instaladas dependem desta. Remova-as ou atualize-as antes."),
    "explicit_reinstall_required": gettext_lazy(
        "Esta versão já está instalada. Para instalá-la de novo, escolha reinstalar."
    ),
    "not_installed_use_install": gettext_lazy("A app não está instalada: instale-a em vez de atualizar."),
    "not_retained": gettext_lazy("A biblioteca não está entre as retidas: não há o que remover."),
    "plan_already_submitted": gettext_lazy("Este plano já foi enviado. Acompanhe a operação no Histórico."),
    "operation_not_recoverable": gettext_lazy("Esta operação não está num estado que a recuperação trata."),
    "operation_superseded": gettext_lazy("Uma operação mais nova já substituiu esta: não há o que recuperar."),
    "no_active_state_conflict": gettext_lazy(
        "A instalação não está presa por divergência da versão ativa: não há o que conferir nem repor."
    ),
    "suite_member": gettext_lazy("Esta app faz parte de uma suíte e só é instalada, atualizada ou removida com ela."),
    "suite_member_kept": gettext_lazy("Remover só parte da suíte deixaria apps dela sozinhas. Remova a suíte inteira."),
    "suite_not_installed": gettext_lazy("A suíte não está instalada."),
    **dict.fromkeys(
        (
            "duplicate_locked_dependency",
            "invalid_requirements_lock",
            "invalid_wheel",
            "missing_core_dependencies",
            "missing_core_wheel",
            "unlocked_dependency",
            "wheel_filename_collision",
            "wheel_set_conflict",
        ),
        gettext_lazy(
            "O conjunto de dependências da versão está inconsistente (lock, wheels ou arquivos repetidos); nada foi "
            "instalado. Avise o publicador."
        ),
    ),
    **dict.fromkeys(
        (
            "suite_identity_conflict",
            "suite_member_digest_mismatch",
            "suite_member_not_declared",
            "suite_member_set_mismatch",
            "suite_signature_invalid",
        ),
        gettext_lazy(
            "O pacote da suíte não confere com as apps que ela declara; nada foi instalado. Avise o publicador."
        ),
    ),
}


# Why an agent build or start failed (#1236): the ``cause`` detail and the code of a failed start.
BUILD_CAUSE_TEXT = {
    "no_space": gettext_lazy("Falta espaço em disco para o agente: libere espaço em Diagnóstico."),
    "no_compatible_wheel": gettext_lazy(
        "O pacote não traz uma dependência compatível com a plataforma do agente; use o pacote certo para ela."
    ),
    "hash_mismatch": gettext_lazy("Um arquivo do pacote não confere com a lista assinada; envie o pacote de novo."),
    "missing_dependency": gettext_lazy("Falta uma dependência do agente no pacote; o pacote está incompleto."),
    "venv_failed": gettext_lazy("Não foi possível criar o ambiente Python do agente novo."),
    "timeout": gettext_lazy("A montagem passou do tempo limite; tente de novo."),
    "version_mismatch": gettext_lazy("O agente montado informou outra versão que a do pacote."),
    "selfcheck_journal_unreadable": gettext_lazy("O código novo não lê o registro de operações desta instalação."),
    "selfcheck_plans_unreadable": gettext_lazy("O código novo não lê os planos guardados nesta instalação."),
    "selfcheck_active_unreadable": gettext_lazy("O código novo não lê o registro do release ativo."),
    "selfcheck_socket_failed": gettext_lazy("O código novo não conseguiu abrir o canal de controle."),
    "storage_root_missing": gettext_lazy("O diretório de estado do agente não existe."),
    "config_invalid": gettext_lazy("O código novo recusou a configuração do agente."),
}


def build_cause_text(details):
    """The sentence of the first ``cause`` detail (#1236); None for none or an unknown one."""
    for item in details or ():
        cause = item.get("cause") if isinstance(item, dict) else None
        if cause in BUILD_CAUSE_TEXT:
            return str(BUILD_CAUSE_TEXT[cause])
    return None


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
    "restore_lock_capacity": gettext_lazy(
        "A restauração precisa de {required} travas e o PostgreSQL garante {found}. Use {setting} = {suggested}."
    ),
    # What an app asks of the instance (#1546); ``reason`` is the app's own sentence.
    "requirement_setting_missing": gettext_lazy("Falta {setting}, exigida por {component}. {reason}"),
    "requirement_setting_invalid": gettext_lazy(
        "O valor de {setting} não é aceito, e ela é exigida por {component}. {reason}"
    ),
    "requirement_environment_missing": gettext_lazy(
        "Falta a variável de ambiente {setting}, exigida por {component}. {reason} Defina-a nos serviços da "
        "aplicação e do agente e recrie os containers."
    ),
    "resolution_too_complex": gettext_lazy(
        "Há combinações demais para escolher as versões das apps; atualize algumas apps antes do núcleo."
    ),
}


class _Missing(dict):
    def __missing__(self, key):
        return "—"


def _check_sentence(detail):
    """The message and the hint of a check of the new version (#1545), and its code for docs/checks.md."""
    said = [detail[key] for key in ("message", "hint", "component") if detail.get(key)]
    return " · ".join(said) or gettext("O log diz qual conferência falhou.")


def describe_problems(details):
    """Operator-facing text for the agent's closed problem shape; values stay autoescaped."""
    problems = []
    for detail in details:
        values = _Missing(detail)
        values["path"] = " → ".join(detail.get("path", ())) or "—"
        text = PROBLEM_TEXT.get(detail["code"], gettext("Problema de dependência: {code} em {component}."))
        problems.append(
            {
                "code": detail["code"],
                "setting": detail.get("setting") if detail["code"].startswith("requirement_setting_") else None,
                "text": _check_sentence(detail) if detail["code"] == "configuration_error" else text.format_map(values),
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
        "O agente deste nó informou um problema (%(code)s); confira em Diagnóstico."
    ) % {"code": code}


def _text(value, maximum=200):
    return value if isinstance(value, str) and 0 < len(value) <= maximum else None


# The command logs of a run (#1232, #1492): what each file of the agent, named after the code its
# command would fail with, is about. A code without a name shows itself.
LOG_STEP_TEXT = {
    "agent_check": gettext_lazy("Conferência do agente novo"),
    "agent_install": gettext_lazy("Instalação do agente novo"),
    "agent_selfcheck": gettext_lazy("Teste do agente novo"),
    "agent_venv": gettext_lazy("Ambiente do agente novo"),
    "backup_failed": gettext_lazy("Backup do banco"),
    "backup_invalid": gettext_lazy("Conferência do backup"),
    "backup_rehearsal_failed": gettext_lazy("Ensaio da restauração do backup"),
    "bundled_map_unavailable": gettext_lazy("Aplicativos do núcleo"),
    "catalogue_sync_failed": gettext_lazy("Catálogo de tabelas"),
    "collectstatic_failed": gettext_lazy("Arquivos estáticos"),
    "configuration_check_failed": gettext_lazy("Conferência da configuração"),
    "database_check_failed": gettext_lazy("Conferência do banco"),
    "deployment_checks_failed": gettext_lazy("Conferência da configuração da versão nova"),
    "dependencies_failed": gettext_lazy("Instalação das bibliotecas"),
    "dependency_conflict": gettext_lazy("Conferência das bibliotecas"),
    "infrastructure_export_failed": gettext_lazy("Conferência das regras do banco"),
    "migration_failed": gettext_lazy("Mudanças no banco"),
    "migration_graph_failed": gettext_lazy("Lista das mudanças no banco"),
    "open_sessions_unread": gettext_lazy("Conexões abertas no banco"),
    "plan_check_failed": gettext_lazy("Conferência do plano"),
    "rehearsal_cleanup_failed": gettext_lazy("Limpeza do ensaio"),
    "rehearsal_dump_failed": gettext_lazy("Cópia do banco para o ensaio"),
    "rehearsal_migration_failed": gettext_lazy("Ensaio das mudanças no banco"),
    "rehearsal_restore_failed": gettext_lazy("Banco do ensaio"),
    "rehearsal_schema_failed": gettext_lazy("Conferência do ensaio"),
    "restore_failed": gettext_lazy("Restauração do backup"),
    "restore_point_check_failed": gettext_lazy("Conferência do ponto de restauração"),
    "restore_point_failed": gettext_lazy("Ponto de restauração"),
    "restored_bindings_failed": gettext_lazy("Conferência do banco restaurado"),
    "restored_checks_failed": gettext_lazy("Conferência da versão restaurada"),
    "restored_infrastructure_failed": gettext_lazy("Conferência das regras do banco restaurado"),
    "restored_schema_failed": gettext_lazy("Conferência das tabelas restauradas"),
    "schema_check_failed": gettext_lazy("Conferência das tabelas"),
    "schema_export_failed": gettext_lazy("Leitura das tabelas"),
    "state_sync_failed": gettext_lazy("Registro dos aplicativos instalados"),
    "static_checks_failed": gettext_lazy("Conferência da versão nova"),
    "target_python_unavailable": gettext_lazy("Versão do Python"),
    "venv_failed": gettext_lazy("Ambiente da versão nova"),
}


# The agent's diagnostics (#1233): what each check looks at, and a sentence for each code.
DIAGNOSTIC_CHECK_TEXT = {
    "disk_space": gettext_lazy("Espaço em disco"),
    "permissions": gettext_lazy("Arquivos privados do agente"),
    "active_pointer": gettext_lazy("Versão em uso"),
    "release_drift": gettext_lazy("Arquivos da versão em uso"),
    "maintenance": gettext_lazy("Manutenção"),
    "quarantine": gettext_lazy("Arquivos de estado"),
    "preparation": gettext_lazy("Preparação de prévia"),
    "services": gettext_lazy("Serviços da aplicação"),
    "database": gettext_lazy("Banco de dados e backup"),
    "sources": gettext_lazy("Fontes de releases"),
    "agent": gettext_lazy("Agente de deployment"),
    "environment": gettext_lazy("Variáveis do ambiente"),
    "cluster": gettext_lazy("Nós do cluster"),
}
DIAGNOSTIC_TEXT = {
    "ok": gettext_lazy("Sem problemas."),
    "low_disk_space": gettext_lazy(
        "Restam {free_mb} MB livres, e o backup antes de cada atualização precisa de pelo menos {minimum_mb} MB. "
        "Apague versões antigas e backups vencidos."
    ),
    "private_files_exposed": gettext_lazy(
        "{count} arquivos ou pastas privados do agente podem ser lidos por outros usuários do servidor. "
        "Corrija as permissões na infraestrutura (volume do agente)."
    ),
    "not_initialized": gettext_lazy("O agente ainda não registrou nenhuma versão em uso."),
    "active_pointer_conflict": gettext_lazy(
        "Os serviços apontam para uma versão diferente da registrada pelo agente. O console de resgate repõe a "
        "versão registrada."
    ),
    "local_file_drift": gettext_lazy(
        "Arquivos da versão em uso foram alterados fora do agente, e nenhuma atualização é aceita assim. "
        "Reconstrua a versão em uso a partir dos pacotes conferidos."
    ),
    "maintenance_on": gettext_lazy(
        "O site está em manutenção e há {count} operação aguardando recuperação. Recupere-a na página da operação "
        "ou no console de resgate."
    ),
    "maintenance_without_operation": gettext_lazy(
        "O site está em manutenção sem nenhuma operação que possa encerrá-la. O console de resgate confere o estado "
        "e encerra a manutenção."
    ),
    "state_quarantined": gettext_lazy(
        "{count} arquivos de estado ilegíveis foram guardados em quarentena nos últimos dias; o agente seguiu sem eles."
    ),
    "preparation_running": gettext_lazy("Uma prévia está sendo preparada."),
    "preparation_stuck": gettext_lazy(
        "Uma prévia está em preparação há mais de 15 minutos e impede qualquer outra. Cancele-a e prepare de novo."
    ),
    "services_unknown": gettext_lazy(
        "Os serviços da aplicação não informaram o estado deles ao agente. Confira na infraestrutura se o "
        "inicializador dos containers está rodando."
    ),
    "services_failed": gettext_lazy("{count} serviços da aplicação falharam ao iniciar. Reinicie os serviços."),
    "services_stopped": gettext_lazy(
        "{count} serviços da aplicação estão parados sem manutenção ligada. Reinicie os serviços."
    ),
    "not_on_followers": gettext_lazy("O banco é conferido pelo nó primário."),
    "sources_unavailable": gettext_lazy(
        "{count} fontes de releases não responderam na última consulta. Confira as fontes."
    ),
    "agent_fallback": gettext_lazy(
        "Este nó voltou ao agente da imagem porque a versão instalada pela tela não ficou no ar. Atualize ou volte "
        "o agente em Visão geral."
    ),
    "agent_boot_error": gettext_lazy(
        "A última partida do agente falhou. O motivo aparece no cartão do agente, em Visão geral."
    ),
    "environment_refused": gettext_lazy(
        "Na última partida, o agente recusou as variáveis do container e manteve a configuração anterior. "
        "Corrija as variáveis na infraestrutura."
    ),
    "environment_kept": gettext_lazy(
        "{count} ajustes feitos à mão no arquivo do agente prevaleceram sobre as variáveis do container."
    ),
    "single_node": gettext_lazy("Instalação de um nó só."),
    "cluster_problem": gettext_lazy("Um nó do cluster informou um problema. Veja os nós em Visão geral."),
    "check_failed": gettext_lazy("Esta verificação falhou. Tente de novo; se continuar, veja o log do agente."),
    "check_timeout": gettext_lazy("Esta verificação não terminou a tempo. Tente de novo."),
}
# The repairs of #1234, for the history and the confirmations.
REPAIR_TEXT = {
    "prune": gettext_lazy("Apagar versões antigas e backups vencidos"),
    "cancel_preparation": gettext_lazy("Cancelar a preparação"),
    "restart_services": gettext_lazy("Reiniciar os serviços"),
    "repair_release": gettext_lazy("Reconstruir a versão em uso"),
}


def diagnostic_sentence(code, data):
    """The sentence of a diagnostic code with its numbers; an agent code falls back to its error text."""
    text = DIAGNOSTIC_TEXT.get(code) or ERROR_TEXT.get(code)
    if text is None:
        return gettext("O agente informou um problema (%(code)s).") % {"code": code}
    values = {key: value for key, value in (data or {}).items() if type(value) is int}
    try:
        return str(text).format_map(values) if "{" in str(text) else str(text)
    except (KeyError, ValueError):
        return gettext("O agente informou um problema (%(code)s).") % {"code": code}


# The agent's operational settings (#1238): what each one does.
AGENT_SETTING_TEXT = {
    "auto_rollback": (
        gettext_lazy("Rollback automático"),
        gettext_lazy("Se uma atualização falhar antes de o tráfego voltar, o agente volta à versão anterior sozinho."),
    ),
    "backup": (
        gettext_lazy("Backup antes da atualização"),
        gettext_lazy("Interno: o agente copia o banco antes de migrar. Externo: a infraestrutura cuida do backup."),
    ),
    "recovery_paths": (
        gettext_lazy("Pastas recuperáveis"),
        gettext_lazy("Pastas de arquivos copiadas no backup e restauradas com ele."),
    ),
    "update_check_interval": (
        gettext_lazy("Verificação de atualizações"),
        gettext_lazy("De quanto em quanto tempo o agente consulta as fontes sozinho."),
    ),
    "rehearsal_max_bytes": (
        gettext_lazy("Limite do ensaio de migração"),
        gettext_lazy("O ensaio roda as migrations numa cópia do banco antes da aprovação, até este tamanho."),
    ),
}
SETTING_ORIGIN_TEXT = {
    "screen": gettext_lazy("Esta tela"),
    "file": gettext_lazy("Arquivo do agente"),
    "default": gettext_lazy("Padrão"),
}


def setting_display(key, value):
    """A setting's value in words; never more than the agent sent."""
    if value is None:
        return "—"
    if key == "auto_rollback":
        return gettext("Ligado") if value else gettext("Desligado")
    if key == "update_check_interval":
        if value == 0:
            return gettext("Desligada")
        hours = value / 3600
        return (
            gettext("A cada %(hours)s horas") % {"hours": f"{hours:g}"}
            if value % 3600 == 0 or value >= 3600
            else (gettext("A cada %(minutes)s minutos") % {"minutes": value // 60})
        )
    if key == "rehearsal_max_bytes":
        return gettext("%(mb)s MB") % {"mb": value // (1024 * 1024)}
    if key == "recovery_paths":
        return ", ".join(value) if value else gettext("Nenhuma")
    if key == "backup":
        mode = gettext("Interno") if value.get("mode") == "pg_dump" else gettext("Externo")
        point = (
            gettext("com ponto de restauração") if value.get("restore_point") else gettext("sem ponto de restauração")
        )
        return f"{mode}, {point}"
    return str(value)
