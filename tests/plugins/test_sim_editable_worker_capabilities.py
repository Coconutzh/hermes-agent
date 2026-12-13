"""Capability-boundary tests for editable-page workers."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

import model_tools
import plugins.sim.tools as sim_tools
from plugins.sim import register
from plugins.sim.editable_ppt_worker import (
    PAGE_ACTION_SCHEMA,
    PAGE_COMPLETE_SCHEMA,
    PAGE_FAIL_SCHEMA,
    PAGE_IMAGE_SCHEMA,
    PAGE_INSPECT_SCHEMA,
    PAGE_READ_SCHEMA,
    PAGE_WRITE_SCHEMA,
    WORKER_CONTEXT_KEY,
    WORKER_TOOLSET,
    handle_page_action,
    handle_page_image,
)
from toolsets import get_toolset_names, resolve_toolset
from tools.registry import registry
from tools.delegate_tool import _build_child_agent


WORKER_NAMES = {
    "sim_presentation_page_inspect",
    "sim_presentation_page_read",
    "sim_presentation_page_write",
    "sim_presentation_page_image",
    "sim_presentation_page_action",
    "sim_presentation_page_complete",
    "sim_presentation_page_fail",
}
RUNTIME_DIR = (
    Path(__file__).parents[2]
    / "plugins"
    / "sim"
    / "vendor"
    / "image-to-editable-ppt"
    / "cli"
    / "editppt"
    / "runtime"
)
sys.path.insert(0, str(RUNTIME_DIR))

import page_execution_state as execution  # noqa: E402


class _WorkerRegistryContext:
    def register_tool(self, **kwargs: Any) -> None:
        if kwargs["toolset"] == WORKER_TOOLSET:
            registry.register(**kwargs)


@pytest.fixture
def registered_worker_tools():
    existing = {name for name in WORKER_NAMES if registry.get_entry(name) is not None}
    register(_WorkerRegistryContext())
    model_tools._clear_tool_defs_cache()
    try:
        yield
    finally:
        for name in WORKER_NAMES - existing:
            registry.deregister(name)
        model_tools._clear_tool_defs_cache()


def _make_bound_context(tmp_path: Path) -> tuple[Path, dict[str, str], Any]:
    run_dir = tmp_path / "run"
    page_dir = run_dir / "pages" / "page_001"
    page_dir.mkdir(parents=True)
    (page_dir / "source.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (page_dir / "worker-prompt.md").write_text("Scoped worker", encoding="utf-8")
    (page_dir / "page_request.json").write_text(
        json.dumps(
            {
                "source_image": "source.png",
                "source_size_px": [1600, 900],
                "content_box": [0, 0, 1600, 900],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "page_jobs.json").write_text(
        json.dumps(
            {
                "run_status": "prepared",
                "max_concurrent_pages": 1,
                "pages": [
                    {
                        "page_id": "page_001",
                        "page_dir": "pages/page_001",
                        "page_request": "pages/page_001/page_request.json",
                        "status": "pending",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    raw_context = execution.claim_execution(
        run_dir, "page_001", page_dir / "worker-prompt.md"
    )
    execution.bind_execution(
        run_dir,
        raw_context["executionId"],
        raw_context["leaseId"],
        "child-1",
    )
    context = {
        key: raw_context[key]
        for key in (
            "executionId",
            "leaseId",
            "runDir",
            "pageId",
            "promptHash",
            "pageRequestHash",
        )
    }
    agent = SimpleNamespace(
        _trusted_runtime_context={WORKER_CONTEXT_KEY: context},
        _subagent_id="child-1",
    )
    return run_dir, context, agent


def test_real_registry_exposes_exact_worker_capability_only_when_explicit(
    registered_worker_tools,
) -> None:
    definitions = model_tools.get_tool_definitions(
        enabled_toolsets=[WORKER_TOOLSET],
        quiet_mode=True,
        skip_tool_search_assembly=True,
    )
    names = {definition["function"]["name"] for definition in definitions}
    assert names == WORKER_NAMES
    assert WORKER_TOOLSET not in get_toolset_names()
    assert WORKER_NAMES.isdisjoint(resolve_toolset("all"))
    assert WORKER_NAMES.isdisjoint(resolve_toolset("sim"))
    assert {
        "sim_presentation_editable_runtime",
        "delegate_task",
        "vision_analyze",
        "read_file",
        "write_file",
        "patch",
        "terminal",
        "execute_code",
    }.isdisjoint(names)


def test_real_child_constructor_receives_only_frozen_worker_capability(
    monkeypatch,
) -> None:
    parent = SimpleNamespace(
        enabled_toolsets=["sim", "file", "terminal", "vision"],
        _delegate_depth=0,
        model="test-model",
        provider="openai",
        base_url="https://example.test/v1",
        api_key="test-key",
        api_mode="chat_completions",
        _client_kwargs={},
        _active_children=[],
    )
    child = MagicMock()
    child._session_init_model_config = None
    callback_observation = {}

    def _created(created_child: Any) -> None:
        callback_observation["registered"] = created_child in parent._active_children
        callback_observation["context"] = created_child._trusted_runtime_context

    constructor = MagicMock(return_value=child)
    monkeypatch.setattr("run_agent.AIAgent", constructor)
    monkeypatch.setattr("tools.delegate_tool._load_config", lambda: {})
    monkeypatch.setattr(
        "tools.delegate_tool._resolve_child_credential_pool", lambda *_args: None
    )
    _build_child_agent(
        task_index=0,
        goal="Build the bound page",
        context=None,
        toolsets=[WORKER_TOOLSET],
        model=None,
        max_iterations=10,
        task_count=1,
        parent_agent=parent,
        role="leaf",
        internal_toolsets=[WORKER_TOOLSET],
        runtime_context={WORKER_CONTEXT_KEY: {"leaseId": "lease-1"}},
        child_created_callback=_created,
    )

    constructor_kwargs = constructor.call_args.kwargs
    assert constructor_kwargs["enabled_toolsets"] == [WORKER_TOOLSET]
    assert callback_observation["registered"] is False
    assert callback_observation["context"][WORKER_CONTEXT_KEY]["leaseId"] == "lease-1"
    with pytest.raises(TypeError):
        callback_observation["context"][WORKER_CONTEXT_KEY]["leaseId"] = "changed"


def test_worker_public_schemas_contain_no_execution_identity_or_paths() -> None:
    forbidden = {
        "runDir",
        "pageId",
        "executionId",
        "leaseId",
        "childTaskId",
        "taskId",
        "path",
        "imageUrl",
    }
    for schema in (
        PAGE_INSPECT_SCHEMA,
        PAGE_READ_SCHEMA,
        PAGE_WRITE_SCHEMA,
        PAGE_IMAGE_SCHEMA,
        PAGE_ACTION_SCHEMA,
        PAGE_COMPLETE_SCHEMA,
        PAGE_FAIL_SCHEMA,
    ):
        assert forbidden.isdisjoint(schema["parameters"]["properties"])


def test_real_tool_executor_routes_worker_inspect_with_trusted_context(
    registered_worker_tools, monkeypatch, tmp_path: Path
) -> None:
    run_dir, _context, agent = _make_bound_context(tmp_path)
    skill_root = Path(sim_tools.__file__).parent / "vendor" / "image-to-editable-ppt"
    monkeypatch.setenv("SIM_PPT_EDITABLE_SKILL_ROOT", str(skill_root))
    monkeypatch.setenv("SIM_PPT_EDITABLE_PYTHON", sys.executable)

    result = json.loads(
        model_tools.handle_function_call(
            function_name="sim_presentation_page_inspect",
            function_args={},
            task_id="child-1",
            enabled_tools=sorted(WORKER_NAMES),
            enabled_toolsets=[WORKER_TOOLSET],
            parent_agent=agent,
        )
    )

    assert result["success"] is True
    assert result["pageId"] == "page_001"
    assert result["sourceSize"] == [1600, 900]
    jobs = execution.load_jobs(run_dir)
    assert jobs["pages"][0]["status"] == "running"


def test_parent_runtime_rejects_nested_worker_operation(tmp_path: Path) -> None:
    run_dir, _context, agent = _make_bound_context(tmp_path)
    result = json.loads(
        sim_tools.handle_sim_presentation_editable_runtime(
            {"operation": "status", "runDir": "ignored"}, parent_agent=agent
        )
    )
    assert result == {
        "success": False,
        "error": "Page-scoped workers cannot invoke the parent editable-PPT runtime",
        "errorCode": "NESTED_PARENT_OPERATION",
        "retryable": False,
    }
    page = execution.load_jobs(run_dir)["pages"][0]
    assert page["status"] == "blocked"
    assert page["failure"]["code"] == "NESTED_PARENT_OPERATION"


def test_invalid_image_kind_persists_root_failure(tmp_path: Path) -> None:
    run_dir, _context, agent = _make_bound_context(tmp_path)

    result = json.loads(
        handle_page_image(
            {"imageKind": "worker-prompt", "question": "Inspect layout"},
            parent_agent=agent,
        )
    )

    assert result["success"] is False
    assert result["errorCode"] == "INVALID_PAGE_IMAGE_KIND"
    assert result["terminal"] is True
    page = execution.load_jobs(run_dir)["pages"][0]
    assert page["status"] == "blocked"
    assert page["failure"]["code"] == "INVALID_PAGE_IMAGE_KIND"


def test_missing_managed_image_backend_is_terminal_root_failure(
    monkeypatch, tmp_path: Path
) -> None:
    run_dir, _context, agent = _make_bound_context(tmp_path)
    agent.interrupt = MagicMock()
    run_editable_ppt_cli = sim_tools._run_editable_ppt_cli

    def _run(command, *, timeout):
        if command[:2] in (["image", "generate"], ["image", "edit"]):
            raise ValueError("SIM managed PPT image backend is not configured")
        return run_editable_ppt_cli(command, timeout=timeout)

    monkeypatch.setattr(sim_tools, "_run_editable_ppt_cli", _run)

    result = json.loads(
        handle_page_action(
            {
                "action": "image_generate",
                "prompt": "clean background",
                "outputName": "background.png",
            },
            parent_agent=agent,
        )
    )

    assert result["success"] is False
    assert result["errorCode"] == "IMAGE_BACKEND_UNAVAILABLE"
    assert result["terminal"] is True
    agent.interrupt.assert_called_once_with(
        "Editable page execution ended: IMAGE_BACKEND_UNAVAILABLE"
    )
    page = execution.load_jobs(run_dir)["pages"][0]
    assert page["status"] == "failed"
    assert page["failure"]["code"] == "IMAGE_BACKEND_UNAVAILABLE"


def test_page_image_maps_enum_to_real_image_and_rejects_scope_escape(
    monkeypatch, tmp_path: Path
) -> None:
    _run_dir, _context, agent = _make_bound_context(tmp_path)
    calls = []

    async def _vision(image_url: str, question: str) -> str:
        calls.append((image_url, question))
        return json.dumps({"success": True, "analysis": "source pixels"})

    monkeypatch.setattr("tools.vision_tools.vision_analyze_tool", _vision)
    monkeypatch.setattr(model_tools, "_run_async", lambda task: asyncio.run(task))
    valid = json.loads(
        handle_page_image(
            {"imageKind": "source", "question": "Inspect layout"},
            parent_agent=agent,
        )
    )
    assert valid["success"] is True
    assert Path(calls[0][0]).name == "source.png"

    page_request = tmp_path / "run" / "pages" / "page_001" / "page_request.json"
    page_request.write_text(
        json.dumps({"source_image": "../../../outside.png"}), encoding="utf-8"
    )
    (tmp_path / "outside.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    escaped = json.loads(
        handle_page_image(
            {"imageKind": "source", "question": "Inspect layout"},
            parent_agent=agent,
        )
    )
    assert escaped["success"] is False
    assert escaped["errorCode"] in {"CONTEXT_HASH_MISMATCH", "ARTIFACT_SCOPE_VIOLATION"}
    assert len(calls) == 1


def test_missing_image_edit_fields_can_be_corrected(monkeypatch, tmp_path: Path) -> None:
    run_dir, _context, agent = _make_bound_context(tmp_path)
    original = sim_tools._run_editable_ppt_cli
    edits = []

    def fake_image(command, *, timeout):
        if command[:2] == ["image", "edit"]:
            edits.append(command)
            return SimpleNamespace(returncode=0, stdout="{}", stderr="")
        return original(command, timeout=timeout)

    monkeypatch.setattr(sim_tools, "_run_editable_ppt_cli", fake_image)
    args = {"action": "image_edit", "prompt": "Separate product"}
    result = json.loads(handle_page_action(args, parent_agent=agent))
    assert result["retryable"] and not result.get("terminal")
    assert execution.load_jobs(run_dir)["pages"][0]["status"] == "running"
    assert not edits
    args["outputName"] = "sheet.png"
    assert json.loads(handle_page_action(args, parent_agent=agent))["success"]
    assert len(edits) == 1
    agent._sim_page_deadline = 0
    assert not json.loads(handle_page_action(args, parent_agent=agent))["success"]
    assert len(edits) == 1
