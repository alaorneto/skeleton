"""Components of the Skeleton library, built smallest first.

Every colour is bound to a variable; layouts are auto layout with the spacing
and radii of docs/ui-design.md. Names follow the code: the description of each
component cites the template or class it stands for.
"""

from __future__ import annotations

from figcraft_script import Ref, Script, var

CONTENT_WIDTH = 1760


# -- small helpers -------------------------------------------------------------


def box(
    s: Script,
    parent,
    name,
    *,
    fill=None,
    stroke=None,
    radius=None,
    layout="horizontal",
    gap=0,
    pad=0,
    align="center",
    main="min",
    sizing=("hug", "hug"),
    stroke_weight=1,
    **props,
) -> Ref:
    props.update(
        layout=layout, gap=gap, padding=pad, crossAlign=align, mainAlign=main, sizingH=sizing[0], sizingV=sizing[1]
    )
    props["fill"] = var(fill) if fill else "none"
    if stroke:
        props.update(stroke=var(stroke), strokeWeight=stroke_weight, strokeAlign="inside")
    if radius is not None:
        props["cornerRadius"] = radius
    return s.frame(parent, name, **props)


def comp_props(
    *,
    fill=None,
    stroke=None,
    radius=None,
    layout="horizontal",
    gap=0,
    pad=0,
    align="center",
    main="min",
    sizing=("hug", "hug"),
    stroke_weight=1,
    **props,
) -> dict:
    props.update(
        layout=layout, gap=gap, padding=pad, crossAlign=align, mainAlign=main, sizingH=sizing[0], sizingV=sizing[1]
    )
    props["fill"] = var(fill) if fill else "none"
    if stroke:
        props.update(stroke=var(stroke), strokeWeight=stroke_weight, strokeAlign="inside")
    if radius is not None:
        props["cornerRadius"] = radius
    return props


def style_layer(s: Script, ref, *, fill=None, stroke=None, stroke_weight=1, **props):
    if fill is not None:
        props["fill"] = var(fill) if fill else "none"
    if stroke is not None:
        props.update(stroke=var(stroke) if stroke else "none", strokeWeight=stroke_weight, strokeAlign="inside")
    if props:
        s.set(ref, **props)


def focus_ring(s: Script, ref) -> None:
    """2 px ring in the focus colour, 2 px away from the control (docs: foco)."""
    s.set(
        ref,
        effects=[
            {"type": "dropShadow", "color": "#3859ED", "offset": [0, 0], "radius": 0, "spread": 4},
            {"type": "dropShadow", "color": "#FFFFFF", "offset": [0, 0], "radius": 0, "spread": 2},
        ],
    )
    s.bind(ref, "effects/0/color", "tema/foco")
    s.bind(ref, "effects/1/color", "base/ground")


def shadow(s: Script, ref, name="Sombra/Flutuante") -> None:
    s.cmd("style.apply", {"ids": [ref], "style": name})


def icon(s: Script, icons, parent, name, size=16, tone=None, layer="Ícone") -> Ref:
    """An instance of the icon at its real size (never scaled: a swapped icon keeps its size).

    The tone is the mode of the Ícone collection on the instance.
    """
    ref = s.instance(icons[name, icon_size(size)], parent, name=layer)
    if tone:
        s.mode(ref, "Ícone", tone)
    return ref


def icon_size(size: int) -> int:
    """Icons exist at 16, 20 and 24 px: the nearest one at or above the size asked for."""
    return 16 if size <= 16 else 20 if size <= 20 else 24


def section(s: Script, root, title, description) -> Ref:
    block = box(s, root, title, layout="vertical", gap=8, align="min")
    s.text(block, title, "Título/Página", "base/heading")
    s.text(block, description, "Texto/Descrição", "base/secondary", width=1100, textAutoResize="height")
    return box(
        s,
        block,
        "Conteúdo",
        gap=48,
        align="min",
        wrap=True,
        crossGap=48,
        sizing=("fixed", "hug"),
        width=CONTENT_WIDTH,
        paddingTop=16,
    )


# -- atoms ----------------------------------------------------------------------

BUTTON_KINDS = {
    # kind: (fill, stroke, text, hover fill, hover stroke, icon tone)
    "Primário": ("tema/marca", None, "base/on-primary", "tema/marca-hover", None, "Sobre a marca"),
    "Secundário": ("base/card", "base/edge", "base/body", "base/wash", "base/strong", "Corpo"),
    "Suave": (
        "tema/marca-névoa",
        "tema/marca-névoa-linha",
        "tema/marca-tinta",
        "tema/marca-névoa",
        "tema/marca",
        "Marca tinta",
    ),
    "Fantasma": (None, None, "tema/link", "base/wash", None, "Link"),
    "Neutro": (None, None, "base/strong", "base/wash", None, "Corpo"),
    "Perigo contorno": (
        "base/card",
        "estado/falha/borda",
        "estado/falha/link",
        "estado/falha/fundo",
        "estado/falha/borda",
        "Falha",
    ),
    "Perigo": ("estado/falha/sólido", None, "base/on-primary", "estado/falha/link", None, "Sobre a marca"),
}
STATES = ("Padrão", "Hover", "Foco", "Desabilitado")


def buttons(s: Script, icons, parent) -> dict:
    out = {}

    def make(kind, state, size):
        fill, stroke, ink, hfill, hstroke, tone = BUTTON_KINDS[kind]
        small = size == "Pequeno"

        def build(main):
            f, st = (hfill, hstroke or stroke) if state == "Hover" else (fill, stroke)
            if state == "Foco" and not f:
                f = "base/card"  # the ring is a shadow: a layer without fill casts none
            style_layer(s, main, fill=f or "", stroke=st or "")
            if state == "Foco":
                focus_ring(s, main)
            if state == "Desabilitado":
                s.set(main, opacity=0.45)
            ic = icon(s, icons, main, "plus", 16, tone)
            s.set(ic, visible=False)
            label = s.text(
                main, "Salvar alterações" if kind == "Primário" else "Rótulo", "Texto/Corpo médio", ink, name="Rótulo"
            )
            return {"Rótulo": label, "Mostrar ícone": ic, "Ícone": ic}

        return ({"Tipo": kind, "Estado": state, "Tamanho": size}, build), small

    variants = []
    for kind in BUTTON_KINDS:
        for state in STATES:
            variants.append(make(kind, state, "Padrão")[0])
    for kind in BUTTON_KINDS:
        variants.append(make(kind, "Padrão", "Pequeno")[0])
    variants.append(make("Secundário", "Desabilitado", "Pequeno")[0])

    # Two component shapes (40 and 32 px): build the sets with per-variant size.
    mains = []
    layers = []
    for values, build in variants:
        small = values["Tamanho"] == "Pequeno"
        props = comp_props(
            radius=8,
            gap=6 if small else 8,
            pad=[0, 12, 0, 12] if small else [0, 16, 0, 16],
            height=32 if small else 40,
            sizing=("hug", "fixed"),
            main="center",
        )
        label = ", ".join(f"{k}={v}" for k, v in values.items())
        main = s.component(parent, label, **props)
        mains.append(main)
        layers.append(build(main))
        s.bind(main, "cornerRadius", "raio/controle")
    group = s.cmd("component.combineVariants", {"ids": mains}, keep=True)
    s.set(
        group,
        name="Botão",
        layout="grid",
        gridColumns=4,
        gap=16,
        crossGap=16,
        padding=20,
        sizingH="hug",
        sizingV="hug",
        cornerRadius=8,
        description="btn + btn-primary | btn-secondary | btn-soft | btn-ghost | btn-danger-outline | btn-danger; "
        "btn-sm = Pequeno (32 px). Uma primária por região; a cor diz a intenção.",
    )
    s._wire_properties(group, layers, ["Rótulo"], {"Mostrar ícone": False}, ["Ícone"])
    out["Botão"] = group
    return out


def icon_buttons(s: Script, icons, parent) -> Ref:
    variants = []
    for kind in ("Secundário", "Fantasma", "Neutro", "Suave", "Perigo contorno"):
        fill, stroke, _, hfill, hstroke, tone = BUTTON_KINDS[kind]
        for size in (36, 32):
            for state in ("Padrão", "Hover", "Foco"):

                def build(
                    main,
                    kind=kind,
                    size=size,
                    state=state,
                    fill=fill,
                    stroke=stroke,
                    hfill=hfill,
                    hstroke=hstroke,
                    tone=tone,
                ):
                    f, st = (hfill, hstroke or stroke) if state == "Hover" else (fill, stroke)
                    if state == "Foco" and not f:
                        f = "base/card"
                    style_layer(s, main, fill=f or "", stroke=st or "", width=size, height=size)
                    if state == "Foco":
                        focus_ring(s, main)
                    ic = icon(s, icons, main, "pencil", 20 if size == 36 else 16, tone)
                    return {"Ícone": ic}

                variants.append(({"Tipo": kind, "Tamanho": str(size), "Estado": state}, build))
    group, _ = s.variant_set(
        parent,
        "Botão de ícone",
        variants,
        columns=6,
        swap_props=["Ícone"],
        description="components/icon-button.html (btn-icon). Rótulo obrigatório vira aria-label e dica.",
        **comp_props(radius=8, main="center", sizing=("fixed", "fixed")),
    )
    return group


TONES = {
    "Feito": "feito",
    "Em andamento": "andamento",
    "Atenção": "atenção",
    "Falha": "falha",
    "Neutro": "neutro",
}


def pills(s: Script, parent) -> dict:
    def status(tone):
        key = TONES[tone]

        def build(main):
            style_layer(s, main, fill=f"estado/{key}/fundo", stroke=f"estado/{key}/borda")
            s.node("ellipse", main, "Ponto", width=6, height=6, fill=var(f"estado/{key}/texto"))
            label = s.text(
                main,
                {
                    "Feito": "Ativa",
                    "Em andamento": "Em andamento",
                    "Atenção": "Pendente",
                    "Falha": "Falhou",
                    "Neutro": "Rascunho",
                }[tone],
                "Texto/Legenda média",
                f"estado/{key}/texto",
                name="Rótulo",
            )
            return {"Rótulo": label}

        return ({"Tom": tone}, build)

    pill, _ = s.variant_set(
        parent,
        "Pílula de estado",
        [status(t) for t in TONES],
        columns=5,
        text_props=["Rótulo"],
        description="status_badge: estado que muda com o tempo. Redonda, com ponto. Nunca clicável.",
        **comp_props(radius=999, gap=6, pad=[0, 8, 0, 8], height=22, sizing=("hug", "fixed")),
    )

    def marker(tone):
        key = TONES[tone]

        def build(main):
            style_layer(s, main, fill=f"estado/{key}/fundo", stroke=f"estado/{key}/borda")
            label = s.text(
                main,
                {"Em andamento": "Padrão", "Atenção": "Travada", "Falha": "Segredo", "Neutro": "Somente leitura"}[tone],
                "Texto/Legenda média",
                f"estado/{key}/texto",
                name="Rótulo",
            )
            return {"Rótulo": label}

        return ({"Tom": tone}, build)

    mark, _ = s.variant_set(
        parent,
        "Marcador",
        [marker(t) for t in ("Em andamento", "Atenção", "Falha", "Neutro")],
        columns=4,
        text_props=["Rótulo"],
        description="marker: propriedade fixa (Obrigatório, Somente leitura, Segredo). Retangular, sem ponto; "
        "nunca no tom Feito.",
        **comp_props(radius=6, pad=[0, 6, 0, 6], height=22, sizing=("hug", "fixed")),
    )

    def counter(kind):
        def build(main):
            fill, ink = ("tema/marca", "base/on-primary") if kind == "Marca" else ("base/wash", "base/secondary")
            style_layer(s, main, fill=fill)
            label = s.text(main, "3", "Texto/Legenda média", ink, name="Número")
            return {"Número": label}

        return ({"Tipo": kind}, build)

    count, _ = s.variant_set(
        parent,
        "Contador",
        [counter("Marca"), counter("Neutro")],
        columns=2,
        text_props=["Número"],
        description='counter: contagem (não lidas, tarefas). "9+" acima de 9; oculto em zero.',
        **comp_props(radius=999, pad=[0, 6, 0, 6], height=20, main="center", sizing=("hug", "fixed"), minWidth=20),
    )

    dot = s.single(
        parent,
        "Ponto de atenção",
        lambda main: {},
        description="attention-dot: há novidade, sem quantidade. Motivo em texto para leitor de tela.",
        width=8,
        height=8,
        fill=var("tema/marca"),
        cornerRadius=999,
    )

    def category(color):
        def build(main):
            s.node("ellipse", main, "Ponto", width=8, height=8, fill=var(f"categoria/{color}"))
            label = s.text(main, CATEGORY_SAMPLES[color], "Texto/Corpo", "base/body", name="Rótulo")
            return {"Rótulo": label}

        return ({"Cor": color}, build)

    cat, _ = s.variant_set(
        parent,
        "Categoria",
        [category(c) for c in CATEGORY_SAMPLES],
        columns=4,
        text_props=["Rótulo"],
        description="Tipo ou grupo sem ordem (tipo de compromisso, assunto): sempre um ponto da paleta categórica "
        "ao lado do nome, nunca a cor sozinha.",
        **comp_props(gap=8, sizing=("hug", "fixed"), height=24),
    )
    return {"Pílula de estado": pill, "Marcador": mark, "Contador": count, "Ponto de atenção": dot, "Categoria": cat}


CATEGORY_SAMPLES = {
    "blue": "Reunião",
    "green": "Retorno",
    "amber": "Encaixe",
    "red": "Urgente",
    "purple": "Avaliação",
    "teal": "Remoto",
    "gray": "Sem tipo",
    "pink": "Evento",
}


def identity(s: Script, icons, parent) -> dict:
    def avatar(size):
        def build(main):
            style_layer(s, main, fill="tema/identidade-névoa", width=size, height=size)
            label = s.text(
                main,
                "AS",
                "Texto/Legenda média" if size < 40 else "Texto/Corpo forte",
                "tema/identidade",
                name="Iniciais",
            )
            return {"Iniciais": label}

        return ({"Tamanho": str(size)}, build)

    av, _ = s.variant_set(
        parent,
        "Avatar",
        [avatar(24), avatar(32), avatar(40)],
        columns=3,
        text_props=["Iniciais"],
        description="components/avatar.html: iniciais sobre a cor de identidade, nunca a de ação.",
        **comp_props(radius=999, main="center", sizing=("fixed", "fixed")),
    )

    def tile(size):
        def build(main):
            style_layer(s, main, fill="tema/identidade-névoa", width=size, height=size)
            ic = icon(s, icons, main, "building", 20 if size == 40 else 16, "Identidade")
            return {"Ícone": ic}

        return ({"Tamanho": str(size)}, build)

    tl, _ = s.variant_set(
        parent,
        "Ladrilho de ícone",
        [tile(32), tile(40)],
        columns=2,
        swap_props=["Ícone"],
        description="link-card-icon / stat icon: ícone do conceito na cor de identidade.",
        **comp_props(radius=8, main="center", sizing=("fixed", "fixed")),
    )

    def tip(main):
        label = s.text(main, "Editar", "Texto/Legenda média", "base/sobre-inverso", name="Texto")
        return {"Texto": label}

    tooltip = s.single(
        parent,
        "Dica",
        tip,
        text_props=["Texto"],
        description="data-tooltip: aparece no hover e no foco, sem script.",
        **comp_props(fill="base/inverso", radius=6, pad=[4, 8, 4, 8]),
    )
    shadow(s, tooltip, "Sombra/Cartão")
    return {"Avatar": av, "Ladrilho de ícone": tl, "Dica": tooltip}


# -- form controls ----------------------------------------------------------------


def fields(s: Script, icons, parent) -> dict:
    out = {}

    def text_field(state, area=False):
        def build(main):
            label = s.text(main, "Nome da organização", "Texto/Rótulo", "base/body", name="Rótulo")
            control = box(
                s,
                main,
                "Controle",
                fill="base/wash" if state == "Desabilitado" else "base/card",
                stroke={"Foco": "tema/foco", "Erro": "estado/falha/sólido"}.get(state, "base/edge"),
                stroke_weight=2 if state == "Foco" else 1,
                radius=8,
                pad=[10, 12, 10, 12] if area else [0, 12, 0, 12],
                align="min" if area else "center",
                sizing=("fill", "fixed"),
                height=96 if area else 40,
            )
            # The 2 px focus stroke is inside the field. An outer ring clips when help is hidden.
            value_text, ink = {
                "Padrão": ("Ex.: Organização Exemplo", "base/secondary"),
                "Preenchido": ("Organização Exemplo", "base/body"),
                "Foco": ("Organização Ex", "base/body"),
                "Erro": ("org@", "base/body"),
                "Desabilitado": ("organizacao-exemplo", "base/disabled"),
            }[state]
            value = s.text(
                control, value_text, "Texto/Corpo", ink, name="Valor", sizingH="fill", textAutoResize="height"
            )
            if state == "Erro":
                help_row = box(s, main, "Erro", gap=6, sizing=("fill", "hug"))
                icon(s, icons, help_row, "error", 16, "Falha")
                helper = s.text(
                    help_row,
                    "Informe um email completo, como nome@empresa.com.br.",
                    "Texto/Legenda",
                    "estado/falha/texto",
                    name="Ajuda",
                    sizingH="fill",
                    textAutoResize="height",
                )
                return {"Rótulo": label, "Valor": value, "Ajuda": helper, "Mostrar ajuda": help_row}
            helper = s.text(
                main,
                "Aparece no cabeçalho e nos emails.",
                "Texto/Legenda",
                "base/secondary",
                name="Ajuda",
                sizingH="fill",
                textAutoResize="height",
            )
            return {"Rótulo": label, "Valor": value, "Ajuda": helper, "Mostrar ajuda": helper}

        return ({"Estado": state}, build)

    states = ("Padrão", "Foco", "Preenchido", "Erro", "Desabilitado")
    out["Campo de texto"], _ = s.variant_set(
        parent,
        "Campo de texto",
        [text_field(st) for st in states],
        columns=5,
        text_props=["Rótulo", "Valor", "Ajuda"],
        bool_props={"Mostrar ajuda": True},
        description="components/form-field.html: rótulo em cima, ajuda embaixo; o erro ocupa o lugar da ajuda "
        'com ícone. Só o opcional leva "(opcional)". Placeholder só para formato.',
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=320),
    )
    out["Área de texto"], _ = s.variant_set(
        parent,
        "Área de texto",
        [text_field(st, area=True) for st in ("Padrão", "Foco", "Erro")],
        columns=3,
        text_props=["Rótulo", "Valor", "Ajuda"],
        bool_props={"Mostrar ajuda": True},
        description="textarea com a mesma anatomia do campo de texto.",
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=320),
    )

    # Combobox option and open panel.
    def option(state):
        def build(main):
            style_layer(s, main, fill={"Hover": "base/wash", "Escolhida": "tema/marca-névoa"}.get(state, ""))
            label = s.text(
                main,
                "Organização Exemplo",
                "Texto/Corpo médio" if state == "Escolhida" else "Texto/Corpo",
                "tema/marca-tinta" if state == "Escolhida" else "base/body",
                name="Rótulo",
                sizingH="fill",
                textAutoResize="height",
            )
            check = icon(s, icons, main, "check", 16, "Marca tinta")
            if state != "Escolhida":
                s.set(check, visible=False)
            return {"Rótulo": label}

        return ({"Estado": state}, build)

    out["Opção"], _ = s.variant_set(
        parent,
        "Lista de escolha/Opção",
        [option(st) for st in ("Padrão", "Hover", "Escolhida")],
        columns=3,
        text_props=["Rótulo"],
        description="role=option; a escolhida tem visto e fundo da névoa da marca.",
        **comp_props(radius=6, gap=8, pad=[0, 10, 0, 10], height=36, sizing=("fixed", "fixed"), width=296),
    )

    def panel(main):
        search = box(
            s,
            main,
            "Busca",
            gap=8,
            pad=[0, 10, 0, 10],
            sizing=("fill", "fixed"),
            height=36,
            stroke="base/line",
            radius=6,
        )
        icon(s, icons, search, "search", 16, "Secundário")
        typed = s.text(search, "Org", "Texto/Corpo", "base/body", name="Termo")
        for _i, (name, state) in enumerate(
            (("Organização Exemplo", "Escolhida"), ("Organização Norte", "Hover"), ("Organização Sul", "Padrão"))
        ):
            s.instance(out["Opção"], main, sizingH="fill", props={"Estado": state, "Rótulo": name})
        return {"Termo": typed}

    out["Painel de escolha"] = s.single(
        parent,
        "Lista de escolha/Painel",
        panel,
        text_props=["Termo"],
        description="Painel aberto da lista de escolha (combobox): campo de busca e opções; teclado com setas.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=8,
            layout="vertical",
            gap=2,
            pad=6,
            align="min",
            sizing=("fixed", "hug"),
            width=320,
        ),
    )
    s.cmd("style.apply", {"ids": [out["Painel de escolha"]], "style": "Sombra/Flutuante"})

    def select(state):
        def build(main):
            label = s.text(main, "Organização", "Texto/Rótulo", "base/body", name="Rótulo")
            control = box(
                s,
                main,
                "Controle",
                fill="base/wash" if state == "Desabilitado" else "base/card",
                stroke="tema/foco" if state in ("Foco", "Aberta") else "base/edge",
                stroke_weight=2 if state in ("Foco", "Aberta") else 1,
                radius=8,
                gap=8,
                pad=[0, 16, 0, 12],
                sizing=("fill", "fixed"),
                height=40,
            )
            if state in ("Foco", "Aberta"):
                focus_ring(s, control)
            value = s.text(
                control,
                "Selecione" if state == "Padrão" else "Organização Exemplo",
                "Texto/Corpo",
                {"Padrão": "base/secondary", "Desabilitado": "base/disabled"}.get(state, "base/body"),
                name="Valor",
                sizingH="fill",
                textAutoResize="height",
            )
            icon(s, icons, control, "chevron-down", 16, "Desabilitado" if state == "Desabilitado" else "Secundário")
            if state == "Aberta":
                s.instance(out["Painel de escolha"], main, sizingH="fill")
            return {"Rótulo": label, "Valor": value}

        return ({"Estado": state}, build)

    out["Lista de escolha"], _ = s.variant_set(
        parent,
        "Lista de escolha",
        [select(st) for st in ("Padrão", "Preenchida", "Foco", "Aberta", "Desabilitado")],
        columns=3,
        text_props=["Rótulo", "Valor"],
        description="select com busca (combobox): todo select do núcleo vira lista de escolha com campo de busca; "
        "sem script, o select nativo.",
        **comp_props(layout="vertical", gap=6, align="min", clip=False, sizing=("fixed", "hug"), width=320),
    )

    def otp_field(main):
        label = s.text(main, "Código de verificação", "Texto/Rótulo", "base/body", name="Rótulo", textAlign="center")
        otp_wrap = box(
            s,
            main,
            "Campo OTP",
            fill="base/card",
            stroke="tema/marca-névoa-linha",
            stroke_weight=2,
            radius=8,
            gap=24,
            pad=[4, 12, 8, 12],
            align="max",
            main="center",
        )
        for group_idx, slots_cfg in enumerate(
            (
                (("*", False), ("*", False), ("*", False)),
                (("*", False), ("", True), ("", False)),
            )
        ):
            grp = box(s, otp_wrap, f"Grupo {group_idx + 1}", gap=8, align="max")
            for slot_idx, (char, is_current) in enumerate(slots_cfg):
                slot = box(
                    s,
                    grp,
                    f"Posição {group_idx * 3 + slot_idx + 1}",
                    stroke="tema/marca" if is_current else "base/strong",
                    strokeBottomWeight=2,
                    strokeTopWeight=0,
                    strokeLeftWeight=0,
                    strokeRightWeight=0,
                    main="center",
                    align="center",
                    sizing=("fixed", "fixed"),
                    width=38,
                    height=56,
                )
                if char:
                    s.text(
                        slot,
                        char,
                        "Título/Página",
                        "base/heading",
                        name="Dígito",
                        fontFamily="IBM Plex Mono",
                        fontSize=34,
                        lineHeight=40,
                        fontWeight=600,
                    )
        helper = s.text(
            main,
            "O código renova a cada 30 segundos.",
            "Texto/Legenda",
            "base/secondary",
            name="Ajuda",
            textAlign="center",
        )
        return {"Rótulo": label, "Ajuda": helper}

    out["Código MFA"] = s.single(
        parent,
        "Campo/Código MFA",
        otp_field,
        text_props=["Rótulo", "Ajuda"],
        description="otp-input (#1118): seis posições sublinhadas em dois grupos de três; dígitos mascarados em asterisco grande e posição ativa na cor da marca.",
        **comp_props(layout="vertical", gap=10, align="center", sizing=("fixed", "hug"), width=360),
    )
    return out


def choices(s: Script, icons, parent) -> dict:
    out = {}

    def check(value, state, radio=False):
        def build(main):
            on = value in ("Marcada", "Indeterminada", "Marcado")
            mark = box(
                s,
                main,
                "Caixa",
                radius=999 if radio else 4,
                main="center",
                sizing=("fixed", "fixed"),
                width=18,
                height=18,
                fill=("tema/marca" if on and not radio else "base/card")
                if state != "Desabilitado"
                else ("base/disabled" if on and not radio else "base/wash"),
                stroke=(None if on and not radio else ("tema/marca" if on else "base/edge")),
                stroke_weight=1.5,
            )
            if state == "Foco":
                focus_ring(s, mark)
            if radio and on:
                s.node("ellipse", mark, "Ponto", width=8, height=8, fill=var("tema/marca"))
            elif on:
                icon(s, icons, mark, "check" if value == "Marcada" else "close", 14, "Sobre a marca")
            label = s.text(
                main,
                "Receber o resumo semanal",
                "Texto/Corpo",
                "base/disabled" if state == "Desabilitado" else "base/body",
                name="Rótulo",
            )
            return {"Rótulo": label}

        return ({"Valor": value, "Estado": state}, build)

    out["Caixa de seleção"], _ = s.variant_set(
        parent,
        "Caixa de seleção",
        [check(v, st) for v in ("Desmarcada", "Marcada") for st in ("Padrão", "Foco", "Desabilitado")],
        columns=3,
        text_props=["Rótulo"],
        description="checkbox com rótulo clicável; alvo da linha inteira com 32 px (44 px no celular).",
        **comp_props(gap=8, height=32, sizing=("hug", "fixed")),
    )
    out["Rádio"], _ = s.variant_set(
        parent,
        "Rádio",
        [check(v, st, radio=True) for v in ("Desmarcado", "Marcado") for st in ("Padrão", "Foco", "Desabilitado")],
        columns=3,
        text_props=["Rótulo"],
        description="radio: até 4 opções curtas viram rádios ou segmentado.",
        **comp_props(gap=8, height=32, sizing=("hug", "fixed")),
    )

    def card(state):
        def build(main):
            chosen = state == "Escolhido"
            style_layer(
                s,
                main,
                fill="tema/marca-névoa" if chosen else "base/card",
                stroke="tema/marca" if chosen else "base/line",
                stroke_weight=2 if chosen else 1,
            )
            if not chosen and state != "Desabilitado":
                shadow(s, main, "Sombra/Cartão")
            if state == "Desabilitado":
                s.set(main, opacity=0.5)
            ic = icon(s, icons, main, "cube", 20, "Marca tinta" if chosen else "Secundário")
            texts = box(s, main, "Textos", layout="vertical", gap=4, align="min", sizing=("fill", "hug"))
            title = s.text(
                texts, "Pacote base", "Texto/Corpo forte", "tema/marca-tinta" if chosen else "base/body", name="Título"
            )
            detail = s.text(
                texts,
                "O nível que a organização assina.",
                "Texto/Apoio",
                "base/secondary",
                name="Descrição",
                sizingH="fill",
                textAutoResize="height",
            )
            radio = box(
                s,
                main,
                "Indicador",
                radius=999,
                main="center",
                sizing=("fixed", "fixed"),
                width=18,
                height=18,
                fill="base/card",
                stroke="tema/marca" if chosen else "base/edge",
                stroke_weight=1.5,
            )
            if chosen:
                s.node("ellipse", radio, "Ponto", width=8, height=8, fill=var("tema/marca"))
            return {"Título": title, "Descrição": detail, "Ícone": ic}

        return ({"Estado": state}, build)

    out["Cartão de escolha"], _ = s.variant_set(
        parent,
        "Cartão de escolha",
        [card(st) for st in ("Padrão", "Escolhido", "Desabilitado")],
        columns=3,
        text_props=["Título", "Descrição"],
        swap_props=["Ícone"],
        description="ChoiceCards: 2 a 5 opções com descrição; 72 px de altura mínima; 12 px entre cartões.",
        **comp_props(
            radius=12, gap=12, pad=[16, 16, 16, 16], align="min", sizing=("fixed", "hug"), width=352, minHeight=76
        ),
    )
    return out


# -- navigation ------------------------------------------------------------------


def navigation(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def tab(state):
        def build(main):
            active = state == "Ativa"
            if state == "Hover":
                style_layer(s, main, fill="base/wash")
            ic = icon(s, icons, main, "settings", 20, "Link" if active else "Secundário")
            label = s.text(
                main, "Configuração", "Texto/Corpo médio", "tema/link" if active else "base/secondary", name="Rótulo"
            )
            count = s.instance(atoms["Contador"], main, name="Contador", props={"Tipo": "Neutro", "Número": "1"})
            s.set(count, visible=False)
            if active:  # the 3 px mark is the tab's own bottom border
                s.set(
                    main,
                    stroke=var("tema/marca"),
                    strokeAlign="inside",
                    strokeBottomWeight=3,
                    strokeTopWeight=0,
                    strokeLeftWeight=0,
                    strokeRightWeight=0,
                )
            return {"Rótulo": label, "Ícone": ic, "Mostrar ícone": ic, "Mostrar contador": count}

        return ({"Estado": state}, build)

    out["Aba"], _ = s.variant_set(
        parent,
        "Navegação/Aba",
        [tab(st) for st in ("Ativa", "Inativa", "Hover")],
        columns=3,
        text_props=["Rótulo"],
        bool_props={"Mostrar ícone": True, "Mostrar contador": False},
        swap_props=["Ícone"],
        description="link-tabs (nível 1): sublinhada, marca inferior de 3 px; aria-current=page. Até 7 abas.",
        **comp_props(gap=8, pad=[0, 12, 0, 12], height=44, sizing=("hug", "fixed")),
    )

    def tabbar(main):
        for label, state, ic in (
            ("Configuração", "Ativa", "settings"),
            ("Atualizações do núcleo", "Inativa", "refresh"),
            ("Nós", "Inativa", "rectangle-group"),
            ("Jobs", "Inativa", "queue-list"),
            ("Aparência", "Inativa", "paint-brush"),
        ):
            props = {"Estado": state, "Rótulo": label, "Ícone": icons[ic, 20]}
            if label == "Jobs":
                props["Mostrar contador"] = True
            s.instance(out["Aba"], main, props=props)
        return {}

    out["Barra de abas"] = s.single(
        parent,
        "Navegação/Barra de abas",
        tabbar,
        description='Linha de base de 1 px sob as abas em toda a largura da página; abas excedentes vão para "Mais".',
        **comp_props(
            gap=4,
            align="max",
            sizing=("fixed", "hug"),
            width=TABLE_WIDTH,
            stroke="base/line",
            strokeBottomWeight=1,
            strokeTopWeight=0,
            strokeLeftWeight=0,
            strokeRightWeight=0,
        ),
    )

    def seg(state):
        def build(main):
            active = state == "Ativa"
            style_layer(s, main, fill="base/card" if active else "")
            if active:
                shadow(s, main, "Sombra/Cartão")
            label = s.text(
                main,
                "Fontes" if active else "Histórico",
                "Texto/Rótulo",
                "base/body" if active else "base/secondary",
                name="Rótulo",
            )
            return {"Rótulo": label}

        return ({"Estado": state}, build)

    out["Opção do segmentado"], _ = s.variant_set(
        parent,
        "Navegação/Opção do segmentado",
        [seg("Ativa"), seg("Inativa")],
        columns=2,
        text_props=["Rótulo"],
        description="Uma opção do segmentado; a ativa é um cartão branco no trilho cinza.",
        **comp_props(radius=6, pad=[0, 12, 0, 12], height=30, main="center", sizing=("hug", "fixed")),
    )

    def segmented(main):
        for label, state in (
            ("Visão geral", "Inativa"),
            ("Histórico", "Inativa"),
            ("Fontes", "Ativa"),
            ("Publicadores", "Inativa"),
            ("Resgate", "Inativa"),
        ):
            s.instance(out["Opção do segmentado"], main, props={"Estado": state, "Rótulo": label})
        return {}

    out["Segmentado"] = s.single(
        parent,
        "Navegação/Segmentado",
        segmented,
        description="segmented (nível 2): troca a visão dentro da aba; setas do teclado andam entre as opções.",
        **comp_props(fill="base/wash", radius=8, gap=2, pad=4),
    )

    def chip(state):
        def build(main):
            on = state == "Ligado"
            style_layer(
                s,
                main,
                fill="tema/marca-névoa" if on else "base/card",
                stroke="tema/marca-névoa-linha" if on else "base/line",
            )
            ic = icon(s, icons, main, "check", 14, "Marca tinta")
            if not on:
                s.set(ic, visible=False)
            label = s.text(
                main,
                "Todos" if on else "Conta",
                "Texto/Rótulo",
                "tema/marca-tinta" if on else "base/body",
                name="Rótulo",
            )
            count = s.text(main, "12", "Texto/Legenda", "base/secondary", name="Contagem")
            s.set(count, visible=False)
            return {"Rótulo": label, "Contagem": count, "Mostrar contagem": count}

        return ({"Estado": state}, build)

    out["Chip de filtro"], _ = s.variant_set(
        parent,
        "Navegação/Chip de filtro",
        [chip("Ligado"), chip("Desligado")],
        columns=2,
        text_props=["Rótulo", "Contagem"],
        bool_props={"Mostrar contagem": False},
        description="filter-chips (nível 3): link que liga ou desliga o filtro; até 4 opções.",
        **comp_props(radius=999, gap=6, pad=[0, 12, 0, 12], height=32, sizing=("hug", "fixed")),
    )

    def crumbs(main):
        a = s.text(main, "Instância", "Texto/Rótulo", "tema/link", name="Nível 1")
        icon(s, icons, main, "chevron-right", 14, "Secundário")
        b = s.text(main, "Atualizações do núcleo", "Texto/Rótulo", "tema/link", name="Nível 2")
        icon(s, icons, main, "chevron-right", 14, "Secundário")
        c = s.text(main, "Plano de atualização", "Texto/Rótulo", "base/secondary", name="Atual")
        return {"Nível 1": a, "Nível 2": b, "Atual": c}

    out["Trilha"] = s.single(
        parent,
        "Navegação/Trilha",
        crumbs,
        text_props=["Nível 1", "Nível 2", "Atual"],
        description="breadcrumbs: os ancestrais são links; o nível atual é texto.",
        **comp_props(gap=6),
    )

    def short(main):
        a = s.text(main, "Início", "Texto/Rótulo", "tema/link", name="Origem")
        icon(s, icons, main, "chevron-right", 14, "Secundário")
        b = s.text(main, "Acesso restrito", "Texto/Rótulo", "base/secondary", name="Atual")
        return {"Origem": a, "Atual": b}

    out["Trilha curta"] = s.single(
        parent,
        "Navegação/Trilha curta",
        short,
        text_props=["Origem", "Atual"],
        description="Subnível direto ou celular. O nível atual é texto e o pai leva de volta à origem.",
        **comp_props(gap=6),
    )

    def step(state):
        def build(main):
            dot = box(
                s,
                main,
                "Número",
                radius=999,
                main="center",
                sizing=("fixed", "fixed"),
                width=22,
                height=22,
                fill={"Concluída": "estado/feito/fundo", "Atual": "tema/marca"}.get(state, "base/card"),
                stroke="base/edge" if state == "Futura" else None,
            )
            if state == "Concluída":
                icon(s, icons, dot, "check", 14, "Feito")
                number = None
            else:
                number = s.text(
                    dot,
                    "3" if state == "Atual" else "4",
                    "Texto/Legenda média",
                    "base/on-primary" if state == "Atual" else "base/secondary",
                    name="Número",
                )
            label = s.text(
                main,
                {"Concluída": "Conferir o impacto", "Atual": "Aprovar", "Futura": "Acompanhar"}[state],
                "Texto/Corpo forte" if state == "Atual" else "Texto/Corpo",
                {"Atual": "tema/link", "Futura": "base/secondary"}.get(state, "base/body"),
                name="Rótulo",
            )
            layers = {"Rótulo": label}
            if number:
                layers["Número"] = number
            return layers

        return ({"Estado": state}, build)

    out["Etapa"], _ = s.variant_set(
        parent,
        "Navegação/Etapa",
        [step(st) for st in ("Concluída", "Atual", "Futura")],
        columns=3,
        text_props=["Rótulo", "Número"],
        description="flow-steps: aria-current=step na atual; só concluídas e a atual viram link.",
        **comp_props(gap=8, height=32, sizing=("hug", "fixed")),
    )

    def steps(main):
        for i, (label, state) in enumerate(
            (
                ("Preparar", "Concluída"),
                ("Conferir o impacto", "Concluída"),
                ("Aprovar", "Atual"),
                ("Acompanhar", "Futura"),
            )
        ):
            if i:
                s.node(
                    "rectangle",
                    main,
                    "Conector",
                    width=40,
                    height=1,
                    fill=var("estado/feito/borda" if state != "Futura" else "base/line"),
                )
            props = {"Estado": state, "Rótulo": label}
            if state != "Concluída":
                props["Número"] = str(i + 1)
            s.instance(out["Etapa"], main, props=props)
        s.frame(main, "Espaço", sizingH="fill", height=1)
        total = s.text(main, "Passo 3 de 4", "Texto/Apoio", "base/secondary", name="Progresso")
        return {"Progresso": total}

    out["Etapas"] = s.single(
        parent,
        "Navegação/Etapas",
        steps,
        text_props=["Progresso"],
        description="components/flow-steps.html: até 5 passos em linha; fluxo longo vai em etapas na lateral.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            gap=12,
            pad=[12, 20, 12, 20],
            sizing=("fixed", "hug"),
            width=880,
        ),
    )

    def pagination(main):
        summary = s.text(main, "Mostrando 1–20 de 143", "Texto/Apoio", "base/secondary", name="Resumo")
        s.frame(main, "Espaço", sizingH="fill", height=1)
        s.instance(
            atoms["Botão"],
            main,
            props={"Tipo": "Secundário", "Estado": "Desabilitado", "Tamanho": "Pequeno", "Rótulo": "Anterior"},
        )
        s.instance(atoms["Botão"], main, props={"Tipo": "Secundário", "Tamanho": "Pequeno", "Rótulo": "Próxima"})
        return {"Resumo": summary}

    out["Paginação"] = s.single(
        parent,
        "Navegação/Paginação",
        pagination,
        text_props=["Resumo"],
        description="skeleton/web/pagination.html; lista vazia não pagina.",
        **comp_props(gap=8, sizing=("fixed", "hug"), width=TABLE_WIDTH),
    )
    return out


# -- surfaces ----------------------------------------------------------------------


def surfaces(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def card(main):
        head = box(s, main, "Cabeçalho", gap=12, sizing=("fill", "hug"))
        title = s.text(
            head,
            "Próximos passos",
            "Título/Bloco",
            "base/heading",
            name="Título",
            sizingH="fill",
            textAutoResize="height",
        )
        action = s.instance(
            atoms["Botão"], head, name="Ação", props={"Tipo": "Fantasma", "Tamanho": "Pequeno", "Rótulo": "Ver todos"}
        )
        body = box(s, main, "Corpo", layout="vertical", gap=8, align="min", sizing=("fill", "hug"))
        s.text(
            body,
            "O conteúdo do cartão entra aqui. Troque este bloco pelo que a tela precisa.",
            "Texto/Corpo",
            "base/body",
            name="Texto",
            sizingH="fill",
            textAutoResize="height",
        )
        s.cmd("component.makeSlot", {"id": body, "name": "Conteúdo"})
        return {"Título": title, "Mostrar ação": action}

    out["Cartão"] = s.single(
        parent,
        "Cartão",
        card,
        text_props=["Título"],
        bool_props={"Mostrar ação": True},
        description="card: contorno de 1 px, raio 12, margem interna 24. Sem cartão dentro de cartão; tabela nunca "
        "vai dentro de card.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=16,
            pad=24,
            align="min",
            sizing=("fixed", "hug"),
            width=420,
        ),
    )
    s.bind(out["Cartão"], "cornerRadius", "raio/cartão")
    shadow(s, out["Cartão"], "Sombra/Cartão")

    def link_card(state):
        def build(main):
            style_layer(s, main, stroke="base/strong" if state == "Hover" else "base/line")
            shadow(s, main, "Sombra/Cartão")
            tile = box(
                s,
                main,
                "Ícone",
                fill="tema/identidade-névoa",
                radius=8,
                main="center",
                sizing=("fixed", "fixed"),
                width=40,
                height=40,
            )
            ic = icon(s, icons, tile, "building", 20, "Identidade")
            texts = box(s, main, "Textos", layout="vertical", gap=4, align="min", sizing=("fill", "hug"))
            title = s.text(texts, "Webhooks", "Texto/Corpo forte", "base/heading", name="Título")
            detail = s.text(
                texts,
                "Avise outros sistemas quando algo mudar aqui.",
                "Texto/Apoio",
                "base/secondary",
                name="Descrição",
                sizingH="fill",
                textAutoResize="height",
            )
            icon(s, icons, main, "chevron-right", 16, "Corpo" if state == "Hover" else "Secundário")
            return {"Título": title, "Descrição": detail, "Ícone": ic}

        return ({"Estado": state}, build)

    out["Cartão de atalho"], _ = s.variant_set(
        parent,
        "Cartão de atalho",
        [link_card("Padrão"), link_card("Hover")],
        columns=2,
        text_props=["Título", "Descrição"],
        swap_props=["Ícone"],
        description="link-card: o cartão inteiro é o link; altura uniforme na mesma área.",
        **comp_props(
            fill="base/card",
            radius=12,
            gap=12,
            pad=16,
            align="min",
            sizing=("fixed", "fixed"),
            width=360,
            height=96,
        ),
    )

    def stat(state):
        def build(main):
            active = state == "Filtrando"
            style_layer(
                s,
                main,
                stroke="tema/marca" if active else "base/line",
                stroke_weight=2 if active else 1,
                fill="tema/marca-névoa" if active else "base/card",
            )
            if not active:
                shadow(s, main, "Sombra/Cartão")
            tile = box(
                s,
                main,
                "Ícone",
                fill="base/card" if active else "tema/identidade-névoa",
                stroke="tema/marca-névoa-linha" if active else None,
                radius=8,
                main="center",
                sizing=("fixed", "fixed"),
                width=40,
                height=40,
            )
            ic = icon(s, icons, tile, "building", 20, "Marca tinta" if active else "Identidade")
            texts = box(s, main, "Textos", layout="vertical", gap=4, align="min", sizing=("fill", "hug"))
            label = s.text(texts, "Organizações ativas", "Texto/Apoio", "base/secondary", name="Rótulo")
            value = s.text(texts, "45", "Título/Indicador", "base/heading", name="Valor")
            hint_row = box(s, texts, "Dica", gap=4, align="center", sizing=("fill", "hug"))
            if active:
                icon(s, icons, hint_row, "filter", 14, "Marca tinta")
            hint = s.text(
                hint_row,
                "Filtrando · limpar" if active else "3 novas neste mês",
                "Texto/Legenda média" if active else "Texto/Legenda",
                "tema/marca-tinta" if active else "base/secondary",
                name="Dica",
            )
            return {"Rótulo": label, "Valor": value, "Dica": hint, "Mostrar ícone": tile, "Ícone": ic}

        return ({"Estado": state}, build)

    out["Indicador"], _ = s.variant_set(
        parent,
        "Indicador",
        [stat("Padrão"), stat("Filtrando")],
        columns=2,
        text_props=["Rótulo", "Valor", "Dica"],
        bool_props={"Mostrar ícone": True},
        swap_props=["Ícone"],
        description="components/stat.html (stat-grid): com href o cartão inteiro filtra a lista; active = Filtrando.",
        **comp_props(radius=12, gap=12, pad=16, align="min", sizing=("fixed", "fixed"), width=280, height=106),
    )

    def seal(main):
        icon(s, icons, main, "lock", 16, "Secundário")
        texts = box(s, main, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
        who = s.text(texts, "Selado por Ana Souza em 15/11/2026 14:30", "Texto/Rótulo", "base/body", name="Autoria")
        digest = s.text(texts, "sha256:9f2c…41ab", "Texto/Código", "base/secondary", name="Impressão digital")
        return {"Autoria": who, "Impressão digital": digest}

    out["Selo"] = s.single(
        parent,
        "Registro selado",
        seal,
        text_props=["Autoria", "Impressão digital"],
        description="components/seal-box.html: registro definitivo; correção só por adendo.",
        **comp_props(
            fill="base/wash", radius=8, gap=10, pad=[10, 12, 10, 12], align="min", sizing=("fixed", "hug"), width=360
        ),
    )
    return out


# -- tables -------------------------------------------------------------------------

COLUMNS = (
    ("Nome e identificador", 540, "Esquerda"),
    ("Situação", 240, "Esquerda"),
    ("Criada em", 280, "Esquerda"),
    ("", 60, "Direita"),
)
TABLE_WIDTH = sum(width for _, width, _ in COLUMNS)


def tables(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def head_cell(align):
        def build(main):
            label = s.text(
                main,
                "Membros" if align == "Direita" else "Organização",
                "Texto/Cabeçalho de tabela",
                "base/secondary",
                name="Rótulo",
            )
            return {"Rótulo": label}

        return ({"Alinhamento": align}, build)

    out["Célula de cabeçalho"], _ = s.variant_set(
        parent,
        "Tabela/Célula de cabeçalho",
        [head_cell("Esquerda"), head_cell("Direita")],
        columns=2,
        text_props=["Rótulo"],
        description="th scope=col: 12/600 em caixa de frase sobre superfície de cabeçalho; col-num à direita.",
        **comp_props(fill="base/table-head", pad=[0, 16, 0, 16], height=40, sizing=("fixed", "fixed"), width=200),
    )

    def cell(kind):
        def build(main):
            layers = {}
            if kind == "Principal":
                texts = box(s, main, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
                layers["Texto"] = s.text(
                    texts, "Organização Exemplo", "Texto/Corpo médio", "base/heading", name="Texto"
                )
                layers["Detalhe"] = s.text(
                    texts, "organizacao-exemplo", "Texto/Código", "base/secondary", name="Detalhe"
                )
            elif kind == "Pessoa":
                s.instance(atoms["Avatar"], main, props={"Tamanho": "32", "Iniciais": "AS"})
                texts = box(s, main, "Textos", layout="vertical", gap=0, align="min", sizing=("fill", "hug"))
                layers["Texto"] = s.text(texts, "Ana Souza", "Texto/Corpo médio", "base/heading", name="Texto")
                layers["Detalhe"] = s.text(
                    texts, "ana@exemplo.com.br", "Texto/Legenda", "base/secondary", name="Detalhe"
                )
            elif kind == "Estado":
                s.instance(atoms["Pílula de estado"], main, name="Estado", props={"Tom": "Feito", "Rótulo": "Ativa"})
            elif kind == "Ação":
                s.instance(
                    atoms["Botão"],
                    main,
                    name="Ação",
                    props={"Tipo": "Suave", "Tamanho": "Pequeno", "Rótulo": "Atribuir pacote"},
                )
            elif kind == "Abrir":
                ic = icon(s, icons, main, "chevron-right", 16, "Secundário")
                layers["Ícone"] = ic
            elif kind == "Abrir hover":
                ic = icon(s, icons, main, "chevron-right", 16, "Link")
                layers["Ícone"] = ic
            else:
                text = {"Texto": "Pacote completo", "Número": "14", "Data": "02/03/2026"}[kind]
                layers["Texto"] = s.text(
                    main,
                    text,
                    "Texto/Número" if kind in ("Número", "Data") else "Texto/Corpo",
                    "base/body",
                    name="Texto",
                )
            return layers

        return ({"Tipo": kind}, build)

    kinds = ("Principal", "Texto", "Número", "Data", "Estado", "Pessoa", "Ação", "Abrir", "Abrir hover")
    out["Célula"], _ = s.variant_set(
        parent,
        "Tabela/Célula",
        [cell(k) for k in kinds],
        columns=4,
        text_props=["Texto", "Detalhe"],
        description="td: cell-primary + cell-secondary (identificador na 2ª linha), col-num, col-date, status_badge, "
        "cell-person, row-actions (btn-soft btn-sm) e a seta de abrir no fim da linha.",
        **comp_props(fill="base/card", gap=10, pad=[0, 16, 0, 16], height=56, sizing=("fixed", "fixed"), width=200),
    )

    def header_row(main):
        for label, width, align in COLUMNS:
            c = s.instance(
                out["Célula de cabeçalho"], main, props={"Alinhamento": align, "Rótulo": label or " "}, width=width
            )
            if align == "Direita":
                s.set(c, mainAlign="max")
        return {}

    out["Linha de cabeçalho"] = s.single(
        parent,
        "Tabela/Linha de cabeçalho",
        header_row,
        description="thead: aparece sempre, também sem linhas.",
        **comp_props(
            stroke="base/line",
            strokeBottomWeight=1,
            strokeTopWeight=0,
            strokeLeftWeight=0,
            strokeRightWeight=0,
            sizing=("hug", "hug"),
        ),
    )

    def row(state):
        def build(main):
            style_layer(
                s, main, fill={"Hover": "base/row-hover", "Escolhida": "tema/marca-névoa"}.get(state, "base/card")
            )
            values = (
                ("Principal", "Organização Exemplo", "organizacao-exemplo"),
                ("Estado", None, None),
                ("Data", "02/03/2026", None),
                ("Abrir hover" if state == "Hover" else "Abrir", None, None),
            )
            layers = {}
            for (kind, text, detail), (_label, width, align) in zip(values, COLUMNS, strict=False):
                # Text properties are shared by every variant: set them for this column.
                props = {"Tipo": kind}
                if text:
                    props["Texto"] = text
                if detail:
                    props["Detalhe"] = detail
                c = s.instance(out["Célula"], main, props=props, width=width, fill="none")
                if align == "Direita":
                    s.set(c, mainAlign="max")
            return layers

        return ({"Estado": state}, build)

    out["Linha"], _ = s.variant_set(
        parent,
        "Tabela/Linha",
        [row(st) for st in ("Padrão", "Hover", "Escolhida")],
        columns=1,
        description="tr: a linha inteira abre o registro (seta no fim); 52 a 60 px; botão só para a ação que não é "
        "abrir. Monte linhas de outras tabelas com Tabela/Célula.",
        **comp_props(
            stroke="base/line",
            strokeBottomWeight=1,
            strokeTopWeight=0,
            strokeLeftWeight=0,
            strokeRightWeight=0,
            sizing=("hug", "hug"),
        ),
    )

    def empty_row(main):
        s.instance(atoms["Ladrilho de ícone"], main, name="Ícone", props={"Tamanho": "40"})
        message = s.text(main, "Nenhuma organização", "Texto/Corpo forte", "base/heading", name="Mensagem")
        hint = s.text(
            main,
            "Crie a primeira organização para começar.",
            "Texto/Apoio",
            "base/secondary",
            name="Próximo passo",
            textAlign="center",
        )
        action_wrap = box(s, main, "Ação", paddingTop=6)
        s.instance(
            atoms["Botão"],
            action_wrap,
            name="Ação",
            props={"Tipo": "Secundário", "Tamanho": "Pequeno", "Rótulo": "Nova organização", "Mostrar ícone": True},
        )
        return {"Mensagem": message, "Próximo passo": hint, "Mostrar ação": action_wrap}

    out["Linha vazia"] = s.single(
        parent,
        "Tabela/Linha vazia",
        empty_row,
        text_props=["Mensagem", "Próximo passo"],
        bool_props={"Mostrar ação": True},
        description="components/empty-row.html: mensagem, ícone do conceito e o próximo passo (hint ou action_url); "
        "o cabeçalho continua visível.",
        **comp_props(
            fill="base/card",
            layout="vertical",
            gap=8,
            pad=[48, 16, 48, 16],
            main="center",
            sizing=("fixed", "hug"),
            width=TABLE_WIDTH,
        ),
    )

    def skeleton_row(main):
        for _label, width, align in COLUMNS:
            c = box(
                s,
                main,
                "Célula",
                pad=[0, 16, 0, 16],
                sizing=("fixed", "fixed"),
                width=width,
                height=56,
                main="max" if align == "Direita" else "min",
            )
            if width >= 100:
                s.node(
                    "rectangle",
                    c,
                    "Barra",
                    width=min(width - 48, 140),
                    height=10,
                    fill=var("base/wash"),
                    cornerRadius=4,
                )
        return {}

    out["Linha carregando"] = s.single(
        parent,
        "Tabela/Linha carregando",
        skeleton_row,
        description="Esqueleto na forma e no tamanho reais da tabela, nunca um giro no meio da tela.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            strokeBottomWeight=1,
            strokeTopWeight=0,
            strokeLeftWeight=0,
            strokeRightWeight=0,
        ),
    )

    def _data_row(parent_row, state, org, slug, status_tone, status_label, created):
        r = box(
            s,
            parent_row,
            org,
            fill="base/row-hover" if state == "Hover" else "base/card",
            stroke="base/line",
            strokeBottomWeight=1,
            strokeTopWeight=0,
            strokeLeftWeight=0,
            strokeRightWeight=0,
            sizing=("hug", "hug"),
        )
        values = (
            ("Principal", org, slug),
            ("Estado", None, None),
            ("Data", created, None),
            ("Abrir hover" if state == "Hover" else "Abrir", None, None),
        )
        for (kind, text, detail), (_label, width, align) in zip(values, COLUMNS, strict=False):
            if kind == "Estado":
                c = box(
                    s,
                    r,
                    "Estado",
                    pad=[0, 16, 0, 16],
                    sizing=("fixed", "fixed"),
                    width=width,
                    height=56,
                )
                s.instance(
                    atoms["Pílula de estado"],
                    c,
                    name="Estado",
                    props={"Tom": status_tone, "Rótulo": status_label},
                )
            else:
                props = {"Tipo": kind}
                if text:
                    props["Texto"] = text
                if detail:
                    props["Detalhe"] = detail
                c = s.instance(out["Célula"], r, props=props, width=width, fill="none")
                if align == "Direita":
                    s.set(c, mainAlign="max")

    def table(content):
        def build(main):
            shadow(s, main, "Sombra/Cartão")
            s.instance(out["Linha de cabeçalho"], main)
            if content == "Com dados":
                sample_rows = (
                    ("Padrão", "Ateliê Norte", "atelie-norte", "Feito", "Ativa", "14 dez 2026"),
                    ("Hover", "Casa Botânica", "casa-botanica", "Feito", "Ativa", "11 dez 2026"),
                    ("Padrão", "Estúdio Horizonte", "estudio-horizonte", "Neutro", "Inativa", "5 dez 2026"),
                    ("Padrão", "Instituto Lume", "instituto-lume", "Feito", "Ativa", "28 nov 2026"),
                )
                for row_args in sample_rows:
                    _data_row(main, *row_args)
            elif content == "Vazia":
                s.instance(out["Linha vazia"], main, props={"Mostrar ação": False})
            elif content == "Sem resultados":
                s.instance(
                    out["Linha vazia"],
                    main,
                    props={
                        "Mostrar ação": False,
                        "Mensagem": "Nenhuma organização encontrada",
                        "Próximo passo": "Tente outro nome ou limpe os filtros.",
                    },
                )
            else:
                for _ in range(3):
                    s.instance(out["Linha carregando"], main)
            return {}

        return ({"Conteúdo": content}, build)

    out["Tabela"], _ = s.variant_set(
        parent,
        "Tabela",
        [table(c) for c in ("Com dados", "Vazia", "Sem resultados", "Carregando")],
        columns=1,
        description="table-scroll table-stack: a tabela é o próprio cartão (nunca dentro de .card); título da seção "
        "fora, em section-heading; cabeçalho sempre; o laço termina em empty-row.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            align="min",
            clip=True,
            sizing=("hug", "hug"),
        ),
    )

    def list_bar(main):
        search = box(
            s,
            main,
            "Busca",
            fill="base/card",
            stroke="base/edge",
            radius=8,
            gap=8,
            pad=[0, 12, 0, 12],
            sizing=("fixed", "fixed"),
            width=320,
            height=36,
        )
        icon(s, icons, search, "search", 16, "Secundário")
        term = s.text(search, "Buscar organizações", "Texto/Corpo", "base/secondary", name="Termo")
        s.frame(main, "Espaço", sizingH="fill", height=1)
        for label, state in (("Todos", "Ligado"), ("Ativas", "Desligado"), ("Suspensas", "Desligado")):
            s.instance(atoms["Chip de filtro"], main, props={"Estado": state, "Rótulo": label})
        return {"Termo": term}

    out["Barra de lista"] = s.single(
        parent,
        "Tabela/Barra de lista",
        list_bar,
        text_props=["Termo"],
        description="Busca à esquerda, filtros à direita, 36 px, 16 px acima da tabela; filtro ativo sempre à vista.",
        **comp_props(gap=8, sizing=("fixed", "hug"), width=TABLE_WIDTH),
    )
    return out


# -- timeline, comments, lists --------------------------------------------------------


def records(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def item(kind):
        def build(main):
            date = s.text(
                main,
                "15/11/2026\n14:30",
                "Texto/Legenda tabular",
                "base/secondary",
                name="Data",
                width=76,
                textAutoResize="height",
                textAlign="right",
            )
            rail = box(s, main, "Marcador", layout="vertical", gap=4, align="center", sizing=("hug", "fill"))
            s.node(
                "ellipse",
                rail,
                "Ponto",
                width=10,
                height=10,
                fill=var({"Estado": "tema/identidade", "Anexo": "tema/identidade-média"}.get(kind, "base/card")),
                stroke=var("base/edge"),
                strokeWeight=1.5,
                strokeAlign="inside",
            )
            line = s.node("rectangle", rail, "Linha", width=1.5, height=40, fill=var("base/line"))
            s.set(line, sizingV="fill")
            body = box(
                s, main, "Conteúdo", layout="vertical", gap=4, align="min", sizing=("fill", "hug"), paddingBottom=12
            )
            title = s.text(
                body,
                {
                    "Auditoria": "Alterou nome e pacote",
                    "Anexo": "Anexou contrato.pdf",
                    "Estado": "Mudou a situação para Ativa",
                }[kind],
                "Texto/Corpo médio",
                "base/heading",
                name="Título",
                sizingH="fill",
                textAutoResize="height",
            )
            meta = s.text(body, "Ana Souza", "Texto/Legenda", "base/secondary", name="Autoria")
            layers = {"Título": title, "Autoria": meta, "Data": date, "Mostrar conector": line}
            if kind == "Estado":
                s.instance(atoms["Pílula de estado"], body, props={"Tom": "Feito", "Rótulo": "Ativa"})
            return layers

        return ({"Tipo": kind}, build)

    out["Item da linha do tempo"], _ = s.variant_set(
        parent,
        "Linha do tempo/Item",
        [item(k) for k in ("Auditoria", "Anexo", "Estado")],
        columns=3,
        text_props=["Título", "Autoria", "Data"],
        bool_props={"Mostrar conector": True},
        description="Linha do tempo do registro: data completa à esquerda em algarismos tabulares, marcador, "
        "o que mudou e quem fez. Mais recente em cima; só exibe, não edita.",
        **comp_props(gap=12, align="min", sizing=("fixed", "hug"), width=520),
    )

    def timeline(main):
        s.text(main, "Histórico", "Título/Bloco", "base/heading", name="Título")
        entries = (
            ("Estado", "Mudou a situação para Ativa", "15/11/2026\n14:30"),
            ("Auditoria", "Alterou nome e pacote", "12/11/2026\n09:15"),
            ("Anexo", "Anexou contrato.pdf", "04/11/2026\n16:42"),
            ("Auditoria", "Criou a organização", "02/03/2026\n10:05"),
        )
        for i, (kind, title, when) in enumerate(entries):
            s.instance(
                out["Item da linha do tempo"],
                main,
                props={
                    "Tipo": kind,
                    "Título": title,
                    "Data": when,
                    "Mostrar conector": i < len(entries) - 1,
                },
                sizingH="fill",
            )
        return {}

    out["Linha do tempo"] = s.single(
        parent,
        "Linha do tempo",
        timeline,
        description="Eventos de auditoria e anexos do registro, até 50, do mais recente ao mais antigo.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=12,
            pad=24,
            align="min",
            sizing=("fixed", "hug"),
            width=560,
        ),
    )
    shadow(s, out["Linha do tempo"], "Sombra/Cartão")

    def comment(main):
        s.instance(atoms["Avatar"], main, props={"Tamanho": "32", "Iniciais": "AS"})
        body = box(s, main, "Conteúdo", layout="vertical", gap=4, align="min", sizing=("fill", "hug"))
        head = box(s, body, "Autoria", gap=8)
        who = s.text(head, "Ana Souza", "Texto/Corpo forte", "base/heading", name="Nome")
        when = s.text(head, "15/11/2026 14:30", "Texto/Legenda", "base/secondary", name="Quando")
        text = s.text(
            body,
            "Conferi os dados com o contrato e está tudo certo.",
            "Texto/Corpo",
            "base/body",
            name="Texto",
            sizingH="fill",
            textAutoResize="height",
        )
        actions = box(s, body, "Ações", gap=4)
        s.instance(atoms["Botão"], actions, props={"Tipo": "Fantasma", "Tamanho": "Pequeno", "Rótulo": "Editar"})
        s.instance(atoms["Botão"], actions, props={"Tipo": "Fantasma", "Tamanho": "Pequeno", "Rótulo": "Excluir"})
        return {"Nome": who, "Quando": when, "Texto": text, "Mostrar ações": actions}

    out["Comentário"] = s.single(
        parent,
        "Comentário",
        comment,
        text_props=["Nome", "Quando", "Texto"],
        bool_props={"Mostrar ações": True},
        description="Comentários do registro: texto simples sempre escapado; só o autor edita.",
        **comp_props(gap=12, align="min", sizing=("fixed", "hug"), width=520),
    )

    def list_item(kind, state):
        def build(main):
            style_layer(s, main, fill="base/wash" if state == "Hover" else "base/card")
            if kind == "Com avatar":
                s.instance(atoms["Avatar"], main, props={"Tamanho": "32"})
            elif kind == "Aviso":
                s.instance(atoms["Ponto de atenção"], main)
            else:
                s.instance(atoms["Ladrilho de ícone"], main, props={"Tamanho": "32"})
            texts = box(s, main, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
            title = s.text(
                texts,
                {"Aviso": "Atualização disponível: 0.25.0", "Com avatar": "Ana Souza"}.get(kind, "Organização Exemplo"),
                "Texto/Corpo médio",
                "base/heading",
                name="Título",
                sizingH="fill",
                textAutoResize="height",
            )
            detail = s.text(
                texts,
                {"Aviso": "Há 2 horas", "Com avatar": "Administradora"}.get(kind, "organizacao-exemplo"),
                "Texto/Legenda",
                "base/secondary",
                name="Detalhe",
            )
            icon(s, icons, main, "chevron-right", 16, "Secundário")
            return {"Título": title, "Detalhe": detail}

        return ({"Tipo": kind, "Estado": state}, build)

    out["Item de lista"], _ = s.variant_set(
        parent,
        "Lista/Item",
        [list_item(k, st) for k in ("Com ícone", "Com avatar", "Aviso") for st in ("Padrão", "Hover")],
        columns=2,
        text_props=["Título", "Detalhe"],
        description="Linha de lista dentro de cartão (resultados de busca, avisos, pessoas); a linha inteira é o link.",
        **comp_props(gap=12, pad=[10, 16, 10, 16], sizing=("fixed", "hug"), width=400, minHeight=56),
    )

    def list_card(main):
        head = box(
            s,
            main,
            "Cabeçalho",
            pad=[14, 16, 14, 16],
            sizing=("fill", "hug"),
            stroke="base/line",
            strokeBottomWeight=1,
            strokeTopWeight=0,
            strokeLeftWeight=0,
            strokeRightWeight=0,
        )
        heading = s.text(head, "Avisos", "Texto/Corpo forte", "base/heading", name="Título")
        for kind, item_title, detail in (
            ("Aviso", "Atualização disponível: 0.25.0", "Há 2 horas"),
            ("Aviso", "Fatura de novembro emitida", "Ontem"),
            ("Aviso", "Convite aceito por Ana", "Há 2 dias"),
        ):
            s.instance(
                out["Item de lista"],
                main,
                props={"Tipo": kind, "Título": item_title, "Detalhe": detail},
                sizingH="fill",
            )
        return {"Título": heading}

    out["Lista"] = s.single(
        parent,
        "Lista",
        list_card,
        text_props=["Título"],
        description="Cartão com itens de lista separados por linha; vazio usa components/empty-state.html.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            align="min",
            clip=True,
            sizing=("fixed", "hug"),
            width=400,
        ),
    )
    shadow(s, out["Lista"], "Sombra/Cartão")
    return out


# -- menus and search -------------------------------------------------------------------


def menus(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def menu_item(kind, state):
        def build(main):
            style_layer(
                s, main, fill={"Hover": "estado/falha/fundo" if kind == "Perigo" else "base/wash"}.get(state, "")
            )
            ic = icon(
                s,
                icons,
                main,
                "trash" if kind == "Perigo" else "arrow-down-tray",
                16,
                "Falha" if kind == "Perigo" else "Secundário",
            )
            label = s.text(
                main,
                "Remover" if kind == "Perigo" else "Exportar CSV",
                "Texto/Corpo",
                "estado/falha/link" if kind == "Perigo" else "base/body",
                name="Rótulo",
                sizingH="fill",
                textAutoResize="height",
            )
            return {"Rótulo": label, "Ícone": ic}

        return ({"Tipo": kind, "Estado": state}, build)

    out["Item de menu"], _ = s.variant_set(
        parent,
        "Menu/Item",
        [menu_item(k, st) for k in ("Padrão", "Perigo") for st in ("Padrão", "Hover")],
        columns=2,
        text_props=["Rótulo"],
        swap_props=["Ícone"],
        description="nav-link num painel de menu; menu-item-danger por último, depois do separador.",
        **comp_props(radius=6, gap=10, pad=[0, 10, 0, 10], height=36, sizing=("fixed", "fixed"), width=228),
    )

    def separator(main):
        s.node("rectangle", main, "Linha", sizingH="fill", height=1, fill=var("base/line"))
        return {}

    out["Separador"] = s.single(
        parent,
        "Menu/Separador",
        separator,
        description="dropdown-separator",
        **comp_props(pad=[4, 0, 4, 0], sizing=("fixed", "hug"), width=228),
    )

    def panel(main):
        for label, ic in (("Importar CSV", "arrow-up-tray"), ("Exportar CSV", "arrow-down-tray")):
            s.instance(out["Item de menu"], main, props={"Rótulo": label, "Ícone": icons[ic]})
        return {}

    def contextual_panel(main):
        panel(main)
        s.instance(out["Item de menu"], main, props={"Rótulo": "Ver auditoria", "Ícone": icons["document-search"]})
        s.instance(out["Separador"], main)
        s.instance(out["Item de menu"], main, props={"Tipo": "Perigo", "Rótulo": "Remover", "Ícone": icons["trash"]})
        return {}

    out["Painel de menu"], panels = s.variant_set(
        parent,
        "Menu/Painel",
        [({"Contexto": "Lista"}, panel), ({"Contexto": "Completo"}, contextual_panel)],
        columns=2,
        description="records.html oferece importação e exportação conforme a permissão. "
        "No modelo completo, isolar ações destrutivas. Esc fecha o painel.",
        **comp_props(
            fill="base/card", stroke="base/line", radius=8, layout="vertical", pad=4, align="min", sizing=("hug", "hug")
        ),
    )
    for variant in panels.values():
        shadow(s, variant)

    def more(main):
        s.instance(
            atoms["Botão de ícone"], main, props={"Tipo": "Secundário", "Tamanho": "36", "Ícone": icons["ellipsis", 20]}
        )
        s.instance(out["Painel de menu"], main)
        return {}

    out["Menu de mais ações"] = s.single(
        parent,
        "Menu/Mais ações (aberto)",
        more,
        description='<details class="more-menu"> com o botão "…" (Mais ações) e o painel aberto.',
        **comp_props(layout="vertical", gap=6, align="max"),
    )

    def cap(compact):
        def build(main):
            face = box(
                s,
                main,
                "Face",
                fill="base/card",
                stroke="base/line",
                radius=6,
                pad=[0, 4 if compact else 8, 0, 4 if compact else 8],
                sizing=("hug", "fill"),
            )
            label = s.text(
                face,
                "K" if compact else "Enter",
                "Texto/Legenda média" if compact else "Texto/Rótulo",
                "base/strong",
                name="Tecla",
            )
            return {"Tecla": label}

        return build

    for compact in (False, True):
        name = "Tecla compacta" if compact else "Tecla"
        out[name] = s.single(
            parent,
            "Atalho/" + name,
            cap(compact),
            text_props=["Tecla"],
            description="Uma tecla por instância. Use + para teclas simultâneas e ou para alternativas.",
            **comp_props(
                fill="base/edge",
                radius=6,
                pad=[0, 0, 2, 0],
                height=20 if compact else 26,
                sizing=("hug", "fixed"),
                main="center",
            ),
        )

    def key(parent, label, compact=False):
        s.instance(out["Tecla compacta" if compact else "Tecla"], parent, props={"Tecla": label})

    def header_search(state):
        def build(main):
            style_layer(
                s,
                main,
                stroke="tema/foco" if state == "Foco" else "base/line",
                stroke_weight=2 if state == "Foco" else 1,
            )
            if state == "Foco":
                focus_ring(s, main)
            icon(s, icons, main, "search", 16, "Secundário")
            term = s.text(
                main,
                "Buscar" if state == "Padrão" else "contrato",
                "Texto/Corpo",
                "base/secondary" if state == "Padrão" else "base/body",
                name="Termo",
                sizingH="fill",
                textAutoResize="height",
            )
            keys = box(s, main, "Atalho", gap=4)
            key(keys, "Ctrl", True)
            s.text(keys, "+", "Texto/Legenda", "base/secondary", name="Combinação")
            key(keys, "K", True)
            return {"Termo": term}

        return ({"Estado": state}, build)

    out["Busca do cabeçalho"], _ = s.variant_set(
        parent,
        "Busca/Cabeçalho",
        [header_search("Padrão"), header_search("Foco")],
        columns=2,
        text_props=["Termo"],
        description="header-search: form POST com CSRF (o termo nunca vai para a URL); Ctrl + K abre a paleta.",
        **comp_props(
            fill="base/wash", radius=8, gap=8, pad=[0, 8, 0, 12], height=36, sizing=("fixed", "fixed"), width=360
        ),
    )

    out["Realce"] = s.single(
        parent,
        "Busca/Realce",
        lambda main: {"Palavra": s.text(main, "Exemplo", "Texto/Corpo forte", "base/heading", name="Palavra")},
        text_props=["Palavra"],
        description="Palavra encontrada no título ou detalhe, renderizada em mark.",
        **comp_props(fill="tema/marca-névoa-linha", radius=4),
    )
    out["Dica de busca"] = s.single(
        parent,
        "Busca/Dica",
        lambda main: {
            "Dica": s.text(
                main,
                'Use "frase exata", -palavra para excluir e OU para alternativas.',
                "Texto/Legenda",
                "base/secondary",
                name="Dica",
            )
        },
        text_props=["Dica"],
        **comp_props(pad=[4, 12, 4, 12]),
    )

    def result(state, with_signal, highlight="Não"):
        def build(main):
            style_layer(s, main, fill="tema/marca-névoa" if state == "Escolhido" else "")
            ic = icon(s, icons, main, "building", 16, "Marca tinta" if state == "Escolhido" else "Secundário")
            texts = box(s, main, "Textos", layout="vertical", gap=0, align="min", sizing=("fill", "hug"))
            title_row = box(s, texts, "Nome", gap=4) if highlight == "Sim" else texts
            title = s.text(
                title_row,
                "Organização" if highlight == "Sim" else "Organização Exemplo",
                "Texto/Corpo médio",
                "tema/marca-tinta" if state == "Escolhido" else "base/heading",
                name="Título",
            )
            if highlight == "Sim":
                s.instance(out["Realce"], title_row)
            detail = s.text(texts, "Organizações", "Texto/Legenda", "base/secondary", name="Detalhe")
            if with_signal == "Sim":
                badges = box(s, main, "Pílulas", gap=6, sizing=("hug", "hug"))
                s.instance(
                    atoms["Pílula de estado"],
                    badges,
                    props={"Tom": "Atenção", "Rótulo": "Aguardando"},
                )
                s.instance(
                    atoms["Pílula de estado"],
                    badges,
                    props={"Tom": "Em andamento", "Rótulo": "14:30"},
                )
            enter = s.instance(out["Tecla"], main, props={"Tecla": "Enter"})
            if state != "Escolhido":
                s.set(enter, visible=False)
            return {"Título": title, "Detalhe": detail, "Ícone": ic}

        return ({"Estado": state, "Sinal": with_signal, "Realce": highlight}, build)

    out["Resultado"], _ = s.variant_set(
        parent,
        "Busca/Resultado",
        [
            result("Padrão", "Não"),
            result("Escolhido", "Não"),
            result("Padrão", "Sim"),
            result("Escolhido", "Sim"),
            result("Padrão", "Não", "Sim"),
            result("Escolhido", "Não", "Sim"),
            result("Padrão", "Sim", "Sim"),
            result("Escolhido", "Sim", "Sim"),
        ],
        columns=2,
        text_props=["Título", "Detalhe"],
        swap_props=["Ícone"],
        description="role=option com aria-activedescendant; título, detalhe e até duas pílulas de estado (#1382) sempre escapados.",
        **comp_props(radius=6, gap=10, pad=[6, 10, 6, 10], sizing=("fixed", "hug"), width=600),
    )

    def palette_field(main, term=""):
        top = box(
            s,
            main,
            "Campo",
            gap=10,
            pad=[0, 16, 0, 16],
            sizing=("fill", "fixed"),
            height=52,
            stroke="base/line",
            strokeBottomWeight=1,
            strokeTopWeight=0,
            strokeLeftWeight=0,
            strokeRightWeight=0,
        )
        icon(s, icons, top, "search", 20, "Secundário")
        field = s.text(
            top,
            term or "Buscar registros e telas",
            "Texto/Descrição",
            "base/body" if term else "base/secondary",
            name="Termo",
            sizingH="fill",
            textAutoResize="height",
        )
        key(top, "Esc")
        return field

    def palette_footer(main):
        foot = box(s, main, "Rodapé", gap=24, pad=[12, 20, 12, 20], sizing=("fill", "hug"), fill="base/wash")
        for keys, label in ((("↑", "↓"), "Navegar"), (("Enter",), "Abrir"), ((">",), "Ações")):
            group = box(s, foot, label, gap=6)
            for i, symbol in enumerate(keys):
                if i:
                    s.text(group, "ou", "Texto/Legenda", "base/secondary", name="Alternativa")
                key(group, symbol)
            s.text(group, label, "Texto/Apoio", "base/strong", name="Ação")

    def palette(main):
        term = palette_field(main, "exemplo")
        body = box(s, main, "Resultados", layout="vertical", gap=6, pad=12, align="min", sizing=("fill", "hug"))
        s.instance(out["Dica de busca"], body)
        for group, items in (
            (
                "Registros",
                (
                    ("Projeto Exemplo", "Registros", "document", "Escolhido", "Sim"),
                    ("Ana Exemplo", "Pessoas", "users", "Padrão", "Não"),
                ),
            ),
            ("Ações", (("Novo registro", "Projeto Exemplo", "plus", "Padrão", "Não"),)),
            ("Ir para", (("Tabelas", "Configuração", "table", "Padrão", "Não"),)),
        ):
            group_head = box(s, body, group, pad=[4, 8, 0, 8])
            s.text(group_head, group, "Texto/Cabeçalho de tabela", "base/secondary", name=group)
            for title, detail, ic, state, sig in items:
                highlighted = title.endswith(" Exemplo")
                s.instance(
                    out["Resultado"],
                    body,
                    props={
                        "Estado": state,
                        "Sinal": sig,
                        "Realce": "Sim" if highlighted else "Não",
                        "Título": title.removesuffix(" Exemplo") if highlighted else title,
                        "Detalhe": detail,
                        "Ícone": icons[ic],
                    },
                    sizingH="fill",
                )
        palette_footer(main)
        return {"Termo": term}

    out["Paleta de comandos"] = s.single(
        parent,
        "Busca/Paleta de comandos",
        palette,
        text_props=["Termo"],
        description="components/palette.html (Ctrl + K): registros, ações (>) e páginas; termo por POST; Esc devolve "
        "o foco.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            align="min",
            clip=True,
            sizing=("fixed", "hug"),
            width=640,
        ),
    )
    shadow(s, out["Paleta de comandos"])

    def palette_recent(main):
        palette_field(main)
        body = box(s, main, "Recentes", layout="vertical", gap=4, pad=8, align="min", sizing=("fill", "hug"))
        header = box(
            s,
            body,
            "Cabeçalho",
            gap=8,
            pad=[4, 8, 4, 8],
            sizing=("fill", "hug"),
            main="space-between",
        )
        s.text(header, "Recentes", "Texto/Cabeçalho de tabela", "base/secondary", name="Título")
        clear = box(s, header, "Limpar recentes", gap=6)
        icon(s, icons, clear, "close", 16, "Marca tinta")
        s.text(clear, "Limpar recentes", "Texto/Legenda média", "tema/marca-tinta", name="Limpar")
        for title, concept_detail, ic, selected, with_pill in (
            ("Ana Exemplo", "Pessoas · Equipe Norte", "users", True, True),
            ("Contrato de locação", "Anotações · S-1", "document", False, False),
        ):
            row = box(
                s,
                body,
                title,
                gap=10,
                pad=[6, 10, 6, 10],
                radius=6,
                sizing=("fill", "hug"),
                fill="tema/marca-névoa" if selected else "",
            )
            icon(s, icons, row, ic, 16, "Marca tinta" if selected else "Secundário")
            texts = box(s, row, "Textos", layout="vertical", gap=0, align="min", sizing=("fill", "hug"))
            s.text(
                texts,
                title,
                "Texto/Corpo médio",
                "tema/marca-tinta" if selected else "base/heading",
                name="Título",
            )
            s.text(texts, concept_detail, "Texto/Legenda", "base/secondary", name="Conceito e detalhe")
            if with_pill:
                s.instance(
                    atoms["Pílula de estado"],
                    row,
                    props={"Tom": "Atenção", "Rótulo": "Aguardando"},
                )
            icon(s, icons, row, "close", 16, "Secundário")
        undo_bar = box(
            s,
            body,
            "Desfazer",
            gap=10,
            pad=[8, 12, 8, 12],
            radius=8,
            sizing=("fill", "hug"),
            fill="base/wash",
            stroke="base/line",
            main="space-between",
        )
        s.text(undo_bar, "Removido dos recentes.", "Texto/Legenda", "base/body", name="Mensagem")
        undo_actions = box(s, undo_bar, "Ação", gap=8, sizing=("hug", "hug"))
        icon(s, icons, undo_actions, "restore", 16, "Marca tinta")
        s.text(undo_actions, "Desfazer", "Texto/Legenda média", "tema/marca-tinta", name="Botão Desfazer")
        key(undo_actions, "Ctrl")
        s.text(undo_actions, "+", "Texto/Legenda", "base/secondary", name="Combinação")
        key(undo_actions, "Z")
        palette_footer(main)
        return {}

    out["Paleta · Recentes"] = s.single(
        parent,
        "Busca/Paleta · Recentes",
        palette_recent,
        description="components/palette-recent.html (#1384): acessos recentes sem termo, com remoção por item, "
        "limpar lista e Desfazer por 8 s (Ctrl + Z).",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            align="min",
            clip=True,
            sizing=("fixed", "hug"),
            width=640,
        ),
    )
    shadow(s, out["Paleta · Recentes"])
    return out
