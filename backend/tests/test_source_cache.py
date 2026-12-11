import asyncio
import json
import threading
from types import SimpleNamespace

from bond_agent.source_cache import SourceCache, source_key, index_namespace, index_observations
from bond_agent.concurrency import bounded_map


def test_cache_expiry_restart_and_bounded_size(tmp_path, monkeypatch):
    now=[1000.0]
    monkeypatch.setattr('bond_agent.source_cache.time.time', lambda: now[0])
    path=tmp_path/'sources.sqlite3'
    cache=SourceCache(path)
    cache.write('catalog', {'data': [1,2]}, 300)
    assert SourceCache(path).read('catalog') == {'data': [1,2]}
    now[0]+=301
    assert cache.read('catalog') is None
    for i in range(130):
        now[0]+=1; cache.write(str(i), {'n':i}, 3600)
    with cache.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM sources').fetchone()[0] == 128
    assert cache.read('0') is None
    assert cache.read('129') == {'n':129}
    assert path.stat().st_mode & 0o777 == 0o600


def test_single_loader_for_concurrent_identical_queries_and_no_error_cache(tmp_path):
    async def scenario():
        cache=SourceCache(tmp_path/'sources.sqlite3'); calls=[]
        async def loader():
            calls.append(1); await asyncio.sleep(0.01); return {'ok': True}
        values=await asyncio.gather(*(cache.get_or_load('same', loader, ttl=60) for _ in range(12)))
        assert values==[{'ok':True}]*12 and len(calls)==1
        await cache.get_or_load('other-credential', loader, ttl=60)
        assert len(calls)==2
        async def broken():
            calls.append(1); return {'isError':True}
        for _ in range(2):
            await cache.get_or_load('broken', broken, ttl=60, cacheable=lambda p:not p.get('isError'))
        assert len(calls)==4
    asyncio.run(scenario())


def test_discovery_keeps_serving_catalog_while_one_refresh_runs(tmp_path, monkeypatch):
    from bond_agent import mcp_gateway

    cache = SourceCache(tmp_path / "sources.sqlite3")
    args = {"maturityDateFrom": "2026-11-01", "maturityDateTo": "2029-10-01"}
    gateway = mcp_gateway.TInvestMCPGateway("https://broker.example/mcp", "sandbox-token")
    gateway._source_cache = cache
    normalized = mcp_gateway.normalize_mcp_arguments("invest_list_bonds", args)
    key = source_key("mcp-catalog-v2", gateway.url, gateway.token, normalized)
    old = [{"ticker": "OLD", "classCode": "TQOB"}]
    new = [{"ticker": "NEW", "classCode": "TQOB"}]
    now = [1000.0]
    monkeypatch.setattr(mcp_gateway.time, "time", lambda: now[0])
    cache.write(key, {"payload": {"structuredContent": {"instruments": old}}, "fetched_at": now[0]},
                mcp_gateway.CATALOG_MAX_AGE_SECONDS)
    now[0] += mcp_gateway.CATALOG_FRESH_SECONDS + 1

    async def scenario():
        refresh_started = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def connect(self):
            self.session = object()
            self._allowed_names = {"invest_list_bonds"}
            return self

        async def fetch(self, name, arguments):
            assert self is not gateway
            assert (self.url, self.token) == (gateway.url, gateway.token)
            assert name == "invest_list_bonds" and arguments == normalized
            calls.append(name)
            refresh_started.set()
            await release.wait()
            return {"structuredContent": {"instruments": new}}

        monkeypatch.setattr(mcp_gateway.TInvestMCPGateway, "__aenter__", connect)
        monkeypatch.setattr(mcp_gateway.TInvestMCPGateway, "_fetch_source", fetch)
        await connect(gateway)
        try:
            assert await gateway.full_bond_catalog(args, allow_recent=True) == old
            await asyncio.wait_for(refresh_started.wait(), 2)
            assert await asyncio.wait_for(gateway.full_bond_catalog(args, allow_recent=True), 2) == old
            assert len(calls) == 1
            strict_reader = asyncio.create_task(gateway.full_bond_catalog(args))
            release.set()
            assert await strict_reader == new
            assert await gateway.full_bond_catalog(args, allow_recent=True) == new
            assert len(calls) == 1
        finally:
            release.set()
            await mcp_gateway.close_catalog_refreshes()

    asyncio.run(scenario())


def test_pending_observation_survives_restart_dedupes_and_keeps_newer_content(tmp_path):
    path=tmp_path/'sources.sqlite3'; cache=SourceCache(path)
    document={'url':'https://example.org/bond', 'title':'Bond', 'text':'Rating AAA', 'agency':'Agency'}
    assert cache.enqueue('rag',document)
    first=SourceCache(path).next_observation('rag')
    assert first and json.loads(first['payload'])==document
    cache.enqueue('rag', document)
    with cache.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM observations').fetchone()[0]==1
    cache.enqueue('rag', {**document,'text':'Rating BBB'})
    cache.finish_observation(first, True)
    changed=cache.next_observation('rag')
    assert changed and changed['digest'] != first['digest']
    cache.finish_observation(changed, False)
    assert cache.next_observation('rag') is None # backoff, not an immediate retry loop
    with cache.connect() as db: db.execute('UPDATE observations SET retry=0')
    changed=cache.next_observation('rag')
    cache.finish_observation(changed, True)
    cache.enqueue('rag', {**document,'text':'Rating BBB'})
    assert SourceCache(path).next_observation('rag') is None


def test_background_embedding_does_not_block_event_loop(tmp_path):
    entered=threading.Event(); release=threading.Event(); indexed=[]
    class Index:
        qdrant_url='test'; collection='shared'; embedding_model='test'
        def index_document(self, **document):
            entered.set(); assert release.wait(5); indexed.append(document)
    async def scenario():
        index=Index(); cache=SourceCache(tmp_path/'sources.sqlite3')
        cache.enqueue(index_namespace(index), {'url':'https://example.org','title':'t','text':'AAA','agency':'a'})
        worker=asyncio.create_task(index_observations(cache,index))
        try:
            assert await asyncio.to_thread(entered.wait,5)
            # These asynchronous turns must run while the embedder is still waiting.
            for _ in range(5): await asyncio.sleep(0)
            assert not indexed
            release.set()
            for _ in range(100):
                if cache.next_observation(index_namespace(index)) is None: break
                await asyncio.sleep(0.01)
            assert len(indexed)==1
            assert 'Получено:' in indexed[0]['text']
            assert cache.next_observation(index_namespace(index)) is None
        finally:
            release.set(); worker.cancel()
            await asyncio.gather(worker,return_exceptions=True)
    asyncio.run(scenario())


def test_parallel_workers_are_bounded_ordered_and_cancel_siblings():
    async def scenario():
        active=peak=0
        async def work(value):
            nonlocal active,peak
            active+=1; peak=max(peak,active)
            try:
                await asyncio.sleep(0.005*(6-value))
                return value*2
            finally: active-=1
        assert await bounded_map(work,range(6),limit=3)==[0,2,4,6,8,10]
        assert peak==3 and active==0
        cancelled=[]
        async def fails(value):
            if value==0:
                await asyncio.sleep(0.01); raise ValueError('source failed')
            try: await asyncio.Event().wait()
            finally: cancelled.append(value)
        try: await bounded_map(fails,range(3))
        except ValueError: pass
        else: assert False
        assert sorted(cancelled)==[1,2]
    asyncio.run(scenario())
