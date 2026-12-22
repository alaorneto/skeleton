# Portal: pessoas externas

O portal é a superfície dedicada a **pessoas externas** — como clientes, pacientes ou fornecedores que não são membros da organização — para acessar somente o que uma app da organização libera para elas, sem nenhum poder de membro e sem ocupar assento. Este documento detalha o vínculo, os convites e as regras para as apps; o contrato de contextos e as negações estão em [controle de acesso](access-control.md#acesso-externo-portal).

## Vínculo e política

- A pessoa externa utiliza um `User` comum, autenticado pelo allauth. A condição de "externa" pertence ao vínculo **`ExternalAccess`** (organização, pessoa, app que a admitiu e status ativo), completamente separado de `Membership`. A mesma pessoa pode ser membro em uma organização e externa em outra — ou acumular ambos na mesma organização, caso em que o portal reconhece apenas o vínculo externo.
- **`ExternalAccessPolicy`** controla se o portal está ativo na organização (desligado quando não há registro) e define a validade dos convites (padrão de 72 horas, configurável entre 1 e 720 horas). **`ExternalSignupPolicy`**, uma por app, abre a [inscrição](#inscrição-pelo-portal-1423) daquela app (desligada quando não há registro). O administrador gerencia a política, os acessos e os convites pendentes em **Pessoas externas** (`/o/<org>/admin/external/`, no menu "…" de **Pessoas › Membros**), exigindo a capacidade `external.manage`.
- A métrica de plano `external_people` contabiliza os acessos externos ativos e é verificada no momento do aceite; a métrica `members` nunca inclui pessoas externas ([cobrança](billing.md)).

## Convite e aceite (#532)

O acesso ao portal ocorre por convite, por email ou, quando a app declara um canal, por telefone ([abaixo](#convite-por-telefone-1422)), ou pela [inscrição](#inscrição-pelo-portal-1423) que a organização abre para uma app que reconhece a pessoa.

1. **Emitir.** A app chama `ExternalAccessService().invite(actor=..., email=..., app_label=..., subject_ref=..., idempotency_key=...)` após autorizar sua própria ação (informando seu `app_label`, com a app ativa), ou um membro com `external.manage` emite o convite diretamente. `subject_ref` é um UUID opaco escolhido pela app para representar seu registro (por exemplo, o cliente). Qualquer convite aberto anterior para o mesmo par `(app_label, subject_ref)` é revogado; repetir a mesma `idempotency_key` devolve o convite existente sem reenviar email. Se o portal estiver desligado, a chamada retorna `Conflict("external_disabled")`.
2. **Token.** O banco armazena apenas o resumo SHA-256 (`token_digest`). O token em claro aparece uma única vez, no link enviado por email (`/portal/invite/<org>/<token>/`). `token_digest` é sensível e redigido na auditoria; `email` é tratado como dado pessoal (`[REDACTED]` na auditoria).
3. **Aceitar.** A pessoa abre o link, entra ou cria uma conta com o endereço convidado e confirma o email — o **email verificado** da conta precisa coincidir exatamente com o convidado. No aceite, sob `system_context(reason="external:validated")`, o núcleo cria ou reativa o `ExternalAccess`, marca o convite como aceito e invoca, **na mesma transação**, o manipulador registrado pela app. Se o manipulador falhar, toda a transação é desfeita e o convite permanece válido.
4. **Recusas neutras.** Token desconhecido, expirado, já usado, revogado, de outra organização, ou conta com email diferente ou não verificado exibem a mesma página neutra (o texto dela cita os motivos possíveis, nunca qual foi). As tentativas de aceite sofrem limite de taxa por pessoa e por IP; atingir o limite do plano recusa o aceite e mantém o convite intacto.
5. **Revogar.** `revoke(access_id=..., expected_revision=...)` desativa o acesso: o portal fecha já na requisição seguinte e nenhum dado é apagado. `revoke_invitation` e `resend_invitation` (que gera um novo token para o mesmo endereço e registro) exigem CAS.

A app declara seu manipulador de admissão no `ready()`:

```python
from skeleton.service_api.external import register_external_admission


def link_customer(access_id, user_id, subject_ref):
    PortalLink.objects.create(access_id=access_id, customer_id=subject_ref)


register_external_admission("acme_customers", link_customer)
```

### O convite como permissão de criar a conta (#1490)

Com o cadastro público fechado, quem recebe um convite por **email** do portal ainda consegue criar a conta: aberto por uma pessoa sem sessão, o link válido permite o cadastro daquele endereço, e só dele.

- **O que fica na sessão.** Só os UUIDs da organização e do convite e o resumo do token (`skeleton.tenancy.external.remember_invitation`), nunca o token nem o email. O convite é validado de novo a cada uso (`pending_invitation`): vencido, usado, revogado, substituído, de organização inativa ou com o portal desligado, a referência é descartada e o cadastro volta a ficar fechado.
- **O endereço.** Vem do convite; o que a pessoa digitar ou enviar no campo é ignorado. Ele conta como **verificado** porque o token só sai na mensagem enviada a ele: nenhuma API, tela ou log o mostra a quem convidou.
- **Uma vez só.** A conta, o `ExternalAccess`, o convite aceito e o manipulador da app são a mesma transação. A referência sai da sessão, e quem criou a conta cai no portal. Se o convite terminar no meio do caminho, nada é criado; se o plano estiver no limite, a conta fica, o convite continua aberto e um aviso explica.
- **Sem revelar contas.** A página do convite é a mesma com ou sem conta para o endereço. Se já houver, o cadastro responde como o do allauth ("Confira seu e-mail"), sem entrar na conta nem tocar nela, e a mensagem vai só para o dono do endereço.
- **O que não abre o cadastro.** Um convite por **telefone** (prova um número, não um email), o cadastro social e a [inscrição](#inscrição-pelo-portal-1423). Com o cadastro público fechado, essas pessoas precisam já ter conta. O último link aberto vale: um convite de membro e um do portal nunca ficam pendentes juntos na sessão.

### Convite por telefone (#1422)

Para quem não usa email, a app convida pelo número: `invite(actor=..., phone="+5511912345678", app_label=..., subject_ref=..., idempotency_key=...)`, com **um** dos dois, `email` ou `phone`. O número vai em E.164 (`+`, o código do país e até 15 dígitos, sem espaços nem traços) e é dado pessoal como o email: `[REDACTED]` na auditoria, nunca em log, evento, erro ou URL.

O núcleo não fala com provedor de mensagens: a app que convida declara no `ready()` o canal que entrega o link e o código, e recebe uma `ExternalPhoneMessage` depois do commit, com valores prontos.

```python
from skeleton.service_api.external import register_external_phone_channel


def send_portal_message(message):
    # message.kind: "invitation" (message.url é o link) ou "code" (message.code é o código).
    # message.text já traz o texto em português, com o link ou o código.
    WhatsAppOutbox.deliver_now(to=message.phone, text=message.text)


register_external_phone_channel("acme_customers", send_portal_message)
```

- **O canal.** Roda depois do commit, no contexto de sistema da organização do convite e numa transação própria, como um job: a app chama os próprios serviços com `actor=None` para chegar à configuração do provedor e medir o consumo. Entregue a mensagem ao provedor e nunca registre, guarde nem publique o número, o link ou o código. Uma exceção do canal é registrada como `external.phone_delivery_failed`, só com o `sysid` do convite e o tipo da mensagem, e a pessoa pode pedir outro código. Sem canal declarado, o convite por telefone responde `InvalidInput`. Nos testes, `skeleton.testing.external.phone_channel_double(app_label)` toma o lugar do canal e guarda as mensagens.
- **O aceite.** A pessoa abre o link, entra ou cria a conta pelo allauth e pede o código na própria página do convite, que mostra só os quatro últimos dígitos do número. O código tem 6 dígitos, vale por 10 minutos, serve só à conta que o pediu e é guardado apenas como resumo (`code_digest`, um HMAC da instância ligado ao convite, sensível e redigido na auditoria); pedir outro anula o anterior. O código vai só no corpo do `POST`. Com o código certo, o núcleo admite a pessoa como no convite por email (o mesmo manipulador da app, na mesma transação) e grava o número como o **telefone verificado** da conta (`UserProfile.phone`, com `phone_verified_at`).
- **Limites e recusas.** Cinco códigos errados anulam o código; o pedido de código é limitado a 5 por hora por número, por conta e por IP; a confirmação, a 20 por hora por número, por conta e por IP. Código errado, vencido, reusado, de outra conta ou de outro convite e limite atingido não aceitam o convite. A partir do #1490, um código recusado volta ao formulário com **uma** mensagem para todos os motivos (errado, mal formado, vencido, já usado, anulado por excesso de tentativas, pedido por outra conta ou nunca pedido), sem dizer qual foi nem quantas tentativas restam; convite desconhecido, vencido, usado ou revogado, portal desligado e limite por hora atingido continuam na página neutra. O formulário volta com status 200 de propósito: o middleware desfaz a transação de toda resposta a partir de 400, e a tentativa contada iria junto. Um convite por telefone nunca é aceito pelo caminho do email, nem um convite por email pelo código.
- **Fora do escopo.** O telefone não é forma de entrar: a autenticação continua a do allauth, e SMS ou WhatsApp não são segundo fator.

## Inscrição pelo portal (#1423)

Uma app pode deixar entrar sem convite quem ela já conhece: a pessoa cria a conta, confirma o email, informa os dados que a app pede (data de nascimento e CPF, por exemplo) e só é admitida se a app a reconhecer. A app declara, no `ready()`, o formulário e o reconhecedor:

```python
from django import forms

from skeleton.service_api.external import register_external_signup


class PatientSignupForm(forms.Form):
    birth_date = forms.DateField(label="Data de nascimento")
    document = forms.CharField(label="CPF", max_length=11)


def recognize_patient(*, user_id, email, data):
    # Roda no system_context da organização, na transação da admissão.
    patient = Patient.objects.filter(email=email, birth_date=data["birth_date"], document=data["document"]).first()
    return patient.sysid if patient else None


register_external_signup("acme_patients", form=PatientSignupForm, recognizer=recognize_patient)
```

- **A política.** Desligada por padrão, por organização e por app. O administrador a liga em **Pessoas externas** (seção "Inscrição pelo portal", que lista pelo nome os aplicativos que declaram inscrição) ou pelo serviço (`configure_signup`). A página só existe com o portal ligado, a inscrição da app ligada e a app ativa na organização: em qualquer outro caso, `GET` e `POST` respondem 404.
- **A página.** `/portal/signup/<org>/<app_label>/`, também no host da organização. Sem sessão, oferece entrar (e criar conta, quando o cadastro está aberto) e volta à página; com o email da conta ainda não confirmado, pede a confirmação antes de mostrar o formulário. O formulário é o da app, enviado só por `POST`; um campo malformado volta com o erro do campo e não chega ao reconhecedor.
- **O reconhecedor.** Recebe a conta (`user_id`), o email verificado dela e os dados limpos do formulário (`data`), e devolve o `subject_ref` de um registro da app ou `None`. O núcleo cria o `ExternalAccess`, grava uma linha `ExternalSignup` (quem, qual app, qual registro, qual acesso) e chama o [manipulador de admissão](#convite-e-aceite-532) da app com o `subject_ref`, tudo em `system_context(reason="external:signup")` e na mesma transação: uma falha desfaz tudo. Reconheça só pelo que a pessoa prova (o email verificado, por exemplo) somado ao que ela informa: dados que qualquer um pode saber, sozinhos, entregam o registro a quem os souber. A inscrição nunca cria registro da app nem admite sem o reconhecimento.
- **A resposta neutra.** Não reconhecido, conta já admitida na organização (com acesso ativo ou revogado: só um convite reabre um acesso revogado), registro já ligado a um acesso ativo de outra pessoa e limite de plano (`external_people`) dão a mesma página, "Inscrição não concluída", com 400. Uma conta já admitida nem chega ao reconhecedor.
- **Limites.** Por hora: 5 tentativas por pessoa, 20 por IP e 200 por organização, contadas antes do reconhecedor; além deles, a mesma página com 429. O limite da organização protege o cadastro da app de varredura distribuída, ao custo de poder fechar a inscrição por uma hora sob ataque.
- **O que fica.** Os dados informados vão só para o reconhecedor: nunca para o banco, o log, a auditoria ou a URL. A auditoria registra a criação do acesso e da linha `ExternalSignup` (com `source=system:external:signup`); o log de segurança, o evento `external.signup` com o resultado e o `sysid` do acesso. `access_for` encontra o acesso tanto por convite aceito quanto por inscrição.
- **Testes.** `skeleton.testing.external.external_signup(organization, app_label, form=..., recognizer=...)` declara a inscrição e a liga na organização durante o bloco.

## Serviço

Métodos de `ExternalAccessService` ([API de serviços](service-api.md#catálogo-do-núcleo)):

| Método | Autorização | Erros |
|---|---|---|
| `invite(*, actor, email=None, app_label, subject_ref, idempotency_key, phone=None) -> ExternalInvitationInfo` | `external.manage` ou a própria app; um de `email` e `phone` (desde 0.35.0) | `Forbidden`; `Conflict("external_disabled")`; `Unavailable`; `InvalidInput` (inclusive os dois contatos ou nenhum, telefone fora do E.164 ou sem canal da app) |
| `revoke_invitation(*, actor, invitation_id, expected_revision)`, `resend_invitation(...) -> ExternalInvitationInfo` | `external.manage` ou a app do convite | `NotFound`; `Forbidden`; `Conflict("stale_revision")`; `InvalidInput` |
| `accesses(*, actor, app_label=None, cursor=None, page_size=25) -> Page[ExternalAccessInfo]`, `invitations(*, actor)` | `external.manage` | `Forbidden` |
| `access_for(*, actor, app_label, subject_ref) -> ExternalAccessInfo \| None` | `external.manage` ou a própria app | `Forbidden`; `InvalidInput` |
| `revoke(*, actor, access_id, expected_revision) -> ExternalAccessInfo` | `external.manage` ou a app que admitiu a pessoa | `NotFound`; `Forbidden`; `Conflict("stale_revision")` |
| `me(*, actor) -> ExternalAccessInfo` | apenas no portal (`allow_external=True`) | `Forbidden` fora do portal; `NotFound` |
| `portal_url(*, actor, path="") -> str` (desde 0.35.0) | o contexto de uma organização, de membro ou de sistema (`allow_system`); o endereço não abre nada sem o acesso da pessoa | `InvalidInput` para caminho com esquema, `..`, `//`, `/` inicial ou consulta; `Unavailable` sem endereço público |
| `signup_policy(*, actor, app_label) -> ExternalSignupPolicyInfo`, `configure_signup(*, actor, app_label, enabled, expected_revision) -> ExternalSignupPolicyInfo` (desde 0.35.0) | `external.manage`; a app declarou inscrição e está ativa na organização | `Forbidden`; `Conflict("stale_revision")`; `InvalidInput` |

`ExternalAccessInfo` expõe `sysid`, `user_id`, `display_name`, `app_label`, `is_active` e `revision`. `ExternalInvitationInfo` expõe `sysid`, `email`, `app_label`, `subject_ref`, `expires_at`, `accepted`, `revision` e `phone` (vazio num convite por email; `email` fica vazio num convite por telefone). `ExternalSignupPolicyInfo` expõe `app_label`, `enabled` e `revision` (0 sem linha). `register_external_admission`, `register_external_phone_channel`, `register_external_signup` e `register_portal_card` são funções de registro, não métodos de serviço.

`portal_url` (#1448) dá à app o endereço absoluto do portal da organização, com o caminho de uma página dele (`portal_url(actor=None, path="apps/<app>/")`), para o aviso que ela manda por outro canal que não o e-mail do núcleo, de um job ou de um consumidor: o endereço próprio da organização quando ela tem um, senão o `SKELETON_PUBLIC_URL`. O texto do aviso nunca leva token, dado pessoal ou consulta no endereço.

## Superfície (#533)

| Rota | Finalidade |
|---|---|
| `/portal/` | Organizações em que a pessoa possui acesso externo ativo e portal ligado (autodescoberta, com uma transação externa somente leitura por organização); com um só portal, vai direto a ele (#1490) |
| `/portal/<org>/` | Apps ativas na organização com página de portal para abrir, com o [texto e o ícone](#cartão-da-app-no-portal-1490) que cada uma declara |
| `/portal/<org>/apps/<label>/...` | Páginas de portal da app (`runtime.portal_urls`), no namespace `<label>_portal` |
| `/api/v1/portal/<org>/apps/<label>/...` | API de portal da app (`runtime.portal_api_urls`), no namespace `<label>_portal_api`, somente por sessão |
| `/portal/invite/<org>/<token>/` | Aceite de convite para o portal (no host da organização, aceito apenas para a organização do próprio site); no convite por telefone, também o pedido e a confirmação do código, só por `POST` |
| `/portal/signup/<org>/<app_label>/` | [Inscrição](#inscrição-pelo-portal-1423) pela app, quando a organização a abriu (404 em qualquer outro caso) |
| `/portal/<org>/files/<id>/`, `/portal/<org>/documents/<id>/` | Download de um anexo ([#534](#anexos-534)) ou de um documento gerado ([#1445](#documentos-gerados-1445)), decidido pelo leitor externo da tabela |

- **Contexto.** Em `/portal/<org>/` e `/api/v1/portal/<org>/`, o middleware de tenant abre `external_context` em vez de `tenant_context`. Qualquer impedimento — ausência de acesso, membro sem acesso externo, portal desligado, outra organização ou uso de token Bearer — responde 404 (enquanto páginas redirecionam usuários anônimos para o login). A raiz `portal/` é reservada e não pode ser capturada por apps, assim como `platform/` e `admin/`.
- **Estado da cobrança.** Se a organização estiver `suspended`, o portal exibe uma página neutra de serviço indisponível (503); se estiver `restricted`, opera em modo somente leitura (`GET` funciona e métodos não seguros retornam 403).
- **Rotas da app.** Antes de chamar cada view, o núcleo exige login, contexto externo e app ativa e disponível (além de contratada, quando a cobrança está ligada); caso contrário, retorna 404. As páginas saem sem cache e com proteção CSRF, e a API envia `Cache-Control: no-store`. Rotas de portal nunca são acessíveis por `/o/<org>/` e vice-versa.
- **Decoradores.** As views da app usam `skeleton.web.views.portal_page` (login, sem cache e contexto externo, convertendo recusas dos serviços em 404) e `skeleton.api.views.PortalAPI` (somente sessão e contexto externo).
- **Layout.** Utiliza `skeleton/portal/base.html`, com a marca da organização, sem navegação de membros e sem JavaScript. O menu da conta, no cabeçalho, é um `<details>` com "Meus dados" ([privacidade](privacy.md)) e "Sair".
- **Manifesto.** Declarar `runtime.portal_urls` ou `runtime.portal_api_urls` (módulos da própria app, no manifesto v2) exige `compatibility.skeleton` com piso mínimo de `PORTAL_CORE_MINIMUM` (`0.0.0`, presente em todo núcleo publicado), garantido também pelo `package build` no artefato. O gerador de apps não inclui portal por padrão.
- **Depois do login.** Quem só tem acesso de portal (nenhum vínculo ativo e nenhum papel da plataforma, `skeleton.tenancy.external.only_external`) vai para `/portal/` em vez de "Minhas organizações", quando o login não traz um destino próprio.
- **OpenAPI.** As rotas `/api/v1/portal/` não aparecem no esquema dos membros (`/api/v1/openapi.json`); `skeleton.api.openapi.api_routes(portal=True)` lista exclusivamente as rotas de portal.

## Cartão da app no portal (#1490)

Na página da organização, o cartão da app traz o nome visível dela. A app acrescenta uma frase para a pessoa e um ícone do mapa de conceitos (`skeleton/common/icons.py`), no `ready()` (desde a 0.42.0):

```python
from django.utils.translation import gettext_lazy as _
from skeleton.service_api.external import register_portal_card

register_portal_card("acme_customers", description=_("Seus pedidos e documentos"), icon="files")
```

É só texto e nome de ícone: não concede acesso nem muda a rota. Uma app sem uma página inicial em `runtime.portal_urls` (só links que ela envia, por exemplo) não é listada.

## Anexos (#534)

Uma tabela libera anexos no portal declarando `AttachmentPolicy(max_bytes=..., types=(...), external_reader=pode_ler)`, em que `pode_ler(record, user)` verifica a ligação definida pela app (por exemplo, confirmando que o registro pertence ao cliente vinculado àquela pessoa e já foi liberado). O download ocorre em `/portal/<org>/files/<attachment_id>/`, e `FileService().external_download_url` gera o endereço ([arquivos](files.md#download-pelo-portal-534)). O portal não permite upload, remoção nem links públicos.

## Documentos gerados (#1445)

Uma tabela entrega no portal os documentos gerados dos seus registros (o PDF de uma receita, de um recibo) declarando `DocumentPolicy(..., external_reader=pode_ler)`, com a mesma regra dos anexos: `pode_ler(record, user)` confere a ligação da app com o registro alvo vivo, a cada pedido. O download ocorre em `/portal/<org>/documents/<document_id>/`, `DocumentService().external_documents` lista os disponíveis de um registro e `external_download_url` gera o endereço ([documentos](documents.md#download-pelo-portal-1445)). Só sai documento `available`; pendente, com falha, de outra organização, de tabela sem leitor, de app desligada ou recusado pelo leitor responde 404, como o que não existe. Cada entrega fica no log de segurança só com o `sysid` do documento. O portal não emite nem refaz documentos.

## Notificações (#535)

Para notificar pessoas externas, a app declara um tipo de notificação com `audience="external"` (somente email, sem alvo e com campos declarados) e chama `NotificationService().notify(..., recipients=Recipients(users=(user_id,)))`. O email leva o link do portal ([notificações](notifications.md)); não existe central de notificações dentro do portal.

## Regra para as apps

No portal, todo método de serviço de app marcado com `@service_method(..., allow_external=True)` autoriza o acesso pela **ligação da própria app** com a pessoa, nunca por `authorized_queryset` (que sempre nega em contexto externo):

```python
@service_method(read_only=True, since="X.Y.Z", allow_external=True)
def my_documents(self, *, actor) -> tuple[DocumentSummary, ...]:
    access = ExternalAccessService().me(actor=actor)  # Falha fora do contexto externo.
    customer_ids = PortalLink.objects.filter(access_id=access.sysid, is_active=True).values("customer_id")
    return tuple(summary(r) for r in Document.objects.filter(customer_id__in=customer_ids, released=True))
```

O método deve retornar apenas registros alcançados pela ligação, responder de forma idêntica para registros inexistentes ou não vinculados, nunca aceitar um identificador de cliente enviado na requisição sem validar a ligação e delegar efeitos externos a jobs. Valide cada método com `skeleton.testing.external.assert_external_contract` ([testes](testing.md#kit-do-portal)).

### Superfícies do núcleo para os recursos da própria app (#741)

Dentro de um método `allow_external=True`, após autorizar pela ligação da app, é possível acionar quatro superfícies do núcleo passando a pessoa externa como `actor`, na mesma transação da requisição: numerar sequências, publicar eventos e gerenciar projeções no calendário. Em caso de rollback, todas são desfeitas e o número é devolvido.

| Superfície | O que o portal pode fazer | Regra |
|---|---|---|
| `SequenceService().next_number` | Numerar usando uma sequência da app | A sequência deve ter `owner_app` igual à app chamadora ([sequências](sequences.md)) |
| `EventService().publish` | Publicar um tipo de evento da app | O tipo deve ter `owner_app` igual à app chamadora; basta o registro existir na organização (já autorizado pela ligação; `authorized_queryset` continua negando); o evento registra a pessoa como ator e `source="http:portal"` ([eventos](events.md)) |
| `CalendarService().put_managed_event`, `remove_managed_event`, `managed_event` | Criar, mover, remover e ler o evento gerenciado da app | `source_app` deve ser a app chamadora em um calendário compartilhado e gerenciado por ela (`source_app` do calendário); o organizador é o dono do calendário; participantes não mudam (`attendee_user_ids` vazio); eventos de uma chave situados em calendários não gerenciados pela app não podem ser alterados pelo portal ([referência do calendário](../skeleton/contrib/calendar/docs/service-api.md)) |
| `PublicLinkService().issue` | Emitir um link público de um registro da app para a pessoa (desde 0.38.0, [#1457](https://github.com/alaorneto/skeleton/issues/1457)) | O escopo deve ser da app chamadora (`runtime.public_links`, com handler) e a tabela, dela; basta o registro existir na organização (já autorizado pela ligação); o link abre como qualquer outro, e o endereço só existe na resposta. `revoke` e `attach_document` seguem fechados ao portal |

A app chamadora é identificada automaticamente pela cadeia de chamadas da API de serviços — nunca por argumento: o método invocador precisa ser `allow_external=True`, pertencer à app dona e ter seu módulo verificado como no `system_context`. Fora dessa cadeia, o portal continua fechado:

- views de portal, testes ou métodos do núcleo que chamem essas superfícies diretamente recebem `Forbidden("external_not_allowed")`;
- sequências, tipos de evento ou calendários de outra app retornam `Forbidden` (e calendários não gerenciados pela app retornam `NotFound`);
- o contexto externo não se converte em `system_context`, não ganha leitura genérica de registros nem enfileira jobs com `run_as="actor"`; para membros, nada muda.

A auditoria do contador da sequência e do evento de calendário, assim como o próprio `DomainEvent`, registram a pessoa externa como ator e `source="http:portal"`.

## Privacidade e ciclo de vida (#536)

A exportação de dados pessoais lista os acessos externos (organização, app, situação e datas), enquanto a eliminação da identidade os desativa e os preserva como histórico — exigindo novo aceite em eventual convite futuro. Desativar a pessoa, o acesso ou a organização, ou desligar o portal, encerra o acesso ao portal já na requisição seguinte ([privacidade](privacy.md)).

## O que não existe

- **Inscrição sem reconhecimento:** a inscrição só admite quem a app reconhece, e nunca cria registro da app.
- **Token Bearer para pessoa externa:** o portal funciona somente por sessão; tokens nunca abrem `external_context`.
- **Upload, remoção ou restauração de anexos pelo portal**, assim como links assinados de arquivo, a revogação de link público e o anexo de documento a ele, e **emissão de documentos pelo portal**.
- **Central de notificações no portal:** avisos a pessoas externas seguem apenas por email.
- **Gateway genérico de registros no portal** e qualquer privilégio de membro, mesmo para quem também seja membro da organização.
- **MFA obrigatória por organização para pessoas externas:** prevalece a preferência individual da pessoa.
