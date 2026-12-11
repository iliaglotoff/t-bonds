"""Bounded source cache and durable background-indexing outbox. No private account data."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import time
import weakref
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Awaitable, Callable

_LOOP_LOCKS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def source_key(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


class SourceCache:
    def __init__(self, path: Path = Path("data/source_cache.sqlite3")) -> None:
        self.path = path
        self._ready = False

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            if not self._ready:
                connection.executescript("""
                    PRAGMA journal_mode=WAL;
                    CREATE TABLE IF NOT EXISTS sources (
                        key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched REAL NOT NULL, expires REAL NOT NULL);
                    CREATE TABLE IF NOT EXISTS observations (
                        namespace TEXT NOT NULL, url TEXT NOT NULL, payload TEXT NOT NULL,
                        digest TEXT NOT NULL, indexed_digest TEXT, updated REAL NOT NULL,
                        retry REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY(namespace, url));
                """)
                self.path.chmod(0o600)
                self._ready = True
            with connection:
                yield connection
        finally:
            connection.close()

    def read(self, key: str, *, max_age: float | None = None) -> Any | None:
        now = time.time()
        with self.connect() as db:
            row = db.execute("SELECT payload,fetched FROM sources WHERE key=? AND expires>?", (key, now)).fetchone()
        if row is None or (max_age is not None and now - row["fetched"] >= max_age):
            return None
        return json.loads(row["payload"])

    def write(self, key: str, payload: Any, ttl: float) -> None:
        encoded = json.dumps(payload, ensure_ascii=False)
        if len(encoded.encode()) > 16_000_000:
            return
        now = time.time()
        with self.connect() as db:
            db.execute("DELETE FROM sources WHERE expires<=?", (now,))
            db.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?,?)", (key, encoded, now, now + ttl))
            # Limit logical cache size; remove oldest entries before the next request.
            rows = db.execute("SELECT key,length(CAST(payload AS BLOB)) size FROM sources ORDER BY fetched DESC").fetchall()
            total = 0
            for i, row in enumerate(rows):
                total += row["size"]
                if i >= 128 or total > 64_000_000:
                    db.execute("DELETE FROM sources WHERE key=?", (row["key"],))

    async def get_or_load(
        self, key: str, loader: Callable[[], Awaitable[Any]], *,
        ttl: float | Callable[[Any], float], cacheable=lambda value: True,
        max_age: float | None = None,
    ):
        async def read_cached():
            try:
                return await asyncio.to_thread(self.read, key, max_age=max_age)
            except (OSError, sqlite3.Error, ValueError):
                return None

        # A reader that accepts the current snapshot can continue during a refresh.
        cached = await read_cached()
        if cached is not None:
            return cached
        # A lock (rather than a detached loader task) keeps an MCP connection's
        # lifetime with its owner, even when a waiting HTTP client disconnects.
        registry = _LOOP_LOCKS.setdefault(asyncio.get_running_loop(), weakref.WeakValueDictionary())
        lock_key = (str(self.path.absolute()), key)
        lock = registry.get(lock_key)
        if lock is None:
            lock = asyncio.Lock(); registry[lock_key] = lock
        async with lock:
            cached = await read_cached()
            if cached is not None:
                return cached
            value = await loader()
            if cacheable(value):
                try:
                    await asyncio.to_thread(self.write, key, value, ttl(value) if callable(ttl) else ttl)
                except (OSError, sqlite3.Error):
                    pass # An unavailable optional cache never prevents a live read.
            return value

    def enqueue(self, namespace: str, document: dict) -> bool:
        encoded = json.dumps(document, ensure_ascii=False, sort_keys=True)
        if len(encoded.encode()) > 100_000:
            return False
        digest = source_key(document)
        with self.connect() as db:
            row = db.execute("SELECT digest,updated FROM observations WHERE namespace=? AND url=?", (namespace, document["url"])).fetchone()
            # Identical content needs a periodic timestamp refresh, not a new embedding on every hit.
            if row and row["digest"] == digest and time.time() - row["updated"] < 3600:
                return True
            db.execute("""INSERT INTO observations(namespace,url,payload,digest,updated) VALUES(?,?,?,?,?)
                ON CONFLICT(namespace,url) DO UPDATE SET payload=excluded.payload,digest=excluded.digest,
                indexed_digest=NULL,updated=excluded.updated,retry=0,attempts=0""",
                (namespace, document["url"], encoded, digest, time.time()))
            db.execute("""DELETE FROM observations WHERE rowid IN (
                SELECT rowid FROM observations ORDER BY updated DESC LIMIT -1 OFFSET 256)""")
        return True

    def next_observation(self, namespace: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("""SELECT * FROM observations WHERE namespace=?
                AND (indexed_digest IS NULL OR indexed_digest!=digest) AND retry<=? ORDER BY updated LIMIT 1""", (namespace, time.time())).fetchone()
        return dict(row) if row else None

    def finish_observation(self, job: dict, success: bool) -> None:
        with self.connect() as db:
            if success:
                db.execute("UPDATE observations SET indexed_digest=digest,attempts=0 WHERE namespace=? AND url=? AND digest=?", (job["namespace"], job["url"], job["digest"]))
            else:
                delay = min(300, 30 * 2 ** min(job["attempts"], 4))
                db.execute("UPDATE observations SET retry=?,attempts=attempts+1 WHERE namespace=? AND url=? AND digest=?", (time.time() + delay, job["namespace"], job["url"], job["digest"]))


def index_namespace(index) -> str:
    return source_key(index.qdrant_url, index.collection, index.embedding_model)


async def index_observations(cache: SourceCache, index) -> None:
    """One writer per API process; durable pending work survives restart."""
    namespace = index_namespace(index)
    logger = logging.getLogger(__name__)
    while True:
        try:
            job = await asyncio.to_thread(cache.next_observation, namespace)
            if job is None:
                await asyncio.sleep(0.5)
                continue
            try:
                document = json.loads(job["payload"])
                # Acquisition date remains explicit inside retrieved source text.
                document["text"] = time.strftime("Получено: %Y-%m-%d %H:%M:%S UTC\n", time.gmtime(job["updated"])) + document["text"]
                await asyncio.to_thread(index.index_document, **document)
            except Exception:
                logger.warning("Background source indexing deferred", exc_info=False)
                await asyncio.to_thread(cache.finish_observation, job, False)
            else:
                await asyncio.to_thread(cache.finish_observation, job, True)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Source indexing queue unavailable", exc_info=False)
            await asyncio.sleep(5)
