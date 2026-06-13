"""Tests for the SIM-backed memory provider."""

from __future__ import annotations

import json
from typing import Any

from gateway.session_context import clear_session_vars, set_session_vars
from plugins.memory.sim import SimMemoryProvider


class _Response:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


def _configure_sim_env(monkeypatch) -> None:
    monkeypatch.setenv("SIM_INTERNAL_API_URL", "http://127.0.0.1:3000/")
    monkeypatch.setenv("SIM_SERVICE_TOKEN", "service-token")


def _install_urlopen_capture(monkeypatch, payload: dict[str, Any] | None = None):
    calls: list[dict[str, Any]] = []

    def _urlopen(request, timeout=0):
        calls.append(
            {
                "url": request.full_url,
                "timeout": timeout,
                "headers": {key.lower(): value for key, value in request.header_items()},
                "body": json.loads((request.data or b"{}").decode("utf-8")),
            }
        )
        return _Response(payload or {"success": True, "context": "SIM user memory:\n- prefers hooks"})

    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", _urlopen)
    return calls


def test_is_available_requires_sim_url_and_service_token(monkeypatch) -> None:
    monkeypatch.delenv("SIM_INTERNAL_API_URL", raising=False)
    monkeypatch.delenv("SIM_SERVICE_TOKEN", raising=False)
    provider = SimMemoryProvider()
    assert provider.is_available() is False

    _configure_sim_env(monkeypatch)
    assert provider.is_available() is True


def test_prefetch_uses_session_metadata_and_posts_service_token(monkeypatch) -> None:
    _configure_sim_env(monkeypatch)
    calls = _install_urlopen_capture(monkeypatch)
    provider = SimMemoryProvider()
    tokens = set_session_vars(
        session_metadata={
            "sim": {
                "userId": "user-from-session",
                "organizationId": "org-1",
                "workspaceId": "workspace-1",
                "traceId": "trace-1",
            }
        }
    )
    try:
        provider.initialize("session-1", platform="api_server", user_id="fallback-user")
        result = provider.prefetch("how does this user like hooks?", session_id="session-1")
    finally:
        clear_session_vars(tokens)

    assert result == "SIM user memory:\n- prefers hooks"
    assert calls[0]["url"] == "http://127.0.0.1:3000/api/internal/hermes/memory/run"
    assert calls[0]["headers"]["x-sim-service-token"] == "service-token"
    assert calls[0]["headers"]["x-hermes-tool"] == "sim_memory_provider"
    assert calls[0]["headers"]["x-trace-id"] == "trace-1"
    assert calls[0]["body"] == {
        "userId": "user-from-session",
        "organizationId": "org-1",
        "workspaceId": "workspace-1",
        "traceId": "trace-1",
        "hermesRunId": "session-1",
        "operation": "prefetch",
        "query": "how does this user like hooks?",
        "limit": 8,
    }


def test_sync_turn_posts_bounded_turn_for_sim_side_extraction(monkeypatch) -> None:
    _configure_sim_env(monkeypatch)
    calls = _install_urlopen_capture(monkeypatch, {"success": True, "created": 1})
    provider = SimMemoryProvider()
    tokens = set_session_vars(
        session_metadata={"sim": {"userId": "user-1", "organizationId": "org-1"}}
    )
    try:
        provider.initialize("session-1", platform="api_server")
        provider.sync_turn("以后先给我三版 hook", "好的", session_id="session-2")
    finally:
        clear_session_vars(tokens)

    assert calls[0]["body"] == {
        "userId": "user-1",
        "organizationId": "org-1",
        "hermesRunId": "session-1",
        "operation": "sync_turn",
        "sessionId": "session-2",
        "userContent": "以后先给我三版 hook",
        "assistantContent": "好的",
    }


def test_remember_tool_writes_explicit_user_memory(monkeypatch) -> None:
    _configure_sim_env(monkeypatch)
    calls = _install_urlopen_capture(monkeypatch, {"success": True, "created": 1})
    provider = SimMemoryProvider()
    tokens = set_session_vars(
        session_metadata={"sim": {"userId": "user-1", "organizationId": "org-1"}}
    )
    try:
        provider.initialize("session-1", platform="api_server")
        result = json.loads(
            provider.handle_tool_call(
                "sim_user_memory_remember",
                {
                    "content": "用户偏好先结论后风险。",
                    "category": "communication_style",
                    "evidenceRefs": ["chat:chat-1"],
                },
            )
        )
    finally:
        clear_session_vars(tokens)

    assert result["success"] is True
    assert calls[0]["body"] == {
        "userId": "user-1",
        "organizationId": "org-1",
        "hermesRunId": "session-1",
        "operation": "write",
        "content": "用户偏好先结论后风险。",
        "category": "communication_style",
        "evidenceRefs": ["chat:chat-1"],
    }


def test_missing_sim_scope_does_not_call_network(monkeypatch) -> None:
    _configure_sim_env(monkeypatch)
    calls = _install_urlopen_capture(monkeypatch)
    provider = SimMemoryProvider()

    provider.initialize("session-1", platform="api_server", user_id="user-without-org")

    assert provider.prefetch("anything") == ""
    result = json.loads(
        provider.handle_tool_call("sim_user_memory_search", {"query": "anything"})
    )
    assert "error" in result
    assert calls == []
