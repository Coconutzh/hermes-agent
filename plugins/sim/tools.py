"""Agent-facing SIM integration tools."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict


SIM_CANVAS_AGENT_RUN_SCHEMA: Dict[str, Any] = {
    "name": "sim_canvas_agent_run",
    "description": (
        "Call SIM's internal Local Canvas Agent Runtime through a controlled "
        "server-side API. Use this when the user asks about a SIM canvas or "
        "wants canvas-aware work. Use read_only for inspection, propose for "
        "drafting changes, and apply_after_confirm only when the user has "
        "confirmed a SIM pendingActionId returned by a prior proposal."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "userId": {
                "type": "string",
                "description": "Optional for local testing; production calls use server-side SIM metadata.",
            },
            "organizationId": {
                "type": "string",
                "description": "Optional SIM organization id for audit context.",
            },
            "workspaceId": {
                "type": "string",
                "description": "Optional for local testing; production calls use server-side SIM metadata.",
            },
            "workflowId": {
                "type": "string",
                "description": "Optional for local testing; production calls use server-side SIM metadata.",
            },
            "chatId": {
                "type": "string",
                "description": "Optional SIM copilot chat id.",
            },
            "message": {
                "type": "string",
                "description": "User request to evaluate against the SIM canvas.",
            },
            "selectedNodeIds": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Canvas node ids currently selected in SIM.",
            },
            "mode": {
                "type": "string",
                "enum": ["read_only", "propose", "apply_after_confirm"],
                "description": "Canvas execution mode. apply_after_confirm requires a SIM pendingActionId from a prior proposal.",
                "default": "read_only",
            },
            "confirmationMode": {
                "type": "string",
                "enum": ["auto", "manual"],
                "description": "SIM confirmation behavior. Use manual for potentially mutating flows.",
                "default": "manual",
            },
            "pendingActionId": {
                "type": "string",
                "description": (
                    "SIM pending action id returned by a prior proposal. "
                    "Required for apply_after_confirm; never invent this value."
                ),
            },
            "traceId": {
                "type": "string",
                "description": "Optional distributed trace id to pass through to SIM.",
            },
            "hermesRunId": {
                "type": "string",
                "description": "Optional Hermes run/session id for SIM audit correlation.",
            },
            "metadata": {
                "type": "object",
                "description": "Optional structured audit metadata.",
                "additionalProperties": True,
            },
        },
        "required": ["message"],
        "additionalProperties": False,
    },
}


def check_sim_requirements() -> bool:
    return bool(os.getenv("SIM_INTERNAL_API_URL") and os.getenv("SIM_SERVICE_TOKEN"))


def _json(data: Dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _base_url() -> str:
    return (os.getenv("SIM_INTERNAL_API_URL") or "").rstrip("/")


def _service_token() -> str:
    return os.getenv("SIM_SERVICE_TOKEN") or ""


def _error(message: str, **extra: Any) -> str:
    return _json({"success": False, "error": message, **extra})


def _sim_context() -> Dict[str, Any]:
    try:
        from gateway.session_context import get_session_metadata
    except Exception:
        return {}

    metadata = get_session_metadata({})
    sim_context = metadata.get("sim") if isinstance(metadata, dict) else None
    return sim_context if isinstance(sim_context, dict) else {}


def _context_string(context: Dict[str, Any], key: str, args: Dict[str, Any]) -> str:
    value = context.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    fallback = args.get(key)
    if isinstance(fallback, str) and fallback.strip():
        return fallback.strip()
    return ""


def _build_body(args: Dict[str, Any]) -> Dict[str, Any]:
    context = _sim_context()
    body: Dict[str, Any] = {
        "userId": _context_string(context, "userId", args),
        "workspaceId": _context_string(context, "workspaceId", args),
        "workflowId": _context_string(context, "workflowId", args),
        "message": str(args.get("message") or ""),
        "mode": str(args.get("mode") or "read_only"),
        "confirmationMode": str(args.get("confirmationMode") or "manual"),
    }

    for key in ("organizationId", "chatId", "traceId", "hermesRunId"):
        value = context.get(key) if isinstance(context.get(key), str) else args.get(key)
        if isinstance(value, str) and value.strip():
            body[key] = value.strip()

    pending_action_id = args.get("pendingActionId")
    if isinstance(pending_action_id, str) and pending_action_id.strip():
        body["pendingActionId"] = pending_action_id.strip()

    selected = args.get("selectedNodeIds")
    if not isinstance(selected, list):
        selected = context.get("selectedNodeIds")
    if isinstance(selected, list):
        body["selectedNodeIds"] = [str(item) for item in selected if str(item)]

    metadata = args.get("metadata")
    if isinstance(metadata, dict):
        body["metadata"] = metadata

    return body


def handle_sim_canvas_agent_run(args: Dict[str, Any], **_kw: Any) -> str:
    if not check_sim_requirements():
        return _error("SIM_INTERNAL_API_URL and SIM_SERVICE_TOKEN must be configured")

    body = _build_body(args)
    missing = [key for key in ("userId", "workspaceId", "workflowId") if not body.get(key)]
    if missing:
        return _error(
            "SIM request context is missing required fields",
            missing=missing,
            errorCode="SIM_CONTEXT_MISSING",
        )

    url = f"{_base_url()}/api/internal/hermes/canvas-agent/run"
    trace_id = body.get("traceId")
    headers = {
        "Content-Type": "application/json",
        "X-Sim-Service-Token": _service_token(),
        "X-Hermes-Tool": "sim_canvas_agent_run",
    }
    if isinstance(trace_id, str) and trace_id:
        headers["X-Trace-Id"] = trace_id

    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        payload = exc.read().decode("utf-8", errors="replace")
        if payload:
            return payload
        return _error("SIM canvas agent API returned an HTTP error", status=exc.code)
    except urllib.error.URLError as exc:
        return _error(f"SIM canvas agent API is unavailable: {exc.reason}")
    except TimeoutError:
        return _error("SIM canvas agent API timed out")
