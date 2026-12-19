"""Canonical system screens of Skeleton, built strictly from library components.

Every surface of Skeleton (Entry/Auth, Setup, Error/Maintenance, Organization workspace,
Global Search, Organization Settings Hub, Members/Access, Billing & Limits, Public Portal,
Account/Profile, Platform Overview, Update Flow and Side Panel) lives here so that every
screen in the product is designed, audited and visually verified in FigCraft before code.
"""

from __future__ import annotations

from itertools import count

from components import box, shadow
from figcraft_script import Ref, Script, var
from patterns import MOBILE_H, MOBILE_W, SCREEN_H, SCREEN_W, _confirm, _desktop, _form, _list, _mobile
from theme import THEME
from workflows import actions, segmented

BORDER_BOTTOM = dict(strokeBottomWeight=1, strokeTopWeight=0, strokeLeftWeight=0, strokeRightWeight=0)
BORDER_TOP = dict(strokeTopWeight=1, strokeBottomWeight=0, strokeLeftWeight=0, strokeRightWeight=0)


def _blank_screen(s: Script, name: str, x: float, y: float, mode: str) -> Ref:
    screen = s.frame(
        None,
        name,
        x=x,
        y=y,
        width=SCREEN_W,
        height=SCREEN_H,
        layout="vertical",
        gap=0,
        crossAlign="center",
        mainAlign="min",
        sizingH="fixed",
        sizingV="fixed",
        fill=var("base/ground"),
        clip=True,
    )
    s.mode(screen, "Cores", mode)
    return screen


def _entrance_topbar(s: Script, icons, screen: Ref, lib: dict, right_label: str = "Criar conta") -> None:
    bar = box(
        s,
        screen,
        "Cabeçalho de entrada",
        fill="base/card",
        stroke="base/line",
        gap=12,
        pad=[0, 32, 0, 32],
        sizing=("fill", "fixed"),
        height=64,
        **BORDER_BOTTOM,
    )
    brand = box(s, bar, "Marca", gap=10)
    s.instance(lib["Logo"], brand)
    s.text(brand, THEME.name, "Texto/Corpo forte", "base/heading", name="Nome")
    s.frame(bar, "Espaço", sizingH="fill", height=1)
    if right_label:
        s.instance(lib["Botão"], bar, props={"Tipo": "Fantasma", "Tamanho": "Pequeno", "Rótulo": right_label})


# -- 1. Entry, Setup & System --------------------------------------------------


def screen_login(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen = _blank_screen(s, "Entrada · Login", x, y, mode)
    _entrance_topbar(s, icons, screen, lib, "Criar conta")
    body = box(
        s,
        screen,
        "Centro",
        layout="vertical",
        gap=20,
        pad=[48, 32, 48, 32],
        align="center",
        main="center",
        sizing=("fill", "fill"),
    )
    card = box(
        s,
        body,
        "Cartão de entrada",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=20,
        pad=32,
        align="min",
        sizing=("fixed", "hug"),
        width=440,
    )
    shadow(s, card, "Sombra/Cartão")
    head = box(s, card, "Cabeçalho", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
    s.text(head, "Entrar na sua conta", "Título/Página celular", "base/heading", name="Título")
    s.text(
        head,
        "Use seu email corporativo ou acesse com o provedor da sua organização.",
        "Texto/Apoio",
        "base/secondary",
        name="Descrição",
        sizingH="fill",
        textAutoResize="height",
    )
    fields = box(s, card, "Campos", layout="vertical", gap=16, align="min", sizing=("fill", "hug"))
    s.instance(
        lib["Campo de texto"],
        fields,
        sizingH="fill",
        props={
            "Rótulo": "Email",
            "Valor": "ana@exemplo.com.br",
            "Estado": "Preenchido",
            "Mostrar ajuda": False,
        },
    )
    s.instance(
        lib["Campo de texto"],
        fields,
        sizingH="fill",
        props={
            "Rótulo": "Senha",
            "Valor": "••••••••••••",
            "Estado": "Foco",
            "Mostrar ajuda": False,
        },
    )
    aux = box(s, card, "Auxiliar", gap=8, align="center", sizing=("fill", "hug"))
    s.instance(lib["Caixa de seleção"], aux, props={"Valor": "Marcada", "Estado": "Padrão", "Rótulo": "Manter sessão"})
    s.frame(aux, "Espaço", sizingH="fill", height=1)
    s.text(aux, "Esqueci minha senha", "Texto/Link", "tema/link", name="Recuperar")
    s.instance(
        lib["Botão"],
        card,
        sizingH="fill",
        props={"Tipo": "Primário", "Rótulo": "Entrar", "Mostrar ícone": True, "Ícone": icons["login"]},
    )
    sep = box(s, card, "Divisor", gap=12, align="center", sizing=("fill", "hug"))
    s.node("rectangle", sep, "Linha E", width=1, height=1, fill=var("base/line"), sizingH="fill")
    s.text(sep, "ou continue com", "Texto/Legenda", "base/secondary", name="Ou")
    s.node("rectangle", sep, "Linha D", width=1, height=1, fill=var("base/line"), sizingH="fill")
    s.instance(
        lib["Botão"],
        card,
        sizingH="fill",
        props={
            "Tipo": "Secundário",
            "Rótulo": "Entrar com SSO corporativo",
            "Mostrar ícone": True,
            "Ícone": icons["key"],
        },
    )
    s.text(
        body,
        f"{THEME.name} · Ambiente seguro com proteção CSRF e autenticação em dois fatores.",
        "Texto/Legenda",
        "base/secondary",
        name="Rodapé",
    )
    return screen


def screen_mfa(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen = _blank_screen(s, "Entrada · MFA e Verificação", x, y, mode)

    body = box(
        s,
        screen,
        "Centro",
        layout="vertical",
        gap=20,
        pad=[48, 32, 48, 32],
        align="center",
        main="center",
        sizing=("fill", "fill"),
    )
    card = box(
        s,
        body,
        "Cartão MFA",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=20,
        pad=32,
        align="min",
        sizing=("fixed", "hug"),
        width=460,
    )
    shadow(s, card, "Sombra/Cartão")
    s.instance(lib["Logo"], card)
    top = box(s, card, "Identidade", gap=12, align="center", sizing=("fill", "hug"))
    s.instance(lib["Ladrilho de ícone"], top, props={"Tamanho": "40", "Ícone": icons["shield", 20]})
    texts = box(s, top, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
    s.text(texts, "Confirmar identidade", "Título/Bloco", "base/heading", name="Título")
    s.text(texts, "ana@exemplo.com.br", "Texto/Apoio", "base/secondary", name="Conta")
    s.text(
        card,
        "Digite o código de 6 dígitos do seu aplicativo autenticador para concluir o acesso.",
        "Texto/Corpo",
        "base/body",
        name="Instrução",
        sizingH="fill",
        textAutoResize="height",
        textAlign="center",
    )
    otp_holder = box(s, card, "Código", main="center", align="center", sizing=("fill", "hug"))
    s.instance(lib["Código MFA"], otp_holder)
    actions = box(s, card, "Ações", layout="vertical", gap=10, align="min", sizing=("fill", "hug"))
    s.instance(lib["Botão"], actions, sizingH="fill", props={"Tipo": "Primário", "Rótulo": "Confirmar código"})
    s.instance(
        lib["Botão"],
        actions,
        sizingH="fill",
        props={"Tipo": "Fantasma", "Rótulo": "Usar código de recuperação"},
    )
    return screen


def screen_setup(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen = _blank_screen(s, "Setup inicial · Etapas", x, y, mode)
    _entrance_topbar(s, icons, screen, lib, "")
    body = box(
        s,
        screen,
        "Conteúdo",
        layout="vertical",
        gap=24,
        pad=[32, 32, 48, 32],
        align="center",
        sizing=("fill", "fill"),
    )
    wrap = box(s, body, "Container", layout="vertical", gap=24, align="min", sizing=("fixed", "hug"), width=880)
    head = box(s, wrap, "Cabeçalho", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
    s.instance(
        lib["Trilha"],
        head,
        props={"Nível 1": "Instalação", "Nível 2": "Configuração inicial", "Atual": "Banco de dados"},
    )
    s.text(head, "Conectar banco de dados", "Título/Página", "base/heading", name="Título")
    s.text(
        head,
        "A credencial administrativa é usada apenas durante a aplicação das migrations iniciais.",
        "Texto/Descrição",
        "base/secondary",
        name="Descrição",
        sizingH="fill",
        textAutoResize="height",
    )
    stepper = box(
        s,
        wrap,
        "Etapas de setup",
        fill="base/card",
        stroke="base/line",
        radius=12,
        gap=12,
        pad=[12, 20, 12, 20],
        sizing=("fill", "hug"),
    )
    shadow(s, stepper, "Sombra/Cartão")
    for idx, (st_label, st_state) in enumerate(
        (
            ("Token", "Concluída"),
            ("Banco de dados", "Atual"),
            ("Cache e arquivos", "Futura"),
            ("Administrador", "Futura"),
        )
    ):
        if idx:
            s.node(
                "rectangle",
                stepper,
                "Conector",
                width=28,
                height=1,
                fill=var("estado/feito/borda" if st_state != "Futura" else "base/line"),
            )
        p = {"Estado": st_state, "Rótulo": st_label}
        if st_state != "Concluída":
            p["Número"] = str(idx + 1)
        s.instance(lib["Etapa"], stepper, props=p)
    s.frame(stepper, "Espaço", sizingH="fill", height=1)
    s.text(stepper, "Passo 2 de 4", "Texto/Apoio", "base/secondary", name="Progresso")
    card = box(
        s,
        wrap,
        "Formulário de setup",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=20,
        pad=24,
        align="min",
        sizing=("fill", "hug"),
    )
    shadow(s, card, "Sombra/Cartão")
    row1 = box(s, card, "Linha 1", gap=16, align="min", sizing=("fill", "hug"))
    s.instance(
        lib["Campo de texto"],
        row1,
        sizingH="fill",
        props={
            "Rótulo": "Servidor PostgreSQL",
            "Valor": "db.interno.exemplo",
            "Estado": "Preenchido",
            "Mostrar ajuda": False,
        },
    )
    s.instance(
        lib["Campo de texto"],
        row1,
        width=180,
        props={"Rótulo": "Porta", "Valor": "5432", "Estado": "Preenchido", "Mostrar ajuda": False},
    )
    row2 = box(s, card, "Linha 2", gap=16, align="min", sizing=("fill", "hug"))
    s.instance(
        lib["Campo de texto"],
        row2,
        sizingH="fill",
        props={"Rótulo": "Banco de dados", "Valor": "skeleton_prod", "Estado": "Preenchido", "Mostrar ajuda": False},
    )
    s.instance(
        lib["Campo de texto"],
        row2,
        sizingH="fill",
        props={
            "Rótulo": "Usuário da aplicação",
            "Valor": "skeleton_app",
            "Estado": "Preenchido",
            "Mostrar ajuda": False,
        },
    )
    s.instance(
        lib["Mensagem"],
        card,
        sizingH="fill",
        props={
            "Tom": "Informação",
            "Título": "Conexão validada com PostgreSQL 16 (RLS suportado).",
        },
    )
    foot = box(
        s,
        card,
        "Ações",
        gap=12,
        pad=[16, 0, 0, 0],
        sizing=("fill", "hug"),
        stroke="base/line",
        **BORDER_TOP,
    )
    s.instance(lib["Botão"], foot, props={"Tipo": "Secundário", "Rótulo": "Voltar ao token"})
    s.frame(foot, "Espaço", sizingH="fill", height=1)
    s.instance(lib["Botão"], foot, props={"Tipo": "Secundário", "Rótulo": "Testar conexão"})
    s.instance(lib["Botão"], foot, props={"Tipo": "Primário", "Rótulo": "Salvar e continuar"})
    return screen


def screen_error(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen = _blank_screen(s, "Sistema · Erro e Manutenção", x, y, mode)
    _entrance_topbar(s, icons, screen, lib, "")
    body = box(
        s,
        screen,
        "Centro",
        layout="vertical",
        gap=24,
        pad=[48, 32, 48, 32],
        align="center",
        main="center",
        sizing=("fill", "fill"),
    )
    card = box(
        s,
        body,
        "Cartão de erro",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=32,
        align="center",
        sizing=("fixed", "hug"),
        width=520,
    )
    shadow(s, card, "Sombra/Cartão")
    s.instance(lib["Trilha curta"], card)
    s.instance(lib["Ladrilho de ícone"], card, props={"Tamanho": "40", "Ícone": icons["shield", 20]})
    s.instance(lib["Marcador"], card, props={"Tom": "Neutro", "Rótulo": "Erro 403 · Acesso restrito"})
    s.text(
        card,
        "Você não tem permissão para abrir esta página",
        "Título/Bloco",
        "base/heading",
        name="Título",
        textAlign="center",
    )
    s.text(
        card,
        "Seu papel atual nesta organização não inclui acesso a esta área. Se precisar entrar, peça a um administrador.",
        "Texto/Corpo",
        "base/secondary",
        name="Descrição",
        sizingH="fill",
        textAutoResize="height",
        textAlign="center",
    )
    code_box = box(s, card, "Código", fill="base/wash", radius=6, pad=[6, 12, 6, 12])
    s.text(code_box, "Código de referência: req_7f3a9c2e", "Texto/Código", "base/secondary", name="Request ID")
    actions = box(s, card, "Ações", gap=12, pad=[8, 0, 0, 0])
    s.instance(lib["Botão"], actions, props={"Tipo": "Primário", "Rótulo": "Voltar ao início"})
    s.instance(lib["Botão"], actions, props={"Tipo": "Secundário", "Rótulo": "Trocar organização"})
    return screen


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


def screen_org_settings_hub(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen, content = _desktop(s, "Organização · Configurações (Hub)", x, y, lib, "Organização", mode, "Configuração")
    s.instance(
        lib["Cabeçalho de página"],
        content,
        sizingH="fill",
        props={
            "Ações": "Sem ações",
            "Área": "Administração da organização",
            "Título": "Configuração",
            "Descrição": "Ajuste marca, membros, limites, cobrança e integrações em um só lugar.",
        },
    )
    groups = (
        (
            "Identidade e acesso",
            (
                ("Marca e endereço próprio", "Nome, logo, cor da organização e domínio.", "paint-brush"),
                ("Membros e papéis", "Pessoas, convites, grupos e permissões.", "users"),
                ("Admissão e segurança", "Domínios liberados, solicitações e exigência de MFA.", "shield"),
            ),
        ),
        (
            "Operação e assinatura",
            (
                ("Cobrança e limites", "Pacote atual, consumo de usuários e faturas.", "credit-card"),
                ("Notificações e webhooks", "Avisos automáticos, eventos e tokens da API.", "bell"),
                ("Auditoria e privacidade", "Histórico de ações, exportações e políticas LGPD.", "document-search"),
            ),
        ),
    )
    for g_title, items in groups:
        sec = box(s, content, g_title, layout="vertical", gap=12, align="min", sizing=("fill", "hug"))
        s.text(sec, g_title, "Título/Seção", "base/heading", name="Título")
        row = box(s, sec, "Cartões", gap=16, align="min", sizing=("fill", "hug"))
        for idx, (title, desc, ic) in enumerate(items):
            s.instance(
                lib["Cartão de atalho"],
                row,
                sizingH="fill",
                height=96,
                props={
                    "Estado": "Hover" if (g_title.startswith("Identidade") and idx == 1) else "Padrão",
                    "Título": title,
                    "Descrição": desc,
                    "Ícone": icons[ic, 20],
                },
            )
    return screen


def screen_org_members(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen, content = _desktop(s, "Organização · Membros e Acesso", x, y, lib, "Organização", mode, "Configuração")
    s.instance(
        lib["Trilha"],
        content,
        props={"Nível 1": "Configuração", "Nível 2": "Identidade e acesso", "Atual": "Membros e papéis"},
    )
    head = box(s, content, "Cabeçalho", gap=24, align="max", sizing=("fill", "hug"))
    texts = box(s, head, "Títulos", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
    s.text(texts, "Membros e papéis", "Título/Página", "base/heading", name="Título")
    s.text(
        texts,
        "Gerencie quem participa da organização, convites pendentes e papéis atribuídos.",
        "Texto/Descrição",
        "base/secondary",
        name="Descrição",
    )
    bar = box(s, head, "Ações", gap=12)
    s.instance(lib["Botão"], bar, props={"Tipo": "Secundário", "Rótulo": "Papéis e grupos"})
    s.instance(
        lib["Botão"],
        bar,
        props={"Tipo": "Primário", "Rótulo": "Convidar pessoa", "Mostrar ícone": True, "Ícone": icons["user-plus"]},
    )
    bar_list = box(s, content, "Barra de lista", gap=8, sizing=("fill", "hug"))
    m_search = box(
        s,
        bar_list,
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
    s.instance(icons["search", 16], m_search, name="Ícone", modes={"Ícone": "Secundário"})
    s.text(m_search, "Buscar por nome ou email", "Texto/Corpo", "base/secondary", name="Termo")
    s.frame(bar_list, "Espaço", sizingH="fill", height=1)
    for cl, cs in (("Todos", "Ligado"), ("Ativos", "Desligado"), ("Convites", "Desligado")):
        s.instance(lib["Chip de filtro"], bar_list, props={"Estado": cs, "Rótulo": cl})
    tbl = box(
        s,
        content,
        "Tabela de membros",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        align="min",
        clip=True,
        sizing=("fill", "hug"),
    )
    shadow(s, tbl, "Sombra/Cartão")
    cols = (
        ("Pessoa", 438, "min"),
        ("Papel", 220, "min"),
        ("MFA", 140, "min"),
        ("Situação", 160, "min"),
        ("Último acesso", 160, "min"),
    )
    hdr = box(s, tbl, "Cabeçalho", fill="base/table-head", stroke="base/line", sizing=("fill", "hug"), **BORDER_BOTTOM)
    for col_name, w, _ in cols:
        c = box(
            s,
            hdr,
            col_name,
            pad=[0, 16, 0, 16],
            sizing=("fill" if col_name == "Pessoa" else "fixed", "fixed"),
            width=w,
            height=40,
        )
        s.text(c, col_name, "Texto/Cabeçalho de tabela", "base/secondary", name="Rótulo")
    members = (
        (
            "AS",
            "Ana Souza",
            "ana@exemplo.com.br",
            "Administradora",
            "Em andamento",
            "Ativo",
            "Feito",
            "Ativa",
            "Hoje, 08:40",
            False,
        ),
        (
            "BC",
            "Bruno Costa",
            "bruno@exemplo.com.br",
            "Operação",
            "Neutro",
            "Ativo",
            "Feito",
            "Ativa",
            "Ontem, 17:12",
            True,
        ),
        (
            "CL",
            "Carla Lima",
            "carla@exemplo.com.br",
            "Leitura",
            "Neutro",
            "Pendente",
            "Atenção",
            "Convidada",
            "Convite enviado",
            False,
        ),
    )
    for initials, name, email, role, role_tone, mfa_txt, st_tone, st_label, seen, is_hover in members:
        r = box(
            s,
            tbl,
            name,
            fill="base/row-hover" if is_hover else "base/card",
            stroke="base/line",
            sizing=("fill", "hug"),
            **BORDER_BOTTOM,
        )
        c1 = box(s, r, "Pessoa", gap=10, pad=[0, 16, 0, 16], sizing=("fill", "fixed"), height=56)
        s.instance(lib["Avatar"], c1, props={"Tamanho": "32", "Iniciais": initials})
        pt = box(s, c1, "Textos", layout="vertical", gap=0, align="min", sizing=("fill", "hug"))
        s.text(pt, name, "Texto/Corpo médio", "base/heading", name="Nome")
        s.text(pt, email, "Texto/Legenda", "base/secondary", name="Email")
        c2 = box(s, r, "Papel", pad=[0, 16, 0, 16], sizing=("fixed", "fixed"), width=220, height=56)
        s.instance(lib["Marcador"], c2, props={"Tom": role_tone, "Rótulo": role})
        c3 = box(s, r, "MFA", pad=[0, 16, 0, 16], sizing=("fixed", "fixed"), width=140, height=56)
        s.text(c3, mfa_txt, "Texto/Corpo", "base/body" if mfa_txt == "Ativo" else "base/secondary", name="MFA")
        c4 = box(s, r, "Situação", pad=[0, 16, 0, 16], sizing=("fixed", "fixed"), width=160, height=56)
        s.instance(lib["Pílula de estado"], c4, props={"Tom": st_tone, "Rótulo": st_label})
        c5 = box(s, r, "Acesso", pad=[0, 16, 0, 16], sizing=("fixed", "fixed"), width=160, height=56)
        s.text(c5, seen, "Texto/Apoio", "base/secondary", name="Quando")
    s.instance(lib["Paginação"], content, props={"Resumo": "Mostrando 1–3 de 14"})
    return screen


def screen_org_billing(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen, content = _desktop(s, "Organização · Cobrança e Limites", x, y, lib, "Organização", mode, "Configuração")
    s.instance(
        lib["Trilha"],
        content,
        props={"Nível 1": "Configuração", "Nível 2": "Operação e assinatura", "Atual": "Cobrança e limites"},
    )
    head = box(s, content, "Cabeçalho", gap=24, align="max", sizing=("fill", "hug"))
    texts = box(s, head, "Títulos", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
    s.text(texts, "Cobrança e limites", "Título/Página", "base/heading", name="Título")
    s.text(
        texts,
        "Acompanhe seu pacote vigente, o uso da franquia e as faturas da organização.",
        "Texto/Descrição",
        "base/secondary",
        name="Descrição",
    )
    s.instance(lib["Botão"], head, props={"Tipo": "Primário", "Rótulo": "Trocar pacote"})

    cols = s.frame(
        content, "Resumo", layout="horizontal", gap=24, crossAlign="min", sizingH="fill", sizingV="hug", clip=False
    )
    plan = box(
        s,
        cols,
        "Pacote vigente",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=24,
        align="min",
        sizing=("fill", "fixed"),
        height=176,
    )
    shadow(s, plan, "Sombra/Cartão")
    p_head = box(s, plan, "Topo", gap=10, align="center", sizing=("fill", "hug"))
    s.text(p_head, "Pacote completo", "Título/Bloco", "base/heading", name="Título")
    s.instance(lib["Pílula de estado"], p_head, props={"Tom": "Feito", "Rótulo": "Assinatura ativa"})
    s.text(plan, "R$ 490,00 / mês · Próxima cobrança em 02/01/2027", "Texto/Corpo", "base/secondary", name="Valor")
    s.text(
        plan,
        "Inclui 25 membros, 10 GB de anexos, fluxos de aprovação e emissão de documentos PDF.",
        "Texto/Apoio",
        "base/body",
        name="Detalhe",
        sizingH="fill",
        textAutoResize="height",
    )

    meters = box(
        s,
        cols,
        "Consumo da franquia",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=24,
        align="min",
        sizing=("fill", "fixed"),
        height=176,
    )
    shadow(s, meters, "Sombra/Cartão")
    s.text(meters, "Uso atual", "Título/Bloco", "base/heading", name="Título")
    for m_label, m_val, pct, bar_color in (
        ("Membros ativos", "14 de 25 (56%)", 0.56, "tema/identidade"),
        ("Armazenamento de anexos", "8,4 GB de 10 GB (84%)", 0.84, "estado/atenção/sólido"),
    ):
        m_block = box(s, meters, m_label, layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
        m_row = box(s, m_block, "Topo", gap=8, sizing=("fill", "hug"))
        s.text(m_row, m_label, "Texto/Rótulo", "base/body", name="Rótulo")
        s.frame(m_row, "Espaço", sizingH="fill", height=1)
        s.text(m_row, m_val, "Texto/Legenda tabular", "base/secondary", name="Valor")
        track = box(s, m_block, "Trilha", fill="base/wash", radius=999, sizing=("fill", "fixed"), height=8, clip=True)
        s.node(
            "rectangle", track, "Preenchimento", width=round(460 * pct), height=8, fill=var(bar_color), cornerRadius=999
        )

    inv_sec = box(s, content, "Faturas", layout="vertical", gap=12, align="min", sizing=("fill", "hug"))
    s.text(inv_sec, "Últimas faturas", "Título/Seção", "base/heading", name="Título")
    inv_tbl = box(
        s,
        inv_sec,
        "Tabela de faturas",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        align="min",
        clip=True,
        sizing=("fill", "hug"),
    )
    shadow(s, inv_tbl, "Sombra/Cartão")
    ihdr = box(
        s, inv_tbl, "Cabeçalho", fill="base/table-head", stroke="base/line", sizing=("fill", "hug"), **BORDER_BOTTOM
    )
    for col_name, w in (("Competência", 318), ("Vencimento", 220), ("Valor", 220), ("Situação", 200), ("", 160)):
        c = box(
            s,
            ihdr,
            col_name or "Ação",
            pad=[0, 16, 0, 16],
            sizing=("fill" if col_name == "Competência" else "fixed", "fixed"),
            width=w,
            height=40,
        )
        s.text(c, col_name or " ", "Texto/Cabeçalho de tabela", "base/secondary", name="Rótulo")
    for idx, (comp, due, amount, tone, st) in enumerate(
        (
            ("Dezembro/2026", "02/12/2026", "R$ 490,00", "Feito", "Paga"),
            ("Novembro/2026", "02/11/2026", "R$ 490,00", "Feito", "Paga"),
        )
    ):
        r = box(
            s,
            inv_tbl,
            comp,
            fill="base/row-hover" if idx == 1 else "base/card",
            stroke="base/line",
            sizing=("fill", "hug"),
            **BORDER_BOTTOM,
        )
        for text, w, style_name, is_fill in (
            (comp, 318, "Texto/Corpo médio", True),
            (due, 220, "Texto/Número", False),
            (amount, 220, "Texto/Número", False),
        ):
            c = box(
                s, r, text, pad=[0, 16, 0, 16], sizing=("fill" if is_fill else "fixed", "fixed"), width=w, height=52
            )
            s.text(c, text, style_name, "base/body", name="Texto")
        cs = box(s, r, "Situação", pad=[0, 16, 0, 16], sizing=("fixed", "fixed"), width=200, height=52)
        s.instance(lib["Pílula de estado"], cs, props={"Tom": tone, "Rótulo": st})
        ca = box(s, r, "Baixar", pad=[0, 16, 0, 16], main="max", sizing=("fixed", "fixed"), width=160, height=52)
        s.instance(lib["Botão"], ca, props={"Tipo": "Fantasma", "Tamanho": "Pequeno", "Rótulo": "Ver PDF"})
    return screen


def screen_public_portal(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen = _blank_screen(s, "Organização · Portal e Página pública", x, y, mode)
    _entrance_topbar(s, icons, screen, lib, "Entrar")
    hero = box(
        s,
        screen,
        "Bloco principal",
        layout="vertical",
        gap=16,
        pad=[56, 32, 40, 32],
        align="center",
        sizing=("fill", "hug"),
    )
    s.instance(lib["Marcador"], hero, props={"Tom": "Em andamento", "Rótulo": "Portal da Organização Exemplo"})
    s.text(
        hero,
        "Acesso rápido a serviços, documentos e atendimento",
        "Título/Página",
        "base/heading",
        name="Título",
        textAlign="center",
    )
    s.text(
        hero,
        "Página pública montada em blocos sem HTML bruto. Pessoas externas acompanham solicitações com segurança.",
        "Texto/Descrição",
        "base/secondary",
        name="Descrição",
        width=680,
        textAutoResize="height",
        textAlign="center",
    )
    cta = box(s, hero, "Ações", gap=12, pad=[8, 0, 0, 0])
    s.instance(lib["Botão"], cta, props={"Tipo": "Primário", "Rótulo": "Acessar meu portal"})
    s.instance(lib["Botão"], cta, props={"Tipo": "Secundário", "Rótulo": "Solicitar acesso"})

    blocks = box(s, screen, "Blocos", gap=20, pad=[0, 32, 48, 32], align="min", main="center", sizing=("fill", "hug"))
    for title, desc, btn, ic in (
        (
            "Acompanhar solicitações",
            "Veja o andamento dos seus protocolos e baixe documentos emitidos.",
            "Abrir protocolos",
            "clipboard-check",
        ),
        ("Central de documentos", "Consulte comunicados oficiais e certidões válidas.", "Ver documentos", "document"),
        ("Falar com a equipe", "Atendimento de segunda a sexta, das 08h às 18h.", "Enviar mensagem", "envelope"),
    ):
        card = box(
            s,
            blocks,
            title,
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=12,
            pad=24,
            align="min",
            sizing=("fixed", "fixed"),
            width=352,
            height=228,
        )
        shadow(s, card, "Sombra/Cartão")
        s.instance(lib["Ladrilho de ícone"], card, props={"Tamanho": "40", "Ícone": icons[ic, 20]})
        s.text(card, title, "Título/Bloco", "base/heading", name="Título")
        s.text(card, desc, "Texto/Apoio", "base/secondary", name="Descrição", sizingH="fill", textAutoResize="height")
        s.frame(card, "Espaço", sizingV="fill", height=1)
        s.instance(lib["Botão"], card, props={"Tipo": "Suave", "Tamanho": "Pequeno", "Rótulo": btn})
    return screen


# -- 3. Account & Platform Areas -----------------------------------------------


def screen_account_profile(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen, content = _desktop(s, "Conta · Perfil e Aparência", x, y, lib, "Conta", mode, "Perfil")
    s.instance(
        lib["Cabeçalho de página"],
        content,
        sizingH="fill",
        props={
            "Ações": "Sem ações",
            "Área": "Minha conta",
            "Título": "Perfil e preferências",
            "Descrição": "Seus dados pessoais, preferência de tema e dispositivos conectados.",
        },
    )
    cols = s.frame(
        content, "Colunas", layout="horizontal", gap=24, crossAlign="min", sizingH="fill", sizingV="hug", clip=False
    )
    left = box(s, cols, "Principal", layout="vertical", gap=24, align="min", sizing=("fill", "hug"))
    prof = box(
        s,
        left,
        "Dados pessoais",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=24,
        align="min",
        sizing=("fill", "hug"),
    )
    shadow(s, prof, "Sombra/Cartão")
    s.text(prof, "Dados pessoais", "Título/Bloco", "base/heading", name="Título")
    row_fields = box(s, prof, "Campos", gap=16, align="min", sizing=("fill", "hug"))
    s.instance(
        lib["Campo de texto"],
        row_fields,
        sizingH="fill",
        props={"Rótulo": "Nome completo", "Valor": "Ana Souza", "Estado": "Preenchido", "Mostrar ajuda": False},
    )
    s.instance(
        lib["Campo de texto"],
        row_fields,
        sizingH="fill",
        props={
            "Rótulo": "Email principal",
            "Valor": "ana@exemplo.com.br",
            "Estado": "Desabilitado",
            "Mostrar ajuda": False,
        },
    )
    s.instance(lib["Botão"], prof, props={"Tipo": "Primário", "Rótulo": "Salvar perfil"})

    appear = box(
        s,
        left,
        "Aparência",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=12,
        pad=24,
        align="min",
        sizing=("fill", "hug"),
    )
    shadow(s, appear, "Sombra/Cartão")
    s.text(appear, "Tema da interface", "Título/Bloco", "base/heading", name="Título")
    s.text(
        appear,
        "Escolha como prefere visualizar o sistema neste navegador e no seu perfil.",
        "Texto/Apoio",
        "base/secondary",
        name="Descrição",
    )
    s.instance(lib["Tema da interface"], appear, sizingH="fill", props={"Opção": "Sistema"})
    right = box(s, cols, "Segurança", layout="vertical", gap=24, align="min", sizing=("fixed", "hug"), width=460)
    sec = box(
        s,
        right,
        "Sessões e privacidade",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=24,
        align="min",
        sizing=("fill", "hug"),
    )
    shadow(s, sec, "Sombra/Cartão")
    s.text(sec, "Segurança e sessões", "Título/Bloco", "base/heading", name="Título")
    s.instance(lib["Pílula de estado"], sec, props={"Tom": "Feito", "Rótulo": "Autenticação em 2 fatores ativa"})
    s.text(
        sec,
        "2 dispositivos conectados · Sessão atual em Windows / Chrome.",
        "Texto/Apoio",
        "base/secondary",
        name="Info",
        sizingH="fill",
        textAutoResize="height",
    )
    s.instance(
        lib["Botão"], sec, props={"Tipo": "Secundário", "Tamanho": "Pequeno", "Rótulo": "Gerenciar dispositivos"}
    )
    danger_card = box(
        s,
        right,
        "Zona de perigo",
        fill="base/card",
        stroke="estado/falha/borda",
        radius=12,
        gap=16,
        pad=20,
        sizing=("fill", "hug"),
    )
    shadow(s, danger_card, "Sombra/Cartão")
    d_texts = box(s, danger_card, "Textos", layout="vertical", gap=4, align="min", sizing=("fill", "hug"))
    s.text(d_texts, "Solicitar eliminação da conta", "Texto/Corpo forte", "base/heading", name="Título")
    s.text(
        d_texts,
        "Encerra sessões e inicia a exclusão definitiva dos dados pessoais.",
        "Texto/Apoio",
        "base/secondary",
        name="Texto",
        sizingH="fill",
        textAutoResize="height",
    )
    s.instance(lib["Botão"], danger_card, props={"Tipo": "Perigo contorno", "Rótulo": "Solicitar eliminação"})
    return screen


def screen_platform_overview(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen, content = _desktop(s, "Plataforma · Visão geral", x, y, lib, "Plataforma", mode, "Visão geral")
    s.instance(
        lib["Cabeçalho de página"],
        content,
        sizingH="fill",
        props={
            "Ações": "Sem ações",
            "Área": "Administração da plataforma",
            "Título": "Visão geral",
            "Descrição": "Saúde da instância, alertas operacionais e indicadores das organizações.",
        },
    )
    s.instance(
        lib["Mensagem"],
        content,
        sizingH="fill",
        props={
            "Tom": "Atenção",
            "Título": "1 atualização do núcleo disponível (v0.28.0) e 1 organização com fatura vencida.",
        },
    )
    stats = s.frame(content, "Indicadores", layout="horizontal", gap=16, sizingH="fill", sizingV="hug", clip=False)
    for label, val, hint, ic in (
        ("Organizações ativas", "45", "3 novas neste mês", "building"),
        ("Nós saudáveis", "3 / 3", "Fila de jobs em dia", "server"),
        ("Armazenamento total", "142 GB", "Em 2 locais privados", "database"),
    ):
        s.instance(
            lib["Indicador"],
            stats,
            sizingH="fill",
            props={"Estado": "Padrão", "Rótulo": label, "Valor": val, "Dica": hint, "Ícone": icons[ic, 20]},
        )
    cols = s.frame(
        content, "Colunas", layout="horizontal", gap=24, crossAlign="min", sizingH="fill", sizingV="hug", clip=False
    )
    left = box(s, cols, "Operação", layout="vertical", gap=16, align="min", sizing=("fill", "hug"))
    s.instance(lib["Linha do tempo"], left, sizingH="fill")
    right = box(s, cols, "Atalhos", layout="vertical", gap=16, align="min", sizing=("fixed", "hug"), width=420)
    s.instance(lib["Indicador ao vivo"], right, props={"Estado": "Ao vivo"})
    s.instance(
        lib["Cartão de atalho"],
        right,
        sizingH="fill",
        props={
            "Estado": "Padrão",
            "Título": "Atualizações do núcleo",
            "Descrição": "Planeje e acompanhe a atualização para a versão 0.28.0.",
            "Ícone": icons["refresh", 20],
        },
    )
    s.instance(
        lib["Cartão de atalho"],
        right,
        sizingH="fill",
        props={
            "Estado": "Padrão",
            "Título": "Aparência e temas",
            "Descrição": "Configure nome, logo e tema visual da instância.",
            "Ícone": icons["paint-brush", 20],
        },
    )
    return screen


def screen_platform_update_flow(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    screen, content = _desktop(s, "Plataforma · Atualização (Fluxo)", x, y, lib, "Plataforma", mode, "Instância")
    s.instance(
        lib["Trilha"],
        content,
        props={"Nível 1": "Instância", "Nível 2": "Atualizações do núcleo", "Atual": "Plano #42"},
    )
    s.instance(
        lib["Cabeçalho de página"],
        content,
        sizingH="fill",
        props={
            "Ações": "Sem ações",
            "Área": "Atualização controlada",
            "Título": "Aprovar atualização para v0.28.0",
            "Descrição": "Revise o resumo de impacto gerado pelo agente antes de autorizar a janela de manutenção.",
        },
    )
    s.instance(lib["Etapas"], content, sizingH="fill")
    s.instance(
        lib["Mensagem"],
        content,
        sizingH="fill",
        props={"Tom": "Sucesso", "Título": "Pacote verificado. Confira as mudanças antes de aprovar."},
    )
    card = box(
        s,
        content,
        "Resumo do impacto",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=24,
        align="min",
        sizing=("fill", "hug"),
    )
    shadow(s, card, "Sombra/Cartão")
    s.text(card, "O que será aplicado", "Título/Bloco", "base/heading", name="Título")
    vals = box(s, card, "Valores", gap=24, wrap=True, align="min", sizing=("fill", "hug"))
    for k, v in (
        ("Versão de origem", "v0.27.0"),
        ("Versão de destino", "v0.28.0"),
        ("Alterações nos dados", "2 sem interrupção prevista"),
        ("Reversão automática", "Ativa em caso de falha na sonda"),
    ):
        s.instance(lib["Valor"], vals, width=240, props={"Rótulo": k, "Valor": v})
    actions = box(s, card, "Ações", gap=12, pad=[16, 0, 0, 0], sizing=("fill", "hug"), stroke="base/line", **BORDER_TOP)
    s.instance(lib["Botão"], actions, props={"Tipo": "Primário", "Rótulo": "Aprovar e iniciar atualização"})
    s.instance(lib["Botão"], actions, props={"Tipo": "Secundário", "Rótulo": "Descartar plano"})
    return screen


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

ENTRY_SCREENS = (
    ("Entrada · Login", screen_login),
    ("Entrada · MFA e Verificação", screen_mfa),
    ("Setup inicial · Etapas", screen_setup),
    ("Sistema · Erro e Manutenção", screen_error),
)


def search_results(context, title, group, detail):
    def draw(s, lib, icons, x, y, mode):
        screen, content = _desktop(s, title, x, y, lib, context, mode)
        s.instance(
            lib["Cabeçalho de página"],
            content,
            sizingH="fill",
            props={"Ações": "Sem ações", "Área": context, "Título": title, "Descrição": group},
        )
        s.instance(
            lib["Campo de texto"],
            content,
            sizingH="fill",
            props={"Rótulo": "Buscar", "Valor": "exemplo", "Estado": "Padrão", "Mostrar ajuda": False},
        )
        s.instance(lib["Dica de busca"], content)
        panel = box(
            s,
            content,
            group,
            layout="vertical",
            gap=8,
            align="min",
            pad=20,
            sizing=("fill", "hug"),
            fill="base/card",
            stroke="base/line",
            radius=12,
        )
        s.text(panel, group, "Texto/Cabeçalho de tabela", "base/secondary", name="Grupo")
        row = box(s, panel, "Resultado", gap=4)
        s.text(row, detail, "Texto/Corpo forte", "base/heading", name="Título")
        s.instance(lib["Realce"], row)
        s.text(panel, "Documentos da organização", "Texto/Legenda", "base/secondary", name="Detalhe")
        return screen

    return draw


def flow_screens(context, scenes):
    def scene(title, rows, actions, mode):
        def draw(s, lib, icons, x, y, _mode):
            frame, body = _desktop(s, f"{context} · {title} · {mode}", x, y, lib, context, mode)
            if title == "Responsáveis":
                s.instance(lib["Trilha curta"], body, props={"Origem": "Fluxos", "Atual": title})
            s.instance(
                lib["Cabeçalho de página"],
                body,
                sizingH="fill",
                props={"Área": "Fluxos", "Título": title, "Descrição": rows[0], "Ações": "Sem ações"},
            )
            for label, hint in rows[1:]:
                s.instance(lib["Apoio"], body, sizingH="fill", props={"Título": label, "Orientação": hint})
            if title == "Responsáveis":
                s.instance(lib["Busca ao vivo"], body, props={"Tipo": "Várias", "Estado": "Escolhendo"})
            bar = box(s, body, "Ações", gap=12)
            for action in actions:
                s.instance(lib["Botão"], bar, props={"Tipo": "Primário", "Rótulo": action})
            return frame

        return title, draw

    return tuple(scene(*data, mode) for data in scenes for mode in ("Claro", "Escuro"))


CATALOG = (
    (
        "Catálogo de fluxos",
        (
            "Aplicativos e versões",
            ("Publicação de anotação", "Anotações · Mantido pela app · v3"),
            ("example_notes.publication", "Preparar → Revisar → Publicar"),
        ),
        ("Ver etapas",),
    ),
    (
        "Publicação de anotação",
        (
            "Notes · Somente leitura",
            ("Preparar o pedido", "Iniciador · Resumo obrigatório"),
            ("Revisão de conteúdo", "Perfil Revisores de anotações · Uma aprovação"),
            ("Destino", "Público → Revisar · Padrão → Publicar"),
        ),
        (),
    ),
)


ORG_SCREENS = (
    *flow_screens(
        "Organização",
        CATALOG
        + (
            (
                "Responsáveis",
                ("Revisão de conteúdo", ("Grupos e pessoas", "Fila · 3 pessoas")),
                ("Prévia", "Salvar", "Voltar ao padrão"),
            ),
            (
                "Editar rascunho",
                (
                    "Preparar → Revisar",
                    ("Etapa", "Revisar · Aprovação"),
                    ("Condição", "Público igual a Sim"),
                    ("Validação", "Falta uma saída padrão"),
                ),
                ("Adicionar etapa", "Salvar", "JSON avançado"),
            ),
            (
                "Processos do registro",
                ("Publicação de anotação", ("Revisão de conteúdo", "Esta etapa está sem responsável.")),
                ("Reatribuir",),
            ),
            (
                "Etapas do processo",
                (
                    "Publicação de anotação",
                    ("Preparar · Ana", "Resumo · Informação restrita"),
                    ("Revisar · João", "Rejeitado · Corrija o título"),
                    ("Preparar · Ana", "Em andamento"),
                ),
                ("Ver tarefa",),
            ),
            ("Nenhum fluxo disponível", ("Ative um aplicativo ou crie um rascunho.",), ("Novo rascunho",)),
        ),
    ),
    ("Busca global", search_results("Organização", "Busca global", "Anotações", "Contrato")),
    ("Organização · Início", screen_org_home),
    ("Organização · Busca global (Ctrl + K)", screen_org_palette),
    ("Organização · Busca global (Recentes)", screen_org_palette_recent),
    ("Organização · Configurações (Hub)", screen_org_settings_hub),
    ("Organização · Membros e Acesso", screen_org_members),
    ("Organização · Cobrança e Limites", screen_org_billing),
    ("Organização · Portal e Página pública", screen_public_portal),
)


def screen_account_help(s: Script, lib: dict, icons, x: float, y: float, mode: str) -> Ref:
    """``/help/`` (#1328): one Ajuda per person, outside any organization.

    The same articles the person reads in every organization (the apps of her organizations and,
    with a platform role, the platform's); no source of an organization and no "Abrir chamado",
    which stay inside ``/o/<org>/help/``.
    """
    screen, content = _desktop(s, "Conta · Ajuda", x, y, lib, "Conta", mode, "Ajuda")
    s.instance(
        lib["Cabeçalho de página"],
        content,
        sizingH="fill",
        props={
            "Ações": "Sem ações",
            "Área": "Suporte",
            "Título": "Ajuda",
            "Descrição": "Procure na documentação da plataforma e dos aplicativos disponíveis para você.",
        },
    )
    s.instance(
        lib["Campo de texto"],
        content,
        sizingH="fill",
        props={
            "Rótulo": "Buscar na Ajuda",
            "Valor": "Busque por um assunto, como abrir um chamado",
            "Estado": "Padrão",
            "Mostrar ajuda": False,
        },
    )
    panels = s.frame(
        content, "Painéis", layout="horizontal", gap=16, crossAlign="min", sizingH="fill", sizingV="hug", clip=False
    )
    for title, rows in (
        (
            "Sobre a página em que você estava",
            (("Acompanhar um chamado", "Suporte"), ("Fila de chamados da plataforma", "Plataforma")),
        ),
        (
            "Para começar",
            (("Como usar a Ajuda", "Primeiros passos"), ("Abrir um chamado para a plataforma", "Suporte")),
        ),
    ):
        panel = box(
            s,
            panels,
            title,
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            align="min",
            sizing=("fill", "hug"),
        )
        shadow(s, panel, "Sombra/Cartão")
        head = box(s, panel, "Cabeçalho", pad=[14, 16, 14, 16], sizing=("fill", "hug"))
        s.text(head, title, "Texto/Corpo forte", "base/heading", name="Título")
        for item_title, detail in rows:
            s.instance(
                lib["Item de lista"],
                panel,
                sizingH="fill",
                props={"Tipo": "Com ícone", "Título": item_title, "Detalhe": detail},
            )
    s.text(content, "Por assunto", "Título/Seção", "base/heading", name="Por assunto")
    grid = box(s, content, "Assuntos", layout="vertical", gap=12, align="min", sizing=("fill", "hug"))
    subjects = (
        (("Primeiros passos", "3 artigos", "book-open"), ("Suporte", "4 artigos", "lifebuoy")),
        (("Plataforma", "2 artigos", "shield"), ("Aplicativos", "5 artigos", "document-search")),
    )
    for idx, pair in enumerate(subjects):
        row = box(s, grid, f"Linha {idx + 1}", gap=12, align="min", sizing=("fill", "hug"))
        for title, desc, ic in pair:
            s.instance(
                lib["Cartão de atalho"],
                row,
                sizingH="fill",
                height=96,
                props={"Estado": "Padrão", "Título": title, "Descrição": desc, "Ícone": icons[ic, 20]},
            )
    return screen


ACCOUNT_PLATFORM_SCREENS = (
    *flow_screens("Plataforma", CATALOG),
    *flow_screens(
        "Conta",
        (
            (
                "Minhas tarefas",
                (
                    "Só aprovações",
                    ("Aprovação · Revisão de conteúdo", "Notes · Prazo amanhã"),
                    ("Rejeitar", "Comentário opcional"),
                    ("Fila de revisão", "Disponível para assumir"),
                ),
                ("Aprovar", "Confirmar rejeição", "Assumir"),
            ),
        ),
    ),
    ("Busca na plataforma", search_results("Plataforma", "Busca na plataforma", "Organizações", "Prefeitura")),
    ("Busca na Ajuda", search_results("Organização", "Busca na Ajuda", "Artigos", "Cadastrar a organização")),
    ("Conta · Perfil e Aparência", screen_account_profile),
    ("Conta · Ajuda", screen_account_help),
    ("Plataforma · Visão geral", screen_platform_overview),
    ("Plataforma · Atualização (Fluxo)", screen_platform_update_flow),
    ("Plataforma · Painel lateral (Ajustar limite)", screen_platform_side_panel),
)


def build_screen_group(s: Script, lib: dict, icons, group) -> None:
    """Lay out a group of 1440×900 screens in a clean 2-column canvas grid."""
    gap_x, gap_y = 120, 120
    for idx, (_name, fn) in enumerate(group):
        col = idx % 2
        row = idx // 2
        fn(s, lib, icons, col * (SCREEN_W + gap_x), row * (SCREEN_H + gap_y), "Claro")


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
