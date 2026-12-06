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
