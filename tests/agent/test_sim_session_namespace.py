"""SIM API-server session storage namespace guards."""

from hermes_constants import (
    derive_session_storage_namespace,
    get_personal_state_dir,
    get_session_storage_namespace,
    get_skills_dir,
    set_session_storage_namespace,
)
from tools.memory_tool import MemoryStore, get_memory_dir


def test_non_sim_session_uses_base_hermes_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    set_session_storage_namespace(
        derive_session_storage_namespace(session_key="telegram:dm:123")
    )
    try:
        assert get_session_storage_namespace() is None
        assert get_personal_state_dir() == tmp_path
        assert get_skills_dir() == tmp_path / "skills"
        assert get_memory_dir() == tmp_path / "memories"
    finally:
        set_session_storage_namespace(None)


def test_sim_metadata_scopes_memory_and_skills_by_user(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    namespace = derive_session_storage_namespace(
        session_key="sim:org:org-1:user:user-a",
        session_metadata={"sim": {"organizationId": "org-1", "userId": "user-a"}},
    )
    set_session_storage_namespace(namespace)
    try:
        assert get_session_storage_namespace() == "sim_org_org-1_user_user-a"
        assert get_personal_state_dir() == tmp_path / "session_state" / namespace
        assert get_skills_dir() == tmp_path / "session_state" / namespace / "skills"
        assert get_memory_dir() == tmp_path / "session_state" / namespace / "memories"
    finally:
        set_session_storage_namespace(None)


def test_sim_memory_does_not_cross_users(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))

    namespace = derive_session_storage_namespace(
        session_key="sim:org:org-1:user:user-a",
        session_metadata={"sim": {"organizationId": "org-1", "userId": "user-a"}},
    )
    set_session_storage_namespace(namespace)
    try:
        store_a = MemoryStore()
        store_a.load_from_disk()
        store_a.add("user", "User A prefers terse summaries.")
    finally:
        set_session_storage_namespace(None)

    namespace = derive_session_storage_namespace(
        session_key="sim:org:org-1:user:user-b",
        session_metadata={"sim": {"organizationId": "org-1", "userId": "user-b"}},
    )
    set_session_storage_namespace(namespace)
    try:
        store_b = MemoryStore()
        store_b.load_from_disk()
        assert store_b.user_entries == []
    finally:
        set_session_storage_namespace(None)
