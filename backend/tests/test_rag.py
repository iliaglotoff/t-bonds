import json
import math
from collections.abc import Sequence

import httpx

from bond_agent.rag import RAGIndex, LocalFastEmbedder


class FakeEmbedder:
    dimensions = 3

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            lowered = text.lower()
            vector = [
                float("альфа" in lowered or "рейтинг" in lowered),
                float("новый" in lowered or "a+(ru)" in lowered),
                float("старый" in lowered or "bbb" in lowered),
            ]
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


class FakeQdrant:
    def __init__(self) -> None:
        self.created = False
        self.text_index_created = False
        self.points: dict[str, dict] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = __import__("json").loads(request.content or b"{}")
        if request.method == "GET" and path == "/collections/test":
            if not self.created:
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={
                    "result": {
                        "points_count": len(self.points),
                        "config": {"params": {"vectors": {"size": 3, "distance": "Cosine"}}},
                        "payload_schema": (
                            {
                                "content": {
                                    "data_type": "text",
                                    "params": {"scoring": {"type": "bm25"}},
                                }
                            }
                            if self.text_index_created
                            else {}
                        ),
                    }
                },
            )
        if request.method == "PUT" and path == "/collections/test":
            self.created = True
            return httpx.Response(200, json={"result": True})
        if request.method == "PUT" and path == "/collections/test/index":
            self.text_index_created = True
            return httpx.Response(200, json={"result": {"status": "completed"}})
        if request.method == "POST" and path.endswith("/points/delete"):
            url = body["filter"]["must"][0]["match"]["value"]
            self.points = {
                point_id: point
                for point_id, point in self.points.items()
                if point["payload"]["url"] != url
            }
            return httpx.Response(200, json={"result": {"status": "completed"}})
        if request.method == "PUT" and path.endswith("/points"):
            for point in body["points"]:
                self.points[str(point["id"])] = point
            return httpx.Response(200, json={"result": {"status": "completed"}})
        if request.method == "POST" and path.endswith("/points/query"):
            query = body["query"]
            scored = []
            for point in self.points.values():
                if "filter" in body:
                    expected = body["filter"]["must"][0]["match"]["value"]
                    if point["payload"].get("document_id") != expected:
                        continue
                content = point["payload"]["content"].lower()
                if isinstance(query, list):
                    score = sum(
                        left * right
                        for left, right in zip(query, point["vector"], strict=True)
                    )
                elif "text" in query:
                    terms = query["text"].lower().split()
                    score = float(sum(term in content for term in terms))
                    if score == 0:
                        continue
                else:
                    dense_query = body["prefetch"][1]["query"]
                    dense_score = sum(
                        left * right
                        for left, right in zip(
                            dense_query, point["vector"], strict=True
                        )
                    )
                    terms = body["prefetch"][0]["query"]["text"].lower().split()
                    lexical_score = float(sum(term in content for term in terms))
                    score = dense_score + lexical_score
                scored.append({"score": score, "payload": point["payload"]})
            scored.sort(key=lambda row: row["score"], reverse=True)
            return httpx.Response(200, json={"result": {"points": scored[: body["limit"]]}})
        if request.method == "POST" and path.endswith("/points/scroll"):
            body = json.loads(request.content or b"{}")
            excluded = [
                rule["is_empty"]["key"]
                for rule in (body.get("filter") or {}).get("must_not", [])
                if "is_empty" in rule
            ]
            rows = [
                {"id": point_id, "payload": point["payload"]}
                for point_id, point in self.points.items()
                if not any(not point["payload"].get(key) for key in excluded)
            ]
            start = int(body.get("offset") or 0)
            size = int(body.get("limit") or len(rows) or 1)
            following = start + size if start + size < len(rows) else None
            return httpx.Response(
                200,
                json={"result": {"points": rows[start:start + size], "next_page_offset": following}},
            )
        return httpx.Response(500, json={"error": f"Unexpected {request.method} {path}"})


def make_index(fake: FakeQdrant) -> RAGIndex:
    client = httpx.Client(
        base_url="http://qdrant.test",
        transport=httpx.MockTransport(fake.handle),
    )
    return RAGIndex(
        qdrant_url="http://qdrant.test",
        collection="test",
        embedding_model="fake-multilingual",
        embedding_dimensions=3,
        embedder=FakeEmbedder(),
        client=client,
    )


def test_indexes_and_retrieves_source_with_provenance() -> None:
    index = make_index(FakeQdrant())
    indexed = index.index_document(
        url="https://ratings.example/release",
        title="Рейтинг эмитента",
        agency="Тестовое агентство",
        text=(
            "Эмитент Альфа получил кредитный рейтинг AA+(RU).\n\n"
            "Прогноз по кредитному рейтингу стабильный."
        ),
    )

    results = index.search("Альфа кредитный рейтинг")

    assert indexed.chunks >= 1
    assert results
    assert results[0]["url"] == "https://ratings.example/release"
    assert "Альфа" in str(results[0]["excerpt"])
    assert index.stats() == {"documents": 1, "chunks": indexed.chunks, "backend": "Qdrant"}


def test_reindex_replaces_old_document_chunks() -> None:
    index = make_index(FakeQdrant())
    url = "https://example.org/report"
    index.index_document(url=url, title="Старый", text="старый рейтинг BBB(RU)")
    index.index_document(url=url, title="Новый", text="новый рейтинг A+(RU)")

    assert index.search("новый")[0]["title"] == "Новый"
    assert all(row["title"] != "Старый" for row in index.search("старый"))


def test_fulltext_finds_exact_identifier() -> None:
    index = make_index(FakeQdrant())
    index.index_document(
        url="https://example.org/bond",
        title="Карточка выпуска",
        text="Облигация с точным ISIN RU000TEST1234 и фиксированным купоном.",
    )

    results = index.search("RU000TEST1234", mode="fulltext")

    assert results
    assert results[0]["search_mode"] == "fulltext"
    assert "RU000TEST1234" in results[0]["excerpt"]


def test_hybrid_search_combines_lexical_and_semantic_signals() -> None:
    index = make_index(FakeQdrant())
    index.index_document(
        url="https://example.org/bond",
        title="Рейтинг выпуска",
        text="Альфа: рейтинг A+(RU), ISIN RU000TEST5678.",
    )

    results = index.search("Альфа RU000TEST5678")

    assert results
    assert results[0]["search_mode"] == "hybrid"
    assert results[0]["title"] == "Рейтинг выпуска"


def test_lists_uploaded_documents_behind_many_public_chunks() -> None:
    fake = FakeQdrant()
    index = make_index(fake)
    index.index_document(url="https://example.test/public", title="Публичная", text="рейтинг")
    for number in range(2500):
        fake.points[f"public-{number}"] = {"payload": {"url": f"https://example.test/{number}", "content": "x"}, "vector": [0.0, 0.0, 0.0]}
    for page in (1, 2):
        fake.points[f"doc-{page}"] = {
            "payload": {
                "url": "upload://table", "title": "Моя таблица выпусков.xlsx", "document_id": "a" * 24,
                "filename": "Моя таблица выпусков.xlsx", "page": page, "indexed_at": "2026-12-04T20:00:00+00:00",
                "content": "x",
            },
            "vector": [0.0, 0.0, 0.0],
        }

    documents = index.list_documents()

    assert [row["title"] for row in documents] == ["Моя таблица выпусков.xlsx"]
    assert documents[0]["chunks"] == 2 and documents[0]["pages"] == 2


def test_stats_handles_unavailable_qdrant() -> None:
    client = httpx.Client(
        base_url="http://qdrant.test",
        transport=httpx.MockTransport(lambda _: httpx.Response(503)),
    )
    index = RAGIndex(
        qdrant_url="http://qdrant.test",
        collection="test",
        embedding_model="fake",
        embedding_dimensions=3,
        embedder=FakeEmbedder(),
        client=client,
    )

    assert index.stats()["backend"] == "Qdrant недоступен"


def test_lists_readable_chunks_without_vectors() -> None:
    index = make_index(FakeQdrant())
    index.index_document(
        url="https://example.org/release",
        title="Рейтинг компании",
        agency="Тестовое агентство",
        text="Кредитный рейтинг подтверждён на уровне AA(RU).",
    )

    chunks = index.list_chunks(limit=10)

    assert len(chunks) == 1
    assert chunks[0]["title"] == "Рейтинг компании"
    assert "AA(RU)" in chunks[0]["excerpt"]
    assert "vector" not in chunks[0]


def test_request_scoped_indexes_share_one_model_and_serialize_inference(monkeypatch):
    import sys
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    monkeypatch.setattr(LocalFastEmbedder, "_shared", {})
    created = []
    active = 0
    peak = 0
    first_started = threading.Event()
    second_attempted = threading.Event()
    release_first = threading.Event()
    batches = []

    class Vector:
        def tolist(self):
            return [1.0, 0.0, 0.0]

    class Model:
        def __init__(self, **kwargs):
            created.append(kwargs)

        def embed(self, texts, **kwargs):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            batches.append(kwargs)
            first_started.set()
            assert release_first.wait(5)
            try:
                for _ in texts:
                    yield Vector()
            finally:
                active -= 1

    monkeypatch.setitem(sys.modules, "fastembed", SimpleNamespace(TextEmbedding=Model))
    indexes = [RAGIndex(qdrant_url="http://qdrant.test", collection=str(i),
                        embedding_model="test-shared", embedding_dimensions=3) for i in range(2)]
    assert indexes[0].embedder is indexes[1].embedder

    def second():
        second_attempted.set()
        return indexes[1].embedder.embed(["второй запрос"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(indexes[0].embedder.embed, ["первый запрос"])
        assert first_started.wait(5)
        other = pool.submit(second)
        assert second_attempted.wait(5)
        release_first.set()
        assert first.result(timeout=5) == other.result(timeout=5) == [[1.0, 0.0, 0.0]]
    assert len(created) == 1
    assert created[0]["threads"] == 2
    assert peak == 1
    assert all(batch["batch_size"] == 8 and batch["parallel"] is None for batch in batches)
