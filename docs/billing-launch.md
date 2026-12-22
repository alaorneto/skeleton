# Abrir o cadastro de organizações com cobrança

Roteiro para levar uma instância do zero até aceitar cadastros pagos em produção: pessoas criam a própria organização em `/organizations/new/`, escolhem o pacote base e os add-ons, veem o custo mensal e passam a ser cobradas todo mês. É o fechamento do [epic #1031](https://github.com/alaorneto/skeleton/issues/1031) ([#1041](https://github.com/alaorneto/skeleton/issues/1041)).

Público: o administrador da plataforma e quem opera o deployment. As regras ficam nas referências — [cobrança](billing.md), [instâncias de produto](product-instances.md) e [limites da organização](organization-limits.md) —; aqui está só a ordem dos passos, onde fazer cada um e como conferir. Os exemplos são neutros: o pacote base *Essencial*, o add-on *Relatórios* e o voucher `LANCAMENTO20`.

Faça o roteiro inteiro primeiro numa instância de **homologação** (passos 1 a 6), com a conta do provedor em modo teste, e repita na de produção trocando só o passo 7.

## 1. Pré-requisitos

| O quê | Onde | Como conferir |
|---|---|---|
| Origem pública do site em `SKELETON_PUBLIC_URL` (só esquema e host, como `https://app.example.com`): é o endereço dos webhooks e da volta do checkout | `/platform/instance/` ou `manage.py instance set public_url https://app.example.com` | `manage.py check --deploy` sem `skeleton.W037` |
| Keyring da cobrança em `BILLING_ENCRYPTION_KEYS` (Fernet, separado dos demais; cifra as chaves dos provedores) | `/platform/instance/`, seção "Chaves de cifra", ou `manage.py instance set billing_encryption_keys <chave>` | `manage.py check` sem `skeleton.E037` (e sem `skeleton.E026`, keyring inválido) |
| Envio de e-mail funcionando: quem se cadastra confirma o e-mail antes de criar a organização, e os avisos de cobrança saem por e-mail | `/platform/instance/` (`EMAIL_URL`, `DEFAULT_FROM_EMAIL`; [e-mail](deployment.md#health-email-e-operação)) | Uma conta nova recebe o e-mail de confirmação |
| Uma conta no provedor de pagamento ([Stripe](billing.md#stripe), [Mercado Pago](billing.md#mercado-pago) ou [Asaas](billing.md#asaas)) em **modo teste**, com a chave da API e o segredo (ou token) do webhook | Painel do provedor | — |
| Worker e agendador rodando: renovação, cobrança automática, conciliação e avisos são jobs | Deployment ([quem executa o quê](deployment.md#quem-executa-o-quê)) | `/platform/jobs/` sem jobs esgotados |

Gere a chave Fernet com:

```bash
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

O webhook é configurado no painel do provedor depois do passo 2, quando a conta de provedor já existe na plataforma e tem o seu `sysid`.

## 2. Configuração da instância

Em `/platform/instance/` (seções "Cobrança", "Segurança e acesso", "Limites e retenção" e "Arquivos"; ou `manage.py instance set <chave> <valor>`, [alterar a configuração](deployment.md#alterar-a-configuração-depois-do-setup-147); em cluster, a tela fica só leitura e as chaves vêm do arquivo de ambiente):

| Setting | Valor de lançamento | Por quê |
|---|---|---|
| `SKELETON_BILLING_ENABLED` | `true` | Liga a cobrança. O job `billing.cycle` só é agendado quando a cobrança está ligada na partida: reinicie a instância ("Pedir reinício" na mesma tela) |
| `SKELETON_BILLING_DEFAULT_CURRENCY` | a moeda dos preços (padrão `BRL`) | A conta de cobrança de cada organização nova nasce nessa moeda, e cada pacote precisa de preço nela |
| `SKELETON_BILLING_FREE_MONTHS` | `1` (no ensaio do passo 6, `0`) | Meses gratuitos no início, uma vez por organização ([ciclo de vida](billing.md#ciclo-de-vida)) |
| `SKELETON_BILLING_GRACE_DAYS`, `SKELETON_BILLING_SUSPEND_AFTER_DAYS`, `SKELETON_BILLING_CANCEL_AFTER_DAYS`, `SKELETON_BILLING_PAYMENT_TERMS_DAYS` | os prazos do contrato (padrões 7, 30, 60 e 7 dias) | Régua de [inadimplência](billing.md#inadimplência) |
| `SKELETON_ORGANIZATION_SIGNUP_ENABLED` | `true`, só depois do passo 6 | Abre `/organizations/new/` |
| `SKELETON_ORGANIZATION_SIGNUP_MAX_PER_PERSON` | quantas organizações uma pessoa pode criar (padrão `1`) | Teto por pessoa |
| `SKELETON_PUBLIC_SIGNUP` | `true` se qualquer pessoa pode criar a conta | O cadastro de organizações exige uma pessoa autenticada com e-mail confirmado; a conta sozinha não dá organização, vínculo nem permissão |
| `SKELETON_ORGANIZATION_MEMBER_LIMIT` | vazio | Os usuários incluídos nos pacotes já dão o limite; um padrão da instância seria **somado** a eles ([configuração](organization-limits.md#configuração)) |
| `SKELETON_FILES_ORG_QUOTA_BYTES` | vazio quando todo pacote base define MB | Só vale para quem não tem MB no pacote base ([cota por organização](files.md#cota-por-organização)) |

*Como conferir:* a tela mostra cada chave com a origem (`?origem=instance`); `manage.py instance show` lista o mesmo. Depois do reinício, `manage.py check --deploy` continua sem `skeleton.E037` e `skeleton.W037`.

**Conta do provedor.** Em `/platform/billing/` › **Contas de provedor** › **Cadastrar conta**: provedor, nome, **Modo** `test`, moedas (vazio aceita todas), **Chave da API**, **Segredo do webhook** e **Conta padrão** marcada. Salvar exige autenticação recente, e os segredos nunca voltam à tela. A página da conta (**Editar**) mostra o **Endereço do webhook**, `https://<origem pública>/billing/webhooks/<provedor>/<sysid da conta>/`: cadastre-a no painel do provedor com os eventos da seção do provedor em [provedores de pagamento](billing.md#provedores-de-pagamento).

*Como conferir:* o painel do provedor aceita a URL (alguns enviam um evento de teste; um evento sem pagamento correspondente não muda nada). A quitação de verdade é conferida no passo 6.

## 3. Apps dos pacotes

O direito a uma app vem do pacote: com a cobrança ligada, a organização usa as apps dos seus pacotes vigentes, e a plataforma só abre a porta ([ganchos de direito](billing.md#ganchos-de-direito)).

1. Instale as apps do produto ([atualizações](updates.md#apps)). Se elas vêm de outro publicador, cadastre o publicador e a fonte antes, conferindo a impressão digital da chave ([instalar apps de outro publicador](updates.md#instalar-apps-de-outro-publicador); repositório privado com o [token de leitura da fonte](updates.md#repositórios-privados)).
2. Em `/platform/apps/<app>/availability/`, deixe cada app dos pacotes disponível para **Todas as organizações** (pelo terminal, `manage.py set_app_availability <app> --mode all`). Não conceda apps uma a uma: quem decide quem usa é o pacote. Os acréscimos por app (seção "Acréscimos por organização") continuam somando aos limites; deixe-os vazios se a franquia está toda nos pacotes.

*Como conferir:* a página de disponibilidade diz "Disponível para todas as organizações ativas". Numa organização sem o pacote, a app aparece em `/o/<org>/apps/` como "Não contratada", com **Contratar** levando à cobrança.

## 4. Pacotes e preços

Em `/platform/packages/` (**Pacotes**; [a tela de pacotes](product-instances.md#4-pacotes-de-apps-e-com-cobrança-seus-preços)), crie cada pacote num formulário só:

- **Pacote base** *Essencial*: apps escolhidas na lista, 5 usuários e 1.024 MB incluídos, preço mensal R$ 99,00, usuário adicional R$ 15,00 e MB adicional R$ 0,0005 (até 6 casas). Marque **Padrão para organizações novas** (só um pacote base; é o que recebe uma organização criada pela plataforma) e **Oferecido no cadastro**.
- **Add-on** *Relatórios*: apps, +2 usuários e +512 MB, preço mensal R$ 30,00 (add-on não tem preço adicional). Marque **Oferecido no cadastro** se a pessoa pode contratá-lo já no cadastro.

Sem preço adicional, usuários e MB **param na franquia**; com ele, o que passa é cobrado pelo pico do mês ([cotas](billing.md#cotas)). Mudar um preço cria uma versão nova: as organizações atuais continuam na delas. Mudar apps, usuários ou MB vale para todas as organizações que têm o pacote.

*Como conferir:* a lista mostra cada pacote com o **preço atual** (nunca **Sem preço** num pacote oferecido), a oferta no cadastro e a situação ativa. A página do pacote mostra as versões do preço. `/platform/billing/` traz só o atalho **Ver pacotes e preços**.

## 5. Vouchers de lançamento

Em `/platform/billing/` › **Vouchers** › **Criar voucher** ([vouchers](billing.md#vouchers)): código `LANCAMENTO20`, tipo **Percentual**, 20%, **Por alguns meses** com 3 meses de desconto, **Máximo de usos** 100 e **Pode ser usado até** o último dia da campanha. Deixe **Só para a organização** vazio: um voucher restrito a uma organização é sempre recusado no cadastro, porque a organização ainda não existe.

Resgatado no cadastro, o desconto vale a partir da primeira fatura (com o mês grátis, as de 2º, 3º e 4º mês da organização). O administrador de uma organização já em andamento resgata em `/o/<org>/billing/`, e o desconto vale da próxima fatura em diante.

*Como conferir:* a tabela de vouchers mostra o desconto (20%), a duração (3 meses), os usos (0 de 100) e a validade. No resumo do cadastro, o código mostra o desconto sem gastar uso.

## 6. Ensaio em homologação

Com a conta do provedor em modo `test` e `SKELETON_BILLING_FREE_MONTHS=0` (a primeira fatura sai no cadastro, sem esperar um mês):

1. Ligue `SKELETON_ORGANIZATION_SIGNUP_ENABLED`. Confira em `/platform/organizations/policy/` que nenhuma regra da política das organizações novas é exigida na criação: com uma delas, o cadastro fica indisponível e a lista de organizações da plataforma avisa ([política das organizações novas](product-instances.md#5-política-das-organizações-novas-e-travas)).
2. Com uma conta de teste (e-mail confirmado), abra `/organizations/new/`, escolha *Essencial* e *Relatórios*, informe `LANCAMENTO20`, clique **Atualizar resumo** e confira mensalidades, total, franquia somada, desconto e datas. Aceite os termos e clique **Criar organização** ([cadastro do cliente](product-instances.md#7-cadastro-do-cliente)).
3. Sem meses grátis, o cadastro emite a primeira fatura (pacotes adiantados com o desconto do voucher) e leva ao **checkout de teste** do provedor. Pague com o meio de teste do provedor.
4. O webhook chega em `/billing/webhooks/<provedor>/<sysid>/`, o job `billing.process_event` consulta o pagamento no provedor e quita a fatura. Em `/o/<org>/billing/`, a fatura aparece **Paga** e o acesso **Em dia**. Se a fatura continuar em aberto, o webhook não está chegando: confira a URL, o segredo e `SKELETON_PUBLIC_URL` (a conciliação `billing.reconcile`, a cada 30 minutos, cobre um aviso perdido, mas não substitui o webhook).
5. Na mesma página, contrate e remova um add-on, troque de pacote em `/o/<org>/billing/package/` e veja a **Próxima fatura (estimativa)**. Em `/platform/organizations/<id>/billing/`, use **Mudar dia da fatura** (com motivo) e confira a data em **Próxima fatura**.
6. Pela API, o mesmo vale para quem integra: `GET /api/v1/o/<org>/billing/` e `POST /api/v1/o/<org>/billing/<ação>/` com `change-package`, `add-addon` e `remove-addon` (`code` e `terms_version`), sob `billing.manage` ([API](api.md#recursos)). Apps usam `BillingService` (`packages`, `current_packages`, `change_base_package`, `add_addon`, `remove_addon`, `next_invoice`; [API de serviços](service-api.md#billingservice)).
7. Volte `SKELETON_BILLING_FREE_MONTHS` para `1` e cadastre outra organização: ela nasce em gratuidade, sem fatura, e a página mostra "Grátis até <data>. Primeira fatura em <data>.".

As capacidades da organização são `billing.view` (ver pacotes, uso, estimativa e faturas) e `billing.manage` (contratar, trocar, pagar, cancelar, resgatar voucher e editar os dados de cobrança), do papel de administrador; na plataforma, o papel **Operador de cobrança** (`billing.operate`) opera vouchers e contas de provedor ([superfícies](billing.md#superfícies) e [operação da plataforma](billing.md#operação-da-plataforma)).

O núcleo registra na conta de cobrança que os termos foram aceitos e a versão deles, mas não traz o texto: publique-o onde a pessoa o leia antes de contratar, por exemplo na [página inicial pública](appearance.md#página-inicial-pública) da instância. Uma [landing page](landing-pages.md#levar-à-contratação) mostra ali os planos com o preço do catálogo e leva ao cadastro com o pacote marcado; confira esse caminho no ensaio.

## 7. Virada para produção

Na instância de produção, repita os passos 1 a 5 com a conta do provedor em **produção**:

1. Em `/platform/billing/` › **Contas de provedor** › **Cadastrar conta**, cadastre a conta com **Modo** `live`, a chave e o segredo de produção e **Conta padrão**. Se uma conta `test` foi cadastrada nesta instância, desmarque **Habilitada** nela: contas de cobrança ligadas a ela passam a usar a conta padrão habilitada da moeda.
2. Cadastre no painel de produção do provedor a URL de **Webhook** que a linha da nova conta mostra (o `sysid` é outro).
3. `SKELETON_BILLING_FREE_MONTHS` em `1` (ou o que o contrato prevê) e só então `SKELETON_ORGANIZATION_SIGNUP_ENABLED=true`.
4. `manage.py check --deploy` sem avisos (nenhum `skeleton.E037` nem `skeleton.W037`).

*Como conferir:* o primeiro pagamento real (a primeira fatura de uma organização interna, por exemplo) passa por webhook e quitação com os mesmos estados do ensaio: fatura **Paga** e acesso **Em dia**.

## 8. Acompanhamento

| O quê | Onde |
|---|---|
| Faturas, pagamentos e assinatura de uma organização; baixa manual, anulação, prorrogação de acesso, cortesia e dia da fatura (sempre com motivo) | `/platform/organizations/<id>/billing/` (atalho **Ver a cobrança** na página da organização) |
| Quem está com fatura vencida e quando o acesso muda | `/platform/billing/` › **Contas em atraso** |
| Organizações criadas pelo cadastro | `/platform/organizations/` › "Criadas por cadastro" |
| Valores em aberto e vencidos por moeda, MRR e organizações com valores vencidos (com `SKELETON_INSIGHTS_ENABLED`) | `/platform/insights/` ([resumo e métricas](platform-api.md#resumo-e-métricas-skeletoninsights)) |
| Alertas de suspensão, estorno e pagamento duplicado, para quem tem `billing.operate` | Caixa da plataforma ([alertas da plataforma](notifications.md#alertas-da-plataforma)) |
| Usuários e MB acima da franquia no mês corrente e o que vai para a próxima fatura (linhas `overage`, `metric` `members` e `storage`) | `/o/<org>/billing/`, seções **Uso neste período** e **Próxima fatura (estimativa)** |
| Jobs de cobrança (`billing.cycle`, `billing.usage_snapshot`, `billing.reconcile`, `billing.collect`) | `/platform/jobs/` |
| Leitura por uma instância central | Token de plataforma com `platform.billing:read` ([clientes e tokens](platform-api.md#clientes-e-tokens-de-plataforma)) |

Os avisos às organizações (fim da gratuidade, fatura emitida, vencida, pagamento recusado ou recebido, acesso restrito ou suspenso) saem sozinhos por e-mail e na aplicação ([avisos](billing.md#inadimplência)).
