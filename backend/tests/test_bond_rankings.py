import asyncio
import json
from datetime import date, timedelta
from types import SimpleNamespace
from bond_agent.bond_rankings import rank_bonds_by_yield
from bond_agent.declaration import InvestmentDeclaration


def run_ranking(*, question=None, declaration=None, missing=False):
    captured, calls = [], []
    today = date.today()
    def instrument(i):
        return {"ticker": f"B{i:03}", "classCode": "TQCB", "isin": f"ISIN{i}", "name": f"Бумага {i}", "nominal": {"currency": "rub"}, "maturityDate": (today + timedelta(days=180)).isoformat()}
    instruments = [instrument(i) for i in range(85)]
    instruments += [{**instrument(90), "forQualInvestorFlag": True}, {**instrument(91), "maturityDate": "2020-01-01"}, {**instrument(92), "nominal": {"currency": "usd"}}, {**instrument(93), "apiTradeAvailableFlag": False}]
    class Gateway:
        async def full_bond_catalog(self, args):
            return instruments
        async def call(self, name, args):
            calls.append(args["instrumentId"])
            rows=[]
            for uid in args["instrumentId"]:
                i=int(uid.split("_")[0][1:])
                yld = "NaN" if i == 84 else str(i - 1)
                values=[{"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": "100"}}]
                if not missing:
                    values.append({"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": yld}})
                rows.append({"ticker": f"B{i:03}", "classCode": "TQCB", "values": values})
            return json.dumps({"content": [{"type": "text", "text": json.dumps({"instruments": rows})}]})
    class Knowledge:
        async def call(self, name, args):
            i=int(args["query"].replace("ISIN", ""))
            return json.dumps({"matches": [{"rating": "AAA" if i % 2 == 0 else "B"}]})
    local=SimpleNamespace(call=lambda name, payload: captured.append(payload))
    answer=asyncio.run(rank_bonds_by_yield(gateway=Gateway(), knowledge=Knowledge(), local_tools=local, declaration=declaration, question=question or "Проанализируй топ 10 облигаций по доходности и топ 10 по минимальной доходности"))
    return answer, captured, calls


def test_ranks_entire_catalogue_in_batches_both_directions():
    answer, tables, calls=run_ranking()
    assert [len(c) for c in calls] == [40, 40, 5]
    rows=tables[0]["rows"]
    assert len(rows) == 20
    assert [r[3] for r in rows[:10]] == [f"ISIN{i}" for i in range(83, 73, -1)]
    assert [r[3] for r in rows[10:]] == [f"ISIN{i}" for i in range(10)]
    assert rows[10][4] == "-1" and rows[11][4] == "0"
    assert "84 выпусков" in answer
    assert "источник не уточняет" in tables[0]["notes"]


def test_missing_yields_produce_no_invented_table():
    answer, tables, _=run_ranking(missing=True)
    assert not tables
    assert "нет опубликованных" in answer


def test_explicit_rules_filter_ratings_before_ranking():
    answer, tables, _=run_ranking(question="Топ 3 облигаций по максимальной доходности по моим правилам декларации", declaration=InvestmentDeclaration(min_rating="A-"))
    assert [r[3] for r in tables[0]["rows"]] == ["ISIN82", "ISIN80", "ISIN78"]
    assert "рейтинг от A-" in answer


def test_real_request_and_retry_use_ranking_without_model_planning(monkeypatch):
    from bond_agent.agent import BondAgent
    agent=object.__new__(BondAgent)
    agent.settings=SimpleNamespace(max_history_chars=20000, sandbox_account_id="", is_sandbox=True, t_invest_mcp_url="test", t_invest_token="test")
    agent.local_tools=SimpleNamespace(store=SimpleNamespace(get=lambda: None), table_store=SimpleNamespace(latest=lambda: None))
    agent.knowledge_tools=object()
    async def no_trade(*args): return None
    agent._handle_trade_confirmation=no_trade
    seen=[]
    async def rank(**kwargs):
        seen.append(kwargs["question"])
        return "Списки готовы"
    class Gateway:
        def __init__(self, *args): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
    monkeypatch.setattr("bond_agent.agent.TInvestMCPGateway", Gateway)
    monkeypatch.setattr("bond_agent.agent.rank_bonds_by_yield", rank)
    query="Проанализируй топ 10 облигаций по доходности и топ 10 по минимальной доходности"
    messages=[{"role": "user", "content": query}]
    assert asyncio.run(agent.respond(messages)) == "Списки готовы"
    messages += [{"role": "assistant", "content": "Не удалось сформировать ответ."}, {"role": "user", "content": "Ну что"}]
    assert asyncio.run(agent.respond(messages)) == "Списки готовы"
    assert query in seen[-1]
