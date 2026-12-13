# Interface SSR: linguagem visual, tokens e build do CSS

A interface do Skeleton é renderizada no servidor com templates Django. O sistema visual usa **Tailwind CSS 4** e componentes do **Flowbite 4** (navbar, dropdown, collapse, tabs, breadcrumb, cards, tabelas, alertas, badges e paginação). O CSS é **compilado e versionado** dentro do pacote: o wheel não depende de Node em runtime e nenhum asset é carregado de CDN.

Este guia especifica os tokens visuais, os componentes reutilizáveis e o processo de build. Ele não altera o contrato de segurança: formulários, CSRF, CAS, autorização e autoescape seguem exatamente [arquitetura](architecture.md) e [extensão](extending.md).

## Direção visual: "Cobalto e Ardósia"

| Papel | Token | Claro | Escuro | Uso |
|---|---|---|---|---|
| Marca | `brand` | cobalto-600 `#3859ed` | cobalto-600 | botão primário, foco, aba ativa |
| Marca forte | `brand-strong` | cobalto-700 | cobalto-700 | hover e active do botão primário |
| Texto de marca | `fg-brand` | cobalto-700 `#2d49d0` | cobalto-300 | links, eyebrow, item ativo |
| Fundo | `canvas` | `#fafbfd` | `#0a0c12` | `body` |
| Superfície | `neutral-primary-soft` | branco | `#11141c` | cartões, cabeçalho, tabelas |
| Superfície secundária | `neutral-secondary-soft` | slate-50 | ink-850 | cabeçalho de tabela, painéis |
| Campo | `neutral-secondary-medium` | branco | ink-850 | inputs, selects |
| Bordas | `default` / `default-medium` / `default-strong` | slate-200/300/400 | ink-750/700/600 | divisórias, campos, hover |
| Texto | `heading` / `body` / `body-subtle` | slate-900/600/500 | slate-50/300/400 | títulos, corpo, metadados |
| Sucesso | `success*`, `fg-success*` | emerald | emerald 300–400 | mensagens e badges |
| Aviso | `warning*`, `fg-warning*` | amber | amber 300–400 | confirmações, avisos |
| Perigo | `danger*`, `fg-danger*` | rose | rose 300–400 | erros, exclusão |
| Foco | `focus` | cobalto-600 | cobalto-400 | contorno de 2 px, afastamento de 2 px |

- O matiz 268 (entre azul e índigo) mantém sobriedade e convive bem com o botão oficial gov.br (`#1351b4`).
- Os neutros `ink` do modo escuro recebem leve matiz da cor da marca para coesão visual.
- Contraste medido (WCAG 2.2 AA para texto pequeno): branco sobre `brand` 5,5:1; `fg-brand` sobre branco 7,1:1; `fg-brand` escuro sobre superfície 10:1; `body-subtle` sobre o fundo 4,6:1 (claro) e 7:1 (escuro).
- Links no meio de parágrafos são sublinhados, para que a cor não seja o único indicador.

Esses valores vivem em `frontend/src/tokens.css`, que define as escalas primitivas (`cobalt-*`, `ink-*`) e o mapeamento semântico do Flowbite 4. A escala `--color-cobalt-*` é o ponto de troca da marca tanto no build (editando a escala e recompilando) quanto em tempo de execução, via tema ativo da instância ([marca e tema da instância](#marca-e-tema-da-instância)), que redefine a escala inteira em folha própria sem rebuild. Por isso, o `site.css` compilado preserva `--color-brand: var(--color-cobalt-600)` e os demais tokens da marca como referências à escala (`tests/unit/test_appearance_themes.py` verifica isso).

### Marca por organização

Em `/o/<org>/settings/`, o administrador escolhe nome de exibição, cor primária e logo ([#168](https://github.com/alaorneto/skeleton/issues/168)). A mesma tela inclui a seção **Endereço próprio** ([#480](https://github.com/alaorneto/skeleton/issues/480)), no mesmo formulário e botão de salvar: quando o domínio base está configurado e o slug é um rótulo DNS válido, mostra o endereço resultante, o aviso do que se torna público e a opção **Ativar endereço próprio**; caso contrário, informa apenas o motivo.

Nas telas da organização, nome e logo substituem "Skeleton" no cabeçalho. A cor sobrescreve apenas `--color-brand`, `--color-brand-strong`, `--color-fg-brand` e `--color-fg-brand-strong` por meio de um `<style>` em `base.html`:

- **Contraste:** a cor precisa atingir WCAG AA (4,5:1) com branco (usado em botões e sobre fundo claro). No modo escuro, os tokens de texto recebem uma variante clareada até atingir 4,5:1 sobre o fundo escuro. O cálculo está em `skeleton/tenancy/branding.py`.
- **CSS:** é gerado somente a partir de valores `#rrggbb` validados (reforçado por constraint no banco), nunca de texto livre. Com CSP global, esse `<style>` utiliza nonce.
- **Logo:** aceita PNG, JPEG ou WebP de até 512 KB, verificado pelo conteúdo (SVG é recusado). É servido inline apenas para membros em `/o/<org>/settings/logo/`, com `Cache-Control: private`, `nosniff` e `ETag`. Fora das telas da organização (`/me`, login, `/platform/`), prevalece a marca da instância ou o tema do núcleo.

### Marca e tema da instância

Em `/platform/appearance/`, o administrador da plataforma configura nome do produto, rodapé, logo (com variante opcional para modo escuro), ícone e tema ativo para toda a instância ([aparência](appearance.md), epic [#591](https://github.com/alaorneto/skeleton/issues/591)). A precedência é sempre **organização → instância → núcleo**:

- **Folha do tema:** `base.html` (além do portal e das páginas de erro) insere `<link rel="stylesheet" href="{{ instance_brand.theme_url }}">` no bloco `theme_link`, **depois** de `site.css` e **antes** do `<style nonce>` da organização, de modo que a organização prevalece pela ordem. Sem tema ativo, nenhum `<link>` é emitido e o HTML permanece inalterado. CSS livre nunca é embutido no HTML.
- **Nome:** `site_name` resolve para o nome da organização no host próprio dela, depois para `instance_brand.name` e, por fim, "Skeleton". Títulos terminam com `· {{ site_name }}` (e na plataforma, `Plataforma · {{ site_name }}`).
- **Logo do cabeçalho:** segue a ordem logo da organização → logo da instância (enviado ou, na ausência, o do tema ativo de pacote, inclusive SVG) via `components/instance-logo.html` (um `<picture>` com `<source media="(prefers-color-scheme: dark)">` apenas quando há variante escura e a pessoa segue o sistema; quando o modo é forçado, o servidor escolhe diretamente a imagem) → ícone do núcleo. O layout de entrada exibe o logo ou o nome da instância no cartão.
- **Favicon e manifesto:** favicon segue ícone da organização → ícone da instância (`/brand/icon/?v=…`, enviado ou do tema de pacote) → `favicon.svg` (`/favicon.ico` segue a mesma ordem). O manifesto PWA é `/site/manifest.webmanifest` no host da organização e `/brand/manifest.webmanifest` (`instance_brand.manifest_url`) no domínio principal, emitido apenas quando a instância define nome, ícone ou cor. `<meta name="theme-color">` usa a cor da organização ou, na falta dela, a do tema da instância.
- **Rodapé:** havendo nome ou rodapé da instância, exibe `footer_text` e `site_name`; caso contrário, mantém o texto padrão do Skeleton.
- **Páginas de erro:** `error_base.html` usa `{% load appearance %}{% appearance_cached as brand %}`, lendo apenas da memória do processo (nunca do banco) e mantendo-se sem `{% url %}` nem variáveis de contexto.
- **Modo seguro:** páginas sob `/platform/appearance/…` carregam o tema com `safe=1` (somente tokens, sem CSS livre); apenas a pré-visualização sobrescreve `theme_link` com o CSS completo do candidato.
- Setup e página de manutenção continuam usando o tema do núcleo, pois são renderizados antes de acessar o banco.

O processador `organization_shell` expõe `instance_brand` em todo contexto com `name`, `footer_text`, `color`, `theme_url`, `logo_url`, `logo_dark_url`, `icon_url` e `manifest_url` (URLs versionadas com `?v=<versão>`, vazias quando não configuradas).

Para criar um tema a partir de um sistema de design, siga [criar e publicar um tema](themes.md). O **contrato estável para CSS personalizado** inclui:

- tokens `--color-*` (escalas `cobalt-*` e `ink-*` e tokens semânticos `brand*`, `fg-*`, `neutral-*`, `default*`, `success*`, `warning*`, `danger*`, `focus`), `--color-identity` e `--color-identity-soft`, `--radius-base`, `--radius-card`, `--radius-marker`, `--font-sans` e `--font-body` (pacotes com fontes inserem sua família no início de `--font-sans`);
- escolhas de estilo ([#1255](https://github.com/alaorneto/skeleton/issues/1255)): `--label-transform` e `--label-tracking` (rótulos curtos, aplicados pela classe `label-case`), `--nav-active-mark` e `--nav-active-bg` (item ativo do menu lateral), `--row-height` e `--row-height-dense` (linhas de tabela; `.table-dense`) e `--icon-stroke` (traço dos ícones de `components/icon.html` sem `stroke`), `--location-color` (cor da linha de localização, `page-eyebrow`). Os valores padrão mantêm a aparência do núcleo;
- classes de componente documentadas nesta página (`.card`, `.btn`, `.btn-primary`, `.btn-secondary`, `.btn-danger`, `.badge*`, `.counter`, `.attention-dot`, `.activity-pill`, `.spinner`, `.danger-zone*`, `.create-panel`, `.message` + `.info`, `.alert*`, `.page-header`, `.page-eyebrow`, `.page-description`, `.sidebar*`, `.link-tabs`, `.table-scroll`, `.table-stack`, `.table-dense`, `.form-stack`, `.form-actions`, `.error-summary`, `.app-header`, `.app-footer`).

Classes utilitárias do Tailwind e a estrutura interna dos templates não são contrato estável e podem mudar entre versões.

### Modo escuro

Cada pessoa pode escolher **Claro**, **Escuro** ou **Seguir o sistema** (padrão), sem JavaScript, sem flash de tema e compatível com CSP (epic [#667](https://github.com/alaorneto/skeleton/issues/667)):

- **Onde escolher:** em `/profile/` (campo "Tema") e no menu da conta no cabeçalho, via três botões de envio em um `<form method="post">` para `/me/appearance/` (com CSRF e revisão do perfil; o formulário nunca transporta URL de retorno — a volta usa `Referer` apenas se for do mesmo host, senão `/profile/`). Revisão desatualizada não grava e exibe aviso. O seletor só é exibido em respostas que possuem token CSRF.
- **Onde fica:** `UserProfile.color_scheme` (`""`, `light` ou `dark`) é a fonte de verdade. O cookie `sk_color_scheme` (`light` ou `dark`, `HttpOnly`, `SameSite=Lax`, validade de 1 ano, no domínio do cookie de sessão) espelha a escolha para telas pré-login e pós-logout no mesmo navegador. `skeleton/web/color_scheme.py` resolve a precedência perfil → cookie → sistema, e `ColorSchemeMiddleware` preenche `request.color_scheme` e sincroniza o cookie fora de `/api/`.
- **Como é aplicado:** `<html data-color-scheme="light|dark">` é emitido somente quando o modo é forçado, acompanhado por `<meta name="color-scheme">` (`light`, `dark` ou `light dark`). Em `frontend/src/tokens.css`, o variant `dark` casa `[data-color-scheme=dark]` ou, dentro de `@media (prefers-color-scheme: dark)`, elementos fora de `[data-color-scheme=light]`, sempre envolvidos em `:where()` para preservar a especificidade de `:root`. Nunca use a classe `dark`, pois ela ativaria o bloco `.dark` do Flowbite.
- **Tema e marca:** a folha do tema recebe `&scheme=` ([aparência](appearance.md#rotas-públicas)) e o `<style>` da organização passa pela mesma substituição de consultas `prefers-color-scheme` (`skeleton/appearance/color_scheme.py`), permitindo que temas continuem usando `@media (prefers-color-scheme: dark)` normalmente.
- **Seguem o sistema:** páginas de erro (sem contexto), setup, manutenção e e-mails.

### Tipografia

- **IBM Plex Sans Variable** (OFL 1.1), auto-hospedada em `static/skeleton/web/vendor/ibm-plex-sans-5.3.0/` (subsets `latin` e `latin-ext`, normal e itálico verdadeiro, pesos 100 a 700, `font-display: swap`), sem requisições externas. O desenho distingue claramente `l`, `I` e `1`. Temas com `font: default` herdam essa fonte; `system` e `serif` usam pilhas do sistema. Os shells (`base.html`, portal e páginas de erro) pré-carregam o arquivo `latin` normal com `<link rel="preload" as="font" crossorigin>` e o mesmo endereço do manifesto que `site.css` usa ([#1225](https://github.com/alaorneto/skeleton/issues/1225), `components/font-preload.html`): o texto aparece na fonte final sem esperar o CSS. Um tema que troca a fonte não a pré-carrega ([temas](themes.md#fontes)).
- Monoespaçada do sistema (`ui-monospace`, Cascadia Mono, SF Mono…) para UUIDs, digests e códigos.
- Escala tipográfica: H1 28/36 semibold (24/32 no celular), H2 18/28, H3 16/24, corpo 16/24, tabelas e metadados 14/20, rótulos de seção 12–14 em maiúsculas com tracking. Tabelas utilizam algarismos tabulares.
- Campos de entrada usam 16 px no celular (evitando zoom automático no iOS) e 14 px a partir de 640 px.

### Espaçamento, forma e profundidade

- Grade base de 4 px; contêiner máximo de 1280 px com gutter de 16/24/32 px; telas de detalhe e formulário limitam-se a 1024 px.
- Cabeçalho de página padrão (`.page-header`): breadcrumb ou eyebrow → `h1` → descrição → espaçamento de 32 px (24 px no celular) até o conteúdo; ações alinhadas à direita no desktop e abaixo no celular.
- Raios: controles 8 px (`rounded-base`), cartões 12 px (`rounded-card`), avatares e pílulas totalmente redondos.
- Profundidade construída por bordas e sombra sutil (`shadow-card`), reservando sombra elevada (`shadow-pop`) para menus suspensos.

### Anatomia de uma página

```django
<div class="page-header">
  <div class="min-w-0">
    [breadcrumbs OU <p class="page-eyebrow">Área</p>]
    <h1>Título</h1>
    [<p class="page-description">Uma frase.</p>]
  </div>
  [<nav class="toolbar" aria-label="Ações">…</nav>]
</div>
```

- O breadcrumb fica dentro do primeiro `div` de `.page-header`. Toda tela apresenta eyebrow ou breadcrumb, e listas trazem descrição de uma frase.
- **Texto da página** ([#780](https://github.com/alaorneto/skeleton/issues/780)): a descrição explica em uma ou duas frases curtas o que a pessoa faz ali, na linguagem de quem usa. Termos de implementação (schema, payload, transação, migration, CSS, UUID, worker, API interna) não vão para a interface — pertencem à documentação. Formulários sem seções declaradas usam "Informações gerais" (nunca "Dados do registro"). Cartões de navegação no hub de configuração (`SettingsItem.description`) levam uma linha descrevendo a tarefa. Telas de lista mostram os itens e um botão primário **"Novo \<conceito\>"** na barra de ações do cabeçalho que abre a página própria do formulário; criar e editar não ficam empilhados nem recolhidos em `<details class="create-panel">` ([uma página, um formulário](#uma-página-um-formulário)).
- A barra de ações no cabeçalho usa `<nav class="toolbar" aria-label="Ações">`, com botão principal `btn btn-primary` (`.button` permanece apenas como alias legado).
- O título da aba segue `<título da tela> · Skeleton` (ou `<título> · Plataforma · Skeleton` na plataforma).
- **Largura** ([#803](https://github.com/alaorneto/skeleton/issues/803)): toda tela dentro do shell ocupa a largura total do grid (`max-w-7xl` em `base.html` e `account/base_manage.html`, ao lado da barra lateral quando houver). Nem o conteúdo nem cartões ou formulários de seção definem `max-w-*` próprio; a largura de leitura fica nos textos (`page-description` e `max-w-prose`). Exceções restritas a formulários simples/mensagens centralizados (entrada/login, erro, manutenção, setup sem etapas, acesso negado, cadastro obrigatório de MFA) e à página pública em blocos; `tests/unit/test_page_width.py` lista cada exceção com justificativa e bloqueia qualquer outro `max-w-*` em templates.

### Portal de pessoas externas

As páginas do [portal](portal.md) estendem `skeleton/portal/base.html`: cabeçalho com a marca da organização (logo, nome e cores, conforme [marca por organização](#marca-por-organização)), botão de sair e conteúdo principal, sem barra lateral, menus de membros, contadores nem JavaScript. Os componentes padrão (`link-card`, tabelas, formulários e `error-summary`) continuam disponíveis.

## Navegação

Três níveis, cada um com forma própria, nunca parecidos ([#1258](https://github.com/alaorneto/skeleton/issues/1258)): **abas** (`link-tabs`) mudam a página, o **segmentado** (`segmented`) troca a vista dentro da aba e os **chips** (`filter-chips`) filtram a lista. Com seis ou mais vistas no segundo nível, use um menu lateral da própria tela em vez de outra fileira.

A interface divide-se em áreas distintas, sempre identificáveis pelo cabeçalho e pelo menu lateral:

| Área | Entrada | Conteúdo |
|---|---|---|
| Organização (`/o/<org>/…`) | Seletor de organização no topo do menu lateral (no cabeçalho abaixo de 1024 px) | Menu lateral com **Início** e as entradas `navigation` dos apps ativos (cada uma com o ícone da app e marcada com `aria-current`; quando fora das entradas diretas, como num registro ou formulário, marca a primeira entrada da app via `mark_current_entry`; sem apps, exibe "Nenhum aplicativo disponível."). No pé do menu aparece **Configuração** para todo membro, que sempre tem ao menos o grupo pessoal **Você** da área de configuração. Tarefas e Notificações ficam no cabeçalho como botões de ícone com contador. Telas de registro (`web:records`, `web:record`…) mantêm este menu |
| Configuração (`/o/<org>/admin/`) | "Configuração", no pé do menu lateral | Hub com cartões por grupo e, em toda rota da área (`SETTINGS_ROUTE_NAMES` e telas de configuração das apps e suas sub-rotas), menu lateral de configuração com "Voltar para a organização", "Visão geral" e os grupos **Você** (Seu vínculo, em `/o/<org>/admin/me/`, com a saída da organização; Suas notificações e Sua conta, páginas pessoais que valem em todas as organizações), **Organização** (Configuração inicial, quando apps efetivas registram passos do assistente; Geral; Domínios próprios, quando habilitado; Página pública; Página inicial; Notificações, com `notifications.manage`; Templates de documento, com `documents.manage`), **Pessoas e acesso** (Pessoas, Grupos, Papéis e permissões, Segurança, Pessoas externas), **Admissão** (Solicitações, Links de ingresso, Admissão, Domínios verificados, Identidade), **Aplicativos e integrações** (Aplicativos, Webhooks, Contas de serviço, Fluxos), **Dados** (Tabelas, Auditoria), **Cobrança** (somente com `SKELETON_BILLING_ENABLED`) e, por último, **Apps**: uma entrada por tela de configuração de organização das apps efetivas cuja porta o ator atravessa (`apps.manage`, ou `capability`/`permission` declarada na tela), com o ícone da app ([telas das apps nas áreas de configuração](application-admin-ui-plan.md#2-grupo-automático-de-configuração)). Cada item aparece apenas para quem passa em sua porta, com `aria-current` na tela atual (numa tela de app ou em suas sub-rotas, só a entrada dela) |
| Administração da plataforma (`/platform/…`) | Link "Plataforma" no cabeçalho (somente `staff` + `superuser`) | Views próprias em `skeleton/web/platform`, com menu lateral agrupado por assunto (detalhes abaixo); cada link aparece só para o papel autorizado e grupos vazios são ocultados com o título |
| Minha conta | Menu da conta | Perfil, Email, Senha e Autenticação em dois fatores |
| Página inicial pública (`/` sem login) | Raiz do host da plataforma | Página em blocos publicada em `/platform/appearance/home/` no layout `pages/public.html` com a marca da instância; sem página publicada, redireciona ao login |

**Organização do menu da plataforma (`/platform/…`):**

- **Topo (sem título):** Visão geral, Configuração da instância, Atualizações (Atualizações da plataforma), Organizações, Clientes da API, Instâncias remotas e Notificações.
- **Identidade:** Usuários, Provedores de identidade e Pedidos de eliminação.
- **Aplicativos:** Aplicativos instalados, Pacotes, Atualizações (Atualizações de aplicativos) e Clientes nativos. Em Aplicativos instalados, as suítes (#1150) aparecem numa seção própria, cada uma levando à sua página de disponibilidade (modo e organizações concedidas; conceder fica numa página própria, pela regra de um formulário por página), e o cartão de um membro diz "Parte da suíte …". Na página de apps da organização (`/o/<org>/apps/`), cada suíte é um cartão com os seus membros, o botão "Ativar a suíte" ou "Desativar a suíte" e, com a suíte ativa, "Ligar"/"Desligar" em cada membro opcional; os membros não se repetem na lista de apps avulsas. Uma suíte ligada que declara configuração mostra ainda "Configurar a suíte", que abre "Configurações da suíte" (#1141).
- **Agrupamento por suíte (#1141):** no menu do membro e no bloco de aplicativos do painel, as entradas das apps de uma suíte ficam sob um subtítulo com o nome e o ícone da suíte, na ordem do manifesto, antes das apps avulsas; na área de configurações, cada suíte é uma seção própria (título e ícone da suíte) com "Configurações da suíte" primeiro e as telas dos membros depois, seguida do grupo "Apps" com as avulsas. Sem suíte, o menu é o mesmo de antes. Os links seguem as mesmas regras de visibilidade; um membro opcional desligado não aparece.
- **Apps:** as telas de plataforma das apps instaladas (`scope: "platform"` com handler registrado), somente para o administrador da plataforma; sem telas, o grupo não aparece.
- **Dados:** Catálogo de tabelas, Armazenamento e Auditoria global.
- **Operação:** Indicadores, Nós, Domínios verificados, Cobrança, Aparência e Jobs.

Em `/platform/notifications/`, qualquer papel da plataforma acessa a aba **Caixa** (avisos da plataforma para a pessoa, sinalizados pelo `attention-dot` sem número no menu e no link "Plataforma" do cabeçalho enquanto houver não lidos; veja [avisos da plataforma](notifications.md#avisos-da-plataforma)). O administrador completo acessa também as abas **Avisos** (catálogo de tipos, canais padrão e textos; [notificações](notifications.md#configuração-da-plataforma)) e **Comunicados** (mensagens às organizações com rascunho, revisão e envio confirmado; [comunicados](notifications.md#comunicados-da-plataforma)). **Aparência** (`/platform/appearance/`) é exclusiva do administrador completo.

As atualizações dividem-se em duas áreas apoiadas pelo mesmo motor ([plataforma e aplicativos](updates.md#plataforma-e-aplicativos)), ambas para quem tem `updates.operate`: **Atualizações da plataforma** (`/platform/updates/`, com abas sem número Visão geral, Histórico, Fontes e Enviar pacote; cartão do núcleo com o caminho de atualização onde só o primeiro passo tem botão, status do agente, nós do cluster e detalhes técnicos recolhidos) e **Atualizações de aplicativos** (`/platform/updates/apps/`, com abas Visão geral, Histórico e Enviar pacote para atualizar, instalar, retirar e reinstalar apps sem digitar digests ou IDs).

As telas de execução de um plano (escolher, conferir o impacto, aprovar e acompanhar) trocam as abas pelas etapas (`components/flow-steps.html`) e herdam a área da operação (`core_update` pertence à plataforma). Planos aguardando aprovação aparecem no topo da área com ações de revisar e descartar. Quando um passo do core exige agente mais novo, o fluxo atualiza o agente primeiro passando por uma página de espera auto-recarregada até exibir o plano (ou abre "Atualize o agente primeiro" com as instruções do layout quando o agente não suporta autoatualização); ao concluir, a página oferece o próximo passo. Nas demais telas de `/platform/`, quem tem `updates.operate` vê uma faixa de aviso (`message`, `role="status"`, bloco `notices` de `base.html`) e o `attention-dot` no item de menu correspondente quando há novidade, enquanto a visão geral resume o estado ou exibe "Tudo atualizado".

**Shell da organização** ([#1256](https://github.com/alaorneto/skeleton/issues/1256)): duas colunas do topo ao fim. O menu lateral é um painel próprio (`sidebar`) da altura da tela, com o seletor de organização no topo (`org-switcher`, um `<details>` sem script com os vínculos e "Todas as organizações"), o item ativo marcado pelo token `--nav-active-mark` e **Configuração** fixo no pé (`sidebar-foot`). A partir de 1024 px, a marca do cabeçalho ocupa a largura do menu e a busca começa na divisória, crescendo até 36rem; Notificações e Tarefas são botões de ícone. Abaixo de 1024 px, o menu lateral recolhe atrás do botão com o nome da organização e o seletor volta ao cabeçalho.

Regras complementares de navegação:

- **Seletor de organizações:** lista os vínculos ativos via `memberships_for_user`; apenas gera links, e toda view destino revalida autorização.
- **Endereço da organização:** o processador `organization_shell` injeta em todo contexto (inclusive anônimo) `site_mode` (`True` em `<slug>.<domínio base>`) e `organization_site` (o `Site` do índice — nomeado assim porque o allauth já ocupa `site` — com `organization_id`, `slug`, `name`, `brand_color`, `logo_key` e `default_language`). Em `site_mode`, o cabeçalho oculta o seletor de organização, "Todas as organizações" e "Plataforma" (mesmo para administradores da plataforma); "Notificações" e "Tarefas" (as duas metades de `activity-pill`) filtram e contam apenas aquela organização; o rodapé exibe apenas o nome da organização. Textos visíveis a membros comuns que mencionam "organizações" ou plataforma usam `{% if site_mode %}`; telas administrativas que necessariamente citam a plataforma (cobrança, disponibilidade de apps) mantêm o texto original.
- **Cadastro obrigatório de MFA:** enquanto uma regra exigir MFA ainda não cadastrado ([quem cadastra o MFA](authentication-sso.md#mfa-cifrado-e-obrigatório)), toda página redireciona ao cadastro de MFA e o shell oculta navegação principal, barra lateral e menu "Minha conta" (`request.mfa_enrollment_pending` em `skeleton/web/base.html` e `account/base_manage.html`), exibindo apenas a marca (link para a página de MFA) e o botão de sair.
- **Telas de código MFA** ([#1136](https://github.com/alaorneto/skeleton/issues/1136)): o código pedido no login (`mfa/base_entrance.html`) e a confirmação de identidade por MFA (`mfa/reauthenticate.html`) mostram só o fundo da entrada e o cartão com o formulário, sem cabeçalho nem rodapé. Elas esvaziam os blocos `app_header` e `app_footer` de `skeleton/web/base.html` e trocam a altura do `<main>` da entrada (bloco `entrance_height`) por `flex-1`; a marca continua no cartão. Login, cadastro, senha e confirmação por senha mantêm o shell.
- **Administração de acesso:** agrupada por tarefa em `skeleton/web/navigation.py` (`ACCESS_SECTIONS`) em **Pessoas** (membros, convites e papéis de membros), **Grupos** (grupos, membros e papéis de grupos) e **Papéis e permissões** (papéis, permissões de tabelas e concessões de registros). Cada seção vira item da área de configuração e seus recursos aparecem como abas na listagem.
- **Área de configuração:** `SETTINGS_GROUPS` em `skeleton/web/navigation.py` é tabela declarativa (`SettingsItem(url_name, rótulo, ícone, porta, rotas)`). As portas aceitas são capacidades (`members.view`, `access.manage`, `admission.decide`, `admission.configure`, `invitations.manage`, `identity.configure`, `external.manage`, `integrations.manage`, `flows.manage`, `apps.manage`), `organization_admin`, `setup_wizard` (`apps.manage` e ao menos um passo efetivo do assistente de configuração), `custom_domains` (recurso ativo e administrador), `billing` (cobrança ativa e `billing.view`), `audit` (administrador ou permissão `audit` em alguma tabela), `member` (grupo **Você** e Tabelas) e `access:<seção>` (seção visível de `ACCESS_SECTIONS`). O grupo **Apps** não está na tabela: `app_settings_entries` o monta a cada requisição a partir dos manifestos das apps efetivas, respeitando a porta declarada em cada tela (`apps.manage` por padrão, ou `capability` / `permission`), e `settings_navigation` o recebe em `app_entries`. Itens com `personal=True` apontam para páginas da própria pessoa, fora da organização (URL sem `organization_id`). `organization_shell` expõe `settings_area` (`True` em `SETTINGS_ROUTE_NAMES` **e** em qualquer tela de configuração de app ou sub-rota declarada em `routes` ou sob o prefixo de URL da tela), `settings_navigation` (grupos filtrados) e `can_open_settings` (há algum item; todo membro tem os pessoais, então "Configuração" sempre aparece no pé do menu). O hub (`skeleton/web/settings_views.py`, `@tenant_page()`) abre para todo membro: quem administra vê o grupo pessoal antes dos administrativos, e o membro comum vê só o pessoal e Tabelas. O shell reaproveita as consultas já feitas por `application_navigation` sem repetir queries. A área apenas reorganiza links, sem alterar autorização de URLs diretas.
- **Assistente de configuração da organização:** quando apps efetivas registram passos via `register_setup_step` ([extensão](extending.md#assistente-de-configuração-da-organização)), quem tem `apps.manage` vê o cartão **"Passo N de M"** (`components/setup-wizard-card.html`) no topo da página inicial enquanto houver passos pendentes (o cartão desaparece assim que todos forem concluídos) e encontra **"Configuração inicial"** em **Configuração › Organização** (`/o/<org>/setup/`, `web:organization-setup`). Cada passo estende a moldura `skeleton/web/setup_wizard_step.html`, que mostra a trilha `components/flow-steps.html` com links apenas nos passos concluídos e no atual.
- **Rotina e configuração nas apps:** `runtime.navigation` e as abas de uma app levam **somente a rotina** (o trabalho do dia a dia: agenda do dia, atendimentos, pedidos, lançamentos). Cadastros estruturais que mudam raramente (consultórios, tipos de atendimento, grades de horário, tabelas de preços, parâmetros da app) pertencem a `runtime.administration.screens` e vivem na área de configuração. Quando fizer sentido dar um atalho a partir da rotina, use um link explícito no cabeçalho ou no estado vazio — por exemplo, **"Configurar agenda"** com o ícone do conceito `configuration` (`"configuration"|concept_icon`) — exibido apenas a quem passa na porta da tela de destino, nunca misturado às abas da rotina (`skeleton.W059` avisa se `navigation` apontar para uma tela de configuração ou sub-rota dela).
- **Bibliotecas não têm rotina:** uma biblioteca first-party (agenda, livro contábil) não aparece no menu lateral nem no bloco de aplicativos e não tem páginas de membro; suas únicas telas são as de configuração, no grupo **Apps** da área de configuração, com a linha "Usada por <apps>". A rotina sobre os dados dela (calendários, lançamentos, relatórios) é desenhada pelas apps construídas sobre a biblioteca ([extensão](extending.md#apps-first-party-do-núcleo-skeletoncontrib), [#1113](https://github.com/alaorneto/skeleton/issues/1113)).
- **Parâmetros de apps:** telas de `parameter_panel` não exibem atalhos para rotas de negócio, seguindo o [contrato de administração](application-admin-ui-plan.md).
- **Busca global:** dentro de uma organização, quando existe ao menos uma tabela com `TableSpec.global_search` ou um [provedor de busca](extending.md#provedores-de-busca) que a pessoa pode usar, o cabeçalho inclui `.header-search` como primeiro item de `header-end` (decidido em memória via `global_search_declared()`, com as capacidades e permissões de tabela que o shell já leu, sem consulta): no celular fica no menu recolhível; a partir de 1280 px (`xl`) aparece direto no cabeçalho; entre 768 e 1280 px vira apenas o ícone-link `.header-search-link` para a página de busca, com o e-mail do botão da conta limitado a `max-w-32`. Fora de uma organização não há caixa de busca.
- **Paleta de comandos** ([#1257](https://github.com/alaorneto/skeleton/issues/1257)): onde o cabeçalho tem a caixa de busca, Ctrl K (Cmd K no Mac) abre o diálogo `components/palette.html` com foco no campo. A partir de dois caracteres, `site.js` envia o termo por `POST` com CSRF a `web:search-palette` (`/o/<org>/search/palette/`), que responde o fragmento `components/palette-results.html` com os mesmos grupos da página de busca (tabelas marcadas e provedores das apps, até cinco por grupo); o termo nunca vai para endereço, log ou `Referer`, e `GET` responde 405. As setas andam entre os resultados (`role="option"`, `aria-activedescendant`), Enter abre o resultado escolhido (sem escolha, envia o formulário à página de busca, também por `POST`) e Esc fecha e devolve o foco. A dica `Ctrl K` na caixa só aparece com script; sem script não há atalho e a caixa continua enviando à página de busca.
  - **O termo vai por `POST`** ([#1245](https://github.com/alaorneto/skeleton/issues/1245)): a caixa do cabeçalho e o formulário da página são `<form method="post">` com CSRF, sem JavaScript, apontando para `/o/<org>/search/`. A página de resultados é a resposta desse mesmo `POST`, sem redirecionamento: o termo não aparece na barra de endereço, no histórico, em link algum da página nem no `Referer` do clique num resultado ([privacidade](privacy.md#termo-da-busca-global)). `GET /o/<org>/search/` mostra sempre o formulário vazio, qualquer que seja a query string. Os campos usam `autocomplete="off"`. Recarregar a página de resultados faz o navegador pedir confirmação de reenvio, o que é esperado.
  - **Resultados:** um cartão por grupo (tabela ou provedor) com resultados, na ordem declarada. Cada resultado é um link com o título e, quando o provedor informa, o detalhe numa segunda linha (`block text-xs text-body-subtle`). O resultado de uma tabela abre a página do registro; o de um provedor abre a tela da própria app. Título e detalhe são sempre escapados. Sem correspondências a página exibe "Nenhum resultado.", e termo inválido devolve status 400 com mensagem no campo.
  - **Mais resultados de um grupo:** quando o provedor informa onde a busca continua (`more_url`), o cartão traz o link "Ver todos os resultados" para essa tela da app, sem o termo. Nos demais grupos, o botão "Ver mais resultados" repete a busca por `POST` só naquele grupo com o limite máximo (20), na própria página. No limite máximo, o cartão diz que aqueles são os primeiros resultados e pede um termo mais específico; o grupo de uma tabela traz ainda o link "Abrir a lista", para a lista da tabela sem o termo.
- No celular, o menu principal e o menu da organização são painéis recolhíveis (Flowbite collapse) que permanecem abertos sem JavaScript.

## Componentes para templates

Use estas classes nos templates do núcleo e das apps; elas encapsulam os padrões do Flowbite integrados aos tokens:

| Classe | Uso |
|---|---|
| `page-header`, `page-eyebrow`, `page-description`, `section-heading` | Cabeçalho de página e rótulos de seção. |
| `btn` + `btn-primary` / `btn-secondary` / `btn-soft` / `btn-danger` / `btn-danger-outline` / `btn-ghost`, `btn-sm` | Botões e links estilizados como botão (`.button` permanece como alias do primário); intenção de cada um em [ações pela intenção](#ações-pela-intenção). |
| `components/icon-button.html` (`btn-icon`) | Botão só de ícone ([#1259](https://github.com/alaorneto/skeleton/issues/1259)): `{% include "skeleton/web/components/icon-button.html" with icon="pencil" label=_("Editar") href=url %}`. `label` é obrigatório (sem ele nada é desenhado) e vira `aria-label` e a dica (`data-tooltip`, no hover e no foco, sem script); sem `href` é um `<button>` (`type`, `name`, `value`, `form`); `variant` aceita `secondary`, `ghost`, `soft` e `danger-outline`; `small` usa 32 px. |
| `components/avatar.html`, `components/person-cell.html` (`avatar`, `cell-person`) | Avatar com as iniciais (filtro `initials`) sobre a cor de identidade do tema, nunca a de ação, e a célula de pessoa de uma tabela: avatar, nome (link com `href`) e linha secundária `meta`. Sem nome, o ícone de pessoa. |
| `components/seal-box.html` (`seal-box`) | Registro selado: cadeado, `by`, `at` e a impressão digital `digest` em fonte monoespaçada. |
| `components/distribution.html` | Partes de um total numa barra (`parts=[{label, value, percent, tone?}]`); a legenda traz cada valor em texto, então a leitura não depende de cor. |
| `slot-grid`, `slot` | Grade de horários: `<label class="slot"><input type="radio" class="sr-only" …>09:00</label>`; o escolhido ganha a borda e o fundo da ação. |
| `more-menu`, `more-menu-panel` | Menu "…" das ações raras no cabeçalho da página ([#1261](https://github.com/alaorneto/skeleton/issues/1261)): `<details class="more-menu">` com `<summary class="btn btn-secondary btn-icon" aria-label="Mais ações" data-tooltip="Mais ações">` e o ícone `ellipsis`; no painel, cada ação é `nav-link` (link ou botão de formulário). Abre e fecha sem script; com script, clique fora ou Esc fecha. |
| `dropdown-separator`, `menu-item-danger` | Num menu, a ação destrutiva fica por último, depois de um separador, em vermelho. |
| `card`, `link-card` (+ `link-card-icon`, `link-card-title`, `link-card-text`) | Superfícies e atalhos navegáveis. Em grades (`<ul class="grid ..."><li>`), todos os `link-card` compartilham a altura mínima de título + duas linhas de descrição e acompanham a linha quando um vizinho cresce. |
| `table-scroll` | Tabela responsiva que rola dentro do cartão, nunca na página; classes de coluna e célula em [Tabelas](#tabelas). Lista vazia usa `components/empty-row.html` (tabela) ou `components/empty-state.html` (cartão ou lista); veja [Retorno ao usuário](#retorno-ao-usuário). |
| `pagination` | Componente `skeleton/web/pagination.html` (resumo "Mostrando X–Y de N" e botões Anterior/Próxima). |
| `components/cursor-pagination.html` | Paginação por cursor (`next_url`, `label`): exibe "Carregar mais" apenas quando há próxima página. A view monta `next_url` com `urlencode` preservando os demais parâmetros. |
| `stat-grid`, `stat` | Indicadores: `<dl class="stat-grid">` com `{% include "skeleton/web/components/stat.html" with label=… value=… hint=… key=… %}` (`key` vira `data-count`). Duas colunas no celular, quatro a partir de 640 px. Opcionais ([#1259](https://github.com/alaorneto/skeleton/issues/1259)): `icon` (ladrilho na cor de identidade), `href` (o cartão inteiro é o link que filtra a lista, com o estado no endereço) e `active` (`aria-current` e o rótulo "Filtrando"). |
| `table-dense` | Tabela de consulta com linhas mais baixas (`--row-height-dense`). |
| `filter-bar` | Filtro em linha: `<form method="get" class="filter-bar" aria-label="Filtros">`, um `<div class="field">` por campo com rótulo visível e `<div class="filter-actions">` com "Filtrar" e, apenas com filtro ativo, "Limpar" (`href="?"`). |
| `breadcrumbs`, `toolbar`, `filter-panel`, `record-tabs` | Navegação estrutural, barra de ações, painel de filtros e abas de registro (pílulas, como `link-tabs`). |
| `header-search` | Caixa de [busca global](#navegação) no cabeçalho (`<form class="header-search" method="post" role="search">` com `{% csrf_token %}`, rótulo `sr-only`, `input type="search"` com `autocomplete="off"` e botão `btn btn-secondary btn-sm` com ícone). Uso exclusivo do cabeçalho; entre `md` e `lg` dá lugar a `header-link header-search-link`. |
| `link-tabs`, `segmented` | `link-tabs`: abas entre telas irmãs (`aria-current="page"`), em pílulas sem linha de base: a aba atual recebe o fundo suave da marca (`bg-brand-softer`) e as demais, fundo neutro só no hover ([#1096](https://github.com/alaorneto/skeleton/issues/1096)). Um ícone SVG antes do rótulo é alinhado em `size-4` e acompanha a cor do estado. `segmented` (`components/segmented.html` com `options=[{label, url, current}]` e `label`): alternância de filtro na mesma tela com `aria-current`; o trilho com borda é o que o distingue das abas, e as setas do teclado andam entre as opções. Nunca use um `badge` como opção ativa ao lado de botões do mesmo grupo. `components/link-tabs.html` (`tabs=[{label, url, current, icon?}]`, `label`) monta as abas e, a partir de sete, leva as que não cabem para "Mais" (`<details>`, sem script), mantendo a atual à vista ([#1258](https://github.com/alaorneto/skeleton/issues/1258)). O tema troca as pílulas por sublinhado pelos tokens `--tab-*` e o trilho do segmentado pelos `--segmented-*` ([temas](themes.md#do-sistema-de-design-para-os-tokens)). |
| `components/filter-chips.html` (`filter-chips`, `chip`) | Chips que filtram a lista (`chips=[{label, url, current, count?}]`, `label`): cada chip é um link cujo endereço liga ou desliga o filtro (voltar e compartilhar funcionam); o ligado tem `aria-current`, visto e fundo suave. Até quatro opções; acima disso, um campo de filtro. |
| `message` (+ `info`, `success`, `warning`, `error`), `components/error-summary.html`, `components/form-errors.html`, `confirmation` | [Retorno ao usuário](#retorno-ao-usuário). `alert*` permanece no CSS apenas como alias para temas antigos. |
| `badge` (+ `badge-brand`, `badge-success`, `badge-warning`, `badge-danger`, `badge-neutral`, `badge-dot`), `counter`, `uuid`, `meta-list` | Estados, marcadores, contagens e metadados, seguindo o [vocabulário visual](#vocabulário-visual): nunca escritos à mão nos templates. |
| `form-stack`, `form-grid`, `form-section`, `form-section-title`, `value-grid`, `form-field`, `helptext`, `errorlist`, `form-actions` | Formulários simples (`components/value-grid.html` mostra o mesmo formulário em leitura, na mesma grade); `components/form-fields.html` substitui `form.as_p` preservando IDs, ajuda, erros e `aria-describedby`, com seções e grade quando o formulário declara `sections`. Regras em [formulários](#formulários). `form-field.html` renderiza `field.help_text` sob autoescape (texto simples sempre escapado; `SafeString` do Django, como ajuda de senha, continua formatado), e `tests/unit/test_template_safe_filter.py` recusa `|safe` em componentes e fora das exceções. |
| `optional` | Marca "(opcional)" no rótulo dos campos que não são obrigatórios ([formulários](#formulários)). |
| `setup-steps`, `setup-step-number` | Etapas numeradas do setup inicial (vertical no desktop, rolável no celular); `setup-step-done` e `setup-step-later` indicam o progresso. |
| `flow-steps`, `flow-step-number`, `flow-step-done` | Etapas de fluxos em várias telas: `{% include "skeleton/web/components/flow-steps.html" with steps=… %}` (`[{number, label, current, done, url?}]`), com `aria-current="step"` na etapa atual e ícone de concluído nas anteriores. Quando `url` é informado, apenas etapas já concluídas ou a atual viram link (`<a>`); etapas futuras permanecem texto não clicável. Use apenas onde houver sequência real; telas irmãs usam `link-tabs`, sem numeração. |
| `setup-files`, `data-files-section` | Etapa de anexos do setup ([#729](https://github.com/alaorneto/skeleton/issues/729)): envolve os rádios `files_backend` e as seções `data-files-section="local"` e `"s3"`; o CSS (`:has(input:checked)`) mostra apenas a seção selecionada sem script. Sem suporte a `:has`, ambas aparecem e o servidor valida normalmente. |

### Vocabulário visual

Cada elemento visual tem um único significado consistente em toda a interface ([#767](https://github.com/alaorneto/skeleton/issues/767)): a pessoa distingue imediatamente estado, marcador, identificador técnico e valor comum, e as cores mantêm sempre o mesmo sentido.

| Forma | Significado | Como se escreve | Exemplos |
|---|---|---|---|
| Pílula redonda **com ponto** | **Estado**: muda ao longo do tempo (ciclo de vida ou resultado) | somente `{{ codigo|status_badge }}` | Ativa, Concluído, Falhou, Pendente, Publicada |
| Etiqueta retangular **sem ponto** | **Marcador**: propriedade fixa que altera comportamento ou acesso | somente `{{ "codigo"|marker }}` | Obrigatório, Somente leitura, Segredo, Administrador da plataforma, Padrão, Travada |
| Número em pílula cheia (`counter`) | **Contagem** | `<span class="counter">` (no cabeçalho, `activity-count`) | não lidas, tarefas abertas |
| Ponto cheio sem número (`attention-dot`) | **Atenção**: há novidade sem exibir quantidade | `<span class="attention-dot" aria-hidden="true"></span>` com motivo em `sr-only` no mesmo link | avisos da plataforma não lidos, atualização disponível |
| `code` na segunda linha (`cell-secondary`) | **Identificador técnico** | `<code class="uuid">` | UUID, código, chave, variável de ambiente, slug, código HTTP |
| Texto | **Valor ou categoria** | texto simples; códigos traduzidos via `{{ codigo|code_label:"dominio" }}` | origem, tipo, fila, versão ("v0.6.0"), Sim/Não de campo comum |

Significado único dos tons: `success` para ativo ou concluído; `brand` para em andamento; `warning` para atenção ou ação pendente; `danger` para falha, bloqueio ou ação irreversível; `neutral` para inativo, encerrado ou rascunho. Falhas são sempre `danger`. Booleanos que representam estado (como `is_active`) usam `status_badge`; booleanos comuns aparecem como "Sim"/"Não" em texto.

- `status_badge` consulta `STATUS`, `marker` consulta `MARKERS` e `code_label` consulta `CODE_LABELS` (`table_origin`, `table_scope`, `audit_mode`, `app_origin`, `setting_origin`) em `skeleton/web/templatetags/skeleton_format.py`. Códigos desconhecidos renderizam em neutro (ou texto) com o próprio valor, sem quebrar a página. Para rótulos dinâmicos, passe o texto como argumento (`{{ "managed"|marker:rotulo }}`, montado com `{% blocktranslate asvar rotulo %}`).
- Novos estados, marcadores ou códigos devem entrar nesses mapas, nunca como `<span class="badge …">` manual: `tests/unit/test_ui_vocabulary.py` bloqueia `badge` escrito à mão (única exceção: `allauth/elements/badge.html`, que traduz tags do allauth) e valida os tons.
- Códigos crus (`succeeded`, `bundled`, `third_party`) nunca aparecem diretamente na interface: passe-os por `status_badge` ou `code_label`.

#### Estados e marcadores de apps

Apps que possuem estados ou marcadores próprios não devem reutilizar códigos do núcleo apenas pela cor nem escrever `badge` manualmente. Em vez disso, registram seus mapas em `AppConfig.ready()` ([#833](https://github.com/alaorneto/skeleton/issues/833)) via `skeleton.web.vocabulary` ([superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps)) e usam os mesmos filtros informando o domínio:

```python
from django.utils.translation import gettext_lazy as _

from skeleton.web.vocabulary import register_marker, register_status

register_status(
    "med_scheduling.appointment",
    {
        "scheduled": (_("Agendada"), "neutral"),
        "arrived": (_("Paciente chegou"), "warning"),
        "in_progress": (_("Em atendimento"), "brand"),
        "done": (_("Atendida"), "success"),
        "no_show": (_("Falta"), "danger"),
    },
)
register_marker("med_scheduling.appointment", {"fit_in": (_("Encaixe"), "brand")})
```

```django
{% load skeleton_format %}
{{ appointment.state|status_badge:"med_scheduling.appointment" }} {{ "fit_in"|marker:"med_scheduling.appointment" }}
```

- O domínio tem a forma `<app_label>.<nome>`, com o rótulo de uma app instalada e `nome` em `[a-z0-9_]{1,40}`; domínios do núcleo (`flows`, `invoice`…) não contêm ponto e nunca colidem com os das apps.
- Cada entrada mapeia código para `(rótulo, tom)`. Estados aceitam `success`, `brand`, `warning`, `danger` e `neutral`; marcadores não aceitam `success`. Tom inválido, domínio sem prefixo, mapa vazio ou redefinição conflitante levantam `ImproperlyConfigured` no `ready()` (redeclarar exatamente o mesmo mapa é idempotente).
- O domínio de uma app é isolado: códigos não declarados saem em neutro com o valor cru, sem herdar tons do mapa do núcleo.

### Ações pela intenção

A cor de um botão expressa sua intenção, nunca sua posição na tela ([#769](https://github.com/alaorneto/skeleton/issues/769)):

| Classe | Quando |
|---|---|
| `btn-primary` | Ação principal da região: no máximo uma por cabeçalho ou formulário. |
| `btn-secondary` | Ação neutra, navegação ou operação reversível ("Editar", "Voltar ao padrão", "Reenviar"). |
| `btn-danger-outline` | **Entrada** de uma ação destrutiva: ação em linha de tabela, link para confirmação ou botão em zona de perigo ("Sair da organização", "Remover", "Revogar", "Desativar", "Anular"). |
| `btn-danger` | Exclusivamente o **envio final** de uma ação destrutiva na página de confirmação. |
| `btn-ghost` | Ação terciária (como "Limpar" filtros). |
| `btn-soft` | A ação que avança uma linha de tabela ("Chamar", "Receber"); as demais ações da linha ficam como links ou no menu "…". |

- **Hierarquia:** cada tela tem no máximo um primário e até duas secundárias à vista; o restante vai para um menu ("Novo" para criar, "…" para o raro), com a ação destrutiva por último ([#1259](https://github.com/alaorneto/skeleton/issues/1259)).

- **Barra de ações do cabeçalho** (`components/toolbar.html`): cada item define `url`, `label`, `kind` (`primary`, `secondary` ou `danger`) e `icon` (nome já resolvido). No detalhe de registro, "Editar" é `primary`, "Gerenciar acesso" é `secondary` e "Remover" é `danger`.
- **Zona de perigo** (`components/danger-zone.html`, classes `danger-zone`, `danger-zone-title`, `danger-zone-text`): isola ações destrutivas do restante do formulário, explicando a consequência em uma frase e oferecendo o botão `btn-danger-outline` que leva à confirmação: `{% url 'web:leave-organization' organization_id as leave_url %}{% include "skeleton/web/components/danger-zone.html" with heading_id="membership-leave" title=_("Sair da organização") text=_("…") url=leave_url label=_("Sair da organização") %}`. Utilizada em "Seu vínculo" (Configuração › Você), remoção de webhook, desativação de conta de serviço e exclusão de calendário.
- **Confirmação:** ações irreversíveis ou que afetam outras pessoas nunca executam em um clique (aprovar ou solicitar eliminação de identidade, remover webhook, rotacionar segredo, desativar conta de serviço ou cliente da API, revogar papel de plataforma, cancelar processo ou assinatura, excluir calendário, anular fatura, dar baixa manual com motivo, reiniciar instância ou nós). O botão na tela é um link `GET` para a própria URL da ação, que renderiza a página de confirmação (alvo, consequência, campo de motivo quando aplicável, botão `btn-danger` e "Cancelar"); só o botão vermelho dispara o `POST` com CSRF e revisão. Em `skeleton/web/confirm.py`, `@confirmation_step(descrever)` vai logo abaixo dos decoradores de autorização e acima de `require_POST`: `descrever(request, …)` localiza o alvo pela mesma busca autorizada da view (respondendo 404 neutro para inexistente ou sem acesso) e devolve um `Confirmation` (ou `None` se não houver confirmação). Os templates são `skeleton/web/confirm.html` (organização e conta) e `skeleton/web/platform/confirm.html` (plataforma), ambos apoiados em `components/confirm-card.html`. Apps podem reutilizar `skeleton.web.confirm` ([superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps)). Quando a confirmação pede motivo, o `POST` roda `descrever` de novo e confere o motivo antes da view: obrigatório em branco ou maior que `Confirmation.reason_max_length` (500 por padrão, desde 0.11.0) volta à confirmação com status 400, o erro no campo e o texto digitado. O motivo nunca é cortado em silêncio. O limite aparece antes de digitar: `Confirmation.reason_help` é a ajuda abaixo do campo (ligada por `aria-describedby` e substituída pelo erro do campo) e, quando vazia, um `reason_max_length` diferente do padrão mostra "Até N caracteres.". Quando o serviço recusa a ação, a view volta à mesma confirmação com o erro e o texto digitado (`confirmation_page(request, confirmation, status=400, error=…, reason=…)`), em vez de outra página; `confirm.page_context` devolve o contexto que o template lê.
- Só ações de fato reversíveis de uma linha (desativar o que se reativa, arquivar, recusar uma solicitação que pode ser refeita) dispensam a confirmação: usam `btn-danger-outline` num `<form method="post" data-reversible>`. O que não volta atrás pela interface (revogar token, link ou domínio, remover anexo, logo ou e-mail, descartar job, estornar, aplicar importação) passa pela confirmação ([#955](https://github.com/alaorneto/skeleton/issues/955)). Um formulário em que o próprio servidor confirma antes de aplicar (a ação de tarefa com `danger=True`, que responde com a página de confirmação e os valores digitados) declara `data-confirms`. `tests/unit/test_destructive_confirmation.py` recusa um `form` POST com botão `btn-danger-outline` fora das páginas de confirmação e sem `data-reversible`, `data-decision` ou `data-confirms`.
- **Até três ações à vista** ([#1261](https://github.com/alaorneto/skeleton/issues/1261)): o cabeçalho da página mostra o primário e até dois secundários; o resto vai para o menu "…" (`more-menu`), agrupado pelo objeto (importar e exportar juntos), com a ação destrutiva por último, depois de `dropdown-separator`, em `menu-item-danger`.
- **Ação de linha** ([#1261](https://github.com/alaorneto/skeleton/issues/1261)): uma linha de tabela nunca leva `btn-primary`; a ação que faz a linha avançar (aprovar, pagar, receber) é `btn-soft btn-sm`, e as demais são links ou o menu "…". `tests/unit/test_action_hierarchy.py` confere os templates do núcleo.
- **Desfazer** ([#1260](https://github.com/alaorneto/skeleton/issues/1260)): depois de uma ação reversível, a view chama `skeleton.web.undo.undo_message(request, texto, url, fields={...})` antes do redirect. A próxima página mostra a mensagem com o botão "Desfazer", um `POST` com CSRF para `url` (só caminho local deste site; até quatro campos ocultos curtos, como a revisão) que a view de destino autoriza e valida de novo. Com script, a mensagem vira um aviso no rodapé que sai em 6 segundos (pausa com o ponteiro ou o foco); sem script, fica na área de mensagens com o botão. O desfazer aparece uma vez: recarregar a página não o repete. No núcleo, remover um registro oferece desfazer quando a pessoa pode restaurar.
- `tests/unit/test_ui_vocabulary.py` recusa botões `btn-primary`, `btn-secondary` ou `btn-ghost` iniciados por verbos destrutivos (Remover, Revogar, Excluir, Desativar, Sair da organização, Cancelar a assinatura, Cancelar processo, Cancelar título, Descartar, Anular, Eliminar, Estornar, Rotacionar segredo, Redefinir MFA, Destravar).

### Retorno ao usuário

Avisos, erros e estados vazios seguem componentes padronizados em todas as telas ([#776](https://github.com/alaorneto/skeleton/issues/776)):

- **Aviso:** `<div class="message <tom>" role="status">` com o ícone do tom e texto em `<div class="min-w-0">`. Tons e ícones fixos: `info` (`info`, padrão; usado também na faixa de atualização disponível), `success` (`check-circle`), `warning` (`warning`) e `error` (`error`). Mensagens do Django (`messages`) são renderizadas por `components/messages.html` (níveis desconhecidos caem em `info`). Essas mensagens de resultado de uma ação levam um botão **X** à direita (`.message-close`, rótulo "Fechar mensagem") e saem sozinhas depois de 30 segundos, pelo `site.js` (#1120); a contagem espera enquanto o ponteiro ou o foco estão na mensagem, fechar pelo botão leva o foco ao conteúdo, e sem JavaScript elas ficam como estão (o botão não aparece). Avisos fixos de uma página (`.message` escrito no template) não se fecham. Nunca use `alert` nem exponha códigos crus (`agent_unavailable`): erros do agente são traduzidos para frases legíveis, com códigos sem frase exibidos como "Código para o suporte".
- **Erros:** erros de formulário usam `components/form-errors.html` (com link para cada campo; um grupo de opções leva à primeira opção). Cada mensagem aparece uma vez (#1119): o resumo lista os erros que não são de um campo e os de campos ocultos, e `components/form-fields.html` (e os campos do setup) só os repete quando a página não tem resumo (o resumo marca o formulário, filtro `errors_summarized`); o erro de um campo aparece no resumo como link e sob o próprio campo. Não repita como mensagem (`messages`) o que o formulário ou a página já dizem. Uma página com vários formulários monta um resumo só com `error_forms`, uma lista de formulários ou de pares `(título, formulário)`: `{% include "skeleton/web/components/form-errors.html" with error_forms=section_forms %}` gera "Sinais vitais · Temperatura: …" com link para cada campo de cada prefixo, e formulários sem erro não acrescentam nada; views que repassam `ValidationError` de serviço ao formulário usam `skeleton.web.forms.form_error` (ou `validation_messages` para listas), que tratam tanto erros em dicionário quanto em lista sem falhar com `AttributeError`. Erros fora de campo usam `{% include "skeleton/web/components/error-summary.html" with message=error title=_("Não foi possível revogar") %}`, aceitando `errors` (lista de textos; um item `(âncora, texto)` ou `{"anchor": …, "text": …}` vira link para `#âncora`), `heading="h1"` (páginas de erro), `back_url`/`back_label` e `show` (quando há apenas título).
- **Lista vazia:** tabelas usam `components/empty-row.html`; cartões e listas usam `{% include "skeleton/web/components/empty-state.html" with message=_("Nenhum aplicativo instalado.") icon="apps"|concept_icon %}` (com `hint`, `action_url` e `action_label` opcionais), sempre com o ícone do conceito listado.
- **Próximo passo:** toda lista vazia diz por que está vazia (`message`) e o que fazer (`hint` ou `action_url` com `action_label`): cadastrar o primeiro, mudar os filtros ou onde aquilo passa a aparecer ([#1261](https://github.com/alaorneto/skeleton/issues/1261)). `tests/unit/test_action_hierarchy.py` recusa a inclusão de `empty-row.html` ou `empty-state.html` sem um dos dois.
- `tests/unit/test_ui_vocabulary.py` bloqueia `alert`, `error-summary` e `empty-state` escritos manualmente fora dos componentes (única exceção: o estado vazio da página inicial, com seus links).

### Orçamento de tempo das páginas

Toda página abre o mais rápido possível: no servidor, dentro de `SKELETON_REQUEST_BUDGET_MS` (padrão 300 ms, [#1170](https://github.com/alaorneto/skeleton/issues/1170)). Uma operação que pode passar disso nunca roda na requisição que desenha a página. A página abre com o que o banco já sabe, e o componente mostra que está processando até a resposta chegar. A regra vale para o núcleo e para todas as apps.

| O que pode demorar | Onde roda |
|---|---|
| Ler o agente, uma agregação grande, outra app lenta, um serviço externo, para **mostrar** | [Região adiada](#regiões-adiadas), com rota própria (`render_fragment`) |
| Uma operação que a pessoa **inicia** (consultar, preparar, exportar) | `POST` que dispara e volta na hora, mais uma [operação demorada](#operações-demoradas) com rota de status |
| Trabalho sem ninguém esperando (enviar, sincronizar, recalcular) | [Job](jobs.md) |

Para a regra, *página* é um `GET` ou `HEAD` respondido com HTML que não é uma região pedida pelo `site.js`. Regiões, rotas de status, a API, arquivos e ações `POST` ficam de fora.

- **Medido em produção:** uma página acima do orçamento gera uma linha `http.slow_request` no log (rota, `duration_ms`, `budget_ms`, `db_queries`, `db_ms`) e conta em `skeleton_http_slow_requests_total{route}` quando as métricas estão ligadas ([deployment](deployment.md#orçamento-de-tempo-das-páginas-1170)).
- **Conferido antes:** chamar `agent_client()` ou `skeleton.common.outbound_http.request` no caminho de uma página é recusado. A análise segue as funções do módulo e os nomes importados de outros módulos. Ela aceita a chamada em views só `POST` (`require_POST`, `require_http_methods` sem `GET`), no ramo `if request.method == "POST":` e em views que respondem por `render_fragment` ou `operation_status_response`. As páginas do núcleo são conferidas por `tests/unit/test_page_slow_calls.py`, com uma lista de exceções justificadas que só diminui. As páginas das apps são conferidas por [`skeleton.W062`](checks.md). Uma consulta lenta ao banco não aparece nessa análise: ela aparece no log e na métrica.
- **Releitura é a causa mais comum:** uma página que chama vários métodos de serviço sobre o mesmo registro lê e autoriza esse registro a cada chamada. Antes de adiar uma região, conte as instruções SQL da página (`tools/page_cost.py`). Leituras repetidas saem com o [memo de leitura por requisição](service-api.md#memo-de-leitura-por-requisição) (`request_memo`, [#1222](https://github.com/alaorneto/skeleton/issues/1222)); adiar não reduz o trabalho, só o tira da primeira resposta.

### Regiões adiadas

Uma página abre o mais rápido possível e mostra depois o que pode demorar ([#1162](https://github.com/alaorneto/skeleton/issues/1162)): chamadas ao agente de deployment, agregações pesadas, quadros de apps. A página desenha um espaço reservado que diz "Carregando…" e o `site.js` busca o conteúdo numa rota própria, sem recarregar a página:

```django
{% load skeleton_deferred %}
{% deferred_region "example_notes:summary" organization_id=organization_id label=_("Contando as anotações…") title=_("Ver o resumo") %}
```

- O primeiro argumento é o **nome da rota**, invertido no servidor com os demais argumentos nomeados; URL escrita no template é recusada. Opções: `label` (texto enquanto carrega), `title` (o link sem JavaScript), `timeout` (segundos até desistir, padrão 15, até 120) e `refresh` (segundos entre atualizações de uma região já mostrada, a partir de 5; só com a aba visível e sem o foco dentro dela).
- A rota é uma view comum, com as **mesmas guardas da página** (`tenant_page`, `platform_page`, capacidade, reautenticação): o fragmento não herda nada de quem o pediu. Ela responde com `skeleton.web.fragments.render_fragment(request, template, context, title=..., base_template=..., back_url=...)`: pedido pelo `site.js` (cabeçalho `X-Skeleton-Fragment: 1`), só o HTML da região, marcado com o mesmo cabeçalho e `Cache-Control: private, no-store`; aberto como link (sem JavaScript), a mesma região dentro do shell de `base_template`, com `title` e o botão "Voltar" para `back_url`.
- Erro, tempo esgotado ou resposta que não é um fragmento mostram o aviso de erro com **"Tentar novamente"**; um redirecionamento para outro lugar (sessão encerrada, MFA) recarrega a página, que decide pela própria guarda. Quando todas as regiões carregam, um `role="status"` anuncia "Conteúdo carregado.".
- O conteúdo inserido recebe os mesmos comportamentos da página (abas, listas de escolha, envio duplo, campos condicionais, Flowbite): cada um é registrado no `site.js` com `enhancer(root => …)` e roda de novo sobre o que chega. Scripts dentro do fragmento nunca executam.

### Operações demoradas

Uma operação que a pessoa inicia e que pode passar do orçamento da página (consultar fontes, preparar a prévia de um plano, esperar o agente, exportar) nunca segura a requisição ([#1163](https://github.com/alaorneto/skeleton/issues/1163)): o `POST` só a dispara e volta na hora, e a página seguinte acompanha o andamento sem recarregar.

```django
{% load skeleton_deferred %}
{% operation_status "platform:updates-preview-status" plan_id message=preparing_message %}
```

- A tag desenha a caixa "em andamento" (`message info`, `role="status"`, `aria-live="polite"`) com `message` (padrão "Em andamento…"). O `site.js` consulta a **rota de status** em intervalos crescentes, de 1 s até 5 s, pulando enquanto a aba está oculta, e escreve cada mensagem nova no lugar, sempre como texto.
- A rota de status é uma view com as **mesmas guardas da operação** que ela relata (capacidade, reautenticação recente) e responde com `skeleton.web.fragments.operation_status_response(state, message, next_url)`: o JSON fechado `{state, message, next_url}`, com `state` em `pending`, `running`, `done` ou `failed`, `message` em texto simples já traduzido (nunca um código cru) e `next_url` apenas um caminho local (`/…`; outro host ou `//` é recusado no servidor e no script). A resposta é `private, no-store`.
- Ao terminar, a página abre `next_url` (que mostra o resultado ou o motivo da falha com a saída) ou, sem ele, recarrega. Uma falha sem `next_url` mostra a mensagem com **"Tentar novamente"**; cinco consultas seguidas sem resposta param a caixa com "Não foi possível saber o estado da operação.". Um redirecionamento (sessão encerrada, reautenticação) recarrega a página, que decide pela própria guarda.
- Sem JavaScript, a página mantém a recarga periódica dentro de `<noscript>` no `extrahead` (`<noscript><meta http-equiv="refresh" content="5"></noscript>`) e a caixa traz o link "Atualizar agora".
- Exemplos: a prévia de um plano e a espera do agente em [Atualizações](updates.md#acompanhar-sem-recarregar), e "Verificar agora", que dispara a consulta às fontes e volta na hora. Para acompanhar um job da própria web, veja [jobs](jobs.md#acompanhar-um-job-na-tela).

### Foco inicial

Toda tela abre com o foco do teclado no lugar em que a pessoa começa ([#1098](https://github.com/alaorneto/skeleton/issues/1098)): quem usa teclado ou leitor de tela não atravessa cabeçalho e menu para chegar ao que veio fazer. O `site.js` aplica a regra ao carregar cada página do shell, do setup e das apps que estendem `skeleton/web/base.html`, olhando só o conteúdo (`<main>`), na primeira ordem que se aplica:

1. **Resumo de erros:** com erro de validação, o foco fica no resumo (`components/form-errors.html` ou `error-summary.html`), que leva a cada campo.
2. **Âncora no endereço:** com `#alvo` na URL, o navegador decide e o foco não é movido.
3. **Escolha explícita:** um elemento do conteúdo com o atributo `autofocus` (um `select` recebe o foco no seu campo com busca).
4. **Formulário:** o primeiro campo preenchível do primeiro formulário `POST` visível; num formulário `GET`, só quando ele tem um campo único, como uma busca. Num grupo de opções (`ChoiceCards`), a opção marcada; numa lista de escolha, o campo com busca; num texto formatado, o editor. Exemplos: login, perfil, criação e edição de registro, confirmação com motivo, página de busca.
5. **Só botões:** quando todos os controles visíveis do conteúdo, fora o breadcrumb, são botões (`.btn`), o foco vai para o botão de ação (`btn-primary`). Exemplos: aceitar convite, criar link de assinatura, "Pedir acesso". Na [confirmação](#ações-pela-intenção) de uma ação irreversível (envio final `btn-danger`), o foco vai para "Cancelar" (o `btn-secondary` ao lado), para que um Enter logo ao abrir nunca execute a ação. Exemplos: confirmação sem motivo, "Sair da organização", excluir bloco ou registro.

Telas de conteúdo (listas com tabela, painéis, detalhes, hubs de cartões) não recebem foco automático: a pessoa começa pela leitura. A regra também nunca:

- tira um foco já colocado (pela pessoa ou pelo navegador);
- move a página: só conta o que aparece na primeira tela, então um formulário no fim de um detalhe não puxa a rolagem;
- considera formulários em linhas de tabela, campos desabilitados ou somente leitura, painéis recolhidos (`details` fechado, `create-panel`) e abas ocultas;
- considera regiões marcadas com `data-no-initial-focus`, usadas no conteúdo complementar de uma tela: os painéis de comentários, de anexos e de documentos do registro e os encaixes do tipo `panel`.

Para desviar da regra numa tela, marque com `autofocus` o campo ou botão certo, ou com `data-no-initial-focus` a região que não deve receber o foco; nunca chame `focus()` em script próprio ao carregar. O portal de pessoas externas e as páginas de erro autônomas (`error_base.html`) não carregam `site.js`: neles, o `autofocus` é escrito no template quando houver um campo ou ação principal (as páginas de erro já o trazem em "Ir para o início" e, na página expirada, em "Entrar novamente"). Um template nunca tem mais de um `autofocus` (`tests/unit/test_initial_focus.py`).

### Encaixes de interface

Uma app reserva lugares nas próprias telas para outras apps preencherem ([encaixes de interface](extending.md#encaixes-de-interface), desde 0.15.0, [#1052](https://github.com/alaorneto/skeleton/issues/1052)). A tela dona escreve `{% load skeleton_slots %}{% render_slot "orders.customer_highlights" customer_id=customer.sysid %}` e o núcleo desenha as contribuições visíveis com os componentes abaixo (templates em `skeleton/web/templates/skeleton/web/slots/`); sem contribuição visível, nada sai. Quando usar cada tipo está em [os cinco tipos](extending.md#os-cinco-tipos), e a página da nota de `examples/notes` (`examples/notes/templates/example_notes/note.html`) mostra um encaixe de destaques abaixo do cabeçalho, envolto numa `<section aria-label>` só quando há contribuição. Para um leiaute próprio, `{% slot_items "orders.customer_tabs" customer_id=customer.sysid as abas %}` entrega os `SlotItem` (`contribution`, `data`, `urls`, `url`, `enabled`) sem executar o `context` de novo.

| Tipo | Componente | O que a contribuição devolve |
|---|---|---|
| `highlight` | Um `stat` por destaque dentro de `<dl class="stat-grid">`: `label` no rótulo, `value` e `unit` no valor (link quando há `href_name`), `detail` na dica | `Highlight` ou tupla de até três |
| `notice` | Um aviso `message` por contribuição com o ícone do tom (`neutral` e `info` saem como `info`, `danger` como `error`), `title` em negrito (link quando há `href_name`) e `text` | `Notice` |
| `panel` | `<section class="card" aria-labelledby>` com o rótulo da contribuição em `section-heading` e o template da app dentro; em erro, a caixa neutra "Este conteúdo não está disponível agora." | Um mapeamento para o template |
| `action` | `btn btn-secondary` dentro de um `div.toolbar` (cabe na barra de ações da tela): `get` é link, `post` é formulário com CSRF | `None`/`True` (habilitada) ou `False` (botão desabilitado) |
| `tab` | Só os links, para ficar dentro do `<nav class="link-tabs">` da tela dona; a aba da página atual recebe `aria-current="page"` e a desabilitada sai como texto (`link-tab-disabled`) | `None`/`True` ou `False` |

- O tom nunca é só cor: cada tom tem ícone de forma própria e o nome dele vai em texto para leitores de tela ("Atenção:", "Problema:"…); o tom `neutral` de um destaque sai sem ícone.
- Todo texto vindo da app é escapado; os templates não têm `style=`, `on*=` nem `<script>`, e os links levam só a organização e os `sysid` do sujeito.
- Contribuição recusada pela API de serviços da app some sem log; erro inesperado ou retorno fora do tipo também some (no `panel`, vira a caixa neutra) e é registrado como `slots.contribution_failed`, sem detalhe na página.

### Tabelas

Toda listagem tabular usa `<div class="table-scroll table-stack"><table>…</table></div>` ([#469](https://github.com/alaorneto/skeleton/issues/469), [#777](https://github.com/alaorneto/skeleton/issues/777)), evitando rolagem horizontal da página. Abaixo de 640 px, `table-stack` converte cada linha em cartão e exibe o rótulo de cada célula via `data-label` (idêntico ao cabeçalho: `<td data-label="{% translate "Nome" %}">`; a coluna de ações leva `data-label=""`).

**Toda tabela tem o mesmo formato, inclusive vazia** ([#1212](https://github.com/alaorneto/skeleton/issues/1212)), o da caixa da plataforma:

- A tabela é o próprio cartão: nunca fica dentro de um `.card`. O título da seção vai fora, em `<h2 class="section-heading">`, e o formulário que acompanha a tabela vai num `.card` à parte, abaixo dela.
- O cabeçalho (`<thead>`) aparece sempre, também sem linhas.
- O laço que gera as linhas termina com a linha vazia do núcleo, com mensagem e o ícone do conceito: `{% empty %}{% include "skeleton/web/components/empty-row.html" with colspan=3 message=_("Nenhuma conexão.") hint=_("Conecte uma instância remota para acompanhar seus números daqui.") icon="remote_instances"|concept_icon %}`. Quando há um próximo passo, passe `action_url` e `action_label`. Nunca escreva uma `<td>` própria para dizer que a lista está vazia nem esconda a tabela principal da página com `{% if %}`; só uma seção opcional (que não se aplica, como "Temas de apps" sem nenhuma app com tema) pode sumir inteira.

`tests/unit/test_table_markup.py` confere todos os templates do núcleo, de `skeleton/contrib` e de `examples/` com `skeleton.system.table_markup`, e o aviso [`skeleton.W069`](checks.md) aplica as mesmas regras aos templates das apps instaladas. A grade de horário comercial, com os sete dias fixos, é a única exceção.

Tabelas densas que exigem comparação linha a linha (auditoria, jobs, plano de atualização, relatórios contábeis) ou com colunas condicionais mantêm apenas rolagem horizontal dentro do cartão: elas são listadas com justificativa em `SCROLL_ONLY` de `tests/unit/test_table_stack.py`, que recusa qualquer outra tabela sem `table-stack` ou célula sem `data-label`. Cabeçalhos de linha (`th scope="row"`) quebram normalmente, campos dentro de células respeitam largura mínima e células ficam centralizadas verticalmente sem preservar espaços do template nem quebrar palavras letra a letra.

| Classe | Onde | Uso |
|---|---|---|
| `col-num` | `th` e `td` | Números alinhados à direita, sem quebra. |
| `col-date` | `th` e `td` | Datas (com filtro `moment`), sem quebra. |
| `col-actions` | `th` e `td` | Última coluna (ações), largura mínima, alinhada à direita. |
| `col-text` | `td` | Texto multilinha (até 28rem, preservando quebras). |
| `cell-primary` | link ou texto | Nome principal do item, na primeira coluna. |
| `cell-secondary` | `span` | Segunda linha da célula (identificador técnico ou detalhe). |
| `cell-truncate` | `span` | Texto truncado com reticências em uma linha. |
| `row-actions` | `div` | Grupo de botões na coluna de ações. |

- **Estados:** `{% load skeleton_format %}{{ estado|status_badge }}` renderiza o código traduzido e colorido. Passe o domínio (`"flows"`, `"invoice"`, `"jobs"`…) quando houver ambiguidade entre subsistemas, o domínio registrado por uma app ([estados e marcadores de apps](#estados-e-marcadores-de-apps)) ou um rótulo explícito (`{{ job.state|status_badge:job.get_state_display }}`). Códigos desconhecidos saem em neutro com o próprio texto. Todo `TextChoices` `*Status`/`*State` do núcleo é coberto pelo mapa (`tests/unit/test_format_filters.py`).
- **Nomes de pessoas:** a view reúne os identificadores da página e chama `skeleton.web.people.people_labels(ids, actor=request.user)` **uma única vez** (via `IdentityService.people`, restrito a membros ativos da organização atual). O template renderiza `{{ row.actor_sysid|person:people }}`, mostrando o nome, "Sistema" para vazio ou "Pessoa indisponível" com os 8 primeiros dígitos do UUID para não membros ativos — evitando vazar nomes de outras organizações. A auditoria global (`/platform/audit/`) não resolve nomes ([#475](https://github.com/alaorneto/skeleton/issues/475)) e exibe apenas "Usuário" ou "Sistema". Nas duas telas de auditoria, o botão "Detalhes" expande logo abaixo da linha um painel de largura total com identificador completo do ator, requisição, origem e tabela Campo/Antes/Depois (Flowbite collapse, aberto por padrão sem script; [#834](https://github.com/alaorneto/skeleton/issues/834)).
- **Lista vazia e paginação:** use `{% include "skeleton/web/components/empty-row.html" with colspan=4 message=_("Nenhum token.") hint=_("Crie um token para integrar.") icon="api_tokens"|concept_icon %}`. Listas vazias não exibem paginação, e resultados de uma única página mostram apenas o resumo sem "Anterior"/"Próxima" (`skeleton/web/pagination.html`).
- **Tabela genérica de registros (`components/record-table.html`):** `list_context` entrega cada célula como `{"text", "kind"}` e cada cabeçalho como `{"label", "kind"}` (`kind` em `text`, `num`, `date` ou `bool`), truncando na lista textos com mais de 160 caracteres (o detalhe exibe tudo). Templates derivados antigos que usavam `{{ cell }}` e `{{ heading }}` devem migrar para `{{ cell.text }}` e `{{ heading.label }}`.

Regras gerais para tabelas:

1. A primeira coluna é o nome do item como link (`cell-primary`).
2. Identificadores técnicos (UUID, código) vão na segunda linha (`cell-secondary`), nunca em coluna própria, salvo se forem o único identificador.
3. Números alinham-se à direita (`col-num`); datas usam `col-date` com o filtro `moment`.
4. Estados usam sempre `status_badge`, nunca código cru.
5. Ações ficam na última coluna (`col-actions`), dentro de `<div class="row-actions">`, com `btn btn-secondary btn-sm` e ações destrutivas em `btn btn-danger-outline btn-sm`; o cabeçalho usa `<span class="sr-only">Ações</span>`.
6. Listas vazias usam `empty-row.html`, com `message`, `icon` e o próximo passo (`hint` ou `action_url`), mantendo o cabeçalho.
7. Nunca use `<br>` para empilhar linhas na célula: use `cell-secondary`.

### Páginas de erro

Toda recusa renderiza uma página em português com a marca, uma explicação clara e um caminho de retorno ([#473](https://github.com/alaorneto/skeleton/issues/473)):

- **Erros do Django:** `400.html`, `403.html`, `403_csrf.html` ("A página expirou", com "Entrar novamente"), `404.html` e `500.html` vivem na raiz de `skeleton/web/templates/` e estendem `skeleton/web/error_base.html` — layout autônomo que não estende `base.html`, não usa `{% url %}` nem variáveis de contexto, funcionando mesmo no erro 500 e no modo setup. A ação padrão leva a `/` ("Ir para o início").
- **Isolamento no 404 e 500:** `404.html` exibe o mesmo texto neutro para "não existe" e "sem acesso", sem ecoar o caminho solicitado, produzindo respostas idênticas byte a byte (`tests/integration/test_error_pages.py`). O erro 500 nunca mostra a exceção na página: o traceback vai apenas para logs e relato de erros. A página `403_csrf.html` não altera a verificação do CSRF (não há `CSRF_FAILURE_VIEW`).
- **Erros de operação:** use `skeleton.web.errors.error_response(request, detail, *, status, back_url=None, back_label=None)`, que renderiza `skeleton/web/error.html` com título adequado ao status (400 "Não foi possível concluir", 403 "Acesso não permitido", 404 "Página não encontrada", 409 "Os dados mudaram", 413 "Arquivo grande demais", 429 "Muitas tentativas"), detalhe e botão "Voltar" ("Voltar e recarregar" no 409) apontando para `back_url` ou para `Referer` validado com `url_has_allowed_host_and_scheme` contra o host da requisição, além de "Ir para o início". Nunca chame `render` diretamente com `error.html`.
- Erros de validação vinculados a uma tela de origem (como envio de anexo) voltam à tela original via `messages.error`, em vez de abrir uma página de erro separada.

### Datas e horas

Toda data e hora exibida na interface segue o formato `15/11/2026 14:30` (data: `15/11/2026`; hora: `14:30`), ajustado ao fuso efetivo da pessoa, da organização ou da instância ([#468](https://github.com/alaorneto/skeleton/issues/468)). O formato é centralizado em `FORMAT_MODULE_PATH = ["skeleton.conf.formats"]` (`skeleton/conf/formats/pt_BR/`), atendendo também `presentation._value` nas telas genéricas.

- Use `{% load skeleton_format %}` com `{{ valor|moment }}`, `{{ valor|moment:"date" }}` ou `{{ valor|moment:"time" }}`. O filtro emite `<time datetime="ISO">texto</time>`, retorna "—" para vazio e escapa textos que não sejam data.
- Nunca imprima datas cruas (`{{ x.created_at }}`) nem use `|default:"—"` em datas: `tests/unit/test_template_dates.py` bloqueia (exceção: corpos de e-mail).
- Os valores "Antes" e "Depois" da auditoria representam o dado bruto gravado e não passam pelo filtro.

### Ícones

Os ícones seguem o estilo Heroicons (traço de 24 px, MIT) e são puramente decorativos (`aria-hidden`), acompanhados de texto visível ou `aria-label`. A regra central é **um conceito, um ícone**: cada conceito usa o mesmo ícone em toda a aplicação, e nenhum ícone representa dois conceitos distintos ([#768](https://github.com/alaorneto/skeleton/issues/768)).

- O mapeamento fica em `skeleton/common/icons.py` (reexportado por `skeleton/web/icons.py`, que fornece o filtro `concept_icon`), separado em dois conjuntos disjuntos: `CONCEPT_ICONS` (conceito → ícone) e `ACTION_ICONS` (ações, retorno e controles: `plus`, `pencil`, `ellipsis` (menu "…"), `trash`, `restore`, `refresh`, `archive`, `copy`, `eye`, `arrow-up-tray`, `external`, `search`, `filter`, `login`, `logout`, setas e chevrons, `menu`, `close`, `check`, `sun`/`moon`/`computer`, `info`/`check-circle`/`warning`/`error`, `clock` e `logo`).
- Templates referenciam sempre o conceito, nunca o nome do ícone: `{% include "skeleton/web/components/icon.html" with name="billing"|concept_icon class="size-5" %}` e `{% include "skeleton/web/components/empty-row.html" with … icon="webhooks"|concept_icon %}`. Apenas ícones de ação são citados diretamente pelo nome. `SettingsItem.icon` também guarda o conceito.
- **Ícones de apps:** cada entrada `navigation` usa o conceito declarado em `icon` ou o SVG de traço em `icon_svg` ([extensão](extending.md)), com fallback para `apps`. Ícones próprios passam por `skeleton/common/stroke_icons.py`, têm a geometria reconstruída e entram em `components/icon.html` via `app_icon_markup` dentro do mesmo `<svg>` do núcleo. Um SVG idêntico a um ícone do núcleo ou de outra app gera `skeleton.E051` e cai para `apps`. Os cartões de aplicativos na página inicial reutilizam o mesmo ícone.
- `tests/unit/test_concept_icons.py` garante bijeção entre conceitos e ícones, existência em `components/icon.html` e ausência de nomes diretos de ícones de conceito em templates.

| Conceito | Ícone | Conceito | Ícone |
|---|---|---|---|
| `home` (Início) | `home` | `overview` (Visão geral) | `grid` |
| `organization` | `building` | `configuration` (configuração da organização, de uma app) | `cog` |
| `instance_configuration` | `settings` | `platform` | `server` |
| `account` (Minha conta, Perfil) | `user` | `notifications` | `bell` |
| `tasks` | `clipboard-check` | `people` (Pessoas, Usuários) | `users` |
| `groups` | `user-group` | `roles` (Papéis e permissões, acesso do registro) | `key` |
| `external_people` | `user-plus` | `security` (Segurança, MFA) | `shield` |
| `password` | `lock` | `email` | `envelope` |
| `api_tokens` | `ticket` | `connected_devices` | `signal` |
| `identity` (Identidade, provedores) | `finger-print` | `privacy` (eliminação) | `user-minus` |
| `join_requests` | `inbox` | `join_links` | `link` |
| `admission` | `badge-check` | `email_domains` (domínios verificados) | `at-symbol` |
| `site_domains` (domínios próprios) | `globe` | `public_page` (páginas em blocos) | `window` |
| `apps` | `cube` | `webhooks` | `bolt` |
| `service_accounts` | `cpu-chip` | `flows` | `share` |
| `calendar` | `calendar` | `documentation` | `book-open` |
| `tables` | `table` | `audit` (auditoria, histórico) | `document-search` |
| `files` (anexos) | `document` | `transfers` (exportação e importação) | `arrow-down-tray` |
| `billing` | `credit-card` | `appearance` | `paint-brush` |
| `jobs` | `queue-list` | `updates` | `arrow-up-circle` |
| `native_clients` | `device-phone` | `api_clients` | `command-line` |
| `remote_instances` | `server-stack` | `bundles` (pacotes de apps) | `rectangle-stack` |
| `storage` | `database` | `insights` (indicadores) | `chart-bar` |
| `nodes` (nós da instância) | `rectangle-group` | `documents` (documentos para impressão) | `printer` |

Todo conceito novo precisa de um ícone exclusivo desenhado em `components/icon.html`; reutilizar um ícone já atribuído a outro conceito reprova no teste.

Elementos HTML sem classe (`h1`–`h3`, links, listas, `code`, `pre`, inputs, selects e `button`) recebem estilização de base consistente, mantendo legíveis telas de apps que ainda usam marcação simples.

### Linha do tempo do registro

A página de detalhe exibe uma **linha do tempo** unificada com eventos de auditoria e anexos do registro, do mais recente ao mais antigo, limitada a 50 itens ([#185](https://github.com/alaorneto/skeleton/issues/185)):

- **Auditoria:** consultada via `AuditService.history`, exigindo administração da organização ou `TablePermission audit` somada à leitura do registro; exibe apenas os nomes das colunas alteradas.
- **Anexos:** respeitam a autorização do registro alvo.

Novas fontes podem ser conectadas via `skeleton.records.timeline.register_timeline_source`, devolvendo apenas dados que o ator já teria permissão para ver isoladamente.

### Documentos do registro

Numa tabela com `DocumentPolicy`, a página de detalhe ganha a seção **Documentos** ([#1188](https://github.com/alaorneto/skeleton/issues/1188)), carregada como região adiada (`{% deferred_region "documents:record-panel" ... %}`) para não pesar no orçamento da página. Ela lista os 10 documentos mais recentes do registro, com o estado e o selo, e mostra "Emitir documento" a quem tem a `issue_action` da política.

"Emitir documento" é uma página própria em dois passos, sem script: primeiro a escolha do template, por cartões que são links (`?template=<código>`; com um template só, o passo é pulado), depois o título, o número e o texto, num `MarkdownTextarea` que já vem com o corpo-padrão do template. O envio grava o documento e leva à página dele, que acompanha a geração com `{% operation_status %}` até o botão "Baixar PDF" ([emissão](documents.md#emissão)).

### Título e marca no endereço da organização

O título de toda página termina com `· {{ site_name }}` (`<tela> · {{ site_name }}`), nunca com o literal "Skeleton" ([#484](https://github.com/alaorneto/skeleton/issues/484)). `site_name` é fornecido por `organization_shell`: corresponde ao nome público da organização no host `<slug>.<domínio base>` e, nos demais hosts, ao nome do produto da instância ou "Skeleton" ([#598](https://github.com/alaorneto/skeleton/issues/598)).

No host da organização, a marca também aparece nas telas anônimas (login, cadastro, senha, MFA, "sem vínculo"): sem contexto de tenant, `organization_brand` lê o índice `OrganizationSite` (nome, paleta e `/site/logo/`), sem consultar `OrganizationSettings`; dentro do tenant, lê as configurações normalmente, mas usando a URL pública `/site/logo/?v=…`. O layout de entrada (`account/base_entrance.html`) exibe logo ou nome no cartão, o rodapé traz apenas o nome e `<meta name="theme-color">` recebe a cor da marca. Não há templates próprios de 404/500 por organização: respostas de erro do Django seguem sem marca específica da organização.

### Favicon, ícone da organização e manifesto

O favicon padrão do núcleo (`frontend/src/favicon.svg`, na cor padrão da marca) é copiado pelo build (`frontend/scripts/build.mjs`) para `skeleton/web/static/skeleton/web/favicon.svg`, e `npm run check` falha se houver divergência — nunca edite arquivos manualmente em `static/`. `base.html` (incluindo entrada e plataforma) e o layout do setup inserem `<link rel="icon">`.

Em `/o/<org>/settings/`, o administrador pode enviar um ícone PNG quadrado de exatamente 512 × 512 pixels e até 256 KB, validado pelo conteúdo (assinatura PNG e cabeçalho `IHDR`, sem biblioteca de imagem; [#485](https://github.com/alaorneto/skeleton/issues/485)). `organization_icon_url`, exposto por `organization_shell`, aponta para `/site/icon/?v=…` no host da organização e para `/o/<org>/settings/icon/?v=…` (somente membros) no domínio principal; se ausente, vale o favicon padrão. Alterar o ícone atualiza `?v=`. No host da organização, é incluído ainda `<link rel="manifest">` apontando para `/site/manifest.webmanifest` (nome, nome curto de até 12 caracteres, cor e ícone públicos).

### Texto nos templates

Todo texto visível em templates deve passar pelo gettext ([#172](https://github.com/alaorneto/skeleton/issues/172)), tanto no conteúdo entre tags (`{% translate "Salvar" %}`) quanto em atributos visíveis (`alt`, `title`, `placeholder`, `aria-label`). Em argumentos de tags, use `_("…")` (por exemplo, `{% include "…" with label=_("Abrir") %}`). As msgids são escritas em pt-BR e os templates carregam `{% load i18n %}`. Para frases com variáveis, prefira `{% blocktranslate trimmed %}` com nomes simples e cláusula `with` para atributos. Dados dinâmicos (nomes, e-mails, valores de negócio) nunca entram no gettext.

### Regras que não mudam

- Sem scripts inline nem CDN: o JavaScript do Flowbite é servido localmente de `static/skeleton/web/vendor/flowbite-4.0.2/`.
- Degradação graciosa sem JavaScript: menus móveis e menu da conta abrem via `@media (scripting: none)` (variante `noscript:`), e abas de registros voltam a seções empilhadas.
- Abas mantêm semântica ARIA e navegação por teclado (`ArrowLeft`, `ArrowRight`, `Home`, `End`) em `site.js`.
- Toda tela abre com o foco no primeiro campo do formulário, no campo único ou, numa tela só de botões, no botão de ação; numa confirmação irreversível, em "Cancelar" ([foco inicial](#foco-inicial)).
- **Proteção contra envio duplo:** `site.js` bloqueia um segundo envio do mesmo formulário POST até a navegação mudar, aplicando `aria-disabled` aos botões (nunca `disabled`, que omitiria `name`/`value` do botão acionado) e reabilitando ao voltar pelo histórico (`pageshow`). Formulários que devolvem download na mesma página usam `data-allow-resubmit`.
- **Estado de processamento:** o `<button>` que submeteu o formulário recebe `aria-busy="true"`, trocando seu ícone por um anel giratório via CSS; `data-busy-label` troca também o texto (por exemplo, "Gerando o plano…"), recomendado em operações de vários segundos como etapas de atualização. Páginas de espera auto-recarregadas usam `<span class="spinner" aria-hidden="true"></span>` no lugar do ícone de `message info`. Com `prefers-reduced-motion: reduce`, a rotação para, mantendo o feedback textual.
- **Notificações e Tarefas no cabeçalho** ([#1256](https://github.com/alaorneto/skeleton/issues/1256)): dois botões de ícone (`header-icon`), cada um com o contador `counter` no canto, oculto em zero (`counter-empty`) e `"9+"` acima de 9 (`COUNTER_CAP`); a dica (`data-tooltip`) dá o nome no hover e no foco. Nome e quantidade vão em `sr-only`, e o número visível leva `aria-hidden`. No menu do celular, o rótulo aparece ao lado do ícone. `activity-pill` e `activity-count` ficam no CSS só para temas antigos.
- Até 600 px o renderer usa coluna única sem rolagem horizontal; acima disso aplica a grade de 12 colunas (`field-span-1..12`), gerada fora do scanner do Tailwind porque vem do manifesto.

## Formulários

Os formulários seguem o guia de design de formulários (epic [#944](https://github.com/alaorneto/skeleton/issues/944)). Antes de escrever o template, liste os campos (tipo, se é obrigatório, formato e tamanho médio), agrupe-os por contexto e escolha o controle de cada um; os componentes abaixo fazem o resto. Tudo funciona sem JavaScript: o `site.js` só acrescenta comportamento, e o servidor valida sempre.

### Uma página, um formulário

Cada página tem no máximo **um** `<form method="post">` que desenha campos preenchíveis ([#1104](https://github.com/alaorneto/skeleton/issues/1104)):

- **Listas:** mostram os registros e um botão primário **"Novo \<conceito\>"** na barra de ações do cabeçalho (`.toolbar`), levando à página própria de criação; editar abre sua própria página; salvar redireciona de volta à lista (ou ao detalhe) com a mensagem de retorno. Não empilhe vários formulários soltos em sequência nem use `<details class="create-panel">` como padrão de novas telas (a classe permanece no CSS apenas para compatibilidade com telas legadas).
- **Exceções aceitas:** formulários `GET` de filtro (`filter-bar`); a busca global (`header-search` e o formulário da página de busca), que vai por `POST` só para manter o termo fora da URL e não altera nada; ações de linha de um clique (formulário `POST` que envia apenas campos `hidden` e um botão); páginas de confirmação; e editores cujo fluxo é uma única tarefa coesa (ex.: comentários ou painel operacional listado com justificativa).
- **Verificação:** `tests/unit/test_one_form_per_page.py` reprova qualquer template do núcleo com mais de um `<form method="post">` de campos fora da lista de exceções justificadas.

**Anatomia.** Rótulo em cima, controle embaixo e, abaixo do controle, a ajuda ou o erro (com erro, a mensagem ocupa o lugar da ajuda, com ícone, em `errorlist`). O controle com erro leva `aria-invalid="true"` e `aria-describedby` apenas com o `id` da mensagem (`<auto_id>_error`); sem erro, apenas o da ajuda (`<auto_id>_helptext`), nunca um `id` que não está na página. `form-field.html` aplica a regra pelo filtro `field_control` (`skeleton_format`), que preserva um `aria-describedby` declarado no widget; grupos de opções usam a mesma regra no `fieldset`, e o renderer de registros (`skeleton_crud/field.html`) também. Só os campos que **não** são obrigatórios levam "(opcional)" no rótulo; obrigatórios não levam marca (o atributo `required` já é anunciado) e não há legenda "Campos com * são obrigatórios". `hide_marks=True` tira a marca em formulários de um ou dois campos óbvios (login, token do setup). Placeholder nunca substitui o rótulo: serve só para o exemplo do formato (`nome@empresa.com.br`, `0,00`).

**Seções e grade.** Um formulário Django agrupa os campos com o atributo `sections`, e `components/form-fields.html` faz de cada grupo um `<fieldset class="form-section">` com `<legend>`, com os campos na grade de 12 colunas (`form-grid`):

```python
class StorageForm(forms.Form):
    sections = (
        (_("Identificação"), ("name", ("code", 4))),
        (_("Conexão"), ("endpoint", ("port", 3))),
    )
```

Um nome solto recebe a largura natural do tipo; `("campo", N)` fixa a largura. Um terceiro item `{"show_when": "controlador=valor|valor"}` mostra a seção inteira, com a legenda, só para esses valores (como `show_when` para um campo). As larguras naturais ficam em `skeleton/web/form_layout.py`: data 3, hora 2, data e hora 4, número e valor 3, e-mail 6, URL 8, identificador 4, select 6, texto curto pelo `max_length` (até 6 caracteres 2, até 10 3, até 20 4, até 150 6, acima 12), texto longo, grupos de opções e caixas de seleção 12. Os campos são empacotados em linhas que somam 12, e o que sobra numa linha vai para o campo de texto mais variável (nunca para uma data ou um CEP); um campo sozinho na linha ocupa a linha toda. Sem `sections`, um campo por linha, como antes. No renderer declarativo, uma seção de uma coluna usa as mesmas larguras naturais quando o manifesto não declara `col_span`, no modo de edição e no de leitura; seções de duas colunas mantêm 6 e 12, e uma seção sem nome fica sem título (não há mais "Informações gerais"). Até 600 px tudo vira uma coluna.

**Uma linha por parte, colunas alinhadas.** Numa linha com mais de um campo, o rótulo, o controle, a ajuda e o erro de cada coluna começam na mesma altura que os das outras colunas ([#1097](https://github.com/alaorneto/skeleton/issues/1097)). Por isso, num campo mais estreito que a grade (largura menor que 12), cada uma dessas partes ocupa **uma linha só**, nunca quebra:

1. **Escreva curto para caber.** O texto é abreviado na fonte: rótulo com o nome do dado, sem repetir a legenda da seção ("Usuário" na seção "Role de aplicação", não "Usuário (role de aplicação)"); ajuda com uma frase curta que diz o que a pessoa precisa saber para preencher ("Padrão: 5432.", "Vazio: o dia do início."), sem repetir o que o rótulo, o placeholder, a introdução da página ou a mensagem de erro já dizem. Na largura de referência (cartão de 646 px: o setup, ou uma página da organização numa tela de 1024 px com o menu lateral), cabem cerca de 7 caracteres de rótulo por coluna, contando "(opcional)", e 9 de ajuda por coluna, menos 4 (`row_text_budget` em `skeleton/web/form_layout.py`: largura 3 aceita 21 e 23; largura 6, 42 e 50).
2. **Ajuda que não cabe numa frase curta pede uma linha própria.** Uma lista (as regras de senha), um exemplo que não pode ser cortado ou uma instrução essencial vão num campo de largura 12, sozinho na linha, onde o texto quebra normalmente; ou a explicação sobe para a introdução da página. Nunca alargue a ajuda para várias linhas ao lado de outro campo.
3. **Em último caso, reticências.** O que ainda assim não cabe (tela estreita, tradução mais longa, rótulo vindo de um manifesto) é cortado com reticências pelo `site.css`, sem quebrar a linha. "(opcional)" nunca é cortado: o rótulo sai como `<label><span class="field-label">Nome</span> <span class="optional">(opcional)</span></label>` e só o nome encolhe. O texto inteiro continua na página para leitores de tela, o `site.js` o põe no `title` (aparece ao passar o mouse) só quando foi cortado, e a mensagem de erro completa está sempre no resumo do topo (`components/form-errors.html`), por isso toda página com campos lado a lado inclui o resumo.

Uma caixa de seleção que divide a linha fica abaixo da linha dos rótulos, centrada na altura dos outros controles. Campos de largura 12 e telas até 600 px (uma coluna) quebram as linhas normalmente; o valor de um dado no modo leitura (`dd`) também quebra, porque cortar um dado esconderia informação, e só o rótulo (`dt`) fica em uma linha. A regra vale para os quatro desenhos de campo da grade (`components/form-field.html`, `skeleton_crud/field.html`, `value-grid.html` e os filtros em `.section-fields`). Para conferir um formulário de app, `skeleton.web.form_layout.overlong_texts(form)` lista os rótulos e ajudas acima do limite e as ajudas em lista num campo que divide a linha; `tests/unit/test_form_row_texts.py` aplica a conferência a todos os formulários com `sections` do núcleo e das apps first-party.

**Leitura na mesma grade.** O modo visualização de um formulário de app usa as mesmas seções e larguras da edição: `{% include "skeleton/web/components/value-grid.html" with form=form values=valores %}` lê as `sections` do formulário (pela mesma `form_layout`, então edição e leitura nunca divergem) e desenha cada grupo como `<section class="form-section">` com título (`form-section-title`, o mesmo estilo da legenda) e um `<dl class="form-grid value-grid">`, um `.field field-span-N` por dado, com o rótulo (`dt`) em cima, em cor secundária e menor, e o valor (`dd`) embaixo, em qualquer largura. `values` mapeia o nome do campo para o valor já formatado pela página (`moment`, valor monetário, nome de pessoa); sem ele, o campo mostra o próprio valor, com opções pelo rótulo e booleanos como "Sim"/"Não". Valor vazio aparece como "—", e campo de senha nunca aparece. Seções e campos com `show_when` só aparecem quando a regra vale. A grade colapsa como a da edição: até 600 px tudo vira uma coluna. A página continua decidindo o que mostrar, com a autorização da tela; `.meta-list` fica para metadados soltos, fora de formulários.

**Controles** (`skeleton.web.form_widgets`, também para apps):

| Escolha | Controle |
|---|---|
| 2 a 5 opções | `ChoiceCards(descriptions={…}, icons={…})`: radio cards com ícone, título e uma linha que ajuda a decidir, em `fieldset`; a opção sensata vem marcada |
| 6 opções ou mais | `select` (`forms.Select`, `ChoiceField`, `ModelChoiceField`): vira um campo com busca ([listas de escolha](#listas-de-escolha)) |
| Várias escolhas da mesma lista | `select multiple` (`forms.SelectMultiple`, `MultipleChoiceField`): o mesmo campo com busca, e cada escolha vira um chip removível |
| Um campo que só vale para uma escolha | `show_when(campo, "controlador", "valor")`: o campo some enquanto o controlador tem outro valor e perde o `required` enquanto oculto; sem JavaScript fica à vista, e a ajuda diz quando vale |
| Segredo | `SecretInput(purpose="service" \| "new" \| "current")`: nunca volta ao HTML, `autocomplete` certo (credencial de serviço `off`, senha nova `new-password`, login `current-password`) e botão mostrar/ocultar |
| Valor monetário | `MoneyField(currency="BRL")`: aceita `1.234,56`, `1234,56` e `1234.56`, mostra o valor inicial como `1.234,56` e grava inteiros da menor unidade (`skeleton.common.money.parse_localized`, nunca `float`) |
| Valor abaixo do centavo (preço por MB) | `CharField` com `MoneyInput(attrs={"placeholder": "0,0005"})`, lido por `skeleton.common.money.parse_micros(texto, moeda, max_places=6)` em milionésimos da menor unidade e devolvido por `format_micros` ([#1035](https://github.com/alaorneto/skeleton/issues/1035)); vírgula ou ponto como separador decimal, casas demais recusadas no campo, nunca arredondadas |

Use o `type` e o `inputmode` do dado (`EmailField`, `URLField`, `DateField`, `type=time`, `inputmode=numeric` em códigos) e `autocomplete` nos dados da pessoa (`given-name`, `family-name`, `email`, `organization`). Toda `textarea` com `maxlength` ganha contador de caracteres.

**Código de uso único (MFA).** O campo do código nas telas de MFA (entrada, confirmação de identidade e ativação do autenticador, `CodeFieldMixin` em `skeleton/accounts/mfa_forms.py`) leva `class="otp-input"` e `data-otp="6"` (#1118): alto e centralizado, ele mostra o formato do código — seis posições sublinhadas em dois grupos de três, com espaço maior entre os grupos, e cada dígito digitado troca o sublinhado por um asterisco grande. O `site.js` desenha as posições (decorativas, `aria-hidden`) sob o `input`, que continua sendo o controle lido por leitores de tela e enviado, transparente por cima; só dígitos entram, e um código de recuperação (8 dígitos) passa a mostrar dois grupos de quatro. Sem JavaScript, o próprio campo grande com o modelo `___ ___`. O envio nunca é automático ao completar os dígitos.

**Validação.** O servidor valida tudo no envio, devolve a página com status 400, os valores digitados (menos segredos) e a mensagem no campo, que diz o que fazer ("Use vírgula para os centavos…"), nunca só "Valor inválido". O `site.js` mostra as verificações de formato do navegador (tipo, padrão, mínimo e máximo) quando a pessoa sai do campo, nunca enquanto digita nem para um campo vazio, e tira a mensagem assim que o valor fica certo. O resumo `components/form-errors.html` lista os erros com links no topo.

**Ações.** Uma única ação primária por formulário, com verbo e objeto ("Salvar perfil", "Enviar convite", "Emitir token"), e as demais secundárias. O botão de envio nunca fica desabilitado esperando o formulário ficar certo. Formulários de edição com `data-warn-unsaved` avisam ao sair da página com alterações não salvas. Toda ação irreversível passa pela [confirmação](#ações-pela-intenção).

### Pré-requisito ausente em campos de escolha

Quando um campo obrigatório depende de registros ainda inexistentes (por exemplo, um consultório, um tipo de atendimento ou uma agenda), nunca renderize um `<select>` vazio ([#1107](https://github.com/alaorneto/skeleton/issues/1107)). No lugar do controle, exiba o componente `components/missing-prerequisite.html` com o que falta:

- **Quem pode configurar** vê um botão secundário levando ao cadastro daquele pré-requisito (ou ao [assistente de configuração](extending.md#assistente-de-configuração-da-organização)), avaliado **sempre no servidor** segundo a permissão da pessoa na tela de destino — o link nunca concede acesso.
- **Quem não pode configurar** não recebe link algum e vê apenas a orientação de a quem pedir ("Peça a quem administra a organização para cadastrar ….").
- **Formulários de apps:** anexe `MissingPrerequisite(missing=…, action_url=…, action_label=…, ask=…)` ao campo com `require_prerequisite(campo, prereq)` (`skeleton.web.form_widgets`); `components/form-field.html` substitui o controle vazio pelo aviso em largura total (`col_span = 12`).
- **Renderer declarativo:** `skeleton/web/presentation.py` (`form_sections`) aplica o padrão automaticamente a toda chave estrangeira obrigatória (`null=False` e `blank=False`) sem opções autorizadas (`target_queryset(...).exists() == False`). Campos opcionais continuam renderizando normalmente.

### Listas de escolha

Todo `select` de uma página que carrega o `site.js` (o shell do núcleo, o setup e as páginas de apps que estendem `skeleton/web/base.html`), simples ou múltiplo, vira um único campo em que se digita para filtrar e se escolhe na lista logo abaixo ([#996](https://github.com/alaorneto/skeleton/issues/996)). Não há atributo para ligar: basta um `select` com rótulo. Não existe mais uma caixa "Filtrar as opções" separada.

- **O que a pessoa vê.** Clicar no campo ou apertar ↓ abre a lista inteira, com a escolha atual marcada; digitar filtra sem diferenciar maiúsculas, acentos e separadores, por palavras em qualquer ordem ("sao paulo" acha `America/Sao_Paulo`, "silva joao" acha "João Silva"). ↑/↓ e PageUp/PageDown percorrem, Enter escolhe, Esc fecha e volta à escolha anterior, Tab sai sem trocar. Sem resultado, a lista diz "Nenhuma opção encontrada.", e um leitor de tela ouve a quantidade de opções. `optgroup` vira cabeçalho na lista; opção `disabled` aparece e não é escolhível.
- **O que vale.** Só a escolha explícita muda o valor: filtrar não escolhe nada, e o texto digitado sem escolher nunca é enviado (ao sair do campo, volta ao da escolha atual; apagado, escolhe a opção de valor vazio quando a lista tem uma). A opção de valor vazio (`"Selecione"`, `"Todas"`, `"Padrão da instância"`) continua escolhível e aparece como texto de exemplo quando escolhida.
- **Escolha múltipla.** O campo fica livre para buscar; cada escolha vira um chip abaixo dele com botão "Remover", e Backspace no campo vazio tira a última.
- **O `select` continua sendo o controle.** Ele fica oculto, mas mantém `id`, `name`, valor, `required` e `disabled`; é ele que o formulário envia e o servidor valida. O rótulo (`label for`) e o estado de erro do servidor (`aria-invalid`, `aria-describedby`) passam ao campo visível, a mensagem do `required` do navegador aparece no campo visível, e o link do resumo de erros (`#<id do select>`) leva a ele. Mudanças posteriores em `disabled` e `required` (caixa "alterar" da edição em lote, `show_when`) são acompanhadas.
- **O que a app faz.** Usa um `select` comum, com `label for` ou `aria-label`. Para reagir a uma escolha, escute `change` no `select` (o campo dispara `input` e `change` nele). Para mudar o valor por script, altere o `select` e dispare `change` nele, que o campo visível se atualiza. Não crie outro filtro, não esconda o `select` nem acrescente opções depois que a página carregou (a lista é lida uma vez). CSS que depende da escolha pode continuar lendo o `select` (`option:checked`).
- **Sem JavaScript**, o `select` aparece como é, e a página funciona igual.
- **Textos.** Os textos do campo ("Nenhuma opção encontrada.", "Digite para buscar", a contagem e "Remover …") vêm traduzidos nos atributos `data-combobox-*` da tag `<script>` do `site.js` em `skeleton/web/base.html` e `skeleton/setup/base.html`.
- **`SearchSelect` e `SearchSelectMultiple`** continuam aceitos, mas não são mais necessários para a busca: só marcam a lista como longa, e `form_layout` dá ao campo a sobra da linha. Os atributos `data-combobox-label` e `data-combobox-empty` deixaram de existir.
- **Listas longas custam pouco** ([#1167](https://github.com/alaorneto/skeleton/issues/1167)). O Django desenha cada opção com um template; `SearchSelect` e `SearchSelectMultiple` desenham o `select` em Python, com o mesmo HTML, byte a byte, e o mesmo escape. As cerca de 600 opções de fuso horário levavam cerca de 11 ms com os templates e levam 1,6 ms em Python, medidas numa máquina de desenvolvimento. Use um deles em toda lista com centenas de opções. Uma subclasse que troca `template_name` ou `option_template_name` volta ao desenho do Django.
- **Fusos horários.** A lista vem de `skeleton.common.timezones`: `time_zones()` lê o banco de fusos do Python uma vez por processo, `time_zone_choices()` dá os pares para um `ChoiceField`, e `is_time_zone()` valida um valor gravado. Não chame `zoneinfo.available_timezones()` numa requisição: ela percorre o disco a cada chamada.
- **Busca no servidor não foi adotada.** Com o desenho em Python e a lista lida uma vez, a lista inteira continua na página e a busca roda no navegador. Uma lista que dependa do ator e chegue a milhares de opções usa o seletor de referências do gateway, que já busca no servidor.

## Páginas em blocos

As páginas configuráveis pelo administrador — página inicial pública da plataforma, página pública da organização e início interno da organização (epic [#618](https://github.com/alaorneto/skeleton/issues/618)) — são documentos JSON versionados compostos por **blocos estruturados de texto simples** ([#619](https://github.com/alaorneto/skeleton/issues/619)). Não há HTML, Markdown, upload de imagens nem estilos por bloco: todo conteúdo sai com autoescape.

```json
{"version": 1, "blocks": [
  {"type": "hero", "title": "Empresa Exemplo", "subtitle": "Atendimento de segunda a sexta", "login_button": true},
  {"type": "text", "heading": "Quem somos", "body": "Parágrafo um.\n\nParágrafo dois."},
  {"type": "links", "heading": "Links", "items": [{"label": "Blog", "url": "https://exemplo.test/blog"}]}
]}
```

`skeleton.common.page_blocks.validate_page(document, *, kind, known_widgets=frozenset())` é a única função de validação: devolve o documento normalizado (textos com `strip` e padrões preenchidos) ou levanta `ValidationError` indexado por bloco e campo (`blocks.<i>.<campo>` e `blocks.<i>.items.<j>.<campo>`, base 0). O módulo é Python puro (regra R1) e exporta `PAGE_KINDS`, `BLOCK_TYPES`, `FIELDS` (lido pelo editor), `EMPTY_PAGE` e `PageState(document, published, revision)`. Com `allow_empty=True`, aceita documentos vazios de páginas ainda não publicadas.

| Tipo | Campos (com `strip`; limites em caracteres) | Vale em |
|---|---|---|
| `hero` | `title` 1–120 obrigatório; `subtitle` 0–300; `login_button` (padrão `true`, leva ao login) | `platform_home`, `organization_public` |
| `text` | `heading` 0–120; `body` 1–4000 (parágrafos separados por linha em branco) | todos |
| `contact` | `email` 0–254 (e-mail válido); `phone` 0–40 (somente números, espaço e `+ ( ) - .`); `address` 0–300; `hours` 0–300; ao menos um preenchido | todos |
| `links` | `heading` 0–120; `items` de 1 a 10 `{label 1–60, url}`; `url` é `https://…` (até 500) ou caminho local iniciado por `/`, sem `//`, `\`, espaços ou caracteres de controle | todos |
| `apps`, `tasks`, `notifications` | `heading` 0–120 | `organization_home` |
| `widget` | `name`, um [quadro registrado por uma app](extending.md#quadros-do-painel-da-organização) | `organization_home` |

Restrições gerais: `version` igual a `1`; entre 1 e 20 blocos; até 32 768 bytes em UTF-8 serializado; chaves ou tipos desconhecidos e tipos incompatíveis com a página são recusados; caracteres de controle são proibidos (exceto quebra de linha em `body`, `address` e `hours`).

- **Renderização:** `skeleton/web/templates/skeleton/web/pages/blocks.html` inclui `block-<tipo>.html` para cada bloco. Todo texto passa por autoescape (`body|linebreaks`); links externos recebem `rel="noopener noreferrer"`; nenhum template de página contém `style`, `script`, `|safe` ou atributos de evento (`tests/unit/test_page_templates.py`). O botão do `hero` aponta para `account_login`. Visitantes não autenticados veem `pages/public.html`, com a base visual da entrada e maior largura de conteúdo.
- **Editor:** `skeleton/web/page_editor.py` implementa o editor SSR compartilhado, sem JavaScript. Cada página instancia `PageEditor` com seu *store* (`load() -> PageState` e `save(document=, published=, expected_revision=)`), decoradores de autorização, template base e pré-visualização, expondo rotas via `editor_urls(prefixo, nome, view)`: lista de blocos, `preview/`, `publish/`, `blocks/new/?type=…`, `blocks/<i>/`, `blocks/<i>/move/` e `blocks/<i>/delete/` (confirmação em GET, exclusão em POST). Toda mutação exige POST com CSRF e revisão atual: revisão antiga responde 409 ("Esta página foi alterada por outra pessoa. Recarregue para ver a versão atual.") sem gravar; erro de validação retorna 400 com `error-summary` e erros nos campos; campos POST desconhecidos retornam 400. Itens de links são editados em um `textarea`, um por linha no formato `Rótulo | endereço`. A pré-visualização usa exatamente o mesmo template da página publicada.

### Início da organização

O painel inicial da organização (`/o/<org>/`, rota `web:dashboard`; [#624](https://github.com/alaorneto/skeleton/issues/624)) é configurável pelo administrador em **Configuração › Organização › Página inicial** (`/o/<org>/admin/pages/home/`), usando o mesmo editor de blocos. Sem página publicada, vale o padrão `DEFAULT_ORGANIZATION_HOME`: **Aplicativos**, **Minhas tarefas** e **Notificações**. A saída da organização não fica no início: está em **Configuração › Você › Seu vínculo** (`/o/<org>/admin/me/`), aberta a todo membro por "Configuração", no pé do menu lateral. A configuração é única por organização, mas cada membro vê apenas os dados que tem permissão para acessar.

| Bloco | O que mostra |
|---|---|
| `apps` | Cartões das entradas `navigation` dos apps ativos acessíveis ao papel da pessoa (`application_navigation`). |
| `tasks` | Até 5 tarefas abertas atribuídas à pessoa nesta organização (`skeleton/flows/inbox.py`), com link para `flows:tasks`. |
| `notifications` | Até 5 notificações não lidas da pessoa nesta organização (`skeleton/notifications/inbox.py`), com link para `notifications:organization`. |
| `widget` | Um [quadro de app](extending.md#quadros-do-painel-da-organização) (contribuição do encaixe `skeleton.dashboard`), exibido apenas se `visible_widgets` o autorizar; some se a app for desligada ou a porta falhar, e degrada para quadro neutro em caso de erro. |
| `text`, `contact`, `links` | Os mesmos blocos das páginas públicas. |

No editor, o seletor de `widget` lista os quadros visíveis ao administrador, mas a validação aceita qualquer nome registrado para que desativar uma app não invalide a página. A pré-visualização (`…/home/preview/`) renderiza o próprio painel com o rascunho. No layout padrão, o início de um membro executa um número fixo de consultas (`tests/integration/test_organization_home_page.py`).

## Texto formatado (Markdown)

Campos de texto longo podem habilitar **texto formatado**, armazenado em um dialeto pequeno e fechado de Markdown (epic [#827](https://github.com/alaorneto/skeleton/issues/827)). Na [interface declarativa](#campo-formatado-na-interface-declarativa) todo campo de texto longo é formatado por padrão; nas telas próprias do núcleo e das apps o recurso é opt-in por campo: comentários, páginas em blocos e textos de aviso permanecem em texto simples. A API, a exportação CSV, a busca global e a auditoria tratam o valor como texto puro (o próprio Markdown); apenas telas de leitura o renderizam formatado, e a edição usa o [editor](#editor-markdown).

### O dialeto

`skeleton/common/markdown.py` ([#824](https://github.com/alaorneto/skeleton/issues/824)) define o dialeto e o renderiza no servidor com `markdown-it-py`, par Python do `markdown-it` usado no navegador. Os dois lados compartilham as mesmas regras, comprovadas contra o corpus `tests/fixtures/markdown/corpus.json` (`tests/unit/test_markdown.py` e `frontend/tests`).

| Recurso | Sintaxe | HTML |
|---|---|---|
| `emphasis` | `**negrito**`, `*itálico*` (também `__` e `_`) | `<strong>`, `<em>` |
| `underline` | `++sublinhado++` | `<u>` |
| `strike` | `~~tachado~~` | `<s>` |
| `code` | `` `código` `` | `<code>` |
| `heading` | `#`, `##`, `###` (níveis maiores viram o 3) | `<h1>` a `<h3>` |
| `lists` | `- item`, `1. item` | `<ul>`, `<ol>` |
| `quote` | `> citação` | `<blockquote>` |
| `link` | `[rótulo](https://…)` ou `[rótulo](/caminho)` | `<a rel="nofollow noopener noreferrer">` |

Parágrafos (linha em branco), quebras de linha simples (`<br>`), escape com `\` e entidades funcionam sempre. Não são suportados HTML bruto, imagens, tabelas, blocos de código (indentados ou cercados), títulos sublinhados (`===`), linhas horizontais, autolinks nem referências de link: construções desse tipo permanecem como texto comum. Um campo pode habilitar apenas um subconjunto de recursos; a sintaxe de recursos desabilitados também permanece como texto.

- **Segurança:** o servidor nunca recebe nem persiste HTML. O parser roda com HTML bruto desativado, escapando todo `<` e `&`. Links aceitam apenas `https://` (com host) ou caminhos locais (`/…`, nunca `//` nem `\`); qualquer outro esquema (`javascript:`, `data:`, `http:`, `mailto:`) é mantido como texto. O aninhamento é limitado e a entrada tem teto de `MAX_SOURCE_LENGTH` (100 000 caracteres), levantando `MarkdownTooLong` acima disso.
- **Uso em Python** (superfície pública para apps; [API de serviços](service-api.md#superfícies-públicas-do-núcleo-para-apps)):

```python
from skeleton.common.markdown import render_html, to_plain_text

render_html("**a** <b>")  # '<p><strong>a</strong> &lt;b&gt;</p>\n'
render_html("# t", features=["lists"])  # '<p># t</p>\n'
to_plain_text("- **a**\n- b")  # 'a\nb'
```

Nos templates, carregue `{% load skeleton_markdown %}`: `{{ texto|markdown }}` envolve o HTML em `<div class="markdown">` (estilizado em `site.css` para claro e escuro), `{{ texto|markdown:"emphasis,lists" }}` restringe os recursos (use a mesma lista configurada no campo) e `{{ texto|markdown_plain }}` devolve o texto sem marcadores para listas e resumos. Valores persistidos acima do limite saem como texto escapado. Nunca marque texto formatado como seguro (`|safe`, `mark_safe`) por fora destes filtros.

### Editor Markdown

O editor ([#825](https://github.com/alaorneto/skeleton/issues/825)) é fornecido pelo widget `MarkdownTextarea` (`skeleton/web/markdown_widget.py`, [superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps)), pronto para uso em formulários do núcleo ou de apps:

```python
from django import forms
from skeleton.web.markdown_widget import MarkdownTextarea


class AnotacaoForm(forms.Form):
    texto = forms.CharField(widget=MarkdownTextarea(attrs={"rows": 8}))
    resumo = forms.CharField(required=False, widget=MarkdownTextarea(features=["emphasis", "lists"]))
```

O controle subjacente continua sendo um `<textarea>` padrão: sem JavaScript, a pessoa edita o Markdown diretamente e o formulário funciona normalmente. O widget renderiza também um `<template>` com a barra de ferramentas (restrita aos recursos do campo), as abas de modo e o diálogo de link já traduzidos pelo servidor, carregando o módulo `skeleton/web/static/skeleton/web/markdown_editor.js`, que oculta o textarea e monta o editor sobre ele:

- **Visual (padrão):** edição WYSIWYG sem marcadores visíveis (ProseMirror). Colar de processadores de texto preserva negrito, itálico, sublinhado, tachado, títulos, listas, citações e links `https://`, convertendo o restante em texto; texto colado sem HTML é interpretado como Markdown. Atalhos no início da linha (`- `, `1. `, `> ` e `#`) criam listas, citações e títulos.
- **Markdown:** edição com marcadores à vista e realce sintático (CodeMirror 6): em `**negrito**`, texto e asteriscos ficam em negrito com marcadores esmaecidos. `Enter` continua listas e citações, encerrando-as em uma linha só com o marcador.
- **Barra de opções (idêntica nos dois modos):** negrito (`Ctrl+B`), itálico (`Ctrl+I`), sublinhado (`Ctrl+U`), tachado (`Ctrl+Shift+X`), código (`Ctrl+E`), título (`Ctrl+Alt+2`, além de `1` e `3` para os demais níveis), lista com marcadores (`Ctrl+Shift+8`), lista numerada (`Ctrl+Shift+7`), citação (`Ctrl+Shift+9`) e link (`Ctrl+K`, via `<dialog>` que aceita apenas `https://` ou caminho local). No modo Markdown insere/remove marcadores; no visual aplica/remove a formatação, indicando estado ativo conforme a seleção.

O `<textarea>` mantém sempre o Markdown atualizado a cada edição (disparando `input`). Alternar de modo sem editar não modifica o valor; editar no modo visual normaliza o texto para a forma canônica do dialeto (`*itálico*`, `- item`) preservando a formatação. A preferência de modo é salva em `localStorage` (`skeleton.markdown-editor.mode`). Atributos `required`, `rows`, `aria-invalid` e `aria-describedby` são espelhados no editor; campos obrigatórios vazios recebem foco e validação do navegador (além da validação no servidor). Textareas `disabled` ou `readonly` não são aprimorados. A barra de opções (`toolbar`) e as abas (`tablist`) suportam navegação por setas, e a área de edição é um `textbox` associado ao rótulo do campo.

- **CSP:** o módulo é servido da mesma origem sem scripts inline, carregando o modo Markdown sob demanda via `import()` no mesmo diretório. O CSS do CodeMirror usa folhas adotadas (CSSOM) permitidas pela CSP (o build ajusta `style-mod` e falha se o trecho mudar numa atualização). O realce usa classes `tok-*` e o modo visual usa `.markdown`, ambos em `site.css` sobre os tokens do tema. Ao colar HTML, atributos `style` e `on*` são renomeados antes da leitura (`frontend/src/markdown-editor/paste.js`), evitando violações de CSP sem perder a formatação de Google Docs e Word.
- **Como acrescentar um recurso:** a lista é fechada e espelhada entre servidor e cliente. É necessário atualizar o dialeto (`skeleton/common/markdown.py` e `frontend/src/markdown-editor/dialect.js`), o corpus (`tests/fixtures/markdown/corpus.json`), o schema visual (`schema.js`), a conversão (`conversion.js`), o realce (`source-mode.js`), o comando (`commands.js`) e o botão (`TOOL_GROUPS` em `markdown_widget.py`, conferido contra `COMMANDS` por `tests/unit/test_markdown_widget.py`). Valide com `npm test` em `frontend/` e `tests/unit/test_markdown.py`.

### Campo formatado na interface declarativa

Na [interface declarativa](application-admin-ui-plan.md#5-formulário-e-detalhe-padronizados), um `TextField` ou `CharField` pode declarar `"widget": "markdown"` ([#826](https://github.com/alaorneto/skeleton/issues/826)), aceitando opcionalmente `markdown_features` (lista não vazia de recursos sem repetição; padrão: todos) e `rows`:

```json
{"name": "body", "label": "Texto", "widget": "markdown", "markdown_features": ["emphasis", "lists", "link"], "rows": 8}
```

O formulário utiliza `MarkdownTextarea` com esses recursos; a página de detalhe e campos somente leitura renderizam o HTML no servidor com a mesma lista; a listagem exibe texto plano via `to_plain_text`, truncado como os demais campos. O widget exige o piso `MARKDOWN_WIDGET_CORE_MINIMUM` (0.9.0) em `compatibility.skeleton`: `package build` aplica o piso e a validação recusa versões inferiores. Declarar `markdown_features` sem o widget, informar recursos desconhecidos ou repetidos, ou aplicar o widget a campos não textuais é recusado tanto na validação pura quanto em `skeleton.E013`.

Campos de texto longo usam o editor mesmo sem declarar `markdown` ([#1181](https://github.com/alaorneto/skeleton/issues/1181)): `"widget": "textarea"` (em `TextField` ou `CharField`) e um `TextField` sem widget, inclusive quando a tabela não declara `form`, valem como `markdown` com todos os recursos no formulário, no detalhe e na listagem, sem exigir piso de núcleo. Para restringir os recursos, declare `markdown` com `markdown_features`. Continuam em texto simples os campos só de escrita (fora de `read_fields`, como segredos), os campos com `choices` e os demais widgets (`text`, `json` e outros). Um texto simples já gravado continua legível, porque o dialeto preserva as quebras de linha, mas linhas iniciadas por `-`, `#`, `>` ou `1.` passam a aparecer como listas, títulos ou citações.

O exemplo `notes` demonstra o uso no campo de texto da anotação ([#830](https://github.com/alaorneto/skeleton/issues/830)): `examples/notes/manifest.json` configura `body` com `"widget": "markdown"` (todos os recursos), exibe o campo na lista e exige núcleo `>=0.9.0`.

## Django admin

Não existe interface do Django admin: toda a administração da plataforma usa views explícitas em `/platform/`, compartilhando o mesmo shell, componentes e tokens do restante do site. O pacote `django.contrib.admin` permanece instalado apenas como dependência técnica (modelo `LogEntry` e migrations históricas que concedem privilégios em `django_admin_log`) via `SimpleAdminConfig`, sem autodiscover, site ou rotas; `/admin/…` retorna 404.

## Build do CSS

```text
frontend/
  package.json, package-lock.json   versões fixas (Tailwind 4.3.5, Flowbite 4.0.2, IBM Plex Sans 5.3.0)
  src/tokens.css                    tokens compartilhados
  src/site.css                      interface SSR (base, componentes, grade do renderer)
  src/markdown-editor/              editor de texto formatado (CodeMirror 6, ProseMirror, markdown-it), empacotado com esbuild
  tests/                            testes do editor (npm test)
  scripts/build.mjs                 build e verificação
skeleton/web/static/skeleton/web/
  site.css                          saída compilada e minificada (versionada)
  markdown_editor.js                editor de texto formatado: src/markdown-editor e bibliotecas, em módulos ES
  markdown_editor-*-<hash>.js       pedaços do editor (o modo Markdown, carregado só quando aberto)
  markdown_editor.LICENSES.txt      versão e licença de cada biblioteca empacotada no editor
  vendor/flowbite-4.0.2/            flowbite.min.js + LICENSE.md
  vendor/ibm-plex-sans-5.3.0/       woff2 (normal e itálico) + LICENSE
  vendor/VENDOR.json                versões, licenças e SHA-256 dos arquivos vendorizados
```

```sh
cd frontend
npm ci --ignore-scripts      # instala exatamente o lockfile, sem scripts de instalação
npm run build                # gera site.css, o editor de texto formatado e copia os assets vendorizados
npm run check                # falha se static/ estiver desatualizado em relação às fontes
npm test                     # testes do editor de texto formatado
```

Execute `npm run build` sempre que alterar `frontend/src/` **ou templates**: o Tailwind gera apenas as classes encontradas nos templates do núcleo (`skeleton/**/templates`, verificado por `tests/unit/test_css_sources.py`), `skeleton/contrib`, `skeleton/web/static/skeleton/web/*.js`, `skeleton/system/app_template/*.html-tpl` e `examples/notes/templates`. Versione os artefatos gerados junto com a alteração.

Templates de apps derivadas em `applications/` não são varridos porque o CSS integra o wheel do núcleo. Utilize neles as classes de componente listadas acima e utilitários já presentes no núcleo — utilitários inéditos do Tailwind não existirão em `site.css`. Estilos próprios de uma app devem ficar em arquivo estático da própria app, incluído via bloco `extrahead` e apoiado nas variáveis `--color-*` dos tokens.

- O source map do Flowbite não é distribuído; o build remove `sourceMappingURL` para evitar falhas de `ManifestStaticFilesStorage` durante `collectstatic`.
- `overrides` em `package.json` impedem que dependências transitivas do Flowbite puxem outra versão do Tailwind.
- Para atualizar Flowbite, Tailwind ou IBM Plex Sans: atualize a versão em `package.json`, execute `npm install --ignore-scripts`, ajuste o caminho versionado em `skeleton/web/templates/skeleton/web/base.html`, `skeleton/web/templates/skeleton/portal/base.html` e `tokens.css` (o build recusa referências à versão antiga), rode `npm run build` e revise as telas.
- As bibliotecas do editor (CodeMirror, ProseMirror, markdown-it e dependências — todas MIT, exceto `entities`, BSD-2-Clause) são empacotadas em `markdown_editor*.js`; `VENDOR.json` registra cada uma com `bundled_in` e `markdown_editor.LICENSES.txt` reúne as licenças. O bundle principal (modo visual, ~120 KB comprimido) só carrega em páginas com campo formatado; o modo Markdown (CodeMirror, ~100 KB comprimido) fica em chunk separado com hash no nome, importado apenas quando aberto. Todos os arquivos ficam abaixo do teto de 500 KB do hook `check-added-large-files`.

O job `assets` do CI executa `npm ci --ignore-scripts`, `npm run check` e `npm test`; veja [testes](testing.md#integração-contínua).
