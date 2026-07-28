"""Narrow DashVector SDK adapter with bounded retries and normalized results."""

from __future__ import annotations

import time
from typing import Any, Protocol

from plugins.knowledge_base.dashvector.config import KnowledgeBaseConfig, load_secret
from plugins.knowledge_base.dashvector.models import SearchHit


class VectorStore(Protocol):
    def ensure_collection(self, dimension: int) -> None: ...
    def upsert(self, documents: list[dict[str, Any]]) -> None: ...
    def query(self, vector: list[float], *, top_k: int, scope_filter: str) -> list[SearchHit]: ...
    def delete(self, ids: list[str]) -> None: ...
    def stats(self) -> dict[str, Any]: ...


class DashVectorAdapter:
    def __init__(self, config: KnowledgeBaseConfig, client: Any | None = None) -> None:
        self.config = config
        self._client = client
        self._collection: Any | None = None

    def _collection_for(self) -> Any:
        if self._collection is not None:
            return self._collection
        if not self.config.endpoint:
            raise RuntimeError("DashVector endpoint is not configured")
        key = load_secret("DASHVECTOR_API_KEY")
        if not key:
            raise RuntimeError("DASHVECTOR_API_KEY is missing from the active profile .env")
        if self._client is None:
            try:
                import dashvector
                self._client = dashvector.Client(api_key=key, endpoint=self.config.endpoint, timeout=self.config.timeout_seconds)
            except ImportError as exc:
                raise RuntimeError("DashVector requires optional dependency `dashvector`") from exc
            except Exception as exc:
                raise RuntimeError(f"Cannot create DashVector client: {type(exc).__name__}") from exc
        try:
            response = self._client.get(name=self.config.collection_name)
        except TypeError:
            response = self._client.get(self.config.collection_name)
        except Exception as exc:
            raise RuntimeError(f"DashVector collection lookup failed: {type(exc).__name__}") from exc
        self._collection = _collection_or_missing(response)
        return self._collection

    def ensure_collection(self, dimension: int) -> None:
        collection = self._collection_for()
        if collection is None:
            try:
                response = self._client.create(
                    name=self.config.collection_name,
                    dimension=dimension,
                    timeout=self.config.timeout_seconds,
                )
            except TypeError:
                response = self._client.create(self.config.collection_name, dimension)
            except Exception as exc:
                raise RuntimeError(f"DashVector collection creation failed: {type(exc).__name__}") from exc
            _require_success(response, "collection creation")
            self._collection = None
            collection = self._collection_for()
            if collection is None:
                raise RuntimeError("DashVector collection was not available after confirmed creation")
        actual = getattr(collection, "dimension", None)
        if actual is not None and int(actual) != dimension:
            raise RuntimeError("DashVector collection dimension mismatch; create a new collection or rebuild with the matching embedding dimension")

    def _retry(self, operation: str, call) -> Any:
        last: Exception | None = None
        for attempt in range(3):
            try:
                return _require_success(call(), operation)
            except Exception as exc:
                last = exc
                if attempt < 2:
                    time.sleep(0.25 * (2**attempt))
        raise RuntimeError(f"DashVector {operation} failed after retries: {type(last).__name__}") from last

    def upsert(self, documents: list[dict[str, Any]]) -> None:
        if not documents:
            return
        collection = self._collection_for()
        try:
            from dashvector import Doc
            payload = [Doc(id=item["id"], vector=item["vector"], fields=item["fields"]) for item in documents]
        except ImportError:
            # Fakes used by isolated integration tests intentionally do not
            # install the production SDK and accept the normalized payload.
            payload = documents
        self._retry("upsert", lambda: collection.upsert(payload))

    def query(self, vector: list[float], *, top_k: int, scope_filter: str) -> list[SearchHit]:
        collection = self._collection_for()
        response = self._retry("query", lambda: collection.query(
            vector=vector, topk=top_k, filter=scope_filter,
            output_fields=["text", "source_id", "document_id", "file_name", "page_number", "start_time", "end_time", "chunk_index"],
        ))
        raw_items = getattr(response, "output", response)
        raw_items = getattr(raw_items, "docs", raw_items)
        if isinstance(raw_items, dict):
            raw_items = raw_items.get("docs", raw_items.get("output", []))
        hits: list[SearchHit] = []
        for item in raw_items or []:
            fields = item.get("fields", {}) if isinstance(item, dict) else getattr(item, "fields", {})
            item_id = item.get("id", "") if isinstance(item, dict) else getattr(item, "id", "")
            score = item.get("score", 0.0) if isinstance(item, dict) else getattr(item, "score", 0.0)
            fields = fields if isinstance(fields, dict) else {}
            hits.append(SearchHit(str(item_id), float(score or 0), str(fields.get("text") or ""), fields))
        return hits

    def delete(self, ids: list[str]) -> None:
        if not ids:
            return
        collection = self._collection_for()
        for start in range(0, len(ids), self.config.batch_size):
            batch = ids[start:start + self.config.batch_size]
            self._retry("delete", lambda batch=batch: collection.delete(ids=batch))

    def stats(self) -> dict[str, Any]:
        collection = self._collection_for()
        response = self._retry("stats", collection.stats)
        if isinstance(response, dict):
            return response
        return {"response": str(response)[:500]}


def _require_success(response: Any, operation: str, *, allow_none: bool = False) -> Any:
    """Normalize DashVector SDK result envelopes into success or an exception.

    DashVector 1.0.x reports expected remote failures as response objects rather
    than raising.  Never advance the local manifest until their code/truthiness
    explicitly confirms success.  ``get`` is the sole operation where a real
    missing collection is represented by None.
    """
    if response is None:
        if allow_none:
            return None
        raise RuntimeError(f"DashVector {operation} returned no response")
    if isinstance(response, dict):
        code = response.get("code")
        success = response.get("success")
        if code not in (None, 0) or success is False:
            raise RuntimeError(f"DashVector {operation} failed (code={code})")
        return response
    code = getattr(response, "code", None)
    status_code = getattr(response, "status_code", None)
    success = getattr(response, "success", None)
    if code not in (None, 0) or (status_code is not None and int(status_code) >= 400) or success is False:
        raise RuntimeError(f"DashVector {operation} failed (code={code if code is not None else status_code})")
    try:
        if not bool(response) and (code is not None or status_code is not None):
            raise RuntimeError(f"DashVector {operation} returned an unsuccessful response")
    except RuntimeError:
        raise
    except Exception:
        pass
    return response


def _collection_or_missing(response: Any) -> Any | None:
    """Treat only DashVector's documented missing-collection code as absent."""
    if response is None:
        return None
    code = response.get("code") if isinstance(response, dict) else getattr(response, "code", None)
    if code == -2021:  # InexistentCollection, documented by DashVector.
        return None
    return _require_success(response, "collection lookup")
