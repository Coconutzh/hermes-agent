"""End-to-end fixtures for bounded editable-page scheduling."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from PIL import Image

import plugins.sim.tools as sim_tools
from plugins.sim.editable_ppt_worker import (
    WORKER_CONTEXT_KEY,
    handle_page_action,
    handle_page_complete,
    handle_page_write,
)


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


def _write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _make_run(tmp_path: Path, page_count: int, concurrency: int) -> Path:
    run_dir = tmp_path / f"run-{page_count}"
    pages = []
    for index in range(1, page_count + 1):
        page_id = f"page_{index:03d}"
        page_dir = run_dir / "pages" / page_id
        page_dir.mkdir(parents=True)
        Image.new("RGB", (1600, 900), "white").save(page_dir / "source.png")
        _write_json(
            page_dir / "page_request.json",
            {
                "page_id": page_id,
                "source_image": "source.png",
                "source_size_px": [1600, 900],
                "slide": {"width": 13.333, "height": 7.5},
                "content_box": {
                    "left": 0,
                    "top": 0,
                    "width": 13.333,
                    "height": 7.5,
                },
            },
        )
        pages.append(
            {
                "page_id": page_id,
                "page_dir": f"pages/{page_id}",
                "page_request": f"pages/{page_id}/page_request.json",
                "source": f"pages/{page_id}/source.png",
                "status": "pending",
                "dispatch": None,
                "result": None,
            }
        )
    _write_json(
        run_dir / "page_jobs.json",
        {
            "schema_version": 1,
            "run_status": "prepared",
            "max_concurrent_pages": concurrency,
            "pages": pages,
        },
    )
    return run_dir


def _manifest(page_id: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "page_id": page_id,
        "page_strategy": "native editable title and structural background",
        "slide": {"width": 13.333, "height": 7.5},
        "content_box": {"left": 0, "top": 0, "width": 13.333, "height": 7.5},
        "source": {"width_px": 1600, "height_px": 900},
        "text_inventory": [page_id],
        "visual_inventory": [
            {"id": "background", "description": "native structural background"}
        ],
        "background_strategy": {
            "mode": "native-structure",
            "source_consistency_contract": "white canvas and title placement preserved",
            "removed_foreground": "none",
            "comparison_note": "native canvas matches the fixture composition",
        },
        "quality_checks": {
            "font_size_calibrated": True,
            "visual_inventory_matched": True,
            "background_strategy_checked": True,
            "shape_corner_geometry_checked": True,
        },
        "text_boxes": [
            {
                "id": "title",
                "text": page_id,
                "box_px": [100, 100, 1000, 120],
                "font_size": 32,
                "color": "#111111",
            }
        ],
        "shapes": [
            {
                "id": "background",
                "type": "rect",
                "box_px": [0, 0, 1600, 900],
                "fill": "#FFFFFF",
                "z_index": 0,
            }
        ],
        "images": [],
        "asset_provenance": [],
    }


def _install_scripted_children(monkeypatch, active_samples: list[int]) -> None:
    skill_root = Path(sim_tools.__file__).parent / "vendor" / "image-to-editable-ppt"
    monkeypatch.setenv("SIM_PPT_EDITABLE_SKILL_ROOT", str(skill_root))
    monkeypatch.setenv("SIM_PPT_EDITABLE_PYTHON", sys.executable)

    def _build(prepared, context, *, parent_agent):
        child_task_id = f"child-{context['pageId']}"
        execution.bind_execution(
            context["runDir"],
            context["executionId"],
            context["leaseId"],
            child_task_id,
        )
        jobs = execution.load_jobs(context["runDir"])
        active_samples.append(len(execution.active_pages(jobs)))
        child = SimpleNamespace(
            _trusted_runtime_context={WORKER_CONTEXT_KEY: context},
            _subagent_id=child_task_id,
        )
        return child, {"childTaskId": child_task_id, "bound": "true"}

    def _run(*, goal, child, parent_agent, timeout_seconds):
        assert timeout_seconds == sim_tools.EDITABLE_PAGE_TIMEOUT_SECONDS
        time.sleep(0.05)
        context = child._trusted_runtime_context[WORKER_CONTEXT_KEY]
        page_id = context["pageId"]
        for artifact, content in (
            ("manifest", _manifest(page_id)),
            ("imagegen_jobs", {"jobs": []}),
        ):
            result = json.loads(
                handle_page_write(
                    {"artifact": artifact, "content": content}, parent_agent=child
                )
            )
            assert result["success"] is True, result
        for action in ("build", "contact_sheet", "validate"):
            result = json.loads(
                handle_page_action({"action": action}, parent_agent=child)
            )
            assert result["success"] is True, result
        result = json.loads(
            handle_page_write(
                {
                    "artifact": "page_result",
                    "content": {
                        "page_manifest": "manifest.json",
                        "imagegen_jobs": "imagegen-jobs.json",
                        "page_pptx": "page.pptx",
                        "preview": "preview.png",
                        "contact_sheet": "split_assets_contact.png",
                        "validation": "validation.json",
                        "page_result": "page_result.json",
                    },
                },
                parent_agent=child,
            )
        )
        assert result["success"] is True, result
        completed = json.loads(handle_page_complete({}, parent_agent=child))
        assert completed["success"] is True, completed
        return {
            "task_index": 0,
            "status": "completed",
            "summary": f"{page_id} completed through scoped tools",
        }

    monkeypatch.setattr(sim_tools, "_build_editable_page_child", _build)
    monkeypatch.setattr("tools.delegate_tool.run_trusted_internal_child", _run)


def _run_all_pages(run_dir: Path, page_count: int, parent_agent: Any) -> list[str]:
    execution_ids = []
    while True:
        jobs = execution.load_jobs(run_dir)
        if all(page["status"] == "recorded" for page in jobs["pages"]):
            break
        result = sim_tools._start_editable_pages(
            {
                "operation": "start_pages",
                "runDir": str(run_dir),
                "count": page_count,
            },
            parent_agent=parent_agent,
            timeout=300,
        )
        assert result["success"] is True, result
        batch_ids = [item["executionId"] for item in result["scheduled"]]
        assert batch_ids
        execution_ids.extend(batch_ids)
        joined = sim_tools._join_editable_pages(
            {
                "operation": "join",
                "runDir": str(run_dir),
                "executionIds": batch_ids,
                "waitSeconds": 60,
            }
        )
        assert joined["terminal"] is True, joined
        assert {item["state"] for item in joined["executions"]} == {"completed"}, joined
    return execution_ids


def test_single_page_fixture_completes_through_scoped_worker_tools(
    monkeypatch, tmp_path: Path
) -> None:
    run_dir = _make_run(tmp_path, page_count=1, concurrency=1)
    active_samples: list[int] = []
    _install_scripted_children(monkeypatch, active_samples)

    execution_ids = _run_all_pages(run_dir, 1, SimpleNamespace())

    assert len(execution_ids) == 1
    assert active_samples == [1]
    page = execution.load_jobs(run_dir)["pages"][0]
    assert page["status"] == "recorded"
    assert page["result"]["validation_passed"] is True
    assert (run_dir / "pages" / "page_001" / "page.pptx").is_file()


def test_eight_page_fixture_honors_persisted_concurrency_and_completes(
    monkeypatch, tmp_path: Path
) -> None:
    run_dir = _make_run(tmp_path, page_count=8, concurrency=3)
    active_samples: list[int] = []
    _install_scripted_children(monkeypatch, active_samples)

    execution_ids = _run_all_pages(run_dir, 8, SimpleNamespace())

    assert len(execution_ids) == 8
    assert max(active_samples) <= 3
    jobs = execution.load_jobs(run_dir)
    assert {page["status"] for page in jobs["pages"]} == {"recorded"}
    assert all(len(page["attempt_history"]) == 1 for page in jobs["pages"])


def test_submit_failure_closes_and_unregisters_bound_child(
    monkeypatch, tmp_path: Path
) -> None:
    run_dir = _make_run(tmp_path, page_count=1, concurrency=1)
    skill_root = Path(sim_tools.__file__).parent / "vendor" / "image-to-editable-ppt"
    monkeypatch.setenv("SIM_PPT_EDITABLE_SKILL_ROOT", str(skill_root))
    monkeypatch.setenv("SIM_PPT_EDITABLE_PYTHON", sys.executable)
    parent = SimpleNamespace(_active_children=[])
    child = SimpleNamespace(close=MagicMock())

    def _build(prepared, context, *, parent_agent):
        execution.bind_execution(
            context["runDir"],
            context["executionId"],
            context["leaseId"],
            "child-submit-failure",
        )
        child._subagent_id = "child-submit-failure"
        parent_agent._active_children.append(child)
        return child, {"childTaskId": "child-submit-failure", "bound": "true"}

    monkeypatch.setattr(sim_tools, "_build_editable_page_child", _build)
    monkeypatch.setattr(
        sim_tools,
        "_EDITABLE_PAGE_EXECUTOR",
        SimpleNamespace(submit=MagicMock(side_effect=RuntimeError("executor stopped"))),
    )

    result = sim_tools._start_editable_pages(
        {"operation": "start_pages", "runDir": str(run_dir), "count": 1},
        parent_agent=parent,
        timeout=300,
    )

    assert result["success"] is False
    assert result["rejected"][0]["errorCode"] == "WORKER_EXITED_WITHOUT_RESULT"
    assert parent._active_children == []
    child.close.assert_called_once_with()
    page = execution.load_jobs(run_dir)["pages"][0]
    assert page["status"] == "pending"
    assert page["attempt_history"][-1]["failure"]["code"] == (
        "WORKER_EXITED_WITHOUT_RESULT"
    )


def test_resume_only_missing_or_corrupt_pages(monkeypatch, tmp_path: Path) -> None:
    from prepare_deck_run import resume_pages

    run_dir = _make_run(tmp_path, page_count=2, concurrency=2).rename(tmp_path / "sim-resume-test")
    _write_json(run_dir / "deck_manifest.json", {"page_count": 2})
    _install_scripted_children(monkeypatch, [])
    batch = sim_tools._start_editable_pages(
        {"runDir": str(run_dir), "pageIds": ["page_002"]},
        parent_agent=SimpleNamespace(), timeout=300,
    )
    assert batch["success"]
    jobs = execution.load_jobs(run_dir)
    assert jobs["pages"][1]["status"] == "recorded"
    jobs["pages"][0]["status"] = "blocked"
    execution.save_jobs(run_dir, jobs)
    resume_pages(run_dir)
    assert len(_run_all_pages(run_dir, 2, SimpleNamespace())) == 1
    assert execution.load_jobs(run_dir)["pages"][1]["result"] == jobs["pages"][1]["result"]
    resume_pages(run_dir)
    assert _run_all_pages(run_dir, 2, SimpleNamespace()) == []
    (run_dir / "pages/page_002/page.pptx").write_bytes(b"corrupt")
    resume_pages(run_dir)
    assert sim_tools._pending_editable_pages({"runDir": str(run_dir)})[1] == ["page_002"]


def test_implicit_header_fill_below_low_index_text() -> None:
    from build_pptx_from_manifest import normalize_manifest, slide_xml

    manifest = _manifest("page_001")
    manifest["text_boxes"][0]["z_index"] = 41
    shape = manifest["shapes"][0]
    shape.pop("z_index", None)
    shape["fill"] = "#D6E8F7"
    xml = slide_xml(normalize_manifest(manifest))
    assert xml.index("D6E8F7") < xml.index("page_001")
    shape["z_index"] = 50
    xml = slide_xml(normalize_manifest(manifest))
    assert xml.index("D6E8F7") > xml.index("page_001")


def test_sim_retries_scoped_by_source_and_render_settings(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sim_tools, "_sim_editable_presentation_cache_dir", lambda: tmp_path)
    source = tmp_path / "original.pptx"
    marker = tmp_path / ".sim-source"
    source.write_bytes(b"first")
    marker.write_text("a" * 64)
    paths = [str(source)]
    cache = sim_tools._editable_resume_dir({}, paths)
    assert cache and cache == sim_tools._editable_resume_dir({}, paths)
    assert cache != sim_tools._editable_resume_dir({"dpi": 240}, paths)
    marker.write_text("b" * 64)
    assert cache != sim_tools._editable_resume_dir({}, paths)
    marker.write_text("a" * 64)
    source.write_bytes(b"changed")
    assert cache != sim_tools._editable_resume_dir({}, paths)


def test_editable_title_keeps_format_when_all_runs_are_replaced() -> None:
    from xml.etree import ElementTree as ET

    from build_pptx_from_manifest import text_box_xml

    item = {
        "font": "PingFang SC", "font_size": 60, "bold": True, "color": "#E8E8EC",
        "paragraphs": [
            "从容于腕间",
            {"runs": [
                {"text": "A", "color": "#112233", "italic": True},
                {"text": "2", "font_size": 20, "bold": False, "baseline": 30000},
            ]},
            {"runs": []},
        ],
    }
    xml = text_box_xml(1, item)
    root = ET.fromstring(f'<root xmlns:a="a" xmlns:p="p">{xml}</root>')
    title, mixed, empty = root.findall(".//{a}p")
    for paragraph in (title, empty):
        for run in paragraph.findall("{a}r"):
            paragraph.remove(run)
        for tag in ("{a}pPr/{a}defRPr", "{a}endParaRPr"):
            props = paragraph.find(tag)
            assert props.get("sz") == "6000" and props.get("b") == "1"
            assert props.find("{a}solidFill/{a}srgbClr").get("val") == "E8E8EC"
            assert props.find("{a}ea").get("typeface") == "PingFang SC"
    assert mixed.find("{a}pPr/{a}defRPr").get("i") == "1"
    assert mixed.find("{a}pPr/{a}defRPr/{a}solidFill/{a}srgbClr").get("val") == "112233"
    assert mixed.findall("{a}r/{a}rPr")[1].get("baseline") == "30000"
    end = mixed.find("{a}endParaRPr")
    assert end.get("sz") == "2000" and end.get("b") == "0" and end.get("baseline") is None
