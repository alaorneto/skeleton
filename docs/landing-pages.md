# Landing pages

Uma **landing page** é uma página pronta, com HTML, CSS e JavaScript próprios, que a instância ou uma organização mostra a quem ainda não entrou. Este guia cobre o formato, a autoria, a publicação e por que ela é segura no mesmo endereço em que as pessoas entram ([#1475](https://github.com/alaorneto/skeleton/issues/1475)).

Para uma página simples, sem código, use os [blocos](ui-design.md#páginas-em-blocos). Eles também servem de reserva: se a landing page escolhida deixar de existir, a página volta aos blocos.

## Como funciona

1. **De onde vem.** Uma app traz a landing page no próprio pacote (`runtime.landing_pages`), ou o administrador da plataforma envia um `.zip` em **Aparência › Landing pages** (`/platform/appearance/landings/`). Uma organização nunca envia: ela escolhe entre as oferecidas para organizações. A página executa JavaScript num endereço da instância, então quem a escreve é quem responde pela instância.
2. **Quem escolhe.** Em **Modelo da página**, no editor da [página inicial pública](appearance.md#página-inicial-pública) ou da [página pública da organização](organization-sites.md#página-pública). O documento da página guarda só a chave do modelo e os valores dos campos declarados: `"landing": {"key": "app:<label>:<slug>" ou "package:<id>", "values": {…}}`.
3. **Quem vê.** Visitantes sem login, em `/`. Quem já entrou continua no sistema.
4. **O que ela mostra.** O HTML do pacote com os marcadores trocados pelos valores: os campos que o administrador preencheu e os nomes do núcleo (nome do produto, endereço do login e os pacotes do cadastro com o preço atual).

## Isolamento

Quem visita a página pode ter uma sessão aberta no mesmo endereço. A segurança vem da política da resposta, não da confiança no pacote:

| Proteção | Efeito |
|---|---|
| `sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox`, sem `allow-same-origin` | O documento tem origem opaca: o JavaScript não lê cookies, `localStorage` nem outra página do sistema |
| `connect-src 'none'`, `form-action 'none'`, sem `allow-forms` | O JavaScript não chama a API nem envia formulário |
| `default-src 'none'`; script, estilo, imagem e fonte só do próprio endereço | Nada vem de fora: sem CDN, rastreador nem fonte externa |
| `frame-ancestors 'none'`, `base-uri 'none'` | A página não é embutida nem troca a base dos links |

Os links funcionam normalmente, porque navegar não depende da origem do documento: **Entrar** e **Contratar** levam a páginas do sistema, com a sessão da pessoa. Senha, cartão e cadastro ficam sempre nas páginas do núcleo.

A consequência para quem escreve: `localStorage`, `sessionStorage`, `document.cookie`, `fetch` e formulários não funcionam. Use links e `<details>`, e trate o JavaScript como melhoria: a página precisa estar completa sem ele.

Os arquivos saem em `/brand/landing/<conteúdo>/<caminho>`, em que `<conteúdo>` vem do digest do pacote. Uma versão nova é outro endereço, por isso o navegador guarda cada arquivo para sempre. Só saem os arquivos listados numa landing page existente; `landing.json`, `index.html`, `README.md` e licenças respondem 404. As fontes são pedidas com CORS por um documento sem origem, daí o `Access-Control-Allow-Origin: *` nesses arquivos, que já são públicos.

## Formato

```text
aurora/
  landing.json        identidade, compatibilidade e campos
  index.html          a página
  css/ js/ img/ fonts/   arquivos citados por caminho relativo
  README.md           opcional, não é servido
  LICENSES/*.txt      opcional, não é servido
```

São aceitos CSS, JS (`.js`, `.mjs`), PNG, JPEG, WebP, GIF, SVG simples e WOFF2, com nomes em letras minúsculas, números, ponto, hífen e sublinhado. Limites: `.zip` de 12 MiB, 16 MiB descompactado, 120 arquivos, `index.html` de 128 KiB, 512 KiB por arquivo de CSS ou JS e 2 MiB por imagem.

```json
{
  "format": 1,
  "id": "org.example.landing.aurora",
  "version": "1.0.0",
  "name": "Aurora",
  "description": "Apresentação do produto com recursos e os planos do cadastro.",
  "compatibility": {"skeleton": ">=0.40.0"},
  "scopes": ["platform", "organization"],
  "fields": [
    {"name": "headline", "kind": "line", "label": "Título", "max_length": 80, "default": "O dia da sua equipe em um só lugar"},
    {"name": "highlight", "kind": "package", "label": "Pacote em destaque", "help": "Leva o botão principal ao cadastro."},
    {"name": "phone", "kind": "phone", "label": "Telefone"}
  ]
}
```

- **`scopes`:** `platform` (página inicial da instância), `organization` (página pública das organizações) ou os dois.
- **`fields`:** até 40 campos que o administrador preenche sem código. `kind` é `line`, `text`, `url`, `email`, `phone`, `bool` ou `package`. `default` vale até alguém mudar o campo.
- **`publisher`:** opcional, na mesma regra do `id`.

### O que o HTML aceita

O `index.html` precisa de `<!doctype html>`, `<html lang>`, `<head>`, `<title>` e `<body>`. São recusados script escrito na página e atributos `on…` (ponha o código num `.js`), `<iframe>`, `<object>`, `<embed>`, `<base>`, `<form>`, campo de senha, `http-equiv` e qualquer arquivo de fora. SVG escrito dentro do HTML e atributo `style` são aceitos. Um link começa com `#`, `/`, `https://`, `mailto:`, `tel:`, `sms:` ou um marcador de endereço. O erro diz o arquivo e a linha.

### Marcadores

| Forma | Efeito |
|---|---|
| `{{ nome }}` | O valor, sempre escapado |
| `{{#nome}}…{{/nome}}` | Mostra o trecho se o valor não estiver vazio; numa lista, repete o trecho por item; num pacote, os nomes de dentro são os do pacote |
| `{{^nome}}…{{/nome}}` | Mostra o trecho se o valor estiver vazio |

Um marcador vale em texto ou num atributo entre aspas, nunca em `<script>`, `<style>` ou no nome de uma tag. Só um campo `url` ou um endereço do núcleo pode começar um `href`. É uma linguagem fechada, sem expressões, filtros nem inclusão: a página é compilada na instalação, e um nome que não existe é recusado ali, não descoberto por quem visita.

**Nomes do núcleo:** `product_name`, `organization_name`, `site_name` (a organização ou o produto), `year`, `site_url`, `login_url`, `logo_url`, `logo_dark_url`, `signup` (o cadastro está aberto), `signup_url`, `packages` e `addons`.

**De cada pacote** (em `packages`, `addons` e nos campos `package`): `code`, `name`, `description`, `price`, `price_symbol`, `price_amount`, `free`, `members`, `storage`, `is_default`, `signup_url` e `apps`, uma lista com `app_name`.

Um campo `phone` também oferece `<campo>_digits`, para `tel:`. Um campo `package` oferece `<campo>_code`, o código digitado, mesmo que o pacote não esteja à venda.

## Levar à contratação

Os preços vêm do catálogo da instância, com até 30 segundos de atraso, e nunca são digitados na página. A lista só traz pacotes marcados **Oferecido no cadastro**; com o cadastro fechado, ou na página de uma organização, `signup` é falso e as listas ficam vazias. Escreva o que mostrar nesse caso:

```html
{{#highlight}}
<a href="{{ signup_url }}">Contratar {{ name }}{{#price}} por {{ price }} ao mês{{/price}}</a>
{{/highlight}}
{{^highlight}}<a href="{{ login_url }}">Entrar</a>{{/highlight}}
```

O endereço de contratação é `/organizations/new/start/?bundle=<código>&addons=<código>` ([#1474](https://github.com/alaorneto/skeleton/issues/1474)):

1. o servidor confere os códigos contra o que está oferecido agora e descarta os outros;
2. guarda os que valem na sessão, sem preço;
3. leva ao cadastro de conta (com `SKELETON_PUBLIC_SIGNUP`) ou ao login, com volta para `/organizations/new/`;
4. o [cadastro da organização](product-instances.md#7-cadastro-do-cliente) abre com o pacote e os add-ons marcados, e calcula o preço de novo.

Se a confirmação do e-mail terminar em `/`, a primeira visita leva ao cadastro que ficou pendente. Para sugerir um add-on junto, acrescente o código: `href="{{ signup_url }}&addons={{ extra_code }}"`, em que `extra` é um campo `package`. O link só marca o formulário: abrir o endereço não cria nada.

## Conferir e montar

```sh
python manage.py appearance landing-check examples/landings/aurora
python manage.py appearance landing-build examples/landings/aurora --output aurora-1.0.0.zip
python manage.py appearance landing-install aurora-1.0.0.zip
```

`landing-check` e `landing-build` aplicam as regras da instalação sem abrir o banco. `landing-install` serve à automação de deploy: é idempotente e não publica a página. O exemplo completo é `examples/landings/aurora/`.

Uma versão maior com o mesmo `id` atualiza a landing page, e as páginas que a usam mudam em até 5 segundos. A mesma versão com outro conteúdo e uma versão menor são recusadas. Uma landing page em uso não pode ser removida.

## Trazer junto de uma app

1. Ponha o diretório dentro da app, fora de `migrations/`, `templates/`, `static/`, `docs/` e `wheels/`, por exemplo em `landings/aurora/`.
2. Use no `landing.json` o `id` `<app_id>.landing.<slug>`.
3. Declare-a no manifesto, com piso do núcleo em 0.40.0 (`LANDING_PAGES_CORE_MINIMUM`):

   ```json
   "runtime": {"landing_pages": [{"slug": "aurora", "path": "landings/aurora"}]}
   ```

4. Na suíte da app, chame `skeleton.testing.appearance.assert_app_landing_pages_valid("acme_vendas")`.
5. Teste também o que a página mostra em cada situação. `render_app_landing_page` a desenha com o mesmo código do site, sem banco, e com os pacotes que o teste informar:

   ```python
   from skeleton.testing.appearance import landing_offer, render_app_landing_page

   basico = landing_offer("basico", "Básico", amount=9900, members=5)  # Centavos; sem amount, sem preço.
   html = render_app_landing_page("acme_vendas", "aurora", values={"highlight": "basico"}, offers=[basico])
   assert "/organizations/new/start/?bundle=basico" in html
   fechado = render_app_landing_page("acme_vendas", "aurora", signup=False)
   assert "/organizations/new/" not in fechado
   ```

   Importe só o kit: `skeleton.appearance` e `skeleton.common.landing_template` não são superfície para apps (`W019`).

Cada app traz até 4. `package build` recusa uma landing page inválida, `package doctor` a aponta (`landing_page_invalid`) e, na carga, [`skeleton.E078`](checks.md) avisa e ela fica fora da lista. A landing page existe enquanto a app estiver instalada: instalar a app não publica nada, e desinstalar devolve a página aos blocos.

## Onde fica cada parte

| Parte | Arquivo |
|---|---|
| Marcadores | `skeleton/common/landing_template.py` |
| Leitura e validação do pacote | `skeleton/appearance/landing_format.py` |
| Lista, valores e arquivos | `skeleton/appearance/landings.py` |
| Envio e remoção (`sk_appearance.landingpackage`) | `skeleton/appearance/landing_packages.py` |
| Resposta e política | `skeleton/web/landing.py` |
| Escolha entre landing page, blocos e login | `skeleton/web/public_page.py` |
| Pacotes oferecidos | `skeleton/tenancy/signup_offers.py` |
