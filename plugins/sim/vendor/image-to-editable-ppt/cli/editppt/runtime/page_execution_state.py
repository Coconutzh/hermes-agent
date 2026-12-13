#!/usr/bin/env python3
"""Persistent page execution contexts and lease transitions."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from deck_run_state import (
    active_pages,
    find_page,
    load_jobs,
    max_concurrent_pages,
    now_iso,
    page_dir_for,
    page_jobs_lock,
    read_json,
    rel_to_run,
    resolve_inside,
    resolve_run_path,
    run_dir_from_target,
    save_jobs,
    set_run_status,
    sha256_file,
    update_jobs_run_status,
)


ERROR_CODES = frozenset(
    {
        "NESTED_PARENT_OPERATION",
        "INVALID_PAGE_IMAGE_KIND",
        "PAGE_IMAGE_NOT_READY",
        "WORKER_EXITED_WITHOUT_RESULT",
        "PAGE_VALIDATION_FAILED",
        "IMAGE_BACKEND_UNAVAILABLE",
        "LEASE_LOST",
        "CONTEXT_HASH_MISMATCH",
        "ARTIFACT_SCOPE_VIOLATION",
        "DELEGATION_DEPTH_LIMIT",
        "LEGACY_EXECUTION_CONTEXT_MISSING",
    }
)
INVARIANT_FAILURE_CODES = frozenset(
    {
        "NESTED_PARENT_OPERATION",
        "INVALID_PAGE_IMAGE_KIND",
        "CONTEXT_HASH_MISMATCH",
        "ARTIFACT_SCOPE_VIOLATION",
        "DELEGATION_DEPTH_LIMIT",
    }
)
TRANSIENT_FAILURE_CODES = frozenset(
    {"PAGE_IMAGE_NOT_READY", "IMAGE_BACKEND_UNAVAILABLE", "LEASE_LOST"}
)
ACTIVE_EXECUTION_STATES = frozenset(
    {"starting", "dispatched", "running", "recording"}
)
REQUIRED_OUTPUTS = {
    "page_manifest": "manifest.json",
    "imagegen_jobs": "imagegen-jobs.json",
    "page_pptx": "page.pptx",
    "preview": "preview.png",
    "contact_sheet": "split_assets_contact.png",
    "validation": "validation.json",
    "page_result": "page_result.json",
}
SCRIPT_DIR = Path(__file__).resolve().parent


class ExecutionStateError(RuntimeError):
    """Stable runtime error returned to the parent or page worker."""

    def __init__(self, code, detail, retryable=False):
        super().__init__(detail)
        self.code = str(code)
        self.detail = str(detail)
        self.retryable = bool(retryable)


def _safe_detail(run_dir, detail):
    text = str(detail or "").replace(str(Path(run_dir).resolve()), "<run>")
    return text[:2000]


def _transition(context, target, detail=None, at=None):
    current = context.get("state")
    timestamp = at or now_iso()
    if current != target:
        transition = {"from": current, "to": target, "at": timestamp}
        if detail:
            transition["detail"] = str(detail)[:500]
        context.setdefault("transitions", []).append(transition)
    context["state"] = target
    context["updatedAt"] = timestamp
    return timestamp


def _attempts(page):
    attempts = page.setdefault("attempt_history", [])
    if not isinstance(attempts, list):
        raise ExecutionStateError(
            "ARTIFACT_SCOPE_VIOLATION",
            f"{page.get('page_id')} attempt history is invalid",
        )
    return attempts


def _current_context(page):
    current_id = str(page.get("current_execution_id") or "")
    attempts = _attempts(page)
    if not current_id:
        return None
    for context in reversed(attempts):
        if isinstance(context, dict) and context.get("executionId") == current_id:
            return context
    raise ExecutionStateError(
        "LEASE_LOST",
        f"{page.get('page_id')} current execution is missing from attempt history",
    )


def _require_context(page, execution_id, lease_id, child_task_id=None):
    context = _current_context(page)
    if context is None:
        raise ExecutionStateError("LEASE_LOST", "Page has no active execution context")
    if context.get("executionId") != execution_id or context.get("leaseId") != lease_id:
        raise ExecutionStateError("LEASE_LOST", "Execution or lease no longer owns this page")
    expected_child = context.get("childTaskId")
    if child_task_id is not None and expected_child != child_task_id:
        raise ExecutionStateError("LEASE_LOST", "Child task does not own this execution")
    return context


def _resolve_prompt_file(run_dir, page, prompt_file):
    page_dir = page_dir_for(run_dir, page).resolve(strict=True)
    prompt_path = resolve_inside(page_dir, prompt_file)
    if not prompt_path.is_file():
        raise ExecutionStateError(
            "ARTIFACT_SCOPE_VIOLATION", "Worker prompt is missing from the page directory"
        )
    return prompt_path


def _page_request_file(run_dir, page):
    page_dir = page_dir_for(run_dir, page).resolve(strict=True)
    request_path = resolve_run_path(run_dir, page.get("page_request"))
    try:
        request_path.relative_to(page_dir)
    except ValueError as exc:
        raise ExecutionStateError(
            "ARTIFACT_SCOPE_VIOLATION", "page_request.json escaped the page directory"
        ) from exc
    if not request_path.is_file():
        raise ExecutionStateError(
            "ARTIFACT_SCOPE_VIOLATION", "page_request.json is missing"
        )
    return request_path


def _save(run_dir, jobs):
    update_jobs_run_status(jobs)
    save_jobs(run_dir, jobs)


def claim_execution(run_target, page_ref, prompt_file, local=False):
    run_dir = run_dir_from_target(run_target)
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        page = find_page(jobs, page_ref)
        if page.get("status") != "pending":
            raise ExecutionStateError(
                "LEASE_LOST",
                f"{page['page_id']} is not pending; current status is {page.get('status')}",
            )
        if len(active_pages(jobs)) >= max_concurrent_pages(jobs):
            raise ExecutionStateError(
                "LEASE_LOST", "No editable page execution slot is available", retryable=True
            )
        if local and len(jobs.get("pages", [])) != 1:
            raise ExecutionStateError(
                "ARTIFACT_SCOPE_VIOLATION",
                "Local editable page execution requires a one-page run",
            )

        prompt_path = _resolve_prompt_file(run_dir, page, prompt_file)
        request_path = _page_request_file(run_dir, page)
        attempts = _attempts(page)
        attempt_number = max(
            [int(item.get("attempt", 0)) for item in attempts if isinstance(item, dict)]
            or [0]
        ) + 1
        timestamp = now_iso()
        execution_id = str(uuid.uuid4())
        lease_id = str(uuid.uuid4())
        context = {
            "executionId": execution_id,
            "leaseId": lease_id,
            "childTaskId": None,
            "runDir": str(run_dir),
            "pageId": page["page_id"],
            "attempt": attempt_number,
            "promptFile": rel_to_run(run_dir, prompt_path),
            "promptHash": sha256_file(prompt_path),
            "pageRequestHash": sha256_file(request_path),
            "state": "starting",
            "executionMode": "local" if local else "worker",
            "createdAt": timestamp,
            "updatedAt": timestamp,
            "heartbeatAt": timestamp,
            "failure": None,
            "transitions": [
                {"from": "pending", "to": "starting", "at": timestamp}
            ],
        }
        attempts.append(context)
        page["current_execution_id"] = execution_id
        page["status"] = "starting"
        page["dispatch"] = None
        page["result"] = None
        _save(run_dir, jobs)
        return dict(context)


def bind_execution(run_target, execution_id, lease_id, child_task_id):
    run_dir = run_dir_from_target(run_target)
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        page = next(
            (
                item
                for item in jobs.get("pages", [])
                if item.get("current_execution_id") == execution_id
            ),
            None,
        )
        if page is None:
            raise ExecutionStateError("LEASE_LOST", "Execution is no longer current")
        context = _require_context(page, execution_id, lease_id)
        if context.get("state") != "starting":
            raise ExecutionStateError(
                "LEASE_LOST", f"Execution cannot bind from state {context.get('state')}"
            )
        if not str(child_task_id).strip():
            raise ExecutionStateError("LEASE_LOST", "Child task id is required for binding")
        context["childTaskId"] = str(child_task_id)
        timestamp = _transition(context, "dispatched")
        context["heartbeatAt"] = timestamp
        page["status"] = "dispatched"
        page["dispatch"] = {
            "execution_id": execution_id,
            "lease_id": lease_id,
            "child_task_id": str(child_task_id),
            "prompt_sha256": context["promptHash"],
            "page_request_sha256": context["pageRequestHash"],
            "dispatched_at": timestamp,
            "execution_mode": context["executionMode"],
        }
        _save(run_dir, jobs)
        return dict(context)


def heartbeat_execution(run_target, execution_id, lease_id, child_task_id):
    run_dir = run_dir_from_target(run_target)
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        page = next(
            (
                item
                for item in jobs.get("pages", [])
                if item.get("current_execution_id") == execution_id
            ),
            None,
        )
        if page is None:
            raise ExecutionStateError("LEASE_LOST", "Execution is no longer current")
        context = _require_context(page, execution_id, lease_id, child_task_id)
        if context.get("state") not in {"dispatched", "running"}:
            raise ExecutionStateError(
                "LEASE_LOST", f"Execution is not active; state is {context.get('state')}"
            )
        if not _hashes_match(run_dir, page, context):
            _fail_locked(
                run_dir,
                jobs,
                page,
                context,
                "CONTEXT_HASH_MISMATCH",
                "Worker prompt or page_request.json changed during execution",
            )
            raise ExecutionStateError(
                "CONTEXT_HASH_MISMATCH",
                "Worker prompt or page request changed during execution",
            )
        timestamp = now_iso()
        if context.get("state") == "dispatched":
            _transition(context, "running", at=timestamp)
            page["status"] = "running"
        context["heartbeatAt"] = timestamp
        context["updatedAt"] = timestamp
        _save(run_dir, jobs)
        return dict(context)


def get_execution(run_target, execution_id, lease_id=None):
    run_dir = run_dir_from_target(run_target)
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        for page in jobs.get("pages", []):
            for context in _attempts(page):
                if not isinstance(context, dict) or context.get("executionId") != execution_id:
                    continue
                if lease_id is not None and context.get("leaseId") != lease_id:
                    raise ExecutionStateError("LEASE_LOST", "Lease no longer owns execution")
                return dict(context)
    raise ExecutionStateError("LEASE_LOST", "Execution was not found")


def _hashes_match(run_dir, page, context):
    prompt_path = resolve_run_path(run_dir, context.get("promptFile"))
    request_path = _page_request_file(run_dir, page)
    return (
        prompt_path.is_file()
        and sha256_file(prompt_path) == context.get("promptHash")
        and sha256_file(request_path) == context.get("pageRequestHash")
    )


def _failure_count(page, code, excluding_execution_id):
    return sum(
        1
        for item in _attempts(page)
        if isinstance(item, dict)
        and item.get("executionId") != excluding_execution_id
        and isinstance(item.get("failure"), dict)
        and item["failure"].get("code") == code
    )


def _fail_locked(run_dir, jobs, page, context, code, detail):
    if context.get("state") not in ACTIVE_EXECUTION_STATES:
        raise ExecutionStateError(
            "LEASE_LOST", f"Execution cannot fail from state {context.get('state')}"
        )
    timestamp = _transition(context, "failed", detail=code)
    context["failure"] = {
        "code": code,
        "detail": _safe_detail(run_dir, detail),
        "at": timestamp,
    }
    context["leaseReleasedAt"] = timestamp
    prior_same = _failure_count(page, code, context.get("executionId"))
    blocked = code in INVARIANT_FAILURE_CODES or (
        code not in TRANSIENT_FAILURE_CODES and prior_same >= 1
    )
    context["blocked"] = blocked
    page["status"] = "blocked" if blocked else "failed"
    page["failure"] = dict(context["failure"])
    _save(run_dir, jobs)
    return {"context": dict(context), "blocked": blocked}


def fail_execution(run_target, execution_id, lease_id, child_task_id, code, detail):
    if code not in ERROR_CODES:
        raise ExecutionStateError(
            "ARTIFACT_SCOPE_VIOLATION", f"Unsupported structured failure code: {code}"
        )
    run_dir = run_dir_from_target(run_target)
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        page = next(
            (
                item
                for item in jobs.get("pages", [])
                if item.get("current_execution_id") == execution_id
            ),
            None,
        )
        if page is None:
            raise ExecutionStateError("LEASE_LOST", "Execution is no longer current")
        context = _require_context(page, execution_id, lease_id, child_task_id)
        return _fail_locked(run_dir, jobs, page, context, code, detail)


def abort_starting_execution(run_target, execution_id, lease_id, code, detail):
    """Fail a lease when child construction ended before an identity was bound."""
    if code not in ERROR_CODES:
        raise ExecutionStateError(
            "ARTIFACT_SCOPE_VIOLATION", f"Unsupported structured failure code: {code}"
        )
    run_dir = run_dir_from_target(run_target)
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        page = next(
            (
                item
                for item in jobs.get("pages", [])
                if item.get("current_execution_id") == execution_id
            ),
            None,
        )
        if page is None:
            raise ExecutionStateError("LEASE_LOST", "Execution is no longer current")
        context = _require_context(page, execution_id, lease_id)
        if context.get("state") != "starting" or context.get("childTaskId") is not None:
            raise ExecutionStateError(
                "LEASE_LOST", "Only an unbound starting execution can be aborted"
            )
        return _fail_locked(run_dir, jobs, page, context, code, detail)


def release_failed_execution(run_target, execution_id, lease_id, terminal_proof=False):
    if not terminal_proof:
        raise ExecutionStateError(
            "LEASE_LOST", "Failed execution release requires terminal worker proof"
        )
    run_dir = run_dir_from_target(run_target)
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        page = next(
            (
                item
                for item in jobs.get("pages", [])
                if item.get("current_execution_id") == execution_id
            ),
            None,
        )
        if page is None:
            raise ExecutionStateError("LEASE_LOST", "Execution is no longer current")
        context = _require_context(page, execution_id, lease_id)
        if context.get("state") != "failed":
            raise ExecutionStateError(
                "LEASE_LOST", f"Only failed executions can be released; got {context.get('state')}"
            )
        if page.get("status") == "blocked":
            return {"released": False, "blocked": True, "context": dict(context)}
        page["status"] = "pending"
        page["current_execution_id"] = None
        page["dispatch"] = None
        page["result"] = None
        page["retry_ready_at"] = now_iso()
        _save(run_dir, jobs)
        return {"released": True, "blocked": False, "context": dict(context)}


def _artifact_paths(run_dir, page):
    page_dir = page_dir_for(run_dir, page).resolve(strict=True)
    result_path = resolve_inside(page_dir, "page_result.json")
    if not result_path.is_file():
        raise ExecutionStateError("PAGE_VALIDATION_FAILED", "page_result.json is missing")
    try:
        result = read_json(result_path)
    except (OSError, json.JSONDecodeError) as exc:
        raise ExecutionStateError(
            "PAGE_VALIDATION_FAILED", "page_result.json is invalid"
        ) from exc
    if not isinstance(result, dict):
        raise ExecutionStateError(
            "PAGE_VALIDATION_FAILED", "page_result.json must contain an object"
        )
    paths = {}
    for key, default in REQUIRED_OUTPUTS.items():
        value = result.get(key) or default
        try:
            path = resolve_inside(page_dir, value)
        except ValueError as exc:
            raise ExecutionStateError(
                "ARTIFACT_SCOPE_VIOLATION", f"{key} escaped the page directory"
            ) from exc
        if not path.is_file():
            raise ExecutionStateError(
                "PAGE_VALIDATION_FAILED", f"Required page artifact is missing: {default}"
            )
        paths[key] = path
    return result, paths


def _validate_artifacts(run_dir, page):
    result, paths = _artifact_paths(run_dir, page)
    try:
        validation = read_json(paths["validation"])
    except (OSError, json.JSONDecodeError) as exc:
        raise ExecutionStateError(
            "PAGE_VALIDATION_FAILED", "validation.json is invalid"
        ) from exc
    if not isinstance(validation, dict) or validation.get("passed") is not True:
        raise ExecutionStateError(
            "PAGE_VALIDATION_FAILED",
            "validation.json does not contain top-level passed: true",
        )
    command = [
        sys.executable,
        str(SCRIPT_DIR / "validate_pptx.py"),
        str(paths["page_pptx"]),
        "--manifest",
        str(paths["page_manifest"]),
    ]
    completed = subprocess.run(command, text=True, capture_output=True, check=False)
    if completed.returncode != 0:
        raise ExecutionStateError(
            "PAGE_VALIDATION_FAILED",
            (completed.stdout + completed.stderr).strip()[:2000],
        )
    return paths


def _resume_hashes(run_dir, page, paths):
    """Bind a reusable result to the actual inputs used by the deck builder."""
    directory = page_dir_for(run_dir, page)
    images = read_json(paths["page_manifest"]).get("images", [])
    files = [directory / "source.png", _page_request_file(run_dir, page)]
    files.extend(resolve_inside(directory, item["path"]) for item in images)
    return {rel_to_run(run_dir, path): sha256_file(path) for path in files}


def reusable_result(run_dir, page):
    result = page.get("result") or {}
    if page.get("status") not in {"recorded", "accepted"} or not result.get("validation_passed"):
        return False
    try:
        _, paths = _artifact_paths(run_dir, page)
        return (
            result.get("hashes") == {key: sha256_file(path) for key, path in paths.items()}
            and result.get("inputs") == _resume_hashes(run_dir, page, paths)
        )
    except (OSError, ValueError, ExecutionStateError, KeyError, TypeError):
        return False


def complete_execution(run_target, execution_id, lease_id, child_task_id):
    run_dir = run_dir_from_target(run_target)
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        page = next(
            (
                item
                for item in jobs.get("pages", [])
                if item.get("current_execution_id") == execution_id
            ),
            None,
        )
        if page is None:
            raise ExecutionStateError("LEASE_LOST", "Execution is no longer current")
        context = _require_context(page, execution_id, lease_id, child_task_id)
        if context.get("state") not in {"dispatched", "running"}:
            raise ExecutionStateError(
                "LEASE_LOST", f"Execution cannot complete from {context.get('state')}"
            )
        if not _hashes_match(run_dir, page, context):
            _fail_locked(
                run_dir,
                jobs,
                page,
                context,
                "CONTEXT_HASH_MISMATCH",
                "Worker prompt or page_request.json changed during execution",
            )
            raise ExecutionStateError(
                "CONTEXT_HASH_MISMATCH",
                "Worker prompt or page request changed during execution",
            )
        _transition(context, "recording")
        page["status"] = "recording"
        _save(run_dir, jobs)

    try:
        paths = _validate_artifacts(run_dir, page)
        try:
            inputs = _resume_hashes(run_dir, page, paths)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ExecutionStateError("PAGE_VALIDATION_FAILED", "Invalid page input or image asset") from exc
    except ExecutionStateError as exc:
        with page_jobs_lock(run_dir):
            jobs = load_jobs(run_dir)
            page = next(
                item
                for item in jobs.get("pages", [])
                if item.get("current_execution_id") == execution_id
            )
            context = _require_context(page, execution_id, lease_id, child_task_id)
            if context.get("state") == "recording":
                _fail_locked(run_dir, jobs, page, context, exc.code, exc.detail)
        raise

    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        page = next(
            item
            for item in jobs.get("pages", [])
            if item.get("current_execution_id") == execution_id
        )
        context = _require_context(page, execution_id, lease_id, child_task_id)
        if context.get("state") != "recording":
            raise ExecutionStateError("LEASE_LOST", "Execution left recording state")
        if not _hashes_match(run_dir, page, context):
            _fail_locked(
                run_dir,
                jobs,
                page,
                context,
                "CONTEXT_HASH_MISMATCH",
                "Worker prompt or page_request.json changed while recording",
            )
            raise ExecutionStateError(
                "CONTEXT_HASH_MISMATCH", "Context changed while recording page result"
            )
        timestamp = _transition(context, "completed")
        context["leaseReleasedAt"] = timestamp
        hashes = {key: sha256_file(path) for key, path in paths.items()}
        page["result"] = {
            "execution_id": execution_id,
            "lease_id": lease_id,
            "child_task_id": child_task_id,
            "recorded_at": timestamp,
            "outputs": {key: rel_to_run(run_dir, path) for key, path in paths.items()},
            "hashes": hashes,
            "inputs": inputs,
            "validation_passed": True,
        }
        page["status"] = "recorded"
        page["failure"] = None
        _save(run_dir, jobs)
        all_recorded = jobs.get("run_status") == "pages_recorded"
    if all_recorded:
        set_run_status(run_dir, "pages_recorded", "all pages recorded")
    return {"context": dict(context), "result": dict(page["result"])}


def _parse_time(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def reconcile_executions(
    run_target, heartbeat_timeout_seconds=900, confirm_legacy_lost=False, now=None
):
    run_dir = run_dir_from_target(run_target)
    current_time = now or datetime.now(timezone.utc)
    reconciled = []
    with page_jobs_lock(run_dir):
        jobs = load_jobs(run_dir)
        for page in jobs.get("pages", []):
            if page.get("status") not in {"starting", "dispatched", "running", "recording"}:
                continue
            context = _current_context(page)
            if context is None:
                if not confirm_legacy_lost:
                    reconciled.append(
                        {
                            "pageId": page.get("page_id"),
                            "action": "migration_required",
                            "code": "LEGACY_EXECUTION_CONTEXT_MISSING",
                        }
                    )
                    continue
                page.setdefault("reconciliation_history", []).append(
                    {
                        "at": now_iso(),
                        "code": "LEGACY_EXECUTION_CONTEXT_MISSING",
                        "detail": "Legacy active page had no trusted execution context",
                    }
                )
                page["status"] = "pending"
                page["dispatch"] = None
                page["result"] = None
                page["failure"] = None
                reconciled.append(
                    {
                        "pageId": page.get("page_id"),
                        "action": "legacy_released",
                        "code": "LEGACY_EXECUTION_CONTEXT_MISSING",
                    }
                )
                continue
            heartbeat = _parse_time(context.get("heartbeatAt") or context.get("updatedAt"))
            if heartbeat is None:
                stale = True
            else:
                stale = (current_time - heartbeat).total_seconds() >= heartbeat_timeout_seconds
            if not stale:
                reconciled.append(
                    {"pageId": page.get("page_id"), "action": "kept_active"}
                )
                continue
            outcome = _fail_locked(
                run_dir,
                jobs,
                page,
                context,
                "WORKER_EXITED_WITHOUT_RESULT",
                "Worker heartbeat expired during startup reconciliation",
            )
            if not outcome["blocked"]:
                page["status"] = "pending"
                page["current_execution_id"] = None
                page["dispatch"] = None
                page["result"] = None
                page["retry_ready_at"] = now_iso()
            reconciled.append(
                {
                    "pageId": page.get("page_id"),
                    "action": "blocked" if outcome["blocked"] else "stale_released",
                    "code": "WORKER_EXITED_WITHOUT_RESULT",
                }
            )
        _save(run_dir, jobs)
    return {"runDir": str(run_dir), "reconciled": reconciled}


def _print(payload):
    print(json.dumps({"success": True, **payload}, ensure_ascii=False))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="Manage trusted page execution contexts.")
    sub = parser.add_subparsers(dest="operation", required=True)

    claim = sub.add_parser("claim")
    claim.add_argument("run")
    claim.add_argument("--page", required=True)
    claim.add_argument("--prompt-file", required=True)
    claim.add_argument("--local", action="store_true")

    for name in ("bind", "heartbeat", "complete", "fail"):
        command = sub.add_parser(name)
        command.add_argument("run")
        command.add_argument("--execution-id", required=True)
        command.add_argument("--lease-id", required=True)
        command.add_argument("--child-task-id", required=True)
        if name == "fail":
            command.add_argument("--code", choices=sorted(ERROR_CODES), required=True)
            command.add_argument("--detail", required=True)

    abort = sub.add_parser("abort")
    abort.add_argument("run")
    abort.add_argument("--execution-id", required=True)
    abort.add_argument("--lease-id", required=True)
    abort.add_argument("--code", choices=sorted(ERROR_CODES), required=True)
    abort.add_argument("--detail", required=True)

    inspect = sub.add_parser("inspect")
    inspect.add_argument("run")
    inspect.add_argument("--execution-id", required=True)
    inspect.add_argument("--lease-id")

    release = sub.add_parser("release")
    release.add_argument("run")
    release.add_argument("--execution-id", required=True)
    release.add_argument("--lease-id", required=True)
    release.add_argument("--terminal-proof", action="store_true")

    reconcile = sub.add_parser("reconcile")
    reconcile.add_argument("run")
    reconcile.add_argument("--heartbeat-timeout", type=int, default=900)
    reconcile.add_argument("--confirm-legacy-lost", action="store_true")
    return parser


def main():
    args = build_parser().parse_args()
    try:
        if args.operation == "claim":
            return _print(
                {
                    "context": claim_execution(
                        args.run, args.page, args.prompt_file, local=args.local
                    )
                }
            )
        if args.operation == "bind":
            return _print(
                {
                    "context": bind_execution(
                        args.run,
                        args.execution_id,
                        args.lease_id,
                        args.child_task_id,
                    )
                }
            )
        if args.operation == "heartbeat":
            return _print(
                {
                    "context": heartbeat_execution(
                        args.run,
                        args.execution_id,
                        args.lease_id,
                        args.child_task_id,
                    )
                }
            )
        if args.operation == "inspect":
            return _print(
                {
                    "context": get_execution(
                        args.run, args.execution_id, args.lease_id
                    )
                }
            )
        if args.operation == "complete":
            return _print(
                complete_execution(
                    args.run,
                    args.execution_id,
                    args.lease_id,
                    args.child_task_id,
                )
            )
        if args.operation == "fail":
            return _print(
                fail_execution(
                    args.run,
                    args.execution_id,
                    args.lease_id,
                    args.child_task_id,
                    args.code,
                    args.detail,
                )
            )
        if args.operation == "abort":
            return _print(
                abort_starting_execution(
                    args.run,
                    args.execution_id,
                    args.lease_id,
                    args.code,
                    args.detail,
                )
            )
        if args.operation == "release":
            return _print(
                release_failed_execution(
                    args.run,
                    args.execution_id,
                    args.lease_id,
                    terminal_proof=args.terminal_proof,
                )
            )
        if args.operation == "reconcile":
            return _print(
                reconcile_executions(
                    args.run,
                    heartbeat_timeout_seconds=args.heartbeat_timeout,
                    confirm_legacy_lost=args.confirm_legacy_lost,
                )
            )
        raise ExecutionStateError("ARTIFACT_SCOPE_VIOLATION", "Unknown operation")
    except ExecutionStateError as exc:
        print(
            json.dumps(
                {
                    "success": False,
                    "error": exc.detail,
                    "errorCode": exc.code,
                    "retryable": exc.retryable,
                },
                ensure_ascii=False,
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
