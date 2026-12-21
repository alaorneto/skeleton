from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_appearance.instancetheme",
        gettext_lazy("Temas da instância"),
        gettext_lazy(
            "Catálogo de temas da instância inteira: personalizados (cor, raio, fonte e CSS) e pacotes instalados."
        ),
        scope="global",
        sensitive_fields=("package_files",),
    ),
    CoreTable(
        "sk_appearance.instancebrand",
        gettext_lazy("Marca da instância"),
        gettext_lazy("Linha única com o nome do produto, o rodapé, as imagens e o tema ativo da instância."),
        scope="global",
        sensitive_fields=("logo_key", "logo_dark_key", "icon_key"),
    ),
    CoreTable(
        "sk_appearance.instancepage",
        gettext_lazy("Página inicial da instância"),
        gettext_lazy("Página pública em blocos de texto que quem não entrou vê na raiz da plataforma."),
        scope="global",
    ),
    CoreTable(
        "sk_appearance.landingpackage",
        gettext_lazy("Landing pages enviadas"),
        gettext_lazy("Pacotes de landing page que o administrador da plataforma enviou, com HTML, CSS e JavaScript."),
        scope="global",
        sensitive_fields=("files",),
    ),
)
