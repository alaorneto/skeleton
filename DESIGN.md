# Arquivos de design do Skeleton

O sistema de design do Skeleton é descrito em [docs/ui-design.md](docs/ui-design.md) (regras, componentes, casco e tabelas), [docs/themes.md](docs/themes.md) (os 12 tokens do tema) e [docs/appearance.md](docs/appearance.md) (marca e temas da instância). Esses documentos são a fonte da verdade. A pasta `design/` guarda o mesmo sistema desenhado no FigCraft, para quem cria telas antes de escrever o código e para os produtos derivados que trocam só o tema.

## Requisito obrigatório: Design-First antes da implementação

> [!IMPORTANT]
> **Nenhuma tela nova — nem alteração estrutural de uma tela existente — pode ser implementada em código antes de ser planejada, desenhada e validada no sistema de design (`design/`).**

Todo trabalho que crie uma tela, fluxo, estado ou variação estrutural de interface deve seguir esta ordem obrigatória:

1. **Planejar e mapear na matriz de telas:** identificar em qual página canônica de `design/skeleton.figcraft` a tela pertence (padrões base, entrada/sistema, organização ou conta/plataforma) e quais componentes existentes da biblioteca ela reutiliza. Se uma peça puder servir a mais de uma tela ou produto derivado, ela entra primeiro na biblioteca (`design/tools/components.py` ou `composites.py`).
2. **Desenhar no gerador FigCraft (`design/tools/`):** implementar a tela usando exclusivamente variáveis de cor/medida, estilos de texto/sombra e instâncias de componentes da biblioteca (nunca valores soltos nem desenho ad-hoc fora do gerador).
3. **Cobrir todos os estados e invariantes visuais:** desenhar os estados reais da tela — dados preenchidos, estado vazio com próximo passo, estado de erro/validação quando aplicável, foco de teclado, ações destrutivas, **dimensões uniformes (mesma largura e altura) para cartões pertencentes à mesma área/grade**, hierarquia clara entre cabeçalho de tabela (`base/table-head`) e realce de linha (`base/row-hover`), e variante em modo **Claro** e **Escuro** (e versão móvel quando a tela tiver layout responsivo próprio).
4. **Validar visualmente e auditar:** gerar `design/skeleton.figcraft`, exportar e inspecionar visualmente as capturas de tela e executar `design.audit` garantindo **0 achados de severidade alta (`high: 0`)** em contraste, corte de layout (`layout.clipped`), estouro de texto (`layout.text-overflow`) e tipografia.
5. **Aprovar antes de codificar:** revisar as telas renderizadas (na issue ou no PR de design) antes de iniciar a implementação de templates Django, views ou CSS. Quando a mudança tocar tokens (`tokens.py`), atualizar `frontend/src/tokens.css`, `docs/ui-design.md` e `tests/unit/test_design_tokens.py` em sincronia no mesmo PR.

## O que fica em `design/`

| Arquivo | O que é | Como nasce |
|---|---|---|
| `design/skeleton.figcraft` | Biblioteca e catálogo completo de telas do sistema de design, publicado como biblioteca do FigCraft. Páginas: Capa, Fundamentos (cores claro/escuro, tipografia, espaços, raios, sombras e alvos), Ícones, Componentes, Padrões de tela, Telas · Entrada e Sistema, Telas · Organização, Telas · Conta e Plataforma, Interações e Temas. | Gerado por `design/tools/build_library.py`. |
| `design/skeleton-telas.figcraft` | Acervo histórico de telas detalhadas da administração da plataforma e seus fluxos. Mantido como referência legada; toda tela nova ou revisada nasce em `design/tools/screens.py` / `patterns.py`. | Referência histórica. |
| `design/tools/` | O gerador: `tokens.py` (variáveis e estilos), `components.py`, `composites.py`, `workflows.py` e `search_fields.py` (biblioteca de componentes; `search_fields.py` desenha a busca no servidor, `Busca ao vivo/*`, o filtro da lista, `Busca/Filtro da lista`, e o editor de texto formatado, [#1348](https://github.com/alaorneto/skeleton/issues/1348), com o botão Imagem, os estados de envio e o diálogo do texto alternativo, `Editor de texto formatado/Diálogo da imagem`, [#1374](https://github.com/alaorneto/skeleton/issues/1374)), `patterns.py` (capa, fundamentos, ícones e os 8 padrões base), `screens.py` (telas canônicas de todas as superfícies do sistema), `theme.py` (tema do produto) e `figcraft_script.py` (construtor de scripts da CLI). | Código versionado. |
| `design/tools/.build/` | Roteiros JSON gerados a cada execução. | Ignorado pelo git. |

Os nomes dos arquivos não levam versão: a versão é o commit. O histórico de um `.figcraft` está no git, e a revisão de uma mudança é feita pelas imagens das telas, não pelo diff do arquivo binário.

## Cobertura canônica de telas do sistema

Toda tela implementada em `skeleton/web/templates/` deve estar coberta por uma tela canônica ou padrão de tela documentado abaixo:

| Página no FigCraft | Tela canônica | Superfícies / templates cobertos |
|---|---|---|
| **Padrões de tela** | `Lista com dados` | Listagens paginadas com indicadores KPI, filtros e tabela clicável (`organizations.html`, `records.html`, `users.html`, `audit.html`, `jobs.html`, `domains.html`, `api_clients.html`) |
| **Padrões de tela** | `Lista vazia` | Estado vazio dentro de tabela com cabeçalho visível e próximo passo (`components/empty-row.html`) |
| **Padrões de tela** | `Detalhe com linha do tempo` | Detalhe de registro com trilha, cabeçalho, abas, grade de valores, administradores, linha do tempo e comentários (`detail.html`, `platform/organization.html`, `platform/user.html`, `platform/app.html`) |
| **Padrões de tela** | `Formulário` | Formulário multi-seção com resumo de erros, erros inline, seletor de armazenamento e barra de ações fixa elevada (`form.html`, `platform/form.html`, `organization_settings.html`, `appearance/theme_form.html`) |
| **Padrões de tela** | `Confirmação` | Confirmação de nível 4 com consequências, justificativa, palavra em branco e foco inicial em Cancelar (`confirm.html`, `platform/confirm.html`, `leave.html`) |
| **Padrões de tela** | `Diálogo sobre a lista` | Confirmação custosa nível 2 com véu, botão fechar neutro e rodapé separado (`Sobreposição/Diálogo`) |
| **Padrões de tela** | `Celular · lista` | Lista móvel responsiva com alvos de toque de 44 px, busca e cartões clicáveis (`base.html` mobile) |
| **Padrões de tela** | `Celular · gaveta` | Gaveta móvel de navegação com seletor de contexto, utilitários separados e elevação flutuante (`components/drawer-quick.html`) |
| **Telas · Entrada e Sistema** | `Entrada · Login` | Autenticação por email/senha, SSO/OIDC/LDAP e cadastro (`account/login.html`, `account/signup.html`, `account/ldap_login.html`, `socialaccount/login.html`) |
| **Telas · Entrada e Sistema** | `Entrada · MFA e Verificação` | Autenticação em dois fatores, reautenticação, códigos de recuperação e convites (`mfa/*`, `account/reauthenticate.html`, `account/invitation.html`) |
| **Telas · Entrada e Sistema** | `Setup inicial · Etapas` | Assistente de instalação inicial em etapas (`skeleton/setup/*`, `setup_wizard_step.html`) |
| **Telas · Entrada e Sistema** | `Sistema · Erro e Manutenção` | Páginas de erro 400/403/404/500 e página de manutenção (`400.html`–`500.html`, `error.html`, `maintenance.html`, `portal/unavailable.html`) |
| **Telas · Organização** | `Organização · Início` | Painel inicial da organização com indicadores, linha do dia, atalhos de apps e avisos (`home.html`, `dashboard.html`, `applications.html`) |
| **Telas · Organização** | `Organização · Busca global (Ctrl + K)` | Paleta de comandos e busca global via POST com CSRF, com pílulas de estado de sinais de contexto nos resultados (`components/palette.html`, `components/palette-results.html`, `search.html`, `platform/search.html`, [#1382](https://github.com/alaorneto/skeleton/issues/1382)) |
| **Telas · Organização** | `Organização · Busca global (Recentes)` | Paleta aberta sem termo e lista de acessos recentes na página de busca, com rótulo do conceito, pílulas de contexto, remoção por item, limpar lista e Desfazer em 8 s (`Ctrl + Z`) (`components/palette-recent.html`, `components/recent-list.html`, [#1384](https://github.com/alaorneto/skeleton/issues/1384)) |
| **Telas · Organização** | `Organização · Configurações (Hub)` | Hub administrativo da organização agrupado por assunto (`settings/hub.html`, `settings/*`, `application_admin.html`) |
| **Telas · Organização** | `Organização · Membros e Acesso` | Membros, papéis, convites, admissão e domínios (`access_list.html`, `admission/*`, `settings/membership.html`) |
| **Telas · Organização** | `Organização · Cobrança e Limites` | Pacote vigente, medidores de consumo/limites e faturas (`billing.html`, `billing_package.html`, `consumption.html`, `platform/organization_billing.html`) |
| **Telas · Organização** | `Organização · Portal e Página pública` | Página pública em blocos (a landing page em pacote é um documento próprio, com desenho de quem a escreve; [guia](docs/landing-pages.md)) e portal externo sem trilho administrativo (`pages/public.html`, `pages/editor.html`, `portal/home.html`, `portal/organization.html`) |
| **Telas · Conta e Plataforma** | `Conta · Perfil e Aparência` | Perfil pessoal, seletor de tema Claro/Escuro/Sistema, dispositivos conectados e privacidade LGPD (`account/profile.html`, `account/connected_devices.html`, `privacy.html`) |
| **Telas · Conta e Plataforma** | `Conta · Ajuda` | A Ajuda da pessoa fora de uma organização (`/help/`, [#1328](https://github.com/alaorneto/skeleton/issues/1328)): busca, "Sobre a página em que você estava", "Para começar" e assuntos em cartões, com os artigos das apps das organizações dela e, com papel da plataforma, os da plataforma; sem fontes da organização nem "Abrir chamado" (`skeleton_helpcenter/home.html` em `page.html`) |
| **Telas · Conta e Plataforma** | `Plataforma · Visão geral` | Painel geral da instância com alertas operacionais, indicadores, saúde de nós e atalhos (`platform/overview.html`, `platform/insights.html`, `platform/nodes.html`) |
| **Telas · Conta e Plataforma** | `Plataforma · Atualização (Fluxo)` | Fluxo guiado de atualização do núcleo e aplicativos em etapas (`platform/updates/*`) |
| **Telas · Conta e Plataforma** | `Plataforma · Painel lateral (Ajustar limite)` | Painel lateral contextual sobre a lista (`platform/organization_limits.html`, `Sobreposição/Painel lateral`) |
| **Interações** | 25 exemplos em claro e escuro | Cadastros, seletores, menus, diálogos, busca, estados da lista, telas móveis, painel e confirmação. Consulte a [revisão por quadro](design/revisao-ui.md) e a [cobertura dos templates](design/cobertura.md). |
| **Temas** | Comparação Claro × Escuro | Verificação lado a lado de padrões base e telas-chave nos dois modos (`Claro` e `Escuro`). |

### A biblioteca (`skeleton.figcraft`)

- **Variáveis.** Coleção **Cores** com os modos **Claro** e **Escuro**: `base/` (neutros fixos, incluindo `base/disabled` com contraste WCAG AA >= 4,5:1), `tema/` (os 12 tokens que um produto troca), `estado/` (cinco tons fixos) e `categoria/` (paleta categórica). Coleção **Medidas** (espaços, raios, alvos, tamanhos de tipo, grade e casco). Coleção **Ícone** (modos para a cor do traço). Cada cor com equivalente no CSS leva o nome da variável em `codeSyntax` (WEB).
- **Estilos.** Texto (sem tracking negativo abaixo de 24 px) e efeito em 3 níveis neutros (`Sombra/Cartão`, `Sombra/Barra fixa`, `Sombra/Flutuante`).
- **Ícones.** Os mesmos de `skeleton/web/templates/skeleton/web/components/icon.html`, lidos do template a cada build, nas variantes `Tamanho=16|20|24`.
- **Componentes e Telas.** A biblioteca de componentes em `Componentes` e todas as telas canônicas do sistema em `Padrões de tela`, `Telas · Entrada e Sistema`, `Telas · Organização`, `Telas · Conta e Plataforma`, `Interações` e `Temas`.

## Como regenerar

Com o FigCraft instalado e `figcraft-cli` no PATH, a partir da raiz do repositório:

```bash
py -3 design/tools/build_library.py
```

O build recria `design/skeleton.figcraft` do zero e publica a biblioteca. Nunca edite o arquivo à mão sem levar a mudança para o gerador: o build seguinte a desfaz.

Depois de mudar o gerador:

1. Rode o build e exporte as telas tocadas pela mudança (claro e escuro).
2. Confira visualmente cada captura de tela (alinhamento, espaçamento, foco, contraste, ausência de cortes).
3. Rode `design.audit` em todas as páginas e garanta **0 achados de severidade alta**.
4. Commit do gerador, do `.figcraft` e da atualização da matriz neste `DESIGN.md` juntos no mesmo PR (antes ou no início da implementação de código).

Os tokens do CSS (`frontend/src/tokens.css`) têm os mesmos valores da biblioteca, nos dois modos: cada cor de `design/tools/tokens.py` traz a propriedade CSS que a carrega, e `tests/unit/test_design_tokens.py` reprova a divergência. Mudou uma cor? Mude nos dois lados no mesmo PR.

## Como um produto estende o Skeleton

Um produto derivado troca só o que [docs/themes.md](docs/themes.md) deixa trocar: os 12 tokens `tema/`, o logo e o nome. Tudo o mais vem do Skeleton rodando o gerador com o `Theme` do produto (`design/tools/theme.py`). As telas de domínio do produto entram por `extra(s, lib, icons, pages)` seguindo a mesma regra **Design-First** antes da implementação.

## Fluxos e sobreposições da [#1354](https://github.com/alaorneto/skeleton/issues/1354)

Na página **Interações**, compare as duas colunas da mesma linha. A esquerda usa o modo Claro e a direita usa o Escuro. Consulte a [revisão por quadro](design/revisao-ui.md) para conferir o comportamento esperado e o [inventário de templates](design/cobertura.md) para localizar a superfície correspondente.

- Na plataforma, use `Tabela` com `Conteúdo=Vazia` para o primeiro uso. Com filtros sem correspondência, use `Conteúdo=Sem resultados` e preserve a ação de limpar filtros.
- Para cadastrar uma organização, use `Formulário/Cadastro de organização`. A variante Celular empilha os campos. Em `Lista de escolha`, a variável `espaço/16` separa a caixa da seta da face interna da borda direita. A barra de ações termina com a ação principal à direita.
- Dentro de uma organização, use `Menu/Painel` com `Contexto=Lista` para as transferências da tabela. Mostre apenas as ações disponíveis. A paleta distingue resultados de busca e acessos recentes.
- Ao auditar, use `design.audit` com `scope=document` para o resumo. Repita com `ids` de cada quadro de nível superior e de cada seção da página Componentes. Confira `high: 0`, `truncated: false` e `unchecked: []` nos grupos para evitar que o limite de medição esconda cortes.

## Reuso de navegação e atalhos

Em subníveis com Voltar, instancie `Navegação/Trilha` antes do título. Para dois níveis ou no celular use `Navegação/Trilha curta`. Vincule apenas os ancestrais e exiba o destino atual em texto. Oculte a área redundante do cabeçalho com a propriedade `Mostrar área`. Os passos do assistente indicam progresso e coexistem com a trilha.

Use `Atalho/Tecla compacta` no cabeçalho e `Atalho/Tecla` nas instruções da busca. Separe teclas simultâneas por + e alternativas por “ou”. Reutilize `Preferências/Tema` na conta e no menu e preserve a variável de largura comum de marca e trilho. Após gerar, valide o arquivo publicado com `tests/unit/test_design_library.py`.

## Fluxos de processo (#1390)

Organização reúne catálogo, detalhe, responsáveis, editor, painel do registro e histórico.
Conta reúne decisões e filas. Plataforma reutiliza catálogo e detalhe em leitura.
Os quadros usam Cabeçalho de página, Apoio, Busca ao vivo e Botão em ambos os modos.

## Busca e resultados

`Busca/Realce` e `Busca/Dica` são componentes da biblioteca usados nas telas de busca global, plataforma, Ajuda e paleta. As instâncias herdam o modo de cor do quadro. O realce usa `base/heading` sobre `tema/marca-névoa-linha`.
