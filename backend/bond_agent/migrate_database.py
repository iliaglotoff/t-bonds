"""Import the application database once into an empty PostgreSQL database."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .auth import AuthStore
from .config import Settings


TABLES = (
    "users", "user_sessions", "user_preferences", "user_sandbox_accounts",
    "sandbox_provisioning", "user_production_accounts", "user_state",
    "weekly_push_clock", "alert_checks", "alert_events", "push_devices", "alert_outbox",
)


def migrate(source: Path, dsn: str) -> dict[str, int]:
    target = AuthStore(source, dsn)
    with target._connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS app_migrations (name TEXT PRIMARY KEY)")
        if db.execute("SELECT 1 FROM app_migrations WHERE name='sqlite-import-v1'").fetchone():
            return {}
        counts = {}
        if source.is_file():
            if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                raise RuntimeError("PostgreSQL already contains users. Stop and resolve the migration before importing.")
            with TemporaryDirectory(prefix="tbonds-import-") as work:
                snapshot = Path(work) / "snapshot.sqlite3"
                with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
                    with closing(sqlite3.connect(snapshot)) as copy:
                        original.backup(copy)
                legacy = AuthStore(snapshot)
                with legacy._connect() as old:
                    for table in TABLES:
                        rows = old.execute(f"SELECT * FROM {table}")
                        columns = [column[0] for column in rows.description]
                        if set(columns) - target._columns(db, table):
                            raise RuntimeError(f"Unsupported source columns in {table}.")
                        insert = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
                        count = 0
                        for row in rows:
                            db.execute(insert, tuple(row))
                            count += 1
                        actual = db.execute(f"SELECT count(*) AS total FROM {table}").fetchone()["total"]
                        if actual != count:
                            raise RuntimeError(f"Row count mismatch in {table}.")
                        counts[table] = count
        db.execute("INSERT INTO app_migrations(name) VALUES ('sqlite-import-v1')")
    return counts


def main():
    settings = Settings()
    if settings.auth_dsn is None:
        raise SystemExit("Configure PostgreSQL before migrating.")
    print("SQLite import:", migrate(settings.auth_db_path, settings.auth_dsn))


if __name__ == "__main__":
    main()
