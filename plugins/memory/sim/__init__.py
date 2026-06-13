"""SIM-backed memory provider.

This provider lets Hermes keep using the standard MemoryProvider lifecycle
while SIM owns durable storage, user/org scoping, filtering, and audit policy.
It never reads or writes the SIM database directly.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List

from agent.memory_provider import MemoryProvider
from tools.registry import tool_error

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 8

SEARCH_SCHEMA: Dict[str, Any] = {
    "name": "sim_user_memory_search",
    "description": (
        "Search SIM-backed long-term user memory. This returns durable user "
        "preferences, communication style, content interests, and workflow "
        "habits. It must not be used for current canvas task state."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What user preference or habit to recall."},
            "limit": {"type": "integer", "description": "Maximum memories to return, 1 to 20."},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
}

REMEMBER_SCHEMA: Dict[str, Any] = {
    "name": "sim_user_memory_remember",
    "description": (
        "Store a durable SIM user preference for future sessions. Only store "
        "stable user-level preferences or working habits. Never store secrets, "
        "canvas task state, webpage/canvas full text, or team production rules."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "content": {"type": "string", "description": "The durable user preference to store."},
            "category": {
                "type": "string",
                "enum": [
                    "preference",
                    "communication_style",
                    "content_interest",
                    "workflow_habit",
                    "tool_habit",
                    "correction",
                    "other",
                ],
                "description": "Memory category.",
                "default": "preference",
            },
            "evidenceRefs": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional short evidence references, not raw documents.",
            },
        },
        "required": ["content"],
        "additionalProperties": False,
    },
}


def _base_url() -> str:
    return (os.getenv("SIM_INTERNAL_API_URL") or "").rstrip("/")


def _service_token() -> str:
    return os.getenv("SIM_SERVICE_TOKEN") or ""


def _requirements_available() -> bool:
    return bool(_base_url() and _service_token())


def _json(data: Dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _error(message: str, **extra: Any) -> str:
    return _json({"success": False, "error": message, **extra})


def _session_sim_context() -> Dict[str, Any]:
    try:
        from gateway.session_context import get_session_metadata
    except Exception:
        return {}

    metadata = get_session_metadata({})
    sim_context = metadata.get("sim") if isinstance(metadata, dict) else None
    return sim_context if isinstance(sim_context, dict) else {}


def _string_value(*values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


class SimMemoryProvider(MemoryProvider):
    """SIM-owned memory backend for user preferences and habits."""

    def __init__(self) -> None:
        self._session_id = ""
        self._user_id = ""
        self._organization_id = ""
        self._workspace_id = ""
        self._trace_id = ""
        self._hermes_run_id = ""
        self._write_enabled = True
        self._active = False

    @property
    def name(self) -> str:
        return "sim"

    def is_available(self) -> bool:
        return _requirements_available()

    def initialize(self, session_id: str, **kwargs) -> None:
        sim_context = _session_sim_context()
        self._session_id = session_id
        self._user_id = _string_value(sim_context.get("userId"), kwargs.get("user_id"))
        self._organization_id = _string_value(sim_context.get("organizationId"))
        self._workspace_id = _string_value(sim_context.get("workspaceId"))
        self._trace_id = _string_value(sim_context.get("traceId"))
        self._hermes_run_id = _string_value(sim_context.get("hermesRunId"), session_id)
        agent_context = _string_value(kwargs.get("agent_context"))
        self._write_enabled = agent_context not in {"cron", "flush", "subagent"}
        self._active = _requirements_available() and bool(self._user_id and self._organization_id)

        if not self._active:
            logger.info(
                "SIM memory provider inactive: configured=%s user=%s organization=%s",
                _requirements_available(),
                bool(self._user_id),
                bool(self._organization_id),
            )

    def system_prompt_block(self) -> str:
        if not self._active:
            return ""
        return (
            "# SIM User Memory\n"
            "Active. Stores only durable user-level preferences, communication style, "
            "content interests, tool habits, and cross-project workflow habits. "
            "Do not store current canvas task state, secrets, raw webpage/canvas text, "
            "or team production rules here."
        )

    def _common_body(self) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "userId": self._user_id,
            "organizationId": self._organization_id,
        }
        if self._workspace_id:
            body["workspaceId"] = self._workspace_id
        if self._trace_id:
            body["traceId"] = self._trace_id
        if self._hermes_run_id:
            body["hermesRunId"] = self._hermes_run_id
        return body

    def _post(self, body: Dict[str, Any], *, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> Dict[str, Any]:
        if not _requirements_available():
            return {"success": False, "error": "SIM_INTERNAL_API_URL and SIM_SERVICE_TOKEN must be configured"}

        url = f"{_base_url()}/api/internal/hermes/memory/run"
        trace_id = body.get("traceId")
        headers = {
            "Content-Type": "application/json",
            "X-Sim-Service-Token": _service_token(),
            "X-Hermes-Tool": "sim_memory_provider",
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
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            if not raw:
                return {"success": False, "error": "SIM internal memory API returned an HTTP error", "status": exc.code}
        except urllib.error.URLError as exc:
            return {"success": False, "error": f"SIM internal memory API is unavailable: {exc.reason}"}
        except TimeoutError:
            return {"success": False, "error": "SIM internal memory API timed out"}

        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"success": False, "error": "SIM memory API returned non-object JSON"}
        except json.JSONDecodeError:
            return {"success": False, "error": "SIM memory API returned invalid JSON", "raw": raw[:500]}

    def _has_scope(self) -> bool:
        return self._active and bool(self._user_id and self._organization_id)

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        if not self._has_scope() or not query.strip():
            return ""
        body = {
            **self._common_body(),
            "operation": "prefetch",
            "query": query[:2000],
            "limit": 8,
        }
        response = self._post(body)
        if not response.get("success"):
            logger.debug("SIM memory prefetch failed: %s", response.get("error"))
            return ""
        context = response.get("context")
        return str(context).strip() if isinstance(context, str) and context.strip() else ""

    def sync_turn(
        self,
        user_content: str,
        assistant_content: str,
        *,
        session_id: str = "",
        messages: List[Dict[str, Any]] | None = None,
    ) -> None:
        if not self._has_scope() or not self._write_enabled or not user_content.strip():
            return
        body = {
            **self._common_body(),
            "operation": "sync_turn",
            "sessionId": session_id or self._session_id,
            "userContent": user_content[:12000],
            "assistantContent": assistant_content[:12000],
        }
        response = self._post(body)
        if not response.get("success"):
            logger.debug("SIM memory sync_turn failed: %s", response.get("error"))

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        return [SEARCH_SCHEMA, REMEMBER_SCHEMA]

    def handle_tool_call(self, tool_name: str, args: Dict[str, Any], **kwargs) -> str:
        if not self._has_scope():
            return tool_error("SIM user memory is unavailable for this session; missing SIM user or organization context.")

        if tool_name == "sim_user_memory_search":
            query = str(args.get("query") or "").strip()
            if not query:
                return tool_error("query is required")
            try:
                limit = max(1, min(20, int(args.get("limit", 8) or 8)))
            except Exception:
                limit = 8
            response = self._post({
                **self._common_body(),
                "operation": "prefetch",
                "query": query[:2000],
                "limit": limit,
            })
            return _json(response)

        if tool_name == "sim_user_memory_remember":
            if not self._write_enabled:
                return tool_error("SIM user memory writes are disabled for this agent context.")
            content = str(args.get("content") or "").strip()
            if not content:
                return tool_error("content is required")
            category = str(args.get("category") or "preference").strip() or "preference"
            evidence_refs = args.get("evidenceRefs")
            response = self._post({
                **self._common_body(),
                "operation": "write",
                "content": content[:1000],
                "category": category,
                "evidenceRefs": evidence_refs if isinstance(evidence_refs, list) else [],
            })
            return _json(response)

        return tool_error(f"Unknown SIM memory tool: {tool_name}")

    def on_memory_write(
        self,
        action: str,
        target: str,
        content: str,
        metadata: Dict[str, Any] | None = None,
    ) -> None:
        if action != "add" or not self._has_scope() or not self._write_enabled:
            return
        clean = (content or "").strip()
        if not clean:
            return
        response = self._post({
            **self._common_body(),
            "operation": "write",
            "content": clean[:1000],
            "category": "preference" if target == "user" else "other",
            "metadata": {
                "target": target,
                "writeOrigin": (metadata or {}).get("write_origin"),
                "toolName": (metadata or {}).get("tool_name"),
            },
        })
        if not response.get("success"):
            logger.debug("SIM memory on_memory_write failed: %s", response.get("error"))


def register(ctx) -> None:
    """Register SIM as a memory provider plugin."""
    ctx.register_memory_provider(SimMemoryProvider())
