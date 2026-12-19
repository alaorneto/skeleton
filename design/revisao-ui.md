# Revisão de usabilidade do Skeleton

[Issue #1354](https://github.com/alaorneto/skeleton/issues/1354) · [Arquivo nativo](skeleton.figcraft) · [Cobertura dos templates](cobertura.md)

## Como conferir

A revisão começou em `c333503a` e foi atualizada sobre `1ae2cf54`. O [acervo histórico](skeleton-telas.figcraft) preserva 73 quadros, incluindo o mapa A. A numeração passa de 44 para 46. A biblioteca revisada reúne **86 quadros de tela**. São 36 referências nas páginas de padrões, telas e temas e 25 situações em dois modos na página **Interações**.

As recomendações abaixo orientam a composição das telas. Os protótipos usam exemplos fictícios. A revisão mantém os templates, o envio de formulários e as permissões da aplicação.

## Decisões prioritárias

1. **Prevenir perda e enganos.** A confirmação de eliminação aparecia preenchida no acervo. Pedir a palavra com o campo vazio, informar o alvo e dar foco inicial a Cancelar. Em uma alteração reversível, oferecer Desfazer junto ao resultado. Usar uma página de revisão para consequências permanentes.
2. **Situar a pessoa.** Sempre que houver Voltar, mostrar a trilha antes do título. Usar ancestrais navegáveis e o nível atual em texto com `aria-current="page"`. Em tela estreita, manter o pai e o atual. Indicar o destino no botão. Respeitar a origem autorizada, inclusive em erro e em janela auxiliar. Preservar aba, filtro, paginação e foco ao retornar. Etapas indicam progresso e não substituem a trilha.
3. **Recuperar sem perder trabalho.** Em erro de validação, focar o resumo com links aos campos e manter valores não sensíveis. Em conflito de versão, mostrar o que mudou e dar acesso à revisão antes de salvar. Erro de rede na lista mantém busca e filtros. Distinguir ausência de dados, filtro sem correspondência, carregamento e falha.
4. **Dar precisão aos controles.** Marca e trilho usam a mesma largura de 256 px. A borda ocupa a coluna 255 nas imagens em escala 1×. O seletor de tema usa três alvos de 88 × 60 px em 280 px, com margens e intervalos de 4 px. O seletor de armazenamento tem 16 px de espaço após a caixa da seta. A tecla do cabeçalho tem 20 px de altura e a normal 26 px. Ambas têm base arredondada com relevo de 2 px. Usar Ctrl + K e Ctrl + Z para combinações e ↑ ou ↓ para alternativas.
5. **Distinguir dados reais de exemplos.** A lista de organizações usa nome, identificador, situação e criação. Cadastro inclui identificador editável, email do administrador e armazenamento opcional. Em limites, separar bônus de valor fixo e mostrar o resultado. Evitar prometer anexos no chamado enquanto o formulário de suporte não os oferece. Nomes, valores, versões e datas dos protótipos são ilustrativos.

## Diálogos, menus e estados transitórios

O nome em negrito localiza o exemplo ou a família de componentes. Os requisitos de teclado e foco abaixo servem para a implementação posterior. Os quadros registram os estados visuais.

| Superfície | Proposta e teste de aceitação |
|---|---|
| **Menu da conta** e **Preferências/Tema** | Identificar a pessoa, marcar uma opção por vez, manter a seleção ao trocar de tela e separar Sair. Compartilhar a mesma peça com Perfil. |
| **Menu de contexto** | Separar plataforma e organizações. Sinalizar o vínculo atual e listar só destinos disponíveis. Ao fechar, retornar ao acionador. |
| **Celular · gaveta** | Manter acesso a avisos, tarefas e ajuda. Conter o foco enquanto aberta, fechar por Esc ou botão e devolver o foco. |
| **Mais abas** e **Painel de menu** | Manter a aba ativa visível. Reservar o menu de ações para operações secundárias. Separar a destrutiva. Reposicionar junto à borda da janela. |
| **Busca global** | Campo focado ao abrir, grupos nomeados, Enter na opção ativa, Esc para sair. Usar POST com CSRF. Manter o termo fora da URL e dos registros. |
| **Acessos recentes** | Ao abrir a paleta sem termo, mostrar só os acessos da própria pessoa na organização. Separar remover um item de limpar todos. Manter Desfazer por oito segundos com Ctrl + Z. |
| **Busca da plataforma** | Identificar o escopo da instância no cabeçalho. Manter a busca por POST e separar os resultados de pessoas e organizações dos registros e acessos recentes de uma organização. |
| **Busca de registros** | Na escolha única, substituir o valor. Na múltipla, manter o painel aberto e permitir remover cada item. Informar busca em andamento, nenhum resultado e falha de consulta separadamente. |
| **Escolha de armazenamento** | Manter a seta recuada, indicação da opção atual independente do foco e navegação por teclado. Em listas locais com várias escolhas, mostrar a contagem e a remoção. |
| **Referência** | Janela de 760 × 650 com trilha, campo de destino e ação por registro. Manter alternativa em página e identificador copiável quando a janela não estiver disponível. |
| **Diálogo de link** | Separar texto e endereço. Preservar o trecho selecionado e devolver o foco ao editor após inserir ou cancelar. |
| **Diálogo da imagem** | Abrir pelo editor de um registro com envio habilitado. Manter o texto alternativo editável e separar Remover imagem de Cancelar e Aplicar. Anunciar redução, envio e erro no editor. |
| **Limites** | Painel ao lado do contexto. Identificar organização e métrica, unidade, uso, validade e motivo. Em tela estreita, ocupar a largura disponível. |
| **Suspender** e **Diálogo sobre a lista** | Uma pergunta e sua consequência. Oferecer Cancelar e um verbo específico. Usar diálogo curto só para operação recuperável. |
| **Decisão irreversível** | Nível 3 em página com consequências. No nível 4 acrescentar a palavra de confirmação vazia e validar no servidor. |
| **Ação reversível** | Anunciar a mudança, manter Desfazer visível e oferecer Ctrl + Z. Evitar interceptação enquanto o foco estiver em edição de texto. |
| **Erro na região** e **Carregando** | Anunciar estado com texto. Limitar a nova tentativa à área afetada e preservar as demais ações. |
| **Filtros e expansões** | Comunicar quantidade aplicada, estado expandido e saída para limpar. Abrir blocos que contêm erros. Em instalação e atualização, recolher só dados técnicos acessórios. |
| **Pacotes e cobrança** | Há cadastros em painéis recolhidos em platform/packages.html e platform/billing.html. Levar pacote, preço, cupom e provedor a formulários próprios com trilha. |
| **Comentário, histórico e anexos** | Preservar o texto durante uma falha, indicar a edição ativa, manter ações junto à respectiva entrada e anunciar o fim do envio. |
| **Dica, foco e saída** | Nome acessível permanente para botões de ícone. Dica também por foco e dispensável por Esc. Reservar o aviso nativo de saída para mudanças pendentes. |
| **Resgate e manutenção** | No console isolado em deployment_agent/rescue.py, manter entrada por código, estado, revisão, resultado e retorno sem depender do casco autenticado. Nunca exibir o código no histórico. |

## Validação e limites

O inventário cobre os 366 templates HTML versionados em `skeleton/`, incluindo as apps de agenda, ajuda, contabilidade e atendimento. Os controles compostos também dependem de formulários Python e de JavaScript. O cadastro segue `OrganizationCreateForm`, que oferece o local de armazenamento quando existem locais ativos. Os protótipos representam estados visuais. Foco, teclado, retorno de formulários e permissões requerem testes no produto.

Conferência pela CLI do FigCraft sobre a biblioteca publicada com 200 componentes, 89 variáveis e 22 estilos. As pranchas mostram o acervo e a biblioteca em escala reduzida. A inspeção em tamanho real incluiu o cadastro no celular, a escolha de armazenamento e o menu de ações da lista. Os testes percorrem os vínculos das instâncias e medem o espaço da seta nos quatro estados do cadastro em ambos os modos.

A auditoria do documento registrou **zero achados altos**, um médio pela escala de nove tamanhos tipográficos e 366 baixos (187 de opacidade de borda, 138 de valores numéricos, 30 de sombra colorida e 11 de pontuação). Para cobrir os cortes além do limite de medição do relatório geral, a auditoria foi repetida em 104 grupos de quadros e seções. Todos terminaram sem achados altos, truncamento ou verificações pendentes.

## Biblioteca de partida

| Página e quadro | Orientação |
|---|---|
| Padrões de tela · Lista com dados | Alinhar a tabela ao que o servidor oferece. Nome e identificador juntos, situação por escrito e data de criação. Separar totais da instância da contagem filtrada. |
| Padrões de tela · Lista vazia | Preservar colunas e título quando a lista está vazia. Distinguir primeira utilização da busca sem correspondências e oferecer Limpar filtros só na segunda. |
| Padrões de tela · Detalhe com linha do tempo | Manter a trilha acima do registro, separar administradores de dados básicos e agrupar comentários com o histórico. Destacar a aba ativa. |
| Padrões de tela · Formulário | Separar identificação de administração. Explicar onde aparece o identificador, vincular resumo de erro ao campo e manter as entradas válidas. |
| Padrões de tela · Confirmação | Identificar a pessoa antes de eliminar. Explicar o impacto permanente, manter o desafio ELIMINAR vazio e iniciar o foco em Cancelar. |
| Padrões de tela · Diálogo sobre a lista | Nomear a organização, plano atual, destino e vigência. Permitir saída pelo botão de fechar e por Esc, com retorno ao acionador. |
| Padrões de tela · Celular · lista | Combinar nome, situação e data na linha móvel. A ação de cadastro permanece visível sem rolagem horizontal. |
| Padrões de tela · Celular · gaveta | Destacar a seção atual e deixar o fechamento acessível com uma mão. Evitar repetir os atalhos também na lista principal. |
| Telas · Entrada e Sistema · Entrada · Login | Priorizar a entrada mais comum da instância. Separar provedor da senha e manter recuperação junto ao campo de senha. Indicar foco com uma única borda interna de 2 px. |
| Telas · Entrada e Sistema · Entrada · MFA e Verificação | Aceitar colagem do código completo. Exibir recuperação por outro método sem reiniciar o processo e relacionar o erro ao código. |
| Telas · Entrada e Sistema · Setup inicial · Etapas | Manter trilha e indicador de etapa. Distinguir testar a conexão de prosseguir, com retorno ao token identificado por nome. |
| Telas · Entrada e Sistema · Sistema · Erro e Manutenção | Explicar o acesso negado sem revelar conteúdo restrito. Oferecer início e troca de organização, com código de referência separado. |
| Telas · Organização · Organização · Início | Destacar compromissos do dia e pendências. Exibir atalhos relevantes ao papel e separar os avisos recentes dos indicadores. |
| Telas · Organização · Organização · Busca global (Ctrl + K) | Diferenciar a opção destacada dos demais resultados. Uma tecla por cápsula, + para combinações, ou para alternativas. Manter Esc visível. |
| Telas · Organização · Organização · Busca global (Recentes) | Identificar o conceito de cada acesso, manter o contexto e permitir desfazer a remoção sem repetir a busca. |
| Telas · Organização · Organização · Configurações (Hub) | Agrupar configurações por tarefa, com descrição curta. Ocultar grupos sem destinos disponíveis e manter o caminho para a área de origem. |
| Telas · Organização · Organização · Membros e Acesso | Separar papéis de situação do vínculo. Usar busca perto da tabela, dar contexto ao convite pendente e preservar o filtro ao retornar. |
| Telas · Organização · Organização · Cobrança e Limites | Mostrar franquia, uso, unidade e ciclo no mesmo contexto. Sinalizar aproximação do limite por texto e oferecer acesso à fatura certa. |
| Telas · Organização · Organização · Portal e Página pública | Manter a navegação externa separada da administração. Priorizar a entrada e apresentar solicitações e documentos por tarefa. |
| Telas · Conta e Plataforma · Conta · Perfil e Aparência | Usar o mesmo seletor de três opções do menu. Distinguir preferências pessoais de segurança e isolar a solicitação de exclusão. |
| Telas · Conta e Plataforma · Conta · Ajuda | Preservar artigos da página anterior acima de assuntos gerais. Distinguir as fontes disponíveis para a pessoa fora da organização. |
| Telas · Conta e Plataforma · Plataforma · Visão geral | Dar precedência às pendências de operação. Distinguir saúde atual, última verificação e ações de correção do histórico concluído. |
| Telas · Conta e Plataforma · Plataforma · Atualização (Fluxo) | Exibir versão de origem e destino, pré-requisitos e etapa atual. Separar a revisão da aprovação e manter a opção de descartar o plano. |
| Telas · Conta e Plataforma · Plataforma · Painel lateral (Ajustar limite) | Ajustar uma métrica por vez. Comparar consumo, franquia e novo teto antes de salvar e distinguir bônus de substituição do limite. |
| Temas · Lista com dados | Conferir contraste e foco no modo claro. Alinhar a tabela ao que o servidor oferece. Nome e identificador juntos, situação por escrito e data de criação. Separar totais da instância da contagem filtrada. |
| Temas · Lista com dados · Escuro | Conferir contraste e foco no modo escuro. Alinhar a tabela ao que o servidor oferece. Nome e identificador juntos, situação por escrito e data de criação. Separar totais da instância da contagem filtrada. |
| Temas · Detalhe com linha do tempo | Conferir contraste e foco no modo claro. Manter a trilha acima do registro, separar administradores de dados básicos e agrupar comentários com o histórico. Destacar a aba ativa. |
| Temas · Detalhe com linha do tempo · Escuro | Conferir contraste e foco no modo escuro. Manter a trilha acima do registro, separar administradores de dados básicos e agrupar comentários com o histórico. Destacar a aba ativa. |
| Temas · Diálogo sobre a lista | Conferir contraste e foco no modo claro. Nomear a organização, plano atual, destino e vigência. Permitir saída pelo botão de fechar e por Esc, com retorno ao acionador. |
| Temas · Diálogo sobre a lista · Escuro | Conferir contraste e foco no modo escuro. Nomear a organização, plano atual, destino e vigência. Permitir saída pelo botão de fechar e por Esc, com retorno ao acionador. |
| Temas · Celular · gaveta | Conferir contraste e foco no modo claro. Destacar a seção atual e deixar o fechamento acessível com uma mão. Evitar repetir os atalhos também na lista principal. |
| Temas · Celular · gaveta · Escuro | Conferir contraste e foco no modo escuro. Destacar a seção atual e deixar o fechamento acessível com uma mão. Evitar repetir os atalhos também na lista principal. |
| Temas · Entrada · Login | Conferir contraste e foco no modo claro. Priorizar a entrada mais comum da instância. Separar provedor da senha e manter recuperação junto ao campo de senha. Indicar foco com uma única borda interna de 2 px. |
| Temas · Entrada · Login · Escuro | Conferir contraste e foco no modo escuro. Priorizar a entrada mais comum da instância. Separar provedor da senha e manter recuperação junto ao campo de senha. Indicar foco com uma única borda interna de 2 px. |
| Temas · Organização · Início | Conferir contraste e foco no modo claro. Destacar compromissos do dia e pendências. Exibir atalhos relevantes ao papel e separar os avisos recentes dos indicadores. |
| Temas · Organização · Início · Escuro | Conferir contraste e foco no modo escuro. Destacar compromissos do dia e pendências. Exibir atalhos relevantes ao papel e separar os avisos recentes dos indicadores. |

## Interações na biblioteca revisada

| Exemplo em claro e escuro | O que verificar |
|---|---|
| Cadastro | Caminho até o cadastro, campos agrupados e uma única ação principal. |
| Cadastro com erro | Resumo no início do formulário e correção ao lado do identificador. As demais entradas são preservadas. |
| Escolha de armazenamento | Recuo de 16 px após a caixa da seta. Indicar foco e opção selecionada separadamente. |
| Busca sem resultados | Preservar o termo e permitir limpar o filtro sem sair da lista. |
| Primeiro uso | Conservar cabeçalhos e indicar como cadastrar o primeiro item. |
| Carregando | Manter a altura das linhas em espera e comunicar que a consulta está em andamento. |
| Limites | Comparar o uso com o limite proposto no próprio painel. |
| Busca global | Teclas com relevo e verbos próximos. As setas são alternativas de navegação. |
| Decisão irreversível | Exigir a palavra indicada, sem preencher o desafio pelo usuário. |
| Cadastro no celular | Usar a trilha curta, empilhar os campos e manter as ações depois do último controle. |
| Lista no celular | Preservar o estado por texto e a busca antes da lista. |
| Acessos recentes | Abrir a paleta sem termo. Mostrar conceito, sinais, remoção individual, limpeza e Desfazer. |
| Menu da conta | Distribuir Claro, Escuro e Sistema em três áreas iguais. Separar a saída das preferências. |
| Menu de contexto | Distinguir a administração da plataforma dos vínculos da pessoa. |
| Mais abas | Reunir abas secundárias com rótulos explícitos e manter a atual no primeiro nível. |
| Painel de menu | Mostrar Importar CSV e Exportar CSV na tabela de projetos da organização conforme as permissões. Reservar a variante Completo para contextos com ações adicionais. |
| Diálogo de link | Exibir texto do link e endereço em campos distintos. Preservar o texto ao cancelar. |
| Diálogo da imagem | Conferir o registro de origem, a edição do texto alternativo e o retorno ao editor ao cancelar ou aplicar. |
| Suspender | Indicar a consequência da suspensão e abrir com foco em Cancelar. |
| Referência · Com dados | Identificar o destino da escolha, permitir copiar o identificador e retornar ao formulário pela trilha. |
| Referência · Vazia | Manter a tabela e explicar o limite de visibilidade das referências, com retorno explícito. |
| Busca de registros | Diferenciar Escolher de Marcar. Permitir remoção individual de seleções e navegação por teclado. |
| Busca em espera e sem resultados | Separar a espera da ausência de resultados e orientar a reformulação do termo. |
| Erro na região | Conservar os filtros durante a falha. Oferecer nova tentativa na região afetada. |
| Ação reversível | Confirmar o resultado e oferecer Desfazer por botão ou Ctrl + Z. |

## Acervo da plataforma

| Quadro original | Diagnóstico e proposta |
|---|---|
| Plataforma A · Navegação: de 23 itens para 10 áreas | O mapa compara 23 itens com 10 áreas. Manter como documentação e identificar Avisos no topo, acima de Gestão. Mostrar áreas vazias ocultas para perfis parciais. |
| Plataforma 01 · Visão geral | A fila “Precisa de você” compete com quatro totais. Destacar a pendência mais urgente, seu impacto e o link para resolver. Deixar histórico abaixo. |
| Plataforma 28 · Visão geral · modo escuro | Dar aos alertas escuros texto e ícone além do tom. Manter o foco visível em Ver jobs e usar o mesmo conjunto de dados do claro. |
| Plataforma 02 · Organizações | Política das novas aparece como ação e aba. Usar só a aba. Aproximar busca e filtros, separar totais da instância dos resultados e manter as colunas do servidor. |
| Plataforma 03 · Organização (detalhe) | Dados, edição e desativação disputam espaço. Abrir em leitura, com Resumo, Limites e Cobrança. Isolar a desativação no fim e informar o alcance. |
| Plataforma 04 · Política das organizações novas | “Aplicar às existentes” afeta outro público. Distinguir regra padrão de trava e exibir contagem de organizações afetadas antes de confirmar. |
| Plataforma 05 · Domínios próprios | Revogar está repetido em todas as linhas. Mostrar domínio e organização juntos na confirmação e explicar qual endereço deixará de funcionar. |
| Plataforma 06 · Usuários | Distinguir conta ativa de papel de plataforma. Tornar o nome a entrada do detalhe e oferecer filtro de autenticação e situação só quando autorizado. |
| Plataforma 07 · Usuário (detalhe) | Conceder papel e redefinir MFA alteram riscos diferentes. Separar permissões de segurança e repetir identidade e papel na confirmação. |
| Plataforma 08 · Provedores de identidade | “Falhou no teste” não indica quando. Mostrar última tentativa, causa segura e ação Testar novamente junto ao provedor. |
| Plataforma 09 · Pedidos de eliminação | A aprovação é irreversível. Trocar aprovação direta por Revisar pedido, com pessoa, data e consequências na página de decisão. |
| Plataforma 10 · Aplicativos instalados | A mesma app aparece em suítes e na tabela. Usar uma linha canônica com vínculo à suíte e separar instalação global de disponibilidade. |
| Plataforma 11 · Aplicativo (detalhe) | Em Segredos, indicar apenas Definido ou Pendente e oferecer Substituir. Separar a disponibilidade por organização dos dados técnicos. |
| Plataforma 12 · Pacotes | Distinguir plano base e adicional, unidade e ciclo do preço. Levar Novo pacote ao cabeçalho em vez do formulário recolhido ao pé da tabela. |
| Plataforma 13 · Atualizações de aplicativos | Separar Disponíveis de Instalados e Histórico. Mostrar versão atual e de destino juntas e concentrar o início do plano em Preparar atualização. |
| Plataforma 14 · Clientes nativos | Plataforma e versão mínima precisam acompanhar a publicação. Levar Retirar ao menu secundário, com o cliente e o efeito na revisão. |
| Plataforma 15 · Cobrança | Vouchers e contas do provedor são tarefas distintas. Dar uma aba e uma ação de criação por tarefa, com validade e uso na linha do voucher. |
| Plataforma 16 · Catálogo de tabelas | O rótulo parece alterar a tabela física. Mostrar nome técnico secundário, origem e alcance e chamar a ação Editar rótulo de exibição. |
| Plataforma 17 · Armazenamento | Distinguir local padrão de local ativo. Informar quantas organizações usam o local antes de desativar, sem expor credenciais. |
| Plataforma 18 · Auditoria global | Organizar a linha em quando, quem, ação e alvo. Manter o período visível e abrir filtros avançados quando preenchidos. |
| Plataforma 19 · Instância · Configuração | Lista extensa de chaves com Alterar repetido. Destacar origem e valor efetivo, filtrar por assunto e explicar valores travados junto ao controle. |
| Plataforma 20 · Instância · Atualizações do núcleo | Separar a versão disponível da instalada. Priorizar pré-requisitos pendentes e abrir o histórico de operações sem perder a aba. |
| Plataforma 21 · Instância · Nós | O resumo positivo convive com um nó parcial. Mostrar o pior estado no resumo e indicar última resposta e contagem por nó. |
| Plataforma 22 · Instância · Jobs | Reenviar e Descartar ficam próximos. Manter Reenviar como ação habitual, mover Descartar para revisão e evitar envio duplicado. |
| Plataforma 23 · Instância · Aparência | Marca, página inicial e temas têm compromissos distintos. Dar prévia clara e escura antes de ativar, com erro no token que falhou. |
| Plataforma 24 · Clientes da API | Distinguir cliente, token e escopo. Mostrar situação e validade na tabela, com permissões extensas no detalhe. |
| Plataforma 25 · Instâncias remotas | Distinguir conexão ativa de teste bem-sucedido. Exibir horário do teste e repetir apenas o teste que falhou. |
| Plataforma 26 · Indicadores | Indicadores agregados precisam de data de referência e unidade. Exibir janela, valores textuais e totais por moeda em separado. |
| Plataforma 27 · Notificações | Usar Avisos para a plataforma e Notificações para a pessoa. Manter Não lidos e Arquivados, com contagem atualizada após a ação. |
| Plataforma 29 · Atualização · Preparar | Indicar que preparar não instala. Conservar a comparação de versões e resumir mudanças antes de abrir detalhes técnicos. |
| Plataforma 30 · Atualização · Conferir o impacto | Uma mudança irreversível pode se perder entre os números. Expor a consequência e a abrangência acima de Continuar, com retorno que preserva o plano. |
| Plataforma 31 · Atualização · Aprovar | A aprovação inicia uma operação. Exibir alvo, janela e impacto ao lado de Aprovar e iniciar. Separar Descartar e verificar pré-requisitos. |
| Plataforma 32 · Atualização · Em andamento | Distinguir etapa ativa de nó ativo. Anunciar somente mudanças de etapa e manter horário da última atualização e link de retorno. |
| Plataforma 33 · Atualização · Concluída | Encerrar com versão instalada, resultado e hora. Manter o histórico e saída para o painel, retirando chamadas de início já concluídas. |
| Plataforma 34 · Resgate | O código de uso único precisa de área isolada e confirmação de cópia. Após sair, manter apenas metadados e opção de revogar. |
| Plataforma 35 · Fontes de releases | Distinguir acesso ao repositório de validade do pacote. Indicar canal e última consulta, com retentativa contextual. |
| Plataforma 36 · Publicadores confiáveis | Impressões digitais longas dificultam conferência. Usar fonte monoespaçada, agrupamento legível e cópia integral com retorno. |
| Plataforma 37 · Nova organização | O identificador é editável. Informar onde aparece e sugerir alternativa disponível. Manter email do administrador e armazenamento condicional. |
| Plataforma 38 · Novo pacote | Tipo e franquia afetam o preço. Agrupar identificação, conteúdo, limites e cobrança, com resumo do custo atualizado e unidade explícita. |
| Plataforma 39 · Nova identidade (com erro) | O erro de email deve levar ao campo e dizer como corrigir. Manter os campos válidos, sem ecoar senha após retorno do servidor. |
| Plataforma 40 · Novo voucher | O controle de desconto depende do tipo escolhido. Adaptar unidade e exemplo, e antecipar benefício, duração e limite de usos. |
| Plataforma 41 · Novo provedor de identidade | A troca de protocolo muda campos exigidos. Exibir só os pertinentes ao protocolo, preservar os comuns e separar teste de ativação. |
| Plataforma 42 · Cobrança · Contas de provedor | Diferenciar Teste de Produção com palavras. Marcar a conta que recebe pagamentos e separar ausência de eventos de falha. |
| Plataforma 43 · Novo local de armazenamento | Disco e S3 pedem campos diferentes. Mostrar só o grupo pertinente e informar que credenciais preenchidas não serão reexibidas. |
| Plataforma 44 · Cliente da API (detalhe) | O token recém-emitido compete com outro formulário. Dar prioridade a copiar, confirmar a cópia e devolver a lista com prefixo e validade. |
| Plataforma 46 · Notificações · Comunicados | Separar rascunho e envio concluído. Mostrar o público e a data do envio e substituir edição por leitura no item enviado. |
| Plataforma 47 · Novo comunicado | Antes de enviar, mostrar título, texto, escopo e quantidade de destinatários disponíveis. Manter Salvar rascunho como saída secundária. |
| Plataforma 48 · Notificações · Avisos | Diferenciar obrigatório de ativado. Explicar bloqueio por política e manter confirmação persistente se a alteração de canal falhar. |
| Plataforma 49 · Organização · Limites | A linha reúne sete informações. Priorizar uso sobre limite efetivo e abrir a composição sob demanda, com prazo e motivo do ajuste. |
| Plataforma 50 · Organização · Cobrança | Separar vencimento, saldo e acesso da organização. A revisão de baixa ou prorrogação deve identificar a fatura e o efeito exato. |
| Plataforma 51 · Organização · Pacote e aplicativos | Mostrar pacote atual, destino, diferença de preço e início de vigência. Distinguir remoção de adicional de troca de pacote. |
| Plataforma 52 · Confirmação que não se desfaz | O campo de confirmação aparece preenchido. Iniciar vazio, focar Cancelar e nomear a pessoa e os efeitos antes de pedir ELIMINAR. |
| Plataforma 53 · Novo tema | A prévia parcial pode esconder perda de contraste. Mostrar o mesmo controle nos dois modos e sinalizar o par de cores afetado antes de ativar. |
| Plataforma 54 · Estado vazio (primeiro uso) | Duas chamadas para conectar disputam atenção. Preservar cabeçalho da tabela, usar uma ação primária e diferenciar primeira conexão de filtro vazio. |
| Plataforma 55 · Estado carregando | Blocos de carga silenciosos dificultam perceber espera longa. Acrescentar status textual e uma tentativa local se a atualização falhar. |
| Plataforma 56 · Estado de erro com saída | Indicar qual região falhou. Conservar filtros e oferecer Tentar novamente na própria região e código de referência sem dados internos. |
| Plataforma 57 · Sem acesso | Remover promessa de solicitar acesso quando não houver esse fluxo. Oferecer retorno a uma área permitida sem revelar o recurso restrito. |
| Plataforma 58 · Ajustar limite (painel lateral) | Esclarecer a diferença entre bônus e limite fixo. Recalcular o total antes de salvar e avisar se o limite ficar abaixo do uso. |
| Plataforma 59 · Busca global (Ctrl K) | Exibir o contexto da busca e o tipo de cada resultado. Destacar seleção por teclado e separar busca vazia, sem resultados e falha de conexão. |
| Plataforma 69 · Ajuda · Documentação | Priorizar artigos da tela de origem e categorias. Exibir abertura de chamado só para a audiência com canal e permissão. |
| Plataforma 70 · Ajuda · Busca na documentação | Preservar o termo no campo, indicar quantidade e dar alternativa sem resultados. Não propagar o termo para endereço ou chamado. |
| Plataforma 71 · Ajuda · Abrir chamado | Conferir com o formulário real antes de oferecer anexos ou prazos. Dizer quem recebe o chamado e solicitar descrição sem segredos. |
| Plataforma 72 · Ajuda · Meus chamados | Separar Meus chamados da fila da plataforma. Exibir código, última resposta, situação e responsável pela próxima ação. |
| Plataforma 63 · Aprovar a atualização · modo escuro | Manter advertência e título legíveis em escuro. Distinguir ação inicial de descarte por posição e texto, inclusive com foco. |
| Plataforma 64 · Nova organização · modo escuro | Separar o contorno de foco do estado inválido. Manter o contraste de dicas, opcionalidade e sugestões de identificador em fundo escuro. |
| Plataforma 65 · Confirmação que não se desfaz · modo escuro | A ação destrutiva continua uma página. Aplicar foco em Cancelar, confirmação em branco e consequências com texto e ícone no tema escuro. |
| Plataforma 66 · Estado vazio · modo escuro | Conservar o cabeçalho e o ícone no vazio escuro. Usar a ação de cadastro somente no primeiro uso e Limpar filtros após busca. |
| Plataforma 67 · Estado de erro · modo escuro | Dar o mesmo peso a Tentar novamente nos dois modos e conferir o contraste da referência e do retorno secundário. |
| Plataforma 68 · Ajustar limite (painel lateral) · modo escuro | Distinguir cartão selecionado e campo focado no painel escuro. Preservar o resumo calculado e o aviso de excesso junto a Salvar. |
| Plataforma 60 · Visão geral no celular (390) | Duas métricas ocupam o primeiro trecho. Antecipar a pendência crítica no celular e compactar os demais totais sem perder seu significado. |
| Plataforma 73 · Menu no celular (390) | Evitar repetir Avisos no trilho e na linha rápida. Manter troca de contexto, item atual visível, saída por Esc e retorno ao acionador. |
| Plataforma 61 · Organizações no celular (390) | Os cartões móveis precisam das mesmas informações da lista. Manter nome, identificador, situação e data, com alvos de 44 px. |
| Plataforma 62 · Nova organização no celular (390) | Eliminar colunas residuais. Usar teclado de email, erro logo após o campo e barra que não cubra o último controle com o teclado aberto. |
