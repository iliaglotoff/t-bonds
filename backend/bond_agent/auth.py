from __future__ import annotations

import json
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from contextlib import contextmanager

from .database import connect_postgres, connect_sqlite


USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,40}$")
PASSWORD_MIN_LENGTH = 10
ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{3,128}$")
# Счета реального контура T‑Invest — не UUID, а короткие буквенно‑цифровые идентификаторы.
PRODUCTION_ACCOUNT_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
PBKDF2_ITERATIONS = 600_000
SESSION_TTL_SECONDS = 60 * 60 * 24 * 30
_DUMMY_PASSWORD_HASH = (
    "pbkdf2_sha256$600000$00112233445566778899aabbccddeeff$"
    "968c22c80534562bcc4b1fe5935fe2041b84b9e4d396a5f5b1cd62a04986994c"
)


class AuthError(ValueError):
    pass


@dataclass(frozen=True)
class User:
    user_id: str
    username: str
    created_at: float


@dataclass(frozen=True)
class SessionContext:
    user: User
    trading_mode: str
    sandbox_account_id: str
    production_account_id: str
    preferred_model: str


@dataclass(frozen=True)
class AuthSession:
    token: str
    user: User
    expires_at: float


def normalize_username(value: str) -> str:
    return value.strip().lower()


def validate_username(value: str) -> str:
    username = normalize_username(value)
    if not USERNAME_RE.fullmatch(username):
        raise AuthError(
            "Логин: 3–40 символов, только латинские буквы, цифры, точка, дефис и подчёркивание."
        )
    return username


def validate_password(value: str) -> None:
    if len(value) < PASSWORD_MIN_LENGTH:
        raise AuthError(f"Пароль должен содержать не меньше {PASSWORD_MIN_LENGTH} символов.")
    if len(value) > 256:
        raise AuthError("Пароль слишком длинный.")


def hash_password(password: str) -> str:
    validate_password(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return (
        f"pbkdf2_sha256${PBKDF2_ITERATIONS}$"
        f"{salt.hex()}${digest.hex()}"
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations_raw, salt_hex, digest_hex = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_raw)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (TypeError, ValueError):
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(actual, expected)


class AuthStore:
    def __init__(self, path: Path, dsn: str | None = None) -> None:
        self.path = path
        self.dsn = dsn
        if dsn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connect(self):
        if self.dsn is not None:
            with connect_postgres(self.dsn) as connection:
                yield connection
        else:
            with connect_sqlite(self.path) as connection:
                self._secure_database_files()
                yield connection

    def _secure_database_files(self) -> None:
        """Keep password hashes and session records private to the service account."""
        for path in (
            self.path,
            Path(f"{self.path}-wal"),
            Path(f"{self.path}-shm"),
        ):
            if path.exists():
                path.chmod(0o600)

    def _initialize(self) -> None:
        with self._connect() as connection:
            if self.dsn is not None:
                connection.execute("BEGIN IMMEDIATE")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    failed_attempts INTEGER NOT NULL DEFAULT 0,
                    locked_until REAL NOT NULL DEFAULT 0,
                    is_active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS user_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    created_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_preferences (
                    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
                    preferred_model TEXT NOT NULL DEFAULT '',
                    sandbox_account_id TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_sandbox_accounts (
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    account_id TEXT NOT NULL UNIQUE,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (user_id, account_id)
                );

                CREATE TABLE IF NOT EXISTS sandbox_provisioning (
                    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
                    account_name TEXT NOT NULL UNIQUE,
                    attempted INTEGER NOT NULL DEFAULT 0,
                    lease_until REAL NOT NULL DEFAULT 0,
                    retry_after REAL NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS user_state (
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, name)
                );

                CREATE INDEX IF NOT EXISTS idx_user_sessions_user_id
                ON user_sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_user_sessions_expires_at
                ON user_sessions(expires_at);

                CREATE TABLE IF NOT EXISTS weekly_push_clock (
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    inn TEXT NOT NULL, due_at REAL NOT NULL, PRIMARY KEY(user_id,inn)
                );
                CREATE TABLE IF NOT EXISTS alert_worker_status (
                    name TEXT PRIMARY KEY, seen_at REAL NOT NULL, push_ready INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS alert_checks (
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    account_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    due_at REAL NOT NULL, lease_until REAL NOT NULL, last_success REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, account_id)
                );
                CREATE TABLE IF NOT EXISTS alert_events (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    account_id TEXT NOT NULL, kind TEXT NOT NULL, subject TEXT NOT NULL,
                    created_at REAL NOT NULL, payload TEXT NOT NULL,
                    resolved INTEGER NOT NULL DEFAULT 0, dismissed_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS alert_events_account ON alert_events(user_id,account_id,created_at);
                CREATE TABLE IF NOT EXISTS push_devices (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    session_hash TEXT NOT NULL REFERENCES user_sessions(token_hash) ON DELETE CASCADE,
                    token TEXT NOT NULL, environment TEXT NOT NULL,
                    UNIQUE (token, environment)
                );
                CREATE INDEX IF NOT EXISTS push_devices_user ON push_devices(user_id);
                CREATE TABLE IF NOT EXISTS alert_outbox (
                    id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES alert_events(id) ON DELETE CASCADE,
                    device_id TEXT NOT NULL REFERENCES push_devices(id) ON DELETE CASCADE,
                    due_at REAL NOT NULL, lease_until REAL NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
                    UNIQUE (event_id, device_id)
                );
                CREATE INDEX IF NOT EXISTS alert_outbox_due ON alert_outbox(status,due_at);
                """
            )
            if "last_error" not in self._columns(connection, "sandbox_provisioning"):
                connection.execute("ALTER TABLE sandbox_provisioning ADD COLUMN last_error TEXT NOT NULL DEFAULT ''")
            preference_columns = self._columns(connection, "user_preferences")
            if "sandbox_account_id" not in preference_columns:
                connection.execute(
                    "ALTER TABLE user_preferences "
                    "ADD COLUMN sandbox_account_id TEXT NOT NULL DEFAULT ''"
                )
            # Режим торговли и счёт реального контура: у каждого пользователя свои, по умолчанию — тестовый контур.
            if "trading_mode" not in preference_columns:
                connection.execute(
                    "ALTER TABLE user_preferences "
                    "ADD COLUMN trading_mode TEXT NOT NULL DEFAULT 'sandbox'"
                )
            if "production_account_id" not in preference_columns:
                connection.execute(
                    "ALTER TABLE user_preferences "
                    "ADD COLUMN production_account_id TEXT NOT NULL DEFAULT ''"
                )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS user_production_accounts (
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    account_id TEXT NOT NULL UNIQUE,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (user_id, account_id)
                )
                """
            )

    def _columns(self, connection, table: str) -> set[str]:
        if self.dsn is None:
            return {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        return {row["column_name"] for row in connection.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=?",
            (table,),
        )}

    def register(self, username: str, password: str) -> User:
        normalized = validate_username(username)
        password_hash = hash_password(password)
        created_at = time.time()
        user_id = uuid.uuid4().hex
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO users(user_id, username, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (user_id, normalized, password_hash, created_at),
                )
                connection.execute(
                    "INSERT INTO sandbox_provisioning(user_id, account_name) VALUES (?, ?)",
                    (user_id, "T-Bonds auto " + uuid.uuid4().hex),
                )
        except sqlite3.IntegrityError as exc:
            raise AuthError("Такой логин уже зарегистрирован.") from exc
        return User(user_id=user_id, username=normalized, created_at=created_at)

    def authenticate(self, username: str, password: str) -> AuthSession | None:
        normalized = normalize_username(username)
        now = time.time()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE username = ?" + (" FOR UPDATE" if self.dsn is not None else ""),
                (normalized,),
            ).fetchone()
            if row is None:
                verify_password(password, _DUMMY_PASSWORD_HASH)
                return None
            if not bool(row["is_active"]):
                return None
            if float(row["locked_until"]) > now:
                raise AuthError("Слишком много попыток. Повторите вход через 15 минут.")
            if not verify_password(password, str(row["password_hash"])):
                failed_attempts = int(row["failed_attempts"]) + 1
                locked_until = now + 900 if failed_attempts >= 5 else 0
                connection.execute(
                    "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE user_id = ?",
                    (failed_attempts, locked_until, row["user_id"]),
                )
                return None

            connection.execute(
                "UPDATE users SET failed_attempts = 0, locked_until = 0 WHERE user_id = ?",
                (row["user_id"],),
            )
            token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            expires_at = now + SESSION_TTL_SECONDS
            connection.execute("DELETE FROM user_sessions WHERE expires_at <= ?", (now,))
            connection.execute(
                """
                INSERT INTO user_sessions(token_hash, user_id, created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (token_hash, row["user_id"], now, now, expires_at),
            )
            user = User(
                user_id=str(row["user_id"]),
                username=str(row["username"]),
                created_at=float(row["created_at"]),
            )
            return AuthSession(token=token, user=user, expires_at=expires_at)

    def validate_session(self, token: str) -> User | None:
        context = self.session_context(token)
        return context.user if context else None

    def session_context(self, token: str) -> SessionContext | None:
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = time.time()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT u.user_id, u.username, u.created_at, u.is_active, s.expires_at,
                       p.trading_mode, p.sandbox_account_id, p.production_account_id, p.preferred_model
                FROM user_sessions s
                JOIN users u ON u.user_id = s.user_id
                LEFT JOIN user_preferences p ON p.user_id = u.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if row is None or not bool(row["is_active"]) or float(row["expires_at"]) <= now:
                connection.execute("DELETE FROM user_sessions WHERE token_hash = ?", (token_hash,))
                return None
            connection.execute(
                "UPDATE user_sessions SET last_seen_at = ?, expires_at = ? WHERE token_hash = ?",
                (now, now + SESSION_TTL_SECONDS, token_hash),
            )
            return SessionContext(
                user=User(str(row["user_id"]), str(row["username"]), float(row["created_at"])),
                trading_mode="production" if row["trading_mode"] == "production" else "sandbox",
                sandbox_account_id=row["sandbox_account_id"] or "",
                production_account_id=row["production_account_id"] or "",
                preferred_model=row["preferred_model"] or "",
            )

    def logout(self, token: str) -> None:
        if not token:
            return
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self._connect() as connection:
            connection.execute("DELETE FROM user_sessions WHERE token_hash = ?", (token_hash,))

    def user_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS count FROM users").fetchone()
        return int(row["count"] if row else 0)

    def get_preferred_model(self, user_id: str) -> str:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT preferred_model FROM user_preferences WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return str(row["preferred_model"] if row else "")

    def set_preferred_model(self, user_id: str, model: str) -> None:
        normalized = model.strip()
        if not normalized or len(normalized) > 200:
            raise AuthError("Некорректное название модели.")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO user_preferences(user_id, preferred_model, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    preferred_model = excluded.preferred_model,
                    updated_at = excluded.updated_at
                """,
                (user_id, normalized, time.time()),
            )

    def get_sandbox_account(self, user_id: str) -> str:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT sandbox_account_id FROM user_preferences WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return str(row["sandbox_account_id"] if row else "")

    def set_sandbox_account(self, user_id: str, account_id: str) -> None:
        normalized = account_id.strip()
        if not ACCOUNT_ID_RE.fullmatch(normalized):
            raise AuthError("Некорректный идентификатор счёта.")
        with self._connect() as connection:
            assigned = connection.execute(
                """
                SELECT 1 FROM user_sandbox_accounts
                WHERE user_id = ? AND account_id = ?
                """,
                (user_id, normalized),
            ).fetchone()
            if assigned is None:
                raise AuthError("Счёт не привязан к этому пользователю.")
            connection.execute(
                """
                INSERT INTO user_preferences(user_id, sandbox_account_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    sandbox_account_id = excluded.sandbox_account_id,
                    updated_at = excluded.updated_at
                """,
                (user_id, normalized, time.time()),
            )

    def assign_sandbox_account(self, user_id: str, account_id: str) -> None:
        normalized = account_id.strip()
        if not ACCOUNT_ID_RE.fullmatch(normalized):
            raise AuthError("Некорректный идентификатор счёта.")
        try:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO user_sandbox_accounts(user_id, account_id, created_at)
                    VALUES (?, ?, ?) ON CONFLICT DO NOTHING
                    """,
                    (user_id, normalized, time.time()),
                )
                owner = connection.execute(
                    "SELECT user_id FROM user_sandbox_accounts WHERE account_id = ?",
                    (normalized,),
                ).fetchone()
                if owner is None or str(owner["user_id"]) != user_id:
                    raise AuthError("Этот счёт уже привязан к другому пользователю.")
        except sqlite3.IntegrityError as exc:
            raise AuthError("Не удалось привязать счёт к пользователю.") from exc

    def list_sandbox_accounts(self, user_id: str) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT account_id FROM user_sandbox_accounts
                WHERE user_id = ? ORDER BY created_at
                """,
                (user_id,),
            ).fetchall()
        return [str(row["account_id"]) for row in rows]

    # ---------- режим торговли и счета реального контура ----------

    def _preference(self, user_id: str, column: str) -> str:
        with self._connect() as connection:
            row = connection.execute(f"SELECT {column} FROM user_preferences WHERE user_id = ?", (user_id,)).fetchone()
        return str(row[column] if row else "")

    def _set_preference(self, connection, user_id: str, column: str, value: str) -> None:
        connection.execute(
            f"""
            INSERT INTO user_preferences(user_id, {column}, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET {column} = excluded.{column}, updated_at = excluded.updated_at
            """,
            (user_id, value, time.time()),
        )

    def get_trading_mode(self, user_id: str) -> str:
        """«sandbox» или «production»; без записи — тестовый контур."""
        return "production" if self._preference(user_id, "trading_mode") == "production" else "sandbox"

    def set_trading_mode(self, user_id: str, mode: str) -> None:
        if mode not in {"sandbox", "production"}:
            raise AuthError("Неизвестный режим торговли.")
        with self._connect() as connection:
            self._set_preference(connection, user_id, "trading_mode", mode)

    def get_production_account(self, user_id: str) -> str:
        return self._preference(user_id, "production_account_id")

    def list_production_accounts(self, user_id: str) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT account_id FROM user_production_accounts WHERE user_id = ? ORDER BY created_at", (user_id,)
            ).fetchall()
        return [str(row["account_id"]) for row in rows]

    def assign_production_account(self, user_id: str, account_id: str) -> None:
        normalized = account_id.strip()
        if not PRODUCTION_ACCOUNT_ID_RE.fullmatch(normalized):
            raise AuthError("Некорректный идентификатор счёта.")
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO user_production_accounts(user_id, account_id, created_at) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                    (user_id, normalized, time.time()),
                )
                owner = connection.execute(
                    "SELECT user_id FROM user_production_accounts WHERE account_id = ?", (normalized,)
                ).fetchone()
                if owner is None or str(owner["user_id"]) != user_id:
                    raise AuthError("Этот счёт уже привязан к другому пользователю.")
        except sqlite3.IntegrityError as exc:
            raise AuthError("Не удалось привязать счёт к пользователю.") from exc

    def set_production_account(self, user_id: str, account_id: str) -> None:
        normalized = account_id.strip()
        if not PRODUCTION_ACCOUNT_ID_RE.fullmatch(normalized):
            raise AuthError("Некорректный идентификатор счёта.")
        with self._connect() as connection:
            assigned = connection.execute(
                "SELECT 1 FROM user_production_accounts WHERE user_id = ? AND account_id = ?", (user_id, normalized)
            ).fetchone()
            if assigned is None:
                raise AuthError("Счёт не привязан к этому пользователю.")
            self._set_preference(connection, user_id, "production_account_id", normalized)

    def users_with_selected_account(self) -> list[tuple[str, str]]:
        """Пары (пользователь, выбранный счёт) для фоновой сверки портфеля.

        Только активные пользователи с действующей сессией: остальным ленту агента показать некому.
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT p.user_id, p.sandbox_account_id FROM user_preferences p
                JOIN users u ON u.user_id = p.user_id
                WHERE u.is_active = 1 AND p.sandbox_account_id != ''
                  AND EXISTS (SELECT 1 FROM user_sessions s WHERE s.user_id = p.user_id AND s.expires_at > ?)
                ORDER BY u.created_at
                """,
                (time.time(),),
            ).fetchall()
        return [(str(row["user_id"]), str(row["sandbox_account_id"])) for row in rows]

    def production_owner_account(self, owner_username: str) -> tuple[str, str] | None:
        """Владелец боевого счёта и выбранный им счёт — для фоновой сверки.

        Только если владелец сам работает в боевом режиме, счёт привязан к нему и у него есть действующая сессия.
        """
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT u.user_id, p.production_account_id FROM users u
                JOIN user_preferences p ON p.user_id = u.user_id
                JOIN user_production_accounts a ON a.user_id = u.user_id AND a.account_id = p.production_account_id
                WHERE u.is_active = 1 AND lower(u.username) = ? AND p.trading_mode = 'production'
                  AND EXISTS (SELECT 1 FROM user_sessions s WHERE s.user_id = u.user_id AND s.expires_at > ?)
                """,
                (owner_username.strip().lower(), time.time()),
            ).fetchone()
        return (str(row["user_id"]), str(row["production_account_id"])) if row else None


    def read_state(self, user_id: str, name: str = "profile") -> dict:
        with self._connect() as connection:
            row = connection.execute("SELECT payload, revision, updated_at FROM user_state WHERE user_id=? AND name=?", (user_id, name)).fetchone()
        return {"state": json.loads(row["payload"]) if row else None, "revision": int(row["revision"]) if row else 0, "updated_at": float(row["updated_at"]) if row else 0}

    def write_state(self, user_id: str, state: dict, revision: int, name: str = "profile") -> int:
        payload = json.dumps(state, ensure_ascii=False, allow_nan=False)
        if len(payload.encode()) > 2_000_000:
            raise AuthError("Состояние превышает допустимый размер")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT revision FROM user_state WHERE user_id=? AND name=?", (user_id, name)).fetchone()
            current = int(row["revision"]) if row else 0
            if current != revision:
                raise AuthError("Состояние изменилось на другом устройстве")
            connection.execute("INSERT INTO user_state(user_id,name,payload,revision,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(user_id,name) DO UPDATE SET payload=excluded.payload,revision=excluded.revision,updated_at=excluded.updated_at", (user_id, name, payload, current + 1, time.time()))
        return current + 1

    def update_chat_rebalance(self, user_id: str, account_id: str, event: dict, *, remember: bool = True) -> None:
        """Keep linked plan outcomes in saved history, with a new chat revision."""
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT payload,revision FROM user_state WHERE user_id=? AND name='chat'", (user_id,)).fetchone()
            if not row:
                return
            state = json.loads(row["payload"])
            changed = False
            for message in state.get("messages", []):
                plan = message.get("rebalance")
                if plan and plan.get("account_id") == account_id and plan["event"]["id"] == event["id"] and plan["event"] != event:
                    plan["event"] = event
                    changed = True
            if not changed:
                return
            if remember and event["status"] in {"confirmed", "partial", "failed", "dismissed"}:
                text = event["text"] if event["status"] != "dismissed" else "План ребалансировки закрыт. Ранее отправленные заявки следует проверить в истории."
                state.setdefault("context", []).append({"role": "assistant", "content": text})
            connection.execute("UPDATE user_state SET payload=?,revision=?,updated_at=? WHERE user_id=? AND name='chat'",
                               (json.dumps(state, ensure_ascii=False), int(row["revision"]) + 1, time.time(), user_id))

    def append_chat_attachment(self, user_id: str, message: dict, *, epoch: str | None) -> dict | None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT payload,revision FROM user_state WHERE user_id=? AND name='chat'", (user_id,),
            ).fetchone()
            state = json.loads(row["payload"]) if row else {"messages": [], "context": []}
            if state.get("attachment_epoch") != epoch:
                return None
            messages = state["messages"]
            for existing in messages:
                if existing["id"] == message["id"] and existing.get("attachment"):
                    return existing
            state["messages"] = [*messages[-999:], message]
            if focus := state.get("focus"):
                focus.pop("document_id", None)
            connection.execute(
                "INSERT INTO user_state(user_id,name,payload,revision,updated_at) VALUES(?,'chat',?,?,?) "
                "ON CONFLICT(user_id,name) DO UPDATE SET payload=excluded.payload,revision=excluded.revision,"
                "updated_at=excluded.updated_at",
                (user_id, json.dumps(state, ensure_ascii=False), int(row["revision"]) + 1 if row else 1, time.time()),
            )
        return message

    def append_chat(self, user_id: str, text: str, reply: dict, context: list, *, focus: dict | None = None) -> None:
        # Serialize appends in SQLite so concurrent requests cannot lose an exchange.
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT payload,revision FROM user_state WHERE user_id=? AND name='chat'", (user_id,)).fetchone()
            state = json.loads(row["payload"]) if row else {"messages": []}
            now = time.time()
            messages = state["messages"] + [
                {"id": str(uuid.uuid4()), "me": True, "text": text, "created_at": now},
                {"id": str(uuid.uuid4()), "me": False, "text": reply["reply"], "created_at": now, "events": reply.get("events", []), "table": reply.get("table"), "basket": reply.get("basket"),
                 # Карточка поручения остаётся под ответом и после перезапуска приложения.
                 "instruction": reply.get("instruction"), "rebalance": reply.get("rebalance")},
            ]
            order = reply.get("order")
            if order and order["status"] in {"pending", "failed"}:
                order_id = order["request_id"]
                if not any(message.get("order_id") == order_id for message in messages[:-2]):
                    messages[-1]["order_id"] = order_id
            messages = messages[-1000:]
            state = {**state, "messages": messages, "context": context}
            if focus is not None:
                state["focus"] = focus
            while len(json.dumps(state).encode()) > 2_000_000 and len(messages) > 2:
                del messages[:2]
            connection.execute("INSERT INTO user_state(user_id,name,payload,revision,updated_at) VALUES(?,'chat',?,?,?) ON CONFLICT(user_id,name) DO UPDATE SET payload=excluded.payload,revision=excluded.revision,updated_at=excluded.updated_at", (user_id, json.dumps(state, ensure_ascii=False), int(row["revision"]) + 1 if row else 1, now))
