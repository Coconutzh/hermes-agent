"""File parsers. Optional media/office dependencies are explicit failures."""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Iterable

from plugins.knowledge_base.dashvector.models import ParsedSegment


TEXT_EXTENSIONS = {".txt", ".md", ".rst", ".csv", ".json", ".html", ".htm"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}
OFFICE_EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx"}


class ParseError(ValueError):
    pass


def parse_file(path: Path, *, timeout_seconds: int = 300) -> list[ParsedSegment]:
    suffix = path.suffix.lower()
    if suffix in TEXT_EXTENSIONS:
        return _parse_text(path, suffix)
    if suffix == ".pdf":
        return _parse_pdf(path)
    if suffix == ".docx":
        return _parse_docx(path)
    if suffix == ".pptx":
        return _parse_pptx(path)
    if suffix == ".xlsx":
        return _parse_xlsx(path)
    if suffix in VIDEO_EXTENSIONS:
        return _parse_video(path, timeout_seconds=timeout_seconds)
    raise ParseError(f"Unsupported format: {suffix or 'no file extension'}")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, UnicodeError) as exc:
        raise ParseError(f"Cannot read file: {type(exc).__name__}") from exc


def _parse_text(path: Path, suffix: str) -> list[ParsedSegment]:
    raw = _read_text(path)
    if suffix == ".json":
        try:
            raw = json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
        except json.JSONDecodeError as exc:
            raise ParseError("Invalid JSON document") from exc
    elif suffix == ".csv":
        try:
            rows = list(csv.reader(raw.splitlines()))
            raw = "\n".join(" | ".join(cell.strip() for cell in row) for row in rows)
        except csv.Error as exc:
            raise ParseError("Invalid CSV document") from exc
    elif suffix in {".html", ".htm"}:
        raw = re.sub(r"(?is)<(script|style).*?>.*?</\\1>", " ", raw)
        raw = html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))
        raw = re.sub(r"\\s+", " ", raw).strip()
    if not raw:
        raise ParseError("File contains no indexable text")
    return [ParsedSegment(text=raw)]


def _parse_pdf(path: Path) -> list[ParsedSegment]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ParseError("PDF support requires optional dependency `pypdf`") from exc
    try:
        reader = PdfReader(str(path))
        segments = [ParsedSegment(text=(page.extract_text() or "").strip(), page_number=i + 1) for i, page in enumerate(reader.pages)]
    except Exception as exc:
        raise ParseError(f"Cannot parse PDF: {type(exc).__name__}") from exc
    segments = [segment for segment in segments if segment.text]
    if not segments:
        raise ParseError("PDF has no extractable text; OCR is required before indexing")
    return segments


def _parse_docx(path: Path) -> list[ParsedSegment]:
    try:
        from docx import Document
    except ImportError as exc:
        raise ParseError("DOCX support requires optional dependency `python-docx`") from exc
    try:
        doc = Document(str(path))
        lines = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            lines.extend(" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows)
    except Exception as exc:
        raise ParseError(f"Cannot parse DOCX: {type(exc).__name__}") from exc
    return _require_segments(lines, "DOCX contains no indexable text")


def _parse_pptx(path: Path) -> list[ParsedSegment]:
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise ParseError("PPTX support requires optional dependency `python-pptx`") from exc
    try:
        deck = Presentation(str(path))
        segments = []
        for number, slide in enumerate(deck.slides, 1):
            text = "\n".join(shape.text for shape in slide.shapes if hasattr(shape, "text") and shape.text.strip())
            if text.strip():
                segments.append(ParsedSegment(text=text.strip(), page_number=number))
    except Exception as exc:
        raise ParseError(f"Cannot parse PPTX: {type(exc).__name__}") from exc
    if not segments:
        raise ParseError("PPTX contains no indexable text")
    return segments


def _parse_xlsx(path: Path) -> list[ParsedSegment]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ParseError("XLSX support requires optional dependency `openpyxl`") from exc
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
        segments = []
        for sheet in workbook.worksheets:
            rows = [" | ".join("" if cell is None else str(cell) for cell in row) for row in sheet.iter_rows(values_only=True)]
            text = f"Sheet: {sheet.title}\n" + "\n".join(row for row in rows if row.strip(" |"))
            if text.strip():
                segments.append(ParsedSegment(text=text.strip(), heading=sheet.title))
    except Exception as exc:
        raise ParseError(f"Cannot parse XLSX: {type(exc).__name__}") from exc
    if not segments:
        raise ParseError("XLSX contains no indexable text")
    return segments


def _require_segments(lines: Iterable[str], error: str) -> list[ParsedSegment]:
    text = "\n".join(line for line in lines if line.strip()).strip()
    if not text:
        raise ParseError(error)
    return [ParsedSegment(text=text)]


def _parse_video(path: Path, *, timeout_seconds: int) -> list[ParsedSegment]:
    if not shutil.which("ffmpeg"):
        raise ParseError("Video support requires `ffmpeg` on PATH")
    with tempfile.TemporaryDirectory(prefix="hermes-kb-") as temp_dir:
        audio = Path(temp_dir) / "audio.wav"
        try:
            subprocess.run(
                ["ffmpeg", "-nostdin", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(audio)],
                check=True, capture_output=True, timeout=timeout_seconds,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ParseError(f"Unable to extract video audio: {type(exc).__name__}") from exc
        try:
            from tools.transcription_tools import transcribe_audio
            result = transcribe_audio(str(audio))
        except Exception as exc:
            raise ParseError(f"Video transcription unavailable: {type(exc).__name__}") from exc
        text = str(result.get("transcript") or "").strip() if isinstance(result, dict) else ""
        if not isinstance(result, dict) or not result.get("success") or not text:
            reason = result.get("error") if isinstance(result, dict) else "unknown transcription error"
            raise ParseError(f"Video transcription failed: {reason}")
        # Hermes' common STT contract has no timestamps. Keep the truthful
        # whole-video range rather than inventing word or sentence timings.
        duration = _video_duration(path, timeout_seconds)
        return [ParsedSegment(text=text, start_time=0.0, end_time=duration)]


def _video_duration(path: Path, timeout_seconds: int) -> float:
    if not shutil.which("ffprobe"):
        return 0.0
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            check=True, capture_output=True, text=True, timeout=min(timeout_seconds, 30),
        )
        return max(0.0, float(result.stdout.strip()))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0
