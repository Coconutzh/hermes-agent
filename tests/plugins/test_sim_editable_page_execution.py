"""Tests for persistent editable-page execution leases."""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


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


def _make_run(tmp_path: Path, page_count: int = 1, concurrency: int = 2) -> Path:
    run_dir = tmp_path / "run"
    pages = []
    for index in range(1, page_count + 1):
        page_id = f"page_{index:03d}"
        page_dir = run_dir / "pages" / page_id
        page_dir.mkdir(parents=True)
        _write_json(page_dir / "page_request.json", {"source_image": "source.png"})
        (page_dir / "worker-prompt.md").write_text(
            "Use only page-scoped tools.", encoding="utf-8"
        )
        (page_dir / "source.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        pages.append(
            {
                "page_id": page_id,
                "page_dir": f"pages/{page_id}",
                "page_request": f"pages/{page_id}/page_request.json",
                "status": "pending",
                "dispatch": None,
                "result": None,
            }
        )
    _write_json(
        run_dir / "page_jobs.json",
        {
            "run_status": "prepared",
            "max_concurrent_pages": concurrency,
            "pages": pages,
        },
    )
    return run_dir


def _claim(run_dir: Path, page_id: str = "page_001") -> dict:
    return execution.claim_execution(
        run_dir,
        page_id,
        run_dir / "pages" / page_id / "worker-prompt.md",
    )


def test_claim_is_atomic_for_same_page(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_claim, run_dir) for _ in range(2)]

    successes = [future.result() for future in futures if future.exception() is None]
    failures = [future.exception() for future in futures if future.exception() is not None]
    assert len(successes) == 1
    assert len(failures) == 1
    assert isinstance(failures[0], execution.ExecutionStateError)
    assert failures[0].code == "LEASE_LOST"
    jobs = execution.load_jobs(run_dir)
    assert jobs["pages"][0]["status"] == "starting"
    assert len(jobs["pages"][0]["attempt_history"]) == 1


def test_claim_enforces_persisted_concurrency_limit(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path, page_count=3, concurrency=2)
    _claim(run_dir, "page_001")
    _claim(run_dir, "page_002")

    with pytest.raises(execution.ExecutionStateError) as captured:
        _claim(run_dir, "page_003")

    assert captured.value.code == "LEASE_LOST"
    assert captured.value.retryable is True


def test_bound_failure_releases_only_with_terminal_proof(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path)
    context = _claim(run_dir)
    execution.bind_execution(
        run_dir, context["executionId"], context["leaseId"], "child-1"
    )
    failed = execution.fail_execution(
        run_dir,
        context["executionId"],
        context["leaseId"],
        "child-1",
        "WORKER_EXITED_WITHOUT_RESULT",
        "child returned before completing",
    )
    assert failed["blocked"] is False

    with pytest.raises(execution.ExecutionStateError):
        execution.release_failed_execution(
            run_dir, context["executionId"], context["leaseId"]
        )

    released = execution.release_failed_execution(
        run_dir,
        context["executionId"],
        context["leaseId"],
        terminal_proof=True,
    )
    assert released["released"] is True
    assert execution.load_jobs(run_dir)["pages"][0]["status"] == "pending"


def test_child_creation_abort_releases_unbound_starting_lease(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path)
    context = _claim(run_dir)
    failed = execution.abort_starting_execution(
        run_dir,
        context["executionId"],
        context["leaseId"],
        "WORKER_EXITED_WITHOUT_RESULT",
        "child construction failed",
    )
    assert failed["context"]["childTaskId"] is None
    assert failed["blocked"] is False
    execution.release_failed_execution(
        run_dir,
        context["executionId"],
        context["leaseId"],
        terminal_proof=True,
    )
    assert execution.load_jobs(run_dir)["pages"][0]["status"] == "pending"


def test_same_deterministic_failure_twice_blocks_page(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path)
    first = _claim(run_dir)
    execution.bind_execution(run_dir, first["executionId"], first["leaseId"], "child-1")
    execution.fail_execution(
        run_dir,
        first["executionId"],
        first["leaseId"],
        "child-1",
        "WORKER_EXITED_WITHOUT_RESULT",
        "first terminal exit",
    )
    execution.release_failed_execution(
        run_dir, first["executionId"], first["leaseId"], terminal_proof=True
    )

    second = _claim(run_dir)
    execution.bind_execution(
        run_dir, second["executionId"], second["leaseId"], "child-2"
    )
    failed = execution.fail_execution(
        run_dir,
        second["executionId"],
        second["leaseId"],
        "child-2",
        "WORKER_EXITED_WITHOUT_RESULT",
        "second terminal exit",
    )
    assert failed["blocked"] is True
    assert failed["context"]["blocked"] is True
    assert execution.load_jobs(run_dir)["pages"][0]["status"] == "blocked"


def test_context_hash_change_blocks_completion(tmp_path: Path) -> None:
    run_dir = _make_run(tmp_path)
    context = _claim(run_dir)
    execution.bind_execution(
        run_dir, context["executionId"], context["leaseId"], "child-1"
    )
    (run_dir / "pages" / "page_001" / "worker-prompt.md").write_text(
        "tampered", encoding="utf-8"
    )

    with pytest.raises(execution.ExecutionStateError) as captured:
        execution.complete_execution(
            run_dir, context["executionId"], context["leaseId"], "child-1"
        )

    assert captured.value.code == "CONTEXT_HASH_MISMATCH"
    jobs = execution.load_jobs(run_dir)
    assert jobs["pages"][0]["status"] == "blocked"
    assert jobs["pages"][0]["failure"]["code"] == "CONTEXT_HASH_MISMATCH"


def test_reconcile_preserves_fresh_context_and_requires_legacy_confirmation(
    tmp_path: Path,
) -> None:
    run_dir = _make_run(tmp_path, page_count=2)
    _claim(run_dir, "page_001")
    jobs = execution.load_jobs(run_dir)
    jobs["pages"][1]["status"] = "dispatched"
    jobs["pages"][1]["dispatch"] = {"agent_id": "legacy-child"}
    execution.save_jobs(run_dir, jobs)

    reconciled = execution.reconcile_executions(run_dir, heartbeat_timeout_seconds=900)
    actions = {item["pageId"]: item["action"] for item in reconciled["reconciled"]}
    assert actions == {
        "page_001": "kept_active",
        "page_002": "migration_required",
    }

    execution.reconcile_executions(
        run_dir, heartbeat_timeout_seconds=900, confirm_legacy_lost=True
    )
    jobs = execution.load_jobs(run_dir)
    assert jobs["pages"][0]["status"] == "starting"
    assert jobs["pages"][1]["status"] == "pending"
    assert jobs["pages"][1]["reconciliation_history"][0]["code"] == (
        "LEGACY_EXECUTION_CONTEXT_MISSING"
    )
