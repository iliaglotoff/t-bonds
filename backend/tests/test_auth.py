from pathlib import Path
import stat

import pytest

from bond_agent.auth import AuthError, AuthStore, verify_password
from bond_agent.config import Settings


def test_register_login_validate_and_logout(tmp_path: Path) -> None:
    store = AuthStore(tmp_path / "auth.sqlite3")

    user = store.register("Investor.One", "correct-horse-battery")
    session = store.authenticate("investor.one", "correct-horse-battery")

    assert user.username == "investor.one"
    assert session is not None
    assert store.validate_session(session.token) == user
    assert store.user_count() == 1

    store.logout(session.token)
    assert store.validate_session(session.token) is None


def test_auth_database_is_private(tmp_path: Path) -> None:
    path = tmp_path / "auth.sqlite3"
    AuthStore(path)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_preferred_model_is_saved_per_user(tmp_path: Path) -> None:
    store = AuthStore(tmp_path / "auth.sqlite3")
    first = store.register("first-user", "correct-horse-battery")
    second = store.register("second-user", "correct-horse-battery")

    store.set_preferred_model(first.user_id, "openrouter/free")

    assert store.get_preferred_model(first.user_id) == "openrouter/free"
    assert store.get_preferred_model(second.user_id) == ""


def test_sandbox_account_is_owned_and_selected_per_user(tmp_path: Path) -> None:
    store = AuthStore(tmp_path / "auth.sqlite3")
    first = store.register("first-user", "correct-horse-battery")
    second = store.register("second-user", "correct-horse-battery")
    account_id = "62c63029-8dde-4edf-8d36-05e05782c47f"

    store.assign_sandbox_account(first.user_id, account_id)
    store.set_sandbox_account(first.user_id, account_id)

    assert store.list_sandbox_accounts(first.user_id) == [account_id]
    assert store.get_sandbox_account(first.user_id) == account_id
    assert store.list_sandbox_accounts(second.user_id) == []
    with pytest.raises(AuthError, match="другому пользователю"):
        store.assign_sandbox_account(second.user_id, account_id)


def test_real_account_identifier_can_be_owned_without_uuid_shape(tmp_path: Path) -> None:
    store = AuthStore(tmp_path / "auth.sqlite3")
    user = store.register("owner", "correct-horse-battery")
    account_id = "prod-account:broker-001"

    store.assign_sandbox_account(user.user_id, account_id)
    store.set_sandbox_account(user.user_id, account_id)

    assert store.get_sandbox_account(user.user_id) == account_id


def test_rejects_duplicate_user_and_wrong_password(tmp_path: Path) -> None:
    store = AuthStore(tmp_path / "auth.sqlite3")
    store.register("investor", "correct-horse-battery")

    with pytest.raises(AuthError, match="уже зарегистрирован"):
        store.register("INVESTOR", "another-secure-password")

    assert store.authenticate("investor", "wrong-password") is None


def test_password_is_stored_as_hash(tmp_path: Path) -> None:
    store = AuthStore(tmp_path / "auth.sqlite3")
    store.register("investor", "correct-horse-battery")
    with store._connect() as connection:
        encoded = connection.execute(
            "SELECT password_hash FROM users WHERE username = ?", ("investor",)
        ).fetchone()["password_hash"]

    assert "correct-horse-battery" not in encoded
    assert verify_password("correct-horse-battery", encoded)


def test_settings_are_scoped_to_one_user() -> None:
    settings = Settings(
        openrouter_api_key="test",
        t_invest_token="test",
        user_data_root=Path("data/users"),
    )

    scoped = settings.for_user("abc123")

    assert scoped.declaration_path == Path("data/users/abc123/declaration.json")
    assert scoped.table_artifacts_dir == Path("data/users/abc123/tables")
    assert scoped.documents_dir == Path("data/documents")
    assert scoped.rag_legacy_sqlite_path == Path("data/rag.sqlite3")
    assert scoped.qdrant_collection == "bond_agent_knowledge_v1"
