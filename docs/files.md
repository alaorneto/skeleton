# Arquivos e anexos

O núcleo armazena arquivos exclusivamente em **armazenamento privado** (`skeleton/files`, label `sk_files`), sem URLs públicas diretas: os bytes só são entregues por views que validam a autorização a cada requisição.

## Armazenamento privado

`STORAGES["skeleton_files"]` é configurado em `skeleton/conf/base.py` e nos perfis de ambiente:

| Variável | Efeito |
|---|---|
| `SKELETON_FILES_BACKEND=local` (padrão) | Usa `FileSystemStorage` em `SKELETON_FILES_ROOT` (padrão `var/files` do projeto), sem `base_url` |
| `SKELETON_FILES_BACKEND=s3` | Usa `storages.backends.s3.S3Storage` com `default_acl=private`, URLs pré-assinadas de no máximo 60 s e sem sobrescrita. Exige o extra opcional `django-skeleton[s3]` (`django-storages` e `boto3`) e `SKELETON_FILES_S3_BUCKET` (com `SKELETON_FILES_S3_REGION` e `SKELETON_FILES_S3_ENDPOINT` opcionais) |
| `SKELETON_UPLOAD_MAX_BYTES` | Limite máximo de qualquer corpo multipart na API e nas páginas (padrão 10 MB), aplicado pelo upload handler `skeleton.common.uploads.BoundedUploadHandler` antes de gravar em memória ou disco. O upload de pacotes da plataforma usa `SKELETON_PACKAGE_MAX_BYTES` |
| `SKELETON_FILES_ORG_QUOTA_BYTES` | Cota padrão para a soma de anexos vivos de uma organização (vazio significa ilimitado). Acima desse limite, o envio responde 409 `quota_exceeded`. A plataforma pode sobrescrever esse valor por organização (veja [Cota por organização](#cota-por-organização)) |

O módulo `skeleton/files/storage.py` expõe `put_stream`, `open_object`, `delete`, `presigned_url` e `list_prefix`. As chaves seguem sempre o padrão `org/<organização>/<anexo>`, usando dois UUIDs: o nome original enviado pelo usuário nunca entra na chave, evitando travessia de diretórios, colisões ou vazamento de informação em URLs. `put_stream` grava na chave exata, recusa sobrescrever objetos existentes e interrompe a gravação caso o tamanho exceda o limite.

A medição e a limitação de tamanho em `put_stream` acontecem durante a leitura (`read()`), caminho comum a todos os backends — o armazenamento local lê via `File.chunks()`, enquanto o S3 do `django-storages` lê diretamente por `read()`, sem chamar `chunks()`. Tamanho gravado, hash e reserva de cota são calculados exclusivamente a partir dos bytes lidos, nunca pelo cabeçalho `Content-Length` enviado pelo cliente; arquivos acima do limite são recusados (`ObjectTooLarge`, 413) sem deixar objeto gravado. Um storage de teste que grava como o S3 (`tests/support.py`, `ReadBasedStorage`) exercita esse caminho.

O check de deploy `skeleton.E024` (`manage.py check --deploy`) reprova armazenamento ausente, backend local sem `location`, dentro de `STATIC_ROOT` ou com `base_url`, bem como backend S3 com ACL pública, URL sem assinatura ou domínio público.

**Marca pública do endereço da organização.** É uma das duas exceções em que bytes do armazenamento privado saem sem autenticação (a outra é a marca da instância, abaixo). Quando o administrador ativa o endereço próprio da organização ([privacidade](privacy.md#endereço-próprio-da-organização)), `/site/logo/` serve o logo **exclusivamente no host da organização**, usando apenas a chave registrada no índice `OrganizationSite` por `sync_site`. A chave precisa estar sob `org/<uuid da organização do host>/branding/`, o tipo do arquivo é validado novamente pelo conteúdo (`LOGO_TYPES`), e a resposta inclui `Cache-Control: public, max-age=300`, `nosniff` e CSP `sandbox`. No domínio principal, a rota retorna 404; nas páginas autenticadas `/o/<org>/`, o logo continua sendo servido por `/o/<org>/settings/logo/`.

O ícone da organização segue as mesmas regras: é chave viva para `files.orphans` (que preserva o `icon_key` atual e remove o anterior após o prazo de carência, assim como o logo), fica acessível publicamente apenas por `/site/icon/` no host da organização e pela chave do índice, aceitando somente PNG. `/favicon.ico` redireciona para esse ícone no host da organização e para o favicon padrão nos demais hosts. Nenhum outro arquivo de `skeleton/files` fica exposto dessa forma.

**Marca da instância.** O logo, o logo para modo escuro e o ícone da instância ([aparência](appearance.md#imagens)) ficam sob `platform/branding/<uuid4>`, único formato de chave fora de `org/<organização>/` aceito por `skeleton/files/storage.py` (em `KEY` e `list_prefix`). Como são públicos por decisão do administrador da plataforma, `/brand/logo/`, `/brand/logo-dark/` e `/brand/icon/` servem, sem autenticação e em qualquer host, apenas as três chaves da linha única `InstanceBrand`, revalidando o tipo pelo conteúdo e enviando os mesmos cabeçalhos (`public, max-age=300`, `nosniff`, CSP `sandbox`). Não há parâmetro de caminho, e chaves `platform/branding/…` nunca são servidas pelas rotas de organização (`open_site_image` exige o prefixo da organização). Objetos órfãos desse prefixo são limpos pelo job global `appearance.orphans`, não por `files.orphans`.

## Locais de armazenamento da plataforma

Em uma instância de produto, os arquivos de cada organização podem ser direcionados para um **local de armazenamento** dedicado — como um bucket S3 cobrado por GB à parte — escolhido pela plataforma e invisível para a organização ([#704](https://github.com/alaorneto/skeleton/issues/704), [#705](https://github.com/alaorneto/skeleton/issues/705), [#706](https://github.com/alaorneto/skeleton/issues/706); [configurações geridas pela plataforma](managed-settings.md)).

- **Catálogo (`StorageLocation`, `SystemRecord` global).** Em `/platform/storage/`, o administrador da plataforma cadastra, testa, edita e desativa locais: backends S3 compatíveis (`bucket_name`, `region_name`, `endpoint_url` apenas `https://`, sem credenciais na URL e, por padrão, sem endereço privado, de loopback ou link-local (literal ou resolvido; o operador libera com `SKELETON_FILES_ALLOW_PRIVATE_ENDPOINTS=True`, [#903](https://github.com/alaorneto/skeleton/issues/903)), `addressing_style`, `key_prefix`, `access_key_id` e `secret_access_key`) ou, exclusivamente nos perfis de desenvolvimento e teste (`SKELETON_FILES_DIRECTORY_LOCATIONS`), subdiretórios sob `SKELETON_FILES_LOCATIONS_ROOT`. A chave secreta é cifrada com o keyring `FILES_STORAGE_ENCRYPTION_KEYS` (recifrável com `rotate_encryption_keys`, [rotação das chaves](maintenance.md#rotação-das-chaves-de-cifra); um local em diretório, sem segredo, não exige o keyring; salvar um local S3 sem esse keyring é recusado, e uma chave inválida reprova a partida com `skeleton.E026`), aparece como `[REDACTED]` na auditoria (`access_key_id` e `secret_access_key` são `sensitive_fields`) e nunca é exibida; ao editar, deixar o campo vazio mantém a chave gravada. No máximo um local pode ser marcado como **padrão** para novas organizações. Todo cliente S3 nasce com `botocore.config.Config(connect_timeout=10, read_timeout=10)`. A ação "Testar conexão" executa um `head_bucket` com esse timeout de 10 s (ou grava e remove um arquivo no diretório) e informa apenas sucesso ou erro genérico, sem expor a resposta do servidor. No formulário, o tipo vem primeiro e só os campos dele aparecem; o código e o tipo ficam somente leitura depois de criados, e desativar um local passa pela página de confirmação, porque não há como reativá-lo. Todos os backends S3 são sempre privados (`default_acl=private`, URLs assinadas de no máximo 60 s, sem domínio público), e `key_prefix` entra como `location` do backend, preservando as chaves lógicas.
- **Atribuição por organização (`OrganizationStorage`).** Uma linha global associa a organização a um local; na ausência dela, vale o armazenamento padrão da instância. `skeleton/files/storage.py` resolve o backend a partir da chave: `storage_for_key("org/<uuid>/...")` seleciona o local da organização (`storage_for_organization`), enquanto `platform/...` usa sempre o armazenamento da instância (`private_storage()`, usado também no setup e em organizações sem local atribuído). Como `put_stream`, `open_object`, `delete`, `presigned_url`, `list_prefix` e `files.orphans` passam por essa resolução, anexos, logo, ícone e arquivos de exportação e importação CSV da organização ficam todos no local atribuído. O mapeamento fica em cache por processo por 60 s (nós distintos não compartilham memória) e é invalidado no processo que grava um local ou uma atribuição. A troca do local de uma organização (`assign_storage`) trava a linha da organização, a mesma trava que o upload toma ao reservar a cota; com ela, o upload confere a atribuição no banco (sem cache) e, se o local mudou desde que gravou os bytes, apaga o objeto e recusa com `storage_changed` (409 na REST), em vez de deixar um anexo num local que a organização não usa mais. `X-Accel-Redirect` e `X-Sendfile` aplicam-se apenas ao armazenamento local da instância; objetos de outros locais saem por URL pré-assinada ou em stream.
- **Troca e desativação de local.** Na página da organização (`/platform/organizations/<id>/`, linha "Local de armazenamento"), `assign_storage` permite trocar o local apenas enquanto a organização não possui arquivos: qualquer anexo ainda não expurgado, uso registrado em `StorageUsage` ou objeto remanescente sob os prefixos da organização recusa a troca com `storage_in_use`. Arquivos nunca são migrados automaticamente entre locais, e desativar um local em uso também é recusado.
- **Na criação da organização.** `create_organization(..., storage_location=...)` recebe o local escolhido no formulário da plataforma; se omitido, usa o local padrão ativo ou, na falta dele, o armazenamento da instância. Informar um local inativo recusa a criação por completo.
- **Cobrança por MB.** O espaço incluído vem dos [pacotes](product-instances.md) (pacote base mais add-ons), e o preço do MB adicional fica no preço do pacote base (`Price.extra_storage_mb_micros`, em milionésimos da menor unidade; [cotas](billing.md#cotas)). A [cota da plataforma](#cota-por-organização) (`StorageQuota`) continua atuando como teto manual.

## Anexos

`sk_files.Attachment` (`OrganizationRecord`, auditado) registra os metadados de cada arquivo anexado a um registro: `target_table` (FK `PROTECT` para o catálogo), `target_sysid`, `filename`, `content_type`, `size`, `sha256`, `storage_key` (campo sensível, redigido na auditoria e nunca devolvido), `state` (`pending`, `available`, `quarantined`, `rejected`), `scanned_at` e `scan_result_code`. Os bytes permanecem no armazenamento privado. `purpose` distingue o anexo comum (`attachment`) da [imagem do texto formatado](#imagens-do-texto-formatado) (`inline_image`, com `width`, `height` e `provisional_until`).

Para habilitar anexos em uma tabela, declare `AttachmentPolicy` no `TableSpec`:

```python
from skeleton.system.registry import AttachmentPolicy, TableSpec

TableSpec(..., attachments=AttachmentPolicy(max_bytes=5 * 1024 * 1024, types=("application/pdf", "image/png")))
```

| Regra | Resultado |
|---|---|
| Tabela sem opt-in | 404 |
| Tabela que não é exposta nem [derivada](access-control.md#tabelas-derivadas) | 404 |
| Alvo de outra organização, inexistente, excluído ou não legível | 404 (um alvo excluído oculta seus anexos) |
| Listar anexos | Exige permissão de leitura no alvo |
| Enviar, remover ou restaurar anexo | Exigem permissão de `update` no alvo; quem só lê recebe 403 |
| Tipo detectado pelo conteúdo fora da política, ou extensão incompatível | 400 |
| Tamanho acima de `max_bytes` ou de `SKELETON_UPLOAD_MAX_BYTES` | 413 |
| Remover e restaurar | Exigem `If-Match` (428 sem o cabeçalho, 412 com revisão antiga) |

Uma [tabela derivada](access-control.md#tabelas-derivadas) também aceita anexos com a mesma política: a autorização vem do registro âncora com a ação mapeada (ler e baixar exigem `read`; enviar e remover exigem `update`). Nesses casos, a app usa `FileService` e exibe os anexos em suas próprias páginas, pois as rotas genéricas de envio e remoção e o painel da página de registro aplicam-se apenas a tabelas expostas. A rota de download atende ambos os tipos e reautoriza a cada pedido, de modo que revogar a concessão na âncora bloqueia imediatamente o próximo download. O expurgo (`files.purge`) trata anexos de tabelas derivadas como quaisquer outros, e filhos selados com anexos congelados recusam novos envios.

O tipo MIME é identificado pelos primeiros bytes do arquivo (PDF, PNG, JPEG, GIF, WebP, ZIP, DOCX, XLSX e texto UTF-8 para `.txt` e `.csv`) por meio de uma tabela de assinaturas mantida em código e precisa coincidir com a extensão; o `Content-Type` informado pelo cliente é ignorado. Essa tabela própria evita dependências externas nos locks e reconhece apenas os tipos suportados pelas políticas. HTML e SVG nunca são aceitos.

Sem antivírus configurado, o anexo nasce `available`; com antivírus, nasce `pending` (veja [Antivírus](#antivírus)). Se a gravação no banco falhar após o upload, o objeto gravado no storage é removido. Remover um anexo faz apenas exclusão lógica — os bytes são mantidos para permitir restauração até o expurgo previsto na retenção.

| Superfície | Rota |
|---|---|
| API | `GET` e `POST /api/v1/o/<org>/tables/<table_key>/records/<sysid>/attachments/` (multipart, campo `file`), `DELETE .../attachments/<id>/`, `POST .../attachments/<id>/restore/` |
| HTML | Painel "Anexos" na página de detalhe do registro, com envio (`multipart/form-data`) e remoção via formulário. Envios sem arquivo, acima do limite ou além da cota retornam à página do registro com a mensagem apropriada ("Selecione um arquivo.", "O arquivo excede o limite de 10 MB." ou aviso de cota atingida), sem página de erro; a política da tabela é verificada antes |

### Anexo por job de sistema (#1463)

Um job ou consumidor de uma app anexa sem pessoa: `FileService.attach(actor=None)` em `system_context` de uma organização, só a um registro de tabela da própria app chamadora (`Forbidden("caller_not_owner")` para outra). Sem ator não há autorização por registro; valem a organização do contexto, o tipo provado pelo conteúdo, o limite, a cota, o selo e o antivírus. O caso típico é o arquivo que a app baixou de um host do manifesto com `OutboundService.request(max_response_bytes=...)`, até 16 MiB. Quem abre o anexo depois passa pela leitura do registro, como em qualquer download.

O job lê os bytes do anexo da própria app com `FileService.content(actor=None, attachment_id=...)` (#1469), para mandá-los ao provedor: só anexo disponível, conferido pelo tamanho e pelo SHA-256, até 16 MiB, que é também o maior corpo que o `OutboundService` envia.

O mesmo vale para `FileService.remove(actor=None)`: a retenção de um job retira o anexo do registro da própria app (exclusão lógica), e `files.purge` apaga os bytes no prazo dos anexos excluídos. O job passa `expected_revision=None` (#1465), já que não tem como ler a revisão, que a varredura do antivírus muda; a linha fica travada na remoção. Uma pessoa sempre passa a revisão.

A detecção pelo conteúdo reconhece também o áudio e o vídeo que uma pessoa manda por um mensageiro: `audio/ogg` (`.ogg`, `.oga`, `.opus`), `audio/mpeg` (`.mp3`), `audio/aac` (`.aac`), `audio/amr` (`.amr`), `audio/mp4` (`.m4a`), `video/mp4` (`.mp4`), `video/3gpp` (`.3gp`) e, o que o navegador grava no Chrome e no Edge, `audio/webm` (`.webm`, `.weba`, #1467). A tabela os aceita só quando o `AttachmentPolicy.types` os declara.

### Anexos de registro selado (#529)

Em um registro selado ([modelo de dados](data-model.md#registros-selados-526)) cuja tabela declara `SealPolicy(attachments="frozen")` (padrão), envio, remoção e restauração de anexos são recusados com 409 `record_sealed` nas páginas e na API, e com `Conflict("record_sealed")` no `FileService`; o download continua permitido. Os anexos vivos (`sysid`, `sha256`, `size` e `filename`, ordenados por `sysid`) compõem o resumo do selo, de modo que `verify` detecta qualquer alteração posterior.

A operação trava a linha do registro antes de verificar o selo: um selo concorrente ou aguarda o anexo (incluindo-o) ou conclui antes e recusa o envio. Como anexos congelados não podem ser excluídos, `files.purge` nunca os remove. Com `attachments="open"`, os anexos seguem livres e ficam fora do resumo do selo. A cota de armazenamento não é alterada por essa regra.

## Download

Anexos só são baixados por `/o/<org>/tables/<table_key>/<sysid>/attachments/<id>/download/`, que revalida a autorização **a cada pedido**: exige leitura do alvo, anexo vivo e estado `available`. Anexos inexistentes, excluídos, `pending`, `quarantined`, `rejected` ou sem permissão respondem 404, e qualquer revogação de acesso passa a valer na requisição seguinte. Não há URL pública.

Como o middleware de tenant recusa respostas em streaming enquanto a transação e o contexto de banco estão abertos, a view devolve uma `DetachedFileResponse` (`skeleton/files/responses.py`) contendo apenas os valores já resolvidos (chave, nome e tipo). Somente após o commit da transação e o encerramento dos contextos o middleware converte esse objeto na resposta final, lendo os bytes do storage **sem executar nenhuma consulta ao ORM**.

| Entrega | Configuração |
|---|---|
| Streaming pelo Django (padrão) | `FileResponse` lendo diretamente do armazenamento local |
| Nginx | `SKELETON_FILES_ACCEL=nginx` e `SKELETON_FILES_ACCEL_PREFIX` (padrão `/_protected/`): resposta vazia com `X-Accel-Redirect: <prefixo>/<chave>` |
| Apache ou lighttpd | `SKELETON_FILES_ACCEL=sendfile`: envia `X-Sendfile` com o caminho local |
| S3 | Redirecionamento para URL pré-assinada de no máximo 60 s, forçando `Content-Disposition: attachment` |

Toda resposta de download inclui `Content-Disposition: attachment` (nome codificado segundo a RFC 5987), `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox`, `Cache-Control: no-store` e `Referrer-Policy: no-referrer`. Nenhum anexo é servido inline por essa rota (nem imagens); tipos fora da lista segura (como HTML ou SVG) saem como `application/octet-stream`. Só as [imagens do texto formatado](#imagens-do-texto-formatado) saem inline, pela rota delas.

### Download pelo portal (#534)

Pessoas externas baixam anexos exclusivamente pelo [portal](portal.md), na rota `/portal/<org>/files/<attachment_id>/`, e somente quando a tabela declara `AttachmentPolicy(..., external_reader=função)` em código. Essa função recebe o registro-alvo vivo e a pessoa externa e decide se ela pode lê-lo; sem `external_reader`, nenhum anexo da tabela é exposto no portal.

Anexos excluídos, expurgados, pendentes, em quarentena, de outra organização ou recusados pela função respondem 404, seguindo o mesmo padrão do download de membros. A view reautoriza a cada requisição e entrega os bytes apenas após a transação. O portal permite somente `GET` (não há upload, remoção nem restauração). Para montar o endereço em views de portal, a app usa `FileService().external_download_url(actor=..., attachment_id=...)` (`allow_external=True`). Assim como o download de membros, o download pelo portal não grava auditoria nem log próprio.

## Imagens do texto formatado

Um campo de texto formatado com o recurso `image` do [dialeto Markdown](ui-design.md#texto-formatado-markdown) cita imagens pelo endereço fixo `/o/<org>/images/<uuid>/` ([#1372](https://github.com/alaorneto/skeleton/issues/1372)). Cada imagem é um `Attachment` do registro com `purpose = "inline_image"`: herda a autorização do registro, o local de armazenamento e a cota da organização, o antivírus, o selo, os órfãos e o expurgo, e nunca aparece no painel "Anexos", na API de anexos nem no `FileService` de anexos. Uma biblioteca de mídia da organização foi descartada: legível por todo membro, ela vazaria a imagem de um registro restrito a quem tivesse o endereço.

A tabela declara os campos que aceitam imagens na própria política de anexos, e o campo declara o recurso no layout (`markdown_features`); `skeleton.E076` reprova um campo com `image` fora de `image_fields` e um `image_fields` que não é campo de texto gravável:

```python
TableSpec(
    ...,
    attachments=AttachmentPolicy(
        max_bytes=5 * 1024 * 1024,
        types=("application/pdf",),  # anexos comuns
        image_fields=("body",),  # campos de texto formatado com imagens
        image_types=("image/png", "image/jpeg", "image/webp"),  # padrão; GIF só se listado, SVG nunca
    ),
)
```

**Envio.** `POST /o/<org>/images/` (multipart com CSRF; campos `file`, `table`, `field` e `record`, ou `draft` enquanto o registro está sendo criado) devolve `201` com `{url, width, height, state}`. O envio exige `update` no registro (quem não lê recebe 404; quem só lê, 403), ou `create` na tabela para uma imagem provisória; tabela ou campo sem imagens respondem 404. Os erros vêm em JSON (`{"error": {"code", "message"}}`):

| Situação | Resposta |
|---|---|
| Tipo pelo conteúdo fora de `image_types`, SVG, HTML renomeado ou imagem truncada | 400 `unsupported_type` |
| Mais pixels que `SKELETON_INLINE_IMAGE_MAX_PIXELS` (padrão 40 milhões, contra bomba de descompressão) | 400 `too_many_pixels` |
| Rascunho vencido, de outra pessoa, tabela ou organização, ou forjado | 400 `draft_expired` |
| Acima de `max_bytes` da política ou de `SKELETON_UPLOAD_MAX_BYTES` | 413 `too_large` |
| Cota da organização, registro selado, troca do local de armazenamento | 409 `quota_exceeded`, `sealed`, `storage_changed` |

O servidor nunca recodifica nem reduz a imagem (a redução é no navegador, [#1375](https://github.com/alaorneto/skeleton/issues/1375)) e não depende de biblioteca de imagens: `skeleton/files/image_metadata.py` reconhece PNG, JPEG, WebP e GIF pelo conteúdo, lê largura e altura do cabeçalho e **remove os metadados antes de gravar** — EXIF (com GPS, câmera e datas), XMP, IPTC e comentários de JPEG, os blocos de texto e de data do PNG e os blocos EXIF e XMP do WebP. Do JPEG fica só a orientação (num EXIF mínimo), para a foto aparecer de pé; o perfil de cor ICC fica. O GIF passa como veio, com o tamanho lido do cabeçalho.

**Imagem provisória.** Enquanto o registro ainda não existe, o formulário recebe um rascunho assinado pelo servidor (`skeleton.files.inline_images.draft_token`), preso à organização, à tabela e à pessoa, com o `sysid` que o registro vai receber. A imagem enviada com ele é provisória (`provisional_until`): só quem enviou a vê, e ela espera `SKELETON_INLINE_IMAGE_DRAFT_HOURS` (padrão 24 horas) pelo registro. Salvar o registro com o texto que a cita a torna definitiva; a que vence é excluída logicamente pelo job [`files.orphans`](#objetos-órfãos), que devolve a cota, e os bytes saem com o [expurgo](#expurgo-de-anexos-excluídos). O `sysid` vem sempre do servidor, nunca do cliente.

**Exibição.** `GET /o/<org>/images/<uuid>/` reautoriza a leitura do registro **a cada pedido**, inclusive o `304`: exige a imagem viva e `available` de um registro que o leitor lê (ou a provisória do próprio leitor); outra pessoa, outra organização, registro excluído, imagem `pending` e acesso revogado respondem 404. A resposta leva `Content-Disposition: inline` só para PNG, JPEG, WebP e GIF revalidados pelo conteúdo, com `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox`, `Referrer-Policy: no-referrer`, `Cross-Origin-Resource-Policy: same-origin`, `Cache-Control: private, no-cache` e `ETag` pelo `sha256`. `no-cache` (em vez do `no-store` do download) deixa o navegador guardar a imagem e perguntar de novo a cada uso, de modo que a revogação vale no pedido seguinte. Os bytes passam sempre pela aplicação, também no S3 (sem URL pré-assinada), para a página continuar só com `img-src 'self'`.

**Ligação ao salvar ([#1373](https://github.com/alaorneto/skeleton/issues/1373)).** Em toda criação e edição pelo gateway de registros (web, API e importação CSV), as imagens citadas nos campos de `image_fields` são conferidas no servidor, na transação do registro: o texto só cita imagens do próprio registro ou as provisórias de quem salva, que deixam de ser provisórias; a imagem de outro registro, de outra pessoa, de outra organização ou inexistente recusa o campo ("Esta imagem não pertence a este registro. Envie a imagem de novo."; 400 na API). A cópia automática da imagem de outro registro fica de fora: a pessoa envia de novo. A imagem que deixou de ser citada continua anexada até o expurgo do registro, de modo que desfazer, restaurar ou voltar a um texto antigo não quebra a imagem. Apps que gravam o registro pelo próprio serviço usam `FileService.inline_image_upload`, `upload_inline_image` e `bind_inline_images` ([formulários de app](extending.md#imagens-no-texto-formatado)). O envio é idempotente pelo conteúdo: a mesma imagem enviada de novo pela mesma pessoa para o mesmo registro devolve a já guardada.

O texto que cita uma imagem só a desenha onde há organização e membro: na plataforma, no portal e em jobs sem organização, a imagem vira o seu texto alternativo.

## Cota por organização

O uso atual fica registrado em `StorageUsage` ([tabela operacional](data-model.md#tabelas-operacionais-adr), uma linha por organização com RLS de tenant), e eventuais exceções definidas pela plataforma ficam em `StorageQuota` (`SystemRecord` global, auditado, campo `quota_organization`). A cota efetiva é resolvida na seguinte ordem:

1. `StorageQuota` da organização (`quota_bytes` vazio significa ilimitado);
2. a resposta da [cobrança](billing.md#cotas), quando habilitada: ilimitado (`None`) quando o preço do pacote base vende o MB adicional, os pacotes definem MB incluídos e a assinatura paga (fora da gratuidade, sem cancelamento agendado), pois os MB acima da franquia são cobrados pelo pico do mês ([#1037](https://github.com/alaorneto/skeleton/issues/1037)); senão ela não opina (`NO_OPINION`) e vale o passo seguinte;
3. franquia dos pacotes da organização, quando o pacote base define MB: o `included_storage_bytes` do pacote base mais o de cada add-on vigente ([pacotes](product-instances.md#4-pacotes-de-apps-e-com-cobrança-seus-preços), `skeleton.system.product_packages.included_storage_bytes`);
4. `SKELETON_FILES_ORG_QUOTA_BYTES` como padrão da instância.

- **Reserva sob lock.** Após gravar os bytes, o upload bloqueia primeiro a linha da organização e depois a de `StorageUsage` (`SELECT ... FOR UPDATE`, sempre nessa ordem) para somar o tamanho na mesma transação em que grava `Attachment`. Uploads concorrentes que juntos ultrapassariam a cota são serializados por esses locks, e o segundo recebe 409 `quota_exceeded` com os bytes apagados. Uma verificação prévia sem lock já recusa arquivos que visivelmente não cabem antes mesmo da leitura.
- **Liberação e restauração.** A exclusão lógica devolve o espaço ocupado; restaurar um anexo reserva o espaço novamente e retorna 409 caso ultrapasse a cota (na API e no serviço).
- **Recontagem.** O job periódico `files.quota_recount` (diário, por organização) recalcula o contador a partir dos anexos vivos e atualiza `recounted_at`, corrigindo eventuais divergências.
- **Gestão pela plataforma.** A página da organização em `/platform/organizations/<id>/` exibe uso, cota efetiva e data da última recontagem. O formulário "Armazenamento" (`POST .../storage/`, exigindo autenticação recente e CAS pela revisão) aciona `set_quota`/`clear_quota`, que validam o ator de plataforma (`require_platform_actor`) no próprio serviço e permitem escolher entre o padrão da instância, um limite próprio em MiB ou uso ilimitado. A plataforma vê apenas o total consolidado, nunca os anexos em si.

A cobrança em si fica fora do escopo deste subsistema (veja [cobrança](billing.md#cotas)).

## Antivírus

A variável `SKELETON_FILES_SCANNER` define o scanner de arquivos: `none` (padrão, no qual o anexo nasce `available`) ou `clamav`, que se comunica via protocolo `INSTREAM` com o `clamd` indicado em `SKELETON_FILES_CLAMAV_ADDRESS` (`tcp://clamav:3310` ou `unix:///run/clamav/clamd.ctl`).

Com o scanner ativo, o anexo nasce `pending` e enfileira o job `files.scan` na mesma transação. O job lê os bytes do armazenamento privado e os envia ao `clamd` sem travar a linha do anexo durante o stream ([#903](https://github.com/alaorneto/skeleton/issues/903)): só depois do veredito ele trava a linha e grava o estado, e apenas se a revisão não mudou nesse meio-tempo (um anexo excluído ou decidido durante a verificação mantém o estado mais novo).

| Resposta | Estado resultante |
|---|---|
| `stream: OK` | `available`, `scan_result_code=clean` |
| `stream: <assinatura> FOUND` (como o teste EICAR) | `quarantined`, `scan_result_code=infected:<assinatura>` |
| `INSTREAM size limit exceeded` (arquivo maior que o `StreamMaxLength` do `clamd`) | `rejected`, `scan_result_code=scan_too_large`: veredito final, sem retentativa nem reenfileiramento horário. Para aceitar arquivos maiores, eleve `StreamMaxLength` no `clamd` (ou reduza o limite de upload) |
| `clamd` indisponível, timeout ou resposta sem veredito | O job falha e é retentado com backoff até 10 vezes; o anexo permanece `pending` |

Como o download exige `available`, arquivos `pending`, `quarantined` ou `rejected` nunca são entregues (404). Um tipo de arquivo recusado no envio pela página mostra a mensagem específica do tipo, não o erro genérico de formulário. Um anexo que esgota as tentativas permanece `pending` (falha fechada) até ser verificado novamente: o job periódico `files.rescan_pending`, executado de hora em hora por organização, reenfileira até 500 anexos em estado `pending` há mais de uma hora sem verificação em andamento, permitindo que sejam processados automaticamente assim que o antivírus voltar. Se `SKELETON_FILES_SCANNER=none`, os anexos pendentes continuam bloqueados e o job termina `skipped`, sem falhar, até o scanner ser reativado.

## Objetos órfãos

O job usa `iter_prefix` para percorrer o diretório local ou as páginas do S3, respeitando o prefixo do local. Outros backends podem materializar o diretório em `listdir`. A função de compatibilidade `list_prefix` ainda devolve a lista ordenada.

O worker registra apenas chaves válidas em um índice SQLite temporário e anônimo, separado da configuração da instância (#1439). Reserve espaço temporário proporcional às chaves da organização. A leitura das referências ocorre em páginas por chave primária no PostgreSQL, incluindo logo, ícone, CSV e relatórios de importação. Só após concluir as listagens e retirar todas as referências do índice começa a exclusão. Uma falha nessa preparação interrompe o job. Objetos cuja data não pôde ser lida são preservados. Para simular, `orphan_keys` materializa os candidatos em uma lista.

Como o upload grava os bytes antes do commit da linha no banco, um rollback ou queda entre as duas etapas pode deixar um objeto sem metadado correspondente. O job periódico `files.orphans` (a cada 6 horas, por organização) lista `org/<organização>/` no armazenamento e remove apenas objetos **sem nenhuma linha `Attachment`** cuja idade exceda o prazo de carência (`SKELETON_FILES_ORPHAN_GRACE_SECONDS`, padrão 1 hora, para não interferir em uploads em andamento). Objetos ligados a linhas vivas ou excluídas logicamente nunca são removidos por esse job, preservando a capacidade de restauração.

Antes de listar o armazenamento, o mesmo job exclui logicamente as [imagens provisórias](#imagens-do-texto-formatado) vencidas, devolvendo a cota; os bytes delas saem com o expurgo.

O mesmo job também inspeciona `org/<organização>/branding/`, onde fica o logo da organização ([#168](https://github.com/alaorneto/skeleton/issues/168)): o logo ativo (`OrganizationSettings.logo_key`) é preservado, enquanto arquivos substituídos ou deixados por rollback são removidos após a carência (a troca e a remoção pela tela já apagam o objeto anterior depois do commit). O logo não consome a cota de anexos.

Também inspeciona `org/<organização>/documents/` ([documentos](documents.md#imagens)): preserva as imagens de todo template, vivo ou excluído logicamente (do timbre e do texto, [#1392](https://github.com/alaorneto/skeleton/issues/1392)), os PDFs das prévias de template, os PDFs de todo documento emitido e as imagens que um documento à espera da renderização ainda cita; uma imagem substituída sai depois da carência, quando nada mais a cita.

## Expurgo de anexos excluídos

Um anexo excluído logicamente mantém seus bytes armazenados por `SKELETON_FILES_DELETED_RETENTION_DAYS` (padrão 90 dias) para permitir restauração ([#192](https://github.com/alaorneto/skeleton/issues/192)). Passado esse prazo, o job diário `files.purge`, executado por organização, remove o objeto do storage e marca o anexo como `purged`.

- A linha permanece como *tombstone*, preservando metadados e histórico de auditoria. Tentar restaurar um anexo `purged` é recusado com 400.
- Anexos vivos ou excluídos dentro do prazo de retenção nunca são tocados.
- Cada linha é travada antes do expurgo: uma restauração concorrente ou vence antes (restaurando o anexo, que passa a ser pulado) ou aguarda e já o encontra marcado como `purged`.
- Os bytes são removidos do storage após o commit, e a exclusão bem-sucedida grava `bytes_deleted_at` no tombstone ([#903](https://github.com/alaorneto/skeleton/issues/903)). Se a exclusão física falhar, o campo fica vazio e a próxima rodada tenta de novo só aquele objeto; um tombstone com `bytes_deleted_at` nunca volta a ser consultado no storage (sem um `HEAD` por tombstone a cada execução).

Essa é a única remoção física de conteúdo de anexos no sistema, prevista como exceção nominal no `AGENTS.md`.
