from django.utils.translation import gettext_lazy

from . import CoreTable

TABLES = (
    CoreTable(
        "sk_billing.product",
        gettext_lazy("Produtos de cobrança"),
        gettext_lazy("O lado de cobrança de um pacote: pacote base ou add-on, um por pacote."),
        scope="global",
    ),
    CoreTable(
        "sk_billing.price",
        gettext_lazy("Preços"),
        gettext_lazy(
            "Versões do preço mensal de um pacote por moeda, com usuário e MB adicionais; os termos nunca mudam."
        ),
        scope="global",
    ),
    CoreTable(
        "sk_billing.invoicecounter",
        gettext_lazy("Numeração de faturas"),
        gettext_lazy("Último número de fatura de cada ano, na plataforma inteira, sob lock."),
        scope="global",
    ),
    CoreTable(
        "sk_billing.billingaccount",
        gettext_lazy("Contas de cobrança"),
        gettext_lazy("Quem paga pela organização e o estado de acesso dela; dados de contato redigidos."),
        scope="organization",
        sensitive_fields=("payment_method_ref",),
        personal_fields=("legal_name", "billing_email", "tax_id"),
        read_fields=("access_state",),
    ),
    CoreTable(
        "sk_billing.subscription",
        gettext_lazy("Assinaturas"),
        gettext_lazy("Contrato recorrente da organização, com moeda, ciclo e período corrente."),
        scope="organization",
        read_fields=("status",),
    ),
    CoreTable(
        "sk_billing.subscriptionitem",
        gettext_lazy("Itens de assinatura"),
        gettext_lazy("Plano, app ou pacote de armazenamento de uma assinatura, com datas e situação."),
        scope="organization",
    ),
    CoreTable(
        "sk_billing.invoice",
        gettext_lazy("Faturas"),
        gettext_lazy("Valor devido pela organização; número e valores imutáveis depois de emitida."),
        scope="organization",
        read_fields=("number", "status", "currency", "total"),
    ),
    CoreTable(
        "sk_billing.invoiceline",
        gettext_lazy("Linhas de fatura"),
        gettext_lazy("Item cobrado, proporcional, excedente ou desconto de uma fatura; nunca muda."),
        scope="organization",
    ),
    CoreTable(
        "sk_billing.payment",
        gettext_lazy("Pagamentos"),
        gettext_lazy("Tentativa de pagamento de uma fatura por um provedor ou registrada pela plataforma."),
        scope="organization",
        read_fields=("invoice", "status", "provider", "amount", "currency"),
    ),
    CoreTable(
        "sk_billing.voucher",
        gettext_lazy("Vouchers"),
        gettext_lazy("Código de desconto, ciclos grátis ou extensão de avaliação; os termos nunca mudam."),
        scope="global",
    ),
    CoreTable(
        "sk_billing.voucherredemption",
        gettext_lazy("Vouchers usados"),
        gettext_lazy("Voucher usado por uma organização, com as renovações que ele ainda cobre."),
        scope="organization",
    ),
    CoreTable(
        "sk_billing.usagesnapshot",
        gettext_lazy("Uso de armazenamento por dia"),
        gettext_lazy("Bytes dos anexos de uma organização num dia, com a quebra por app; operacional."),
        scope="organization",
    ),
    CoreTable(
        "sk_billing.usageevent",
        gettext_lazy("Consumo de medidores"),
        gettext_lazy("Uma unidade de consumo de um medidor de uso, com a chave de idempotência; operacional."),
        scope="organization",
    ),
    CoreTable(
        "sk_billing.usagebalance",
        gettext_lazy("Uso por período"),
        gettext_lazy("Quanto uma organização usou de um medidor num período de cobrança; operacional."),
        scope="organization",
    ),
    CoreTable(
        "sk_billing.accountstanding",
        gettext_lazy("Situação de pagamento das organizações"),
        gettext_lazy("O que cada organização deve agora e desde quando, para as listas da plataforma."),
        scope="global",
    ),
    CoreTable(
        "sk_billing.provideraccount",
        gettext_lazy("Contas de provedor de pagamento"),
        gettext_lazy("Credenciais da plataforma num provedor de pagamento; chave e segredo cifrados."),
        scope="global",
        sensitive_fields=("api_key", "webhook_secret"),
    ),
    CoreTable(
        "sk_billing.checkoutattempt",
        gettext_lazy("Páginas de pagamento"),
        gettext_lazy("Página hospedada de pagamento aberta para uma fatura; o link é sensível."),
        scope="organization",
        sensitive_fields=("url",),
    ),
    CoreTable(
        "sk_billing.providerevent",
        gettext_lazy("Avisos de provedores"),
        gettext_lazy("Webhook de pagamento verificado, uma vez por evento; operacional, só identificadores."),
        scope="global",
    ),
)
