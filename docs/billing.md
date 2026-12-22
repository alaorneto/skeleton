# Cobrança: assinaturas, cotas e pagamentos

`skeleton/billing` (label `sk_billing`) é o subsistema que permite vender a plataforma como SaaS, dando preço aos [pacotes](product-instances.md) (pacote base e add-ons), além das assinaturas, faturas e pagamentos de cada organização. É o [epic #406](https://github.com/alaorneto/skeleton/issues/406).

A cobrança vem **desligada por padrão** (`SKELETON_BILLING_ENABLED=false`). Nesse estado, as tabelas existem e permanecem vazias, sem alterar nenhum comportamento do núcleo: instalações próprias que não vendem a plataforma continuam idênticas.

Para ligar a cobrança e abrir o cadastro de organizações pagas em produção, siga o roteiro [Abrir o cadastro com cobrança](billing-launch.md): pré-requisitos, configuração, pacotes, vouchers, ensaio com o provedor em modo teste e virada para produção.

## Decisões

- **O núcleo é a fonte de verdade.** Planos, períodos, trial, vouchers, faturas, inadimplência e cotas são calculados no núcleo. O provedor de pagamento atua apenas para receber o pagamento de cada fatura. Isso garante comportamento uniforme entre provedores e dispensa migração de assinaturas ao trocar de provedor. Assinaturas nativas dos provedores (como Stripe Billing ou preapproval do Mercado Pago) não são usadas.
- **A conta de cobrança pertence à organização, e os pacotes são itens da assinatura.** Pagamento, inadimplência, meio de pagamento e bloqueio dizem respeito à organização como um todo. Cobrar cada app separadamente geraria múltiplas faturas, réguas paralelas e estados contraditórios ("paga a app A, deve a app B"). O que a organização recebe — apps (inclusive as que as [suítes citadas](product-instances.md#4-pacotes-de-apps-e-com-cobrança-seus-preços) trazem, #1142), usuários e MB — é definido pelo **pacote** (`sk_system.AppBundle`): um **pacote base** (exatamente um por organização) e quantos **add-ons** ela quiser. A cobrança só dá preço a cada pacote ([#1034](https://github.com/alaorneto/skeleton/issues/1034)).
- **A cota de armazenamento é um pool compartilhado da organização.** A franquia é a do pacote base somada à de cada add-on. Cotas individuais por app bloqueariam uploads mesmo com espaço disponível em outra app. O consumo por app aparece apenas como relatório.
- **Multimoeda, sem módulo fiscal.** Cada preço tem moeda própria. Impostos e emissão de nota fiscal ficam fora do núcleo, atendidos por um ponto de extensão (`TaxCalculator`) e pelo evento de fatura paga para integração com emissor externo.
- **Provedores plugáveis**, começando por Mercado Pago, Asaas e Stripe ([#400](https://github.com/alaorneto/skeleton/issues/400) a [#403](https://github.com/alaorneto/skeleton/issues/403)). Como não há padrão aberto que abstraia assinaturas entre provedores, o núcleo define um protocolo próprio, com checkout sempre hospedado pelo provedor para que nenhum dado de cartão passe pelo servidor.

## Dinheiro

Valores monetários são sempre **inteiros na menor unidade da moeda** (centavos para BRL, ienes para JPY), nunca `float`. O módulo `skeleton.common.money` (`skeleton.billing.money` permanece como caminho histórico que apenas reexporta) oferece:

| Função | O que faz |
|---|---|
| `validate_currency(code)` | Aceita apenas códigos ISO 4217 da tabela `CURRENCY_EXPONENTS`; moedas fora dela são recusadas, pois presumir duas casas decimais causaria erro de fator 100 em moedas como JPY ou KWD. |
| `scale(amount, numerator, denominator)` | Calcula `amount × numerator / denominator` com arredondamento *half-up*, para longe do zero, de modo que a linha de desconto arredonda da mesma forma que a cobrança compensada. |
| `percent(amount, basis_points)` | Aplica percentual em pontos-base (10000 = 100%). |
| `parse(text, currency)` | Converte `"12.34"` em BRL para `1234`; recusa textos com mais casas decimais do que a moeda admite. |
| `format_amount(amount, currency)` | Faz o inverso em texto decimal simples; a formatação regional fica nos templates. |
| `parse_micros(text, currency, *, max_places=None)` / `format_micros(micros, currency)` | Valores abaixo da menor unidade, como o preço do MB adicional, em **milionésimos da menor unidade** (`MICROS = 1_000_000`): `"0,0005"` em BRL é `50_000`. Aceita vírgula ou ponto, até `expoente + 6` casas (ou `max_places`) e recusa negativos; `format_micros` devolve o texto sem zeros à direita além das casas da moeda (`100_000_000` → `"1,00"`). |

## Modelo de dados

O catálogo é global (`SystemRecord`) e só pode ser alterado pela plataforma. Os dados de uma organização (`OrganizationRecord`) só são escritos pelos serviços de cobrança. Nenhuma tabela do subsistema entra no gateway genérico. Veja o registro completo no [catálogo de tabelas](table-catalog.md#migration-e-checks).

| Tabela | Base | Papel |
|---|---|---|
| `Product` | global | O lado de cobrança de um pacote: `bundle` (FK imutável para `sk_system.AppBundle`, no máximo um produto vivo por pacote) e o tipo `base_plan` (pacote base) ou `addon`. Código, nome e descrição seguem o pacote. Os tipos `app`, `storage_pack` e `usage_pack` e os produtos sem pacote são **histórico** do catálogo anterior: as linhas continuam legíveis, mas nenhum pode ser criado (`code="kind"`). |
| `Price` | global | Uma **versão** do preço mensal de um pacote numa moeda: `unit_amount` (`0` é um pacote gratuito), `extra_member_amount` (só pacote base: o usuário acima da franquia; vazio não vende) e `extra_storage_mb_micros` (só pacote base: o MB acima da franquia, em milionésimos da menor unidade; vazio não vende), além dos medidores de uso (`usage`). Ciclo sempre `month` × `1`. **Os termos são imutáveis**: um novo valor é uma nova versão, e as organizações que contrataram a anterior continuam nela. No máximo um preço ativo por pacote e moeda (`sk_billing_price_current`); apenas `is_active` muda. Um add-on recusa preço adicional (`addon_extra`). |
| `InvoiceCounter` | global | Último número de fatura emitido em cada ano, em toda a plataforma. |
| `BillingAccount` | organização | Uma por organização: razão social, e-mail de cobrança e documento (dados pessoais, redigidos na auditoria), país, moeda, estado de acesso (`active`, `past_due`, `restricted`, `suspended`) e versão dos termos aceita. |
| `Subscription` | organização | Contrato recorrente: situação (`trialing`, `active`, `past_due`, `canceled`, `incomplete`), moeda e ciclo (imutáveis), período corrente, fim do trial, cancelamento ao fim do período, modo de cobrança (`auto_charge` ou `send_invoice`), dia da fatura (`billing_anchor_day`) com o motivo da última mudança pela plataforma (`billing_anchor_reason`) e o preço do pacote base agendado para o fim do período (`scheduled_price`). Há apenas uma assinatura ativa por organização; as canceladas ficam no histórico. |
| `SubscriptionItem` | organização | Linha precificada da assinatura: o preço do pacote base ou de um add-on, sempre com quantidade `1` e `app_label` vazio, situação (`active`, `ended`; `pending` só na fatura inicial sem gratuidade e em linhas anteriores a [#1036](https://github.com/alaorneto/skeleton/issues/1036)), início, fim (agendado ou efetivo), fim do período gratuito e o item que ela substituiu (`replaces`). O preço é imutável; linhas encerradas formam o histórico e a base da reconciliação. |
| `Invoice` | organização | Valor devido. Número, moeda, subtotal, desconto, imposto, total, período e emissão são **imutáveis** após a emissão; apenas o estado de cobrança muda (`open`, `paid`, `void`, `uncollectible`, `refunded`, valor pago e datas), sempre com controle de revisão. O banco valida `total = subtotal − desconto + imposto`, valor pago ≤ total e exige data e quitação integral para faturas pagas. |
| `InvoiceLine` | organização | Linha da fatura (`subscription`, `proration`, `overage`, `discount`, `adjustment`). **Nunca muda nem é excluída**: todas as colunas, inclusive as de exclusão lógica, são imutáveis pelo guard do banco. Descontos têm valor negativo. |
| `UsageSnapshot` | operacional | Fotografia da organização em um dia UTC: armazenamento usado (com quebra por app), membros ativos e a franquia do dia (`members_included`, `storage_included_bytes`); serve de base para a cobrança do excedente pelo pico do mês e para relatórios de uso. |
| `AccountStanding` | operacional global | Uma linha por organização cobrada, só com o que a lista **Contas em atraso** mostra: estado de acesso, prorrogação, moeda, valor e quantidade de faturas vencidas, número, situação e vencimento da mais antiga e se há pagamento em confirmação. Escrita apenas por `skeleton.billing.standing.refresh`, junto com o recálculo do acesso (`dunning.refresh_access`): em cada quitação e no job `billing.cycle`, que também cria as linhas que faltam. É uma cópia para listar; o acesso continua derivado das faturas. |
| `Payment` | organização | Tentativa de pagamento: método (`card`, `pix`, `boleto`, `offline`), situação, valor na moeda da fatura, provedor e referência externa (única por provedor). Pagamentos `offline` são registros manuais da plataforma e não possuem provedor. |

### Preço dos pacotes

`skeleton/billing/packages.py` (só a plataforma escreve, com `billing.operate`):

| Função | O que faz |
|---|---|
| `ensure_product(bundle)` | O produto de cobrança do pacote: criado na primeira vez (código do pacote, tipo `base_plan` ou `addon`) e com nome e descrição acompanhando o pacote. |
| `current_price(bundle, currency)` | A versão ativa do preço na moeda (a que novas contratações recebem), ou `None`. |
| `set_package_price(actor=..., bundle=..., currency=..., unit_amount=..., extra_member_amount=None, extra_storage_mb_micros=None, usage=None)` | Nova versão do preço mensal: desativa a atual da moeda e cria a nova; termos iguais aos da versão atual devolvem a atual sem gravar nada. |
| `deactivate_package_price(actor=..., bundle=..., currency=..., expected_revision=...)` | Deixa de vender o pacote na moeda: novas contratações são recusadas (`no_price`); as contratadas continuam. |
| `package_prices(bundle)` | Todas as versões, por moeda e da mais nova para a mais antiga. |
| `price_subscribers(actor=..., bundle=...)` | Quantas organizações estão em cada versão agora (itens vivos), abrindo o contexto de cada organização que tem o pacote (motivo `platform:billing`, só o administrador); `None` acima de 200 organizações, quando a tela deixa a contagem de fora. |

**Política de pacotes.** A cobrança registra em `ready()` a política de `skeleton/common/packages.py` (`skeleton/billing/package_policy.py`), sempre: com a cobrança desligada, ela não toca em nada e tudo vale na hora. Com a cobrança ligada, ela decide **quando** cada mudança de pacotes vale (`change_effective_at`, `removal_effective_at`) e a transforma em itens da assinatura (`after_change`), na mesma transação e no contexto da organização, antes de as apps entrarem. Nenhuma mudança emite fatura: a próxima renovação cobra e acerta ([#1036](https://github.com/alaorneto/skeleton/issues/1036)).

| Mudança (`skeleton.system.product_packages`) | Quando vale | O que acontece nos itens |
|---|---|---|
| Contratar add-on (`add_addon`) | na hora | Novo item ativo (`engine.add_addon`); o mesmo add-on com saída agendada apenas continua |
| Trocar para pacote base de preço **maior ou igual** (`change_base`) | na hora | O novo item ativo substitui o anterior, que termina no mesmo instante (`engine.switch_base`) |
| Trocar para pacote base **mais barato** | no fim do período (`Subscription.current_period_end`) | `Subscription.scheduled_price` (`engine.schedule_base`); a renovação aplica. Escolher de novo o pacote atual desfaz |
| Remover add-on (`remove_addon`) | no fim do período | `ends_at` do item (`engine.schedule_item_end`); contratar de novo desfaz |
| Qualquer mudança no período gratuito, sem assinatura ou com a fatura inicial em aberto | na hora | Como acima; no período gratuito, sem custo (`trial_end` do item) |

O agendamento usa o mesmo instante dos dois lados: o job `system.packages_due` tira o pacote (e as apps) e o `billing.cycle` tira o item da fatura em `current_period_end`, em qualquer ordem — quem chega depois encontra o trabalho feito. Um pacote sem preço na moeda da organização é recusado com `no_price`, e a mudança inteira volta. Com a cobrança ligada, a política também decide o direito às apps (`gates_apps`).

**Atualização de instâncias com o catálogo anterior.** A migration `sk_billing.0014_packages` remove `BundleOffer` e as colunas de termos de `Price` (`trial_days`, `included_storage_bytes`, `included_apps`, `limits`, `storage_overage`, `overage_unit_bytes`, `overage_unit_amount`, `overage_hard_cap_bytes`, `is_default`), sem migração de dados: produtos e preços antigos ficam como histórico. Antes de atualizar, deixe no máximo um preço ativo por produto e moeda (a constraint `sk_billing_price_current` vale para as linhas antigas também). Depois, dê preço a cada pacote; os itens vivos de produtos sem pacote terminam na renovação seguinte, sem cobrança, com o log `billing.legacy_item_ended` (`organization_id` e `item_id`). Apps vendidas avulsas deixam de ter direito: inclua-as num pacote base ou add-on e atribua o pacote às organizações.

### Numeração das faturas

Como a plataforma emite todas as faturas, a numeração é **global e sem lacunas por ano UTC**, no formato `<prefixo>AAAA-NNNNNN` (`SKELETON_BILLING_INVOICE_PREFIX`, vazio por padrão).

`skeleton.billing.numbering.next_invoice_number(at=...)` bloqueia a linha do ano com `FOR UPDATE` na transação chamadora: se a fatura sofrer rollback, o número volta e é reutilizado. A primeira criação da linha do ano disputa a constraint única em um savepoint, sem upsert. Essa garantia serializa a emissão a uma fatura por vez na plataforma. As [sequências](sequences.md) do núcleo não se aplicam aqui porque têm escopo por organização.

## Configuração

| Setting | Padrão | Efeito |
|---|---|---|
| `SKELETON_BILLING_ENABLED` | `false` | Ativa o subsistema de cobrança |
| `SKELETON_BILLING_INVOICE_PREFIX` | vazio | Prefixo antes do ano no número da fatura (até 16 letras, dígitos ou hífen) |
| `SKELETON_BILLING_DEFAULT_CURRENCY` | `BRL` | Moeda das novas contas de cobrança; o preço de cada pacote contratado é o dessa moeda |
| `SKELETON_BILLING_PAYMENT_TERMS_DAYS` | `7` | Prazo em dias para pagamento de faturas de renovação |
| `SKELETON_BILLING_FREE_MONTHS` | `1` | Meses gratuitos no início da primeira assinatura da organização (de `0` a `12`, uma vez por organização); `0` desliga e a assinatura nasce aguardando o pagamento da primeira fatura |
| `SKELETON_BILLING_TRIAL_REQUIRES_PAYMENT_METHOD` | `false` | Exige meio de pagamento cadastrado para iniciar o período gratuito |
| `SKELETON_BILLING_GRACE_DAYS` | `7` | Dias completos de atraso até entrar em modo somente leitura |
| `SKELETON_BILLING_SUSPEND_AFTER_DAYS` | `30` | Dias de atraso até a suspensão do acesso |
| `SKELETON_BILLING_CANCEL_AFTER_DAYS` | `60` | Dias de atraso até o cancelamento da assinatura e marcação da fatura como incobrável |
| `SKELETON_BILLING_RETRY_SCHEDULE_DAYS` | `1,3,5` | Dias após o vencimento para novas tentativas de cobrança automática |
| `SKELETON_BILLING_PENDING_PAYMENT_HOLD_DAYS` | `3` | Dias durante os quais um pagamento pendente segura o bloqueio |
| `SKELETON_BILLING_USAGE_RETENTION_DAYS` | `400` | Dias de retenção das fotografias diárias de armazenamento (mínimo 31) |
| `BILLING_ENCRYPTION_KEYS` | vazio | Keyring Fernet para segredos dos provedores de pagamento, separado dos demais e nunca derivado de `SECRET_KEY`. A primeira chave cifra e todas decifram. |

Todas essas chaves ficam no catálogo da [instância](deployment.md) e são editáveis em `/platform/instance/`. Com a cobrança ligada e sem o keyring configurado, `manage.py check` falha com `skeleton.E037`. Um keyring inválido dispara `skeleton.E026`, como nos demais subsistemas.

## Ganchos de direito

Para respeitar a regra R2 de [camadas](architecture.md#direção-das-dependências-entre-pacotes) — que impede pacotes de domínio do núcleo de importar subsistemas —, os pontos de decisão consultam um registro em `skeleton/common/entitlements.py`.

Ao iniciar (`ready()`), a cobrança registra ali sua política (`skeleton/billing/entitlements.py`):
- uma app é paga quando aparece em algum pacote vivo (base ou add-on), e a organização tem direito enquanto um dos seus pacotes vigentes a trouxer (`package_apps(organization_packages(...))`). A plataforma oferece as apps dos pacotes a todas as organizações e o pacote decide quem as usa; quando o pacote sai, a ativação fica preservada até ele voltar;
- a cota de armazenamento é ilimitada (`None`) enquanto o preço do pacote base vende MB adicional e a assinatura paga ([cotas](#cotas)); fora disso, `NO_OPINION`, e vale a franquia dos pacotes ([cota por organização](files.md#cota-por-organização));
- o estado de acesso corresponde ao `access_state` da conta;
- as rotas isentas são `billing`, acessíveis ao administrador da organização.

**Sem política registrada, tudo é permitido**, mantendo o comportamento padrão do núcleo.

| Pergunta da política | Onde o núcleo pergunta | Efeito da resposta |
|---|---|---|
| `entitled_apps(organização, apps)` | `availability_map` (`skeleton/system/availability.py`) | Apps sem direito ficam indisponíveis da mesma forma que apps retiradas pela plataforma: bloqueadas em páginas (404), API, API de serviços (`Unavailable`), jobs, fluxos e navegação. A ativação e a configuração da organização permanecem preservadas até o direito voltar. `platform_availability_map` retorna apenas a decisão da plataforma. Tentar ativar uma app oferecida pela plataforma mas não contratada falha com `ApplicationNotEntitled` (código `app_not_entitled`), permitindo que a interface ofereça a contratação. |
| `organization_access(organização)` | `TenantContextMiddleware`, `service_method`, gateway de registros, worker e agendador | `active` e `past_due`: acesso normal. `restricted`: pessoas apenas leem e não escrevem (método HTTP não seguro retorna 403 `organization_restricted`, exceto o `POST` da página de busca `/o/<id>/search/`, que só lê e existe para manter o termo fora da URL; comando na API de serviços levanta `Unavailable` com o mesmo código; escrita no gateway levanta `OrganizationAccessLimited`). `suspended`: apenas rotas isentas para quem pode regularizar; os demais membros veem a página "organização suspensa" (403 e, na API, `organization_suspended`); serviços de apps retornam `Unavailable` e jobs de apps são cancelados. A infraestrutura (`system_context`) continua escrevendo e leituras dos serviços do núcleo continuam funcionando para renderizar as telas de cobrança. |
| `may_use_exempt_routes(organização, pessoa)` | `TenantContextMiddleware` | Define quem acessa rotas isentas durante restrição ou suspensão. Uma rota isenta é registrada com `register_exempt_segment("billing")`, cobrindo `/o/<id>/billing/` e `/api/v1/o/<id>/billing/`. |
| `storage_quota(organização)` | `quota_for` (`skeleton/files/quota.py`) | A cobrança responde `None` (ilimitado: os MB acima da franquia são cobrados) quando o preço do pacote base vende MB adicional e a assinatura paga; senão `NO_OPINION`, e vale a franquia dos pacotes ou o padrão da instância. A `StorageQuota` da plataforma continua tendo precedência. |

A validação de vínculo ocorre antes de tudo: quem não é membro recebe 404 sem descobrir o estado da organização. O estado de acesso sempre vem da política no servidor, nunca do cliente.

Se uma app de terceiros escrever diretamente em seus próprios modelos fora dos serviços e do gateway, o modo somente leitura não a interceptará nessa camada — embora as superfícies HTTP bloqueiem a requisição antes e o contrato do projeto exija que toda escrita passe pelos serviços. Serviços do núcleo que precisam operar mesmo com acesso limitado (como o de cobrança) declaram `access_exempt = True`.

## Ciclo de vida

O motor de cobrança (`skeleton/billing/engine.py`) opera sobre uma organização dentro da transação chamadora e recebe `now` explicitamente (pelo relógio `engine.clock()`, substituível em testes). Ele nunca chama provedores externos: apenas emite faturas. A fatura é **mensal**, no dia da fatura da organização (`billing_anchor_day`, o dia em que a assinatura começou): os pacotes são cobrados **adiantados** pelo mês que começa e o mês que fecha é **acertado** na mesma fatura; não existe fatura avulsa no meio do mês ([#1036](https://github.com/alaorneto/skeleton/issues/1036)).

| Momento | O que acontece |
|---|---|
| Organização criada | `create_organization` dispara os ganchos de `skeleton/common/organization_hooks.py`: `skeleton.system.product_packages.apply_default_package` dá à organização o **pacote base padrão** (`AppBundle.is_default`), salvo dentro de `skip_default_package()` (o cadastro, que aplica o pacote escolhido). Com a cobrança ligada, a política de pacotes cria a conta na moeda `SKELETON_BILLING_DEFAULT_CURRENCY` e inicia a assinatura com o preço atual do pacote nessa moeda. Sem pacote padrão, a organização nasce sem assinatura. Instâncias que ativarem a cobrança depois recebem o mesmo tratamento pelo job `billing.cycle` (`package_policy.start_from_packages`: os pacotes que a organização já tem, ou o padrão). |
| Período gratuito | A primeira assinatura começa em `trialing` por `SKELETON_BILLING_FREE_MONTHS` meses (padrão `1`), terminando no mesmo dia do mês; esse dia vira o dia da fatura. Vale **uma vez por organização**: qualquer assinatura anterior, mesmo cancelada, faz a seguinte começar sem gratuidade. Com `SKELETON_BILLING_TRIAL_REQUIRES_PAYMENT_METHOD`, só inicia com meio de pagamento cadastrado ([#400](https://github.com/alaorneto/skeleton/issues/400)). Durante o período gratuito toda mudança de pacote vale na hora e sem custo, e o aviso `billing.trial_ending` informa a data da primeira fatura. No cadastro self-service ([#1039](https://github.com/alaorneto/skeleton/issues/1039)) o resumo mostra essas datas antes de criar (`skeleton.billing.quote`: grátis até o mesmo dia do mês seguinte, ou o último dia de um mês mais curto, primeira fatura nesse dia e depois todo dia de cadastro), o pacote base e os add-ons escolhidos começam juntos no período gratuito e um voucher resgatado no cadastro vale a partir da primeira fatura. Sem gratuidade (`0`, ou meio de pagamento exigido), o cadastro emite uma única fatura inicial com o pacote base, os add-ons e o desconto do voucher (`engine.opening_invoice`, que também consome um mês do voucher). |
| Início sem gratuidade | A assinatura nasce `incomplete`, com o item `pending` e a fatura do primeiro período vencendo imediatamente. Enquanto essa fatura não for paga, a assinatura não renova e recusa contratações de add-ons ou trocas de pacote base (`SubscriptionNotActive`). Quitar outra fatura com a inicial em aberto não a ativa. Um pagamento atrasado reinicia o período na data da quitação (ajustando o dia da fatura), evitando cobrar meses sem acesso. |
| Contratar add-on ou subir de pacote base | Vale na hora, sem fatura: o item fica ativo imediatamente. A próxima renovação cobra o proporcional do resto do mês (`proration`) e, no upgrade, credita a parte não usada do pacote anterior (`adjustment`, negativo). O mesmo add-on duas vezes é recusado (`already_subscribed`); preço e assinatura devem compartilhar moeda e ciclo (`price_cycle_mismatch`). |
| Remover add-on ou descer de pacote base | Agendado para o fim do período já pago, sem estorno: as apps e o item saem juntos nesse instante. Na página da organização, a remoção passa pela página de confirmação. |
| Contratar mais usuários ou GB ([#1085](https://github.com/alaorneto/skeleton/issues/1085)) | Vale na hora, como um upgrade: o item da quantidade nova (`allowance_metric`) começa agora e o anterior termina; a renovação cobra o proporcional e credita a parte não usada. Durante a gratuidade, de graça até o fim dela. Detalhes em [quantidade contratada](#quantidade-contratada). |
| Reduzir ou zerar usuários ou GB contratados | Agendado para o fim do período já pago (`scheduled_quantity`), sem estorno; voltar à quantidade em vigor desfaz o agendamento. |
| Cancelar | Agendado para o fim do período (`cancel_at_period_end`, reversível com `resume`); durante o trial, o cancelamento é imediato. Nenhum dado é apagado. |
| Renovar | O job periódico `billing.cycle` (de hora em hora, por organização, registrado apenas quando a cobrança está ligada na partida) fecha períodos vencidos sob a trava da assinatura (duas renovações simultâneas produzem uma única fatura): aplica o pacote base agendado, encerra itens com fim agendado e os do catálogo anterior (registrando `billing.legacy_item_ended`) e emite a fatura com as linhas de `engine.renewal_lines` (abaixo). Faturas de renovação vencem em `SKELETON_BILLING_PAYMENT_TERMS_DAYS` dias a partir do início do período. Os períodos usam UTC; o dia da fatura vale para todos os meses, ajustando-se ao último dia em meses mais curtos. |
| Dia da fatura mudado pela plataforma | O período corrente não muda. A renovação seguinte abre um **período de transição** do fim do atual até o novo dia no mês seguinte (`add_months(início, 1, anchor_day=novo_dia)`), cobrado proporcionalmente a um mês cheio; os seguintes voltam a ser regulares. |
| Fatura com total zero | Quitada imediatamente, sem acionar provedor. |
| Fatura paga | `settle_invoice` quita a fatura e ativa o item `pending` da fatura inicial (e itens pendentes de antes de #1036). As apps não dependem do pagamento: entram com o pacote (`activate_for_entitlement` na troca de pacotes, antes das apps, com a política de pacotes registrando os itens). |

### Linhas da renovação

`engine.renewal_lines(subscription, start=..., end=..., closing=..., now=...)` calcula as linhas sem gravar nada (a estimativa da próxima fatura usa a mesma função); `renew_due` grava a fatura e só então os efeitos das linhas (os ciclos dos vouchers, por `register_after_renewal`). Notação: período `[i, f)` em UTC; `full` = preço mensal do item na menor unidade; `prorata(full, a, b) = money.scale(full, segundos(a, b), segundos(i, base))`, em que `base` é `f` num período regular e `add_months(i, 1)` num período de transição.

| Ordem | Linha | Regra |
|---|---|---|
| 1 | `subscription` (adiantado) | Cada item vivo no início do período que começa: `full`; num período de transição, `prorata(full, i, f)` com a descrição "<pacote> (de <data> a <data>)". Um item ainda gratuito no início é cobrado como `proration` a partir do fim da gratuidade. |
| 2 | `proration` / `adjustment` (reconciliação do mês que fecha) | `skeleton/billing/reconcile.py`, função pura. Para cada item ativo ou encerrado com sobreposição a `[i, f)`: `de = max(i, starts_at, trial_end or i)`, `até = min(f, ends_at or f)`, `devido = prorata(full, de, até)` (0 se `de ≥ até`) e `já_cobrado` = soma das linhas `subscription`, `proration` e `adjustment` desse item em faturas não anuladas com período sobreposto a `[i, f)` (uma consulta agregada). `devido − já_cobrado` > 0 vira "<pacote> — proporcional de <data> a <data>"; < 0 vira "<pacote> — crédito de <data> a <data>". Pulada quando a assinatura estava em gratuidade em todo o mês que fecha. |
| 3 | fontes registradas | `register_line_source`, em ordem: uso dos medidores (510), excedentes de usuários e MB ([#1037](https://github.com/alaorneto/skeleton/issues/1037)) e descontos dos vouchers (900, por último). As fontes só leem. |

Pela regra de subir na hora e descer no fim do período, um crédito só aparece no pacote substituído por um upgrade, compensado pelo novo (de preço maior ou igual): o subtotal nunca é negativo, e `renew_due` recusa com `RuntimeError` uma renovação que fosse.

**Exemplo** (o do [epic #1031](https://github.com/alaorneto/skeleton/issues/1031), coberto por `tests/integration/test_billing_cycle.py`): pacote base *Essencial* a R$ 99,00/mês e add-on *Relatórios* a R$ 30,00/mês.

| Data | Fato | Fatura |
|---|---|---|
| 20/11 | Cadastro com Essencial: grátis até 20/12, dia da fatura 20 | — |
| 05/12 | Contrata Relatórios (ainda grátis) | — |
| 20/12 | Primeira fatura: 20/12–20/01 adiantado | 99,00 + 30,00 = **129,00** |
| 25/12 | (outro cenário) A plataforma muda o dia da fatura para 5 | 20/01: período 20/01–05/02 = 16/31 de 99,00 (51,10); 05/02: 05/02–05/03 cheio |
| 05/01 | (outro cenário, sem Relatórios em dezembro) Contrata Relatórios | na de 20/01: 30,00 adiantado + 15/31 de 30,00 (14,52) |
| 10/01 | (outro cenário) Sobe para um pacote de R$ 199,00 | na de 20/01: 199,00 adiantado + 10/31 de 199,00 (64,19) − 10/31 de 99,00 (31,94) |
| 10/01 | (outro cenário) Remove Relatórios ou desce de pacote | agendado para 20/01; a fatura de 20/01 já não cobra o que saiu |

### Eventos

O subsistema publica `billing.invoice_finalized`, `billing.invoice_paid`, `billing.subscription_changed`, `billing.access_state_changed`, `billing.payment_refunded` e `billing.payment_duplicated`, levando apenas identificadores, códigos e valores ([eventos](events.md#eventos-da-cobrança)). Esses eventos não são enviados a webhooks.

### Vouchers

A plataforma cria vouchers globais (`Voucher`, com termos imutáveis) e cada organização pode resgatar um código uma única vez (`skeleton.billing.vouchers.redeem`, registrado em `VoucherRedemption`). O administrador da organização resgata na página de cobrança, inclusive numa organização que já tem faturas: **o desconto vale a partir da próxima fatura**, nunca numa fatura já emitida.

| Tipo | `value` | Efeito |
|---|---|---|
| `percent` | pontos-base (10000 = 100%) | Desconto percentual nas linhas elegíveis de cada renovação coberta |
| `fixed` | menor unidade de `currency` | Desconto fixo em cada renovação coberta, limitado ao total das linhas elegíveis; exige mesma moeda da assinatura |
| `free_cycles` | não usado | Isenta as linhas elegíveis por `duration_cycles` renovações (exige `duration=repeating`) |
| `trial_extension` | dias (1 a 365) | Estende uma única vez o trial em andamento; fora do trial retorna `invalid_voucher` |

`duration` define quantas renovações o desconto cobre: `once` (uma), `repeating` (`duration_cycles`) ou `forever`. Como toda fatura é uma renovação mensal ([#1036](https://github.com/alaorneto/skeleton/issues/1036)), uma renovação é um mês: o formulário da plataforma ([#1038](https://github.com/alaorneto/skeleton/issues/1038)) pergunta **por alguns meses** (`repeating` com `duration_cycles` = meses, de 1 a 120; nos meses grátis, os meses sem cobrança) ou **por tempo indeterminado** (`forever`); `once` continua válido no modelo (um mês), mas não é oferecido. `applies_to` restringe a códigos de produto, que são os códigos dos pacotes ([#1034](https://github.com/alaorneto/skeleton/issues/1034)); vazio cobre a fatura inteira, inclusive excedentes. Os descontos entram nas **faturas de renovação** como a última fonte de linhas, aplicados em ordem determinística `(redeemed_at, sysid)` sobre o saldo ainda não descontado **de cada linha elegível** — um segundo voucher nunca transborda o desconto para produtos fora de seu `applies_to`, impedindo totais negativos. Um voucher que resulta em desconto zero em uma fatura não consome ciclo (`remaining_cycles`). A fatura inicial de uma assinatura sem gratuidade não recebe desconto. O cálculo só lê (vale também para a estimativa da próxima fatura); a renovação consome os ciclos depois de emitir a fatura (`vouchers.consume_cycles`).

**Restrito a uma organização:** `restricted_organization` (opcional, imutável como os demais termos; não se chama `organization` porque o voucher é global, `E017`) limita o resgate a uma organização ativa, escolhida na lista do formulário. Outra organização recebe a mesma resposta neutra de um código inexistente (`invalid_voucher`), sem revelar que o código existe nem para quem é, e a tentativa conta no limite. `max_redemptions` soma os usos de todas as organizações; a validade (`valid_until`) é o primeiro instante em que o código deixa de valer: o formulário pergunta o último dia de uso e grava as 0h (UTC) do dia seguinte. `vouchers.describe(voucher)` devolve os termos em palavras para as páginas (`VoucherTerms`: "20%", "3 meses" ou "Indeterminado", "20% por 3 meses", organização, "12 de 50" usos e último dia), sem ler o banco.

**Exemplo:** voucher `LANCAMENTO20` de 20% por 3 meses, resgatado em 10/01 numa organização com dia da fatura 20 e faturas já pagas: as faturas de 20/12 e anteriores não mudam; as de 20/01, 20/02 e 20/03 recebem a linha de desconto de 20% (no exemplo de [#1031](https://github.com/alaorneto/skeleton/issues/1031), 159,26 − 31,85 = 127,41 em 20/01); a de 20/04 volta ao valor cheio. Por tempo indeterminado, toda fatura emitida depois do resgate recebe o desconto.

O código é armazenado normalizado (sem espaços e em maiúsculas), tornando o resgate insensível a maiúsculas, minúsculas e espaços. Código inexistente, inativo, fora da validade, esgotado (`max_redemptions`, contado sob lock da linha do voucher para garantir um único vencedor no último uso), de moeda diferente ou incompatível com o estado da assinatura (como `trial_extension` fora do trial) retornam a mesma resposta neutra (`invalid_voucher`); tentar resgatar o mesmo voucher novamente na organização retorna `already_redeemed`. As tentativas são limitadas a 10 por hora por organização e por pessoa (`too_many_attempts`), controladas no cache compartilhado.

### Cotas

**Franquia.** Os usuários e o armazenamento incluídos são os dos pacotes: o pacote base somado a cada add-on ([pacotes](product-instances.md)). O armazenamento é um pool da organização; sem MB incluídos no pacote base vale o padrão da instância (`SKELETON_FILES_ORG_QUOTA_BYTES`), e sem usuários incluídos o pacote não limita membros. O que acontece acima da franquia depende do preço do pacote base ([#1037](https://github.com/alaorneto/skeleton/issues/1037)):

| Situação | Usuários acima da franquia | MB acima da franquia |
|---|---|---|
| Preço com `extra_member_amount` / `extra_storage_mb_micros` e assinatura pagando (`active` ou `past_due`, sem cancelamento agendado) | admitidos e cobrados | aceitos e cobrados |
| Preço sem o valor adicional, período gratuito (`trialing`), `incomplete`, cancelamento agendado ou cobrança desligada | recusados (`quota_exceeded`) | recusados (409 `quota_exceeded`) |

Mesmo com preço adicional, os tetos da plataforma continuam valendo: o limite fixo de membros (`OrganizationLimitOverride` com `mode="fixed"`) e a `StorageQuota` ([arquivos](files.md#cota-por-organização)). O preço adicional só desbloqueia quando o pacote define a franquia correspondente; sem ela, nada é cobrado e o padrão da instância continua limitando.

Como funciona (`skeleton/billing/extras.py`):
- **Membros:** a cobrança registra a fonte `billing` nos [limites da organização](organization-limits.md) (ordem 200), que contribui para `members` com uma contribuição **ilimitada** (`LimitContribution(unlimited=True)`) enquanto `billing_extras(...)` encontra o preço do usuário adicional. A tela de limites da plataforma mostra "sem limite: usuários adicionais cobrados".
- **Armazenamento:** a política de direitos responde `None` (ilimitado) em `storage_quota` quando o preço vende MB adicional; senão `NO_OPINION`, e vale a franquia dos pacotes.
- **Medição:** o job diário `billing.usage_snapshot` (às 23h50 UTC) grava em `UsageSnapshot`, por organização e dia UTC, os bytes dos anexos ativos (com a quebra por app, pelo label da app dona de cada tabela), os membros ativos (`count_members`) e a franquia do dia: `members_included` (o limite de membros sem a contribuição ilimitada da cobrança: padrão da instância, pacotes, apps e bônus da plataforma) e `storage_included_bytes` (pacotes). Franquia `NULL` não gera excedente. O mesmo job apaga fotografias mais antigas que `SKELETON_BILLING_USAGE_RETENTION_DAYS` (padrão 400).
- **Cobrança:** a renovação recebe, pela fonte de linhas `extras.extra_lines` (ordem 500, antes dos medidores e dos descontos), o **maior excedente diário** (`max(0, usado − incluído)`) entre as fotografias de `[i.date(), f.date())` do mês que fecha (`peak_excess`), pós-pago, ao preço do pacote base vivo no último instante desse mês. Usuários: linha `overage` com `metric="members"`, `quantity` = pico e `unit_amount = extra_member_amount`. MB: o pico em bytes arredondado para cima em MB (1 MB = 1.048.576 bytes) e `money.scale(mb, extra_storage_mb_micros, MICROS)` (*half-up*), numa linha `overage` com `metric="storage"`, `quantity=1` e a descrição com os MB e o preço por MB; valor 0 não gera linha. Um mês que fecha em gratuidade não gera excedente, e uma assinatura cancelada no fim do período não renova (o excedente do último mês não é cobrado).

A medição é diária: um pico que começa e termina entre duas fotografias não é cobrado.

#### Teto do excedente

A organização pode limitar o excedente automático: `members_overage_cap` (usuários) e `storage_overage_cap_bytes` (o serviço recebe MB) na assinatura dizem quantos usuários e bytes acima da franquia total (pacotes mais o contratado) ela aceita pagar ([#1086](https://github.com/alaorneto/skeleton/issues/1086)). `NULL` é sem teto, o comportamento padrão.

- **Membros:** com teto, a fonte `billing` contribui o teto (`LimitContribution(capped=True)`) em vez da contribuição ilimitada; a recusa (`quota_exceeded`) diz "A organização atingiu o teto de usuários adicionais que definiu".
- **Armazenamento:** com teto, a política responde franquia + contratado + teto em vez de ilimitado; o envio recusado diz "A organização atingiu o teto de espaço adicional que definiu" (`skeleton.common.entitlements.storage_capped`).
- **Limites:** o teto só vale enquanto o excedente é cobrado (preço adicional e assinatura pagando); fora disso a franquia já bloqueia. Ele nunca afrouxa a `StorageQuota` nem o limite fixo da plataforma, e um teto abaixo do uso atual não remove nada: só recusa o que vier depois.
- **Escrita:** `engine.set_overage_cap(members=..., storage_mb=..., expected_revision=...)`, com CAS pela revisão da assinatura (`ConcurrentUpdate`); os mesmos valores não gravam nada.

#### Quantidade contratada

Além do excedente automático, a organização pode contratar uma **quantidade fixa** de usuários e de espaço, cobrada adiantada todo mês e somada à franquia ([#1085](https://github.com/alaorneto/skeleton/issues/1085)). Ela é guardada como um item da assinatura com `allowance_metric` (`members` ou `storage`), `quantity` (usuários ou GB) e o `price` do pacote base vigente; há no máximo um item vivo por métrica.

- **Preço:** o mesmo unitário do adicional do pacote base. Um usuário custa `extra_member_amount` por mês. Um GB (1.024 MB) custa `money.scale(1024, extra_storage_mb_micros, MICROS)`, arredondado *half-up* (com MB a R$ 0,0005, o GB sai R$ 0,51). Sem o preço adicional, a contratação é recusada com `no_extra_price`.
- **Linhas:** "Usuários contratados: N × <preço>" e "Espaço contratado: N GB × <preço>", adiantadas como os pacotes; a reconciliação acerta o mês em que a quantidade mudou.
- **Franquia:** os usuários contratados entram na fonte `billing` dos [limites](organization-limits.md). Os GB contratados somam à franquia de armazenamento dos pacotes (`storage_quota` da política). As fotografias diárias gravam a franquia com o contratado, então o excedente automático só conta acima dela.
- **Troca de pacote base:** a quantidade segue para o preço do novo pacote base (no upgrade, na hora; no downgrade, na renovação); se ele não vende o adicional, a quantidade termina junto com a troca.
- **Motor:** `engine.set_allowance(métrica, quantidade, now=...)`, mais `contracted`, `allowance_item` e `allowance_unit_amount`. `live_items` deixa os itens de quantidade de fora, salvo com `allowance=True`, porque eles usam o preço do pacote base sem ser o pacote.

**Exemplo** (o do [epic #1031](https://github.com/alaorneto/skeleton/issues/1031), coberto por `tests/integration/test_billing_extras.py`): *Essencial* (5 usuários, 1.024 MB, usuário adicional R$ 15,00, MB adicional R$ 0,0005) com o add-on *Relatórios* (+2 usuários, +512 MB) tem franquia de 7 usuários e 1.536 MB. Se entre 20/12 e 20/01 o pico foi de 9 usuários e 2.048 MB (em dias diferentes ou no mesmo), a fatura de 20/01 traz 129,00 adiantados + 2 × 15,00 + 512 × 0,0005 (= 0,256 → 0,26) = **159,26**.

**Limites.** As métricas e a regra de cálculo pertencem ao núcleo ([limites da organização](organization-limits.md)). Os usuários incluídos nos pacotes são uma das fontes que somam ao limite (`packages`):
- o núcleo registra `members` (vínculos ativos de pessoas; contas de serviço e pessoas externas do portal não entram na conta) e `external_people` (acessos externos ativos);
- apps registram métricas próprias no formato `<app_label>.<nome>` via `skeleton.billing.quota.register_quota_metric(código, contador)`.

Os usuários do pacote base e dos add-ons somam-se ao padrão da instância (`SKELETON_ORGANIZATION_MEMBER_LIMIT`), aos acréscimos das apps em uso e ao bônus da plataforma; um limite fixo definido pela plataforma substitui o cálculo inteiro. Uma métrica de app é limitada pela plataforma (por app ou por organização). Exceder o limite levanta `QuotaLimitExceeded`, traduzido pelas superfícies e pela API de serviços como conflito `quota_exceeded`.

### Medidores de uso

Diferentemente de uma métrica de limite — que mede o estado atual e pode subir ou descer —, um **medidor de uso** contabiliza o consumo acumulado dentro de um período de cobrança (como mensagens enviadas ou documentos assinados). A app registra seus medidores no `ready()` pela superfície pública, sem importar `skeleton.billing`:

```python
from skeleton.service_api.billing import register_usage_meter

register_usage_meter("acme_reminders.messages", label=gettext_lazy("Mensagens"), unit_label=gettext_lazy("mensagem"))
```

O código deve seguir `<app_label>.<nome>`, com ponto obrigatório. Um mesmo código não pode ser registrado como métrica de limite e como medidor simultaneamente (o registro levanta `ValueError`, assim como ao repetir um código com rótulos diferentes). `registered_usage_meters()` lista os medidores registrados.

**Termos no preço.** `Price.usage` mapeia cada medidor aos seus termos e, como todo termo de preço, é imutável no ORM e no guard do banco:

```json
{"acme_reminders.messages": {"included": 1000, "overage": "bill", "unit": 100, "unit_amount": 900, "hard_cap": 20000}}
```

| Chave | Regra |
|---|---|
| `included` | inteiro ≥ 0; franquia por período |
| `overage` | `block` (padrão) ou `bill`; `bill` é aceito apenas no preço de um pacote base (`base_plan`) |
| `unit`, `unit_amount` | obrigatórios e ≥ 1 com `bill`; proibidos com `block`. O excedente é cobrado em blocos de `unit` a `unit_amount` (menor unidade da moeda) |
| `hard_cap` | opcional com `bill`: teto máximo no período (≥ `included`); omitido, não há teto |

O preço de um add-on só soma franquia: aceita apenas `included`. Medidores não registrados são recusados ao criar o preço (a mensagem informa os códigos registrados).

**Resolução dos termos** de um medidor `M` em uma assinatura (`skeleton/billing/usage.py`, função pura `resolve_terms` sobre os itens vivos):

1. A franquia é a soma de `included` dos itens que citam `M` (o pacote base e os add-ons).
2. A política vem do pacote base quando ele cobra `M` (`bill`); caso contrário, `block`.
3. Enquanto a assinatura estiver em trial ou com cancelamento agendado para o fim do período, a política cai para `block`, pois não haverá fatura seguinte para cobrar o excedente.
4. Se nenhum item vivo citar `M`, o medidor é ilimitado naquela organização, mas o consumo continua sendo gravado para relatório e eventual precificação futura.

O limite efetivo corresponde à franquia quando a política é `block`, ao `hard_cap` quando é `bill` (ou sem limite, se não houver teto) e a nenhum quando ilimitado.

**Gravar consumo.** `BillingService().record_usage(actor=..., meter=..., idempotency_key=..., quantity=1)` grava, na mesma transação chamadora, um `UsageEvent` (evidência do consumo) e incrementa o `UsageBalance` do período (contador). Ambas as tabelas são `OperationalRecord` e ficam fora do gateway:

- A chave de idempotência é única por organização e medidor: repetir a mesma chave devolve o recibo original (`created=False`), mesmo sob concorrência.
- O contador do período é travado (`select_for_update`) antes da soma, garantindo um único vencedor na disputa pela última unidade; acima do limite, levanta `Conflict("quota_exceeded")` sem gravar nada.
- O consumo entra no período corrente; entre o fim do período e a execução da renovação, já é contabilizado no período seguinte.
- Com a cobrança desligada ou sem assinatura, nada é gravado e o consumo é permitido (`metered=False`).
- `void_usage` estorna a unidade de um consumo no período aberto (por exemplo, um envio que falhou definitivamente após contabilizado). Repetir o estorno não tem efeito; estornar período fechado levanta `Conflict("usage_period_closed")`; reutilizar uma chave anulada levanta `Conflict("usage_voided")`. `check_usage` verifica disponibilidade sem gravar, e `usage` lista os totais do período de cada medidor das apps ativas.
- A retenção no job diário `billing.usage_snapshot` remove eventos e contadores de períodos iniciados antes de `SKELETON_BILLING_USAGE_RETENTION_DAYS`, preservando sempre o período corrente e o anterior; esse é o único caminho de exclusão física.

**Dados de cobrança.** Na página da organização, razão social, país e e-mail de cobrança são obrigatórios; com o país `BR`, o CPF ou CNPJ informado (com ou sem pontuação, CNPJ numérico ou alfanumérico) precisa ter os dígitos verificadores certos (módulo 11). Um erro devolve a página com status 400, os valores digitados e a mensagem no campo ([#947](https://github.com/alaorneto/skeleton/issues/947)).

**Uso na página.** A página de cobrança da organização (`billing.view`) exibe a seção **Uso neste período** com cada medidor contratado das apps ativas: quantidade usada, franquia, política e barra de progresso (`<progress>`, sem script). Medidores ilimitados não são exibidos, e a seção desaparece se não houver nenhum limitado. `GET /api/v1/o/<org>/billing/` retorna os mesmos dados no campo `usage`, e a visão da organização na administração da plataforma também exibe esses números.

**Faturar o excedente.** Na renovação, a fonte de linhas `usage_lines` (ordem 510: após o armazenamento e antes dos descontos) lê o `UsageBalance` de cada medidor do período encerrado. Os termos seguem os itens vivos no último instante do período, de modo que um add-on contratado no meio dele já conta. Com `bill` e `used > included`, é gerada uma linha `overage` com:
- `quantity = ceil((used - included) / unit)`;
- `amount = quantity × unit_amount`;
- o `app_label` extraído do prefixo e o código do medidor em `InvoiceLine.metric` (imutável, como toda a linha);
- descrição contendo o rótulo e o código do medidor.

Múltiplos medidores geram linhas separadas em ordem alfabética do código. Períodos em trial ou sob `block` não geram cobrança, e a trava da assinatura evita duplicação em caso de repetição da renovação. Descontos de voucher continuam limitados ao total das cobranças, incluindo linhas de uso.

**Limitação: o último período de uma assinatura cancelada não é faturado.** Com o cancelamento agendado para o fim do período, a renovação encerra a assinatura sem emitir fatura e nenhuma fonte de linhas é executada — nem o excedente de uso nem o de armazenamento daquele período são cobrados. Por essa razão, durante o cancelamento agendado a política de uso passa para `block` (o consumo para na franquia); o armazenamento não tem essa trava e pode ultrapassar a franquia até o teto sem cobrança no último período.

**Regra para as apps.** Registre o consumo na mesma transação que enfileira o efeito externo (o job de envio), usando como chave de idempotência o identificador do registro de negócio (como o `sysid` da mensagem) — nunca telefone, e-mail ou nome. Caso o efeito falhe em definitivo, o job chama `void_usage`. Em testes, `skeleton.testing.billing.subscribe_with_usage(organization, {meter: termos}, now=...)` dá à organização um pacote base novo com os termos desejados e quita a primeira fatura, e `make_package(code, kind=..., apps=..., members=..., storage_mb=..., price=..., extra_member=..., extra_mb_micros=...)` cria um pacote com seu preço.

### Inadimplência

O estado de acesso da organização é sempre **derivado**, nunca preenchido manualmente: ele resulta da fatura em aberto mais antiga, dos prazos configurados na instância e de eventual prorrogação concedida pela plataforma. O job `billing.cycle` (de hora em hora) recalcula o estado após as renovações, e cada quitação de fatura o atualiza imediatamente (`skeleton/billing/dunning.py`).

| Fatura em aberto mais antiga | Estado | Efeito ([ganchos](#ganchos-de-direito)) |
|---|---|---|
| nenhuma vencida | `active` | Acesso normal |
| vencida há menos de `SKELETON_BILLING_GRACE_DAYS` (7) dias completos | `past_due` | Acesso normal, com aviso |
| menos de `SKELETON_BILLING_SUSPEND_AFTER_DAYS` (30) | `restricted` | Somente leitura para pessoas |
| a partir desse prazo, ou fatura `uncollectible` ou `refunded` | `suspended` | Apenas rotas de cobrança, para o administrador |

Regras complementares:

- **Pagamento em compensação:** um pagamento `pending` criado nos últimos `SKELETON_BILLING_PENDING_PAYMENT_HOLD_DAYS` (3) dias segura o estado em `past_due`, evitando bloquear quem já pagou via boleto ou Pix em trânsito.
- **Alerta de suspensão:** uma organização em `suspended` gera um alerta diário na caixa da plataforma para quem possui `billing.operate` ([alertas da plataforma](notifications.md#alertas-da-plataforma)).
- **Estorno, chargeback e pagamento duplicado:** um estorno integral ou chargeback sobre uma fatura paga altera seu status para `refunded` (zerando `amount_paid` e preservando todas as `InvoiceLine`), executa `refresh_access()` (suspendendo o acesso como em `uncollectible`, respeitando `access_override_until`), publica `billing.payment_refunded` e envia o alerta `platform.billing_payment_refunded`. Um estorno parcial é registrado no pagamento, publica `billing.payment_refunded` (com o valor estornado em `amount`) e envia o alerta `platform.billing_payment_refunded` (`partial=True`), sem suspender o acesso. Um segundo pagamento `succeeded` na mesma fatura já paga publica `billing.payment_duplicated` e envia o alerta `platform.billing_payment_duplicated`.
- **Prorrogação pela plataforma:** `access_override_until` (com motivo obrigatório) mantém a organização em `active` até expirar.
- **Cancelamento por inadimplência:** após `SKELETON_BILLING_CANCEL_AFTER_DAYS` (60), a assinatura é cancelada e as faturas vencidas passam a `uncollectible`. A organização permanece suspensa e **nenhum dado é apagado**. Dar baixa manual na fatura incobrável a quita e reativa o acesso.
- **Retentativas automáticas:** assinaturas `auto_charge` disparam novas tentativas nos dias configurados em `SKELETON_BILLING_RETRY_SCHEDULE_DAYS` (`1,3,5`) após o vencimento, usando os cobradores registrados pelo provedor (`dunning.register_collector`, [#400](https://github.com/alaorneto/skeleton/issues/400)).
- **Evento de mudança:** toda transição emite `billing.access_state_changed` com o novo `access_state`.

**Avisos.** As notificações de cobrança são obrigatórias, entregues por e-mail e na aplicação ao papel de administrador da organização, sem tabela-alvo (a entrega revalida se a pessoa ainda administra a organização). Cada etapa é disparada uma única vez (`dedupe_key`), mesmo que o job execute novamente:
- `billing.trial_ending` (três dias antes do fim do trial, com a data da primeira fatura, `first_invoice_at`);
- `billing.invoice_issued`;
- `billing.invoice_overdue`;
- `billing.payment_failed`;
- `billing.payment_received`;
- `billing.access_restricted`;
- `billing.access_suspended`.

O aviso de uso `billing.usage_threshold` não é obrigatório: é disparado ao cruzar 80% e 100% do limite efetivo de um medidor (a franquia em `block`, ou o teto em `bill`; sem teto, não há aviso), uma vez por medidor, período e limiar (`usage:<medidor>:<início do período>:<80|100>`). Como o cruzamento é verificado sob a trava do contador, consumos concorrentes não geram duplicidade. O payload carrega apenas código do medidor, `used`, `limit`, `threshold` e início do período — nunca chave de idempotência nem dados pessoais.

### Impostos

O núcleo não calcula impostos. Projetos que precisem de tributação registram uma calculadora em `ready()` via `skeleton.billing.tax.register_tax_calculator(...)`, que recebe a conta e as linhas da fatura e devolve o imposto na menor unidade da moeda. A emissão de nota fiscal permanece fora do núcleo e pode ser acionada por um consumidor do evento `billing.invoice_paid`.

## Provedores de pagamento

Como não existe um padrão aberto de assinaturas entre provedores, o núcleo gerencia a assinatura e delega ao provedor apenas operações comuns (`skeleton/billing/providers/base.py`, protocolo `PaymentProvider`): criar cliente, abrir um **checkout hospedado** para uma fatura (sem que dados de cartão passem pelo servidor), cobrar um meio salvo, **consultar um pagamento**, estornar e **verificar webhooks**.

Os adaptadores são registrados em código com `register_provider`. Toda saída HTTP passa obrigatoriamente por `skeleton.common.outbound_http`, com hosts dos provedores fixados como constantes em código e respostas limitadas a 1 MiB (`max_response_bytes`). SDKs oficiais não são usados porque contornariam a proteção anti-SSRF e introduziriam dependências externas.

**Contas de provedor.** A tabela global `ProviderAccount` armazena a chave da API e o segredo de webhook cifrados com `BILLING_ENCRYPTION_KEYS` (redigidos na auditoria; recifragem com `rotate_encryption_keys --keyring BILLING_ENCRYPTION_KEYS`, [rotação das chaves](maintenance.md#rotação-das-chaves-de-cifra)), as moedas aceitas (vazio aceita todas), o modo (`test` ou `live`) e a marcação de conta padrão. A `BillingAccount` guarda apenas o provedor, o identificador do cliente nele e o meio salvo (token do provedor, bandeira e últimos quatro dígitos — nunca o número do cartão).

| Fluxo | Como funciona |
|---|---|
| Checkout | `payments.create_checkout(fatura, return_url=...)` grava um `CheckoutAttempt`, solicita a página hospedada ao provedor usando o `sysid` da tentativa como chave de idempotência e armazena o link retornado (dado sensível). Nenhuma linha fica travada durante a chamada externa. A referência enviada ao provedor segue o formato `<sysid da organização>:<sysid da fatura>`. Em `BillingService.checkout`, `return_url` exige esquema `https://` (fora de `DEBUG`) e host pertencente à instância ou ao endereço/domínio próprio comprovado da organização atual. Valores monetários enviados a provedores decimais (Mercado Pago e Asaas) são serializados diretamente de `Decimal` sem conversão por `float`. |
| Cobrança automática | Faturas de renovação de assinaturas `auto_charge` enfileiram `billing.collect`, que cobra o meio salvo com a chave `collect:<fatura>:<tentativa>`, impedindo cobrança dupla caso o worker caia após a chamada. As retentativas da [inadimplência](#inadimplência) usam a mesma tarefa com o número da tentativa seguinte. Recusas disparam `billing.payment_failed` e agendam a próxima tentativa. |
| Webhook | `POST /billing/webhooks/<provedor>/<sysid da conta>/` fica fora de `/o/` e `/api/`, sem sessão nem CSRF. Limita corpo (256 KiB) e taxa por conta, valida assinatura ou token em tempo constante, grava `ProviderEvent` uma única vez por `(conta, id do evento)` (repetições respondem 200 sem efeito), enfileira `billing.process_event` e responde 200. Webhooks rejeitados respondem 400 sem efeito colateral. |
| Processar o aviso | O job **consulta o pagamento diretamente no provedor** com a chave da plataforma, pois o corpo do webhook não é confiável. A fatura só é marcada como paga se o pagamento consultado corresponder àquela fatura, na mesma moeda e pelo valor em aberto; divergências registram `amount_mismatch` sem alterar o estado contábil. |
| Conciliação | A cada 30 minutos por organização, `billing.reconcile` seleciona pagamentos pendentes há pelo menos 15 minutos no início da janela. Cada página despacha até 25 pagamentos e, se necessário, uma continuação por chave. |

### Stripe

Implementado em `skeleton/billing/providers/stripe.py` (código `stripe`). Cadastre a conta de provedor com a chave secreta (`sk_test_…` em teste ou `sk_live_…` em produção) e o segredo do endpoint (`whsec_…`). No painel da Stripe, configure o webhook `https://<origem pública>/billing/webhooks/stripe/<sysid da conta>/` para os eventos `checkout.session.completed`, `payment_intent.succeeded` e `payment_intent.payment_failed`.

- **Checkout:** Checkout Session com `mode=payment`, um item no valor devido, a referência em `client_reference_id` e nos metadados do PaymentIntent, e `setup_future_usage=off_session` para salvar o cartão visando renovações futuras. Os meios aceitos (cartão, boleto, Pix) refletem os métodos habilitados na conta Stripe.
- **Cobrança automática:** PaymentIntent com `off_session=true, confirm=true` usando o meio salvo. Recusa (402) ou exigência de autenticação (`requires_action`) contam como falha, exigindo pagamento via checkout.
- **Consulta e estorno:** `GET /v1/payment_intents/<id>` (referências `cs_` passam antes pela Checkout Session) e leitura do meio de pagamento para bandeira e últimos dígitos. Estorno via `POST /v1/refunds`.
- **Webhook:** cabeçalho `Stripe-Signature` com `t` e `v1`, HMAC-SHA256 de `"<t>.<corpo>"` e tolerância de cinco minutos; qualquer `v1` válido é aceito, suportando rotação de segredo.
- **Idempotência e versão:** todo POST envia `Idempotency-Key`, e `Stripe-Version` é fixado em `2024-06-20` para evitar mudanças inesperadas de resposta após atualizações no painel.

### Mercado Pago

Implementado em `skeleton/billing/providers/mercadopago.py` (código `mercadopago`). A chave é o access token (`TEST-…` ou `APP_USR-…`), e o segredo é a assinatura secreta das notificações obtida no painel de integrações. Cadastre a URL de notificação `https://<origem pública>/billing/webhooks/mercadopago/<sysid da conta>/` com o evento de pagamentos. Aceita as moedas do Mercado Pago (ARS, BRL, CLP, COP, MXN, PEN, UYU).

- **Checkout:** Checkout Pro (`POST /checkout/preferences`) com um item, referência em `external_reference` e `back_urls`, permitindo pagamento por cartão, Pix ou boleto na página do Mercado Pago (`sandbox_init_point` em teste). Os valores são enviados em formato decimal.
- **Cobrança automática:** **não oferecida**. Cartões salvos no Mercado Pago exigem código de segurança a cada cobrança fora das assinaturas nativas do provedor, que o núcleo não utiliza. Cada fatura é paga por checkout, Pix ou boleto, e essa capacidade fica desabilitada.
- **Consulta e estorno:** `GET /v1/payments/<id>`: `approved` quita a fatura, `rejected` e `cancelled` marcam falha, `refunded` e `charged_back` registram estorno, e os demais status permanecem pendentes (como Pix ou boleto aguardando compensação). A notificação carrega apenas o identificador. Estorno via `POST /v1/payments/<id>/refunds`.
- **Webhook:** cabeçalho `x-signature` com `ts` e `v1`, HMAC-SHA256 do manifesto `id:<data.id>;request-id:<x-request-id>;ts:<ts>;` (usando `data.id` da query string em minúsculas ou do corpo) e tolerância de cinco minutos.
- **Idempotência:** todo POST envia `X-Idempotency-Key`.

### Asaas

Implementado em `skeleton/billing/providers/asaas.py` (código `asaas`), restrito a BRL: contas com outra moeda são recusadas já no cadastro, e contas sem moeda especificada assumem BRL. A chave é a API key (`$aact_…`), e o modo direciona chamadas para `api-sandbox.asaas.com` ou `api.asaas.com`. No painel, cadastre o webhook `https://<origem pública>/billing/webhooks/asaas/<sysid da conta>/` com os eventos de cobrança e um **token de autenticação**, que atua como segredo de webhook da conta. O cliente precisa ter CPF ou CNPJ informado no documento da conta de cobrança.

- **Checkout:** `POST /v3/payments` com `billingType=UNDEFINED` (o pagador escolhe Pix, boleto ou cartão em `invoiceUrl`) e referência em `externalReference`. Como o Asaas não possui cabeçalho de idempotência, o adaptador busca antes uma cobrança aberta com a mesma referência e a reaproveita, evitando duplicidade em novas tentativas.
- **Cobrança automática:** `billingType=CREDIT_CARD` com o `creditCardToken` obtido no primeiro pagamento por cartão e `externalReference` estável por fatura e tentativa (`<org>:<fatura>:<hash da tentativa>`). Antes de criar nova cobrança, consulta cobranças existentes em `PENDING`, `CONFIRMED`, `RECEIVED` ou `RECEIVED_IN_CASH` para impedir cobrança dupla após quedas de rede. Atenção ao testar no sandbox: algumas contas Asaas exigem `remoteIp` na cobrança tokenizada.
- **Consulta e estorno:** `GET /v3/payments/<id>`: `RECEIVED`, `CONFIRMED` e `RECEIVED_IN_CASH` quitam a fatura; `REFUNDED`, `REFUND_REQUESTED`, `REFUND_IN_PROGRESS`, `PARTIALLY_REFUNDED` e `CHARGEBACK_*` registram estorno; `OVERDUE` permanece pendente (quem decide o atraso é a régua do núcleo). Estorno via `POST /v3/payments/<id>/refund`.
- **Webhook:** o Asaas envia o token no cabeçalho `asaas-access-token`, sem HMAC. O token é comparado em tempo constante e, como em todos os provedores, o pagamento é consultado antes de qualquer alteração, de modo que corpos forjados não têm efeito. Quando o payload não inclui `id`, o identificador do evento combina tipo de evento, pagamento, status e `dateCreated` para não confundir transições distintas. Em todos os provedores, segredos de webhook vazios são recusados e entregas simultâneas do mesmo evento respondem 200 de forma idempotente.

Em testes, `skeleton.testing.billing.use_fake_provider()` registra um provedor em memória, determinístico e sem rede, acompanhado de uma conta padrão. Com a cobrança ligada e sem `SKELETON_PUBLIC_URL` válido, `check --deploy` emite o aviso `skeleton.W037`, pois o provedor não teria endereço para enviar webhooks nem para retornar após o checkout.

### Conciliação por pagamento (#1436)

Cada `billing.reconcile_payment` consulta um pagamento. Prefere a conta vinculada se habilitada para o provedor e, na falta dela, a padrão habilitada. Antes de aplicar a resposta, confere a referência e a fatura, trava a fatura e relê a pendência, o vínculo e a revisão da conta do provedor. Se um webhook já resolveu a pendência, a resposta antiga é descartada. Só `apply_status` altera o estado financeiro.

O erro transitório do provedor permite repetir a unidade afetada. Os demais pagamentos podem avançar independentemente. A função síncrona `reconcile()` continua disponível para uma passagem completa.

## Superfícies

- **Capacidades:** `billing.view` (consultar pacotes, uso, estimativa e faturas) e `billing.manage` (trocar de pacote, contratar e remover add-ons, pagar, cancelar, resgatar voucher e editar dados de cobrança), atribuídas ao papel de administrador da organização. Rotas isentas em modo suspenso exigem `billing.manage`; avisos são enviados a quem tem `billing.view`.
- **Página `/o/<org>/billing/` ([#1040](https://github.com/alaorneto/skeleton/issues/1040), [#1489](https://github.com/alaorneto/skeleton/issues/1489)):** abre com o que pede uma ação. Com fatura vencida, o destaque diz quanto falta, desde quando e em que dia a organização passa a só leitura (`BillingService.overdue_invoice`), com **Pagar**; durante a gratuidade, "Grátis até <data>. Primeira fatura em <data>.". Depois vêm **Seu pacote** (apps, usuários e espaço incluídos, preço mensal, situação, troca agendada com **Manter o pacote atual**, **Trocar de pacote**, cancelar ou retomar), **Add-ons** numa só tabela (contratados com **Remover** ou **Manter**, disponíveis com **Contratar**), **Próxima fatura** (`engine.preview_renewal`: as mesmas linhas da renovação, sem gravar nada, com os excedentes pelo pico até agora e os descontos sem consumir meses), **Descontos** com o resgate de voucher, **Faturas** (12 por página, com **Ver faturas mais antigas**; **Pagar** redireciona para a página hospedada do provedor fora do lock da organização) e **Dados de cobrança**. O uso do período fica na aba Consumo. Quem tem só `billing.view` vê tudo sem as ações. Com a cobrança desligada, a tela diz isso por escrito. Permanece acessível mesmo sob acesso limitado.
- **Trocar de pacote (`/o/<org>/billing/package/`):** cartões com os pacotes base, o preço, a diferença para o atual e quando vale ("Vale agora; a diferença proporcional vem na próxima fatura." ou "Vale em <data>, no fim do período já pago."), com aceite dos termos (a versão fica registrada na conta). O cartão compara com o pacote atual e avisa quando a organização já usa mais do que ele inclui. Contratar e remover um add-on passam por uma confirmação que diz o que muda ("<preço> por mês; a próxima fatura cobra o proporcional de hoje até <data>", ou "Grátis até <data>" na gratuidade; "O add-on sai em <data>, no fim do período já pago, sem reembolso", com as apps que saem junto). Depois de contratar um add-on com apps, a pessoa vai para **Aplicativos**, onde falta ativá-las. Recusas voltam à página com a mensagem (400, ou 409 com o acesso restrito), nunca com erro 500.
- **Consumo (`/o/<org>/billing/consumption/`, [#1087](https://github.com/alaorneto/skeleton/issues/1087)):** em Configuração › Plano e consumo, para quem tem `billing.view`, com a cobrança ligada ou não.
  - **Pacotes:** o pacote base e os add-ons, com usuários, espaço e preço mensal, o que foi contratado à parte e o **total fixo por mês**.
  - **Usuários e espaço:** em uso, a franquia ("5 do pacote base + 2 dos add-ons + 3 contratados"), o pico do período, o excedente com o valor estimado na próxima fatura, o preço do adicional e o teto, com o selo "Acima do limite" quando o uso passa da franquia mais o teto.
  - **Ajustar**, com `billing.manage` e um pacote base que vende adicional: um só formulário com usuários contratados, espaço contratado (GB) e os tetos do excedente. **Revisar ajuste** (`/o/<org>/billing/consumption/adjust/`) mostra quando cada mudança vale e o novo total antes de salvar; tudo é gravado junto, numa transação. Se os números mudaram enquanto a pessoa decidia, nada é gravado e a tela volta com os valores atuais (409). Os endereços antigos `allowance/` e `cap/` levam ao consumo.
  - **Trocar de pacote e add-ons:** "Trocar de pacote", "Contratar" e "Remover" usam as páginas da cobrança e voltam ao consumo (`next`, aceito só com esse endereço da própria organização).
  - **Sem a cobrança:** só leitura, sem preços, pico nem ajustes, com "Para mudar o pacote ou a franquia, fale com quem administra a plataforma."
  - A página fica sob o segmento `billing`, então continua acessível sob restrição de pagamento. A página `/o/<org>/billing/` traz o link "Ver consumo e ajustar usuários e espaço".
- **Aplicativos (`/o/<org>/apps/`):** apps oferecidas pela plataforma mas ainda não contratadas aparecem como "Não contratado" (`ApplicationState.contract_required`). Quem tem `billing.view` vê o preço por mês do add-on mais barato que traz a app ou, sem add-on, do pacote base; quem tem `billing.manage` ganha o botão **Contratar**, que abre a confirmação do add-on ou a troca de pacote. Os demais leem só que o aplicativo não está contratado, sem preço nem plano.
- **API REST:** `/api/v1/o/<org>/billing/`, `/api/v1/o/<org>/billing/consumption/` e `/api/v1/o/<org>/billing/<ação>/` ([API](api.md#recursos)).
- **API de serviços:** `BillingService` ([API de serviços](service-api.md#billingservice)).

## Operação da plataforma

A administração da cobrança fica em `/platform/billing/` (`skeleton/web/platform/billing_views.py` sobre `skeleton/billing/platform.py`):

- **Pacotes e preços ([#1035](https://github.com/alaorneto/skeleton/issues/1035)):** o preço de cada pacote é definido junto com o pacote, em `/platform/packages/` ([instâncias de produto](product-instances.md#4-pacotes-de-apps-e-com-cobrança-seus-preços)), só pelo administrador da plataforma; `/platform/billing/` traz apenas o atalho **Ver pacotes e preços**.
- **Contas em atraso ([#1491](https://github.com/alaorneto/skeleton/issues/1491)):** a primeira aba lista quem tem fatura vencida, da mais antiga para a mais nova: a fatura, há quanto tempo venceu, o valor, o acesso atual e o que vem depois ("Somente leitura em <data>"). A linha leva à cobrança da organização e oferece **Prorrogar acesso** e **Dar baixa**. Só o administrador da plataforma vê a aba; o papel **Operador de cobrança** abre direto em **Vouchers**. A lista lê apenas [`AccountStanding`](#modelo-de-dados), sem abrir o contexto de nenhuma organização.
- **Vouchers e Contas de provedor (`?tab=vouchers` e `?tab=providers`):** gerenciam vouchers (criar, ativar e desativar) e contas de provedor, cada formulário na própria página (segredos nunca são exibidos; campo vazio mantém o segredo atual; salvar exige autenticação recente; a página de edição mostra a URL de webhook da conta). Tanto o administrador da plataforma quanto o papel limitado **Operador de cobrança** (`billing`, capacidade `billing.operate`) operam o catálogo.
- **Formulários ([#947](https://github.com/alaorneto/skeleton/issues/947)):** são formulários Django em `skeleton/web/platform/billing_forms.py`. Valores aceitam vírgula para os centavos (`skeleton.common.money.parse_localized`, nunca `float`), percentuais são lidos como `Decimal` e datas usam `type=date`. Entrada inválida — inclusive o que o serviço recusa — volta ao formulário com status 400, os valores digitados (menos os segredos) e a mensagem no campo, nunca com erro 500. A data "Pode ser usado até" de um voucher é o último dia de uso: ele deixa de valer às 0h (UTC) do dia seguinte. Desativar um voucher não pede confirmação, porque ele pode ser reativado na mesma linha.
- **Conta de uma organização (`/platform/organizations/<id>/billing/`, restrito ao administrador):** exibe assinatura, faturas e pagamentos e, com fatura vencida, abre dizendo em que dias o acesso muda sem pagamento. Oferece cinco ações, cada uma na própria página e com o que ela muda, todas com **motivo obrigatório** gravado junto ao registro alterado:
  - **baixa manual:** registra um pagamento `offline` com a nota e quita a fatura, mesmo se incobrável;
  - **anular:** cancela a fatura gravando o motivo em `Invoice.status_note`;
  - **prorrogação de acesso:** mantém o acesso ativo até uma data definida (`access_override_reason`), com a revisão da conta de cobrança;
  - **cortesia:** dá à organização o pacote base escolhido (com o preço atual dele na moeda da conta; `no_price` sem preço; um pacote mais barato vale no fim do período, como qualquer troca), aplica um voucher de 100% permanente para as renovações, restrito à organização, e dá baixa manual na fatura inicial emitida no ato, com a nota;
  - **dia da fatura** (`platform.set_billing_day`, com a revisão da assinatura): de 1 a 31, vale a partir da próxima fatura, e o período entre elas é cobrado proporcionalmente; a página mostra a próxima fatura como "<data>; depois, todo dia <N>" (acima de 28, "ou no último dia do mês"). Sem assinatura, a ação não aparece.

  Essas ações abrem `system_context` da organização com o motivo `platform:billing`, permitido apenas ao administrador da plataforma durante uma requisição.
- A página da organização na administração da plataforma mostra, ao lado, o pagamento e o dia em que o acesso muda, com o atalho **Ver a cobrança**.

Relatórios financeiros (como receita recorrente e taxa de cancelamento) ficam previstos como evolução futura.
