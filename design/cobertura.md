# Cobertura dos templates

[Voltar à revisão](revisao-ui.md)

Inventário de 370 arquivos HTML versionados em `skeleton/` na base `1ae2cf54`, agrupados por área. Os caminhos são relativos à raiz do projeto. A classificação combina finalidade do arquivo e marcas locais. Inclui fragmentos, emails e bases herdadas. O traço indica que nenhum dos marcadores pesquisados aparece diretamente no arquivo. Um controle pode vir de uma inclusão ou de um formulário gerado no servidor.

As marcas registram tags de formulário, tabela, expansão, diálogo e seleção, além de confirmação por atributo, estado anunciado, herança, trilha e retorno. A coluna final indica o quadro ou a família de componentes mais útil para revisar cada arquivo. Em páginas compostas, confira também os padrões dos fragmentos incluídos.

¹ A indicação de retorno sinaliza a ocorrência de “voltar” ou de uma seta para a esquerda, inclusive em textos explicativos. Em toda ação de retorno a um nível superior, verificar a trilha na página composta. Preservar os destinos autorizados e usar a trilha curta em tela estreita.

## Acesso e convites (13)

Mostrar a organização e o alcance da entrada. Distinguir espera, expiração e acesso negado com saídas explícitas.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/tenancy/templates/skeleton/tenancy/organization_access.html` | herança, retorno¹, estado anunciado | Trilha |
| `skeleton/tenancy/templates/skeleton/tenancy/site_no_access.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/access_list.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/admission/domains.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/admission/links.html` | herança, form, tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/admission/policy.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/admission/requests.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/join/directory.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/join/link.html` | herança, form, trilha, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/web/join/link_invalid.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/join/request.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/join/unverified.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/leave.html` | herança, form, trilha, retorno¹ | Trilha |

## Administração da plataforma (32)

Identificar o alcance global das alterações e distinguir o estado de agora da atividade histórica.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/web/platform/app-card.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/app.html` | herança, trilha | Composição |
| `skeleton/web/templates/skeleton/web/platform/app_availability.html` | herança, form, tabela, trilha, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/app_documentation.html` | herança, trilha | Composição |
| `skeleton/web/templates/skeleton/web/platform/app_secrets.html` | herança, form, trilha, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/platform/apps.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/platform/area-eyebrow.html` | trilha | Composição |
| `skeleton/web/templates/skeleton/web/platform/area-tabs.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/audit.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/platform/base.html` | herança, estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/platform/catalog.html` | herança, tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/catalog_table.html` | herança, form, tabela, trilha | Lista |
| `skeleton/web/templates/skeleton/web/platform/confirm.html` | herança, trilha | Confirmação |
| `skeleton/web/templates/skeleton/web/platform/form.html` | herança, form, trilha | Cadastro · Escolha de armazenamento |
| `skeleton/web/templates/skeleton/web/platform/insights.html` | herança, tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/instance-changes.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/platform/instance-setting-line.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/instance-settings.html` | form, expansão, seletor, retorno¹ | Composição |
| `skeleton/web/templates/skeleton/web/platform/instance.html` | herança, form, seletor, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/jobs.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/nodes-credential.html` | herança, form, trilha | Cadastro · Escolha de armazenamento |
| `skeleton/web/templates/skeleton/web/platform/nodes-join-code.html` | herança, trilha | Composição |
| `skeleton/web/templates/skeleton/web/platform/nodes-join.html` | herança, form, trilha | Cadastro · Escolha de armazenamento |
| `skeleton/web/templates/skeleton/web/platform/nodes-panel.html` | tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/nodes.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/platform/overview.html` | herança, tabela, trilha | Lista |
| `skeleton/web/templates/skeleton/web/platform/search-results.html` | herança, form, tabela, trilha | Busca da plataforma |
| `skeleton/web/templates/skeleton/web/platform/search.html` | form | Busca da plataforma |
| `skeleton/web/templates/skeleton/web/platform/suite_availability.html` | herança, form, tabela, trilha, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/suite_grant.html` | herança, form, trilha, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/platform/update-notice.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/user.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/platform/users.html` | herança, tabela | Lista |

## Agenda (1)

Distinguir horário local e fuso da organização e mostrar a consequência de uma mudança antes de salvar.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/contrib/calendar/templates/skeleton_calendar/settings.html` | herança, form, trilha | Formulário |

## Ajuda (7)

Mostrar assunto e artigo atual, preservar a página de origem e oferecer busca sem resultados com termo editável.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/contrib/helpcenter/templates/skeleton_helpcenter/article-list.html` | — | Composição |
| `skeleton/contrib/helpcenter/templates/skeleton_helpcenter/article.html` | herança, trilha, retorno¹ | Composição |
| `skeleton/contrib/helpcenter/templates/skeleton_helpcenter/category.html` | herança, trilha | Composição |
| `skeleton/contrib/helpcenter/templates/skeleton_helpcenter/home.html` | herança, trilha | Composição |
| `skeleton/contrib/helpcenter/templates/skeleton_helpcenter/page.html` | herança | Composição |
| `skeleton/contrib/helpcenter/templates/skeleton_helpcenter/search-form.html` | form | Formulário |
| `skeleton/contrib/helpcenter/templates/skeleton_helpcenter/search.html` | herança, trilha | Busca |

## Anexos, comentários e transferências (4)

Preservar o contexto do registro e distinguir envio em curso de conclusão. Informar indisponibilidade e nova tentativa.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/comments/templates/skeleton/comments/panel.html` | form, expansão | Formulário |
| `skeleton/files/templates/skeleton/files/attachments_panel.html` | form, tabela | Lista |
| `skeleton/transfer/templates/skeleton/transfer/import.html` | herança, form, trilha | Formulário |
| `skeleton/transfer/templates/skeleton/transfer/list.html` | herança, tabela, trilha | Lista |

## Aparência (4)

Distinguir prévia de publicação. Verificar logo, contraste e foco nos dois modos antes de aplicar o tema.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/web/platform/appearance/export.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/platform/appearance/index.html` | herança, form, tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/appearance/preview.html` | herança, tabela, seletor, trilha, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/appearance/theme_form.html` | herança, form, trilha | Formulário |

## Atendimento (6)

Manter o código e a situação na conversa. Separar fila da plataforma de chamados pessoais e explicitar quem receberá a resposta.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/contrib/support/templates/skeleton_support/home.html` | herança, tabela, trilha | Lista |
| `skeleton/contrib/support/templates/skeleton_support/new.html` | herança, form, trilha | Formulário |
| `skeleton/contrib/support/templates/skeleton_support/platform_queue.html` | herança, tabela, trilha | Lista |
| `skeleton/contrib/support/templates/skeleton_support/platform_ticket.html` | herança, trilha | Composição |
| `skeleton/contrib/support/templates/skeleton_support/ticket-body.html` | form | Formulário |
| `skeleton/contrib/support/templates/skeleton_support/ticket.html` | herança, tabela, trilha | Lista |

## Atualizações (40)

Distinguir diagnóstico, revisão, aprovação e execução. Informar versão de origem, destino e último estado seguro ao retomar.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/web/platform/updates/agent-first.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/platform/updates/agent-manual.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/agent-package.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/platform/updates/agent-settings-panel.html` | form, tabela, expansão, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/agent-settings.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/agent-wait.html` | herança, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/apps-area.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/apps-panel.html` | form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/base.html` | herança, trilha | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/check-button.html` | form | Formulário |
| `skeleton/web/templates/skeleton/web/platform/updates/check-status.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/cluster-panel.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/diagnostics-panel.html` | tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/diagnostics.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/digest.html` | herança, form, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/web/platform/updates/logs-panel.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/logs.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/operation.html` | herança, form, expansão, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/operations.html` | herança, tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/path.html` | form, seletor | Formulário |
| `skeleton/web/templates/skeleton/web/platform/updates/pending.html` | form, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/web/platform/updates/plan-details.html` | tabela, expansão | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/plan-summary.html` | retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/plan.html` | herança, form, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/plan_manual.html` | herança, form, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/platform-panel.html` | form, tabela, expansão, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/platform.html` | herança, tabela, expansão | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/preview.html` | herança, form, expansão, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/prune-panel.html` | tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/prune.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/publishers.html` | herança, form, tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/rescue-code.html` | herança, estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/rescue-panel.html` | form, tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/rescue.html` | herança, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/platform/updates/set-change.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/set-step-button.html` | form | Formulário |
| `skeleton/web/templates/skeleton/web/platform/updates/sources.html` | herança, form, tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/updates/state.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/updates/suite-card.html` | form | Formulário |
| `skeleton/web/templates/skeleton/web/platform/updates/upload.html` | herança, form | Formulário |

## Cobrança (8)

Comparar pacote, período e custo antes da confirmação. Destacar unidade, próximo vencimento e alcance da mudança.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/web/billing.html` | herança, form, tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/billing_addon_extras.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/billing_confirm.html` | herança, form, trilha | Confirmação |
| `skeleton/web/templates/skeleton/web/billing_package.html` | herança, form, trilha, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/web/consumption.html` | herança, form, tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/billing.html` | herança, form, tabela, expansão, trilha | Lista |
| `skeleton/web/templates/skeleton/web/platform/organization_billing.html` | herança, form, tabela, trilha | Lista |
| `skeleton/web/templates/skeleton/web/platform/packages.html` | herança, form, tabela, expansão, trilha, retorno¹, estado anunciado | Trilha |

## Configuração da organização (10)

Manter contexto, indicar configurações herdadas e explicar bloqueios antes dos campos.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/web/organization_icon.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/organization_logo.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/organization_security.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/organization_settings.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/organization_slug.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/settings/business_hours.html` | tabela | Lista |
| `skeleton/web/templates/skeleton/web/settings/holidays.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/settings/hub.html` | herança, trilha | Composição |
| `skeleton/web/templates/skeleton/web/settings/membership.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/site_domains.html` | herança, form, tabela | Lista |

## Conta e identidade (35)

Identificar o método de acesso e oferecer recuperação pertinente. Não ecoar códigos ou senhas após uma falha.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/notifications/templates/account/notification_preference_cell.html` | seletor | Composição |
| `skeleton/notifications/templates/account/notification_preferences.html` | herança, form, tabela, estado anunciado | Ação reversível |
| `skeleton/web/templates/account/base_entrance.html` | herança | Composição |
| `skeleton/web/templates/account/base_manage.html` | herança | Composição |
| `skeleton/web/templates/account/connected_devices.html` | herança, tabela | Lista |
| `skeleton/web/templates/account/email.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/account/external_invitation.html` | herança, form | Formulário |
| `skeleton/web/templates/account/external_invitation_accepted.html` | herança | Composição |
| `skeleton/web/templates/account/invitation.html` | herança, form, estado anunciado | Formulário |
| `skeleton/web/templates/account/invitation_invalid.html` | herança | Composição |
| `skeleton/web/templates/account/ldap_login.html` | herança, form, retorno¹ | Trilha |
| `skeleton/web/templates/account/login.html` | herança, form | Formulário |
| `skeleton/web/templates/account/password_reset_done.html` | herança | Composição |
| `skeleton/web/templates/account/password_reset_from_key_done.html` | herança | Composição |
| `skeleton/web/templates/account/profile.html` | herança, form | Formulário |
| `skeleton/web/templates/account/reauthenticate.html` | herança | Composição |
| `skeleton/web/templates/account/reauthenticate_continue.html` | herança | Composição |
| `skeleton/web/templates/account/signup.html` | herança, form | Formulário |
| `skeleton/web/templates/account/signup_closed.html` | herança | Composição |
| `skeleton/web/templates/account/verification_sent.html` | herança | Composição |
| `skeleton/web/templates/idp/oidc/base.html` | herança | Composição |
| `skeleton/web/templates/mfa/base_entrance.html` | herança | Composição |
| `skeleton/web/templates/mfa/base_manage.html` | herança | Composição |
| `skeleton/web/templates/mfa/reauthenticate.html` | herança | Composição |
| `skeleton/web/templates/mfa/recovery_codes/index.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/identity.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/platform/identity_provider.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/platform/identity_providers.html` | herança, tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/privacy.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/privacy.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/signup.html` | herança, form, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/web/signup_summary.html` | — | Composição |
| `skeleton/web/templates/socialaccount/base_entrance.html` | herança | Composição |
| `skeleton/web/templates/socialaccount/base_manage.html` | herança | Composição |
| `skeleton/web/templates/socialaccount/login.html` | herança, form, retorno¹ | Trilha |

## Contabilidade (3)

Mostrar conta, moeda e contexto da organização. Manter o caminho de volta quando uma configuração estiver incompleta.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/contrib/ledger/templates/skeleton_ledger/accounts.html` | herança, form, tabela, seletor, trilha | Lista |
| `skeleton/contrib/ledger/templates/skeleton_ledger/bad_request.html` | herança, retorno¹ | Trilha |
| `skeleton/contrib/ledger/templates/skeleton_ledger/settings.html` | herança, form, tabela, trilha | Lista |

## Controles (23)

Reutilizar o estado de foco e os tokens do tema. Associar erros e ajuda ao campo e preservar os nomes acessíveis dos controles.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/allauth/elements/alert.html` | estado anunciado | Composição |
| `skeleton/web/templates/allauth/elements/badge.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/button.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/button_group.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/details.html` | expansão | Composição |
| `skeleton/web/templates/allauth/elements/field.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/fields.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/form.html` | form | Formulário |
| `skeleton/web/templates/allauth/elements/h1.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/h2.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/hr.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/p.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/panel.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/provider.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/provider_list.html` | — | Composição |
| `skeleton/web/templates/allauth/elements/table.html` | tabela | Lista |
| `skeleton/web/templates/skeleton/web/widgets/choice_card_option.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/widgets/choice_cards.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/widgets/markdown_textarea.html` | diálogo, estado anunciado | Diálogo de link · Diálogo da imagem |
| `skeleton/web/templates/skeleton_crud/field.html` | — | Composição |
| `skeleton/web/templates/skeleton_crud/layout/section.html` | — | Composição |
| `skeleton/web/templates/skeleton_crud/value.html` | — | Composição |
| `skeleton/web/templates/skeleton_crud/whole_uni_form.html` | — | Composição |

## Documentos (8)

Distinguir modelo, prévia e documento emitido. Mostrar o registro de origem e oferecer nova tentativa para falha de geração.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/documents/templates/skeleton/documents/document.html` | herança, trilha, estado anunciado | Composição |
| `skeleton/documents/templates/skeleton/documents/issue.html` | herança, form, trilha, retorno¹, estado anunciado | Trilha |
| `skeleton/documents/templates/skeleton/documents/panel.html` | tabela | Lista |
| `skeleton/documents/templates/skeleton/documents/templates/duplicate.html` | herança, form, trilha | Formulário |
| `skeleton/documents/templates/skeleton/documents/templates/form.html` | herança, form, expansão, trilha | Formulário |
| `skeleton/documents/templates/skeleton/documents/templates/image.html` | herança, form, trilha | Formulário |
| `skeleton/documents/templates/skeleton/documents/templates/list.html` | herança, form, tabela | Lista |
| `skeleton/documents/templates/skeleton/documents/templates/preview.html` | herança, trilha, retorno¹, estado anunciado | Trilha |

## Email (7)

Informar o evento e o contexto no assunto. Conduzir a um destino identificável, sem depender de recursos interativos do aplicativo.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/notifications/templates/notifications/default/body.en.html` | herança | Composição |
| `skeleton/notifications/templates/notifications/default/body.html` | herança | Composição |
| `skeleton/notifications/templates/notifications/digest/body.en.html` | herança | Composição |
| `skeleton/notifications/templates/notifications/digest/body.html` | herança | Composição |
| `skeleton/tenancy/templates/skeleton/tenancy/external_invitation/body.html` | herança | Composição |
| `skeleton/tenancy/templates/skeleton/tenancy/invitation/body.html` | herança | Composição |
| `skeleton/web/templates/skeleton/email/base.html` | tabela | Lista |

## Erros e manutenção (8)

Indicar a saída possível, a origem segura e um código de referência. Evitar detalhes internos do erro.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/400.html` | herança | Composição |
| `skeleton/web/templates/403.html` | herança | Composição |
| `skeleton/web/templates/403_csrf.html` | herança | Composição |
| `skeleton/web/templates/404.html` | herança | Composição |
| `skeleton/web/templates/500.html` | herança | Composição |
| `skeleton/web/templates/skeleton/maintenance.html` | trilha, estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/error.html` | herança, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/error_base.html` | — | Composição |

## Instalação (11)

Mostrar trilha, passo e pré-requisitos. Separar testar, salvar e reiniciar, informando como retomar.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/setup/base.html` | trilha | Composição |
| `skeleton/web/templates/skeleton/setup/done.html` | herança | Composição |
| `skeleton/web/templates/skeleton/setup/fields.html` | expansão | Composição |
| `skeleton/web/templates/skeleton/setup/finish.html` | herança, form, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/setup/overview.html` | herança, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/setup/restart_commands.html` | — | Composição |
| `skeleton/web/templates/skeleton/setup/restarting.html` | — | Composição |
| `skeleton/web/templates/skeleton/setup/step.html` | herança, form, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/setup/storage_fields.html` | — | Composição |
| `skeleton/web/templates/skeleton/setup/token.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/setup_wizard_step.html` | herança, trilha | Composição |

## Integrações (14)

Exibir escopo e validade antes da emissão. Separar a visualização única de segredo do histórico com identificador parcial.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/integrations/templates/skeleton/integrations/public_links/invalid.html` | herança | Composição |
| `skeleton/integrations/templates/skeleton/integrations/tokens/_token_table.html` | tabela | Lista |
| `skeleton/integrations/templates/skeleton/integrations/tokens/issued.html` | herança, trilha | Composição |
| `skeleton/integrations/templates/skeleton/integrations/tokens/personal.html` | herança, form | Formulário |
| `skeleton/integrations/templates/skeleton/integrations/tokens/service_account.html` | herança, form, trilha | Formulário |
| `skeleton/integrations/templates/skeleton/integrations/tokens/service_accounts.html` | herança, form, tabela | Lista |
| `skeleton/integrations/templates/skeleton/integrations/webhooks/deliveries.html` | herança, form, tabela, trilha | Lista |
| `skeleton/integrations/templates/skeleton/integrations/webhooks/form.html` | herança, form, trilha | Formulário |
| `skeleton/integrations/templates/skeleton/integrations/webhooks/list.html` | herança, tabela | Lista |
| `skeleton/integrations/templates/skeleton/integrations/webhooks/secret.html` | herança, trilha | Composição |
| `skeleton/web/templates/skeleton/web/platform/api_client.html` | herança, form, tabela, trilha, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/api_clients.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/native_clients.html` | herança, form, tabela, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/platform/remote_instances.html` | herança, form, tabela, trilha, estado anunciado | Lista |

## Notificações (15)

Distinguir aviso pessoal, comunicado e preferência. Explicar canais obrigatórios e manter o estado quando o envio falhar.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/notifications/templates/skeleton/notifications/inbox.html` | herança, form, tabela, trilha | Lista |
| `skeleton/notifications/templates/skeleton/notifications/settings/confirm.html` | herança, form, trilha | Confirmação |
| `skeleton/notifications/templates/skeleton/notifications/settings/detail.html` | herança, form, trilha | Formulário |
| `skeleton/notifications/templates/skeleton/notifications/settings/list.html` | herança, tabela | Lista |
| `skeleton/notifications/templates/skeleton/notifications/unavailable.html` | herança, trilha, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/pages/block-notifications.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/notifications/_tabs.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/notifications/announcement_form.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/platform/notifications/announcement_sent.html` | herança, trilha | Composição |
| `skeleton/web/templates/skeleton/web/platform/notifications/announcements.html` | herança, tabela, trilha | Lista |
| `skeleton/web/templates/skeleton/web/platform/notifications/confirm.html` | herança, form, trilha | Confirmação |
| `skeleton/web/templates/skeleton/web/platform/notifications/inbox.html` | herança, form, tabela, trilha | Lista |
| `skeleton/web/templates/skeleton/web/platform/notifications/notice.html` | herança, trilha, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/platform/notifications/type.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/platform/notifications/types.html` | herança, form, tabela, trilha | Lista |

## Organizações e armazenamento (11)

Preservar organização e aba na trilha. Separar consulta e ajuste e indicar política aplicada ou herdada.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/web/platform/domains.html` | herança, tabela | Lista |
| `skeleton/web/templates/skeleton/web/platform/organization-nav.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/platform/organization.html` | herança, form, tabela, seletor, trilha, estado anunciado | Detalhe com linha do tempo |
| `skeleton/web/templates/skeleton/web/platform/organization_app_configuration.html` | herança, form, trilha, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/platform/organization_bundle.html` | herança, form, trilha, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/web/platform/organization_limits.html` | herança, form, tabela, trilha, retorno¹, estado anunciado | Limites |
| `skeleton/web/templates/skeleton/web/platform/organization_policy.html` | herança, form, tabela, trilha, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/organization_settings.html` | herança, form, tabela, trilha, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/organizations.html` | herança, tabela, estado anunciado | Lista com dados · Primeiro uso · Busca sem resultados |
| `skeleton/web/templates/skeleton/web/platform/storage_location.html` | herança, form, trilha, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/platform/storage_locations.html` | herança, tabela | Lista |

## Peças compartilhadas (66)

Testar dentro da página hospedeira nos dois temas. Manter foco e ordem de leitura quando uma área muda de estado.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/web/components/account-sidebar.html` | expansão | Menu de contexto |
| `skeleton/web/templates/skeleton/web/components/apps-getting-started.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/audit-filters.html` | form, expansão, seletor | Formulário |
| `skeleton/web/templates/skeleton/web/components/audit-table.html` | tabela | Lista |
| `skeleton/web/templates/skeleton/web/components/avatar.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/breadcrumbs.html` | trilha | Composição |
| `skeleton/web/templates/skeleton/web/components/category.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/confirm-card.html` | form | Confirmação |
| `skeleton/web/templates/skeleton/web/components/context-platform-link.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/cursor-pagination.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/danger-zone.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/day-timeline.html` | expansão | Composição |
| `skeleton/web/templates/skeleton/web/components/deferred-error.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/components/deferred-region.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/components/distribution.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/drawer-quick.html` | — | Celular · gaveta |
| `skeleton/web/templates/skeleton/web/components/drawer-toggle.html` | — | Celular · gaveta |
| `skeleton/web/templates/skeleton/web/components/empty-row.html` | — | Primeiro uso · Busca sem resultados |
| `skeleton/web/templates/skeleton/web/components/empty-state.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/error-summary.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/components/filter-chips.html` | retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/components/filters.html` | form, expansão | Formulário |
| `skeleton/web/templates/skeleton/web/components/flow-steps.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/font-preload.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/form-errors.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/components/form-field-note.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/form-field.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/form-fields.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/header-menus.html` | form | Menu da conta |
| `skeleton/web/templates/skeleton/web/components/html-fragment.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/icon-button.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/icon.html` | retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/components/instance-logo.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/limit_meter.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/components/link-tabs.html` | expansão | Mais abas |
| `skeleton/web/templates/skeleton/web/components/live-status.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/messages.html` | form, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/web/components/missing-prerequisite.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/components/model-groups.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/operation-status.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/components/org-sidebar.html` | expansão, retorno¹ | Menu de contexto |
| `skeleton/web/templates/skeleton/web/components/palette-recent.html` | form, estado anunciado | Acessos recentes |
| `skeleton/web/templates/skeleton/web/components/palette-results.html` | — | Busca global |
| `skeleton/web/templates/skeleton/web/components/palette.html` | form, diálogo, estado anunciado | Busca global · Acessos recentes |
| `skeleton/web/templates/skeleton/web/components/person-cell.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/platform-sidebar.html` | expansão | Menu de contexto |
| `skeleton/web/templates/skeleton/web/components/recent-list.html` | form | Acessos recentes |
| `skeleton/web/templates/skeleton/web/components/record-table.html` | tabela | Lista |
| `skeleton/web/templates/skeleton/web/components/seal-box.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/search-field.html` | form, estado anunciado | Formulário |
| `skeleton/web/templates/skeleton/web/components/segmented.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/settings-eyebrow.html` | trilha | Composição |
| `skeleton/web/templates/skeleton/web/components/settings-tabs.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/setup-wizard-card.html` | trilha | Composição |
| `skeleton/web/templates/skeleton/web/components/stat.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/tabs.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/timeline.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/toolbar.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/components/value-grid.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/slots/action.html` | form | Formulário |
| `skeleton/web/templates/skeleton/web/slots/highlight.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/slots/notice.html` | estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/slots/panel.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/slots/tab.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/slots/tone.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/slots/unavailable.html` | estado anunciado | Composição |

## Portal e páginas (18)

Separar conteúdo externo da edição e sinalizar prévia. Ocultar controles administrativos na versão pública.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/portal/base.html` | form | Formulário |
| `skeleton/web/templates/skeleton/portal/home.html` | herança | Composição |
| `skeleton/web/templates/skeleton/portal/organization.html` | herança, trilha | Composição |
| `skeleton/web/templates/skeleton/portal/unavailable.html` | herança, estado anunciado | Composição |
| `skeleton/web/templates/skeleton/web/external/admin.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/pages/block-apps.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/pages/block-contact.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/pages/block-hero.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/pages/block-links.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/pages/block-tasks.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/pages/block-text.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/pages/block-widget.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/pages/blocks.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/pages/editor-block.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/pages/editor-delete.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/pages/editor.html` | herança, form, tabela, seletor, trilha, estado anunciado | Lista |
| `skeleton/web/templates/skeleton/web/pages/public.html` | herança, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/pages/widget-unavailable.html` | estado anunciado | Composição |

## Processos (11)

Identificar processo e etapa junto à tarefa. Separar ações disponíveis, histórico e impedimentos.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/flows/templates/skeleton/flows/_nav.html` | — | Composição |
| `skeleton/flows/templates/skeleton/flows/diagram.html` | — | Composição |
| `skeleton/flows/templates/skeleton/flows/draft.html` | herança, form, tabela, trilha | Lista |
| `skeleton/flows/templates/skeleton/flows/drafts.html` | herança, form, tabela, trilha | Lista |
| `skeleton/flows/templates/skeleton/flows/global_tasks.html` | herança, tabela, trilha | Lista |
| `skeleton/flows/templates/skeleton/flows/instance.html` | herança, form, tabela, confirmação, trilha | Suspender |
| `skeleton/flows/templates/skeleton/flows/instances.html` | herança, tabela, trilha | Lista |
| `skeleton/flows/templates/skeleton/flows/operations.html` | herança, form, tabela, seletor, trilha | Lista |
| `skeleton/flows/templates/skeleton/flows/operations_tasks.html` | tabela | Lista |
| `skeleton/flows/templates/skeleton/flows/task.html` | herança, form, trilha, retorno¹ | Confirmação |
| `skeleton/flows/templates/skeleton/flows/tasks.html` | herança, tabela, trilha | Lista |

## Área de trabalho e registros (15)

Preservar consulta e página ao abrir e fechar um detalhe. Manter o registro selecionado na trilha.

| Arquivo | Marcas locais | Padrão para conferir |
|---|---|---|
| `skeleton/web/templates/skeleton/web/application_admin.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/applications.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/audit.html` | herança, form, tabela | Lista |
| `skeleton/web/templates/skeleton/web/base.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/catalog.html` | herança | Composição |
| `skeleton/web/templates/skeleton/web/confirm.html` | herança, trilha | Confirmação |
| `skeleton/web/templates/skeleton/web/dashboard.html` | herança, trilha, retorno¹, estado anunciado | Trilha |
| `skeleton/web/templates/skeleton/web/detail.html` | herança, trilha | Detalhe com linha do tempo |
| `skeleton/web/templates/skeleton/web/form.html` | herança, form, trilha | Formulário |
| `skeleton/web/templates/skeleton/web/fragment-page.html` | herança, retorno¹ | Trilha |
| `skeleton/web/templates/skeleton/web/home.html` | herança, form | Formulário |
| `skeleton/web/templates/skeleton/web/pagination.html` | — | Composição |
| `skeleton/web/templates/skeleton/web/records.html` | herança, form, expansão, trilha | Painel de menu · Tabela/Projetos |
| `skeleton/web/templates/skeleton/web/reference_picker.html` | herança, tabela, retorno¹, estado anunciado | Referência · Com dados e Vazia |
| `skeleton/web/templates/skeleton/web/search.html` | herança, form | Busca global · Acessos recentes |
