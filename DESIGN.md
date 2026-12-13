# Arquivos de design do Skeleton

O sistema de design do Skeleton é descrito em [docs/ui-design.md](docs/ui-design.md) (regras, componentes, casco e tabelas), [docs/themes.md](docs/themes.md) (os 12 tokens do tema) e [docs/appearance.md](docs/appearance.md) (marca e temas da instância). Esses documentos são a fonte da verdade. A pasta `design/` guarda o mesmo sistema desenhado no FigCraft, para quem cria telas antes de escrever o código e para os produtos derivados que trocam só o tema.

## O que fica em `design/`

| Arquivo | O que é | Como nasce |
|---|---|---|
| `design/skeleton.figcraft` | Biblioteca do sistema de design, publicada como biblioteca do FigCraft. Páginas: Capa, Fundamentos (cores em claro e escuro, tipos, espaços, raios, alvos), Ícones, Componentes, Padrões de tela e Temas. | Gerado por `design/tools/build_library.py`. |
| `design/skeleton-telas.figcraft` | Telas da administração da plataforma e dos fluxos, formulários e estados, com a biblioteca de componentes de onde elas vêm. | Trazido do material de design anterior, já sem dados de produto. Estrutura antiga (veja abaixo). |
| `design/tools/` | O gerador: `tokens.py` (variáveis e estilos), `components.py` e `composites.py` (componentes), `patterns.py` (capa, fundamentos, ícones e telas), `theme.py` (o produto que o gerador desenha) e `figcraft_script.py` (monta o roteiro da CLI). | Código versionado. |
| `design/tools/.build/` | Roteiros JSON gerados a cada execução. | Ignorado pelo git. |

Os nomes dos arquivos não levam versão: a versão é o commit. O histórico de um `.figcraft` está no git, e a revisão de uma mudança é feita pelas imagens das telas (abaixo), não pelo diff do arquivo binário.

### A biblioteca (`skeleton.figcraft`)

- **Variáveis.** Coleção **Cores** com os modos **Claro** e **Escuro**: `base/` (neutros fixos), `tema/` (os 12 tokens que um produto troca), `estado/` (cinco tons fixos: feito, andamento, atenção, falha, neutro) e `categoria/` (paleta categórica, sempre um ponto ao lado do nome). Coleção **Medidas** (espaços, raios, alvos, tamanhos de tipo, grade e casco). Coleção **Ícone**, cujos modos (Secundário, Marca, Link, Falha…) escolhem a cor do traço do ícone na instância. Cada cor com equivalente no CSS leva o nome da variável em `codeSyntax` (WEB).
- **Estilos.** Texto (Título/Página, Texto/Corpo, Texto/Link, Texto/Número…) e efeito (Sombra/Cartão, Sombra/Flutuante). Variações como sublinhado e algarismos tabulares são estilos próprios, porque uma sobreposição de estilo numa camada não sobrevive a salvar o arquivo.
- **Ícones.** Os mesmos de `skeleton/web/templates/skeleton/web/components/icon.html`, lidos do template a cada build. Cada ícone é um conjunto de variantes `Tamanho=16|20|24`, com o desenho redimensionado no gerador e traço de 1,75 × tamanho / 24.
- **Componentes.** Ações, estados e marcadores, campos e escolhas, navegação, cartões e indicadores, tabela (sempre no formato de [tabelas](docs/ui-design.md#tabelas), inclusive vazia), linha do tempo e listas, agenda do dia, menus e busca, retorno ao usuário, confirmação e sobreposições, formulários e cabeçalhos, e o casco (trilho, cabeçalho, gaveta do celular). A descrição de cada componente diz a classe ou o template do núcleo que ele representa.
- **Padrões de tela e Temas.** Telas montadas só com instâncias (lista com dados e vazia, detalhe com linha do tempo, formulário, confirmação, diálogo, celular) e as mesmas telas no modo Escuro.

### As telas antigas (`skeleton-telas.figcraft`)

Esse arquivo veio do material de design anterior à biblioteca gerada. Ele foi limpo (páginas, modos e componentes de produto removidos, dados de exemplo neutros, variáveis renomeadas para os nomes da biblioteca onde havia equivalente), mas mantém a estrutura antiga: componentes próprios na página "Componentes · biblioteca", nomes de variantes no formato `Altura=…, Conteúdo=…`, tamanhos de tipo em `tipo/titulo-1…3` e alvos em `alvo/sm|md|lg`. Use-o como referência de telas da plataforma. Tela nova nasce em `build_library.py` (página Padrões de tela), com componentes da biblioteca.

## Como regenerar

Com o FigCraft instalado e `figcraft-cli` no PATH, a partir da raiz do repositório:

```bash
py -3 design/tools/build_library.py
```

O build recria `design/skeleton.figcraft` do zero e publica a biblioteca. Leva alguns minutos. Nunca edite o arquivo à mão sem levar a mudança para o gerador: o build seguinte a desfaz.

Depois de mudar o gerador:

1. Rode o build e abra o arquivo (no FigCraft ou pelo servidor MCP do `figcraft-cli`).
2. Confira de perto, por captura de tela, os componentes e as telas que a mudança toca, em claro e escuro.
3. Rode `design.audit` no documento e trate o que for de contraste, grade e nomes.
4. Commit do gerador e do `.figcraft` juntos, no mesmo PR.

Os tokens do CSS (`frontend/src/tokens.css`) têm os mesmos valores da biblioteca, nos dois modos: cada cor de `design/tools/tokens.py` traz a propriedade CSS que a carrega, e `tests/unit/test_design_tokens.py` reprova a divergência ([#1275](https://github.com/alaorneto/skeleton/issues/1275)). Mudou uma cor? Mude nos dois lados no mesmo PR.

## Como um produto estende o Skeleton

Um produto derivado troca só o que [docs/themes.md](docs/themes.md) deixa trocar: os 12 tokens `tema/`, o logo e o nome. Tudo o mais (base, estados, categorias, tipo, espaços, componentes e telas) vem do Skeleton.

No FigCraft, isso é feito rodando **o gerador do Skeleton com o tema do produto**, e não copiando o arquivo:

```python
import build_library                     # design/tools do checkout do Skeleton
from theme import Theme

theme = Theme(name="Produto", colors={"tema/marca": ("#0B6E4F", "#3FB68B"), ...},
              logo_icon="produto", extra_icons={"produto": [<path d do logo, viewBox 24>]})
build_library.build(theme, out=..., script=..., extra=paginas_do_produto)
```

- `colors` aceita só os tokens `tema/`. O build recusa qualquer outro.
- `extra(s, lib, icons, pages)` acrescenta as páginas do produto: componentes de domínio montados com os componentes da biblioteca (`lib["Marcador"]`, `lib["Linha do dia"]`…) e o vocabulário do produto sobre eles.
- O arquivo do produto fica no repositório do produto, em `design/`, com o script dele em `design/tools/`, apontando para um checkout do Skeleton.

**Regra de onde fica um componente:** um componente vai para o Skeleton sempre que puder servir a outro projeto ou app; o produto cuida basicamente da customização de tema. Antes de desenhar uma peça no produto, veja se ela não é uma peça genérica com palavras do produto. A agenda do dia por recurso, por exemplo, é `Agenda/Linha do dia` no Skeleton, e o produto só troca os nomes.

### Por que gerar, e não estender a coleção

O FigCraft tem bibliotecas (`library.add`) e coleções estendidas (`library.extendCollection`), mas, na versão em uso, uma coleção estendida só muda as camadas ligadas às variáveis dela. Os componentes copiados da biblioteca continuam ligados às variáveis da biblioteca e não seguem o modo da extensão: um botão primário importado fica com a marca do Skeleton. Rodar o gerador com o tema do produto dá ao produto os mesmos componentes, ligados às variáveis do próprio arquivo, sem copiar código.

Outras limitações do FigCraft que o gerador contorna:

- **Ícone trocado em instância aninhada.** Um ícone trocado numa instância que está dentro de outra (dois níveis ou mais) não é redimensionado. Por isso cada ícone existe nos três tamanhos e nada é escalado.
- **Anel de foco.** É desenhado com duas sombras (4 px no tom de foco e 2 px na cor do chão). Camada sem preenchimento não projeta sombra, por isso o botão fantasma em foco ganha o fundo do cartão.
- **Identificador da biblioteca.** Cada build gera um identificador novo. Um arquivo que adicionou a biblioteca precisa adicioná-la de novo depois de um build.

## O skill `figcraft-sistema-de-design`

O skill `figcraft-sistema-de-design` (plugin de mesmo nome) é o guia para trabalhar no FigCraft de modo que o arquivo seja reaproveitável: variáveis com modos, quadros, componentes, instâncias e variantes, ícones como componentes, camadas com nome e conferência sem perda. Ele também descreve a CLI, o servidor MCP e o formato `.figcraft`.

Use o skill (ou leia o `SKILL.md` dele) sempre que for:

- mudar o gerador em `design/tools/` ou criar um componente ou tela na biblioteca;
- criar ou revisar o arquivo de design de um produto derivado;
- converter um desenho sem estrutura (SVG importado, arquivo antigo) em componentes;
- revisar visualmente um `.figcraft` (captura de tela, `design.audit`).

Prefira o servidor MCP ou a CLI do `figcraft-cli` à interface: o resultado é reproduzível e conferível.
