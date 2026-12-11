from __future__ import annotations

import sqlite3
from collections import defaultdict
import os
from pathlib import Path

from bond_agent.rag import RAGIndex


def main() -> None:
    source = Path(os.getenv("RAG_LEGACY_SQLITE_PATH", "data/rag.sqlite3"))
    if not source.exists():
        print(f"Legacy SQLite index not found: {source}")
        return

    with sqlite3.connect(source) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT url, title, agency, content FROM rag_chunks ORDER BY url, rowid"
        ).fetchall()

    documents: dict[str, dict[str, object]] = defaultdict(
        lambda: {"title": "", "agency": "", "chunks": []}
    )
    for row in rows:
        document = documents[str(row["url"])]
        document["title"] = str(row["title"])
        document["agency"] = str(row["agency"])
        chunks = document["chunks"]
        assert isinstance(chunks, list)
        chunks.append(str(row["content"]))

    index = RAGIndex(
        qdrant_url=os.getenv("QDRANT_URL", "http://127.0.0.1:6333"),
        collection=os.getenv("QDRANT_COLLECTION", "bond_agent_knowledge_v1"),
        qdrant_api_key=os.getenv("QDRANT_API_KEY") or None,
        embedding_model=os.getenv(
            "RAG_EMBEDDING_MODEL",
            "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        ),
        embedding_dimensions=int(os.getenv("RAG_EMBEDDING_DIMENSIONS", "384")),
    )
    migrated_chunks = 0
    for url, document in documents.items():
        chunks = document["chunks"]
        assert isinstance(chunks, list)
        result = index.index_document(
            url=url,
            title=str(document["title"]),
            agency=str(document["agency"]) or None,
            text="\n\n".join(chunks),
        )
        migrated_chunks += result.chunks
        print(f"Migrated {url}: {result.chunks} vector chunks")
    print(f"Done: {len(documents)} documents, {migrated_chunks} vector chunks")


if __name__ == "__main__":
    main()
