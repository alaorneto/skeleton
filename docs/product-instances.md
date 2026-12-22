# Montar uma instância de produto

Uma **instância de produto** é uma instalação do Skeleton operada para vender um serviço: cada cliente corresponde a uma organização, os **níveis** comerciais do produto (por exemplo, básico, intermediário e completo) são modelados como **pacotes de apps**, e uma **instância central** — do mesmo operador — acompanha a operação das demais.

Este guia apresenta o roteiro na ordem de configuração, com links para a referência de cada etapa. Corresponde ao [epic #693](https://github.com/alaorneto/skeleton/issues/693). Os exemplos usam níveis genéricos: um pacote "básico" com a app A e um "completo" com as apps A e B.

## 1. Identidade da instância

Em `/platform/instance/`, na seção "Identidade", defina o nome e a finalidade da instância. O identificador (`instance_id`) é gerado automaticamente no `migrate` e nunca muda — é por ele que a instância central reconhece esta instalação ([API de gestão](platform-api.md#identidade-da-instância)).

## 2. Limite padrão de membros

Configure `SKELETON_ORGANIZATION_MEMBER_LIMIT` no catálogo da instância (em `/platform/instance/` ou via `manage.py instance set organization_member_limit 1`). Esse valor define a cota base de toda organização antes dos acréscimos vindos de apps ou assinaturas. Deixá-lo vazio mantém as organizações sem limite ([limites da organização](organization-limits.md#configuração)).

## 3. Apps dos níveis: disponibilidade e acréscimos

Instale as apps que compõem os níveis ([extensão](extending.md)). Bibliotecas first-party, como o calendário e o livro contábil, acompanham automaticamente as apps que dependem delas e não possuem disponibilidade, acréscimos, presença em pacotes nem preço próprios.

Para cada app instalada, acesse `/platform/apps/<app>/availability/` e configure:

- a disponibilidade (`selected` permite que a plataforma decida quais organizações recebem a app);
- na seção "Acréscimos por organização", quanto a app acrescenta a cada limite (por exemplo, A: `+2` membros; B: `+7` membros).

Com base `1`, o nível básico (A) oferece 3 membros e o completo (A e B) oferece 10 ([acréscimo por app](organization-limits.md#acréscimo-por-app)).

## 4. Pacotes de apps e, com cobrança, seus preços

Em `/platform/packages/` (**Pacotes** no menu; `/platform/bundles/` redireciona), crie um pacote para cada nível definindo suas apps, a ordem de exibição, o pacote padrão e quais opções aparecem no cadastro de clientes. Na página da organização, **Trocar pacote** abre uma tela só, com a escolha e o efeito dela: apps que entram e saem, limite de membros, armazenamento e, com a cobrança ligada, a mensalidade antes e depois ([#1491](https://github.com/alaorneto/skeleton/issues/1491)). **Nova organização** já escolhe o pacote base e os add-ons. Marcar "Travar as apps do pacote" impede que a organização as desative.

**Pacote base, add-on e franquia ([#1032](https://github.com/alaorneto/skeleton/issues/1032)).** Todo pacote tem um tipo, que não muda depois de criado:

- **pacote base**: o nível da organização. Cada organização tem no máximo um (`OrganizationBundle`); trocar substitui, nunca soma. Só um pacote base pode ser o padrão.
- **add-on**: soma apps, usuários e MB ao pacote base. Uma organização pode ter vários add-ons distintos (`OrganizationAddon`, no máximo um vivo por pacote). Um add-on precisa trazer apps, usuários ou MB.

Cada pacote define também a **franquia**: `included_members` (usuários) e `included_storage_bytes` (a interface fala em MB; 1 MB = 1.048.576 bytes). As apps da organização são a união das apps do pacote base e dos add-ons vigentes: trocar o pacote base, adicionar ou remover um add-on ativa as apps novas e desativa só as que nenhum outro pacote vigente traz. Os limites seguem a soma dos pacotes:

| Franquia | Pacote base vazio | Pacote base com valor |
|---|---|---|
| Usuários | os pacotes não limitam membros | base + usuários de cada add-on, pela fonte `packages` ([limites](organization-limits.md#a-regra)) |
| MB | vale o padrão da instância (`SKELETON_FILES_ORG_QUOTA_BYTES`) | base + MB de cada add-on ([cota de armazenamento](files.md#cota-por-organização)) |

Exemplo: o pacote base *Essencial* com 5 usuários e 1.024 MB e o add-on *Relatórios* com +2 usuários e +512 MB dão 7 usuários e 1.536 MB. Com pacotes que incluem usuários, deixe `SKELETON_ORGANIZATION_MEMBER_LIMIT` vazio: o padrão da instância é somado ao que os pacotes incluem.

Na página da organização, a seção "Pacotes" mostra o pacote base, a troca agendada (se houver) e os add-ons, com **Adicionar** e **Remover** (`/platform/organizations/<id>/addons/`): o `GET` com o add-on mostra o que ele acrescenta e a mensalidade nova, e o `POST`, com autenticação recente, aplica. O serviço é `skeleton.system.product_packages` (`change_base`, `add_addon`, `remove_addon`, `organization_packages`); `skeleton.system.bundles` continua exportando os nomes anteriores.

**A tela de pacotes ([#1035](https://github.com/alaorneto/skeleton/issues/1035)).** `/platform/packages/` lista os pacotes base e os add-ons em duas tabelas, com apps, usuários, MB, preço atual (com a cobrança ligada; **Sem preço** quando não há), organizações que têm o pacote, oferta no cadastro e situação. Um único formulário (`skeleton/web/platform/packages_forms.py`) cria ou edita o pacote: **Pacote** (tipo, nome, código e descrição; tipo e código não mudam depois), **Apps** (escolhidas na lista das apps instaladas que não são bibliotecas nem membros de suíte) e **Suítes** (as suítes instaladas e, à parte, cada membro opcional que o pacote inclui; [#1142](https://github.com/alaorneto/skeleton/issues/1142)), **Franquia** (usuários e MB incluídos no pacote base, ou a mais no add-on), **Preço** e **Uso** (só com a cobrança ligada: moeda da instância, preço mensal e, no pacote base, usuário adicional e MB adicional com até 6 casas, como `0,0005`; os medidores de uso registrados) e **Oferta**. Salvar é uma transação: o pacote com controle de revisão, o produto de cobrança e, com preço informado, uma nova versão do preço (termos iguais não gravam nada). Mudar apps, usuários ou MB vale para todas as organizações que têm o pacote: as apps que entram são ativadas nelas e as que saem são desativadas onde nenhum outro pacote vigente as traz. A página do pacote mostra as **versões do preço** (com quantas organizações estão em cada uma), define o preço em outra moeda e desativa uma versão (com confirmação). Recusas voltam ao campo com status 400 e os valores digitados.

**Pacotes com suítes ([#1142](https://github.com/alaorneto/skeleton/issues/1142)).** Um pacote cita [suítes](concepts.md#suíte-de-apps) instaladas em `AppBundle.suites` (`[{"suite_id", "optional": [app_id, ...]}]`), ao lado das apps avulsas em `apps`. A citação é uma referência viva, não uma cópia: a suíte traz os membros obrigatórios da versão instalada e os opcionais que o pacote lista (`bundle_apps`), e a ativação passa pela ativação da suíte. Uma app membro não entra em `apps` sozinha (`code="suite_member"`); uma suíte não instalada, um opcional que não é da suíte e uma suíte repetida são recusados. Quando uma versão nova da suíte acrescenta ou retira membros, a sincronização do estado enfileira o job global `system.suite_composition` (só o `suite_id` e os rótulos das apps), que leva as apps novas às organizações cujos pacotes vigentes citam a suíte e tira as que saíram onde nenhum pacote vigente as traz, numa transação por organização. Uma suíte desinstalada continua citada, não traz apps e a página do pacote avisa.

**Quando a mudança vale.** Sem política registrada (cobrança desligada), toda mudança vale na hora. A cobrança registra a política de pacotes (`skeleton.common.packages.register_package_policy`), que decide se a troca de pacote base ou a remoção de um add-on vale agora ou num instante futuro (o fim do período pago). Nesse caso a mudança fica agendada — `OrganizationBundle.scheduled_bundle`/`scheduled_for` ou `OrganizationAddon.ends_at` — e o job global `system.packages_due` (de hora em hora) a aplica no instante certo, numa transação por organização, sem consultar a política de novo. Escolher de novo o pacote base atual cancela a troca agendada; adicionar de novo um add-on com saída agendada desfaz a saída. A política é avisada de cada mudança na mesma transação (`after_change`, com um `PackageChange`) e diz se a cobrança decide o acesso às apps (`gates_apps`): nesse caso uma app que sai de um pacote não é desativada, porque o direito da cobrança a fecha e preserva a ativação.

**Preço ([#1034](https://github.com/alaorneto/skeleton/issues/1034)).** Com a [cobrança](billing.md#preço-dos-pacotes) ativada, cada pacote tem um produto de cobrança (`Product.bundle`) e versões de preço por moeda (`skeleton.billing.packages.set_package_price`): o pacote base tem o preço mensal e, opcionais, o preço do usuário adicional e o do MB adicional; o add-on tem só o preço mensal. Mudar o preço cria uma versão nova: organizações novas contratam a nova, as atuais continuam na delas. Atribuir pacotes com a cobrança ligada cria e encerra os itens da assinatura na mesma transação; um pacote sem preço na moeda da organização é recusado (`no_price`). As apps de qualquer pacote passam a ser pagas: a organização tem direito às apps dos seus pacotes vigentes. Toda organização nova recebe o pacote base padrão e, com a cobrança ligada, `SKELETON_BILLING_FREE_MONTHS` meses grátis (padrão `1`, uma vez por organização).

## 5. Política das organizações novas e travas

Em `/platform/organizations/policy/`, configure o que toda organização nova recebe ao nascer: valores iniciais (opcionais ou travados) ou campos obrigatórios preenchidos pela plataforma na criação.

Para organizações já existentes, trave configurações individualmente em `/platform/organizations/<id>/settings/`. Campos travados ficam desabilitados na interface e têm qualquer tentativa de alteração recusada na tela, na API REST e na API de serviços ([configurações geridas pela plataforma](managed-settings.md)). Campos de app exclusivos da plataforma declaram `"managed_by": "platform"` no manifesto e são definidos em `/platform/organizations/<id>/apps/<app>/configuration/`.

## 6. Armazenamento por cliente e GB adicional

A organização acompanha o próprio consumo em Configuração › Plano e consumo › **Consumo** ([cobrança](billing.md#superfícies)): pacote base, add-ons, usuários e espaço contra a franquia, pico e excedente. Com a cobrança ligada, ela troca o pacote, contrata e remove add-ons, contrata usuários e GB à parte e define o teto do excedente ali; sem a cobrança, a tela é só leitura e as mudanças ficam com a plataforma.

Configure `FILES_STORAGE_ENCRYPTION_KEYS` e cadastre os buckets em `/platform/storage/`, marcando um deles como padrão. Toda organização nova nasce vinculada ao local padrão (ou ao escolhido no formulário de criação) sem visualizar qual local utiliza. A troca de local só é permitida enquanto a organização não tiver arquivos gravados ([locais de armazenamento](files.md#locais-de-armazenamento-da-plataforma)).

A franquia de armazenamento é a dos pacotes (MB do pacote base mais os de cada add-on), e o preço do MB adicional fica no preço do pacote base (`extra_storage_mb_micros`, cobrado a partir de [#1037](https://github.com/alaorneto/skeleton/issues/1037)). A cota definida manualmente pela plataforma continua atuando como teto soberano.

## 7. Cadastro do cliente

Ative `SKELETON_ORGANIZATION_SIGNUP_ENABLED` e, se necessário, ajuste `SKELETON_ORGANIZATION_SIGNUP_MAX_PER_PERSON` (padrão `1`; o limite por pessoa é verificado sob trava da linha de usuário para evitar ultrapassagem em cadastros simultâneos).

Com o cadastro ligado, qualquer pessoa autenticada com e-mail verificado pode criar sua organização em `/organizations/new/`:
- o campo do identificador verifica em tempo real se o valor já está em uso, e o servidor revalida na submissão;
- a pessoa escolhe um dos **pacotes base** e os **add-ons** marcados "Oferecido no cadastro" (cada cartão mostra as apps, os usuários e os MB e, com a cobrança ligada, o preço por mês e os preços adicionais do pacote base) e torna-se administradora da organização, já sujeita à política de organizações novas e ao local de armazenamento padrão;
- com a cobrança ligada, informa um **voucher** (opcional) e vê o **resumo** antes de criar ([#1039](https://github.com/alaorneto/skeleton/issues/1039)): a mensalidade de cada pacote e o total por mês, a franquia somada (base + add-ons), o preço do usuário e do MB acima dela, o desconto do voucher e por quantos meses vale, o fim do período gratuito, a data da primeira fatura e o dia das seguintes. O resumo é calculado no servidor por `skeleton.billing.quote.quote` com os preços atuais na moeda da instância; o voucher é conferido por `skeleton.billing.vouchers.preview`, sem resgatar, contar uso nem gastar tentativas. Sem JavaScript, o botão **Atualizar resumo** (`action=preview`) só recalcula a página com o que foi marcado (200, nada é criado) e **Criar organização** (`action=create`) valida e cria; recusas voltam no campo com status 400 e os valores digitados;
- criar é uma transação (`skeleton.tenancy.signup.signup_organization`): o pacote base vira o da organização (no lugar do padrão), cada add-on é contratado com ele e as apps dos pacotes ficam ativas; com a cobrança ligada, os preços iniciam a assinatura, gratuita nos primeiros `SKELETON_BILLING_FREE_MONTHS` meses (sem fatura no cadastro), o voucher é resgatado (`vouchers.redeem`, com o limite de tentativas) e o aceite dos termos (obrigatório) fica na conta de cobrança. Sem meses gratuitos, o pacote base e os add-ons entram numa única primeira fatura, já com o desconto do voucher (`engine.opening_invoice`), e a pessoa vai ao pagamento. Um pacote sem preço na moeda da conta (`no_price`, no campo do pacote base ou dos add-ons) ou um voucher inexistente, inativo, vencido, esgotado ou restrito a uma organização (sempre recusado no cadastro, porque a organização ainda não existe; resposta neutra `invalid_voucher`) desfaz tudo: nenhuma organização é criada;
- com a cobrança desligada, a pessoa escolhe o pacote base e os add-ons sem preços, voucher nem termos, e o resumo mostra só a franquia.

A página pública pode levar direto a esse cadastro com o pacote e os add-ons marcados: `/organizations/new/start/?bundle=<código>&addons=<código>` guarda a escolha na sessão, passa pela conta ou pelo login e abre o formulário já preenchido ([levar à contratação](landing-pages.md#levar-à-contratação)).

Se a política tiver alguma regra marcada como exigida na criação, o cadastro público fica indisponível (e a lista de organizações da plataforma exibe um aviso). O filtro "Criadas por cadastro" lista as organizações originadas por esse fluxo.

Para abrir o cadastro com cobrança em produção, com o ensaio no modo teste do provedor e a verificação de cada passo, siga o roteiro [Abrir o cadastro com cobrança](billing-launch.md).

## 8. Cliente da API de plataforma

Ative `SKELETON_INSIGHTS_ENABLED` para que a instância colete o resumo por organização e as métricas diárias consultadas pela central ([resumo e métricas](platform-api.md#resumo-e-métricas-skeletoninsights)).

Em `/platform/api-clients/`, crie um cliente para a instância central e emita um token com os escopos necessários (`platform.instance:read`, `platform.organizations:read`, `platform.billing:read`, `platform.metrics:read` e, somente se precisar do contato de cobrança, `platform.billing_contacts:read`), definindo a validade e, de preferência, restringindo à rede de origem da central. O token é exibido uma única vez ([clientes e tokens de plataforma](platform-api.md#clientes-e-tokens-de-plataforma)).

## 9. Na instância central

Configure `REMOTE_INSTANCE_ENCRYPTION_KEYS` e, em `/platform/remote-instances/`, cadastre uma conexão para cada instância de produto informando o endereço base, o token gerado no passo 8 e a organização da central autorizada a lê-la. O botão "Testar" confirma a conexão e fixa a identidade da instância remota.

A app leitora, instalada na organização autorizada, coleta os dados das remotas em jobs via `RemoteInstanceService`: organizações (com cursor incremental, trazendo apenas o que mudou desde a última coleta), faturas, pagamentos e métricas ([instância central](platform-api.md#instância-central-conexões-remotas)). A própria instância também exibe seu resumo local em `/platform/insights/`.

## 10. Fora deste roteiro

Ficam previstos como evoluções futuras:
- troca de pacote pela própria organização sem uso do subsistema de cobrança;
- movimentação de arquivos entre locais de armazenamento;
- escrita nas instâncias remotas a partir da central;
- relatórios financeiros além das métricas diárias.
