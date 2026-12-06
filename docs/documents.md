# Documentos para impressão em PDF

O núcleo gera documentos para impressão em PDF ([#1182](https://github.com/alaorneto/skeleton/issues/1182)). A organização cadastra **templates de documento**: o timbre (logo, cabeçalho, rodapé e papel de fundo) e a paginação (papel, orientação, margens, fonte e numeração das páginas). Cada documento emitido a partir de um registro tem o texto escrito em Markdown no editor do núcleo e sai formatado no PDF. O subsistema fica em `skeleton/documents` (label `sk_documents`) e chega às apps pela API de serviços.

## Motor de PDF

O motor é o [WeasyPrint](https://weasyprint.org/), que transforma HTML e CSS paginado em PDF ([#1183](https://github.com/alaorneto/skeleton/issues/1183)). Ele é o extra opcional `django-skeleton[pdf]` e precisa das bibliotecas de sistema Pango e HarfBuzz e de fontes instaladas ([deployment](deployment.md#settings-e-serviços)). A imagem oficial já traz tudo isso.

- `skeleton.documents.engine.load()` importa o motor só quando um documento é renderizado; `available()` diz se ele existe neste processo. Nenhum módulo do núcleo importa `weasyprint` no topo, o que um teste confere.
- Sem o motor, o núcleo parte normalmente: só a renderização falha, com `EngineUnavailable` (código `renderer_unavailable`).
- Nos testes, `needs_pdf_engine` marca o que renderiza. Sem o motor, o teste é pulado; com `SKELETON_TEST_REQUIRE_PDF_ENGINE=1` (ativo no CI), a falta do motor é um erro ([testes](testing.md)).

## Renderização

`skeleton.documents.rendering.render_pdf(spec, *, title, body_markdown, header_markdown, footer_markdown, values, assets)` transforma o texto e o template num PDF ([#1184](https://github.com/alaorneto/skeleton/issues/1184)). É uma função pura, sem banco: quem chama entrega o texto, os valores já formatados e as imagens em memória, e recebe `RenderedPdf(content, page_count)` ou `RenderError` com um `code`.

### Página e timbre (`PageSpec`)

Todo campo é enumerado ou limitado. Um valor fora da lista gera `invalid_spec`, e o CSS do documento sai só desses campos: nenhuma pessoa ou app escreve CSS.

| Campo | Valores |
|---|---|
| `page_size` e `orientation` | `A4`, `A5`, `letter` (carta), `legal` (ofício); `portrait` ou `landscape` |
| `margin_top_mm`, `margin_right_mm`, `margin_bottom_mm`, `margin_left_mm` | Inteiros de 5 a 60. O cabeçalho ocupa a margem de cima e o rodapé a de baixo |
| `font_family`, `font_size_pt`, `line_height` | `serif`, `sans` ou `mono` (Liberation, com DejaVu de reserva); 8 a 16 pt; entrelinha em décimos, de 10 a 25 |
| `page_numbers`, `page_number_format` | `none`, `bottom_center` ou `bottom_right`; texto de até 60 caracteres com `{pagina}` e `{paginas}` (padrão "Página {pagina} de {paginas}") |
| `logo_position`, `logo_height_mm` | `left`, `center` ou `right` no cabeçalho; 5 a 40 mm de altura |
| `letterhead_pages` | O papel timbrado (imagem de fundo da página inteira) em `all` as páginas ou só na `first` |

As imagens (`assets`) são só `logo` e `letterhead`, em PNG ou JPEG.

### Texto e marcadores

O corpo, o cabeçalho e o rodapé são Markdown do [dialeto fechado](ui-design.md) do núcleo: ênfase, sublinhado, tachado, código, títulos de 1 a 3, listas, citação e links `https://` ou caminhos locais. HTML bruto, imagens e tabelas viram texto.

Os marcadores seguem a gramática fechada das notificações. `{campo}` é um marcador, `{{` e `}}` são chaves literais, e qualquer outra chave é um erro. Não existe acesso a atributo nem formatação.

| Onde | Marcadores aceitos |
|---|---|
| Corpo | `{organizacao}`, `{titulo}`, `{numero}`, `{data}` e os campos que a emissão declara |
| Cabeçalho e rodapé | `{organizacao}`, `{titulo}`, `{numero}`, `{data}`, `{pagina}` e `{paginas}` (estes dois viram os contadores do PDF) |

O valor de um marcador entra **como texto**. Toda pontuação dele é escapada antes do Markdown, e quebras de linha viram espaço. Assim, um valor como `**x** [y](https://…)` aparece literalmente e nunca abre ênfase, link ou título.

### Segurança

- **Sem rede nem disco:** o `url_fetcher` da renderização só atende `skeleton-asset:logo` e `skeleton-asset:letterhead`, a partir da memória. Qualquer outro endereço (`file:`, `http:`, `https:`, `data:`) é recusado e registrado em log com `reason_code=asset_refused`. O HTML gerado pelo núcleo só aponta para esses dois.
- **Sem HTML vindo de fora:** o texto passa pelo dialeto Markdown, que escapa todo `<`, e os valores passam pelo escape descrito acima.

### Limites e códigos de falha

| Código | Quando |
|---|---|
| `renderer_unavailable` | O motor de PDF não está instalado |
| `invalid_spec` | Campo de `PageSpec` fora do permitido ou imagem que não é PNG/JPEG |
| `invalid_placeholder`, `unknown_placeholder` | Marcador mal formado ou que o lugar não aceita |
| `too_long` | Texto acima do limite do dialeto (100.000 caracteres) |
| `too_many_pages` | Mais páginas que `SKELETON_DOCUMENTS_MAX_PAGES` (padrão 200) |
| `too_large` | PDF maior que `SKELETON_DOCUMENTS_MAX_BYTES` (padrão 20 MB) |

Os logs de progresso do motor (`weasyprint`, `fontTools`) ficam em `WARNING`.

## Templates de documento

O administrador cadastra os templates da organização em **Configuração › Organização › Templates de documento** (`/o/<org>/admin/documents/templates/`) ([#1185](https://github.com/alaorneto/skeleton/issues/1185)). Um template guarda a página (`PageSpec`), o timbre (logo e papel timbrado), o cabeçalho, o rodapé e o **corpo-padrão**, que já vem preenchido ao emitir um documento.

### Quem altera

- A tela e os serviços exigem a capacidade `documents.manage`, que só o papel administrador tem ([controle de acesso](access-control.md)). Sem ela, a tela responde como inexistente e o item some do menu.
- `skeleton/documents/templates.py` é o único caminho de escrita: criar, editar, duplicar, ativar e desativar, definir como padrão, enviar e remover imagens, excluir e restaurar. Toda alteração compara a revisão (CAS): uma revisão vencida responde "o template mudou" (409), nunca sobrescreve.
- A plataforma pode travar todos os templates de uma organização com a chave `documents.templates` ([configurações geridas](managed-settings.md#travas)). Com a trava, a tela fica só de leitura e toda escrita é recusada com `setting_locked`.
- Membros sem a capacidade leem só os templates **ativos**, para emitir documentos ([#1186](https://github.com/alaorneto/skeleton/issues/1186)).

### Regras

| Campo | Regra |
|---|---|
| `code` | De 1 a 60 caracteres entre minúsculas, números, `-` e `_`; único entre os templates vivos da organização (restaurar confere de novo). É como as apps escolhem o template |
| `name`, `description` | Até 120 e 500 caracteres, espaços normalizados |
| Página e timbre | Os campos de `PageSpec`, com os mesmos limites da renderização |
| `header_markdown`, `footer_markdown` | Até 2.000 caracteres, com os marcadores do cabeçalho e do rodapé |
| `body_markdown` | Até 100.000 caracteres; aceita os marcadores fixos e os campos que alguma tabela declara na sua política de documentos |
| `is_default` | No máximo um padrão por organização (índice único parcial); desativar ou excluir o padrão deixa a organização sem padrão |

Um campo desconhecido é recusado, nunca ignorado: o template não guarda CSS, HTML nem caminho de arquivo, só valores enumerados, Markdown e as chaves das imagens.

### Imagens

O logo e o papel timbrado são PNG ou JPEG de até 2 MB, com o tipo provado pelo conteúdo (SVG, GIF e WebP são recusados). Ficam no armazenamento privado em `org/<organização>/documents/<uuid>`, e suas chaves (`logo_key`, `letterhead_key`) são sensíveis: saem como `[REDACTED]` na auditoria e nunca deixam o núcleo.

Trocar uma imagem grava um objeto novo e aponta o template para ele. O objeto anterior não é apagado na hora, porque um documento à espera da renderização ainda pode usá-lo; o job `files.orphans` o remove depois da carência, quando nada mais o cita ([arquivos](files.md#objetos-órfãos)).

### Prévia

"Pré-visualizar" enfileira o job `documents.preview` e abre uma página que acompanha o estado com `{% operation_status %}`: a renderização nunca roda na requisição. A prévia usa o corpo-padrão com valores de exemplo (os marcadores do corpo aparecem entre colchetes, como `[campo]`) e é registrada em `DocumentPreview`, uma tabela operacional.

- O job roda no contexto de quem pediu e confere de novo `documents.manage`. Ele tenta uma vez só, porque a renderização é determinística.
- Só quem pediu vê e baixa a prévia. O download sai como anexo, com `nosniff`, `sandbox` e `no-store`.
- O job diário `documents.preview_retention` apaga as prévias com mais de um dia, junto com seus bytes.
- Uma falha mostra o motivo em texto (por exemplo, o motor de PDF ausente, `renderer_unavailable`).
