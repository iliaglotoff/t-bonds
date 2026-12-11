from __future__ import annotations

import hashlib
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol, Sequence
from urllib.parse import quote

import httpx


@dataclass(frozen=True)
class IndexedDocument:
    url: str
    title: str
    agency: str | None
    chunks: int
    indexed_at: str


class Embedder(Protocol):
    dimensions: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class LocalFastEmbedder:
    """Lazy, local multilingual embeddings; document text never leaves the server."""

    _shared: dict[tuple[str, int], "LocalFastEmbedder"] = {}
    _shared_lock = threading.Lock()

    @classmethod
    def shared(cls, model_name: str, dimensions: int) -> "LocalFastEmbedder":
        # RAGIndex is request-scoped; the ONNX model must remain process-scoped.
        with cls._shared_lock:
            key = (model_name, dimensions)
            if key not in cls._shared:
                cls._shared[key] = cls(model_name, dimensions)
            return cls._shared[key]

    def __init__(self, model_name: str, dimensions: int) -> None:
        self.model_name = model_name
        self.dimensions = dimensions
        self._model: Any | None = None
        self._lock = threading.Lock()

    def _get_model(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    try:
                        from fastembed import TextEmbedding
                    except ImportError as exc:  # pragma: no cover - deployment guard
                        raise RuntimeError(
                            "FastEmbed не установлен. Выполните pip install 'fastembed>=0.7,<1'."
                        ) from exc
                    self._model = TextEmbedding(model_name=self.model_name, threads=2)
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._get_model()
        # Concurrent large batches can exhaust a small API server's memory.
        with self._lock:
            vectors = [vector.tolist() for vector in model.embed(texts, batch_size=8, parallel=None)]
        if vectors and len(vectors[0]) != self.dimensions:
            raise RuntimeError(
                f"Размерность модели {len(vectors[0])} не совпадает с "
                f"RAG_EMBEDDING_DIMENSIONS={self.dimensions}."
            )
        return vectors


class RAGIndex:
    """Hybrid semantic and full-text RAG index backed by Qdrant."""

    def __init__(
        self,
        *,
        qdrant_url: str,
        collection: str,
        embedding_model: str,
        embedding_dimensions: int,
        qdrant_api_key: str | None = None,
        embedder: Embedder | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.qdrant_url = qdrant_url.rstrip("/")
        self.collection = collection
        self.embedding_model = embedding_model
        self.embedding_dimensions = embedding_dimensions
        self.embedder = embedder or LocalFastEmbedder.shared(embedding_model, embedding_dimensions)
        self._text_index_ready = False
        headers = {"api-key": qdrant_api_key} if qdrant_api_key else {}
        self.client = client or httpx.Client(
            base_url=self.qdrant_url,
            headers=headers,
            timeout=httpx.Timeout(60, connect=5),
        )

    @classmethod
    def from_settings(cls, settings: Any) -> "RAGIndex":
        return cls(
            qdrant_url=settings.qdrant_url,
            collection=settings.qdrant_collection,
            qdrant_api_key=settings.qdrant_api_key,
            embedding_model=settings.rag_embedding_model,
            embedding_dimensions=settings.rag_embedding_dimensions,
        )

    @staticmethod
    def _chunks(text: str, *, target: int = 1200, overlap: int = 160) -> list[str]:
        paragraphs = [part.strip() for part in re.split(r"\n{2,}", text) if part.strip()]
        chunks: list[str] = []
        current = ""
        for paragraph in paragraphs:
            if len(current) + len(paragraph) + 2 <= target:
                current = f"{current}\n\n{paragraph}".strip()
                continue
            if current:
                chunks.append(current)
                current = f"{current[-overlap:]}\n\n{paragraph}".strip()
            else:
                step = max(1, target - overlap)
                chunks.extend(paragraph[start : start + target] for start in range(0, len(paragraph), step))
                current = ""
        if current:
            chunks.append(current)
        return chunks or ([text.strip()] if text.strip() else [])

    @property
    def _collection_path(self) -> str:
        return f"/collections/{quote(self.collection, safe='')}"

    def _ensure_collection(self) -> None:
        response = self.client.get(self._collection_path)
        if response.status_code == 404:
            created = self.client.put(
                self._collection_path,
                json={
                    "vectors": {"size": self.embedding_dimensions, "distance": "Cosine"},
                    "on_disk_payload": True,
                },
            )
            created.raise_for_status()
            self._ensure_text_index()
            return
        response.raise_for_status()
        result = response.json().get("result", {})
        configured = result.get("config", {}).get("params", {}).get("vectors", {})
        size = configured.get("size") if isinstance(configured, dict) else None
        if size is not None and int(size) != self.embedding_dimensions:
            raise RuntimeError(
                f"Qdrant collection has {size} dimensions, expected {self.embedding_dimensions}. "
                "Use a new QDRANT_COLLECTION or rebuild the collection."
            )
        payload_schema = result.get("payload_schema", {})
        content_schema = payload_schema.get("content", {}) if isinstance(payload_schema, dict) else {}
        content_params = (
            content_schema.get("params", {}) if isinstance(content_schema, dict) else {}
        )
        if isinstance(content_params, dict) and content_params.get("scoring"):
            self._text_index_ready = True
        else:
            self._ensure_text_index()

    def _ensure_text_index(self) -> None:
        if self._text_index_ready:
            return
        response = self.client.put(
            f"{self._collection_path}/index",
            params={"wait": "true"},
            json={
                "field_name": "content",
                "field_schema": {
                    "type": "text",
                    "tokenizer": "word",
                    "min_token_len": 2,
                    "lowercase": True,
                    "phrase_matching": True,
                    "scoring": True,
                },
            },
        )
        response.raise_for_status()
        self._text_index_ready = True

    def index_document(
        self,
        *,
        url: str,
        title: str,
        text: str,
        agency: str | None = None,
    ) -> IndexedDocument:
        return self.index_sections(
            url=url,
            title=title,
            sections=[{"text": text}],
            agency=agency,
        )

    def index_sections(
        self,
        *,
        url: str,
        title: str,
        sections: Sequence[dict[str, Any]],
        agency: str | None = None,
    ) -> IndexedDocument:
        chunk_rows: list[tuple[str, dict[str, Any]]] = []
        for section in sections:
            section_text = str(section.get("text", "")).strip()
            metadata = {key: value for key, value in section.items() if key != "text"}
            chunk_rows.extend((chunk, metadata) for chunk in self._chunks(section_text))
        if not chunk_rows:
            raise ValueError("Нельзя индексировать пустой документ")
        self._ensure_collection()
        vectors = self.embedder.embed([chunk for chunk, _ in chunk_rows])
        if len(vectors) != len(chunk_rows):
            raise RuntimeError("Модель эмбеддингов вернула неверное число векторов")

        indexed_at = datetime.now(timezone.utc).isoformat()
        delete_response = self.client.post(
            f"{self._collection_path}/points/delete",
            params={"wait": "true"},
            json={"filter": {"must": [{"key": "url", "match": {"value": url}}]}},
        )
        delete_response.raise_for_status()

        points = []
        for chunk_index, ((chunk, metadata), vector) in enumerate(
            zip(chunk_rows, vectors, strict=True)
        ):
            digest = hashlib.sha256(chunk.encode("utf-8")).hexdigest()
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{url}#{chunk_index}#{digest}"))
            points.append(
                {
                    "id": point_id,
                    "vector": vector,
                    "payload": {
                        "url": url,
                        "title": title,
                        "agency": agency or "",
                        "indexed_at": indexed_at,
                        "content": chunk,
                        "chunk_index": chunk_index,
                        "content_sha256": digest,
                        "embedding_model": self.embedding_model,
                        **metadata,
                    },
                }
            )
        upsert = self.client.put(
            f"{self._collection_path}/points",
            params={"wait": "true"},
            json={"points": points},
        )
        upsert.raise_for_status()
        return IndexedDocument(url, title, agency, len(chunk_rows), indexed_at)

    def search(
        self,
        query: str,
        *,
        limit: int = 6,
        document_id: str | None = None,
        mode: str = "hybrid",
    ) -> list[dict[str, str | float | int]]:
        if not query.strip():
            return []
        if mode not in {"semantic", "fulltext", "hybrid"}:
            raise ValueError("Режим поиска: semantic, fulltext или hybrid")
        self._ensure_collection()
        result_limit = max(1, min(limit, 12))
        body: dict[str, Any] = {
            "limit": max(1, min(limit, 12)),
            "with_payload": True,
            "with_vector": False,
        }
        if mode == "semantic":
            body["query"] = self.embedder.embed([query])[0]
        elif mode == "fulltext":
            body["query"] = {"text": query}
            body["using"] = "content"
        else:
            vector = self.embedder.embed([query])[0]
            prefetch_limit = min(50, max(20, result_limit * 4))
            body["prefetch"] = [
                {"query": {"text": query}, "using": "content", "limit": prefetch_limit},
                {"query": vector, "limit": prefetch_limit},
            ]
            body["query"] = {"rrf": {}}
        if document_id:
            scope = {"must": [{"key": "document_id", "match": {"value": document_id}}]}
            body["filter"] = scope
            for candidates in body.get("prefetch", []):
                candidates["filter"] = scope
        response = self.client.post(
            f"{self._collection_path}/points/query",
            json=body,
        )
        response.raise_for_status()
        result = response.json().get("result", {})
        points = result.get("points", result if isinstance(result, list) else [])
        rows: list[dict[str, str | float | int]] = []
        for point in points:
            payload = point.get("payload") or {}
            rows.append(
                {
                    "url": str(payload.get("url", "")),
                    "title": str(payload.get("title", "")),
                    "agency": str(payload.get("agency", "")),
                    "indexed_at": str(payload.get("indexed_at", "")),
                    "excerpt": str(payload.get("content", "")),
                    "score": float(point.get("score", 0.0)),
                    "document_id": str(payload.get("document_id", "")),
                    "page": int(payload.get("page") or 0),
                    "mime_type": str(payload.get("mime_type", "")),
                    "search_mode": mode,
                }
            )
        return rows

    def list_documents(self, *, limit: int = 100) -> list[dict[str, Any]]:
        try:
            response = self.client.get(self._collection_path)
            if response.status_code == 404:
                return []
            response.raise_for_status()
            # Uploaded documents are a small part of the collection; public pages
            # without document_id used to fill the first page and hide new uploads.
            documents: dict[str, dict[str, Any]] = {}
            offset: Any = None
            for _ in range(50):
                body: dict[str, Any] = {
                    "limit": 1000,
                    "filter": {"must_not": [{"is_empty": {"key": "document_id"}}]},
                    "with_payload": [
                        "url",
                        "title",
                        "document_id",
                        "filename",
                        "mime_type",
                        "indexed_at",
                        "page",
                        "columns",
                        "rows",
                    ],
                    "with_vector": False,
                }
                if offset is not None:
                    body["offset"] = offset
                page = self.client.post(f"{self._collection_path}/points/scroll", json=body)
                page.raise_for_status()
                result = page.json().get("result", {})
                for point in result.get("points", []):
                    payload = point.get("payload") or {}
                    document_id = str(payload.get("document_id", ""))
                    if not document_id:
                        continue
                    current = documents.setdefault(
                        document_id,
                        {
                            "document_id": document_id,
                            "title": str(payload.get("title", "")),
                            "filename": str(payload.get("filename", "")),
                            "url": str(payload.get("url", "")),
                            "mime_type": str(payload.get("mime_type", "")),
                            "indexed_at": str(payload.get("indexed_at", "")),
                            "columns": payload.get("columns") or [],
                            "rows": int(payload.get("rows") or 0),
                            "pages": set(),
                            "chunks": 0,
                        },
                    )
                    current["chunks"] += 1
                    if payload.get("page"):
                        current["pages"].add(int(payload["page"]))
                offset = result.get("next_page_offset")
                if offset is None:
                    break
            rows = []
            for current in documents.values():
                current["pages"] = len(current["pages"])
                rows.append(current)
            return sorted(rows, key=lambda row: row["indexed_at"], reverse=True)[:limit]
        except (httpx.HTTPError, OSError, ValueError):
            return []

    def list_chunks(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """Return readable chunk payloads without large numeric embedding arrays."""
        try:
            response = self.client.get(self._collection_path)
            if response.status_code == 404:
                return []
            response.raise_for_status()
            page = self.client.post(
                f"{self._collection_path}/points/scroll",
                json={
                    "limit": max(1, min(limit, 100)),
                    "with_payload": True,
                    "with_vector": False,
                },
            )
            page.raise_for_status()
            rows: list[dict[str, Any]] = []
            for point in page.json().get("result", {}).get("points", []):
                payload = point.get("payload") or {}
                rows.append(
                    {
                        "id": str(point.get("id", "")),
                        "title": str(payload.get("title", "")),
                        "agency": str(payload.get("agency", "")),
                        "url": str(payload.get("url", "")),
                        "excerpt": str(payload.get("content", "")),
                        "chunk_index": int(payload.get("chunk_index") or 0),
                        "indexed_at": str(payload.get("indexed_at", "")),
                        "document_id": str(payload.get("document_id", "")),
                        "page": int(payload.get("page") or 0),
                    }
                )
            return rows
        except (httpx.HTTPError, OSError, ValueError):
            return []

    def stats(self) -> dict[str, int | str]:
        try:
            response = self.client.get(self._collection_path)
            if response.status_code == 404:
                return {"documents": 0, "chunks": 0, "backend": "Qdrant"}
            response.raise_for_status()
            chunks = int(response.json().get("result", {}).get("points_count") or 0)
            urls: set[str] = set()
            offset: str | int | None = None
            while chunks and len(urls) <= chunks:
                body: dict[str, Any] = {
                    "limit": min(1000, max(chunks, 1)),
                    "with_payload": ["url"],
                    "with_vector": False,
                }
                if offset is not None:
                    body["offset"] = offset
                page = self.client.post(f"{self._collection_path}/points/scroll", json=body)
                page.raise_for_status()
                result = page.json().get("result", {})
                for point in result.get("points", []):
                    url = str((point.get("payload") or {}).get("url", ""))
                    if url:
                        urls.add(url)
                offset = result.get("next_page_offset")
                if offset is None:
                    break
            return {"documents": len(urls), "chunks": chunks, "backend": "Qdrant"}
        except (httpx.HTTPError, OSError, ValueError):
            return {"documents": 0, "chunks": 0, "backend": "Qdrant недоступен"}
