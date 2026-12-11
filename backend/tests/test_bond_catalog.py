"""Каталог «Облигаций»: настоящие выпуски, выбор надёжных доходных, без мусора и с логотипами."""
import asyncio
import json

from bond_agent import bond_catalog as cat
from bond_agent.config import Settings


def money(value):
    return {"currency": "rub", "units": str(int(value)), "nano": 0}


ROWS = [
    ("SU26238RMFS4", "TQOB", "ОФЗ 26238", 61.2, 15.4),
    ("RU000A105CM4", "TQCB", "ХК Новотранс 001P-03", 97.07, 18.6),
    ("RU000A105CM5", "TQCB", "ХК Новотранс 001P-04", 99.0, 18.1),
    ("RU000A1JUNK1", "TQCB", "Мусор 001P-01", 60.0, 40.0),      # +24 п.п. к ОФЗ — не берём
    ("RU000A1BBB01", "TQCB", "Слабый 001P-01", 98.0, 19.5),      # рейтинг BBB — в выбор не попадает
    ("RU000A1NORT1", "TQCB", "Безрейтинга 001P-01", 99.0, 17.0),  # нет рейтинга — не в каталоге
]


class FakeGateway:
    def __init__(self, *args, **kwargs): pass
    async def __aenter__(self): return self
    async def __aexit__(self, *exc): return False

    async def full_bond_catalog(self, arguments):
        rows = [{"ticker": t, "classCode": c, "name": n, "nominal": money(1000), "apiTradeAvailableFlag": True,
                 "maturityDate": "2030-01-01T00:00:00Z"} for t, c, n, _, _ in ROWS]
        return rows + [{"ticker": "RU000A1QUAL1", "classCode": "TQCB", "name": "Квал 001P-01", "forQualInvestorFlag": True}]

    async def call(self, name, arguments):
        assert name == "invest_get_market_values"
        by = {t: (p, y) for t, _, _, p, y in ROWS}
        return json.dumps({"structuredContent": {"instruments": [
            {"ticker": i.split("_")[0], "classCode": i.split("_")[1], "values": [
                {"type": "INSTRUMENT_VALUE_LAST_PRICE", "value": {"value": str(by[i.split("_")[0]][0])}},
                {"type": "INSTRUMENT_VALUE_YIELD", "value": {"value": str(by[i.split("_")[0]][1])}}]}
            for i in arguments["instrumentId"]]}})


class FakeKnowledge:
    async def call(self, name, arguments):
        grade = {"ХК Новотранс": "AA-(RU)", "Слабый": "BBB(RU)"}.get(arguments["query"])
        return json.dumps({"matches": [{"object_name": arguments["query"], "agency": "АКРА", "rating": grade}] if grade else []})


def test_catalog_has_rated_bonds_picks_and_logos(monkeypatch):
    async def brand(settings, instrument_id):
        return {"logo": "novotrans.png", "color": "#4FA8D8"} if instrument_id.startswith("RU000A105CM") else None

    monkeypatch.setattr(cat, "TInvestMCPGateway", FakeGateway)
    monkeypatch.setattr(cat, "_brand", brand)
    cat._cache.clear()
    data = asyncio.run(cat.bond_catalog(Settings(openrouter_api_key="x", t_invest_token="t"), FakeKnowledge()))
    names = [b["name"] for b in data["bonds"]]
    assert names == ["ОФЗ 26238", "Слабый 001P-01", "ХК Новотранс 001P-03", "ХК Новотранс 001P-04"]
    ofz = data["bonds"][0]
    assert (ofz["gov"], ofz["rating"], ofz["price_rub"], ofz["issuer"]) == (True, "AAA", 612.0, "ОФЗ")
    assert [p["name"] for p in data["picks"]] == ["ХК Новотранс 001P-03"]  # один выпуск на эмитента, BBB не выбор
    assert (data["picks"][0]["logo"], data["picks"][0]["rating"]) == ("novotrans.png", "AA-")


def test_logos_are_fetched_once_per_issuer_and_provider_brands_are_reused(monkeypatch):
    calls = []
    async def brand(settings, iid):
        calls.append(iid)
        return {"logo": "issuer.png", "color": "#123456"}
    monkeypatch.setattr(cat, "_brand", brand)
    items = [{"issuer": "A", "instrument_id": str(i), "logo": None, "logo_color": None} for i in range(100)]
    items += [{"issuer": "B", "instrument_id": "b", "logo": "provided.png", "logo_color": None}]
    asyncio.run(cat._attach_logos(None, items))
    assert calls == ["0"]
    assert all(it["logo"] == "issuer.png" for it in items[:100])
    assert items[-1]["logo"] == "provided.png"


def test_logo_budget_is_total_not_per_bond_and_does_not_hide_bonds(monkeypatch):
    cancelled = []
    async def brand(settings, iid):
        if iid == "0":
            return {"logo": "fast.png", "color": ""}
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(iid)
    monkeypatch.setattr(cat, "_brand", brand)
    monkeypatch.setattr(cat, "LOGO_BUDGET", 0.02)
    items = [{"issuer": str(i), "instrument_id": str(i), "logo": None, "logo_color": None} for i in range(100)]
    async def run():
        await asyncio.wait_for(cat._attach_logos(None, items), 1)
    asyncio.run(run())
    assert len(items) == 100 and items[0]["logo"] == "fast.png"
    assert all(it["logo"] is None for it in items[1:])
    assert cancelled  # No orphaned decoration requests after the budget expires.


def test_concurrent_warmups_load_only_once(monkeypatch):
    calls = []
    async def load(settings, knowledge):
        calls.append(1)
        await asyncio.sleep(0)
        return {"picks": [], "bonds": []}
    monkeypatch.setattr(cat, "load_catalog", load)
    monkeypatch.setattr(cat, "_cache", {})
    async def run():
        lock = asyncio.Lock()
        await asyncio.gather(*(cat._refresh(None, None, "test", lock) for _ in range(4)))
    asyncio.run(run())
    assert len(calls) == 1
