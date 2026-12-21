"""Canonical system screens of Skeleton, built strictly from library components.

Every surface of Skeleton (Entry/Auth, Setup, Error/Maintenance, Organization workspace,
Global Search, Organization Settings Hub, Members/Access, Billing & Limits, Public Portal,
Account/Profile, Platform Overview, Update Flow and Side Panel) lives here so that every
screen in the product is designed, audited and visually verified in FigCraft before code.
"""

from __future__ import annotations

from itertools import count

from components import box
from figcraft_script import Ref, Script, var
from patterns import MOBILE_H, MOBILE_W, SCREEN_H, SCREEN_W, _confirm, _desktop, _form, _list, _mobile
from workflows import actions, segmented

# -- 1. Entry, Setup & System --------------------------------------------------


# -- 2. Organization Workspace -------------------------------------------------


def screen_org_home(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen, content = _desktop(s, "Organização · Início", x, y, lib, "Organização", mode)
    head = box(s, content, "Cabeçalho", gap=24, align="max", sizing=("fill", "hug"))
    h_texts = box(s, head, "Títulos", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
    s.text(h_texts, "Organização Exemplo", "Texto/Rótulo", "tema/link", name="Área")
    s.text(h_texts, "Início", "Título/Página", "base/heading", name="Título")
    s.text(
        h_texts,
        "Resumo do dia, tarefas pendentes e atalhos dos aplicativos ativos.",
        "Texto/Descrição",
        "base/secondary",
        name="Descrição",
    )
    h_bar = box(s, head, "Ações", gap=12)
    s.instance(lib["Botão"], h_bar, props={"Tipo": "Secundário", "Rótulo": "Ver agenda"})
    s.instance(lib["Botão"], h_bar, props={"Tipo": "Primário", "Rótulo": "Nova tarefa", "Mostrar ícone": True})
    stats = s.frame(content, "Indicadores", layout="horizontal", gap=16, sizingH="fill", sizingV="hug")
    for label, val, hint, ic in (
        ("Tarefas abertas", "12", "3 vencem hoje", "clipboard-check"),
        ("Compromissos hoje", "8", "Próximo às 10:00", "calendar"),
        ("Membros ativos", "14", "De 25 no pacote", "users"),
    ):
        s.instance(
            lib["Indicador"],
            stats,
            sizingH="fill",
            props={"Estado": "Padrão", "Rótulo": label, "Valor": val, "Dica": hint, "Ícone": icons[ic, 20]},
        )
    s.instance(lib["Linha do dia"], content, sizingH="fill", props={"Estado": "Recolhida"})
    cols = s.frame(content, "Colunas", layout="horizontal", gap=24, crossAlign="min", sizingH="fill", sizingV="hug")
    left = box(s, cols, "Aplicativos", layout="vertical", gap=12, align="min", sizing=("fill", "hug"))
    s.text(left, "Acesso rápido", "Título/Seção", "base/heading", name="Título")
    rows_grid = box(s, left, "Grade", layout="vertical", gap=16, align="min", sizing=("fill", "hug"))
    for pair in (
        (
            ("Agenda", "Horários, salas e compromissos da equipe.", "calendar"),
            ("Documentos", "Modelos PDF e emissões seladas.", "printer"),
        ),
        (
            ("Tabelas", "Cadastros e importação CSV.", "table"),
            ("Fluxos", "Aprovações e rotinas automatizadas.", "share"),
        ),
    ):
        r = box(s, rows_grid, "Linha", gap=16, align="min", sizing=("fill", "hug"))
        for title, desc, ic in pair:
            s.instance(
                lib["Cartão de atalho"],
                r,
                sizingH="fill",
                height=96,
                props={"Estado": "Padrão", "Título": title, "Descrição": desc, "Ícone": icons[ic, 20]},
            )
    right = box(s, cols, "Avisos", layout="vertical", gap=12, align="min", sizing=("fixed", "hug"), width=420)
    s.text(right, "Avisos recentes", "Título/Seção", "base/heading", name="Título")
    s.instance(lib["Lista"], right, sizingH="fill", props={"Título": "Para você"})
    return screen


def screen_org_palette(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen = screen_org_home(s, lib, icons, x, y, mode)
    s.set(screen, name="Organização · Busca global (Ctrl + K)")
    veil = s.node("rectangle", screen, "Véu", width=SCREEN_W, height=SCREEN_H, fill=var("base/véu"))
    s.set(veil, absolute=True, x=0, y=0)
    pal = s.instance(lib["Paleta de comandos"], screen)
    s.set(pal, absolute=True, x=(SCREEN_W - 640) // 2, y=140)
    return screen


def screen_org_palette_recent(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen = screen_org_home(s, lib, icons, x, y, mode)
    s.set(screen, name="Organização · Busca global (Recentes)")
    veil = s.node("rectangle", screen, "Véu", width=SCREEN_W, height=SCREEN_H, fill=var("base/véu"))
    s.set(veil, absolute=True, x=0, y=0)
    pal = s.instance(lib["Paleta · Recentes"], screen)
    s.set(pal, absolute=True, x=(SCREEN_W - 640) // 2, y=140)
    return screen


# -- 3. Account & Platform Areas -----------------------------------------------


def screen_platform_side_panel(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen, content = _desktop(s, "Plataforma · Painel lateral (Ajustar limite)", x, y, lib, "Plataforma", mode)
    s.instance(lib["Trilha"], content, props={"Nível 1": "Organizações", "Nível 2": "Ateliê Norte", "Atual": "Limites"})
    s.instance(
        lib["Cabeçalho de página"],
        content,
        sizingH="fill",
        props={
            "Ações": "Sem ações",
            "Mostrar área": False,
            "Título": "Ateliê Norte",
            "Descrição": "Uso atual e limites da organização.",
        },
    )
    segmented(s, lib, content, ("Resumo", "Limites", "Cobrança"), "Limites")
    for label, value, hint, ic in (
        ("Pessoas", "22 de 25", "88% em uso", "users"),
        ("Armazenamento", "620 de 1.024 MB", "61% em uso", "database"),
    ):
        s.instance(
            lib["Indicador"],
            content,
            width=600,
            props={"Rótulo": label, "Valor": value, "Dica": hint, "Ícone": icons[ic, 20]},
        )
    veil = s.node("rectangle", screen, "Véu", width=SCREEN_W, height=SCREEN_H, fill=var("base/véu"))
    s.set(veil, absolute=True, x=0, y=0)
    panel = s.instance(lib["Painel lateral"], screen, height=SCREEN_H)
    s.set(panel, absolute=True, x=SCREEN_W - 480, y=0)
    return screen


# -- page builders -------------------------------------------------------------


def build_interactions(s, lib, icons):
    # Paired instances, same scene and metrics in both colour modes.
    for x, mode in ((0, "Claro"), (1600, "Escuro")):

        def scene(name, frame, mode=mode):
            s.set(frame, name=name + " · " + mode)
            return frame

        positions = count(0, SCREEN_H + 120)
        for label, fn, opts in (
            ("Cadastro", _form, {"state": "Preenchido"}),
            ("Cadastro com erro", _form, {}),
            ("Escolha de armazenamento", _form, {"state": "Escolha"}),
            ("Busca sem resultados", _list, {"filtered": True}),
            ("Primeiro uso", _list, {"empty": True}),
            ("Carregando", _list, {"loading": True}),
            ("Limites", screen_platform_side_panel, {}),
            ("Busca global", screen_org_palette, {}),
            ("Decisão irreversível", _confirm, {}),
            ("Cadastro no celular", None, {}),
            ("Lista no celular", _mobile, {}),
            ("Acessos recentes", screen_org_palette_recent, {}),
        ):
            y = next(positions)
            if fn:
                scene(label, fn(s, lib, icons, x, y, mode, **opts))
            else:
                mobile = s.frame(
                    None,
                    label,
                    x=x,
                    y=y,
                    width=MOBILE_W,
                    height=MOBILE_H,
                    layout="vertical",
                    gap=16,
                    fill=var("base/ground"),
                )
                s.mode(mobile, "Cores", mode)
                scene(label, mobile)
                s.instance(lib["Cabeçalho do celular"], mobile, sizingH="fill")
                body = box(
                    s, mobile, "Conteúdo", layout="vertical", gap=16, pad=16, align="min", sizing=("fill", "hug")
                )
                s.instance(lib["Trilha curta"], body, props={"Origem": "Organizações", "Atual": "Cadastro"})
                s.text(body, "Nova organização", "Título/Página celular", "base/heading")
                s.instance(lib["Cadastro"], body, sizingH="fill", props={"Estado": "Celular"})
                actions(s, lib, icons, body, "Criar organização", "plus")

        for name, left, top, context, area, title, desc in (
            ("Menu da conta", 1104, 64, "Plataforma", "Organizações", "", ""),
            ("Menu de contexto", 12, 140, "Plataforma", "Organizações", "", ""),
            (
                "Mais abas",
                614,
                254,
                "Plataforma",
                "Instância",
                "Atualizações do núcleo",
                "Verifique a versão instalada e as atualizações disponíveis.",
            ),
            ("Painel de menu", 1172, 182, "Organização", "Tabelas", "Projetos", "Consulte os projetos da organização."),
            (
                "Diálogo de link",
                480,
                240,
                "Plataforma",
                "Avisos",
                "Novo comunicado",
                "Escreva e revise a mensagem antes do envio.",
            ),
            (
                "Diálogo da imagem",
                460,
                240,
                "Organização",
                "Tabelas",
                "Editar projeto",
                "Atualize o relatório do projeto.",
            ),
            (
                "Suspender",
                476,
                280,
                "Organização",
                "Fluxos",
                "Admissão de pessoas",
                "Etapa 2 de 3 · Análise da solicitação",
            ),
        ):
            y = next(positions)
            modal = name in ("Diálogo de link", "Diálogo da imagem", "Suspender")
            if not title:
                screen = _list(s, lib, icons, x, y, mode)
            else:
                screen, content = _desktop(s, name, x, y, lib, context, mode, area)
                if modal:
                    parent = {"Avisos": "Comunicados", "Tabelas": "Projetos", "Fluxos": "Processos"}[area]
                    s.instance(lib["Trilha"], content, props={"Nível 1": area, "Nível 2": parent, "Atual": title})
                s.instance(
                    lib["Cabeçalho de página"],
                    content,
                    sizingH="fill",
                    props={
                        "Ações": "Sem ações",
                        "Mostrar área": not modal,
                        "Área": area,
                        "Título": title,
                        "Descrição": desc,
                    },
                )
                if name == "Mais abas":
                    segmented(s, lib, content, ("Visão geral", "Histórico", "Diagnóstico"), "Visão geral")
                    s.instance(
                        lib["Apoio"],
                        content,
                        width=520,
                        props={
                            "Título": "Versão instalada",
                            "Orientação": "Skeleton 0.27.0 · Verificação concluída há 5 minutos.",
                        },
                    )
                elif name == "Painel de menu":
                    s.instance(lib["Lista de projetos"], content, sizingH="fill")
                elif name == "Diálogo de link":
                    s.instance(lib["Editor de texto"], content)
                elif name == "Diálogo da imagem":
                    s.instance(
                        lib["Editor de texto"], content, props={"Recursos": "Com imagens", "Estado": "Com imagem"}
                    )
                else:
                    s.instance(
                        lib["Indicador"],
                        content,
                        width=480,
                        props={
                            "Rótulo": "Solicitações",
                            "Valor": "3 em análise",
                            "Dica": "Aguardando decisão",
                            "Ícone": icons["users", 20],
                        },
                    )
                if not modal:
                    trigger = s.instance(
                        lib["Botão"],
                        screen,
                        props={
                            "Tipo": "Secundário",
                            "Rótulo": "Mais" if name == "Mais abas" else "Mais ações",
                            "Mostrar ícone": True,
                            "Ícone": icons["ellipsis"],
                        },
                    )
                    s.set(trigger, absolute=True, x=left, y=top - 48)
            scene(name, screen)
            if modal:
                veil = s.node("rectangle", screen, "Véu", width=SCREEN_W, height=SCREEN_H, fill=var("base/véu"))
                s.set(veil, absolute=True, x=0, y=0)
            panel = s.instance(lib[name], screen, props={"Contexto": "Lista"} if name == "Painel de menu" else {})
            s.set(panel, absolute=True, x=left, y=top)

        for kind in ("Com dados", "Vazia"):
            popup = s.frame(
                None,
                "Referência",
                x=x,
                y=next(positions),
                width=760,
                height=650,
                layout="vertical",
                fill=var("base/ground"),
            )
            scene("Referência · " + kind, popup)
            s.mode(popup, "Cores", mode)
            s.instance(lib["Seletor de referência"], popup, props={"Conteúdo": kind})

        for title, key, states in (
            (
                "Busca de registros",
                "Busca ao vivo",
                ({"Tipo": "Uma", "Estado": "Digitando"}, {"Tipo": "Várias", "Estado": "Escolhendo"}),
            ),
            (
                "Busca em espera e sem resultados",
                "Busca ao vivo/Painel",
                ({"Tipo": "Carregando"}, {"Tipo": "Sem resultado"}),
            ),
        ):
            frame = s.frame(
                None,
                title,
                x=x,
                y=next(positions),
                width=1024,
                height=720,
                layout="vertical",
                gap=24,
                crossAlign="min",
                padding=48,
                fill=var("base/ground"),
            )
            scene(title, frame)
            s.mode(frame, "Cores", mode)
            s.text(frame, title, "Título/Página", "base/heading")
            row = box(s, frame, "Estados de busca", gap=48, align="min")
            for props in states:
                s.instance(lib[key], row, props=props)

        frame, content = _desktop(s, "Erro na região", x, next(positions), lib, "Plataforma", mode)
        scene("Erro na região", frame)
        s.instance(lib["Cabeçalho de página"], content, props={"Ações": "Criar"}, sizingH="fill")
        s.instance(lib["Filtro da lista"], content, props={"Estado": "Filtrando", "Termo": "Norte", "Contagem": " "})
        s.instance(
            lib["Erro ao carregar"],
            content,
            sizingH="fill",
            props={"Texto": "Não foi possível carregar as organizações. Os filtros foram mantidos."},
        )

        frame, content = _desktop(s, "Notificações", x, next(positions), lib, "Conta", mode, "Notificações")
        scene("Ação reversível", frame)
        s.instance(
            lib["Cabeçalho de página"],
            content,
            sizingH="fill",
            props={
                "Ações": "Sem ações",
                "Área": "Minha conta",
                "Título": "Notificações",
                "Descrição": "Escolha como receber cada aviso.",
            },
        )
        s.instance(
            lib["Apoio"],
            content,
            sizingH="fill",
            props={"Título": "Resumo semanal", "Orientação": "Envio de email desligado"},
        )
        panel = s.instance(lib["Aviso desfazer"], frame)
        s.set(panel, absolute=True, x=540, y=780)
