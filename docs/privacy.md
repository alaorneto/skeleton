# Privacidade: direitos do titular

O núcleo atende os direitos da pessoa sobre os dados que ele mesmo guarda: a identidade global, o perfil, os tokens e, em cada organização, o vínculo, as notificações e os anexos enviados. Os registros de negócio pertencem a cada organização, que é a controladora deles, e ficam fora daqui.

A consulta opcional de versão nova ao GitHub (`SKELETON_UPDATE_REPOSITORY`, #502) não envia dado pessoal nem identificação da instalação: só o pedido do release mais recente, com `User-Agent: django-skeleton`; o GitHub vê o endereço IP do servidor, por isso ela é desligada por padrão.

## Endereço próprio da organização

Ligar o endereço próprio (`/o/<org>/settings/`, seção "Endereço próprio", [#480](https://github.com/alaorneto/skeleton/issues/480)) torna públicos, para qualquer pessoa que abra `<slug>.<domínio base>`, mesmo sem login: o nome de exibição, a cor da marca, o logo, o ícone e o idioma padrão da organização. A tela avisa disso antes da ativação. Esses valores são copiados para o índice global `OrganizationSite`, que guarda só eles e só enquanto o endereço está ligado; desligar esvazia a cópia. Nenhum dado pessoal nem dado de negócio vai para o índice. O logo publicado é servido sem login em `/site/logo/` do host da organização ([arquivos](files.md#armazenamento-privado)). A exportação dos próprios dados é sempre completa, com todas as organizações da pessoa, mesmo pedida no endereço de uma organização (#483).

Com o endereço ligado, a **página pública** que o administrador publicar ([#623](organization-sites.md#página-pública)) também fica visível sem login no endereço: são só os blocos de texto e os campos da [landing page](landing-pages.md) que ele preencheu, copiados para o índice global `OrganizationSitePage` enquanto a página estiver publicada e o endereço ligado; despublicar ou desligar esvazia a cópia. Nenhum dado de membro, de pessoa ou de registro entra na página; um e-mail ou telefone de contato num bloco fica público por decisão de quem o escreveu.

## Marca da instância

O nome do produto, o rodapé, o logo, o logo para o modo escuro, o ícone e o tema ativo da instância ([aparência](appearance.md), #591) são públicos por decisão do administrador da plataforma: aparecem no login e são servidos sem autenticação em `/brand/` ([arquivos](files.md#armazenamento-privado)), também nos endereços das organizações. É uma segunda saída de bytes do armazenamento privado sem login, limitada às três chaves da linha única `InstanceBrand`. Nenhum dado pessoal nem dado de organização entra nessa marca; os logs e os eventos de segurança das alterações não levam valores.

## Página inicial pública da plataforma

A página inicial pública (`/platform/appearance/home/`, [#622](appearance.md#página-inicial-pública)) é conteúdo escrito pelo administrador da plataforma para ser público: quem abre a raiz da plataforma sem login a vê enquanto ela estiver publicada. São só os blocos de texto e os campos da [landing page](landing-pages.md) que ele preencheu, mais os pacotes do cadastro; a página não lê nada de organização nem de pessoa, e o evento de segurança da alteração não leva o conteúdo. Um e-mail ou telefone de contato posto num bloco fica público por decisão de quem o escreveu.

O JavaScript de uma landing page roda sem acesso a cookies, à sessão nem à rede ([isolamento](landing-pages.md#isolamento)), então ela não mede nem identifica quem visita. O pacote escolhido no botão de contratar fica na sessão (só os códigos) até a organização ser criada.

## Cookie do tema

`sk_color_scheme` é um cookie funcional ([#666](https://github.com/alaorneto/skeleton/issues/666)): guarda só `light` ou `dark`, a escolha de tema da pessoa, para as telas antes do login e depois do logout no mesmo navegador. Não carrega identificador, não é lido por terceiros (`HttpOnly`, `SameSite=Lax`, `Secure` como o de sessão) e vale um ano, no mesmo domínio do cookie de sessão. "Seguir o sistema" o apaga; o logout o mantém. A fonte de verdade é o perfil ([modo escuro](ui-design.md#modo-escuro)).

## Metadados das imagens do texto formatado

Uma foto pode levar no arquivo onde e quando foi tirada e com qual aparelho. Antes de gravar uma [imagem do texto formatado](files.md#imagens-do-texto-formatado), o servidor remove esses metadados sem recodificar a imagem ([#1372](https://github.com/alaorneto/skeleton/issues/1372)): o EXIF inteiro (GPS, câmera, número de série, datas), XMP, IPTC e comentários de JPEG, os blocos de texto, data e EXIF do PNG e os blocos EXIF e XMP do WebP. Do JPEG fica só a orientação, num EXIF mínimo, e o perfil de cor fica em todos. O GIF é guardado como veio. O nome original do arquivo fica só nos metadados do anexo, nunca na chave do objeto.

Antes disso, o editor já descarta os metadados no navegador ([#1375](https://github.com/alaorneto/skeleton/issues/1375)): toda imagem com EXIF, grande ou pesada é redesenhada num canvas com a orientação aplicada e codificada de novo, e a codificação do canvas não leva EXIF, XMP nem textos. Assim a localização de uma foto de celular nem sai do aparelho. A limpeza do servidor continua valendo para tudo o que chega por outro caminho (a API, um GIF animado, uma imagem pequena sem EXIF).

## Termo da busca global

O que a pessoa digita na busca da organização pode ser um dado pessoal (o nome de alguém) e, conforme a app, um dado sensível. Por isso o termo não fica em lugar algum além da requisição que o usa ([#1245](https://github.com/alaorneto/skeleton/issues/1245)):

- **Fora da URL:** a caixa do cabeçalho e a página de busca enviam o termo por `POST` com CSRF, e os resultados são a resposta desse mesmo `POST`. O termo não aparece na barra de endereço, no histórico do navegador, em favoritos nem em link algum da página; `GET /o/<org>/search/` nunca busca. O "Ver mais resultados" de um grupo também é um `POST`.
- **Fora do `Referer`:** como a URL da página de resultados não tem o termo, o clique num resultado não o leva a outra página, do núcleo ou de uma app.
- **Fora dos logs:** o log de requisições (`http.request`) grava o padrão da rota, nunca o caminho, a query string ou o corpo. A falha de um [provedor de busca](extending.md#provedores-de-busca) é registrada (`search.provider_failed`) com o nome do provedor, a classe do erro e a pilha sanitizada, sem a mensagem; o descarte de um endereço inválido (`search.provider_discarded`), com o nome do provedor e a quantidade. Métricas e tracing não levam o termo.
- **Fora dos endereços dos resultados:** o núcleo descarta o resultado de um provedor cujo endereço não é um caminho da mesma origem ou cuja query string repete o termo, e nunca acrescenta o termo ao endereço em que a busca continua.
- **Não é guardado:** não há histórico de buscas, sugestão de termos anteriores nem tabela com o que foi procurado; os campos usam `autocomplete="off"`.

A exceção é a API REST: `GET /api/v1/o/<org>/search/?q=…` continua `GET` para integrações, e ali o termo viaja na query string. O núcleo não a registra; quem opera a instância configura o proxy para também não registrar a query string dessa rota ([API](api.md#busca-global), [deployment](deployment.md#health-email-e-operação)).

O que um provedor mostra no título e no detalhe de um resultado é dado da app, lido com a autorização dela: só aparece o que a tela aberta pelo resultado já mostra àquela pessoa, e conteúdo sensível nunca entra na busca ([o que não entra](extending.md#provedores-de-busca)). O grupo "Pessoas" do núcleo mostra nome e email dos membros apenas a quem já lê a lista de membros.

## Acessos recentes

O job diário limita cada exclusão a 500 linhas da organização (#1437). Confere o vínculo ativo por existência e numera os acessos de cada pessoa por `accessed_at` e `sysid` decrescentes. Conserva os 50 primeiros, inclusive nos empates. Antes de excluir o excedente, bloqueia as linhas e compara o instante do acesso. Uma reabertura entre a classificação e a trava faz a linha voltar à avaliação.

A indicação “Aberto por você hoje” vale apenas para o conceito e o registro abertos pela pessoa na organização atual. Se outra tela usa o mesmo UUID para um conceito diferente, ela não herda essa indicação.

Ao abrir a busca sem termo (paleta `Ctrl K` ou página de busca), a pessoa vê até os 10 registros que abriu por último na organização ([#1384](https://github.com/alaorneto/skeleton/issues/1384), [acessos recentes](extending.md#acessos-recentes)):

- **O que fica:** a tabela operacional `RecentAccess` (`sk_system.recentaccess`) guarda apenas `organization`, `user`, `concept`, `ref` (`sysid`), `accessed_at` e `cleared_at`. Nenhum rótulo, detalhe ou URL é copiado para o banco: a cada abertura da lista, a app dona redesenha os itens sob a autorização vigente da pessoa, e nada vai para log, evento ou URL.
- **Quem lê:** exclusivamente a própria pessoa, na organização do contexto (`user_id` do ator). Não existe rota nem serviço para ler os recentes de outro membro, nem para administradores, e nada cruza organizações; pessoas externas não têm acessos recentes.
- **Limpeza e retenção:** "Remover dos recentes" e "Limpar recentes" marcam `cleared_at` (com Desfazer em 8 s / `Ctrl Z`) e nunca apagam linhas por HTTP. A lista não é trilha de auditoria nem de leitura. O apagamento físico acontece apenas pelo job periódico `system.recent_access_retention` (linhas de ex-membros, linhas mais antigas que `SKELETON_RECENT_ACCESS_RETENTION_DAYS`, padrão 90 dias, e excedentes além de 50 por pessoa e organização) e pela eliminação da identidade.

## Ajuda da pessoa

A Ajuda mostra a cada pessoa os artigos das apps das organizações dela, em qualquer tela ([#1328](https://github.com/alaorneto/skeleton/issues/1328), [uma Ajuda por pessoa](extending.md#artigos-de-ajuda-e-central-de-ajuda)). Para isso, o núcleo guarda por membro e organização só o que decide quais artigos aparecem (`HelpScope`):

- **O que fica:** o `sysid` da pessoa e da organização, os rótulos das apps efetivas ali (como `skeleton_support`) e se a pessoa administra a organização. Nenhum nome, email, dado de app ou registro da organização.
- **Quem lê:** só a própria pessoa (autodescoberta por `user_id`). A página não diz de que organização veio um artigo, nem a mostra no HTML; as fontes de artigos e as ações da organização só aparecem dentro dela.
- **Quanto tempo:** a linha é apagada pelo job `system.help_scope` quando a pessoa deixa a organização, na próxima atualização (até uma hora, ou logo depois do evento de saída).
- **Busca:** o termo buscado na Ajuda segue as mesmas regras da [busca global](#termo-da-busca-global): só por `POST`, fora da URL e dos logs.

## Exportação dos próprios dados

Em `/profile/privacy/`, a pessoa baixa um ZIP com `dados.json` ([#190](https://github.com/alaorneto/skeleton/issues/190)). O arquivo traz:

- a identidade (email, nomes, criação, último login) e o perfil (nome de exibição, idioma, fuso, tema e o telefone verificado num convite do portal, com a data da confirmação);
- os metadados dos tokens de API: prefixo, nome, escopos, validade e revogação, nunca o digest;
- em cada organização em que a pessoa tem vínculo ativo, o vínculo, as notificações recebidas (tipo, datas, alvo e snapshot), os metadados dos anexos que ela enviou, os formulários de fluxo que ela enviou (`flow_submissions`: fluxo, instância, etapa, data e valores, inclusive os sensíveis, que são dela; [#422](https://github.com/alaorneto/skeleton/issues/422)) e os acessos recentes (`recent_accesses`: conceito, `sysid` e horário; [#1384](https://github.com/alaorneto/skeleton/issues/1384)).

- os acessos externos ao [portal](portal.md) (#536): organização, app que admitiu a pessoa, situação, criação e último acesso; nada sobre terceiros (os dados que uma app guarda sobre a pessoa são responsabilidade da app).

A exportação é montada na própria requisição, disparada por POST com CSRF para evitar geração por prefetch (#910). Ela é uma rota agregada que lê cada organização num contexto só de leitura, com o vínculo revalidado. O ZIP sai como anexo e com `no-store`, então não há arquivo guardado para proteger ou expirar. O download exige autenticação recente e grava o evento de segurança `privacy.export`. Nunca aparecem dados de outra pessoa, segredos ou registros de negócio.

## Eliminação da identidade

Os acessos externos ao portal (#536) são desativados pelo job de cada organização e ficam como histórico, como os vínculos; um convite posterior exige um novo aceite, que reativa a mesma linha. Ao abrir o pedido, os administradores da plataforma recebem um aviso, sem nenhum dado da pessoa ([alertas da plataforma](notifications.md#alertas-da-plataforma)).

A pessoa pede a eliminação na mesma página, `/profile/privacy/` ([#191](https://github.com/alaorneto/skeleton/issues/191)). O pedido exige autenticação recente e só cria um `ErasureRequest` (`sk_accounts.erasurerequest`, global e auditado) em `pending`: nada mais muda. Enquanto está pendente, a pessoa pode retirá-lo. Há no máximo um pedido pendente por pessoa, e contas de serviço são recusadas (elas se desativam pela organização).

Um administrador da plataforma decide em `/platform/privacy/`: a lista traz primeiro os pedidos que esperam, com há quanto tempo, e **Analisar** abre a tela do pedido ([#1491](https://github.com/alaorneto/skeleton/issues/1491)). Ela mostra o que o sistema conferiu (é a conta de uma pessoa; nenhuma organização fica sem administrador, por `skeleton.access.administration.is_sole_administrator`) antes de pedir a palavra **ELIMINAR**; quando algo impede, a palavra nem aparece. A tela não diz qual organização fica sem administrador: a requisição só abre uma organização por vez. A decisão é um POST com CSRF, autenticação recente e a revisão que viu (CAS), e confere tudo de novo. Ninguém decide o próprio pedido, e a linha dele diz isso. Recusar só marca `rejected`: o sistema não guarda motivo nem avisa a pessoa. Aprovar anonimiza a identidade na mesma transação da decisão:

- email `anon-<sysid>@erased.invalid`, nomes vazios, `is_active=False`, senha inutilizável e senha local desligada;
- `is_staff` e `is_superuser` desligados e todos os papéis limitados de plataforma revogados (exclusão lógica auditada pelos triggers), para que uma reativação futura, por qualquer caminho, não devolva poderes de plataforma a uma identidade anonimizada;
- `auth_version` incrementado, então toda sessão aberta termina na próxima requisição;
- perfil de volta ao padrão (nome de exibição, idioma, fuso, tema e telefone verificado vazios);
- emails, contas sociais e autenticadores MFA da allauth apagados;
- tokens de API revogados e excluídos, preferências de notificação e inscrições de push excluídas, e as linhas da caixa da plataforma apagadas ([avisos da plataforma](notifications.md#avisos-da-plataforma)).

A aprovação passa pela mesma guarda da desativação (`skeleton.assert_user_deactivation`): quem é o último administrador ativo de alguma organização não é anonimizado, e a mensagem pede que outro administrador seja designado antes. A guarda mantém as travas das organizações até o commit, então ninguém torna a pessoa a última administradora no meio da operação. Qualquer recusa desfaz a transação inteira e o pedido continua pendente.

A mesma transação enfileira um job `accounts.forget_in_organization` por organização. Cada um roda no contexto da própria organização, porque as linhas de tenant só são alcançáveis ali, e apaga as linhas de caixa de entrada e as entregas de notificação da pessoa (`forget_person`, ao lado da retenção), deixa só o rótulo do tipo nas linhas de outras pessoas que a citam pelo nome, e desativa os webhooks que agem como ela. Nos fluxos de processo, ele remove dos formulários que a pessoa enviou os campos declarados `personal=True`, e também dos dados da instância enquanto eles guardam o valor que ela enviou ([#422](https://github.com/alaorneto/skeleton/issues/422)); os outros campos e os envios de outras pessoas ficam. Também remove todas as linhas de acessos recentes da pessoa na organização (`RecentAccess`, [#1384](https://github.com/alaorneto/skeleton/issues/1384)). O job é idempotente: rodar de novo não encontra mais nada.

Os registros de negócio das organizações não mudam: continuam apontando para a mesma identidade, agora anônima (as relações são `PROTECT`), e os vínculos ficam como histórico. A auditoria antiga também fica; os `personal_fields` já saem `[REDACTED]` nos eventos novos e o comando `redact_audit_personal_data` (#189) redige os antigos. A eliminação não tem volta: a aprovação é a salvaguarda.

Diferenças em relação ao texto da issue: o pedido fica em `/profile/privacy/`, a página do titular que já existe, e não em `/me/privacy/`. O domínio é `erased.invalid`, porque o validador de email recusa um domínio sem ponto. A anonimização da identidade acontece na aprovação, e não num job global: a guarda do último administrador no banco só aceita o plano de controle da plataforma, e fazê-la na mesma transação elimina a janela entre a aprovação e a execução. Os jobs ficam com a limpeza por organização.

## Histórico dos fluxos

O painel de processos mostra nomes das filas sem enumerar candidatos. Os resumos das caixas excluem campos sensíveis. Na tarefa, na instância e em `steps/`, só uma pessoa com tarefa acionável na instância em andamento vê valores sensíveis dos envios. As demais veem **Informação restrita**. Após o expurgo, o histórico exibe a data da retenção sem reconstruir valores.

## Índices de nomes e endereços

Os GIN de nomes, e-mail e perfil são dados pessoais no mesmo banco e acompanham o ciclo de vida da coluna. A busca de pessoas da organização exige `members.view` para pesquisar endereços. As menções só oferecem leitores do registro. Busca global, paleta, Ajuda e página de busca da plataforma enviam o termo por POST com CSRF. As listas paginadas da plataforma mantêm o filtro GET `q`, que pode ficar no histórico. O servidor e os proxies devem omitir a query string nos logs.
