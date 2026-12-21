from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_system.tabledefinition",
        gettext_lazy("Catálogo de tabelas"),
        gettext_lazy("Inventário físico classificado, finalidade e contrato de segurança de cada tabela."),
        scope="global",
    ),
    CoreTable(
        "sk_system.fielddefinition",
        gettext_lazy("Catálogo de campos"),
        gettext_lazy("Inventário físico de colunas, tipos, relações e sensibilidade de cada tabela."),
        scope="global",
    ),
    CoreTable(
        "sk_system.appsecret",
        gettext_lazy("Segredos de apps"),
        gettext_lazy("Token ou segredo que a organização grava para uma app; cifrado, só de escrita (#1202)."),
        scope="organization",
        sensitive_fields=("value",),
    ),
    CoreTable(
        "sk_system.instanceappsecret",
        gettext_lazy("Segredos de apps da instância"),
        gettext_lazy(
            "Segredo que a plataforma grava para uma app, comum a todas as organizações; cifrado, só de escrita (#1208)."
        ),
        scope="global",
        sensitive_fields=("value",),
    ),
    CoreTable(
        "sk_system.appinstallation",
        gettext_lazy("Apps organizacionais"),
        gettext_lazy("Ativação e configuração declarada de extensões por organização."),
        scope="organization",
        sensitive_fields=("configuration",),
        read_fields=("app_label",),
    ),
    CoreTable(
        "sk_system.suiteconfiguration",
        gettext_lazy("Configuração de suítes"),
        gettext_lazy("Configuração comum de uma suíte instalada, por organização, lida pelos membros."),
        scope="organization",
        sensitive_fields=("configuration",),
    ),
    CoreTable(
        "sk_system.appavailability",
        gettext_lazy("Disponibilidade de apps"),
        gettext_lazy("Portão da plataforma: app disponível para todas as organizações ou só para as selecionadas."),
        scope="global",
    ),
    CoreTable(
        "sk_system.apporganizationgrant",
        gettext_lazy("Concessões de apps"),
        gettext_lazy("Organização admitida pela plataforma a uma app em modo selecionado."),
        scope="global",
    ),
    CoreTable(
        "sk_system.organizationlimitoverride",
        gettext_lazy("Ajustes de limites"),
        gettext_lazy("Bônus ou limite fixo de uma métrica numa organização, definido pela plataforma com motivo."),
        scope="global",
    ),
    CoreTable(
        "sk_system.instanceidentity",
        gettext_lazy("Identidade da instância"),
        gettext_lazy("Identificador estável desta base, com nome e finalidade, usado pela API de gestão."),
        scope="global",
    ),
    CoreTable(
        "sk_system.appbundle",
        gettext_lazy("Pacotes"),
        gettext_lazy("Pacote base ou add-on do produto: apps, usuários e MB incluídos, definidos pela plataforma."),
        scope="global",
    ),
    CoreTable(
        "sk_system.organizationbundle",
        gettext_lazy("Pacote base das organizações"),
        gettext_lazy("O pacote base (nível) de cada organização, com a troca agendada, se houver."),
        scope="global",
    ),
    CoreTable(
        "sk_system.organizationaddon",
        gettext_lazy("Add-ons das organizações"),
        gettext_lazy("Os add-ons contratados por cada organização, com a saída agendada, se houver."),
        scope="global",
    ),
    CoreTable(
        "sk_system.componentinstallation",
        gettext_lazy("Componentes instalados"),
        gettext_lazy("Versão e procedência global do release confirmado."),
        scope="global",
    ),
    CoreTable(
        "sk_system.deploymentoperation",
        gettext_lazy("Operações de deployment"),
        gettext_lazy("Plano aprovado e resultado auditado de instalação, atualização e desinstalação."),
        scope="global",
        sensitive_fields=("plan", "result"),
    ),
    CoreTable(
        "sk_system.nativeclientrelease",
        "Releases de clientes nativos",
        "Feeds verificados (Ed25519 e SHA-256) de cada cliente nativo, por canal e sistema; bytes no storage.",
        scope="global",
    ),
    CoreTable(
        "sk_system.nativeclientchannel",
        "Canais de clientes nativos",
        "Versão mínima exigida de cada canal de um cliente nativo, definida pelo operador de releases.",
        scope="global",
    ),
    CoreTable(
        "sk_system.nativeclientsync",
        "Sincronizações de clientes nativos",
        "Resultado de cada feed sincronizado: publicado, recusado (código) ou falha da fonte.",
        scope="global",
    ),
    CoreTable(
        "sk_system.helpscope",
        gettext_lazy("Escopo da Ajuda"),
        gettext_lazy(
            "Apps efetivas e administração de cada membro numa organização, só rótulos de apps; lida pela própria pessoa."
        ),
        scope="organization",
    ),
    CoreTable(
        "sk_system.recentaccess",
        gettext_lazy("Acessos recentes"),
        gettext_lazy(
            "Identificadores e horários dos registros abertos recentemente por cada pessoa na organização; sem rótulo, detalhe nem URL."
        ),
        scope="organization",
    ),
)
