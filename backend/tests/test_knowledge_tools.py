import pytest

from bond_agent.knowledge_tools import _rating_rows, _validate_public_url


def test_blocks_local_web_fetch_targets() -> None:
    with pytest.raises(ValueError, match="локальным"):
        _validate_public_url("http://127.0.0.1:8501/private")


def test_parses_rating_with_agency_outlook_date_and_source() -> None:
    rows = _rating_rows(
        'ПАО "СЕЛИГДАР" ruA, прогноз стабильный, 11.11.2026',
        query="Селигдар",
        agency="Эксперт РА",
        url="https://www.raexpert.ru/ratings/",
    )

    assert rows == [
        {
            "agency": "Эксперт РА",
            "rating": "ruA",
            "outlook": "стабильный",
            "date": "11.11.2026",
            "context": 'ПАО "СЕЛИГДАР" ruA, прогноз стабильный, 11.11.2026',
            "url": "https://www.raexpert.ru/ratings/",
        }
    ]


def test_ratings_cache_survives_new_tools_and_automatic_indexing_is_deferred(tmp_path,monkeypatch):
    import asyncio,json
    from bond_agent.knowledge_tools import KnowledgeTools
    from bond_agent.source_cache import SourceCache,index_namespace
    class Index:
        qdrant_url='test';collection='shared';embedding_model='test'
        def index_document(self, **kwargs): raise AssertionError('Embedding must not run in the answer path')
        def stats(self): raise AssertionError('Stats must not delay each rating lookup')
    calls=[]
    async def fetch(query):
        calls.append(query)
        return {'matches':[{'isin':query,'rating':'AAA','agency':'Agency'}],'query_url':'https://ratings.cbr.ru/?q='+query}
    monkeypatch.setattr('bond_agent.knowledge_tools.fetch_cbr_ratings',fetch)
    async def scenario():
        for _ in range(2):
            tools=KnowledgeTools(Index());tools.source_cache=SourceCache(tmp_path/'sources.sqlite3')
            result=json.loads(await tools.call('lookup_credit_ratings',{'query':'RU-Example'}))
            assert result['matches'][0]['rating']=='AAA' and result['fetched_at']
            assert result['rag_indexing']=='background'
        assert calls==['RU-Example']
        assert tools.source_cache.next_observation(index_namespace(tools.index)) is not None
        assert tools.remember_mcp_observation('invest_get_positions',{},'{"positions":[]}') is False
        assert tools.remember_mcp_observation('invest_get_market_values',{'instrumentId':['X']},'{"content":[]}') is True
    asyncio.run(scenario())


def test_recall_returns_bounded_dated_sources_without_indexing():
    import asyncio
    from bond_agent.knowledge_tools import KnowledgeTools
    class Index:
        def search(self, query, **kwargs):
            assert query == 'Новотранс' and kwargs == {'limit':4, 'mode':'hybrid'}
            return [{'url':'https://ratings.cbr.ru/', 'title':'Рейтинг', 'indexed_at':'2026-11-20', 'excerpt':'x'*3000,
                     'vector':[0.1]*100}] * 10
    rows=asyncio.run(KnowledgeTools(Index()).recall('Новотранс'))
    assert len(rows)==4 and len(rows[0]['excerpt'])==1400
    assert rows[0]['indexed_at']=='2026-11-20' and 'vector' not in rows[0]


def test_successful_cbr_miss_is_cached_briefly_but_source_failure_is_retried(tmp_path, monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace
    from bond_agent import knowledge_tools
    from bond_agent.source_cache import SourceCache

    calls = []
    now = [1000.0]
    monkeypatch.setattr("bond_agent.source_cache.time.time", lambda: now[0])

    async def fetch(query):
        calls.append(query)
        if query == "unavailable":
            raise TimeoutError
        return {"matches": [], "query_url": "https://ratings.cbr.ru/"}

    monkeypatch.setattr(knowledge_tools, "fetch_cbr_ratings", fetch)
    monkeypatch.setattr(knowledge_tools, "RATING_REGISTRIES", ())
    tools = knowledge_tools.KnowledgeTools(SimpleNamespace(qdrant_url="test", collection="test", embedding_model="test"))
    tools.source_cache = SourceCache(tmp_path / "ratings.sqlite3")

    async def scenario():
        for _ in range(2):
            miss = json.loads(await tools.call("lookup_credit_ratings", {"query": "valid miss"}))
            error = json.loads(await tools.call("lookup_credit_ratings", {"query": "unavailable"}))
            assert not miss["matches"] and not miss["errors"] and miss["fetched_at"]
            assert error["errors"] and not error["fetched_at"]
        assert calls == ["valid miss", "unavailable", "unavailable"]
        now[0] += 121
        await tools.call("lookup_credit_ratings", {"query": "valid miss"})
        assert calls.count("valid miss") == 2

    asyncio.run(scenario())


def test_recall_failure_is_optional():
    import asyncio
    from bond_agent.knowledge_tools import KnowledgeTools
    class Index:
        def search(self,*args,**kwargs):raise ConnectionError('Qdrant unavailable')
    assert asyncio.run(KnowledgeTools(Index()).recall('Облигации'))==[]


def test_registry_array_response_gets_short_backoff_and_stays_an_error(tmp_path, monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace

    import httpx

    from bond_agent import knowledge_tools
    from bond_agent.source_cache import SourceCache

    calls = []
    now = [1000.0]
    monkeypatch.setattr("bond_agent.source_cache.time.time", lambda: now[0])
    url = "https://www.raexpert.ru/ratings/"
    monkeypatch.setattr(knowledge_tools, "RATING_REGISTRIES", (("Эксперт РА", url),))

    def response(request):
        assert request.url.host == "ratings.cbr.ru"
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, text='{"bitrix_sessid":"abc123"}')
        return httpx.Response(200, json={
            "status": "error", "data": None, "errors": [{"message": "Array", "code": 0, "customData": None}],
        })

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(response)))

    async def page(*args, **kwargs):
        return {"url": url, "title": "Рейтинги", "text": "Другой выпуск"}

    monkeypatch.setattr(knowledge_tools, "fetch_readable_page", page)
    tools = knowledge_tools.KnowledgeTools(SimpleNamespace(qdrant_url="test", collection="test", embedding_model="test"))
    tools.source_cache = SourceCache(tmp_path / "array.sqlite3")

    async def scenario():
        for _ in range(2):
            result = json.loads(await tools.call("lookup_credit_ratings", {"query": "RU000A10B933"}))
            assert not result["matches"] and not result["fetched_at"]
            assert len(result["errors"]) == 1 and result["errors"][0]["error"].endswith("Array")
            assert result["checked_sources"] == [{"agency": "Эксперт РА", "url": url}]
        assert calls == ["GET", "POST"]
        now[0] += 61
        await tools.call("lookup_credit_ratings", {"query": "RU000A10B933"})
        assert calls == ["GET", "POST", "GET", "POST"]

    asyncio.run(scenario())


def test_informational_bond_question_retrieves_and_exposes_only_archived_context(tmp_path,monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from openai.types.chat import ChatCompletionMessage
    from test_trade_intent_routes import make_agent,Gateway
    agent=make_agent(tmp_path);calls=[];events=[]
    async def recall(query):
        calls.append(query)
        return [{'url':'https://ratings.cbr.ru/', 'title':'Источник', 'indexed_at':'2026-11-20', 'excerpt':'Рейтинг AA'}]
    agent.knowledge_tools.recall=recall
    async def snapshot(*args):return None
    monkeypatch.setattr('bond_agent.agent.account_snapshot',snapshot)
    monkeypatch.setattr('bond_agent.agent.TInvestMCPGateway',Gateway)
    async def complete(request,model,text_sink=None):
        context='\n'.join(m['content'] for m in request['messages'] if isinstance(m.get('content'),str))
        assert 'https://ratings.cbr.ru/' in context and '2026-11-20' in context
        assert 'never prepare an order from RAG' in context
        return SimpleNamespace(choices=[SimpleNamespace(message=ChatCompletionMessage(role='assistant',content='Объяснение риска.'))]),model
    agent._completion_with_fallbacks=complete
    question='Почему облигации рискованны?'
    assert asyncio.run(agent.respond([{'role':'user','content':question}],event_sink=events.append))=='Объяснение риска.'
    assert calls==[question]
    assert [e['status'] for e in events if e['tool']=='rag_search']==['running','done']
