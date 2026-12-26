# Atualizar o sistema base e as apps

Este guia orienta quem opera uma instalação: como atualizar o sistema base e as apps, de onde vêm as versões, como utilizar um fork e como agir quando algo falha. A referência completa do agente, das chaves de configuração e das rotas permanece em [deployment](deployment.md#agente-independente-de-deployment).

## Visão geral

O fluxo separa responsabilidades de ponta a ponta: quem publica assina os artefatos; o agente de deployment no servidor verifica e instala; e a tela da plataforma apenas solicita e exibe o andamento. Nenhuma mudança é aplicada sem que o operador examine o plano e confirme a execução, e cada passo corresponde a uma operação completa do agente.

```
publicador ── workflow "Artefatos de release" ──► release do GitHub
   (chave privada no ambiente "release")           django-skeleton-<v>.skapp      (pacote do core)
                                                    skeleton-<v>.release.skapp     (pacote de release)
                                                    skeleton-index.json            (índice assinado)
                                                             │
                                  agente ◄───────────────────┘  verifica assinatura (publicadores aprovados),
                                    │                            hashes, linha de versão, alvo
                                    ▼
                          /platform/updates/  ── mostra o caminho; o operador prepara e confirma cada passo
```

## Plataforma e aplicativos

A interface divide o ponto de entrada entre plataforma e aplicativos, mas o motor de execução é único: o agente prepara o plano, o operador confere o impacto e aprova, e a execução é acompanhada na mesma tela — tanto para o núcleo quanto para uma app. Um plano do núcleo também leva as apps compatíveis com ele: com um clique pelo catálogo ("Conferir a atualização") ou, num pacote enviado, marcando as sugestões da prévia e usando "Incluir selecionados no plano".

| Área | No menu | O que faz |
|---|---|---|
| **Atualizações da plataforma** (`/platform/updates/`) | "Atualizações", no topo, logo abaixo de "Configuração da instância" | Gerencia o núcleo e o agente de deployment. O primeiro cartão diz o que importa agora: o plano que espera aprovação ("Revisar e aprovar"), a operação em andamento ou a versão nova ("Conferir a atualização"). Abaixo, o caminho com o seletor "Atualizar até a versão" e as apps que vão junto, o agente, o painel de nós do cluster e os detalhes técnicos recolhidos (geração, digest, inventário confirmado no banco e versões publicadas). Abas: Visão geral, Histórico, Fontes, Publicadores, Resgate e Diagnóstico. "Enviar pacote" e "Ajustes do agente" ficam no menu "…". |
| **Atualizações de aplicativos** (`/platform/updates/apps/`) | "Atualizações", no grupo Aplicativos | O plano que espera aprovação, quando há um, é a ação principal. Depois, as atualizações das apps instaladas (o botão diz quantas entram no plano: "Preparar a atualização" ou "Preparar as N atualizações"; "Preparar só este" leva uma), as suítes das fontes ("Instalar a suíte completa", e numa suíte instalada "Atualizar a suíte" e "Remover a suíte"), as apps publicadas ainda não instaladas ("Preparar instalação", com as dependências no mesmo plano) e as instaladas. Na linha de cada uma, o menu "…" traz "Retirar o código" (preservando dados); "Reinstalar código" devolve a app com os mesmos registros. Nada exige digitar digest ou ID. Abas: Visão geral, Histórico e Enviar pacote. |

Ambas as áreas ficam visíveis para quem tem `updates.operate`, mesmo sem ser administrador completo. As abas não são numeradas por não formarem uma sequência fixa. A sequência existe dentro de cada plano, em três passos ([#1492](https://github.com/alaorneto/skeleton/issues/1492)):

1. **Conferir:** "Conferir a atualização" (ou "Preparar…", numa app) pede a prévia ao agente, e a página espera por ela sem recarregar. O resultado abre com "O que muda" (versões anteriores e novas), se o site sai do ar (janela de manutenção ou troca nó a nó), backup, mudanças no banco e o que acontece em caso de falha; componentes, migrations, arquivos e recursos compartilhados ficam recolhidos com suas contagens. Na mesma tela, "Aprovar e iniciar" exige autenticação recente e aprova **o plano mostrado**: o formulário leva o digest da prévia, e um plano que mudou ou venceu desde então é recusado, sem iniciar nada. "Guardar para depois" deixa o plano em "Aguardando aprovação".
2. **Acompanhar:** a tela diz em que etapa a operação está, o que já foi feito, com a hora de cada etapa, e o que falta. O mesmo clique que aprova abre o acompanhamento do agente em outra aba, que continua no ar enquanto o site está em manutenção; se o navegador bloquear a janela, o botão "Abrir o acompanhamento" fica na página. As horas vêm do campo `steps` da operação; um agente que ainda não o envia mostra as etapas sem hora.
3. **Resultado:** diz primeiro se o site está no ar e por quanto tempo ficou fora. Numa conclusão, mostra o que foi feito e o próximo passo rumo ao alvo escolhido. Numa falha, mostra o motivo em palavras, com o código para o suporte, e o caminho seguinte (ver o log, preparar de novo ou recuperar).

A tela que descreve o plano antes da prévia só aparece quando falta alguma coisa: uma dependência ("Adicionar e conferir" inclui o que falta e já pede a prévia) ou um agente mais novo. Para combinar vários pacotes num único plano, use o "Plano manual (avançado)", que abre numa página própria o formulário com operação, digests e IDs.

Ao lado de um plano pronto para aprovar ficam "Avisar as organizações" (um comunicado, para quem é administrador da plataforma) e "Gerar código de resgate". Se o envio ao agente falhar depois da aprovação, inclusive quando o operador forçou a janela de manutenção (`mode="window"`), a retentativa reenvia a aprovação original com o mesmo `mode` e o mesmo UUID idempotente. "Descartar plano" encerra o plano sem alterar a instalação.

Por padrão, o histórico de cada área exibe apenas planos em aberto ou executados; o filtro "Encerradas sem rodar" mostra os descartados, os substituídos e os vencidos. A coluna Quem traz a pessoa que preparou o plano.

## Planos aguardando aprovação

Um plano salvo permanece no estado "Aguardando aprovação" até ser aprovado ou encerrado. Ele aparece no topo da área correspondente com os botões "Revisar e aprovar" e "Descartar plano". Nenhum plano fica pendente indefinidamente:

- **Substituído:** preparar um novo plano que altere os mesmos componentes (por exemplo, a mesma versão novamente) substitui o plano anterior, com aviso na tela.
- **Vencido:** quando outra operação é concluída e altera a instalação, todos os planos preparados anteriormente vencem, pois o agente recusaria aplicá-los. A tela de um plano vencido bloqueia a aprovação e oferece "Preparar de novo" para refazer o passo sobre o estado atual.
- **Descartado:** clicar em "Descartar plano" encerra o plano sem tocar na instalação; o mesmo passo pode ser preparado novamente a qualquer momento.

Todos os três encerramentos ficam registrados no histórico e na auditoria. Consulte os estados técnicos em [planos que não rodam](deployment.md#agente-independente-de-deployment).

O agente valida a assinatura do índice e de cada pacote contra as chaves que o operador aprovou no arquivo de configuração (`approved_publishers`); o GitHub atua apenas como entregador de bytes. A interface web nunca cadastra chaves ou tokens nem baixa arquivos diretamente — ela apenas comunica-se com o agente pelo socket de controle. Nenhuma chamada do processo web ao agente espera mais de 30 s ([#921](https://github.com/alaorneto/skeleton/issues/921)): leituras de estado usam 10 s, e o envio de pacote, a prévia, a consulta às fontes, a busca de uma versão no catálogo e o reinício em rolagem usam 30 s. O trabalho longo continua no agente: a prévia é preparada numa thread, o reinício roda em segundo plano e um pacote baixado ou enviado fica guardado no agente. Se o prazo vence, a tela mostra que o agente ainda está trabalhando (`agent_busy`); repetir o pedido instantes depois encontra o que já foi baixado ou preparado, sem baixar de novo.

## Vocabulário

| Termo | Significado |
|---|---|
| pacote de componente | Arquivo `.skapp` com `kind` igual a `core` ou `app`. |
| pacote de release | Arquivo `.skapp` com `kind` igual a `release`: reúne em um único arquivo o pacote do core, os wheels das dependências, o lock e o wheel do agente ([formato](deployment.md#pacote-de-release)). |
| alvo | Combinação de interpretador e plataforma: `implementation_name`, `python_version`, `platform_machine` e `sys_platform` (ex.: `cp314-manylinux_2_28_x86_64`). |
| ambiente do publicador | Lock e wheels de um alvo, extraídos de um pacote de release e armazenados pelo agente. |
| índice de releases | Catálogo assinado, publicado como o asset `skeleton-index.json` do release mais recente. |
| suíte | Conjunto de apps integradas de um produto, desenvolvidas e versionadas juntas (todas na mesma versão), que o publicador publica num pacote assinado (`.sksuite`) listado no índice (formato 4; o formato 3, sem pacote, ainda é lido) para serem instaladas juntas ([conceito](concepts.md#suíte-de-apps), [criar](extending.md#criar-uma-suíte-de-apps), [publicar](extending.md#suítes-de-apps)). |
| fonte | Origem consultada pelo agente para descobrir releases: `path`, `url` ou `github` (definida no arquivo do agente ou cadastrada pela tela). |
| caminho de atualização | Sequência ordenada de versões entre a instalada e a mais recente alcançável. |
| passo | Uma operação completa do agente: plano, confirmação, manutenção, backup, migrations e cutover. |
| linha | Par `(major, minor)` de uma versão. |

## Atualizar por arquivo

1. Baixe o pacote de release (`skeleton-<versão>.release.skapp`) do release do GitHub e, se desejar, valide-o previamente com a chave pública do publicador:

   ```sh
   .venv/bin/python -m skeleton.system.packages validate skeleton-0.6.1.release.skapp \
     --trust-store /caminho/privado/publishers.json
   ```

2. Envie o arquivo em "Atualizações da plataforma" → menu "…" → "Enviar pacote". O agente verifica a assinatura, o publicador e o envelope do pacote e armazena tanto o pacote de release quanto o pacote do core embutido; a validação completa é da própria release, quando o agente a monta ([o que o agente verifica e o que a release valida](deployment.md#o-que-o-agente-verifica-e-o-que-a-release-valida-1144)). A tela descreve a mudança (o núcleo para X ou, num pacote de app, atualizar ou instalar). Se o pacote não incluir o alvo deste servidor, a tela avisa que serão usados o lock e o wheelhouse configurados no agente.
3. Clique em "Conferir a atualização" para gerar a prévia. Revise "O que muda" e os detalhes de componentes, migrations, arquivos e, quando houver, "Dependências que deixam de ser instaladas".
4. Na mesma tela, clique em "Aprovar e iniciar" (com autenticação recente). O acompanhamento abre em outra aba; aguarde o estado `succeeded`.

Pelo shell do servidor, dentro do container `agent` ([comandos do agente](deployment.md#agente-independente-de-deployment)), o mesmo procedimento equivale a:

```sh
AGENT_CONTAINER=$(docker ps -q --filter label=com.docker.compose.service=agent)
AGENT="docker exec -i $AGENT_CONTAINER python -m deployment_agent.entry"  # The agent the daemon runs (#990).
CONFIG=/agent/private/agent.json
# /import: um diretório montado só leitura no serviço agent, com o pacote a enviar.
$AGENT --config "$CONFIG" upload /import/skeleton-0.6.1.release.skapp
$AGENT --config "$CONFIG" preview core_update --artifact "$CORE_DIGEST"   # o core.digest da resposta
$AGENT --config "$CONFIG" submit --plan-id "$PLAN_UUID" --plan-digest "$PLAN_DIGEST" \
  --generation "$GENERATION" --operation-id "$OPERATION_UUID" --actor-id "$ACTOR_UUID" --request-id "$REQUEST_UUID"
$AGENT --config "$CONFIG" operation "$OPERATION_UUID"
```

## Atualizar pelo GitHub

1. Na aba "Fontes", cadastre o repositório (`dono/nome`) e escolha um dos publicadores aprovados ([publicadores confiáveis](#publicadores-confiáveis)). Quando ainda não há fonte GitHub cadastrada, o formulário sugere o repositório oficial (`alaorneto/skeleton`).
2. Clique em "Verificar agora" para consultar as fontes. O clique só dispara a consulta e a tela volta na hora, acompanhando-a até o resultado ([acompanhar sem recarregar](#acompanhar-sem-recarregar)). "Atualizações da plataforma" exibe a última verificação, a versão instalada do núcleo, a mais nova e os passos intermediários. "Atualizações de aplicativos" mostra as informações equivalentes para cada app, além das apps publicadas ainda não instaladas.
3. No núcleo, o seletor "Atualizar até a versão" permite escolher qualquer versão alcançável na linhagem contínua que possua apps compatíveis — listando a versão mais recente compatível de cada linha (lida dos índices verificados, sem acesso à rede) e marcando a mais nova por padrão. A atualização vai diretamente até o alvo escolhido em um passo (pulando linhas intermediárias sobre a linhagem verificada, mesmo que intermediárias também tenham ou não apps compatíveis), salvo quando a faixa `from_versions` de alguma app instalada exigir passar antes por um núcleo intermediário. Sem seleção explícita, o alvo é a mais recente alcançável com apps compatíveis. Apps avançam sempre até a versão mais nova.
4. No primeiro cartão, clique em "Conferir a atualização" (o núcleo e a versão mais nova compatível de cada app, num plano só) ou em "Conferir só o necessário" (o núcleo e só as apps sem as quais ele não funciona). A tela envia apenas a escolha: o agente recalcula o conjunto a partir dos índices verificados, baixa os pacotes enquanto prepara o plano (a prévia mostra "Baixando os pacotes (2 de 4)") e abre o plano. Confirme como no fluxo por arquivo — cada passo requer prévia e aprovação próprias, com autenticação recente e `updates.operate`; nada é aplicado automaticamente.
5. Ao término de cada passo, a tela oferece o próximo rumo ao alvo escolhido. Ao atingir o alvo, nenhum novo passo do núcleo é sugerido e a seleção é limpa.

A escolha de alvo permanece apenas na sessão do operador e não é tratada como dado confiável: a cada passo, a tela revalida que o alvo segue alcançável e que o passo solicitado é o primeiro até ele, enquanto o agente revalida assinatura, linha minor e ordem de versões. Caso um alvo deixe de ser alcançável (por índice expirado, versão removida ou falta de linha intermediária), o pedido é recusado com aviso — nunca substituído silenciosamente por outra versão.

Pelo shell, use os comandos `check-updates`, `update-status` (sem rede), `sources` e `fetch-release <component_id> <versão> <source_id>`. Para preparar de uma vez um plano escolhido no catálogo (#1091), `preview-set` recebe só a escolha e o agente calcula o conjunto, baixa os pacotes e prepara o plano: `preview-set core_step --version 0.17.0 --source-id oficial --scope all` (núcleo e todas as apps compatíveis; `--scope required`, só as obrigatórias), `preview-set app_install --component-id acme_a --version 1.4.0 --source-id acme` (a app e as dependências), `preview-set apps_update_all` `preview-set suite_install --suite-id acme-core --version 1.4.0 --source-id acme [--optional <app_id>]`, `preview-set suite_update --suite-id acme-core --version 1.5.0 --source-id acme [--optional <app_id>] [--keep <app_id>]` e `preview-set suite_uninstall --suite-id acme-core`.

## Passo a passo e a regra de linhas

O agente exige que toda atualização do núcleo siga uma **linhagem contínua e assinada** no catálogo verificado (cada linha minor encadeada pela faixa `from_versions` do publicador até a versão de destino), garantindo que não haja lacuna de releases não publicadas e que todas as migrations históricas permaneçam íntegras (`core_migration_history_modified`).

Sobre essa linhagem verificada, o agente vai **diretamente até a versão alvo escolhida** (por padrão, a mais nova da linhagem que possui apps compatíveis), pulando linhas minor intermediárias em um único passo — independentemente de as linhas intermediárias terem ou não versões compatíveis das apps instaladas (#1125, #1126). Todas as checagens (apps, dependências, Django, Python, lock, migrations, ensaio e checks de runtime) rodam sobre a versão de destino efetivamente instalada; o plano registra as versões puladas em `skipped_versions` (coberto pelo digest do plano) e sempre executa em janela de manutenção com backup. Quando a faixa `from_versions` de alguma app instalada exige uma versão intermediária que só roda em um núcleo intermediário, o caminho inclui automaticamente esse passo intermediário.

Saltos sobre uma **lacuna** na linhagem (uma linha intermediária ausente no catálogo) ou por envio manual de arquivo sem catálogo que comprove a linhagem continuam recusados (`missing_intermediate_release` / `version_jump_forbidden` / `unsupported_core_upgrade`). Apps obedecem ao próprio campo `from_versions`.

| Bloqueio | Significado | O que fazer |
|---|---|---|
| `missing_intermediate_release` | Falta publicar um release de uma linha intermediária na linhagem do núcleo. | Solicite ao publicador o release da linha ausente; não force o salto. |
| `incompatible_runtime` | Nenhuma versão mais nova é compatível com o Python ou com o núcleo desta instalação. | Atualize primeiro o runtime (ou o núcleo, no caso de apps). |
| `apps_incompatible` | Há um núcleo mais novo alcançável na linhagem, mas falta, nas fontes, uma versão compatível de alguma app instalada (ou de uma app de que ela depende). | Peça ao publicador da app citada uma versão compatível; se houver uma versão anterior na linhagem com apps compatíveis, o passo até ela continua disponível. |

**As apps instaladas acompanham a versão de destino (#1090, #1125).** Um alvo do núcleo só é oferecido quando existe, nos índices já verificados, uma versão compatível de **cada** app instalada para aquela versão do núcleo, seguindo toda a cadeia: uma app que depende de outra também precisa de uma versão que aceite a nova versão da dependência, e uma dependência nova entra no conjunto como instalação. Cada passo traz duas listas: as apps **obrigatórias** (o mínimo para o núcleo funcionar) e, quando houver, as atualizações **opcionais** compatíveis. O Django do núcleo alvo não está no índice; ele é conferido na prévia, contra o lock do pacote baixado. Apps do código do projeto (`project-local`) nunca são trocadas: se não aceitam o núcleo alvo, o alvo fica bloqueado com `project_local_incompatible`.

A chave `allow_version_jumps: true` no arquivo do agente desativa a exigência de linhagem verificada (útil em emergência para envio offline de arquivo sem catálogo). Utilize-a somente com backup verificado, para uma única operação, e desligue-a logo em seguida; downgrade e alteração do histórico de migrations continuam sempre proibidos.

## Usar um fork

- **Dono do fork:** gera uma chave própria (`python -m skeleton.system.packages keygen --private-key release.key --public-key release.pub.pem`), configura o ambiente `release` do repositório com o segredo `RELEASE_SIGNING_KEY` e a variável `RELEASE_PUBLISHER` (usando um ID próprio, diferente do oficial), publica os releases e distribui a chave pública ([publicação automática](deployment.md#publicação-automática-nos-releases-do-github)).
- **Operador do servidor:** adiciona a chave pública em `approved_publishers` no arquivo do agente e reinicia o serviço — a decisão de confiança é sempre do operador. Em deployments com container, cuja configuração inicial aprova apenas a chave oficial versionada em `deploy/release/publishers/`, basta definir `SKELETON_AGENT_PUBLISHER`, `SKELETON_AGENT_PUBLISHER_KEY` (caminho do PEM montado no container) e `SKELETON_AGENT_SOURCE` (`dono/nome` do fork) antes da primeira partida; após a primeira partida, edite `agent.json` diretamente ([primeira partida pelo agente](deployment.md#primeira-partida-pelo-agente-containers)).
- **Administrador da plataforma:** cadastra `dono/nome` do fork em "Fontes" e associa o publicador correspondente.

Um fork do **núcleo** é sempre aprovado pelo operador no arquivo do agente. Para os **aplicativos** de outro publicador, veja [instalar apps de outro publicador](#instalar-apps-de-outro-publicador).

Trocar o publicador do núcleo altera apenas a origem e a chave confiável: o código já instalado, os dados e o histórico de migrations permanecem intactos. O agente aceita do novo publicador apenas versões compatíveis com o caminho de atualização, e o próprio agente só aceita auto-atualização vinda do publicador do núcleo instalado ou de um ID listado em `agent_publishers`.

## Publicadores confiáveis

Fontes e Publicadores abrem sem esperar pelo agente (#1444). A lista e o formulário aparecem juntos no painel. Se o agente estiver indisponível, use **Tentar de novo**. Sem JavaScript, abra o painel pelo link da página. O painel exige a mesma permissão de operação e mantém a seleção da fonte em edição.

Ao salvar, a plataforma verifica a autenticação recente e consulta novamente o agente. Uma alteração de permissões, publicadores reservados ou disponibilidade de fontes privadas pode impedir a gravação. O token permanece de escrita única, inclusive em respostas de erro.

Nada é instalado sem a assinatura de um publicador aprovado. A aba "Publicadores" de "Atualizações da plataforma" mostra todos, com a impressão digital SHA-256 da chave pública, as fontes que usam cada um e o histórico de mudanças. Há dois tipos, com alcances diferentes:

- **Do arquivo do agente** (`approved_publishers`): definidos pelo operador do servidor e só leitura na tela. São os únicos que assinam o núcleo, os pacotes de release e o agente, que rodam com a credencial owner do banco. A chave do publicador oficial vem da imagem na primeira partida.
- **De aplicativos, cadastrados na plataforma** (#1042): quem tem `updates.operate`, com autenticação recente, cadastra o id e a chave pública Ed25519 em PEM. Eles assinam **só aplicativos**: um pacote de núcleo ou de release assinado por eles é recusado (`publisher_not_allowed_for_kind`), e as entradas de núcleo do índice deles são ignoradas. A chave fica com o agente, no armazenamento privado dele, nunca no banco da web.

Antes de confirmar o cadastro, a tela mostra a impressão digital da chave. Confira-a com a que o publicador divulga por outro canal (site, documentação ou contato direto); quem tem o arquivo da chave calcula a mesma com `openssl pkey -pubin -in chave.pub.pem -outform DER | sha256sum`. A tela recusa uma chave privada (sem repeti-la na página), uma chave que não é Ed25519, um id fora do padrão e um id do arquivo do agente. Cada cadastro e retirada fica no histórico da aba, com quem fez, quando, o id e a impressão digital, e no log de segurança; a chave nunca.

Retirar um publicador não desinstala nada: os aplicativos dele continuam rodando, mas não recebem atualização até que ele seja cadastrado de novo, e as fontes que o usam aparecem em "Fontes" como indisponíveis, com o motivo. Para trocar a chave de um publicador cadastrado, retire-o e cadastre de novo com a chave nova.

O operador do servidor mantém a última palavra: `"platform_publishers": false` no arquivo do agente desliga o cadastro (a aba mostra a lista só para leitura e o agente ignora os cadastrados), e um id que ele inclua em `approved_publishers` prevalece sobre o cadastrado. Detalhes do armazenamento, do cluster e dos códigos em [deployment](deployment.md#upload-plano-aprovado-e-execução).

## Instalar apps de outro publicador

Qualquer publicador pode desenvolver e publicar aplicativos para o Skeleton. Para instalar os de um publicador `acme`, que publica no repositório `acme/apps`:

1. Obtenha com o publicador, por um canal confiável, o id (`acme`), a chave pública (`acme.pub.pem`) e a impressão digital dela.
2. Em "Atualizações da plataforma" › "Publicadores", informe o id e cole a chave pública. Confira a impressão digital mostrada com a divulgada pelo publicador e confirme.
3. Em "Fontes", cadastre `acme/apps` com o publicador `acme` (marque "privado" se o repositório for privado, ver [repositórios privados](#repositórios-privados)).
4. Clique em "Verificar agora". Os aplicativos publicados aparecem em "Atualizações de aplicativos"; instale cada um pela prévia e aprovação de sempre.

*Resultado esperado:* a fonte aparece disponível e as apps do publicador ficam instaláveis, sem editar arquivo nem reiniciar serviço. *Se falhar:* `publisher_not_approved` indica que o publicador da fonte não está cadastrado (ou foi retirado); `catalogue_publisher_mismatch`, que o índice do repositório foi assinado por outro id; `publisher_not_allowed_for_kind`, que o pacote não é um aplicativo.

## Repositórios privados

Cada fonte privada cadastrada na plataforma tem o **próprio token de leitura** (#1043), informado no cadastro ou na edição da fonte em "Fontes":

1. No GitHub, crie um token **fine-grained** com acesso **só ao repositório da fonte** e a permissão **Contents: Read-only** (nada mais). Um token fine-grained vale para um único dono (usuário ou organização): fontes de donos diferentes têm tokens diferentes, e nenhuma recebe mais acesso do que precisa. Evite o token clássico com escopo `repo`, que lê e escreve tudo da conta.
2. Em "Fontes", marque "Repositório privado" e cole o token no campo "Token de leitura desta fonte". Ao salvar, o agente lê o repositório na hora e a tela diz se o token funciona (`github_token_rejected` quando o GitHub o recusa, `github_release_not_found` quando o token não enxerga o repositório ou ele não tem release).
3. Para **trocar** o token, use "Editar" na linha da fonte e cole o novo; ele vale a partir da próxima leitura. Para **remover**, marque "Remover o token desta fonte". Remover a fonte apaga o token.

O campo é só de escrita: o token passa pela página uma vez, nunca é preenchido de volta e nunca aparece na tela, em respostas do agente, erros, logs, journal, histórico das fontes ou auditoria, que registram só que ele mudou, quando e por quem. O agente o guarda em `source-tokens/<id da fonte>` no armazenamento privado (0600) e o envia **só** nas requisições daquele repositório ao host de `api_url`; ele nunca acompanha o redirecionamento de download. A lista de fontes mostra se cada uma tem token próprio, quando foi trocado, por quem e o resultado da última leitura.

`github.token_file` no arquivo do agente continua valendo, agora como **padrão opcional**: é o token das fontes privadas do próprio arquivo e das cadastradas sem token próprio. Uma fonte privada sem token nenhum é recusada com `github_token_missing`.

**Cluster.** O token não trafega em texto claro pelo barramento: quando o pedido chega a um seguidor, ele cifra o token com a chave pública do primário (publicada no barramento) antes de repassá-lo, e só o primário o abre. Os pacotes de uma fonte privada cadastrada na plataforma chegam aos outros nós pelo barramento, baixados pelo primário com o token da fonte; cada nó confere o SHA-256 e a assinatura antes de usar, e nenhum seguidor precisa do token ([detalhes](deployment.md#upload-plano-aprovado-e-execução)).

### Acompanhar sem recarregar

Nenhuma tela de atualizações espera o agente terminar uma operação demorada ([operações demoradas](ui-design.md#operações-demoradas), #1163): o pedido volta na hora e uma caixa "em andamento" acompanha o estado sem recarregar a página.

| Operação | Rota de status | Ao terminar |
|---|---|---|
| "Verificar agora" | `/platform/updates/check/<área>/status/` | Volta à área com o resultado de cada fonte; uma falha da consulta aparece como aviso |
| Prévia de um plano | `/platform/updates/plan/<id>/status/` | Abre a prévia pronta ou o motivo da falha com "Adicionar ao plano" quando há sugestão |
| Espera do agente | `/platform/updates/agent/wait/status/` | Abre a espera, que segue para o plano do núcleo ou mostra as orientações de recuperação |

As rotas de status só leem, exigem `updates.operate` (a da prévia e a da espera também a autenticação recente) e respondem `{state, message, next_url}` com o texto já traduzido. O agente consulta as fontes em segundo plano (`POST /catalog/check` com `{"background": true}`) e informa o andamento em `check` de `GET /updates/status`; um agente anterior a 0.21.0 recusa o campo e a tela consulta enquanto espera, como antes. Sem JavaScript, as telas de prévia e de espera continuam se recarregando sozinhas.

### Páginas que não esperam o agente

As páginas de atualizações e de nós (`/platform/updates/`, `/platform/updates/apps/` e `/platform/nodes/`) respondem só com o que está no banco: o que aguarda aprovação, o núcleo em execução e os componentes confirmados (#1165). O que vem do agente chega logo depois, em painéis carregados pela própria página ([regiões adiadas](ui-design.md#regiões-adiadas)), cada um com o texto "Consultando o agente de deployment…" enquanto espera:

| Painel | Rota | O que mostra |
|---|---|---|
| Núcleo e agente | `/platform/updates/panel/platform/` (ou `…/<versão>/` com um alvo escolhido) | Cartões do núcleo e do agente, a consulta às fontes e os detalhes técnicos do agente |
| Nós do cluster | `/platform/updates/panel/cluster/` | A linha dos nós, atualizada a cada 15 segundos; vazia em um nó só |
| Aplicativos | `/platform/updates/panel/apps/` | Atualizações, instalações, suítes e apps instaladas |
| Nós | `/platform/nodes/panel/` | A tabela de nós, atualizada a cada 15 segundos, com a hora do estado lido |

Cada painel exige a mesma capacidade da sua página, só lê e responde `Cache-Control: private, no-store`. Com o agente fora do ar, só o painel diz que ele não respondeu, com o botão "Tentar novamente"; o restante da página continua utilizável. Sem JavaScript, o link do painel abre a mesma informação numa página inteira.

As telas de fontes e de publicadores continuam lendo o agente na própria requisição: os formulários delas dependem da listagem, que o agente responde sem consultar a rede.

**Aviso do menu.** A faixa "Há atualizações disponíveis" e o ponto de atenção no menu vêm só do cache. O job `system.update_notice` ([jobs periódicos](jobs.md#jobs-periódicos)) lê o agente a cada 5 minutos e guarda o aviso por 15 minutos; os painéis acima e a rota de status de "Verificar agora" também o renovam, porque já leram o agente. Logo depois de subir, até a primeira execução do job, nenhuma faixa aparece. O cache precisa ser compartilhado entre o worker e o web (o Redis de produção).

## Atualizar o agente

O agente informa sua versão e o protocolo de implantação que executa no cartão "Agente de deployment" em "Atualizações da plataforma".

**Um agente por major (#1145).** Cada release do núcleo a partir de 0.21.0 diz no [documento de implantação](deployment.md#documento-de-implantação-e-protocolo-1143) o protocolo que exige. Um agente instala toda release cujo protocolo ele executa (mesma major do protocolo, minor menor ou igual), qualquer que seja a versão do núcleo: uma minor nova do núcleo não pede mais um agente novo. Só uma release cujo protocolo o agente não executa (uma minor de protocolo acima da dele ou outra major) falha na prévia com `agent_update_required`, e os detalhes dizem o protocolo exigido e o que o agente executa. Releases anteriores a 0.21.0, sem o documento, continuam com a regra de linhas: o agente precisa ser da linha do núcleo.

Uma versão mais nova do agente na mesma major é um **patch opcional**: o cartão a oferece como "Atualizar agente para X", marcada como recomendada quando o pacote dela diz que corrige um problema de segurança. A publicação garante a regra: o pacote de release de uma major não sai se o protocolo exigido estiver acima do protocolo da primeira release dessa major (`protocols` em `deploy/release/recipe.json`).

**Agente de transição primeiro (#1209).** Enquanto o núcleo estiver na major 0, o pacote de release de cada versão leva o agente de transição, montado do mesmo código-fonte e com o número do núcleo. Ele não é opcional: uma regra de pacote mudada dentro do mesmo protocolo (como as regras de wheels da 0.22.0) faz um agente anterior recusar a release, com `wheel_set_conflict` por exemplo. Quando o pacote buscado traz um agente de transição mais novo que o instalado, "Conferir a atualização" e "Conferir só o necessário" começam pelo agente, como no passo descrito abaixo, e o cartão do núcleo avisa. Sem pacote no índice do agente, o cartão "Agente de deployment" oferece a release mais nova do núcleo para atualizar só o agente.

**O pacote do próprio agente (#1153).** O agente também tem pacote próprio, publicado à parte do núcleo, com a versão dele (a major é a do protocolo que executa) e listado no índice do agente do publicador ([pacote do próprio agente](deployment.md#atualizar-o-agente)). O cartão "Agente de deployment" oferece a versão mais nova do agente que executa a mesma major de protocolo (opcional), marcada como recomendado quando corrige um problema de segurança; uma major nova aparece só quando uma release do núcleo exige o protocolo dela, e então "Conferir a atualização" começa instalando esse agente. Um pacote do agente também pode ser enviado em "Enviar pacote": a tela mostra a versão, o protocolo e o agente instalado e oferece "Atualizar agente". Só o publicador do núcleo instalado ou um de `agent_publishers` substitui o agente; um publicador cadastrado na tela nunca assina o agente (`publisher_not_allowed_for_kind`). Os agentes `0.x` chegam ao `1.0.0` por esse pacote, enviado ou buscado no catálogo.

Quando `agent_root` está configurado, o agente se auto-atualiza a partir do pacote de release ou do pacote do próprio agente: cria um novo virtualenv sem acesso à rede, valida-o com `selfcheck`, troca o link simbólico `current` e encerra com código `75` para o supervisor reiniciá-lo (`Restart=on-failure`). Em containers, `agent_root` corresponde ao volume `agent_code` e o iniciador da imagem sobe a nova versão automaticamente; instalações em containers anteriores a esse recurso precisam de uma última atualização manual de imagem ([atualizar o agente nos containers](deployment.md#atualizar-o-agente-nos-containers-772)).

**O agente sempre primeiro (#1241).** Antes de preparar qualquer plano do catálogo ("Conferir a atualização", "Conferir só o necessário", instalar ou atualizar apps e suítes), a tela pergunta ao agente o que fazer (`GET /updates/advice`, [conselho do agente](deployment.md#conselho-do-agente-1242)). Quando ele diz que há um agente mais novo da mesma major nas fontes verificadas (ou, num agente de transição, a release do núcleo mais nova, cujo pacote traz o agente), o clique instala esse agente primeiro, espera ele responder (em todos os nós vivos, num cluster) e segue sozinho ao plano pedido, sem outro clique. O agente só aconselha isso parado: com operação em andamento, preparação ou recuperação pendente, nenhum agente é trocado. Esse agente não é exigido pelo plano: se o pacote não puder ser baixado (um publicador que esta instalação não aprova, por exemplo) ou o agente novo não subir, um aviso diz por quê e o plano segue com o agente atual. Um agente sem o conselho (anterior a esta versão) responde `not_found` e a tela segue o caminho de antes, descrito abaixo.

**O passo do núcleo começa pelo agente.** Em "Atualizações da plataforma", o cartão do núcleo avisa quando o próximo passo requer um agente de linha mais nova ("Este passo começa atualizando o agente de deployment (A → B)"). Com a auto-atualização ativa:

1. clicar em "Conferir a atualização" baixa o pacote, solicita a atualização do agente (o clique registra o consentimento e apenas o digest segue para o agente) e abre uma tela de espera que acompanha o agente sem recarregar ([acompanhar sem recarregar](#acompanhar-sem-recarregar));
2. apenas o agente reinicia — o site permanece no ar normalmente;
3. assim que o novo agente entra em operação (em todos os nós vivos, no caso de cluster), a página refaz a busca do passo pelo agente atualizado, que reaproveita e revalida o pacote já salvo, e segue para a prévia do plano do núcleo (preservando eventual escolha feita em "Atualizar até a versão").

O botão "Atualizar agente" em um plano de pacote enviado manualmente segue o mesmo fluxo e desembarca no plano do núcleo contido no pacote. Além disso, sempre que houver nas fontes verificadas uma versão compatível mais nova que a do agente em execução — mesmo quando o caminho do núcleo estiver bloqueado por apps ou quando o agente já estiver em uma linha acima do núcleo —, o cartão "Agente de deployment" oferece "Atualizar agente para X" diretamente pelo catálogo (com `updates.operate`, CSRF e autenticação recente), acompanhando o reinício em `agent_wait` e voltando à tela de atualizações (#1127). A confirmação final de qualquer plano do núcleo continua nas mãos do operador.

Se o novo agente não responder na versão esperada em até 30 minutos, a espera é encerrada com orientações de recuperação: em containers, o iniciador volta automaticamente ao agente da imagem após 3 partidas sem sucesso (verifique o log do serviço `agent`); para voltar à versão anterior do volume, execute `agent-rollback`, que reinicia o agente na versão de antes. Caso o agente recuse a atualização (por exemplo, `agent_build_failed`), o erro é exibido em "Atualize o agente primeiro" sem deixar estado preso na sessão.

**Sem `agent_root`.** O agente expõe `agent.manual_update` no inventário (sempre `{"layout": "container"}`), e as telas ("Atualize o agente primeiro", plano e "Atualizações da plataforma") mostram a mesma instrução: atualize a imagem do agente e recrie o serviço (`docker compose pull agent && docker compose up -d agent`; no Coolify, use Redeploy). A partir da imagem que utiliza o volume `agent_code`, o agente passa a se auto-atualizar ([atualizar o agente nos containers](deployment.md#atualizar-o-agente-nos-containers-772)). Instalações fora dos containers não são mais suportadas (#932).

Para reverter à versão anterior do volume `agent_code`, no container do agente que está rodando (achado pelo rótulo, sem arquivo Compose):

```sh
AGENT_CONTAINER=$(docker ps -q --filter label=com.docker.compose.service=agent)
docker exec -i "$AGENT_CONTAINER" python -m deployment_agent.entry --config /agent/private/agent.json agent-rollback
```

O agente troca a versão e reinicia nela sozinho (#1005).

**Reiniciar e voltar o agente pela tela (#1231).** O cartão "Agente de deployment" oferece "Reiniciar o agente" e, quando há uma versão anterior pronta no volume, "Voltar o agente para X" (com `updates.operate`, CSRF, autenticação recente e uma confirmação). O site continua no ar; só o agente reinicia. Com o site em manutenção, as mesmas ações estão no [console de resgate](#console-de-resgate). Um agente anterior a este recurso não mostra os botões.

**Em um cluster**, clicar em "Atualizar agente" em qualquer nó encaminha o pedido ao primário, que valida o pacote, grava a versão-alvo para todo o cluster e responde que a atualização entrou em rolagem. Cada outro nó com `agent_root` baixa o pacote do primário, revalida assinatura e publicador, monta o novo ambiente e reinicia; o primário se atualiza por último, após os demais nós vivos informarem a nova versão (ou após 15 minutos). Com o volume `agent_code`, cada nó acompanha automaticamente; sem esse volume, o agente vem da imagem e precisa ser atualizado com uma imagem nova e `docker compose up -d`. A coluna **Agente** do painel de nós mostra a versão e o protocolo de cada nó. Numa release com o documento de implantação, nós em versões diferentes do agente não bloqueiam nada: a atualização começa quando todo nó vivo executa o protocolo da release, senão o primário recusa com `agent_protocol_unsupported`, citando o nó. Numa release anterior a 0.21.0, os nós vivos precisam estar na mesma versão do agente (`agent_versions_differ`).

### Instância na 0.21.0 (agente de transição)

O web da 0.21.0 ainda não atualiza o agente de transição antes do núcleo, e o passo para a 0.22 falha na prévia com `wheel_set_conflict`. Nesse caso, atualize o agente uma vez à mão, pela própria tela:

1. Baixe o pacote de release da versão alvo (`skeleton-<versão>.release.skapp`, nos ativos da release do núcleo no GitHub, 0.22.1 ou mais nova) e confira o `SHA256SUMS`.
2. Em "Atualizações da plataforma" → menu "…" → "Enviar pacote", envie esse arquivo. A tela mostra o cartão "Agente de deployment" do pacote; clique em "Atualizar agente" (o texto diz "opcional" na 0.21.0, mas ele é necessário).
3. Depois que o agente reiniciar, a página segue para o plano do núcleo. Se a atualização das apps também for necessária, volte a "Atualizações da plataforma" e use "Conferir a atualização": o agente novo já traz a correção das suítes assinadas (#1210).

Sem `agent_root` (layout antigo), a alternativa é a imagem nova do agente ([Sem `agent_root`](#atualizar-o-agente)). A partir da 0.22.1, a tela faz esse passo sozinha.

## Atualizar um cluster de vários nós

Em um cluster ([alta disponibilidade](high-availability.md)), a interface de qualquer nó encaminha a atualização ao agente primário. O primário prepara o release e cada seguidor recebe e valida o pacote antes de qualquer janela de manutenção. Só então todos os nós entram em manutenção e param, o primário executa o backup e as migrations, e cada nó faz a troca de release e valida sua própria saúde antes de o tráfego ser reaberto.

Em **Atualizações da plataforma**, o painel **Nós do cluster** exibe o agente primário, a época atual e uma linha com quantos nós estão vivos e se os agentes estão na mesma versão, com link para a página **Nós** (`/platform/nodes/`, na seção Operação, para quem tem `inventory.read`). Essa página mostra, para cada nó, o papel, as versões do agente e do núcleo (release e geração), a fase da operação em curso, o estado de web, worker e scheduler, há quanto tempo veio o último sinal (sem sinal há mais de 60 s, o nó aparece como "sem sinal") e o problema que o agente informou; numa instalação de um nó só, mostra uma linha com o agente local. Tudo vem do socket do agente do próprio nó (`GET /cluster` e `GET /inventory`), saneado em conjuntos fechados, e, para quem tem `updates.operate`, a coluna Ação oferece **Esquecer** para um nó sem sinal há mais de 5 minutos e **Tornar primário** para um candidato vivo no mesmo release do primário (#1239), cada uma com confirmação e autenticação recente; um nó que deu sinal há pouco ou está em outra versão é recusado com o motivo. O botão **Reiniciar os nós em rolagem** reinicia os serviços nó a nó no mesmo release (útil para aplicar nova configuração), exigindo autenticação recente e CSRF. Se não houver primário, a tela informa que atualizações estão suspensas enquanto o site continua no ar; se o primário estiver inalcançável, houver operação pendente após troca de primário ou o cluster estiver ocupado, a mensagem orienta o procedimento.

A prévia indica em "O site sai do ar?" o **modo de atualização**:
- patches sem migrations, na mesma linha `major.minor` e sem alteração nas apps, executam nó a nó sem janela de manutenção (modo `rolling`), embora a tela de confirmação ofereça a opção **Forçar janela de manutenção**;
- todas as demais mudanças utilizam janela de manutenção em todos os nós — inclusive atualizações que reinstalam triggers e guards de infraestrutura (`UpgradeRecordGuards`), pois a recriação de triggers obtém lock breve de DDL nas tabelas afetadas.

Quando o passo do núcleo exige um agente mais novo, o clique atualiza primeiro o agente de todos os nós (cada um baixa o pacote da origem) e a página de espera só pede o plano do núcleo quando **todos os nós vivos** informam a versão nova. A espera lista cada nó atrasado com a versão que tem e, quando um nó informa que não vai chegar à versão pedida (por exemplo, `artifact_source_unreachable`, `package_verification_failed`, `agent_build_failed` ou `agent_update_manual`), termina na hora com a frase do problema de cada nó, sem esperar os 30 minutos ([#937](https://github.com/alaorneto/skeleton/issues/937)). Um problema de um alvo anterior não interrompe a espera de um alvo novo.

O protocolo detalhado, o efeito de cada falha e os procedimentos de recuperação estão em [agente em vários nós](deployment.md#agente-em-vários-nós-678).

## Apps

Apps continuam distribuídas como pacotes de componente. Cada app publica seu índice em seu próprio repositório: `package build` gera o `.skapp`, e `package index --previous` acumula o índice anterior. Anexe ao release do GitHub o pacote e o asset `skeleton-index.json`, usando `artifact` no formato `<tag>/<arquivo>` (`--artifact-base <tag>`). Declare `migrations.from_versions` seguindo a mesma política do núcleo — a própria linha e a anterior ([extensão](extending.md#publicar-apps-e-releases-assinados)).

**Suítes (#1093).** Um publicador que distribui as apps de um produto, desenvolvidas e versionadas juntas, pode declará-las no mesmo índice como uma [suíte](concepts.md#suíte-de-apps) ([criar](extending.md#criar-uma-suíte-de-apps), [publicar](extending.md#suítes-de-apps)). Em "Atualizações de aplicativos", a seção "Suítes" mostra cada suíte das fontes na versão mais nova que funciona com o núcleo instalado, com o que o plano faz com cada app (instalar, atualizar ou manter) e as dependências que vão junto. "Instalar a suíte completa" prepara um plano só com todas elas; numa suíte já em parte instalada, o botão é "Completar a suíte"; uma suíte sem conjunto compatível mostra o motivo e não tem botão. A tela envia só a identificação da suíte: o agente busca os membros no índice assinado já verificado.

**A suíte instalada como unidade (#1140).** Uma suíte publicada com o seu pacote assinado (`.sksuite`, índice formato 4) fica registrada no inventário do agente com a versão, o digest, o publicador e os membros, e cada app membro passa a dizer a que suíte pertence. A partir daí a suíte é o item principal:

- **Instalar.** "Instalar a suíte completa" instala todos os membros obrigatórios e os opcionais marcados no cartão ("Membros opcionais"). Apps da suíte já instaladas avulsas na mesma versão e digest são adotadas pela suíte.
- **Atualizar.** Com uma versão nova da suíte nas fontes, o cartão mostra "Atualizar a suíte" (versão instalada → nova): o plano move todos os membros para a versão nova numa operação. As caixas dos opcionais vêm marcadas com os instalados; desmarcar retira o opcional, marcar inclui. Um membro que a versão nova não tem mais aparece no cartão e sai com a atualização (código retirado, dados preservados), a menos que você marque "Manter como apps avulsas"; a escolha fica no plano.
- **Remover.** "Remover a suíte" retira o código de todos os membros juntos, com os dados preservados como na desinstalação de uma app. O agente recusa (`installed_dependents`) enquanto uma app ou outra suíte fora dela depender de um membro ou da suíte.
- **Nada avulso.** Uma app membro não é instalada, enviada, atualizada, reinstalada nem retirada sozinha: o agente responde 409 `suite_member` (com a suíte e o membro) sem criar plano, pela tela, pelo CLI ou por pacote enviado. Na lista de aplicativos, um membro mostra "Parte da suíte …" no lugar das ações.
- **Junto com o resto.** "Preparar as N atualizações" e o passo do núcleo movem cada suíte inteira (todos os membros na mesma versão, nunca um só); um passo do núcleo sem versão compatível da suíte fica bloqueado citando-a. Uma app ou suíte que declara dependência de uma suíte a traz para o plano.
- **Envio manual.** Em "Enviar pacote", envie o `.sksuite` e os `.skapp` dos membros e use os digests juntos em Instalar (ou Atualizar, numa suíte instalada): o plano vira o da suíte. Faltando um membro obrigatório, a prévia recusa com `suite_member_missing`.

Suítes de índices formato 3 (sem `.sksuite`) continuam instaláveis como antes, mas os membros ficam avulsos; a próxima instalação da suíte assinada os adota. Isso vale também para um passo do núcleo, "Conferir a atualização" ou uma dependência (#1210): no catálogo, a versão de uma app que uma suíte assinada fixa depende dessa suíte, então o passo que move apps avulsas para versões membros traz a suíte ("instalar") e as apps passam a pertencer a ela, com as opcionais já instaladas mantidas. Nenhuma versão membro é escolhida sozinha, e a prévia não recusa com `suite_member`. O publicador passa ao formato 4 com `package index --drop-legacy-suites` ([do formato 3 ao 4](extending.md#suítes-de-apps)).

Um passo do núcleo só é oferecido quando todas as apps instaladas têm versão compatível nas fontes ([passo a passo](#passo-a-passo-e-a-regra-de-linhas)); um pacote do núcleo enviado à mão que deixe uma app incompatível ainda é recusado na checagem de dependências da prévia, com sugestão de versão quando disponível nas fontes.

### Incluir várias sugestões de uma vez

Quando a prévia de um plano falha porque apps instaladas, membros de uma suíte ou dependências precisam subir ou entrar junto (`incompatible_platform`, `incompatible_dependency_version`, `missing_dependency`), a tela lista cada problema com as releases sugeridas pelos catálogos já verificados, cada uma com uma caixa de seleção. A primeira sugestão de cada problema já vem marcada (uma por componente); confira, desmarque o que não quer e use **Incluir selecionados no plano**. O agente busca e verifica cada pacote marcado e, ao fim do lote, uma única prévia nova é pedida com todos eles. A página funciona sem JavaScript.

- Um plano do núcleo continua `core_update`; um plano de app passa a `update` quando algum item marcado é uma atualização.
- O servidor recusa, sem falar com o agente, um envio sem nenhuma sugestão marcada, com duas versões ou fontes do mesmo componente, com identificação fora do formato ou com mais de 20 itens, e um plano de origem de desinstalação ou reinstalação.
- Se a busca de um pacote falhar, a tela diz qual foi; os pacotes já buscados ficam no plano, e nada é aplicado sem prévia e aprovação. Peça a prévia de novo para ver o que ainda falta.
- Os pacotes do lote são buscados em sequência dentro da requisição; para muitas apps de uma vez, o caminho do catálogo ("Conferir a atualização") baixa no agente com progresso na prévia.

Se uma app fornece temas da instância ([aparência](appearance.md#temas-trazidos-por-apps)), a prévia de desinstalação avisa quais temas sairão do catálogo e, caso um deles esteja ativo, informa que a instância retornará ao tema do núcleo (o aviso não altera o plano aprovado). Ao reinstalar a app, os temas retornam ao catálogo e, se nenhum outro tema tiver sido ativado nesse meio tempo, o tema dela volta a vigorar.

## Avisos

O agente consulta as fontes automaticamente a cada `update_check_interval` segundos (padrão de 6 horas; `0` desativa; primeira verificação 2 minutos após subir). Quem possui `updates.operate` vê nas páginas de `/platform/` uma faixa com o link correspondente à novidade ("Ver a atualização da plataforma" ou "Ver os aplicativos"), com atraso máximo igual ao intervalo do agente mais os 5 minutos do job `system.update_notice` ([aviso do menu](#páginas-que-não-esperam-o-agente)). Nada é baixado nem aplicado sem intervenção. Esse mesmo perfil recebe na caixa da plataforma alertas de nova versão e de operações interrompidas ([alertas da plataforma](notifications.md#alertas-da-plataforma)).

Todo deployment suportado executa o agente e acompanha versões nas duas áreas de atualização. Fora dele (exclusivamente em desenvolvimento local), ativando `SKELETON_UPDATE_REPOSITORY`, o job `system.update_check` consulta o release mais recente e exibe um aviso **meramente informativo** com link para a página da release ([aviso sem agente](deployment.md#sandbox-no-coolify-369)).

## Dependências do projeto derivado

Quando um pacote de release contempla o alvo do servidor, o lock e os wheels das dependências do núcleo vêm do próprio publicador. Dependências exclusivas do projeto derivado ficam em `project_requirements_lock` (com os respectivos wheels em `wheelhouse`).

Antes de adotar o primeiro pacote de release, mova as dependências específicas do projeto de `requirements_lock` para `project_requirements_lock`; caso contrário, a prévia as apontará em "Dependências que deixam de ser instaladas". Em alvos não presentes no pacote, o agente recorre normalmente a `requirements_lock` e `wheelhouse`, recusando com `locked_wheel_unavailable` se faltar algum wheel.

## Segurança

1. Nada é instalado sem assinatura válida de um publicador aprovado pelo operador no servidor. A assinatura comprova procedência e integridade, não ausência de código malicioso: aprove apenas publicadores confiáveis.
2. A interface web define **onde procurar** (`dono/nome`). **Em quem confiar** para o núcleo, os pacotes de release e o agente fica só no servidor (`approved_publishers`). A plataforma pode cadastrar publicadores **só de aplicativos**, com a chave pública confirmada pela impressão digital, salvo `platform_publishers: false`; a chave fica com o agente, nunca no banco da web. A interface nunca cadastra hosts, caminhos ou URLs, e recusa chaves privadas.
3. Todo dado vindo da rede é tratado como não confiável: passa por limites de tamanho e validação de formato, nunca virando caminho ou comando diretamente.
4. Tráfego de saída: o agente comunica-se apenas com `api.github.com` (ou o `api_url` configurado), os hosts listados em `download_hosts` durante downloads (padrão `*.githubusercontent.com`) e os hosts das fontes `url`; o processo web só acessa `api.github.com` quando o aviso opt-in sem agente está ligado. Restrinja o firewall de saída a esses destinos.
5. Chaves privadas de publicação ficam fora da produção (no ambiente `release` do repositório). O token de leitura de uma fonte privada passa pela interface uma vez, num campo só de escrita, e fica num arquivo privado do agente, nunca no banco da web; cada fonte usa o próprio token, só nas chamadas do seu repositório. Nenhum segredo aparece em logs, erros, journals, auditoria ou telas.
6. Downgrade é proibido e saltos de linha minor são recusados por padrão.
7. Toda operação exige `updates.operate`, autenticação recente e confirmação explícita do plano — não existe aplicação automática.
8. A instalação ocorre inteiramente offline (`pip --no-index --require-hashes`).

**Rotação da chave do publicador:** gere uma nova chave, publique com um novo identificador de publicador e atualize `approved_publishers`; ao ser removida do arquivo, a chave antiga deixa de ser aceita. Para um publicador de aplicativos cadastrado na plataforma, retire-o na aba "Publicadores" e cadastre de novo com a chave nova.

### Digest diferente do índice (#1139)

O índice assinado de cada fonte declara o SHA-256 de cada pacote. Quando o arquivo baixado tem outro digest (por exemplo, o publicador reconstruiu e reenviou o pacote sem publicar um índice novo), o agente não instala nada. Antes de recusar, ele verifica o pacote inteiro: se a assinatura, o publicador e a identidade (componente, versão e publicador do índice) conferem, a tela **Digest diferente do índice** mostra o componente, a fonte, o tamanho e os dois digests completos e deixa o administrador assumir o risco:

1. Confira por que o pacote mudou (na dúvida, peça ao publicador um índice novo e use **Verificar agora**).
2. Digite os 12 primeiros caracteres do digest encontrado e use **Aceitar este digest e continuar**. A ação exige `updates.operate`, autenticação recente e CSRF; sem a confirmação certa, nada é enviado ao agente.
3. O agente baixa o pacote de novo, repete toda a verificação e só segue se os bytes tiverem exatamente o digest aceito; se mudaram de novo, a tela mostra o novo digest e nada é instalado. O pacote ainda passa pela prévia e pela sua aprovação.

O aceite vale para um único digest numa única busca; não vira regra da fonte. Fica registrado no agente (quem, quando e os dois digests), no log de segurança (`deployment.digest_override_accepted`) e no alerta `platform.update_digest_accepted` aos operadores. Depois de instalado, o componente aparece com o selo **Digest divergente aceito** em Aplicativos (ou nos detalhes técnicos do núcleo), com o digest do índice e o aceito. O mesmo vale para as apps de um plano escolhido no catálogo ("Conferir a atualização", instalar com dependências, instalar uma suíte) e para o pacote de release do núcleo.

**Nunca pode ser aceito:** assinatura inválida, publicador fora dos confiáveis, outra identidade, quebra da linhagem do núcleo e downgrade continuam recusados sem opção. O agente também nunca se atualiza a partir de um pacote aceito assim (`agent_update_digest_not_indexed`): a atualização do agente exige o digest do índice. O envio manual de pacote não tem digest esperado e não muda.

## Console de resgate

Quando uma atualização falha e deixa o site em manutenção, as telas de atualização ficam fora do ar junto com o resto. O **console de resgate** continua aberto: é uma página do próprio agente de deployment, no endereço do site, em `/deployment-rescue/`. Por ele o administrador da plataforma vê o que aconteceu e decide a recuperação sem acesso ao servidor. As páginas de manutenção trazem o link "Sou administrador", que leva a ele.

**Quando abre.** Só enquanto o portão de manutenção está fechado ou o serviço web está parado ([manutenção](maintenance.md#o-portão-do-deploy)). Com o site no ar, o endereço leva de volta a "Atualizações da plataforma", onde a página da operação oferece **Recuperar** ([solução de problemas](#solução-de-problemas)).

**Quem entra.** O agente decide sozinho, sem depender do banco nem do login do site:

- **Quem aprovou a atualização**, no mesmo navegador. Ao aprovar um plano, o navegador recebe a sessão do console, presa àquela operação. Ela vale por 24 horas e só enquanto a operação estiver pendente (na fila, em andamento, com falha ou interrompida); terminada a operação, deixa de valer.
- **Quem tem um código de resgate.** Em "Atualizações da plataforma", a aba **Resgate** gera códigos (com `updates.operate`, CSRF e autenticação recente). O código aparece uma única vez, na hora em que é gerado: guarde-o fora do sistema, num gerenciador de senhas, por exemplo. Cada código vale 7 dias, abre uma sessão de 2 horas e deixa de valer no primeiro uso. Pode haver até 5 códigos válidos ao mesmo tempo. Gere um antes de cada atualização importante: quando o site está em manutenção, já não dá para gerar pela tela.

O agente guarda só o SHA-256 de cada código; a web não guarda nem o código nem a sessão. Um código errado é recusado e registrado, sem bloquear a entrada: com 150 bits, adivinhar não é um risco, e um bloqueio deixaria qualquer pessoa trancar o administrador do lado de fora.

**O que mostra.** Antes de entrar, só o aviso "O site está em manutenção." e o campo do código: nada da instalação aparece ([#1493](https://github.com/alaorneto/skeleton/issues/1493)). Depois de entrar:

1. **O que aconteceu, numa frase:** o que falhou e quando, em que etapa, se o banco já tinha mudado, se a volta automática terminou e se o site recebeu dados desde então. As horas são em UTC, porque o agente não conhece o fuso da instância; o que o registro não traz fica fora da frase.
2. **A ação recomendada para este caso**, com o motivo e o botão. É a mesma regra da [volta automática](deployment.md#rollback-automático-999) (`recovery.way_back`), também quando `auto_rollback` está desligado: "Voltar à versão anterior sem restaurar" só quando o banco está como antes, "Restaurar o backup" quando ele mudou, e sempre a restauração quando uma restauração começou e não terminou. Quando nenhuma volta é segura sem a decisão de uma pessoa (o site pode ter recebido dados, o backup é o contínuo da infraestrutura, não há backup), o console explica a escolha em vez de recomendar.
3. **As outras ações.** Uma que seria recusada neste caso aparece como "Não serve agora", com o motivo.
4. **Para entender melhor**, recolhido: o final do log da última etapa, as etapas com os códigos, a instalação (núcleo, release ativo, geração e agente) e o diagnóstico.

Nunca um caminho do servidor ou um segredo. A recomendação só orienta: as ações disponíveis, as conferências e as recusas do agente são as mesmas. Para saber se o banco mudou, o agente pode precisar lê-lo; a resposta vale por 60 segundos.

**O que faz.** Só as ações abaixo, e só as que cabem no estado atual. Cada uma passa por uma página que diz o que muda, com o nome da ação no botão, e fica registrada.

| Ação | Quando aparece | O que faz |
|---|---|---|
| Voltar à versão anterior sem restaurar | Operação com falha ou interrompida | Desfaz a atualização sem restaurar o backup. Só é aceita quando o banco não mudou. |
| Restaurar o backup | Operação com falha ou interrompida | Restaura o backup feito no início e volta à versão anterior. |
| Concluir a atualização | Operação com falha ou interrompida | Retoma de onde parou, depois de corrigida a causa, e termina na versão nova. |
| Conferir de novo | Manutenção por `active_state_conflict`, ou cuja operação ficou ilegível e foi para a quarentena (#1235), sem operação pendente | Compara de novo o release em uso com o registro ativo. Se conferem, encerra a manutenção; se não, diz o que difere (`active_pointer_conflict`, ou `local_file_drift` com o número de arquivos). |
| Repor o release ativo | As mesmas de "Conferir de novo" | Aponta os serviços para o release registrado como ativo (que precisa estar íntegro), reinicia-os, confere a saúde e encerra a manutenção. |
| Reiniciar o agente | Sempre que nada esteja em andamento | Reinicia o agente; ao subir, ele retoma a volta automática de uma operação interrompida. |
| Voltar o agente à versão anterior | Há uma versão anterior pronta no volume do agente | Troca o agente pela versão de antes da última atualização dele e reinicia. |
| Atualizar o agente | As fontes já verificadas têm um agente mais novo compatível | Instala esse agente e reinicia. É a saída quando o defeito está no próprio agente. |

As três primeiras são as mesmas de **Recuperar**, com as mesmas recusas. Se o tráfego já tinha voltado quando a operação falhou, "Voltar à versão anterior sem restaurar" e "Restaurar o backup" pedem que você digite `CONFIRMO`: o que foi gravado depois se perde. Com backup externo (PITR), restaure o banco pela infraestrutura antes e marque essa opção ao voltar.

**Aba Resgate.** Lista os códigos válidos pelo identificador (nunca o valor), com a data em que foram gerados e até quando valem, e o histórico do console: código gerado, usado, recusado ou revogado, sessão dada a quem aprovou, ações iniciadas, concluídas, recusadas ou com falha, e quem fez. "Revogar" invalida um código. "Encerrar sessões" termina de uma vez toda sessão aberta no console, inclusive a de quem aprovou; os códigos ainda não usados continuam valendo. Geração, revogação, encerramento de sessões e a sessão de quem aprova também vão ao log de segurança (`deployment.rescue_*`), sempre sem o valor.

**Em um cluster.** Os códigos e as sessões ficam no armazenamento que os nós candidatos compartilham: qualquer candidato atende o console, e a ação de recuperação segue ao primário. Um nó que não é candidato avisa que não guarda os códigos; recarregue a página para chegar a outro nó.

**O que é preciso.** O agente precisa oferecer o console (versão com este recurso; a aba avisa quando o agente instalado é anterior). Com o serviço web parado, quem repassa o console é o inicializador da imagem: instalações com imagem anterior a este recurso ganham o console na janela de manutenção depois de atualizar a imagem. Com o web rodando e o portão fechado, quem repassa é o núcleo ativo.

**Último recurso, pelo servidor.** Se ninguém tem um código nem a sessão de quem aprovou, um código pode ser gerado no container do agente, e as sessões encerradas:

```sh
AGENT_CONTAINER=$(docker ps -q --filter label=com.docker.compose.service=agent)
docker exec -i "$AGENT_CONTAINER" python -m deployment_agent.entry --config /agent/private/agent.json rescue-code
docker exec -i "$AGENT_CONTAINER" python -m deployment_agent.entry --config /agent/private/agent.json revoke-rescue-sessions
```

## Solução de problemas

**Quando a atualização falha.** Se algo falha antes de o tráfego voltar, o agente reverte sozinho ([rollback automático](deployment.md#rollback-automático-999)): sem migrations, ou com as migrations numa transação só que foi desfeita, religa a versão anterior; com migrations aplicadas uma a uma, restaura antes o backup que fez no início. A tela "O que muda" diz, antes da aprovação, qual dos dois modos o plano usa e por quê. Na tela, a operação aparece como cancelada ou restaurada, com o código da falha original; a instalação volta a servir a versão anterior e pode ser atualizada de novo assim que a causa for corrigida. Só quando o rollback não se aplica ou falha (`auto_rollback_failed`, tráfego já liberado, backup externo) a manutenção continua e o administrador precisa agir. Com o site em manutenção, a decisão é tomada no [console de resgate](#console-de-resgate), no endereço do site. Com o site no ar, a página da operação com falha mostra **Recuperar** (#1005): com `updates.operate`, autenticação recente e CSRF, as mesmas exigências da aprovação, escolha restaurar o backup, voltar sem restaurar (quando o banco não mudou) ou concluir depois de corrigir a causa; com o tráfego já liberado, é preciso confirmar que o que foi gravado depois pode se perder. O pedido vai ao agente que já está rodando, fica na auditoria da operação e a página acompanha o resultado. Pelo servidor, o mesmo é `docker exec <container do agente> python -m deployment_agent.entry --config /agent/private/agent.json recover <operação> restore`, sem parar o daemon.

**Cada código tem frase e remédio (#1240).** Todo código de erro do agente que chega à tela tem uma frase em linguagem de operador e um remédio de um vocabulário fechado (`skeleton/web/platform/updates_codes.py`): tentar de novo, preparar de novo, recuperar a operação, console de resgate, Diagnóstico (limpeza, reconstruir a versão, reiniciar os serviços), atualizar o agente, Fontes, Publicadores, Ajustes do agente, Nós ou Enviar pacote. A mensagem de erro traz o link para a tela que resolve. O que só o servidor resolve fica numa lista com o motivo de cada código (`INFRASTRUCTURE_ONLY`): a configuração do agente e do container, os publicadores do núcleo e do agente, a imagem e os volumes, os arquivos do projeto derivado, o servidor PostgreSQL e o backup externo. Quando a versão é que está errada (pacote, índice ou dependências inconsistentes), o remédio é avisar o publicador. `tests/unit/test_updates_codes.py` reprova um código novo sem frase e remédio.

| Código | O que significa | O que fazer |
|---|---|---|
| `version_jump_forbidden` | O pacote está mais de uma linha minor à frente do núcleo instalado. | Siga o caminho indicado em "Atualizações da plataforma", um passo por vez. |
| `agent_update_required` | O agente não executa o protocolo de implantação da release (ou, numa release anterior a 0.21.0, está numa linha anterior à do núcleo). | Atualize o agente primeiro. |
| `agent_protocol_unsupported` | Em um cluster, um nó vivo não executa o protocolo de implantação da release. | Atualize o agente desse nó (em containers, a imagem dele) antes do núcleo. |
| `wheel_set_conflict` | O agente recusou o conjunto de wheels da release: dois wheels instalam o mesmo arquivo, ou um wheel grava fora de `site-packages`. Um agente anterior à 0.22.0 recusa assim os wheels do motor de PDF (as páginas de manual do fonttools e uma biblioteca do Pillow). | Atualize o agente primeiro e repita a atualização. Numa instância na 0.21.0, veja [Instância na 0.21.0](#instância-na-0210-agente-de-transição). |
| `instance_requirements_unmet` | Um aplicativo do plano exige uma configuração ou variável de ambiente que a instância não tem, ou cujo valor não é aceito. Nada foi alterado. | Siga o link do item até **Configuração da instância**, grave o que falta (**Gerar chave**, no caso de um chaveiro vazio) e use "Conferir de novo". Não é preciso reiniciar antes. Uma variável de ambiente é definida nos serviços da aplicação e do agente. |
| `configuration_checks_failed` | Os checks da versão nova recusam a configuração atual da instância; a tela mostra a mensagem de cada um. Nada foi alterado. | Corrija os itens em **Configuração da instância** e confira de novo. O identificador (`skeleton.E066`, por exemplo) está na [tabela de checks](checks.md). |
| `configuration_check_failed` | A versão nova não conseguiu ler a configuração da instância. | Abra o log da preparação: ele mostra onde a leitura parou. |
| `deployment_checks_failed` | Um check da versão nova falhou depois das mudanças no banco, e o agente voltou à versão anterior. | O log da operação diz qual; corrija-o antes de preparar de novo. |
| `restore_lock_capacity` | O PostgreSQL não tem travas suficientes para desfazer a operação se ela falhar. A recusa traz o valor necessário. Nada foi alterado. | Aumente `max_locks_per_transaction` e reinicie o PostgreSQL ([como](deployment.md#travas-da-restauração-1542)). |
| `set_unsatisfiable` | Não existe, nas fontes verificadas, um conjunto de versões das apps que funcione junto; os detalhes dizem qual app impede. | Peça ao publicador a versão que falta ou verifique as fontes de novo. |
| `set_step_not_first` | O passo pedido não é mais o primeiro do caminho (fontes atualizadas, versão retirada ou outra já aplicada). | Recarregue "Atualizações da plataforma" e use o passo indicado. |
| `set_unavailable` | Não há conjunto com as versões mais novas das apps para este passo. | Use "Conferir só o necessário". |
| `nothing_to_update` | O conjunto pedido não muda nenhuma app. | Nada a fazer. |
| `agent_self_update_unavailable` | `agent_root` não está configurado. | Monte o volume `agent_code` no serviço `agent` (`SKELETON_AGENT_CODE`) e recrie-o com a imagem nova. |
| `release_without_agent` | O pacote de release não inclui o wheel do agente. | Utilize um pacote completo ou atualize o agente manualmente. |
| `local_file_drift` | Arquivos do release ativo mudaram fora do agente. A tela usa a última conferência do agente, refeita em segundo plano a cada poucos minutos e logo depois de cada troca de release ([custo do `/inventory`](deployment.md#inventário-manutenção-e-confirmação)); a prévia e a execução conferem de novo na hora. | Desfaça a edição manual ou reinstale o release pelo fluxo de atualização. |
| `agent_publisher_not_allowed` | O publicador do pacote difere do publicador do núcleo instalado e não consta em `agent_publishers`. | Verifique a procedência e adicione o ID em `agent_publishers` apenas se confiar nele. |
| `agent_already_current`, `agent_downgrade_forbidden` | A versão do agente no pacote é igual ou anterior à instalada. | Nenhuma ação necessária; reversões só ocorrem via `agent-rollback`. |
| `agent_target_unavailable` | O pacote não contempla a plataforma do interpretador do agente. | Solicite o alvo ao publicador ou instale o agente manualmente. |
| `agent_build_failed` | Falha na montagem do novo agente; o agente atual permanece ativo. A mensagem diz a causa: falta de espaço, dependência sem versão para a plataforma, arquivo que não confere com o pacote, dependência ausente, tempo esgotado. | Abra "Ver o log" na mensagem: o log da montagem mostra o comando que falhou. Falta de espaço: limpe versões e pacotes antigos. Pacote errado ou incompleto: envie o pacote certo. |
| `agent_selfcheck_failed` | O agente novo foi montado, mas não lê o estado deste servidor (registro de operações, planos, release ativo ou configuração); não foi instalado. | O agente atual continua em uso. Envie uma versão corrigida do agente; o log da montagem mostra a causa. |
| `preparation_cancelled` | A preparação da prévia foi cancelada pela tela (#1234). | Prepare a prévia de novo. |
| `release_intact` | Pedido para reconstruir a versão em uso, mas os arquivos dela conferem com o registro. | Nada a fazer. |
| `repair_release_cluster` | Reconstruir a versão em uso só vale numa instalação de um nó. | Num cluster, publique a mesma versão de novo pelo caminho de atualização. |
| `repair_release_unavailable` | O plano ou a versão de origem que montaram a versão em uso não existem mais. | Atualize para uma nova versão ou restaure o backup. |
| `repair_release_mismatch` | A versão montada de novo não ficou idêntica à registrada; nada foi trocado. | Atualize para uma nova versão ou restaure o backup. |
| `stored_artifact_corrupted` | Um pacote guardado no agente não confere com o digest dele. | Envie o pacote de novo em "Enviar pacote" ou busque-o pela fonte. |
| `agent_rollback_unavailable` | Não existe versão anterior pronta para reversão. | Use o agente da imagem (`SKELETON_AGENT_USE_IMAGE=1`) ou uma imagem nova com a versão desejada. |
| `recovery_or_operation_pending` | Há uma operação na fila ou em andamento, ou um plano em preparação: o agente não é trocado, revertido nem reiniciado agora. Numa atualização nova, há uma operação com falha ou interrompida à espera de decisão. | Espere a operação terminar, ou decida a recuperação dela na página da operação ou no [console de resgate](#console-de-resgate). |
| `deployment_busy` | O agente está executando outra tarefa. | Aguarde alguns instantes e tente de novo. |
| `active_pointer_conflict` | O release em uso não é o registrado como ativo. | No console de resgate, use "Repor o release ativo". |
| `no_active_state_conflict` | "Conferir de novo" ou "Repor o release ativo" pedido sem a manutenção por `active_state_conflict` nem uma operação em quarentena desde que a manutenção começou. | Nada a fazer; recarregue o console. |
| `rescue_code_limit` | Já existem 5 códigos de resgate válidos. | Revogue um na aba "Resgate" antes de gerar outro. |
| `rescue_not_on_this_node` | Num cluster, este nó não é candidato e não guarda os códigos de resgate. | Recarregue a página para chegar a um nó candidato. |
| `rescue_ticket_unavailable` | A sessão de quem aprovou foi pedida para uma operação que já terminou. | Nada a fazer. |
| `agent_versions_differ` | Em um cluster, nós vivos rodam versões diferentes do agente e a release não tem documento de implantação (anterior a 0.21.0); novas atualizações ficam bloqueadas. | Atualize o agente (via "Atualizar agente" nos nós com `agent_root`, incluindo containers com `agent_code`; manualmente nos demais). |
| `agent_update_manual` | Em um cluster, um nó sem `agent_root` (container sem o volume `agent_code`) não acompanha a atualização sozinho. | Atualize o agente manualmente nesse nó (em containers, atualize a imagem e rode `docker compose up -d`). |
| `release_environment_conflict` | O mesmo núcleo foi recebido com outro conjunto de dependências. | O publicador precisa lançar uma nova versão. |
| `dependency_version_conflict` | `project_requirements_lock` fixa uma versão conflitante com uma dependência do núcleo. | Alinhe a versão com o lock do publicador. |
| `locked_wheel_unavailable` | Alvo ausente no pacote e wheel faltando no `wheelhouse`. | Disponibilize o wheel no `wheelhouse` ou use um pacote que inclua o alvo. |
| `package_verification_failed` | Assinatura de publicador não aprovado, arquivo adulterado ou formato inválido. | Confira a origem do pacote e a aba "Publicadores". |
| `publisher_not_allowed_for_kind` | Um pacote de núcleo ou de release (ou uma entrada de núcleo do índice) foi assinado por um publicador cadastrado na plataforma, que assina só aplicativos. | O núcleo vem só de um publicador do arquivo do agente; confira a procedência. |
| `catalogue_publisher_mismatch` | O índice da fonte foi assinado por outro publicador diferente do configurado. | Verifique o publicador associado à fonte. |
| `catalogue_verification_failed` | O índice falhou na verificação de assinatura, formato ou validade. | Índices vencidos bloqueiam a fonte até o publicador renovar (o workflow renova mensalmente). |
| `catalogue_generation_content_changed` | O conteúdo do índice mudou sem incrementar o número de geração. | Notifique o publicador; a recusa é proposital. |
| `source_index_missing` | O release mais recente ainda não possui `skeleton-index.json`. | Logo após uma publicação, aguarde alguns minutos até o workflow anexar o índice. |
| `github_rate_limited` | O GitHub atingiu o limite de requisições para este IP. | Aguarde, ou configure um token e evite intervalos menores que 1 hora. |
| `github_release_not_found` | O repositório não possui releases ou não está acessível. | Confira `dono/nome` e, para repositórios privados, o token configurado. |
| `github_token_missing` | Fonte privada sem token: nem o da fonte nem `github.token_file`. | Informe o token de leitura da fonte em "Fontes" ([repositórios privados](#repositórios-privados)). |
| `github_token_rejected` | O GitHub recusou o token da fonte (expirado, revogado ou sem acesso ao repositório). | Gere outro token e troque-o pela edição da fonte. |
| `invalid_github_token` | O valor colado não tem a forma de um token (espaços, caracteres fora de ASCII ou longo demais). | Cole o token inteiro, sem espaços. |
| `token_transport_unavailable`, `token_transport_failed` | Num cluster, o seguidor não encontrou a chave do primário para proteger o token, ou o primário não conseguiu abri-lo. | Tente de novo em instantes; o token nunca é enviado sem proteção. |
| `github_asset_missing` | Um asset listado no índice não existe no release. | Notifique o publicador. |
| `github_asset_url_rejected` | O download redirecionou para um destino fora da lista permitida. | Revise `download_hosts`; não amplie a lista sem justificativa. |
| `catalogue_artifact_path_rejected` | O índice aponta para um caminho fora do formato `<tag>/<asset>` ou do diretório da fonte. | Notifique o publicador. |
| `catalogue_unavailable` | A fonte não respondeu ou retornou resposta malformada. | Tente novamente mais tarde. |
| `invalid_source`, `source_id_reserved`, `too_many_sources`, `source_not_found` | Cadastro de fonte recusado. | Corrija os dados no formulário. |
| `publisher_not_approved` | O publicador da fonte não está aprovado (nunca foi, ou foi retirado): a fonte fica indisponível e não é lida; as outras seguem. | Cadastre o publicador na aba "Publicadores" (só aplicativos) ou peça ao operador para incluí-lo em `approved_publishers`. |
| `invalid_managed_sources` | A lista de fontes cadastradas na tela (`sources.json`) não passa na validação do agente; as fontes do arquivo do agente continuam valendo. | Em "Fontes", use **Restaurar a última versão válida** (#1235): o agente volta à última lista que ele mesmo gravou e guarda o arquivo ilegível em quarentena. Sem cópia válida, a lista recomeça vazia. |
| `managed_sources_valid`, `managed_publishers_valid` | Restauração pedida com a lista íntegra. | Nada a fazer. |
| `invalid_publisher`, `publisher_id_reserved`, `publisher_key_private`, `publisher_key_not_ed25519`, `invalid_publisher_key`, `publisher_fingerprint_mismatch`, `publisher_exists`, `too_many_publishers`, `publisher_not_found` | Cadastro ou retirada de publicador recusado. | Corrija o id ou a chave pública; para trocar a chave, retire e cadastre de novo. |
| `platform_publishers_disabled` | O operador desligou o cadastro de publicadores pela plataforma. | Peça ao operador do servidor para aprovar o publicador em `approved_publishers`. |
| `invalid_managed_publishers` | A lista de publicadores cadastrados (`publishers.json`) não passa na validação do agente; nenhum deles é aceito (os do arquivo do agente continuam valendo). | Em "Publicadores", use **Restaurar a última versão válida** (#1235). Sem cópia válida, a lista recomeça vazia e os publicadores são cadastrados de novo. |
| `invalid_state` | Um registro pedido pelo identificador (operação, plano, `active.json`) não pôde ser lido. As listagens não falham por isso: um arquivo ilegível em `operations/` ou `plans/` vai para a quarentena e o agente segue no ar (#1235), e o painel do agente avisa por 7 dias. | Se a operação ilegível era a que fechou o portão, use "Conferir de novo" ou "Repor o release ativo" no console de resgate. O arquivo fica guardado em `quarantine/` ([backup e recuperação](backup-recovery.md)). |

**Plano marcado como "Vencida" ou "Substituída":** outro plano foi salvo para os mesmos componentes ou uma operação concluída alterou a instalação. Prepare o passo novamente pela área correspondente; o plano anterior permanece apenas no histórico ([planos aguardando aprovação](#planos-aguardando-aprovação)).

**"O plano mudou ou a instalação mudou desde a prévia" ao aprovar:** a revisão do plano ou a geração da instalação mudou. Recarregue a página do plano e, se tiver vencido, prepare uma nova atualização.

**Agente não sobe após auto-atualização:** depois de 3 partidas sem sucesso, o iniciador volta sozinho ao agente da imagem; para voltar à versão anterior do volume, use "Voltar o agente" no cartão do agente ou no [console de resgate](#console-de-resgate), ou execute `agent-rollback` no servidor (que reinicia o agente na versão de antes), e investigue o log do serviço (`docker logs <container do agente>`).

**O agente apresenta defeito com a manutenção presa:** o agente pode ser atualizado, revertido e reiniciado mesmo com uma operação com falha ou interrompida e o site em manutenção (#1231), pelo [console de resgate](#console-de-resgate). Só é recusado enquanto uma operação está na fila ou em andamento ou um plano está em preparação. Depois do reinício, o agente novo retoma a volta automática da operação interrompida.

**Site em manutenção sem operação pendente (`active_state_conflict`):** ao subir, o agente encontrou o release em uso diferente do registrado como ativo, ou arquivos do release alterados, e fechou o portão. No console de resgate, "Conferir de novo" encerra a manutenção quando tudo confere, e "Repor o release ativo" volta os serviços ao release registrado.

**Ler o log pela tela (#1232):** a página de uma operação que falhou ou foi interrompida mostra o log dos comandos dela, etapa por etapa (`NN-<código>`), e a falha na preparação de um plano ou na montagem do agente traz o link "Ver o log". Só o final de cada etapa aparece, com senhas, tokens e chaves trocados por `[REDACTED]` pelo agente; a leitura pede autenticação recente e fica no log de segurança. Se a tela diz que o agente não enviou o texto, um arquivo de ambiente do agente está ilegível. Um agente anterior a esta tela responde que não há log: atualize o agente. Detalhes em [logs da operação](deployment.md#backup-crash-e-recuperação).

**Ajustes do agente (#1238):** a aba **Ajustes do agente** mostra o rollback automático, o backup antes da atualização, as pastas recuperáveis, a verificação de atualizações e o limite do ensaio de migração, cada um com o valor em uso e de onde ele vem (esta tela, o arquivo do agente ou o padrão). Mudar pede autenticação recente e vale a partir da próxima operação, sem reiniciar o agente; "Voltar ao arquivo do agente" desfaz o ajuste da tela. Se outra pessoa salvou um ajuste depois que você abriu a página, o agente recusa (`settings_conflict`): confira os valores e salve de novo. O histórico da aba diz quem mudou o quê. Publicadores do núcleo e do agente, credenciais, caminhos e cluster continuam só no arquivo do agente ([ajustes pela tela](deployment.md#diretórios-secrets-e-configuração-mínima)).

**Diagnóstico (#1233, #1234):** a aba **Diagnóstico** em Atualizações da plataforma confere a instalação pelo agente (disco, versão em uso e os arquivos dela, manutenção, serviços, banco e backup, fontes, o próprio agente, variáveis do ambiente e cluster) e mostra os problemas primeiro, cada um com a ação que o resolve: **Liberar espaço** lista o que pode ser apagado, com nome e tamanho, antes de apagar; **Cancelar a preparação** solta uma prévia presa (também na página da prévia); **Reiniciar os serviços** sobe de novo web, worker e agendador; **Reconstruir a versão em uso** monta de novo, a partir dos pacotes conferidos, uma versão cujos arquivos foram alterados (`local_file_drift`) e só troca se o resultado for idêntico ao registrado. Cada reparo pede confirmação e autenticação recente e fica no histórico de reparos da aba, com quem pediu. Os problemas que dependem da infraestrutura (permissões, variáveis recusadas, cliente PostgreSQL) dizem o que mudar nela. Detalhes em [diagnóstico e reparos](deployment.md#backup-crash-e-recuperação).

**Registro da operação ilegível (#1235):** um arquivo do registro de operações ou de planos que não se lê (escrita interrompida por falta de disco ou queda de energia) não derruba mais o agente: ele vai para `quarantine/`, sem ser apagado, e o agente sobe com os demais registros. A quarentena nunca abre o portão: se a operação ilegível era a que ligou a manutenção, o console diz "registro ilegível" e oferece "Conferir de novo" e "Repor o release ativo". Se a operação já tinha migrado o banco, a volta segura é restaurar o backup dela ([backup e recuperação](backup-recovery.md)).

## Clientes nativos (#606)

Clientes nativos (aplicativos desktop empacotados com Velopack) atualizam-se diretamente a partir do **servidor do núcleo**, em vez de consultar um repositório público: o operador configura a origem das releases, e o servidor sincroniza, valida assinaturas e serve feeds e pacotes com os bytes exatos. O download é anônimo por desenho — clientes antigos demais para autenticar ainda precisam se atualizar — e não contém dados pessoais. A implementação vive em `skeleton/system/native_clients/`.

**Configuração.** `SKELETON_NATIVE_CLIENTS_CONFIG` aponta para um arquivo JSON privado do operador (permissão `0600`, fora do repositório e do SQLite da instância), mantido em cache por processo e invalidado automaticamente quando o arquivo ou o `trust_store` mudam (`mtime`, inode ou tamanho); quando vazio, o recurso permanece desligado:

```json
{
  "trust_store": "trust.json",
  "clients": {
    "acme-desktop": {"repository": "acme/desktop", "token_file": "acme-github-token",
                     "channels": ["stable", "beta"], "publisher": "acme", "enabled": true}
  }
}
```

`trust_store` segue o mesmo formato dos pacotes (publicador → chave pública Ed25519), resolvendo caminhos relativos a partir do diretório do arquivo de configuração. `token_file` armazena um token do GitHub com permissão de leitura de releases (opcional para repositórios públicos). O publicador deve existir no trust store, ou a configuração é recusada. Definir `enabled: false` interrompe a sincronização e a distribuição daquele cliente, mantendo as instalações existentes na versão atual (rollback seguro).

**Protocolo de uma release.** Cada GitHub Release do repositório fornece, por sistema operacional (`<os>`, como `win`), o feed Velopack `releases.<os>.json`, os arquivos listados nele e o envelope assinado `releases.<os>.sig.json` (formato v2):

```json
{"payload": {"client_id": "acme-desktop", "channel": "stable", "os": "win",
             "feed_sha256": "<sha256 do feed>", "signed_at": "2026-11-20T00:00:00Z",
             "expires_at": "2026-12-20T00:00:00Z"},
 "signature": "<base64 Ed25519 do JSON canônico de payload>"}
```

O campo `os` faz parte do payload assinado e é conferido contra o nome do asset (`releases.<os>.sig.json`), recusando com `wrong_os` qualquer troca entre sistemas operacionais. Envelopes v1 (sem `os`) são recusados por padrão com `invalid_envelope`; durante uma janela de migração explícita, o operador pode habilitá-los temporariamente com `SKELETON_NATIVE_CLIENTS_ALLOW_V1_ENVELOPE=True` (com aviso no log). O JSON canônico segue a regra dos pacotes (`canonical_json`: chaves ordenadas, sem espaços, UTF-8). O vetor fixo em `tests/fixtures/native_clients/vector.json` (chave pública, feed, payload canônico e envelope) permite que o cliente teste e valide a mesma verificação.

**Sincronização.** Acionada manualmente por `python manage.py native_client_releases sync --client-id acme-desktop` (sem `--client-id`, sincroniza todos os clientes ativos) ou automaticamente pelo job periódico `native_clients.sync`, executado a cada `SKELETON_NATIVE_CLIENTS_SYNC_HOURS` horas (padrão `1`) quando a configuração existe. Os downloads e envios ao armazenamento acontecem fora de transação no banco; a publicação final abre uma transação curta com trava por `(client_id, channel, os)` e reconferência anti-rollback de `signed_at`. Para cada release (da mais antiga à mais nova) e cada envelope:

1. lê o feed e o envelope (limite de 1 MiB cada) exclusivamente por `skeleton.common.outbound_http`, no host fixo da API do GitHub; o download dos binários segue um único redirecionamento, apenas para `*.githubusercontent.com` e sem enviar o token;
2. valida o envelope: assinatura do publicador configurado, `client_id`, canal permitido, sistema operacional (`os`), validade futura (`expires_at`) e SHA-256 do feed; recusa `signed_at` anterior ou igual ao do feed já publicado no mesmo canal e sistema (proteção anti-rollback); feeds repetidos são ignorados;
3. baixa os arquivos listados ainda não armazenados, calculando o SHA-256 em fluxo e rejeitando divergências de hash ou tamanho (limite de `SKELETON_NATIVE_CLIENT_MAX_FILE_BYTES`, padrão 1 GiB);
4. somente após todas as validações e gravações no armazenamento, abre a transação curta com trava, reconferindo duplicidade e anti-rollback antes de publicar a release no canal.

Os binários ficam no armazenamento privado do núcleo (`STORAGES["skeleton_files"]`), endereçados por seu SHA-256 verificado (`native-clients/<cliente>/<xx>/<sha256>`), e nunca são sobrescritos. Cada feed aceito ou recusado gera uma linha auditada em `sk_system.NativeClientSync` com o código correspondente (`invalid_signature`, `untrusted_publisher`, `expired`, `stale_signature`, `feed_hash_mismatch`, `file_hash_mismatch`, `file_missing`, `invalid_feed`, `invalid_envelope`, `wrong_client`, `wrong_os`, `unknown_channel`); falhas de comunicação com a fonte registram `failed` sem publicar nada.

**Entrega anônima**, servida fora de `/api/v1/` (que aceita apenas JSON e impõe limite de corpo):

| Rota | Conteúdo |
|---|---|
| `GET /clients/<client_id>/<canal>/releases.<os>.json` | Feed vivo do canal e sistema: o mais recente não retirado e com envelope dentro da validade |
| `GET /clients/<client_id>/<canal>/releases.<os>.sig.json` | Envelope assinado correspondente ao feed |
| `GET /clients/<client_id>/<canal>/<arquivo>` | Arquivo referenciado por algum feed vivo do canal |

As respostas servem os bytes verificados com `ETag` (o SHA-256), `Content-Length`, `X-Content-Type-Options: nosniff` e `Cache-Control` (`public, max-age=60, must-revalidate` para feeds; `public, max-age=31536000, immutable` para arquivos); `If-None-Match` retorna `304`. Qualquer outro pedido retorna `404`. Aponte o Velopack do cliente para `https://<servidor>/clients/<client_id>/<canal>/`. Um envelope expirado retira o feed de circulação até que o publicador assine novamente, combinando expiração e anti-rollback para impedir que feeds antigos sejam servidos indefinidamente.

**Política de versão.** O endpoint anônimo `GET /api/v1/clients/<client_id>/policy?version=<v>&os=<os>&channel=<canal>` responde `{"latest_version", "minimum_version", "update_required"}`, marcando `update_required` como verdadeiro quando `version` está abaixo da versão mínima do canal. Versão inválida responde `400`; cliente ou canal desconhecido, `404`.

**Administração.** Em `/platform/native-clients/`, o administrador da plataforma e o operador de releases (`updates.operate`) acompanham o feed ativo de cada canal e o histórico de sincronizações, definem a versão mínima por canal e retiram versões (fazendo o canal recuar ao feed vivo anterior daquele sistema e deixando de servir arquivos exclusivos da versão retirada). Todo POST exige CSRF, autenticação recente e a revisão exibida, com registro em auditoria. Origens, tokens e chaves nunca aparecem na tela.

**Retenção.** Nesta versão, nenhum arquivo é apagado automaticamente: os instaladores permanecem no armazenamento até limpeza externa pelo operador. Dimensione o espaço considerando o número de versões mantidas por canal.

## Limites desta versão

- Não há aplicação automática de atualizações; cada passo tem sua própria janela de manutenção.
- O agente só se auto-atualiza com o volume `agent_code`, a partir da versão que o inclui; sem ele, cada versão nova do agente chega por uma imagem nova.
- A espera automática pelo novo agente dura até 30 minutos; em um cluster, um nó cujo agente não informa `agent_version` em `GET /cluster` faz a espera aguardar até esse limite.
- Alvos ausentes no pacote de release continuam dependendo do lock e do wheelhouse mantidos pelo operador.
- Apps locais do projeto e apps first-party não possuem fonte de catálogo própria.
- A conferência das apps em cada passo do núcleo usa as faixas de `skeleton` e `python` dos índices; a de `django` só acontece na prévia, contra o lock do pacote baixado.
- GitHub Enterprise Server não é testado, embora as chaves `api_url` e `download_hosts` existam.
- O aviso sem agente é meramente informativo e não dispara e-mails.
- Índices expirados bloqueiam a fonte até que o publicador os renove.

## Roteiro de verificação manual

Em um servidor de teste Linux com Docker Compose (`compose.standalone.yaml`, `compose.yaml` e o servidor de dados, ou `compose.sandbox.yaml`), usando um repositório de teste (ou fork) e uma chave própria:

1. Publique dois releases de teste em linhas minor distintas pelo workflow "Artefatos de release".
2. Suba os containers com `SKELETON_CORE_VERSION` fixado na primeira versão e confirme que o agente tem `agent_root` (o volume `agent_code`).
3. Envie pela tela o pacote de release da versão seguinte; confira o plano (`core_update`, "O que muda", dependências e migrations), aprove e aguarde a conclusão.
4. Cadastre em "Fontes" o `dono/nome` do repositório de teste, clique em "Verificar agora" e confirme o caminho com dois passos e o botão habilitado apenas no primeiro.
5. Prepare o mesmo passo duas vezes, usando "Guardar para depois", e confirme que o primeiro plano aparece como "Substituída" no histórico. Descarte o segundo e confirme "Descartada"; prepare novamente, aprove e confirme que um plano de app preparado antes passa para "Vencida".
6. Tente enviar diretamente o pacote da segunda linha e confirme a recusa por salto de versão.
7. Com um pacote contendo um agente de linha mais nova, confira o aviso no cartão do núcleo em "Atualizações da plataforma" e clique em "Conferir a atualização": a tela de espera deve recarregar enquanto apenas o agente reinicia (com o site no ar) e desembocar no plano do núcleo; confira a nova versão no cartão do agente. Com `SKELETON_AGENT_CODE=none`, confirme que "Atualize o agente primeiro" pede uma imagem nova do agente.
8. Conclua os dois passos e verifique que a tela da operação oferece o passo seguinte e que a faixa de aviso desaparece no final. Com três releases em linhas consecutivas, selecione a linha intermediária em "Atualizar até a versão", conclua os passos até ela e confirme que nenhum passo adicional do núcleo é sugerido ao alcançá-la.
9. Execute `agent-rollback` no container do agente em execução e confirme que ele reinicia na versão anterior.
10. No sandbox (`compose.sandbox.yaml`, [sandbox no Coolify](deployment.md#sandbox-no-coolify-369)) recriado do zero, confirme que a primeira partida instalou o release publicado mais recente, que "Atualizações da plataforma" exibe agente, core e fonte oficial, que calendário, livro contábil e app de exemplo estão instaladas e que a cobrança sobe sem `skeleton.E037`. Após publicar um novo release, escolha-o como alvo e conclua os passos.
11. No sandbox, atualize o agente pela tela e confirme que o container reinicia automaticamente na nova versão e a preserva depois de reiniciar o container do agente; com `SKELETON_AGENT_USE_IMAGE=1`, confirme que o agente da imagem é usado; remova o virtualenv da versão no volume e confirme que, após 3 partidas, o container recorre ao agente da imagem registrando `agent.entry_fallback` no log.
12. Em "Atualizações de aplicativos", instale uma app publicada, retire seu código e reinstale-a; confira em 390 px e em largura de desktop que nenhuma tela apresenta rolagem horizontal.
13. Publique, num repositório de teste, um índice com a suíte de três apps (a; b, que depende de a; c, que depende de b) e instale-a com "Instalar a suíte completa": confira um único plano com as três. Publique um núcleo da linha seguinte sem versão nova de c e confirme o passo bloqueado citando c; publique c compatível e confirme que "Conferir a atualização" gera um plano com o núcleo e as três apps e conclui. Depois, publique versões novas de a e b e use "Atualizar todas as apps". Com uma suíte assinada (#1140): instale-a, tente atualizar um membro sozinho e confira a recusa `suite_member`, publique a versão seguinte da suíte e use "Atualizar a suíte" (todos os membros juntos), e por fim "Remover a suíte".
14. Verifique nos logs do agente e do web que nenhum token, chave ou URL assinada de download foi registrado.
15. Siga [instalar apps de outro publicador](#instalar-apps-de-outro-publicador) com um publicador de teste: cadastre-o, cadastre a fonte e instale uma app; tente enviar um pacote de núcleo assinado por ele e confirme `publisher_not_allowed_for_kind`; retire-o e confirme que a fonte fica indisponível com o motivo e que a app instalada continua no ar.

## Atualização da busca textual

Antes de aplicar `sk_system.0025`, o operador deve garantir [pg_trgm em public](deployment.md). Uma instalação antiga só com o índice de prefixos deve recriar o índice do rótulo com `gin_trgm_ops` em migration da app. Para habilitar fragmentos na lista, acrescente a [migration de busca](extending.md#busca-global).
