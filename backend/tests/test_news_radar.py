from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from bond_agent import bond_news, news_radar
from radar import run
from radar.scoring import resolve

NOW = datetime(2026, 11, 30, 2, tzinfo=timezone.utc)
TICKER = "RU000A10BY94"


def test_account_alert_and_article_share_evidence(monkeypatch, tmp_path):
    article = asdict(bond_news.make_article("АФК Система выплатила купон", "", "https://www.finmarket.ru/news/12",
                                          NOW.isoformat(), "Финмаркет", NOW))
    src = {"articles": [article]}
    entries = run.collect_entries([], [src, src], NOW)
    assert len(entries) == 1
    path = tmp_path / "latest.json"
    monkeypatch.setenv("NEWS_RADAR_PATH", str(path))
    run.save(path, {"created_at": NOW.isoformat(), "entries": entries,
                    "market": {TICKER: dict(spread=172, d5=31, session="2026-11-27")}})
    data = news_radar.snapshot(NOW)
    def holding(t):
        return SimpleNamespace(known=True, instrument_id=t + "_TQCB", name=t)
    finding, = news_radar.news_findings(data, [holding(TICKER)], NOW)
    assert finding.subject == article["id"] and article["url"] in finding.text
    assert news_radar.evidence(data, TICKER) in finding.text and "+31" in finding.text
    # Новым клиентам — те же сведения строками, ссылка отдельным полем, бумага клиента с названием.
    assert [(x.label, x.value) for x in finding.facts] == [("Источник", "Финмаркет"), ("Спред к ОФЗ", "172 б.п."),
                                                           ("За пять сессий", "+31 б.п."), ("Дата торгов", "27.11.2026")]
    assert (finding.source_title, finding.source_url) == ("Финмаркет", article["url"])
    assert [i.name for i in finding.instruments] == [TICKER]
    assert not any(TICKER in x.value or "http" in x.value for x in finding.facts)
    assert news_radar.news_findings(data, [holding("RU000A10BB75")], NOW) == []
    assert news_radar.snapshot(NOW + timedelta(hours=7)) == {}


def test_shadow_only_issues_before_next_session_and_never_rewrites(monkeypatch, tmp_path):
    days = [date(2026, 11, d) for d in [19, 20, 23, 24, 25, 26, 27]]
    points = {d: dict(spread=float(i), duration=100, riskfree=10, turnover=2, trades=2) for i,d in enumerate(days)}
    path = tmp_path / "shadow.json"
    monkeypatch.setattr(run, "score", lambda cols: {"market": .5, "bond": .6})
    run.update_shadow(path, [], days, {TICKER: points}, NOW)
    assert run.load(path, {}) == {}
    early = datetime(2026, 11, 28, 1, tzinfo=timezone.utc)
    run.update_shadow(path, [], days, {TICKER: points}, early)
    original = path.read_bytes()
    run.update_shadow(path, [], days, {TICKER: points}, early + timedelta(minutes=3))
    assert path.read_bytes() == original
    record, = run.load(path, {}).values()
    future = [date(2026,11,30)] + [date(2026,12,d) for d in (1,2,3,4)]
    points.update({d: {"spread": 98} for d in future})
    resolve(record, days+future[:4], points)
    assert "outcome" not in record
    resolve(record, days+future, points)
    assert record["outcome"] is True
    missing = dict(session=str(days[-1]), spread=6)
    del points[future[2]]
    resolve(missing, days+future, points)
    assert missing["outcome"] == "missing"


def test_archive_keeps_processed_issuer_publications_for_thirty_days(monkeypatch, tmp_path):
    def article(title, days, source="Финмаркет", url="https://www.finmarket.ru/news/{}"):
        stamp = NOW - timedelta(days=days)
        return asdict(bond_news.make_article(title, "", url.format(days), stamp.isoformat(), source, stamp))
    week, today, market = article("АФК Система выплатила купон", 9), article("Ростелеком и РЖД разместили облигации", 0), \
        article("Облигации в торгах", 2, "Московская биржа", "https://www.moex.com/n{}")
    entries = run.collect_entries([], [{"articles": [week, market, today]}], NOW)
    old = {"article": {**week, "id": "old", "published_at": (NOW - timedelta(days=31)).isoformat()}, "tickers": [TICKER]}
    path = tmp_path / "latest.json"
    monkeypatch.setenv("NEWS_RADAR_PATH", str(path))
    # Снимок трёхдневной давности: в проверках он уже не участвует, а архив остаётся.
    run.save(path, {"created_at": (NOW - timedelta(days=3)).isoformat(), "entries": entries + [old, {"article": {}}, "broken"],
                    "market": {TICKER: dict(spread=172, d5=31, session="2026-11-27")}})
    assert news_radar.snapshot(NOW) == {}
    data = news_radar.archive(NOW)
    assert [row["title"] for row in data["items"]] == [today["title"], week["title"]]   # свежие сверху, без общих новостей
    assert (data["processed"], data["days"], data["checked_at"]) == (3, 30, (NOW - timedelta(days=3)).isoformat())
    first, second = data["items"]
    assert [i["name"] for i in first["issuers"]] == ["РЖД", "Ростелеком"]
    assert first["facts"] == [{"label": "Источник", "value": "Финмаркет"}, {"label": "Эмитент", "value": "РЖД, Ростелеком"}]
    assert second["issuers"] == [{"name": "АФК Система", "isin": TICKER}] and second["url"] == week["url"]
    assert [f["value"] for f in second["facts"]] == ["Финмаркет", "АФК Система", "172 б.п.", "+31 б.п.", "27.11.2026"]
    path.write_text("{")
    assert news_radar.archive(NOW) == {"items": [], "checked_at": None, "processed": 0, "days": 30}
