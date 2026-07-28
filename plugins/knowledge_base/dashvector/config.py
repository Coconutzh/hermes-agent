"""Plugin-local configuration and scope derivation.

All behavioural settings live in a plugin YAML file under the active
HERMES_HOME. Credentials are read exclusively from that profile's .env.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import re
from typing import Any

import yaml

from hermes_constants import get_env_path, get_hermes_home


CONFIG_RELATIVE_PATH = Path("plugins") / "knowledge-base" / "dashvector.yaml"
_SAFE_NAME = re.compile(r"[^a-z0-9-]+")


def plugin_config_path() -> Path:
    return get_hermes_home() / CONFIG_RELATIVE_PATH


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _bounded_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        return min(maximum, max(minimum, int(value)))
    except (TypeError, ValueError):
        return default


def _bounded_float(value: Any, default: float, *, minimum: float, maximum: float) -> float:
    try:
        return min(maximum, max(minimum, float(value)))
    except (TypeError, ValueError):
        return default


def _strict_bool(value: Any, default: bool = False) -> bool:
    return value if isinstance(value, bool) else default


def _validated_dimension(value: Any, default: int = 1024) -> int:
    try:
        dimension = int(value)
    except (TypeError, ValueError):
        return default
    return dimension if 128 <= dimension <= 8192 else default


def _safe_part(value: str) -> str:
    clean = _SAFE_NAME.sub("-", value.lower()).strip("-")
    return clean or "default"


def _quote_filter(value: str) -> str:
    return value.replace("'", "''")


@dataclass(frozen=True)
class KnowledgeBaseConfig:
    endpoint: str = ""
    collection: str = "hermes-kb"
    tenant: str = "default"
    workspace: str = "default"
    knowledge_base_id: str = "default"
    shared_api_server_scope: bool = False
    allowed_paths: tuple[Path, ...] = ()
    max_file_bytes: int = 50 * 1024 * 1024
    chunk_size: int = 1200
    chunk_overlap: int = 160
    batch_size: int = 10
    top_k: int = 6
    score_threshold: float = 0.35
    timeout_seconds: int = 30
    embedding_model: str = "text-embedding-v4"
    embedding_dimension: int = 1024
    embedding_batch_size: int = 10
    ingestion_version: str = "v1"

    @property
    def profile_scope(self) -> str:
        # The active Hermes profile location is the authority boundary. Hashing
        # avoids leaking its absolute path into DashVector metadata or logs.
        home_hash = sha256(str(get_hermes_home().resolve()).encode("utf-8")).hexdigest()[:16]
        return f"profile-{home_hash}"

    @property
    def collection_name(self) -> str:
        suffix = sha256(
            f"{self.profile_scope}:{self.tenant}:{self.workspace}:{self.knowledge_base_id}".encode("utf-8")
        ).hexdigest()[:12]
        base = _safe_part(self.collection)[:48]
        return f"{base}-{suffix}"

    @property
    def scope_filter(self) -> str:
        return " AND ".join(
            (
                f"profile_scope = '{_quote_filter(self.profile_scope)}'",
                f"tenant = '{_quote_filter(self.tenant)}'",
                f"workspace = '{_quote_filter(self.workspace)}'",
                f"knowledge_base_id = '{_quote_filter(self.knowledge_base_id)}'",
            )
        )

    def metadata_scope(self) -> dict[str, str]:
        return {
            "profile_scope": self.profile_scope,
            "tenant": self.tenant,
            "workspace": self.workspace,
            "knowledge_base_id": self.knowledge_base_id,
        }


def load_config() -> KnowledgeBaseConfig:
    path = plugin_config_path()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"Cannot read knowledge-base configuration: {type(exc).__name__}") from exc
    raw = _mapping(raw)
    embedding = _mapping(raw.get("embedding"))
    paths = raw.get("allowed_paths") or []
    if not isinstance(paths, list):
        paths = []
    return KnowledgeBaseConfig(
        endpoint=str(raw.get("endpoint") or "").strip().rstrip("/"),
        collection=str(raw.get("collection") or "hermes-kb").strip(),
        tenant=str(raw.get("tenant") or "default").strip() or "default",
        workspace=str(raw.get("workspace") or "default").strip() or "default",
        knowledge_base_id=str(raw.get("knowledge_base_id") or "default").strip() or "default",
        shared_api_server_scope=_strict_bool(raw.get("shared_api_server_scope")),
        allowed_paths=tuple(Path(str(item)).expanduser() for item in paths if str(item).strip()),
        max_file_bytes=_bounded_int(raw.get("max_file_bytes"), 50 * 1024 * 1024, minimum=1, maximum=1024 * 1024 * 1024),
        chunk_size=_bounded_int(raw.get("chunk_size"), 1200, minimum=64, maximum=16000),
        chunk_overlap=_bounded_int(raw.get("chunk_overlap"), 160, minimum=0, maximum=8000),
        batch_size=_bounded_int(raw.get("batch_size"), 10, minimum=1, maximum=100),
        top_k=_bounded_int(raw.get("top_k"), 6, minimum=1, maximum=20),
        score_threshold=_bounded_float(raw.get("score_threshold"), 0.35, minimum=0.0, maximum=1.0),
        timeout_seconds=_bounded_int(raw.get("timeout_seconds"), 30, minimum=1, maximum=300),
        embedding_model=str(embedding.get("model") or "text-embedding-v4").strip(),
        embedding_dimension=_validated_dimension(embedding.get("dimension")),
        embedding_batch_size=_bounded_int(embedding.get("batch_size"), 10, minimum=1, maximum=10),
        ingestion_version=str(raw.get("ingestion_version") or "v1").strip() or "v1",
    )


def load_runtime_config() -> KnowledgeBaseConfig:
    """Load config and fail closed when a Gateway turn lacks KB scope.

    The Gateway owns authentication.  It must attach this metadata before an
    agent turn begins; it is never read from model tool arguments.  A CLI/cron
    process has no session metadata and therefore retains its profile-local
    configuration for operator maintenance.
    """
    config = load_config()
    try:
        from gateway.session_context import get_session_env, get_session_metadata

        metadata = get_session_metadata({})
        platform = get_session_env("HERMES_SESSION_PLATFORM", "")
        gateway_turn = platform not in {"", "cli"}
    except Exception:
        metadata = {}
        platform = ""
        gateway_turn = False
    if not gateway_turn:
        return config
    if platform == "api_server" and config.shared_api_server_scope:
        return config
    scope = metadata.get("knowledge_base")
    if not isinstance(scope, dict):
        raise PermissionError("Gateway knowledge-base access requires authenticated knowledge_base scope metadata")
    values = {key: str(scope.get(key) or "").strip() for key in ("tenant", "workspace", "knowledge_base_id")}
    if not all(values.values()):
        raise PermissionError("Gateway knowledge-base scope is incomplete")
    return replace(config, **values)


def load_secret(name: str) -> str:
    """Read only the active profile .env; inherited process env is ignored."""
    path = get_env_path()
    if not path.exists():
        return ""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() == name:
                return value.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


def write_default_config() -> Path:
    path = plugin_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        template = {
            "endpoint": "https://your-cluster.dashvector.cn-hangzhou.aliyuncs.com",
            "collection": "hermes-kb",
            "tenant": "default",
            "workspace": "default",
            "knowledge_base_id": "default",
            "shared_api_server_scope": False,
            "allowed_paths": [],
            "max_file_bytes": 52428800,
            "chunk_size": 1200,
            "chunk_overlap": 160,
            "batch_size": 10,
            "top_k": 6,
            "score_threshold": 0.35,
            "timeout_seconds": 30,
            "embedding": {"model": "text-embedding-v4", "dimension": 1024, "batch_size": 10},
            "ingestion_version": "v1",
        }
        path.write_text(yaml.safe_dump(template, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path
