from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_files.attachment",
        gettext_lazy("Anexos"),
        gettext_lazy("Metadados de arquivos anexados a registros; os bytes ficam no armazenamento privado."),
        scope="organization",
        sensitive_fields=("storage_key",),
    ),
    CoreTable(
        "sk_files.storageusage",
        gettext_lazy("Uso de armazenamento"),
        gettext_lazy("Bytes dos anexos vivos de cada organização, contador da cota sob lock."),
        scope="organization",
    ),
    CoreTable(
        "sk_files.storagequota",
        gettext_lazy("Cotas de armazenamento"),
        gettext_lazy("Cota de anexos definida pela plataforma para uma organização; sem ela vale o padrão."),
        scope="global",
    ),
    CoreTable(
        "sk_files.storagelocation",
        gettext_lazy("Locais de armazenamento"),
        gettext_lazy("Bucket S3 (ou diretório de teste) da plataforma; a chave secreta é cifrada e nunca exibida."),
        scope="global",
        sensitive_fields=("access_key_id", "secret_access_key"),
    ),
    CoreTable(
        "sk_files.organizationstorage",
        gettext_lazy("Armazenamento das organizações"),
        gettext_lazy("Local de armazenamento que guarda os arquivos de uma organização; sem ele, o da instância."),
        scope="global",
    ),
)
