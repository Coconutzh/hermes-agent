"""SIM integration plugin."""

from __future__ import annotations

from plugins.sim.tools import (
    SIM_CANVAS_AGENT_RUN_SCHEMA,
    check_sim_requirements,
    handle_sim_canvas_agent_run,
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
