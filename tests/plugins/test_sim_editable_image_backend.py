import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest


IMAGE_GEN_PATH = (
    Path(__file__).parents[2]
    / "plugins"
    / "sim"
    / "vendor"
    / "image-to-editable-ppt"
    / "cli"
    / "editppt"
    / "runtime"
    / "image_gen.py"
)


def _load_image_gen():
    spec = importlib.util.spec_from_file_location("editable_ppt_image_gen_test", IMAGE_GEN_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Response:
    def __init__(self, payload: Any, content_type: str = "application/json") -> None:
        self.payload = payload
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        return None

    def read(self, size: int = -1) -> bytes:
        content = (
            self.payload
            if isinstance(self.payload, bytes)
            else json.dumps(self.payload).encode("utf-8")
        )
        return content if size < 0 else content[:size]


def test_evolink_edit_uploads_inputs_and_uses_generation_task_api(
    monkeypatch, tmp_path: Path
) -> None:
    image_gen = _load_image_gen()
    source = tmp_path / "source.png"
    mask = tmp_path / "mask.png"
    output = tmp_path / "edited.png"
    source.write_bytes(b"source-image")
    mask.write_bytes(b"mask-image")
    calls: list[dict[str, Any]] = []
    responses = iter(
        [
            _Response({"data": {"file_url": "https://files.example/source.png"}}),
            _Response({"data": {"file_url": "https://files.example/mask.png"}}),
            _Response({"task_id": "task-1"}),
            _Response(
                {
                    "status": "succeeded",
                    "data": {"images": [{"url": "https://cdn.example/edited.png"}]},
                }
            ),
            _Response(b"edited-image", "image/png"),
        ]
    )

    def _urlopen(request, timeout=0):
        calls.append(
            {
                "url": request.full_url,
                "method": request.get_method(),
                "body": json.loads(request.data) if request.data else None,
                "headers": {
                    key.lower(): value for key, value in request.header_items()
                },
                "timeout": timeout,
            }
        )
        return next(responses)

    monkeypatch.setenv("OPENAI_API_KEY", "evolink-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.evolink.ai/v1")
    monkeypatch.setenv("IMAGE_TO_EDITABLE_PPT_IMAGE_PROVIDER", "evolink")
    monkeypatch.setenv("IMAGE_TO_EDITABLE_PPT_IMAGE_MODEL", "gpt-image-2")
    monkeypatch.setattr(image_gen.request, "urlopen", _urlopen)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "editppt image",
            "edit",
            "--image",
            str(source),
            "--mask",
            str(mask),
            "--prompt",
            "Replace the masked area",
            "--size",
            "2560x1440",
            "--quality",
            "high",
            "--out",
            str(output),
        ],
    )

    assert image_gen.main() == 0
    assert output.read_bytes() == b"edited-image"
    assert [call["url"] for call in calls] == [
        "https://files-api.evolink.ai/api/v1/files/upload/base64",
        "https://files-api.evolink.ai/api/v1/files/upload/base64",
        "https://api.evolink.ai/v1/images/generations",
        "https://api.evolink.ai/v1/tasks/task-1",
        "https://cdn.example/edited.png",
    ]
    generation = calls[2]["body"]
    assert generation == {
        "model": "gpt-image-2",
        "prompt": "Replace the masked area",
        "size": "16:9",
        "resolution": "2K",
        "quality": "high",
        "image_urls": ["https://files.example/source.png"],
        "mask_url": "https://files.example/mask.png",
    }
    assert calls[0]["body"]["file_name"].startswith("source-")
    assert calls[0]["body"]["file_name"].endswith(".png")
    assert calls[1]["body"]["file_name"].startswith("mask-")
    assert calls[1]["body"]["file_name"].endswith(".png")
    assert all(call["headers"]["user-agent"] == "Hermes-SIM-EditablePPT/1.0" for call in calls)
    assert all("/images/edits" not in call["url"] for call in calls)


def test_evolink_generate_accepts_immediate_base64_result(
    monkeypatch, tmp_path: Path
) -> None:
    image_gen = _load_image_gen()
    output = tmp_path / "generated.png"
    calls: list[str] = []

    def _urlopen(request, timeout=0):
        calls.append(request.full_url)
        return _Response(
            {"data": [{"b64_json": image_gen.base64.b64encode(b"generated").decode()}]}
        )

    monkeypatch.setenv("OPENAI_API_KEY", "evolink-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.evolink.ai/v1")
    monkeypatch.setenv("IMAGE_TO_EDITABLE_PPT_IMAGE_PROVIDER", "evolink")
    monkeypatch.setattr(image_gen.request, "urlopen", _urlopen)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "editppt image",
            "generate",
            "--prompt",
            "Create an icon",
            "--out",
            str(output),
        ],
    )

    assert image_gen.main() == 0
    assert output.read_bytes() == b"generated"
    assert calls == ["https://api.evolink.ai/v1/images/generations"]


def test_evolink_task_failure_preserves_provider_error(monkeypatch, tmp_path: Path) -> None:
    image_gen = _load_image_gen()
    output = tmp_path / "generated.png"
    responses = iter(
        [
            _Response({"task_id": "task-failed"}),
            _Response(
                {
                    "status": "failed",
                    "error": {"message": "invalid parameters"},
                }
            ),
        ]
    )

    monkeypatch.setenv("OPENAI_API_KEY", "evolink-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.evolink.ai/v1")
    monkeypatch.setenv("IMAGE_TO_EDITABLE_PPT_IMAGE_PROVIDER", "evolink")
    monkeypatch.setattr(image_gen.request, "urlopen", lambda _request, timeout=0: next(responses))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "editppt image",
            "generate",
            "--prompt",
            "Create an icon",
            "--out",
            str(output),
        ],
    )

    with pytest.raises(RuntimeError, match="invalid parameters"):
        image_gen.main()


def test_editable_preview_uses_linux_cjk_font_when_available(monkeypatch):
    runtime = IMAGE_GEN_PATH.with_name("build_pptx_from_manifest.py")
    spec = importlib.util.spec_from_file_location("editable_preview_fonts", runtime)
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    noto = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
    monkeypatch.setattr(Path, "exists", lambda self: self.as_posix() in {noto, "custom.ttf"})
    assert builder.choose_preview_font(None) == noto
    assert builder.choose_preview_font("custom.ttf") == "custom.ttf"
