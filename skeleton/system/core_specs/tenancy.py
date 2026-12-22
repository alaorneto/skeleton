from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_tenancy.organization",
        gettext_lazy("Organizações"),
        gettext_lazy("Fronteira de isolamento organizacional e estado de disponibilidade."),
        scope="global",
    ),
    CoreTable(
        "sk_tenancy.membership",
        gettext_lazy("Membros"),
        gettext_lazy("Vínculo de uma identidade a uma organização; sua remoção revoga acesso local."),
        scope="organization",
        read_fields=("user",),
    ),
    CoreTable(
        "sk_tenancy.invitation",
        gettext_lazy("Convites"),
        gettext_lazy("Admissão de uso único, vinculada ao email, à organização e ao papel."),
        scope="organization",
        sensitive_fields=("token_digest",),
        personal_fields=("name",),
    ),
    CoreTable(
        "sk_tenancy.invitationgroup",
        gettext_lazy("Grupos do convite"),
        gettext_lazy("Grupo em que a pessoa entra ao aceitar o convite; some com o convite aceito ou revogado."),
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.organizationsettings",
        gettext_lazy("Configurações da organização"),
        gettext_lazy("Nome de exibição, idioma e fuso padrão e marca da organização, editados pelo administrador."),
        scope="organization",
        sensitive_fields=("logo_key", "icon_key"),
    ),
    CoreTable(
        "sk_tenancy.externalaccesspolicy",
        gettext_lazy("Política do portal externo"),
        gettext_lazy("Se a organização abre o portal a pessoas externas; sem linha, desligado."),
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.externalaccess",
        gettext_lazy("Acessos externos"),
        gettext_lazy("Pessoa que acessa o portal da organização sem ser membro; não conta como assento."),
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.externalsignuppolicy",
        gettext_lazy("Inscrição no portal externo"),
        gettext_lazy("Se uma app abre a inscrição de pessoas externas no portal; sem linha, desligada."),
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.externalsignup",
        gettext_lazy("Inscrições no portal externo"),
        gettext_lazy("Pessoa admitida no portal pela inscrição de uma app, sem os dados que ela informou."),
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.externalinvitation",
        gettext_lazy("Convites do portal externo"),
        gettext_lazy("Convite de uma pessoa externa ao portal, emitido para um registro de uma app."),
        scope="organization",
        sensitive_fields=("token_digest", "code_digest"),
        personal_fields=("email", "phone"),
    ),
    CoreTable(
        "sk_tenancy.organizationadmissionpolicy",
        "Política de admissão",
        "Como pessoas de fora pedem para entrar na organização; sem linha, tudo desligado.",
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.organizationdirectoryentry",
        "Diretório de organizações",
        "Índice global de quem aparece em /join/ e aceita pedidos, espelhado da política de admissão.",
        scope="global",
    ),
    CoreTable(
        "sk_tenancy.joinlink",
        "Links de ingresso",
        "Links multiuso revogáveis; só o resumo SHA-256 do token é guardado.",
        scope="organization",
        sensitive_fields=("token_digest",),
    ),
    CoreTable(
        "sk_tenancy.verifieddomain",
        "Domínios verificados",
        "Domínios de email que a organização prova controlar por DNS; admitem quem confirma email do domínio.",
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.domainclaim",
        "Posse de domínios",
        "Índice global de qual organização verificou cada domínio, lido antes de haver tenant.",
        scope="global",
    ),
    CoreTable(
        "sk_tenancy.organizationsite",
        "Endereços de organizações",
        "Índice global das organizações com endereço próprio ligado e da marca que o administrador publicou.",
        scope="global",
        sensitive_fields=("logo_key", "icon_key"),
    ),
    CoreTable(
        "sk_tenancy.organizationsettinglock",
        "Travas de configuração",
        "Configuração de uma organização fixada pela plataforma, com o valor e o motivo; a organização não a muda.",
        scope="global",
    ),
    CoreTable(
        "sk_tenancy.organizationprovisioningrule",
        "Política das organizações novas",
        "Valor inicial, travado ou exigido na criação, que a plataforma define para toda organização nova.",
        scope="global",
    ),
    CoreTable(
        "sk_tenancy.organizationsignup",
        "Cadastros de organizações",
        "Organização criada pela própria pessoa no cadastro, com o pacote escolhido; base do teto por pessoa.",
        scope="global",
    ),
    CoreTable(
        "sk_tenancy.organizationpage",
        gettext_lazy("Páginas da organização"),
        gettext_lazy(
            "Página pública e início interno da organização, em blocos de texto, editados pelo administrador."
        ),
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.organizationsitepage",
        gettext_lazy("Páginas públicas de organizações"),
        gettext_lazy("Índice global da página pública publicada de cada organização com endereço próprio ligado."),
        scope="global",
    ),
    CoreTable(
        "sk_tenancy.sitedomain",
        "Domínios próprios",
        "Domínios que a organização prova controlar por DNS para servir o seu endereço próprio.",
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.sitedomainclaim",
        "Posse de domínios próprios",
        "Índice global de qual organização comprovou cada domínio próprio, lido pela validação do host.",
        scope="global",
    ),
    CoreTable(
        "sk_tenancy.identityprovideradmission",
        "Admissão por provedor de identidade",
        "Regras da organização para o seu provedor: JIT, aprovação, papel padrão e domínios permitidos.",
        scope="organization",
    ),
    CoreTable(
        "sk_tenancy.joinrequest",
        "Solicitações de ingresso",
        "Pedido de uma pessoa para entrar; a aprovação cria o vínculo com o papel indicado.",
        scope="organization",
    ),
)
