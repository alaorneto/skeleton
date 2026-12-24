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
}
