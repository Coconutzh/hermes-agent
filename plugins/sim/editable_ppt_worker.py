"""Page-scoped tools for trusted editable presentation workers."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any


WORKER_TOOLSET = "sim-editable-page-worker"
WORKER_CONTEXT_KEY = "simEditablePage"
PAGE_IMAGE_KINDS = ("source", "text_hints", "preview", "contact_sheet")
WORKER_FAILURE_CODES = (
    "PAGE_VALIDATION_FAILED",
    "IMAGE_BACKEND_UNAVAILABLE",
    "WORKER_EXITED_WITHOUT_RESULT",
)
PERSISTED_TOOL_FAILURE_CODES = frozenset(
    {
        "NESTED_PARENT_OPERATION",
        "INVALID_PAGE_IMAGE_KIND",
        "IMAGE_BACKEND_UNAVAILABLE",
        "CONTEXT_HASH_MISMATCH",
        "ARTIFACT_SCOPE_VIOLATION",
    }
)
JSON_ARTIFACTS = {
    "manifest": "manifest.json",
    "imagegen_jobs": "imagegen-jobs.json",
    "validation": "validation.json",
    "page_result": "page_result.json",
}
READ_RESOURCES = {
    "page_request": "page_request.json",
    "text_hints": "text_hints.json",
    "manifest": "manifest.json",
    "imagegen_jobs": "imagegen-jobs.json",
    "validation": "validation.json",
    "page_result": "page_result.json",
}
REFERENCE_RESOURCES = {
    "decision_tree": "page-decision-tree.md",
    "manifest_schema": "manifest-schema.md",
    "cli_helper": "cli-helper.md",
}


PAGE_INSPECT_SCHEMA = {
    "name": "sim_presentation_page_inspect",
    "description": "Inspect the runtime-bound editable page and refresh its lease heartbeat.",
    "parameters": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
}

PAGE_READ_SCHEMA = {
    "name": "sim_presentation_page_read",
    "description": "Read an allowlisted page JSON artifact or editable-PPT reference document.",
    "parameters": {
        "type": "object",
        "properties": {
            "resource": {
                "type": "string",
                "enum": sorted([*READ_RESOURCES, *REFERENCE_RESOURCES]),
            }
        },
        "required": ["resource"],
        "additionalProperties": False,
    },
}

PAGE_WRITE_SCHEMA = {
    "name": "sim_presentation_page_write",
    "description": "Atomically write an allowlisted JSON artifact inside the runtime-bound page.",
    "parameters": {
        "type": "object",
        "properties": {
            "artifact": {"type": "string", "enum": sorted(JSON_ARTIFACTS)},
            "content": {"type": "object", "additionalProperties": True},
        },
        "required": ["artifact", "content"],
        "additionalProperties": False,
    },
}

PAGE_IMAGE_SCHEMA = {
    "name": "sim_presentation_page_image",
    "description": "Analyze an allowlisted image belonging to the runtime-bound page.",
    "parameters": {
        "type": "object",
        "properties": {
            "imageKind": {"type": "string", "enum": list(PAGE_IMAGE_KINDS)},
            "question": {"type": "string", "minLength": 1, "maxLength": 12000},
        },
        "required": ["imageKind", "question"],
        "additionalProperties": False,
    },
}

PAGE_ACTION_SCHEMA = {
    "name": "sim_presentation_page_action",
    "description": (
        "Run one page action. Both image_edit and image_generate require prompt "
        "and outputName (a filename such as sheet.png) as top-level parameters. "
        "For image_edit use inputKinds=['source'] to reference the original."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "build",
                    "contact_sheet",
                    "validate",
                    "image_generate",
                    "image_edit",
                    "process_sheet",
                ],
            },
            "prompt": {"type": "string", "minLength": 1, "maxLength": 30000},
            "outputName": {
                "type": "string",
                "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,119}\\.(png|jpg|jpeg|webp)$",
            },
            "inputKinds": {
                "type": "array",
                "items": {"type": "string", "enum": list(PAGE_IMAGE_KINDS)},
                "minItems": 1,
                "maxItems": 4,
                "uniqueItems": True,
            },
            "size": {"type": "string", "pattern": "^(auto|[0-9]{2,5}x[0-9]{2,5})$"},
            "quality": {
                "type": "string",
                "enum": ["auto", "low", "medium", "high"],
            },
            "sourceName": {
                "type": "string",
                "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,119}\\.(png|jpg|jpeg|webp)$",
            },
            "assetNames": {
                "type": "array",
                "items": {
                    "type": "string",
                    "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$",
                },
                "maxItems": 30,
            },
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}

PAGE_COMPLETE_SCHEMA = {
    "name": "sim_presentation_page_complete",
    "description": "Validate every required artifact and atomically complete the current page lease.",
    "parameters": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
}

PAGE_FAIL_SCHEMA = {
    "name": "sim_presentation_page_fail",
    "description": "End the current page lease with a structured root-cause failure.",
    "parameters": {
        "type": "object",
        "properties": {
            "code": {"type": "string", "enum": list(WORKER_FAILURE_CODES)},
            "detail": {"type": "string", "minLength": 1, "maxLength": 2000},
        },
        "required": ["code", "detail"],
        "additionalProperties": False,
    },
}


class WorkerToolError(RuntimeError):
    """Structured worker-tool error."""

    def __init__(self, code: str, detail: str, retryable: bool = False) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.retryable = retryable


def _response(success: bool, **payload: Any) -> str:
    return json.dumps({"success": success, **payload}, ensure_ascii=False)


def _error(error: WorkerToolError) -> str:
    return _response(
        False,
        error=error.detail,
        errorCode=error.code,
        retryable=error.retryable,
    )


def fail_worker_execution(agent: Any, code: str, detail: str) -> None:
    """Best-effort persist a terminal worker failure using trusted runtime identity."""
    if code not in PERSISTED_TOOL_FAILURE_CODES:
        return
    try:
        context, child_task_id = _trusted_context({"parent_agent": agent})
        _run_cli(
            _execution_command(
                "fail",
                context,
                child_task_id,
                "--code",
                code,
                "--detail",
                detail,
            ),
            timeout=60,
        )
    except WorkerToolError:
        return
    interrupt = getattr(agent, "interrupt", None)
    if callable(interrupt):
        interrupt(f"Editable page execution ended: {code}")


def _worker_error(error: WorkerToolError, kwargs: Mapping[str, Any]) -> str:
    fail_worker_execution(kwargs.get("parent_agent"), error.code, error.detail)
    response = json.loads(_error(error))
    if error.code in PERSISTED_TOOL_FAILURE_CODES:
        response["terminal"] = True
        response["instruction"] = (
            "The page execution is terminal. Stop immediately and do not call any more tools."
        )
    return json.dumps(response, ensure_ascii=False)


def _trusted_context(kwargs: Mapping[str, Any]) -> tuple[dict[str, str], str]:
    agent = kwargs.get("parent_agent")
    trusted = getattr(agent, "_trusted_runtime_context", None)
    raw = trusted.get(WORKER_CONTEXT_KEY) if isinstance(trusted, Mapping) else None
    if not isinstance(raw, Mapping):
        raise WorkerToolError(
            "LEASE_LOST", "Editable page tool requires a trusted worker execution context"
        )
    required = ("executionId", "leaseId", "runDir", "pageId", "promptHash", "pageRequestHash")
    context: dict[str, str] = {}
    for key in required:
        value = raw.get(key)
        if not isinstance(value, str) or not value:
            raise WorkerToolError("LEASE_LOST", f"Trusted execution context is missing {key}")
        context[key] = value
    child_task_id = getattr(agent, "_subagent_id", None)
    if not isinstance(child_task_id, str) or not child_task_id:
        raise WorkerToolError("LEASE_LOST", "Trusted child task identity is missing")
    return context, child_task_id


def has_worker_execution_context(agent: Any) -> bool:
    """Return whether an agent is bound to the editable page worker capability."""
    trusted = getattr(agent, "_trusted_runtime_context", None)
    return isinstance(trusted, Mapping) and isinstance(
        trusted.get(WORKER_CONTEXT_KEY), Mapping
    )


def _run_cli(command: list[str], timeout: int = 900) -> dict[str, Any]:
    from plugins.sim.tools import _maybe_parse_json_output, _run_editable_ppt_cli

    try:
        result = _run_editable_ppt_cli(command, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise WorkerToolError(
            "WORKER_EXITED_WITHOUT_RESULT", "Page action exceeded its remaining time budget"
        ) from exc
    except ValueError as exc:
        if command[:2] in (["image", "generate"], ["image", "edit"]):
            raise WorkerToolError(
                "IMAGE_BACKEND_UNAVAILABLE", str(exc), True
            ) from exc
        raise
    payload = _maybe_parse_json_output(result.stdout)
    if isinstance(payload, dict) and payload.get("success") is False:
        raise WorkerToolError(
            str(payload.get("errorCode") or "PAGE_VALIDATION_FAILED"),
            str(payload.get("error") or "Editable page runtime action failed"),
            payload.get("retryable") is True,
        )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "Editable page runtime action failed").strip()
        raise WorkerToolError("PAGE_VALIDATION_FAILED", detail[:2000])
    return payload if isinstance(payload, dict) else {
        "success": True,
        "stdout": result.stdout.strip(),
    }


def _execution_command(
    operation: str, context: Mapping[str, str], child_task_id: str, *extra: str
) -> list[str]:
    command = [
        "run",
        "execution",
        operation,
        context["runDir"],
        "--execution-id",
        context["executionId"],
        "--lease-id",
        context["leaseId"],
    ]
    if operation in {"heartbeat", "complete", "fail"}:
        command.extend(["--child-task-id", child_task_id])
    command.extend(extra)
    return command


def _heartbeat(kwargs: Mapping[str, Any]) -> tuple[dict[str, str], str]:
    context, child_task_id = _trusted_context(kwargs)
    _run_cli(_execution_command("heartbeat", context, child_task_id), timeout=60)
    return context, child_task_id


def _page_dir(context: Mapping[str, str]) -> Path:
    run_dir = Path(context["runDir"]).resolve(strict=True)
    page_dir = (run_dir / "pages" / context["pageId"]).resolve(strict=True)
    try:
        page_dir.relative_to(run_dir)
    except ValueError as exc:
        raise WorkerToolError(
            "ARTIFACT_SCOPE_VIOLATION", "Page directory escaped the editable run"
        ) from exc
    return page_dir


def _inside_page(page_dir: Path, value: str, must_exist: bool = False) -> Path:
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = page_dir / candidate
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(page_dir.resolve(strict=True))
    except ValueError as exc:
        raise WorkerToolError(
            "ARTIFACT_SCOPE_VIOLATION", "Artifact escaped the current page directory"
        ) from exc
    if must_exist and not resolved.is_file():
        raise WorkerToolError("PAGE_IMAGE_NOT_READY", "Requested page artifact is not ready")
    return resolved


def _read_page_request(page_dir: Path) -> dict[str, Any]:
    try:
        payload = json.loads((page_dir / "page_request.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkerToolError(
            "ARTIFACT_SCOPE_VIOLATION", "Trusted page_request.json is invalid"
        ) from exc
    if not isinstance(payload, dict):
        raise WorkerToolError(
            "ARTIFACT_SCOPE_VIOLATION", "Trusted page_request.json must be an object"
        )
    return payload


def _image_path(context: Mapping[str, str], kind: str) -> Path:
    if kind not in PAGE_IMAGE_KINDS:
        raise WorkerToolError("INVALID_PAGE_IMAGE_KIND", f"Unsupported page image kind: {kind}")
    page_dir = _page_dir(context)
    request = _read_page_request(page_dir)
    mapping = {
        "source": request.get("source_image") or "source.png",
        "text_hints": "text_hints.png",
        "preview": "preview.png",
        "contact_sheet": "split_assets_contact.png",
    }
    path = _inside_page(page_dir, str(mapping[kind]), must_exist=True)
    from tools.vision_tools import _detect_image_mime_type

    if _detect_image_mime_type(path) not in {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
    }:
        raise WorkerToolError(
            "ARTIFACT_SCOPE_VIOLATION", "Requested page artifact is not a real image"
        )
    return path


def handle_page_inspect(_args: dict[str, Any], **kwargs: Any) -> str:
    try:
        context, _child_task_id = _heartbeat(kwargs)
        page_dir = _page_dir(context)
        request = _read_page_request(page_dir)
        return _response(
            True,
            pageId=context["pageId"],
            sourceSize=request.get("source_size_px"),
            slide=request.get("slide"),
            contentBox=request.get("content_box"),
            requiredArtifacts=list(JSON_ARTIFACTS.values())
            + ["page.pptx", "preview.png", "split_assets_contact.png"],
            imageBackend=request.get("image_backend"),
        )
    except WorkerToolError as exc:
        return _worker_error(exc, kwargs)


def handle_page_read(args: dict[str, Any], **kwargs: Any) -> str:
    try:
        context, _child_task_id = _heartbeat(kwargs)
        resource = str(args.get("resource") or "")
        if resource in REFERENCE_RESOURCES:
            from plugins.sim.tools import _resolve_editable_ppt_skill_root

            path = (
                _resolve_editable_ppt_skill_root()
                / "references"
                / REFERENCE_RESOURCES[resource]
            ).resolve(strict=True)
        elif resource in READ_RESOURCES:
            path = _inside_page(
                _page_dir(context), READ_RESOURCES[resource], must_exist=True
            )
        else:
            raise WorkerToolError(
                "ARTIFACT_SCOPE_VIOLATION", f"Unsupported page resource: {resource}"
            )
        return _response(True, resource=resource, content=path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        return _worker_error(
            WorkerToolError("ARTIFACT_SCOPE_VIOLATION", str(exc)), kwargs
        )
    except WorkerToolError as exc:
        return _worker_error(exc, kwargs)


def _atomic_write_json(path: Path, content: Mapping[str, Any]) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(content, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def handle_page_write(args: dict[str, Any], **kwargs: Any) -> str:
    try:
        context, _child_task_id = _heartbeat(kwargs)
        artifact = str(args.get("artifact") or "")
        content = args.get("content")
        if artifact not in JSON_ARTIFACTS or not isinstance(content, Mapping):
            raise WorkerToolError(
                "ARTIFACT_SCOPE_VIOLATION", "Page write requires an allowlisted JSON artifact"
            )
        path = _inside_page(_page_dir(context), JSON_ARTIFACTS[artifact])
        if path.exists() and path.is_symlink():
            raise WorkerToolError(
                "ARTIFACT_SCOPE_VIOLATION", "Refusing to replace a linked page artifact"
            )
        _atomic_write_json(path, content)
        return _response(True, artifact=artifact)
    except (OSError, TypeError, ValueError) as exc:
        return _worker_error(
            WorkerToolError("ARTIFACT_SCOPE_VIOLATION", str(exc)), kwargs
        )
    except WorkerToolError as exc:
        return _worker_error(exc, kwargs)


def handle_page_image(args: dict[str, Any], **kwargs: Any) -> str:
    try:
        context, _child_task_id = _heartbeat(kwargs)
        kind = str(args.get("imageKind") or "")
        question = str(args.get("question") or "").strip()
        if not question:
            raise WorkerToolError("INVALID_PAGE_IMAGE_KIND", "Vision question is required")
        path = _image_path(context, kind)
        from model_tools import _run_async
        from tools.vision_tools import vision_analyze_tool

        raw = _run_async(vision_analyze_tool(str(path), question))
        try:
            payload = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise WorkerToolError(
                "IMAGE_BACKEND_UNAVAILABLE", "Vision provider returned an invalid response", True
            ) from exc
        if not isinstance(payload, dict) or payload.get("success") is False:
            detail = payload.get("error") if isinstance(payload, dict) else None
            raise WorkerToolError(
                "IMAGE_BACKEND_UNAVAILABLE",
                str(detail or "Vision provider could not analyze the page image"),
                True,
            )
        return _response(True, imageKind=kind, analysis=payload.get("analysis"))
    except WorkerToolError as exc:
        return _worker_error(exc, kwargs)


def _asset_path(page_dir: Path, name: str) -> Path:
    if not name or Path(name).name != name or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.(?:png|jpe?g|webp)", name, re.I
    ):
        raise WorkerToolError(
            "ARTIFACT_SCOPE_VIOLATION", "Asset name must be a single image filename"
        )
    assets = _inside_page(page_dir, "assets")
    assets.mkdir(exist_ok=True)
    return _inside_page(page_dir, f"assets/{name}")


def handle_page_action(args: dict[str, Any], **kwargs: Any) -> str:
    try:
        context, _child_task_id = _heartbeat(kwargs)
        page_dir = _page_dir(context)
        action = str(args.get("action") or "")
        timeout = 1800
        deadline = getattr(kwargs.get("parent_agent"), "_sim_page_deadline", None)
        if isinstance(deadline, (int, float)):
            # Leave time to report the result before the delegated worker expires.
            timeout = min(timeout, int(deadline - time.monotonic()) - 10)
            if timeout <= 0:
                raise WorkerToolError(
                    "WORKER_EXITED_WITHOUT_RESULT", "Page worker deadline reached"
                )
        if action == "build":
            command = ["page", "build", str(page_dir)]
        elif action == "contact_sheet":
            command = ["page", "contact-sheet", str(page_dir)]
        elif action == "validate":
            command = [
                "page",
                "validate",
                str(page_dir),
                "--report",
                "validation.json",
            ]
        elif action in {"image_generate", "image_edit"}:
            prompt = str(args.get("prompt") or "").strip()
            output_name = str(args.get("outputName") or "").strip()
            if not prompt or not output_name:
                raise WorkerToolError(
                    "INVALID_IMAGE_ARGUMENTS",
                    f"{action} requires both prompt and outputName (e.g. sheet.png). "
                    "Retry this action with both fields; no image was requested.",
                    retryable=True,
                )
            output = _asset_path(page_dir, output_name)
            command = ["image", "generate" if action == "image_generate" else "edit"]
            if action == "image_edit":
                input_kinds = args.get("inputKinds") or ["source"]
                if not isinstance(input_kinds, list) or not input_kinds:
                    raise WorkerToolError(
                        "INVALID_PAGE_IMAGE_KIND", "image_edit requires inputKinds"
                    )
                for kind in input_kinds:
                    command.extend(["--image", str(_image_path(context, str(kind)))])
            command.extend(
                [
                    "--prompt",
                    prompt,
                    "--out",
                    str(output),
                    "--size",
                    str(args.get("size") or "auto"),
                    "--quality",
                    str(args.get("quality") or "high"),
                    "--force",
                ]
            )
        elif action == "process_sheet":
            source_name = str(args.get("sourceName") or "").strip()
            source = _asset_path(page_dir, source_name)
            if not source.is_file():
                raise WorkerToolError(
                    "PAGE_IMAGE_NOT_READY", "Asset sheet source is not ready"
                )
            command = [
                "image",
                "process-sheet",
                str(page_dir),
                "--asset-sheet-source",
                str(source),
                "--assets-dir",
                "assets",
                "--despill",
            ]
            names = args.get("assetNames")
            if isinstance(names, list) and names:
                command.extend(["--asset-names", ",".join(str(name) for name in names)])
        else:
            raise WorkerToolError(
                "ARTIFACT_SCOPE_VIOLATION", f"Unsupported page action: {action}"
            )
        try:
            payload = _run_cli(command, timeout=timeout)
        except WorkerToolError as exc:
            if action in {"image_generate", "image_edit"} and exc.code == (
                "PAGE_VALIDATION_FAILED"
            ):
                raise WorkerToolError(
                    "IMAGE_BACKEND_UNAVAILABLE", exc.detail, True
                ) from exc
            raise
        return _response(True, action=action, result=payload)
    except WorkerToolError as exc:
        return _worker_error(exc, kwargs)


def handle_page_complete(_args: dict[str, Any], **kwargs: Any) -> str:
    try:
        context, child_task_id = _trusted_context(kwargs)
        payload = _run_cli(
            _execution_command("complete", context, child_task_id), timeout=1800
        )
        return _response(
            True,
            state="completed",
            pageId=context["pageId"],
            result=payload.get("result"),
        )
    except WorkerToolError as exc:
        return _worker_error(exc, kwargs)


def handle_page_fail(args: dict[str, Any], **kwargs: Any) -> str:
    try:
        context, child_task_id = _trusted_context(kwargs)
        code = str(args.get("code") or "")
        detail = str(args.get("detail") or "").strip()
        if code not in WORKER_FAILURE_CODES or not detail:
            raise WorkerToolError(
                "ARTIFACT_SCOPE_VIOLATION", "Worker failure requires a supported code and detail"
            )
        payload = _run_cli(
            _execution_command(
                "fail",
                context,
                child_task_id,
                "--code",
                code,
                "--detail",
                detail,
            ),
            timeout=60,
        )
        return _response(
            True,
            state="failed",
            failure={"code": code, "detail": detail},
            blocked=payload.get("blocked") is True,
        )
    except WorkerToolError as exc:
        return _worker_error(exc, kwargs)
