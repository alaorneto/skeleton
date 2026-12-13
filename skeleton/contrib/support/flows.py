"""The lifecycle of a ticket, declared on the core's flow engine (docs/flows.md).

Every step that waits for someone is a ``wait`` on a signal sent only by this app's services,
not a task of the core's inbox. Each action carries a message stored in this app's tables
(``TicketMessage``), so one writer keeps the conversation, the ticket's mirrored status and the
flow in the same transaction; a task completed from the core's inbox would advance the flow
without the message. On the platform's side there is no other way: a platform administrator is
not a member of the organization and acts only inside ``in_organization`` (a system context),
where the engine accepts signals without an actor.

The engine contributes what the app should not rewrite: the frozen, versioned definition, the
lock per instance (two answers at once serialize), the history (``FlowActivity``) shown to the
organization, and the timeout job that closes a resolved ticket nobody reopened.

    with_agent --agent:reply-->    with_requester --requester:reply--> with_agent
               --agent:resolve-->  resolved --requester:reopen--> with_agent
                                            --requester:confirm--> closed
                                            --timeout--> auto_close --> closed
    Any time before it closes, the requester may cancel (FlowService.cancel).

Two flows share these steps: ``skeleton_support.platform_ticket`` (the platform answers) and
``skeleton_support.ticket`` (an organization queue: its agents answer).
"""

from __future__ import annotations

from typing import Any

from skeleton.flows import registry as flows

APP_LABEL = "skeleton_support"
PLATFORM_TICKET = "skeleton_support.platform_ticket"
ORGANIZATION_TICKET = "skeleton_support.ticket"
AUTO_CLOSE_HANDLER = "skeleton_support.auto_close"
SIGNAL_AGENT = "agent"
SIGNAL_REQUESTER = "requester"
SIGNAL_RESOLUTION = "resolution"
# A resolved ticket that nobody confirms or reopens closes by itself after this many days.
AUTO_CLOSE_DAYS = 7

STEP_AGENT = "with_agent"
STEP_REQUESTER = "with_requester"
STEP_RESOLVED = "resolved"

AGENT_FORM = flows.Form(
    flows.Field(
        "agent_action",
        "choice",
        label="Ação do atendimento",
        required=True,
        choices=("reply", "resolve"),
        choice_labels=("Responder", "Resolver"),
    ),
)
RESOLUTION_FORM = flows.Form(
    flows.Field(
        "resolution_action",
        "choice",
        label="Retorno sobre a solução",
        required=True,
        choices=("confirm", "reopen"),
        choice_labels=("Confirmar a solução", "Reabrir"),
    ),
)


def _ticket_flow(key: str, label: str, agent_label: str) -> flows.FlowSpec:
    return flows.FlowSpec(
        key=key,
        version=1,
        label=label,
        owner_app=APP_LABEL,
        subject_table="skeleton_support.ticket",
        # Whoever reads the ticket starts its flow: the service already decided who may open it.
        start_action="read",
        steps=(
            flows.start("start"),
            flows.wait(STEP_AGENT, signal=SIGNAL_AGENT, label=agent_label, form=AGENT_FORM),
            flows.exclusive("agent_route", label="Resolvido?"),
            flows.wait(STEP_REQUESTER, signal=SIGNAL_REQUESTER, label="Aguardando quem abriu"),
            flows.wait(
                STEP_RESOLVED,
                signal=SIGNAL_RESOLUTION,
                label="Resolvido",
                form=RESOLUTION_FORM,
                timeout_seconds=AUTO_CLOSE_DAYS * 86400,
            ),
            flows.exclusive("resolution_route", label="Reaberto?"),
            flows.service("auto_close", label="Fechamento automático", handler=AUTO_CLOSE_HANDLER),
            flows.end("closed", outcome="closed", label="Fechado"),
        ),
        transitions=(
            flows.Transition("start", STEP_AGENT),
            flows.Transition(STEP_AGENT, "agent_route", on="received"),
            flows.Transition("agent_route", STEP_RESOLVED, condition=flows.eq("agent_action", "resolve")),
            flows.Transition("agent_route", STEP_REQUESTER, default=True),
            flows.Transition(STEP_REQUESTER, STEP_AGENT, on="received"),
            flows.Transition(STEP_RESOLVED, "resolution_route", on="received"),
            flows.Transition(STEP_RESOLVED, "auto_close", on="timeout"),
            flows.Transition("resolution_route", STEP_AGENT, condition=flows.eq("resolution_action", "reopen")),
            flows.Transition("resolution_route", "closed", default=True),
            flows.Transition("auto_close", "closed"),
        ),
    )


PLATFORM_TICKET_FLOW = _ticket_flow(PLATFORM_TICKET, "Chamado de suporte da plataforma", "Com a plataforma")
ORGANIZATION_TICKET_FLOW = _ticket_flow(ORGANIZATION_TICKET, "Chamado de atendimento", "Com o atendimento")


def flow_key_for(is_platform: bool) -> str:
    return PLATFORM_TICKET if is_platform else ORGANIZATION_TICKET


def auto_close(context: Any) -> None:
    """Service step after the resolution timed out: close the ticket in the app's own table.

    Runs in the engine's job, in ``system_context`` of the ticket's organization, with no actor.
    """
    from .services import close_after_timeout

    close_after_timeout(context.subject_id)


def register() -> None:
    flows.register_flow_handler(AUTO_CLOSE_HANDLER, auto_close, owner_app=APP_LABEL)
    flows.register_flow(PLATFORM_TICKET_FLOW)
    flows.register_flow(ORGANIZATION_TICKET_FLOW)
