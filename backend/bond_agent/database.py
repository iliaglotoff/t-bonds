"""DB-API adapter for the application's shared auth and user state database."""
from contextlib import closing, contextmanager
import os
import re
import sqlite3


class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params=()):
        if sql.strip() == "BEGIN IMMEDIATE":
            # Serialize the short read-modify-write sections that SQLite locked.
            return self.connection.execute("SELECT pg_advisory_xact_lock(792631108)")
        return self.connection.execute(sql.replace("?", "%s"), params)

    def executescript(self, sql):
        for statement in sql.split(";"):
            if statement.strip():
                # SQLite REAL is 64 bit; PostgreSQL REAL is only 32 bit.
                self.execute(re.sub(r"\bREAL\b", "DOUBLE PRECISION", statement))


@contextmanager
def connect_postgres(dsn):
    import psycopg
    from psycopg.rows import dict_row

    try:
        options = {}
        if not dsn and (password := os.getenv("POSTGRES_PASSWORD")):
            options["password"] = password
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5, **options) as connection:
            yield PostgresConnection(connection)
    except psycopg.IntegrityError as exc:
        raise sqlite3.IntegrityError(type(exc).__name__) from exc


@contextmanager
def connect_sqlite(path):
    with closing(sqlite3.connect(path, timeout=10)) as connection, connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        yield connection
