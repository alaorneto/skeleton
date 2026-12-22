# Documentos para impressão em PDF

O núcleo gera documentos para impressão em PDF ([#1182](https://github.com/alaorneto/skeleton/issues/1182)). A organização cadastra **templates de documento**: o timbre (logo, cabeçalho, rodapé e papel de fundo) e a paginação (papel, orientação, margens, fonte e numeração das páginas). Cada documento emitido a partir de um registro tem o texto escrito em Markdown no editor do núcleo e sai formatado no PDF. O subsistema fica em `skeleton/documents` (label `sk_documents`) e chega às apps pela API de serviços.

## Motor de PDF

O motor é o [WeasyPrint](https://weasyprint.org/), que transforma HTML e CSS paginado em PDF ([#1183](https://github.com/alaorneto/skeleton/issues/1183)). Ele é o extra opcional `django-skeleton[pdf]` e precisa das bibliotecas de sistema Pango e HarfBuzz e de fontes instaladas ([deployment](deployment.md#settings-e-serviços)). A imagem oficial já traz tudo isso.

- `skeleton.documents.engine.load()` importa o motor só quando um documento é renderizado; `available()` diz se ele existe neste processo. Nenhum módulo do núcleo importa `weasyprint` no topo, o que um teste confere.
- Sem o motor, o núcleo parte normalmente: só a renderização falha, com `EngineUnavailable` (código `renderer_unavailable`).
- Nos testes, `needs_pdf_engine` marca o que renderiza. Sem o motor, o teste é pulado; com `SKELETON_TEST_REQUIRE_PDF_ENGINE=1` (ativo no CI), a falta do motor é um erro ([testes](testing.md)).
- O teste de uma app que precisa de um documento `available`, sem o WeasyPrint, usa o dublê `skeleton.testing.documents.pdf_engine_double(pages=1)` ([#1397](https://github.com/alaorneto/skeleton/issues/1397)). Dentro do bloco, só o motor muda: o Markdown, o HTML, os limites de páginas e de bytes, o arquivo, a cota e o selo seguem como em produção. O motor falso escreve `minimal_pdf(pages, text)`, um PDF 1.7 válido com uma linha de texto ASCII em cada página, que uma biblioteca de PDF lê e ao qual acrescenta uma atualização incremental, e guarda em `rendered` o HTML de cada renderização. O motor de antes volta ao fim do bloco, também depois de uma exceção. É o caminho para testar, numa app, `DocumentService.content` e `derive` sobre um documento gerado pelo núcleo.

## Renderização

`skeleton.documents.rendering.render_pdf(spec, *, title, body_markdown, header_markdown, footer_markdown, values, assets, images)` transforma o texto e o template num PDF ([#1184](https://github.com/alaorneto/skeleton/issues/1184)). É uma função pura, sem banco: quem chama entrega o texto, os valores já formatados e as imagens em memória, e recebe `RenderedPdf(content, page_count)` ou `RenderError` com um `code`.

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

As imagens do timbre (`assets`) são só `logo` e `letterhead`, em PNG ou JPEG. As imagens do corpo chegam em `images` ([imagens no corpo](#imagens-no-corpo)).

### Texto e marcadores

O corpo, o cabeçalho e o rodapé são Markdown do [dialeto fechado](ui-design.md) do núcleo: ênfase, sublinhado, tachado, código, títulos de 1 a 3, listas, citação e links `https://` ou caminhos locais. O corpo aceita também as imagens do registro, e o corpo, o cabeçalho e o rodapé aceitam as imagens do próprio template ([imagens no corpo](#imagens-no-corpo)). HTML bruto e tabelas viram texto.

Os marcadores seguem a gramática fechada das notificações. `{campo}` é um marcador, `{{` e `}}` são chaves literais, e qualquer outra chave é um erro. Não existe acesso a atributo nem formatação.

| Onde | Marcadores aceitos |
|---|---|
| Corpo | `{organizacao}`, `{titulo}`, `{numero}`, `{data}` e os campos que a emissão declara |
| Cabeçalho e rodapé | `{organizacao}`, `{titulo}`, `{numero}`, `{data}`, `{pagina}` e `{paginas}` (estes dois viram os contadores do PDF) |

O valor de um marcador entra **como texto**. Toda pontuação dele é escapada antes do Markdown, e quebras de linha viram espaço. Assim, um valor como `**x** [y](https://…)` aparece literalmente e nunca abre ênfase, link ou título.

A única exceção é um campo de texto formatado declarado em `DocumentPolicy.markdown_fields` ([#1391](https://github.com/alaorneto/skeleton/issues/1391)). Quando o marcador ocupa sozinho uma linha do corpo (`{descricao}`, sem espaço nem outro texto na linha), a emissão põe no lugar dele o Markdown do campo, com as imagens do registro, como blocos próprios. As chaves desse texto viram chaves literais, então ele nunca acrescenta marcador. O corpo gravado no documento já é o texto como foi impresso. Em qualquer outro lugar, como `Resumo: {descricao}`, o mesmo marcador entra como texto escapado.

### Imagens no corpo

O PDF desenha dois tipos de imagem, e qualquer outro endereço de imagem fica só com o texto alternativo, como nas páginas:

- **Do registro alvo**, só no corpo, citadas pelo endereço fixo `/o/<org>/images/<imagem>/` ([imagens do texto formatado](files.md#imagens-do-texto-formatado)) ([#1391](https://github.com/alaorneto/skeleton/issues/1391)).
- **Do template**, no corpo, no cabeçalho e no rodapé, citadas por `/o/<org>/documents/images/<imagem>/` ([imagens do texto do template](#imagens-do-texto)) ([#1392](https://github.com/alaorneto/skeleton/issues/1392)). No cabeçalho e no rodapé, que se repetem em todas as páginas, a imagem tem no máximo a altura do logo (`logo_height_mm`), como um selo ou uma assinatura.

Como elas chegam ao motor:

- **No job, nunca no motor:** `rendering.document_images(body_markdown, values, header_markdown=..., footer_markdown=...)` lista, sem banco, as imagens que os textos citam. Antes de chamar `render_pdf`, o job `documents.render` resolve cada uma com `jobs.resolve_images`, no contexto de quem emitiu, logo depois de conferir de novo o acesso ao registro. Uma imagem do registro precisa estar viva, `available`, ser do registro alvo e não ser provisória. Uma imagem do template precisa estar no retrato do template tirado na emissão (`template_snapshot["images"]`): trocar ou excluir a imagem no template depois não muda o documento já emitido. Os bytes saem do armazenamento da organização, conferidos pelo tamanho e pelo SHA-256 gravados, e chegam ao motor em `images` (endereço citado → `Asset`). No HTML, cada imagem vira `skeleton-asset:image-<n>`. O motor continua sem rede e sem disco, e nunca se abre `system_context` para ler uma imagem.
- **Formatos:** PNG, JPEG, WebP e GIF vão direto ao motor, que lê imagens com o Pillow. O GIF sai pelo primeiro quadro, e o JPEG entra no PDF byte a byte. Se o Pillow instalado não ler WebP, o documento falha com `renderer_unavailable`. Essa matriz é testada com o WeasyPrint 70 em `tests/unit/test_documents_images.py`.
- **No PDF:** a imagem ocupa no máximo a largura útil da página (`max-width: 100%`), não é cortada entre páginas (`break-inside: avoid`) e leva o texto alternativo como `alt`.
- **Nunca sem a imagem:** uma imagem citada que não chega ao motor falha a renderização com `image_unavailable`, sem PDF gravado. Como o documento selado é definitivo, um PDF sem a imagem não teria correção.
- **Limites:** até `SKELETON_DOCUMENTS_MAX_IMAGES` (padrão 50) imagens e `SKELETON_DOCUMENTS_MAX_IMAGE_BYTES` (padrão 20 MB) somados por documento, contando as do registro e as do template. A emissão já recusa no campo do texto uma imagem de outro registro ou de outro template e o excesso de imagens. O job confere tudo de novo, porque a imagem pode ter sido excluída ou o acesso revogado nesse meio-tempo.

### Segurança

- **Sem rede nem disco:** o `url_fetcher` da renderização só atende `skeleton-asset:logo`, `skeleton-asset:letterhead` e as imagens do corpo (`skeleton-asset:image-<n>`), a partir da memória. Qualquer outro endereço (`file:`, `http:`, `https:`, `data:`) é recusado e registrado em log com `reason_code=asset_refused`. O HTML gerado pelo núcleo só aponta para esses endereços.
- **Imagens já autorizadas:** as imagens do texto chegam ao motor como bytes que o job já autorizou no contexto de quem emitiu. A chave do armazenamento nunca sai do núcleo.
- **Sem HTML vindo de fora:** o texto passa pelo dialeto Markdown, que escapa todo `<`, e os valores passam pelo escape descrito acima.

### Limites e códigos de falha

| Código | Quando |
|---|---|
| `renderer_unavailable` | O motor de PDF não está instalado |
| `invalid_spec` | Campo de `PageSpec` fora do permitido, imagem do timbre que não é PNG/JPEG ou imagem do corpo fora de PNG, JPEG, WebP e GIF |
| `invalid_placeholder`, `unknown_placeholder` | Marcador mal formado ou que o lugar não aceita |
| `too_long` | Texto acima do limite do dialeto (100.000 caracteres) |
| `too_many_pages` | Mais páginas que `SKELETON_DOCUMENTS_MAX_PAGES` (padrão 200) |
| `too_large` | PDF maior que `SKELETON_DOCUMENTS_MAX_BYTES` (padrão 20 MB) |
| `image_unavailable` | Imagem do texto excluída, de outro registro ou fora do retrato do template, provisória, com bytes diferentes dos gravados ou sem acesso de quem emitiu |
| `too_many_images` | Mais imagens no corpo que `SKELETON_DOCUMENTS_MAX_IMAGES` (padrão 50) |
| `images_too_large` | Imagens do corpo somando mais que `SKELETON_DOCUMENTS_MAX_IMAGE_BYTES` (padrão 20 MB) |

Os logs de progresso do motor (`weasyprint`, `fontTools`) ficam em `WARNING`.

## Templates de documento

O administrador cadastra os templates da organização em **Configuração › Comunicação › Modelos de documento** (`/o/<org>/admin/documents/templates/`) ([#1185](https://github.com/alaorneto/skeleton/issues/1185)). Um template guarda a página (`PageSpec`), o timbre (logo e papel timbrado), o cabeçalho, o rodapé e o **corpo-padrão**, que já vem preenchido ao emitir um documento. Nas telas, um template se chama **modelo**.

A pessoa dá só o nome: o código, que apps e integrações usam para citar o template, nasce do nome (`code_for`) e fica em **Opções avançadas** ([#1489](https://github.com/alaorneto/skeleton/issues/1489)). Duplicar também pede só o nome. **Desativar modelo** fica no pé do formulário; **Excluir modelo**, no menu "…", com confirmação.

### Quem altera

- A tela e os serviços exigem a capacidade `documents.manage`, que só o papel administrador tem ([controle de acesso](access-control.md)). Sem ela, a tela responde como inexistente e o item some do menu.
- `skeleton/documents/templates.py` é o único caminho de escrita: criar, editar, duplicar, ativar e desativar, definir como padrão, enviar e remover imagens (do timbre e do texto), excluir e restaurar. Toda alteração compara a revisão (CAS): uma revisão vencida responde "o template mudou" (409), nunca sobrescreve.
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

### Imagens do texto

O corpo-padrão, o cabeçalho e o rodapé de um template aceitam imagens do próprio template, inseridas no editor como nos registros: botão Imagem, colar ou soltar ([#1392](https://github.com/alaorneto/skeleton/issues/1392)). Uma assinatura no rodapé ou um selo no cabeçalho saem em todas as páginas do PDF.

- **Onde ficam:** cada imagem é uma linha de `DocumentTemplateImage` (`sk_documents.documenttemplateimage`), ligada ao template, com o objeto em `org/<organização>/documents/<uuid>`. PNG, JPEG ou WebP de até 2 MB, com o tipo provado pelo conteúdo, os metadados removidos e os bytes contados na cota de armazenamento. Enviar a mesma imagem de novo para o mesmo template devolve a linha já gravada.
- **Envio:** `POST /o/<org>/admin/documents/templates/<template>/text-images/?revision=<n>`, com CSRF e `documents.manage`, só com a trava `documents.templates` aberta. A revisão do template é comparada (409 se mudou), mas não muda, então o formulário aberto ainda salva. Só o template já criado recebe imagens: na criação o editor não oferece o botão.
- **Leitura:** `GET /o/<org>/documents/images/<imagem>/`, para todo membro da organização, porque o corpo-padrão aparece ao emitir. A imagem de um template excluído só aparece para quem tem `documents.manage`. A resposta sai como a das imagens do texto (`inline`, `nosniff`, `private, no-cache`, ETag pelo SHA-256), conferida a cada requisição.
- **Só deste template:** salvar recusa no campo uma imagem de registro ou de outro template ("Esta imagem não é deste template"). O texto de um registro também recusa imagens de template.
- **Duplicar** cria linhas novas para a cópia sobre os mesmos objetos e reescreve os endereços nos textos da cópia.
- **Na emissão:** o retrato do template (`template_snapshot`) guarda, para cada imagem do texto, o identificador, a chave, o tipo, o tamanho e o SHA-256. O PDF usa esse retrato, e o selo do documento guarda o identificador e o SHA-256 de cada imagem impressa (`images`, com `kind` `record` ou `template`). As chaves também ficam fora do alcance de `files.orphans` enquanto um documento à espera as cita.

### Prévia

"Pré-visualizar" enfileira o job `documents.preview` e abre uma página que acompanha o estado com `{% operation_status %}`: a renderização nunca roda na requisição. A prévia usa o corpo-padrão com valores de exemplo (os marcadores do corpo aparecem entre colchetes, como `[campo]`) e é registrada em `DocumentPreview`, uma tabela operacional.

- O job roda no contexto de quem pediu e confere de novo `documents.manage`. Ele tenta uma vez só, porque a renderização é determinística.
- Só quem pediu vê e baixa a prévia. O download sai como anexo, com `nosniff`, `sandbox` e `no-store`.
- O job diário `documents.preview_retention` apaga as prévias com mais de um dia, junto com seus bytes.
- Uma falha mostra o motivo em texto (por exemplo, o motor de PDF ausente, `renderer_unavailable`).

## Emissão

Na [limpeza de órfãos](files.md#objetos-órfãos), `stored_keys` percorre em páginas os PDFs e as imagens de templates, inclusive os excluídos logicamente. `pending_image_keys` lê uma vez os snapshots de documentos pendentes ou em renderização, em lotes de 32. Tanto as imagens do timbre quanto as do texto permanecem protegidas (#1439).

Um documento é emitido a partir de um registro e guardado como registro `Document`, auditado e selado quando o PDF fica pronto ([#1186](https://github.com/alaorneto/skeleton/issues/1186)). A renderização nunca roda na requisição: a emissão grava o documento como `pending` e o job `documents.render` gera o PDF.

### Política da tabela (`DocumentPolicy`)

Uma tabela só emite documentos se declarar `TableSpec(documents=DocumentPolicy(...))` ([como declarar](extending.md#documentos-para-impressão)). Vale para tabelas expostas e derivadas; a autorização sempre deriva do registro alvo.

| Campo | O que faz |
|---|---|
| `fields` | Os marcadores do corpo que a tabela oferece (`{campo}`), além dos fixos. Nomes de minúsculas, números e `_`, sem repetir os fixos nem `pagina`/`paginas` |
| `values` | `values(registro) -> {campo: valor}`, declarado em código, preenche os campos a partir do registro. Datas saem no formato da pessoa, `None` vazio e booleanos como "Sim"/"Não" |
| `templates` | Os códigos de template permitidos (`None`: todos os ativos e os modelos da app da tabela) |
| `issue_action` | A ação exigida no registro para emitir: `read`, `create` ou `update` (padrão) |
| `markdown_fields` | Os campos de `fields` cujo valor é Markdown do dialeto, como um campo de texto formatado com imagens. Sozinho numa linha, o marcador imprime o texto formatado; em outro lugar, sai como texto ([#1391](https://github.com/alaorneto/skeleton/issues/1391)) |
| `external_reader` | `pode_ler(registro, pessoa) -> bool`, declarado em código, deixa a pessoa externa baixar no portal os documentos `available` do registro quando responde sim ([portal](#download-pelo-portal-1445)). Sem ele (o padrão), nenhum documento da tabela sai pelo portal |

### Quem emite e quem lê

| Ação | Exige |
|---|---|
| Emitir | `read` e `issue_action` no registro alvo |
| Ver, acompanhar e baixar | `read` no registro alvo, conferido de novo a cada pedido |
| Baixar no portal (pessoa externa) | `external_reader` da política sim para o registro alvo vivo, a app da tabela ativa e o documento `available`, conferidos de novo a cada pedido |

Um registro inexistente, de outra organização, excluído, não legível ou de uma tabela sem política responde 404. A emissão valida o template (ativo e permitido pela política), o título (até 200 caracteres), o número (até 60), o corpo (marcadores conhecidos, até 100.000 caracteres) e os valores (só os campos da política, até 1.000 caracteres cada, ou 100.000 nos `markdown_fields`). As imagens do corpo precisam ser do registro alvo, até o limite de imagens.

Os marcadores fixos são preenchidos na emissão e gravados com o documento: `{organizacao}`, `{titulo}`, `{numero}` e `{data}` (a data da emissão).

Uma `idempotency_key` repetida pela mesma pessoa devolve o documento já criado; a mesma chave em outro registro é recusada.

### Estados

| Estado | Quando |
|---|---|
| `pending` | Gravado pela emissão, junto com o job `documents.render` na mesma transação |
| `rendering` | O job começou a gerar o PDF |
| `available` | O PDF está no armazenamento privado; o documento está selado |
| `failed` | A geração falhou; `error_code` diz o motivo |

O job roda no contexto de quem emitiu e confere de novo o acesso ao registro (`forbidden` se o perdeu). Ele tenta uma vez só, porque a renderização é determinística, e captura toda exceção (`internal`), para que nenhum documento fique `pending` para sempre. Além dos códigos da renderização, a emissão pode falhar com `quota_exceeded` (o espaço da organização acabou) e `storage` (o PDF não pôde ser guardado). Em qualquer falha, os bytes já gravados são apagados.

### Arquivo, cota e selo

- O PDF fica em `org/<organização>/documents/<uuid>`, chave sensível (`storage_key`), e conta na cota de armazenamento da organização ([arquivos](files.md#cota-por-organização)).
- O documento guarda o tamanho, o SHA-256 e o número de páginas, e um retrato do template (`template_snapshot`): página, timbre, cabeçalho e rodapé no momento da emissão.
- O documento guarda também o `sysid` e o SHA-256 de cada imagem impressa no corpo (`images`). Esse retrato entra no selo, e `verify_seal` acusa qualquer divergência. Um PDF derivado leva as imagens do original.
- Ao ficar `available`, o documento é selado: o conteúdo, o retrato, o arquivo e o hash ficam congelados no banco, e o documento selado não pode ser excluído. Para corrigir, emita outro documento.
- `title`, `body_markdown` e `values` são dados pessoais: saem como `[REDACTED]` na auditoria.

### Telas

A página do registro mostra a seção **Documentos**, com os documentos emitidos e o botão "Emitir documento"; a emissão escolhe o template e abre o texto já preenchido com o corpo-padrão dele, que a pessoa pode editar antes de gerar o PDF ([padrão de tela](ui-design.md#documentos-do-registro)). Tabelas derivadas não têm página no núcleo: a app mostra os documentos dos filhos pelo `DocumentService` ([API de serviços](service-api.md#documentservice)).

### Página, download e aviso

A página do documento (`/o/<org>/documents/<id>/`) mostra o estado e acompanha a geração com `{% operation_status %}`. O download sai como anexo, com `nosniff`, `sandbox` e `no-store`, e só existe com o documento `available`.

Quando a geração termina, o job `documents.notify` avisa quem emitiu com a notificação `documents.ready` (contexto `organization`), com o estado e o link para a página do documento.

### Download pelo portal (#1445)

Uma tabela entrega os próprios documentos à [pessoa externa](portal.md) declarando `DocumentPolicy(..., external_reader=pode_ler)`, como os anexos fazem com `AttachmentPolicy` ([#534](files.md#download-pelo-portal-534)). `pode_ler(registro, pessoa)` confere a ligação da app: por exemplo, que o registro é do paciente ligado àquela pessoa e que o documento já pode ser entregue. O download fica em `/portal/<org>/documents/<id>/`, e a app lista numa view de portal os documentos disponíveis de um registro com `DocumentService().external_documents(actor=..., table_key=..., record_id=...)` e monta o endereço de cada um com `DocumentService().external_download_url(actor=..., document_id=...)` (ambos `allow_external=True`, [API de serviços](service-api.md#documentservice)).

```python
def paciente_le(record, user):
    return PortalLink.objects.filter(access__user_id=user.pk, patient_id=record.patient_id, is_active=True).exists()


register_table(TableSpec(..., documents=DocumentPolicy(fields=("paciente",), external_reader=paciente_le)))
```

- **Reautorizado a cada pedido.** A view só abre no contexto do portal e pergunta de novo ao leitor externo pelo registro alvo vivo: revogar a ligação, excluir o registro ou desligar a app fecha o download na requisição seguinte.
- **A mesma recusa para tudo.** Documento inexistente, de outra organização, pendente, em geração ou com falha, de tabela sem leitor externo, de app desligada, recusado pelo leitor ou pedido por um membro fora do portal respondem 404. `external_download_url` responde `NotFound` nesses casos e `Forbidden("external_only")` fora do portal.
- **Só leitura e sem dado na URL.** O portal só aceita `GET`: não emite, não refaz nem exclui documentos. A URL leva apenas a organização e o `sysid` do documento.
- **Cabeçalhos e registro.** O PDF sai como anexo, com `nosniff`, `sandbox` e `no-store`, depois da transação, como o download dos membros. Cada entrega bem-sucedida grava no log de segurança o evento `documents.portal_download` com o `sysid` do documento (a pessoa e a organização vêm do contexto), nunca o título, o número, os valores ou os bytes.

### O PDF lido por uma app

Uma app que trabalha sobre o próprio arquivo, como uma assinatura digital, lê os bytes do PDF com `DocumentService.content` ([API de serviços](service-api.md#documentservice), [#1356](https://github.com/alaorneto/skeleton/issues/1356)). A autorização é a do download: leitura do registro alvo, conferida a cada chamada, e documento `available`. O núcleo lê o arquivo até o tamanho gravado e confere o SHA-256 do selo; um arquivo que sumiu, cresceu, encolheu ou mudou falha com `Conflict("document_changed")`, sem entregar nenhum byte. A leitura toca o armazenamento, que pode ser remoto, e por isso roda num job. A chave do armazenamento continua sem sair do núcleo, e o documento selado não muda.

### PDF derivado

A app que produz um PDF a partir do documento, como o assinado, grava-o com `DocumentService.derive` ([#1394](https://github.com/alaorneto/skeleton/issues/1394)). Ele vira um documento novo no mesmo registro alvo, já `available` e selado, com o título, o número, o modelo e as páginas do original, o original em `derived_from` e uma etiqueta visível (`derivation_label`, até 80 caracteres, como "Assinado digitalmente"). Por isso é lido, listado e baixado exatamente como o original, pela leitura do alvo, e nunca pela tabela da app que o produziu.

O núcleo só aceita uma atualização incremental do original:

- o conteúdo começa com os bytes do original, conferidos contra o tamanho e o SHA-256 do selo;
- cresce no máximo 2 MiB;
- termina em `%%EOF`.

O núcleo não confere o que a atualização acrescenta: quem assina confere a assinatura. O tamanho conta na cota de arquivos da organização. O original continua como estava; a página do derivado mostra a etiqueta e leva a ele, e a lista do registro mostra a etiqueta abaixo do título.

## Modelos trazidos por apps

Uma app pode trazer templates prontos no pacote, declarados em `runtime.document_templates` do manifesto ([#1189](https://github.com/alaorneto/skeleton/issues/1189), [manifesto](extending.md#manifest-ativação-e-superfícies-próprias)). Cada modelo é um diretório com:

| Arquivo | Conteúdo |
|---|---|
| `document-template.json` | `name` (obrigatório, até 120 caracteres), `description`, os campos de página de `PageSpec` (papel, orientação, margens, fonte, numeração, logo e papel timbrado), `header_markdown`, `footer_markdown` e `body_markdown`. Uma chave desconhecida é recusada |
| `logo.png` ou `logo.jpg` | Opcional; PNG ou JPEG de até 2 MB, provado pelo conteúdo |
| `letterhead.png` ou `letterhead.jpg` | Opcional; o papel timbrado, com as mesmas regras |
| `images/` | Opcional; as imagens dos textos ([imagens dos textos do modelo](#imagens-dos-textos-do-modelo)) |

Nenhum outro arquivo é aceito: o modelo é só dado, nunca código, CSS, HTML ou caminho.

```json
{
  "name": "Recibo",
  "page_size": "A5",
  "orientation": "landscape",
  "header_markdown": "**{organizacao}**",
  "footer_markdown": "Página {pagina} de {paginas}",
  "body_markdown": "Recebemos o valor referente a {codigo}.

{data}"
}
```

- O formato é conferido sem Django em `package build` e `package doctor` (`skeleton/system/packaging/document_templates.py`). Na carga, o núcleo confere de novo com as suas regras (marcadores do corpo entre os fixos e os campos das políticas de documentos) e deixa fora o modelo inválido, com o erro `skeleton.E064`.
- O código de um modelo é `<app_id>.<slug>`. Ele só é oferecido onde a app está efetiva na organização e sai junto com a app.
- Uma tabela oferece os modelos da própria app; `DocumentPolicy.templates` pode citar modelos de outras apps pelo código.
- As imagens ficam no pacote da app e são lidas quando o PDF é gerado.

Na tela **Modelos de documento**, a seção **Prontos nos aplicativos** lista os modelos das apps efetivas. "Usar como base" copia um modelo para um template da organização (página, textos e imagens, gravadas no armazenamento dela) com `based_on` igual ao código do modelo. Daí em diante, a cópia ativa ocupa o lugar do modelo: ela é oferecida no lugar dele, e uma emissão que cita o código do modelo usa a cópia.

### Imagens dos textos do modelo

O corpo, o cabeçalho e o rodapé de um modelo podem citar imagens do próprio pacote, como um selo ou uma assinatura institucional ([#1393](https://github.com/alaorneto/skeleton/issues/1393)).

- **Formato:** o diretório `images/` do modelo tem até 16 imagens PNG, JPEG ou WebP, chamadas `<nome>.png`, `<nome>.jpg` ou `<nome>.webp`, com `<nome>` em `[a-z0-9][a-z0-9-]{0,39}`. O tipo é provado pelo conteúdo, e a imagem não pode ter metadados (EXIF, XMP, comentários, blocos de texto). Cada uma tem até 2 MB, e todas somam até 8 MB. SVG, GIF, subdiretórios e links simbólicos são recusados.
- **Citação:** o texto cita a imagem por `![texto alternativo](model-image:<nome>)`. O esquema `model-image:` só vale no modelo de uma app. Citar uma imagem que não está em `images/` é erro (`unknown_image`), e uma imagem que nenhum texto cita gera o aviso `unused_image` no `package doctor`.
- **Piso:** um modelo com `images/` exige `DOCUMENT_TEMPLATE_IMAGES_CORE_MINIMUM` (0.33.0) em `compatibility.skeleton`, porque núcleos anteriores recusam o diretório (`core_minimum`). `package build` e `package doctor` conferem tudo sem Django, e na carga o núcleo confere de novo (`skeleton.E064`).
- **Na emissão:** cada citação vira o endereço da organização, `/o/<org>/documents/models/<modelo>/images/<nome>/`. É por ele que o editor da emissão mostra a imagem. A rota atende só membros da organização onde a app está efetiva, conferida a cada pedido (inclusive o `304`), com `private, no-cache`, `nosniff` e `sandbox`. Os bytes saem do pacote, conferidos pelo tamanho e pelo SHA-256 lidos na carga.
- **No PDF:** o retrato do documento grava o nome, o tipo, o tamanho e o SHA-256 de cada imagem (`template_snapshot["app_images"]`). O job lê os bytes do pacote e os entrega ao motor em memória. Se a app deixou de estar efetiva ou o arquivo mudou, o documento falha com `image_unavailable`. O selo guarda o nome e o SHA-256 de cada imagem impressa (`images`, com `kind` `model`). Os documentos já selados continuam com o PDF.
- **"Usar como base":** as imagens viram imagens do texto do template novo ([imagens do texto](#imagens-do-texto)), gravadas no armazenamento da organização, e as citações passam para o endereço delas.
- Um template da organização e o texto de um registro não citam imagens de modelo.
