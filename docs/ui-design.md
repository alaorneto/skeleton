# Interface SSR: linguagem visual, tokens e build do CSS

A interface do Skeleton é renderizada no servidor com templates Django. O sistema visual usa **Tailwind CSS 4** e componentes do **Flowbite 4** (navbar, dropdown, collapse, tabs, breadcrumb, cards, tabelas, alertas, badges e paginação). O CSS é **compilado e versionado** dentro do pacote: o wheel não depende de Node em runtime e nenhum asset é carregado de CDN.

Este guia especifica a arquitetura em três camadas, os fundamentos visuais, os componentes reutilizáveis, os padrões de tela e o processo de build da interface do Skeleton, alinhados ao **sistema de design v6** (epic [#1280](https://github.com/alaorneto/skeleton/issues/1280), documentação em [#1274](https://github.com/alaorneto/skeleton/issues/1274)). Ele não altera o contrato de segurança: formulários, CSRF, CAS, autorização e autoescape seguem exatamente [arquitetura](architecture.md) e [extensão](extending.md).

## Arquitetura em três camadas (v6)

O sistema de design divide-se em três camadas ordenadas por estabilidade. A camada superior usa a inferior e nunca a redefine:

1. **Base (núcleo Skeleton):** neutros, os cinco tons de estado, a paleta categórica de oito matizes, tipografia (IBM Plex Sans em caixa de frase), escala de espaço, raios, alvos (Lei de Fitts), todos os componentes e seus estados, padrões de tela e o casco do aplicativo (trilho, seletor de contexto, busca global, cabeçalho e gaveta móvel). Tudo que existe tanto na administração da plataforma quanto nos produtos derivados mora na base e tem uma forma só.
2. **Tema:** os únicos valores que um produto troca — **12 tokens de cor** (7 de marca + 5 de identidade), o **logo** e o **nome**. Neutros, tons de estado, paleta categórica, tipografia, espaço, raios e forma dos componentes são fixos na base e não pertencem ao tema ([criar e publicar um tema](themes.md)).
3. **Extensão de produto:** itens e grupos do trilho (sempre por assunto, nunca por suíte), rótulo do contexto (por exemplo, "Clínica"), abas e visões de cada área, componentes de domínio montados exclusivamente com peças e tokens da base, vocabulário de situações mapeado nos cinco tons fixos e significado das oito cores da paleta categórica. Se uma necessidade também fizer sentido na plataforma ou em outro produto, ela entra na base.

## Direção visual: "Cobalto e Ardósia" (Base Skeleton)

### Neutros fixos da base

Os neutros (ardósia fria no claro e ardósia noturna no escuro) são fixos na base em qualquer tema:

| Papel | Nome v6 | Claro | Escuro | Uso |
|---|---|---|---|---|
| Chão da página | `ground` (`canvas`) | `#FAFBFD` | `#0A0C12` | fundo da página (`body`) |
| Superfície | `card` (`neutral-primary-soft`) | `#FFFFFF` | `#11141C` | cartões, cabeçalho, tabelas e campos |
| Superfície auxiliar | `wash` (`neutral-secondary-soft`) | `#F1F5F9` | `#1B2030` | trilhos, hover neutro, esqueletos e divisórias internas |
| Cabeçalho de tabela | `table-head` (`table-head`) | `#ECF1F6` | `#1C2333` | fundo estrutural do `thead`, distinto das linhas de dados |
| Realce de linha | `row-hover` (`row-hover`) | `#F5FAFA` | `#162029` | hover/zebra de linha de tabela (cinza claro azul-esverdeado) |
| Divisórias | `line` (`default`) | `#E2E8F0` | `#2A3142` | bordas estruturais de cartões, tabelas e divisórias |
| Contorno de controle | `edge` (`default-medium`) | `#7C8BA1` | `#64748B` | bordas de inputs, selects e botões secundários |
| Texto secundário | `secondary` (`body-subtle`) | `#5B6B82` | `#94A3B8` | metadados, descrições, rótulos e cabeçalhos auxiliares |
| Desabilitado | `disabled` (`fg-disabled`) | `#5E6D82` | `#8B9BB2` | texto de controle desabilitado (contraste WCAG AA >= 4,5:1) |
| Apoio forte | `strong` (`default-strong`) | `#475569` | `#CBD5E1` | texto de apoio forte e hover de bordas de controle |
| Tinta principal | `body` / `heading` | `#0F172A` | `#E2E8F0` / `#F1F5F9` | títulos e corpo de texto |

### Marca e identidade (os 12 tokens que o tema troca)

A **cor de marca** entra apenas no que se clica (botão primário, links, foco, item ativo do trilho, aba ativa, opção escolhida e contadores). A **cor de identidade** entra apenas em avatares, ladrilhos de ícone, medidores e séries secundárias/concluídas de gráficos — nunca em algo clicável.

| Token (v6) | Uso | Cobalto e Ardósia (Skeleton) |
|---|---|---|
| `marca` | Botão primário, foco, item ativo, contador | `#3859ED` |
| `marca-hover` | Hover e active do botão primário | `#2D49D0` |
| `link` | Links, abas ativas, trilha clicável | `#2D49D0` |
| `marca-tinta` | Texto sobre a névoa da marca | `#253CA8` |
| `marca-névoa` | Fundo do item ativo, cartão escolhido e botão suave | `#F1F5FF` |
| `marca-névoa-linha` | Borda do chip ativo e do botão suave | `#C7D8FF` |
| `foco` | Anel de foco (2 px, afastamento de 2 px); num campo, a própria borda passa a 2 px, sem anel | `#3859ED` (escuro `#759AFF`) |
| `identidade` | Avatar e ladrilho de ícone | `#334155` |
| `identidade-névoa` | Fundo do avatar e do ladrilho | `#EEF2F7` |
| `identidade-linha` | Série concluída em faixas | `#CBD5E1` |
| `identidade-média` | Medidores e série secundária | `#64748B` |
| `identidade-suave` | Série terciária | `#94A3B8` |

### Cinco tons de estado fixos da base

Os cinco tons de estado têm significado único e **não acompanham o tema** (por exemplo, um tema verde não pode confundir "Em andamento" com "Feito"; valores conferidos contra `design/tools/tokens.py` por `tests/unit/test_design_tokens.py`, [#1275](https://github.com/alaorneto/skeleton/issues/1275)):

| Tom | Significado | Claro (fundo / texto / borda) | Escuro (fundo / texto / borda) |
|---|---|---|---|
| **Feito** (`success`) | Concluído, pago, ativo, confirmado | `#DCFCE7` / `#14532D` / `#BBF7D0` | `#052E16` / `#86EFAC` / `#14532D` |
| **Em andamento** (`info` / `brand` legado) | Acontecendo agora; informação neutra | `#EFF6FF` / `#1E40AF` / `#BFDBFE` | `#0F1F3D` / `#93C5FD` / `#1E3A8A` |
| **Atenção** (`warning`) | Pede ação de uma pessoa; pendente | `#FEF3C7` / `#92400E` / `#FDE68A` | `#3B2A06` / `#FBBF24` / `#78350F` |
| **Falha** (`danger`) | Recusado, bloqueado, irreversível | `#FEE2E2` / `#991B1B` / `#FECACA` | `#3F0D0D` / `#FCA5A5` / `#7F1D1D` |
| **Neutro** (`neutral`) | Rascunho, agendado, inativo, encerrado | `#F8FAFC` / `#0F172A` / `#E2E8F0` | `#0D1018` / `#E2E8F0` / `#2A3142` |

### Paleta categórica fixa da base

Oito matizes fixos para distinguir categorias por um **ponto ao lado do nome**, nunca por fundo nem faixa lateral ([#1275](https://github.com/alaorneto/skeleton/issues/1275)); o significado de cada matiz pertence à extensão do produto:

- `blue` `#2563EB` · `green` `#16A34A` · `amber` `#D97706` · `red` `#E11D48` · `purple` `#7C3AED` · `teal` `#0D9488` · `gray` `#64748B` · `pink` `#DB2777` (com variantes clareadas no modo escuro).

- O matiz 268 (entre azul e índigo) mantém sobriedade e convive bem com o botão oficial gov.br (`#1351b4`).
- Contraste medido (WCAG 2.2 AA para texto pequeno): branco sobre `brand` 5,5:1; `fg-brand` sobre branco 7,1:1; `fg-brand` escuro sobre superfície 10:1; `body-subtle` sobre o fundo 4,6:1 (claro) e 7:1 (escuro).
- Links no meio de parágrafos são sublinhados, para que a cor não seja o único indicador.

Esses valores vivem em `frontend/src/tokens.css`, que define as escalas primitivas (`cobalt-*`, `ink-*`) e o mapeamento semântico do Flowbite 4. A escala `--color-cobalt-*` é o ponto de troca da marca tanto no build quanto em tempo de execução, via tema ativo da instância ([marca e tema da instância](#marca-e-tema-da-instância)), que redefine a escala inteira em folha própria sem rebuild. Por isso, o `site.css` compilado preserva `--color-brand: var(--color-cobalt-600)` e os demais tokens da marca como referências à escala (`tests/unit/test_appearance_themes.py` verifica isso). Cada cor de `design/tools/tokens.py` (a fonte da biblioteca `design/skeleton.figcraft`) tem o mesmo valor em `tokens.css`, nos dois modos; `tests/unit/test_design_tokens.py` reprova a divergência ([#1275](https://github.com/alaorneto/skeleton/issues/1275)).

### Marca por organização

Em **Configuração › Geral** (`/o/<org>/settings/`), o administrador escolhe nome de exibição, cor primária, idioma, fuso e expediente; identificador, logo e ícone ficam em cartões que mostram o que está em uso e levam à página de cada um ([#168](https://github.com/alaorneto/skeleton/issues/168), [#1489](https://github.com/alaorneto/skeleton/issues/1489)). A mesma tela inclui a seção **Endereço próprio** ([#480](https://github.com/alaorneto/skeleton/issues/480)), no mesmo formulário e botão de salvar: quando o domínio base está configurado e o slug é um rótulo DNS válido, mostra o endereço resultante, o aviso do que se torna público e a opção **Usar um endereço próprio**; caso contrário, informa apenas o motivo.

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

Para criar um tema a partir de um sistema de design, siga [criar e publicar um tema](themes.md). No contrato v6, um tema de produto troca apenas os **12 tokens de cor** (7 de marca + 5 de identidade), o logo e o nome, herdando os fundamentos da base; o **contrato técnico estável para CSS personalizado** no núcleo inclui:

- tokens `--color-*` (escalas `cobalt-*` e `ink-*` e tokens semânticos de marca e identidade `--color-brand*`, `--color-fg-brand*`, `--color-focus`, `--color-identity*`; neutros e tons de estado são fixos da base na v6), `--radius-base`, `--radius-card`, `--radius-marker`, `--font-sans` e `--font-body`;
- tokens de estilo ([#1255](https://github.com/alaorneto/skeleton/issues/1255); os padrões da base são os da v6 desde [#1275](https://github.com/alaorneto/skeleton/issues/1275)): `--label-transform` e `--label-tracking`, `--nav-active-mark` e `--nav-active-bg`, `--row-height` e `--row-height-dense`, `--icon-stroke`, `--location-color`, `--tab-*` e `--segmented-*`;
- classes de componente documentadas nesta página (`.card`, `.btn`, `.btn-primary`, `.btn-secondary`, `.btn-soft`, `.btn-danger`, `.btn-danger-outline`, `.btn-ghost`, `.btn-icon`, `.badge*`, `.counter`, `.attention-dot`, `.activity-pill`, `.header-shortcuts`, `.spinner`, `.danger-zone*`, `.create-panel`, `.message` + `.info`, `.alert*`, `.page-header`, `.page-eyebrow`, `.page-description`, `.sidebar*`, `.link-tabs`, `.segmented`, `.filter-chips`, `.filter-row`, `.table-scroll`, `.table-stack`, `.table-dense`, `.form-stack`, `.form-actions`, `.error-summary`, `.app-header`, `.app-footer`, e desde [#1279](https://github.com/alaorneto/skeleton/issues/1279) `.search-field`, `.consequences`, `.confirm-dialog`, `.side-panel`, `.sidebar-toggle`, `.record-history`, `.skeleton-block`, `.load-error`, `.live-status`, `.category`, `.slot`, `.day-timeline`, `.confirm-checks`, `.with-aside`, `.form-actions-end`, `.header-drawer-toggle`, `.drawer-quick` e `.empty-icon`).

Classes utilitárias do Tailwind e a estrutura interna dos templates não são contrato estável e podem mudar entre versões.

### Modo escuro

Cada pessoa pode escolher **Claro**, **Escuro** ou **Seguir o sistema** (padrão), sem JavaScript, sem flash de tema e compatível com CSP (epic [#667](https://github.com/alaorneto/skeleton/issues/667)):

- **Onde escolher:** em `/profile/` (campo "Tema") e no menu da conta no cabeçalho, via três botões de envio em um `<form method="post">` para `/me/appearance/` (com CSRF e revisão do perfil; o formulário nunca transporta URL de retorno — a volta usa `Referer` apenas se for do mesmo host, senão `/profile/`). Revisão desatualizada não grava e exibe aviso. O seletor só é exibido em respostas que possuem token CSRF.
- **Onde fica:** `UserProfile.color_scheme` (`""`, `light` ou `dark`) é a fonte de verdade. O cookie `sk_color_scheme` (`light` ou `dark`, `HttpOnly`, `SameSite=Lax`, validade de 1 ano, no domínio do cookie de sessão) espelha a escolha para telas pré-login e pós-logout no mesmo navegador. `skeleton/web/color_scheme.py` resolve a precedência perfil → cookie → sistema, e `ColorSchemeMiddleware` preenche `request.color_scheme` e sincroniza o cookie fora de `/api/`.
- **Como é aplicado:** `<html data-color-scheme="light|dark">` é emitido somente quando o modo é forçado, acompanhado por `<meta name="color-scheme">` (`light`, `dark` ou `light dark`). Em `frontend/src/tokens.css`, o variant `dark` casa `[data-color-scheme=dark]` ou, dentro de `@media (prefers-color-scheme: dark)`, elementos fora de `[data-color-scheme=light]`, sempre envolvidos em `:where()` para preservar a especificidade de `:root`. Nunca use a classe `dark`, pois ela ativaria o bloco `.dark` do Flowbite.
- **Tema e marca:** a folha do tema recebe `&scheme=` ([aparência](appearance.md#rotas-públicas)) e o `<style>` da organização passa pela mesma substituição de consultas `prefers-color-scheme` (`skeleton/appearance/color_scheme.py`), permitindo que temas continuem usando `@media (prefers-color-scheme: dark)` normalmente.
- **Seguem o sistema:** páginas de erro (sem contexto), setup, manutenção e e-mails.

### Tipografia

- **IBM Plex Sans Variable** (OFL 1.1), auto-hospedada em `static/skeleton/web/vendor/ibm-plex-sans-5.3.0/` (subsets `latin` e `latin-ext`, normal e itálico verdadeiro, pesos 100 a 700, `font-display: swap`), sem requisições externas. O desenho distingue claramente `l`, `I` e `1`. Na v6, a família é fixa na base para todos os papéis; a hierarquia vem apenas de peso (400, 500, 600) e tamanho. Os shells (`base.html`, portal e páginas de erro) pré-carregam o arquivo `latin` normal com `<link rel="preload" as="font" crossorigin>` e o mesmo endereço do manifesto que `site.css` usa ([#1225](https://github.com/alaorneto/skeleton/issues/1225), `components/font-preload.html`): o texto aparece na fonte final sem esperar o CSS. Um tema legado que troca a fonte não a pré-carrega ([temas](themes.md#fontes)).
- Monoespaçada do sistema (`ui-monospace`, Cascadia Mono, SF Mono…) para UUIDs, digests, tokens e códigos.
- **Escala tipográfica (v6, caixa de frase e números tabulares, [#1275](https://github.com/alaorneto/skeleton/issues/1275)):**
  - Título da página (`h1`): `28/36` semibold (`-0,4 px` / `-0,015em`; `24/32` no celular).
  - Título de bloco (`h2`): `18/28` semibold (`-0,3 px`).
  - Título de seção: `17/24` semibold.
  - Número de indicador: `24/32` semibold tabular.
  - Descrição da página: `15/22` em cor secundária.
  - Corpo: `14/20` (botões e links em peso `500`).
  - Rótulo (campos, metadados, títulos de grupo): `13/18` em **caixa de frase**, sem maiúsculas nem tracking aberto.
  - Legenda, pílulas e **cabeçalho de tabela**: `12/16` (cabeçalho de tabela em peso `600`, caixa de frase).
- Campos de entrada usam `16 px` no celular (evitando zoom automático no iOS) e `14 px` a partir de 640 px.

### Espaçamento, forma e profundidade

- **Ritmo de espaço (grade base de 4 px, Gestalt):** `6 px` entre rótulo e campo (e campo e ajuda); `12 px` entre botões e entre cartões de escolha; `16 px` entre campos, calha da grade e distância da barra de filtros à tabela; `24 px` entre título/abas e conteúdo e margem interna dos cartões; `32 px` entre blocos e do cabeçalho à primeira seção; `48 px` de respiro no fim da página. Contêiner máximo de 1280 px com gutter de 16/24/32 px.
- **Alvos de toque e clique (Lei de Fitts):** botão e campo `40 px`; controle da barra de filtros e botão de ícone `36 px`; ação dentro de linha de tabela e chip `32 px`; linha de tabela inteira clicável `52 a 60 px`; cartão de escolha `72 px`; **qualquer alvo no celular com no mínimo `44 px`**.
- Cabeçalho de página padrão (`.page-header`): trilha clicável (`breadcrumbs` ou `page-eyebrow`) → `h1` → descrição de uma frase → espaçamento de 32 px (24 px no celular) até o conteúdo; ação principal à direita no desktop e abaixo no celular.
- **Raios (v6):** marcador `6 px`, controles `8 px` (`rounded-base`), cartões `12 px` (`rounded-card`), pílulas, contadores e avatares totalmente redondos (`9999 px`).
- Profundidade construída por bordas de `1 px` e contraste entre chão (`#FAFBFD`) e cartão branco (`#FFFFFF`), com sombra sutil (`shadow-card`) apenas como hairline no claro (desligada no escuro) e sombra elevada (`shadow-pop`) reservada para elementos flutuantes (menus, paletas e diálogos).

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

Três níveis, cada um com forma própria, nunca dois níveis parecidos ([#1258](https://github.com/alaorneto/skeleton/issues/1258)):

1. **Nível 1 — Abas da página (`link-tabs`):** abas sublinhadas (linha de base de 1 px, sublinhado de 2 px em tom mais claro da marca ao passar o mouse e de 3 px na cor da marca na aba atual, com ícone e contador opcional; até 7 abas por página, excedente em "Mais") mudam a página dentro da área.
2. **Nível 2 — Segmentado (`segmented`):** trilho neutro com opção ativa em cartão branco troca a visão dentro da aba. Com seis ou mais visões no segundo nível, usa-se subnavegação lateral da própria tela em vez de outra fileira.
3. **Nível 3 — Chips de filtro (`filter-chips`):** chips de 32 px filtram a lista (até 4 opções viram chips; acima disso, controle de filtro de 36 px na barra de lista).

A interface divide-se em áreas distintas, sempre identificáveis pelo casco único (trilho, seletor de contexto e cabeçalho):

| Área | Entrada | Conteúdo |
|---|---|---|
| Organização (`/o/<org>/…`) | **Seletor de contexto** no topo do trilho | Trilho com **Início**, **Tarefas** e as entradas dos apps ativos agrupadas **por assunto** (de 2 a 5 itens por grupo, nunca por suíte; aplicativo não contratado não aparece; [#1276](https://github.com/alaorneto/skeleton/issues/1276)), cada uma com o número do que espera a pessoa quando há ([#1483](https://github.com/alaorneto/skeleton/issues/1483)), e **Configuração** fixo no pé do trilho para todo membro. Item ativo com marca de 3 px na borda inicial. No cabeçalho, da esquerda para a direita: busca global (`Ctrl K`) encostada na divisória do trilho e quatro botões de ícone de 36 px na ordem fixa **Avisos, Tarefas, Ajuda e Conta** ([#1278](https://github.com/alaorneto/skeleton/issues/1278)) |
| Configuração (`/o/<org>/admin/`) | "Configuração", no pé do trilho | Organizada como `/platform/` ([#1323](https://github.com/alaorneto/skeleton/issues/1323)): o trilho lista **áreas** e as telas irmãs de uma área são as **abas** dela. Em toda rota da área (`SETTINGS_ROUTE_NAMES` e telas de configuração das apps e suas sub-rotas), o trilho traz "Voltar para a organização", **Visão geral** e **Você** (Seu vínculo, em `/o/<org>/admin/me/`, com a saída da organização e os links para Suas notificações e Sua conta, páginas pessoais que valem em todas as organizações) e, sob os títulos, **Organização**: Geral (Geral, Domínios próprios quando habilitado, Página pública, Página inicial), Comunicação (Notificações, com `notifications.manage`; Modelos de documento, com `documents.manage`) e Plano e consumo (Consumo; Cobrança, somente com `SKELETON_BILLING_ENABLED`); **Pessoas e acesso**: Pessoas (Membros, Convites, Solicitações, Links de ingresso, com links para Papéis de membros e Pessoas externas), Grupos (com links para os membros e os papéis de grupos), Papéis e permissões (Papéis, Acessos a um registro, com link para Permissões de tabelas) e Segurança (Entrada, Domínios de e-mail, Dois fatores, Provedores de login); e, por último, **Avançado**, o que se ajusta raramente: Aplicativos (com o botão "Configuração inicial" quando apps efetivas registram passos do assistente), Fluxos (Catálogo, Rascunhos, Operação, Ausências), Dados e histórico (Registros, Importações e exportações, Auditoria) e Integrações (Webhooks, Contas de serviço). As [seções que as apps declaram](extending.md#seções-e-áreas-da-configuração) ficam acima de **Pessoas e acesso**, e então **Organização** vem depois dela ([#1483](https://github.com/alaorneto/skeleton/issues/1483)). As telas de app fora dessas áreas são abertas por **Aplicativos** ([telas das apps nas áreas de configuração](application-admin-ui-plan.md#2-grupo-automático-de-configuração)). Quem não administra nada vê só **Você**: "Configuração" leva direto a Seu vínculo, sem visão geral. Cada aba aparece apenas para quem passa em sua porta, e a área sem abas visíveis sai do trilho. O trilho marca a área com `aria-current` e as abas marcam a tela (numa tela de app ou em suas sub-rotas, a área dela ou Aplicativos); acima do título, a linha de contexto diz "Seção · Área" |
| Administração da plataforma (`/platform/…`) | **Seletor de contexto** no topo do trilho (somente `staff` + `superuser`; não há link solto "Plataforma" no cabeçalho; [#1276](https://github.com/alaorneto/skeleton/issues/1276)) | Views próprias em `skeleton/web/platform`, organizadas em **10 áreas** no trilho com abas por área (`Q1`, [#1277](https://github.com/alaorneto/skeleton/issues/1277)); cada área e aba aparece só para o papel autorizado e grupos vazios somem |
| Ajuda e suporte (`/o/<org>/help/`, `/help/`) | Botão **Ajuda** no cabeçalho de toda tela (e na linha utilitária da gaveta móvel): numa organização, onde a central de Ajuda registrada está efetiva; fora dela (conta, lista de organizações, plataforma), para quem tem algum artigo para ler. `/platform/help/` redireciona para `/help/` ([#1328](https://github.com/alaorneto/skeleton/issues/1328)) | Uma Ajuda por pessoa: os mesmos artigos em toda tela, das apps das organizações dela e, para quem tem papel da plataforma, os da plataforma. Documentação pesquisável, artigos sobre a página de onde a pessoa veio (`?from=<nome da rota>`, nunca um endereço) e abertura/acompanhamento de chamados de suporte (`T41`–`T44`; [#1278](https://github.com/alaorneto/skeleton/issues/1278)). As rotas são do núcleo e o conteúdo, da app que registrou a central ([artigos de ajuda e central de Ajuda](extending.md#artigos-de-ajuda-e-central-de-ajuda)) |
| Minha conta | Botão **Conta** no cabeçalho | Trilho próprio (`components/account-sidebar.html`, [#1300](https://github.com/alaorneto/skeleton/issues/1300)) com o seletor de contexto no topo (a conta atual e, no painel, as organizações e a plataforma) e quatro grupos ([#1483](https://github.com/alaorneto/skeleton/issues/1483)): **Minha conta** (Perfil, Notificações, E-mail), **Segurança** (Senha, Dois fatores, Dispositivos), **Privacidade** (Seus dados) e **Avançado** (Tokens de API). Cada tela tem o cabeçalho de página da base e o conteúdo em cartão: `account/base_manage.html` leva o primeiro `<h1>` da tela (e o `<p class="page-description">` logo depois) para o cabeçalho, inclusive nas telas do allauth (tag `{% account_page %}`) |
| Página inicial pública (`/` sem login) | Raiz do host da plataforma | [Landing page](landing-pages.md) escolhida em `/platform/appearance/home/`, com documento e desenho próprios, ou a página em blocos no layout `pages/public.html` com a marca da instância; sem página publicada, redireciona ao login |

**Organização do menu da plataforma (`/platform/…`, v6 `Q1`, implementação em [#1277](https://github.com/alaorneto/skeleton/issues/1277)):**

O trilho da plataforma reduz os 23 links anteriores para **10 áreas de trabalho** (Visão geral e Avisos no topo e dois grupos, **Gestão** e **Operação**, com até 4 itens cada), levando as páginas irmãs para abas de nível 1 e as visões internas para segmentado de nível 2 (eliminando a duplicidade de dois links chamados "Atualizações"):

| Grupo | Área no trilho | Abas de nível 1 |
|---|---|---|
| *(topo)* | **Visão geral** | — |
| *(topo)* | **Avisos** (número de não lidos) | Caixa · Comunicados · Tipos de aviso |
| *(topo)* | **Chamados** (número à espera da plataforma), quando há um [canal de suporte](extending.md#artigos-de-ajuda-e-central-de-ajuda) | — |
| **Gestão** | **Organizações** | Organizações · Política das novas · Domínios |
| **Gestão** | **Identidade** | Usuários · Provedores de identidade · Pedidos de eliminação |
| **Gestão** | **Aplicativos** | Instalados · Pacotes · Atualizações · Clientes nativos |
| **Gestão** | **Cobrança** | Contas em atraso · Vouchers · Contas de provedor |
| **Operação** | **Instância** (número de atualizações disponíveis) | Atualizações do núcleo · Jobs · Nós · Aparência · Fluxos · Configuração |
| **Operação** | **Dados** | Catálogo de tabelas · Armazenamento · Auditoria global |
| **Operação** | **Integrações** | Clientes da API · Instâncias remotas |
| **Operação** | **Indicadores** | — |

- **Telas de plataforma de apps instaladas (`scope: "platform"`):** exibidas sob **Apps** apenas ao administrador da plataforma quando houver telas registradas; a do canal de suporte fica no topo, como **Chamados**.
- **Atualizações do núcleo** (aba de **Instância**) usa segmentado de nível 2 para suas visões (**Visão geral · Histórico · Fontes · Publicadores · Resgate**); as telas de execução de um plano (Conferir, Acompanhar e Resultado) usam passos numerados em linha (`components/flow-steps.html`, até 5 passos).
- **Aplicativos, suítes e agrupamento por assunto:** em `/platform/` (Aplicativos › Instalados), as suítes (#1150) têm gestão própria de disponibilidade; na organização, planos, suítes e add-ons ficam em **Configurações › Plano e aplicativos**. No **trilho de trabalho da organização**, os aplicativos são agrupados **por assunto** (de 2 a 5 itens por grupo; grupos de 1 item se juntam ao assunto mais próximo; aplicativo não contratado não aparece), **nunca por suíte** ([#1276](https://github.com/alaorneto/skeleton/issues/1276); substitui o agrupamento por suíte de #1141). O assunto é o campo `subject` das entradas de menu ([rotina e configuração](extending.md#rotina-e-configuração)); sem assunto, as entradas ficam sob **Aplicativos**.

Em **Avisos** (`/platform/notifications/`; o nome separa os avisos da plataforma das notificações da pessoa), qualquer papel da plataforma acessa a aba **Caixa de entrada** (sinalizada por contador no trilho e nos avisos do cabeçalho; veja [avisos da plataforma](notifications.md#avisos-da-plataforma)). O administrador completo acessa também **Comunicados** (mensagens às organizações com rascunho, revisão e envio confirmado; [comunicados](notifications.md#comunicados-da-plataforma)) e **Tipos de aviso** (catálogo de tipos, canais padrão e textos; [notificações](notifications.md#configuração-da-plataforma)). **Aparência** (aba de **Instância**) é exclusiva do administrador completo.

As atualizações dividem-se em duas áreas apoiadas pelo mesmo motor ([plataforma e aplicativos](updates.md#plataforma-e-aplicativos)), ambas para quem tem `updates.operate`: **Instância › Atualizações do núcleo** (`/platform/updates/`) e **Aplicativos › Atualizações** (`/platform/updates/apps/`).

Planos aguardando aprovação aparecem no topo da área com ações de revisar e descartar. Quando um passo do core exige agente mais novo, o fluxo atualiza o agente primeiro passando por uma página de espera auto-recarregada até exibir o plano (ou abre "Atualize o agente primeiro" com as instruções do layout quando o agente não suporta autoatualização); ao concluir, a página oferece o próximo passo. Nas demais telas de `/platform/`, quem tem `updates.operate` vê uma faixa de aviso (`message`, `role="status"`, bloco `notices` de `base.html`) e sinalização no item correspondente quando há novidade, enquanto a visão geral resume o estado ou exibe "Tudo atualizado".

**Casco único do app (v6, [#1256](https://github.com/alaorneto/skeleton/issues/1256), [#1276](https://github.com/alaorneto/skeleton/issues/1276)):** duas colunas do topo ao fim, idênticas na plataforma e nos produtos derivados. O trilho (`sidebar`) traz o **seletor de contexto** no topo (`org-switcher`, único ponto para alternar entre organizações e Administração da plataforma), o item ativo marcado por faixa de 3 px na borda inicial e, dentro de organizações, **Configuração** fixo no pé (`sidebar-foot`). A partir de 1024 px, a marca do cabeçalho ocupa a largura do trilho (256 px, colada à borda esquerda em qualquer largura de janela e com cantos retos, para que a divisória dela continue a do trilho sem recorte, `tests/unit/test_rail_alignment.py`), a divisória do trilho sobe como borda esquerda da busca global (`Ctrl K`), na mesma linha da divisória do trilho e à direita ficam **Avisos, Tarefas, Ajuda e Conta** (botões de ícone de 36 px, nesta ordem). No celular, o trilho vira uma **gaveta** aberta pelo único botão de menu, à esquerda da marca no cabeçalho (`.header-drawer-toggle`, `data-drawer-open`): um painel colado à borda esquerda, na altura inteira da tela, com cantos retos e só a divisória da direita (nunca o cartão arredondado do trilho), sobre a página escurecida; a gaveta traz a marca e o X no topo, o seletor de contexto, **Avisos, Tarefas e Ajuda** numa linha logo abaixo dele (`components/drawer-quick.html`), na mesma ordem, e todos os itens com no mínimo **44 px** de altura (`T45`). O avatar, à direita do cabeçalho, abre o menu da conta e dos atalhos; o botão de menu some numa página sem trilho.

Regras complementares de navegação:

- **Seletor de contexto:** lista os vínculos ativos via `memberships_for_user` e, para `staff` + `superuser`, a entrada "Plataforma · Administração" (rótulo "Administração", tipo "Plataforma"); apenas gera links, e toda view destino revalida autorização. Em páginas sem trilho ele fica no cabeçalho, exceto na página inicial da conta (`/`, "Minhas organizações"), que já lista as organizações no corpo e não o repete ([#1326](https://github.com/alaorneto/skeleton/issues/1326)); ali, quem abre alguma área da plataforma vê o botão "Administração da plataforma" na barra de ações da página, com o mesmo destino e o mesmo ponto de avisos.
- **Endereço da organização:** o processador `organization_shell` injeta em todo contexto (inclusive anônimo) `site_mode` (`True` em `<slug>.<domínio base>`) e `organization_site` (o `Site` do índice — nomeado assim porque o allauth já ocupa `site` — com `organization_id`, `slug`, `name`, `brand_color`, `logo_key` e `default_language`). Em `site_mode`, o casco oculta o seletor de contexto, "Todas as organizações" e "Administração da plataforma" (mesmo para administradores da plataforma); "Avisos" e "Tarefas" filtram e contam apenas aquela organização; o rodapé exibe apenas o nome da organização. Textos visíveis a membros comuns que mencionam "organizações" ou plataforma usam `{% if site_mode %}`; telas administrativas que necessariamente citam a plataforma (cobrança, disponibilidade de apps) mantêm o texto original.
- **Cadastro obrigatório de MFA:** enquanto uma regra exigir MFA ainda não cadastrado ([quem cadastra o MFA](authentication-sso.md#mfa-cifrado-e-obrigatório)), toda página redireciona ao cadastro de MFA e o shell oculta navegação principal, barra lateral e menu "Minha conta" (`request.mfa_enrollment_pending` em `skeleton/web/base.html` e `account/base_manage.html`), exibindo apenas a marca (link para a página de MFA) e o botão de sair.
- **Telas de código MFA** ([#1136](https://github.com/alaorneto/skeleton/issues/1136)): o código pedido no login (`mfa/base_entrance.html`) e a confirmação de identidade por MFA (`mfa/reauthenticate.html`) mostram só o fundo da entrada e o cartão com o formulário, sem cabeçalho nem rodapé. Elas esvaziam os blocos `app_header` e `app_footer` de `skeleton/web/base.html` e trocam a altura do `<main>` da entrada (bloco `entrance_height`) por `flex-1`; a marca continua no cartão. Login, cadastro, senha e confirmação por senha mantêm o shell.
- **Minhas organizações** (`web:home`, [#1484](https://github.com/alaorneto/skeleton/issues/1484)): primeiro as organizações, cada cartão com as tarefas abertas da pessoa; depois **Portais**, numa região adiada (`web:portal-cards`, um contexto externo por organização), só para quem tem acesso de portal; por fim **Falta entrar**, com o convite aberto na sessão, os pedidos em aberto e as organizações sugeridas pelo domínio do e-mail.
- **Administração de acesso:** agrupada por tarefa em `skeleton/web/navigation.py` (`ACCESS_SECTIONS`) em **Pessoas** (membros, convites e papéis de membros), **Grupos** (grupos, membros e papéis de grupos) e **Papéis e permissões** (papéis, permissões de tabelas e acessos a um registro). Cada seção vira uma área da configuração. Papéis de membros, membros e papéis de grupos e permissões de tabelas são links da tela da área, não abas (`_ACCESS_WITHOUT_TAB`, [#1483](https://github.com/alaorneto/skeleton/issues/1483)); a área **Pessoas** acrescenta Solicitações, Links de ingresso e o link para Pessoas externas. Desde [#1485](https://github.com/alaorneto/skeleton/issues/1485), essas telas de ligação não são mais oferecidas: a página da pessoa, a do grupo e a do papel mudam o conjunto de uma vez ([pessoas, convites e grupos](access-control.md#pessoas-convites-e-grupos-pelas-telas)), e Pessoas externas abre pelo menu "…" de Membros.
- **Área de configuração:** `SETTINGS_AREAS` em `skeleton/web/navigation.py` é tabela declarativa de áreas ([#1323](https://github.com/alaorneto/skeleton/issues/1323)): `SettingsArea(chave, rótulo, ícone, seção, itens)`, com a seção sendo um título de `SETTINGS_SECTIONS` (vazia para **Você**, ao lado de Visão geral), e cada item `SettingsItem(url_name, rótulo, ícone, porta, rotas)` uma aba da área. `tab=False` marca o que não é tela irmã, mas saída da área (uma página da pessoa ou o assistente de configuração): a tela da área o oferece como link, nunca como aba. `SETTINGS_GROUPS` continua como a mesma tabela no formato `(chave, rótulo, itens)`. As portas aceitas são capacidades (`members.view`, `access.manage`, `admission.decide`, `admission.configure`, `invitations.manage`, `identity.configure`, `external.manage`, `integrations.manage`, `flows.manage`, `apps.manage`), `organization_admin`, `setup_wizard` (`apps.manage` e ao menos um passo efetivo do assistente de configuração), `custom_domains` (recurso ativo e administrador), `billing` (cobrança ativa e `billing.view`), `audit` (administrador ou permissão `audit` em alguma tabela), `member` (grupo **Você**) e `access:<seção>` (seção visível de `ACCESS_SECTIONS`). As telas das apps não estão na tabela: `app_settings_entries` as monta a cada requisição a partir dos manifestos das apps efetivas, respeitando a porta declarada em cada tela (`apps.manage` por padrão, ou `capability` / `permission`), e `settings_navigation` as recebe em `app_entries` e as põe na área que cada uma nomeia (`effective_settings_areas`) ou em **Aplicativos**. Itens com `personal=True` apontam para páginas da própria pessoa, fora da organização (URL sem `organization_id`). `organization_shell` expõe `settings_area` (`True` em `SETTINGS_ROUTE_NAMES` **e** em qualquer tela de configuração de app ou sub-rota declarada em `routes` ou sob o prefixo de URL da tela), `settings_navigation` (áreas filtradas, cada uma com a URL da primeira aba que a pessoa abre), `settings_rail` (os títulos e as entradas do trilho), `settings_current` (a área atual, as abas, os links que não são abas e a linha de contexto, desenhados por `components/settings-tabs.html` e `components/settings-eyebrow.html`) `can_open_settings` (há algum item; todo membro tem os pessoais, então "Configuração" sempre aparece no pé do menu), `administers_organization` (há algo além de **Você**) e `settings_home_url` (a visão geral, ou Seu vínculo para quem não administra nada). Registros e Importações e exportações abrem por endereço para todo membro e, para quem não vê a área, mantêm o trilho da organização. A visão geral (`skeleton/web/settings_views.py`, `@tenant_page()`) abre para quem administra algo e leva os demais a Seu vínculo: primeiro os números da organização (pessoas, convites em aberto, pedidos para entrar e aplicativos ativos) e o cartão **Precisa de você** (as linhas de `skeleton/web/attention.py`, as mesmas do Início, e o assistente de configuração pendente), depois, em **Configurações dos aplicativos**, um cartão por app ou suíte com telas de configuração fora das áreas do trilho (`components/settings-card.html`): uma tela só abre direto, várias abrem a página da app ([#1486](https://github.com/alaorneto/skeleton/issues/1486)). O índice das áreas, que repete o trilho, só aparece para quem não teria mais nada na página. Cada número e cada pendência só aparece para quem passa na porta da tela a que leva, lido no contexto de tenant da requisição numa única consulta (`count_together`). O shell reaproveita as consultas já feitas por `application_navigation` sem repetir queries. A área apenas reorganiza links, sem alterar autorização de URLs diretas.
- **Assistente de configuração da organização:** quando apps efetivas registram passos via `register_setup_step` ([extensão](extending.md#assistente-de-configuração-da-organização)), quem tem `apps.manage` vê o cartão **"Passo N de M"** (`components/setup-wizard-card.html`) no topo da página inicial enquanto houver passos pendentes (o cartão desaparece assim que todos forem concluídos) e encontra **"Continuar configuração inicial"** como botão secundário de **Configuração › Aplicativos** e no cartão **Precisa de você** da visão geral (`/o/<org>/setup/`, `web:organization-setup`). Fluxos curtos (até 5 passos) usam a trilha em linha (`components/flow-steps.html`); fluxos longos (como configuração completa de produto) organizam-se em **etapas e subetapas na lateral**, com progresso em duas escalas e tempo estimado por subetapa.
- **Aplicativos da organização** ([#1486](https://github.com/alaorneto/skeleton/issues/1486)): `/o/<org>/apps/` é uma tabela com uma linha por app, quem usa, a situação e a ação que ela pede (abrir, ativar ou contratar). A página da app (`application_admin.html`) mostra um `now-panel` com o que falta, **Como ligar** para a app que depende de um serviço de fora, **Quem usa** (`application_use.html`: uma linha por perfil de acesso, com **Adicionar pessoas**), as telas de configuração e **Sobre**. Quantas pessoas usam e os nomes só aparecem para quem tem `members.view` ou `access.manage`; preço e plano, só com `billing.view`, e **Contratar**, só com `billing.manage`.
- **Rotina e configuração nas apps:** `runtime.navigation` leva às áreas de trabalho da app, e cadastros estruturais que mudam raramente (consultórios, tipos de atendimento, grades de horário, tabelas de preços, parâmetros da app) ficam em `runtime.administration.screens` e na área de configuração (ou na última aba **Configuração** da área da app quando o produto adotar navegação em níveis por área, sempre restrita a quem passa na porta da tela; `skeleton.W059` continua impedindo que a entrada raiz de `runtime.navigation` aponte diretamente para uma tela de configuração).
- **Bibliotecas não têm rotina:** uma biblioteca first-party (calendário, livro contábil) não aparece no menu lateral nem no bloco de aplicativos e não tem páginas de membro; suas únicas telas são as de configuração, abertas por **Configuração › Aplicativos**, com a linha "Usada por <apps>". A rotina sobre os dados dela (calendários, lançamentos, relatórios) é desenhada pelas apps construídas sobre a biblioteca ([extensão](extending.md#apps-first-party-do-núcleo-skeletoncontrib), [#1113](https://github.com/alaorneto/skeleton/issues/1113)).
- **Parâmetros de apps:** telas de `parameter_panel` não exibem atalhos para rotas de negócio, seguindo o [contrato de administração](application-admin-ui-plan.md).
- **Busca global e paleta de comandos (`Ctrl K`)** ([#1257](https://github.com/alaorneto/skeleton/issues/1257), [#1276](https://github.com/alaorneto/skeleton/issues/1276)): disponível tanto na **organização** quanto na **plataforma** (`T31`, `C10`), posicionada logo após a divisória do trilho. `Ctrl K` (ou `Cmd K` no Mac) abre o diálogo `components/palette.html` com foco no campo, encontrando **registros**, **ações** (filtráveis digitando `>`) e **páginas** ("Ir para"). A partir de dois caracteres, `site.js` envia o termo por `POST` com CSRF (`web:search-palette` em `/o/<org>/search/palette/`, e equivalente na plataforma em [#1276](https://github.com/alaorneto/skeleton/issues/1276)), respondendo o fragmento `components/palette-results.html`; o termo nunca vai para endereço, log ou `Referer`, e `GET` responde 405. As setas andam entre os resultados (`role="option"`, `aria-activedescendant`), Enter abre o resultado escolhido (sem escolha, envia à página de busca, também por `POST`) e Esc fecha e devolve o foco. A dica `Ctrl K` só aparece com script; sem script a caixa continua enviando por `POST` à página de busca.
  - **O termo vai por `POST`** ([#1245](https://github.com/alaorneto/skeleton/issues/1245)): a caixa do cabeçalho e o formulário da página são `<form method="post">` com CSRF, sem JavaScript, apontando para `/o/<org>/search/`. A página de resultados é a resposta desse mesmo `POST`, sem redirecionamento: o termo não aparece na barra de endereço, no histórico, em link algum da página nem no `Referer` do clique num resultado ([privacidade](privacy.md#termo-da-busca-global)). `GET /o/<org>/search/` mostra sempre o formulário vazio, qualquer que seja a query string. Os campos usam `autocomplete="off"`. Recarregar a página de resultados faz o navegador pedir confirmação de reenvio, o que é esperado.
  - **Resultados:** um cartão por grupo (tabela ou provedor) com resultados, na ordem declarada. Cada resultado é um link com o título, o detalhe numa segunda linha (`block text-xs text-body-subtle`) quando o provedor informa e até duas pílulas de estado (`badge badge-<tone> badge-dot`, [#1382](https://github.com/alaorneto/skeleton/issues/1382)) quando sinais de contexto anotam o item; resultados com maior peso sobem dentro do próprio grupo sem alterar a ordem dos grupos, e na paleta a opção inicial já abre no item de maior peso do primeiro grupo. O resultado de uma tabela abre a página do registro; o de um provedor abre a tela da própria app. Título, detalhe e pílulas são sempre escapados. Sem correspondências a página exibe "Nenhum resultado.", e termo inválido devolve status 400 com mensagem no campo.
  - **Mais resultados de um grupo:** quando o provedor informa onde a busca continua (`more_url`), o cartão traz o link "Ver todos os resultados" para essa tela da app, sem o termo. Nos demais grupos, o botão "Ver mais resultados" repete a busca por `POST` só naquele grupo com o limite máximo (20), na própria página. No limite máximo, o cartão diz que aqueles são os primeiros resultados e pede um termo mais específico; o grupo de uma tabela traz ainda o link "Abrir a lista", para a lista da tabela sem o termo.
  - **Acessos recentes sem termo** ([#1384](https://github.com/alaorneto/skeleton/issues/1384)): na organização, abrir a paleta `Ctrl K` sem termo carrega por `POST` com CSRF (`web:search-palette-recent`) até 10 itens abertos recentemente pela própria pessoa, com rótulo do conceito, título, detalhe e pílulas de contexto; digitar dois ou mais caracteres substitui a lista pelos resultados da busca. A página de busca sem termo carrega a mesma lista numa região adiada (`web:search-recent`, `render_fragment`), que também abre no casco sem JavaScript. Cada item oferece "Remover dos recentes" e o cabeçalho oferece "Limpar recentes" (ambos `POST` com CSRF, sem apagar linhas por HTTP), com "Desfazer" por 8 s e atalho `Ctrl Z`.
- No celular, o trilho abre como gaveta com degradação graciosa sem JavaScript (`@media (scripting: none)`).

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
| `more-menu`, `more-menu-panel` | Menu "…" das ações raras no cabeçalho da página ([#1261](https://github.com/alaorneto/skeleton/issues/1261)): `<details class="more-menu">` com `<summary class="btn btn-secondary btn-icon" aria-label="Mais ações" data-tooltip="Mais ações">` e o ícone `ellipsis`; no painel, cada ação é `nav-link` (link ou botão de formulário). Abre e fecha sem script; com script, clique fora ou Esc fecha. O painel tem a largura do maior item, sem quebra de linha, até o limite da janela. |
| `components/copy-value.html` (`data-copy`) | Um valor para levar a outro lugar, inteiro e em destaque, com o botão "Copiar" (`value`, `label`, `id`). O `site.js` mostra o botão só onde o navegador permite copiar; sem ele, o valor pode ser selecionado. |
| `dropdown-separator`, `menu-item-danger` | Num menu, a ação destrutiva fica por último, depois de um separador, em vermelho. |
| `card`, `link-card` (+ `link-card-icon`, `link-card-title`, `link-card-text`) | Superfícies e atalhos navegáveis. Em grades (`<ul class="grid ..."><li>`), todos os `link-card` compartilham a altura mínima de título + duas linhas de descrição e acompanham a linha quando um vizinho cresce. |
| `table-scroll` | Tabela responsiva que rola dentro do cartão, nunca na página; classes de coluna e célula em [Tabelas](#tabelas). Lista vazia usa `components/empty-row.html` (tabela) ou `components/empty-state.html` (cartão ou lista); veja [Retorno ao usuário](#retorno-ao-usuário). |
| `pagination` | Componente `skeleton/web/pagination.html` (resumo "Mostrando X–Y de N" e botões Anterior/Próxima). |
| `components/search-pagination.html` | A paginação de uma lista buscada ([#1488](https://github.com/alaorneto/skeleton/issues/1488)): um `<form method="post">` com o termo em `q` (`search_term`) e botões `page`, para o termo nunca ir para o endereço. A view lê `q` e `page` do `POST`. |
| `components/consequences.html` | A caixa âmbar "O que muda, e não se desfaz" (`consequences`, uma frase por item; com `reversible`, só "O que muda"), antes do botão que confirma: usada por `components/confirm-card.html` e pela conferência de uma importação ([#1488](https://github.com/alaorneto/skeleton/issues/1488)). |
| `components/cursor-pagination.html` | Paginação por cursor (`next_url`, `label`): exibe "Carregar mais" apenas quando há próxima página. A view monta `next_url` com `urlencode` preservando os demais parâmetros. |
| `stat-grid`, `stat` | Indicadores: `<dl class="stat-grid">` com `{% include "skeleton/web/components/stat.html" with label=… value=… hint=… key=… %}` (`key` vira `data-count`). Duas colunas no celular, quatro a partir de 640 px. Opcionais ([#1259](https://github.com/alaorneto/skeleton/issues/1259)): `icon` (ladrilho na cor de identidade), `href` (o cartão inteiro é o link que filtra a lista, com o estado no endereço) e `active` (`aria-current` e o rótulo "Filtrando"). |
| `table-dense` | Tabela de consulta com linhas mais baixas (`--row-height-dense`). |
| `filter-bar` | Filtro em linha: `<form method="get" class="filter-bar" aria-label="Filtros">`, um `<div class="field">` por campo com rótulo visível e `<div class="filter-actions">` com "Filtrar" e, apenas com filtro ativo, "Limpar" (`href="?"`). |
| `breadcrumbs`, `toolbar`, `filter-panel`, `record-tabs` | Navegação estrutural, barra de ações, painel de filtros e abas de registro (mesmo sublinhado de `link-tabs`). Dentro do painel de filtros, `<details class="filter-more">` é o grupo recolhido (ex.: "Filtros para o suporte" da auditoria): mesmo recuo da grade de campos, chevron no resumo e respiro antes da barra ([#1342](https://github.com/alaorneto/skeleton/issues/1342)). |
| `header-search` | Caixa de [busca global](#navegação) no cabeçalho (`<form class="header-search" method="post" role="search">` com `{% csrf_token %}`, rótulo `sr-only`, `input type="search"` com `autocomplete="off"` e botão `btn btn-secondary btn-sm` com ícone). Uso exclusivo do cabeçalho; entre `md` e `lg` dá lugar a `header-link header-search-link`. |
| `header-shortcuts` | Grupo de atalhos declarados por apps no encaixe `skeleton.header` ([#1289](https://github.com/alaorneto/skeleton/issues/1289)): botões `.header-icon` só com ícone à esquerda de Notificações, separados por um divisor no desktop; no celular viram linhas com ícone e rótulo no topo da pilha de `.header-end`. |
| `link-tabs`, `segmented` | `link-tabs` (nível 1): abas entre telas irmãs (`aria-current="page"`), **sublinhadas** na v6 (marca inferior de 3 px e linha de base de 1 px, ícone `size-4` e contador opcional; até 7 abas, excedente em "Mais" via `components/link-tabs.html`, [#1258](https://github.com/alaorneto/skeleton/issues/1258), padrão da base desde [#1275](https://github.com/alaorneto/skeleton/issues/1275)). `segmented` (nível 2, `components/segmented.html` com `options=[{label, url, current, count?}]` e `label`; `count` sai como `counter`, inclusive zero): alternância de visão dentro da aba com `aria-current`, trilho cinza e opção ativa em cartão branco, navegação por setas. Nunca use um `badge` como opção ativa ao lado de botões do mesmo grupo. |
| `components/filter-chips.html` (`filter-chips`, `chip`) | Chips que filtram a lista (`chips=[{label, url, current, count?}]`, `label`): cada chip é um link cujo endereço liga ou desliga o filtro (voltar e compartilhar funcionam); o ligado tem `aria-current`, visto e fundo suave. Até quatro opções; acima disso, um campo de filtro. Ao lado de um controle segmentado, os dois ficam numa linha `.filter-row` ([#1484](https://github.com/alaorneto/skeleton/issues/1484)). |
| `message` (+ `info`, `success`, `warning`, `error`), `components/error-summary.html`, `components/form-errors.html`, `confirmation` | [Retorno ao usuário](#retorno-ao-usuário). `alert*` permanece no CSS apenas como alias para temas antigos. |
| `badge` (+ `badge-brand`, `badge-success`, `badge-warning`, `badge-danger`, `badge-neutral`, `badge-dot`), `counter`, `uuid`, `meta-list` | Estados, marcadores, contagens e metadados, seguindo o [vocabulário visual](#vocabulário-visual): nunca escritos à mão nos templates. |
| `form-stack`, `form-grid`, `form-section`, `form-section-title`, `value-grid`, `form-field`, `helptext`, `errorlist`, `form-actions` | Formulários simples (`components/value-grid.html` mostra o mesmo formulário em leitura, na mesma grade); `components/form-fields.html` substitui `form.as_p` preservando IDs, ajuda, erros e `aria-describedby`, com seções e grade quando o formulário declara `sections`. Regras em [formulários](#formulários). `form-field.html` renderiza `field.help_text` sob autoescape (texto simples sempre escapado; `SafeString` do Django, como ajuda de senha, continua formatado), e `tests/unit/test_template_safe_filter.py` recusa `|safe` em componentes e fora das exceções. |
| `optional` | Marca "(opcional)" no rótulo dos campos que não são obrigatórios ([formulários](#formulários)). |
| `setup-steps`, `setup-step-number` | Etapas numeradas do setup inicial (vertical no desktop, rolável no celular); `setup-step-done` e `setup-step-later` indicam o progresso. |
| `flow-steps`, `flow-step-number`, `flow-step-done` | Etapas de fluxos em várias telas: `{% include "skeleton/web/components/flow-steps.html" with steps=… %}` (`[{number, label, current, done, url?}]`), com `aria-current="step"` na etapa atual e ícone de concluído nas anteriores. Quando `url` é informado, apenas etapas já concluídas ou a atual viram link (`<a>`); etapas futuras permanecem texto não clicável. Use apenas onde houver sequência real; telas irmãs usam `link-tabs`, sem numeração. |
| `setup-files`, `data-files-section` | Etapa de anexos do setup ([#729](https://github.com/alaorneto/skeleton/issues/729)): envolve os rádios `files_backend` e as seções `data-files-section="local"` e `"s3"`; o CSS (`:has(input:checked)`) mostra apenas a seção selecionada sem script. Sem suporte a `:has`, ambas aparecem e o servidor valida normalmente. |

### Componentes das telas de trabalho

O Início, as filas e os painéis usam as mesmas peças ([#1483](https://github.com/alaorneto/skeleton/issues/1483)), todas em `skeleton/web/templates/skeleton/web/components/`:

| Componente | Para quê | Parâmetros |
|---|---|---|
| `now-panel.html` | O próximo passo da pessoa, em destaque no topo. Um por tela, com uma só ação primária. | `title` (obrigatório), `eyebrow`, `detail`, `badges=[{code, domain?}]`, `chips=[{code, text}]`, `progress_template` e `actions_template` (a página de um processo, #1492), `primary` e `secondary` (ações) |
| `action-list.html` | Itens que pedem ação: título, detalhe numa linha, estado e **uma** ação por linha. | `rows=[{title, detail?, url?, icon?, tone?, badge?, badge_domain?, action?}]`, `more={label, url}`, `empty` |
| `nothing-pending.html` | Uma linha que diz que nada espera a pessoa. `action-list.html` já a usa quando não há linhas; tabela vazia continua com `empty-row.html`. | `message` |
| `settings-card.html` | Cartão que leva a uma tela de configuração, na visão geral e na página da app ([#1486](https://github.com/alaorneto/skeleton/issues/1486)). | `card={label, url, icon, icon_svg?, text?}` |
| `wizard-actions.html` | Rodapé de um passo da [configuração inicial](extending.md#assistente-de-configuração-da-organização): voltar, fazer depois e enviar o formulário do passo ([#1486](https://github.com/alaorneto/skeleton/issues/1486)). | `form_id`, `submit_label`, `submit_icon` e os endereços de `setup_step_context` |
| `copy-button.html` | Copiar um valor que a tela já mostra (um link, um código). Aparece só com JavaScript; nunca para um segredo guardado, só para o que a página já mostra (inclusive o token ou o segredo recém-criado, na única vez em que aparece). | `value`, `label` |
| `step-counter.html` | "Passo N de M" acima do título de um fluxo curto. A lista das etapas é `flow-steps.html`. | `number`, `total`, `label` |
| `rail-link.html` | Uma entrada de trilho com o número do que espera a pessoa. | `entry={label, url, concept, icon_svg, current, count_label, count_hint?}` |
| `people/access-table.html` | Quem tem acesso e por onde ([#1485](https://github.com/alaorneto/skeleton/issues/1485)): uma linha por aplicativo e conjunto de permissões, com a origem ("Papel Atendente", "Grupo Compras") e, por último, o que a pessoa não vê e por quê. Fica em `skeleton/web/templates/skeleton/web/people/`. | `access` (linhas de `skeleton.access.overview`), `administration`, `grants`, `links`, `empty_message`, `empty_hint` |
| `people/confirm.html` | Confirmar uma retirada que dá para refazer: "O que muda" em itens, o que a tela ainda pergunta e, se não der, o que fazer antes no lugar do botão. | `title`, `subtitle`, `consequences`, `form`, `blocked`, `submit_label`, `cancel_url` |

Uma **ação** é `{label, url, icon?, method?, fields?, subject?}`: um link ou, com `method="post"`, um formulário com CSRF e os campos escondidos de `fields` (a revisão, por exemplo). `subject` completa o nome do botão para quem ouve a página, quando várias linhas têm o mesmo rótulo.

```django
{% include "skeleton/web/components/now-panel.html" with eyebrow=_("Agora") title=next.title detail=next.detail primary=next.action %}

<section class="card"><h2 class="section-heading">{% translate "Precisa de você" %}</h2>
{% include "skeleton/web/components/action-list.html" with rows=rows more=more empty=_("Nenhuma entrega hoje.") %}</section>

<code>{{ link }}</code> {% include "skeleton/web/components/copy-button.html" with value=link label=_("Copiar link") %}

{% include "skeleton/web/components/step-counter.html" with number=2 total=3 label=_("Endereço") %}
```

```python
rows = [
    {
        "title": order.code,
        "detail": gettext("Vence hoje"),
        "icon": "tasks",
        "tone": "warning",
        "action": {"label": gettext("Conferir"), "url": order.url, "subject": order.code},
    }
]
```

**Aviso com Desfazer:** depois de uma ação que a pessoa pode voltar atrás na mesma tela, a view chama `undo_message(request, texto, url, fields={"revision": …})` de `skeleton.web.undo` e redireciona. O aviso é desenhado por `components/messages.html`, que toda página já inclui; não há outro componente a usar. A rota de `url` recebe `POST` e autoriza de novo.

### Vocabulário visual

Cada elemento visual tem um único significado consistente em toda a interface ([#767](https://github.com/alaorneto/skeleton/issues/767)): a pessoa distingue imediatamente estado, marcador, identificador técnico e valor comum, e as cores mantêm sempre o mesmo sentido.

| Forma | Significado | Como se escreve | Exemplos |
|---|---|---|---|
| Pílula redonda **com ponto** | **Estado**: muda ao longo do tempo (ciclo de vida ou resultado) | somente `{{ codigo|status_badge }}` | Ativa, Concluído, Falhou, Pendente, Publicada |
| Etiqueta retangular **sem ponto** | **Marcador**: propriedade fixa que altera comportamento ou acesso | somente `{{ "codigo"|marker }}` | Obrigatório, Somente leitura, Segredo, Administrador da plataforma, Padrão, Travada |
| Número em pílula cheia (`counter`) | **Contagem** | `<span class="counter">` (no cabeçalho, `activity-count`) | não lidas, tarefas abertas |
| Ponto cheio sem número (`attention-dot`) | **Atenção**: há novidade sem exibir quantidade | `<span class="attention-dot" aria-hidden="true"></span>` com motivo em `sr-only` no mesmo link | avisos da plataforma não lidos (no seletor de contexto), atualização disponível (na aba) |
| `code` na segunda linha (`cell-secondary`) | **Identificador técnico** | `<code class="uuid">` | UUID, código, chave, variável de ambiente, slug, código HTTP |
| Texto | **Valor ou categoria** | texto simples; códigos traduzidos via `{{ codigo|code_label:"dominio" }}` | origem, tipo, fila, versão ("v0.6.0"), Sim/Não de campo comum |

Significado único dos cinco tons **fixos da base** (nenhum deles acompanha a cor do tema; [#1275](https://github.com/alaorneto/skeleton/issues/1275)): `success` (**Feito**: concluído, pago, ativo, confirmado); `brand` (em código, renderizado no azul fixo **Em andamento**: acontecendo agora ou informação neutra); `warning` (**Atenção**: pede ação de uma pessoa ou pendente); `danger` (**Falha**: recusado, bloqueado ou irreversível); `neutral` (**Neutro**: rascunho, agendado, inativo ou encerrado). Falhas são sempre `danger`. Booleanos que representam estado (como `is_active`) usam `status_badge`; booleanos comuns aparecem como "Sim"/"Não" em texto. Pílulas, marcadores e contadores nunca são clicáveis.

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

#### Categoria, horário e linha do dia

Peças da biblioteca para apps que mostram agenda ou classificação ([#1279](https://github.com/alaorneto/skeleton/issues/1279)):

- **Categoria** (`components/category.html`): o ponto de um dos oito matizes fixos (`blue`, `green`, `amber`, `red`, `purple`, `teal`, `gray`, `pink`) ao lado do nome, nunca fundo nem faixa: `{% include "skeleton/web/components/category.html" with color="teal" label=_("Retorno") %}`. Todo ponto tem contraste de 3:1 com a página, os cartões e o fundo de hover da linha (`tests/unit/test_fixed_tokens.py`); no modo claro o âmbar ganha uma borda de 1 px mais escura (`#b45309`), porque o matiz sozinho fica em 2,9:1 sobre o hover.
- **Horário** (`.slots` com `.slot`): os horários livres são botões (ou rótulos com um rádio dentro); só o escolhido leva a marca (`aria-pressed="true"` ou o rádio marcado) e o ocupado fica desabilitado e riscado.
- **Linha do dia** (`components/day-timeline.html`): o dia por recurso em quartos de hora, recolhido por padrão num `<details>`. A view monta os dados com `skeleton.web.day_timeline.day_timeline(start_hour=8, end_hour=18, now=..., resources=[Resource(...)])`, superfície pública para apps (`day_timeline`, `Resource` e `Block`, [#1314](https://github.com/alaorneto/skeleton/issues/1314); [superfícies públicas](service-api.md#superfícies-públicas-do-núcleo-para-apps)); blocos fora do dia são cortados nas bordas, e os estados são `done`, `waiting`, `running`, `reserved`, `free` e `unavailable`. As posições são inteiros escritos num `<style>` com o nonce da CSP, nunca num atributo `style`.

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

- **Barra de ações do cabeçalho** (`components/toolbar.html`): cada item define `url`, `label`, `kind` (`primary`, `secondary` ou `danger`) e `icon` (nome já resolvido). No detalhe de registro, "Editar" é `primary`, "Gerenciar acesso" é `secondary` e "Remover" é `danger` e fica em `more_actions`, o menu "…" da mesma barra (`actions` continua com todas, para templates derivados).
- **Zona de perigo** (`components/danger-zone.html`, classes `danger-zone`, `danger-zone-title`, `danger-zone-text`): isola ações destrutivas do restante do formulário, explicando a consequência em uma frase e oferecendo o botão `btn-danger-outline` que leva à confirmação: `{% url 'web:leave-organization' organization_id as leave_url %}{% include "skeleton/web/components/danger-zone.html" with heading_id="membership-leave" title=_("Sair da organização") text=_("…") url=leave_url label=_("Sair da organização") %}`. Utilizada em "Seu vínculo" (Configuração › Você), remoção de webhook, desativação de conta de serviço e exclusão de calendário.
- **Confirmação e reversão em quatro níveis (v6, [#1279](https://github.com/alaorneto/skeleton/issues/1279)):**
  1. **Reversível → Aviso:** executa na hora sem perguntar; mostra aviso com **Desfazer por 8 segundos** e atalho `Ctrl Z` ([#1260](https://github.com/alaorneto/skeleton/issues/1260), [#1275](https://github.com/alaorneto/skeleton/issues/1275)).
  2. **Custoso de refazer → Diálogo:** diálogo curto dizendo o que muda, botão com verbo específico e "Cancelar" (nunca um "OK" genérico). O formulário declara `data-confirm-title`, `data-confirm-text` e `data-confirm-submit` (e `data-confirm-tone="danger"` para o botão vermelho); o `site.js` pergunta num `<dialog class="confirm-dialog">` antes de enviar. Sem JavaScript o formulário envia direto, e o servidor valida do mesmo jeito; por isso o nível 2 nunca serve para o que não se desfaz. No núcleo, suspender um processo pergunta assim.
  3. **Não se desfaz → Página de confirmação:** página própria com caixa de faixa âmbar de 4 px ("O que muda, e não se desfaz"), conferência automática do sistema, campo de motivo quando aplicável, botão `btn-danger` com verbo e "Cancelar".
  4. **Destrói dados de alguém → Página + digitação:** além da página de confirmação, exige digitar a palavra pedida (por exemplo `ELIMINAR`, validada no servidor) e autenticação recente.
- **Níveis 3 e 4 no `Confirmation`:** `consequences` é a tupla de frases da caixa "O que muda, e não se desfaz" (só "O que muda" com `reversible=True`, para o que dá para refazer) (`.consequences`, fundo de Atenção com a faixa de 4 px). `confirm_word` liga o nível 4: a página pede "Para confirmar, digite **PALAVRA**" e `@confirmation_step(descrever, word=True)` roda `descrever` de novo em **todo** `POST` e devolve a confirmação com status 400 e o erro no campo quando a palavra falta ou difere (sem distinção de maiúsculas e espaços nas pontas); a conferência nunca fica só no navegador. Por isso, num `POST` em que o alvo já não está aberto, `descrever` devolve `None` e deixa a view responder como antes. No núcleo, aprovar um pedido de eliminação de identidade é nível 4.
- **Conferência e coluna de apoio no `Confirmation`** ([#1279](https://github.com/alaorneto/skeleton/issues/1279)): `checks` é a tupla de pares (texto, conferido) do que o servidor verificou antes de oferecer a ação, no bloco "Conferência" (`.confirm-checks`, marca verde ou vermelha); um item reprovado desliga o botão, e a ação continua recusando no `POST`. `aside_title` e `aside_lines` põem uma nota curta na coluna à direita (`.with-aside`, que desce para depois do conteúdo abaixo de 1024 px), como "Autenticação recente".
- **Implementação de confirmação:** ações irreversíveis ou que afetam outras pessoas nunca executam em um clique (aprovar ou solicitar eliminação de identidade, remover webhook, rotacionar segredo, desativar conta de serviço ou cliente da API, revogar papel de plataforma, cancelar processo ou assinatura, excluir calendário, anular fatura, dar baixa manual com motivo, reiniciar instância ou nós). O botão na tela é um link `GET` para a própria URL da ação, que renderiza a página de confirmação; só o botão vermelho dispara o `POST` com CSRF e revisão. Em `skeleton/web/confirm.py`, `@confirmation_step(descrever)` vai logo abaixo dos decoradores de autorização e acima de `require_POST`: `descrever(request, …)` localiza o alvo pela mesma busca autorizada da view (respondendo 404 neutro para inexistente ou sem acesso) e devolve um `Confirmation` (ou `None` se não houver confirmação). Os templates são `skeleton/web/confirm.html` (organização e conta) e `skeleton/web/platform/confirm.html` (plataforma), ambos apoiados em `components/confirm-card.html`. Apps podem reutilizar `skeleton.web.confirm` ([superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps)). Quando a confirmação pede motivo, o `POST` roda `descrever` de novo e confere o motivo antes da view: obrigatório em branco ou maior que `Confirmation.reason_max_length` (500 por padrão, desde 0.11.0) volta à confirmação com status 400, o erro no campo e o texto digitado. O motivo nunca é cortado em silêncio. O limite aparece antes de digitar: `Confirmation.reason_help` é a ajuda abaixo do campo (ligada por `aria-describedby` e substituída pelo erro do campo) e, quando vazia, um `reason_max_length` diferente do padrão mostra "Até N caracteres.". Quando o serviço recusa a ação, a view volta à mesma confirmação com o erro e o texto digitado (`confirmation_page(request, confirmation, status=400, error=…, reason=…)`), em vez de outra página; `confirm.page_context` devolve o contexto que o template lê.
- Só ações de fato reversíveis de uma linha (desativar o que se reativa, arquivar, recusar uma solicitação que pode ser refeita) dispensam a confirmação: usam `btn-danger-outline` num `<form method="post" data-reversible>`. O que não volta atrás pela interface (revogar token, link ou domínio, remover anexo, logo ou e-mail, descartar job, estornar, aplicar importação) passa pela confirmação ([#955](https://github.com/alaorneto/skeleton/issues/955)). Um formulário em que o próprio servidor confirma antes de aplicar (a ação de tarefa com `danger=True`, que responde com a página de confirmação e os valores digitados) declara `data-confirms`. `tests/unit/test_destructive_confirmation.py` recusa um `form` POST com botão `btn-danger-outline` fora das páginas de confirmação e sem `data-reversible`, `data-decision` ou `data-confirms`.
- **Até três ações à vista** ([#1261](https://github.com/alaorneto/skeleton/issues/1261)): o cabeçalho da página mostra o primário e até dois secundários; o resto vai para o menu "…" (`more-menu`), agrupado pelo objeto (importar e exportar juntos), com a ação destrutiva por último, depois de `dropdown-separator`, em `menu-item-danger`.
- **Ação de linha** ([#1261](https://github.com/alaorneto/skeleton/issues/1261)): uma linha de tabela nunca leva `btn-primary`; a linha inteira abre o registro (seta no fim), e botão na linha (`btn-soft btn-sm`, 32 px) existe apenas para a ação que não é abrir e faz o fluxo avançar (chamar, aprovar, pagar, receber); as demais ações vão em links ou no menu "…". `tests/unit/test_action_hierarchy.py` confere os templates do núcleo.
- **Menu "…" na linha** ([#1492](https://github.com/alaorneto/skeleton/issues/1492)): quando a linha tem uma ação à vista e outras raras, as raras vão num `more-menu` com `btn btn-secondary btn-icon btn-sm` dentro de `row-actions`, e o `aria-label` diz de qual item ("Mais ações de Vinho"). O painel aberto não é cortado pela rolagem da tabela.
- **Desfazer** ([#1260](https://github.com/alaorneto/skeleton/issues/1260), v6 [#1275](https://github.com/alaorneto/skeleton/issues/1275)): depois de uma ação reversível, a view chama `skeleton.web.undo.undo_message(request, texto, url, fields={...})` antes do redirect. A próxima página mostra a mensagem com o botão "Desfazer", um `POST` com CSRF para `url` (só caminho local deste site; até quatro campos ocultos curtos, como a revisão) que a view de destino autoriza e valida de novo. Com script, a mensagem vira um aviso no rodapé por **8 segundos** (pausa com o ponteiro ou o foco) e responde a `Ctrl Z`; sem script, fica na área de mensagens com o botão. O desfazer aparece uma vez: recarregar a página não o repete. No núcleo, remover um registro oferece desfazer quando a pessoa pode restaurar.
- `tests/unit/test_ui_vocabulary.py` recusa botões `btn-primary`, `btn-secondary` ou `btn-ghost` iniciados por verbos destrutivos (Remover, Revogar, Excluir, Desativar, Sair da organização, Cancelar a assinatura, Cancelar processo, Cancelar título, Descartar, Anular, Eliminar, Estornar, Rotacionar segredo, Redefinir MFA, Destravar).

### Retorno ao usuário

Avisos, erros e estados vazios seguem componentes padronizados em todas as telas ([#776](https://github.com/alaorneto/skeleton/issues/776)):

- **Aviso:** `<div class="message <tom>" role="status">` com o ícone do tom e texto em `<div class="min-w-0">`. Tons e ícones fixos: `info` (`info`, padrão; usado também na faixa de atualização disponível), `success` (`check-circle`), `warning` (`warning`) e `error` (`error`). Mensagens do Django (`messages`) são renderizadas por `components/messages.html` (níveis desconhecidos caem em `info`). Essas mensagens de resultado de uma ação levam um botão **X** à direita (`.message-close`, rótulo "Fechar mensagem") e saem sozinhas depois de 30 segundos, pelo `site.js` (#1120); a contagem espera enquanto o ponteiro ou o foco estão na mensagem, fechar pelo botão leva o foco ao conteúdo, e sem JavaScript elas ficam como estão (o botão não aparece). Avisos fixos de uma página (`.message` escrito no template) não se fecham. Nunca use `alert` nem exponha códigos crus (`agent_unavailable`): erros do agente são traduzidos para frases legíveis, com códigos sem frase exibidos como "Código para o suporte".
- **Erros:** erros de formulário usam `components/form-errors.html` (com link para cada campo; um grupo de opções leva à primeira opção). Cada mensagem aparece uma vez (#1119): o resumo lista os erros que não são de um campo e os de campos ocultos, e `components/form-fields.html` (e os campos do setup) só os repete quando a página não tem resumo (o resumo marca o formulário, filtro `errors_summarized`); o erro de um campo aparece no resumo como link e sob o próprio campo. Não repita como mensagem (`messages`) o que o formulário ou a página já dizem. Uma página com vários formulários monta um resumo só com `error_forms`, uma lista de formulários ou de pares `(título, formulário)`: `{% include "skeleton/web/components/form-errors.html" with error_forms=section_forms %}` gera "Sinais vitais · Temperatura: …" com link para cada campo de cada prefixo, e formulários sem erro não acrescentam nada; views que repassam `ValidationError` de serviço ao formulário usam `skeleton.web.forms.form_error` (ou `validation_messages` para listas), que tratam tanto erros em dicionário quanto em lista sem falhar com `AttributeError`. Erros fora de campo usam `{% include "skeleton/web/components/error-summary.html" with message=error title=_("Não foi possível revogar") %}`, aceitando `errors` (lista de textos; um item `(âncora, texto)` ou `{"anchor": …, "text": …}` vira link para `#âncora`), `heading="h1"` (páginas de erro), `back_url`/`back_label` e `show` (quando há apenas título).
- **Cinco estados de tela desenhados (v6, [#1279](https://github.com/alaorneto/skeleton/issues/1279)):** toda tela prevê (1) **com dados**, (2) **vazia de primeiro uso** ("Nada aqui ainda", explicando para que serve e oferecendo o primeiro passo), (3) **vazia por filtro** ("Nada com este filtro", dizendo o que foi buscado e oferecendo "Limpar filtros"), (4) **carregando em esqueleto** (na forma e tamanho reais da tabela ou cartão, em vez de um giro genérico no meio da tela) e (5) **com erro** ("Não carregou", explicando o que houve, o que não se perdeu, "Tentar de novo" e o identificador `request_id`), além de **Sem acesso** (`T29`, indicando o papel atual, quem pode liberar e o botão "Pedir acesso").
- **Telas vivas e painel lateral (v6, [#1279](https://github.com/alaorneto/skeleton/issues/1279)):** telas que mudam sozinhas (Visão geral, Nós, Jobs, Atualização em andamento, Recepção, Caixa) mostram o indicador **"Ao vivo · atualizado às HH:MM"** ou **"Sem conexão · dados das HH:MM"** (`{% include "skeleton/web/components/live-status.html" with at=checked_at offline=not_reachable %}`, ponto pulsante só com `prefers-reduced-motion` liberado). Ajustes contextuais que mantêm a lista visível ao fundo (como "Ajustar limite", `T30`, ou correção de dado de um item) usam **painel lateral**: o link leva `data-side-panel` e aponta para uma página deste site que marca a parte a mostrar com `data-side-panel-content`; o `site.js` busca a página, mostra essa parte num `<dialog class="side-panel">` de 448 px à direita e devolve o foco ao link ao fechar. O formulário posta como sempre (CSRF, revisão, autenticação recente); um link com `data-side-panel-cancel` fecha o painel. Sem JavaScript, ou se a busca falhar, o link abre a página.
- **Visão geral da plataforma** ([#1491](https://github.com/alaorneto/skeleton/issues/1491)): começa pelo que precisa de quem administra, do mais grave ao mais leve (operação que falhou, chamado urgente, job esgotado, organização devendo, pedido de eliminação, plano pronto), só com o que está no banco. O que vem do agente (site, atualizações, nós, disco) carrega depois, na região adiada `platform:overview-state`; com o agente fora do ar a região diz isso e a página continua.
- **Há quanto tempo:** o filtro `elapsed` (`skeleton_format`) escreve o tempo desde uma data em palavras curtas ("3 dias", "2 h", "35 min"), para completar "espera há …". A data exata continua com `moment`.
- **Carregando e erro das regiões adiadas:** o espaço reservado é um esqueleto (`.skeleton-block` com três `.skeleton-line`) e a falha é `.load-error` ("Não carregou", com "Tentar de novo").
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

As telas de Fontes e Publicadores usam `platform:updates-sources-panel` e `platform:updates-publishers-panel` para carregar a tabela e o formulário dependente do agente. Cada formulário aponta explicitamente para a rota de gravação da página, inclusive quando aberto sem JavaScript (#1444).

Na busca, `skeleton.web.search` atende a página e a paleta. A região de recentes da página aceita GET sem termo. Pesquisar, pedir os recentes na paleta, remover, limpar e desfazer exigem POST com CSRF (#1443).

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
- Quando o processo tira a própria página do ar, o acompanhamento vive em outra janela, aberta no mesmo clique que o inicia: o botão leva `data-follow-up` (o texto da espera) e a página seguinte tem o `<form data-follow-up-open target="skeleton-follow-up">` que a leva ao endereço certo. Se o navegador bloquear a janela, o botão desse formulário continua na página.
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

Regras gerais para tabelas (v6, [#1279](https://github.com/alaorneto/skeleton/issues/1279)):

1. A barra de lista traz busca à esquerda e filtros à direita, tudo com `36 px` de altura e `16 px` acima da tabela; filtros ativos ficam sempre à vista. A busca é `.search-field` (lupa dentro do campo, sem cartão em volta). Na plataforma, `platform/search.html` desenha a busca e, com `chips`, o "Mostrar:" com `components/filter-chips.html`; a view monta os chips com `skeleton.web.platform.helpers._show_chips`, a partir de uma lista fechada de opções (valor desconhecido vale "Todas").
2. **A linha inteira abre o registro** (altura `52 a 60 px`, seta `›` no fim da linha; links "Abrir" saem). Basta o `a.cell-primary` na primeira célula: o CSS estende a área do link à linha toda (`::after`), põe o foco visível na linha e desenha a seta quando a linha não tem coluna de ações; outros links e botões da linha continuam clicáveis por cima. A primeira coluna traz o nome principal (`cell-primary`), e identificadores técnicos (UUID, código, slug) vão na segunda linha (`cell-secondary`), nunca em coluna própria, salvo se forem o único identificador.
3. Números alinham-se à direita (`col-num`); datas usam `col-date` com o filtro `moment`; cabeçalho em `12/600` em caixa de frase.
4. Estados usam sempre `status_badge`, nunca código cru.
5. **Botão na linha só para a ação que não é abrir:** fica na última coluna (`col-actions`), dentro de `<div class="row-actions">`, com `btn btn-soft btn-sm` (32 px) para a ação que faz a fila avançar e `btn btn-danger-outline btn-sm` para destrutiva reversível; o cabeçalho usa `<span class="sr-only">Ações</span>`.
6. Listas vazias usam `empty-row.html`, com `message`, `icon` e o próximo passo (`hint` ou `action_url`), mantendo o cabeçalho.
7. Nunca use `<br>` para empilhar linhas na célula: use `cell-secondary`.

### Páginas de erro

Toda recusa renderiza uma página em português com a marca, uma explicação clara e um caminho de retorno ([#473](https://github.com/alaorneto/skeleton/issues/473)):

- **Forma:** o estado de erro da biblioteca, um cartão com o ladrilho de 48 px no tom do caso (`icon_tone`), título, o que aconteceu e a saída. O 403 é o "Sem acesso" (ícone do conceito `no_access` em Atenção) e o 404 usa a lupa em neutro. Abaixo da saída, "Código para o suporte" mostra o `request_id` da requisição (o mesmo do cabeçalho `X-Request-ID` e do log `http.request`), lido do contexto do processo pela tag `{% support_code %}`, sem banco nem `{% url %}` (prancha 56, [#1300](https://github.com/alaorneto/skeleton/issues/1300)).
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

Os ícones do núcleo seguem o estilo Heroicons (grade de 24 px, MIT; traço `1.75` na v6 via `--icon-stroke`, [#1275](https://github.com/alaorneto/skeleton/issues/1275); as pranchas da v6 exemplificam com Lucide mantendo o mesmo traço) e são puramente decorativos (`aria-hidden`), acompanhados de texto visível ou `aria-label`. A regra central é **um conceito, um ícone**: cada conceito usa o mesmo ícone em toda a aplicação, e nenhum ícone representa dois conceitos distintos ([#768](https://github.com/alaorneto/skeleton/issues/768)).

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

### QR code de um link

Quando a pessoa precisa abrir no celular um link que a tela mostra (o link público que a recepção passa ao paciente, a página de verificação de um documento), a app desenha o QR code dele com `skeleton.web.qr.qr_svg(url, label=...)` ou, no template, `{% load skeleton_qr %}{% qr_code url label="Abrir no celular" %}` ([#1410](https://github.com/alaorneto/skeleton/issues/1410)):

- **SVG embutido:** um só caminho, sem script, `style`, `id` nem recurso externo, e o valor não aparece em texto; cabe em qualquer página sob a CSP do núcleo e na impressão.
- **Legível em todo tema:** módulos escuros num quadrado claro, com a zona de silêncio de 4 módulos; a classe `.qr-code` dá 12rem de largura (no máximo a do contêiner) e uma borda fina que o separa do fundo no modo escuro. Para outro tamanho, a app põe o SVG num contêiner com a largura que quiser.
- **Acessível:** `role="img"` e o `label` como nome acessível. O QR code nunca é o único caminho: o link aparece junto, copiável.
- **O que nunca vai num QR code:** o mesmo que nunca vai num link (dado pessoal ou de saúde, segredo, token de longa duração). O QR code carrega só o que a tela já mostra, e quem o vê de longe ou numa folha impressa lê o mesmo que o link.
- **Recusa:** valor vazio, `label` vazio ou com mais de 200 caracteres e valor que não cabe num QR code levantam `ValueError`, sem repetir o valor na mensagem.

### Linha do tempo do registro

A página de detalhe exibe uma **linha do tempo** unificada com eventos de auditoria e anexos do registro, do mais recente ao mais antigo, limitada a 50 itens ([#185](https://github.com/alaorneto/skeleton/issues/185)):

- **Auditoria:** consultada via `AuditService.history`, exigindo administração da organização ou `TablePermission audit` somada à leitura do registro; numa alteração, mostra o antes e o depois dos quatro primeiros campos ([#1488](https://github.com/alaorneto/skeleton/issues/1488)). Um campo sensível ou pessoal diz só que mudou. "Ver tudo na Auditoria" abre a auditoria filtrada pelo registro e só aparece para quem pode vê-la.
- **Anexos:** respeitam a autorização do registro alvo.

Novas fontes podem ser conectadas via `skeleton.records.timeline.register_timeline_source`, devolvendo apenas dados que o ator já teria permissão para ver isoladamente.

### Páginas genéricas de um registro

As páginas que o núcleo monta para uma tabela exposta dizem o que é o registro ([#1488](https://github.com/alaorneto/skeleton/issues/1488)). As palavras vêm de `skeleton/records/labels.py`:

- **Nome do registro:** `record_noun` usa o `verbose_name` declarado no `Meta` do modelo ("Criar contato", "Salvar contato"). Sem declaração, as telas dizem "registro", nunca o nome da classe em inglês.
- **Título e caminho:** "Editar <nome>", "Remover <nome>", com o registro no caminho. A linha sob o título do detalhe é o código (`record_reference`), quando a tabela tem um campo `code` legível.
- **Lista:** com `search_fields`, o topo traz a busca que diz por onde procura ("Buscar por código e título"). O termo vai por `POST` e nunca para o endereço, inclusive na paginação (`components/search-pagination.html`), e "Exportar CSV" leva a busca que está na tela.
- **Detalhe:** "Editar" fica à vista e "Remover" vai para o menu "…" (`more_actions` de `components/toolbar.html`).
- **Escolha de referência:** o título diz o campo ("Escolher responsável") e a descrição, para qual registro. Pessoas aparecem pelo nome.
- **Registros:** cada cartão do cadastro diz quantos registros a pessoa pode ler, numa consulta só e limitada a mil por tabela ("Mais de 1.000 registros").

Os blocos, os nomes de contexto e os endereços desses templates continuam os mesmos.

### Documentos do registro

Numa tabela com `DocumentPolicy`, a página de detalhe ganha a seção **Documentos** ([#1188](https://github.com/alaorneto/skeleton/issues/1188)), carregada como região adiada (`{% deferred_region "documents:record-panel" ... %}`) para não pesar no orçamento da página. Ela lista os 10 documentos mais recentes do registro, com o estado e o selo, e mostra "Emitir documento" a quem tem a `issue_action` da política.

"Emitir documento" é uma página própria em dois passos, sem script: primeiro a escolha do modelo, por cartões que são links (`?template=<código>`; com um modelo só, o passo é pulado), depois o título, o número e o texto, num `MarkdownTextarea` que já vem com o corpo-padrão do modelo. O envio grava o documento e leva à página dele, que acompanha a geração com `{% operation_status %}` até o botão "Baixar PDF". A página do documento diz de qual modelo ele veio e quem o emitiu ([emissão](documents.md#emissão)).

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
- **Atalhos de apps, Avisos, Tarefas, Ajuda e Conta no cabeçalho** (v6, [#1256](https://github.com/alaorneto/skeleton/issues/1256), [#1278](https://github.com/alaorneto/skeleton/issues/1278), [#1289](https://github.com/alaorneto/skeleton/issues/1289)): quando apps contribuem ao encaixe `skeleton.header` dentro de uma organização, os atalhos (até 3, só ícone, sem contador nem ponto de atenção) aparecem em `.header-shortcuts` à esquerda de todos os demais itens, separados de Notificações por um divisor no desktop, usando o mesmo `.header-icon` (`36 px`, dica `data-tooltip` e rótulo `.header-icon-label` só no celular e para leitores de tela). Em seguida vêm Avisos, Tarefas (com contador `counter` oculto em zero, `"9+"` acima de 9, `COUNTER_CAP`, nome e quantidade em `sr-only` e número visível com `aria-hidden`), Ajuda, Plataforma e o menu da conta (`#user-menu`), que exibe os atalhos do encaixe `skeleton.user_menu` (até 5, ícone e rótulo) logo abaixo de "Minha conta". Na gaveta móvel (`< 768 px`), os atalhos de `.header-shortcuts` ficam como linhas com ícone e rótulo no topo da pilha do menu, acima de Avisos, Tarefas e Ajuda. `activity-pill` e `activity-count` ficam no CSS só para compatibilidade legada.
- Até 600 px o renderer usa coluna única sem rolagem horizontal; acima disso aplica a grade de 12 colunas (`field-span-1..12`), gerada fora do scanner do Tailwind porque vem do manifesto.

## Formulários

Os formulários seguem o guia de design de formulários (epic [#944](https://github.com/alaorneto/skeleton/issues/944)). Antes de escrever o template, liste os campos (tipo, se é obrigatório, formato e tamanho médio), agrupe-os por contexto e escolha o controle de cada um; os componentes abaixo fazem o resto. Tudo funciona sem JavaScript: o `site.js` só acrescenta comportamento, e o servidor valida sempre.

### Uma página, um formulário

Cada página tem no máximo **um** `<form method="post">` que desenha campos preenchíveis ([#1104](https://github.com/alaorneto/skeleton/issues/1104)):

- **Listas:** mostram os registros e um botão primário **"Novo \<conceito\>"** na barra de ações do cabeçalho (`.toolbar`), levando à página própria de criação; editar abre sua própria página; salvar redireciona de volta à lista (ou ao detalhe) com a mensagem de retorno. Não empilhe vários formulários soltos em sequência nem use `<details class="create-panel">` como padrão de novas telas (a classe permanece no CSS apenas para compatibilidade com telas legadas).
- **Ações no pé:** a barra `.form-actions` de um `.record-form` fica presa ao pé da janela enquanto o formulário rola (v6, [#1279](https://github.com/alaorneto/skeleton/issues/1279)), para que "Salvar" esteja sempre à vista num formulário longo. O grupo fica à direita e termina com a ação primária. Antes dela ficam Cancelar e, no início do grupo, a ação destrutiva opcional com `.form-actions-end` (`btn-danger-outline`), como "Remover" na edição de um registro, só para quem pode remover. Todo botão apresenta ícone e nome acessível. Use ícones de 16 px junto ao rótulo. Nas abas use 20 px, altura mínima de 44 px e sublinhado sobre uma linha contínua. Uma coluna de apoio ao lado do formulário usa `.with-aside`.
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

Um nome solto recebe a largura natural do tipo; `("campo", N)` fixa a largura. Um terceiro item `{"show_when": "controlador=valor|valor"}` mostra a seção inteira, com a legenda, só para esses valores (como `show_when` para um campo). `{"collapsed": True}` desenha a seção fechada, num `<details>` com o título dela (obrigatório): é o lugar das **Opções avançadas**, que a maioria nunca abre. Ela se abre sozinha quando um campo dela tem erro (#1487). As larguras naturais ficam em `skeleton/web/form_layout.py`: data 3, hora 2, data e hora 4, número e valor 3, e-mail 6, URL 8, identificador 4, select 6, texto curto pelo `max_length` (até 6 caracteres 2, até 10 3, até 20 4, até 150 6, acima 12), texto longo, grupos de opções e caixas de seleção 12. Os campos são empacotados em linhas que somam 12, e o que sobra numa linha vai para o campo de texto mais variável (nunca para uma data ou um CEP); um campo sozinho na linha ocupa a linha toda. Sem `sections`, um campo por linha, como antes. No renderer declarativo, uma seção de uma coluna usa as mesmas larguras naturais quando o manifesto não declara `col_span`, no modo de edição e no de leitura; seções de duas colunas mantêm 6 e 12, e uma seção sem nome fica sem título (não há mais "Informações gerais"). Até 600 px tudo vira uma coluna.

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

**Código de uso único (MFA).** O campo do código nas telas de MFA (entrada, confirmação de identidade e ativação do autenticador, `CodeFieldMixin` em `skeleton/accounts/mfa_forms.py`) leva `class="otp-input"` e `data-otp="6"` (#1118): alto e centralizado, ele mostra o formato do código — seis posições sublinhadas em dois grupos de três, com espaço maior entre os grupos, e cada dígito digitado troca o sublinhado por um asterisco grande. O `site.js` desenha as posições (decorativas, `aria-hidden`) sob o `input`, que continua sendo o controle lido por leitores de tela e enviado, transparente por cima; só dígitos entram, e nunca mais do que as posições mostradas. Na entrada e na confirmação de identidade, o botão "Usar um código de recuperação" troca o campo para dois grupos de quatro (8 dígitos) e "Usar o código do aplicativo" volta às seis posições (#1523, rótulos em `data-otp-recovery` e `data-otp-app`); a ativação do autenticador aceita só os 6 dígitos e não tem o botão. As posições encolhem para caber no cartão. **Código recusado:** como a tela tem um campo só, a entrada e a confirmação não usam o resumo de erros; a mensagem sai uma vez, centralizada sob o campo, que volta vazio e com o foco. O vermelho e a mensagem saem no primeiro dígito do novo código ou ao trocar de modo, porque dizem respeito ao código anterior; o espaço da mensagem fica, para a tela não se mover durante a digitação. Sem JavaScript, o próprio campo grande com o modelo `___ ___`, que nessas duas telas aceita até 8 dígitos. O envio nunca é automático ao completar os dígitos.

**Validação.** O servidor valida tudo no envio, devolve a página com status 400, os valores digitados (menos segredos) e a mensagem no campo, que diz o que fazer ("Use vírgula para os centavos…"), nunca só "Valor inválido". O `site.js` mostra as verificações de formato do navegador (tipo, padrão, mínimo e máximo) quando a pessoa sai do campo, nunca enquanto digita nem para um campo vazio, e tira a mensagem assim que o valor fica certo. O resumo `components/form-errors.html` lista os erros com links no topo.

**Ações e apoio lateral (v6, `04 Padroes de tela`, `07 Formularios`, [#1279](https://github.com/alaorneto/skeleton/issues/1279)).** Seções agrupam campos por contexto (nunca uma seção de um campo só), em ordem natural (tipo antes dos detalhes). Quando útil, uma **coluna de apoio ao lado** mostra resumo/prévia do que será criado ou regras vindas de outro lugar — nunca um campo obrigatório. Campos calculados pelo sistema (identificador a partir do nome, endereço a partir do CEP, totais) chegam preenchidos e continuam editáveis. As ações ficam numa **barra fixa no rodapé** do formulário: grupo à direita e uma única ação primária **no fim do grupo** com verbo que diz o resultado ("Criar organização", "Salvar perfil", "Enviar convite", "Emitir token"), "Cancelar" secundário ao lado, estado de rascunho salvo à vista quando aplicável e a ação destrutiva no início do grupo. O botão de envio nunca fica desabilitado esperando o formulário ficar certo. Formulários de edição com `data-warn-unsaved` avisam ao sair da página com alterações não salvas (e aceitam `Ctrl Enter` para enviar quando habilitado). Toda ação irreversível passa pela [confirmação](#ações-pela-intenção).

### Pré-requisito ausente em campos de escolha

Quando um campo obrigatório depende de registros ainda inexistentes (por exemplo, um consultório, um tipo de atendimento ou um calendário), nunca renderize um `<select>` vazio ([#1107](https://github.com/alaorneto/skeleton/issues/1107)). No lugar do controle, exiba o componente `components/missing-prerequisite.html` com o que falta:

- **Quem pode configurar** vê um botão secundário levando ao cadastro daquele pré-requisito (ou ao [assistente de configuração](extending.md#assistente-de-configuração-da-organização)), avaliado **sempre no servidor** segundo a permissão da pessoa na tela de destino — o link nunca concede acesso.
- **Quem não pode configurar** não recebe link algum e vê apenas a orientação de a quem pedir ("Peça a quem administra a organização para cadastrar ….").
- **Formulários de apps:** anexe `MissingPrerequisite(missing=…, action_url=…, action_label=…, ask=…)` ao campo com `require_prerequisite(campo, prereq)` (`skeleton.web.form_widgets`); `components/form-field.html` substitui o controle vazio pelo aviso em largura total (`col_span = 12`).
- **Renderer declarativo:** `skeleton/web/presentation.py` (`form_sections`) aplica o padrão automaticamente a toda chave estrangeira obrigatória (`null=False` e `blank=False`) sem opções autorizadas (`target_queryset(...).exists() == False`). Campos opcionais continuam renderizando normalmente.

### Listas de escolha

Todo `select` de uma página que carrega o `site.js` (o shell do núcleo, o setup e as páginas de apps que estendem `skeleton/web/base.html`), simples ou múltiplo, vira um único campo em que se digita para filtrar e se escolhe na lista logo abaixo ([#996](https://github.com/alaorneto/skeleton/issues/996)). Não há atributo para ligar: basta um `select` com rótulo. Não existe mais uma caixa "Filtrar as opções" separada.

- **O que a pessoa vê.** Clicar no campo ou apertar ↓ abre a lista inteira, com a escolha atual marcada; digitar filtra sem diferenciar maiúsculas, acentos e separadores, por palavras em qualquer ordem ("sao paulo" acha `America/Sao_Paulo`, "silva joao" acha "João Silva"). ↑/↓ e PageUp/PageDown percorrem, Enter escolhe, Esc fecha e volta à escolha anterior, Tab sai sem trocar. Sem resultado, a lista diz "Nenhuma opção encontrada.", e um leitor de tela ouve a quantidade de opções. `optgroup` vira cabeçalho na lista; opção `disabled` aparece e não é escolhível.
- **O que vale.** Só a escolha explícita muda o valor: filtrar não escolhe nada, e o texto digitado sem escolher nunca é enviado (ao sair do campo, volta ao da escolha atual; apagado, escolhe a opção de valor vazio quando a lista tem uma). A opção de valor vazio (`"Selecione"`, `"Todas"`, `"Padrão da instância"`) continua escolhível e aparece como texto de exemplo quando escolhida.
- **Escolha múltipla.** Os escolhidos ficam dentro do campo, como chips antes do texto digitado, cada um com botão "Remover"; Backspace no campo vazio tira o último, e o campo cresce em linhas quando eles não cabem ([#1348](https://github.com/alaorneto/skeleton/issues/1348)).
- **O `select` continua sendo o controle.** Ele fica oculto, mas mantém `id`, `name`, valor, `required` e `disabled`; é ele que o formulário envia e o servidor valida. O rótulo (`label for`) e o estado de erro do servidor (`aria-invalid`, `aria-describedby`) passam ao campo visível, a mensagem do `required` do navegador aparece no campo visível, e o link do resumo de erros (`#<id do select>`) leva a ele. Mudanças posteriores em `disabled` e `required` (caixa "alterar" da edição em lote, `show_when`) são acompanhadas.
- **O que a app faz.** Usa um `select` comum, com `label for` ou `aria-label`. Para reagir a uma escolha, escute `change` no `select` (o campo dispara `input` e `change` nele). Para mudar o valor por script, altere o `select` e dispare `change` nele, que o campo visível se atualiza. Não crie outro filtro, não esconda o `select` nem acrescente opções depois que a página carregou (a lista é lida uma vez). CSS que depende da escolha pode continuar lendo o `select` (`option:checked`).
- **Sem JavaScript**, o `select` aparece como é, e a página funciona igual.
- **Textos.** Os textos do campo ("Nenhuma opção encontrada.", "Digite para buscar", a contagem, "Remover …" e, na busca no servidor, "Buscando…", "Digite ao menos 2 caracteres para buscar.", "Há mais resultados: continue digitando." e a falha) vêm traduzidos nos atributos `data-combobox-*` da tag `<script>` do `site.js` em `skeleton/web/base.html` e `skeleton/setup/base.html`.
- **`SearchSelect` e `SearchSelectMultiple`** continuam aceitos, mas não são mais necessários para a busca: só marcam a lista como longa, e `form_layout` dá ao campo a sobra da linha. Os atributos `data-combobox-label` e `data-combobox-empty` deixaram de existir.
- **Listas longas custam pouco** ([#1167](https://github.com/alaorneto/skeleton/issues/1167)). O Django desenha cada opção com um template; `SearchSelect` e `SearchSelectMultiple` desenham o `select` em Python, com o mesmo HTML, byte a byte, e o mesmo escape. As cerca de 600 opções de fuso horário levavam cerca de 11 ms com os templates e levam 1,6 ms em Python, medidas numa máquina de desenvolvimento. Use um deles em toda lista com centenas de opções. Uma subclasse que troca `template_name` ou `option_template_name` volta ao desenho do Django.
- **Fusos horários.** A lista vem de `skeleton.common.timezones`: `time_zones()` lê o banco de fusos do Python uma vez por processo, `time_zone_choices()` dá os pares para um `ChoiceField`, e `is_time_zone()` valida um valor gravado. Não chame `zoneinfo.available_timezones()` numa requisição: ela percorre o disco a cada chamada.

#### Busca no servidor

Uma lista grande demais para ir inteira na página (milhares de pessoas, um catálogo de códigos), ou que depende do ator, busca no servidor enquanto se digita ([#1348](https://github.com/alaorneto/skeleton/issues/1348)). É o mesmo campo das listas de escolha, com a lupa dentro dele no lugar da seta e sem botão "Buscar": o `select` ganha `data-combobox-source="<rota>"` e o `site.js` pergunta à rota depois de uma pausa de 250 ms, a partir de 2 caracteres. Antes disso, a lista mostra as sugestões desenhadas com a página.

```python
from skeleton.web.form_widgets import LiveChoiceField, LiveMultipleChoiceField
from skeleton.web.live_search import LiveOption, live_search_response


class ConsultaForm(forms.Form):
    pessoa = LiveChoiceField(source=reverse("minha_app:buscar_pessoas", args=[org]), resolve=resolver_pessoas)
    etiquetas = LiveMultipleChoiceField(source=..., resolve=resolver_etiquetas, max_choices=5, required=False)


def buscar_pessoas(request, org):  # rota da app, só POST
    return live_search_response(
        request,
        lambda termo: (
            LiveOption(p.sysid, p.nome, p.documento_mascarado) for p in pessoas_legiveis(request.user, termo)
        ),
    )
```

- **A rota** responde só `POST` com CSRF: o termo vai no corpo e nunca na URL, e `live_search_response` não o devolve nem o registra em log. Ela corta o termo em 100 caracteres (acima disso, 400), devolve uma lista vazia abaixo de 2, pede uma opção a mais que o `limit` (20) só para dizer se há mais, e manda `Cache-Control: no-store`. A resposta é dado: `{"results": [{"value", "label", "detail"}], "more"}`; o navegador põe cada texto com `textContent`. A busca da app roda no contexto da requisição e lista só o que o ator pode ler (`authorized_queryset` ou o serviço da app); a página dela continua no orçamento de tempo.
- **`resolve(valores)`** devolve as `LiveOption` dos valores que o ator pode escolher e omite o resto. O campo chama `resolve` uma vez para validar o que chegou e reaproveita a resposta para desenhar o campo: um valor que não volta é recusado com "Escolha uma opção da lista." e não aparece na página. Uma escolha nunca vale só porque o navegador a mandou.
- **`suggest()`**, opcional, dá as sugestões desenhadas com a página (os mais recentes, os mais usados); `placeholder` troca "Digite para buscar" da opção vazia do campo simples. `LiveMultipleChoiceField` limpa repetidos, mantém a ordem e aceita `max_choices`.
- **O que a pessoa vê.** Cada resultado tem o rótulo e, quando houver, uma linha de detalhe (um código, uma data, um documento mascarado). Enquanto a resposta não chega, a lista diz "Buscando…"; com mais resultados que o limite, "Há mais resultados: continue digitando."; com a rota fora do ar, "Não foi possível buscar agora. Tente de novo." Uma busca nova cancela a anterior. Na escolha múltipla, escolher mantém o termo e os resultados, para marcar vários de uma vez.
- **O `select` continua sendo o controle.** Uma escolha encontrada vira `<option selected>` do `select`, e as opções de uma busca anterior que não foram escolhidas saem dele. Sem JavaScript, o `select` traz a escolha atual e as sugestões.
- **Os widgets** `LiveSearch` e `LiveSearchMultiple` desenham o `select` com `data-combobox-source` e `data-detail` em cada opção; os campos acima já os usam.

#### Filtro da lista

A busca de uma lista (pacientes, chamados, registros) filtra enquanto se digita, sem botão "Buscar" ([#1348](https://github.com/alaorneto/skeleton/issues/1348)). O campo é `components/search-field.html` (a lupa dentro do campo é o botão de enviar), dentro de um `<form method="post">` com o token CSRF e `data-live-search="<id da região>"`:

```django
<form method="post" class="filter-bar" role="search" data-live-search="lista-pessoas">{% csrf_token %}
  {% include "skeleton/web/components/search-field.html" with id="busca" label="Buscar pessoas" label_hidden=True value=termo placeholder="Nome, documento ou código" %}
</form>
<div id="lista-pessoas">{# a tabela #}</div>
```

- **Como funciona.** O `site.js` envia o formulário por `POST` depois de uma pausa de 300 ms (a partir de 2 caracteres, ou com o campo apagado) e troca a região pela de mesmo `id` da página que volta, que é a mesma view: a view lê o termo do `POST` e desenha a página inteira, como sem script. Um `select` ou uma data do mesmo formulário envia na hora. Enquanto a resposta não chega, a região fica esmaecida (`aria-busy`), e depois o status do campo diz "Resultados atualizados." ao leitor de tela, nunca o termo.
- **Teclado.** Enter busca na hora, no lugar (`data-live-search-enter="submit"` no formulário faz Enter enviar a página); ↓ vai do campo ao primeiro link ou botão da região, ↑/↓ andam entre eles, Esc volta ao campo e um segundo Esc apaga o termo. Itens que não são links de linha da tabela usam `data-live-option`.
- **Sem JavaScript**, Enter ou a lupa enviam o formulário e a página volta filtrada. O termo nunca vai para a URL: a paginação da lista filtrada também usa `POST`, ou a lista mostra todos os resultados que couberem no orçamento.
- **Parâmetros** do componente: `id`, `name` (padrão `q`), `value`, `label`, `label_hidden`, `placeholder`, `maxlength` (padrão 100), `hint`, `error`, `submit_name`/`submit_value` e `span`.

## Páginas em blocos

As páginas configuráveis pelo administrador — página inicial pública da plataforma, página pública da organização e início interno da organização (epic [#618](https://github.com/alaorneto/skeleton/issues/618)) — são documentos JSON versionados compostos por **blocos estruturados de texto simples** ([#619](https://github.com/alaorneto/skeleton/issues/619)). Não há HTML, Markdown, upload de imagens nem estilos por bloco: todo conteúdo sai com autoescape. Uma página com desenho próprio é uma [landing page](landing-pages.md), que o mesmo documento escolhe pela chave opcional `landing` (só nas páginas públicas; [#1472](https://github.com/alaorneto/skeleton/issues/1472)).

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
| `hero` | `title` 1–120 obrigatório; `subtitle` 0–300; `login_button` (padrão `true`, leva ao login); `button_label` 0–60 e `button_url`, os dois ou nenhum | `platform_home`, `organization_public` |
| `features`, `steps`, `stats`, `faq` ([#1473](https://github.com/alaorneto/skeleton/issues/1473)) | `heading` 0–120; `items` de `{title 1–160, text 1–800}`: até 12 recursos, 8 passos, 6 números ou 20 perguntas | `platform_home`, `organization_public` |
| `quote` | `body` 1–800; `author` 1–120; `role` 0–120 | `platform_home`, `organization_public` |
| `cta` | `title` 1–120; `body` 0–600; `button_label` 1–60 e `button_url` obrigatórios | `platform_home`, `organization_public` |
| `plans` | `heading` 0–120; `addons` (mostra os add-ons). Nome, preço, apps e franquia vêm dos pacotes do cadastro; com o cadastro fechado, o bloco não aparece | `platform_home` |
| `text` | `heading` 0–120; `body` 1–4000 (parágrafos separados por linha em branco) | todos |
| `contact` | `email` 0–254 (e-mail válido); `phone` 0–40 (somente números, espaço e `+ ( ) - .`); `address` 0–300; `hours` 0–300; ao menos um preenchido | todos |
| `links` | `heading` 0–120; `items` de 1 a 10 `{label 1–60, url}`; `url` é `https://…` (até 500) ou caminho local iniciado por `/`, sem `//`, `\`, espaços ou caracteres de controle | todos |
| `apps`, `tasks`, `notifications` | `heading` 0–120 | `organization_home` |
| `widget` | `name`, um [quadro registrado por uma app](extending.md#quadros-do-painel-da-organização) | `organization_home` |

Restrições gerais: `version` igual a `1`; entre 1 e 20 blocos (nenhum, se houver landing page); até 32 768 bytes em UTF-8 serializado; chaves ou tipos desconhecidos e tipos incompatíveis com a página são recusados; caracteres de controle são proibidos (exceto quebra de linha em `body`, `address` e `hours`).

- **Renderização:** `skeleton/web/templates/skeleton/web/pages/blocks.html` inclui `block-<tipo>.html` para cada bloco. Todo texto passa por autoescape (`body|linebreaks`); links externos recebem `rel="noopener noreferrer"`; nenhum template de página contém `style`, `script`, `|safe` ou atributos de evento (`tests/unit/test_page_templates.py`). O botão do `hero` aponta para `account_login`. Visitantes não autenticados veem `pages/public.html`, com a base visual da entrada e maior largura de conteúdo (`max-w-5xl` quando algum bloco tem colunas).
- **Editor:** `skeleton/web/page_editor.py` implementa o editor SSR compartilhado, sem JavaScript. Cada página instancia `PageEditor` com seu *store* (`load() -> PageState` e `save(document=, published=, expected_revision=)`), decoradores de autorização, template base e pré-visualização, expondo rotas via `editor_urls(prefixo, nome, view)`: lista de blocos, `preview/`, `publish/`, `blocks/new/?type=…`, `blocks/<i>/`, `blocks/<i>/move/` e `blocks/<i>/delete/` (confirmação em GET, exclusão em POST). Toda mutação exige POST com CSRF e revisão atual: revisão antiga responde 409 ("Esta página foi alterada por outra pessoa. Recarregue para ver a versão atual.") sem gravar; erro de validação retorna 400 com `error-summary` e erros nos campos; campos POST desconhecidos retornam 400. Itens são editados em um `textarea`, um por linha: `Rótulo | endereço` nos links e `Título | descrição` nos demais. Com `scope` (`platform` ou `organization`), o editor mostra **Modelo da página** (`landing/`) e, para a landing page escolhida, o formulário dos campos que ela declara (`landing/fields/`). Cada linha traz **Editar** e o menu "…" (Subir, Descer, Excluir), e a exclusão mostra o texto do bloco antes de confirmar. `standing` (uma função do estado que devolve `PageStanding(badge, now, address)`) diz no topo o que falta para a página aparecer a quem a lê; `crumbs` é o caminho antes da página nas telas de bloco. A pré-visualização usa exatamente o mesmo template da página publicada.

### Início da organização

O painel inicial da organização (`/o/<org>/`, rota `web:dashboard`; [#624](https://github.com/alaorneto/skeleton/issues/624)) é configurável pelo administrador em **Configuração › Geral › Página inicial** (`/o/<org>/admin/pages/home/`), usando o mesmo editor de blocos. Sem página publicada e sem conteúdo de app em `main`, vale o [Início do núcleo](#início-do-núcleo) ([#1484](https://github.com/alaorneto/skeleton/issues/1484)). A saída da organização não fica no início: está em **Configuração › Você › Seu vínculo** (`/o/<org>/admin/me/`), aberta a todo membro por "Configuração", no pé do menu lateral. A configuração é única por organização, mas cada membro vê apenas os dados que tem permissão para acessar.

| Bloco | O que mostra |
|---|---|
| `apps` | Cartões das entradas `navigation` dos apps ativos acessíveis ao papel da pessoa (`application_navigation`). |
| `tasks` | Até 5 tarefas da pessoa nesta organização, a mais atrasada primeiro, com processo, resumo, quem pediu e prazo (`skeleton/flows/inbox.py`). Uma aprovação sem campo obrigatório traz **Aprovar** e **Rejeitar** na linha, pelo mesmo serviço, revisão e autorização da página da tarefa. |
| `notifications` | Até 5 notificações não lidas da pessoa nesta organização (`skeleton/notifications/inbox.py`), com link para `notifications:organization`. Com o bloco `tasks` na mesma página, os avisos de tarefa ficam de fora: a tarefa já está na lista. |
| `widget` | Um [quadro de app](extending.md#quadros-do-painel-da-organização) (contribuição do encaixe `skeleton.dashboard`), exibido apenas se `visible_widgets` o autorizar; some se a app for desligada ou a porta falhar, e degrada para quadro neutro em caso de erro. |
| `text`, `contact`, `links` | Os mesmos blocos das páginas públicas. |

As apps também preenchem três regiões do Início para cada pessoa ([regiões do Início](extending.md#regiões-do-início), [#1483](https://github.com/alaorneto/skeleton/issues/1483)): `now` (o destaque do topo), `main` (a coluna principal) e `side` (a coluna lateral, `home-grid`), além do título da página. Conteúdo em `main` substitui os blocos padrão; blocos publicados pelo administrador continuam.

#### Início do núcleo

Responde à primeira pergunta do dia ([#1484](https://github.com/alaorneto/skeleton/issues/1484)), nesta ordem (`skeleton/web/home.py`):

- **Título:** "Bom dia, Bruno", com a data e o que está aberto. O título de uma app prevalece.
- **Destaque:** a tarefa atrasada há mais tempo, a não ser que uma app ocupe `now`.
- **Precisa de você** (`skeleton/web/attention.py`), só para quem passa na porta da tela que resolve cada item: pedidos para entrar (`admission.decide`), a fatura em atraso (`billing.manage`), convites vencidos nos últimos 30 dias (`invitations.manage`) e etapas que ninguém pode assumir (quem administra fluxos). A visão geral de Configuração mostra as mesmas linhas. O bloco aparece também quando uma app ocupa `main`, antes dela, e no início publicado pela organização: uma app não conhece esses assuntos e não pode escondê-los de quem decide. Com uma app em `main`, o título é **Administração da organização**, porque a app pode ter a própria lista **Precisa de você**.
- **Próximas tarefas** e **Notificações**. Com itens em **Precisa de você**, os avisos vão para a coluna lateral.
- **Coluna lateral:** **Continuar de onde parei**, os [acessos recentes](#busca-textual-e-realce) da pessoa numa região adiada (`web:dashboard-recents`), e **Aplicativos**.

Quem entrou há até 14 dias e ainda não tem tarefas, acessos recentes nem algo a decidir vê **Para começar**, com a Ajuda, os avisos e o perfil.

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
| `image` (opcional) | `![texto alternativo](/o/<organização>/images/<imagem>/)` | `<img alt loading="lazy" decoding="async">` |

Parágrafos (linha em branco), quebras de linha simples (`<br>`), escape com `\` e entidades funcionam sempre. Não são suportados HTML bruto, imagens fora do recurso `image`, tabelas, blocos de código (indentados ou cercados), títulos sublinhados (`===`), linhas horizontais, autolinks nem referências de link: construções desse tipo permanecem como texto comum. Um campo pode habilitar apenas um subconjunto de recursos; a sintaxe de recursos desabilitados também permanece como texto.

- **Segurança:** o servidor nunca recebe nem persiste HTML. O parser roda com HTML bruto desativado, escapando todo `<` e `&`. Links aceitam apenas `https://` (com host) ou caminhos locais (`/…`, nunca `//` nem `\`); qualquer outro esquema (`javascript:`, `data:`, `http:`, `mailto:`) é mantido como texto. O aninhamento é limitado e a entrada tem teto de `MAX_SOURCE_LENGTH` (100 000 caracteres), levantando `MarkdownTooLong` acima disso.
- **Imagens** ([#1371](https://github.com/alaorneto/skeleton/issues/1371)): `image` é o único recurso **fora do conjunto padrão** (`FEATURES`, o que vale quando nenhuma lista é dada): um campo só aceita imagem quando a declara (`features=(..., "image")`), e nenhum texto existente, artigo de ajuda, documento ou notificação passa a aceitá-la sem decisão. O endereço só pode ser o caminho fixo de uma imagem guardada pela organização (`/o/<organização>/images/<imagem>/`, em `skeleton/common/links.py`), servida pela [rota autorizada de imagens](files.md#imagens-do-texto-formatado); um endereço externo, `data:`, outro caminho ou a imagem de outra organização mostram só o texto alternativo, como um link recusado. Um link nunca aponta para esse caminho: a rota de imagens só é citada como imagem. Quem desenha decide as imagens com `render_html(..., image_src=...)`: `organization_images(org)` aceita só as daquela organização, e `context_images()` usa a organização da página de um membro (nunca no portal nem num contexto de sistema). Sem `image_src`, nenhuma imagem é desenhada. Notificações, e-mail, a listagem e a busca mostram só o texto alternativo (`to_plain_text`); o PDF dos documentos mostra a imagem ([documentos](documents.md#texto-e-marcadores)).
- **Uso em Python** (superfície pública para apps; [API de serviços](service-api.md#superfícies-públicas-do-núcleo-para-apps)):

```python
from skeleton.common.markdown import render_html, to_plain_text

render_html("**a** <b>")  # '<p><strong>a</strong> &lt;b&gt;</p>\n'
render_html("# t", features=["lists"])  # '<p># t</p>\n'
to_plain_text("- **a**\n- b")  # 'a\nb'
render_html("![planta](/o/<org>/images/<id>/)", features=["image"], image_src=organization_images(org))
# '<p><img src="/o/<org>/images/<id>/" alt="planta" loading="lazy" decoding="async"></p>\n'
```

Nos templates, carregue `{% load skeleton_markdown %}`: `{{ texto|markdown }}` envolve o HTML em `<div class="markdown">` (estilizado em `site.css` para claro e escuro), `{{ texto|markdown:"emphasis,lists" }}` restringe os recursos (use a mesma lista configurada no campo; com `image` na lista, só as imagens da organização da página são desenhadas) e `{{ texto|markdown_plain }}` devolve o texto sem marcadores para listas e resumos. Valores persistidos acima do limite saem como texto escapado. Nunca marque texto formatado como seguro (`|safe`, `mark_safe`) por fora destes filtros.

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
- **Abas de modo:** só ícones, para economizar largura ([#1334](https://github.com/alaorneto/skeleton/issues/1334)): olho (`eye`) para Visual e a marca do Markdown (`format-markdown`, "M" com seta para baixo) para Markdown, com o nome do modo em `aria-label` e `title`. Ficam sempre na mesma linha da barra de opções, à direita e alinhadas à primeira linha dela: em telas estreitas quem quebra é a barra de opções, nunca as abas, para não roubar altura da área de edição. Ao apontar ou focar Markdown, o navegador antecipa a carga do módulo. Ao selecionar a aba, a superfície indica `aria-busy` e aparece “Abrindo o modo Markdown…”. Voltar ao Visual cancela a troca. Se a carga falhar, o editor volta ao Visual, avisa a pessoa e permite tentar de novo. O texto do campo só muda ao editar.
- **Barra de opções (idêntica nos dois modos):** negrito (`Ctrl+B`), itálico (`Ctrl+I`), sublinhado (`Ctrl+U`), tachado (`Ctrl+Shift+X`), código (`Ctrl+E`), título (`Ctrl+Alt+2`, além de `1` e `3` para os demais níveis), lista com marcadores (`Ctrl+Shift+8`), lista numerada (`Ctrl+Shift+7`), citação (`Ctrl+Shift+9`), link (`Ctrl+K`, via `<dialog>` que aceita apenas `https://` ou caminho local) e, nos campos com imagens, imagem (`Ctrl+Alt+I`). No modo Markdown insere/remove marcadores; no visual aplica/remove a formatação, indicando estado ativo conforme a seleção.

O `<textarea>` mantém sempre o Markdown atualizado a cada edição (disparando `input`). Alternar de modo sem editar não modifica o valor; editar no modo visual normaliza o texto para a forma canônica do dialeto (`*itálico*`, `- item`) preservando a formatação. A preferência de modo é salva em `localStorage` (`skeleton.markdown-editor.mode`). Atributos `required`, `rows`, `aria-invalid` e `aria-describedby` são espelhados no editor; campos obrigatórios vazios recebem foco e validação do navegador (além da validação no servidor). Textareas `disabled` ou `readonly` não são aprimorados. A barra de opções (`toolbar`) e as abas (`tablist`) suportam navegação por setas, e a área de edição é um `textbox` associado ao rótulo do campo.

- **Imagens** ([#1374](https://github.com/alaorneto/skeleton/issues/1374)): num campo com o recurso `image` e com o contexto de envio (`MarkdownTextarea(features=[..., "image"], images=...)`: o formulário de registros o monta sozinho; uma app o pede a `FileService.inline_image_upload`), a barra ganha o botão **Imagem** (`format-image`, `Ctrl+Alt+I`) ao lado do link, que abre a escolha de arquivos só com os tipos da política (`accept` com `AttachmentPolicy.image_types`). Sem contexto de envio (quem só lê, ou sem `update` no registro) o campo mostra as imagens e não tem o botão. A pessoa também **cola** um arquivo de imagem (uma captura, "Copiar imagem") ou **solta** arquivos sobre o editor: a imagem entra no ponto do cursor ou onde foi solta, nos dois modos. Imagens remotas dentro de HTML colado nunca são buscadas nem citadas, e o texto copiado de um processador ou planilha (que traz também uma figura) continua entrando como texto. Enquanto envia, um marcador **Enviando imagem…** fica no ponto escolhido (uma decoração do editor, nunca texto do Markdown) e acompanha as edições feitas no meio do envio; quando o servidor responde, o marcador vira `![texto alternativo](/o/<org>/images/<id>/)`, ou some com a mensagem do servidor sob o campo (tamanho, tipo, cota). Várias imagens de um mesmo colar, solta ou escolha entram na ordem em que vieram, mesmo que os envios terminem fora de ordem. O texto alternativo começa com o nome do arquivo sem a extensão (ou "Imagem", quando o nome não diz nada) e é editado selecionando a imagem e usando o botão **Imagem**, num diálogo como o do link (aplicar, remover a imagem, cancelar). O envio é um `fetch` `POST` com o token CSRF do formulário para a rota de `data-markdown-image-upload` ([envio](files.md#imagens-do-texto-formatado)); com envio em andamento, o formulário não é enviado ("Aguarde o envio das imagens.") e as abas de modo ficam desabilitadas. O andamento e o resultado são anunciados por uma região `aria-live` do editor. Sem JavaScript o campo continua sendo o `<textarea>`, sem envio de imagem.
- **Redução antes do envio** ([#1375](https://github.com/alaorneto/skeleton/issues/1375)): o editor prepara cada imagem no navegador (`frontend/src/markdown-editor/prepare.js`), com os limites do servidor nos atributos do campo (`data-markdown-image-max-side` e `data-markdown-image-target-bytes`, de `SKELETON_MARKDOWN_IMAGE_MAX_SIDE` e `SKELETON_MARKDOWN_IMAGE_TARGET_BYTES`, padrão 2048 px e 1,5 MB). Uma imagem com o maior lado acima do limite é reduzida na proporção, em etapas de no máximo metade com `imageSmoothingQuality = "high"`, e a orientação do EXIF é aplicada (`createImageBitmap(..., {imageOrientation: "from-image"})`). Fotos (JPEG, ou imagem sem transparência e com muitas cores) viram WebP 0,85, ou JPEG 0,85 onde o navegador não codifica WebP. Capturas de tela e diagramas (transparência, ou até 4096 cores numa amostra) continuam PNG, que não borra texto, e viram WebP sem perda só quando fica menor e o navegador reproduz os mesmos pixels (o Chromium codifica a qualidade 1 sem perda; noutro navegador fica o PNG). Acima de 1,5 MB a qualidade desce em passos de 0,05 até 0,7; se ainda não couber, a imagem é recusada com mensagem, sem envio. Um GIF animado vai como está quando cabe, e é recusado quando não cabe, porque redesenhá-lo perderia a animação. Uma imagem já pequena, leve e sem EXIF vai como está, sem ser decodificada (as dimensões vêm do cabeçalho). Enquanto isso o marcador mostra **Reduzindo imagem…**; o trabalho roda num worker com `OffscreenCanvas` (`markdown_editor-image-worker.js`, asset gerado por `frontend/` e servido da mesma origem, sem `blob:`, sob o `script-src 'self'` da CSP, que não muda), com volta para o canvas da página onde não há worker. Arquivo corrompido ou grande demais para o navegador abrir é recusado. A redução nunca substitui os limites do servidor ([imagens do texto formatado](files.md#imagens-do-texto-formatado)). Verificado no Chromium do aplicativo de desktop: foto JPEG de 4032×3024 e 8,4 MB → WebP de 2048×1536 e 816 KB; captura PNG de 3840×2160 → WebP sem perda de 2048×1152, texto legível, transparência mantida; o laço de eventos da página não parou mais de 17 ms durante a redução.
- **CSP:** o módulo é servido da mesma origem sem scripts inline, carregando o modo Markdown sob demanda via `import()` no mesmo diretório. O CSS do CodeMirror usa folhas adotadas (CSSOM) permitidas pela CSP (o build ajusta `style-mod` e falha se o trecho mudar numa atualização). O realce usa classes `tok-*` e o modo visual usa `.markdown`, ambos em `site.css` sobre os tokens do tema. Ao colar HTML, atributos `style` e `on*` são renomeados antes da leitura (`frontend/src/markdown-editor/paste.js`), evitando violações de CSP sem perder a formatação de Google Docs e Word.
- **Como acrescentar um recurso:** a lista é fechada e espelhada entre servidor e cliente. É necessário atualizar o dialeto (`skeleton/common/markdown.py` e `frontend/src/markdown-editor/dialect.js`), o corpus (`tests/fixtures/markdown/corpus.json`), o schema visual (`schema.js`), a conversão (`conversion.js`), o realce (`source-mode.js`), o comando (`commands.js`) e o botão (`TOOL_GROUPS` em `markdown_widget.py`, conferido contra `COMMANDS` por `tests/unit/test_markdown_widget.py`). Valide com `npm test` em `frontend/` e `tests/unit/test_markdown.py`.

### Campo formatado na interface declarativa

Na [interface declarativa](application-admin-ui-plan.md#5-formulário-e-detalhe-padronizados), um `TextField` ou `CharField` pode declarar `"widget": "markdown"` ([#826](https://github.com/alaorneto/skeleton/issues/826)), aceitando opcionalmente `markdown_features` (lista não vazia de recursos sem repetição; padrão: todos os do conjunto padrão, sem `image`) e `rows`:

```json
{"name": "body", "label": "Texto", "widget": "markdown", "markdown_features": ["emphasis", "lists", "link"], "rows": 8}
```

O formulário utiliza `MarkdownTextarea` com esses recursos; a página de detalhe e campos somente leitura renderizam o HTML no servidor com a mesma lista; a listagem exibe texto plano via `to_plain_text`, truncado como os demais campos. O widget exige o piso `MARKDOWN_WIDGET_CORE_MINIMUM` (0.9.0) em `compatibility.skeleton`: `package build` aplica o piso e a validação recusa versões inferiores. Um campo com `"image"` em `markdown_features` exige `MARKDOWN_IMAGES_CORE_MINIMUM` (0.33.0), e a tabela precisa aceitar imagens na `AttachmentPolicy` ([imagens do texto formatado](files.md#imagens-do-texto-formatado)). Declarar `markdown_features` sem o widget, informar recursos desconhecidos ou repetidos, ou aplicar o widget a campos não textuais é recusado tanto na validação pura quanto em `skeleton.E013`.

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

## Fluxos de processo

Em **Configuração → Fluxos**, cada lista traz na linha a ação que resolve: **Escolher quem faz** na etapa sem responsável, **Publicar** ou **Continuar** no rascunho, **Atribuir**, **Tentar de novo** ou **Passar adiante** na operação. A plataforma reutiliza lista e detalhe em leitura. O editor fala de etapas, de quem faz e do que acontece depois, em três vistas (`segmented`), com um formulário por parte, revisão e erros; as chaves ficam em **Opções avançadas** e a **Edição em JSON** continua no menu. As frases saem de `skeleton/flows/wording.py`, que traduz a definição e os problemas do validador sem mostrar chave nenhuma.

A caixa global, a da organização e o Início compartilham a célula da tarefa (`skeleton/flows/task_cell.html`: nome, resumo e quem pediu) e as ações da linha (`skeleton/flows/quick.html`). As frases de prazo, situação, resumo e histórico saem de `skeleton/flows/presentation.py`, e nenhuma chave de etapa aparece. **Rejeitar** pela linha confirma em diálogo. Na tarefa, a decisão fica logo abaixo dos dados, com os botões presos no pé da tela enquanto o formulário rola; **Devolver à fila** e **Reatribuir** ficam em **Mais ações**, e as etapas e os comentários, na coluna lateral. Antes de assumir, há um só botão. O painel do registro usa o mesmo componente nas páginas genéricas e na anotação.

## Busca textual e realce

Busca global, Ctrl K, Ajuda e busca da plataforma explicam aspas, `-` e `OU` junto ao campo. O componente `components/highlight.html` marca no servidor palavras correspondentes de rótulos e detalhes com `mark`, cores `heading` e `brand-subtle` e escape de cada segmento. O texto pode ter casado em campo que a lista não mostra. A plataforma pesquisa nomes e slugs, nomes de pessoas, sobrenomes, nomes de exibição, e-mails e catálogo, preservando a autorização de cada tela.

Nos filtros de lista e em `live_search_response`, chame o serviço da app. Ele aplica `search_queryset(rows, fields=("code", "title"), term=term)` depois de autorizar. Veja `examples/notes/views.py`, rota `search-options`. O filtro da lista inteira já carregada no navegador continua local.
