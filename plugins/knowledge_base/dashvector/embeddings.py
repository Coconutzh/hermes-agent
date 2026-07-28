"""Embedding adapter using DashScope's documented TextEmbedding SDK."""

from __future__ import annotations

import threading
from typing import Any, Protocol

from plugins.knowledge_base.dashvector.config import KnowledgeBaseConfig, load_secret


# The SDK exposes no documented per-call timeout. At most two abandoned or
# active SDK calls may exist in a process; further callers fail at the same
# configured deadline instead of creating unbounded daemon threads.
_EMBEDDING_SLOTS = threading.BoundedSemaphore(2)


class EmbeddingClient(Protocol):
    def embed(self, texts: list[str], *, text_type: str) -> list[list[float]]: ...


class DashScopeEmbeddings:
    def __init__(self, config: KnowledgeBaseConfig) -> None:
        self.config = config
        self.api_key = load_secret("DASHSCOPE_API_KEY")

    def embed(self, texts: list[str], *, text_type: str) -> list[list[float]]:
        if not self.api_key:
            raise RuntimeError("DASHSCOPE_API_KEY is missing from the active profile .env")
        try:
            import dashscope
        except ImportError as exc:
            raise RuntimeError("Embedding requires optional dependency `dashscope`") from exc
        try:
            response = _bounded_call(
                lambda: dashscope.TextEmbedding.call(
                    api_key=self.api_key,
                    model=self.config.embedding_model,
                    input=texts,
                    dimension=self.config.embedding_dimension,
                    output_type="dense",
                    text_type=text_type,
                ),
                timeout_seconds=self.config.timeout_seconds,
            )
        except TimeoutError as exc:
            raise RuntimeError("DashScope embedding request timed out") from exc
        except Exception as exc:
            raise RuntimeError(f"DashScope embedding request failed: {type(exc).__name__}") from exc
        status = getattr(response, "status_code", 200)
        output = getattr(response, "output", None)
        if status != 200 or not output:
            raise RuntimeError("DashScope embedding request was rejected")
        items = output.get("embeddings", []) if isinstance(output, dict) else getattr(output, "embeddings", [])
        vectors = [item.get("embedding") if isinstance(item, dict) else getattr(item, "embedding", None) for item in items]
        if len(vectors) != len(texts) or any(not isinstance(vector, list) for vector in vectors):
            raise RuntimeError("DashScope returned incomplete embeddings")
        result = [[float(value) for value in vector] for vector in vectors]
        if any(len(vector) != self.config.embedding_dimension for vector in result):
            raise RuntimeError("Embedding dimension differs from configured dimension; update config and rebuild the collection")
        return result


def _bounded_call(call, *, timeout_seconds: int) -> Any:
    """Bound SDK calls whose public API exposes no timeout parameter.

    The DashScope SDK's documented TextEmbedding API has no per-call timeout.
    A daemon worker prevents an unreachable service from wedging a CLI import;
    its result is discarded after the configured deadline.
    """
    timeout = max(1, timeout_seconds)
    if not _EMBEDDING_SLOTS.acquire(timeout=timeout):
        raise TimeoutError("embedding request queue exceeded configured timeout")
    outcome: dict[str, Any] = {}
    done = threading.Event()

    def run() -> None:
        try:
            outcome["value"] = call()
        except BaseException as exc:  # Re-raised in caller's thread below.
            outcome["error"] = exc
        finally:
            done.set()
            _EMBEDDING_SLOTS.release()

    threading.Thread(target=run, daemon=True, name="hermes-kb-embedding").start()
    if not done.wait(timeout=timeout):
        raise TimeoutError("embedding request exceeded configured timeout")
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")
