"""Лимитная заявка не исполнилась за торговый день — агент предлагает докупить по рынку, клиент подтверждает."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import mobile_api
from bond_agent import monitor_store, portfolio_view
from bond_agent.basket import Basket, BasketLeg, BasketStore
from bond_agent.config import Settings
from bond_agent.declaration import InvestmentDeclaration
from bond_agent.limit_retry import KIND, unfilled_findings, unfilled_lots
from bond_agent.monitor_store import EventAction, Finding
from test_mobile_api import client  # noqa: F401
from test_monitor import FakeSources, _collect, _with_account, account, holding, profile

FILL, CANCELLED, NEW = (f"EXECUTION_REPORT_STATUS_{s}" for s in ("FILL", "CANCELLED", "NEW"))


def test_unfilled_lots_only_for_orders_the_exchange_closed():
    assert unfilled_lots({"executionReportStatus": FILL, "lotsExecuted": "5"}, 5) == 0
    assert unfilled_lots({"executionReportStatus": CANCELLED, "lotsExecuted": "0"}, 5) == 5
    assert unfilled_lots({"executionReportStatus": CANCELLED, "lotsExecuted": "2"}, 5) == 3   # исполнилась частично
    assert unfilled_lots({"executionReportStatus": NEW, "lotsExecuted": "0"}, 5) is None        # ещё активна — рано
    assert unfilled_lots({"executionReportStatus": "EXECUTION_REPORT_STATUS_PARTIALLYFILL", "lotsExecuted": "1"}, 5) is None
    assert unfilled_lots({}, 5) is None and unfilled_lots({"executionReportStatus": CANCELLED, "lotsExecuted": "x"}, 5) is None


def _settings(tmp_path) -> Settings:
    return Settings(_env_file=None, openrouter_api_key="test", t_invest_token="test", basket_path=tmp_path / "basket.json",
                    order_audit_path=tmp_path / "audit.jsonl")


def _leg(name: str, iid: str, order: str, lots: int = 2, amount: float = 1960.0) -> BasketLeg:
    return BasketLeg(instrument_id=iid, name=name, price_pct=98.0, limit_price_pct=97.5, quantity=lots, lots=lots,
                     amount_rub=amount, status="submitted", order_id=order)


def _basket(settings, declaration, **fields) -> Basket:
    basket = Basket(**{"account_id": "acc", "title": "Портфель", "status": "submitted", "budget_rub": 10000, "cash_rub": 10000,
                       "total_rub": 5880, "cash_left_rub": 4120, "price_policy": "week_vwap", "order_type": "ORDER_TYPE_LIMIT",
                       "profile_revision": declaration.updated_at,
                       "legs": [_leg("Альфа 001Р-01", "A_TQCB", "o1"), _leg("Бета БО-02", "B_TQCB", "o2", lots=5, amount=4900.0),
                                _leg("Гамма 1Р3", "G_TQCB", "o3")], **fields})
    return BasketStore(settings.basket_path, settings.order_audit_path).save(basket, "basket_done")


STATES = {"o1": {"executionReportStatus": FILL, "lotsExecuted": "2"},
          "o2": {"executionReportStatus": CANCELLED, "lotsExecuted": "2"},
          "o3": {"executionReportStatus": NEW, "lotsExecuted": "0"}}


def _find(settings, declaration, *, states=STATES, open_events=None, known=None, now=None):
    asked = []

    async def state(order_id):
        asked.append(order_id)
        return states[order_id]

    found = asyncio.run(unfilled_findings(settings, "acc", declaration, state, open_events or {}, known or set(), now))
    return found, asked


def test_proposes_a_market_rebuy_only_for_what_the_exchange_left_unfilled(tmp_path):
    settings, declaration = _settings(tmp_path), profile(buy_price_mode="week_vwap")
    basket = _basket(settings, declaration)
    [finding], asked = _find(settings, declaration)
    assert asked == ["o1", "o2", "o3"]
    assert (finding.kind, finding.subject) == (KIND, basket.request_id)
    # «Бета»: 5 лотов, исполнено 2 → докупить 3. «Альфа» куплена, «Гамма» ещё в стакане.
    [action] = finding.actions
    assert (action.side, action.instrument_id, action.lots, action.quantity, action.amount_rub) == ("buy", "B_TQCB", 3, 3, 2940.0)
    assert action.limit_price_pct is None                    # по рынку: лимитной цены у докупки нет
    assert finding.title == "Лимитная заявка не исполнилась" and "по рынку" in finding.text and "2 940 ₽" in finding.text


def test_no_proposal_when_it_does_not_apply(tmp_path):
    settings, declaration = _settings(tmp_path), profile(buy_price_mode="week_vwap")
    assert _find(settings, declaration)[0] == []                                   # корзины нет
    _basket(settings, declaration, price_policy="market")
    assert _find(settings, declaration) == ([], [])                                # покупали по рынку
    _basket(settings, declaration, status="pending")
    assert _find(settings, declaration) == ([], [])                                # заявки ещё не отправлены
    basket = _basket(settings, declaration)
    assert _find(settings, profile(buy_price_mode="week_vwap"))[1] == []           # профиль с тех пор изменился
    assert _find(settings, declaration, now=basket.updated_at + timedelta(days=7)) == ([], [])  # слишком давно
    filled = {k: {"executionReportStatus": FILL, "lotsExecuted": "9"} for k in STATES}
    assert _find(settings, declaration, states=filled)[0] == []                    # всё исполнилось


def test_the_proposal_is_made_once(tmp_path):
    settings, declaration = _settings(tmp_path), profile(buy_price_mode="week_vwap")
    basket = _basket(settings, declaration)
    key = (KIND, basket.request_id)
    event = monitor_store.MonitorEvent(kind=KIND, title="t", text="t", status="new", account_id="acc", subject=basket.request_id)
    found, asked = _find(settings, declaration, open_events={key: event}, known={key})
    assert [(f.kind, f.keep) for f in found] == [(KIND, True)] and asked == []     # открытое предложение не трогаем
    assert _find(settings, declaration, known={key}) == ([], [])                   # подтверждено или отклонено — не повторяем


def test_rebuy_money_is_not_offered_again_as_free_cash():
    class Sources(FakeSources):
        async def unfilled_limits(self, open_events, known):
            return [Finding(kind=KIND, subject="b1", title="Лимитные заявки не исполнились", text="…",
                            actions=[EventAction(side="buy", name="Бета БО-02", instrument_id="B_TQCB", quantity=30, lots=30,
                                                 amount_rub=30_000.0)])]

    acc = account(50_000, holding("ОФЗ 26238", 950, 1000))
    sources = Sources(acc, legs=[EventAction(side="buy", name="ОФЗ 26243", instrument_id="SU26243RMFS4_TQOB", quantity=20,
                                             lots=20, amount_rub=18_000.0)])
    out = _collect(sources, profile())
    assert [f.kind for f in out.findings] == [KIND, "cash"] and "limit_unfilled" in out.complete
    assert sources.buys == [(Decimal(20_000), False)]        # из 50 000 ₽ свободных 30 000 ₽ уже предложены на докупку


def test_client_confirms_the_rebuy_and_it_goes_at_market(client, monkeypatch):  # noqa: F811
    headers, account_id, store = _with_account(client)
    finding = Finding(kind=KIND, subject="basket-1", title="Лимитная заявка не исполнилась", text="Предлагаю купить по рынку.",
                      actions=[EventAction(side="buy", name="Бета БО-02", instrument_id="B_TQCB", quantity=3, lots=3, amount_rub=2940.0)])
    store.reconcile(account_id, [finding], {KIND})
    [event] = store.feed(account_id)["events"]
    assert (event["kind"], event["status"]) == (KIND, "new")
    sent = []

    async def submit(settings, order):
        sent.append((order.direction, order.instrument_id, order.quantity, order.order_type, order.price))
        return {"orderId": "ex-1"}

    async def spendable(settings, account_id):
        return Decimal(10_000)  # остаток лимитной заявки снят с блокировки — деньги снова свободны

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", submit)
    monkeypatch.setattr(portfolio_view, "spendable_rubles", spendable)
    url = f"/v1/agent/events/{event['id']}/confirm"
    assert client.post(url, json={"confirm": False}, headers=headers).status_code == 400 and sent == []  # без клиента — ничего
    done = client.post(url, json={"confirm": True}, headers=headers)
    assert done.status_code == 200, done.text
    assert sent == [("ORDER_DIRECTION_BUY", "B_TQCB", 3, "ORDER_TYPE_MARKET", None)]
    assert done.json()["event"]["status"] == "confirmed"
    # Подтверждённое предложение не появляется второй раз, даже если проверка снова его находит.
    store.reconcile(account_id, [], {KIND})
    assert (KIND, "basket-1") in store.known(account_id)
