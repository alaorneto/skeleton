"""The sentences of the agent's codes about one configuration on several nodes (#1528-#1531).

Part of ``ERROR_TEXT`` (``updates_text``), in a file of its own: the preparation, the inclusion of a node
and the rotation of the master key say each cause here once.
"""

from django.utils.translation import gettext_lazy

NODES_ERROR_TEXT = {
    # The configuration (#1528).
    "instance_conflict": gettext_lazy(
        "A configuração mudou depois que esta página abriu. Atualize a página e confira os valores antes de gravar."
    ),
    "invalid_instance_change": gettext_lazy(
        "A mudança tem um valor que a configuração não aceita. Atualize a página e grave o valor de novo."
    ),
    "unknown_instance_key": gettext_lazy(
        "O agente deste nó não conhece uma das chaves enviadas. Atualize os agentes dos nós e tente de novo."
    ),
    "instance_not_ready": gettext_lazy(
        "O agente primário ainda prepara a configuração da instância. Tente de novo em alguns segundos."
    ),
    "instance_not_replicated": gettext_lazy("Esta instalação não reparte a configuração entre vários nós."),
    "instance_key_required": gettext_lazy("Esta chave é obrigatória: grave um novo valor em vez de voltar ao padrão."),
    "instance_key_rotating": gettext_lazy(
        "A chave mestra está sendo trocada nos nós. Espere a troca terminar para mudar a configuração."
    ),
    "instance_key_mismatch": gettext_lazy(
        "A chave mestra deste nó não é a da instância, e ele não lê os segredos. Esqueça o nó e inclua-o de novo."
    ),
    "instance_key_missing": gettext_lazy(
        "Este nó não tem a chave mestra da instância, e sem ela não lê os segredos. Esqueça o nó e inclua-o de novo."
    ),
    "instance_ca_private_key": gettext_lazy(
        "O arquivo da CA traz uma chave privada. Deixe nele só o certificado da CA."
    ),
    "instance_ca_unreadable": gettext_lazy(
        "O agente não consegue ler o arquivo de SKELETON_CA_FILE. Deixe-o legível para todos (chmod 644) e reinicie o "
        "agente."
    ),
    "node_key_unreadable": gettext_lazy("Este nó não lê a própria chave de entrada. Esqueça o nó e inclua-o de novo."),
    "invalid_node_key": gettext_lazy(
        "A chave de entrada deste nó não é válida. Esqueça o nó e inclua-o de novo com outro código."
    ),
    "sealed_value_unreadable": gettext_lazy(
        "Este nó não abriu um valor cifrado para ele. Esqueça o nó e inclua-o de novo."
    ),
    "instance_revision_missing": gettext_lazy(
        "A revisão da configuração não está mais guardada. Atualize a página e grave os valores de novo."
    ),
    "instance_database_unreachable": gettext_lazy(
        "O nó não alcançou o banco de dados com o endereço gravado. Confira o endereço, a senha e a rede deste nó até o banco."
    ),
    "instance_cache_unreachable": gettext_lazy(
        "O nó não alcançou o Redis com o endereço gravado. Confira o endereço, a senha e a rede deste nó até o Redis."
    ),
    "instance_not_applied": gettext_lazy(
        "Este nó ainda não está com a configuração da instância. O agente tenta de novo a cada minuto."
    ),
    # What another node needs (#1529).
    "node_mode_single": gettext_lazy(
        "Esta instalação é de um nó só. Para crescer, passe os serviços para o arquivo compose.node.yaml, como explica o guia de alta disponibilidade."
    ),
    "database_missing": gettext_lazy("O endereço do banco não está na configuração. Grave DATABASE_URL."),
    "database_local": gettext_lazy(
        "O endereço só existe dentro desta máquina. Mude DATABASE_URL para um que os outros nós alcancem."
    ),
    "database_without_tls": gettext_lazy("A conexão não exige TLS. Acrescente sslmode=verify-full a DATABASE_URL."),
    "database_ca_path": gettext_lazy(
        "O endereço usa um arquivo de CA que só existe neste nó. Em DATABASE_URL, use sslrootcert=/instance/ca.crt."
    ),
    "cache_missing": gettext_lazy("O endereço do Redis não está na configuração. Grave CACHE_URL."),
    "cache_not_redis": gettext_lazy("O cache não é um Redis, e os nós precisam dividir o mesmo. Mude CACHE_URL."),
    "cache_local": gettext_lazy(
        "O endereço só existe dentro desta máquina. Mude CACHE_URL para um que os outros nós alcancem."
    ),
    "cache_without_tls": gettext_lazy("A conexão não usa TLS. Troque redis:// por rediss:// em CACHE_URL."),
    "cache_ca_path": gettext_lazy(
        "O endereço usa um arquivo de CA que só existe neste nó. Em CACHE_URL, use ssl_ca_certs=/instance/ca.crt."
    ),
    "files_local": gettext_lazy(
        "Ficam no disco desta máquina. Passe-os para o S3, ou monte um volume compartilhado e ligue SKELETON_FILES_SHARED."
    ),
    "files_unwritable": gettext_lazy(
        "O agente não grava na pasta dos anexos e não consegue provar que os nós veem a mesma. Confira as permissões do volume."
    ),
    "node_agents_old": gettext_lazy("Um dos agentes ainda não sabe receber um nó. Atualize os agentes."),
    "node_credential_missing": gettext_lazy("Ainda não informada."),
    "agent_role_refused": gettext_lazy(
        "O banco não aceitou esta senha para a role skeleton_agent. Confira a senha e se a role foi criada."
    ),
    "agent_role_privileges": gettext_lazy(
        "A role tem mais poder do que um nó seguidor pode ter. Use a role skeleton_agent, criada pelo script das roles do banco."
    ),
    # The inclusion (#1530).
    "node_preparation_incomplete": gettext_lazy(
        "A instância ainda não pode receber outro nó. Resolva o que falta na lista da página Nós."
    ),
    "node_already_admitted": gettext_lazy("Já existe um nó com este nome. Escolha outro, ou esqueça o antigo antes."),
    "node_join_running": gettext_lazy("Um nó está entrando agora. Espere ele terminar, ou cancele a inclusão dele."),
    "node_join_limit": gettext_lazy("Há inclusões demais em andamento. Cancele as que não vai usar."),
    "node_join_invalid": gettext_lazy(
        "O pedido de código não foi entendido pelo agente. Atualize a página e tente de novo."
    ),
    "node_join_selector_taken": gettext_lazy("Não foi possível criar um código agora. Tente de novo."),
    "node_join_ended": gettext_lazy("Este código venceu, foi cancelado ou já foi usado. Gere outro."),
    "node_join_changed": gettext_lazy(
        "O pedido mudou depois que a página abriu. Compare de novo a impressão antes de aprovar."
    ),
    "join_refused": gettext_lazy("O código está errado, venceu, já foi usado ou foi cancelado. Gere outro."),
    "node_join_attempts": gettext_lazy("Cancelado depois de cinco tentativas com o código errado. Gere outro."),
    "node_join_silent": gettext_lazy(
        "O nó recebeu a configuração e não deu sinal em uma hora. Veja o log do agente dele e gere outro código."
    ),
    "node_join_taken": gettext_lazy(
        "O servidor buscou a configuração da instância e não entrou. Se você não o reconhece, gire a chave mestra e "
        "troque as senhas que ela guarda."
    ),
    "node_join_package_invalid": gettext_lazy(
        "O nó novo não leu os dados recebidos. Confira se ele usa a imagem mais nova e gere outro código."
    ),
    "node_join_database_unreachable": gettext_lazy(
        "O nó novo não alcançou o banco. Corrija a rede e gere outro código."
    ),
    "node_join_cache_unreachable": gettext_lazy("O nó novo não alcançou o Redis. Corrija a rede e gere outro código."),
    "node_join_files_unreachable": gettext_lazy(
        "O nó novo não alcançou o serviço S3 dos anexos. Corrija a rede e gere outro código."
    ),
    "node_join_files_local": gettext_lazy(
        "O nó novo não vê a pasta de anexos da instância. Monte nele o volume compartilhado e gere outro código."
    ),
    "node_join_configuration_unreadable": gettext_lazy(
        "O nó novo não abriu a configuração com a chave recebida. Gere outro código."
    ),
    "node_join_write_failed": gettext_lazy(
        "O nó novo não conseguiu gravar a configuração. Confira o espaço e as permissões dos volumes dele."
    ),
    "node_join_failed": gettext_lazy("A entrada parou por um erro inesperado. Veja o log do agente do nó novo."),
    # Who belongs, and the rotation of the key (#1531).
    "node_not_admitted": gettext_lazy(
        "Este nó foi esquecido e não faz mais parte da instância. Para voltar, inclua-o com outro código."
    ),
    "node_join_state_unreadable": gettext_lazy(
        "Este nó não lê o que recebeu ao entrar na instância. Esqueça o nó e inclua-o de novo."
    ),
    "instance_change_pending": gettext_lazy(
        "Há uma mudança gravada e ainda não aplicada. Aplique ou descarte a mudança antes de girar a chave."
    ),
}
