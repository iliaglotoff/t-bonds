from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

import mobile_api
from bond_agent.orders import OrderProposalStore


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test-secret")
    monkeypatch.setenv("T_INVEST_TOKEN", "t-test-secret")
    monkeypatch.setenv("AUTH_DB_PATH", str(tmp_path / "auth.sqlite3"))
    monkeypatch.setenv("USER_DATA_ROOT", str(tmp_path / "users"))
    monkeypatch.setenv("TABLE_ARTIFACTS_DIR", str(tmp_path / "tables"))
    mobile_api.base_settings.cache_clear()
    yield TestClient(mobile_api.app)
    mobile_api.base_settings.cache_clear()


def _login(client) -> dict:
    r = client.post("/v1/auth/register", json={"username": "demo_user", "password": "Demo-pass-123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_requires_session(client):
    assert client.get("/v1/declaration").status_code == 401
    assert client.get("/v1/declaration", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_bond_news_requires_auth_and_uses_typed_response(client, monkeypatch):
    from bond_agent import bond_news as news
    assert client.get("/v1/bond-news").status_code == 401
    async def fake(settings, **kwargs):
        assert settings.sandbox_account_id == ""
        return news.NewsFeed(checked_at="2026-11-18T12:00:00Z")
    monkeypatch.setattr(news, "bond_news", fake)
    response = client.get("/v1/bond-news", headers=_login(client))
    assert response.status_code == 200, response.text
    assert response.json()["articles"] == []
    assert response.json()["methodology"]


def test_news_archive_requires_auth_and_reads_only_the_public_snapshot(client, monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import json
    assert client.get("/v1/agent/news-archive").status_code == 401
    now = datetime.now(timezone.utc).isoformat()
    path = tmp_path / "latest.json"
    path.write_text(json.dumps({"created_at": now, "market": {}, "entries": [
        {"tickers": ["RU000A10BY94"], "article": {"id": "a1", "title": "АФК Система выплатила купон", "summary": "",
                                                  "url": "https://www.finmarket.ru/news/12", "source": "Финмаркет",
                                                  "published_at": now, "topic": "Купоны и погашение"}},
        {"tickers": [], "article": {"id": "a2", "title": "Облигации в торгах", "summary": "", "url": "https://www.moex.com/n1",
                                    "source": "Московская биржа", "published_at": now, "topic": "Облигации"}}]}))
    monkeypatch.setenv("NEWS_RADAR_PATH", str(path))
    # Счёт не выбран и брокер не нужен: архив состоит из публичных публикаций.
    response = client.get("/v1/agent/news-archive", headers=_login(client))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["processed"], body["days"], body["checked_at"]) == (2, 30, now)
    item, = body["items"]
    assert item["issuers"] == [{"name": "АФК Система", "isin": "RU000A10BY94"}]
    assert item["facts"] == [{"label": "Источник", "value": "Финмаркет"}, {"label": "Эмитент", "value": "АФК Система"}]


def test_login_after_register(client):
    _login(client)
    r = client.post("/v1/auth/login", json={"username": "demo_user", "password": "Demo-pass-123"})
    assert r.status_code == 200 and r.json()["user"]["username"] == "demo_user"
    assert client.post("/v1/auth/login", json={"username": "demo_user", "password": "wrong-pass-1"}).status_code == 401


def test_chart_endpoint_auth_ownership_validation_and_typed_response(client, monkeypatch):
    from bond_agent import bond_news as news
    from bond_agent import bond_news_chart as charts
    from test_bond_news_chart import sample, BOND
    assert client.get("/v1/bond-news/chart/SU26241RMFS8").status_code == 401
    headers = _login(client)
    async def holdings(settings): return [BOND], ""
    async def load(settings, bond):
        assert bond == BOND
        return sample()
    monkeypatch.setattr(news, "portfolio_bonds", holdings)
    monkeypatch.setattr(charts, "load_chart", load)
    response = client.get("/v1/bond-news/chart/SU26241RMFS8", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["points"][0]["price_change_pct"] == 0
    assert response.json()["events"][0]["reaction"]
    assert client.get("/v1/bond-news/chart/UNKNOWN", headers=headers).status_code == 404
    assert client.get("/v1/bond-news/chart/a%20b", headers=headers).status_code == 422


def test_readiness_explains_missing_selected_account(client):
    h = _login(client)
    data = client.get("/v1/readiness", headers=h).json()
    assert data["trading"] == "sandbox"
    assert data["checks"]["account_selected"] is False
    assert data["ready"] is False


def test_production_mode_is_disabled_without_separate_server_token(client):
    h = _login(client)
    data = client.get("/v1/trading-mode", headers=h).json()
    assert data["selected"] == "sandbox"
    production = next(option for option in data["options"] if option["id"] == "production")
    assert production["enabled"] is False
    assert client.put("/v1/trading-mode", json={"mode": "production"}, headers=h).status_code == 403


def test_owner_can_switch_between_sandbox_and_production(client, monkeypatch):
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "prod-secret")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "demo_user")
    mobile_api.base_settings.cache_clear()
    h = _login(client)

    switched = client.put("/v1/trading-mode", json={"mode": "production"}, headers=h)
    assert switched.status_code == 200, switched.text
    assert switched.json()["selected"] == "production"
    current = client.get("/v1/trading-mode", headers=h).json()
    assert current["selected"] == "production"

    token = h["Authorization"].removeprefix("Bearer ")
    context = mobile_api.ctx(h["Authorization"])
    assert context.settings.is_sandbox is False
    assert context.settings.t_invest_token == "prod-secret"
    assert token


@pytest.mark.parametrize("with_bonds", [False, True])
def test_production_portfolio_accounts_and_overview_agree_without_sandbox_fallback(client, monkeypatch, with_bonds):
    from bond_agent import invest_read, portfolio_view
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "prod-secret")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "demo_user")
    mobile_api.base_settings.cache_clear()
    h = _login(client)
    assert client.put("/v1/trading-mode", json={"mode": "production"}, headers=h).status_code == 200
    def money(v): return {"currency": "rub", "units": str(v), "nano": 0}
    calls = []
    async def read(settings, service, method, payload):
        assert not settings.is_sandbox and settings.t_invest_token == "prod-secret"
        calls.append((service, method))
        if method == "GetAccounts": return {"accounts": [{"id": "real-test", "name": "Реальный счёт"}]}
        if method == "GetPortfolio":
            return {"totalAmountPortfolio": money(2019 if with_bonds else 19), "totalAmountCurrencies": money(19),
                    "totalAmountBonds": money(2000 if with_bonds else 0), "positions": [{
                        "instrumentUid": "production-bond", "instrumentType": "bond", "ticker": "TEST",
                        "quantity": money(2), "currentPrice": money(1000), "currentNkd": money(5),
                        "averagePositionPrice": money(990),
                    }] if with_bonds else []}
        if method == "GetOperationsByCursor": return {"hasNext": False, "items": [{"id": "deposit", "date": "2026-11-18T10:00:00Z",
            "operationType": "OPERATION_TYPE_INPUT", "payment": money(19)}]}
        if method == "GetPositions":  # 4 ₽ из 19 заблокированы под заявку
            assert service == "OperationsService"
            return {"money": [{"currency": "rub", "units": "15", "nano": 0}], "blocked": [{"currency": "rub", "units": "4", "nano": 0}]}
        if method == "BondBy": return {"instrument": {"name": "Тест 001", "ticker": "TEST", "nominal": money(1000)}}
        if method == "GetCandles": return {"candles": []}
        pytest.fail(f"Unexpected read {method}")
    async def no_sandbox(*args, **kwargs): pytest.fail("Production must not call SandboxService")
    async def names(*args): return {"TEST": "Тест 001"}
    monkeypatch.setattr(invest_read, "read", read)
    monkeypatch.setattr(portfolio_view, "invest_read", read)
    monkeypatch.setattr(portfolio_view, "_post", no_sandbox)
    monkeypatch.setattr(mobile_api, "_bond_names", names)
    portfolio_view._bond_cache.clear()
    listed = client.get("/v1/accounts", headers=h)
    assert listed.status_code == 200, listed.text
    total = 2029 if with_bonds else 19
    assert listed.json()["accounts"][0]["balance"] == total
    assert listed.json()["max_pay_in"] == 0
    p = client.get("/v1/accounts/real-test/portfolio", headers=h)
    assert p.status_code == 200, p.text
    assert p.json()["total"] == total and p.json()["currencies"] == 19
    assert len(p.json()["positions"]) == int(with_bonds)
    o = client.get("/v1/accounts/real-test/overview", headers=h)
    assert o.status_code == 200, o.text
    assert o.json()["total"] == total and o.json()["cash"] == 19 and o.json()["free_cash"] == 15
    assert len(o.json()["positions"]) == int(with_bonds)
    history = client.get("/v1/orders/history", headers=h)
    assert history.status_code == 200, history.text
    assert history.json()["deals"][0]["amount"] == 19
    assert all("Sandbox" not in method for _, method in calls)
    before = len(calls)
    assert client.get("/v1/accounts/not-owned/portfolio", headers=h).status_code == 403
    assert client.get("/v1/accounts/not-owned/overview", headers=h).status_code == 403
    assert len(calls) == before


def test_production_portfolio_read_failure_stays_error(client, monkeypatch):
    from bond_agent import invest_read
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "prod-secret")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "demo_user")
    mobile_api.base_settings.cache_clear()
    h = _login(client)
    client.put("/v1/trading-mode", json={"mode": "production"}, headers=h)
    context = mobile_api.ctx(h["Authorization"])
    context.store.assign_production_account(context.user.user_id, "real-test")
    async def read(*args): raise TimeoutError("T-Invest недоступен")
    monkeypatch.setattr(invest_read, "read", read)
    response = client.get("/v1/accounts/real-test/portfolio", headers=h)
    assert response.status_code == 502
    assert "total" not in response.json()

    back = client.put("/v1/trading-mode", json={"mode": "sandbox"}, headers=h).json()
    assert back["selected"] == "sandbox"


def test_order_from_sandbox_cannot_be_confirmed_after_switch_to_production(client, monkeypatch):
    monkeypatch.setenv("ALLOW_PRODUCTION_MCP", "true")
    monkeypatch.setenv("PRODUCTION_T_INVEST_TOKEN", "prod-secret")
    monkeypatch.setenv("PRODUCTION_OWNER_USERNAME", "demo_user")
    mobile_api.base_settings.cache_clear()
    h = _login(client)
    context = mobile_api.ctx(h["Authorization"])
    sandbox_id = str(uuid.uuid4())
    context.store.assign_sandbox_account(context.user.user_id, sandbox_id)
    context.store.set_sandbox_account(context.user.user_id, sandbox_id)
    body = {
        "instrument_id": "SU26241RMFS8_TQOB",
        "instrument_name": "ОФЗ 26241",
        "quantity": 1,
        "order_type": "ORDER_TYPE_LIMIT",
        "price": "95.5",
    }
    order = client.post("/v1/order/manual", json=body, headers=h).json()["order"]

    assert client.put("/v1/trading-mode", json={"mode": "production"}, headers=h).status_code == 200
    called = False

    async def must_not_submit(settings, claimed):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", must_not_submit)
    response = client.post("/v1/order/confirm", json={"request_id": order["request_id"]}, headers=h)
    assert response.status_code == 409
    assert "другом торговом режиме" in response.json()["detail"]
    assert called is False


def test_declaration_roundtrip_maps_payout(client):
    h = _login(client)
    body = {"horizon_months": 36, "amount_rub": 1_000_000, "excluded_sectors": ["девелопмент"],
            "coupon_policy": "payout", "confirmed": True}
    r = client.put("/v1/declaration", json=body, headers=h)
    assert r.status_code == 200, r.text
    d = client.get("/v1/declaration", headers=h).json()["declaration"]
    assert d["coupon_policy"] == "cash"
    assert d["confirmed"] is False  # черновик нельзя подтвердить через API
    assert d["excluded_sectors"] == ["девелопмент"]


def test_declaration_validation_error(client):
    h = _login(client)
    assert client.put("/v1/declaration", json={"horizon_months": 0}, headers=h).status_code == 422


def test_foreign_account_is_forbidden(client):
    h = _login(client)
    other = str(uuid.uuid4())
    assert client.post(f"/v1/accounts/{other}/select", headers=h).status_code == 403
    assert client.get(f"/v1/accounts/{other}/portfolio", headers=h).status_code == 403


def test_first_sandbox_account_manual_button_joins_auto_provisioning(client, monkeypatch):
    import asyncio
    from bond_agent import sandbox_provisioning as p
    h = _login(client)
    account = str(uuid.uuid4())
    calls = []
    async def create(settings, name):
        calls.append(name)
        return account
    monkeypatch.setattr(p, "create_sandbox_account", create)
    response = client.post("/v1/accounts", headers=h, json={"name": "T-Bonds"})
    assert response.status_code == 200, response.text
    assert response.json() == {"id": account, "selected": account}
    context = mobile_api.ctx(h["Authorization"])
    assert context.store.list_sandbox_accounts(context.user.user_id) == [account]
    assert len(calls) == 1
    assert asyncio.run(p.SandboxProvisioner(context.store, context.settings).ensure(context.user.user_id)) == account
    assert len(calls) == 1
    async def listed(settings, *, owned_ids):
        assert owned_ids == {account}
        return [{"id": account, "name": calls[0], "balance": 0}]
    monkeypatch.setattr(mobile_api, "list_sandbox_accounts", listed)
    result = client.get("/v1/accounts", headers=h)
    assert result.json()["accounts"] == [{"id": account, "name": "T-Bonds", "balance": 0}]


def test_manual_button_cannot_duplicate_inflight_first_account(client, monkeypatch):
    from bond_agent import sandbox_provisioning as p
    h = _login(client)
    context = mobile_api.ctx(h["Authorization"])
    p.SandboxProvisioner(context.store, context.settings).claim(context.user.user_id)
    async def no_create(*args): pytest.fail("Must not duplicate a pending creation")
    async def no_wait(*args): return ""
    monkeypatch.setattr(p, "create_sandbox_account", no_create)
    monkeypatch.setattr(mobile_api, "wait_for_account", no_wait)
    response = client.post("/v1/accounts", headers=h, json={"name": "T-Bonds"})
    assert response.status_code == 409


def test_sandbox_capacity_has_actionable_error_without_provider_requests(client, monkeypatch):
    from bond_agent import sandbox_provisioning as p
    h = _login(client)
    context = mobile_api.ctx(h["Authorization"])
    worker = p.SandboxProvisioner(context.store, context.settings)
    worker.defer(worker.claim(context.user.user_id), rejected=True, capacity=True)
    async def no_read(*args, **kwargs): pytest.fail("Must not read another user's account")
    monkeypatch.setattr(mobile_api, "list_sandbox_accounts", no_read)
    response = client.get("/v1/accounts", headers=h)
    assert response.status_code == 409
    assert response.json()["detail"] == p.CAPACITY_MESSAGE


def test_chat_returns_reply_and_pending_order(client, monkeypatch):
    h = _login(client)
    scope = mobile_api.ctx(h["Authorization"])
    if not scope.settings.sandbox_account_id:
        account = str(uuid.uuid4())
        scope.store.assign_sandbox_account(scope.user.user_id, account)
        scope.store.set_sandbox_account(scope.user.user_id, account)

    async def fake_respond(self, conversation, *, event_sink=None):
        assert conversation[-1] == {"role": "user", "content": "Купи ОФЗ"}
        event_sink({"id": "e1", "label": "Подготовка заявки", "status": "done"})
        OrderProposalStore(self.settings.order_proposal_path, self.settings.order_audit_path).save_pending(
            {"account_id": self.settings.sandbox_account_id, "instrument_id": "TCS00A0JU", "instrument_name": "ОФЗ 26238",
             "quantity": 2, "price": "560.5", "rationale": "тест"}
        )
        return "Подготовил заявку"

    monkeypatch.setattr(mobile_api.BondAgent, "respond", fake_respond)
    r = client.post("/v1/chat", json={"messages": [{"role": "user", "content": "Купи ОФЗ"}]}, headers=h)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["reply"] == "Подготовил заявку"
    assert data["events"][0]["label"] == "Подготовка заявки"
    assert data["order"]["status"] == "pending" and len(data["order"]["confirmation_code"]) == 8


def _pending_order(client, h, monkeypatch, direction="ORDER_DIRECTION_BUY") -> dict:
    scope = mobile_api.ctx(h["Authorization"])
    if not scope.settings.sandbox_account_id:
        account = str(uuid.uuid4())
        scope.store.assign_sandbox_account(scope.user.user_id, account)
        scope.store.set_sandbox_account(scope.user.user_id, account)
    async def fake_respond(self, conversation, *, event_sink=None):
        OrderProposalStore(self.settings.order_proposal_path, self.settings.order_audit_path).save_pending(
            {"account_id": self.settings.sandbox_account_id, "instrument_id": "TCS00A0JU", "quantity": 1,
             "price": "100", "direction": direction, "rationale": "тест"}
        )
        return "ok"

    monkeypatch.setattr(mobile_api.BondAgent, "respond", fake_respond)
    return client.post("/v1/chat", json={"messages": [{"role": "user", "content": "x"}]}, headers=h).json()["order"]


@pytest.mark.parametrize("path", ["/v1/chat", "/v1/chat/stream"])
def test_pending_order_stays_on_its_message_and_can_be_recalled(client, monkeypatch, path):
    import json

    headers = _login(client)
    original_respond = mobile_api.BondAgent.respond
    draft = _pending_order(client, headers, monkeypatch)
    order_id = draft["request_id"]

    def send(text):
        response = client.post(path, headers=headers, json={"messages": [{"role": "user", "content": text}]})
        assert response.status_code == 200
        if path.endswith("/stream"):
            return [json.loads(line[6:])["result"] for line in response.text.splitlines()
                    if line.startswith("data: ") and json.loads(line[6:])["type"] == "done"][0]
        return response.json()

    async def coupons(self, conversation, **kwargs):
        return "Ближайшие купоны"

    monkeypatch.setattr(mobile_api.BondAgent, "respond", coupons)
    assert send("Когда ближайшие купоны?")["order"] is None
    messages = client.get("/v1/chat/history", headers=headers).json()["messages"]
    assert [m.get("order_id") for m in messages] == [None, order_id, None, None]
    assert client.delete("/v1/chat/history", headers=headers).status_code == 200
    assert send("Когда ближайшие купоны?")["order"] is None
    assert client.get("/v1/order", headers=headers).json()["order"]["request_id"] == order_id

    monkeypatch.setattr(mobile_api.BondAgent, "respond", original_respond)
    recalled = send("Покажи черновик заявки")
    assert recalled["order"]["request_id"] == order_id
    assert recalled["order"]["status"] == "pending"
    assert send("Нет кнопки")["order"]["request_id"] == order_id
    messages = client.get("/v1/chat/history", headers=headers).json()["messages"]
    assert [m.get("order_id") for m in messages].count(order_id) == 1


@pytest.mark.parametrize("direction", ["ORDER_DIRECTION_BUY", "ORDER_DIRECTION_SELL"])
def test_chat_buy_and_sell_can_be_estimated_and_confirmed(client, monkeypatch, direction):
    h = _login(client)
    order = _pending_order(client, h, monkeypatch, direction)
    submitted = []

    async def fake_estimate(settings, current):
        assert current.direction == direction
        return {"maxLots": {"buyLimits": {"buyMaxLots": 10}}}

    async def fake_submit(settings, current):
        assert current.direction == direction
        assert current.status == "submitting"
        submitted.append(current.request_id)
        return {"orderId": f"exchange-{direction}"}

    monkeypatch.setattr(mobile_api, "estimate_order", fake_estimate)
    monkeypatch.setattr(mobile_api, "submit_confirmed_order", fake_submit)
    estimate = client.post("/v1/order/estimate", json={"request_id": order["request_id"]}, headers=h)
    assert estimate.status_code == 200, estimate.text
    confirmed = client.post("/v1/order/confirm", json={"request_id": order["request_id"]}, headers=h)
    assert confirmed.status_code == 200, confirmed.text
    result = confirmed.json()["order"]
    assert result["status"] == "submitted"
    assert result["direction"] == direction
    assert submitted == [order["request_id"]]


def test_confirm_submits_once(client, monkeypatch):
    h = _login(client)
    order = _pending_order(client, h, monkeypatch)
    calls = []

    async def fake_submit(settings, claimed):
        assert claimed.status == "submitting"
        calls.append(claimed.request_id)
        return {"orderId": "abc"}

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", fake_submit)
    r = client.post("/v1/order/confirm", json={"request_id": order["request_id"]}, headers=h)
    assert r.json()["order"]["status"] == "submitted"
    again = client.post("/v1/order/confirm", json={"request_id": order["request_id"]}, headers=h)
    assert again.status_code == 409
    assert calls == [order["request_id"]]


def test_confirm_failure_hides_secrets(client, monkeypatch):
    h = _login(client)
    order = _pending_order(client, h, monkeypatch)

    async def boom(settings, claimed):
        raise ExceptionGroup("unhandled errors in a TaskGroup", [RuntimeError("token t-test-secret rejected")])

    monkeypatch.setattr(mobile_api, "submit_confirmed_order", boom)
    r = client.post("/v1/order/confirm", json={"request_id": order["request_id"]}, headers=h).json()
    assert r["order"]["status"] == "failed"
    assert "t-test-secret" not in r["error"]
    assert "rejected" in r["error"] and "TaskGroup" not in r["error"]


def test_stale_request_id_rejected(client, monkeypatch):
    h = _login(client)
    _pending_order(client, h, monkeypatch)
    assert client.post("/v1/order/cancel", json={"request_id": "old"}, headers=h).status_code == 409


def test_exception_group_is_unwrapped(client, monkeypatch):
    h = _login(client)

    async def fail(self, conversation, *, event_sink=None):
        raise ExceptionGroup("unhandled errors in a TaskGroup", [ConnectionError("T-Invest MCP недоступен")])

    monkeypatch.setattr(mobile_api.BondAgent, "respond", fail)
    r = client.post("/v1/chat", json={"messages": [{"role": "user", "content": "x"}]}, headers=h)
    assert r.status_code == 200
    data = r.json()
    assert data["failed"] is True
    assert "недоступен" in data["reply"]
    assert all(term not in data["reply"] for term in ["ConnectionError", "MCP", "TaskGroup", "токен"])


def test_model_failure_has_clear_non_technical_message(client, monkeypatch):
    h = _login(client)

    import httpx
    from openai import APIStatusError

    async def fail(self, conversation, *, event_sink=None):
        response = httpx.Response(503, request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"))
        raise APIStatusError("upstream provider error: internal-id-42", response=response, body=None)

    monkeypatch.setattr(mobile_api.BondAgent, "respond", fail)
    data = client.post("/v1/chat", json={"messages": [{"role": "user", "content": "Покажи облигации"}]}, headers=h).json()
    assert data["failed"] is True
    assert data["reply"].startswith("Сервис модели сейчас недоступен")
    assert "internal-id" not in data["reply"]


@pytest.mark.parametrize(("broker_failure", "message"), [
    (True, "T‑Invest не ответил"),
    (False, "Источник данных сейчас недоступен"),
])
def test_stream_data_failure_has_source_specific_message_and_no_chat_replay(client, monkeypatch, broker_failure, message):
    import httpx
    import json
    from bond_agent.errors import TInvestReadError

    calls = []

    async def fail(self, conversation, *, event_sink=None, text_sink=None):
        calls.append(conversation[-1]["content"])
        if broker_failure:
            raise TInvestReadError("invest_get_bond") from TimeoutError()
        raise httpx.ReadTimeout("Lost response")

    monkeypatch.setattr(mobile_api.BondAgent, "respond", fail)
    headers = _login(client)
    response = client.post("/v1/chat/stream", headers=headers, json={"messages": [
        {"role": "user", "content": "Как ключевая ставка влияет на мой портфель?"},
    ]})
    frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert response.status_code == 200 and frames[-1]["type"] == "done"
    result = frames[-1]["result"]
    assert result["failed"] and result["reply"].startswith(message)
    assert result["order"] is None and result["basket"] is None
    assert "invest_get_bond" not in response.text and len(calls) == 1
    assert len(client.get("/v1/chat/history", headers=headers).json()["messages"]) == 2


def test_untyped_timeout_is_not_reported_as_model_failure():
    from bond_agent.errors import ModelResponseTimeout

    assert mobile_api._friendly_error(TimeoutError()).startswith("Источник данных")
    assert mobile_api._friendly_error(ModelResponseTimeout()).startswith("Сервис модели")


def test_chat_returns_context_meter_and_suggestion(client, monkeypatch):
    h = _login(client)

    async def fake_respond(self, conversation, *, event_sink=None):
        event_sink({"id": "r1", "tool": "lookup_credit_ratings", "label": "Рейтинг", "status": "done"})
        return "Рейтинг АКРА AA"

    monkeypatch.setattr(mobile_api.BondAgent, "respond", fake_respond)
    long = [{"role": "user" if i % 2 == 0 else "assistant", "content": "я" * 900} for i in range(9)]
    r = client.post("/v1/chat", json={"messages": long}, headers=h).json()
    assert r["meter"]["compacted"] is True
    assert r["meter"]["percent"] <= 100
    assert r["context"][-1] == {"role": "assistant", "content": "Рейтинг АКРА AA"}
    assert len(r["context"]) < len(long) + 1
    assert r["suggestion"] == ""  # подсказка только у шагов с конкретным продолжением


def test_model_choice_is_validated_and_applied(client, monkeypatch):
    h = _login(client)
    data = client.get("/v1/model", headers=h).json()
    ids = [o["id"] for o in data["options"]]
    assert "openrouter/free" in ids
    assert "openai/gpt-4o-mini" in ids
    assert data["selected"] == "openai/gpt-4o-mini"
    assert next(o for o in data["options"] if o["id"] == "openai/gpt-4o-mini")["paid"] is True
    assert client.put("/v1/model", json={"model": "evil/model"}, headers=h).status_code == 422
    assert client.put("/v1/model", json={"model": "openai/gpt-oss-20b:free"}, headers=h).json()["selected"] == "openai/gpt-oss-20b:free"
    seen = {}

    async def fake_respond(self, conversation, *, event_sink=None):
        seen["model"] = self.settings.openrouter_model
        return "ok"

    monkeypatch.setattr(mobile_api.BondAgent, "respond", fake_respond)
    client.post("/v1/chat", json={"messages": [{"role": "user", "content": "x"}]}, headers=h)
    assert seen["model"] == "openai/gpt-oss-20b:free"


def _bind_account(monkeypatch) -> str:
    account = str(uuid.uuid4())
    original = mobile_api.ctx

    def with_account(authorization: str = mobile_api.Header(default="")):
        c = original(authorization)
        c.settings = c.settings.model_copy(update={"sandbox_account_id": account})
        return c

    mobile_api.app.dependency_overrides[original] = with_account
    return account


def test_manual_order_needs_account_and_valid_fields(client, monkeypatch):
    h = _login(client)
    body = {"instrument_id": "SU26241RMFS8_TQOB", "instrument_name": "ОФЗ 26241", "quantity": 2,
            "order_type": "ORDER_TYPE_LIMIT", "price": "95,5"}
    assert client.post("/v1/order/manual", json=body, headers=h).status_code == 409
    _bind_account(monkeypatch)
    try:
        assert client.post("/v1/order/manual", json={**body, "instrument_id": "x"}, headers=h).status_code == 422
        order = client.post("/v1/order/manual", json=body, headers=h).json()["order"]
        assert order["status"] == "pending" and order["price"] == "95.5"
        sell = client.post("/v1/order/manual", json={**body, "direction": "ORDER_DIRECTION_SELL"}, headers=h).json()["order"]
        assert sell["direction"] == "ORDER_DIRECTION_SELL"
        market = client.post("/v1/order/manual", json={**body, "order_type": "ORDER_TYPE_MARKET"}, headers=h).json()["order"]
        assert market["price"] is None
        history = client.get("/v1/orders/history", headers=h).json()["orders"]
        assert {o["mode"] for o in history} == {"Лимитная", "Рыночная"}
        assert {o["direction"] for o in history} == {"ORDER_DIRECTION_BUY", "ORDER_DIRECTION_SELL"}
    finally:
        mobile_api.app.dependency_overrides.clear()


def test_active_orders_replace_and_cancel_require_confirmation(client, monkeypatch):
    h = _login(client)
    _bind_account(monkeypatch)
    try:
        async def active(settings):
            return {"structuredContent": {"orders": [{"orderId": "o1", "instrumentId": "SU26241RMFS8_TQOB",
                                                      "orderType": "ORDER_TYPE_LIMIT", "lotsRequested": 3,
                                                      "initialOrderPrice": {"value": "95.1"}}]}}

        calls = []

        async def cancel(settings, order_id):
            calls.append(order_id)
            return {"structuredContent": {"orderId": order_id}}

        monkeypatch.setattr(mobile_api, "list_active_orders", active)
        monkeypatch.setattr(mobile_api, "cancel_confirmed_order", cancel)
        rows = client.get("/v1/orders/active", headers=h).json()["orders"]
        assert rows[0]["id"] == "o1" and rows[0]["mode"] == "Лимитная" and rows[0]["price"] == "95.1"
        assert client.post("/v1/orders/o1/cancel", json={"confirm": False}, headers=h).status_code == 400
        assert client.post("/v1/orders/o1/replace", json={"quantity": 1, "price": "1"}, headers=h).status_code == 400
        assert client.post("/v1/orders/o1/cancel", json={"confirm": True}, headers=h).json()["state"] == {"orderId": "o1"}
        assert calls == ["o1"]
    finally:
        mobile_api.app.dependency_overrides.clear()


def test_active_orders_have_names_precise_amounts_and_only_live_statuses(client, monkeypatch):
    from bond_agent import portfolio_view
    h = _login(client)
    _bind_account(monkeypatch)
    try:
        async def active(settings):
            return {"orders": [
                {"orderId": "partial", "instrumentUid": "ofz-uid", "orderType": "ORDER_TYPE_LIMIT",
                 "direction": "ORDER_DIRECTION_SELL", "lotsRequested": "8", "lotsExecuted": "1",
                 "executionReportStatus": "EXECUTION_REPORT_STATUS_PARTIALLYFILL",
                 "initialOrderPrice": {"units": "7612", "nano": 320000000, "currency": "rub"}},
                {"orderId": "filled", "executionReportStatus": "EXECUTION_REPORT_STATUS_FILL"},
                {"orderId": "cancelled", "executionReportStatus": "EXECUTION_REPORT_STATUS_CANCELLED"},
                {"orderId": "rejected", "executionReportStatus": "EXECUTION_REPORT_STATUS_REJECTED"},
            ]}
        lookups = []
        async def instrument(settings, uid, figi):
            lookups.append((uid, figi))
            return {"name": "ОФЗ 26241"}
        monkeypatch.setattr(mobile_api, "list_active_orders", active)
        monkeypatch.setattr(portfolio_view, "_instrument", instrument)
        response = client.get("/v1/orders/active", headers=h)
        assert response.status_code == 200, response.text
        assert response.json()["orders"] == [{
            "id": "partial", "instrument": "ОФЗ 26241", "mode": "Лимитная",
            "status": "EXECUTION_REPORT_STATUS_PARTIALLYFILL", "lots": "8", "executed": "1",
            "price": "7612.32", "currency": "rub", "direction": "ORDER_DIRECTION_SELL",
        }]
        assert lookups == [("ofz-uid", "")]
    finally:
        mobile_api.app.dependency_overrides.clear()


def test_active_orders_carry_logo_and_quantity_in_pieces(client, monkeypatch):
    """Карточке заявки нужны логотип и количество в штуках: «10 шт по 32 ₽»."""
    from bond_agent import portfolio_view
    h = _login(client)
    _bind_account(monkeypatch)
    try:
        async def active(settings):
            return {"orders": [{"orderId": "o", "instrumentUid": "mtlrp", "instrumentName": "Мечел - Привилегированные акции",
                                "orderType": "ORDER_TYPE_LIMIT", "direction": "ORDER_DIRECTION_BUY", "lotsRequested": "1",
                                "initialOrderPrice": {"units": "320", "nano": 0, "currency": "rub"}}]}
        async def instrument(settings, uid, figi):
            return {"name": "Мечел ап", "lot": 10, "brand": {"logoName": "mtlr.png", "logoBaseColor": "#48B5F2"}}
        monkeypatch.setattr(mobile_api, "list_active_orders", active)
        monkeypatch.setattr(portfolio_view, "_instrument", instrument)
        row = client.get("/v1/orders/active", headers=h).json()["orders"][0]
        assert row["instrument"] == "Мечел - Привилегированные акции"   # имя из заявки важнее карточки бумаги
        assert (row["logo"], row["logo_color"], row["quantity"], row["price"]) == ("mtlr.png", "#48B5F2", 10, "320")
    finally:
        mobile_api.app.dependency_overrides.clear()


def test_stop_orders_are_listed_first_and_cancelled_only_after_confirmation(client, monkeypatch):
    """Отложенная заявка видна в списке как в Т-Инвестициях: «803,16 ₽ · 1 шт по 800 ₽», ждём 8 000 ₽."""
    from bond_agent import portfolio_view
    h = _login(client)
    _bind_account(monkeypatch)
    try:
        async def active(settings):
            return {"orders": [{"orderId": "limit", "instrumentUid": "vis", "orderType": "ORDER_TYPE_LIMIT", "lotsRequested": "1",
                                "direction": "ORDER_DIRECTION_BUY", "initialOrderPrice": {"units": "966", "nano": 300000000}}]}
        async def stops(settings):
            return {"stopOrders": [{"stopOrderId": "stop-1", "instrumentUid": "vis", "lotsRequested": "1",
                                    "direction": "STOP_ORDER_DIRECTION_BUY", "orderType": "STOP_ORDER_TYPE_STOP_LIMIT", "currency": "rub",
                                    "price": {"units": "800", "nano": 0}, "stopPrice": {"units": "8000", "nano": 0}}]}
        async def instrument(settings, uid, figi):
            return {"name": "ВИС ФИНАНС БО-П13", "lot": 1, "instrumentType": "bond", "ticker": "RU000A10FJ16", "classCode": "TQCB",
                    "brand": {"logoName": "vis.png", "logoBaseColor": "#000000"}}
        async def bond(settings, uid):
            return {"isin": "RU000A10FJ16", "aciValue": {"units": "3", "nano": 160000000}}
        cancelled = []
        async def cancel_stop(settings, order_id):
            cancelled.append(order_id)
            return {"structuredContent": {"time": "2026-11-30T00:00:00Z"}}
        monkeypatch.setattr(mobile_api, "list_active_orders", active)
        monkeypatch.setattr(mobile_api, "list_stop_orders", stops)
        monkeypatch.setattr(mobile_api, "cancel_confirmed_stop_order", cancel_stop)
        monkeypatch.setattr(portfolio_view, "_instrument", instrument)
        monkeypatch.setattr(portfolio_view, "_bond", bond)

        rows = client.get("/v1/orders/active", headers=h).json()["orders"]
        assert [r["id"] for r in rows] == ["stop-1", "limit"]           # отложенные — первыми
        stop = rows[0]
        assert (stop["kind"], stop["mode"], stop["price"], stop["stop_price"], stop["quantity"]) == ("stop", "Стоп-лимит", "800", "8000", 1)
        assert (stop["direction"], stop["accrued_rub"], stop["code"], stop["instrument_id"]) == (
            "ORDER_DIRECTION_BUY", 3.16, "RU000A10FJ16", "RU000A10FJ16_TQCB")
        assert rows[1].get("kind") is None and rows[1]["accrued_rub"] == 3.16 and rows[1]["code"] == "RU000A10FJ16"

        assert client.post("/v1/stop-orders/stop-1/cancel", json={"confirm": False}, headers=h).status_code == 400
        assert cancelled == []
        assert client.post("/v1/stop-orders/stop-1/cancel", json={"confirm": True}, headers=h).status_code == 200
        assert cancelled == ["stop-1"]

        async def broken(settings):
            raise TimeoutError("нет ответа")
        monkeypatch.setattr(mobile_api, "list_stop_orders", broken)     # сбой отложенных не прячет биржевые заявки
        assert [r["id"] for r in client.get("/v1/orders/active", headers=h).json()["orders"]] == ["limit"]
    finally:
        mobile_api.app.dependency_overrides.clear()


def test_order_change_form_gives_remaining_lots_and_unit_price(client, monkeypatch):
    """Форма изменения заявки: остаток лотов и цена за бумагу в единицах ввода. Ничего не отправляет."""
    from bond_agent import portfolio_view
    h = _login(client)
    _bind_account(monkeypatch)
    try:
        async def active(settings):
            return {"orders": [
                {"orderId": "bond", "instrumentUid": "ofz", "orderType": "ORDER_TYPE_LIMIT", "direction": "ORDER_DIRECTION_BUY",
                 "lotsRequested": "3", "lotsExecuted": "1", "initialOrderPrice": {"units": "2865", "nano": 300000000, "currency": "rub"}},
                {"orderId": "share", "instrumentUid": "mtlrp", "orderType": "ORDER_TYPE_LIMIT", "direction": "ORDER_DIRECTION_BUY",
                 "lotsRequested": "1", "initialOrderPrice": {"units": "320", "nano": 0, "currency": "rub"}},
                {"orderId": "market", "instrumentUid": "mtlrp", "orderType": "ORDER_TYPE_MARKET", "lotsRequested": "1",
                 "initialOrderPrice": {"units": "320", "nano": 0}},
                # Сумма облигационной заявки у T‑Invest уже с НКД: лимит берём из цены за бумагу.
                {"orderId": "nkd", "instrumentUid": "ofz", "orderType": "ORDER_TYPE_LIMIT", "direction": "ORDER_DIRECTION_BUY",
                 "lotsRequested": "1", "initialOrderPrice": {"units": "490", "nano": 390000000, "currency": "rub"},
                 "initialSecurityPrice": {"units": "490", "nano": 0, "currency": "rub"}},
            ]}
        async def instrument(settings, uid, figi):
            if uid == "ofz":
                return {"name": "ОФЗ 26238", "lot": 1, "instrumentType": "bond", "brand": {"logoName": "ofz.png"}}
            return {"name": "Мечел ап", "lot": 10, "instrumentType": "share", "minPriceIncrement": {"units": "0", "nano": 50000000}}
        async def bond(settings, uid):
            return {"nominal": {"units": "1000", "nano": 0}, "minPriceIncrement": {"units": "0", "nano": 10000000}, "lot": 1}
        sent = []
        async def replace(*args):
            sent.append(args)
        monkeypatch.setattr(mobile_api, "list_active_orders", active)
        monkeypatch.setattr(mobile_api, "replace_confirmed_order", replace)
        monkeypatch.setattr(portfolio_view, "_instrument", instrument)
        monkeypatch.setattr(portfolio_view, "_bond", bond)
        from bond_agent import invest_read
        asked = []
        async def read(settings, service, method, payload):
            asked.append(method)
            if method == "GetOrderBook":
                if payload["instrumentId"] == "ofz":
                    raise TimeoutError("нет котировки")   # подсказки необязательны: форма всё равно открывается
                return {"lastPrice": {"units": "37", "nano": 150000000}}
            return {"buyLimits": {"buyMoneyAmount": {"units": "4085", "nano": 0}, "buyMaxLots": "11"}}
        monkeypatch.setattr(invest_read, "read", read)

        form = client.get("/v1/orders/bond/change-form", headers=h).json()
        # 2865,30 ₽ за 3 облигации номиналом 1000 ₽ — это 95,51% номинала; исполнен один лот из трёх.
        assert (form["price"], form["price_unit"], form["price_type"], form["price_step"]) == ("95.51", "% номинала", "PRICE_TYPE_POINT", "0.01")
        assert (form["lots"], form["lot_size"], form["nominal_rub"], form["logo"]) == (2, 1, 1000.0, "ofz.png")

        # Ручной тест 3 декабря 2026: лимит 49% показывался как 490,39 ₽ и после правки уходил 49,039%.
        assert client.get("/v1/orders/nkd/change-form", headers=h).json()["price"] == "49"

        share = client.get("/v1/orders/share/change-form", headers=h).json()
        assert (share["price"], share["price_unit"], share["price_type"], share["price_step"]) == ("32", "₽", "PRICE_TYPE_CURRENCY", "0.05")
        assert (share["lots"], share["lot_size"]) == (1, 10)
        # Рыночная цена и свободные деньги — для строки «Изменение» и плашки «Хватит на N шт».
        assert (share["last_price"], share["buy_money_rub"], share.get("sell_max_lots")) == ("37.15", 4085.0, None)
        assert form.get("last_price") is None and form["buy_money_rub"] == 4085.0
        assert set(asked) == {"GetOrderBook", "GetMaxLots"}   # только чтение

        assert client.get("/v1/orders/market/change-form", headers=h).status_code == 422   # меняем только лимитные
        assert client.get("/v1/orders/gone/change-form", headers=h).status_code == 404     # уже исполнена или отменена
        assert sent == []
    finally:
        mobile_api.app.dependency_overrides.clear()


def test_instrument_lookup_failure_does_not_hide_active_order(client, monkeypatch):
    from bond_agent import portfolio_view
    h = _login(client)
    _bind_account(monkeypatch)
    try:
        async def active(settings):
            return {"orders": [{"orderId": "active", "figi": "BBG-unknown", "lotsRequested": "1"}]}
        async def instrument(*args):
            raise TimeoutError("unavailable")
        monkeypatch.setattr(mobile_api, "list_active_orders", active)
        monkeypatch.setattr(portfolio_view, "_instrument", instrument)
        row = client.get("/v1/orders/active", headers=h).json()["orders"][0]
        assert row["id"] == "active" and row["instrument"] == "BBG-unknown"
    finally:
        mobile_api.app.dependency_overrides.clear()


def test_profile_retake_updates_confirmed_status_rules_and_preserves_instructions(client, monkeypatch):
    h = _login(client)
    monkeypatch.setattr(mobile_api, "_monitor_quietly", lambda *args: None)
    first = {"profile_type": "conservative", "risk_level": 1, "min_rating": "AAA",
             "answers": {"horizon": ["12"]}, "horizon_months": 12}
    assert client.put("/v1/declaration", json=first, headers=h).status_code == 200
    assert client.post("/v1/declaration/confirm", headers=h).json()["declaration"]["confirmed"] is True
    instruction = client.post("/v1/profile/instructions", headers=h, json={"text": "Не покупать девелоперов"}).json()["declaration"]["instructions"]
    second = {"profile_type": "moderate_aggressive", "risk_level": 4, "min_rating": "A-",
              "max_drawdown_pct": 12, "answers": {"horizon": ["60"], "risk": ["4"]}, "horizon_months": 60}
    draft = client.put("/v1/declaration", json=second, headers=h).json()["declaration"]
    assert draft["confirmed"] is False
    saved = client.post("/v1/declaration/confirm", headers=h).json()["declaration"]
    assert saved["confirmed"] is True
    assert saved["profile_type"] == "moderate_aggressive" and saved["min_rating"] == "A-"
    assert saved["risk_level"] == 4 and saved["horizon_months"] == 60
    assert saved["instructions"] == instruction
    assert client.get("/v1/declaration", headers=h).json()["declaration"] == saved


def test_document_upload_validation(client):
    h = _login(client)
    bad = {"filename": "x.exe", "content_base64": "AAAA"}
    assert client.post("/v1/knowledge/documents", json=bad, headers=h).status_code == 422
    broken = {"filename": "x.txt", "content_base64": "%%%"}
    assert client.post("/v1/knowledge/documents", json=broken, headers=h).status_code == 422


def test_chat_file_is_saved_and_recalled_only_in_its_chat(client, monkeypatch):
    from base64 import b64encode
    from types import SimpleNamespace
    import json
    from bond_agent.agent import BondAgent
    from bond_agent.knowledge_tools import KnowledgeTools
    from bond_agent.rag import RAGIndex

    indexed = []
    calls = []

    def index(self, *, agency, url, title, sections):
        assert self.collection.endswith("_chat")
        indexed.append((url, title, agency, sections))
        return SimpleNamespace(chunks=1, indexed_at="2026-12-05")

    async def completion(self, request, model, text_sink):
        data = json.loads(request["messages"][-1]["content"])
        calls.append(data)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Купон 75 ₽"))]), model

    async def legacy_tools(self, name, arguments):
        assert name == "list_documents"
        return '{"documents": []}'

    monkeypatch.setattr(RAGIndex, "index_sections", index)
    monkeypatch.setattr(BondAgent, "_completion_with_fallbacks", completion)
    monkeypatch.setattr(KnowledgeTools, "call", legacy_tools)
    headers = _login(client)
    other = client.post("/v1/auth/register", json={"username": "other_user", "password": "Other-pass-123"})
    other_headers = {"Authorization": f"Bearer {other.json()['token']}"}
    body = {"id": str(uuid.uuid4()), "filename": "bonds.csv",
            "content_base64": b64encode(b"Name;Quantity;Coupon\nMayak;2;37.5\n").decode()}
    assert client.post("/v1/chat/attachments", json=body).status_code == 401
    upload = client.post("/v1/chat/attachments", json=body, headers=headers)
    assert upload.status_code == 200, upload.text
    message = upload.json()
    assert message["attachment"]["rows"] == 1
    assert len(indexed) == 1 and not calls
    assert client.post("/v1/chat/attachments", json=body, headers=headers).json() == message
    assert len(indexed) == 1
    assert client.get("/v1/chat/history", headers=headers).json()["messages"] == [message]
    assert client.get("/v1/chat/history", headers=headers).json()["context"] == []
    assert client.get("/v1/chat/history", headers=other_headers).json()["messages"] == []
    preview = "/v1/chat/attachments/" + message["id"]
    assert client.get(preview, headers=headers).json()["content_base64"] == body["content_base64"]
    assert client.get(preview, headers=other_headers).status_code == 404

    def ask(text, auth=headers):
        return client.post("/v1/chat", headers=auth, json={
            "messages": [{"role": "user", "content": text}],
        }).json()["reply"]

    assert "75 ₽" in ask("Посчитай купоны в файле")
    assert calls[-1]["documents"][0]["filename"] == "bonds.csv"
    assert "37.5" in json.dumps(calls[-1]["documents"][0]["data"])
    assert "75 ₽" in ask("А сколько по нему за две бумаги?")
    assert calls[-1]["recent"]
    assert "75 ₽" not in ask("Посчитай сумму в bonds.csv", other_headers)
    assert len(calls) == 2

    assert client.delete("/v1/chat/history", headers=headers).status_code == 200
    assert client.get("/v1/chat/history", headers=headers).json()["messages"] == []
    assert client.get(preview, headers=headers).status_code == 404
    assert "75 ₽" not in ask("Посчитай сумму в bonds.csv")
    assert len(calls) == 2


def test_chat_photo_indexes_description_and_sends_image_when_asked(client, monkeypatch):
    from base64 import b64encode
    from io import BytesIO
    from types import SimpleNamespace
    from PIL import Image
    from bond_agent import chat_documents
    from bond_agent.agent import BondAgent
    from bond_agent.rag import RAGIndex

    class Vision:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def create(self, **request):
            assert request["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="График купонов 12 ₽"))])

    def index(self, *, agency, url, title, sections):
        assert self.collection.endswith("_chat")
        assert "12 ₽" in sections[0]["text"]
        return SimpleNamespace(chunks=1, indexed_at="2026-12-05")

    async def completion(self, request, model, text_sink):
        parts = request["messages"][-1]["content"]
        assert model in {"openai/gpt-4o-mini", "openrouter/free"}
        assert "bonds.png" in parts[0]["text"]
        assert parts[1]["type"] == "image_url"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Снимок показывает 12 ₽"))]), model

    monkeypatch.setattr(chat_documents, "OpenAI", Vision)
    monkeypatch.setattr(RAGIndex, "index_sections", index)
    monkeypatch.setattr(BondAgent, "_completion_with_fallbacks", completion)
    image = BytesIO()
    Image.new("RGB", (36, 20), color="white").save(image, format="PNG")
    body = {"id": str(uuid.uuid4()), "filename": "bonds.png", "content_base64": b64encode(image.getvalue()).decode()}
    headers = _login(client)
    uploaded = client.post("/v1/chat/attachments", json=body, headers=headers)
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["attachment"]["mime_type"] == "image/png"
    reply = client.post("/v1/chat", headers=headers, json={
        "messages": [{"role": "user", "content": "Что показано на фото?"}],
    })
    assert "12 ₽" in reply.json()["reply"]


def test_diagnostics_counts_tools(client, monkeypatch):
    h = _login(client)

    async def inventory(settings):
        return [{"name": "a", "description": "", "allowed": True, "reason": ""},
                {"name": "b", "description": "", "allowed": False, "reason": "торговый"}]

    monkeypatch.setattr(mobile_api, "inspect_mcp_tools", inventory)
    r = client.get("/v1/diagnostics/mcp", headers=h).json()
    assert (r["allowed"], r["blocked"]) == (1, 1)


def test_profile_state_is_durable_isolated_and_revision_checked(client):
    first = _login(client)
    other = client.post("/v1/auth/register", json={"username":"other_user", "password":"Other-pass-123"}).json()
    second = {"Authorization": "Bearer " + other["token"]}
    assert client.get("/v1/state").status_code == 401
    assert client.get("/v1/state",headers=first).json()["state"] is None
    state = {"chat":[{"text":"мой диалог"}],"account":{"hold":[{"id":"bond","qty":2}]}}
    saved = client.put("/v1/state",headers=first,json={"state":state,"revision":0})
    assert saved.status_code == 200
    assert saved.json()["revision"] == 1
    assert client.get("/v1/state",headers=first).json()["state"] == state
    assert client.get("/v1/state",headers=second).json()["state"] is None
    assert client.put("/v1/state",headers=first,json={"state":{},"revision":0}).status_code == 409
    client.post("/v1/auth/logout",headers=first)
    session = client.post("/v1/auth/login",json={"username":"demo_user","password":"Demo-pass-123"}).json()
    restored={"Authorization":"Bearer "+session["token"]}
    assert client.get("/v1/auth/me",headers=restored).json()["user"]["username"] == "demo_user"
    assert client.get("/v1/state",headers=restored).json()["state"] == state
    assert client.get("/v1/state",headers=first).status_code == 401


def test_chat_history_and_ai_context_survive_relogin_and_do_not_leak(client, monkeypatch):
    headers = _login(client)
    seen=[]
    async def respond(self, conversation, *, event_sink=None):
        seen.append(conversation)
        return "Помню ваш вопрос"
    monkeypatch.setattr(mobile_api.BondAgent,"respond",respond)
    assert client.post("/v1/chat",headers=headers,json={"messages":[{"role":"user","content":"Запомни код Альфа"}]}).status_code == 200
    assert client.post("/v1/chat",headers=headers,json={"messages":[{"role":"user","content":"Какой код?"}]}).status_code == 200
    assert seen[-1][0]["content"] == "Запомни код Альфа"
    history=client.get("/v1/chat/history",headers=headers).json()
    assert len(history["messages"]) == 4
    assert history["messages"][0]["text"] == "Запомни код Альфа"
    token=client.post("/v1/auth/register",json={"username":"separate_user","password":"Separate-pass-123"}).json()["token"]
    assert client.get("/v1/chat/history",headers={"Authorization":"Bearer "+token}).json()["messages"] == []
    assert client.delete("/v1/chat/history",headers=headers).status_code == 200
    assert client.get("/v1/chat/history",headers=headers).json()["messages"] == []


def test_chat_stream_exposes_only_public_status_and_saves_one_answer(client, monkeypatch):
    import json
    headers = _login(client)

    async def respond(self, conversation, *, event_sink=None, text_sink=None):
        event_sink({"id": "private", "tool": "invest_get_market_values", "label": "MCP private label", "preview": "private payload"})
        text_sink("Первая часть ответа")
        await __import__('asyncio').sleep(0)
        text_sink("Первая часть ответа. Продолжение.")
        return "Первая часть ответа. Продолжение."

    monkeypatch.setattr(mobile_api.BondAgent, "respond", respond)
    response = client.post('/v1/chat/stream', headers=headers, json={"messages": [{"role": "user", "content": "Вопрос"}]})
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/event-stream')
    assert response.headers['x-accel-buffering'] == 'no'
    items = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
    assert any(item['type'] == 'text' and item['text'] == 'Первая часть ответа' for item in items)
    assert any(item['type'] == 'status' and item['text'] == 'Получаю цены и доходности' for item in items)
    assert items[-1]['type'] == 'done'
    assert items[-1]['result']['events'] == []
    assert all(value not in response.text for value in ['MCP', 'invest_', 'private payload', 'private label'])
    history = client.get('/v1/chat/history', headers=headers).json()['messages']
    assert len(history) == 2
    assert history[-1]['text'] == items[-1]['result']['reply']
    assert client.post('/v1/chat/stream', json={"messages": [{"role": "user", "content": "x"}]}).status_code == 401


def test_disconnected_stream_finishes_and_persists_history(client, monkeypatch):
    import asyncio
    headers = _login(client)
    context = mobile_api.ctx(headers['Authorization'])

    async def run():
        delivered = asyncio.Event()
        release = asyncio.Event()

        async def respond(self, conversation, *, event_sink=None, text_sink=None):
            text_sink('Начало ответа')
            delivered.set()
            await release.wait()
            return 'Полный сохранённый ответ'

        monkeypatch.setattr(mobile_api.BondAgent, 'respond', respond)
        response = await mobile_api.chat_stream(mobile_api.ChatRequest(messages=[{'role':'user','content':'Вопрос'}]), context)
        iterator = response.body_iterator
        await anext(iterator)
        await delivered.wait()
        await iterator.aclose()
        release.set()
        await asyncio.gather(*list(mobile_api._stream_tasks))
        state = context.store.read_state(context.user.user_id, 'chat')['state']
        assert len(state['messages']) == 2
        assert state['messages'][-1]['text'] == 'Полный сохранённый ответ'

    asyncio.run(run())


def test_slow_stream_coalesces_snapshots_and_keeps_final_result(client, monkeypatch):
    import asyncio
    import json
    headers = _login(client)
    context = mobile_api.ctx(headers['Authorization'])

    async def respond(self, conversation, *, event_sink=None, text_sink=None):
        for i in range(100):
            text_sink('Часть ответа ' + str(i))
        return 'Итоговый ответ'

    monkeypatch.setattr(mobile_api.BondAgent, 'respond', respond)

    async def run():
        response = await mobile_api.chat_stream(mobile_api.ChatRequest(messages=[{'role':'user','content':'Вопрос'}]), context)
        iterator = response.body_iterator
        await anext(iterator)
        await asyncio.gather(*list(mobile_api._stream_tasks))
        frames = [json.loads(frame[6:]) async for frame in iterator if frame.startswith('data: ')]
        assert len(frames) <= 16
        assert frames[-1]['type'] == 'done'
        assert frames[-1]['result']['reply'] == 'Итоговый ответ'

    asyncio.run(run())


def test_model_preference_survives_login_and_is_isolated_between_users(client):
    h = _login(client)
    changed = client.put('/v1/model', headers=h, json={'model':'openai/gpt-oss-20b:free'})
    assert changed.status_code == 200
    token = client.post('/v1/auth/login', json={'username':'demo_user','password':'Demo-pass-123'}).json()['token']
    restored = {'Authorization':f'Bearer {token}'}
    assert client.get('/v1/model',headers=restored).json()['selected'] == 'openai/gpt-oss-20b:free'
    other = client.post('/v1/auth/register',json={'username':'other_user','password':'Other-pass-123'}).json()['token']
    default = client.get('/v1/model',headers={'Authorization':f'Bearer {other}'}).json()
    assert default['selected'] == 'openai/gpt-4o-mini'
    assert next(o for o in default['options'] if o['id']==default['selected'])['paid'] is True
    client.put('/v1/model',headers=restored,json={'model':'openai/gpt-4o-mini'}).raise_for_status()
    assert client.get('/v1/model',headers=h).json()['selected'] == 'openai/gpt-4o-mini'


def test_chat_exports_the_selected_table_even_when_its_id_is_unchanged(client):
    from bond_agent.table_artifacts import TableArtifactStore

    headers = _login(client)
    settings = mobile_api.ctx(headers["Authorization"]).settings
    table = TableArtifactStore(settings.table_artifacts_dir).publish(
        {"title": "Подобранные облигации", "columns": ["Выпуск"], "rows": [["ОФЗ 26241"]]}
    )
    result = client.post("/v1/chat", headers=headers, json={"messages": [
        {"role": "user", "content": "Сделай CSV по найденным облигациям."}
    ]}).json()
    assert result["table"]["id"] == table.artifact_id
    assert "ОФЗ 26241" in result["table"]["csv"]
    assert "sandbox:/" not in result["reply"]


def test_active_bond_order_amount_counts_accrued_interest_once(client, monkeypatch):
    """Ручной тест 3 декабря 2026: 14 шт «Авто Финанс Банк» показаны на 13 482 ₽ — НКД 76 ₽ прибавлен дважды."""
    from bond_agent import portfolio_view
    h = _login(client)
    _bind_account(monkeypatch)
    try:
        async def active(settings):
            return {"orders": [{"orderId": "afb", "instrumentUid": "afb", "orderType": "ORDER_TYPE_LIMIT", "lotsRequested": "14",
                                "direction": "ORDER_DIRECTION_BUY",
                                "initialOrderPrice": {"units": "13405", "nano": 700000000, "currency": "rub"},
                                "initialSecurityPrice": {"units": "952", "nano": 120000000, "currency": "rub"}}]}
        async def instrument(settings, uid, figi):
            return {"name": "Авто Финанс Банк БО-001Р-14", "lot": 1, "instrumentType": "bond", "ticker": "RU000A10AFB0", "classCode": "TQCB"}
        async def bond(settings, uid):
            return {"isin": "RU000A10AFB0", "aciValue": {"units": "5", "nano": 450000000}}
        monkeypatch.setattr(mobile_api, "list_active_orders", active)
        monkeypatch.setattr(portfolio_view, "_instrument", instrument)
        monkeypatch.setattr(portfolio_view, "_bond", bond)
        row = client.get("/v1/orders/active", headers=h).json()["orders"][0]
        assert (row["price"], row["accrued_rub"], row["quantity"]) == ("13329.68", 76.3, 14)
        assert round(float(row["price"]) + row["accrued_rub"], 2) == 13405.98   # ≈ сумма заявки у брокера
    finally:
        mobile_api.app.dependency_overrides.clear()
