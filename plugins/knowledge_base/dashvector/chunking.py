"""Location-preserving chunking for parsed document segments."""

from __future__ import annotations

import re

from plugins.knowledge_base.dashvector.models import Chunk, ParsedSegment


def chunk_segments(segments: list[ParsedSegment], *, chunk_size: int, overlap: int) -> list[Chunk]:
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    overlap = min(max(0, overlap), chunk_size // 2)
    chunks: list[Chunk] = []
    for segment in segments:
        paragraphs = [item.strip() for item in re.split(r"\n\s*\n", segment.text) if item.strip()]
        buffer = ""
        for paragraph in paragraphs or [segment.text.strip()]:
            if buffer and len(buffer) + len(paragraph) + 2 > chunk_size:
                chunks.append(_chunk(buffer, len(chunks), segment))
                buffer = buffer[-overlap:].strip() if overlap else ""
            while len(paragraph) > chunk_size:
                room = max(1, chunk_size - len(buffer) - (2 if buffer else 0))
                piece, paragraph = paragraph[:room], paragraph[room:]
                buffer = f"{buffer}\n\n{piece}".strip()
                chunks.append(_chunk(buffer, len(chunks), segment))
                buffer = buffer[-overlap:].strip() if overlap else ""
            buffer = f"{buffer}\n\n{paragraph}".strip()
        if buffer:
            chunks.append(_chunk(buffer, len(chunks), segment))
    return chunks


def _chunk(text: str, index: int, segment: ParsedSegment) -> Chunk:
    return Chunk(
        text=text,
        chunk_index=index,
        page_number=segment.page_number,
        start_time=segment.start_time,
        end_time=segment.end_time,
        heading=segment.heading,
    )
