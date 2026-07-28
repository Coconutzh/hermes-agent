"""Contract tests for the scoped DashVector knowledge-base plugin."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import threading

import pytest

from plugins.knowledge_base.dashvector.chunking import chunk_segments
from plugins.knowledge_base.dashvector.config import KnowledgeBaseConfig, load_config, load_runtime_config, plugin_config_path
from plugins.knowledge_base.dashvector.dashvector_adapter import DashVectorAdapter
from plugins.knowledge_base.dashvector.manifest import Manifest
from plugins.knowledge_base.dashvector.models import ParsedSegment, SearchHit
from plugins.knowledge_base.dashvector.parser import ParseError, parse_file
from plugins.knowledge_base.dashvector.service import KnowledgeBaseService


class FakeEmbeddings:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], str]] = []

    def embed(self, texts: list[str], *, text_type: str) -> list[list[float]]:
        self.calls.append((texts, text_type))
        return [[float(len(text)), 0.0, 1.0] for text in texts]


class FakeVectors:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}
        self.filters: list[str] = []
        self.deleted: list[str] = []
        self.dimension: int | None = None
        self.fail_delete = False

    def ensure_collection(self, dimension: int) -> None:
        self.dimension = dimension

    def upsert(self, documents: list[dict]) -> None:
        self.docs.update({item["id"]: item for item in documents})

    def query(self, vector: list[float], *, top_k: int, scope_filter: str) -> list[SearchHit]:
        self.filters.append(scope_filter)
        return [SearchHit(item["id"], 0.9, item["fields"]["text"], item["fields"]) for item in list(self.docs.values())[:top_k]]

    def delete(self, ids: list[str]) -> None:
        if self.fail_delete:
            raise RuntimeError("network unavailable")
        self.deleted.extend(ids)
        for item_id in ids:
            self.docs.pop(item_id, None)

    def stats(self) -> dict:
        return {"count": len(self.docs)}


@pytest.fixture
def kb(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    root = tmp_path / "allowed"
    root.mkdir()
    config = KnowledgeBaseConfig(
        endpoint="https://unit-test.dashvector.example",
        collection="company-kb",
        tenant="tenant-a",
        workspace="workspace-a",
        allowed_paths=(root,),
        embedding_dimension=3,
        embedding_batch_size=1,
        score_threshold=0.5,
    )
    vectors = FakeVectors()
    service = KnowledgeBaseService(config, Manifest(home / "manifest.sqlite3"), FakeEmbeddings(), vectors)
    return service, vectors, root


def test_end_to_end_import_search_citation_and_delete(kb):
    service, vectors, root = kb
    source = root / "handbook.md"
    source.write_text("# Leave\n\nEmployees receive annual leave.", encoding="utf-8")

    added = service.add(source)
    assert added["ok"] is True
    assert added["chunk_count"] >= 1
    initial_ids = set(vectors.docs)

    # Same hash/version is idempotent: no duplicate vectors or embedding call.
    repeat = service.add(source)
    assert repeat["skipped"] is True
    assert set(vectors.docs) == initial_ids

    hits = service.search("How much leave do employees receive?")
    assert hits and hits[0].citation == "[来源：handbook.md]"
    assert "profile_scope" in vectors.filters[-1]
    assert "tenant = 'tenant-a'" in vectors.filters[-1]
    assert "workspace = 'workspace-a'" in vectors.filters[-1]

    removed = service.remove(added["document_id"])
    assert removed["ok"] is True
    assert not vectors.docs
    assert service.manifest.document(added["document_id"], scope=service._scope_key) is None
    assert [len(texts) for texts, role in service.embeddings.calls if role == "document"] == [1]


def test_delete_failure_keeps_retriable_cleanup_state(kb):
    service, vectors, root = kb
    source = root / "policy.txt"
    source.write_text("Policy text", encoding="utf-8")
    added = service.add(source)
    vectors.fail_delete = True

    result = service.remove(added["document_id"])
    assert result["ok"] is False
    assert service.manifest.document(added["document_id"], scope=service._scope_key)["status"] == "cleanup_pending"


def test_reingestion_persists_old_chunk_cleanup_until_retry(kb):
    service, vectors, root = kb
    source = root / "policy.txt"
    source.write_text("first paragraph\n\nsecond paragraph", encoding="utf-8")
    service.config = replace(service.config, chunk_size=16, chunk_overlap=0)
    first = service.add(source)
    old_ids = set(vectors.docs)
    assert len(old_ids) >= 2

    source.write_text("replacement", encoding="utf-8")
    vectors.fail_delete = True
    failed = service.add(source, force=True)
    assert failed["ok"] is False
    assert old_ids <= set(vectors.docs)
    assert service.manifest.pending_deletions(scope=service._scope_key, document_id=first["document_id"])

    vectors.fail_delete = False
    repaired = service.add(source, force=True)
    assert repaired["ok"] is True
    assert not (old_ids & set(vectors.docs))
    assert not service.manifest.pending_deletions(scope=service._scope_key, document_id=first["document_id"])


def test_search_degrades_without_leaking_provider_error(kb):
    service, _, _ = kb

    class BrokenEmbeddings:
        def embed(self, texts, *, text_type):
            raise RuntimeError("credential=must-not-appear")

    service.embeddings = BrokenEmbeddings()
    assert "知识库检索不可用" in service.search_text("policy")


def test_search_keeps_low_semantic_hit_with_explicit_product_entity_evidence(kb):
    service, vectors, _ = kb
    query = "\u963f\u91cc\u4e91\u767e\u70bcX1\u7684\u53c2\u8003\u552e\u4ef7"
    matching = SearchHit(
        "product-x1",
        0.28,
        "\u963f\u91cc\u4e91\u767e\u70bcX1 \u53c2\u8003\u552e\u4ef7\uff1a4599",
        {"document_id": "product", "chunk_index": 0, "file_name": "products.docx"},
    )
    weak = SearchHit(
        "unrelated",
        0.28,
        "\u5176\u4ed6\u624b\u673a\u4ef7\u683c\u8868",
        {"document_id": "other", "chunk_index": 0, "file_name": "other.docx"},
    )
    vectors.query = lambda *args, **kwargs: [matching, weak]

    assert service.search(query) == [matching]


def test_source_path_and_parser_contracts(kb, tmp_path):
    service, _, root = kb
    outside = tmp_path / "outside.txt"
    outside.write_text("not allowed", encoding="utf-8")
    with pytest.raises(ValueError, match="outside configured allowed_paths"):
        service.add(outside)

    empty = root / "empty.txt"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        service._validate_source(empty)

    bad_json = root / "bad.json"
    bad_json.write_text("{", encoding="utf-8")
    with pytest.raises(ParseError, match="Invalid JSON"):
        parse_file(bad_json)


def test_chunking_retains_page_and_time_location():
    chunks = chunk_segments(
        [ParsedSegment("one\n\ntwo\n\nthree", page_number=12, start_time=10, end_time=20)],
        chunk_size=7,
        overlap=1,
    )
    assert chunks
    assert all(chunk.page_number == 12 and chunk.start_time == 10 and chunk.end_time == 20 for chunk in chunks)


def test_embedding_batches_follow_configured_boundary(kb):
    service, _, root = kb
    service.config = replace(service.config, chunk_size=12, chunk_overlap=0, embedding_batch_size=1)
    source = root / "batched.txt"
    source.write_text("alpha beta gamma delta epsilon zeta", encoding="utf-8")

    result = service.add(source)
    document_batches = [texts for texts, role in service.embeddings.calls if role == "document"]
    assert result["ok"] is True
    assert len(document_batches) == result["chunk_count"]
    assert all(len(batch) == 1 for batch in document_batches)


def test_failed_remote_upsert_never_marks_manifest_ready(kb):
    service, vectors, root = kb
    source = root / "upsert-failure.txt"
    source.write_text("evidence", encoding="utf-8")

    def fail_upsert(_documents):
        raise RuntimeError("remote rejected write")

    vectors.upsert = fail_upsert
    result = service.add(source)
    document = service.manifest.document(result["document_id"], scope=service._scope_key)
    assert result["ok"] is False
    assert document["status"] == "failed"


class _FakeCollection:
    dimension = 3

    def __init__(self) -> None:
        self.upserts = []
        self.queries = []
        self.deletes = []

    def upsert(self, docs):
        self.upserts.append(docs)
        return {"code": 0}

    def query(self, **kwargs):
        self.queries.append(kwargs)
        return [{"id": "chunk", "score": 0.8, "fields": {"text": "evidence", "file_name": "a.txt"}}]

    def delete(self, *, ids):
        self.deletes.append(ids)
        return {"code": 0}

    def stats(self):
        return {"count": 1}


class _FailedResponse:
    code = -2999

    def __bool__(self):
        return False


class _FakeDashVectorClient:
    def __init__(self) -> None:
        self.collection = _FakeCollection()
        self.created = []

    def get(self, name):
        return self.collection

    def create(self, name, dimension):
        self.created.append((name, dimension))


def test_sdk_adapter_uses_documented_filter_upsert_query_and_delete(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    (home / ".env").write_text("DASHVECTOR_API_KEY=secret\n", encoding="utf-8")
    config = KnowledgeBaseConfig(endpoint="https://unit-test", allowed_paths=(tmp_path,), embedding_dimension=3)
    client = _FakeDashVectorClient()
    adapter = DashVectorAdapter(config, client=client)

    adapter.ensure_collection(3)
    adapter.upsert([{"id": "chunk", "vector": [1.0, 0.0, 0.0], "fields": {"text": "evidence"}}])
    hits = adapter.query([1.0, 0.0, 0.0], top_k=4, scope_filter=config.scope_filter)
    adapter.delete(["chunk"])

    uploaded = client.collection.upserts[0][0]
    assert getattr(uploaded, "id", None) == "chunk" or uploaded["id"] == "chunk"
    assert client.collection.queries[0]["filter"] == config.scope_filter
    assert client.collection.queries[0]["output_fields"]
    assert client.collection.deletes == [["chunk"]]
    assert hits[0].citation == "[来源：a.txt]"


@pytest.mark.parametrize("operation", ["get", "create", "upsert", "delete"])
def test_sdk_failure_envelopes_never_advance_adapter(operation, tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    (home / ".env").write_text("DASHVECTOR_API_KEY=secret\n", encoding="utf-8")
    config = KnowledgeBaseConfig(endpoint="https://unit-test", allowed_paths=(tmp_path,), embedding_dimension=3)

    class Collection(_FakeCollection):
        def upsert(self, docs):
            return _FailedResponse() if operation == "upsert" else super().upsert(docs)

        def delete(self, *, ids):
            return _FailedResponse() if operation == "delete" else super().delete(ids=ids)

    class Client(_FakeDashVectorClient):
        def __init__(self):
            super().__init__()
            self.collection = Collection()

        def get(self, name):
            if operation == "get":
                return _FailedResponse()
            if operation == "create":
                return None
            return self.collection

        def create(self, name, dimension, **kwargs):
            return _FailedResponse() if operation == "create" else super().create(name, dimension)

    adapter = DashVectorAdapter(config, client=Client())
    if operation in {"get", "create"}:
        with pytest.raises(RuntimeError):
            adapter.ensure_collection(3)
    elif operation == "upsert":
        with pytest.raises(RuntimeError):
            adapter.upsert([{"id": "chunk", "vector": [1, 0, 0], "fields": {}}])
    else:
        with pytest.raises(RuntimeError):
            adapter.delete(["chunk"])


def test_gateway_scope_is_required_and_cannot_be_overridden(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    config_path = plugin_config_path()
    config_path.parent.mkdir(parents=True)
    config_path.write_text("endpoint: https://unit-test\nallowed_paths: []\n", encoding="utf-8")

    from gateway.session_context import clear_session_vars, set_session_vars

    tokens = set_session_vars(platform="telegram", session_metadata={"request": "gateway"})
    with pytest.raises(PermissionError, match="knowledge-base"):
        load_runtime_config()
    clear_session_vars(tokens)

    first = set_session_vars(platform="telegram", session_metadata={"knowledge_base": {"tenant": "tenant-a", "workspace": "work-a", "knowledge_base_id": "hr"}})
    first_config = load_runtime_config()
    clear_session_vars(first)
    second = set_session_vars(platform="telegram", session_metadata={"knowledge_base": {"tenant": "tenant-b", "workspace": "work-b", "knowledge_base_id": "legal"}})
    second_config = load_runtime_config()
    clear_session_vars(second)

    assert first_config.scope_filter != second_config.scope_filter
    assert first_config.collection_name != second_config.collection_name
    assert "tenant-a" in first_config.scope_filter and "tenant-b" in second_config.scope_filter


def test_shared_api_server_scope_is_explicit_and_ignores_request_scope(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    config_path = plugin_config_path()
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        "endpoint: https://unit-test\n"
        "tenant: sim\n"
        "workspace: shared\n"
        "knowledge_base_id: company-docs\n"
        "shared_api_server_scope: true\n",
        encoding="utf-8",
    )

    from gateway.session_context import clear_session_vars, set_session_vars

    tokens = set_session_vars(
        platform="api_server",
        session_metadata={
            "knowledge_base": {
                "tenant": "forged-tenant",
                "workspace": "forged-workspace",
                "knowledge_base_id": "forged-kb",
            }
        },
    )
    config = load_runtime_config()
    clear_session_vars(tokens)

    assert config.tenant == "sim"
    assert config.workspace == "shared"
    assert config.knowledge_base_id == "company-docs"
    assert "forged" not in config.scope_filter


def test_invalid_numeric_config_uses_safe_defaults(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    path = plugin_config_path()
    path.parent.mkdir(parents=True)
    path.write_text(
        "chunk_size: not-a-number\nchunk_overlap: []\nscore_threshold: impossible\ntop_k: -99\ntimeout_seconds: 999999\nshared_api_server_scope: enabled\nembedding:\n  dimension: -2\n  batch_size: 999\n",
        encoding="utf-8",
    )

    config = load_config()
    assert config.chunk_size == 1200
    assert config.chunk_overlap == 160
    assert config.score_threshold == 0.35
    assert config.top_k == 1
    assert config.timeout_seconds == 300
    assert config.embedding_dimension == 1024
    assert config.embedding_batch_size == 10
    assert config.shared_api_server_scope is False


def test_embedding_timeout_is_bounded_to_two_live_calls(monkeypatch):
    import plugins.knowledge_base.dashvector.embeddings as embeddings_module

    blocker = threading.Event()
    starts = 0
    starts_lock = threading.Lock()

    def blocked():
        nonlocal starts
        with starts_lock:
            starts += 1
        blocker.wait()

    monkeypatch.setattr(embeddings_module, "_EMBEDDING_SLOTS", threading.BoundedSemaphore(2))
    with pytest.raises(TimeoutError):
        embeddings_module._bounded_call(blocked, timeout_seconds=1)
    with pytest.raises(TimeoutError):
        embeddings_module._bounded_call(blocked, timeout_seconds=1)
    with pytest.raises(TimeoutError):
        embeddings_module._bounded_call(blocked, timeout_seconds=1)
    assert starts == 2
    blocker.set()


def test_plugin_registers_only_read_only_model_search_surface():
    from plugins.knowledge_base.dashvector import register

    class Context:
        def __init__(self):
            self.tools = []
            self.cli = []
            self.commands = []

        def register_tool(self, **kwargs):
            self.tools.append(kwargs)

        def register_cli_command(self, **kwargs):
            self.cli.append(kwargs)

        def register_command(self, *args, **kwargs):
            self.commands.append((args, kwargs))

    ctx = Context()
    register(ctx)
    assert [tool["name"] for tool in ctx.tools] == ["kb_search"]
    assert ctx.cli[0]["name"] == "kb"
    assert ctx.commands[0][0][0] == "kb"
