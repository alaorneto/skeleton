"""Larger components (feedback, confirmation, overlays, forms, page and app shell)
and the library page that lays every component out by section."""

from __future__ import annotations

from components import (
    box,
    buttons,
    choices,
    comp_props,
    fields,
    icon,
    icon_buttons,
    identity,
    menus,
    navigation,
    pills,
    records,
    section,
    shadow,
    style_layer,
    surfaces,
    tables,
)
from figcraft_script import Ref, Script, var
from search_fields import live_search, markdown_editor
from theme import THEME
from workflows import composites, field, limit_body

feedback_tones = {
    "Informação": ("andamento", "info", "Andamento"),
    "Sucesso": ("feito", "check-circle", "Feito"),
    "Atenção": ("atenção", "warning", "Atenção"),
    "Erro": ("falha", "error", "Falha"),
}
BORDER_BOTTOM = dict(strokeBottomWeight=1, strokeTopWeight=0, strokeLeftWeight=0, strokeRightWeight=0)
BORDER_TOP = dict(strokeTopWeight=1, strokeBottomWeight=0, strokeLeftWeight=0, strokeRightWeight=0)


# -- feedback ----------------------------------------------------------------------------


def feedback(s: Script, icons, parent, atoms) -> dict:
    out = {}
    titles = {
        "Informação": "O plano fica guardado aguardando você.",
        "Sucesso": "Organização criada",
        "Atenção": "1 organização com fatura vencida há mais de 10 dias.",
        "Erro": "Não foi possível salvar",
    }

    def message(tone):
        key, ic, icon_tone = feedback_tones[tone]

        def build(main):
            style_layer(s, main, fill=f"estado/{key}/fundo", stroke=f"estado/{key}/borda")
            icon(s, icons, main, ic, 20, icon_tone)
            texts = box(s, main, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
            title = s.text(
                texts,
                titles[tone],
                "Texto/Corpo médio",
                f"estado/{key}/texto",
                name="Título",
                sizingH="fill",
                textAutoResize="height",
            )
            text = s.text(
                texts,
                "Diga o que aconteceu, o que foi preservado e o que fazer.",
                "Texto/Corpo",
                f"estado/{key}/texto",
                name="Texto",
                sizingH="fill",
                textAutoResize="height",
            )
            s.set(text, visible=False)
            close = icon(s, icons, main, "close", 16, icon_tone, layer="Fechar")
            s.set(close, visible=False)
            return {"Título": title, "Texto": text, "Mostrar texto": text, "Mostrar fechar": close}

        return ({"Tom": tone}, build)

    out["Mensagem"], _ = s.variant_set(
        parent,
        "Mensagem",
        [message(t) for t in feedback_tones],
        columns=2,
        text_props=["Título", "Texto"],
        bool_props={"Mostrar texto": False, "Mostrar fechar": False},
        description="message info|success|warning|error com role=status e o ícone do tom; mensagens de resultado "
        "têm o X (message-close) e saem em 30 s. Nunca alert nem código cru.",
        **comp_props(radius=8, gap=10, pad=[12, 16, 12, 16], align="min", sizing=("fixed", "hug"), width=520),
    )

    def summary(main):
        head = box(s, main, "Cabeçalho", gap=10, sizing=("fill", "hug"))
        icon(s, icons, head, "error", 20, "Falha")
        title = s.text(
            head,
            "Corrija 2 campos para continuar",
            "Texto/Corpo forte",
            "estado/falha/texto",
            name="Título",
            sizingH="fill",
            textAutoResize="height",
        )
        items = box(s, main, "Erros", layout="vertical", gap=6, align="min", paddingLeft=30, sizing=("fill", "hug"))
        for err in (
            "Email de contato: informe um email completo.",
            "Identificador: use só minúsculas, dígitos e hífen.",
        ):
            s.text(
                items,
                err,
                "Texto/Link",
                "estado/falha/link",
                name="Erro",
                sizingH="fill",
                textAutoResize="height",
            )
        return {"Título": title}

    out["Resumo de erros"] = s.single(
        parent,
        "Resumo de erros",
        summary,
        text_props=["Título"],
        description="components/form-errors.html: recebe o foco ao abrir; cada erro é link para o campo.",
        **comp_props(
            fill="estado/falha/fundo",
            stroke="estado/falha/sólido",
            radius=8,
            layout="vertical",
            gap=8,
            pad=[14, 16, 14, 16],
            align="min",
            sizing=("fixed", "hug"),
            width=720,
            strokeLeftWeight=4,
            strokeTopWeight=0,
            strokeRightWeight=0,
            strokeBottomWeight=0,
        ),
    )

    def empty(kind):
        def build(main):
            s.instance(atoms["Ladrilho de ícone"], main, name="Ícone", props={"Tamanho": "40"})
            message = s.text(
                main,
                "Nada aqui ainda" if kind == "Primeiro uso" else "Nada com este filtro",
                "Texto/Corpo forte",
                "base/heading",
                name="Mensagem",
            )
            hint = s.text(
                main,
                "Os aplicativos instalados aparecem aqui."
                if kind == "Primeiro uso"
                else 'Nenhum resultado para "Suspensas" em Situação.',
                "Texto/Apoio",
                "base/secondary",
                name="Próximo passo",
                textAlign="center",
            )
            action = s.instance(
                atoms["Botão"],
                main,
                name="Ação",
                props={
                    "Tipo": "Secundário",
                    "Tamanho": "Pequeno",
                    "Rótulo": "Instalar aplicativo" if kind == "Primeiro uso" else "Limpar filtros",
                },
            )
            return {"Mensagem": message, "Próximo passo": hint, "Mostrar ação": action}

        return ({"Tipo": kind}, build)

    out["Estado vazio"], _ = s.variant_set(
        parent,
        "Estado vazio",
        [empty("Primeiro uso"), empty("Por filtro")],
        columns=2,
        text_props=["Mensagem", "Próximo passo"],
        bool_props={"Mostrar ação": True},
        description="components/empty-state.html: por que está vazio e o que fazer; sempre com o ícone do conceito.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=8,
            pad=32,
            align="center",
            main="center",
            sizing=("fixed", "hug"),
            width=420,
        ),
    )

    def load_error(main):
        head = box(s, main, "Cabeçalho", gap=10)
        icon(s, icons, head, "error", 20, "Falha")
        s.text(head, "Não carregou", "Texto/Corpo forte", "base/heading", name="Título")
        text = s.text(
            main,
            "A conexão com o agente caiu. Nada foi perdido; tente de novo.",
            "Texto/Corpo",
            "base/body",
            name="Texto",
            sizingH="fill",
            textAutoResize="height",
        )
        row = box(s, main, "Ações", gap=12)
        s.instance(
            atoms["Botão"],
            row,
            props={
                "Tipo": "Secundário",
                "Tamanho": "Pequeno",
                "Rótulo": "Tentar de novo",
                "Mostrar ícone": True,
                "Ícone": icons["refresh"],
            },
        )
        code = s.text(row, "Código para o suporte: 7f3a9c", "Texto/Código", "base/secondary", name="Código")
        return {"Texto": text, "Código": code}

    out["Erro ao carregar"] = s.single(
        parent,
        "Erro ao carregar",
        load_error,
        text_props=["Texto", "Código"],
        description="Região adiada que falhou: o que houve, o que não se perdeu, Tentar de novo e o request_id.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=10,
            pad=20,
            align="min",
            sizing=("fixed", "hug"),
            width=420,
        ),
    )

    def undo(main):
        icon(s, icons, main, "check-circle", 18, "Sobre o inverso")
        text = s.text(main, 'Aviso "Resumo semanal" desligado', "Texto/Corpo médio", "base/sobre-inverso", name="Texto")
        action = box(s, main, "Desfazer", gap=6, pad=[4, 8, 4, 8], radius=6)
        icon(s, icons, action, "restore", 16, "Sobre o inverso")
        s.text(action, "Desfazer", "Texto/Corpo forte", "base/sobre-inverso", name="Rótulo")
        keys = box(s, main, "Desfazer pelo teclado", gap=4)
        for label in ("Ctrl", "Z"):
            if label == "Z":
                s.text(keys, "+", "Texto/Legenda", "base/sobre-inverso", name="Combinação")
            s.instance(atoms["Tecla"], keys, props={"Tecla": label})
        return {"Texto": text}

    out["Aviso desfazer"] = s.single(
        parent,
        "Aviso desfazer",
        undo,
        text_props=["Texto"],
        description="undo_message: a ação reversível executa e oferece Desfazer por 8 s (Ctrl + Z); sem script fica "
        "nas mensagens com o botão.",
        **comp_props(fill="base/inverso", radius=8, gap=12, pad=[10, 12, 10, 16]),
    )
    shadow(s, out["Aviso desfazer"])

    def live(state):
        def build(main):
            s.node(
                "ellipse",
                main,
                "Ponto",
                width=8,
                height=8,
                fill=var("estado/feito/texto" if state == "Ao vivo" else "estado/atenção/sólido"),
            )
            text = s.text(
                main,
                "Ao vivo · atualizado às 08:12" if state == "Ao vivo" else "Sem conexão · dados das 08:02",
                "Texto/Apoio",
                "base/secondary",
                name="Texto",
            )
            return {"Texto": text}

        return ({"Estado": state}, build)

    out["Indicador ao vivo"], _ = s.variant_set(
        parent,
        "Indicador ao vivo",
        [live("Ao vivo"), live("Sem conexão")],
        columns=2,
        text_props=["Texto"],
        description="Telas que mudam sozinhas dizem se estão ao vivo e de quando são os dados.",
        **comp_props(gap=8),
    )

    def progress(main):
        icon(s, icons, main, "refresh", 20, "Andamento")
        text = s.text(
            main,
            "Gerando o plano…",
            "Texto/Corpo médio",
            "estado/andamento/texto",
            name="Texto",
            sizingH="fill",
            textAutoResize="height",
        )
        s.text(main, "Atualizar agora", "Texto/Link", "tema/link", name="Link")
        return {"Texto": text}

    out["Operação em andamento"] = s.single(
        parent,
        "Operação em andamento",
        progress,
        text_props=["Texto"],
        description="{% operation_status %}: role=status e aria-live; consulta a rota de status de 1 s a 5 s.",
        **comp_props(
            fill="estado/andamento/fundo",
            stroke="estado/andamento/borda",
            radius=8,
            gap=10,
            pad=[12, 16, 12, 16],
            sizing=("fixed", "hug"),
            width=520,
        ),
    )
    return out


# -- confirmation and overlays -------------------------------------------------------------


def confirmation(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def irreversible(main):
        body = main
        head = box(s, body, "Cabeçalho", gap=8, sizing=("fill", "hug"))
        icon(s, icons, head, "warning", 18, "Atenção")
        title = s.text(
            head,
            "O que muda, e não se desfaz",
            "Texto/Corpo forte",
            "estado/atenção/texto",
            name="Título",
            sizingH="fill",
            textAutoResize="height",
        )
        text = s.text(
            body,
            "• Logins, sessões e tokens são encerrados agora.\n• Os dados ficam guardados por 30 dias.",
            "Texto/Corpo",
            "estado/atenção/texto",
            name="Texto",
            sizingH="fill",
            textAutoResize="height",
        )
        return {"Título": title, "Texto": text}

    out["Caixa irreversível"] = s.single(
        parent,
        "Confirmação/O que não se desfaz",
        irreversible,
        text_props=["Título", "Texto"],
        description="Faixa âmbar de 4 px: só para o que não se desfaz (nível 3 de confirmação).",
        **comp_props(
            fill="estado/atenção/fundo",
            stroke="estado/atenção/sólido",
            radius=8,
            layout="vertical",
            gap=6,
            pad=[14, 16, 14, 16],
            align="min",
            sizing=("fixed", "hug"),
            width=560,
            strokeLeftWeight=4,
            strokeTopWeight=0,
            strokeRightWeight=0,
            strokeBottomWeight=0,
        ),
    )

    def danger_zone(main):
        texts = box(s, main, "Textos", layout="vertical", gap=4, align="min", sizing=("fill", "hug"))
        title = s.text(texts, "Sair da organização", "Texto/Corpo forte", "base/heading", name="Título")
        text = s.text(
            texts,
            "Você perde o acesso agora; um administrador precisa convidar de novo.",
            "Texto/Apoio",
            "base/secondary",
            name="Texto",
            sizingH="fill",
            textAutoResize="height",
        )
        s.instance(
            atoms["Botão"], main, name="Ação", props={"Tipo": "Perigo contorno", "Rótulo": "Sair da organização"}
        )
        return {"Título": title, "Texto": text}

    out["Zona de perigo"] = s.single(
        parent,
        "Confirmação/Zona de perigo",
        danger_zone,
        text_props=["Título", "Texto"],
        description="components/danger-zone.html: a consequência numa frase e btn-danger-outline que leva à "
        "confirmação.",
        **comp_props(
            fill="base/card", stroke="estado/falha/borda", radius=12, gap=16, pad=20, sizing=("fixed", "hug"), width=640
        ),
    )
    shadow(s, out["Zona de perigo"], "Sombra/Cartão")

    def confirm_card(main):
        s.text(main, "Eliminar a identidade de Ana Exemplo?", "Título/Bloco", "base/heading", name="Título")
        s.instance(out["Caixa irreversível"], main, sizingH="fill")
        s.instance(
            atoms["Campo de texto"],
            main,
            sizingH="fill",
            props={
                "Rótulo": "Motivo",
                "Valor": "Pedido da própria pessoa",
                "Estado": "Preenchido",
                "Ajuda": "Até 500 caracteres.",
            },
        )
        field(s, atoms, main, "Para confirmar, digite ELIMINAR", " ", state="Padrão")
        row = box(
            s,
            main,
            "Ações",
            gap=12,
            pad=[16, 6, 6, 6],
            sizing=("fill", "hug"),
            stroke="base/line",
            **BORDER_TOP,
            main="max",
        )
        s.instance(
            atoms["Botão"],
            row,
            props={
                "Tipo": "Secundário",
                "Estado": "Foco",
                "Rótulo": "Cancelar",
                "Mostrar ícone": True,
                "Ícone": icons["close"],
            },
        )
        s.instance(
            atoms["Botão"],
            row,
            props={"Tipo": "Perigo", "Rótulo": "Eliminar identidade", "Mostrar ícone": True, "Ícone": icons["trash"]},
        )
        return {}

    out["Cartão de confirmação"] = s.single(
        parent,
        "Confirmação/Página",
        confirm_card,
        description="components/confirm-card.html: btn-danger com verbo e Cancelar, que recebe o foco ao abrir.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=20,
            pad=24,
            align="min",
            sizing=("fixed", "hug"),
            width=640,
        ),
    )
    shadow(s, out["Cartão de confirmação"], "Sombra/Cartão")
    return out


def overlays(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def dialog(main):
        head = box(s, main, "Cabeçalho", gap=12, align="center", sizing=("fill", "hug"))
        title = s.text(
            head,
            "Trocar o pacote de Ateliê Norte?",
            "Título/Bloco",
            "base/heading",
            name="Título",
            sizingH="fill",
            textAutoResize="height",
        )
        s.instance(atoms["Botão de ícone"], head, props={"Tipo": "Neutro", "Tamanho": "32", "Ícone": icons["close"]})
        text = s.text(
            main,
            "O plano Essencial será substituído pelo Completo em 1º de agosto. A mudança vale para toda a organização.",
            "Texto/Corpo",
            "base/body",
            name="Texto",
            sizingH="fill",
            textAutoResize="height",
        )
        row = box(
            s,
            main,
            "Ações",
            gap=12,
            main="max",
            pad=[16, 0, 0, 0],
            sizing=("fill", "hug"),
            stroke="base/line",
            **BORDER_TOP,
        )
        s.instance(
            atoms["Botão"],
            row,
            props={"Tipo": "Secundário", "Rótulo": "Cancelar", "Mostrar ícone": True, "Ícone": icons["close"]},
        )
        s.instance(
            atoms["Botão"],
            row,
            props={"Tipo": "Primário", "Rótulo": "Trocar pacote", "Mostrar ícone": True, "Ícone": icons["check"]},
        )
        return {"Título": title, "Texto": text}

    out["Diálogo"] = s.single(
        parent,
        "Sobreposição/Diálogo",
        dialog,
        text_props=["Título", "Texto"],
        description="Nível 2 de confirmação (custoso de refazer): o que muda, verbo específico e Cancelar.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=16,
            pad=24,
            align="min",
            sizing=("fixed", "hug"),
            width=480,
        ),
    )
    shadow(s, out["Diálogo"])

    def side_panel(main):
        head = box(
            s,
            main,
            "Cabeçalho",
            gap=12,
            pad=[16, 20, 16, 24],
            sizing=("fill", "hug"),
            stroke="base/line",
            **BORDER_BOTTOM,
        )
        title = s.text(
            head,
            "Ajustar limite",
            "Título/Bloco",
            "base/heading",
            name="Título",
            sizingH="fill",
            textAutoResize="height",
        )
        s.instance(atoms["Botão de ícone"], head, props={"Tipo": "Neutro", "Tamanho": "32", "Ícone": icons["close"]})
        body = box(s, main, "Corpo", layout="vertical", gap=16, pad=24, align="min", sizing=("fill", "fill"))
        limit_body(s, atoms, body)
        s.cmd("component.makeSlot", {"id": body, "name": "Conteúdo"})
        foot = box(
            s,
            main,
            "Rodapé",
            main="max",
            gap=12,
            pad=[16, 24, 16, 24],
            sizing=("fill", "hug"),
            stroke="base/line",
            **BORDER_TOP,
        )
        s.instance(
            atoms["Botão"],
            foot,
            props={"Tipo": "Secundário", "Rótulo": "Cancelar", "Mostrar ícone": True, "Ícone": icons["close"]},
        )
        s.instance(
            atoms["Botão"],
            foot,
            props={"Tipo": "Primário", "Rótulo": "Salvar ajuste", "Mostrar ícone": True, "Ícone": icons["check"]},
        )
        return {"Título": title}

    out["Painel lateral"] = s.single(
        parent,
        "Sobreposição/Painel lateral",
        side_panel,
        text_props=["Título"],
        description="Ajuste contextual com a lista visível ao fundo; sem script vira página própria.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            layout="vertical",
            align="min",
            sizing=("fixed", "fixed"),
            width=480,
            height=900,
        ),
    )
    shadow(s, out["Painel lateral"])
    return out


# -- forms, page header, slots -----------------------------------------------------------------


def forms(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def form_section(main):
        title = s.text(main, "Identificação", "Título/Seção", "base/heading", name="Título")
        text = s.text(
            main, "Como a organização aparece para quem entra.", "Texto/Apoio", "base/secondary", name="Descrição"
        )
        grid = box(s, main, "Campos", gap=16, crossGap=16, wrap=True, align="min", sizing=("fill", "hug"), paddingTop=8)
        for label, value in (("Nome", "Organização Exemplo"), ("Identificador", "organizacao-exemplo")):
            s.instance(
                atoms["Campo de texto"],
                grid,
                width=352,
                props={"Rótulo": label, "Valor": value, "Estado": "Preenchido", "Mostrar ajuda": False},
            )
        s.cmd("component.makeSlot", {"id": grid, "name": "Campos"})
        return {"Título": title, "Descrição": text}

    out["Seção de formulário"] = s.single(
        parent,
        "Formulário/Seção",
        form_section,
        text_props=["Título", "Descrição"],
        description="fieldset.form-section com legend; campos na grade de 12 colunas (form-grid).",
        **comp_props(
            layout="vertical",
            gap=4,
            align="min",
            sizing=("fixed", "hug"),
            width=720,
            stroke="base/line",
            paddingBottom=24,
            **BORDER_BOTTOM,
        ),
    )

    def action_bar(main):
        danger = s.instance(
            atoms["Botão"],
            main,
            name="Destrutiva",
            props={"Tipo": "Perigo contorno", "Rótulo": "Remover", "Mostrar ícone": True, "Ícone": icons["trash"]},
        )
        s.set(danger, visible=False)
        s.instance(
            atoms["Botão"],
            main,
            name="Cancelar",
            props={"Tipo": "Secundário", "Rótulo": "Cancelar", "Mostrar ícone": True, "Ícone": icons["close"]},
        )
        s.instance(
            atoms["Botão"],
            main,
            name="Primária",
            props={"Tipo": "Primário", "Rótulo": "Criar organização", "Mostrar ícone": True},
        )
        return {"Mostrar destrutiva": danger}

    out["Barra de ações"] = s.single(
        parent,
        "Formulário/Barra de ações",
        action_bar,
        bool_props={"Mostrar destrutiva": False},
        description="form-actions fixa com o grupo à direita e a ação primária por último.",
        **comp_props(
            main="max",
            fill="base/card",
            gap=12,
            pad=[12, 32, 12, 32],
            sizing=("fixed", "hug"),
            width=1184,
            stroke="base/line",
            **BORDER_TOP,
        ),
    )
    shadow(s, out["Barra de ações"], "Sombra/Barra fixa")

    def value(main):
        label = s.text(main, "Pacote", "Texto/Rótulo", "base/secondary", name="Rótulo")
        val = s.text(main, "Pacote completo", "Texto/Corpo", "base/body", name="Valor")
        return {"Rótulo": label, "Valor": val}

    out["Valor"] = s.single(
        parent,
        "Formulário/Valor",
        value,
        text_props=["Rótulo", "Valor"],
        description="components/value-grid.html: o mesmo formulário em leitura.",
        **comp_props(layout="vertical", gap=4, align="min", sizing=("fixed", "hug"), width=240),
    )

    def slot(state):
        def build(main):
            chosen = state == "Escolhido"
            style_layer(
                s,
                main,
                fill={"Escolhido": "tema/marca-névoa", "Ocupado": "base/wash"}.get(state, "base/card"),
                stroke={"Escolhido": "tema/marca", "Ocupado": ""}.get(state, "base/edge"),
                stroke_weight=2 if chosen else 1,
            )
            label = s.text(
                main,
                "09:30",
                "Texto/Corpo médio" if chosen else "Texto/Número",
                {"Escolhido": "tema/marca-tinta", "Ocupado": "base/disabled"}.get(state, "base/body"),
                name="Hora",
            )
            return {"Hora": label}

        return ({"Estado": state}, build)

    out["Horário"], _ = s.variant_set(
        parent,
        "Horário",
        [slot(st) for st in ("Livre", "Escolhido", "Ocupado")],
        columns=3,
        text_props=["Hora"],
        description="slot-grid / slot: rádio escondido com rótulo; o escolhido ganha borda e fundo da ação.",
        **comp_props(radius=8, pad=[0, 12, 0, 12], height=36, main="center", sizing=("fixed", "fixed"), width=80),
    )
    return out


def page_header(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def header(kind):
        def build(main):
            texts = box(s, main, "Títulos", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
            eyebrow = s.text(texts, "Gestão", "Texto/Rótulo", "tema/link", name="Área")
            title = s.text(texts, "Organizações", "Título/Página", "base/heading", name="Título")
            text = s.text(
                texts,
                "Quem usa a instância. Abra uma para ver pessoas, pacote e limites.",
                "Texto/Descrição",
                "base/secondary",
                name="Descrição",
            )
            if kind in ("Com ações", "Criar"):
                bar = box(s, main, "Ações", gap=12)
                if kind == "Com ações":
                    s.instance(
                        atoms["Botão de ícone"],
                        bar,
                        props={"Tipo": "Secundário", "Tamanho": "36", "Ícone": icons["ellipsis", 20]},
                        size=(40, 40),
                    )
                    s.instance(atoms["Botão"], bar, props={"Tipo": "Secundário", "Rótulo": "Exportar"})
                s.instance(
                    atoms["Botão"], bar, props={"Tipo": "Primário", "Rótulo": "Nova organização", "Mostrar ícone": True}
                )
            return {"Área": eyebrow, "Mostrar área": eyebrow, "Título": title, "Descrição": text}

        return ({"Ações": kind}, build)

    out["Cabeçalho de página"], _ = s.variant_set(
        parent,
        "Cabeçalho de página",
        [header("Com ações"), header("Criar"), header("Sem ações")],
        columns=1,
        text_props=["Área", "Título", "Descrição"],
        bool_props={"Mostrar área": True},
        description="page-header: page-eyebrow ou breadcrumbs, h1, uma frase e a barra de ações (até 3 à vista, "
        "a primária à direita).",
        **comp_props(gap=24, align="max", sizing=("fixed", "hug"), width=1184),
    )

    def record_header(main):
        s.instance(atoms["Avatar"], main, props={"Tamanho": "40", "Iniciais": "OE"})
        texts = box(s, main, "Títulos", layout="vertical", gap=4, align="min", sizing=("fill", "hug"))
        row = box(s, texts, "Nome", gap=8)
        name = s.text(row, "Organização Exemplo", "Título/Bloco", "base/heading", name="Nome")
        s.instance(atoms["Pílula de estado"], row, props={"Tom": "Feito", "Rótulo": "Ativa"})
        meta = s.text(
            texts, "organizacao-exemplo · criada em 02/03/2026", "Texto/Apoio", "base/secondary", name="Detalhe"
        )
        bar = box(s, main, "Ações", gap=12)
        s.instance(atoms["Botão"], bar, props={"Tipo": "Secundário", "Rótulo": "Gerenciar acesso"})
        s.instance(
            atoms["Botão"],
            bar,
            props={"Tipo": "Primário", "Rótulo": "Editar", "Mostrar ícone": True, "Ícone": icons["pencil"]},
        )
        return {"Nome": name, "Detalhe": meta}

    out["Cabeçalho do registro"] = s.single(
        parent,
        "Cabeçalho do registro",
        record_header,
        text_props=["Nome", "Detalhe"],
        description="Detalhe de registro: identidade, estado, identificador na segunda linha e Editar como primária.",
        **comp_props(
            fill="base/card", stroke="base/line", radius=12, gap=16, pad=20, sizing=("fixed", "hug"), width=1184
        ),
    )
    shadow(s, out["Cabeçalho do registro"], "Sombra/Cartão")
    return out


# -- app shell -----------------------------------------------------------------------------

ORG_GROUPS = (
    (None, (("Início", "home", "Ativo"),)),
    (
        "Trabalho",
        (
            ("Tarefas", "clipboard-check", "Padrão"),
            ("Agenda", "calendar", "Padrão"),
            ("Documentos", "printer", "Padrão"),
        ),
    ),
    ("Dados", (("Tabelas", "table", "Padrão"), ("Fluxos", "share", "Padrão"))),
)
PLATFORM_GROUPS = (
    (None, (("Visão geral", "grid", "Padrão"), ("Avisos", "bell", "Padrão"))),
    (
        "Gestão",
        (
            ("Organizações", "building", "Ativo"),
            ("Identidade", "finger-print", "Padrão"),
            ("Aplicativos", "cube", "Padrão"),
            ("Cobrança", "credit-card", "Padrão"),
        ),
    ),
    (
        "Operação",
        (
            ("Instância", "settings", "Padrão"),
            ("Dados", "database", "Padrão"),
            ("Integrações", "command-line", "Padrão"),
            ("Indicadores", "chart-bar", "Padrão"),
        ),
    ),
)


def shell(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def rail_item(state, size):
        def build(main):
            active = state == "Ativo"
            height = 44 if size == "Celular" else 40
            style_layer(s, main, fill={"Ativo": "tema/marca-névoa", "Hover": "base/wash"}.get(state, ""), height=height)
            mark = s.node(
                "rectangle",
                main,
                "Marca",
                width=3,
                height=height - 16,
                fill=var("tema/marca"),
                absolute=True,
                cornerRadius=2,
            )
            s.set(mark, x=0, y=8)
            if not active:
                s.set(mark, visible=False)
            ic = icon(s, icons, main, "building", 20, "Marca tinta" if active else "Secundário")
            label = s.text(
                main,
                "Organizações",
                "Texto/Corpo médio",
                "tema/marca-tinta" if active else "base/body",
                name="Rótulo",
                sizingH="fill",
                textAutoResize="height",
            )
            count = box(
                s,
                main,
                "Contador",
                fill="tema/marca",
                radius=999,
                main="center",
                pad=[0, 5, 0, 5],
                sizing=("hug", "fixed"),
                height=18,
                minWidth=18,
            )
            number = s.text(count, "2", "Texto/Legenda", "base/on-primary", name="Número")
            s.set(count, visible=False)
            return {"Rótulo": label, "Ícone": ic, "Mostrar contador": count, "Número": number}

        return ({"Estado": state, "Tamanho": size}, build)

    out["Item do trilho"], _ = s.variant_set(
        parent,
        "Casco/Item do trilho",
        [rail_item(st, sz) for sz in ("Computador", "Celular") for st in ("Ativo", "Padrão", "Hover")],
        columns=3,
        text_props=["Rótulo", "Número"],
        bool_props={"Mostrar contador": False},
        swap_props=["Ícone"],
        description="sidebar: item ativo com a marca de 3 px na borda inicial; 44 px na gaveta do celular.",
        **comp_props(radius=8, gap=10, pad=[0, 10, 0, 12], sizing=("fixed", "fixed"), width=232, height=40),
    )

    def group_title(main):
        label = s.text(main, "Gestão", "Texto/Cabeçalho de tabela", "base/secondary", name="Rótulo")
        return {"Rótulo": label}

    out["Grupo do trilho"] = s.single(
        parent,
        "Casco/Grupo do trilho",
        group_title,
        text_props=["Rótulo"],
        description="Título de grupo em caixa de frase; grupos de 2 a 5 itens, por assunto.",
        **comp_props(pad=[16, 12, 4, 12], sizing=("fixed", "hug"), width=232),
    )

    def logo(main):
        icon(s, icons, main, THEME.logo_icon, 18, "Sobre a marca")
        return {}

    out["Logo"] = s.single(
        parent,
        f"Logo/{THEME.name}",
        logo,
        description="Logo de 28 px do casco. Um produto que estende a base cria o próprio Logo/<produto> do mesmo "
        "tamanho e troca o Logo da Marca.",
        **comp_props(fill="tema/marca", radius=8, main="center", sizing=("fixed", "fixed"), width=28, height=28),
    )

    def brand(main):
        mark = s.instance(out["Logo"], main, name="Logo")
        name = s.text(main, THEME.name, "Texto/Corpo forte", "base/heading", name="Nome do produto")
        return {"Nome do produto": name, "Logo": mark}

    out["Marca"] = s.single(
        parent,
        "Casco/Marca",
        brand,
        text_props=["Nome do produto"],
        swap_props=["Logo"],
        description="Logo e nome do produto vêm do tema da instância (ou da organização): troque Logo e Nome do produto.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            gap=10,
            pad=[0, 16, 0, 16],
            sizing=("fixed", "fixed"),
            width=256,
            height=64,
            **BORDER_BOTTOM,
        ),
    )

    s.bind(out["Marca"], "width", "casco/trilho")

    def switcher(context):
        def build(main):
            if context == "Plataforma":
                s.instance(
                    atoms["Ladrilho de ícone"],
                    main,
                    props={"Tamanho": "32", "Ícone": icons["shield"]},
                )
            else:
                s.instance(atoms["Avatar"], main, props={"Tamanho": "32", "Iniciais": "OE"})
            texts = box(s, main, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
            label = s.text(
                texts,
                "Plataforma" if context == "Plataforma" else "Organização",
                "Texto/Legenda",
                "base/secondary",
                name="Contexto",
            )
            name = s.text(
                texts,
                "Administração" if context == "Plataforma" else "Organização Exemplo",
                "Texto/Corpo forte",
                "base/heading",
                name="Nome",
                sizingH="fill",
                textAutoResize="height",
            )
            icon(s, icons, main, "chevron-down", 16, "Secundário")
            return {"Nome": name, "Subtítulo": label}

        return ({"Contexto": context}, build)

    out["Seletor de contexto"], _ = s.variant_set(
        parent,
        "Casco/Seletor de contexto",
        [switcher("Organização"), switcher("Plataforma")],
        columns=2,
        text_props=["Nome", "Subtítulo"],
        description="org-switcher: o único lugar para trocar de organização ou ir à Administração da plataforma.",
        **comp_props(
            fill="base/ground",
            stroke="base/edge",
            radius=8,
            gap=10,
            pad=[8, 16, 8, 10],
            sizing=("fixed", "hug"),
            width=232,
        ),
    )

    def rail(context, active):
        def build(main):
            s.bind(main, "width", "casco/trilho")
            s.instance(out["Marca"], main, sizingH="fill")
            inner = box(s, main, "Navegação", layout="vertical", gap=2, pad=12, align="min", sizing=("fill", "fill"))
            org = context == "Organização"
            account = context == "Conta"
            groups = ORG_GROUPS if org else PLATFORM_GROUPS
            if account:
                groups = (
                    (
                        "Minha conta",
                        tuple(
                            (name, symbol, "Padrão")
                            for name, symbol in (
                                ("Perfil", "user"),
                                ("Notificações", "bell"),
                                ("Email", "envelope"),
                                ("Senha", "lock"),
                                ("Dois fatores", "shield"),
                                ("Tokens de API", "key"),
                                ("Dispositivos", "device-phone"),
                            )
                        ),
                    ),
                )
            # .sidebar-org (site.css): mb-2 between the context switcher and the first item.
            holder = box(
                s,
                inner,
                "Contexto",
                layout="vertical",
                align="min",
                pad=[0, 0, 8, 0],
                sizing=("fill", "hug"),
                clip=False,
            )
            s.instance(
                out["Seletor de contexto"],
                holder,
                sizingH="fill",
                props={
                    "Contexto": "Organização" if org or account else "Plataforma",
                    "Nome": "Minha conta" if account else ("Organização Exemplo" if org else "Administração"),
                    "Subtítulo": "Pessoal" if account else ("Organização" if org else "Plataforma"),
                },
            )
            for title, items in groups:
                if title:
                    s.instance(out["Grupo do trilho"], inner, props={"Rótulo": title})
                for label, ic, _state in items:
                    props = {
                        "Estado": "Ativo" if label == active else "Padrão",
                        "Rótulo": label,
                        "Ícone": icons[ic, 20],
                    }
                    if label == "Avisos":
                        props["Mostrar contador"] = True
                    s.instance(out["Item do trilho"], inner, props=props)
            if org:
                foot = box(
                    s, main, "Pé", layout="vertical", pad=12, sizing=("fill", "hug"), stroke="base/line", **BORDER_TOP
                )
                s.instance(
                    out["Item do trilho"],
                    foot,
                    props={
                        "Estado": "Ativo" if active == "Configuração" else "Padrão",
                        "Rótulo": "Configuração",
                        "Ícone": icons["cog", 20],
                    },
                )
            return {}

        return ({"Contexto": context, "Atual": active}, build)

    out["Trilho"], _ = s.variant_set(
        parent,
        "Casco/Trilho",
        [
            rail("Organização", "Início"),
            rail("Plataforma", "Organizações"),
            rail("Plataforma", "Visão geral"),
            rail("Plataforma", "Avisos"),
            rail("Plataforma", "Instância"),
            rail("Plataforma", "Identidade"),
            rail("Conta", "Perfil"),
            rail("Conta", "Notificações"),
            rail("Conta", "Ajuda"),
            rail("Organização", "Configuração"),
            rail("Organização", "Fluxos"),
            rail("Organização", "Tabelas"),
        ],
        columns=3,
        description="Trilho do casco único: marca, seletor de contexto, itens por assunto e Configuração no pé "
        "(sidebar-foot).",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            strokeRightWeight=1,
            strokeLeftWeight=0,
            strokeTopWeight=0,
            strokeBottomWeight=0,
            layout="vertical",
            align="min",
            sizing=("fixed", "fixed"),
            width=256,
            height=900,
        ),
    )

    def header_button(kind):
        def build(main):
            ic = {"Avisos": "bell", "Tarefas": "clipboard-check", "Ajuda": "question-mark-circle"}.get(kind)
            if not ic:
                s.instance(atoms["Avatar"], main, props={"Tamanho": "32", "Iniciais": "LM"})
                return {}
            icon(s, icons, main, ic, 20, "Secundário")
            if kind != "Ajuda":
                count = box(
                    s,
                    main,
                    "Contador",
                    fill="tema/marca",
                    stroke="base/card",
                    stroke_weight=1.5,
                    radius=999,
                    pad=[0, 4, 0, 4],
                    main="center",
                    sizing=("fixed", "fixed"),
                    width=18,
                    height=18,
                    absolute=True,
                )
                s.text(count, "3", "Texto/Legenda média", "base/on-primary", name="Número")
                s.set(count, x=18, y=0)
                return {"Mostrar contador": count}
            return {}

        return ({"Botão": kind}, build)

    out["Botão do cabeçalho"], _ = s.variant_set(
        parent,
        "Casco/Botão do cabeçalho",
        [header_button(k) for k in ("Avisos", "Tarefas", "Ajuda", "Conta")],
        columns=4,
        bool_props={"Mostrar contador": True},
        description="header-icon de 36 px com contador (oculto em zero, 9+); nome e quantidade em sr-only.",
        **comp_props(radius=8, main="center", sizing=("fixed", "fixed"), width=36, height=36),
    )

    def header(main):
        s.instance(atoms["Busca do cabeçalho"], main)
        s.frame(main, "Espaço", sizingH="fill", height=1)
        for kind in ("Avisos", "Tarefas", "Ajuda", "Conta"):
            s.instance(out["Botão do cabeçalho"], main, props={"Botão": kind})
        return {}

    out["Cabeçalho"] = s.single(
        parent,
        "Casco/Cabeçalho",
        header,
        description="app-header: busca encostada na divisória do trilho; Avisos, Tarefas, Ajuda e Conta, nesta ordem.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            gap=8,
            pad=[0, 24, 0, 16],
            sizing=("fixed", "fixed"),
            width=1184,
            height=64,
            **BORDER_BOTTOM,
        ),
    )

    def drawer(main, platform=False):
        top = box(
            s,
            main,
            "Topo",
            gap=8,
            pad=[0, 6, 0, 16],
            sizing=("fill", "fixed"),
            height=56,
            stroke="base/line",
            **BORDER_BOTTOM,
        )
        s.text(
            top,
            THEME.name,
            "Texto/Corpo forte",
            "base/heading",
            name="Nome do produto",
            sizingH="fill",
            textAutoResize="height",
        )
        s.instance(
            atoms["Botão de ícone"],
            top,
            props={"Tipo": "Neutro", "Tamanho": "36", "Ícone": icons["close", 20]},
            size=(44, 44),
        )
        inner = box(s, main, "Navegação", layout="vertical", gap=2, pad=12, align="min", sizing=("fill", "fill"))
        s.instance(
            out["Seletor de contexto"],
            inner,
            sizingH="fill",
            props={
                "Contexto": "Plataforma" if platform else "Organização",
                "Nome": "Administração" if platform else "Ateliê Norte",
                "Subtítulo": "Plataforma" if platform else "Organização",
            },
        )
        util = box(
            s,
            inner,
            "Utilitários",
            gap=8,
            sizing=("fill", "hug"),
            pad=[8, 0, 12, 0],
            stroke="base/line",
            **BORDER_BOTTOM,
        )
        for kind in ("Avisos", "Tarefas", "Ajuda"):
            s.instance(out["Botão do cabeçalho"], util, props={"Botão": kind}, size=(44, 44))
        nav_list = box(
            s, inner, "Itens", layout="vertical", gap=2, pad=[8, 0, 0, 0], align="min", sizing=("fill", "hug")
        )
        rows = (
            ("Início", "home", "Ativo"),
            ("Tarefas", "clipboard-check", "Padrão"),
            ("Tabelas", "table", "Padrão"),
            ("Configuração", "cog", "Padrão"),
        )
        if platform:
            rows = tuple(row for _, items in PLATFORM_GROUPS for row in items if row[0] != "Avisos")
        for label, ic, state in rows:
            s.instance(
                out["Item do trilho"],
                nav_list,
                sizingH="fill",
                props={"Estado": state, "Tamanho": "Celular", "Rótulo": label, "Ícone": icons[ic, 20]},
            )
        return {}

    out["Gaveta"], _ = s.variant_set(
        parent,
        "Casco/Gaveta do celular",
        [({"Contexto": "Organização"}, drawer), ({"Contexto": "Plataforma"}, lambda main: drawer(main, True))],
        columns=2,
        description="No celular o trilho vira gaveta: Avisos, Tarefas e Ajuda logo abaixo do seletor; alvos de 44 px.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            strokeRightWeight=1,
            strokeLeftWeight=0,
            strokeTopWeight=0,
            strokeBottomWeight=0,
            layout="vertical",
            align="min",
            sizing=("fixed", "fixed"),
            width=320,
            height=812,
        ),
    )

    def mobile_header(main):
        s.instance(
            atoms["Botão de ícone"],
            main,
            props={"Tipo": "Neutro", "Tamanho": "36", "Ícone": icons["menu", 20]},
            size=(44, 44),
        )
        s.text(
            main,
            THEME.name,
            "Texto/Corpo forte",
            "base/heading",
            name="Nome do produto",
            sizingH="fill",
            textAutoResize="height",
        )
        s.instance(
            atoms["Botão de ícone"],
            main,
            props={"Tipo": "Neutro", "Tamanho": "36", "Ícone": icons["search", 20]},
            size=(44, 44),
        )
        s.instance(out["Botão do cabeçalho"], main, props={"Botão": "Avisos"}, size=(44, 44))
        s.instance(out["Botão do cabeçalho"], main, props={"Botão": "Conta"}, size=(44, 44))
        return {}

    out["Cabeçalho do celular"] = s.single(
        parent,
        "Casco/Cabeçalho do celular",
        mobile_header,
        description="O botão de menu abre a gaveta; os avisos, com o número, e a conta ficam à direita.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            gap=4,
            pad=[0, 8, 0, 8],
            sizing=("fixed", "fixed"),
            width=375,
            height=56,
            **BORDER_BOTTOM,
        ),
    )
    return out


# -- day schedule ----------------------------------------------------------------------------------

DAY_START, DAY_END, HOUR = 8, 18, 86  # 08h to 18h, 86 px an hour: an 860 px track
NOW = 9.5
DAY_STATES = {  # state: (fill, stroke)
    "Concluído": ("tema/identidade-linha", None),
    "Aguardando": ("estado/atenção/sólido", None),
    "Em andamento": ("estado/andamento/sólido", None),
    "Reservado": ("base/edge", None),
    "Livre": ("base/card", "base/edge"),
    "Indisponível": ("base/wash", "base/line"),
}
DAY_ROWS = (
    (
        "Sala Azul",
        "térreo",
        "6 livres",
        [
            (8, 8.5, "Concluído"),
            (8.75, 9, "Aguardando"),
            (9, 9.75, "Em andamento"),
            (10.5, 11, "Reservado"),
            (12, 13.5, "Indisponível", "Almoço"),
            (16, 16.5, "Reservado"),
            (16.5, 17, "Reservado"),
            (17, 18, "Indisponível", "Fechado"),
        ],
    ),
    (
        "Sala Verde",
        "1º andar",
        "4 livres",
        [
            (8, 8.5, "Concluído"),
            (8.5, 9, "Aguardando"),
            (9, 9.5, "Em andamento"),
            (9.5, 10, "Reservado"),
            (11, 11.5, "Reservado"),
            (12.5, 14, "Indisponível", "Almoço"),
            (15, 15.5, "Reservado"),
            (15.5, 16, "Reservado"),
            (16, 18, "Indisponível", "Fechado"),
        ],
    ),
    (
        "Sala Externa",
        "anexo",
        "8 livres",
        [
            (8, 9, "Indisponível", "Fechado"),
            (9.25, 9.5, "Aguardando"),
            (10, 10.5, "Reservado"),
            (12, 13.5, "Indisponível", "Almoço"),
            (16, 16.5, "Reservado"),
            (16.5, 18, "Indisponível", "Fechado"),
        ],
    ),
)
NAME_W, FREE_W, ROW_H, ROW_GAP = 168, 72, 24, 8


def now_pill(s: Script, parent, **props) -> Ref:
    pill = box(
        s,
        parent,
        "Agora",
        fill="base/inverso",
        radius=999,
        pad=[0, 8, 0, 8],
        sizing=("hug", "fixed"),
        height=20,
        **props,
    )
    s.text(pill, "Agora · 09:30", "Texto/Legenda média", "base/sobre-inverso", name="Hora")
    return pill


def day_timeline(s: Script, icons, parent, atoms) -> dict:
    def link(main, label, up):
        # The core has no chevron-up: Recolher turns chevron-down over.
        btn = box(s, main, "Alternar", gap=4)
        mark = icon(s, icons, btn, "chevron-down", 16, "Link")
        if up:
            s.set(mark, rotation=180)
        s.text(btn, label, "Texto/Corpo médio", "tema/link", name="Rótulo")

    def opened(main):
        shadow(s, main, "Sombra/Cartão")
        head = box(s, main, "Cabeçalho", gap=16, sizing=("fill", "hug"))
        s.text(head, "Linha do dia", "Texto/Corpo forte", "base/heading", name="Título")
        s.frame(head, "Espaço", sizingH="fill", height=1)
        legend = box(s, head, "Legenda", gap=16)
        for state, (fill, stroke) in DAY_STATES.items():
            item = box(s, legend, state, gap=6)
            box(s, item, "Amostra", fill=fill, stroke=stroke, radius=2, sizing=("fixed", "fixed"), width=10, height=10)
            s.text(item, state, "Texto/Legenda", "base/secondary", name="Rótulo")
        link(head, "Recolher", True)

        top = s.frame(main, "Agora", sizingH="fill", height=20)
        now_pill(s, top, x=NAME_W + 12 + round((NOW - DAY_START) * HOUR) - 44, y=0)

        rows = box(s, main, "Recursos", layout="vertical", gap=ROW_GAP, align="min", sizing=("fill", "hug"))
        for name, detail, free, blocks in DAY_ROWS:
            row = box(s, rows, name, gap=12, sizing=("fill", "hug"))
            who = box(s, row, "Recurso", gap=6, sizing=("fixed", "hug"), width=NAME_W)
            s.text(who, name, "Texto/Corpo forte", "base/heading", name="Nome")
            s.text(who, "· " + detail, "Texto/Legenda", "base/secondary", name="Detalhe")
            track = s.frame(row, "Faixa", width=(DAY_END - DAY_START) * HOUR, height=ROW_H, clip=True)
            covered = {h for h in range(DAY_START, DAY_END + 1) for b in blocks if b[0] < h < b[1]}
            for h in sorted(set(range(DAY_START, DAY_END + 1)) - covered):
                s.node(
                    "rectangle",
                    track,
                    "Hora",
                    x=min((h - DAY_START) * HOUR, (DAY_END - DAY_START) * HOUR - 1),
                    y=0,
                    width=1,
                    height=ROW_H,
                    fill=var("base/line"),
                )
            for start, end, state, *label in blocks:
                fill, stroke = DAY_STATES[state]
                x = round((start - DAY_START) * HOUR) + 1
                width = round((end - start) * HOUR) - 2
                block = box(
                    s,
                    track,
                    state,
                    fill=fill,
                    stroke=stroke,
                    radius=4,
                    main="center",
                    sizing=("fixed", "fixed"),
                    width=width,
                    height=ROW_H - 4,
                    x=x,
                    y=2,
                )
                if label:
                    s.text(block, label[0], "Texto/Legenda", "base/secondary", name="Rótulo")
            s.text(
                row,
                free,
                "Texto/Legenda média",
                "base/heading",
                name="Livres",
                width=FREE_W,
                textAlign="right",
                textAutoResize="height",
            )
        line = s.node(
            "rectangle",
            rows,
            "Agora",
            width=2,
            height=len(DAY_ROWS) * (ROW_H + ROW_GAP) - ROW_GAP,
            fill=var("base/heading"),
        )
        s.set(line, absolute=True, x=NAME_W + 12 + round((NOW - DAY_START) * HOUR), y=0)

        axis = box(s, main, "Horas", gap=12, sizing=("fill", "hug"))
        s.frame(axis, "Espaço", width=NAME_W, height=1)
        scale = s.frame(axis, "Escala", width=(DAY_END - DAY_START) * HOUR, height=16)
        for h in range(DAY_START, DAY_END + 1):
            s.text(
                scale,
                f"{h:02d}h",
                "Texto/Legenda",
                "base/secondary",
                name=f"{h:02d}h",
                x=max(0, min((h - DAY_START) * HOUR - 10, (DAY_END - DAY_START) * HOUR - 22)),
                y=0,
            )
        return {}

    def collapsed(main):
        shadow(s, main, "Sombra/Cartão")
        s.set(main, layout="horizontal", gap=16, crossAlign="center", padding=[12, 20, 12, 20])
        s.text(main, "Linha do dia", "Texto/Corpo forte", "base/heading", name="Título")
        now_pill(s, main)
        for i, (name, _detail, free, _blocks) in enumerate(DAY_ROWS):
            if i:
                s.node("rectangle", main, "Divisória", width=1, height=16, fill=var("base/line"))
            who = box(s, main, name, gap=6)
            s.text(who, name, "Texto/Corpo forte", "base/heading", name="Nome")
            s.text(who, free, "Texto/Legenda", "base/secondary", name="Livres")
        s.frame(main, "Espaço", sizingH="fill", height=1)
        link(main, "Expandir", False)
        return {}

    tl, _ = s.variant_set(
        parent,
        "Agenda/Linha do dia",
        [({"Estado": "Recolhida"}, collapsed), ({"Estado": "Aberta"}, opened)],
        columns=1,
        description="Agenda do dia por recurso (sala, pessoa, equipamento): recolhida por padrão; aberta mostra a "
        "faixa de 08h a 18h com o agora marcado e quantos horários livres cada recurso tem. Concluído "
        "em identidade-linha (série concluída); aguardando e em andamento nos tons de estado; o resto neutro.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=12,
            pad=[16, 20, 16, 20],
            align="min",
            sizing=("fixed", "hug"),
            width=1184,
        ),
    )
    return {"Linha do dia": tl}


# -- library page ------------------------------------------------------------------------------

SECTIONS = (
    (
        "Ações",
        "Uma ação principal por região. A cor diz a intenção: primária, secundária, suave (a que faz a linha "
        "avançar), fantasma; perigo sempre isolado e por último.",
    ),
    (
        "Estados, marcadores e contadores",
        "Pílula com ponto: estado que muda. Marcador: propriedade fixa. Contador: "
        "quanto espera por você. Nenhum deles é clicável.",
    ),
    (
        "Campos e escolhas",
        "Rótulo em cima, sempre visível; ajuda embaixo; o erro troca a ajuda e diz como corrigir. "
        "Todo select é lista de escolha com busca.",
    ),
    (
        "Navegação",
        "Três níveis, cada um com forma própria: abas sublinhadas (páginas da área), segmentado (visões da "
        "aba) e chips (filtros). Etapas só onde há sequência real.",
    ),
    ("Cartões e indicadores", "Profundidade por borda de 1 px; sombra só no que flutua."),
    (
        "Tabela",
        "A tabela é o próprio cartão, também vazia: cabeçalho sempre, a linha inteira abre o registro, números "
        "à direita, estados em pílula, linha vazia com o próximo passo.",
    ),
    (
        "Linha do tempo, comentários e listas",
        "O que aconteceu no registro, do mais recente ao mais antigo, com quem fez e quando.",
    ),
    ("Agenda", "O dia por recurso, recolhido por padrão; horários livres como botões, marca só no escolhido."),
    ("Menus e busca", 'Ações raras no menu "…"; busca global por Ctrl + K, com o termo fora do endereço.'),
    (
        "Retorno ao usuário",
        "O sistema diz o que está acontecendo e o que acabou de fazer; o que dá para desfazer "
        "mostra como. Toda tela tem vazio, carregando e erro desenhados.",
    ),
    (
        "Confirmação e sobreposições",
        "Reversível não pergunta; custoso de refazer pede diálogo; o que não se desfaz tem página de confirmação.",
    ),
    (
        "Formulários e estrutura da página",
        "Agrupe os campos por assunto e coloque a ação principal à direita na barra fixa.",
    ),
    (
        "Casco do aplicativo",
        "Duas colunas do topo ao fim, iguais na plataforma e nos produtos: trilho com seletor de "
        "contexto, cabeçalho com busca e os quatro botões; gaveta no celular.",
    ),
)


def build_components(s: Script, icons) -> dict:
    root = s.frame(
        None,
        "Biblioteca",
        x=0,
        y=0,
        layout="vertical",
        gap=96,
        padding=80,
        crossAlign="min",
        sizingH="hug",
        sizingV="hug",
        fill=var("base/ground"),
    )
    s.text(root, "Componentes", "Título/Página", "base/heading", name="Título")
    sec = {title: section(s, root, title, text) for title, text in SECTIONS}
    lib: dict = {}
    lib.update(buttons(s, icons, sec["Ações"]))
    lib["Botão de ícone"] = icon_buttons(s, icons, sec["Ações"])
    lib.update(pills(s, sec["Estados, marcadores e contadores"]))
    lib.update(identity(s, icons, sec["Estados, marcadores e contadores"]))
    lib.update(fields(s, icons, sec["Campos e escolhas"]))
    lib.update(choices(s, icons, sec["Campos e escolhas"]))
    lib.update(menus(s, icons, sec["Menus e busca"], lib))
    lib.update(live_search(s, icons, sec["Campos e escolhas"], lib))
    lib.update(markdown_editor(s, icons, sec["Campos e escolhas"], lib))
    lib.update(navigation(s, icons, sec["Navegação"], lib))
    lib.update(surfaces(s, icons, sec["Cartões e indicadores"], lib))
    lib.update(tables(s, icons, sec["Tabela"], lib))
    lib.update(records(s, icons, sec["Linha do tempo, comentários e listas"], lib))
    lib.update(day_timeline(s, icons, sec["Agenda"], lib))
    lib.update(feedback(s, icons, sec["Retorno ao usuário"], lib))
    lib.update(confirmation(s, icons, sec["Confirmação e sobreposições"], lib))
    lib.update(forms(s, icons, sec["Formulários e estrutura da página"], lib))
    lib.update(overlays(s, icons, sec["Confirmação e sobreposições"], lib))

    lib.update(page_header(s, icons, sec["Formulários e estrutura da página"], lib))
    lib.update(shell(s, icons, sec["Casco do aplicativo"], lib))
    composites(
        s,
        lib,
        icons,
        section(s, root, "Interações e modelos", "Peças reutilizáveis para navegação, ações contextuais e cadastro."),
    )
    return lib
