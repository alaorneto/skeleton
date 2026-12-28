# Changelog

As versões a partir da primeira, `v0.1.0`, são escritas pelo workflow de release (`release.py run`, skill dev-workflow): não edite este arquivo à mão. O nível de cada versão e os PRs e issues incluídos seguem [docs/workflow.md](docs/workflow.md#versão).

## [0.46.1](https://github.com/alaorneto/skeleton/compare/v0.46.0...v0.46.1) — 2026-12-28

### Correções

- Não tratar a conferência antes da vez do nó como falha do reinício em rolagem ([#1540](https://github.com/alaorneto/skeleton/issues/1540)) — PR [#1541](https://github.com/alaorneto/skeleton/pull/1541)
- Corrija o ícone de Anotações no menu lateral ([#1582](https://github.com/alaorneto/skeleton/issues/1582)) — PR [#1583](https://github.com/alaorneto/skeleton/pull/1583)

### Documentação

- Registrar a decisão da captura de desempenho sob demanda (ADR 0003) ([#1553](https://github.com/alaorneto/skeleton/issues/1553)) — PR [#1584](https://github.com/alaorneto/skeleton/pull/1584)
- Registrar a decisão da atualização agendada da instância (ADR 0004) ([#1562](https://github.com/alaorneto/skeleton/issues/1562)) — PR [#1584](https://github.com/alaorneto/skeleton/pull/1584)

### Manutenção

- **deps:** Bump keycloak/keycloak from 26.8.3-0 to 26.8.4-2 (PR [#1574](https://github.com/alaorneto/skeleton/pull/1574))
- **deps:** Bump postgres from `ce81150` to `8c56a5f` in /deploy/coolify (PR [#1577](https://github.com/alaorneto/skeleton/pull/1577))
- **deps:** Bump actions/create-github-app-token from 3.4.0 to 3.5.0 (PR [#1579](https://github.com/alaorneto/skeleton/pull/1579))
- **deps:** Bump redis from 8.12.1 to 8.12.2 in /deploy/data-server (PR [#1578](https://github.com/alaorneto/skeleton/pull/1578))
- **deps:** Bump redis from 8.12.1 to 8.12.2 (PR [#1575](https://github.com/alaorneto/skeleton/pull/1575))
- **deps:** Bump edoburu/pgbouncer from v1.26.1-p0 to v1.26.2-p0 in /deploy/data-server (PR [#1576](https://github.com/alaorneto/skeleton/pull/1576))
- **deps:** Bump python from 3.14.10-slim to 3.14.11-slim (PR [#1573](https://github.com/alaorneto/skeleton/pull/1573))
- **deps-dev:** Bump the frontend group in /frontend with 6 updates (PR [#1580](https://github.com/alaorneto/skeleton/pull/1580)) — parte de [#1073](https://github.com/alaorneto/skeleton/issues/1073)
- **deps:** Bump the python group with 13 updates (PR [#1581](https://github.com/alaorneto/skeleton/pull/1581))

## [0.46.0](https://github.com/alaorneto/skeleton/compare/v0.45.1...v0.46.0) — 2026-12-26

### Funcionalidades

- Gerar pela tela a chave de cifra que falta na configuração da instância ([#1544](https://github.com/alaorneto/skeleton/issues/1544)) — PR [#1548](https://github.com/alaorneto/skeleton/pull/1548)
- Declarar no manifesto os requisitos da instância e conferi-los antes da operação ([#1546](https://github.com/alaorneto/skeleton/issues/1546)) — PR [#1548](https://github.com/alaorneto/skeleton/pull/1548)

### Correções

- Recusar antes da manutenção o plano cuja restauração não cabe na tabela de locks ([#1542](https://github.com/alaorneto/skeleton/issues/1542)) — PR [#1548](https://github.com/alaorneto/skeleton/pull/1548)
- Manter saudável o container em manutenção para o proxy não esconder a página de resgate ([#1543](https://github.com/alaorneto/skeleton/issues/1543)) — PR [#1548](https://github.com/alaorneto/skeleton/pull/1548)
- Mostrar na prévia os erros de configuração que hoje só aparecem depois das migrations ([#1545](https://github.com/alaorneto/skeleton/issues/1545)) — PR [#1548](https://github.com/alaorneto/skeleton/pull/1548)
- Instalar uma suíte com muitas apps sem falhar em state_sync_failed ([#1549](https://github.com/alaorneto/skeleton/issues/1549)) — PR [#1548](https://github.com/alaorneto/skeleton/pull/1548)

### Manutenção

- **agent:** agent-v1.2.0 ([f52aab4](https://github.com/alaorneto/skeleton/commit/f52aab41cbe1b41f649bf6289e31964983b0b9ee))

## [0.45.1](https://github.com/alaorneto/skeleton/compare/v0.45.0...v0.45.1) — 2026-12-25

### Correções

- Proteger o formulário guardado enquanto a confirmação de identidade é pedida ([#1537](https://github.com/alaorneto/skeleton/issues/1537)) — PR [#1538](https://github.com/alaorneto/skeleton/pull/1538)

### Manutenção

- **agent:** agent-v1.1.0 ([94329d2](https://github.com/alaorneto/skeleton/commit/94329d2c20f4bc79c3ad5dfc15f48abbe5733e1a))

## [0.45.0](https://github.com/alaorneto/skeleton/compare/v0.44.0...v0.45.0) — 2026-12-24

### Funcionalidades

- Guardar a configuração no PostgreSQL e aplicá-la nó a nó (modo replicated) ([#1528](https://github.com/alaorneto/skeleton/issues/1528)) — PR [#1535](https://github.com/alaorneto/skeleton/pull/1535)
- Conferir pela tela se a instância pode receber outro nó ([#1529](https://github.com/alaorneto/skeleton/issues/1529)) — PR [#1535](https://github.com/alaorneto/skeleton/pull/1535)
- Incluir um nó com código e aprovação, pela tela ([#1530](https://github.com/alaorneto/skeleton/issues/1530)) — PR [#1535](https://github.com/alaorneto/skeleton/pull/1535)
- Manter a lista de nós admitidos e girar a chave mestra em vários nós ([#1531](https://github.com/alaorneto/skeleton/issues/1531)) — PR [#1535](https://github.com/alaorneto/skeleton/pull/1535)
- Incluir nós adicionais pela tela numa instância instalada pelo setup ([#1521](https://github.com/alaorneto/skeleton/issues/1521)) — PR [#1535](https://github.com/alaorneto/skeleton/pull/1535)

### Manutenção

- Desenhar as telas de inclusão de nós ([#1527](https://github.com/alaorneto/skeleton/issues/1527)) — PR [#1535](https://github.com/alaorneto/skeleton/pull/1535)

## [0.44.0](https://github.com/alaorneto/skeleton/compare/v0.43.0...v0.44.0) — 2026-12-24

### Funcionalidades

- Fazer do setup a instalação padrão de produção, com um único nó ([#1520](https://github.com/alaorneto/skeleton/issues/1520)) — PR [#1525](https://github.com/alaorneto/skeleton/pull/1525)
- **adr:** decide where nodes read the configuration and how they join (PR [#1526](https://github.com/alaorneto/skeleton/pull/1526)) — parte de [#1521](https://github.com/alaorneto/skeleton/issues/1521)

### Correções

- Incluir o Suporte (helpcenter) no padrão do compose.yaml ([#1515](https://github.com/alaorneto/skeleton/issues/1515)) — PR [#1516](https://github.com/alaorneto/skeleton/pull/1516)
- Alinhar os filtros de Tarefas e mostrar as quantidades em pílulas ([#1514](https://github.com/alaorneto/skeleton/issues/1514)) — PR [#1517](https://github.com/alaorneto/skeleton/pull/1517)
- Permitir retirar o Suporte (helpcenter) depois do migrate ([#1518](https://github.com/alaorneto/skeleton/issues/1518)) — PR [#1519](https://github.com/alaorneto/skeleton/pull/1519)
- Repassar SKELETON_BUNDLED_RETAINED a todos os perfis do agente ([#1522](https://github.com/alaorneto/skeleton/issues/1522)) — PR [#1524](https://github.com/alaorneto/skeleton/pull/1524)
- Limitar o código do MFA a 6 dígitos e separar o código de recuperação ([#1523](https://github.com/alaorneto/skeleton/issues/1523)) — PR [#1534](https://github.com/alaorneto/skeleton/pull/1534)

### Manutenção

- Montar os wheels dos testes fora do checkout, para a suíte paralela não ler a versão pela metade ([#1512](https://github.com/alaorneto/skeleton/issues/1512)) — PR [#1513](https://github.com/alaorneto/skeleton/pull/1513)

## [0.43.0](https://github.com/alaorneto/skeleton/compare/v0.42.0...v0.43.0) — 2026-12-22

### Melhorias

- Manter cada item do menu Mais ações em uma linha e reforçar a borda do campo em foco ([#1502](https://github.com/alaorneto/skeleton/issues/1502)) — PR [#1504](https://github.com/alaorneto/skeleton/pull/1504)

### Correções

- Fazer a branch sandbox voltar a acompanhar a última versão depois de um hotfix ([#1505](https://github.com/alaorneto/skeleton/issues/1505)) — PR [#1506](https://github.com/alaorneto/skeleton/pull/1506)

### Manutenção

- Fazer o ensaio de atualização seguir do envio direto para a página do plano ([#1507](https://github.com/alaorneto/skeleton/issues/1507)) — PR [#1508](https://github.com/alaorneto/skeleton/pull/1508)
- Atualizar o sqlparse e o pypdf para as versões sem os avisos de segurança ([#1509](https://github.com/alaorneto/skeleton/issues/1509)) — PR [#1510](https://github.com/alaorneto/skeleton/pull/1510)

## [0.42.0](https://github.com/alaorneto/skeleton/compare/v0.41.0...v0.42.0) — 2026-12-22

### ⚠ Mudanças incompatíveis

- **web:** screens organized by who uses them (PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)) — label `breaking-change`; O cabeçalho do CSV exportado passa a usar os nomes das colunas da tela, no lugar dos nomes técnicos: quem lê esses arquivos por programa precisa ajustar. O resto é capacidade nova; nenhum método da API de serviços, rota ou campo da API REST foi removido.

### Funcionalidades

- Reunir pessoas, convites, grupos e papéis em páginas que explicam o acesso de cada um ([#1485](https://github.com/alaorneto/skeleton/issues/1485)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Criar um fluxo a partir de um modelo e editar sem falar em chaves e transições ([#1487](https://github.com/alaorneto/skeleton/issues/1487)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)

### Melhorias

- Reorganizar os menus e dar às apps lugar no menu, no Início e na Configuração ([#1483](https://github.com/alaorneto/skeleton/issues/1483)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Fazer o Início, as tarefas, a busca e os avisos responderem à primeira pergunta do dia ([#1484](https://github.com/alaorneto/skeleton/issues/1484)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Mostrar em cada aplicativo quem usa e o que falta para começar ([#1486](https://github.com/alaorneto/skeleton/issues/1486)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Conferir importações na tela, procurar na auditoria por nome e mostrar o que mudou no registro ([#1488](https://github.com/alaorneto/skeleton/issues/1488)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Deixar cobrança, páginas, domínios, documentos e avisos da organização claros e reversíveis ([#1489](https://github.com/alaorneto/skeleton/issues/1489)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Tornar a entrada, os convites, a conta e o portal claros para quem chega ([#1490](https://github.com/alaorneto/skeleton/issues/1490)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Mostrar na administração da plataforma o que espera decisão, com a ação na linha ([#1491](https://github.com/alaorneto/skeleton/issues/1491)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Conferir, aprovar e acompanhar uma atualização em três etapas ([#1492](https://github.com/alaorneto/skeleton/issues/1492)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)
- Fazer o console de resgate dizer o que houve e recomendar uma ação ([#1493](https://github.com/alaorneto/skeleton/issues/1493)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)

### Correções

- Entregar o token CSRF ao painel de uma app ([#1498](https://github.com/alaorneto/skeleton/issues/1498)) — PR [#1499](https://github.com/alaorneto/skeleton/pull/1499)

### Documentação

- Adotar a revisão geral de telas como referência no FigCraft ([#1478](https://github.com/alaorneto/skeleton/issues/1478)) — PR [#1501](https://github.com/alaorneto/skeleton/pull/1501)

### Manutenção

- **agent:** agent-v1.0.0 ([b86baa8](https://github.com/alaorneto/skeleton/commit/b86baa8462f9838f14e4af088ae362fb1ed518be))

## [0.41.0](https://github.com/alaorneto/skeleton/compare/v0.40.0...v0.41.0) — 2026-12-21

### Melhorias

- Deixar a app declarar um corpo maior para o webhook que recebe documentos ([#1495](https://github.com/alaorneto/skeleton/issues/1495)) — PR [#1496](https://github.com/alaorneto/skeleton/pull/1496)

## [0.40.0](https://github.com/alaorneto/skeleton/compare/v0.39.0...v0.40.0) — 2026-12-21

### Funcionalidades

- Deixar um job de sistema da app anexar o arquivo que ela baixou ([#1463](https://github.com/alaorneto/skeleton/issues/1463)) — PR [#1464](https://github.com/alaorneto/skeleton/pull/1464)
- Entregar landing pages em pacote, com HTML, CSS e JavaScript próprios e isolados da sessão ([#1471](https://github.com/alaorneto/skeleton/issues/1471)) — PR [#1479](https://github.com/alaorneto/skeleton/pull/1479)
- Escolher e personalizar a landing page na página inicial da instância e na página pública da organização ([#1472](https://github.com/alaorneto/skeleton/issues/1472)) — PR [#1479](https://github.com/alaorneto/skeleton/pull/1479)
- Levar o pacote escolhido na página pública até o cadastro da organização ([#1474](https://github.com/alaorneto/skeleton/issues/1474)) — PR [#1479](https://github.com/alaorneto/skeleton/pull/1479)

### Melhorias

- Deixar o job da app retirar o anexo sem a revisão ([#1465](https://github.com/alaorneto/skeleton/issues/1465)) — PR [#1466](https://github.com/alaorneto/skeleton/pull/1466)
- Reconhecer o áudio WebM que o navegador grava ([#1467](https://github.com/alaorneto/skeleton/issues/1467)) — PR [#1468](https://github.com/alaorneto/skeleton/pull/1468)
- Deixar o job da app ler o anexo e enviar corpo de até 16 MiB ([#1469](https://github.com/alaorneto/skeleton/issues/1469)) — PR [#1470](https://github.com/alaorneto/skeleton/pull/1470)
- Aceitar até 64 hosts de saída no manifesto da app ([#1476](https://github.com/alaorneto/skeleton/issues/1476)) — PR [#1477](https://github.com/alaorneto/skeleton/pull/1477)
- Acrescentar blocos mais ricos às páginas configuráveis ([#1473](https://github.com/alaorneto/skeleton/issues/1473)) — PR [#1479](https://github.com/alaorneto/skeleton/pull/1479)
- Permitir um prazo maior por chamada externa de um job de app ([#1480](https://github.com/alaorneto/skeleton/issues/1480)) — PR [#1481](https://github.com/alaorneto/skeleton/pull/1481)

## [0.39.0](https://github.com/alaorneto/skeleton/compare/v0.38.0...v0.39.0) — 2026-12-21

### ⚠ Mudanças incompatíveis

- **core:** melhore a robustez dos jobs e reduza o custo das operações em lote (PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)) — label `breaking-change`; Ao parar, Worker.run() contínuo devolve uma lista vazia. Para acompanhar cada resultado, use Worker.iter_outcomes(). Execuções finitas e a contagem do comando run_worker permanecem compatíveis.

### Melhorias

- Limite o trabalho por execução da reconciliação de pagamentos ([#1436](https://github.com/alaorneto/skeleton/issues/1436)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Processe a retenção de recentes em lotes ([#1437](https://github.com/alaorneto/skeleton/issues/1437)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Unifique a paginação limitada de exportações CSV ([#1438](https://github.com/alaorneto/skeleton/issues/1438)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Reduza a memória da identificação de arquivos órfãos ([#1439](https://github.com/alaorneto/skeleton/issues/1439)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Adie a consulta de fontes e publicadores ao agente ([#1444](https://github.com/alaorneto/skeleton/issues/1444)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)

### Correções

- Limite a memória do worker contínuo ([#1429](https://github.com/alaorneto/skeleton/issues/1429)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Reconcilie transferências com o desfecho da fila ([#1430](https://github.com/alaorneto/skeleton/issues/1430)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Serialize a confirmação e a expiração de importações ([#1431](https://github.com/alaorneto/skeleton/issues/1431)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Vincule cada transição do job à concessão vigente ([#1432](https://github.com/alaorneto/skeleton/issues/1432)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Preserve o conceito ao marcar acessos na busca ([#1433](https://github.com/alaorneto/skeleton/issues/1433)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)

### Manutenção

- Isole as dependências da app de exemplo nos testes unitários ([#1434](https://github.com/alaorneto/skeleton/issues/1434)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Agrupe as declarações do catálogo por domínio ([#1441](https://github.com/alaorneto/skeleton/issues/1441)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Separe as regras dos checks de contrato ([#1442](https://github.com/alaorneto/skeleton/issues/1442)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)
- Extraia as views de busca para um módulo próprio ([#1443](https://github.com/alaorneto/skeleton/issues/1443)) — PR [#1456](https://github.com/alaorneto/skeleton/pull/1456)

## [0.38.0](https://github.com/alaorneto/skeleton/compare/v0.37.0...v0.38.0) — 2026-12-21

### Funcionalidades

- Emitir link público pela pessoa do portal, num método da app ([#1457](https://github.com/alaorneto/skeleton/issues/1457)) — PR [#1458](https://github.com/alaorneto/skeleton/pull/1458)

### Correções

- Corrigir o nome das apps na página do portal da organização ([#1460](https://github.com/alaorneto/skeleton/issues/1460)) — PR [#1461](https://github.com/alaorneto/skeleton/pull/1461)

## [0.37.0](https://github.com/alaorneto/skeleton/compare/v0.36.0...v0.37.0) — 2026-12-21

### Funcionalidades

- Aceitar POST em link público permanente com limite de falhas por link ([#1453](https://github.com/alaorneto/skeleton/issues/1453)) — PR [#1454](https://github.com/alaorneto/skeleton/pull/1454)

## [0.36.0](https://github.com/alaorneto/skeleton/compare/v0.35.0...v0.36.0) — 2026-12-21

### Funcionalidades

- Apresentar um certificado de cliente na requisição externa da app ([#1450](https://github.com/alaorneto/skeleton/issues/1450)) — PR [#1451](https://github.com/alaorneto/skeleton/pull/1451)

## [0.35.0](https://github.com/alaorneto/skeleton/compare/v0.34.0...v0.35.0) — 2026-12-21

### Funcionalidades

- Entregar à pessoa externa, no portal, o documento gerado de um registro dela ([#1445](https://github.com/alaorneto/skeleton/issues/1445)) — PR [#1447](https://github.com/alaorneto/skeleton/pull/1447)
- Convidar a pessoa externa para o portal por telefone, com o número confirmado no aceite ([#1422](https://github.com/alaorneto/skeleton/issues/1422)) — PR [#1447](https://github.com/alaorneto/skeleton/pull/1447)
- Permitir que uma app abra a inscrição no portal, admitindo só quem ela reconhece ([#1423](https://github.com/alaorneto/skeleton/issues/1423)) — PR [#1447](https://github.com/alaorneto/skeleton/pull/1447)
- Dar à app o endereço do portal da organização ([#1448](https://github.com/alaorneto/skeleton/issues/1448)) — PR [#1447](https://github.com/alaorneto/skeleton/pull/1447)

### Melhorias

- Destacar a aba sob o ponteiro com uma linha mais clara da marca ([#1420](https://github.com/alaorneto/skeleton/issues/1420)) — PR [#1421](https://github.com/alaorneto/skeleton/pull/1421)

### Correções

- Liberar portal_page e PortalAPI para as apps, como a documentação do portal manda ([#1424](https://github.com/alaorneto/skeleton/issues/1424)) — PR [#1425](https://github.com/alaorneto/skeleton/pull/1425)

### Manutenção

- **deps:** bump keycloak/keycloak from 26.8.2-4 to 26.8.3-0 (PR [#1418](https://github.com/alaorneto/skeleton/pull/1418))
- **deps-dev:** bump the frontend group in /frontend with 4 updates (PR [#1419](https://github.com/alaorneto/skeleton/pull/1419)) — parte de [#1073](https://github.com/alaorneto/skeleton/issues/1073)

## [0.34.0](https://github.com/alaorneto/skeleton/compare/v0.33.0...v0.34.0) — 2026-12-20

### ⚠ Mudanças incompatíveis

- **search:** unifica a busca textual no núcleo e nas apps (PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)) — `!` em título do PR: unifica a busca textual no núcleo e nas apps; label `breaking-change`; A busca textual comum exige que o operador instale pg_trgm em public antes de migrar. Apps existentes mantêm a busca lexical até a migration de fragmentos.

### Funcionalidades

- Oferecer às apps um QR code em SVG de um link ([#1410](https://github.com/alaorneto/skeleton/issues/1410)) — PR [#1412](https://github.com/alaorneto/skeleton/pull/1412)
- Criar a linguagem de busca comum com radical, prefixo em toda palavra, frase, exclusão e OU ([#1359](https://github.com/alaorneto/skeleton/issues/1359)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)
- Oferecer o motor de busca textual às apps pela API de serviços ([#1366](https://github.com/alaorneto/skeleton/issues/1366)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)
- Mostrar o catálogo de fluxos da organização com etapas, bifurcações, formulários e app dona ([#1376](https://github.com/alaorneto/skeleton/issues/1376)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)
- Mostrar o catálogo de fluxos das apps na administração da plataforma ([#1377](https://github.com/alaorneto/skeleton/issues/1377)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)
- Permitir que a organização defina grupos e pessoas responsáveis por etapa de fluxo ([#1378](https://github.com/alaorneto/skeleton/issues/1378)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)
- Mostrar no registro em que etapa está o processo e com quem ([#1381](https://github.com/alaorneto/skeleton/issues/1381)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)

### Melhorias

- Aplicar o padrão visual aprovado no FigCraft às telas do skeleton ([#1406](https://github.com/alaorneto/skeleton/issues/1406)) — PR [#1409](https://github.com/alaorneto/skeleton/pull/1409)
- Revisar os fluxos e as sobreposições do Skeleton na biblioteca FigCraft ([#1354](https://github.com/alaorneto/skeleton/issues/1354)) — PR [#1413](https://github.com/alaorneto/skeleton/pull/1413)
- Exigir a extensão pg_trgm em toda instância ([#1360](https://github.com/alaorneto/skeleton/issues/1360)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)
- Usar o motor de busca comum no seletor de referências e nos alvos de concessão ([#1362](https://github.com/alaorneto/skeleton/issues/1362)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)
- Usar o motor de busca comum nas buscas de pessoas da organização ([#1363](https://github.com/alaorneto/skeleton/issues/1363)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)
- Usar o motor de busca comum nas buscas da administração da plataforma ([#1364](https://github.com/alaorneto/skeleton/issues/1364)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)
- Usar a mesma linguagem de busca nas buscas em memória (Ajuda, avisos, ajustes) ([#1365](https://github.com/alaorneto/skeleton/issues/1365)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)
- Realçar os termos encontrados e explicar a linguagem de busca ([#1367](https://github.com/alaorneto/skeleton/issues/1367)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)
- Destacar aprovações em Minhas tarefas e decidir direto na lista ([#1383](https://github.com/alaorneto/skeleton/issues/1383)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)
- Mostrar as tarefas de fila em Minhas tarefas ([#1385](https://github.com/alaorneto/skeleton/issues/1385)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)
- Consultar as etapas do processo e os dados enviados em cada uma ([#1386](https://github.com/alaorneto/skeleton/issues/1386)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)
- Editar fluxos definidos em dados por formulários, sem JSON ([#1388](https://github.com/alaorneto/skeleton/issues/1388)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)
- Buscar por fragmento e com erro de digitação nas tabelas pesquisáveis ([#1361](https://github.com/alaorneto/skeleton/issues/1361)) — PR [#1416](https://github.com/alaorneto/skeleton/pull/1416)

### Correções

- Desligar as dependentes de fora da suíte no passo 4 do contrato de encaixe ([#1402](https://github.com/alaorneto/skeleton/issues/1402)) — PR [#1411](https://github.com/alaorneto/skeleton/pull/1411)
- Pedido de publicação do Notes fica sem revisor e sem rastro na anotação ([#1379](https://github.com/alaorneto/skeleton/issues/1379)) — PR [#1415](https://github.com/alaorneto/skeleton/pull/1415)
- Corrigir a troca de modo do editor de texto formatado que às vezes pede dois cliques ([#1370](https://github.com/alaorneto/skeleton/issues/1370)) — PR [#1416](https://github.com/alaorneto/skeleton/pull/1416)

### Manutenção

- Impedir buscas novas do núcleo fora do motor comum ([#1368](https://github.com/alaorneto/skeleton/issues/1368)) — PR [#1414](https://github.com/alaorneto/skeleton/pull/1414)

## [0.33.0](https://github.com/alaorneto/skeleton/compare/v0.32.0...v0.33.0) — 2026-12-16

### Funcionalidades

- Destacar e priorizar resultados da busca global com sinais de contexto das apps ([#1382](https://github.com/alaorneto/skeleton/issues/1382)) — PR [#1400](https://github.com/alaorneto/skeleton/pull/1400)
- Aceitar imagens da organização no dialeto Markdown ([#1371](https://github.com/alaorneto/skeleton/issues/1371)) — PR [#1403](https://github.com/alaorneto/skeleton/pull/1403)
- Guardar e exibir as imagens do texto formatado no armazenamento da organização ([#1372](https://github.com/alaorneto/skeleton/issues/1372)) — PR [#1403](https://github.com/alaorneto/skeleton/pull/1403)
- Ligar as imagens ao registro ao salvar e recusar imagens de outros registros ([#1373](https://github.com/alaorneto/skeleton/issues/1373)) — PR [#1403](https://github.com/alaorneto/skeleton/pull/1403)
- Inserir imagens no editor pelo botão, colando ou arrastando, no ponto do cursor ([#1374](https://github.com/alaorneto/skeleton/issues/1374)) — PR [#1403](https://github.com/alaorneto/skeleton/pull/1403)
- Levar as imagens do texto formatado para o PDF dos documentos ([#1391](https://github.com/alaorneto/skeleton/issues/1391)) — PR [#1403](https://github.com/alaorneto/skeleton/pull/1403)
- Permitir imagens no texto dos templates de documento ([#1392](https://github.com/alaorneto/skeleton/issues/1392)) — PR [#1403](https://github.com/alaorneto/skeleton/pull/1403)
- Permitir imagens no texto dos modelos de documento trazidos por apps ([#1393](https://github.com/alaorneto/skeleton/issues/1393)) — PR [#1403](https://github.com/alaorneto/skeleton/pull/1403)
- Mostrar os acessos recentes ao abrir a busca global, com limpeza por item e da lista ([#1384](https://github.com/alaorneto/skeleton/issues/1384)) — PR [#1407](https://github.com/alaorneto/skeleton/pull/1407)
- Oferecer o link público permanente, com consulta e documento anexo ([#1404](https://github.com/alaorneto/skeleton/issues/1404)) — PR [#1405](https://github.com/alaorneto/skeleton/pull/1405)

### Melhorias

- Reduzir e comprimir imagens grandes no navegador antes do envio ([#1375](https://github.com/alaorneto/skeleton/issues/1375)) — PR [#1403](https://github.com/alaorneto/skeleton/pull/1403)

## [0.32.0](https://github.com/alaorneto/skeleton/compare/v0.31.0...v0.32.0) — 2026-12-16

### Funcionalidades

- Oferecer um dublê do motor de PDF nos testes das apps ([#1397](https://github.com/alaorneto/skeleton/issues/1397)) — PR [#1398](https://github.com/alaorneto/skeleton/pull/1398)

## [0.31.0](https://github.com/alaorneto/skeleton/compare/v0.30.0...v0.31.0) — 2026-12-16

### Funcionalidades

- Gravar um PDF derivado de um documento, lido como o original ([#1394](https://github.com/alaorneto/skeleton/issues/1394)) — PR [#1395](https://github.com/alaorneto/skeleton/pull/1395)

## [0.30.0](https://github.com/alaorneto/skeleton/compare/v0.29.0...v0.30.0) — 2026-12-15

### Funcionalidades

- Entregar às apps os bytes do PDF de um documento disponível ([#1356](https://github.com/alaorneto/skeleton/issues/1356)) — PR [#1357](https://github.com/alaorneto/skeleton/pull/1357)

## [0.29.0](https://github.com/alaorneto/skeleton/compare/v0.28.0...v0.29.0) — 2026-12-14

### Funcionalidades

- Buscar opções no servidor nas listas de escolha e filtrar listas enquanto se digita ([#1348](https://github.com/alaorneto/skeleton/issues/1348)) — PR [#1352](https://github.com/alaorneto/skeleton/pull/1352)
- Oferecer às apps um campo cifrado com o keyring das apps ([#1341](https://github.com/alaorneto/skeleton/issues/1341)) — PR [#1346](https://github.com/alaorneto/skeleton/pull/1346)

### Melhorias

- Levar ao kit de testes o cache do template e o reaproveitamento do schema ([#1340](https://github.com/alaorneto/skeleton/issues/1340)) — PR [#1344](https://github.com/alaorneto/skeleton/pull/1344)
- Montar uma vez por requisição o queryset autorizado e o do contêiner das tabelas derivadas ([#1343](https://github.com/alaorneto/skeleton/issues/1343)) — PR [#1347](https://github.com/alaorneto/skeleton/pull/1347)

### Correções

- Recuar o grupo Filtros para o suporte no painel de filtros da auditoria ([#1342](https://github.com/alaorneto/skeleton/issues/1342)) — PR [#1345](https://github.com/alaorneto/skeleton/pull/1345)
- Dar ao seletor de contexto do trilho o espaço do código na biblioteca de design ([#1349](https://github.com/alaorneto/skeleton/issues/1349)) — PR [#1351](https://github.com/alaorneto/skeleton/pull/1351)

## [0.28.0](https://github.com/alaorneto/skeleton/compare/v0.27.0...v0.28.0) — 2026-12-14

### Funcionalidades

- Ativar por padrão a app de Suporte e renomear as apps de Ajuda e de chamados ([#1327](https://github.com/alaorneto/skeleton/issues/1327)) — PR [#1332](https://github.com/alaorneto/skeleton/pull/1332)
- Mostrar a Ajuda em todas as telas com artigos escolhidos por pessoa ([#1328](https://github.com/alaorneto/skeleton/issues/1328)) — PR [#1337](https://github.com/alaorneto/skeleton/pull/1337)
- Deixar um perfil de acesso abrir chamados para a plataforma ([#1329](https://github.com/alaorneto/skeleton/issues/1329)) — PR [#1337](https://github.com/alaorneto/skeleton/pull/1337)

### Melhorias

- Iterar UI/UX do sistema de design FigCraft, cobrir todas as telas e exigir Design-First ([#1320](https://github.com/alaorneto/skeleton/issues/1320)) — PR [#1324](https://github.com/alaorneto/skeleton/pull/1324)
- Retirar o seletor de organizações do cabeçalho da página inicial ([#1326](https://github.com/alaorneto/skeleton/issues/1326)) — PR [#1331](https://github.com/alaorneto/skeleton/pull/1331)
- Reorganizar a área de configuração da organização em áreas com abas e visão geral ([#1323](https://github.com/alaorneto/skeleton/issues/1323)) — PR [#1325](https://github.com/alaorneto/skeleton/pull/1325)
- Editor de Markdown: seletor de modo com ícones e na mesma linha da barra no mobile ([#1334](https://github.com/alaorneto/skeleton/issues/1334)) — PR [#1335](https://github.com/alaorneto/skeleton/pull/1335)
- Reduzir o custo fixo das contribuições de encaixe e dos painéis adiados ([#1333](https://github.com/alaorneto/skeleton/issues/1333)) — PR [#1336](https://github.com/alaorneto/skeleton/pull/1336)

### Correções

- Cantos retos na célula da marca do cabeçalho ao lado do trilho ([#1321](https://github.com/alaorneto/skeleton/issues/1321)) — PR [#1322](https://github.com/alaorneto/skeleton/pull/1322)
- Corrigir a aprovação recusada pelo agente quando o plano acaba de ficar pronto ([#1338](https://github.com/alaorneto/skeleton/issues/1338)) — PR [#1337](https://github.com/alaorneto/skeleton/pull/1337)

## [0.27.0](https://github.com/alaorneto/skeleton/compare/v0.26.1...v0.27.0) — 2026-12-14

### Correções

- Tornar a linha do dia (skeleton.web.day_timeline) superfície pública para apps ([#1314](https://github.com/alaorneto/skeleton/issues/1314)) — PR [#1315](https://github.com/alaorneto/skeleton/pull/1315)

## [0.26.1](https://github.com/alaorneto/skeleton/compare/v0.26.0...v0.26.1) — 2026-12-14

### Correções

- Manter a ordem dos membros da suíte no trilho agrupado por assunto ([#1316](https://github.com/alaorneto/skeleton/issues/1316)) — PR [#1317](https://github.com/alaorneto/skeleton/pull/1317)

## [0.26.0](https://github.com/alaorneto/skeleton/compare/v0.25.0...v0.26.0) — 2026-12-14

### Funcionalidades

- Fixar na base os fundamentos visuais v6 e o contrato de tema em 12 tokens ([#1275](https://github.com/alaorneto/skeleton/issues/1275)) — PR [#1308](https://github.com/alaorneto/skeleton/pull/1308)
- Alinhar o shell, seletor de contexto, busca global e agrupamento por assunto à v6 ([#1276](https://github.com/alaorneto/skeleton/issues/1276)) — PR [#1311](https://github.com/alaorneto/skeleton/pull/1311)

### Melhorias

- Reorganizar a navegação da plataforma de 23 itens para 10 áreas com abas (Q1 v6) ([#1277](https://github.com/alaorneto/skeleton/issues/1277)) — PR [#1307](https://github.com/alaorneto/skeleton/pull/1307)
- Padronizar linha clicável, barra fixa de formulário, 4 níveis de confirmação, esqueleto e painel lateral (v6) ([#1279](https://github.com/alaorneto/skeleton/issues/1279)) — PR [#1308](https://github.com/alaorneto/skeleton/pull/1308)
- Aplicar o sistema de design às telas de trabalho do membro da organização ([#1301](https://github.com/alaorneto/skeleton/issues/1301)) — PR [#1308](https://github.com/alaorneto/skeleton/pull/1308)
- Aplicar o sistema de design ao conteúdo das telas da plataforma ([#1305](https://github.com/alaorneto/skeleton/issues/1305)) — PR [#1308](https://github.com/alaorneto/skeleton/pull/1308)
- Aplicar o sistema de design às telas de entrada, conta, erros e setup ([#1300](https://github.com/alaorneto/skeleton/issues/1300)) — PR [#1311](https://github.com/alaorneto/skeleton/pull/1311)
- Aplicar o sistema de design à área de configuração da organização ([#1302](https://github.com/alaorneto/skeleton/issues/1302)) — PR [#1311](https://github.com/alaorneto/skeleton/pull/1311)
- Aplicar o sistema de design ao portal de pessoas externas e às páginas públicas ([#1303](https://github.com/alaorneto/skeleton/issues/1303)) — PR [#1311](https://github.com/alaorneto/skeleton/pull/1311)
- Aplicar o sistema de design às telas das apps first-party e das bibliotecas ([#1304](https://github.com/alaorneto/skeleton/issues/1304)) — PR [#1311](https://github.com/alaorneto/skeleton/pull/1311)

### Manutenção

- Atualizar o skill dev-workflow para a 1.3.2 (gatilho do workflow de evidências) ([#1309](https://github.com/alaorneto/skeleton/issues/1309)) — PR [#1310](https://github.com/alaorneto/skeleton/pull/1310)
- Avisar e corrigir o ambiente local de testes divergente do CI (bancos dos workers e venv) ([#1215](https://github.com/alaorneto/skeleton/issues/1215)) — PR [#1312](https://github.com/alaorneto/skeleton/pull/1312)

## [0.25.0](https://github.com/alaorneto/skeleton/compare/v0.24.0...v0.25.0) — 2026-12-13

### Funcionalidades

- Mostrar o log da operação na tela, com segredos redigidos ([#1232](https://github.com/alaorneto/skeleton/issues/1232)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Diagnosticar a instalação pelo agente e apontar o remédio de cada problema ([#1233](https://github.com/alaorneto/skeleton/issues/1233)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Executar pela tela a limpeza, o cancelamento de preparação e a reconstrução do release ativo ([#1234](https://github.com/alaorneto/skeleton/issues/1234)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Ajustar pela tela a configuração operacional do agente ([#1238](https://github.com/alaorneto/skeleton/issues/1238)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Esquecer um nó e transferir o primário pela página Nós ([#1239](https://github.com/alaorneto/skeleton/issues/1239)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Expor aos temas tokens para as escolhas de estilo do núcleo ([#1255](https://github.com/alaorneto/skeleton/issues/1255)) — PR [#1271](https://github.com/alaorneto/skeleton/pull/1271)
- Organizar o shell em duas colunas, com trilho em painel e cabeçalho com ícones ([#1256](https://github.com/alaorneto/skeleton/issues/1256)) — PR [#1271](https://github.com/alaorneto/skeleton/pull/1271)
- Abrir a busca global como paleta de comandos com Ctrl K ([#1257](https://github.com/alaorneto/skeleton/issues/1257)) — PR [#1271](https://github.com/alaorneto/skeleton/pull/1271)
- Dar forma própria a cada nível de navegação: abas, segmentado e chips ([#1258](https://github.com/alaorneto/skeleton/issues/1258)) — PR [#1271](https://github.com/alaorneto/skeleton/pull/1271)
- Acrescentar os componentes que faltam: botão suave, botão de ícone, avatar, indicador com ladrilho e outros ([#1259](https://github.com/alaorneto/skeleton/issues/1259)) — PR [#1271](https://github.com/alaorneto/skeleton/pull/1271)
- Confirmar ações reversíveis com um aviso que oferece desfazer ([#1260](https://github.com/alaorneto/skeleton/issues/1260)) — PR [#1271](https://github.com/alaorneto/skeleton/pull/1271)
- Calcular no agente as ações de atualização possíveis ([#1242](https://github.com/alaorneto/skeleton/issues/1242)) — PR [#1282](https://github.com/alaorneto/skeleton/pull/1282)
- Adicionar a central de Ajuda e suporte no cabeçalho e no shell (T41–T44 v6) ([#1278](https://github.com/alaorneto/skeleton/issues/1278)) — PR [#1292](https://github.com/alaorneto/skeleton/pull/1292)
- Adicionar o canal de suporte da plataforma ao núcleo (platform:support, índice de chamados e rotas de plataforma de apps first-party) ([#1283](https://github.com/alaorneto/skeleton/issues/1283)) — PR [#1292](https://github.com/alaorneto/skeleton/pull/1292)
- Criar a app first-party da central de Ajuda (skeleton_helpcenter) ([#1284](https://github.com/alaorneto/skeleton/issues/1284)) — PR [#1292](https://github.com/alaorneto/skeleton/pull/1292)
- Criar a app first-party de chamados de suporte da plataforma (skeleton_support) ([#1285](https://github.com/alaorneto/skeleton/issues/1285)) — PR [#1292](https://github.com/alaorneto/skeleton/pull/1292)
- Permitir que apps publiquem atalhos no cabeçalho e no menu da conta por encaixes do núcleo ([#1289](https://github.com/alaorneto/skeleton/issues/1289)) — PR [#1296](https://github.com/alaorneto/skeleton/pull/1296)

### Melhorias

- Tirar a leitura separada do perfil, pré-carregar a fonte e servir estáticos em Brotli ([#1225](https://github.com/alaorneto/skeleton/issues/1225)) — PR [#1269](https://github.com/alaorneto/skeleton/pull/1269)
- Registrar por que o agente novo não montou ou não subiu ([#1236](https://github.com/alaorneto/skeleton/issues/1236)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Reconciliar a configuração do agente com o ambiente a cada partida ([#1237](https://github.com/alaorneto/skeleton/issues/1237)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Aplicar o shell, os níveis de navegação e a hierarquia de ações nas telas do núcleo ([#1261](https://github.com/alaorneto/skeleton/issues/1261)) — PR [#1271](https://github.com/alaorneto/skeleton/pull/1271)
- Atualizar o agente antes de preparar qualquer plano ([#1241](https://github.com/alaorneto/skeleton/issues/1241)) — PR [#1282](https://github.com/alaorneto/skeleton/pull/1282)
- Renomear a biblioteca Agenda para Calendário ([#1288](https://github.com/alaorneto/skeleton/issues/1288)) — PR [#1295](https://github.com/alaorneto/skeleton/pull/1295)
- Medir e indexar a ordenação das listas genéricas ([#1224](https://github.com/alaorneto/skeleton/issues/1224)) — PR [#1299](https://github.com/alaorneto/skeleton/pull/1299)

### Correções

- Manter o agente no ar com arquivo de estado ilegível ([#1235](https://github.com/alaorneto/skeleton/issues/1235)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Corrigir duas corridas que fazem testes falharem de vez em quando ([#1272](https://github.com/alaorneto/skeleton/issues/1272)) — PR [#1273](https://github.com/alaorneto/skeleton/pull/1273)
- Corrigir a corrida que faz os testes de aviso do worker falharem de vez em quando ([#1290](https://github.com/alaorneto/skeleton/issues/1290)) — PR [#1282](https://github.com/alaorneto/skeleton/pull/1282)
- Corrigir corridas em SiteDomainClaim e na parada do worker em Listener.wait ([#1293](https://github.com/alaorneto/skeleton/issues/1293)) — PR [#1294](https://github.com/alaorneto/skeleton/pull/1294)

### Documentação

- Alinhar a documentação de interface, temas e navegação ao sistema de design v6 ([#1274](https://github.com/alaorneto/skeleton/issues/1274)) — PR [#1281](https://github.com/alaorneto/skeleton/pull/1281)
- Versionar o sistema de design em FigCraft na pasta design/ ([#1297](https://github.com/alaorneto/skeleton/issues/1297)) — PR [#1298](https://github.com/alaorneto/skeleton/pull/1298)

### Manutenção

- Exigir texto e remédio pela tela para cada código de erro do agente ([#1240](https://github.com/alaorneto/skeleton/issues/1240)) — PR [#1270](https://github.com/alaorneto/skeleton/pull/1270)
- Desenhar as telas de atualização a partir das ações do agente ([#1243](https://github.com/alaorneto/skeleton/issues/1243)) — PR [#1282](https://github.com/alaorneto/skeleton/pull/1282)
- Ensaiar a atualização pelo caminho do operador, da versão publicada, com falhas injetadas ([#1244](https://github.com/alaorneto/skeleton/issues/1244)) — PR [#1282](https://github.com/alaorneto/skeleton/pull/1282)
- Não deixar o repositório da Microsoft da imagem do runner derrubar o apt-get do CI ([#1291](https://github.com/alaorneto/skeleton/issues/1291)) — PR [#1282](https://github.com/alaorneto/skeleton/pull/1282)
- **deps:** Bump redis from 8.12.0 to 8.12.1 (PR [#1266](https://github.com/alaorneto/skeleton/pull/1266))
- **deps:** Bump redis from 8.12.0 to 8.12.1 in /deploy/data-server (PR [#1267](https://github.com/alaorneto/skeleton/pull/1267))
- **deps:** Bump keycloak/keycloak from 26.8.2-3 to 26.8.2-4 (PR [#1265](https://github.com/alaorneto/skeleton/pull/1265))
- **deps-dev:** Bump the frontend group in /frontend with 5 updates (PR [#1268](https://github.com/alaorneto/skeleton/pull/1268)) — parte de [#1073](https://github.com/alaorneto/skeleton/issues/1073)

## [0.24.0](https://github.com/alaorneto/skeleton/compare/v0.23.0...v0.24.0) — 2026-12-12

### ⚠ Mudanças incompatíveis

- **search:** provedores de busca das apps e termo fora da URL (PR [#1249](https://github.com/alaorneto/skeleton/pull/1249)) — label `breaking-change`; A busca da web deixa de pesquisar com ?q= na URL (GET /o/<org>/search/?q= mostra o formulário vazio) e o link para a lista da tabela com ?q= saiu; grupos de provedor no SearchService e na REST vêm sem table_key e sysid. Ganha também provedores de busca das apps.

### Funcionalidades

- Deixar as apps registrarem provedores na busca global, com o termo fora da URL ([#1245](https://github.com/alaorneto/skeleton/issues/1245)) — PR [#1249](https://github.com/alaorneto/skeleton/pull/1249)
- Oferecer no agente um console de resgate com sessão própria ([#1228](https://github.com/alaorneto/skeleton/issues/1228)) — PR [#1248](https://github.com/alaorneto/skeleton/pull/1248)
- Abrir o console de resgate no endereço do site durante a manutenção ([#1229](https://github.com/alaorneto/skeleton/issues/1229)) — PR [#1248](https://github.com/alaorneto/skeleton/pull/1248)
- Gerar códigos de resgate pela tela e dar a sessão a quem aprova ([#1230](https://github.com/alaorneto/skeleton/issues/1230)) — PR [#1248](https://github.com/alaorneto/skeleton/pull/1248)
- Oferecer às apps um memo de leitura por requisição ([#1222](https://github.com/alaorneto/skeleton/issues/1222)) — PR [#1251](https://github.com/alaorneto/skeleton/pull/1251)

### Melhorias

- Reduzir as idas ao banco na gravação de um registro ([#1220](https://github.com/alaorneto/skeleton/issues/1220)) — PR [#1247](https://github.com/alaorneto/skeleton/pull/1247)
- Carregar as permissões de tabela do ator uma vez por requisição ([#1221](https://github.com/alaorneto/skeleton/issues/1221)) — PR [#1250](https://github.com/alaorneto/skeleton/pull/1250)
- Permitir trocar, reverter e reiniciar o agente e sair do active_state_conflict com a manutenção presa ([#1231](https://github.com/alaorneto/skeleton/issues/1231)) — PR [#1248](https://github.com/alaorneto/skeleton/pull/1248)
- Acordar o worker de jobs no enfileiramento e espaçar a retomada de leases ([#1223](https://github.com/alaorneto/skeleton/issues/1223)) — PR [#1262](https://github.com/alaorneto/skeleton/pull/1262)

### Correções

- Tratar a criação concorrente do contador de sequência que já chegou commitada ([#1263](https://github.com/alaorneto/skeleton/issues/1263)) — PR [#1262](https://github.com/alaorneto/skeleton/pull/1262)

## [0.23.0](https://github.com/alaorneto/skeleton/compare/v0.22.1...v0.23.0) — 2026-12-12

### Funcionalidades

- Guardar segredos de app da instância, gravados pela plataforma ([#1208](https://github.com/alaorneto/skeleton/issues/1208)) — PR [#1214](https://github.com/alaorneto/skeleton/pull/1214)

### Melhorias

- Padronizar todas as tabelas no formato da caixa da plataforma, inclusive vazias ([#1212](https://github.com/alaorneto/skeleton/issues/1212)) — PR [#1216](https://github.com/alaorneto/skeleton/pull/1216)

## [0.22.1](https://github.com/alaorneto/skeleton/compare/v0.22.0...v0.22.1) — 2026-12-12

### Correções

- Atualizar o agente de transição antes do núcleo quando o pacote de release traz um mais novo ([#1209](https://github.com/alaorneto/skeleton/issues/1209)) — PR [#1213](https://github.com/alaorneto/skeleton/pull/1213)
- Mover a suíte assinada quando o passo do núcleo escolhe versões membros de apps avulsas ([#1210](https://github.com/alaorneto/skeleton/issues/1210)) — PR [#1213](https://github.com/alaorneto/skeleton/pull/1213)

## [0.22.0](https://github.com/alaorneto/skeleton/compare/v0.21.0...v0.22.0) — 2026-12-09

### ⚠ Mudanças incompatíveis

- **web:** usar o editor Markdown nos campos de texto longo da interface declarativa (PR [#1195](https://github.com/alaorneto/skeleton/pull/1195)) — Campos de texto longo da interface declarativa (TextField sem widget ou widget textarea) passam a usar o editor Markdown e a ser exibidos formatados: texto existente com caracteres de Markdown aparece diferente. Só apresentação, sem mudança de dados nem de manifesto; na dúvida entre minor e major, proposto o maior.
- **observability:** migrar o relato de erros para o sentry-sdk 3 (PR [#1199](https://github.com/alaorneto/skeleton/pull/1199)) — label `breaking-change`; O extra [sentry] passa a exigir sentry-sdk 3 (>=3.0.2,<4): projeto derivado que fixa sentry-sdk 2 ou chama a API 2 do SDK diretamente precisa migrar; a configuração do núcleo (SKELETON_SENTRY_DSN) não muda e o evento sai com menos dados, não mais.

### Funcionalidades

- Renderizar Markdown em PDF paginado com timbre, sem acesso externo ([#1184](https://github.com/alaorneto/skeleton/issues/1184)) — PR [#1191](https://github.com/alaorneto/skeleton/pull/1191)
- Cadastrar templates de documento na administração da organização ([#1185](https://github.com/alaorneto/skeleton/issues/1185)) — PR [#1191](https://github.com/alaorneto/skeleton/pull/1191)
- Emitir e guardar documentos PDF selados a partir de registros ([#1186](https://github.com/alaorneto/skeleton/issues/1186)) — PR [#1191](https://github.com/alaorneto/skeleton/pull/1191)
- Oferecer DocumentService às apps na API de serviços ([#1187](https://github.com/alaorneto/skeleton/issues/1187)) — PR [#1191](https://github.com/alaorneto/skeleton/pull/1191)
- Mostrar e emitir documentos na página do registro ([#1188](https://github.com/alaorneto/skeleton/issues/1188)) — PR [#1191](https://github.com/alaorneto/skeleton/pull/1191)
- Permitir que apps tragam templates de documento no pacote ([#1189](https://github.com/alaorneto/skeleton/issues/1189)) — PR [#1191](https://github.com/alaorneto/skeleton/pull/1191)
- Oferecer às apps o HTTP de saída para os hosts declarados no manifesto ([#1201](https://github.com/alaorneto/skeleton/issues/1201)) — PR [#1207](https://github.com/alaorneto/skeleton/pull/1207)
- Guardar segredos de app por organização, cifrados e só de escrita ([#1202](https://github.com/alaorneto/skeleton/issues/1202)) — PR [#1207](https://github.com/alaorneto/skeleton/pull/1207)
- Receber webhooks de provedores nas apps, com assinatura verificada ([#1203](https://github.com/alaorneto/skeleton/issues/1203)) — PR [#1207](https://github.com/alaorneto/skeleton/pull/1207)
- Emitir links públicos de uso único para ações de apps ([#1204](https://github.com/alaorneto/skeleton/issues/1204)) — PR [#1207](https://github.com/alaorneto/skeleton/pull/1207)
- Enviar e-mail transacional de apps para um endereço ([#1205](https://github.com/alaorneto/skeleton/issues/1205)) — PR [#1207](https://github.com/alaorneto/skeleton/pull/1207)

### Melhorias

- Usar o editor Markdown nos campos de texto longo da interface declarativa ([#1181](https://github.com/alaorneto/skeleton/issues/1181)) — PR [#1195](https://github.com/alaorneto/skeleton/pull/1195)
- Publicar a primeira suíte assinada sobre um índice com suítes do formato 3 ([#1193](https://github.com/alaorneto/skeleton/issues/1193)) — PR [#1198](https://github.com/alaorneto/skeleton/pull/1198)

### Correções

- Prova de e-mail OIDC aceita "true" em texto com django-allauth 65.23 ([#1180](https://github.com/alaorneto/skeleton/issues/1180)) — PR [#1160](https://github.com/alaorneto/skeleton/pull/1160)
- Não acusar W063 para apps de suíte carregadas por SKELETON_DEV_APPS ([#1192](https://github.com/alaorneto/skeleton/issues/1192)) — PR [#1196](https://github.com/alaorneto/skeleton/pull/1196)
- Instalar no CI gerado a roda do protocolo que a release anexa, conferida pelo SHA256SUMS ([#1194](https://github.com/alaorneto/skeleton/issues/1194)) — PR [#1197](https://github.com/alaorneto/skeleton/pull/1197)

### Manutenção

- Adicionar o WeasyPrint como extra pdf na imagem e no CI ([#1183](https://github.com/alaorneto/skeleton/issues/1183)) — PR [#1191](https://github.com/alaorneto/skeleton/pull/1191)
- Migrar o relato de erros para o sentry-sdk 3 ([#1175](https://github.com/alaorneto/skeleton/issues/1175)) — PR [#1199](https://github.com/alaorneto/skeleton/pull/1199)
- **deps:** Bump actions/setup-node from 7.1.0 to 7.2.0 (PR [#1156](https://github.com/alaorneto/skeleton/pull/1156)) — parte de [#1190](https://github.com/alaorneto/skeleton/issues/1190)

## [0.21.0](https://github.com/alaorneto/skeleton/compare/v0.20.0...v0.21.0) — 2026-12-06

### Funcionalidades

- Carregar regiões de página de forma adiada, com estado de carregamento ([#1162](https://github.com/alaorneto/skeleton/issues/1162)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Acompanhar operações demoradas na própria página, sem recarregar ([#1163](https://github.com/alaorneto/skeleton/issues/1163)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Medir o orçamento de 300 ms por página e barrar chamadas lentas em views ([#1170](https://github.com/alaorneto/skeleton/issues/1170)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Declarar o protocolo MAJOR.MINOR e as etapas de implantação num documento assinado da release ([#1143](https://github.com/alaorneto/skeleton/issues/1143)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Publicar o agente como pacote assinado com versão própria e auto-atualizar a partir dele ([#1153](https://github.com/alaorneto/skeleton/issues/1153)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Aceitar um digest divergente de pacote assinado com risco assumido pelo administrador ([#1139](https://github.com/alaorneto/skeleton/issues/1139)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Definir o manifesto da suíte e o vínculo suite no manifesto das apps ([#1147](https://github.com/alaorneto/skeleton/issues/1147)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Publicar a suíte como pacote assinado próprio no índice ([#1148](https://github.com/alaorneto/skeleton/issues/1148)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Instalar, atualizar e remover a suíte como unidade no agente ([#1140](https://github.com/alaorneto/skeleton/issues/1140)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Registrar a suíte no estado do núcleo e oferecer SuiteService na API de serviços ([#1149](https://github.com/alaorneto/skeleton/issues/1149)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Disponibilizar e ativar a suíte como unidade, com membros opcionais ([#1150](https://github.com/alaorneto/skeleton/issues/1150)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Configuração da suíte e navegação agrupada por suíte ([#1141](https://github.com/alaorneto/skeleton/issues/1141)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Compor pacotes base e add-on com suítes ([#1142](https://github.com/alaorneto/skeleton/issues/1142)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Mostrar suítes na API de gestão e nos indicadores da instância ([#1151](https://github.com/alaorneto/skeleton/issues/1151)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)

### Melhorias

- Permitir selecionar e incluir várias sugestões de apps e suítes no plano de atualização de uma só vez ([#1155](https://github.com/alaorneto/skeleton/issues/1155)) — PR [#1161](https://github.com/alaorneto/skeleton/pull/1161)
- Responder inventário, cluster e status do agente sem repetir trabalho caro ([#1164](https://github.com/alaorneto/skeleton/issues/1164)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Abrir as telas de atualizações e de nós sem esperar o agente ([#1165](https://github.com/alaorneto/skeleton/issues/1165)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Carregar quadros do painel e contribuições de encaixes sem segurar a página ([#1166](https://github.com/alaorneto/skeleton/issues/1166)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Desenhar seletores com muitas opções sem atrasar a página ([#1167](https://github.com/alaorneto/skeleton/issues/1167)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Reduzir o custo fixo de cada página autenticada ([#1168](https://github.com/alaorneto/skeleton/issues/1168)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Atender requisições simultâneas sem fila no Gunicorn ([#1169](https://github.com/alaorneto/skeleton/issues/1169)) — PR [#1173](https://github.com/alaorneto/skeleton/pull/1173)
- Delegar à release alvo a validação completa e a resolução do conjunto ([#1144](https://github.com/alaorneto/skeleton/issues/1144)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Exigir atualização do agente só quando o protocolo exigido não for suportado ([#1145](https://github.com/alaorneto/skeleton/issues/1145)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)

### Manutenção

- Tirar da configuração de versão o pin do núcleo no pyproject do agente ([#1177](https://github.com/alaorneto/skeleton/issues/1177)) — PR [#1178](https://github.com/alaorneto/skeleton/pull/1178)
- Extrair o protocolo de pacotes numa biblioteca estável sem Django e tirar do agente a dependência do núcleo ([#1152](https://github.com/alaorneto/skeleton/issues/1152)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- Versionar e publicar o agente por workflow próprio, separado da release do núcleo ([#1154](https://github.com/alaorneto/skeleton/issues/1154)) — PR [#1176](https://github.com/alaorneto/skeleton/pull/1176)
- **deps:** Bump astral-sh/setup-uv from 10.4.0 to 10.4.2 (PR [#1157](https://github.com/alaorneto/skeleton/pull/1157))
- **deps-dev:** Bump @lezer/markdown from 1.8.2 to 1.8.3 in /frontend in the frontend group (PR [#1159](https://github.com/alaorneto/skeleton/pull/1159)) — parte de [#1073](https://github.com/alaorneto/skeleton/issues/1073)

## [0.20.0](https://github.com/alaorneto/skeleton/compare/v0.19.1...v0.20.0) — 2026-12-04

### Funcionalidades

- Permitir salto direto do núcleo até qualquer versão alvo compatível no cálculo de caminho e alvos ([#1125](https://github.com/alaorneto/skeleton/issues/1125)) — PR [#1133](https://github.com/alaorneto/skeleton/pull/1133)
- Validar e executar salto direto do núcleo sobre linhagem verificada em nó único e cluster ([#1126](https://github.com/alaorneto/skeleton/issues/1126)) — PR [#1133](https://github.com/alaorneto/skeleton/pull/1133)
- Gerar uma suíte de apps e documentar o conceito de suíte ([#1132](https://github.com/alaorneto/skeleton/issues/1132)) — PR [#1135](https://github.com/alaorneto/skeleton/pull/1135)

### Melhorias

- Permitir atualizar o agente pelo catálogo com núcleo bloqueado e exibir saltos diretos na interface ([#1127](https://github.com/alaorneto/skeleton/issues/1127)) — PR [#1133](https://github.com/alaorneto/skeleton/pull/1133)
- Remover cabeçalho e rodapé das telas de MFA ([#1136](https://github.com/alaorneto/skeleton/issues/1136)) — PR [#1146](https://github.com/alaorneto/skeleton/pull/1146)

### Correções

- Corrigir avaliação de compatibilidade de versões futuras do núcleo no catálogo e seleção de alvo em set_selection ([#1124](https://github.com/alaorneto/skeleton/issues/1124)) — PR [#1133](https://github.com/alaorneto/skeleton/pull/1133)

## [0.19.1](https://github.com/alaorneto/skeleton/compare/v0.19.0...v0.19.1) — 2026-12-04

### Correções

- Usar o pacote do núcleo ao planejar uma atualização do núcleo pelo catálogo ([#1129](https://github.com/alaorneto/skeleton/issues/1129)) — PR [#1130](https://github.com/alaorneto/skeleton/pull/1130)

## [0.19.0](https://github.com/alaorneto/skeleton/compare/v0.18.0...v0.19.0) — 2026-12-03

### ⚠ Mudanças incompatíveis

- **contrib:** libraries leave the menu and keep only settings screens (PR [#1115](https://github.com/alaorneto/skeleton/pull/1115)) — `!` em 4fcf82b: libraries leave the menu and keep only settings screens; BREAKING CHANGE em 4fcf82b: the member routes of skeleton_calendar (home, calendars,; `!` em título do PR: libraries leave the menu and keep only settings screens; label `breaking-change`; As rotas de membro da agenda (skeleton_calendar) e as páginas de biblioteca saem do menu e deixam de existir; quem linkava para elas perde o acesso (quebra já marcada com ! e breaking-change).

### Melhorias

- Levar as operações das telas da agenda para a API de serviços e retirar as páginas de membro ([#1111](https://github.com/alaorneto/skeleton/issues/1111)) — PR [#1115](https://github.com/alaorneto/skeleton/pull/1115)
- Retirar as páginas de membro do livro contábil e deixar só a configuração nas Configurações ([#1112](https://github.com/alaorneto/skeleton/issues/1112)) — PR [#1115](https://github.com/alaorneto/skeleton/pull/1115)
- Tirar as bibliotecas do menu e restringir a interface delas a telas de configuração ([#1113](https://github.com/alaorneto/skeleton/issues/1113)) — PR [#1115](https://github.com/alaorneto/skeleton/pull/1115)
- Entrar automaticamente ao confirmar o e-mail do cadastro no mesmo navegador ([#1117](https://github.com/alaorneto/skeleton/issues/1117)) — PR [#1122](https://github.com/alaorneto/skeleton/pull/1122)
- Campo de código MFA em seis posições, centralizado e destacado ([#1118](https://github.com/alaorneto/skeleton/issues/1118)) — PR [#1122](https://github.com/alaorneto/skeleton/pull/1122)
- Mensagens de resultado com botão de fechar e saída automática em 30 segundos ([#1120](https://github.com/alaorneto/skeleton/issues/1120)) — PR [#1122](https://github.com/alaorneto/skeleton/pull/1122)

### Correções

- Confirmar a identidade (MFA ou senha) não executa a ação na tela de confirmação ([#1116](https://github.com/alaorneto/skeleton/issues/1116)) — PR [#1122](https://github.com/alaorneto/skeleton/pull/1122)
- Mensagens de erro de formulário aparecem duplicadas ([#1119](https://github.com/alaorneto/skeleton/issues/1119)) — PR [#1122](https://github.com/alaorneto/skeleton/pull/1122)

## [0.18.0](https://github.com/alaorneto/skeleton/compare/v0.17.0...v0.18.0) — 2026-12-02

### Funcionalidades

- Assistente de configuração da organização contribuído pelas apps ([#1106](https://github.com/alaorneto/skeleton/issues/1106)) — PR [#1109](https://github.com/alaorneto/skeleton/pull/1109)

### Melhorias

- Deixar a app declarar contêiner que o papel de administrador não lê sem concessão, também nas rotas genéricas ([#1083](https://github.com/alaorneto/skeleton/issues/1083)) — PR [#1109](https://github.com/alaorneto/skeleton/pull/1109)
- Abrir as telas de configuração das apps dentro da área de configuração ([#1103](https://github.com/alaorneto/skeleton/issues/1103)) — PR [#1109](https://github.com/alaorneto/skeleton/pull/1109)
- Uma página, um formulário: criar e editar em página própria ([#1104](https://github.com/alaorneto/skeleton/issues/1104)) — PR [#1109](https://github.com/alaorneto/skeleton/pull/1109)
- Mostrar o pré-requisito ausente no lugar de um campo de escolha vazio ([#1107](https://github.com/alaorneto/skeleton/issues/1107)) — PR [#1109](https://github.com/alaorneto/skeleton/pull/1109)

### Documentação

- Separar rotina e configuração nas apps ([#1105](https://github.com/alaorneto/skeleton/issues/1105)) — PR [#1109](https://github.com/alaorneto/skeleton/pull/1109)

## [0.17.0](https://github.com/alaorneto/skeleton/compare/v0.16.0...v0.17.0) — 2026-12-02

### Funcionalidades

- Contratar usuários e espaço adicionais em quantidade fixa ([#1085](https://github.com/alaorneto/skeleton/issues/1085)) — PR [#1095](https://github.com/alaorneto/skeleton/pull/1095)
- Teto do excedente de usuários e espaço definido pela organização ([#1086](https://github.com/alaorneto/skeleton/issues/1086)) — PR [#1095](https://github.com/alaorneto/skeleton/pull/1095)
- Tela de consumo na configuração da organização ([#1087](https://github.com/alaorneto/skeleton/issues/1087)) — PR [#1095](https://github.com/alaorneto/skeleton/pull/1095)
- Declarar suítes de apps no índice assinado (catálogo v3) ([#1088](https://github.com/alaorneto/skeleton/issues/1088)) — PR [#1101](https://github.com/alaorneto/skeleton/pull/1101)
- Resolver o conjunto de versões de apps compatível com um núcleo alvo ([#1089](https://github.com/alaorneto/skeleton/issues/1089)) — PR [#1101](https://github.com/alaorneto/skeleton/pull/1101)
- Conferir as apps instaladas em cada passo do núcleo e calcular suítes e "atualizar todas" ([#1090](https://github.com/alaorneto/skeleton/issues/1090)) — PR [#1101](https://github.com/alaorneto/skeleton/pull/1101)
- Preparar no agente um plano por seleção do catálogo, baixando os pacotes na preparação ([#1091](https://github.com/alaorneto/skeleton/issues/1091)) — PR [#1101](https://github.com/alaorneto/skeleton/pull/1101)
- Atualizar o núcleo e as apps com um comando na tela ([#1092](https://github.com/alaorneto/skeleton/issues/1092)) — PR [#1101](https://github.com/alaorneto/skeleton/pull/1101)
- Instalar uma suíte completa pela tela ([#1093](https://github.com/alaorneto/skeleton/issues/1093)) — PR [#1101](https://github.com/alaorneto/skeleton/pull/1101)

### Melhorias

- Trocar o visual das abas para pílulas suaves em todo o sistema ([#1096](https://github.com/alaorneto/skeleton/issues/1096)) — PR [#1099](https://github.com/alaorneto/skeleton/pull/1099)
- Abrir cada tela com o foco no campo ou na ação principal ([#1098](https://github.com/alaorneto/skeleton/issues/1098)) — PR [#1102](https://github.com/alaorneto/skeleton/pull/1102)
- Alinhar os campos de uma mesma linha nos formulários ([#1097](https://github.com/alaorneto/skeleton/issues/1097)) — PR [#1100](https://github.com/alaorneto/skeleton/pull/1100)

### Manutenção

- Refazer os assets do frontend nos PRs do Dependabot e agrupar as atualizações de npm ([#1073](https://github.com/alaorneto/skeleton/issues/1073)) — PR [#1074](https://github.com/alaorneto/skeleton/pull/1074)
- **deps:** Bump python from `9aaa474` to `f57c4c2` (PR [#1082](https://github.com/alaorneto/skeleton/pull/1082))

## [0.16.0](https://github.com/alaorneto/skeleton/compare/v0.15.0...v0.16.0) — 2026-12-01

### Melhorias

- Concessões de registro: mostrar e escolher o registro pelo nome, e fazer "Atualizar" incluir a leitura ([#1075](https://github.com/alaorneto/skeleton/issues/1075)) — PR [#1080](https://github.com/alaorneto/skeleton/pull/1080)
- Convites e membros: nome no convite, recusar convite repetido, adicionar pessoa por e-mail, listas pelo nome e erro legível ao repetir pessoa no grupo ([#1076](https://github.com/alaorneto/skeleton/issues/1076)) — PR [#1080](https://github.com/alaorneto/skeleton/pull/1080)
- Primeiro acesso: orientar a liberar e ativar apps numa organização vazia, confirmar a ativação e usar nomes não técnicos ([#1077](https://github.com/alaorneto/skeleton/issues/1077)) — PR [#1080](https://github.com/alaorneto/skeleton/pull/1080)
- Menu: deixar a app esconder sua entrada de quem não tem acesso, e explicar "Agenda" e "Livro contábil" junto das apps de negócio ([#1078](https://github.com/alaorneto/skeleton/issues/1078)) — PR [#1080](https://github.com/alaorneto/skeleton/pull/1080)
- Calendário: mostrar os horários no fuso da organização, não em UTC por omissão ([#1079](https://github.com/alaorneto/skeleton/issues/1079)) — PR [#1080](https://github.com/alaorneto/skeleton/pull/1080)

### Manutenção

- Incorporar as atualizações de dependências abertas pelo Dependabot ([#1065](https://github.com/alaorneto/skeleton/issues/1065)) — PR [#1066](https://github.com/alaorneto/skeleton/pull/1066)
- Atualizar o skill dev-workflow para a 1.2.3 ([#1071](https://github.com/alaorneto/skeleton/issues/1071)) — PR [#1072](https://github.com/alaorneto/skeleton/pull/1072)
- **deps:** Bump postgres from 16.15 to 16.16 in /deploy/coolify (PR [#1067](https://github.com/alaorneto/skeleton/pull/1067))
- **deps:** Bump redis from 8.10.3 to 8.12.0 in /deploy/data-server (PR [#1068](https://github.com/alaorneto/skeleton/pull/1068))
- **deps:** Bump redis from 8.10.3 to 8.12.0 (PR [#1070](https://github.com/alaorneto/skeleton/pull/1070))
- **deps-dev:** Bump @codemirror/view from 6.44.0 to 6.44.2 in /frontend (PR [#1069](https://github.com/alaorneto/skeleton/pull/1069))

## [0.15.0](https://github.com/alaorneto/skeleton/compare/v0.14.0...v0.15.0) — 2026-11-30

### Funcionalidades

- Mostrar as telas de configuração das apps nas áreas de configuração da organização e da plataforma ([#1058](https://github.com/alaorneto/skeleton/issues/1058)) — PR [#1060](https://github.com/alaorneto/skeleton/pull/1060)
- Declarar perfis de acesso nas apps e reconciliá-los na ativação ([#1059](https://github.com/alaorneto/skeleton/issues/1059)) — PR [#1060](https://github.com/alaorneto/skeleton/pull/1060)
- Declarar encaixes de interface e registrar contribuições de outras apps ([#1051](https://github.com/alaorneto/skeleton/issues/1051)) — PR [#1061](https://github.com/alaorneto/skeleton/pull/1061)
- Desenhar encaixes nas páginas com isolamento de falhas ([#1052](https://github.com/alaorneto/skeleton/issues/1052)) — PR [#1061](https://github.com/alaorneto/skeleton/pull/1061)
- Checar encaixes e contribuições e listar os dois ([#1053](https://github.com/alaorneto/skeleton/issues/1053)) — PR [#1061](https://github.com/alaorneto/skeleton/pull/1061)

### Correções

- Exemplo de notas quebra no núcleo anterior aos encaixes de interface ([#1063](https://github.com/alaorneto/skeleton/issues/1063)) — PR [#1064](https://github.com/alaorneto/skeleton/pull/1064)

### Documentação

- Guia de encaixes de interface e exemplo em examples/notes ([#1056](https://github.com/alaorneto/skeleton/issues/1056)) — PR [#1061](https://github.com/alaorneto/skeleton/pull/1061)

### Manutenção

- Kit de testes de contribuição em encaixes ([#1054](https://github.com/alaorneto/skeleton/issues/1054)) — PR [#1061](https://github.com/alaorneto/skeleton/pull/1061)
- Apoiar os quadros do painel inicial nos encaixes ([#1055](https://github.com/alaorneto/skeleton/issues/1055)) — PR [#1061](https://github.com/alaorneto/skeleton/pull/1061)

## [0.14.0](https://github.com/alaorneto/skeleton/compare/v0.13.0...v0.14.0) — 2026-11-30

### ⚠ Mudanças incompatíveis

- **billing:** pacotes base e add-ons com faturamento mensal, e confiança de apps pelo agente (PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)) — BREAKING CHANGE em cb90a64: BundleOffer e skeleton.billing.bundle_offers foram; BREAKING CHANGE em 21d6aa6: engine.add_item, engine.change_plan e; BREAKING CHANGE em c56bd01: BillingService perde offers, contract, remove_item e o DTO; label `breaking-change`; Remove BillingService.offers/contract/remove_item e PriceOffer, as ações REST contract/remove, BundleOffer, os tipos de produto app/storage_pack/usage_pack e as colunas de termos de Price; chamadas e dados do catálogo antigo deixam de funcionar. Em 0.x sobe o minor (v0.14.0). O resto é funcionalidade nova: pacotes base e add-ons, ciclo mensal, excedentes, vouchers por organização, cadastro com custo, publicadores e tokens por fonte no agente.

### Funcionalidades

- Pacote base e add-on com franquia de usuários e MB, e pacotes da organização ([#1032](https://github.com/alaorneto/skeleton/issues/1032)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)
- Preço do pacote base e do add-on na cobrança, no lugar dos produtos app, armazenamento e uso ([#1034](https://github.com/alaorneto/skeleton/issues/1034)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)
- Cadastrar pacote base e add-on numa tela só, com apps escolhidas na lista, franquia e preço ([#1035](https://github.com/alaorneto/skeleton/issues/1035)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)
- Cobrar mudanças de pacote na próxima fatura e deixar a plataforma mudar o dia da fatura ([#1036](https://github.com/alaorneto/skeleton/issues/1036)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)
- Cobrar usuários e MB acima da franquia do pacote base pelo pico do mês ([#1037](https://github.com/alaorneto/skeleton/issues/1037)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)
- No cadastro da organização, escolher pacote base, add-ons e voucher vendo o custo mensal ([#1039](https://github.com/alaorneto/skeleton/issues/1039)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)
- Página de cobrança da organização com pacote base, add-ons, uso da franquia e estimativa da próxima fatura ([#1040](https://github.com/alaorneto/skeleton/issues/1040)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)

### Melhorias

- Voucher restrito a uma organização, com desconto percentual por meses ou por tempo indeterminado ([#1038](https://github.com/alaorneto/skeleton/issues/1038)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)
- Cadastrar publicadores confiáveis de apps pela plataforma ([#1042](https://github.com/alaorneto/skeleton/issues/1042)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)
- Informar na plataforma o token de leitura de cada fonte privada ([#1043](https://github.com/alaorneto/skeleton/issues/1043)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)

### Correções

- Aviso de agente ainda trabalhando aparece como erro em vermelho ([#1047](https://github.com/alaorneto/skeleton/issues/1047)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)

### Documentação

- Roteiro para abrir o cadastro de organizações com cobrança em produção ([#1041](https://github.com/alaorneto/skeleton/issues/1041)) — PR [#1048](https://github.com/alaorneto/skeleton/pull/1048)

## [0.13.0](https://github.com/alaorneto/skeleton/compare/v0.12.0...v0.13.0) — 2026-11-30

### Funcionalidades

- Ensaiar as migrations numa cópia dos dados antes da manutenção ([#1010](https://github.com/alaorneto/skeleton/issues/1010)) — PR [#1025](https://github.com/alaorneto/skeleton/pull/1025)

### Melhorias

- Pesquisar no próprio campo em toda lista de escolha (select) ([#996](https://github.com/alaorneto/skeleton/issues/996)) — PR [#1009](https://github.com/alaorneto/skeleton/pull/1009)
- Aplicar as migrations pendentes numa única transação ([#1000](https://github.com/alaorneto/skeleton/issues/1000)) — PR [#1013](https://github.com/alaorneto/skeleton/pull/1013)
- Medir a duração de cada etapa da requisição no log http.request e no cabeçalho Server-Timing ([#1014](https://github.com/alaorneto/skeleton/issues/1014)) — PR [#1017](https://github.com/alaorneto/skeleton/pull/1017)
- Coordenar o cluster: o líder reverte e libera os nós, e um nó que falha depois da migração sai do pool ([#1001](https://github.com/alaorneto/skeleton/issues/1001)) — PR [#1019](https://github.com/alaorneto/skeleton/pull/1019)
- Conferir banco, backup e disco antes de entrar em manutenção ([#1007](https://github.com/alaorneto/skeleton/issues/1007)) — PR [#1021](https://github.com/alaorneto/skeleton/pull/1021)
- Verificar as migrations com checks do sistema e informar a reversibilidade real ([#1011](https://github.com/alaorneto/skeleton/issues/1011)) — PR [#1022](https://github.com/alaorneto/skeleton/pull/1022)
- Recuperar pela API do daemon, sem container avulso ([#1005](https://github.com/alaorneto/skeleton/issues/1005)) — PR [#1024](https://github.com/alaorneto/skeleton/pull/1024)
- Mostrar o andamento da atualização durante a manutenção ([#1006](https://github.com/alaorneto/skeleton/issues/1006)) — PR [#1023](https://github.com/alaorneto/skeleton/pull/1023)
- Levar a saída da organização para a área pessoal da configuração ([#1029](https://github.com/alaorneto/skeleton/issues/1029)) — PR [#1030](https://github.com/alaorneto/skeleton/pull/1030)

### Correções

- Cartão Notificações da área de configuração sem descrição ([#997](https://github.com/alaorneto/skeleton/issues/997)) — PR [#1009](https://github.com/alaorneto/skeleton/pull/1009)
- Reverter automaticamente uma atualização que falha antes de o tráfego voltar ([#999](https://github.com/alaorneto/skeleton/issues/999)) — PR [#1012](https://github.com/alaorneto/skeleton/pull/1012)
- Garantir um único daemon do agente por nó ([#1002](https://github.com/alaorneto/skeleton/issues/1002)) — PR [#1016](https://github.com/alaorneto/skeleton/pull/1016)
- Remover os impasses dos containers durante a manutenção ([#1003](https://github.com/alaorneto/skeleton/issues/1003)) — PR [#1018](https://github.com/alaorneto/skeleton/pull/1018)
- Manter a operação em execução enquanto o agente decide o rollback automático ([#1027](https://github.com/alaorneto/skeleton/issues/1027)) — PR [#1028](https://github.com/alaorneto/skeleton/pull/1028)
- Ensaio de atualização falha no PR de release que já traz a nova versão ([#1045](https://github.com/alaorneto/skeleton/issues/1045)) — PR [#1046](https://github.com/alaorneto/skeleton/pull/1046)

### Documentação

- Reescrever o roteiro de atualização e recuperação ([#1008](https://github.com/alaorneto/skeleton/issues/1008)) — PR [#1026](https://github.com/alaorneto/skeleton/pull/1026)

### Manutenção

- Testar a atualização a partir da última versão publicada, com dados e falha forçada ([#1004](https://github.com/alaorneto/skeleton/issues/1004)) — PR [#1020](https://github.com/alaorneto/skeleton/pull/1020)
- Liberar a trava de migration explicitamente no teste do novo primário ([#1033](https://github.com/alaorneto/skeleton/issues/1033)) — PR [#1030](https://github.com/alaorneto/skeleton/pull/1030)

## [0.12.0](https://github.com/alaorneto/skeleton/compare/v0.11.1...v0.12.0) — 2026-11-29

### ⚠ Mudanças incompatíveis

- **agent:** carry the cluster on PostgreSQL, drop the channel and pay the architecture debt (PR [#991](https://github.com/alaorneto/skeleton/pull/991)) — `!` em ee0c0e0: support only the Compose installation in containers; BREAKING CHANGE em ee0c0e0: installations outside the containers are no longer; `!` em 5630a13: drop the channel between agents for the bus in PostgreSQL; BREAKING CHANGE em 5630a13: the agent no longer listens on 9443 nor reads the; `!` em título do PR: carry the cluster on PostgreSQL, drop the channel and pay the architecture debt; label `breaking-change`; Quebra operacional: o agente só roda em containers (sem systemd, backend Compose do host nem agent-install) e deixa de escutar o canal 9443 com TLS mútuo e HMAC; quem opera um cluster precisa retirar as variáveis SKELETON_CLUSTER_URL/DIR/BIND/PORT e quem instalou fora do container precisa migrar. Para apps e derivados não há quebra: os módulos partidos mantêm os nomes públicos pelos caminhos antigos. Em 0.x, sobe o minor.

### Funcionalidades

- Barramento do cluster no PostgreSQL: pedidos, blobs, artefatos e avisos ([#933](https://github.com/alaorneto/skeleton/issues/933)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Cada nó baixa os pacotes e monta o próprio release ([#935](https://github.com/alaorneto/skeleton/issues/935)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Página de nós na plataforma ([#939](https://github.com/alaorneto/skeleton/issues/939)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)

### Melhorias

- Remover a instalação fora do container: systemd, hooks livres e backend Compose do host ([#932](https://github.com/alaorneto/skeleton/issues/932)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Tornar a montagem do release reproduzível entre nós ([#934](https://github.com/alaorneto/skeleton/issues/934)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- O agente de cada nó vem da origem dos pacotes, não do primário ([#936](https://github.com/alaorneto/skeleton/issues/936)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Mostrar o problema de cada nó na atualização do agente e parar a espera quando um nó falha ([#937](https://github.com/alaorneto/skeleton/issues/937)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Remover o canal entre agentes: TLS mútuo, HMAC e certificados ([#938](https://github.com/alaorneto/skeleton/issues/938)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)

### Correções

- Sortear a senha das fixtures sem que ela pareça um email ([#994](https://github.com/alaorneto/skeleton/issues/994)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)

### Manutenção

- Remover ou vincular a issues as 12 exceções de camada ([#927](https://github.com/alaorneto/skeleton/issues/927)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Migrar chamadores internos dos caminhos históricos e expor os nomes privados usados da fachada de pacotes ([#928](https://github.com/alaorneto/skeleton/issues/928)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Decompor módulos grandes quando tocados e avaliar as consolidações propostas ([#929](https://github.com/alaorneto/skeleton/issues/929)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Ampliar a cobertura do `mypy` para `audit`, `tenancy`, `accounts/idp` e `accounts/ldap` ([#930](https://github.com/alaorneto/skeleton/issues/930)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)
- Remover as 4 exceções de camada que exigem registro em ready() ([#976](https://github.com/alaorneto/skeleton/issues/976)) — PR [#991](https://github.com/alaorneto/skeleton/pull/991)

## [0.11.1](https://github.com/alaorneto/skeleton/compare/v0.11.0...v0.11.1) — 2026-11-29

### ⚠ Mudanças incompatíveis

- recover the 0.11 update of installations with flow data (PR [#992](https://github.com/alaorneto/skeleton/pull/992)) — `skeleton/flows/migrations/0009_submission_definition_version.py` alterado em «Migrations do núcleo»

### Correções

- Incrementar a revisão no backfill da sk_flows.0009 ([#987](https://github.com/alaorneto/skeleton/issues/987)) — PR [#992](https://github.com/alaorneto/skeleton/pull/992)
- Confirmar um stop pedido a um serviço já parado no inicializador ([#988](https://github.com/alaorneto/skeleton/issues/988)) — PR [#992](https://github.com/alaorneto/skeleton/pull/992)
- Restaurar o schema sem recriá-lo e com servidor PostgreSQL mais antigo que o cliente ([#989](https://github.com/alaorneto/skeleton/issues/989)) — PR [#992](https://github.com/alaorneto/skeleton/pull/992)
- Rodar os comandos do agente em containers pela mesma escolha de versão do daemon ([#990](https://github.com/alaorneto/skeleton/issues/990)) — PR [#992](https://github.com/alaorneto/skeleton/pull/992)

## [0.11.0](https://github.com/alaorneto/skeleton/compare/v0.10.0...v0.11.0) — 2026-11-29

### ⚠ Mudanças incompatíveis

- **security:** concluir correções P0 da Onda 1 da auditoria (PR [#941](https://github.com/alaorneto/skeleton/pull/941)) — register_consumer passou a exigir o argumento owner_app (com check que recusa consumidor sem dono): apps que registram consumidores de eventos precisam passar o app label. Também traz eventos de cobrança novos e as migrations sk_billing.0012 e skeleton_ledger.0006. Em 0.x a quebra sobe o minor.
- **security:** aplicar correções e endurecimentos da Onda 2 (PR [#968](https://github.com/alaorneto/skeleton/pull/968)) — Endurecimentos com padrão novo que quebram instalações existentes sem mudança do lado delas: envelopes v1 de clientes nativos sem os assinado são recusados (opt-in temporário SKELETON_NATIVE_CLIENTS_ALLOW_V1_ENVELOPE), o Redis do servidor de dados exige TLS, certificados de nó sem node_id precisam ser reemitidos e register_instance_metric recusa prefixos reservados do núcleo. Migrations de guard_version=2 são automáticas. Em 0.x a quebra sobe o minor.

### Funcionalidades

- Oferecer radio cards para escolhas de 2 a 5 opções ([#950](https://github.com/alaorneto/skeleton/issues/950)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Grade de 12 colunas, seções e larguras por tipo nos formulários ([#951](https://github.com/alaorneto/skeleton/issues/951)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Campo de segredo com mostrar/ocultar e autocomplete correto ([#952](https://github.com/alaorneto/skeleton/issues/952)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Busca em listas longas e campos condicionais ([#953](https://github.com/alaorneto/skeleton/issues/953)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)

### Melhorias

- Campo monetário localizado e contador de caracteres ([#954](https://github.com/alaorneto/skeleton/issues/954)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Confirmar toda ação irreversível ([#955](https://github.com/alaorneto/skeleton/issues/955)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Aplicar o guia de formulários à conta, à autenticação e ao setup ([#956](https://github.com/alaorneto/skeleton/issues/956)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Aplicar o guia de formulários à área da organização ([#957](https://github.com/alaorneto/skeleton/issues/957)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Aplicar o guia de formulários à administração da plataforma ([#958](https://github.com/alaorneto/skeleton/issues/958)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Aplicar o guia de formulários à agenda, ao livro contábil, aos fluxos e ao Notes ([#959](https://github.com/alaorneto/skeleton/issues/959)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Decidir e aplicar escopos de token para inbox e comentários ([#875](https://github.com/alaorneto/skeleton/issues/875)) — PR [#981](https://github.com/alaorneto/skeleton/pull/981)
- Criar a recifragem dos keyrings sem comando e não cifrar texto vazio ([#904](https://github.com/alaorneto/skeleton/issues/904)) — PR [#981](https://github.com/alaorneto/skeleton/pull/981)
- Mostrar a leitura de um formulário na mesma grade e seções da edição ([#963](https://github.com/alaorneto/skeleton/issues/963)) — PR [#984](https://github.com/alaorneto/skeleton/pull/984)
- Mostrar o erro do campo com ícone, no lugar do texto de ajuda ([#965](https://github.com/alaorneto/skeleton/issues/965)) — PR [#984](https://github.com/alaorneto/skeleton/pull/984)
- Usar o limite do serviço no motivo da confirmação e devolver o texto após erro ([#966](https://github.com/alaorneto/skeleton/issues/966)) — PR [#984](https://github.com/alaorneto/skeleton/pull/984)
- Aceitar links por campo no resumo de erros de páginas com vários formulários ([#967](https://github.com/alaorneto/skeleton/issues/967)) — PR [#984](https://github.com/alaorneto/skeleton/pull/984)

### Correções

- Escapar o `help_text` dos campos de formulário ([#909](https://github.com/alaorneto/skeleton/issues/909)) — PR [#940](https://github.com/alaorneto/skeleton/pull/940)
- Tratar `ValidationError` sem dicionário nas views e não mudar estado em `GET` ([#910](https://github.com/alaorneto/skeleton/issues/910)) — PR [#940](https://github.com/alaorneto/skeleton/pull/940)
- Registrar todos os chunks do editor em `VENDOR.json` ([#911](https://github.com/alaorneto/skeleton/issues/911)) — PR [#940](https://github.com/alaorneto/skeleton/pull/940)
- Unificar o parsing de `If-Match`, escapar curingas da busca e uniformizar respostas da API de serviços ([#912](https://github.com/alaorneto/skeleton/issues/912)) — PR [#940](https://github.com/alaorneto/skeleton/pull/940)
- Gravar a chave mestra com `fsync`, completar os keyrings do setup e corrigir os pontos de entrada ([#913](https://github.com/alaorneto/skeleton/issues/913)) — PR [#940](https://github.com/alaorneto/skeleton/pull/940)
- Calcular métricas de fluxo fora do scrape e não excluir a API de métricas do tracing ([#914](https://github.com/alaorneto/skeleton/issues/914)) — PR [#940](https://github.com/alaorneto/skeleton/pull/940)
- Aplicar a política de MFA da organização nas rotas agregadas ([#860](https://github.com/alaorneto/skeleton/issues/860)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Impedir que a cota de membros desfaça as desativações do `sync_directory` ([#861](https://github.com/alaorneto/skeleton/issues/861)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Usar o IP real do cliente no rate limit do login LDAP e do convite ([#862](https://github.com/alaorneto/skeleton/issues/862)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Fazer consumidores de eventos respeitarem a ativação e a suspensão da app dona ([#876](https://github.com/alaorneto/skeleton/issues/876)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Calcular o excedente de armazenamento com os itens vigentes no período fechado ([#882](https://github.com/alaorneto/skeleton/issues/882)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Impedir add-on gratuito em assinatura não paga e dois planos-base ativos ([#883](https://github.com/alaorneto/skeleton/issues/883)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Refletir reembolso e chargeback na fatura e no acesso e alertar pagamento duplicado ([#885](https://github.com/alaorneto/skeleton/issues/885)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Evitar cobrança dupla do Asaas em retentativa e endurecer a ingestão de webhooks ([#886](https://github.com/alaorneto/skeleton/issues/886)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Escopar a idempotência do livro contábil por livro e origem e reautorizar o objeto devolvido ([#888](https://github.com/alaorneto/skeleton/issues/888)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Ler membros de ZIP em streaming com teto real antes de verificar a assinatura ([#891](https://github.com/alaorneto/skeleton/issues/891)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Aceitar o modo `window` na retentativa de operação aprovada ([#915](https://github.com/alaorneto/skeleton/issues/915)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Religar serviços que caem sob `--wait-for-agent` no cluster ([#916](https://github.com/alaorneto/skeleton/issues/916)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Endurecer a troca de tokens e a revogação do provedor OIDC ([#859](https://github.com/alaorneto/skeleton/issues/859)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Corrigir a ordem de locks na desativação de pessoas e a atomicidade do `bootstrap_identity` ([#863](https://github.com/alaorneto/skeleton/issues/863)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Corrigir o convite do portal no host da organização e o `ALLOWED_HOSTS` em tupla ([#865](https://github.com/alaorneto/skeleton/issues/865)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Restringir a API servida no host de organização e conferir o site no portal ([#866](https://github.com/alaorneto/skeleton/issues/866)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Escopar por organização a detecção de ex-membro e não desfazer a confirmação de email por cota ([#867](https://github.com/alaorneto/skeleton/issues/867)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Ler `SKELETON_PUBLIC_URL` no link de pedido de ingresso ([#868](https://github.com/alaorneto/skeleton/issues/868)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Fechar corridas de cadastro, travas gerenciadas e verificação de domínio ([#869](https://github.com/alaorneto/skeleton/issues/869)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Exigir administrador ativo ao reativar organização e recusar `system_context` dentro de contexto externo ([#870](https://github.com/alaorneto/skeleton/issues/870)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Corrigir o 500 no rate limit de `/api/v1/me/join-requests/` ([#871](https://github.com/alaorneto/skeleton/issues/871)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Exigir `restore` e links vivos na auditoria de tabelas derivadas ([#872](https://github.com/alaorneto/skeleton/issues/872)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Corrigir a coerção do gateway e endurecer `require_access_management`, `users_who_can_read` e `check_limit` ([#873](https://github.com/alaorneto/skeleton/issues/873)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Exigir `platform.billing:read` nos filtros de cobrança e reordenar o middleware de tokens ([#874](https://github.com/alaorneto/skeleton/issues/874)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Respeitar a configuração e a autorização no digest e validar o destino do `open_url` ([#877](https://github.com/alaorneto/skeleton/issues/877)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Impedir filho vivo sob pai excluído na corrida entre `delete()` e `save()` ([#878](https://github.com/alaorneto/skeleton/issues/878)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Restringir `RecordQuerySet.update` às linhas validadas e corrigir atalhos de `save()` e `seal_record` ([#879](https://github.com/alaorneto/skeleton/issues/879)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Tornar `created_at`/`created_by` imutáveis no guard e gerar a PK da auditoria com `gen_random_uuid()` ([#880](https://github.com/alaorneto/skeleton/issues/880)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Eliminar a inversão de locks na criação do contador de sequência ([#881](https://github.com/alaorneto/skeleton/issues/881)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Limitar cada voucher aos produtos elegíveis no desconto acumulado ([#884](https://github.com/alaorneto/skeleton/issues/884)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Remover `float` das conversões monetárias e validar `return_url` e o dono do medidor ([#887](https://github.com/alaorneto/skeleton/issues/887)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Bloquear estorno direto de lançamentos de título, limitar a chave composta e usar a moeda do livro do título ([#889](https://github.com/alaorneto/skeleton/issues/889)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Corrigir os 500 da agenda (nome com quebra de linha, `BYSETPOS`, datas extremas) e a janela de eventos de dia inteiro ([#890](https://github.com/alaorneto/skeleton/issues/890)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Corrigir falsos negativos e lacunas de verificação de wheels, locks, núcleo instalado e fontes ([#892](https://github.com/alaorneto/skeleton/issues/892)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Fechar lacunas da análise estática da fronteira de importação ([#893](https://github.com/alaorneto/skeleton/issues/893)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Fazer E027, E032 e E013 enxergarem tabelas de tenant, campos pessoais do núcleo e rotas de portal ([#894](https://github.com/alaorneto/skeleton/issues/894)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Gravar a versão como texto no CI gerado por `skeleton_startapp --standalone` ([#895](https://github.com/alaorneto/skeleton/issues/895)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Assinar o sistema operacional do feed de clientes nativos e tirar os downloads da transação ([#896](https://github.com/alaorneto/skeleton/issues/896)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Normalizar quebras de linha no validador CSS e endurecer SVG e o cache de `/brand/` ([#897](https://github.com/alaorneto/skeleton/issues/897)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Propagar `JobTimeout` e isolar falhas por organização no scheduler ([#898](https://github.com/alaorneto/skeleton/issues/898)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Retentar timeout de DNS, tentar os demais endereços validados e limpar o cliente de saída ([#899](https://github.com/alaorneto/skeleton/issues/899)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Zerar as falhas consecutivas ao reativar um webhook ([#900](https://github.com/alaorneto/skeleton/issues/900)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Manter o envio de push dentro do prazo do job ([#901](https://github.com/alaorneto/skeleton/issues/901)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Finalizar a transferência CSV em erro de formato e reautorizar o relatório ([#905](https://github.com/alaorneto/skeleton/issues/905)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Corrigir 500 e migração de instâncias nos fluxos e apagar dados pessoais pela versão da submissão ([#906](https://github.com/alaorneto/skeleton/issues/906)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Refletir desativação de organização nos insights e isolar coletores de apps ([#908](https://github.com/alaorneto/skeleton/issues/908)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Tornar o `Coordinator` seguro entre threads e conferir linhas afetadas e liderança nas esperas ([#917](https://github.com/alaorneto/skeleton/issues/917)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Passar reinício, rollback e atualização do agente pelo lock e reiniciar mesmo com cliente desconectado ([#918](https://github.com/alaorneto/skeleton/issues/918)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Recusar symlink na raiz do release e vincular o nó ao certificado no canal do cluster ([#919](https://github.com/alaorneto/skeleton/issues/919)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Tornar o bootstrap recuperável depois de crash e a restauração atômica ([#920](https://github.com/alaorneto/skeleton/issues/920)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Exigir TLS no Redis do servidor de dados e endurecer a configuração do PgBouncer ([#922](https://github.com/alaorneto/skeleton/issues/922)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Revogar `TEMP`/`CONNECT` de `PUBLIC` e dar timeouts à role do agente em `bootstrap.sql` ([#923](https://github.com/alaorneto/skeleton/issues/923)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Confirmar a remoção de e-mail da conta e traduzir os rótulos de gestão de acesso ([#945](https://github.com/alaorneto/skeleton/issues/945)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Agrupar opções múltiplas e radios em fieldset e remover o "(opcional)" duplicado ([#946](https://github.com/alaorneto/skeleton/issues/946)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Não perder dados nem dar erro 500 nos formulários de cobrança ([#947](https://github.com/alaorneto/skeleton/issues/947)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Escolher papel, grupo e tabela sem digitar UUID nos recursos de acesso ([#948](https://github.com/alaorneto/skeleton/issues/948)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Não descartar em silêncio os campos de outra ação nas tarefas de fluxo ([#949](https://github.com/alaorneto/skeleton/issues/949)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)
- Limpar papéis de plataforma e flags de staff ao anonimizar uma pessoa ([#864](https://github.com/alaorneto/skeleton/issues/864)) — PR [#981](https://github.com/alaorneto/skeleton/pull/981)
- Paginar o fan-out por cursor e impedir notificação duplicada por pessoa ([#902](https://github.com/alaorneto/skeleton/issues/902)) — PR [#981](https://github.com/alaorneto/skeleton/pull/981)
- Parar o HEAD eterno do `files.purge`, tirar o lock do stream do antivírus e endurecer a configuração de armazenamento ([#903](https://github.com/alaorneto/skeleton/issues/903)) — PR [#981](https://github.com/alaorneto/skeleton/pull/981)
- Calcular as pessoas mencionáveis em lote, sem contas de serviço ([#907](https://github.com/alaorneto/skeleton/issues/907)) — PR [#981](https://github.com/alaorneto/skeleton/pull/981)
- Usar prazos curtos nas chamadas do processo web ao agente ([#921](https://github.com/alaorneto/skeleton/issues/921)) — PR [#981](https://github.com/alaorneto/skeleton/pull/981)
- Aplicar configuration_valid na efetividade de apps da inspeção de organização ([#980](https://github.com/alaorneto/skeleton/issues/980)) — PR [#984](https://github.com/alaorneto/skeleton/pull/984)

### Documentação

- Revisar clareza, fluidez e coerência de toda a documentação Markdown ([#942](https://github.com/alaorneto/skeleton/issues/942)) — PR [#943](https://github.com/alaorneto/skeleton/pull/943)
- Documentar as regras de formulário em docs/ui-design.md ([#960](https://github.com/alaorneto/skeleton/issues/960)) — PR [#975](https://github.com/alaorneto/skeleton/pull/975)

### Manutenção

- Validar a tag antes do checkout em `release-artifacts.yml` e instalar ferramentas do CI com hashes ([#925](https://github.com/alaorneto/skeleton/issues/925)) — PR [#941](https://github.com/alaorneto/skeleton/pull/941)
- Fixar imagens por digest e completar a política de reinício das units systemd ([#924](https://github.com/alaorneto/skeleton/issues/924)) — PR [#968](https://github.com/alaorneto/skeleton/pull/968)
- Endurecer os workflows gerados pelo `dev-workflow` no repositório do skill e atualizar a cópia ([#926](https://github.com/alaorneto/skeleton/issues/926)) — PR [#983](https://github.com/alaorneto/skeleton/pull/983)
- Eliminar as cópias de regras do ciclo de vida de apps em skeleton/system ([#977](https://github.com/alaorneto/skeleton/issues/977)) — PR [#984](https://github.com/alaorneto/skeleton/pull/984)
- Extrair o cache por processo com stale e fallback fechado ([#978](https://github.com/alaorneto/skeleton/issues/978)) — PR [#984](https://github.com/alaorneto/skeleton/pull/984)
- Unificar as regras de URL repetidas (links, referer e pré-checagem de host) ([#979](https://github.com/alaorneto/skeleton/issues/979)) — PR [#984](https://github.com/alaorneto/skeleton/pull/984)

## [0.10.0](https://github.com/alaorneto/skeleton/compare/v0.9.0...v0.10.0) — 2026-11-24

### Funcionalidades

- Permitir que uma app registre estados e marcadores com tom ([#833](https://github.com/alaorneto/skeleton/issues/833)) — PR [#839](https://github.com/alaorneto/skeleton/pull/839)
- Dar a cada app o próprio ícone e a marcação de atual no menu lateral ([#842](https://github.com/alaorneto/skeleton/issues/842)) — PR [#844](https://github.com/alaorneto/skeleton/pull/844)

### Melhorias

- Abrir os detalhes da auditoria num painel abaixo da linha ([#834](https://github.com/alaorneto/skeleton/issues/834)) — PR [#836](https://github.com/alaorneto/skeleton/pull/836)
- Encurtar os itens de menu de atualização para "Atualizações" ([#838](https://github.com/alaorneto/skeleton/issues/838)) — PR [#840](https://github.com/alaorneto/skeleton/pull/840)
- Compactar a pílula de atividade do cabeçalho em ícones e contagem fixa ([#843](https://github.com/alaorneto/skeleton/issues/843)) — PR [#844](https://github.com/alaorneto/skeleton/pull/844)

### Correções

- Alinhar o valor e mostrar o badge na última coluna das chaves somente leitura da instância ([#835](https://github.com/alaorneto/skeleton/issues/835)) — PR [#837](https://github.com/alaorneto/skeleton/pull/837)

### Manutenção

- Usar o widget markdown no corpo do exemplo notes ([#830](https://github.com/alaorneto/skeleton/issues/830)) — PR [#841](https://github.com/alaorneto/skeleton/pull/841)

## [0.9.0](https://github.com/alaorneto/skeleton/compare/v0.8.0...v0.9.0) — 2026-11-24

### Funcionalidades

- Renderizar Markdown com dialeto fechado no servidor ([#824](https://github.com/alaorneto/skeleton/issues/824)) — PR [#831](https://github.com/alaorneto/skeleton/pull/831)
- Criar o editor Markdown com modo visual e modo Markdown ([#825](https://github.com/alaorneto/skeleton/issues/825)) — PR [#831](https://github.com/alaorneto/skeleton/pull/831)
- Adicionar o widget markdown à interface declarativa ([#826](https://github.com/alaorneto/skeleton/issues/826)) — PR [#831](https://github.com/alaorneto/skeleton/pull/831)

### Melhorias

- Trocar o número por um ponto de atenção nos avisos da plataforma ([#815](https://github.com/alaorneto/skeleton/issues/815)) — PR [#828](https://github.com/alaorneto/skeleton/pull/828)
- Unir Notificações e Tarefas numa pílula dividida no cabeçalho ([#816](https://github.com/alaorneto/skeleton/issues/816)) — PR [#828](https://github.com/alaorneto/skeleton/pull/828)
- Mostrar processamento animado nas ações demoradas ([#817](https://github.com/alaorneto/skeleton/issues/817)) — PR [#828](https://github.com/alaorneto/skeleton/pull/828)
- Confirmar operações sensíveis com o MFA em vez da senha ([#818](https://github.com/alaorneto/skeleton/issues/818)) — PR [#828](https://github.com/alaorneto/skeleton/pull/828)
- Separar a atualização da plataforma da atualização de aplicativos ([#822](https://github.com/alaorneto/skeleton/issues/822)) — PR [#829](https://github.com/alaorneto/skeleton/pull/829)
- Clarear o fluxo de um plano de atualização: escolher, conferir, aprovar e acompanhar ([#823](https://github.com/alaorneto/skeleton/issues/823)) — PR [#829](https://github.com/alaorneto/skeleton/pull/829)

### Correções

- Descartar, substituir e vencer as prévias de plano de atualização ([#821](https://github.com/alaorneto/skeleton/issues/821)) — PR [#829](https://github.com/alaorneto/skeleton/pull/829)

## [0.8.0](https://github.com/alaorneto/skeleton/compare/v0.7.0...v0.8.0) — 2026-11-24

### Funcionalidades

- Permitir trocar o identificador da organização, com verificação de conflito durante a digitação ([#765](https://github.com/alaorneto/skeleton/issues/765)) — PR [#801](https://github.com/alaorneto/skeleton/pull/801)
- Incluir marcadores de quem recebe, gerais e de datas nos textos de aviso ([#806](https://github.com/alaorneto/skeleton/issues/806)) — PR [#809](https://github.com/alaorneto/skeleton/pull/809)

### Melhorias

- Reorganizar os grupos do menu da administração da plataforma ([#799](https://github.com/alaorneto/skeleton/issues/799)) — PR [#800](https://github.com/alaorneto/skeleton/pull/800)
- Fazer as telas usarem toda a largura do grid ([#803](https://github.com/alaorneto/skeleton/issues/803)) — PR [#805](https://github.com/alaorneto/skeleton/pull/805)
- Unificar os cards de aplicativos e bibliotecas na plataforma ([#807](https://github.com/alaorneto/skeleton/issues/807)) — PR [#810](https://github.com/alaorneto/skeleton/pull/810)
- Atualizar o agente ao preparar o passo do núcleo e seguir sozinho para o plano ([#773](https://github.com/alaorneto/skeleton/issues/773)) — PR [#802](https://github.com/alaorneto/skeleton/pull/802)
- Atualização manual do agente com o comando exato da migração para agent_root ([#775](https://github.com/alaorneto/skeleton/issues/775)) — PR [#802](https://github.com/alaorneto/skeleton/pull/802)

### Correções

- Igualar a altura dos cartões de link numa grade ([#804](https://github.com/alaorneto/skeleton/issues/804)) — PR [#800](https://github.com/alaorneto/skeleton/pull/800)

### Manutenção

- Tornar estável o teste do erro na própria linha da configuração da instância ([#808](https://github.com/alaorneto/skeleton/issues/808)) — PR [#811](https://github.com/alaorneto/skeleton/pull/811)
- Tornar determinística a asserção de test_pages dos locais de armazenamento ([#812](https://github.com/alaorneto/skeleton/issues/812)) — PR [#813](https://github.com/alaorneto/skeleton/pull/813)

## [0.7.0](https://github.com/alaorneto/skeleton/compare/v0.6.0...v0.7.0) — 2026-11-24

### ⚠ Mudanças incompatíveis

- **notifications:** notificações por contexto — plataforma, organização e apps (PR [#796](https://github.com/alaorneto/skeleton/pull/796)) — label `breaking-change`; Notificações por contexto (plataforma, organização, app), textos editáveis pela plataforma e pela organização, caixa, alertas e comunicados da plataforma; quebra pequena: o argumento NotificationType(templates=...), que nunca era lido, foi removido, e quem o passava recebe TypeError.

### Funcionalidades

- Auto-atualização do agente nos containers ([#772](https://github.com/alaorneto/skeleton/issues/772)) — PR [#781](https://github.com/alaorneto/skeleton/pull/781)
- Classificar a agenda e o livro contábil como bibliotecas first-party com estado derivado ([#792](https://github.com/alaorneto/skeleton/issues/792)) — PR [#797](https://github.com/alaorneto/skeleton/pull/797)
- Instalar sozinhas as bibliotecas first-party exigidas pelas apps ([#793](https://github.com/alaorneto/skeleton/issues/793)) — PR [#797](https://github.com/alaorneto/skeleton/pull/797)
- Tipos de notificação com contexto, campos e texto de fábrica validado ([#782](https://github.com/alaorneto/skeleton/issues/782)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)
- Texto das notificações renderizado no envio e gravado por pessoa ([#783](https://github.com/alaorneto/skeleton/issues/783)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)
- Notificações configuradas pela plataforma: ligar, canais padrão e textos da instância ([#784](https://github.com/alaorneto/skeleton/issues/784)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)
- Notificações configuradas pela organização: ligar, desligar e editar textos ([#785](https://github.com/alaorneto/skeleton/issues/785)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)
- Avisos padrão da organização: membro entrou e membro saiu ([#786](https://github.com/alaorneto/skeleton/issues/786)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)
- Caixa de avisos da plataforma para os seus administradores ([#787](https://github.com/alaorneto/skeleton/issues/787)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)
- Alertas automáticos da plataforma: jobs, fila, atualizações, eliminação e organizações suspensas ([#788](https://github.com/alaorneto/skeleton/issues/788)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)
- Comunicados da plataforma aos administradores das organizações ([#789](https://github.com/alaorneto/skeleton/issues/789)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)

### Melhorias

- Vocabulário visual semântico: estado, marcador, identificador e valor ([#767](https://github.com/alaorneto/skeleton/issues/767)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Ícones por conceito, sem repetição entre conceitos ([#768](https://github.com/alaorneto/skeleton/issues/768)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Ações pela intenção: cor, zona de perigo e confirmação das ações irreversíveis ([#769](https://github.com/alaorneto/skeleton/issues/769)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Retorno ao usuário unificado: alertas, erros de formulário e estados vazios ([#776](https://github.com/alaorneto/skeleton/issues/776)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Tabelas e listas: regras aplicadas em todas as telas e linhas empilhadas no celular ([#777](https://github.com/alaorneto/skeleton/issues/777)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Preferências de notificação legíveis em qualquer largura ([#778](https://github.com/alaorneto/skeleton/issues/778)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Configuração da instância agrupada, pesquisável e editável pelo tipo ([#779](https://github.com/alaorneto/skeleton/issues/779)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Textos e composição das telas na linguagem de quem usa ([#780](https://github.com/alaorneto/skeleton/issues/780)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Preferências da pessoa só com os avisos disponíveis, agrupadas por contexto ([#790](https://github.com/alaorneto/skeleton/issues/790)) — PR [#796](https://github.com/alaorneto/skeleton/pull/796)

### Correções

- Revogar ou remover acesso mostra "Salvar" primário sem aviso ([#771](https://github.com/alaorneto/skeleton/issues/771)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)
- Classes CSS passam pelo gettext em templates do núcleo ([#774](https://github.com/alaorneto/skeleton/issues/774)) — PR [#795](https://github.com/alaorneto/skeleton/pull/795)

### Manutenção

- Suíte local: migrar uma vez por execução e ajustar o servidor de teste ([#756](https://github.com/alaorneto/skeleton/issues/756)) — PR [#761](https://github.com/alaorneto/skeleton/pull/761)
- CI: fatias da suíte equilibradas pelo custo e uma migração por job ([#757](https://github.com/alaorneto/skeleton/issues/757)) — PR [#761](https://github.com/alaorneto/skeleton/pull/761)
- Suíte: reaproveitar o schema entre testes e desfazer só as linhas gravadas ([#760](https://github.com/alaorneto/skeleton/issues/760)) — PR [#761](https://github.com/alaorneto/skeleton/pull/761)

## [0.6.0](https://github.com/alaorneto/skeleton/compare/v0.5.1...v0.6.0) — 2026-11-23

### ⚠ Mudanças incompatíveis

- **accounts:** exigir MFA do administrador da plataforma e por política configurável (PR [#755](https://github.com/alaorneto/skeleton/pull/755)) — label `breaking-change`; MFA obrigatório para o administrador da plataforma em produção (sem como desligar), SKELETON_REQUIRE_MFA e política de MFA por organização; na pendência só as páginas de MFA respondem. Quebra: o E009 passa a exigir MFAEnrollmentMiddleware depois do tenant (projeto que sobrescreve MIDDLEWARE sem ele deixa de passar nos checks) e quem tem MFA exigido e não cadastrado perde acesso às demais páginas até cadastrar. Em 0.x sobe o minor.

### Funcionalidades

- Motor de limites da organização no núcleo, independente da cobrança ([#695](https://github.com/alaorneto/skeleton/issues/695)) — PR [#719](https://github.com/alaorneto/skeleton/pull/719)
- Acréscimo de limites por app, definido pela plataforma ([#696](https://github.com/alaorneto/skeleton/issues/696)) — PR [#751](https://github.com/alaorneto/skeleton/pull/751)
- Ajuste do limite de uma organização pela plataforma ([#697](https://github.com/alaorneto/skeleton/issues/697)) — PR [#751](https://github.com/alaorneto/skeleton/pull/751)
- Uso e limite de membros visíveis, e convites que reservam vaga ([#698](https://github.com/alaorneto/skeleton/issues/698)) — PR [#751](https://github.com/alaorneto/skeleton/pull/751)
- Atribuir e retirar apps de uma organização pela plataforma ([#699](https://github.com/alaorneto/skeleton/issues/699)) — PR [#751](https://github.com/alaorneto/skeleton/pull/751)
- Travas de configuração da organização pela plataforma ([#701](https://github.com/alaorneto/skeleton/issues/701)) — PR [#752](https://github.com/alaorneto/skeleton/pull/752)
- Campos de configuração de app geridos só pela plataforma ([#702](https://github.com/alaorneto/skeleton/issues/702)) — PR [#752](https://github.com/alaorneto/skeleton/pull/752)
- Política de configurações das organizações novas ([#703](https://github.com/alaorneto/skeleton/issues/703)) — PR [#752](https://github.com/alaorneto/skeleton/pull/752)
- Catálogo de locais de armazenamento da plataforma ([#704](https://github.com/alaorneto/skeleton/issues/704)) — PR [#752](https://github.com/alaorneto/skeleton/pull/752)
- Armazenamento de arquivos por organização ([#705](https://github.com/alaorneto/skeleton/issues/705)) — PR [#752](https://github.com/alaorneto/skeleton/pull/752)
- Local de armazenamento escolhido na criação da organização ([#706](https://github.com/alaorneto/skeleton/issues/706)) — PR [#752](https://github.com/alaorneto/skeleton/pull/752)
- Identidade estável da instância ([#708](https://github.com/alaorneto/skeleton/issues/708)) — PR [#759](https://github.com/alaorneto/skeleton/pull/759)
- Clientes de API da plataforma e tokens de plataforma ([#709](https://github.com/alaorneto/skeleton/issues/709)) — PR [#759](https://github.com/alaorneto/skeleton/pull/759)
- Resumo por organização e métricas diárias da instância ([#710](https://github.com/alaorneto/skeleton/issues/710)) — PR [#759](https://github.com/alaorneto/skeleton/pull/759)
- API de gestão da instância em /api/v1/platform/ ([#711](https://github.com/alaorneto/skeleton/issues/711)) — PR [#759](https://github.com/alaorneto/skeleton/pull/759)
- Conexões com instâncias remotas para a instância central ([#712](https://github.com/alaorneto/skeleton/issues/712)) — PR [#759](https://github.com/alaorneto/skeleton/pull/759)
- Pacotes de apps como níveis do produto ([#714](https://github.com/alaorneto/skeleton/issues/714)) — PR [#754](https://github.com/alaorneto/skeleton/pull/754)
- Cadastro de organização pelo cliente ([#715](https://github.com/alaorneto/skeleton/issues/715)) — PR [#754](https://github.com/alaorneto/skeleton/pull/754)
- Permitir que um serviço de app no portal numere, publique evento e escreva no calendário que ela gerencia ([#741](https://github.com/alaorneto/skeleton/issues/741)) — PR [#763](https://github.com/alaorneto/skeleton/pull/763)
- Redefinir o MFA de uma identidade pela plataforma e por comando de emergência ([#736](https://github.com/alaorneto/skeleton/issues/736)) — PR [#762](https://github.com/alaorneto/skeleton/pull/762)
- Exigir MFA do administrador da plataforma e tornar a exigência configurável na plataforma e por organização ([#740](https://github.com/alaorneto/skeleton/issues/740)) — PR [#755](https://github.com/alaorneto/skeleton/pull/755)

### Melhorias

- Mostrar no setup só a seção de anexos da opção escolhida ([#729](https://github.com/alaorneto/skeleton/issues/729)) — PR [#730](https://github.com/alaorneto/skeleton/pull/730)
- Setup: cada etapa confere valores e conexões antes de gravar e avançar ([#732](https://github.com/alaorneto/skeleton/issues/732)) — PR [#733](https://github.com/alaorneto/skeleton/pull/733)
- Mostrar uma engrenagem no botão de configuração da organização ([#742](https://github.com/alaorneto/skeleton/issues/742)) — PR [#744](https://github.com/alaorneto/skeleton/pull/744)

### Correções

- Setup sem lista de etapas espreme o cartão numa coluna de 15rem ([#727](https://github.com/alaorneto/skeleton/issues/727)) — PR [#728](https://github.com/alaorneto/skeleton/pull/728)
- Testar a conexão com o Redis no setup antes de gravar o cache ([#731](https://github.com/alaorneto/skeleton/issues/731)) — PR [#733](https://github.com/alaorneto/skeleton/pull/733)
- Concluir a página de códigos de recuperação depois de ativar o MFA ([#734](https://github.com/alaorneto/skeleton/issues/734)) — PR [#735](https://github.com/alaorneto/skeleton/pull/735)
- O setup sugere a pasta dos anexos dentro do release do agente ([#737](https://github.com/alaorneto/skeleton/issues/737)) — PR [#738](https://github.com/alaorneto/skeleton/pull/738)
- Cabeçalho de página: bloco do título não ocupa a largura disponível ([#745](https://github.com/alaorneto/skeleton/issues/745)) — PR [#746](https://github.com/alaorneto/skeleton/pull/746)
- Tirar o preload da fonte e documentar scripts injetados pelo proxy na CSP ([#743](https://github.com/alaorneto/skeleton/issues/743)) — PR [#747](https://github.com/alaorneto/skeleton/pull/747)
- Aviso de atualização continua oferecendo a versão já instalada depois de atualizar o núcleo ([#739](https://github.com/alaorneto/skeleton/issues/739)) — PR [#748](https://github.com/alaorneto/skeleton/pull/748)
- Configurações da organização: aviso de endereço próprio indisponível fica colado aos botões do formulário ([#749](https://github.com/alaorneto/skeleton/issues/749)) — PR [#750](https://github.com/alaorneto/skeleton/pull/750)

### Documentação

- Guia: montar uma instância de produto ([#716](https://github.com/alaorneto/skeleton/issues/716)) — PR [#754](https://github.com/alaorneto/skeleton/pull/754)

### Manutenção

- O sandbox constrói a partir da última release publicada, não da main ([#724](https://github.com/alaorneto/skeleton/issues/724)) — PR [#725](https://github.com/alaorneto/skeleton/pull/725)

## [0.5.1](https://github.com/alaorneto/skeleton/compare/v0.5.0...v0.5.1) — 2026-11-23

### Correções

- A imagem do agente não traz a chave pública do publicador oficial ([#720](https://github.com/alaorneto/skeleton/issues/720)) — PR [#723](https://github.com/alaorneto/skeleton/pull/723)

### Documentação

- Plano de backup e recuperação de desastre do sandbox e da produção ([#717](https://github.com/alaorneto/skeleton/issues/717)) — PR [#718](https://github.com/alaorneto/skeleton/pull/718)

### Manutenção

- Falhar rápido quando o apt-get trava no runner do CI ([#721](https://github.com/alaorneto/skeleton/issues/721)) — PR [#722](https://github.com/alaorneto/skeleton/pull/722)

## [0.5.0](https://github.com/alaorneto/skeleton/compare/v0.4.0...v0.5.0) — 2026-11-23

### ⚠ Mudanças incompatíveis

- alta disponibilidade do núcleo (epic #687) (PR [#688](https://github.com/alaorneto/skeleton/pull/688)) — `!` em f2bb304: remover a manutenção administrativa da aplicação; BREAKING CHANGE em f2bb304: /platform/maintenance/ e manage.py maintenance não; `!` em 86acf42: compose.yaml de produção como nó de app de uma instância em HA; BREAKING CHANGE em 86acf42: o compose.yaml não sobe mais PostgreSQL nem Redis.; `!` em título do PR: alta disponibilidade do núcleo (epic #687); label `breaking-change`; Alta disponibilidade: a manutenção administrativa sai da aplicação (tela /platform/maintenance/ e manage.py maintenance removidos) e o compose.yaml de produção vira um nó de app de cluster, sem PostgreSQL nem Redis; o resto (modo cluster, prefixo do cache, failover e pooler, agentes primário e seguidores, servidor de dados, backup externo) é opt-in.

### Funcionalidades

- Modo cluster da instância: configuração imutável vinda do ambiente ([#673](https://github.com/alaorneto/skeleton/issues/673)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Coordenação do agente no PostgreSQL: nós, primário por trava e época ([#678](https://github.com/alaorneto/skeleton/issues/678)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Servidor de dados por instância fora do nó de app e check de isolamento do cluster ([#679](https://github.com/alaorneto/skeleton/issues/679)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Canal entre agentes: artefatos por digest e pedidos encaminhados ao primário ([#680](https://github.com/alaorneto/skeleton/issues/680)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Seguidores trocam o release local nas fases do primário ([#681](https://github.com/alaorneto/skeleton/issues/681)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Atualização nó a nó sem migration e reinício em rolagem ([#682](https://github.com/alaorneto/skeleton/issues/682)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Backup externo (PITR) nas atualizações ([#683](https://github.com/alaorneto/skeleton/issues/683)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- compose.yaml de produção para HA e job de CI da stack com servidor de dados ([#685](https://github.com/alaorneto/skeleton/issues/685)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- O primário coordena a versão dos agentes do cluster ([#689](https://github.com/alaorneto/skeleton/issues/689)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)

### Melhorias

- Remover a manutenção administrativa da aplicação ([#674](https://github.com/alaorneto/skeleton/issues/674)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Cache Redis isolado por instância e prontidão que não tira o site do ar sem cache ([#675](https://github.com/alaorneto/skeleton/issues/675)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- PostgreSQL com failover e pooler: DSN com vários hosts e modo PgBouncer ([#676](https://github.com/alaorneto/skeleton/issues/676)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Apagar as sessões expiradas num job periódico ([#677](https://github.com/alaorneto/skeleton/issues/677)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- /platform/updates/ em qualquer réplica, com o primário e o estado dos nós ([#684](https://github.com/alaorneto/skeleton/issues/684)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)
- Fonte padrão do sistema: IBM Plex Sans ([#690](https://github.com/alaorneto/skeleton/issues/690)) — PR [#691](https://github.com/alaorneto/skeleton/pull/691)

### Documentação

- Guia de alta disponibilidade ([#686](https://github.com/alaorneto/skeleton/issues/686)) — PR [#688](https://github.com/alaorneto/skeleton/pull/688)

## [0.4.0](https://github.com/alaorneto/skeleton/compare/v0.3.1...v0.4.0) — 2026-11-22

### Funcionalidades

- Renderizar o modo claro ou escuro escolhido, além do modo do sistema ([#665](https://github.com/alaorneto/skeleton/issues/665)) — PR [#668](https://github.com/alaorneto/skeleton/pull/668)
- Guardar no perfil a escolha de tema e oferecer o seletor em /profile/ e no menu do usuário ([#666](https://github.com/alaorneto/skeleton/issues/666)) — PR [#668](https://github.com/alaorneto/skeleton/pull/668)
- Controlar web, worker e agendador em containers sem socket Docker ([#651](https://github.com/alaorneto/skeleton/issues/651)) — PR [#664](https://github.com/alaorneto/skeleton/pull/664)
- Instalar o core pelo agente a partir de um pacote de release assinado na primeira partida ([#652](https://github.com/alaorneto/skeleton/issues/652)) — PR [#664](https://github.com/alaorneto/skeleton/pull/664)
- Escolher a versão-alvo do core em /platform/updates/ e conduzir os passos ([#653](https://github.com/alaorneto/skeleton/issues/653)) — PR [#664](https://github.com/alaorneto/skeleton/pull/664)
- Subir o agente em todo Compose e ligar todas as funcionalidades no sandbox ([#654](https://github.com/alaorneto/skeleton/issues/654)) — PR [#664](https://github.com/alaorneto/skeleton/pull/664)
- Link de assinatura por calendário, revogável e com a autorização relida a cada pedido ([#669](https://github.com/alaorneto/skeleton/issues/669)) — PR [#671](https://github.com/alaorneto/skeleton/pull/671)
- Tela de calendários compartilhados, calendário gerenciado por app e calendar_links no CalendarService ([#670](https://github.com/alaorneto/skeleton/issues/670)) — PR [#671](https://github.com/alaorneto/skeleton/pull/671)

### Documentação

- Documentar o agente como parte obrigatória de todo deployment ([#655](https://github.com/alaorneto/skeleton/issues/655)) — PR [#664](https://github.com/alaorneto/skeleton/pull/664)

### Manutenção

- Versionar a chave pública do publicador oficial e usar o repositório oficial como fonte padrão ([#656](https://github.com/alaorneto/skeleton/issues/656)) — PR [#664](https://github.com/alaorneto/skeleton/pull/664)
- **deps:** bump keycloak/keycloak from 26.8.2-2 to 26.8.2-3 (PR [#660](https://github.com/alaorneto/skeleton/pull/660))
- **deps:** bump astral-sh/setup-uv from 10.3.3 to 10.4.0 (PR [#659](https://github.com/alaorneto/skeleton/pull/659))
- **deps:** bump actions/create-github-app-token from 3.3.0 to 3.4.0 (PR [#662](https://github.com/alaorneto/skeleton/pull/662))

## [0.3.1](https://github.com/alaorneto/skeleton/compare/v0.3.0...v0.3.1) — 2026-11-22

### Correções

- Recusar a faixa de origem vazia do core e corrigir o earliest_source da receita de release ([#650](https://github.com/alaorneto/skeleton/issues/650)) — PR [#657](https://github.com/alaorneto/skeleton/pull/657)

### Documentação

- Revisar a documentação e remover as versões de desenvolvimento anteriores à v0.1.0 ([#658](https://github.com/alaorneto/skeleton/issues/658)) — PR [#657](https://github.com/alaorneto/skeleton/pull/657)

## [0.3.0](https://github.com/alaorneto/skeleton/compare/v0.2.0...v0.3.0) — 2026-11-21

### Funcionalidades

- Validar logos SVG de pacotes de tema ([#632](https://github.com/alaorneto/skeleton/issues/632)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Definir o formato do pacote de tema e o leitor que o valida ([#633](https://github.com/alaorneto/skeleton/issues/633)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Validar e montar um pacote de tema pelo console (comandos de autor) ([#634](https://github.com/alaorneto/skeleton/issues/634)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Instalar, atualizar e remover pacotes de tema (modelo e serviços) ([#635](https://github.com/alaorneto/skeleton/issues/635)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Aplicar nome, rodapé, imagens e fontes do tema ativo ([#636](https://github.com/alaorneto/skeleton/issues/636)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Enviar, atualizar e remover pacotes de tema em `/platform/appearance/` e pelo console ([#637](https://github.com/alaorneto/skeleton/issues/637)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Exportar um tema da instância como pacote ([#638](https://github.com/alaorneto/skeleton/issues/638)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Publicar o manifesto PWA e o favicon da instância no domínio principal ([#639](https://github.com/alaorneto/skeleton/issues/639)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Avisar quando o projeto sobrescreve um template do shell do núcleo (W045) ([#640](https://github.com/alaorneto/skeleton/issues/640)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)
- Declarar temas da instância no manifesto da app e validá-los no build e na carga ([#642](https://github.com/alaorneto/skeleton/issues/642)) — PR [#647](https://github.com/alaorneto/skeleton/pull/647)
- Disponibilizar e ativar os temas das apps instaladas ([#643](https://github.com/alaorneto/skeleton/issues/643)) — PR [#647](https://github.com/alaorneto/skeleton/pull/647)
- Mostrar a origem dos temas de apps e avisar na desinstalação ([#644](https://github.com/alaorneto/skeleton/issues/644)) — PR [#647](https://github.com/alaorneto/skeleton/pull/647)
- Exemplo, scaffold, kit de testes e documentação do tema trazido por app ([#645](https://github.com/alaorneto/skeleton/issues/645)) — PR [#647](https://github.com/alaorneto/skeleton/pull/647)

### Melhorias

- Separar a checagem do CSS personalizado do Django e indicar a linha do erro ([#631](https://github.com/alaorneto/skeleton/issues/631)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)

### Documentação

- Documentar como criar e publicar um tema, com skill para agentes ([#641](https://github.com/alaorneto/skeleton/issues/641)) — PR [#646](https://github.com/alaorneto/skeleton/pull/646)

## [0.2.0](https://github.com/alaorneto/skeleton/compare/v0.1.0...v0.2.0) — 2026-11-21

### ⚠ Mudanças incompatíveis

- **records:** fence writes to global tables declared by apps (PR [#609](https://github.com/alaorneto/skeleton/pull/609)) — Tabelas globais declaradas por apps (SystemRecord sem organização, label fora de sk_) só aceitam escrita em contexto de sistema sem organização: o modelo levanta SystemContextRequired e, depois de regenerar a infraestrutura (record_infrastructure --write, W043), o guard do banco também recusa. Uma app que gravava essas tabelas de uma view, serviço ou consumidor deixa de funcionar; o caminho é command_context(reason=...) num comando de gerenciamento ou um job global. Em 0.x a quebra sobe o minor (zero_major = breaking-is-minor).

### Funcionalidades

- Criar o pacote de aparência da instância com a marca (nome e rodapé) e o cache de leitura ([#592](https://github.com/alaorneto/skeleton/issues/592)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Gerar o CSS de um tema a partir de cor, raio e fonte, com contraste AA nos dois modos ([#593](https://github.com/alaorneto/skeleton/issues/593)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Validar o CSS personalizado de um tema ([#594](https://github.com/alaorneto/skeleton/issues/594)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Criar, editar, excluir e ativar temas da instância ([#595](https://github.com/alaorneto/skeleton/issues/595)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Guardar logo, logo para o modo escuro e ícone da instância ([#596](https://github.com/alaorneto/skeleton/issues/596)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Servir a folha de estilo do tema e as imagens da instância em `/brand/` ([#597](https://github.com/alaorneto/skeleton/issues/597)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Aplicar o nome, o logo e o tema da instância em todas as páginas ([#598](https://github.com/alaorneto/skeleton/issues/598)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Administrar a marca e os temas da instância em `/platform/appearance/` ([#599](https://github.com/alaorneto/skeleton/issues/599)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Marcar tabelas para a busca global e buscar em todas pelo gateway ([#581](https://github.com/alaorneto/skeleton/issues/581)) — PR [#611](https://github.com/alaorneto/skeleton/pull/611)
- Expor a busca global na API REST ([#582](https://github.com/alaorneto/skeleton/issues/582)) — PR [#611](https://github.com/alaorneto/skeleton/pull/611)
- Publicar o SearchService na API de serviços do núcleo ([#583](https://github.com/alaorneto/skeleton/issues/583)) — PR [#611](https://github.com/alaorneto/skeleton/pull/611)
- Página de busca e caixa de busca no cabeçalho ([#584](https://github.com/alaorneto/skeleton/issues/584)) — PR [#611](https://github.com/alaorneto/skeleton/pull/611)
- Habilitar o provedor OIDC para clientes nativos ([#603](https://github.com/alaorneto/skeleton/issues/603)) — PR [#614](https://github.com/alaorneto/skeleton/pull/614)
- Aceitar access tokens OIDC na API `/api/v1/` ([#604](https://github.com/alaorneto/skeleton/issues/604)) — PR [#614](https://github.com/alaorneto/skeleton/pull/614)
- Expor endpoints de descoberta para clientes nativos ([#605](https://github.com/alaorneto/skeleton/issues/605)) — PR [#614](https://github.com/alaorneto/skeleton/pull/614)
- Distribuir atualizações de clientes nativos ([#606](https://github.com/alaorneto/skeleton/issues/606)) — PR [#614](https://github.com/alaorneto/skeleton/pull/614)
- Validar e renderizar páginas em blocos estruturados, com editor SSR compartilhado ([#619](https://github.com/alaorneto/skeleton/issues/619)) — PR [#627](https://github.com/alaorneto/skeleton/pull/627)
- Permitir que apps registrem widgets do painel da organização ([#620](https://github.com/alaorneto/skeleton/issues/620)) — PR [#627](https://github.com/alaorneto/skeleton/pull/627)
- Levar a configuração da organização para uma área própria e deixar no menu só o início e os apps ([#621](https://github.com/alaorneto/skeleton/issues/621)) — PR [#627](https://github.com/alaorneto/skeleton/pull/627)
- Publicar uma página inicial pública da plataforma ([#622](https://github.com/alaorneto/skeleton/issues/622)) — PR [#627](https://github.com/alaorneto/skeleton/pull/627)
- Publicar uma página pública da organização no endereço próprio ([#623](https://github.com/alaorneto/skeleton/issues/623)) — PR [#627](https://github.com/alaorneto/skeleton/pull/627)
- Configurar o início interno da organização com blocos e widgets ([#624](https://github.com/alaorneto/skeleton/issues/624)) — PR [#627](https://github.com/alaorneto/skeleton/pull/627)

### Melhorias

- Casar a última palavra da busca textual por prefixo ([#580](https://github.com/alaorneto/skeleton/issues/580)) — PR [#601](https://github.com/alaorneto/skeleton/pull/601)
- Oferecer no kit de testes helpers públicos para pessoas, organizações e grupos ([#572](https://github.com/alaorneto/skeleton/issues/572)) — PR [#608](https://github.com/alaorneto/skeleton/pull/608)
- Cercar a escrita de tabelas globais declaradas por apps ([#576](https://github.com/alaorneto/skeleton/issues/576)) — PR [#609](https://github.com/alaorneto/skeleton/pull/609)
- Usar a marca da instância nos e-mails sem marca de organização ([#600](https://github.com/alaorneto/skeleton/issues/600)) — PR [#610](https://github.com/alaorneto/skeleton/pull/610)
- Aceitar colunas imutáveis em seal_fields no kit de selo, ou documentar a restrição ([#575](https://github.com/alaorneto/skeleton/issues/575)) — PR [#615](https://github.com/alaorneto/skeleton/pull/615)
- Rodar a fixture de banco distribuída em paralelo e sem migrar a cada teste ([#573](https://github.com/alaorneto/skeleton/issues/573)) — PR [#613](https://github.com/alaorneto/skeleton/pull/613)
- Permitir que consumidores de evento numerem registros e leiam títulos do livro ([#577](https://github.com/alaorneto/skeleton/issues/577)) — PR [#612](https://github.com/alaorneto/skeleton/pull/612)

### Correções

- Gerar a documentação da app sem links relativos para o núcleo ([#574](https://github.com/alaorneto/skeleton/issues/574)) — PR [#607](https://github.com/alaorneto/skeleton/pull/607)
- Tratar SIGTERM do agente de deployment desde a criação do socket ([#616](https://github.com/alaorneto/skeleton/issues/616)) — PR [#617](https://github.com/alaorneto/skeleton/pull/617)

### Documentação

- Atualizar a tag de base citada no CHANGELOG e no docs/workflow.md para a v0.1.0 ([#589](https://github.com/alaorneto/skeleton/issues/589)) — PR [#590](https://github.com/alaorneto/skeleton/pull/590)

### Manutenção

- Atualizar o skill dev-workflow para a 1.2.1 ([#625](https://github.com/alaorneto/skeleton/issues/625)) — PR [#626](https://github.com/alaorneto/skeleton/pull/626)

## [0.1.0](https://github.com/alaorneto/skeleton/releases/tag/v0.1.0) — 2026-11-20

### ⚠ Mudanças incompatíveis

- quality round of the catalog, apps and packaging (epic #218) (PR [#377](https://github.com/alaorneto/skeleton/pull/377)) — `skeleton/system/presentation.py` removido em «Manifesto, pacotes e catálogo de apps»; Mantido o sinal determinístico: skeleton/system/presentation.py virou o pacote skeleton/system/presentation/ (o caminho de import continua); a análise não reduz o nível, e em 0.x ele vale minor.

### Funcionalidades

- Criar a base da API de serviços com DTOs, paginação e erros estáveis ([#97](https://github.com/alaorneto/skeleton/issues/97)) — PR [#116](https://github.com/alaorneto/skeleton/pull/116)
- Exigir a API de serviços no manifesto de cada app ([#98](https://github.com/alaorneto/skeleton/issues/98)) — PR [#136](https://github.com/alaorneto/skeleton/pull/136)
- Impedir que apps importem internos de outras apps ([#99](https://github.com/alaorneto/skeleton/issues/99)) — PR [#136](https://github.com/alaorneto/skeleton/pull/136)
- Criar o kit de testes de contrato da API de serviços ([#100](https://github.com/alaorneto/skeleton/issues/100)) — PR [#136](https://github.com/alaorneto/skeleton/pull/136)
- Expor identidade e perfil pela API de serviços ([#102](https://github.com/alaorneto/skeleton/issues/102)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Expor organização e diretório de membros pela API de serviços ([#103](https://github.com/alaorneto/skeleton/issues/103)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Expor autorização e capacidades pela API de serviços ([#104](https://github.com/alaorneto/skeleton/issues/104)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Expor estado e configuração de apps pela API de serviços ([#105](https://github.com/alaorneto/skeleton/issues/105)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Expor histórico de auditoria autorizado pela API de serviços ([#106](https://github.com/alaorneto/skeleton/issues/106)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Expor notificações pela API de serviços ([#107](https://github.com/alaorneto/skeleton/issues/107)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Expor jobs e eventos de domínio pela API de serviços ([#108](https://github.com/alaorneto/skeleton/issues/108)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Expor arquivos e anexos pela API de serviços ([#109](https://github.com/alaorneto/skeleton/issues/109)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Introduzir capacidades organizacionais e os papéis internos gestor de pessoas e gestor de apps ([#17](https://github.com/alaorneto/skeleton/issues/17)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Controlar a disponibilidade de apps por organização na plataforma ([#21](https://github.com/alaorneto/skeleton/issues/21)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Generalizar a política RLS de autodescoberta para tabelas organizacionais ([#18](https://github.com/alaorneto/skeleton/issues/18)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Criar o contrato de tabelas operacionais sem auditoria por linha ([#36](https://github.com/alaorneto/skeleton/issues/36)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Criar a fila de jobs no banco com tipos registrados em código ([#37](https://github.com/alaorneto/skeleton/issues/37)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Criar o comando run_worker com lease, retry, backoff e dead-letter ([#38](https://github.com/alaorneto/skeleton/issues/38)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Agendar jobs periódicos declarados em código ([#39](https://github.com/alaorneto/skeleton/issues/39)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Registrar tipos de evento e publicar no outbox na mesma transação ([#41](https://github.com/alaorneto/skeleton/issues/41)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Entregar eventos a consumidores registrados com idempotência e retenção ([#42](https://github.com/alaorneto/skeleton/issues/42)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Criar sk_notifications com registro de tipos e a API notify() ([#50](https://github.com/alaorneto/skeleton/issues/50)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Resolver destinatários por grupo, papel e organização com autorização no alvo ([#51](https://github.com/alaorneto/skeleton/issues/51)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Mostrar caixa de notificações com lido, arquivado e contador no cabeçalho ([#52](https://github.com/alaorneto/skeleton/issues/52)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Configurar armazenamento privado com backend local ou S3 ([#58](https://github.com/alaorneto/skeleton/issues/58)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Anexar arquivos a registros com autorização derivada do alvo ([#59](https://github.com/alaorneto/skeleton/issues/59)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Servir downloads somente por view autorizada, sem URL pública ([#60](https://github.com/alaorneto/skeleton/issues/60)) — PR [#142](https://github.com/alaorneto/skeleton/pull/142)
- Cifrar segredos de provedores de identidade com chaves do deployment ([#19](https://github.com/alaorneto/skeleton/issues/19)) — PR [#151](https://github.com/alaorneto/skeleton/pull/151)
- Permitir que a plataforma designe ou substitua o administrador de uma organização ([#20](https://github.com/alaorneto/skeleton/issues/20)) — PR [#152](https://github.com/alaorneto/skeleton/pull/152)
- Permitir sair da organização e orientar quem não tem vínculo ([#25](https://github.com/alaorneto/skeleton/issues/25)) — PR [#154](https://github.com/alaorneto/skeleton/pull/154)
- Armazenar a configuração da instância num SQLite próprio, com segredos cifrados ([#143](https://github.com/alaorneto/skeleton/issues/143)) — PR [#157](https://github.com/alaorneto/skeleton/pull/157)
- Criar cliente HTTP de saída com proteção contra SSRF ([#49](https://github.com/alaorneto/skeleton/issues/49)) — PR [#157](https://github.com/alaorneto/skeleton/pull/157)
- Introduzir contas de serviço como identidade não interativa ([#44](https://github.com/alaorneto/skeleton/issues/44)) — PR [#157](https://github.com/alaorneto/skeleton/pull/157)
- Cadastrar endpoints de webhook por organização com segredo cifrado ([#63](https://github.com/alaorneto/skeleton/issues/63)) — PR [#157](https://github.com/alaorneto/skeleton/pull/157)
- Entregar webhooks assinados com HMAC, retry e auto-desativação ([#64](https://github.com/alaorneto/skeleton/issues/64)) — PR [#157](https://github.com/alaorneto/skeleton/pull/157)
- Mostrar log de entregas, reenvio e ping de teste ([#65](https://github.com/alaorneto/skeleton/issues/65)) — PR [#157](https://github.com/alaorneto/skeleton/pull/157)
- Criar serviço de sequências por organização e período sem lacunas ([#155](https://github.com/alaorneto/skeleton/issues/155)) — PR [#157](https://github.com/alaorneto/skeleton/pull/157)
- Integrar sequências ao formulário genérico ([#156](https://github.com/alaorneto/skeleton/issues/156)) — PR [#157](https://github.com/alaorneto/skeleton/pull/157)
- Configurar preferências de notificação por tipo e canal ([#53](https://github.com/alaorneto/skeleton/issues/53)) — PR [#159](https://github.com/alaorneto/skeleton/pull/159)
- Enviar notificações por email imediato com fila e retry ([#54](https://github.com/alaorneto/skeleton/issues/54)) — PR [#159](https://github.com/alaorneto/skeleton/pull/159)
- Enviar resumo diário ou semanal por email ([#55](https://github.com/alaorneto/skeleton/issues/55)) — PR [#159](https://github.com/alaorneto/skeleton/pull/159)
- Enviar notificações web push com VAPID ([#56](https://github.com/alaorneto/skeleton/issues/56)) — PR [#159](https://github.com/alaorneto/skeleton/pull/159)
- Aplicar retenção e limpeza de notificações ([#57](https://github.com/alaorneto/skeleton/issues/57)) — PR [#159](https://github.com/alaorneto/skeleton/pull/159)
- Controlar cota de armazenamento por organização ([#61](https://github.com/alaorneto/skeleton/issues/61)) — PR [#160](https://github.com/alaorneto/skeleton/pull/160)
- Verificar antivírus e limpar objetos órfãos por jobs ([#62](https://github.com/alaorneto/skeleton/issues/62)) — PR [#160](https://github.com/alaorneto/skeleton/pull/160)
- Conduzir a instalação por um setup no primeiro acesso ([#146](https://github.com/alaorneto/skeleton/issues/146)) — PR [#161](https://github.com/alaorneto/skeleton/pull/161)
- Administrar a configuração da instância em /platform/instance/ ([#147](https://github.com/alaorneto/skeleton/issues/147)) — PR [#161](https://github.com/alaorneto/skeleton/pull/161)
- Operar workers: serviço worker, drenagem pelo agente, retenção e /platform/jobs/ ([#40](https://github.com/alaorneto/skeleton/issues/40)) — PR [#162](https://github.com/alaorneto/skeleton/pull/162)
- Publicar eventos do núcleo para vínculos e ativação de apps ([#43](https://github.com/alaorneto/skeleton/issues/43)) — PR [#163](https://github.com/alaorneto/skeleton/pull/163)
- Emitir e revogar tokens de API com hash, prefixo, escopos e validade ([#45](https://github.com/alaorneto/skeleton/issues/45)) — PR [#164](https://github.com/alaorneto/skeleton/pull/164)
- Autenticar /api/v1/ por token Bearer sem CSRF e com escopos ([#46](https://github.com/alaorneto/skeleton/issues/46)) — PR [#164](https://github.com/alaorneto/skeleton/pull/164)
- Gerenciar tokens pessoais e contas de serviço em HTML e API ([#47](https://github.com/alaorneto/skeleton/issues/47)) — PR [#164](https://github.com/alaorneto/skeleton/pull/164)
- Limitar taxa e registrar uso de tokens ([#48](https://github.com/alaorneto/skeleton/issues/48)) — PR [#164](https://github.com/alaorneto/skeleton/pull/164)
- Definir o contrato de apps first-party no wheel do núcleo ([#66](https://github.com/alaorneto/skeleton/issues/66)) — PR [#165](https://github.com/alaorneto/skeleton/pull/165)
- Integrar apps first-party ao inventário, disponibilidade e retirada ([#67](https://github.com/alaorneto/skeleton/issues/67)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Criar o app de agenda com calendários pessoais e compartilhados ([#68](https://github.com/alaorneto/skeleton/issues/68)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Modelar eventos com fuso, dia inteiro e autorização derivada do calendário ([#69](https://github.com/alaorneto/skeleton/issues/69)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Implementar recorrência RFC 5545 com exceções e expansão limitada ([#70](https://github.com/alaorneto/skeleton/issues/70)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Exibir agenda em mês, semana, dia e lista sem JavaScript ([#71](https://github.com/alaorneto/skeleton/issues/71)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Convidar participantes da organização e registrar RSVP ([#72](https://github.com/alaorneto/skeleton/issues/72)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Agendar lembretes de eventos por jobs e notificações ([#73](https://github.com/alaorneto/skeleton/issues/73)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Permitir leitura agregada entre organizações com uma transação por organização ([#74](https://github.com/alaorneto/skeleton/issues/74)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Criar a visão Minha agenda com calendários da pessoa em todas as organizações ([#75](https://github.com/alaorneto/skeleton/issues/75)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Exportar agenda em ICS e feed de assinatura protegido por token ([#76](https://github.com/alaorneto/skeleton/issues/76)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Expor a API de serviços da agenda ([#111](https://github.com/alaorneto/skeleton/issues/111)) — PR [#166](https://github.com/alaorneto/skeleton/pull/166)
- Expor métricas Prometheus de requests, jobs e filas ([#175](https://github.com/alaorneto/skeleton/issues/175)) — PR [#193](https://github.com/alaorneto/skeleton/pull/193)
- Instrumentar tracing OpenTelemetry com request_id ([#176](https://github.com/alaorneto/skeleton/issues/176)) — PR [#193](https://github.com/alaorneto/skeleton/pull/193)
- Integrar Sentry com remoção de dados sensíveis ([#177](https://github.com/alaorneto/skeleton/issues/177)) — PR [#193](https://github.com/alaorneto/skeleton/pull/193)
- Criar configurações da organização editáveis pelo admin ([#167](https://github.com/alaorneto/skeleton/issues/167)) — PR [#194](https://github.com/alaorneto/skeleton/pull/194)
- Permitir logo e cor da organização ([#168](https://github.com/alaorneto/skeleton/issues/168)) — PR [#194](https://github.com/alaorneto/skeleton/pull/194)
- Gerar e publicar o schema OpenAPI da API ([#178](https://github.com/alaorneto/skeleton/issues/178)) — PR [#195](https://github.com/alaorneto/skeleton/pull/195)
- Declarar fluxos de processo em código com validação estrutural ([#201](https://github.com/alaorneto/skeleton/issues/201)) — PR [#351](https://github.com/alaorneto/skeleton/pull/351)
- Criar as tabelas de fluxos com infraestrutura de registro ([#202](https://github.com/alaorneto/skeleton/issues/202)) — PR [#351](https://github.com/alaorneto/skeleton/pull/351)
- Executar instâncias de fluxo com gateways, etapas automáticas, temporizadores e sinais ([#203](https://github.com/alaorneto/skeleton/issues/203)) — PR [#351](https://github.com/alaorneto/skeleton/pull/351)
- Atribuir tarefas humanas com formulários, aprovações e prazos ([#204](https://github.com/alaorneto/skeleton/issues/204)) — PR [#351](https://github.com/alaorneto/skeleton/pull/351)
- Publicar o FlowService na API de serviços do núcleo ([#205](https://github.com/alaorneto/skeleton/issues/205)) — PR [#351](https://github.com/alaorneto/skeleton/pull/351)
- Expor fluxos na API REST e nas telas da organização ([#206](https://github.com/alaorneto/skeleton/issues/206)) — PR [#351](https://github.com/alaorneto/skeleton/pull/351)
- Demonstrar um fluxo de publicação no exemplo Notes ([#207](https://github.com/alaorneto/skeleton/issues/207)) — PR [#351](https://github.com/alaorneto/skeleton/pull/351)
- Ativar idioma e fuso da pessoa em todas as superfícies ([#170](https://github.com/alaorneto/skeleton/issues/170)) — PR [#353](https://github.com/alaorneto/skeleton/pull/353)
- Traduzir e padronizar os emails com a marca da organização ([#173](https://github.com/alaorneto/skeleton/issues/173)) — PR [#353](https://github.com/alaorneto/skeleton/pull/353)
- Exportar registros autorizados em CSV por job ([#182](https://github.com/alaorneto/skeleton/issues/182)) — PR [#354](https://github.com/alaorneto/skeleton/pull/354)
- Importar CSV com prévia, validação e relatório de erros ([#183](https://github.com/alaorneto/skeleton/issues/183)) — PR [#354](https://github.com/alaorneto/skeleton/pull/354)
- Mostrar a linha do tempo do registro ([#185](https://github.com/alaorneto/skeleton/issues/185)) — PR [#355](https://github.com/alaorneto/skeleton/pull/355)
- Exportar a auditoria filtrada em CSV ([#186](https://github.com/alaorneto/skeleton/issues/186)) — PR [#355](https://github.com/alaorneto/skeleton/pull/355)
- Comentar registros com autorização derivada do alvo ([#187](https://github.com/alaorneto/skeleton/issues/187)) — PR [#360](https://github.com/alaorneto/skeleton/pull/360)
- Redigir dados pessoais na auditoria ([#189](https://github.com/alaorneto/skeleton/issues/189)) — PR [#362](https://github.com/alaorneto/skeleton/pull/362)
- Exportar os dados do titular ([#190](https://github.com/alaorneto/skeleton/issues/190)) — PR [#362](https://github.com/alaorneto/skeleton/pull/362)
- Expurgar os bytes de anexos excluídos após a retenção ([#192](https://github.com/alaorneto/skeleton/issues/192)) — PR [#362](https://github.com/alaorneto/skeleton/pull/362)
- Anonimizar a identidade com pedido aprovado pela plataforma ([#191](https://github.com/alaorneto/skeleton/issues/191)) — PR [#362](https://github.com/alaorneto/skeleton/pull/362), PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Buscar registros por texto nos campos declarados ([#180](https://github.com/alaorneto/skeleton/issues/180)) — PR [#357](https://github.com/alaorneto/skeleton/pull/357)
- Buscar por prefixo e similaridade no picker ([#181](https://github.com/alaorneto/skeleton/issues/181)) — PR [#357](https://github.com/alaorneto/skeleton/pull/357)
- Criar telas de disponibilidade de apps e aplicativos da organização em /platform/ ([#23](https://github.com/alaorneto/skeleton/issues/23)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Criar política de admissão e solicitações de ingresso com aprovação ([#26](https://github.com/alaorneto/skeleton/issues/26)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Criar links de ingresso multiuso revogáveis ([#27](https://github.com/alaorneto/skeleton/issues/27)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Admitir por domínio de email verificado via DNS ([#28](https://github.com/alaorneto/skeleton/issues/28)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Mover provedores de identidade para o banco com resolução dinâmica no allauth ([#29](https://github.com/alaorneto/skeleton/issues/29)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Cadastrar provedores de identidade OIDC/SAML por organização em /platform/ ([#30](https://github.com/alaorneto/skeleton/issues/30)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Permitir que a organização ajuste as regras de admissão do seu SSO ([#31](https://github.com/alaorneto/skeleton/issues/31)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Implementar login LDAP por organização (etapa 1) ([#32](https://github.com/alaorneto/skeleton/issues/32)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Sincronizar diretório LDAP periodicamente (etapa 2) ([#33](https://github.com/alaorneto/skeleton/issues/33)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Criar perfis de plataforma auditor e operador de releases (P2) ([#34](https://github.com/alaorneto/skeleton/issues/34)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Permitir rotacionar a chave mestra da instância e verificar a permissão dos arquivos ([#342](https://github.com/alaorneto/skeleton/issues/342)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Publicar no CalendarService as operações de participantes, lembretes, exclusão e ocorrências ([#344](https://github.com/alaorneto/skeleton/issues/344)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Automatizar o versionamento semântico: nível, arquivos, changelog, tag e release ([#211](https://github.com/alaorneto/skeleton/issues/211)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Dar ao agente de deployment retenção e limpeza de releases, planos, backups e overrides ([#245](https://github.com/alaorneto/skeleton/issues/245)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Criar a capacidade flows.manage e o papel interno de gestor de processos ([#407](https://github.com/alaorneto/skeleton/issues/407)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Painel de operação dos fluxos da organização ([#408](https://github.com/alaorneto/skeleton/issues/408)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Caixa de tarefas entre organizações e contador no cabeçalho ([#409](https://github.com/alaorneto/skeleton/issues/409)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Aceitar token de API com escopos próprios nas rotas de fluxos ([#410](https://github.com/alaorneto/skeleton/issues/410)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Esperar por tipo de evento de domínio com correlação automática ([#411](https://github.com/alaorneto/skeleton/issues/411)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Subfluxos: etapa que inicia outro fluxo e espera o fim dele ([#412](https://github.com/alaorneto/skeleton/issues/412)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Migrar instâncias em andamento para uma versão nova do fluxo ([#413](https://github.com/alaorneto/skeleton/issues/413)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Definir fluxos em dados por organização, com rascunho e publicação ([#414](https://github.com/alaorneto/skeleton/issues/414)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Editor de definições de fluxo na tela da organização ([#415](https://github.com/alaorneto/skeleton/issues/415)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Calendário de expediente da organização ([#416](https://github.com/alaorneto/skeleton/issues/416)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Calcular SLA das tarefas de fluxo em horas úteis ([#417](https://github.com/alaorneto/skeleton/issues/417)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Substituição por ausência: delegar tarefas de fluxo por período ([#418](https://github.com/alaorneto/skeleton/issues/418)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Reter e anonimizar os dados de formulário de instâncias encerradas ([#422](https://github.com/alaorneto/skeleton/issues/422)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Criar o núcleo de cobrança: catálogo, conta de cobrança e ledger de faturas ([#394](https://github.com/alaorneto/skeleton/issues/394)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Adicionar ganchos de direito do núcleo para apps, acesso da organização, jobs e storage ([#395](https://github.com/alaorneto/skeleton/issues/395)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Implementar o motor de assinatura: plano padrão, trial, renovação, proração e liberação pelo pagamento ([#396](https://github.com/alaorneto/skeleton/issues/396)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Adicionar vouchers: percentual, valor fixo, ciclos grátis e extensão de trial ([#397](https://github.com/alaorneto/skeleton/issues/397)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Controlar cotas: storage por organização com excedente e limites de plano ([#398](https://github.com/alaorneto/skeleton/issues/398)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Implementar a régua de inadimplência e o bloqueio progressivo de acesso ([#399](https://github.com/alaorneto/skeleton/issues/399)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Criar a interface de provedor de pagamento, os webhooks de entrada e a conciliação ([#400](https://github.com/alaorneto/skeleton/issues/400)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Implementar o adaptador de pagamento Stripe ([#401](https://github.com/alaorneto/skeleton/issues/401)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Implementar o adaptador de pagamento Mercado Pago ([#402](https://github.com/alaorneto/skeleton/issues/402)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Implementar o adaptador de pagamento Asaas ([#403](https://github.com/alaorneto/skeleton/issues/403)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Criar as superfícies de cobrança da organização, a API e o BillingService ([#404](https://github.com/alaorneto/skeleton/issues/404)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Criar a administração de cobrança da plataforma: catálogo, vouchers, provedores e contas ([#405](https://github.com/alaorneto/skeleton/issues/405)) — PR [#429](https://github.com/alaorneto/skeleton/pull/429)
- Criar o estado de manutenção administrativa na instância, a resposta 503 unificada e a CLI ([#446](https://github.com/alaorneto/skeleton/issues/446)) — PR [#504](https://github.com/alaorneto/skeleton/pull/504)
- Administrar a manutenção em /platform/ com exceção para administradores da plataforma ([#447](https://github.com/alaorneto/skeleton/issues/447)) — PR [#504](https://github.com/alaorneto/skeleton/pull/504)
- Pausar jobs opcionalmente durante a manutenção administrativa ([#448](https://github.com/alaorneto/skeleton/issues/448)) — PR [#504](https://github.com/alaorneto/skeleton/pull/504)
- Criar o pacote de release: um .skapp assinado com o core, as dependências e o agente ([#492](https://github.com/alaorneto/skeleton/issues/492)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Recusar saltos de linha e calcular o caminho de atualização no agente ([#493](https://github.com/alaorneto/skeleton/issues/493)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Gerar o manifesto do core com a política de versões de origem e acumular o índice de releases ([#494](https://github.com/alaorneto/skeleton/issues/494)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Receber o pacote de release no agente e montar o ambiente a partir dele ([#495](https://github.com/alaorneto/skeleton/issues/495)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Informar a versão do agente e permitir que ele se atualize ([#497](https://github.com/alaorneto/skeleton/issues/497)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Consultar e baixar releases de um repositório do GitHub pelo agente ([#498](https://github.com/alaorneto/skeleton/issues/498)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Cadastrar na plataforma os repositórios consultados ([#499](https://github.com/alaorneto/skeleton/issues/499)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Conduzir a atualização passo a passo na tela da plataforma ([#500](https://github.com/alaorneto/skeleton/issues/500)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Consultar as fontes periodicamente e avisar na plataforma que há versão nova ([#501](https://github.com/alaorneto/skeleton/issues/501)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Avisar sobre versão nova em instalações sem agente ([#502](https://github.com/alaorneto/skeleton/issues/502)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Configurar o domínio base das organizações e validar slugs como rótulos DNS ([#478](https://github.com/alaorneto/skeleton/issues/478)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Permitir ao administrador ativar o endereço próprio da organização ([#480](https://github.com/alaorneto/skeleton/issues/480)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Compartilhar a sessão entre o domínio principal e os endereços das organizações ([#481](https://github.com/alaorneto/skeleton/issues/481)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Atender o endereço da organização: resolver o host, URLs limpas e bloqueio do resto da plataforma ([#482](https://github.com/alaorneto/skeleton/issues/482)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Mostrar só a organização no endereço próprio: menus, contadores, listas e página de quem não tem vínculo ([#483](https://github.com/alaorneto/skeleton/issues/483)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Aplicar a marca da organização no endereço próprio: páginas anônimas, logo público, título e rodapé ([#484](https://github.com/alaorneto/skeleton/issues/484)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Adicionar favicon padrão, ícone da organização e manifesto web ([#485](https://github.com/alaorneto/skeleton/issues/485)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Adaptar o login ao endereço da organização: texto, provedores e SSO pelo domínio principal ([#486](https://github.com/alaorneto/skeleton/issues/486)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Cadastrar e comprovar por DNS o domínio próprio de uma organização ([#488](https://github.com/alaorneto/skeleton/issues/488)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Atender o domínio próprio comprovado: hosts permitidos dinâmicos, sessão local e TLS ([#489](https://github.com/alaorneto/skeleton/issues/489)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Carregar apps de desenvolvimento por SKELETON_DEV_APPS, só em desenvolvimento e teste ([#518](https://github.com/alaorneto/skeleton/issues/518)) — PR [#553](https://github.com/alaorneto/skeleton/pull/553)
- Empacotar e diagnosticar uma app a partir de uma revisão git ([#519](https://github.com/alaorneto/skeleton/issues/519)) — PR [#553](https://github.com/alaorneto/skeleton/pull/553)
- Gerar repositório de app com skeleton_startapp --standalone e provisionar o banco pelo wheel ([#520](https://github.com/alaorneto/skeleton/issues/520)) — PR [#553](https://github.com/alaorneto/skeleton/pull/553)
- Selar registros no modelo e no guard do banco ([#526](https://github.com/alaorneto/skeleton/issues/526)) — PR [#554](https://github.com/alaorneto/skeleton/pull/554)
- Selar e verificar registros por serviço, com resumo canônico ([#527](https://github.com/alaorneto/skeleton/issues/527)) — PR [#554](https://github.com/alaorneto/skeleton/pull/554)
- Congelar registros filhos pelo selo do pai ([#528](https://github.com/alaorneto/skeleton/issues/528)) — PR [#554](https://github.com/alaorneto/skeleton/pull/554)
- Congelar anexos e comentários de registro selado ([#529](https://github.com/alaorneto/skeleton/issues/529)) — PR [#554](https://github.com/alaorneto/skeleton/pull/554)
- Oferecer kit de testes e guia do selo para apps ([#530](https://github.com/alaorneto/skeleton/issues/530)) — PR [#554](https://github.com/alaorneto/skeleton/pull/554)
- Permitir eventos gerenciados por apps na agenda ([#537](https://github.com/alaorneto/skeleton/issues/537)) — PR [#555](https://github.com/alaorneto/skeleton/pull/555)
- Criar calendários de atendimento com escrita delegada a grupos ([#539](https://github.com/alaorneto/skeleton/issues/539)) — PR [#555](https://github.com/alaorneto/skeleton/pull/555)
- Criar a app first-party skeleton_ledger com o livro ([#542](https://github.com/alaorneto/skeleton/issues/542)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Manter plano de contas, chaves de conta e modelo inicial ([#543](https://github.com/alaorneto/skeleton/issues/543)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Lançar partidas dobradas seladas, com numeração, estorno e trava de período ([#544](https://github.com/alaorneto/skeleton/issues/544)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Lançar por regras com autorização pelo registro de origem ([#545](https://github.com/alaorneto/skeleton/issues/545)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Gerir títulos a pagar e a receber e as baixas ([#546](https://github.com/alaorneto/skeleton/issues/546)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Gerar títulos recorrentes por job ([#547](https://github.com/alaorneto/skeleton/issues/547)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Consultar saldos e relatórios do livro ([#548](https://github.com/alaorneto/skeleton/issues/548)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Oferecer as telas do livro contábil ([#549](https://github.com/alaorneto/skeleton/issues/549)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Criar o vínculo externo, o contexto externo e as negações explícitas ([#531](https://github.com/alaorneto/skeleton/issues/531)) — PR [#558](https://github.com/alaorneto/skeleton/pull/558)
- Convidar e admitir pessoas externas ([#532](https://github.com/alaorneto/skeleton/issues/532)) — PR [#558](https://github.com/alaorneto/skeleton/pull/558)
- Abrir a superfície do portal para apps ([#533](https://github.com/alaorneto/skeleton/issues/533)) — PR [#558](https://github.com/alaorneto/skeleton/pull/558)
- Servir anexos a pessoas externas por política declarada ([#534](https://github.com/alaorneto/skeleton/issues/534)) — PR [#558](https://github.com/alaorneto/skeleton/pull/558)
- Notificar pessoas externas por email ([#535](https://github.com/alaorneto/skeleton/issues/535)) — PR [#558](https://github.com/alaorneto/skeleton/pull/558)
- Incluir vínculos externos na privacidade e oferecer kit de testes do portal ([#536](https://github.com/alaorneto/skeleton/issues/536)) — PR [#558](https://github.com/alaorneto/skeleton/pull/558)
- Declarar medidores de consumo e termos de uso nos preços ([#522](https://github.com/alaorneto/skeleton/issues/522)) — PR [#557](https://github.com/alaorneto/skeleton/pull/557)
- Registrar e anular consumo com idempotência e limite atômico ([#523](https://github.com/alaorneto/skeleton/issues/523)) — PR [#557](https://github.com/alaorneto/skeleton/pull/557)
- Faturar o excedente de uso na renovação ([#524](https://github.com/alaorneto/skeleton/issues/524)) — PR [#557](https://github.com/alaorneto/skeleton/pull/557)
- Mostrar o uso do período e avisar ao se aproximar do limite ([#525](https://github.com/alaorneto/skeleton/issues/525)) — PR [#557](https://github.com/alaorneto/skeleton/pull/557)
- Autorizar tabelas-filho pelo registro pai com `TableSpec.access_parent` ([#561](https://github.com/alaorneto/skeleton/issues/561)) — PR [#570](https://github.com/alaorneto/skeleton/pull/570)
- implement Django skeleton, signed app releases and gov.br profile ([2207ba4](https://github.com/alaorneto/skeleton/commit/2207ba45a0d3932d10bc96b32cd0c8b529a680ff))
- add declarative CRUD presentation and crispy form engine ([f66fd35](https://github.com/alaorneto/skeleton/commit/f66fd35022287fe88aa1379099e7d50372645aab))

### Melhorias

- Centralizar o predicado de administrador da plataforma e proteger o último administrador ([#16](https://github.com/alaorneto/skeleton/issues/16)) — PR [#117](https://github.com/alaorneto/skeleton/pull/117)
- Adotar a API de serviços no exemplo Notes e no gerador de apps ([#101](https://github.com/alaorneto/skeleton/issues/101)) — PR [#136](https://github.com/alaorneto/skeleton/pull/136)
- Tornar apps instaladas indisponíveis e desativadas por padrão ([#22](https://github.com/alaorneto/skeleton/issues/22)) — PR [#153](https://github.com/alaorneto/skeleton/pull/153)
- Reduzir as consultas de sync_table_catalog ([#197](https://github.com/alaorneto/skeleton/issues/197)) — PR [#352](https://github.com/alaorneto/skeleton/pull/352)
- Filtrar a auditoria por período, ator, operação e request_id ([#184](https://github.com/alaorneto/skeleton/issues/184)) — PR [#355](https://github.com/alaorneto/skeleton/pull/355)
- Mostrar só apps disponíveis em /o/<org>/apps/ e permitir gestão pelo gestor de apps ([#24](https://github.com/alaorneto/skeleton/issues/24)) — PR [#363](https://github.com/alaorneto/skeleton/pull/363)
- Criar a referência central dos checks skeleton.E/W e dar hint aos checks E001–E010 ([#257](https://github.com/alaorneto/skeleton/issues/257)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Calcular vínculo, papéis e grupos uma só vez por decisão de autorização ([#227](https://github.com/alaorneto/skeleton/issues/227)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Reduzir as consultas de validação por gravação nas bases de registro ([#341](https://github.com/alaorneto/skeleton/issues/341)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Evitar que o agendador tente inserir de novo os jobs periódicos já agendados ([#240](https://github.com/alaorneto/skeleton/issues/240)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Limitar o custo das métricas da fila por scrape e avisar sobre o modo multiprocess ausente ([#275](https://github.com/alaorneto/skeleton/issues/275)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Avisar no check de deploy quando a origem pública dos links de notificação não está definida ([#279](https://github.com/alaorneto/skeleton/issues/279)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Autorizar o fan-out de notificações em conjunto e reduzir o lote ([#296](https://github.com/alaorneto/skeleton/issues/296)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Indexar as consultas de operação da fila e apagar a retenção em lotes ([#308](https://github.com/alaorneto/skeleton/issues/308)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Parar de auditar cada push enviado e limitar as assinaturas push por pessoa ([#314](https://github.com/alaorneto/skeleton/issues/314)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Alinhar HTML e API de webhooks e tokens: autenticação recente, estado dos tokens, paginação e teto ([#327](https://github.com/alaorneto/skeleton/issues/327)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Reduzir consultas da agenda por janela, limitar resultados e criar os índices de eventos ([#291](https://github.com/alaorneto/skeleton/issues/291)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Publicar no núcleo as consultas que a agenda faz por internos e adotá-las na agenda ([#343](https://github.com/alaorneto/skeleton/issues/343)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Incluir views, funções extras e privilégios por coluna no inventário de check_skeleton_schema ([#299](https://github.com/alaorneto/skeleton/issues/299)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Dar fonte única às listas de campos de sistema, alinhar o E008 à auditoria e normalizar TableSpec ([#310](https://github.com/alaorneto/skeleton/issues/310)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Validar dependências e publicar eventos nas ativações feitas fora de configure_application ([#282](https://github.com/alaorneto/skeleton/issues/282)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Fechar os defaults de AppInstallation.enabled e AppAvailability.mode ([#283](https://github.com/alaorneto/skeleton/issues/283)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Reduzir consultas e transações por organização na reconciliação de papéis e no deployment ([#284](https://github.com/alaorneto/skeleton/issues/284)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Verificar conexões persistentes do banco e limpar o diretório temporário dos settings de teste ([#333](https://github.com/alaorneto/skeleton/issues/333)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Verificar a fronteira de importação por símbolo e fechar os desvios da análise ([#300](https://github.com/alaorneto/skeleton/issues/300)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Gerar no skeleton_startapp os testes obrigatórios da API de serviços e distribuir a fixture de banco isolado ([#334](https://github.com/alaorneto/skeleton/issues/334)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Verificar o PR por completo e registrar evidências ao fechar a issue ([#212](https://github.com/alaorneto/skeleton/issues/212)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Guardar a saída dos comandos e a pilha de erros das operações do agente num log privado ([#244](https://github.com/alaorneto/skeleton/issues/244)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Evitar que /inventory do agente refaça o hash do release inteiro e releia todo o journal a cada chamada ([#281](https://github.com/alaorneto/skeleton/issues/281)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Preparar a prévia de release de forma assíncrona no agente e alinhar o timeout do Gunicorn ([#298](https://github.com/alaorneto/skeleton/issues/298)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Endurecer os serviços do Compose e as units systemd e limitar esperas da role runtime no PostgreSQL ([#318](https://github.com/alaorneto/skeleton/issues/318)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Mostrar o diagrama do fluxo na tela da instância ([#419](https://github.com/alaorneto/skeleton/issues/419)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Métricas Prometheus dos fluxos de processo ([#420](https://github.com/alaorneto/skeleton/issues/420)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Comentar instâncias de fluxo pelos comentários do registro de negócio ([#421](https://github.com/alaorneto/skeleton/issues/421)) — PR [#428](https://github.com/alaorneto/skeleton/pull/428)
- Unificar o skill dev-workflow na versão completa, com as correções da main ([#424](https://github.com/alaorneto/skeleton/issues/424)) — PR [#431](https://github.com/alaorneto/skeleton/pull/431)
- Empacotar o skill dev-workflow para um repositório próprio, com versão e atualização ([#425](https://github.com/alaorneto/skeleton/issues/425)) — PR [#431](https://github.com/alaorneto/skeleton/pull/431)
- Setup: explicar cada campo, marcar obrigatório e opcional e guiar as etapas ([#463](https://github.com/alaorneto/skeleton/issues/463)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Setup: banco e schema por campos separados, com diagnóstico de falha de conexão ([#464](https://github.com/alaorneto/skeleton/issues/464)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Setup: e-mail por campos separados, com diagnóstico do envio de teste ([#465](https://github.com/alaorneto/skeleton/issues/465)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Setup: retomar etapas já gravadas, sessão que não expira no meio e novo token sem reiniciar ([#466](https://github.com/alaorneto/skeleton/issues/466)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Setup: fuso padrão, verificação da partida antes de concluir e página de reinício ([#467](https://github.com/alaorneto/skeleton/issues/467)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Exibir datas e horas como DD/MM/AAAA HH:mm em toda a interface ([#468](https://github.com/alaorneto/skeleton/issues/468)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Redesenhar o componente de tabela e criar os componentes de célula, estado e lista vazia ([#469](https://github.com/alaorneto/skeleton/issues/469)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Aplicar o padrão de tabela às listas da organização e da plataforma ([#470](https://github.com/alaorneto/skeleton/issues/470)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Aplicar o padrão de tabela às telas de fluxos, integrações, transferências, notificações, anexos e cobrança ([#471](https://github.com/alaorneto/skeleton/issues/471)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Páginas de erro próprias (400, 403, CSRF, 404, 500) e erros de operação com caminho de volta ([#473](https://github.com/alaorneto/skeleton/issues/473)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Formulários: obrigatório e opcional visíveis, campos de data e de pessoa utilizáveis, sem envio duplo ([#474](https://github.com/alaorneto/skeleton/issues/474)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Mostrar pessoas pelo nome em vez de UUID (auditoria, comentários, linha do tempo) ([#475](https://github.com/alaorneto/skeleton/issues/475)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Padronizar cabeçalho de página, filtros, cartões de indicador, botões e paginação por cursor ([#476](https://github.com/alaorneto/skeleton/issues/476)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Apontar links de e-mails e notificações para o endereço próprio da organização ([#487](https://github.com/alaorneto/skeleton/issues/487)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Considerar convites e calendários compartilhados na disponibilidade ([#538](https://github.com/alaorneto/skeleton/issues/538)) — PR [#555](https://github.com/alaorneto/skeleton/pull/555)
- Mostrar eventos gerenciados como somente leitura nas telas e no feed ([#540](https://github.com/alaorneto/skeleton/issues/540)) — PR [#555](https://github.com/alaorneto/skeleton/pull/555)
- Aceitar tabela derivada em eventos de domínio e notificações ([#562](https://github.com/alaorneto/skeleton/issues/562)) — PR [#570](https://github.com/alaorneto/skeleton/pull/570)
- Aceitar tabela derivada em anexos e comentários ([#563](https://github.com/alaorneto/skeleton/issues/563)) — PR [#570](https://github.com/alaorneto/skeleton/pull/570)
- Aceitar tabela derivada no selo, em `AccessService.can/require` e no histórico de auditoria ([#564](https://github.com/alaorneto/skeleton/issues/564)) — PR [#570](https://github.com/alaorneto/skeleton/pull/570)
- Aceitar tabela derivada como origem de regra e de título no livro contábil ([#565](https://github.com/alaorneto/skeleton/issues/565)) — PR [#570](https://github.com/alaorneto/skeleton/pull/570)
- Kit de testes, receita e contrato para tabelas derivadas ([#566](https://github.com/alaorneto/skeleton/issues/566)) — PR [#570](https://github.com/alaorneto/skeleton/pull/570)

### Correções

- CI do PR #1 falha: teste renomeado no job PostgreSQL e dependências com avisos de segurança ([#2](https://github.com/alaorneto/skeleton/issues/2)) — PR [#1](https://github.com/alaorneto/skeleton/pull/1)
- Aplicar o guard de ativação às rotas de API das apps ([#15](https://github.com/alaorneto/skeleton/issues/15)) — PR [#115](https://github.com/alaorneto/skeleton/pull/115)
- Sincronizar os locks da main com requirements.in (Django 6.1.3, allauth 65.21.1, psycopg 3.3.8) ([#122](https://github.com/alaorneto/skeleton/issues/122)) — PR [#126](https://github.com/alaorneto/skeleton/pull/126)
- Fingerprint do template PostgreSQL acusa ACL padrão explícita como diferença ([#134](https://github.com/alaorneto/skeleton/issues/134)) — PR [#135](https://github.com/alaorneto/skeleton/pull/135)
- Gravar no migrate o mesmo catálogo da sincronização em runtime ([#349](https://github.com/alaorneto/skeleton/issues/349)) — PR [#352](https://github.com/alaorneto/skeleton/pull/352)
- Corrigir a origem pública do email de convite ([#169](https://github.com/alaorneto/skeleton/issues/169)) — PR [#353](https://github.com/alaorneto/skeleton/pull/353)
- Alinhar as superfícies públicas do núcleo com o que a documentação manda importar ([#260](https://github.com/alaorneto/skeleton/issues/260)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Mostrar a origem da versão do núcleo como texto traduzível em /platform/ ([#364](https://github.com/alaorneto/skeleton/issues/364)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Exigir ator explícito, revisão e autenticação recente nas mutações de /platform/ ([#226](https://github.com/alaorneto/skeleton/issues/226)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Recusar no SSO o papel padrão com capacidade e a admissão automática por GitHub ([#228](https://github.com/alaorneto/skeleton/issues/228)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Recusar na política a leitura de registro excluído sem a ação restore ([#229](https://github.com/alaorneto/skeleton/issues/229)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Corrigir a saída de contextos aninhados após erro de banco e reduzir as idas ao banco dos GUCs ([#237](https://github.com/alaorneto/skeleton/issues/237)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Recusar identificadores de infraestrutura acima de 63 bytes ([#238](https://github.com/alaorneto/skeleton/issues/238)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Bloquear a organização com FOR NO KEY UPDATE para não conflitar com inserções ([#239](https://github.com/alaorneto/skeleton/issues/239)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Fechar três brechas dos serviços de administração de acesso ([#268](https://github.com/alaorneto/skeleton/issues/268)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Restaurar o estado em memória do registro quando save, delete ou restore falham ([#273](https://github.com/alaorneto/skeleton/issues/273)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Fazer with_deleted() funcionar em querysets combinados ([#274](https://github.com/alaorneto/skeleton/issues/274)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Revogar os grants do runtime ao reverter a infraestrutura de uma tabela ([#306](https://github.com/alaorneto/skeleton/issues/306)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Responder 403 privileged_role ao convite com papel privilegiado feito pelo gestor de pessoas ([#365](https://github.com/alaorneto/skeleton/issues/365)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Limitar o tempo total de cada requisição HTTP de saída ([#224](https://github.com/alaorneto/skeleton/issues/224)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Corrigir o upload de anexos no armazenamento S3 e medir o tamanho em qualquer backend ([#225](https://github.com/alaorneto/skeleton/issues/225)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Tornar a chave de idempotência dos jobs única por organização ([#241](https://github.com/alaorneto/skeleton/issues/241)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Limitar o corpo dos uploads multipart antes de gravar em disco ([#242](https://github.com/alaorneto/skeleton/issues/242)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Manter o heartbeat do worker sob carga e registrar a pilha das falhas de job ([#243](https://github.com/alaorneto/skeleton/issues/243)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Fazer o resumo de notificações usar a janela agendada e reautorizar o alvo de cada item ([#276](https://github.com/alaorneto/skeleton/issues/276)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Destravar entregas, notificações e anexos que ficam presos quando o job morre ([#277](https://github.com/alaorneto/skeleton/issues/277)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Não segurar locks de linha nem o lock da organização durante HTTP e DNS nas entregas ([#295](https://github.com/alaorneto/skeleton/issues/295)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Impor o timeout dos jobs e dar prazo ao SMTP para o worker nunca ficar preso ([#297](https://github.com/alaorneto/skeleton/issues/297)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Tratar webhooks cujo principal foi desativado ou trocado, e fechar entregas abandonadas ([#313](https://github.com/alaorneto/skeleton/issues/313)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Validar chaves de cifra na configuração da instância e tornar segura a criação da chave mestra ([#323](https://github.com/alaorneto/skeleton/issues/323)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Enviar ao Sentry só nomes de transação que são padrão de rota ([#326](https://github.com/alaorneto/skeleton/issues/326)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Tornar o job de lembretes da agenda robusto a organizador sem vínculo e app desativada ([#223](https://github.com/alaorneto/skeleton/issues/223)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Proteger as páginas da agenda com tenant_page e mostrar erros e horas corretamente ([#234](https://github.com/alaorneto/skeleton/issues/234)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Notificar todo lote de convites de um evento da agenda ([#235](https://github.com/alaorneto/skeleton/issues/235)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Limitar o custo e validar a entrada das regras de recorrência da agenda ([#236](https://github.com/alaorneto/skeleton/issues/236)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Excluir evento da agenda junto com participantes, lembretes e substituições ([#292](https://github.com/alaorneto/skeleton/issues/292)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Exportar ICS da agenda no fuso do evento para séries recorrentes ([#293](https://github.com/alaorneto/skeleton/issues/293)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Corrigir fim de série com ocorrência movida e o CAS da edição de uma ocorrência na agenda ([#294](https://github.com/alaorneto/skeleton/issues/294)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Corrigir eventos de dia inteiro e o fuso em "Minha agenda" e nos lembretes ([#312](https://github.com/alaorneto/skeleton/issues/312)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Fechar os falsos positivos do kit de testes da API de serviços ([#321](https://github.com/alaorneto/skeleton/issues/321)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Fazer o guarda das rotas de app tratar visitante anônimo e o portão de MFA administrativo ([#322](https://github.com/alaorneto/skeleton/issues/322)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Não agendar nem executar job de app desativada na organização ([#337](https://github.com/alaorneto/skeleton/issues/337)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Fechar só a app quando a configuração gravada for incompatível com o manifesto ([#251](https://github.com/alaorneto/skeleton/issues/251)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Fechar telas de parâmetro custom de app indisponível e usar organization_lock em configure_application ([#253](https://github.com/alaorneto/skeleton/issues/253)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Limitar a espera pelo agente de deployment e permitir reenviar aprovação que ficou sem entrega ([#250](https://github.com/alaorneto/skeleton/issues/250)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Recusar a exportação de schema retido para app sem tabelas instaladas ([#366](https://github.com/alaorneto/skeleton/issues/366)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Fixar a regra de pré-release na comparação de versões ([#256](https://github.com/alaorneto/skeleton/issues/256)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Tornar a leitura e a escrita de artefatos de pacote robustas a corrupção, limites e corridas ([#255](https://github.com/alaorneto/skeleton/issues/255)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Permitir que apps empacotadas declarem dependência de apps first-party instaladas ([#254](https://github.com/alaorneto/skeleton/issues/254)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Validar a configuração opcional do agente antes de entrar em manutenção ([#246](https://github.com/alaorneto/skeleton/issues/246)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Impedir que arquivos privados do checkout entrem no contexto e nas camadas do build Docker ([#248](https://github.com/alaorneto/skeleton/issues/248)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Corrigir autenticação com cabeçalho não ASCII, permissão do socket e desligamento do agente ([#280](https://github.com/alaorneto/skeleton/issues/280)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Liberar localhost nos hosts do setup do sandbox para o healthcheck ([#436](https://github.com/alaorneto/skeleton/issues/436)) — PR [#437](https://github.com/alaorneto/skeleton/pull/437)
- Aceitar o token do setup do sandbox atrás do proxy TLS do Coolify ([#439](https://github.com/alaorneto/skeleton/issues/439)) — PR [#440](https://github.com/alaorneto/skeleton/pull/440)
- Desligar o servidor de controle do Gunicorn nos containers somente leitura ([#441](https://github.com/alaorneto/skeleton/issues/441)) — PR [#443](https://github.com/alaorneto/skeleton/pull/443)
- Fazer o modo setup confiar no proxy TLS por variável explícita ([#442](https://github.com/alaorneto/skeleton/issues/442)) — PR [#445](https://github.com/alaorneto/skeleton/pull/445)
- Migrar e criar a identidade no setup com o alias default de verdade ([#451](https://github.com/alaorneto/skeleton/issues/451)) — PR [#452](https://github.com/alaorneto/skeleton/pull/452)
- Manter o modo setup quando o processo reinicia no meio do setup ([#453](https://github.com/alaorneto/skeleton/issues/453)) — PR [#454](https://github.com/alaorneto/skeleton/pull/454)
- Emitir o token do setup sem traduzir antes de o Django carregar as apps ([#455](https://github.com/alaorneto/skeleton/issues/455)) — PR [#456](https://github.com/alaorneto/skeleton/pull/456)
- Exigir Redis e SMTP no setup quando a instância sobe em produção ([#457](https://github.com/alaorneto/skeleton/issues/457)) — PR [#458](https://github.com/alaorneto/skeleton/pull/458)
- Repassar current_site aos e-mails de conta do allauth ([#508](https://github.com/alaorneto/skeleton/issues/508)) — PR [#511](https://github.com/alaorneto/skeleton/pull/511)
- CSS compilado não inclui classes de templates fora de skeleton/web/templates ([#462](https://github.com/alaorneto/skeleton/issues/462)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Seletor de escopo de Tarefas mistura badge e botões; padronizar a navegação dos fluxos ([#472](https://github.com/alaorneto/skeleton/issues/472)) — PR [#506](https://github.com/alaorneto/skeleton/pull/506)
- Corrigir a faixa recomendada do livro contábil que reprova a conferência de versão ([#559](https://github.com/alaorneto/skeleton/issues/559)) — PR [#558](https://github.com/alaorneto/skeleton/pull/558), PR [#557](https://github.com/alaorneto/skeleton/pull/557)
- harden deployment delivery and administrative transactions ([898de65](https://github.com/alaorneto/skeleton/commit/898de6571db3ca54b951f39d15875eeb881ab2bd))

### Documentação

- Documentar a especificação da API de serviços e criar o skill service-api ([#96](https://github.com/alaorneto/skeleton/issues/96)) — PR [#114](https://github.com/alaorneto/skeleton/pull/114)
- Revisar a documentação e os modelos de issue para o modelo só PostgreSQL ([#149](https://github.com/alaorneto/skeleton/issues/149)) — PR [#161](https://github.com/alaorneto/skeleton/pull/161)
- Documentar o desenho do subsistema de fluxos de processo ([#200](https://github.com/alaorneto/skeleton/issues/200)) — PR [#351](https://github.com/alaorneto/skeleton/pull/351)
- Corrigir catálogos, fronteiras de código e frases obsoletas na documentação ([#258](https://github.com/alaorneto/skeleton/issues/258)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Separar o procedimento vigente da evidência histórica em docs/testing.md ([#259](https://github.com/alaorneto/skeleton/issues/259)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Alinhar docs/deployment.md e .env.example aos arquivos de deploy atuais ([#330](https://github.com/alaorneto/skeleton/issues/330)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Delegar ao skill dev-workflow as orientações de fluxo do AGENTS.md e da documentação ([#426](https://github.com/alaorneto/skeleton/issues/426)) — PR [#431](https://github.com/alaorneto/skeleton/pull/431)
- Completar no AGENTS.md as fronteiras e contratos de todos os pacotes e diretórios ([#423](https://github.com/alaorneto/skeleton/issues/423)) — PR [#438](https://github.com/alaorneto/skeleton/pull/438)
- Documentar a atualização do sistema: guia, revisão final e roteiro manual ([#503](https://github.com/alaorneto/skeleton/issues/503)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Documentar endereços de organização: guia de operação, DNS, TLS e limites ([#490](https://github.com/alaorneto/skeleton/issues/490)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Orientar no AGENTS.md do núcleo como apps escrevem o próprio AGENTS.md ([#567](https://github.com/alaorneto/skeleton/issues/567)) — PR [#568](https://github.com/alaorneto/skeleton/pull/568)

### Manutenção

- Adotar fluxo issue-first: plano, issues classificadas, commits vinculados e fechamento aprovado ([#3](https://github.com/alaorneto/skeleton/issues/3)) — PR [#4](https://github.com/alaorneto/skeleton/pull/4)
- Compatibilizar SystemRecord.from_db com django-stubs 6.1 (fetch_mode) ([#119](https://github.com/alaorneto/skeleton/issues/119)) — PR [#120](https://github.com/alaorneto/skeleton/pull/120)
- Restaurar o schema PostgreSQL de testes a partir de um template migrado uma vez por sessão ([#123](https://github.com/alaorneto/skeleton/issues/123)) — PR [#124](https://github.com/alaorneto/skeleton/pull/124)
- Vincular epics às filhas com sub-issues e dependências nativas do GitHub ([#121](https://github.com/alaorneto/skeleton/issues/121)) — PR [#125](https://github.com/alaorneto/skeleton/pull/125)
- Falhar o CI quando os locks divergirem dos requirements .in ([#128](https://github.com/alaorneto/skeleton/issues/128)) — PR [#129](https://github.com/alaorneto/skeleton/pull/129)
- Fechar o epic automaticamente quando todas as sub-issues fecharem ([#137](https://github.com/alaorneto/skeleton/issues/137)) — PR [#138](https://github.com/alaorneto/skeleton/pull/138)
- Regenerar automaticamente com uv os locks dos PRs do Dependabot ([#140](https://github.com/alaorneto/skeleton/issues/140)) — PR [#141](https://github.com/alaorneto/skeleton/pull/141)
- Fazer a API REST e as views do núcleo consumirem a API de serviços ([#110](https://github.com/alaorneto/skeleton/issues/110)) — PR [#158](https://github.com/alaorneto/skeleton/pull/158)
- Fazer da camada de dados um backend só PostgreSQL ([#144](https://github.com/alaorneto/skeleton/issues/144)) — PR [#161](https://github.com/alaorneto/skeleton/pull/161)
- Rodar toda a suíte de testes em PostgreSQL e fornecer um PostgreSQL local de desenvolvimento ([#145](https://github.com/alaorneto/skeleton/issues/145)) — PR [#161](https://github.com/alaorneto/skeleton/pull/161)
- Ajustar Compose, Dockerfile e agente à instância configurada por setup ([#148](https://github.com/alaorneto/skeleton/issues/148)) — PR [#161](https://github.com/alaorneto/skeleton/pull/161)
- Testar o contrato da API contra o schema ([#179](https://github.com/alaorneto/skeleton/issues/179)) — PR [#195](https://github.com/alaorneto/skeleton/pull/195)
- Paralelizar a suíte com um banco por worker e baratear o início de cada teste ([#196](https://github.com/alaorneto/skeleton/issues/196)) — PR [#352](https://github.com/alaorneto/skeleton/pull/352)
- Rodar a suíte do CI em paralelo e em fragmentos ([#198](https://github.com/alaorneto/skeleton/issues/198)) — PR [#352](https://github.com/alaorneto/skeleton/pull/352)
- Reaproveitar o template do schema entre execuções locais da suíte ([#350](https://github.com/alaorneto/skeleton/issues/350)) — PR [#352](https://github.com/alaorneto/skeleton/pull/352)
- Extrair os textos do Python do núcleo para gettext ([#171](https://github.com/alaorneto/skeleton/issues/171)) — PR [#353](https://github.com/alaorneto/skeleton/pull/353)
- Extrair os templates do núcleo para gettext ([#172](https://github.com/alaorneto/skeleton/issues/172)) — PR [#353](https://github.com/alaorneto/skeleton/pull/353)
- Validar os catálogos de tradução no CI ([#174](https://github.com/alaorneto/skeleton/issues/174)) — PR [#353](https://github.com/alaorneto/skeleton/pull/353)
- Fixar a direção de imports entre pacotes do núcleo com um teste de camadas ([#233](https://github.com/alaorneto/skeleton/issues/233)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Fazer o teste de tabelas operacionais provar de fato a ausência de auditoria ([#261](https://github.com/alaorneto/skeleton/issues/261)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Trocar asserções fracas e esperas por sleep por verificações determinísticas nos testes ([#262](https://github.com/alaorneto/skeleton/issues/262)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Cobrir as lacunas do checklist de tabela: RLS operacional, schema check, redação e A/B ([#263](https://github.com/alaorneto/skeleton/issues/263)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Impedir que os testes que dependem da app de exemplo sejam pulados em silêncio ([#264](https://github.com/alaorneto/skeleton/issues/264)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Testar os comandos de gerência e o reinício pós-setup que hoje não têm cobertura ([#335](https://github.com/alaorneto/skeleton/issues/335)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Unificar os helpers de login e o isolamento de registries nos testes e fechar dois vazamentos de estado global ([#336](https://github.com/alaorneto/skeleton/issues/336)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Criar um teste que impede a documentação de divergir do código ([#339](https://github.com/alaorneto/skeleton/issues/339)) — PR [#367](https://github.com/alaorneto/skeleton/pull/367)
- Centralizar a normalização de email numa única função ([#269](https://github.com/alaorneto/skeleton/issues/269)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Mover os serviços de organização e de designação de administrador para tenancy e access ([#303](https://github.com/alaorneto/skeleton/issues/303)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Decompor load_provider_config e pre_social_login em funções por etapa e por protocolo ([#304](https://github.com/alaorneto/skeleton/issues/304)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Centralizar o predicado de tabela tenant e mover o contexto corrente para skeleton/common ([#307](https://github.com/alaorneto/skeleton/issues/307)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Decompor InstallRecordInfrastructure._postgres sem alterar o SQL emitido ([#316](https://github.com/alaorneto/skeleton/issues/316)) — PR [#371](https://github.com/alaorneto/skeleton/pull/371)
- Arrumar pequenas inconsistências em jobs e notificações ([#278](https://github.com/alaorneto/skeleton/issues/278)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Cobrir com testes os caminhos de falha da entrega de webhooks e dos limites de tokens ([#328](https://github.com/alaorneto/skeleton/issues/328)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Unificar o código de retentativa e enfileiramento das entregas de webhook e de notificação ([#346](https://github.com/alaorneto/skeleton/issues/346)) — PR [#372](https://github.com/alaorneto/skeleton/pull/372)
- Cobrir na agenda as lacunas do checklist de nova tabela e do contrato de serviço ([#320](https://github.com/alaorneto/skeleton/issues/320)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Limpar código morto e pequenas inconsistências da agenda e da documentação do exemplo ([#345](https://github.com/alaorneto/skeleton/issues/345)) — PR [#376](https://github.com/alaorneto/skeleton/pull/376)
- Dividir skeleton/system/checks.py em pacote, sem mudança de comportamento ([#252](https://github.com/alaorneto/skeleton/issues/252)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Unificar o guard de plataforma dos serviços de release e de disponibilidade ([#285](https://github.com/alaorneto/skeleton/issues/285)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Separar os testes puros de manifesto e versão do módulo marcado posix ([#286](https://github.com/alaorneto/skeleton/issues/286)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Decompor skeleton/system/packages.py em módulos coesos atrás de uma fachada ([#315](https://github.com/alaorneto/skeleton/issues/315)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Dividir skeleton/system/presentation.py em pacote, sem mudança de comportamento ([#332](https://github.com/alaorneto/skeleton/issues/332)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Mover as superfícies HTTP de apps para fora de skeleton/system ([#338](https://github.com/alaorneto/skeleton/issues/338)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Transformar o fluxo issue-first no skill portátil dev-workflow ([#210](https://github.com/alaorneto/skeleton/issues/210)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Adotar o skill dev-workflow neste repositório ([#213](https://github.com/alaorneto/skeleton/issues/213)) — PR [#377](https://github.com/alaorneto/skeleton/pull/377)
- Cobrir com testes os controles de segurança e de recuperação do agente de deployment ([#247](https://github.com/alaorneto/skeleton/issues/247)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Proteger a main, ligar alertas de dependências e publicar a política de segurança ([#249](https://github.com/alaorneto/skeleton/issues/249)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Fixar actions por SHA e imagens por digest e monitorar npm, Compose e o pacote do agente ([#309](https://github.com/alaorneto/skeleton/issues/309)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Decompor deployment_agent/service.py em módulos por responsabilidade e remover duplicações ([#317](https://github.com/alaorneto/skeleton/issues/317)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Exigir piso de cobertura no CI, repetir os hooks do pre-commit e ligar regras de lint de segurança ([#329](https://github.com/alaorneto/skeleton/issues/329)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Validar o vínculo de issue com o script da base e não truncar sub-issues acima de 100 ([#331](https://github.com/alaorneto/skeleton/issues/331)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Incluir os scripts de tools e o agente de deployment na checagem do mypy ([#347](https://github.com/alaorneto/skeleton/issues/347)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Estender o mypy estrito a acesso, contas, tokens, webhooks e agenda ([#348](https://github.com/alaorneto/skeleton/issues/348)) — PR [#382](https://github.com/alaorneto/skeleton/pull/382), PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Migrar a configuração de email para MAILERS do Django 6.1 ([#127](https://github.com/alaorneto/skeleton/issues/127)) — PR [#383](https://github.com/alaorneto/skeleton/pull/383), PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Publicar um sandbox no Coolify a cada merge em main ([#369](https://github.com/alaorneto/skeleton/issues/369)) — PR [#384](https://github.com/alaorneto/skeleton/pull/384)
- Publicar as versões deste repositório por PR de release ([#430](https://github.com/alaorneto/skeleton/issues/430)) — PR [#431](https://github.com/alaorneto/skeleton/pull/431)
- Corrigir os PRs do Dependabot com locks e CSS desatualizados ([#432](https://github.com/alaorneto/skeleton/issues/432)) — PR [#433](https://github.com/alaorneto/skeleton/pull/433)
- Tornar determinístico o teste do instance set com chaves Fernet que começam com - ([#444](https://github.com/alaorneto/skeleton/issues/444)) — PR [#450](https://github.com/alaorneto/skeleton/pull/450)
- Ler a documentação e os comandos pelo caminho relativo no teste de referências ([#509](https://github.com/alaorneto/skeleton/issues/509)) — PR [#510](https://github.com/alaorneto/skeleton/pull/510)
- Publicar os artefatos assinados em cada release do GitHub ([#496](https://github.com/alaorneto/skeleton/issues/496)) — PR [#505](https://github.com/alaorneto/skeleton/pull/505)
- Trocar o prefixo fixo o/<uuid>/ das rotas web por um conversor de rota da organização ([#479](https://github.com/alaorneto/skeleton/issues/479)) — PR [#507](https://github.com/alaorneto/skeleton/pull/507)
- Ignorar o conteúdo de applications/ no .gitignore, exceto o __init__.py da raiz ([#551](https://github.com/alaorneto/skeleton/issues/551)) — PR [#552](https://github.com/alaorneto/skeleton/pull/552)
- Publicar o wheel do núcleo na release e documentar o desenvolvimento de apps em repositório próprio ([#521](https://github.com/alaorneto/skeleton/issues/521)) — PR [#553](https://github.com/alaorneto/skeleton/pull/553)
- Mover as primitivas de dinheiro para skeleton.common.money ([#541](https://github.com/alaorneto/skeleton/issues/541)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Documentar o consumo do livro e provar o cenário de ponta a ponta ([#550](https://github.com/alaorneto/skeleton/issues/550)) — PR [#556](https://github.com/alaorneto/skeleton/pull/556)
- Renumerar a versão do projeto para publicar a primeira release como 0.1.0 ([#569](https://github.com/alaorneto/skeleton/issues/569)) — PR [#570](https://github.com/alaorneto/skeleton/pull/570)
- Atualizar o skill dev-workflow para a 1.0.2 ([#578](https://github.com/alaorneto/skeleton/issues/578)) — PR [#579](https://github.com/alaorneto/skeleton/pull/579)
- Atualizar o skill dev-workflow para a 1.0.3 ([#587](https://github.com/alaorneto/skeleton/issues/587)) — PR [#588](https://github.com/alaorneto/skeleton/pull/588)
- **deps:** bump actions/setup-node from 4 to 7 (PR [#6](https://github.com/alaorneto/skeleton/pull/6))
- **deps:** bump actions/upload-artifact from 4 to 7 (PR [#7](https://github.com/alaorneto/skeleton/pull/7))
- **deps:** bump actions/setup-python from 5 to 7 (PR [#8](https://github.com/alaorneto/skeleton/pull/8))
- **deps:** bump actions/checkout from 4 to 7 (PR [#9](https://github.com/alaorneto/skeleton/pull/9))
- **deps:** bump django-allauth from 65.19.7 to 65.21.1 (PR [#10](https://github.com/alaorneto/skeleton/pull/10))
- **deps:** bump psycopg from 3.3.6 to 3.3.8 (PR [#12](https://github.com/alaorneto/skeleton/pull/12))
- **deps:** bump django from 5.2.18 to 6.1.3 (PR [#14](https://github.com/alaorneto/skeleton/pull/14))
- **deps-dev:** bump pytest from 9.1.1 to 9.2.0 (PR [#13](https://github.com/alaorneto/skeleton/pull/13)) — parte de [#118](https://github.com/alaorneto/skeleton/issues/118)
- **deps:** bump actions/checkout from 4 to 7 (PR [#131](https://github.com/alaorneto/skeleton/pull/131))
- **deps-dev:** bump the python group with 2 updates (PR [#133](https://github.com/alaorneto/skeleton/pull/133)) — parte de [#139](https://github.com/alaorneto/skeleton/issues/139)
- **deps:** Bump postgres from 16.15 to 18.0 (PR [#388](https://github.com/alaorneto/skeleton/pull/388))
- **deps:** Bump astral-sh/ruff-action from 3.6.1 to 4.1.0 (PR [#386](https://github.com/alaorneto/skeleton/pull/386))
- **deps:** Bump keycloak/keycloak from 26.8.0 to 26.8.2-2 (PR [#390](https://github.com/alaorneto/skeleton/pull/390))
- **deps:** Bump redis from 8.8.3 to 8.10.3 (PR [#391](https://github.com/alaorneto/skeleton/pull/391))
- **deps:** Bump the python group with 4 updates (PR [#393](https://github.com/alaorneto/skeleton/pull/393)) — parte de [#432](https://github.com/alaorneto/skeleton/issues/432)
- **deps-dev:** Bump @fontsource-variable/inter from 5.2.8 to 5.3.0 in /frontend (PR [#387](https://github.com/alaorneto/skeleton/pull/387)) — parte de [#432](https://github.com/alaorneto/skeleton/issues/432)
- **deps-dev:** Bump @tailwindcss/cli from 4.3.3 to 4.3.5 in /frontend (PR [#389](https://github.com/alaorneto/skeleton/pull/389)) — parte de [#432](https://github.com/alaorneto/skeleton/issues/432)
- **deps-dev:** Update boto3 requirement from <2,>=1.43.127 to >=1.44.0,<2 in the python group (PR [#435](https://github.com/alaorneto/skeleton/pull/435))
- **deps-dev:** Bump tailwindcss from 4.3.3 to 4.3.5 in /frontend (PR [#392](https://github.com/alaorneto/skeleton/pull/392)) — parte de [#432](https://github.com/alaorneto/skeleton/issues/432)
- **deps:** Bump postgres from 18.0 to 18.6 (PR [#459](https://github.com/alaorneto/skeleton/pull/459))
- **versioning:** start the version count from 0.0.0 for the first release (PR [#571](https://github.com/alaorneto/skeleton/pull/571)) — parte de [#569](https://github.com/alaorneto/skeleton/issues/569)
