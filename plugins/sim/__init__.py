"""SIM integration plugin."""

from __future__ import annotations

from plugins.sim.tools import (
    SIM_CANVAS_AGENT_RUN_SCHEMA,
    SIM_CANVAS_HISTORY_QUERY_SCHEMA,
    SIM_EXTERNAL_EVIDENCE_PREPARE_SCHEMA,
    SIM_SKILL_PROPOSAL_RUN_SCHEMA,
    check_sim_requirements,
    handle_sim_canvas_agent_run,
    handle_sim_canvas_history_query,
    handle_sim_external_evidence_prepare,
    handle_sim_skill_proposal_run,
)


def register(ctx) -> None:
    """Register SIM tools."""
    ctx.register_tool(
        name="sim_canvas_agent_run",
        toolset="sim",
        schema=SIM_CANVAS_AGENT_RUN_SCHEMA,
        handler=handle_sim_canvas_agent_run,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_skill_proposal_run",
        toolset="sim",
        schema=SIM_SKILL_PROPOSAL_RUN_SCHEMA,
        handler=handle_sim_skill_proposal_run,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_canvas_history_query",
        toolset="sim",
        schema=SIM_CANVAS_HISTORY_QUERY_SCHEMA,
        handler=handle_sim_canvas_history_query,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_external_evidence_prepare",
        toolset="sim",
        schema=SIM_EXTERNAL_EVIDENCE_PREPARE_SCHEMA,
        handler=handle_sim_external_evidence_prepare,
        emoji="SIM",
    )
