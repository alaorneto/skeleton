# Arquivos de design do Skeleton

O sistema de design do Skeleton é descrito em [docs/ui-design.md](docs/ui-design.md) (regras, componentes, casco e tabelas), [docs/themes.md](docs/themes.md) (os 12 tokens do tema) e [docs/appearance.md](docs/appearance.md) (marca e temas da instância). Esses documentos são a fonte da verdade. A pasta `design/` guarda o mesmo sistema desenhado no FigCraft, para quem cria telas antes de escrever o código e para os produtos derivados que trocam só o tema.

## Requisito obrigatório: Design-First antes da implementação

> [!IMPORTANT]
> **Nenhuma tela nova — nem alteração estrutural de uma tela existente — pode ser implementada em código antes de ser planejada, desenhada e validada no sistema de design (`design/`).**

Todo trabalho que crie uma tela, fluxo, estado ou variação estrutural de interface deve seguir esta ordem obrigatória:

1. **Planejar e mapear na matriz de telas:** identificar em qual página de `design/skeleton.figcraft` a tela pertence ([Cobertura das telas](#cobertura-das-telas)) e quais componentes existentes da biblioteca ela reutiliza. Se uma peça puder servir a mais de uma tela ou produto derivado, ela entra primeiro na biblioteca (`design/tools/components.py`, `composites.py` ou, para um bloco de tela, `pieces.py`).
2. **Desenhar como dado (`design/telas/`):** acrescentar ou mudar a linha da tela no `.jsonl` da área. O gerador monta o quadro usando exclusivamente variáveis de cor/medida, estilos de texto/sombra e instâncias de componentes da biblioteca (nunca valores soltos nem desenho ad-hoc fora do gerador).
3. **Cobrir todos os estados e invariantes visuais:** desenhar os estados reais da tela — dados preenchidos, estado vazio com próximo passo, estado de erro/validação quando aplicável, foco de teclado, ações destrutivas, **dimensões uniformes (mesma largura e altura) para cartões pertencentes à mesma área/grade**, hierarquia clara entre cabeçalho de tabela (`base/table-head`) e realce de linha (`base/row-hover`), e variante em modo **Claro** e **Escuro** (e versão móvel quando a tela tiver layout responsivo próprio).
4. **Validar visualmente e auditar:** gerar `design/skeleton.figcraft`, exportar e inspecionar visualmente as capturas de tela e executar `design.audit` garantindo **0 achados de severidade alta (`high: 0`)** em contraste, corte de layout (`layout.clipped`), estouro de texto (`layout.text-overflow`) e tipografia.
5. **Aprovar antes de codificar:** revisar as telas renderizadas (na issue ou no PR de design) antes de iniciar a implementação de templates Django, views ou CSS. Quando a mudança tocar tokens (`tokens.py`), atualizar `frontend/src/tokens.css`, `docs/ui-design.md` e `tests/unit/test_design_tokens.py` em sincronia no mesmo PR.

## O que fica em `design/`

| Arquivo | O que é | Como nasce |
|---|---|---|
| `design/skeleton.figcraft` | Biblioteca, blocos de tela e um quadro por template de página do sistema. Páginas: Capa, Fundamentos, Ícones, Componentes, Padrões de tela, Interações, Temas, Blocos de tela, as oito páginas `Telas · …`, Celular e Modo escuro. | Gerado por `design/tools/build_screens.py`. |
| `design/telas/*.jsonl` | As telas como dado: um arquivo por página do FigCraft e uma linha por template (título, casco, item ativo do trilho, abas, blocos, ações). A primeira linha do arquivo dá o nome da página. | Editado à mão. |
| `design/skeleton-telas.figcraft` | Acervo histórico de telas da administração da plataforma e seus fluxos. Não é referência para tela nova. | Referência histórica. |
| `design/tools/` | O gerador, em três partes. **Biblioteca:** `build_library.py`, `tokens.py` (variáveis e estilos), `components.py`, `composites.py`, `workflows.py`, `search_fields.py` (busca no servidor, filtro da lista e editor de texto formatado), `patterns.py` (capa, fundamentos, ícones e padrões base), `screens.py` (exemplos de Interações) e `theme.py` (tema do produto). **Blocos de tela:** `pieces.py` (cabeçalho, painel, tabela, campo, estado, consequências) e `rails.py` (itens do trilho por contexto). **Telas:** `compose.py` (monta um quadro a partir de uma linha) e `build_screens.py` (a entrada). `figcraft_script.py` escreve os roteiros da CLI. | Código versionado. |
| `design/tools/.build/` | Roteiros JSON gerados a cada execução. | Ignorado pelo git. |

Os nomes dos arquivos não levam versão: a versão é o commit. O histórico de um `.figcraft` está no git, e a revisão de uma mudança é feita pelas imagens das telas, não pelo diff do arquivo binário.

## Cobertura das telas

Todo template de página de `skeleton/` tem uma linha em `design/telas/` e, com ela, um quadro no arquivo. O nome do quadro é `Título · caminho do template`, e é assim que se vai do código ao desenho e de volta. Fragmentos, emails e bases herdadas não têm quadro próprio: aparecem nas telas que os usam ([inventário de templates](design/cobertura.md)).

| Página no FigCraft | Dados | O que reúne |
|---|---|---|
| **Padrões de tela** | `patterns.py` | Os moldes: lista com dados, lista vazia, detalhe, formulário, confirmação, diálogo, lista e gaveta no celular |
| **Interações** | `screens.py`, `workflows.py` | Seletores, menus, diálogos, busca, painel e confirmação, em claro e escuro ([revisão por quadro](design/revisao-ui.md)) |
| **Blocos de tela** | `pieces.py`, `rails.py` | As peças que o gerador combina para montar uma tela |
| **Telas · Aplicativo de exemplo** | `01-aplicativo-de-exemplo.jsonl` | Lista, detalhe e formulário de uma app didática |
| **Telas · Entrada e instalação** | `02-entrada-e-instalacao.jsonl` | Entrar, criar conta, dois fatores, convites, instalação, erros e manutenção |
| **Telas · Minha conta** | `03-minha-conta.jsonl` | Perfil, e-mail, dois fatores, dispositivos, notificações, tokens e dados pessoais |
| **Telas · Organização** | `04-organizacao.jsonl` | Início, tarefas, busca, registros, ajuda, chamados e portal |
| **Telas · Configuração** | `05-configuracao.jsonl` | Pessoas e acesso, plano, páginas, comunicação, fluxos, dados e integrações da organização (a landing page em pacote é um documento próprio, com desenho de quem a escreve; [guia](docs/landing-pages.md)) |
| **Telas · Plataforma · Gestão** | `06-plataforma-gestao.jsonl` | Organizações, identidades, pacotes, cobrança, chamados e aparência |
| **Telas · Plataforma · Operação** | `07-plataforma-operacao.jsonl` | Atualizações, jobs, nós, indicadores, auditoria e resgate |
| **Telas · Confirmações** | `08-confirmacoes.jsonl` | Confirmações que servem a mais de uma área |
| **Celular** e **Modo escuro** | `"also"` na linha da tela | As telas que a linha pede também em 390 px (`celular`) ou no modo Escuro (`escuro`) |
| **Temas** | `patterns.py` | Comparação lado a lado de Claro e Escuro |

### A biblioteca (`skeleton.figcraft`)

- **Variáveis.** Coleção **Cores** com os modos **Claro** e **Escuro**: `base/` (neutros fixos, incluindo `base/disabled` com contraste WCAG AA >= 4,5:1), `tema/` (os 12 tokens que um produto troca), `estado/` (cinco tons fixos) e `categoria/` (paleta categórica). Coleção **Medidas** (espaços, raios, alvos, tamanhos de tipo, grade e casco). Coleção **Ícone** (modos para a cor do traço). Cada cor com equivalente no CSS leva o nome da variável em `codeSyntax` (WEB).
- **Estilos.** Texto (sem tracking negativo abaixo de 24 px) e efeito em 3 níveis neutros (`Sombra/Cartão`, `Sombra/Barra fixa`, `Sombra/Flutuante`).
- **Ícones.** Os mesmos de `skeleton/web/templates/skeleton/web/components/icon.html`, lidos do template a cada build, nas variantes `Tamanho=16|20|24`.
- **Componentes e Telas.** A biblioteca de componentes em `Componentes` e as telas nas páginas da [cobertura](#cobertura-das-telas), montadas só com instâncias.

## Como regenerar

Com o FigCraft instalado e `figcraft-cli` no PATH, a partir da raiz do repositório:

```bash
py -3 design/tools/build_screens.py              # tudo; cerca de 2 minutos
py -3 design/tools/build_screens.py --screens    # reaproveita a última biblioteca; segundos
py -3 design/tools/build_screens.py --screens --only jobs --out previa.figcraft
```

O build recria `design/skeleton.figcraft` do zero e publica a biblioteca. Nunca edite o arquivo à mão sem levar a mudança para o gerador: o build seguinte a desfaz.

Para mudar uma tela, mude a linha dela em `design/telas/`. Quando o desenho está à frente do código, a linha diz por quê: `change` (o que melhora para a pessoa), `scenarios` (as atividades que motivaram a mudança) e `code` (o que o servidor ainda precisa fazer). Para mudar o que se repete, mude o componente ou o bloco. Depois:

1. Rode o build e exporte as telas tocadas pela mudança (claro e escuro).
2. Confira visualmente cada captura de tela (alinhamento, espaçamento, foco, contraste, ausência de cortes).
3. Rode `design.audit` em todas as páginas e garanta **0 achados de severidade alta**.
4. Commit dos dados, do gerador e do `.figcraft` juntos no mesmo PR (antes ou no início da implementação de código).

Os tokens do CSS (`frontend/src/tokens.css`) têm os mesmos valores da biblioteca, nos dois modos: cada cor de `design/tools/tokens.py` traz a propriedade CSS que a carrega, e `tests/unit/test_design_tokens.py` reprova a divergência. Mudou uma cor? Mude nos dois lados no mesmo PR.

## Como um produto estende o Skeleton

Um produto derivado troca só o que [docs/themes.md](docs/themes.md) deixa trocar: os 12 tokens `tema/`, o logo e o nome. Tudo o mais vem do Skeleton rodando o gerador com o `Theme` do produto (`design/tools/theme.py`). O produto chama `build()` de `design/tools/build_screens.py` com um `Product`: tema, pasta de telas, trilhos, página própria da biblioteca (`extra`) e blocos próprios (`blocks`). Um arquivo só de telas, que usa o do produto como biblioteca, sai de `build_linked()`. As telas de domínio seguem a mesma regra **Design-First**.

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
