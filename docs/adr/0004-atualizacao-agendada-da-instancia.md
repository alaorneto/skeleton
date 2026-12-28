# ADR 0004: atualização agendada da instância inteira

- Situação: aceita (#1562, epic #1552)
- Data: 2026-12-28

## Contexto

O agente de deployment já atualiza uma instância com segurança: confere assinaturas, avança o núcleo passo a passo, atualiza apps e suítes, faz backup, troca os nós e volta sozinho quando algo falha. Mas cada passo depende de uma pessoa na tela, com `updates.operate`, autenticação recente e a confirmação daquele plano. [O guia de atualização](../updates.md#segurança) promete que não existe aplicação automática.

Isso impede atualizar tudo de madrugada, quando ninguém usa o sistema. A CLI do agente tem as peças (`check-updates`, `preview-set`, `submit`), mas quem a usa precisa decidir a ordem, copiar o digest de cada plano e esperar entre um passo e outro. Três fatos limitam a solução:

- **O Django para durante a atualização.** Web, worker e scheduler são parados, e o código deles é trocado. O agente é o único processo que atravessa a manutenção.
- **O próprio agente é substituído no caminho.** Ele se atualiza antes do núcleo e reinicia. O que estiver só na memória se perde.
- **O socket do agente autentica um processo, não uma pessoa.** Quem chega à CLI informa o `--actor-id` como texto livre.

## Decisão

### 1. O motor fica no agente

Uma rotina persistente, chamada `campaign`, conduz a atualização: confere as fontes, atualiza o agente, avança o núcleo passo a passo, atualiza suítes e apps e confere todos os nós. Cada passo usa a prévia, o envio e a volta automática que já existem. O estado vai para o armazenamento do agente **antes** de cada efeito, e os identificadores de cada operação são calculados a partir da rotina. Assim, um agente que reinicia sabe o que já pediu e repetir o pedido não cria uma segunda operação.

Num cluster, só o primário executa. Os candidatos dividem o armazenamento, então um novo primário retoma a rotina. Um passo só começa com todos os nós saudáveis no anterior.

### 2. A aprovação passa a ser de limites, não de cada plano

Quem emite a credencial aceita, de antemão, até que nível de versão a rotina pode ir, em que período e por quanto tempo. O agente confere cada plano pronto contra esses limites imediatamente antes de enviá-lo. O que sai deles não é aplicado e espera uma pessoa.

A tela continua como é: quem atualiza por ela segue confirmando cada plano.

### 3. O que uma rotina nunca faz

- Aceitar um digest divergente do índice (#1139).
- Instalar uma app que não seja dependência ou membro obrigatório de suíte.
- Desinstalar por conta própria, retroceder versão ou mudar `allow_version_jumps`.
- Ignorar um requisito obrigatório da instância ou atualizar com a volta automática desligada.
- Forçar a recuperação de uma operação.

São as decisões em que uma pessoa avalia algo que o agente não tem como saber.

### 4. Uma credencial de automação própria

- **Forma:** `skaut_<id>_<segredo>`, com 256 bits aleatórios. É mostrada uma vez, e o agente guarda só o SHA-256. O prefixo permite que varredores de segredo a reconheçam.
- **Emissão:** pela tela da plataforma, com `updates.operate` e autenticação recente, ou pela CLI do agente. O segundo fator é usado uma vez, por quem tem o direito, em vez de ser dispensado. Quem tem a CLI do agente já opera o servidor.
- **Limites:** prazo de 1 a 90 dias (30 por padrão), nível máximo, período do dia e uso único opcional.
- **Conferência:** ao agendar, ao começar e antes de cada passo. Revogar a credencial cancela o que ela agendou; se um passo já começou, a rotina para quando ele termina.
- **Recusa:** inexistente, vencida, revogada ou sem escopo dão a mesma resposta. Não há bloqueio por tentativas, como no código de resgate: com 256 bits, adivinhar não é risco, e um bloqueio permitiria a qualquer um impedir a manutenção.
- **Perda do papel:** a credencial de quem deixa de ter `updates.operate`, ou é desativado, é revogada.

O segredo nunca vai para argumento de comando, log, evento, URL, sessão ou banco da web.

### 5. O que a credencial protege

Quem tem `root` ou `docker exec` no servidor já tem a autoridade do agente, com ou sem credencial. Para essa pessoa, ela traz autoria, prazo, limites e revogação, **não uma barreira**.

A barreira é não dar o shell completo. Uma conta SSH restrita aceita só uma lista fechada de comandos de atualização e de [desempenho](0003-captura-de-desempenho-sob-demanda.md), e nela a credencial decide o que pode ser feito. É o acesso recomendado para uma automação ou um assistente.

### 6. A rotina para na primeira falha

Uma operação que falha volta sozinha (#999), e a rotina termina ali. Os passos anteriores ficam, porque cada um terminou numa instância saudável. Ela não tenta de novo: repetir a mesma migration de madrugada, sem ninguém olhando, trocaria uma falha conhecida por várias.

Uma app que só tem versão acima do limite não é falha. Ela fica como está, o resto segue, e a rotina termina como **parcial**, dizendo o que ficou e por quê.

### 7. A janela limita o começo, não o fim

O agendamento tem início e horário limite. Nenhum passo **começa** depois do limite, e um passo iniciado vai até o fim: interromper uma migration é pior do que passar do horário. Se o servidor estava desligado e volta ainda dentro da janela, a rotina começa; se volta depois, ela expira sem tocar em nada.

O horário precisa trazer o fuso. Supor o do servidor é o erro mais provável, e o resultado seria uma manutenção no meio do dia.

### 8. A versão alvo é a mais nova disponível na hora

A rotina confere as fontes quando executa, não quando é agendada, e vai até a mais nova disponível dentro dos limites. O motivo é a correção de segurança publicada entre o agendamento e a madrugada: ela deve entrar. Quem quer exatamente o que viu na prévia informa um teto (`--core-version`).

A consequência é que pode entrar uma versão que ninguém da instância leu. A assinatura do publicador, os limites e a conferência do plano respondem por ela.

### 9. O nível padrão é `minor`, inclusive em `0.x`

O nível é o do primeiro número que muda, sem caso especial: `0.46.0 → 0.47.0` é `minor` e entra; `0.x → 1.0.0` é `major` e só entra se a credencial permitir de forma explícita.

**Em `0.x`, uma quebra de compatibilidade deste projeto também sobe o *minor*** ([versão](../workflow.md#versão)), então ela também entra sozinha. Foi uma escolha: enquanto o núcleo está em `0.x`, quase toda versão nova sobe o *minor*, e um padrão mais restrito pararia a rotina em quase todas. A credencial pode ser emitida com `patch` por quem prefere parar.

## Alternativas descartadas

**Onde rodar**

- **Job do Django.** Seria morto pela operação que dispara, porque o worker para na manutenção.
- **`cron` com um script no servidor.** Teria de repetir as regras de ordem, recusa e espera do agente, sem saber qual nó é o primário nem o que fazer quando o agente se atualiza no meio.

**Como autorizar**

- **Aprovar de antemão os planos exatos.** Só o primeiro existe na hora de agendar: o conjunto de cada passo depende do resultado do anterior.
- **Token de API da plataforma.** É somente leitura por decisão e vive no banco da web, que o agente não consulta e que fica parado na manutenção.
- **Código de resgate.** Serve para recuperar uma instância parada, é de uso único e não tem limite de nível nem de período.
- **Guardar o segundo fator de uma pessoa na automação.** Deixaria de ser um segundo fator e daria à automação tudo o que a pessoa pode, não só atualizar.

**Como limitar**

- **Congelar as versões vistas no agendamento.** Deixaria de fora a correção de segurança da véspera. O teto opcional atende quem precisa disso.
- **Tratar `0.x` como caso especial**, com *minor* contando como *major*. Pararia a rotina em quase toda versão do núcleo.
- **Repetição periódica** ("toda semana"). Fica para depois, sobre o mesmo motor. Por enquanto, cada agendamento é um ato de alguém.

## Consequências

- A promessa de que nada é aplicado sem confirmação do plano deixa de ser absoluta. O texto do guia de atualização muda no mesmo PR que entregar o agendamento (#1565); até lá, ele continua verdadeiro.
- `updates.operate` passa a poder ser delegado por um prazo. A lista de credenciais, com quem emitiu e o último uso, vira parte da revisão de acessos.
- A volta automática cobre a atualização que **falha**. Não cobre a que termina bem e muda um comportamento de que alguém dependia, e isso só será visto de manhã. Por isso a rotina avisa quando é agendada e como terminou.
- A janela depende do relógio do servidor. A resposta do agendamento mostra a hora do agente.
- O agente ganha rotas, arquivos no armazenamento e uma versão nova. O web precisa funcionar com um agente anterior, que não as conhece.
- O ensaio de atualização do CI passa a cobrir a rotina, com falha, reinício e dois nós, antes de ela ser recomendada para produção (#1571).
