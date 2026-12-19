"""Reusable composites for the web shell, forms, filtered lists and contextual actions."""

from __future__ import annotations

from components import box, comp_props, shadow
from figcraft_script import var


def field(s, lib, parent, label, value, help_text="", state="Preenchido", **size):
    return s.instance(
        lib["Campo de texto"],
        parent,
        **(size or {"sizingH": "fill"}),
        props={
            "Rótulo": label,
            "Valor": value,
            "Estado": state,
            "Mostrar ajuda": bool(help_text),
            "Ajuda": help_text or " ",
        },
    )


def segmented(s, lib, parent, labels, active):
    track = box(s, parent, "Visões", fill="base/wash", radius=8, gap=4, pad=4)
    for label in labels:
        s.instance(
            lib["Opção do segmentado"],
            track,
            props={"Rótulo": label, "Estado": "Ativa" if label == active else "Inativa"},
        )


def actions(s, lib, icons, parent, label, symbol):
    bar = box(s, parent, "Ações", main="max", gap=12, pad=[12, 0, 0, 0], sizing=("fill", "hug"))
    for text, kind, ic in (("Cancelar", "Secundário", "close"), (label, "Primário", symbol)):
        s.instance(lib["Botão"], bar, props={"Rótulo": text, "Tipo": kind, "Mostrar ícone": True, "Ícone": icons[ic]})


def composites(s, lib, icons, parent):
    def projects(main):
        for i, values in enumerate(
            (
                ("Projeto", "Responsável", "Atualizado em"),
                ("Relatório Norte", "Ana Exemplo", "14 dez 2026"),
                ("Revisão de contratos", "Camila Exemplo", "10 dez 2026"),
            )
        ):
            row = box(s, main, "Projeto" if i else "Colunas", sizing=("fill", "hug"))
            for value in values:
                if i:
                    s.instance(lib["Célula"], row, sizingH="fill", props={"Tipo": "Texto", "Texto": value})
                else:
                    s.instance(lib["Célula de cabeçalho"], row, sizingH="fill", props={"Rótulo": value})
        return {}

    lib["Lista de projetos"] = s.single(
        parent,
        "Tabela/Projetos",
        projects,
        description="records.html · registros da organização com ações no menu da tabela.",
        **comp_props(
            layout="vertical",
            fill="base/card",
            stroke="base/line",
            radius=12,
            clip=True,
            sizing=("fixed", "hug"),
            width=720,
        ),
    )

    def floating(key, name, build, width, description, **props):
        lib[key] = s.single(
            parent,
            name,
            build,
            description=description,
            **props,
            **comp_props(
                fill="base/card",
                stroke="base/line",
                radius=12,
                layout="vertical",
                gap=12,
                pad=16,
                align="min",
                sizing=("fixed", "hug"),
                width=width,
            ),
        )
        shadow(s, lib[key])

    def option(main, label, symbol):
        s.instance(lib["Item de menu"], main, props={"Rótulo": label, "Ícone": icons[symbol]}, sizingH="fill")

    def scheme(active):
        def build(main):
            for name, symbol in (("Claro", "sun"), ("Escuro", "moon"), ("Sistema", "computer")):
                chosen = active == name
                cell = box(
                    s,
                    main,
                    name,
                    layout="vertical",
                    gap=4,
                    pad=8,
                    align="center",
                    main="center",
                    radius=6,
                    fill="base/card" if chosen else None,
                    sizing=("fill", "fixed"),
                    height=60,
                )
                if chosen:
                    shadow(s, cell, "Sombra/Cartão")
                s.instance(icons[symbol, 20], cell, modes={"Ícone": "Link" if chosen else "Secundário"})
                s.text(cell, name, "Texto/Rótulo", "tema/link" if chosen else "base/strong", name="Tema")
            return {}

        return ({"Opção": active}, build)

    lib["Tema da interface"], _ = s.variant_set(
        parent,
        "Preferências/Tema",
        [scheme(t) for t in ("Claro", "Escuro", "Sistema")],
        columns=3,
        description="scheme-options · três colunas de mesma largura em qualquer contêiner.",
        **comp_props(fill="base/wash", radius=8, gap=4, pad=4, sizing=("fixed", "hug"), width=280),
    )

    def account(main):
        user = s.text(main, "Luísa Martins", "Texto/Corpo forte", name="Pessoa")
        email = s.text(main, "luisa@example.com", "Texto/Apoio", "base/secondary", name="Email")
        option(main, "Minha conta", "user")
        s.instance(lib["Separador"], main, sizingH="fill")
        s.text(main, "Tema", "Texto/Rótulo", "base/secondary")
        s.instance(lib["Tema da interface"], main, sizingH="fill", props={"Opção": "Sistema"})
        s.instance(lib["Separador"], main, sizingH="fill")
        option(main, "Sair", "logout")
        return {"Pessoa": user, "Email": email}

    floating(
        "Menu da conta",
        "Menu/Conta",
        account,
        312,
        "header-menus.html · preferência de tema e sessão.",
        text_props=["Pessoa", "Email"],
    )

    def reference(main):
        row = box(s, main, "Identificação", layout="vertical", gap=4, sizing=("fill", "hug"), align="min")
        label = s.text(
            row, "Cadastro de parceiros", "Texto/Corpo forte", name="Nome", sizingH="fill", textAutoResize="height"
        )
        code = s.text(
            row, "00000000-0000-4000-8000-000000000001", "Texto/Código", "base/secondary", name="Identificador"
        )
        s.instance(lib["Botão"], main, props={"Tipo": "Secundário", "Rótulo": "Usar referência"})
        return {"Registro": label, "Identificador": code}

    lib["Referência"] = s.single(
        parent,
        "Tabela/Referência",
        reference,
        text_props=["Registro", "Identificador"],
        description="reference_picker.html · o nome vem antes do identificador que pode ser copiado.",
        **comp_props(fill="base/card", gap=16, pad=16, sizing=("fixed", "hug"), width=690),
    )

    def picker(empty):
        def build(main):
            s.instance(lib["Trilha"], main, props={"Nível 1": "Dados", "Nível 2": "Formulário", "Atual": "Referência"})
            title = s.text(main, "Escolher referência", "Título/Página", "base/heading", name="Título")
            hint = s.text(
                main, "A escolha volta ao campo Projeto.", "Texto/Descrição", "base/secondary", name="Destino"
            )
            table = box(
                s,
                main,
                "Referências",
                layout="vertical",
                fill="base/card",
                stroke="base/line",
                radius=12,
                align="min",
                sizing=("fill", "hug"),
                clip=True,
            )
            head = box(s, table, "Cabeçalho", fill="base/table-head", pad=[12, 16, 12, 16], sizing=("fill", "hug"))
            s.text(
                head, "Registro", "Texto/Cabeçalho de tabela", "base/strong", sizingH="fill", textAutoResize="height"
            )
            s.text(head, "Seleção", "Texto/Cabeçalho de tabela", "base/strong")
            if empty:
                s.instance(
                    lib["Linha vazia"],
                    table,
                    sizingH="fill",
                    props={
                        "Mostrar ação": False,
                        "Mensagem": "Nenhuma referência disponível",
                        "Próximo passo": "Você só vê os registros que pode consultar nesta organização.",
                    },
                )
            else:
                for i, name in enumerate(
                    ("Ampliação da biblioteca", "Cadastro de parceiros", "Integração da equipe"), 1
                ):
                    if i > 1:
                        s.node("rectangle", table, "Divisória", height=1, sizingH="fill", fill=var("base/line"))
                    s.instance(
                        lib["Referência"],
                        table,
                        sizingH="fill",
                        props={"Registro": name, "Identificador": f"00000000-0000-4000-8000-{i:012d}"},
                    )
            s.instance(
                lib["Botão"],
                main,
                props={
                    "Tipo": "Secundário",
                    "Rótulo": "Voltar ao formulário",
                    "Mostrar ícone": True,
                    "Ícone": icons["arrow-left"],
                },
            )
            return {"Título": title, "Destino": hint}

        return ({"Conteúdo": "Vazia" if empty else "Com dados"}, build)

    lib["Seletor de referência"], _ = s.variant_set(
        parent,
        "Sobreposição/Referência",
        [picker(False), picker(True)],
        columns=2,
        text_props=["Título", "Destino"],
        description="Janela de referência de 760 × 650. Sem popup, a mesma seleção abre em página.",
        **comp_props(
            fill="base/ground",
            layout="vertical",
            gap=16,
            pad=32,
            align="min",
            sizing=("fixed", "fixed"),
            width=760,
            height=650,
        ),
    )

    def context(main):
        s.text(main, "Plataforma", "Texto/Rótulo", "base/secondary")
        option(main, "Administração · atual", "check")
        s.instance(lib["Separador"], main, sizingH="fill")
        s.text(main, "Organizações", "Texto/Rótulo", "base/secondary")
        links = box(s, main, "Vínculos", layout="vertical", align="min", sizing=("fill", "hug"))
        option(links, "Ateliê Norte", "building")
        option(links, "Casa Botânica", "building")
        s.cmd("component.makeSlot", {"id": links, "name": "Vínculos"})
        return {}

    floating("Menu de contexto", "Menu/Contexto", context, 304, "org-switcher · somente vínculos acessíveis.")

    def links(main):
        s.text(main, "Inserir link", "Título/Bloco")
        field(s, lib, main, "Texto", "Consultar a documentação")
        field(s, lib, main, "Endereço", "https://example.com/ajuda", "Use HTTPS ou um caminho local.", "Foco")
        actions(s, lib, icons, main, "Inserir link", "link")
        return {}

    floating(
        "Diálogo de link",
        "Sobreposição/Link",
        links,
        480,
        "markdown_textarea.html · ao fechar, devolver o foco ao editor.",
    )

    def more(main):
        option(main, "Fontes", "globe")
        option(main, "Publicadores", "shield")
        option(main, "Resgate", "lifebuoy")
        return {}

    floating("Mais abas", "Menu/Mais abas", more, 252, "link-tabs.html · manter a aba atual visível.")

    def prompt(main):
        title = s.text(main, "Suspender o processo?", "Título/Bloco", name="Pergunta")
        text = s.text(
            main,
            "As tarefas abertas ficarão pausadas até você retomar o processo. Os dados serão preservados.",
            "Texto/Corpo",
            name="Consequência",
            sizingH="fill",
            textAutoResize="height",
        )
        row = box(s, main, "Decisão", gap=12, pad=[12, 4, 4, 4], main="max", sizing=("fill", "hug"))
        s.instance(
            lib["Botão"],
            row,
            props={
                "Rótulo": "Cancelar",
                "Tipo": "Secundário",
                "Estado": "Foco",
                "Mostrar ícone": True,
                "Ícone": icons["close"],
            },
        )
        s.instance(
            lib["Botão"],
            row,
            props={
                "Rótulo": "Suspender processo",
                "Tipo": "Primário",
                "Mostrar ícone": True,
                "Ícone": icons["no-symbol"],
            },
        )
        return {"Pergunta": title, "Consequência": text}

    floating(
        "Suspender",
        "Sobreposição/Suspender processo",
        prompt,
        488,
        "flows/instance.html · confirmação curta com foco em Cancelar.",
        text_props=["Pergunta", "Consequência"],
    )

    def mobile_row(main):
        row = box(s, main, "Identificação", gap=8, sizing=("fill", "hug"))
        name = s.text(
            row, "Ateliê Norte", "Texto/Link", "tema/link", name="Nome", sizingH="fill", textAutoResize="height"
        )
        s.instance(lib["Pílula de estado"], row, props={"Tom": "Feito", "Rótulo": "Ativa"})
        slug = s.text(main, "atelie-norte", "Texto/Apoio", "base/secondary", name="Identificador")
        date = s.text(main, "Criada em 14 dez 2026", "Texto/Apoio", "base/secondary", name="Data")
        return {"Nome": name, "Identificador": slug, "Data": date}

    lib["Registro móvel"] = s.single(
        parent,
        "Tabela/Registro móvel",
        mobile_row,
        description="table-stack · preservar nome, identificador, situação e data.",
        text_props=["Nome", "Identificador", "Data"],
        **comp_props(
            fill="base/card", layout="vertical", gap=4, pad=16, align="min", sizing=("fixed", "hug"), width=342
        ),
    )

    def support(main):
        label = s.text(main, "Depois do cadastro", "Título/Bloco", name="Título")
        body = s.text(
            main,
            "A pessoa indicada poderá gerenciar os acessos e configurar a organização.",
            "Texto/Corpo",
            "base/secondary",
            name="Orientação",
            sizingH="fill",
            textAutoResize="height",
        )
        return {"Título": label, "Orientação": body}

    lib["Apoio"] = s.single(
        parent,
        "Formulário/Apoio",
        support,
        description="with-aside · texto complementar, sem campos obrigatórios.",
        text_props=["Título", "Orientação"],
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=12,
            pad=20,
            align="min",
            sizing=("fixed", "hug"),
            width=344,
        ),
    )

    def registration(state):
        def build(main):
            if state == "Erro":
                s.instance(
                    lib["Mensagem"],
                    main,
                    sizingH="fill",
                    props={
                        "Tom": "Erro",
                        "Título": "Revise o identificador para continuar",
                        "Texto": "Escolha um identificador disponível.",
                        "Mostrar texto": True,
                    },
                )
            s.text(main, "Identificação", "Título/Seção")
            narrow = state == "Celular"
            row = box(
                s,
                main,
                "Identificação da organização",
                layout="vertical" if narrow else "horizontal",
                gap=16,
                align="min",
                sizing=("fill", "hug"),
            )
            field(s, lib, row, "Nome", "Ateliê Norte")
            if state == "Erro":
                field(s, lib, row, "Identificador", "atelie-norte", "Já existe. Tente atelie-norte-sp.", "Erro")
            else:
                field(s, lib, row, "Identificador", "atelie-norte-sp", "Aparece no endereço da organização.")
            s.instance(lib["Separador"], main, sizingH="fill")
            s.text(main, "Administração", "Título/Seção")
            field(
                s,
                lib,
                main,
                "Email do administrador inicial",
                "camila@example.com",
                "Use o email de uma pessoa com conta ativa.",
            )
            s.instance(
                lib["Lista de escolha"],
                main,
                sizingH="fill",
                props={
                    "Rótulo": "Local de armazenamento (opcional)",
                    "Valor": "Armazenamento da instância",
                    "Estado": "Foco" if state == "Escolha" else "Preenchida",
                },
            )
            if state == "Escolha":
                options = box(
                    s,
                    main,
                    "Locais disponíveis",
                    layout="vertical",
                    gap=4,
                    pad=8,
                    fill="base/card",
                    stroke="base/line",
                    radius=8,
                    sizing=("fill", "hug"),
                )
                shadow(s, options)
                for value, selected in (("Armazenamento da instância", "Escolhida"), ("Região Sudeste", "Padrão")):
                    s.instance(lib["Opção"], options, sizingH="fill", props={"Rótulo": value, "Estado": selected})
            if narrow:
                s.set(main, width=342, padding=16)
            return {}

        return ({"Estado": state}, build)

    lib["Cadastro"], _ = s.variant_set(
        parent,
        "Formulário/Cadastro de organização",
        [registration(st) for st in ("Preenchido", "Erro", "Escolha", "Celular")],
        columns=2,
        description="OrganizationCreateForm · local opcional, exibido quando há locais ativos. Acrescentar regras exigidas pela plataforma.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=18,
            pad=24,
            align="min",
            sizing=("fixed", "hug"),
            width=744,
        ),
    )


def limit_body(s, lib, body):
    s.text(body, "Ateliê Norte · Pessoas", "Texto/Corpo forte")
    summary = box(s, body, "Situação atual", gap=16, sizing=("fill", "hug"))
    for label, value in (("Limite atual", "25 pessoas"), ("Em uso", "22 pessoas")):
        s.instance(lib["Valor"], summary, sizingH="fill", props={"Rótulo": label, "Valor": value})
    s.text(body, "Tipo de ajuste", "Texto/Rótulo")
    for label, description, state in (
        ("Bônus", "Soma à franquia.", "Escolhido"),
        ("Limite fixo", "Substitui o cálculo.", "Padrão"),
    ):
        s.instance(
            lib["Cartão de escolha"],
            body,
            sizingH="fill",
            props={"Título": label, "Descrição": description, "Estado": state},
        )
    field(s, lib, body, "Bônus em pessoas", "5", state="Foco")
    field(s, lib, body, "Validade (opcional)", "31/01/2027 18:00", "Sem data, o ajuste não expira.")
    field(s, lib, body, "Motivo", "Ampliação da equipe em dezembro")
    s.instance(
        lib["Mensagem"],
        body,
        sizingH="fill",
        props={
            "Tom": "Informação",
            "Título": "Novo limite de 30 pessoas",
            "Mostrar texto": True,
            "Texto": "25 de franquia + 5 de bônus.",
        },
    )
    s.text(body, "Exige autenticação recente.", "Texto/Apoio", "base/secondary")
