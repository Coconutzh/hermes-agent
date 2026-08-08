"""SIM integration plugin."""

from __future__ import annotations

from plugins.sim.tools import (
    SIM_CANVAS_APPLY_PENDING_SCHEMA,
    SIM_CANVAS_AGENT_RUN_SCHEMA,
    SIM_CANVAS_HISTORY_QUERY_SCHEMA,
    SIM_CANVAS_MEDIA_PREPARE_SCHEMA,
    SIM_CANVAS_PREVIEW_COMMIT_SCHEMA,
    SIM_CANVAS_PREVIEW_CREATE_SCHEMA,
    SIM_CANVAS_PREVIEW_DISCARD_SCHEMA,
    SIM_CANVAS_QUERY_SCHEMA,
    SIM_CANVAS_TASK_PROPOSE_SCHEMA,
    SIM_PRESENTATION_DECK_ASSEMBLE_SCHEMA,
    SIM_PRESENTATION_EDITABLE_RUNTIME_SCHEMA,
    SIM_PRESENTATION_EDITABLE_SOURCE_PREPARE_SCHEMA,
    SIM_EXTERNAL_EVIDENCE_PREPARE_SCHEMA,
    SIM_PRESENTATION_ARTIFACT_UPLOAD_SCHEMA,
    SIM_PRESENTATION_SLIDE_IMAGES_GENERATE_SCHEMA,
    SIM_SKILL_PROPOSAL_RUN_SCHEMA,
    check_sim_requirements,
    handle_sim_canvas_apply_pending,
    handle_sim_canvas_agent_run,
    handle_sim_canvas_history_query,
    handle_sim_canvas_media_prepare,
    handle_sim_canvas_preview_commit,
    handle_sim_canvas_preview_create,
    handle_sim_canvas_preview_discard,
    handle_sim_canvas_query,
    handle_sim_canvas_task_propose,
    handle_sim_external_evidence_prepare,
    handle_sim_presentation_assemble_deck,
    handle_sim_presentation_artifact_upload,
    handle_sim_presentation_editable_runtime,
    handle_sim_presentation_editable_source_prepare,
    handle_sim_presentation_generate_slide_images,
    handle_sim_skill_proposal_run,
)


def register(ctx) -> None:
    """Register SIM tools."""
    ctx.register_tool(
        name="sim_canvas_query",
        toolset="sim",
        schema=SIM_CANVAS_QUERY_SCHEMA,
        handler=handle_sim_canvas_query,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_canvas_task_propose",
        toolset="sim",
        schema=SIM_CANVAS_TASK_PROPOSE_SCHEMA,
        handler=handle_sim_canvas_task_propose,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_canvas_apply_pending",
        toolset="sim",
        schema=SIM_CANVAS_APPLY_PENDING_SCHEMA,
        handler=handle_sim_canvas_apply_pending,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_canvas_preview_create",
        toolset="sim",
        schema=SIM_CANVAS_PREVIEW_CREATE_SCHEMA,
        handler=handle_sim_canvas_preview_create,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_canvas_preview_commit",
        toolset="sim",
        schema=SIM_CANVAS_PREVIEW_COMMIT_SCHEMA,
        handler=handle_sim_canvas_preview_commit,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_canvas_preview_discard",
        toolset="sim",
        schema=SIM_CANVAS_PREVIEW_DISCARD_SCHEMA,
        handler=handle_sim_canvas_preview_discard,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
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
        name="sim_canvas_media_prepare",
        toolset="sim",
        schema=SIM_CANVAS_MEDIA_PREPARE_SCHEMA,
        handler=handle_sim_canvas_media_prepare,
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
    ctx.register_tool(
        name="sim_presentation_editable_source_prepare",
        toolset="sim",
        schema=SIM_PRESENTATION_EDITABLE_SOURCE_PREPARE_SCHEMA,
        handler=handle_sim_presentation_editable_source_prepare,
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_presentation_editable_runtime",
        toolset="sim",
        schema=SIM_PRESENTATION_EDITABLE_RUNTIME_SCHEMA,
        handler=handle_sim_presentation_editable_runtime,
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_presentation_generate_slide_images",
        toolset="sim",
        schema=SIM_PRESENTATION_SLIDE_IMAGES_GENERATE_SCHEMA,
        handler=handle_sim_presentation_generate_slide_images,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_presentation_assemble_deck",
        toolset="sim",
        schema=SIM_PRESENTATION_DECK_ASSEMBLE_SCHEMA,
        handler=handle_sim_presentation_assemble_deck,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
    ctx.register_tool(
        name="sim_presentation_artifact_upload",
        toolset="sim",
        schema=SIM_PRESENTATION_ARTIFACT_UPLOAD_SCHEMA,
        handler=handle_sim_presentation_artifact_upload,
        check_fn=check_sim_requirements,
        requires_env=["SIM_INTERNAL_API_URL", "SIM_SERVICE_TOKEN"],
        emoji="SIM",
    )
