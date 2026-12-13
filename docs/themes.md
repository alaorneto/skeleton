# Criar e publicar um tema da instância

Este guia mostra como transformar um sistema de design (cores, tipografia, raios e logos) em um **pacote de tema** validado, instalado e ativo numa instância, sem alterar os templates do núcleo. Para a especificação completa do formato, das rotas e da precedência, consulte a referência em [aparência da instância](appearance.md). Agentes seguem o skill `instance-theme` (`.claude/skills/instance-theme/`), que resume este fluxo.

## Antes de começar

Na arquitetura em três camadas da **v6** ([interface SSR](ui-design.md#arquitetura-em-três-camadas-v6), epic [#1280](https://github.com/alaorneto/skeleton/issues/1280)), um tema altera **apenas a identidade visual do produto**, nunca a estrutura, o layout nem os fundamentos da base:

- **O tema troca apenas 12 tokens de cor (7 de marca + 5 de identidade), o logo (claro e escuro), o ícone (favicon), o nome do produto e o rodapé.**
- **A base fixa e nenhum tema de produto deve redefinir:** neutros (`ground`, `card`, `wash`, `line`, `edge`, `secondary`, `strong`, `body`), os **cinco tons de estado** (`Feito`, `Em andamento`, `Atenção`, `Falha`, `Neutro`), a paleta categórica de oito matizes, a tipografia (IBM Plex Sans em caixa de frase), o ritmo de espaço, os raios (`6/8/12 px`), os alvos e a forma dos componentes (abas sublinhadas, marca de 3 px no trilho, tabelas clicáveis). Se o produto precisar de um componente, estado ou arranjo novo, o caminho é alterar a base (núcleo) ou criar um componente de domínio na app com peças da base, nunca uma regra de tema.

> **Nota de transição:** o formato técnico do pacote de tema continua suportando `tokens.radius`, `tokens.font`, `fonts` e `theme.css` (inclusive tokens de transição de [#1255](https://github.com/alaorneto/skeleton/issues/1255)) enquanto a base converge integralmente para os padrões v6 em [#1275](https://github.com/alaorneto/skeleton/issues/1275). Novos temas de produto devem seguir estritamente o contrato de 12 tokens abaixo.

A precedência da marca é aplicada campo a campo nesta ordem:

1. **Organização** (nas telas e e-mails dela);
2. **Marca da instância** (o que o administrador definiu em `/platform/appearance/`);
3. **Tema ativo** (o que o pacote trouxe);
4. **Núcleo**.

Assim, um pacote preenche apenas os campos que a marca da instância deixou vazios e nunca sobrescreve o que o administrador configurou.

## Estrutura do pacote

O pacote é preparado em um diretório no repositório do projeto e compactado em um `.zip` com os arquivos diretamente na raiz:

```text
aurora/
├── theme.json            o manifesto (obrigatório)
├── theme.css             CSS personalizado (opcional)
├── images/
│   ├── logo.svg          logo para fundo claro (PNG, JPEG, WebP ou SVG)
│   ├── logo-dark.svg     logo para fundo escuro (opcional, só com o logo)
│   └── icon.png          ícone/favicon: PNG 512 × 512
├── fonts/
│   └── aurora-sans.woff2 até 8 fontes .woff2
├── LICENSES/
│   └── OFL.txt           licenças das fontes (recomendado)
└── README.md             opcional
```

Exemplo completo de `theme.json`:

```json
{
  "format": 1,
  "id": "org.example.theme.aurora",
  "version": "1.0.0",
  "name": "Aurora",
  "description": "Tema da marca Aurora.",
  "publisher": "org.example",
  "compatibility": {"skeleton": ">=0.3.0,<0.4.0"},
  "tokens": {"brand_color": "#1d4ed8", "radius": "default", "font_family": "Aurora Sans"},
  "brand": {"product_name": "Aurora", "footer_text": "Aurora · atendimento ao cliente"},
  "images": {"logo": "images/logo.svg", "logo_dark": "images/logo-dark.svg", "icon": "images/icon.png"},
  "fonts": [{"family": "Aurora Sans", "file": "fonts/aurora-sans.woff2", "weight": "100 900", "style": "normal"}],
  "css": "theme.css"
}
```

- `id` é o identificador estável do pacote (letras minúsculas, números, `.`, `-` e `_`); `version` deve subir a cada publicação, pois a instância só aceita atualizações com versão maior para o mesmo `id`.
- `compatibility.skeleton` informa a faixa de versões do núcleo em que o tema foi validado.
- `tokens` define os parâmetros que o núcleo converte em CSS; `brand`, `images` e `fonts` compõem o restante da identidade.

Todas as regras de validação e limites de cada campo constam na tabela de [pacote de tema](appearance.md#pacote-de-tema).

## Do sistema de design para os tokens

No contrato v6 (`06 Contrato de tema e extensao`), um tema de produto troca **exclusivamente 12 tokens de cor**, mais logo, ícone e nome:

| Papel (v6) | Uso | No pacote |
|---|---|---|
| **Marca (7 tokens):** `marca`, `marca-hover`, `link`, `marca-tinta`, `marca-névoa`, `marca-névoa-linha`, `foco` | Botão primário, hover, links, abas ativas, item ativo do trilho, opção escolhida, contador, chip ativo, botão suave e anel de foco — **nunca em títulos, ícones em repouso ou fundos decorativos** | `tokens.brand_color` (atinge contraste AA 4,5:1 com branco): gera toda a escala `--color-cobalt-*` e as variantes do modo escuro automaticamente, garantindo que uma organização com cor própria continue vencendo pela ordem do CSS. Nunca fixe `--color-cobalt-*` nem `--color-brand*` em `theme.css` |
| **Identidade (5 tokens):** `identidade`, `identidade-névoa`, `identidade-linha`, `identidade-média`, `identidade-suave` | Avatares, ladrilhos de ícone, série concluída em faixas, medidores e séries secundária/terciária de gráficos — **nunca em algo clicável** | `--color-identity` e `--color-identity-soft` (além dos três passos de série de gráfico/faixa em [#1275](https://github.com/alaorneto/skeleton/issues/1275)), com variantes no `@media (prefers-color-scheme: dark)` |
| **Logo horizontal e versão escura** | Cabeçalho e e-mails | `images.logo` e `images.logo_dark` |
| **Símbolo / favicon** | Favicon e manifesto PWA | `images.icon` (PNG 512 × 512) |
| **Nome e rodapé** | Título das páginas, cabeçalho (sem logo) e rodapé | `brand.product_name` e `brand.footer_text` |

**O que permanece fixo na base (não redefina em temas de produto v6):**

- **Neutros** (`#FAFBFD`…`#0F172A` no claro; `#0A0C12`…`#F1F5F9` no escuro): mantêm a mesma aparência entre a plataforma e os produtos.
- **Os cinco tons de estado** (`Feito`, `Em andamento`, `Atenção`, `Falha`, `Neutro`) e a **paleta categórica de 8 matizes**: um tema verde nunca pode confundir "Em andamento" com "Feito".
- **Tipografia, espaço, raios e forma dos componentes:** IBM Plex Sans (`tokens.font: "default"`, sem arquivos de fonte), caixa de frase, abas sublinhadas, marca de 3 px no trilho, marcador de 6 px e controles de 8 px / cartões de 12 px (`tokens.radius: "default"`).

Para modo escuro em `theme.css`, use sempre `@media (prefers-color-scheme: dark) { :root { … } }` — nunca `data-theme`, `[data-color-scheme]` nem script. Quando a pessoa força o modo claro ou escuro, o núcleo serve o mesmo `theme.css` com a media query resolvida para a escolha dela.

**Compatibilidade técnica e tokens de transição:** o contrato estável aceito pelo validador de pacotes continua compreendendo `--color-*`, `--radius-*`, `--font-*`, as escolhas de estilo de transição ([#1255](https://github.com/alaorneto/skeleton/issues/1255): `--label-*`, `--nav-active-*`, `--row-height*`, `--icon-stroke`, `--location-color`, `--tab-*`, `--segmented-*`, que estão sendo promovidas a padrão fixo da base em [#1275](https://github.com/alaorneto/skeleton/issues/1275)) e as classes de componente listadas em [UI](ui-design.md#marca-e-tema-da-instância). Classes utilitárias do Tailwind e a estrutura interna dos templates **não** fazem parte do contrato e podem mudar entre versões.

Exemplo mínimo de `theme.css` (v6, definindo apenas a identidade e preservando a marca via `tokens.brand_color`):

```css
:root {
  --color-identity: #035258;
  --color-identity-soft: #e8f3f2;
}
@media (prefers-color-scheme: dark) {
  :root {
    --color-identity: #6cc0b9;
    --color-identity-soft: #0c2a2c;
  }
}
```

## Regras do CSS que pegam autores

Todo CSS personalizado passa pela [barreira do CSS personalizado](appearance.md#css-personalizado). Os pontos que costumam surpreender autores são:

- `<` é proibido **inclusive dentro de comentários**: `/* carregado depois do <style> */` é recusado. Escreva "depois do style da organização".
- `url(` é proibido em qualquer posição: fontes devem ser declaradas em `fonts` e imagens em `images`, nunca no CSS. Regras `@font-face` com `src: local("Nome")` passam na validação, mas só surtem efeito se a fonte estiver instalada no dispositivo.
- `@import`, `@charset`, `@namespace`, `image-set(`, `image(`, `src(`, `expression(`, `javascript:`, `behavior` e `-moz-binding` são recusados, mesmo ofuscados com escapes CSS ou quebras `\r`/`\f`.
- O limite é de 32 KiB. Em caso de erro, a mensagem aponta a linha exata: `theme.css: Linha 3: o CSS não pode usar url(.`

## Fontes

O pacote aceita apenas arquivos `.woff2` (com cabeçalho WOFF2 de 48 bytes validado: assinatura `wOF2`, `flavor`, tamanho exato, `numTables > 0` e offsets), até 8 por tema, cada um com até 512 KiB, posicionados diretamente em `fonts/`. Converta arquivos `.ttf` ou `.otf` para `.woff2` com a ferramenta de sua preferência e confirme que a licença permite auto-hospedagem (armazene os arquivos de licença em `LICENSES/`).

Fontes variáveis declaram a faixa de pesos (`"weight": "100 900"`); fontes estáticas declaram um peso por arquivo (`"400"`, `"600"`). O núcleo gera automaticamente o `@font-face` (com `font-display: swap`) apontando para `/brand/fonts/<arquivo>`, mantendo a IBM Plex Sans do núcleo como fallback na pilha tipográfica.

As páginas pré-carregam a IBM Plex Sans do núcleo, para o texto aparecer na fonte final sem esperar o CSS ([#1225](https://github.com/alaorneto/skeleton/issues/1225)). Um tema que troca a fonte deixa de pré-carregá-la, porque um arquivo que ninguém usa só gasta banda: `tokens.font_family` com a fonte no pacote, `tokens.font` `system` ou `serif`, ou um `theme.css` que define `--font-sans` ou `font-family` (mesmo que só para os títulos). A fonte do próprio tema não é pré-carregada.

## Logos e ícone

- **Logo:** SVG "simples" ou "otimizado" (sem `<script>`, `<style>`, imagens embutidas, referências externas ou metadados de editor como `sodipodi:*`), ou PNG/JPEG/WebP de até 512 KB. Veja os elementos aceitos em [logos em SVG](appearance.md#logos-em-svg).
- **Logo escuro:** variante da mesma marca para fundo escuro; só é aceita quando `images.logo` também está presente.
- **Ícone:** PNG quadrado de exatamente 512 × 512 pixels e até 256 KB, usado como favicon e ícone do manifesto PWA.
- **E-mails:** e-mails fora do contexto de organização exibem o logo da instância apenas se for PNG, JPEG ou WebP; quando o logo é SVG, o e-mail mostra apenas o nome do produto.

## Conferir e montar

```sh
python manage.py appearance check-package temas/aurora
python manage.py appearance build-package temas/aurora --output dist/aurora-1.0.0.zip
```

`check-package` aplica exatamente as mesmas regras da instalação (formato, contraste e compatibilidade com o núcleo instalado) sem abrir conexão com o banco. A leitura do `.zip` faz streaming em blocos com limites reais por arquivo e acumulados (6 MiB), verifica a razão máxima de expansão sobre os bytes reais e aceita apenas `ZIP_STORED` e `ZIP_DEFLATED`. Quando o pacote está válido, a saída é:

```text
Pacote: org.example.theme.aurora 1.0.0
Nome: Aurora
Cor: #1d4ed8 · cantos: default · fonte: Aurora Sans
Imagens: logo, logo escuro, ícone · fontes: 1 · CSS: 240 bytes
Nome do produto: Aurora
Digest: 9c1d…
Pacote válido.
```

Se houver problema, o comando encerra com código 1 e indica a correção: `ERRO unexpected_file: O arquivo images/rascunho.png não é declarado no theme.json; tire-o do pacote ou declare-o.`. O comando `build-package` só grava o `.zip` se a validação passar e produz uma saída determinística (o mesmo diretório gera sempre os mesmos bytes).

## Publicar

O mesmo formato de pacote pode ser publicado por três caminhos:

1. **Envio manual:** em `/platform/appearance/`, clique em **Instalar pacote de tema**, selecione o `.zip` e envie. Instalar não ativa o tema automaticamente: use **Pré-visualizar** (já com as fontes e o logo do pacote) e, quando estiver pronto, clique em **Ativar**.
2. **Console (implantação automatizada):** execute `python manage.py appearance install-package dist/aurora-1.0.0.zip`. O comando é idempotente: reenviar o mesmo pacote não grava nada; uma versão maior atualiza o tema instalado (e, se ele estiver ativo, as páginas refletem a mudança em até 5 segundos). A ativação inicial é feita pela tela.
3. **Junto de uma app:** a app inclui o tema no próprio pacote e ele entra no catálogo assim que a app é instalada; veja [publicar junto de uma app](#publicar-junto-de-uma-app).

Para atualizar um tema, incremente `version` em `theme.json` e publique novamente. Para remover um pacote enviado manualmente, ative outro tema primeiro e use **Remover** (ou `manage.py appearance remove-package <id>`). Caso um CSS personalizado comprometa a usabilidade da interface, as telas de aparência continuam acessíveis porque carregam o tema em modo seguro (sem o CSS livre); no servidor, `python manage.py appearance reset-theme` restaura o tema do núcleo.

## Publicar junto de uma app

Quando o tema representa a identidade de um produto distribuído como app (ou conjunto de apps), empacote-o **junto com a app**. Ele chega à instância com a instalação da app, aparece em `/platform/appearance/` marcado como "Da app …" e sai do catálogo quando a app é desinstalada. Para temas específicos de uma única instância, prefira o pacote `.zip` avulso.

1. Coloque o diretório do tema dentro da app (por exemplo, `themes/aurora/`), seguindo a mesma estrutura de um pacote.
2. Em `theme.json`, defina `id` como `<app_id>.theme.<slug>` (`org.example.app.theme.aurora`) e uma faixa `compatibility.skeleton` que inclua a menor versão do núcleo aceita pela app.
3. Declare o tema no manifesto da app (formato 2), exigindo o piso `INSTANCE_THEMES_CORE_MINIMUM` em `compatibility.skeleton`:

   ```json
   "runtime": {"instance_themes": [{"slug": "aurora", "path": "themes/aurora"}]}
   ```

4. O gerador já cria essa estrutura pronta: `python manage.py skeleton_startapp acme_vendas --app-id org.example.vendas --publisher org.example --with-theme aurora` gera `themes/aurora/theme.json`, `theme.css` e a entrada correspondente no manifesto.
5. Na suíte de testes da app, valide o tema com `skeleton.testing.appearance.assert_app_themes_valid("acme_vendas")`, que executa as mesmas verificações do check `skeleton.E047` (formato, contraste, faixa do núcleo e regra do `id`) e lista todos os problemas.
6. Tanto `package doctor` quanto `package build` validam os temas declarados e impedem que um tema inválido chegue a um release.

Após a instalação da app, o administrador pré-visualiza e ativa o tema manualmente (instalar a app **nunca** ativa o tema). Atualizar a app atualiza seus temas; desinstalá-la remove o tema do catálogo (e, se ele estiver ativo, a instância volta ao tema do núcleo, com aviso prévio na prévia de desinstalação). Um `.zip` avulso com o mesmo `id` de um tema de app é recusado, pois esse tema deve evoluir junto com a própria app. O exemplo `examples/themes/caderno/` ilustra os dois modos: pode ser empacotado como `.zip` ou copiado para `themes/caderno/` de uma app com o `id` ajustado.

## Versionar o tema no repositório do projeto

Versione sempre o **diretório** de origem do tema no repositório (por exemplo, `temas/aurora/`), nunca o `.zip` gerado. No CI, execute `check-package` a cada alteração e `build-package` na publicação, anexando o `.zip` ao release do projeto.

Também é possível trazer um tema criado pela interface para o repositório: use **Exportar** (ou `manage.py appearance export-theme`), descompacte o `.zip` no diretório desejado, substitua o `id` local (`local.theme.…`) pelo identificador do projeto e versione os arquivos.

## Erros comuns

| Mensagem (código) | Causa | Correção |
|---|---|---|
| `missing_manifest` | o zip tem uma pasta de topo (`aurora/theme.json`) | compacte o conteúdo da pasta, não a pasta; ou use `build-package` |
| `unexpected_file` | arquivo no pacote que o `theme.json` não declara (rascunho, `.DS_Store`) | remova o arquivo ou declare-o |
| `css` com "não pode conter <" | `<` num comentário do CSS | reescreva o comentário sem `<` |
| `css` com "não pode usar url(" | `@font-face` ou `background` com `url()` | declare a fonte em `fonts`; imagens entram apenas em `images` |
| `svg` | o SVG tem script, estilo, imagem embutida ou elementos de editor | exporte como SVG simples ou otimizado |
| `brand_color` | a cor não atinge contraste AA com texto branco | use um tom mais escuro da marca em `brand_color` e deixe o tom claro como token próprio |
| `icon` | o ícone não é PNG 512 × 512 | exporte o símbolo em PNG 512 × 512 |
| `incompatible_core` | a faixa `compatibility.skeleton` não inclui o núcleo instalado | valide o tema na versão nova e ajuste a faixa |
| `same_version_changed` | mesma versão com conteúdo diferente | incremente `version` |

## Não faça

- Não sobrescreva `skeleton/web/base.html` nem os demais templates do shell do núcleo para aplicar a marca: cópias locais perdem evoluções do núcleo e `manage.py check` alerta com `skeleton.W046`. Apenas as páginas de erro podem ser sobrescritas.
- Não fixe cor, logo ou nome de produto diretamente em templates: use `instance_brand` e `site_name` ([extensão](extending.md)).
- Não carregue fontes, CSS ou imagens de CDN: a CSP da instância bloqueia recursos de outra origem.
- Não edite `skeleton/web/static/` nem `frontend/` do núcleo para trocar a marca.
- Não armazene o tema no SQLite da instância: marca e tema são dados do PostgreSQL ([aparência](appearance.md#modelo)).
