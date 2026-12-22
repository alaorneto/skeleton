# Webhooks

Webhooks permitem que sistemas externos recebam eventos de domínio da organização por HTTPS, sem precisar consultar a API em laço. O subsistema fica em `skeleton/integrations` (label `sk_integrations`). O sentido contrário, um provedor chamando uma app, está em [webhooks recebidos por apps](#webhooks-recebidos-por-apps).

## Endpoints (#63)

`sk_integrations.WebhookEndpoint` é um `OrganizationRecord` com os campos `name`, `url`, `principal`, `event_types`, `secret_ciphertext`, `previous_secret_ciphertext`, `previous_valid_until`, `is_enabled`, `disabled_at` e `disabled_reason`. Ele não entra no gateway genérico: apenas os serviços de `skeleton.integrations.webhooks.services` e as superfícies abaixo podem alterá-lo.

| Regra | Resultado |
|---|---|
| Sem `integrations.manage` (capacidade exclusiva do administrador da organização) | 404, como se o recurso não existisse |
| URL `http://`, com credenciais, porta fora de `SKELETON_OUTBOUND_HTTP_PORTS` ou que resolva para endereço interno | 400 em `url`: o [cliente de saída](architecture.md#segurança-o-que-a-arquitetura-não-promete) valida ao salvar e novamente a cada entrega |
| Tipo de evento desconhecido ou declarado sem `webhook=True` | 400 em `event_types` |
| `principal` que não é conta de serviço ativa da organização | 400 em `principal` |
| `PATCH`, `DELETE` e rotação sem `If-Match` ou com revisão antiga | 428 sem o cabeçalho ou 412 com revisão antiga (409 no HTML) |

O **principal** é uma [conta de serviço](access-control.md#contas-de-serviço) da organização: todas as entregas atuam com a identidade dela e só notificam registros que ela tem permissão para ler (em [tabelas derivadas](access-control.md#tabelas-derivadas), a leitura do filho é verificada pela âncora).

### Segredo de assinatura

O segredo (`whsec_…`) é gerado pelo servidor e cifrado com o keyring `INTEGRATION_ENCRYPTION_KEYS` (a primeira chave cifra e todas decifram; separado de `SECRET_KEY` e dos demais keyrings). Os checks `skeleton.E026` e `E027` reprovam chaves inválidas e segredos gravados sem keyring. Para aposentar uma chave antiga, recifre com `rotate_encryption_keys --keyring INTEGRATION_ENCRYPTION_KEYS` ([rotação das chaves](maintenance.md#rotação-das-chaves-de-cifra)). As duas colunas cifradas estão em `sensitive_fields`, de modo que a auditoria não registra nem mesmo o texto cifrado.

O segredo é exibido **uma única vez**: na resposta da criação e na resposta da rotação, ambas com `Cache-Control: no-store` e exigindo autenticação recente (no HTML redireciona para reautenticação; na API responde 403 `reauthentication_required`). Nenhuma leitura posterior volta a expô-lo. Ao rotacionar, o servidor gera um novo segredo e mantém o anterior assinando entregas por 24 horas (`previous_valid_until`), permitindo que o receptor faça a troca sem perda de eventos.

### Superfícies

| HTML | API (`/api/v1/`) | O que faz |
|---|---|---|
| `GET /o/<org>/integrations/webhooks/` | `GET o/<org>/webhooks/` | Lista os endpoints, sem segredos |
| `GET` e `POST …/webhooks/new/` | `POST o/<org>/webhooks/` | Cria o endpoint e devolve o segredo (201) |
| `GET` e `POST …/webhooks/<id>/` | `GET`, `PATCH` e `DELETE o/<org>/webhooks/<id>/` | Lê com `ETag`, altera (`name`, `url`, `principal`, `event_types`, `is_enabled`) ou remove (exclusão lógica) |
| `POST …/webhooks/<id>/rotate/` | `POST o/<org>/webhooks/<id>/rotate/` | Rotaciona e devolve o novo segredo |
| `POST …/webhooks/<id>/delete/` | — | Remove o endpoint |

Criar, alterar, rotacionar e remover exigem autenticação recente em ambas as superfícies — na API, o erro 403 `reauthentication_required` ocorre após o 404 de quem não tem `integrations.manage` e antes do 428 ou 412 de revisão. Já reenviar uma entrega e enviar ping exigem apenas a capacidade, CSRF e a revisão atual do endpoint.

Reativar manualmente um endpoint desativado limpa `disabled_at`, `disabled_reason` e zera o contador `consecutive_failures` de `WebhookEndpointHealth` na mesma transação.

## Entrega (#64)

O ciclo de entrega acontece de forma assíncrona, revalidando permissões e destino em cada tentativa:

1. **Fan-out.** O consumidor `webhooks.fanout` recebe eventos de domínio na transação de `events.consume` (em `system_context` da organização). Para tipos com `webhook=True`, cria uma `WebhookDelivery` por endpoint ativo inscrito naquele tipo e enfileira `webhooks.deliver` executando como o **principal** do endpoint (`run_as="actor"`). A entrega é idempotente: o par `(endpoint, evento)` é único.
2. **Revalidação e envio.** `webhooks.deliver` revalida todas as condições atuando como o principal (que precisa ter vínculo ativo): confirma se o endpoint continua ativo, se o principal pode ler o registro (caso contrário, marca a entrega como `unauthorized` e nada é enviado) e se a URL continua resolvendo para um destino HTTPS público. Só então envia a requisição por `skeleton.common.outbound_http`.
3. **Resultado e retentativas.** Respostas `2xx` marcam `succeeded`. Respostas `5xx`, `408`, `429`, timeouts (incluindo timeout de DNS `dns_timeout` e respostas que não concluem em 20 s) e falhas de rede geram retentativas após **1 min, 5 min, 30 min, 2 h, 6 h, 12 h e 24 h** (`retrying`, em novos jobs com `run_after`). Qualquer outro `4xx`, assim como destinos recusados pela validação de rede, falha imediatamente (`failed`).
4. **Saúde e desativação automática.** Cada tentativa com falha incrementa `WebhookEndpointHealth`, enquanto qualquer sucesso zera o contador. **Quinze falhas consecutivas** desativam o endpoint (`disabled_reason=consecutive_failures`) e notificam os administradores da organização (`webhooks.endpoint_disabled`, com o nome do webhook e a contagem de falhas como marcadores; abrir a notificação ou o `{link}` leva à página do webhook para quem tem `integrations.manage`). Um endpoint desativado não recebe novas entregas, e as já agendadas são puladas (`skipped`).
5. **Bloqueios mínimos.** Durante a chamada HTTP, apenas a linha da entrega fica bloqueada: o endpoint é lido sem lock e bloqueado brevemente só depois para atualizar o resultado, garantindo que alterações administrativas nunca esperem requisições HTTP. O lock dentro do job tem `lock_timeout` de 5 s; se estourar, o job falha e é retentado. No cadastro e na alteração, a validação da URL (incluindo resolução DNS) ocorre antes do lock da organização.
6. **Principal desativado e entregas abandonadas.** Se o principal perder o vínculo ativo, os webhooks associados são desativados (`disabled_reason=principal_deactivated`, com a mesma notificação aos administradores) na mesma transação da desativação da conta de serviço; o fan-out também não cria entregas quando o principal está inativo. Trocar o principal mantém as entregas abertas e as reenfileira como o novo principal. Entregas abertas que permanecem 48 h sem atualização perderam o job e são encerradas como `failed` com `error_code="abandoned"`.

`WebhookDelivery` e `WebhookEndpointHealth` são [tabelas operacionais](data-model.md#tabelas-operacionais-adr): não têm revisão, exclusão lógica nem auditoria por linha, e operam sob RLS de tenant.

### Corpo e cabeçalhos

O corpo é um JSON compacto (com chaves ordenadas), fixado na criação da entrega e idêntico em todas as retentativas. Ele carrega **apenas identificadores**: cabe ao sistema receptor consultar os detalhes pela API usando sua própria credencial.

```json
{"data":{"record":"<uuid>","table":"example_notes.note"},"id":"<uuid do evento>","occurred_at":"2026-11-10T12:00:00+00:00","organization":"<uuid>","type":"notes.note_closed","version":1}
```

| Cabeçalho | Valor |
|---|---|
| `Content-Type` | `application/json` |
| `Skeleton-Webhook-Id` | UUID da entrega (mantido nas retentativas para deduplicação no receptor) |
| `Skeleton-Webhook-Event` | Tipo do evento |
| `Skeleton-Webhook-Signature` | `t=<unix>,v1=<hex>`; durante uma rotação, `t=<unix>,v1=<atual>,v1=<anterior>` |

### Verificar a assinatura

`v1` é o HMAC-SHA256, em hexadecimal, de `<t>.<corpo>` calculado com o segredo. O receptor deve aceitar a entrega se **pelo menos um** `v1` conferir e se `t` estiver próximo do relógio local (por exemplo, até 5 minutos de diferença), rejeitando reenvios antigos.

```python
import hashlib, hmac, time


def verify(secret: str, header: str, body: bytes, tolerance: int = 300) -> bool:
    items = [item.split("=", 1) for item in header.split(",")]
    timestamp = next(value for key, value in items if key == "t")
    if abs(time.time() - int(timestamp)) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return any(key == "v1" and hmac.compare_digest(value, expected) for key, value in items)
```

Vetor de teste (`tests/unit/test_webhook_signature.py`): segredo `whsec_test_current`, `t=1700000000`, corpo `{"id":"evt_1","type":"notes.webhook_ready"}` → `v1=42a3634c4a23b13b6b9711dc81fb1424a540673f5363b94294dc2c2da727f1b1`.

## Log, reenvio e teste (#65)

| HTML | API (`/api/v1/`) | O que faz |
|---|---|---|
| `GET /o/<org>/integrations/webhooks/<id>/deliveries/` | `GET o/<org>/webhooks/<id>/deliveries/` (paginado) e `GET …/deliveries/<entrega>/` | Lista as entregas do endpoint das mais recentes para as mais antigas, mostrando evento, estado, tentativas, próxima tentativa, status HTTP, código de erro e até **1 KB** do corpo da resposta |
| `POST …/deliveries/<entrega>/resend/` | `POST o/<org>/webhooks/<id>/deliveries/<entrega>/resend/` | Reenvia a entrega (202) |
| `POST …/webhooks/<id>/ping/` | `POST o/<org>/webhooks/<id>/ping/` | Envia o evento reservado `webhook.ping` (202) |

Na tela, **Entregas** mostra o evento por extenso, a resposta em palavras ("503, fora do ar", "Sem resposta") e o corpo devolvido só ao abrir "Ver o que o destino respondeu". **Reenviar** aparece apenas no que não chegou, e **Enviar teste** no topo; a API continua devolvendo os códigos e aceitando reenviar qualquer entrega. A lista de webhooks mostra a última entrega e a situação: **Falhando** quando as últimas tentativas não chegaram, **Ativo** ou **Desligado** ([#1489](https://github.com/alaorneto/skeleton/issues/1489)). O nome do evento vem de `EventType.label` ([declarar um tipo](events.md#declarar-um-tipo)); sem ele, aparece o código.

As mesmas restrições de acesso se aplicam: somente quem possui `integrations.manage` acessa essas rotas, e entregas de outra organização ou de outro endpoint respondem 404. O trecho salvo da resposta contém apenas texto imprimível (caracteres de controle viram `�`) e é sempre exibido escapado no HTML.

- **Reenvio.** Cria uma **nova entrega** para o mesmo evento, mantendo corpo e `event_id`, vinculada à original via `resend_of` (que aponta sempre para a primeira entrega do evento). A entrega original, suas tentativas e seu resultado permanecem inalterados. A nova entrega passa por todas as validações normais, incluindo a leitura do registro pelo principal. Tanto o reenvio quanto o teste exigem a revisão atual do **endpoint**: `If-Match` na API (428 sem o cabeçalho, 412 se alterada) ou o campo `revision` no formulário HTML. Endpoints desativados recusam ambas as operações (400 `endpoint_disabled`).
- **Teste (`webhook.ping`).** Utiliza o mesmo formato de corpo, assinatura e cabeçalhos, com `type: "webhook.ping"`, `data: {}` e sem registro associado, dispensando verificação de leitura.
- **Retenção.** O job periódico `webhooks.retention` (a cada 6 horas, por organização) é o único caminho que remove entregas. Em cada execução, primeiro encerra entregas abandonadas (abertas sem atualização há 48 h), que permanecem visíveis no log até uma rodada posterior. Em seguida, remove entregas em estado final (`succeeded`, `failed`, `unauthorized`, `skipped`) criadas há mais de `SKELETON_WEBHOOK_RETENTION_DAYS` dias (30 por padrão). Entregas com retentativa agendada permanecem na tabela, e a entrega original de um reenvio ainda vivo só é removida após o reenvio expirar.

## Webhooks recebidos por apps

Um provedor (mensageria, pagamento, prefeitura) avisa uma app por HTTPS ([#1203](https://github.com/alaorneto/skeleton/issues/1203)). A app declara o webhook em `runtime.inbound_webhooks` (`{"code": "status", "label": "Status de mensagens"}`) e, em `ready()`, registra o verificador e o job que processa cada entrega:

```python
from skeleton.service_api.inbound_webhooks import register_inbound_webhook

register_inbound_webhook("acme_messages.status", StatusVerifier(), "acme_messages.process_status")
```

O job é da própria app (`owner_app`), `run_as="system"`, transacional e de payload `{"delivery_id": "uuid"}`; `skeleton.E067` recusa na partida um webhook declarado sem registro, registrado sem declaração ou ligado a um job que não cumpre isso.

### Rota

`POST /hooks/<org>/<app_label>/<código>/` fica fora de `/o/` e de `/api/`: o remetente é um provedor, não uma pessoa, então não há sessão nem token CSRF, e a organização vem do caminho. A rota também atende no endereço próprio da organização. Em ordem:

1. Webhook não declarado pela app, ou app não registrada: **404**.
2. Corpo acima do limite do webhook (pelo `Content-Length` e pelo corpo lido): **413**. O padrão é 256 KB; a app que recebe documentos pede mais com `max_body_bytes`, até 10 MiB, em `register_inbound_webhook` (desde 0.41.0, [#1495](https://github.com/alaorneto/skeleton/issues/1495)).
3. Mais de `SKELETON_INBOUND_WEBHOOK_RATE_PER_MINUTE` chamadas por minuto (padrão 120) para o webhook da organização ou do mesmo endereço de origem: **429**.
4. Em `system_context(reason="inbound_webhook:received", organization_id=<do caminho>)`: organização inexistente ou inativa, ou app desativada nela: **404**.
5. `verifier.verify(request)` recebe um `InboundRequest` (organização, método, cabeçalhos em minúsculas sem `Cookie`, query, corpo e hora de recebimento), nunca a requisição Django, e devolve `InboundEvent(event_id, event_type="")`. `InboundRejected` (assinatura, carimbo de tempo ou corpo inválidos) ou um evento sem id: **401** e nada é gravado. O verificador pode ler os segredos da app (`AppSecretService().get`) e compara assinaturas com `hmac.compare_digest`. Quando o provedor assina com um segredo da plataforma, comum a todas as organizações (o *app secret* de um app da Meta no modelo de provedor de tecnologia), a app o declara com `"scope": "instance"` e o operador da plataforma o grava na página da app em Plataforma ([segredos da instância](extending.md#integrações-externas-das-apps), desde 0.23.0); o verificador o lê do mesmo jeito.
6. Evento já recebido (mesma organização, app, código e id do provedor): **200** `{"received": true, "duplicate": true}`, sem novo job.
7. Grava `InboundDelivery` com o corpo em base64 cifrado por `APP_SECRET_ENCRYPTION_KEYS` e o SHA-256 dele, enfileira o job da app com a chave de idempotência `inbound:<entrega>` e responde **200** `{"received": true}`.

`GET` na mesma rota é o desafio de confirmação da URL (como o `hub.challenge` da Meta): `verifier.challenge(request)` devolve o texto da resposta (até 4 KB, `text/plain`) ou `None`, que responde **404**; sem o método, também 404. Outros métodos: 405.

### Processar a entrega

O job roda em `system_context` da organização da rota e lê a entrega pelo serviço, que só a devolve à app dona:

```python
from skeleton.service_api.inbound_webhooks import InboundWebhookService


def process_status(*, delivery_id):
    delivery = InboundWebhookService().delivery(actor=None, delivery_id=delivery_id)
    if delivery.body_purged:
        return  # Passou do prazo curto de retenção do corpo.
    data = delivery.json()  # Também content(), text(), event_id, event_type, content_type, received_at.
```

Uma falha do job o repete com backoff; o provedor não é chamado de novo. A idempotência pelo id do provedor vale enquanto a linha existir.

### Retenção

O job periódico `integrations.inbound_retention` (de hora em hora, por organização) apaga o corpo cifrado depois de `SKELETON_INBOUND_WEBHOOK_BODY_HOURS` (padrão 72) e remove a linha depois de `SKELETON_INBOUND_WEBHOOK_RETENTION_DAYS` (padrão 30). Nenhum log leva corpo, cabeçalho ou segredo: uma recusa registra só `inbound_webhook.rejected` com a app, o código do webhook e o motivo curto do verificador.
