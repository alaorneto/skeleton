"""Information architecture of the rail: real entries of each context, as one variant per active item."""

from components import box, comp_props
from composites import BORDER_TOP

SETTINGS = (
    (None, (("Visão geral", "grid"), ("Você", "user"))),
    ("Organização", (("Geral", "building"), ("Comunicação", "bell"), ("Plano e consumo", "credit-card"))),
    (
        "Pessoas e acesso",
        (
            ("Pessoas", "users"),
            ("Grupos", "user-group"),
            ("Papéis e permissões", "key"),
            ("Segurança", "shield"),
        ),
    ),
    (
        "Recursos",
        (("Aplicativos", "cube"), ("Fluxos", "share"), ("Dados e histórico", "table"), ("Integrações", "bolt")),
    ),
)
SETTINGS_MEMBER = ((None, (("Você", "user"),)),)
SKELETON_ORG = (
    (None, (("Início", "home"),)),
    ("Trabalho", (("Tarefas", "clipboard-check", 3), ("Chamados", "lifebuoy"))),
)
ACCOUNT = (
    ("Minha conta", (("Perfil", "user"), ("Notificações", "bell"), ("E-mail", "envelope"))),
    (
        "Segurança",
        (("Senha", "lock"), ("Dois fatores", "shield"), ("Dispositivos", "signal")),
    ),
    ("Privacidade", (("Seus dados", "user-minus"),)),
    ("Avançado", (("Tokens de API", "ticket"),)),
)
PLATFORM = (
    (None, (("Visão geral", "grid"), ("Avisos", "bell", 3), ("Chamados", "lifebuoy", 2))),
    (
        "Gestão",
        (
            ("Organizações", "building"),
            ("Identidade", "finger-print"),
            ("Aplicativos", "cube"),
            ("Cobrança", "credit-card"),
        ),
    ),
    (
        "Operação",
        (
            ("Instância", "settings", 1),
            ("Dados", "database"),
            ("Integrações", "command-line"),
            ("Indicadores", "chart-bar"),
        ),
    ),
)


def rail_height(groups):
    """The rail scrolls in the browser; the drawing shows it whole."""
    return max(900, 230 + 42 * len(items(groups)) + 40 * len(groups))


def items(groups):
    return [name for _t, rows in groups for name, *_ in rows]


def build_rails(s, lib, icons, parent, contexts, org_name):
    """contexts: {"Organização": groups, ...}; adds lib["Trilho da área"]."""

    def rail(context, active):
        def build(main):
            s.bind(main, "width", "casco/trilho")
            s.instance(lib["Marca"], main, sizingH="fill")
            inner = box(s, main, "Navegação", layout="vertical", gap=2, pad=12, align="min", sizing=("fill", "fill"))
            holder = box(s, inner, "Contexto", layout="vertical", align="min", pad=[0, 0, 8, 0], sizing=("fill", "hug"))
            name, sub = {"Conta": ("Minha conta", "Pessoal"), "Plataforma": ("Administração", "Plataforma")}.get(
                context, (org_name, "Organização")
            )
            s.instance(
                lib["Seletor de contexto"],
                holder,
                sizingH="fill",
                props={
                    "Contexto": "Plataforma" if context == "Plataforma" else "Organização",
                    "Nome": name,
                    "Subtítulo": sub,
                },
            )
            if context.startswith("Configuração"):
                s.instance(
                    lib["Item do trilho"],
                    inner,
                    props={"Estado": "Padrão", "Rótulo": "Voltar para a organização", "Ícone": icons["arrow-left", 20]},
                )
            for title, rows in contexts[context]:
                if title:
                    s.instance(lib["Grupo do trilho"], inner, props={"Rótulo": title})
                for label, ic, *count in rows:
                    s.instance(
                        lib["Item do trilho"],
                        inner,
                        props={
                            "Estado": "Ativo" if label == active else "Padrão",
                            "Rótulo": label,
                            "Ícone": icons[ic, 20],
                            "Mostrar contador": bool(count),
                            "Número": str(count[0]) if count else "0",
                        },
                    )
            if not context.startswith(("Configuração", "Conta", "Plataforma")):
                foot = box(
                    s, main, "Pé", layout="vertical", pad=12, sizing=("fill", "hug"), stroke="base/line", **BORDER_TOP
                )
                s.instance(
                    lib["Item do trilho"],
                    foot,
                    props={"Estado": "Padrão", "Rótulo": "Configuração", "Ícone": icons["cog", 20]},
                )
            return {}

        return ({"Contexto": context, "Atual": active}, build)

    lib["Trilho da área"], _ = s.variant_set(
        parent,
        "Casco/Trilho da área",
        [rail(c, a) for c, g in contexts.items() for a in (*items(g), "Nenhum")],
        columns=6,
        description="Trilho com os itens reais de cada contexto, inclusive o da Configuração da organização; a tela "
        "escolhe Contexto e Atual. Substitui Trilho.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            strokeRightWeight=1,
            strokeLeftWeight=0,
            strokeTopWeight=0,
            strokeBottomWeight=0,
            layout="vertical",
            align="min",
            sizing=("fixed", "hug"),
            width=256,
            minHeight=900,
        ),
    )
