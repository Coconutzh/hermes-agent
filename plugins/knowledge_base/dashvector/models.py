"""Small immutable domain objects for the knowledge-base pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ParsedSegment:
    text: str
    page_number: int | None = None
    start_time: float | None = None
    end_time: float | None = None
    heading: str = ""


@dataclass(frozen=True)
class Chunk:
    text: str
    chunk_index: int
    page_number: int | None = None
    start_time: float | None = None
    end_time: float | None = None
    heading: str = ""


@dataclass(frozen=True)
class SearchHit:
    id: str
    score: float
    text: str
    fields: dict[str, Any] = field(default_factory=dict)

    @property
    def citation(self) -> str:
        name = str(self.fields.get("file_name") or "unknown source")
        page = self.fields.get("page_number")
        start, end = self.fields.get("start_time"), self.fields.get("end_time")
        if page not in (None, ""):
            return f"[来源：{name}，第 {page} 页]"
        if start not in (None, "") and end not in (None, ""):
            return f"[来源：{name}，{_format_time(float(start))}-{_format_time(float(end))}]"
        return f"[来源：{name}]"


def _format_time(value: float) -> str:
    seconds = max(0, int(value))
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"
